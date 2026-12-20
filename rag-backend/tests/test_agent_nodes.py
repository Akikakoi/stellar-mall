"""核心 LangGraph 节点的真正单测（非 AST），覆盖确认/工具执行/缓存记账。"""
from __future__ import annotations

import json
import os

for _key in (
    "SECRET_KEY",
    "STELLAR_ADMIN_SECRET_KEY",
    "STELLAR_USER_SECRET_KEY",
    "STELLAR_RAG_INTERNAL_SYNC_SECRET",
):
    os.environ.setdefault(_key, "test-placeholder-key-0123456789abcdef")
os.environ.setdefault("DATABASE_URL", "mysql+pymysql://test:test@127.0.0.1:3306/stellar_mall?charset=utf8mb4")

from langchain_core.messages import HumanMessage  # noqa: E402

from app.agent import nodes  # noqa: E402


def _state(intent: str, query: str, **extra) -> dict:
    return {
        "messages": [HumanMessage(content=query)],
        "intent": intent,
        "user_id": 1,
        "mall_token": "t",
        "required_params": {},
        **extra,
    }


def test_check_params_high_risk_write_requires_confirmation():
    state = _state("cancel_order", "取消订单")
    result = nodes.check_params_node(state)
    # 缺 order_id，先追问参数；不应执行
    assert "order_id" in result["missing_params"]
    assert result["current_tool"] == "cancel_order"

    # 参数齐全但无确认词 → 等待确认，不执行
    state2 = _state("cancel_order", "订单 87", required_params={"order_id": "87"})
    result2 = nodes.check_params_node(state2)
    assert result2.get("confirmation_required") is True
    assert result2["pending_write"]["intent"] == "cancel_order"

    # 带确认词 → 放行执行
    state3 = _state("cancel_order", "确认取消订单 87", required_params={"order_id": "87"})
    result3 = nodes.check_params_node(state3)
    assert not result3.get("confirmation_required")


def test_tool_execution_dispatches_and_wraps_result(monkeypatch):
    called = {}

    class FakeTool:
        def invoke(self, args):
            called.update(args)
            return {"success": True, "data": [{"id": 1, "name": "X100"}]}

    monkeypatch.setattr(nodes, "query_order_tool", FakeTool())
    state = _state("order_query", "查订单", current_tool="query_order",
                   required_params={"order_id": "87"})
    events = []
    token = nodes.set_agent_event_emitter(events.append)
    try:
        result = nodes.tool_execution_node(state)
    finally:
        nodes.reset_agent_event_emitter(token)

    assert called["order_id"] == "87"
    assert result["tool_results"]["success"] is True
    assert any(e.get("type") == "tool_call" for e in events)
    assert any(e.get("type") == "tool_result" and e["success"] for e in events)


def test_intent_confidence_from_cache_prefers_json_answer():
    cached = {
        "answer": json.dumps({"intent": "order_query", "confidence": 0.87}),
        "tokens_used": 0,
    }
    assert nodes._intent_confidence_from_cache(cached) == 0.87
    # 兼容旧条目：置信度曾编码进 tokens_used
    assert nodes._intent_confidence_from_cache({"answer": "", "tokens_used": 85}) == 0.85
    assert nodes._intent_confidence_from_cache({}) == 0.9


def test_intent_cache_hit_uses_real_confidence(monkeypatch):
    cached = {
        "answer": json.dumps({"intent": "product_consult", "confidence": 0.78}),
        "intent": "product_consult",
        "tokens_used": 0,
    }
    monkeypatch.setattr(nodes, "get_cache_sync", lambda **_kwargs: cached)
    result = nodes.intent_classification_node(
        _state("product_consult", "这款质保政策是怎样的")
    )
    assert result["intent_confidence"] == 0.78


def test_intent_cache_write_does_not_encode_confidence_as_tokens(monkeypatch):
    captured = {}

    class FakeLLM:
        def invoke(self, _messages):
            class Resp:
                content = json.dumps({"intent": "product_consult", "confidence": 0.66})

            return Resp()

    monkeypatch.setattr(nodes, "get_cache_sync", lambda **_kwargs: None)
    monkeypatch.setattr(nodes, "get_langchain_chat", lambda: FakeLLM())
    monkeypatch.setattr(
        nodes, "put_cache_sync",
        lambda **kwargs: captured.update(kwargs),
    )

    result = nodes.intent_classification_node(
        _state("product_consult", "这款质保政策是怎样的")
    )

    assert result["intent_confidence"] == 0.66
    assert captured["tokens_used"] == 0
    assert json.loads(captured["answer"])["confidence"] == 0.66


def test_generate_answer_faq_cache_hit_marked(monkeypatch):
    class FakeQueryCache:
        def get(self, query):
            return ("缓存答案", [{"title": "来源"}])

    # get_query_cache 内部用的是模块级单例，直接打桩 get_query_cache
    monkeypatch.setattr(nodes, "get_query_cache", lambda: FakeQueryCache())

    state = _state(
        "product_consult",
        "星耀X100的电池容量是多少",
        current_tool="kb_search",
        tool_results={"success": True, "data": []},
    )
    result = nodes.generate_answer_node(state)
    assert result.get("final_answer") == "缓存答案"
    assert result.get("from_cache") is True
    assert result.get("cache_source") == "faq"


