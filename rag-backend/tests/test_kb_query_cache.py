"""静态知识库查询结果缓存测试。"""
from __future__ import annotations

import pytest
from langchain_core.documents import Document

from app.agent import metrics as agent_metrics
from app.agent.tools import kb_tool
from app.config import settings
from app.rag import kb_query_cache as kb_cache_mod
from app.rag import retriever
from app.rag.kb_query_cache import (
    KBQueryCache,
    get_kb_query_cache,
    invalidate_kb_query_cache,
    normalize_kb_query,
)


def test_normalize_kb_query_collapses_width_and_spaces():
    assert normalize_kb_query("  星耀　X100  电池多大 ") == "星耀 X100 电池多大"
    assert normalize_kb_query(None) == ""


def _fake_search_env(monkeypatch, *, fail_first: bool = False):
    calls = {"retrieve": 0, "rerank": 0}
    doc = Document(page_content="星耀 X100 电池 5000mAh",
                   metadata={"doc_name": "x.md", "chunk_index": 0, "tags": "智能手机"})

    def fake_retrieve(query, top_k=None, tags_filter=None):
        calls["retrieve"] += 1
        if fail_first and calls["retrieve"] == 1:
            raise RuntimeError("ES down")
        return [doc], {"top1_agree": False, "bm25_margin_pct": 0.0}

    def fake_rerank(query, docs, top_k=None):
        calls["rerank"] += 1
        return [(d, 0.88) for d in docs[:top_k]]

    monkeypatch.setattr(kb_tool, "hybrid_retrieve_with_info", fake_retrieve)
    monkeypatch.setattr(kb_tool, "rerank", fake_rerank)
    return calls, doc


def test_kb_search_hit_skips_retrieval_and_rerank_and_returns_copy(monkeypatch):
    calls, _ = _fake_search_env(monkeypatch)
    r1 = kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5,
                                 tags_filter=["智能手机"], use_rerank=True)
    assert r1["success"] is True and r1["count"] == 1
    assert calls == {"retrieve": 1, "rerank": 1}

    # 全半角/空白差异归一后命中同一 key，不再检索/精排
    r2 = kb_tool._kb_search_impl("  星耀　X100  电池多大 ", top_k=5,
                                 tags_filter=["智能手机"], use_rerank=True)
    assert calls == {"retrieve": 1, "rerank": 1}
    assert r2["sources"] == r1["sources"]
    assert r2["query"] == "  星耀　X100  电池多大 "  # 返回给调用方的 query 用本次原值

    # 缓存命中返回深拷贝：调用方修改结果不污染缓存
    r2["sources"][0]["content"] = "被篡改"
    r3 = kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5,
                                 tags_filter=["智能手机"], use_rerank=True)
    assert r3["sources"][0]["content"] == "星耀 X100 电池 5000mAh"

    stats = get_kb_query_cache().stats()
    assert stats["hits"] == 2 and stats["misses"] == 1
    assert stats["size"] == 1


def test_kb_search_key_includes_params(monkeypatch):
    calls, _ = _fake_search_env(monkeypatch)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=True)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=20, use_rerank=True)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=True,
                            tags_filter=["智能手机"])
    assert calls["retrieve"] == 4
    assert calls["rerank"] == 3


def test_kb_search_failure_not_cached(monkeypatch):
    calls, _ = _fake_search_env(monkeypatch, fail_first=True)
    r1 = kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    assert r1["success"] is False
    r2 = kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    assert r2["success"] is True and r2["count"] == 1
    assert calls["retrieve"] == 2


def test_invalidate_kb_query_cache_forces_recompute(monkeypatch):
    calls, _ = _fake_search_env(monkeypatch)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    invalidate_kb_query_cache("test")
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    assert calls["retrieve"] == 2


def test_docs_cache_invalidation_also_invalidates_kb_query_cache(monkeypatch):
    calls, _ = _fake_search_env(monkeypatch)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    retriever.invalidate_docs_cache()
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    assert calls["retrieve"] == 2


def test_disabled_cache_always_computes(monkeypatch):
    monkeypatch.setattr(settings, "KB_QUERY_CACHE_ENABLED", False)
    calls, _ = _fake_search_env(monkeypatch)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    assert calls["retrieve"] == 2
    assert get_kb_query_cache().stats()["hits"] == 0


def test_zero_ttl_disables_storage(monkeypatch):
    monkeypatch.setattr(settings, "KB_QUERY_CACHE_TTL_SECONDS", 0)
    calls, _ = _fake_search_env(monkeypatch)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=False)
    assert calls["retrieve"] == 2


