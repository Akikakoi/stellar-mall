"""L2 答案缓存上下文匹配测试。

验证 context_keys（来源内容指纹）只放宽分数/顺序/问句差异，
证据集合不同或老条目无指纹时仍保持严格过滤。

运行：
    cd rag-backend
    python -m pytest tests/test_llm_cache_context.py -v
"""
from app.agent import nodes as nodes_module
from app.agent.nodes import _evidence_keys
from app.config import settings
from app.rag import llm_cache as cache_module
from app.rag.llm_cache import (
    _context_matches,
    _effective_threshold,
    _negation_polarity,
    _query_spec_signature,
    _semantic_search_sync,
)


def test_same_evidence_ignores_hash_and_order():
    meta = {"context_hash": "old", "context_keys_json": '["b", "a"]'}
    assert _context_matches(meta, "new", ["a", "b"]) is True


def test_different_evidence_is_rejected():
    meta = {"context_hash": "h", "context_keys_json": '["a", "b"]'}
    assert _context_matches(meta, "h", ["a", "c"]) is False


def test_subset_and_superset_are_rejected():
    meta = {"context_hash": "h", "context_keys_json": '["a"]'}
    assert _context_matches(meta, "h", ["a", "b"]) is False
    assert _context_matches(meta, "h", []) is False


def test_legacy_entry_falls_back_to_context_hash():
    assert _context_matches({"context_hash": "h"}, "h", ["a"]) is True
    assert _context_matches({"context_hash": "h"}, "other", ["a"]) is False


def test_malformed_keys_fall_back_to_context_hash():
    meta = {"context_hash": "h", "context_keys_json": "not-json"}
    assert _context_matches(meta, "h", ["a"]) is True
    assert _context_matches(meta, "other", ["a"]) is False


def test_no_context_signal_allows_legacy_behaviour():
    assert _context_matches({}, None, None) is True
    assert _context_matches({}, None, ["a"]) is True


def test_evidence_keys_ignore_score_order_and_query_text():
    a = {
        "success": True, "query": "问句一", "message": "搜索「问句一」",
        "sources": [
            {"doc_name": "doc", "chunk_index": 1, "content": "规格", "score": 0.9},
            {"doc_name": "doc", "chunk_index": 2, "content": "参数", "score": 0.1},
        ],
    }
    b = {
        "success": True, "query": "问句二", "message": "搜索「问句二」",
        "sources": [
            {"doc_name": "doc", "chunk_index": 2, "content": "参数", "score": 0.2},
            {"doc_name": "doc", "chunk_index": 1, "content": "规格", "score": 0.8},
        ],
    }
    assert _evidence_keys(a) == _evidence_keys(b)


def test_evidence_keys_ignore_source_order_id_but_keep_product_id():
    a = {"success": True, "sources": [
        {"id": 1, "doc_name": "doc", "chunk_index": 1, "content": "规格", "score": 0.9},
        {"id": 2, "doc_name": "doc", "chunk_index": 2, "content": "参数", "score": 0.1},
    ]}
    b = {"success": True, "sources": [
        {"id": 2, "doc_name": "doc", "chunk_index": 2, "content": "参数", "score": 0.2},
        {"id": 1, "doc_name": "doc", "chunk_index": 1, "content": "规格", "score": 0.8},
    ]}
    assert _evidence_keys(a) == _evidence_keys(b)
    # 商品数据的 id 是主键，不能忽略
    assert _evidence_keys({"success": True, "data": [{"id": 1}]}) != \
        _evidence_keys({"success": True, "data": [{"id": 2}]})


def test_evidence_keys_cover_all_tool_evidence():
    base = {"success": True, "data": [{"id": 1, "total_stock": 10}], "kb_specs": None}
    assert _evidence_keys(base) != _evidence_keys({**base, "data": [{"id": 1, "total_stock": 9}]})
    assert _evidence_keys(base) != _evidence_keys(
        {**base, "kb_specs": [{"doc_name": "doc", "content": "规格"}]}
    )


def test_evidence_keys_skip_invalid_and_empty():
    assert _evidence_keys({}) == []
    assert _evidence_keys(None) == []
    assert len(_evidence_keys({"success": True})) == 1


def test_prompt_hash_reads_latest_cache_value(monkeypatch):
    monkeypatch.setattr(cache_module, "AGENT_PROMPT_HASH", "fresh-hash")
    assert nodes_module._prompt_hash("AGENT_PROMPT_HASH") == "fresh-hash"


def test_module_wrappers_forward_context_keys(monkeypatch):
    calls = {}

    class FakeCache:
        def get_sync(self, *args, **kwargs):
            calls["get"] = kwargs
            return None

        def put_sync(self, *args, **kwargs):
            calls["put"] = kwargs

    monkeypatch.setattr(cache_module, "get_llm_cache", lambda: FakeCache())
    cache_module.get_cache_sync("q", "m", 0.0, "h", "ctx", context_keys=["k"])
    cache_module.put_cache_sync("q", "m", 0.0, "h", "ctx", "a", [], "i", 1, context_keys=["k"])
    assert calls["get"]["context_keys"] == ["k"]
    assert calls["put"]["context_keys"] == ["k"]


def test_evidence_equal_lowers_threshold_only_for_same_spec_signature():
    meta = {"query": "AX3000 路由器支持哪些无线协议", "context_keys_json": '["k"]'}
    assert _effective_threshold("路由器 AX3000 都兼容什么无线协议呀", meta, ["k"]) == 0.80
    # 证据不一致 / 规格属性不同 / 否定极性不同 → 回到 0.90
    assert _effective_threshold("路由器 AX3000 都兼容什么无线协议呀", meta, ["other"]) == 0.90
    assert _effective_threshold("AX3000 路由器的电池续航多久", meta, ["k"]) == 0.90
    assert _effective_threshold("AX3000 路由器不支持哪些无线协议", meta, ["k"]) == 0.90