def test_generate_answer_llm_cache_hit_marked(monkeypatch):
    """非 KB 意图命中 LLM 缓存时标记 cache_source=llm。"""
    monkeypatch.setattr(
        nodes, "get_cache_sync",
        lambda **kwargs: {
            "answer": "LLM 缓存答案", "sources": [], "suggestions": ["然后呢"],
        },
    )
    state = _state(
        "order_query", "我的订单",
        current_tool="query_order",
        tool_results={"success": True, "data": []},
    )
    result = nodes.generate_answer_node(state)
    assert result.get("final_answer") == "LLM 缓存答案"
    assert result.get("from_cache") is True
    assert result.get("cache_source") == "llm"


def test_spec_queries_override_product_search_to_kb():
    """规格词 + 品类词的常见问法应走 kb_search，而不是只搜 SPU 名称。"""
    queries = [
        "天玑 9300 芯片的平板有哪些",
        "能测心电图和血压趋势的智能手表",
        "戴着睡觉也没感觉的健康监测设备",
        "5500mAh 电池配 120W 快充的手机",
        "可以插存储卡扩容的平板电脑",
        "带 eSIM 独立打电话的智能手表",
        "手机快充有哪些",
        "哪些平板电脑可以插存储卡来扩容？",
        "清逸 AirBook 14 的屏幕参数怎么样",
        "星耀 Band 9 支持多少种运动模式",
    ]
    for query in queries:
        result = nodes.check_params_node(_state("product_search", query))
        assert result["current_tool"] == "kb_search", query


def test_generic_product_search_is_not_overridden():
    result = nodes.check_params_node(_state("product_search", "苹果手机"))
    assert result["current_tool"] == "product_search"


def test_product_line_names_infer_category_tags():
    assert nodes._resolve_query_tags("清逸 AirBook 14 的屏幕参数怎么样") == ["笔记本电脑"]
    assert nodes._resolve_query_tags("星耀 Band 9 支持多少种运动模式") == ["智能穿戴"]
    assert nodes._resolve_query_tags("星耀 Tab Max 14.6 电池多大") == ["平板电脑"]
    assert nodes._resolve_query_tags("戴着睡觉也没感觉的健康监测设备") == ["智能穿戴"]
    assert nodes._resolve_query_tags("睡觉戴着基本没感觉的健康监测设备有哪些") == ["智能穿戴"]


def test_powerbank_number_normalization_routes_consistently():
    for query in ("20000mAh 移动电源可以带上飞机吗", "两万毫安的移动电源登机的时候能带吗"):
        result = nodes.check_params_node(_state("product_consult", query))
        assert result["current_tool"] == "kb_search", query
        assert result["required_params"]["tags_filter"] == ["其他"], query
        assert "20000mAh" in result["required_params"]["query"], query


def test_explicit_category_beats_product_line_and_new_accessory_tags():
    # v3 E4 S22/S29 修复：Tab Book 是平板，不应被 book 抢成笔记本；“车载充电器”在新文档标数码配件
    q22 = "星耀 Tab Book 12.6 二合一平板的屏幕、键盘和电池快充规格是什么"
    q29 = "星耀 100W 双口车载充电器的单口最大功率和接口配置是什么"
    assert nodes._resolve_query_tags(q22) == ["平板电脑"]
    assert nodes._resolve_query_tags(q29) == ["数码配件"]
    assert nodes._resolve_query_tags("星耀 磁吸无线充电宝的容量是多少") == ["数码配件"]
    assert nodes._resolve_query_tags("星耀 Tab Book 12.6 的键盘怎么样") == ["平板电脑"]
    assert nodes._resolve_query_tags("星耀 100W 双口车载充电器怎么样") == ["数码配件"]
    assert nodes.check_params_node(_state("product_consult", q22))["required_params"]["tags_filter"] == ["平板电脑"]
    assert nodes.check_params_node(_state("product_consult", q29))["required_params"]["tags_filter"] == ["数码配件"]


def test_rewrite_before_spec_routes_dishwasher_followup_to_kb(monkeypatch):
    # R03：先指代/省略改写，再按改写后问句做规格路由与品类推断
    monkeypatch.setattr(nodes.settings, "QUERY_REWRITE_ENABLED", True)
    monkeypatch.setattr(nodes, "_resolve_pronoun",
                        lambda query, history: "有免安装的台式洗碗机吗，能洗几套")
    state = {
        "messages": [HumanMessage(content="租房的厨房很小，想买一台洗碗机"),
                     HumanMessage(content="有免安装的台式款吗，能洗几套")],
        "intent": "product_search",
        "user_id": 1, "mall_token": "t", "required_params": {},
    }
    res = nodes.check_params_node(state)
    assert res["current_tool"] == "kb_search"
    assert res["required_params"]["tags_filter"] == ["厨房小电"]
    assert res["required_params"]["query"] == "有免安装的台式洗碗机吗，能洗几套"
    assert res["required_params"]["top_k"] == 20
    assert res["resolved_query"] == "有免安装的台式洗碗机吗，能洗几套"