def test_lru_evicts_oldest(monkeypatch):
    monkeypatch.setattr(settings, "KB_QUERY_CACHE_MAXSIZE", 1)
    cache = get_kb_query_cache()
    calls = []
    first = cache.get_or_compute("t", {"q": 1}, lambda: calls.append(1) or {"success": True, "v": 1})
    cache.get_or_compute("t", {"q": 2}, lambda: calls.append(2) or {"success": True, "v": 2})
    cache.get_or_compute("t", {"q": 1}, lambda: calls.append(3) or {"success": True, "v": 3})
    assert calls == [1, 2, 3]
    assert first["v"] == 1
    assert cache.stats()["size"] == 1


def test_kb_spec_compare_cached_with_keyword_order_and_space_normalized(monkeypatch):
    docs = [
        Document(page_content="星耀 X100 支持 100W 充电",
                 metadata={"doc_name": "星耀 X100.md", "chunk_index": 0, "tags": "智能手机"}),
        Document(page_content="星耀 X200 支持 66W 充电",
                 metadata={"doc_name": "星耀 X200.md", "chunk_index": 0, "tags": "智能手机"}),
    ]
    fetch_calls = {"n": 0}

    def fake_all_docs():
        fetch_calls["n"] += 1
        return docs

    monkeypatch.setattr(kb_tool, "_get_all_docs_cached", fake_all_docs)
    r1 = kb_tool.kb_spec_compare("X100 充电功率", ["智能手机"], ["充电", "W"], per_product=1)
    r2 = kb_tool.kb_spec_compare(" X100  充电功率 ", ["智能手机"], ["w", "充电"], per_product=1)
    assert r1["success"] and r2["success"]
    assert fetch_calls["n"] == 1
    assert [(s["doc_name"], s["content"]) for s in r1["sources"]] == \
           [(s["doc_name"], s["content"]) for s in r2["sources"]]
    # 参数变化（per_product）不命中
    kb_tool.kb_spec_compare("X100 充电功率", ["智能手机"], ["充电", "W"], per_product=2)
    assert fetch_calls["n"] == 2


def test_kb_specs_for_products_cached(monkeypatch):
    docs = [
        Document(page_content="星耀 X100 支持 100W 充电，5000mAh 电池",
                 metadata={"doc_name": "星耀 X100.md", "chunk_index": 0, "tags": "智能手机"}),
    ]
    fetch_calls = {"n": 0}

    def fake_all_docs():
        fetch_calls["n"] += 1
        return docs

    monkeypatch.setattr(kb_tool, "_get_all_docs_cached", fake_all_docs)
    r1 = kb_tool.kb_specs_for_products("星耀 X100 充电", ["星耀 X100"], ["充电"], per_product=3)
    r2 = kb_tool.kb_specs_for_products("星耀 X100 充电", ["星耀 X100"], ["充电"], per_product=3)
    assert r1["success"] and r2["success"] and r1["count"] >= 1
    assert fetch_calls["n"] == 1
    assert r1["sources"] == r2["sources"]


class _FakeVersionRedis:
    """对齐 redis-py decode_responses=True：get 返回 str 或 None，incr 返回 int。"""

    def __init__(self):
        self.kv = {}
        self.get_calls = 0

    def get(self, key):
        self.get_calls += 1
        return None if key not in self.kv else str(self.kv[key])

    def incr(self, key):
        self.kv[key] = int(self.kv.get(key, 0)) + 1
        return self.kv[key]


class _BrokenRedis:
    def __init__(self):
        self.calls = 0

    def get(self, key):
        self.calls += 1
        raise ConnectionError("redis down")

    def incr(self, key):
        self.calls += 1
        raise ConnectionError("redis down")


def test_shared_redis_version_invalidates_other_worker_instance(monkeypatch):
    """worker B 未收到任何本地调用，仅因共享 Redis 版本变化就不再命中旧 key。"""
    fake_redis = _FakeVersionRedis()
    monkeypatch.setattr(kb_cache_mod, "_get_redis_client", lambda: fake_redis)
    worker_a, worker_b = KBQueryCache(), KBQueryCache()
    calls = {"n": 0}

    def producer():
        calls["n"] += 1
        return {"success": True, "v": calls["n"]}

    # A、B 各自缓存同一 query
    worker_a.get_or_compute("kb_search", {"q": "x"}, producer)
    worker_b.get_or_compute("kb_search", {"q": "x"}, producer)
    assert calls["n"] == 2

    # worker A 本地命中；invalidate 后 worker B 未清本地 dict 也必须重算
    worker_a.get_or_compute("kb_search", {"q": "x"}, producer)
    assert calls["n"] == 2
    worker_a.invalidate("worker_a_clear")

    r_b = worker_b.get_or_compute("kb_search", {"q": "x"}, producer)
    assert calls["n"] == 3
    assert r_b["v"] == 3
    assert worker_b.version == worker_a.version == 1


