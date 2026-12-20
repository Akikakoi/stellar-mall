"""Agent 节点纯辅助函数：对话历史、规格/品类提取、证据指纹与工具结果上下文。"""
from __future__ import annotations

import hashlib
import json
from typing import Any, List, Optional

from langchain_core.messages import AIMessage, HumanMessage

from app.core.text_normalize import normalize_query_text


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
# 显式品类词优先于产品线别名（例如“二合一平板”里的“平板”不能被“Tab Book”的 book 抢走）。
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
    "洗碗机": "厨房小电",
    # 老文档把充电器/充电宝/路由标为“其他”，新上传的星耀配件标为“数码配件”；
    # 更具体的短语优先命中数码配件，泛称仍保留“其他”以兼容旧文档。
    "车载充电器": "数码配件",
    "磁吸无线充电宝": "数码配件",
    "编织快充线": "数码配件",
    "扩展坞": "数码配件",
    "机械键盘": "数码配件",
    "无线鼠标": "数码配件",
    "移动固态硬盘": "数码配件",
    "交换机": "数码配件",
    "采集卡": "数码配件",
    "音频接收发射器": "数码配件",
    "充电器": "其他",
    "充电宝": "其他",
    "移动电源": "其他",
}

# 产品线名：问题里没有“笔记本/手环”等显式品类词时，用型号词补出品类，
# 避免同一问题的原句与改写句走不同的检索路径（证据集合因此不一致）。
_QUERY_PRODUCT_LINE_TO_TAG = {
    "airbook": "笔记本电脑",
    "probook": "笔记本电脑",
    "gamepro": "笔记本电脑",
    "creator": "笔记本电脑",
    "book": "笔记本电脑",
    "tab book": "平板电脑",  # 二合一平板，长词优先于 book
    "tab": "平板电脑",
    "band": "智能穿戴",
    "watch": "智能穿戴",
    "smartring": "智能穿戴",
    "buds": "智能穿戴",
    "glasses": "智能穿戴",
}


def _resolve_query_tags(query: str) -> list | None:
    """从用户问题中提取产品品类，映射为 KB 文档的 tags 值列表，用于 tags_filter 过滤。

    先匹配显式品类词，再回退产品线别名（避免“Tab Book 平板”被 book 误判为笔记本）。
    例如："哪一款手机充电功率更高" → ["智能手机"]
        "哪个笔记本屏幕最好" → ["笔记本电脑"]
        "平板电脑哪款最便宜" → ["平板电脑"]
    """
    query_lower = normalize_query_text(query).lower()
    for mapping in (_QUERY_CATEGORY_TO_TAG, _QUERY_PRODUCT_LINE_TO_TAG):
        for kw, tag in sorted(mapping.items(), key=lambda x: len(x[0]), reverse=True):
            if kw.lower() in query_lower:
                return [tag]
    return None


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