def test_mall_spu_chunk_uses_name_fallback_for_product_label():
    from langchain_core.documents import Document

    from app.agent.tools.kb_tool import _meta_product_name, _ranked_to_result

    meta = {"source": "mall_spu", "name": "星耀 ThinkBook 16 商务本"}
    assert _meta_product_name(meta) == "星耀 ThinkBook 16 商务本"
    out = _ranked_to_result("q", [(Document(page_content="x", metadata=meta), 0.9)])
    assert out["sources"][0]["doc_name"] == "星耀 ThinkBook 16 商务本"
    assert out["sources"][0]["doc_name"] != "未知文档"


def test_empty_search_evidence_is_not_cacheable():
    assert nodes._has_usable_evidence("kb_search", {"success": True, "sources": []}) is False
    assert nodes._has_usable_evidence("product_search", {"success": True, "data": []}) is False
    assert nodes._has_usable_evidence(
        "product_search", {"success": True, "data": [{"id": 1}]}) is True
    # 其他工具（如订单）不改变原有缓存行为
    assert nodes._has_usable_evidence("query_order", {"success": True, "data": []}) is True


def test_generate_answer_skips_cache_for_empty_search(monkeypatch):
    calls = {"get": 0, "put": 0}

    def fake_get(**_kwargs):
        calls["get"] += 1
        return None

    def fake_put(**_kwargs):
        calls["put"] += 1

    class FakeLLM:
        def stream(self, _messages):
            class Chunk:
                content = "暂时没有找到相关商品"

            return iter([Chunk()])

    monkeypatch.setattr(nodes, "get_cache_sync", fake_get)
    monkeypatch.setattr(nodes, "put_cache_sync", fake_put)
    monkeypatch.setattr(nodes, "get_langchain_chat", lambda: FakeLLM())
    monkeypatch.setattr(nodes, "gen_suggestions_sync", lambda *a, **k: [])
    monkeypatch.setattr(nodes, "single_flight_sync", lambda _key, producer: producer())

    state = _state(
        "product_search", "天玑 9300 芯片的平板有哪些",
        current_tool="product_search",
        tool_results={"success": True, "data": [],
                      "query": "天玑 9300 芯片的平板有哪些"},
    )
    result = nodes.generate_answer_node(state)
    assert "暂时没有找到" in result["final_answer"]
    assert calls == {"get": 0, "put": 0}


def test_product_consult_prompt_scans_all_product_specs(monkeypatch):
    """C03 回归：来源已含 15W 无线充电时，提示必须要求逐段核对并禁止称无法确认。"""
    captured = {}

    class FakeQueryCache:
        def get(self, _query):
            return None

    class FakeLLM:
        def stream(self, messages):
            captured["messages"] = messages

            class Chunk:
                content = "星耀 Flip 折叠屏支持 15W 无线充电。"

            return iter([Chunk()])

    monkeypatch.setattr(nodes, "get_query_cache", lambda: FakeQueryCache())
    monkeypatch.setattr(nodes, "get_cache_sync", lambda **_kwargs: None)
    monkeypatch.setattr(nodes, "put_cache_sync", lambda **_kwargs: None)
    monkeypatch.setattr(nodes, "get_langchain_chat", lambda: FakeLLM())
    monkeypatch.setattr(nodes, "gen_suggestions_sync", lambda *a, **k: [])
    monkeypatch.setattr(nodes, "single_flight_sync", lambda _key, producer: producer())
    monkeypatch.setattr(nodes, "_emit_agent_event", lambda *_a, **_k: None)

    noise_names = [f"噪声机型{i}" for i in range(1, 10)]
    sources = [
        {"doc_name": f"噪声机型{i}", "chunk_index": 0, "score": 5.0,
         "content": f"噪声机型{i} 的通用参数"}
        for i in range(1, 11)
    ]
    sources.append({
        "doc_name": "星耀 Flip 折叠屏",
        "chunk_index": 3,
        "score": 3.0,
        "content": "## 续航\n- 67W 有线快充\n- 15W 无线充电",
    })
    state = _state(
        "product_consult", "支持无线充电的折叠屏手机是哪款",
        current_tool="kb_search",
        tool_results={
            "success": True,
            "sources": sources,
            "product_count": 10,
            "product_names": noise_names + ["星耀 Flip 折叠屏"],
        },
    )
    result = nodes.generate_answer_node(state)

    prompt = "\n".join(str(m.content) for m in captured["messages"])
    assert "15W 无线充电" in prompt
    assert "来源已包含该参数" in prompt
    assert "所有包含该产品名称的片段" in prompt
    assert "15W 无线充电" in result["final_answer"]