def test_version_redis_outage_falls_back_local_and_cools_down(monkeypatch):
    broken = _BrokenRedis()
    monkeypatch.setattr(kb_cache_mod, "_get_redis_client", lambda: broken)
    cache = KBQueryCache()
    calls = {"n": 0}

    def producer():
        calls["n"] += 1
        return {"success": True, "v": calls["n"]}

    cache.get_or_compute("t", {"q": 1}, producer)
    cache.invalidate("outage_local")
    assert cache.get_or_compute("t", {"q": 1}, producer)["v"] == 2

    # 熔断窗口内反复读版本只打一次 Redis（不重复阻塞 socket_timeout）
    for _ in range(5):
        cache.version
    assert broken.calls == 1


def test_docs_cache_rebuilds_on_shared_version_change_with_same_count(monkeypatch):
    """全量文档缓存：chunk 总数不变但 KB 共享版本变化时也必须重新拉取。"""
    fake_redis = _FakeVersionRedis()
    monkeypatch.setattr(kb_cache_mod, "_get_redis_client", lambda: fake_redis)
    local_cache = KBQueryCache()
    monkeypatch.setattr(kb_cache_mod, "get_kb_query_cache", lambda: local_cache)

    monkeypatch.setattr(retriever, "_docs_cache", None)
    monkeypatch.setattr(retriever, "_docs_cache_count", -1)
    monkeypatch.setattr(retriever, "_docs_cache_version", None)

    class _VS:
        def count(self):
            return 1  # 数量始终不变

    class _ES:
        def __init__(self):
            self.search_calls = 0

        def search(self, **kwargs):
            self.search_calls += 1
            return {"hits": {"hits": [{"_source": {"content": f"版本内容 {self.search_calls}", "doc_name": "a.md"}}]}}

    fake_es = _ES()
    monkeypatch.setattr("app.rag.vector_store.get_vector_store", lambda: _VS())
    monkeypatch.setattr(retriever, "get_es", lambda: fake_es)

    d1 = retriever._get_all_docs_cached()
    d2 = retriever._get_all_docs_cached()
    assert fake_es.search_calls == 1 and d1 is d2

    # 模拟另一 worker 触发了知识库变更（本进程未走 invalidate_docs_cache）
    invalidate_kb_query_cache("other_worker_sync")
    d3 = retriever._get_all_docs_cached()
    assert fake_es.search_calls == 2
    assert "版本内容 2" in d3[0].page_content


class _FakeHashRedis:
    """模拟 Redis hash 存储：hincrby 真正累加到 hash，hgetall 读回（测存取闭环而非调用参数）。"""

    def __init__(self):
        self.hashes = {}

    def pipeline(self):
        return self

    def hincrby(self, key, field, n=1):
        h = self.hashes.setdefault(key, {})
        h[field] = str(int(h.get(field, 0)) + n)
        return self

    def expire(self, key, ttl):
        return self

    def execute(self):
        return []

    def hgetall(self, key):
        return dict(self.hashes.get(key, {}))


def test_tool_cache_metric_roundtrip_separate_from_answer_cache(monkeypatch):
    """存进去再读出来：命中率闭环可读，且答案层 answer_cache_hit/cache_source 不受影响。"""
    monkeypatch.setattr(kb_cache_mod, "_get_redis_client", lambda: None)
    fake_redis = _FakeHashRedis()
    monkeypatch.setattr(agent_metrics, "get_redis_sync", lambda: fake_redis)

    # 先记录一次普通 Agent 运行（非答案缓存命中），模拟真实混合流量
    agent_metrics.record_agent_run(
        intent="product_consult", uses_react=False,
        answer_cache_hit=False, latency_ms=120,
    )

    cache = KBQueryCache()
    cache.get_or_compute("kb_search", {"q": "a"}, lambda: {"success": True})
    cache.get_or_compute("kb_search", {"q": "a"}, lambda: {"success": True})
    cache.get_or_compute("kb_search", {"q": "b"}, lambda: {"success": False})

    summary = agent_metrics.read_tool_cache_metrics()
    assert summary["total"]["hits"] == 1
    assert summary["total"]["misses"] == 2
    assert summary["total"]["total"] == 3
    assert summary["total"]["hit_ratio"] == pytest.approx(1 / 3, abs=1e-4)
    assert summary["kb_search"]["hit_ratio"] == pytest.approx(1 / 3, abs=1e-4)

    # 同一天的答案层指标只有 runs=1，没有被工具缓存命中污染
    raw = agent_metrics.read_metrics()
    assert raw.get("runs") == 1
    assert raw.get("answer_cache_hit", 0) == 0
    assert not any(k.startswith("cache_source:") for k in raw)
