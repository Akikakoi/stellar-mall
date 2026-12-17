"""LangGraph 节点逻辑：意图识别、参数检查、工具执行、回答生成等。"""
from __future__ import annotations

import hashlib
import json
import re
import time
from contextvars import ContextVar
from typing import Any, Callable, Dict, List, Optional

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage

from app.agent.metrics import record_intent
from app.agent.prompts import (
    AGENT_SYSTEM_PROMPT,
    CONTEXT_REWRITE_PROMPT,
    INTENT_CLASSIFICATION_PROMPT,
    PARAM_MISSING_PROMPT,
)
from app.agent.state import AgentState
from app.agent.suggestions import gen_suggestions_sync, rule_suggestions
from app.agent.tool_registry import (
    HIGH_RISK_WRITE_INTENTS as _REGISTRY_HIGH_RISK_WRITE_INTENTS,
)
from app.agent.tool_registry import (
    INTENT_DESC_MAP,
    INTENT_TO_TOOL,
    TOOL_REQUIRED_PARAMS,
    is_confirmed,
)
from app.agent.tools import (
    add_to_cart_tool,
    apply_after_sales_tool,
    cancel_order_tool,
    clear_cart_tool,
    confirm_receipt_tool,
    delete_cart_item_tool,
    kb_search_tool,
    kb_spec_compare,
    product_search_tool,
    query_cart_tool,
    query_favorite_tool,
    query_order_tool,
    query_reviews_tool,
    query_wallet_tool,
    update_cart_item_tool,
)
from app.agent.tools.kb_tool import kb_specs_for_products
from app.agent.tools.resolve_sku_tool import resolve_sku_tool
from app.config import settings
from app.core.logger import logger
from app.core.text_normalize import normalize_query_text
from app.rag import llm_cache as llm_cache_module
from app.rag.llm import get_langchain_chat
from app.rag.llm_cache import get_cache_sync, put_cache_sync, single_flight_sync
from app.rag.retriever import get_query_cache


def _prompt_hash(name: str) -> str:
    """读取 llm_cache 初始化后的提示词哈希，避免 from-import 绑定空字符串。"""
    return getattr(llm_cache_module, name, "")


def _intent_confidence_from_cache(cached: dict) -> float:
    """取意图缓存的置信度。

    新条目：完整分类结果存在 answer 的 JSON 里（confidence 字段）；
    旧条目：曾把 confidence*100 伪装成 tokens_used，兼容读取但不再写入。
    """
    try:
        payload = json.loads(cached.get("answer") or "{}")
        confidence = float(payload.get("confidence"))
        if 0.0 <= confidence <= 1.0:
            return confidence
    except (TypeError, ValueError, AttributeError):
        pass
    return float(cached.get("tokens_used", 90)) / 100.0


# 流式请求的事件发射器由服务层注入；ContextVar 可随 asyncio.to_thread 复制到工作线程。
_AGENT_EVENT_EMITTER: ContextVar[Optional[Callable[[dict], None]]] = ContextVar(
    "agent_event_emitter", default=None
)


def set_agent_event_emitter(emitter: Optional[Callable[[dict], None]]):
    return _AGENT_EVENT_EMITTER.set(emitter)


def reset_agent_event_emitter(token) -> None:
    _AGENT_EVENT_EMITTER.reset(token)


def _emit_agent_event(event: dict) -> None:
    emitter = _AGENT_EVENT_EMITTER.get()
    if emitter is None:
        return
    try:
        emitter(event)
    except Exception:
        # 事件推送失败不能影响主回答链路
        pass


# 意图描述与工具元数据由 app.agent.tool_registry 统一维护，这里不再本地重复定义。


def _get_last_user_query(state: AgentState) -> str:
    """从状态中提取最后一条用户消息。"""
    messages = state.get("messages", [])
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            return msg.content if isinstance(msg.content, str) else str(msg.content)
    return ""