def test_spec_signature_matches_the_four_low_cosine_pairs():
    pairs = [
        ("AX3000 路由器支持哪些无线协议", "路由器 AX3000 都兼容什么无线协议呀"),
        ("5500mAh 电池配 120W 快充的手机", "手机电池 5500 毫安还配 120W 快充的有哪些"),
        ("支持无线充电的折叠屏手机", "折叠屏手机里面支持无线充电的是哪款"),
        ("带 eSIM 独立打电话的智能手表", "智能手表里带 eSIM 能独立打电话的有哪些"),
        ("星耀 Band 9 支持多少种运动模式", "星耀 Band 9 这款手环一共有多少种运动模式？"),
    ]
    for original, paraphrase in pairs:
        sig = _query_spec_signature(original)
        assert sig and sig == _query_spec_signature(paraphrase), paraphrase


def test_question_forms_are_not_negation_but_explicit_negation_is():
    assert _negation_polarity("有没有能测心电图的智能手表") is False
    assert _negation_polarity("是否支持无线充电") is False
    assert _negation_polarity("不支持无线充电") is True
    assert _negation_polarity("没有存储卡扩展") is True


class _FakeCollection:
    def __init__(self, meta, cos):
        self.meta = meta
        self.vec = [cos, (max(0.0, 1.0 - cos * cos)) ** 0.5]

    def count(self):
        return 1

    def query(self, query_embeddings, n_results, include):
        return {"ids": [["id-1"]], "metadatas": [[self.meta]],
                "embeddings": [[self.vec]], "distances": [[0.0]]}

    def update(self, ids, metadatas):
        return None


def _run_semantic(monkeypatch, query, cached_query, cos, context_keys=None):
    meta = {
        "query": cached_query,
        "model": settings.LLM_MODEL_NAME,
        "temperature": settings.LLM_TEMPERATURE,
        "system_prompt_hash": "h",
        "context_hash": "ctx",
        "context_keys_json": '["k"]',
        "cache_type": "answer",
        "answer": "缓存答案",
        "sources_json": "[]",
        "created_at": __import__("time").time(),
        "hit_count": 0,
        "intent": "product_consult",
        "tokens_used": 1,
        "suggestions_json": "[]",
    }
    monkeypatch.setattr(cache_module, "_get_semantic_collection", lambda: _FakeCollection(meta, cos))
    return _semantic_search_sync(
        query=query,
        model=settings.LLM_MODEL_NAME,
        temperature=settings.LLM_TEMPERATURE,
        system_prompt_hash="h",
        cache_type="answer",
        context_hash="ctx",
        query_emb=[1.0, 0.0],
        context_keys=["k"] if context_keys is None else context_keys,
    )


def test_evidence_equal_low_cosine_candidate_hits_at_relaxed_threshold(monkeypatch):
    hit = _run_semantic(
        monkeypatch,
        "路由器 AX3000 都兼容什么无线协议呀",
        "AX3000 路由器支持哪些无线协议",
        0.85,
    )
    assert hit and hit["answer"] == "缓存答案"


def test_negation_or_different_attribute_still_uses_strict_threshold(monkeypatch):
    assert _run_semantic(
        monkeypatch,
        "AX3000 路由器不支持哪些无线协议",
        "AX3000 路由器支持哪些无线协议",
        0.85,
    ) is None
    assert _run_semantic(
        monkeypatch,
        "AX3000 路由器的电池续航多久",
        "AX3000 路由器支持哪些无线协议",
        0.85,
    ) is None


def test_relaxed_threshold_still_requires_minimum_similarity(monkeypatch):
    assert _run_semantic(
        monkeypatch,
        "路由器 AX3000 都兼容什么无线协议呀",
        "AX3000 路由器支持哪些无线协议",
        0.79,
    ) is None


def test_negation_conflict_rejected_even_above_base_threshold(monkeypatch):
    # v3 对抗集实测：支持/不支持问句余弦常高于 0.90，必须由否定极性硬闸拦截
    assert _run_semantic(
        monkeypatch,
        "AX3000 路由器不支持哪些无线协议",
        "AX3000 路由器支持哪些无线协议",
        0.97,
    ) is None
    assert _run_semantic(
        monkeypatch,
        "星耀 X100 Pro Max 不支持卫星通信吗",
        "星耀 X100 Pro Max 支持卫星通信吗",
        0.97,
    ) is None


def test_async_negation_conflict_rejected_above_base_threshold(monkeypatch):
    import asyncio
    import time

    meta = {
        "query": "星耀 X100 Pro Max 支持卫星通信吗",
        "model": settings.LLM_MODEL_NAME,
        "temperature": settings.LLM_TEMPERATURE,
        "system_prompt_hash": "h",
        "context_hash": "ctx",
        "context_keys_json": '["k"]',
        "cache_type": "answer",
        "answer": "缓存答案",
        "sources_json": "[]",
        "created_at": time.time(),
        "hit_count": 0,
        "intent": "product_consult",
        "tokens_used": 1,
        "suggestions_json": "[]",
    }
    monkeypatch.setattr(cache_module, "_get_semantic_collection",
                        lambda: _FakeCollection(meta, 0.97))
    hit = asyncio.run(cache_module._semantic_search(
        query="星耀 X100 Pro Max 不支持卫星通信吗",
        model=settings.LLM_MODEL_NAME,
        temperature=settings.LLM_TEMPERATURE,
        system_prompt_hash="h",
        cache_type="answer",
        context_hash="ctx",
        query_emb=[1.0, 0.0],
        context_keys=["k"],
    ))
    assert hit is None