def _format_recent_history(messages: list, max_turns: int = 6) -> str:
    """把最近 max_turns 条 Human/AIMessage 拼成对话文本，用于上下文提示。

    返回示例：
        用户: 帮我把星耀 X100 Pro Max 的 16+512G 加入购物车
        客服: 请问对应的 SKU 编号是多少呢？
    """
    if not messages:
        return "（无）"
    lines = []
    for msg in messages[-(max_turns * 2):]:  # 用户+客服算 1 turn
        if isinstance(msg, HumanMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            lines.append(f"用户: {content}")
        elif isinstance(msg, AIMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            # 截断过长的 AI 回复，避免提示词膨胀
            if len(content) > 300:
                content = content[:300] + "…"
            lines.append(f"客服: {content}")
    return "\n".join(lines) if lines else "（无）"


# 规格属性关键词映射表：用户问题中的属性词 → 知识库查询关键词
_SPEC_ATTR_KEYWORDS = {
    "充电": "充电功率 有线快充 电池容量 快充 电池 充电",
    "充电功率": "充电功率 有线快充 快充 充电",
    "续航": "电池容量 快充速度 电池 续航",
    "电池": "电池容量 有线快充 电池 快充 mAh Wh",
    "屏幕": "屏幕 分辨率 刷新率 显示 英寸",
    "拍照": "摄像头 像素 拍照 摄影 镜头",
    "像素": "摄像头 像素 镜头",
    "处理器": "处理器 芯片 CPU 核心 核",
    "芯片": "处理器 芯片 CPU 核心",
    "内存": "内存 RAM",
    "存储": "存储 ROM",
    "重量": "机身尺寸 重量",
    "尺寸": "机身尺寸 重量",
}


def _extract_spec_attrs(query: str) -> str:
    """从用户问题中提取要比较的规格属性关键词。

    例如："哪一款手机充电功率最高" → "充电功率 有线快充"
        "哪个笔记本屏幕最好" → "屏幕 分辨率 刷新率"
    """
    query = normalize_query_text(query)
    found = set()
    for kw, attrs in _SPEC_ATTR_KEYWORDS.items():
        if kw in query:
            for a in attrs.split():
                found.add(a)
    return " ".join(sorted(found))


# 用户问题中的品类关键词 → KB 文档 tags 值（用于知识库 tags_filter 过滤）
_QUERY_CATEGORY_TO_TAG = {
    "手机": "智能手机",
    "平板": "平板电脑",
    "平板电脑": "平板电脑",
    "笔记本": "笔记本电脑",
    "笔记本电脑": "笔记本电脑",
    "手表": "智能穿戴",
    "手环": "智能穿戴",
    "耳机": "智能穿戴",
    "眼镜": "智能穿戴",
    "戒指": "智能穿戴",
    "健康监测": "智能穿戴",
    "睡眠监测": "智能穿戴",
    "穿戴": "智能穿戴",
    "路由": "其他",
    "充电器": "其他",
    "充电宝": "其他",
    "移动电源": "其他",
    # 产品线名：问题里没有“笔记本/手环”等品类词时，用型号词补出品类，
    # 避免同一问题的原句与改写句走不同的检索路径（证据集合因此不一致）。
    "airbook": "笔记本电脑",
    "probook": "笔记本电脑",
    "gamepro": "笔记本电脑",
    "creator": "笔记本电脑",
    "book": "笔记本电脑",
    "tab": "平板电脑",
    "band": "智能穿戴",
    "watch": "智能穿戴",
    "smartring": "智能穿戴",
    "buds": "智能穿戴",
    "glasses": "智能穿戴",
}


def _resolve_query_tags(query: str) -> list | None:
    """从用户问题中提取产品品类，映射为 KB 文档的 tags 值列表，用于 tags_filter 过滤。

    例如："哪一款手机充电功率更高" → ["智能手机"]
        "哪个笔记本屏幕最好" → ["笔记本电脑"]
        "平板电脑哪款最便宜" → ["平板电脑"]
    """
    query_lower = normalize_query_text(query).lower()
    for kw, tag in sorted(_QUERY_CATEGORY_TO_TAG.items(), key=lambda x: len(x[0]), reverse=True):
        if kw.lower() in query_lower:
            return [tag]
    return None


# 规则快路径：字面意图极其明确的指令式表达直接判定，跳过 LLM 调用。
# 设计原则：宁缺毋滥——只收录"看到这几个字就必然是这个意图"的表达，
# 带疑问语气（吗/没/了）、需要上下文推断、或咨询/搜索边界模糊的一律交给 LLM。
# 例："订单取消了吗" 不匹配 cancel_order（无"取消订单/帮我取消"字样），走 LLM 判断。
_INTENT_RULES = [
    ("cancel_order", re.compile(r"(确认|确定)?取消订单|帮我取消|我要取消")),
    ("confirm_receipt", re.compile(r"确认收货|确认签收")),
    ("wallet_query", re.compile(r"钱包.*(余额|多少)|余额.*(多少|查)")),
    ("cart_query", re.compile(r"购物车.*(有什么|看看|查|列表|里面)")),
    ("order_query", re.compile(r"(订单|物流).*(进度|状态|到哪|物流|列表|查)|查(一下)?(我的)?订单")),
    ("favorite_query", re.compile(r"收藏(夹)?.*(看看|查|哪些|列表)|看看.*收藏")),
    ("cart_clear", re.compile(r"(确认|确定)?清空购物车")),
    ("cart_delete", re.compile(r"(确认|确定)?删除.*(购物车|商品|编号)|删除第\s*\d+\s*个")),
    ("after_sales", re.compile(r"(申请|发起|确认申请|确认发起)售后")),
]

# 高危写操作：必须先得到用户明确确认，不能仅凭意图分类直接执行
HIGH_RISK_WRITE_INTENTS = set(_REGISTRY_HIGH_RISK_WRITE_INTENTS)


def _is_write_confirmed(query: str, intent: str = "") -> bool:
    """当前用户消息是否包含明确的确认词。

    与 ReAct 侧共用 tool_registry.is_confirmed（单一来源）。
    不再认可"继续"这类模糊词——"继续查下一条"会被误判为确认执行。
    """
    tool_name = INTENT_TO_TOOL.get(intent, "")
    return is_confirmed(tool_name, query)


def _write_confirmation_text(pending: dict) -> str:
    intent = (pending or {}).get("intent", "")
    params = (pending or {}).get("params") or {}
    if intent == "cancel_order":
        return f"即将取消订单 {params.get('order_id', '')}。请回复「确认取消订单」后执行；回复其他内容将不会执行。"
    if intent == "cart_clear":
        return "即将清空购物车。请回复「确认清空购物车」后执行；回复其他内容将不会执行。"
    if intent == "cart_delete":
        return (f"即将删除购物车商品（编号 {params.get('cart_item_id', '')}）。"
                "请回复「确认删除」后执行；回复其他内容将不会执行。")
    if intent == "after_sales":
        type_text = {"refund": "退款", "return": "退货退款", "exchange": "换货"}.get(
            str(params.get("after_sales_type", "")), str(params.get("after_sales_type", "")))
        return (f"即将提交售后申请（订单 {params.get('order_id', '')}，类型 {type_text}）。"
                "请回复「确认申请售后」后执行；回复其他内容将不会执行。")
    if intent == "confirm_receipt":
        return f"即将确认收货（订单 {params.get('order_id', '')}）。请回复「确认收货」后执行。"
    return "该操作需要确认。请回复「确认」后执行；回复其他内容将不会执行。"


def _write_confirmation_suggestions(pending: dict) -> list:
    intent = (pending or {}).get("intent", "")
    params = (pending or {}).get("params") or {}
    if intent == "cancel_order":
        return [f"确认取消订单（订单号 {params.get('order_id', '')}）", "暂不取消"]
    if intent == "cart_clear":
        return ["确认清空购物车", "暂不清空"]
    if intent == "cart_delete":
        return [f"确认删除（编号 {params.get('cart_item_id', '')}）", "暂不删除"]
    if intent == "after_sales":
        suggestion_type = {"refund": "退款", "return": "退货", "exchange": "换货"}.get(
            str(params.get("after_sales_type", "")), str(params.get("after_sales_type", "")))
        reason = str(params.get("reason", ""))[:20]
        suffix = f"，{reason}" if reason else ""
        order = params.get("order_id", "")
        order_part = f"订单号 {order}，" if order else ""
        return [f"确认申请售后（{order_part}{suggestion_type}{suffix}）", "暂不申请"]
    if intent == "confirm_receipt":
        return [f"确认收货（订单号 {params.get('order_id', '')}）", "暂不确认"]
    return ["确认", "取消"]


def _previous_user_query(messages: list) -> str:
    """返回当前问句之前最近一条用户消息（不含当前问句）。"""
    human = [msg for msg in messages if isinstance(msg, HumanMessage)]
    if len(human) < 2:
        return ""
    content = human[-2].content
    return content if isinstance(content, str) else str(content)


def _last_assistant_text(messages: list) -> str:
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            return content
    return ""


def _rule_intent(text: str) -> str:
    for rule_intent, pattern in _INTENT_RULES:
        if pattern.search(text or ""):
            return rule_intent
    return ""


def _should_reclassify(intent: str, has_history: bool, rewrite_enabled: bool) -> bool:
    """是否执行 other 兜底重分类。指代改写开关关闭时任何路径都不得改写。"""
    return intent == "other" and has_history and rewrite_enabled


def _confirmation_history_query(state: AgentState, intent: str, query: str) -> str:
    """确认轮缺参时，从上一轮用户消息补全参数。

    仅在上一轮助手确实在请求写操作确认时启用，避免从无关历史里捞取参数；
    上一轮用户消息若明确属于另一个写意图，也不复用，防止跨意图串参数。
    """
    if intent not in HIGH_RISK_WRITE_INTENTS or not _is_write_confirmed(query, intent):
        return ""
    messages = state.get("messages", [])
    if not re.search(r"请回复|不会执行|需要确认", _last_assistant_text(messages)):
        return ""
    source = _previous_user_query(messages)
    source_rule = _rule_intent(source)
    if source_rule and source_rule != intent:
        logger.info(f"[CheckParams] 确认轮历史意图不一致: source={source_rule} current={intent}")
        return ""
    return source


def intent_classification_node(state: AgentState) -> Dict[str, Any]:
    """意图识别节点：判断用户问题属于哪个类别。"""
    t0 = time.perf_counter()
    query = _get_last_user_query(state)
    if not query:
        return {"intent": "other", "intent_confidence": 0.0}

    query_hash = hashlib.sha256(query.encode("utf-8")).hexdigest()[:12]

    # === 规则快路径：显式指令直接返回，省一次 LLM 调用（规则自含语义，不依赖历史） ===
    for rule_intent, pattern in _INTENT_RULES:
        m = pattern.search(query)
        if m:
            logger.info(f"[Intent] rule HIT  query={query[:30]}...  intent={rule_intent}  matched='{m.group()}'")
            latency_ms = int((time.perf_counter() - t0) * 1000)
            record_intent(rule_intent, "rule", query_hash, latency_ms, confidence=0.90)
            return {
                "intent": rule_intent,
                "intent_confidence": 0.90,
                "intent_source": "rule",
                "intent_cache_hit": False,
                "intent_latency_ms": latency_ms,
            }

    # 构建对话历史文本片段（最多 6 条最近消息）
    history_text = _format_recent_history(state.get("messages", []), max_turns=6)

    # 短回答（如 "2"、"1"、"是"、"否"）在有历史时不能走缓存，
    # 否则上一次独立问 "2" 的结果（other）会污染本次带上下文的判断
    has_history = bool(history_text and history_text != "（无）")
    is_short_reply = len(query.strip()) <= 6
    use_cache = not (has_history and is_short_reply)

    # === LLM 缓存：意图识别 ===
    cached = None
    if use_cache:
        cached = get_cache_sync(
            query=query,
            model=settings.LLM_MODEL_NAME,
            temperature=settings.LLM_TEMPERATURE,
            system_prompt_hash=_prompt_hash("INTENT_PROMPT_HASH"),
            cache_type="intent",
        )
    if cached:
        logger.info(f"[Intent] cache HIT  query={query[:30]}...  intent={cached['intent']}")
        latency_ms = int((time.perf_counter() - t0) * 1000)
        cached_intent = cached.get("intent", "other")
        record_intent(
            cached_intent, "cache", query_hash, latency_ms,
            cache_hit=True, confidence=_intent_confidence_from_cache(cached),
        )
        return {
            "intent": cached_intent,
            "intent_confidence": _intent_confidence_from_cache(cached),
            "intent_source": "cache",
            "intent_cache_hit": True,
            "intent_latency_ms": latency_ms,
        }

    def _classify(classify_query: str, allow_cache: bool) -> Dict[str, Any]:
        """对给定问句做一次意图分类。allow_cache=False 时不读不写缓存（用于兜底重分类）。
        对话历史 history_text 固定来自当前 state，保证上下文一致。"""
        def _produce():
            llm = get_langchain_chat()
            prompt = INTENT_CLASSIFICATION_PROMPT.format(
                history=history_text,
                query=classify_query,
            )

            try:
                resp = llm.invoke([SystemMessage(content="你是一个严格的JSON输出助手。"),
                                   HumanMessage(content=prompt)])
                content = resp.content if hasattr(resp, "content") else str(resp)
                content = content.strip()
                if content.startswith("```json"):
                    content = content[7:]
                if content.endswith("```"):
                    content = content[:-3]
                content = content.strip()

                result = json.loads(content)
                intent = result.get("intent", "other")
                confidence = float(result.get("confidence", 0.5))

                logger.info(f"[Intent] query={classify_query[:30]}... -> intent={intent} conf={confidence:.2f}")

                # === 异步写入缓存（同样跳过短回答 + 有历史的场景） ===
                if allow_cache and use_cache:
                    try:
                        put_cache_sync(
                            query=classify_query,
                            model=settings.LLM_MODEL_NAME,
                            temperature=settings.LLM_TEMPERATURE,
                            system_prompt_hash=_prompt_hash("INTENT_PROMPT_HASH"),
                            context_hash=None,
                            answer=json.dumps(result, ensure_ascii=False),
                            sources=[],
                            intent=intent,
                            # 置信度随 answer 里的完整 JSON 落库，不再伪装成 token 数
                            tokens_used=0,
                            cache_type="intent",
                        )
                    except Exception:
                        pass

                return {
                    "intent": intent,
                    "intent_confidence": confidence,
                }
            except Exception as e:
                logger.warning(f"意图识别失败，默认 other: {e}")
                return {"intent": "other", "intent_confidence": 0.0}

        if allow_cache and use_cache:
            # 缓存击穿防护：并发相同 query 的 miss 只触发一次 LLM，其余复用其结果
            return single_flight_sync(f"llm:sf:intent|{classify_query}", _produce)
        return _produce()

    result = _classify(query, allow_cache=True)
    source = "llm"
    reclassified = False

    # === 兜底重分类（消融实验 D03 发现）：含指代的模糊追问被误判 other 时，
    # 先用指代消解改写成自包含问句，再重新分类一次。
    # 重分类不复用/不写入缓存：既避免 other 结果被缓存固化，也降低单次 LLM 抖动影响。
    if _should_reclassify(result.get("intent"), has_history, settings.QUERY_REWRITE_ENABLED):
        # QUERY_REWRITE_ENABLED=false 时不得偷偷改写：
        # 这是意图识别的兜底重分类，同样属于"指代改写"，必须与 check_params 的开关一致。
        # 改写用的历史必须排除当前问句：_format_recent_history 默认会拼入最后一条
        # 用户消息，改写 LLM 看到"历史里已有这句话"会原样返回，导致兜底失效
        prior_text = _format_recent_history(state.get("messages", [])[:-1], max_turns=6)
        try:
            rewritten = _resolve_pronoun(query, prior_text) if prior_text != "（无）" else query
        except Exception as e:
            logger.warning(f"[Intent] other 兜底改写失败，跳过重分类: {e}")
            rewritten = query
        if rewritten and rewritten != query:
            logger.info(f"[Intent] other 兜底重分类: {query!r} -> {rewritten!r}")
            retry = _classify(rewritten, allow_cache=False)
            if retry.get("intent") != "other":
                result = retry
                source = "llm_reclassified"
                reclassified = True

    latency_ms = int((time.perf_counter() - t0) * 1000)
    record_intent(
        result.get("intent", "other"), source, query_hash, latency_ms,
        confidence=float(result.get("intent_confidence") or 0.0),
        reclassified=reclassified,
    )
    result.update({
        "intent_source": source,
        "intent_cache_hit": False,
        "intent_latency_ms": latency_ms,
    })
    return result


def check_params_node(state: AgentState) -> Dict[str, Any]:
    """参数检查节点：检查当前意图对应的工具参数是否齐全。"""
    import re
    intent = state.get("intent", "other")
    query = normalize_query_text(_get_last_user_query(state))
    tool_name = INTENT_TO_TOOL.get(intent)

    # 用户明确要求使用知识库时，强制走 kb_search，避免被"比较/搜索"意图带偏到商城 API
    kb_override = False
    if "知识库检索" in query or "调用知识库" in query or "查询知识库" in query:
        tool_name = "kb_search"
        kb_override = True
        # 清理查询：去掉"调用知识库检索查询"等指令词，提取纯查询内容
        cleaned = re.sub(
            r'(调用)?(知识库检索|查询知识库)(查询)?[，,，]?\s*',
            '', query
        ).strip()
        if cleaned:
            query = cleaned

    # 规格参数比较/筛选类问题应直接走知识库（product_consult），而不是商城搜索（product_search）
    # 原因：Mall API 的 /user/spu/page?name= 对自然语言整句搜索效果差，
    #       整句"哪一款手机充电功率更高"只会匹配到 1 款手机 + 2 个配件，漏掉另外 5 款手机
    kb_tags_filter = None  # 当覆盖为 kb_search 时，附加的 tags_filter
    should_check_spec = (
        (intent == "product_search" and tool_name == "product_search")
        or intent == "other"
        or intent == "product_consult"  # 单产品查属性也走 spec_compare
    )
    if should_check_spec and not kb_override:
        spec_comparison_patterns = [
            r'(哪[一款个]|哪种|哪一[款种]|哪个).*(充电|功率|瓦|[0-9]+W|电池|续航|屏幕|拍照|像素|内存|存储|处理器|芯片|参数|配置|规格|价格|最便宜|最贵)',
            r'(充电|功率|瓦|电池|续航|屏幕|拍照|像素|内存|存储|处理器|芯片|参数|配置|规格).*(比较|对比|哪[一款个]|哪个|最好|最高|最快|最强|最大|最小|最便宜|最贵)',
            r'.*(哪[一款个]).*(哪[一款个]).*',
            r'(一共|总共|到底)?有几[款个种台].*',
            r'.*(多少|几)\s*[种款个台].*',
            r'(列出|列举|全部|所有).*[款个商品品类].*',
            r'有多少[款个台种].*',
            r'.*知识库.*有几.*',
            r'有没有.*(手机|平板|笔记本|手表|耳机|充电|路由)',
            r'(支持|兼容|具备|配备).*(快充|W|瓦|瓦特).*',
            # 单产品查属性："XXX 的充电功率是多少" / "XXX 的屏幕参数"
            r'.*的(充电|功率|电池|屏幕|拍照|像素|内存|存储|处理器|芯片|重量|尺寸|价格).*(是多少|多少|怎么样|如何|多大|参数)',
            # 单产品问特性："是否支持反向充电" / "能不能快充" / "支持无线充电吗"
            r'(是否|能不能|可以|能)\s*(支持|用|使用)?.{0,10}(充电|快充|无线|反向|防水|NFC|红外|指纹|蓝牙|WiFi|5G)',
            r'(支持|兼容|具备|配备|内置).{0,10}(充电|快充|无线|反向|防水|NFC|红外|指纹|蓝牙|WiFi|5G)',
            # 规格词在前、品类词在后："天玑 9300 芯片的平板有哪些" / "能测血压的智能手表"
            r'.*(\d+\s*(?:mAh|毫安)|\d+\s*W|快充|无线充|eSIM|存储卡|扩容|ECG|心电图|血压|心率|血氧|防水|芯片|处理器|续航|健康监测|睡觉|睡眠).*(手机|平板|笔记本|手表|手环|耳机|戒指|设备|穿戴|充电器|充电宝|路由器|移动电源).*',
            # 品类词在前、规格词与问法在后："手机快充有哪些" / "平板支持扩容的有哪几款"
            r'.*(手机|平板|笔记本|手表|手环|耳机|戒指|设备|穿戴|充电器|充电宝|路由器|移动电源).*(快充|充电|续航|屏幕|像素|内存|存储|存储卡|扩容|防水|eSIM|ECG|心电图|血压|心率|血氧|芯片|处理器).*(有哪些|哪几款|哪些|推荐|哪款|哪个|什么).*',
            # 问法在前、品类词与规格词在后："哪些平板电脑可以插存储卡来扩容"
            r'.*(有哪些|哪几款|哪些|推荐|哪款|哪个|什么).*(手机|平板|笔记本|手表|手环|耳机|戒指|设备|穿戴|充电器|充电宝|路由器|移动电源).*(快充|充电|续航|屏幕|像素|内存|存储|存储卡|扩容|防水|eSIM|ECG|心电图|血压|心率|血氧|芯片|处理器).*',
        ]
        if any(re.search(p, query) for p in spec_comparison_patterns):
            tool_name = "kb_search"
            intent = "product_consult"
            kb_override = True
            kb_tags_filter = _resolve_query_tags(query)
            logger.info(f"[CheckParams] 规格比较类问题，覆盖为 product_consult -> kb_search, tags_filter={kb_tags_filter}, query={query[:30]!r}")

    if not tool_name or tool_name not in TOOL_REQUIRED_PARAMS:
        return {"missing_params": [], "current_tool": tool_name}

    # 指代消解：查询含"它/他/她/该款"等回指词且存在对话历史时，结合历史改写为自包含查询
    # （追问场景："它的拍照怎么样" -> "星耀 X200 5G 影像旗舰的拍照怎么样"）
    if (settings.QUERY_REWRITE_ENABLED
            and tool_name in ("kb_search", "product_search")
            and state.get("messages")):
        history_text = _format_recent_history(state.get("messages", []), max_turns=6)
        if history_text and history_text != "（无）" and re.search(
                r"(?<![其这那])它|(?<![其])他的|她的|该款|此款"
                r"|这款|那款|这台|那台|该机|同款|这个|那个", query):
            rewritten = _resolve_pronoun(query, history_text)
            if rewritten and rewritten != query:
                logger.info(f"[CheckParams] 指代消解: {query!r} -> {rewritten!r}")
                query = rewritten

    required_params = TOOL_REQUIRED_PARAMS[tool_name]["required"]
    collected = state.get("required_params", {})
    # 确认轮只回复「确认申请售后」时，订单号/类型/原因都在上一轮用户消息里；
    # 若上一轮助手确实在请求确认，用上一轮用户消息补全缺失参数。
    confirmation_source = _confirmation_history_query(state, intent, query)

    # 规格比较/枚举覆盖：KB 检索需要更高的 top_k，确保多款产品的 spec 都进结果
    if kb_override and tool_name == "kb_search":
        collected["top_k"] = 20
        if kb_tags_filter:
            collected["tags_filter"] = kb_tags_filter
        collected["original_query"] = query  # 保存原始问句
        # 规格比较类问题的查询改写
        if kb_tags_filter:
            spec_attrs = _extract_spec_attrs(query)
            if spec_attrs:
                tag = kb_tags_filter[0]
                cat_word = ""
                if tag == "智能手机":
                    cat_word = "手机"
                elif tag == "平板电脑":
                    cat_word = "平板电脑"
                elif tag == "笔记本电脑":
                    cat_word = "笔记本"
                rewritten = f"{cat_word} {spec_attrs}" if cat_word else spec_attrs
                collected["query"] = rewritten
                logger.info(f"[CheckParams] 查询改写: {query[:30]!r} -> {rewritten!r}")

    missing = []
    for param in required_params:
        if param not in collected or not collected[param]:
            if param == "query":
                collected["query"] = query
            elif param == "order_id":
                extracted = _extract_order_id(query, state.get("messages", []))
                if not extracted and confirmation_source:
                    extracted = _extract_order_id(confirmation_source, state.get("messages", []))
                if extracted:
                    collected["order_id"] = extracted
                else:
                    missing.append(param)
            elif param == "after_sales_type":
                extracted = _extract_after_sales_type(query)
                if not extracted and confirmation_source:
                    extracted = _extract_after_sales_type(confirmation_source)
                if extracted:
                    collected["after_sales_type"] = extracted
                else:
                    missing.append(param)
            elif param == "reason":
                reason = _extract_reason(query)
                if not reason and confirmation_source:
                    reason = _extract_reason(confirmation_source)
                if reason:
                    collected["reason"] = reason
                else:
                    missing.append(param)
            elif param == "cart_item_id":
                extracted = _extract_cart_item_id(query, state.get("messages", []))
                if not extracted and confirmation_source:
                    extracted = _extract_cart_item_id(confirmation_source, state.get("messages", []))
                m_nth = re.search(r"第\s*(\d+)\s*个", query or "")
                listing = (state.get("cart_listing")
                           or _cart_listing_from_history(state.get("messages", []))
                           or [])
                if extracted and m_nth:
                    # "第N个"只有在存在清单参照时才能映射为真实条目 ID，
                    # 否则 N 只是序号，直接当 ID 用会改错商品
                    if listing and 1 <= int(m_nth.group(1)) <= len(listing):
                        extracted = str(listing[int(m_nth.group(1)) - 1])
                    else:
                        extracted = None
                if extracted:
                    collected["cart_item_id"] = extracted
                elif intent in ("cart_update", "cart_delete"):
                    # 写操作先查后改：自动查购物车定位用户提到的商品，
                    # 唯一命中直接填 ID；不唯一/未命中带清单反问，不让用户猜内部编号
                    res = _auto_resolve_cart_item(state)
                    if res["status"] == "resolved":
                        collected["cart_item_id"] = res["cart_item_id"]
                    elif res["status"] in ("ask", "empty"):
                        return {
                            "missing_params": [],
                            "required_params": collected,
                            "current_tool": None,
                            "final_answer": res["message"],
                            "cart_listing": state.get("cart_listing"),
                        }
                    else:
                        missing.append(param)
                else:
                    missing.append(param)
            elif param == "spu_id":
                extracted = _extract_spu_id(query, state.get("messages", []))
                if extracted:
                    collected["spu_id"] = extracted
                else:
                    resolved = _auto_resolve_spu(state) if intent == "review_query" else None
                    if resolved:
                        collected["spu_id"] = resolved
                    else:
                        missing.append(param)
            elif param == "sku_id":
                extracted = _extract_sku_id(query, state.get("messages", []))
                if extracted:
                    collected["sku_id"] = extracted
                elif intent == "cart_add":
                    # 自动解析：从完整历史中提取商品名+规格描述，调用 resolve_sku_tool
                    new_sku = _auto_resolve_sku(state)
                    if new_sku:
                        collected["sku_id"] = new_sku
                    else:
                        # 自动解析失败（规格不存在等），直接生成友好回答，不追问 SKU 编号
                        fail_msg = state.get("resolve_sku_message", "")
                        if fail_msg:
                            # 已有详细失败信息（来自 resolve_sku_tool），直接返回，
                            # current_tool 设为 None 避免 execute_tool 走不完整的加购流程
                            return {
                                "missing_params": [],
                                "required_params": collected,
                                "current_tool": None,
                                "final_answer": fail_msg,
                            }
                        # 兜底：真的无法解析
                        missing.append(param)
                else:
                    missing.append(param)
            else:
                missing.append(param)

    # cart_update 的可选参数 qty/checked 同样要从查询中提取：
    # required 循环只处理必选参数，漏提会让工具以 qty=None 调用 → 商城端空更新"成功"，
    # AI 却宣称已改数量（静默 no-op 谎报）
    if intent == "cart_update":
        if collected.get("qty") is None:
            q = _extract_qty(query)
            if q is not None:
                collected["qty"] = q
        if collected.get("checked") is None:
            c = _extract_checked(query)
            if c is not None:
                collected["checked"] = c
        if collected.get("qty") is None and collected.get("checked") is None:
            missing.append("qty")

    if not missing and intent in HIGH_RISK_WRITE_INTENTS and not _is_write_confirmed(query, intent):
        # 高危写操作统一二次确认：本次只返回确认提示，不执行工具
        return {
            "missing_params": [],
            "required_params": collected,
            "current_tool": tool_name,
            "confirmation_required": True,
            "pending_write": {"intent": intent, "params": dict(collected)},
        }

    return {
        "missing_params": missing,
        "required_params": collected,
        "current_tool": tool_name,
        "intent": "product_consult" if kb_override else intent,
        "kb_tags_filter": kb_tags_filter,
    }


def _extract_qty(query: str) -> int | None:
    """从用户消息中提取目标数量（"改成 3"、"调整为2件"、"数量 5"）。"""
    patterns = [
        r"(?:数量|件数)[^0-9]{0,6}?([0-9]+)",
        r"(?:改成?|改为|调整为|设为|设置成?|变成)\s*([0-9]+)",
        r"([0-9]+)\s*件",
    ]
    for pat in patterns:
        m = re.search(pat, query or "")
        if m:
            n = int(m.group(1))
            if 1 <= n <= 999:
                return n
    return None


def _extract_checked(query: str) -> int | None:
    """从用户消息中提取勾选状态（"取消勾选"→0，"勾选/选中"→1）。"""
    if re.search(r"取消勾选|取消选择|不勾选", query or ""):
        return 0
    if re.search(r"勾选|选中|打勾", query or ""):
        return 1
    return None


def _extract_order_id(query: str, messages: list) -> str | None:
    """从用户消息中提取订单号。"""
    import re
    pattern = r'(?:订单号|单号|order[ _-]?no?|ORDER|NO)[：: ]*([A-Za-z0-9]{6,})'
    m = re.search(pattern, query, re.IGNORECASE)
    if m:
        return m.group(1)
    # 短数字订单 ID（如“订单87”）：完整订单号已被上面的 6+ 位规则接住，
    # 这里只接受 1~9 位纯数字，避免把“订单满100减10”里的金额当成订单 ID。
    pattern_short = r'(?:订单号|订单|订单id|order[ _-]?id)[：: #]*([0-9]{1,9})(?![0-9])'
    m_short = re.search(pattern_short, query, re.IGNORECASE)
    if m_short:
        return m_short.group(1)
    pattern2 = r'\b([A-Z]{2,}\d{8,}|\d{10,20})\b'
    m2 = re.search(pattern2, query)
    if m2:
        return m2.group(1)
    for msg in reversed(messages[-6:]):
        if isinstance(msg, HumanMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            m = re.search(pattern, content, re.IGNORECASE)
            if m:
                return m.group(1)
    return None


def _extract_after_sales_type(query: str) -> str | None:
    """从用户问题中提取售后类型。"""
    q = query.lower()
    if "退款" in q or "退钱" in q or "refund" in q:
        return "refund"
    if "退货" in q or "退回" in q or "return" in q:
        return "return"
    if "换货" in q or "换一个" in q or "exchange" in q:
        return "exchange"
    # 仅提到「售后/维修/质量」时无法判断具体类型，返回 None 让 check_params 追问
    return None


def _extract_reason(query: str) -> str | None:
    """从用户问题中提取售后原因。"""
    if len(query) > 5 and ("质量" in query or "坏了" in query or "不行" in query
                          or "不合适" in query or "不想要" in query or "色差" in query):
        return query[:100]
    return None


def _cart_listing_from_history(messages: list) -> list[str]:
    """从最近一轮客服清单消息（"1. XX ×2（编号 56）…"）恢复购物车条目 ID 顺序。
    state["cart_listing"] 只活在单次图执行内，跨轮次要靠历史消息重建。"""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            content = msg.content if isinstance(msg.content, str) else ""
            if "编号" in content:
                ids = re.findall(r"编号[:：]?\s*(\d+)", content)
                if ids:
                    return ids
    return []


def _auto_resolve_cart_item(state: AgentState) -> dict:
    """写操作（改数量/删除）缺 cart_item_id 时先查购物车自动定位：
    用户提到的商品名唯一命中 -> 直接填充 ID；不唯一/未命中 -> 带清单反问；
    空车 -> 友好告知。避免反问用户不可能知道的内部编号。

    Returns:
        {"status": "resolved"|"ask"|"empty"|"error", "cart_item_id"?, "message"?}
        ask/empty 时已把清单顺序写入 state["cart_listing"]（供"第N个"回指映射）。
    """
    import difflib

    query = _get_last_user_query(state)
    try:
        result = query_cart_tool.invoke({"mall_token": state.get("mall_token")})
    except Exception as e:
        logger.warning(f"[auto_resolve_cart] 查询购物车失败: {e}")
        return {"status": "error", "message": ""}
    if not result.get("success"):
        return {"status": "error", "message": ""}
    items = result.get("data") or []
    state["cart_listing"] = [str(it.get("id")) for it in items]
    if not items:
        return {"status": "empty",
                "message": "您的购物车现在是空的，没有可修改的商品哦～要不先逛逛，看点什么？"}

    matched = []
    for it in items:
        name = (it.get("spu_name") or "").strip()
        if not name:
            continue
        specs = (it.get("sku_specs") or "").strip()
        full = f"{name} {specs}".strip()
        core = re.sub(r"^(星耀|清逸|逸彩|极净|御风|遥看|苍穹|玉米|小米)\s*", "", name)
        hit = False
        if core:
            # 名称去品牌后的核心前段出现在 query 中即认为用户指的是它
            probe = core[:max(4, int(len(core) * 0.6))]
            if probe and probe.lower() in query.lower():
                hit = True
        if not hit and difflib.SequenceMatcher(None, query.lower(), full.lower()).ratio() >= 0.4:
            hit = True
        if hit:
            matched.append(it)

    if len(matched) == 1:
        it = matched[0]
        return {"status": "resolved", "cart_item_id": str(it.get("id")),
                "item_name": it.get("spu_name")}

    lines = []
    for i, it in enumerate(items, 1):
        spec = f"（{it.get('sku_specs')}）" if it.get("sku_specs") else ""
        lines.append(f"{i}. {it.get('spu_name')}{spec} ×{it.get('qty', 1)}（编号 {it.get('id')}）")
    listing_text = "\n".join(lines)
    if len(matched) > 1:
        message = (f"您提到的商品在购物车里有多件匹配，请确认要操作哪一件：\n"
                   f"{listing_text}\n回复编号或\"第N个\"就可以啦～")
    else:
        message = (f"好的～您的购物车里有这些商品：\n{listing_text}\n"
                   f"请问要修改哪一件呢？回复编号或\"第N个\"就行～")
    return {"status": "ask", "message": message}


def _resolve_pronoun(query: str, history_text: str) -> str:
    """指代消解：结合对话历史把"它/他/她/该款"等回指词改写为具体实体。
    带三层缓存（与意图识别同机制，key 含历史 hash）；失败或不确定时原样返回。"""
    def _produce() -> str:
        llm = get_langchain_chat()
        prompt = CONTEXT_REWRITE_PROMPT.format(history=history_text, query=query)
        resp = llm.invoke([SystemMessage(content="你是严格的查询改写助手。"),
                           HumanMessage(content=prompt)])
        out = (resp.content if hasattr(resp, "content") else str(resp)).strip()
        # 剥掉可能的代码块包裹
        if out.startswith("```"):
            out = out[3:]
            if out.lstrip().startswith("json"):
                out = out.lstrip()[4:]
            out = out.strip()
        return out.strip()

    try:
        from app.rag.llm_cache import _sha256
        ctx_hash = _sha256(history_text)
        cached = get_cache_sync(
            query=query,
            model=settings.LLM_MODEL_NAME,
            temperature=settings.LLM_TEMPERATURE,
            system_prompt_hash=_prompt_hash("REWRITE_PROMPT_HASH"),
            context_hash=ctx_hash,
            cache_type="rewrite",
        )
        if cached:
            out = cached.get("answer") if isinstance(cached, dict) else cached
            return (out or query).strip() or query

        result = single_flight_sync(f"llm:sf:rewrite|{ctx_hash}|{query}", _produce)
        result = (result or "").strip()
        if result and result != query:
            try:
                put_cache_sync(
                    query=query,
                    model=settings.LLM_MODEL_NAME,
                    temperature=settings.LLM_TEMPERATURE,
                    system_prompt_hash=_prompt_hash("REWRITE_PROMPT_HASH"),
                    context_hash=ctx_hash,
                    answer=result,
                    sources=[],
                    intent=None,
                    tokens_used=0,
                    cache_type="rewrite",
                )
            except Exception:
                pass
        # 改写结果为空/未变化时用原查询，绝不猜
        return result if result else query
    except Exception as e:
        logger.warning(f"指代消解失败，用原查询: {e}")
        return query


def _extract_cart_item_id(query: str, messages: list) -> str | None:
    """从用户消息中提取购物车商品ID。"""
    import re
    # 匹配 "第N个" 或 "商品ID: N" 或纯数字ID
    patterns = [
        r'第\s*(\d+)\s*个',
        r'(?:购物车)?(?:商品)?ID[：: ]*(\d+)',
        r'编号[：: ]*(\d+)',
    ]
    for pat in patterns:
        m = re.search(pat, query)
        if m:
            return m.group(1)
    return None


def _auto_resolve_sku(state: AgentState) -> str | None:
    """当用户通过自然语言描述商品（如"星耀 X100 Pro Max的16+512版本"）时，
    自动搜索商品、匹配规格，返回 sku_id。

    使用**最新**用户消息（而非最长消息），确保处理当前请求而非历史消息。

    Returns:
        sku_id 字符串 或 None（解析失败）
    失败时，将失败原因写入 state["resolve_sku_message"]，供后续节点使用。
    """
    messages = state.get("messages", [])
    mall_token = state.get("mall_token")

    # 使用最新一条用户消息（get_last_user_query 的逻辑）
    first_user_query = ""
    for msg in reversed(messages):
        if isinstance(msg, HumanMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            first_user_query = content
            break

    if not first_user_query:
        return None

    # 去掉常见的意图前缀，提取核心商品描述
    clean = first_user_query
    for prefix in ["帮我把", "把", "我想把", "请把", "给我把"]:
        if clean.startswith(prefix):
            clean = clean[len(prefix):]
            break

    # 去掉常见的后缀
    for suffix in ["加入购物车", "加入我的购物车", "添加到购物车", "加购物车", "加一下购物车",
                   "添加到我的购物车"]:
        if clean.endswith(suffix):
            clean = clean[:-len(suffix)].rstrip()
            break

    # 提取"的版本"/"的"之后的部分作为规格关键词
    spec_keywords = ""
    for sep in ["的版本", "版本", "的"]:
        idx = clean.rfind(sep)
        if idx > 0:
            spec_keywords = clean[idx + len(sep):].strip()
            clean = clean[:idx].strip()
            # 如果 spec_keywords 为空（如"的版本"后没东西），
            # 继续用剩余的 clean 再找一次"的"提取规格
            if not spec_keywords and sep != "的":
                continue
            break

    if not clean or len(clean) < 2:
        return None

    # 组合规格描述：显式规格 + 原始 query 中提取的模式
    spec_desc = spec_keywords or None
    if not spec_desc:
        from app.agent.tools.resolve_sku_tool import _extract_spec_pattern
        spec_desc = _extract_spec_pattern(first_user_query)

    logger.info(f"[auto_resolve_sku] query='{first_user_query[:50]}...' product='{clean}' spec='{spec_desc}'")

    try:
        result = resolve_sku_tool.invoke({
            "product_name": clean,
            "spec_description": spec_desc,
            "mall_token": mall_token,
        })
        if result.get("success") and result.get("sku_id"):
            sku_id = result.get("sku_id")
            logger.info(f"[auto_resolve_sku] SUCCESS sku_id={sku_id} spu={result.get('spu_name')} reason={result.get('match_reason')}")
            return str(sku_id)
        else:
            failure_msg = result.get("message", "规格匹配失败")
            logger.info(f"[auto_resolve_sku] FAILED: {failure_msg}")
            # 透传失败消息给下游节点
            state["resolve_sku_message"] = failure_msg
            state["resolve_sku_failed_spec"] = spec_desc or "未知规格"
            return None
    except Exception as e:
        err_msg = f"SKU 解析异常: {e}"
        logger.warning(f"[auto_resolve_sku] {err_msg}")
        state["resolve_sku_message"] = err_msg
        return None


def _extract_spu_id(query: str, messages: list) -> str | None:
    """从用户消息/追问回答中提取 SPU 编号。"""
    import re
    for pattern in (
        r'SPU\s*(?:编号|ID|id)?[：: #]*(\d+)',
        r'商品\s*(?:ID|编号|号)[：: #]*(\d+)',
    ):
        m = re.search(pattern, query or "", re.IGNORECASE)
        if m:
            return m.group(1)
    if re.fullmatch(r'\s*\d{1,12}\s*', query or ""):
        for msg in reversed(messages[-4:]):
            if isinstance(msg, AIMessage):
                content = msg.content if isinstance(msg.content, str) else str(msg.content)
                if "SPU" in content or "商品编号" in content:
                    return query.strip()
                return None
    return None


def _auto_resolve_spu(state: AgentState) -> str | None:
    """评价查询缺 SPU 时，用商品搜索把商品名解析为唯一 SPU；不唯一则返回 None 触发追问。"""
    import re
    query = _get_last_user_query(state)
    if not query:
        return None
    cleaned = re.sub(
        r"(帮我|请|查询|查一下|看看|看一下|评价|评论|口碑|怎么样|好不好|如何|这款|那款|这个|那个|的)",
        " ", query,
    ).strip()
    if len(cleaned) < 2:
        return None
    try:
        result = product_search_tool.invoke({
            "query": cleaned,
            "page": 1,
            "page_size": 5,
            "mall_token": state.get("mall_token"),
            "user_id": state.get("user_id"),
        })
    except Exception as e:
        logger.warning(f"[auto_resolve_spu] 商品搜索失败: {e}")
        return None
    if not result or not result.get("success"):
        return None
    data = result.get("data") or []
    if isinstance(data, dict):
        data = data.get("records") or data.get("list") or []
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        return None
    spu_id = data[0].get("spu_id") or data[0].get("id")
    return str(spu_id) if spu_id else None


def _extract_sku_id(query: str, messages: list) -> str | None:
    """从用户消息中提取 SKU 编号。

    支持以下场景：
    1. 显式表达：'SKU 编号 12' / 'sku_id=12' / '第 12 个' / '编号 12'
    2. 隐式回答：上一条客服消息询问了 SKU 编号，而用户用纯数字回答（"2"/"12"），
       此时数字即视为 SKU 编号
    """
    import re

    # 1) 显式匹配
    explicit_patterns = [
        r'SKU\s*(?:编号|ID|id)[：: =]*\s*(\d+)',
        r'sku[_-]?id[：: =]*\s*(\d+)',
        r'(?:SKU|sku)\s*[：: ]*\s*(\d+)',
        r'第\s*(\d+)\s*个(?:SKU|sku)?',
        r'编号[：: ]*(\d+)',
    ]
    for pat in explicit_patterns:
        m = re.search(pat, query, re.IGNORECASE)
        if m:
            return m.group(1)

    # 2) 隐式回答：纯数字 + 上一轮客服在追问 SKU
    if re.fullmatch(r'\s*\d{1,12}\s*', query):
        # 查找最近一条客服消息
        for msg in reversed(messages[-4:]):
            if isinstance(msg, AIMessage):
                content = msg.content if isinstance(msg.content, str) else str(msg.content)
                if "SKU" in content or "sku" in content or "规格编号" in content:
                    return query.strip()
                # 客服消息中没有 SKU 相关字样，停止查找
                return None
    return None


def ask_params_node(state: AgentState) -> Dict[str, Any]:
    """缺参追问节点：生成追问话术；高危写操作在这里生成二次确认提示。"""
    if state.get("confirmation_required"):
        pending = state.get("pending_write") or {}
        return {
            "final_answer": _write_confirmation_text(pending),
            "suggestions": _write_confirmation_suggestions(pending),
            "confirmation_required": False,
            "current_tool": None,
            "missing_params": [],
        }
    intent = state.get("intent", "other")
    missing = state.get("missing_params", [])
    if not missing:
        return {"final_answer": ""}

    intent_desc = INTENT_DESC_MAP.get(intent, "办理业务")
    missing_desc = []
    for p in missing:
        if p == "order_id":
            missing_desc.append("订单号")
        elif p == "after_sales_type":
            missing_desc.append("售后类型（退款/退货/换货）")
        elif p == "reason":
            missing_desc.append("售后原因")
        elif p == "query":
            missing_desc.append("查询内容")
        elif p == "spu_id":
            missing_desc.append("商品编号（可在商品详情页查看，或直接告诉我商品名）")
        elif p == "cart_item_id":
            missing_desc.append("购物车商品编号（先查看购物车获取编号）")
        elif p == "qty":
            missing_desc.append("要修改成几件，或者是否勾选/取消勾选")
        else:
            missing_desc.append(p)

    history_lines = []
    for msg in state.get("messages", [])[-6:]:
        if isinstance(msg, HumanMessage):
            history_lines.append(f"用户: {msg.content}")
        elif isinstance(msg, AIMessage):
            history_lines.append(f"客服: {msg.content}")
    history_text = "\n".join(history_lines) if history_lines else "（无历史对话）"

    llm = get_langchain_chat()
    prompt = PARAM_MISSING_PROMPT.format(
        intent_description=intent_desc,
        missing_params="、".join(missing_desc),
        history=history_text,
    )

    try:
        resp = llm.invoke([HumanMessage(content=prompt)])
        question = resp.content if hasattr(resp, "content") else str(resp)
        return {"final_answer": str(question).strip()}
    except Exception as e:
        logger.warning(f"生成追问失败: {e}")
        first_param = missing_desc[0] if missing_desc else "信息"
        return {"final_answer": f"请问您的{first_param}是什么？"}


def tool_execution_node(state: AgentState) -> Dict[str, Any]:
    """工具执行节点：先推送工具事件，再执行实际工具。"""
    tool_name = state.get("current_tool")
    params = state.get("required_params", {})
    if tool_name:
        _emit_agent_event({
            "type": "intent",
            "intent": state.get("intent", "other"),
            "confidence": state.get("intent_confidence", 0),
        })
        _emit_agent_event({"type": "tool_call", "tool": tool_name, "params": params})

    result = _tool_execution_impl(state)

    if tool_name:
        tr = result.get("tool_results", {}) if isinstance(result, dict) else {}
        _emit_agent_event({
            "type": "tool_result",
            "tool": tool_name,
            "success": bool(tr.get("success", False)),
            "message": tr.get("message", ""),
        })
    return result


def _tool_execution_impl(state: AgentState) -> Dict[str, Any]:
    """工具执行实际逻辑：调用对应的工具。"""
    tool_name = state.get("current_tool")
    params = state.get("required_params", {})
    user_id = state.get("user_id")
    mall_token = state.get("mall_token")

    if not tool_name:
        return {"tool_results": {"success": False, "message": "未指定工具"}}

    try:
        if tool_name == "kb_search":
            query = params.get("query", "")
            top_k = params.get("top_k")
            tags_filter = params.get("tags_filter") or state.get("kb_tags_filter")

            # 规格比较覆盖：走关键词匹配而非向量搜索，确保每款产品都有 spec
            is_spec_override = top_k and top_k >= 20  # check_params 覆盖时设置 top_k=20
            if is_spec_override:
                original_query = params.get("original_query", query)
                spec_attrs = _extract_spec_attrs(original_query)
                if spec_attrs and tags_filter:
                    spec_kw = spec_attrs.split()
                    logger.info(f"[ExecuteTool] 规格比较: tags={tags_filter}, keywords={spec_kw}")
                    result = kb_spec_compare(
                        query=query, tags_filter=tags_filter,
                        spec_keywords=spec_kw, per_product=3,
                    )
                elif tags_filter:
                    # 枚举/全量统计模式：有品类标签但无 spec 关键词，取全部品类文档
                    broad_kw = ["##", "|", "# ", "核心参数", "电池", "快充", "W", "处理器", "屏幕", "产品参数", "规格"]
                    logger.info(f"[ExecuteTool] 枚举/全量统计: tags={tags_filter}")
                    result = kb_spec_compare(
                        query=query, tags_filter=tags_filter,
                        spec_keywords=broad_kw, per_product=1,
                    )
                else:
                    # 单产品查属性：无品类标签，但 query 含产品名，用向量搜索 + 大 top_k
                    logger.info(f"[ExecuteTool] 单产品属性查询（向量搜索，top_k=20）: query={query[:40]!r}")
                    result = kb_search_tool.invoke({"query": query, "top_k": 20})
            else:
                invoke_args = {"query": query}
                if top_k:
                    invoke_args["top_k"] = top_k
                if tags_filter:
                    invoke_args["tags_filter"] = tags_filter
                logger.info(f"[ExecuteTool] kb_search: query={query[:40]!r} top_k={top_k} tags_filter={tags_filter}")
                result = kb_search_tool.invoke(invoke_args)
            sources = result.get("sources", []) if isinstance(result, dict) else []
            logger.info(f"[ExecuteTool] kb_search 返回 {len(sources)} 条结果")
            return {
                "tool_results": result,
                "sources": sources,
            }

        elif tool_name == "query_order":
            result = query_order_tool.invoke({
                "order_id": params.get("order_id"),
                "status": params.get("status"),
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "apply_after_sales":
            result = apply_after_sales_tool.invoke({
                "order_id": params.get("order_id", ""),
                "after_sales_type": params.get("after_sales_type", ""),
                "reason": params.get("reason", ""),
                "sku_id": params.get("sku_id"),
                "description": params.get("description", ""),
                "contact_phone": params.get("contact_phone", ""),
                "mall_token": mall_token,
            })
            return {"tool_results": result}

        elif tool_name == "query_cart":
            result = query_cart_tool.invoke({
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "clear_cart":
            result = clear_cart_tool.invoke({
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "delete_cart_item":
            result = delete_cart_item_tool.invoke({
                "cart_item_id": params.get("cart_item_id", ""),
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "update_cart_item":
            result = update_cart_item_tool.invoke({
                "cart_item_id": params.get("cart_item_id", ""),
                "qty": params.get("qty"),
                "checked": params.get("checked"),
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "cancel_order":
            result = cancel_order_tool.invoke({
                "order_id": params.get("order_id", ""),
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "confirm_receipt":
            result = confirm_receipt_tool.invoke({
                "order_id": params.get("order_id", ""),
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "query_favorite":
            result = query_favorite_tool.invoke({
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "add_to_cart":
            result = add_to_cart_tool.invoke({
                "sku_id": params.get("sku_id", ""),
                "qty": params.get("qty", 1),
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "query_wallet":
            result = query_wallet_tool.invoke({
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        elif tool_name == "product_search":
            result = product_search_tool.invoke({
                "query": params.get("query", ""),
                "page": params.get("page", 1),
                "page_size": params.get("page_size", 10),
                "category": params.get("category"),
                "mall_token": mall_token,
                "user_id": user_id,
            })
            sources = result.get("data", []) if isinstance(result, dict) else []

            # 智能补充：商品搜索/比较时，从知识库补充规格参数（充电功率、电池等）
            kb_specs = None
            query_text = params.get("query", "")
            # 判断是否涉及规格比较的关键词
            spec_keywords = [
                "充电", "电池", "续航", "功率", "瓦", "W",
                "屏幕", "拍照", "像素", "内存", "存储", "处理器", "芯片",
                "最快", "最高", "最大", "最好", "最强", "哪款", "比较", "对比",
            ]
            if result.get("success") and result.get("data") and any(kw in query_text for kw in spec_keywords):
                try:
                    product_names = [item.get("name", "") for item in result.get("data", []) if item.get("name")][:6]

                    # 优化（原方案 1/2/3 逐商品 hybrid_retrieve 最多 13 次向量检索）：
                    # 改为一次全量拉取知识库文档 + 按商品名分组打分，0 次向量搜索。
                    # 打分关键词：优先用问题中提取的规格属性（如"充电功率 有线快充"），
                    # 其次用问题命中的 spec_keywords，都没有则用通用充电词表兜底。
                    spec_attrs = _extract_spec_attrs(query_text)
                    score_keywords = (
                        spec_attrs.split()
                        or [kw for kw in spec_keywords if kw in query_text]
                        or ["充电", "快充", "电池", "容量"]
                    )
                    kb_res = kb_specs_for_products(query_text, product_names, score_keywords)
                    kb_specs = kb_res.get("sources") or []
                    if kb_specs:
                        logger.info(
                            f"[product_search+KB] 单次全量检索为 {len(product_names)} 款商品补充 "
                            f"{len(kb_specs)} 条规格参数片段, 命中商品={kb_res.get('matched')}"
                        )
                except Exception as e:
                    logger.warning(f"[product_search+KB] 知识库补充失败: {e}")

            result["kb_specs"] = kb_specs
            return {
                "tool_results": result,
                "sources": sources,
            }

        elif tool_name == "query_reviews":
            result = query_reviews_tool.invoke({
                "spu_id": params.get("spu_id", ""),
                "page": params.get("page", 1),
                "page_size": params.get("page_size", 10),
                "mall_token": mall_token,
                "user_id": user_id,
            })
            return {"tool_results": result}

        else:
            return {"tool_results": {"success": False, "message": f"未知工具: {tool_name}"}}

    except Exception as e:
        logger.error(f"工具执行异常 {tool_name}: {e}")
        return {"tool_results": {"success": False, "message": f"工具执行失败: {str(e)}"}}


def _evidence_keys(tool_result: dict) -> List[str]:
    """证据内容的稳定指纹：忽略分数、顺序、问句和提示文本，覆盖完整工具结果。"""
    if not isinstance(tool_result, dict) or not tool_result:
        return []

    def normalize(value, root=False):
        if isinstance(value, dict):
            # 来源条目里的 id 是展示序号（随召回顺序变化），不是证据内容；
            # 商品数据的 id 是 SPU 主键，仍保留在指纹里。
            is_source = "content" in value and ("doc_name" in value or "chunk_index" in value)
            return {k: normalize(v) for k, v in value.items()
                    if k != "score"
                    and not (root and k in ("query", "message"))
                    and not (is_source and k == "id")}
        if isinstance(value, list):
            items = [normalize(item) for item in value]
            return sorted(items, key=lambda item: json.dumps(
                item, sort_keys=True, ensure_ascii=False, default=str))
        return value

    canonical = json.dumps(normalize(tool_result, root=True), sort_keys=True,
                           ensure_ascii=False, default=str)
    return [hashlib.sha256(canonical.encode()).hexdigest()]


def _extract_product_ids(tool_result: dict) -> List[int]:
    """从工具结果中提取商品 ID 列表（用于缓存精准失效）。"""
    ids = []
    try:
        data = tool_result.get("data", {})
        if isinstance(data, dict):
            items = data.get("records", data.get("list", []))
            if isinstance(items, list):
                for item in items:
                    if isinstance(item, dict):
                        for key in ("spu_id", "id", "sku_id"):
                            if key in item:
                                ids.append(int(item[key]))
                                break
        # 知识库搜索结果
        sources = tool_result.get("sources", [])
        for s in sources:
            if isinstance(s, dict) and "spu_id" in s:
                ids.append(int(s["spu_id"]))
    except Exception:
        pass
    return list(set(ids)) if ids else None


def _has_usable_evidence(tool_name: Optional[str], tool_result: Any) -> bool:
    """回答缓存是否具备可复用证据：空搜索结果不读也不写，避免负向缓存。"""
    if not isinstance(tool_result, dict):
        return True
    if tool_name == "kb_search":
        return bool(tool_result.get("sources"))
    if tool_name == "product_search":
        return bool(tool_result.get("data"))
    return True


def generate_answer_node(state: AgentState) -> Dict[str, Any]:
    """回答生成节点：根据工具结果生成最终回答。"""
    intent = state.get("intent", "other")
    tool_result = state.get("tool_results", {})
    query = _get_last_user_query(state)

    # 如果已有预生成的 final_answer（如 check_params 因 SKU 解析失败直接返回的），直接使用
    preset_answer = state.get("final_answer", "")
    if preset_answer and not state.get("current_tool"):
        return {"final_answer": preset_answer}

    # === FAQ 缓存旁路（仅 KB 静态知识类回答） ===
    # 白名单：product_consult + kb_search 工具成功——kb_search 返回的是知识库文档
    # （静态规格/政策），不含价格库存等实时数据，缓存安全；product_search 等
    # 实时工具结果绝不走此旁路。命中直接返回，跳过 LLM 调用。
    # 短追问（"那电池呢"）跳过：脱离上下文的裸 query 做向量匹配容易误命中。
    # KB 文档变更时 kb_service._clear_query_cache() 会清空缓存，失效链路现成。
    if (intent == "product_consult"
            and state.get("current_tool") == "kb_search"
            and tool_result.get("success")
            and len(query.strip()) > 6):
        try:
            faq_hit = get_query_cache().get(query)
            if faq_hit:
                faq_answer, faq_sources = faq_hit
                logger.info(f"[FAQ] Agent 旁路命中  query={query[:30]}...")
                return {
                    "final_answer": faq_answer,
                    "stream_chunks": [faq_answer],
                    "sources": faq_sources,
                    # 命中也要记账，否则报表缓存命中率被低估
                    "from_cache": True,
                    "cache_source": "faq",
                    # FAQ 旁路不额外调 LLM，追问建议走意图模板兜底
                    "suggestions": rule_suggestions("product_consult"),
                }
        except Exception as e:  # noqa
            logger.warning(f"[FAQ] Agent 旁路查询异常: {e}")

    if intent == "small_talk":
        return _handle_small_talk(state)

    if intent == "other":
        # fallback 路由：无法用确定性流程识别的复杂/组合问题，打标记后由主图的
        # react_subgraph 执行（见 graph.py 的 generate_answer 条件边）。
        # 开关关闭时不再进入 ReAct，直接返回可解释的降级提示。
        if not settings.AGENT_ENABLED:
            fallback = "智能体模式已关闭，暂时无法处理这类复杂问题。您可以换个说法，或直接使用商品搜索/订单页面。"
            return {"final_answer": fallback, "sources": [], "stream_chunks": [fallback]}
        return {"uses_react": True}

    # === LLM 缓存：答案生成 ===
    context_hash = hashlib.sha256(
        json.dumps(tool_result, sort_keys=True, ensure_ascii=False, default=str).encode()
    ).hexdigest()
    evidence_keys = _evidence_keys(tool_result)
    # 空搜索结果没有可复用证据：不读答案层缓存，避免命中历史“查无结果”的负向回答
    has_evidence = _has_usable_evidence(state.get("current_tool"), tool_result)
    cached = get_cache_sync(
        query=query,
        model=settings.LLM_MODEL_NAME,
        temperature=settings.LLM_TEMPERATURE,
        system_prompt_hash=_prompt_hash("AGENT_PROMPT_HASH"),
        context_hash=context_hash,
        cache_type="answer",
        context_keys=evidence_keys,
    ) if has_evidence else None
    if cached:
        logger.info(f"[Agent] cache HIT  query={query[:30]}...  intent={intent}")
        return {
            "final_answer": cached["answer"],
            "stream_chunks": list(cached["answer"]),
            "from_cache": True,
            "cache_source": "llm",
            "sources": cached.get("sources", []),
            # 老缓存条目无 suggestions 字段 → 退回意图模板
            "suggestions": cached.get("suggestions") or rule_suggestions(intent),
        }

    def _produce_answer():
        llm = get_langchain_chat()

        context = _build_tool_context(tool_result, intent)

        sys_msg = SystemMessage(content=AGENT_SYSTEM_PROMPT)
        # 根据不同意图定制回答提示
        extra_hints = ""
        if intent == "product_consult":
            extra_hints = (
                "- 当问题问「某款产品是否支持某功能 / 某款是哪款」时，必须先在工具结果中定位该产品名称的所有片段，"
                "逐项核对规格、续航、连接等章节；只要任一片段明确写了该功能或数值，就必须据此回答，"
                "**禁止**在来源已包含该参数时回答「资料中没有 / 无法确认」。\n"
                "- 只有所有包含该产品名称的片段都没有该属性时，才可以写「暂无 / 无法确认」，并简要说明已核对的范围。\n"
            )
        elif intent == "product_search":
            extra_hints = (
                "- 如果工具结果中包含「知识库中相关商品的规格参数」，务必结合这些数据回答比较/筛选/推荐类问题\n"
                "- 比较时用表格或列表展示各款商品的关键差异，重点突出用户关心的维度\n"
            )

        # 防幻觉：商品名称必须严格使用工具返回的真实名称
        anti_hallucination = (
            "【防幻觉强约束 — 违反任何一条都是严重错误】\n"
            "- 回答中所有数字（功率、容量、价格、尺寸等）必须**严格等于**工具返回的数值，不得修改哪怕 1 个数字\n"
            "- 如果用户问「有没有 200W 快充」但工具返回的数据里没有任何产品标注 200W，只能回答「没有，最高 XXW」\n"
            "- 商品名称必须与工具返回 100% 一致，禁止近音字替换\n"
            "- 不存在的数据写「暂无」，禁止编造\n"
        )

        # 硬数据校验：如果用户问的规格数值在上下文中不存在，直接注入警告
        import re as _re
        user_nums = set()
        for m in _re.finditer(r'(\d+)\s*W', query):
            user_nums.add(int(m.group(1)))
        if user_nums:
            # 搜索整个上下文（不是只搜 sources 的 content，也搜 product_count/product_names 等元信息）
            context_str = context + " " + str(tool_result.get("product_names", []))
            context_nums = set(int(n) for n in _re.findall(r'(\d+)\s*W', context_str))
            missing_nums = user_nums - context_nums
            if missing_nums:
                context = (
                    f"⚠️ 注意：以下数据中**没有任何产品标注 {', '.join(f'{n}W' for n in sorted(missing_nums))} 快充**。"
                    f"如果你在数据中确实没有找到该规格，请如实告知用户，不要编造。\n\n{context}"
                )

        user_msg = HumanMessage(content=f"""用户问题：{query}

工具返回结果：
{context}

请根据工具返回的结果，用友好、专业的语气回答用户的问题。
- 回答要简洁明了，重点突出
- 适当使用 Markdown 格式（列表、加粗、表格）
- 有数据的地方用数据说话
- **绝不要**在回复中暴露任何技术错误信息、英文异常、Python traceback 或"工具调用失败"等字样
- 如果操作失败，只告诉用户"暂时无法完成，请确认商品名称和型号是否正确"，**不要输出任何技术术语**
- 涉及订单号等信息，提醒用户注意保管
{extra_hints}
{anti_hallucination}""")

        try:
            sources = state.get("sources") or []
            if sources:
                _emit_agent_event({"type": "sources", "data": sources})

            answer_chunks = []
            for chunk in llm.stream([sys_msg, user_msg]):
                txt = chunk.content if hasattr(chunk, "content") else str(chunk)
                if txt:
                    answer_chunks.append(str(txt))
                    # 实时推送真实 token，而不是等整段生成完再切块
                    _emit_agent_event({"type": "token", "content": str(txt)})

            full_answer = "".join(answer_chunks)

            # === FAQ 缓存写入（与上方旁路读取同一白名单） ===
            # 只收 KB 静态知识类回答：工具成功 + 有 sources + 回答非空。
            # 注意：读取侧有 len(query) > 6 的短追问跳过规则，写入侧必须一致，
            # 否则短追问会被写入却永远读不到，白白浪费一次 embedding。
            if (intent == "product_consult"
                    and state.get("current_tool") == "kb_search"
                    and tool_result.get("success")
                    and len(query.strip()) > 6):
                faq_sources = state.get("sources") or []
                if faq_sources and full_answer:
                    try:
                        get_query_cache().put(query, full_answer, faq_sources)
                    except Exception as e:  # noqa
                        logger.warning(f"[FAQ] Agent 侧写入失败: {e}")

            # === 生成推荐追问（LLM 为主 + 意图模板兜底，失败静默降级） ===
            # 放在缓存写入之前，让建议随答案一起进三层缓存；
            # 此时回答 token 已全部下发，仅 done 事件晚约 1s，用户无感。
            suggestions = gen_suggestions_sync(query, full_answer, intent)

            # === 异步写入缓存 ===
            # 防缓存污染：kb_search 空 sources、product_search 空 data 都不写。
            # 空结果上下文的答案（如"没查到 XX"）一旦入缓存，后续同问即使
            # 检索已恢复也会被 best_score=1.0 命中，持续返回过期错误答案。
            allow_cache = has_evidence
            if allow_cache:
                try:
                    # 提取商品 ID
                    product_ids = _extract_product_ids(tool_result)
                    put_cache_sync(
                        query=query,
                        model=settings.LLM_MODEL_NAME,
                        temperature=settings.LLM_TEMPERATURE,
                        system_prompt_hash=_prompt_hash("AGENT_PROMPT_HASH"),
                        context_hash=context_hash,
                        answer=full_answer,
                        sources=state.get("sources", []),
                        intent=intent,
                        tokens_used=len(full_answer),
                        product_ids=product_ids,
                        cache_type="answer",
                        suggestions=suggestions,
                        context_keys=evidence_keys,
                    )
                except Exception:
                    pass

            return {
                "final_answer": full_answer,
                "stream_chunks": answer_chunks,
                "suggestions": suggestions,
            }
        except Exception as e:
            logger.error(f"生成回答失败: {e}")
            return {"final_answer": "抱歉，系统暂时无法处理您的请求，请稍后重试。"}

    # 缓存击穿防护：并发相同 query+context 的 miss 只触发一次 LLM，其余复用其结果。
    # 流式请求必须由自己执行 producer，否则 follower 拿不到 leader 线程里的 token 事件。
    if _AGENT_EVENT_EMITTER.get() is not None:
        return _produce_answer()
    return single_flight_sync(
        f"llm:sf:answer|{query}|{context_hash}|{intent}",
        _produce_answer,
    )


def _handle_small_talk(state: AgentState) -> Dict[str, Any]:
    """处理闲聊。"""
    query = _get_last_user_query(state)
    llm = get_langchain_chat()
    try:
        resp = llm.invoke([
            SystemMessage(content="你是一个友好的电商客服。用户和你闲聊时，请用亲切、简洁的语气回应，然后引导用户说出具体的需求，比如'请问有什么可以帮您的吗？'"),
            HumanMessage(content=query),
        ])
        answer = resp.content if hasattr(resp, "content") else str(resp)
        return {
            "final_answer": str(answer),
            # 闲聊不额外调 LLM 生成建议，走通用模板池
            "suggestions": rule_suggestions("small_talk"),
        }
    except Exception:
        return {
            "final_answer": "您好！请问有什么可以帮您的吗？",
            "suggestions": rule_suggestions("small_talk"),
        }


def _sanitize_error_message(raw_msg: str) -> str:
    """清洗技术错误信息，去掉 Python 异常和英文提示，转为用户友好的中文描述。"""
    import re

    msg = raw_msg or ""

    # 1. 去掉常见 Python 异常堆栈
    msg = re.sub(r'invalid literal for int\(\) with base 10[^:]*:?\s*[\'"]?[^\'"]*[\'"]?',
                 "数据类型错误", msg)
    msg = re.sub(r"unsupported operand type\(s\)[^:]*:?\s*'[^']*'\s*(and|&)\s*'[^']*'",
                 "参数类型不匹配", msg)
    msg = re.sub(r"KeyError:\s*'[^']*'", "数据字段缺失", msg)
    msg = re.sub(r"ValueError[:\s]*[^,\.]*", "数据格式错误", msg)
    msg = re.sub(r"TypeError[:\s]*[^,\.]*", "参数类型不匹配", msg)
    msg = re.sub(r"AttributeError[:\s]*[^,\.]*", "数据字段缺失", msg)
    msg = re.sub(r"ConnectionError[^,\.]*", "网络连接失败", msg)
    msg = re.sub(r"TimeoutError[^,\.]*", "请求超时", msg)
    msg = re.sub(r"HTTP\s*\d{3}[:\s]*[^,\.]*", "商城服务异常", msg)
    msg = re.sub(r"工具执行失败[:\s]*", "", msg)

    # 2. 去掉残存的英文和路径信息
    msg = re.sub(r"'[a-z_]+\.[a-z_]+'", "", msg)
    msg = re.sub(r"in\s+\w+\.py", "", msg).strip()

    # 3. 兜底：如果清洗后仍然很长或全是英文，给一个通用提示
    if not msg or len(msg) > 200:
        msg = "系统暂时无法处理您的请求"

    # 4. 美化
    msg = msg.strip().rstrip(".。")
    return msg if msg else "系统暂时无法处理您的请求"


# 方案B：传给答案 LLM 的 KB 上下文精简预算（降低上下文体积→加快生成、省 token）
_KB_CTX_MAX_SOURCES = 10   # 最多进入 prompt 的 source 条数
_KB_CTX_MAX_PER_DOC = 2    # 每个商品最多保留的 chunk 条数
_KB_CTX_MAX_CHARS = 500    # 每条 content 最多保留的字符数


def _trim_kb_sources(sources: list, product_names: list | None = None) -> list:
    """精简知识库来源：相关度降序、每商品限量、单条截断，控制答案 LLM 的上下文体积。

    如果工具返回了 product_names，先保证每个商品至少有一条来源进入上下文。
    否则高相关度的热门机型可能挤掉用户真正问的那款（C03：Flip 的充电片段排在第 11 位，
    原来 top10 截断会把它丢掉，导致模型回答“资料里没有”）。
    """
    ordered = sorted(sources, key=lambda x: x.get("score", 0), reverse=True)
    picked: list = []
    picked_ids: set = set()
    seen: dict = {}

    def add(src) -> bool:
        if id(src) in picked_ids or len(picked) >= _KB_CTX_MAX_SOURCES:
            return False
        doc = src.get("doc_name", "") or "未知"
        if seen.get(doc, 0) >= _KB_CTX_MAX_PER_DOC:
            return False
        seen[doc] = seen.get(doc, 0) + 1
        picked_ids.add(id(src))
        picked.append(src)
        return True

    if product_names:
        for name in product_names:
            for src in ordered:
                if id(src) in picked_ids:
                    continue
                doc = src.get("doc_name", "") or "未知"
                if doc == name or name in doc or doc in name:
                    add(src)
                    break
            if len(picked) >= _KB_CTX_MAX_SOURCES:
                break

    for src in ordered:
        if len(picked) >= _KB_CTX_MAX_SOURCES:
            break
        add(src)

    trimmed = []
    for src in picked:
        content = src.get("content", "")
        if len(content) > _KB_CTX_MAX_CHARS:
            content = content[:_KB_CTX_MAX_CHARS] + "……"
        item = dict(src)
        item["content"] = content
        trimmed.append(item)
    return trimmed


def _build_tool_context(tool_result: Any, intent: str) -> str:
    """把工具结果格式化为上下文文本。"""
    if not tool_result:
        return "（无结果）"

    if isinstance(tool_result, dict):
        if not tool_result.get("success", True):
            # 清洗技术错误信息，转为用户友好提示
            raw_msg = tool_result.get("message", "未知错误")
            clean_msg = _sanitize_error_message(raw_msg)
            return f"⚠️ 操作未成功：{clean_msg}\n（请用友好的语气告知用户，不要暴露任何技术细节或英文异常信息）"

        if intent == "product_consult":
            sources = tool_result.get("sources", [])
            if not sources:
                return "（知识库中没有找到相关内容）"
            lines = []
            # 枚举模式：附加产品总数信息，帮助 LLM 准确回答"一共有几款"
            pc = tool_result.get("product_count")
            if pc:
                pn = tool_result.get("product_names", [])
                lines.append(f"**知识库中该品类共有 {pc} 款产品：** {', '.join(pn[:20])}")
                lines.append("")
            for src in _trim_kb_sources(sources, tool_result.get("product_names") or []):
                lines.append(f"--- 来源: {src.get('doc_name', '未知')}  相关度: {src.get('score', 0):.3f} ---")
                lines.append(src.get("content", ""))
            return "\n\n".join(lines)

        elif intent == "order_query":
            data = tool_result.get("data")
            if tool_result.get("type") == "list":
                orders = data or []
                if not orders:
                    return "（没有找到订单）"
                lines = [f"共找到 {len(orders)} 个订单：\n"]
                for i, o in enumerate(orders, 1):
                    lines.append(f"**订单{i}：** {o.get('order_no', '')}")
                    lines.append(f"- 状态：{o.get('status_text', '未知')}")
                    lines.append(f"- 金额：¥{o.get('pay_amount', '0')}")
                    lines.append(f"- 下单时间：{o.get('create_time', '')}")
                    items = o.get("items", [])
                    if items:
                        item_names = [it.get("name", "") for it in items]
                        lines.append(f"- 商品：{'、'.join(item_names)}")
                    lines.append("")
                return "\n".join(lines)
            else:
                if not data:
                    return "（没有找到该订单）"
                o = data
                lines = [
                    f"**订单号：** {o.get('order_no', '')}",
                    f"**状态：** {o.get('status_text', '未知')}",
                    f"**总金额：** ¥{o.get('total_amount', '0')}",
                    f"**实付：** ¥{o.get('pay_amount', '0')}",
                    f"**收货地址：** {o.get('address', '')}",
                    f"**下单时间：** {o.get('create_time', '')}",
                    "",
                    "**订单明细：**",
                ]
                for item in o.get("items", []):
                    lines.append(f"- {item.get('name', '')} ({item.get('sku_spec', '')}) × {item.get('quantity', 0)}  ¥{item.get('price', 0)}")
                return "\n".join(lines)

        elif intent == "after_sales":
            if tool_result.get("success"):
                return f"""售后申请提交成功！
- 工单号：{tool_result.get('ticket_no', '')}
- 关联订单：{tool_result.get('order_id', '')}
- 售后类型：{tool_result.get('type_text', '')}
- 原因：{tool_result.get('reason', '')}
- 当前状态：{tool_result.get('status_text', '')}
- 预计处理时间：1-3个工作日"""
            else:
                return f"售后申请失败：{tool_result.get('message', '未知原因')}"

        elif intent == "cart_query":
            data = tool_result.get("data")
            if not data:
                return "（购物车为空）"
            lines = [
                f"购物车共 {tool_result.get('count', 0)} 件商品，",
                f"合计：¥{tool_result.get('total_price', '0')}",
                "",
            ]
            for i, item in enumerate(data, 1):
                checked_mark = "√" if item.get("checked") == 1 else "○"
                lines.append(f"{checked_mark} {i}. {item.get('spu_name', '')} ({item.get('sku_specs', '')})")
                lines.append(f"   × {item.get('qty', 0)}  ¥{item.get('sku_price', '0')}  小计：¥{item.get('subtotal', '0')}")
                lines.append("")
            return "\n".join(lines)

        elif intent == "cart_add":
            return tool_result.get("message", "")

        elif intent == "wallet_query":
            if not tool_result.get("success"):
                return f"钱包查询失败：{tool_result.get('message', '未知错误')}"
            lines = [
                "**钱包账户信息：**",
                f"- 当前余额：¥{tool_result.get('balance', '0')}",
                f"- 冻结金额：¥{tool_result.get('frozen', '0')}",
                f"- 累计充值：¥{tool_result.get('total_recharge', '0')}",
                f"- 累计消费：¥{tool_result.get('total_consume', '0')}",
            ]
            return "\n".join(lines)

        elif intent == "product_search":
            data = tool_result.get("data")
            kb_specs = tool_result.get("kb_specs")
            if not data:
                return f"（未找到与「{tool_result.get('query', '')}」相关的商品）"
            lines = [tool_result.get("message", ""), ""]
            for i, item in enumerate(data, 1):
                lines.append(f"{i}. **{item.get('name', '')}**")
                lines.append(f"   SPU编号：{item.get('id', '')}  |  价格区间：¥{item.get('min_price', '0')} ~ ¥{item.get('max_price', '0')}")
                lines.append(f"   销量：{item.get('sale_count', 0)}  |  库存：{item.get('total_stock', 0)}")
                lines.append("")

            # 补充知识库中的规格参数（充电功率、电池等），帮助回答比较/筛选问题
            if kb_specs:
                lines.append("---")
                lines.append("**知识库中相关商品的规格参数（用于回答比较类问题）：**")
                lines.append("")
                for src in kb_specs:
                    doc_name = src.get("doc_name", "未知文档")
                    matched = src.get("matched_product")
                    prefix = f"📄 来源：{doc_name}"
                    if matched:
                        prefix += f"  |  对应商品：{matched}"
                    lines.append(prefix)
                    lines.append(src.get("content", ""))
                    lines.append("")

            return "\n".join(lines)

        elif intent == "review_query":
            data = tool_result.get("data")
            if not data:
                return "（暂无评价）"
            lines = [tool_result.get("message", ""), ""]
            for i, r in enumerate(data, 1):
                stars = "★" * int(r.get("rating", 0)) + "☆" * (5 - int(r.get("rating", 0)))
                lines.append(f"{i}. {r.get('nickname', '匿名用户')}  {stars}")
                lines.append(f"   {r.get('content', '')}")
                lines.append(f"   {r.get('create_time', '')}")
                if r.get("reply"):
                    lines.append(f"   ＞ 商家回复：{r.get('reply', '')}")
                lines.append("")
            return "\n".join(lines)

        elif intent in ("cart_clear", "cart_delete", "cart_update"):
            return tool_result.get("message", "")

        elif intent == "cancel_order":
            return tool_result.get("message", "")

        elif intent == "confirm_receipt":
            return tool_result.get("message", "")

        elif intent == "favorite_query":
            data = tool_result.get("data")
            if not data:
                return "（收藏夹为空）"
            lines = [
                f"收藏夹共 {tool_result.get('count', 0)} 件商品：",
                "",
            ]
            for i, item in enumerate(data, 1):
                lines.append(f"{i}. **{item.get('spu_name', '')}**")
                lines.append(f"   SPU编号：{item.get('spu_id', '')}  |  最低价：¥{item.get('min_price', '0')}")
                lines.append(f"   收藏时间：{item.get('create_time', '')}")
                lines.append("")
            return "\n".join(lines)

    return str(tool_result)


def route_after_intent(state: AgentState) -> str:
    """意图识别后的路由。"""
    import re
    intent = state.get("intent", "other")
    if intent in ("product_consult", "order_query", "cancel_order", "confirm_receipt",
                    "cart_query", "cart_add", "cart_clear", "cart_delete", "cart_update", "after_sales",
                    "favorite_query", "wallet_query", "product_search", "review_query"):
        return "check_params"
    elif intent == "small_talk":
        return "generate_answer"
    elif intent == "other":
        # 被意图识别误判为 other 的查询，如果看起来像商品/品类问题，也送 check_params
        messages = state.get("messages", [])
        query = ""
        if messages:
            last = messages[-1]
            if hasattr(last, "content"):
                query = last.content if isinstance(last.content, str) else str(last.content)
        rescue_patterns = [
            r'(一共|总共|到底)?有几[款个种台]',
            r'有多少[款个台种]',
            r'(列出|列举|全部|所有).*[款个商品品类]',
            r'知识库.*有几',
            r'(哪[一款个]).*(充电|功率|电池|屏幕|配置|参数|价格)',
            r'(比较|对比|推荐).*(手机|平板|笔记本|手表|耳机)',
            r'(手机|平板|笔记本|手表|耳机|充电).*(哪|推荐|比较|多少)',
        ]
        if any(re.search(p, query) for p in rescue_patterns):
            logger.info(f"[RouteAfterIntent] other→check_params rescue, query={query[:40]!r}")
            return "check_params"
        return "generate_answer"
    else:
        return "generate_answer"


def route_after_params(state: AgentState) -> str:
    """参数检查后的路由。"""
    if state.get("confirmation_required"):
        return "ask_params"
    missing = state.get("missing_params", [])
    if missing:
        return "ask_params"
    else:
        return "execute_tool"


def route_after_answer(state: AgentState) -> str:
    """回答生成后的路由：other 意图进入 ReAct 子图，其余结束。"""
    if state.get("uses_react"):
        return "react_agent"
    return "end"
