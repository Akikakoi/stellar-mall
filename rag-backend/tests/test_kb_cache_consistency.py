"""KB 缓存一致性回归测试：只断言用户可观察的状态变化，不校验内部函数调用次数。"""
from __future__ import annotations

import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest

from app.api import admin as admin_api
from app.core.exceptions import BizError
from app.rag.kb_query_cache import get_kb_query_cache
from app.rag.retriever import _matches_tag_filter
from app.rag.vector_store import EsVectorStore, _split_tags
from app.schemas import KbDocUpdateReq
from app.services.kb_service import KbService


class _StatefulCache:
    """模拟带 get/put/clear 的缓存存储（测试外部可观察的读命中/未命中）。"""

    def __init__(self, seed: dict):
        self.store = dict(seed)

    def get(self, key):
        return self.store.get(key)

    def put(self, key, value):
        self.store[key] = value

    def clear(self):
        self.store.clear()


def _install_cache_sandbox(monkeypatch, faq_seed=None, llm_seed=None):
    faq = _StatefulCache(faq_seed or {})
    llm_store = dict(llm_seed or {})

    class _FakeLLMCache:
        async def invalidate_all(self):
            n = len(llm_store)
            llm_store.clear()
            return n

    monkeypatch.setattr("app.rag.llm_cache.get_llm_cache", lambda: _FakeLLMCache())
    monkeypatch.setattr("app.services.kb_service.get_query_cache", lambda: faq)
    monkeypatch.setattr("app.rag.retriever.get_query_cache", lambda: faq)
    monkeypatch.setattr(
        "app.services.kb_service.invalidate_llm_cache_nowait", llm_store.clear
    )
    return faq, llm_store


def test_admin_cache_clear_clears_llm_kb_and_faq(monkeypatch):
    """管理员清空缓存后：LLM 存储清空、FAQ 读不到旧值、KB 旧缓存不再返回。"""
    faq, llm_store = _install_cache_sandbox(
        monkeypatch, faq_seed={"q": "旧FAQ答案"}, llm_seed={"k": "旧LLM答案"}
    )
    kb_cache = get_kb_query_cache()
    params = {"query": "七天无理由退换吗", "top_k": 5, "tags_filter": None, "use_rerank": True}
    kb_cache.get_or_compute("kb_search", params, lambda: {"success": True, "ver": "v1"})
    # 确认当前确实命中旧缓存
    assert kb_cache.get_or_compute("kb_search", params, lambda: {"success": True, "ver": "v2"})["ver"] == "v1"

    resp = asyncio.run(admin_api.cache_clear(body={"layer": "all"}, current_user=SimpleNamespace(id=1)))

    assert resp["code"] == 0 and resp["data"]["cleared"] == 1
    assert llm_store == {}
    assert faq.get("q") is None
    fresh = kb_cache.get_or_compute("kb_search", params, lambda: {"success": True, "ver": "v2"})
    assert fresh["ver"] == "v2"


def test_admin_cache_clear_invalidates_other_worker_instance(monkeypatch):
    """共享版本后，另一 worker 实例本地缓存虽未被清，读到旧 key 也会自动 miss 重算。"""
    shared_kv = {}

    class _FakeRedis:
        def get(self, k):
            return None if k not in shared_kv else str(shared_kv[k])

        def incr(self, k):
            shared_kv[k] = int(shared_kv.get(k, 0)) + 1
            return shared_kv[k]

    monkeypatch.setattr("app.rag.kb_query_cache._get_redis_client", lambda: _FakeRedis())
    _install_cache_sandbox(monkeypatch)
    from app.rag.kb_query_cache import KBQueryCache
    other_worker = KBQueryCache()

    params = {"query": "保修政策"}
    other_worker.get_or_compute("kb_search", params, lambda: {"success": True, "ver": "old"})

    asyncio.run(admin_api.cache_clear(body=None, current_user=SimpleNamespace(id=1)))
    after = other_worker.get_or_compute("kb_search", params, lambda: {"success": True, "ver": "new"})
    assert after["ver"] == "new"


def _make_doc(**overrides):
    now = datetime.now()
    base = dict(
        id=12, filename="旧名.md", file_path="data/uploads/x.md", file_ext=".md",
        file_size=100, chunk_count=4, tags="旧标签", status="ready", error_msg=None,
        created_by=1, created_at=now, updated_at=now,
    )
    base.update(overrides)
    return SimpleNamespace(**base)


class _FakeDB:
    def __init__(self, doc):
        self.doc = doc
        self.commits = 0

    def query(self, *a, **kw):
        return self

    def filter(self, *a, **kw):
        return self

    def first(self):
        return self.doc

    def commit(self):
        self.commits += 1

    def refresh(self, obj):
        pass


class _StatefulVectorStore:
    """模拟 ES chunk 元数据存储：写入后检索过滤立刻按新元数据工作。"""

    def __init__(self, doc_name: str, tags: str):
        self.meta = {"doc_name": doc_name, "tags": _split_tags(tags)}
        self.fail = False

    def update_metadata_by_doc_id(self, doc_id, *, filename, tags):
        if self.fail:
            raise ConnectionError("ES down")
        self.meta["doc_name"] = filename
        self.meta["tags"] = _split_tags(tags)
        return 4


def test_update_doc_retrieval_and_caches_reflect_new_metadata(monkeypatch):
    """改标签/文件名后：标签过滤立即按新标签生效，旧 KB/FAQ/LLM 缓存均不再返回。"""
    doc = _make_doc()
    db = _FakeDB(doc)
    vs = _StatefulVectorStore("旧名.md", "旧标签")
    faq, llm_store = _install_cache_sandbox(
        monkeypatch, faq_seed={"q": "旧FAQ"}, llm_seed={"k": "旧LLM"}
    )
    monkeypatch.setattr("app.rag.vector_store.get_vector_store", lambda: vs)

    kb_cache = get_kb_query_cache()
    params = {"tags_filter": ["智能手机"], "keywords": ["充电"]}
    kb_cache.get_or_compute("kb_spec_compare", params, lambda: {"success": True, "tags_seen": ["旧标签"]})

    out = KbService(db).update_doc(12, KbDocUpdateReq(tags="智能手机", filename="新手机.md"))

    # ES 检索元数据对新标签可过滤命中、旧标签不再命中；商品名归属同步更新
    assert _matches_tag_filter(vs.meta, ["智能手机"]) is True
    assert _matches_tag_filter(vs.meta, ["旧标签"]) is False
    assert vs.meta["doc_name"] == "新手机.md"
    assert out["tags"] == "智能手机" and out["filename"] == "新手机.md"

    # 三层相关缓存里的旧内容全部读不到
    assert faq.get("q") is None
    assert llm_store == {}
    fresh = kb_cache.get_or_compute(
        "kb_spec_compare", params, lambda: {"success": True, "tags_seen": vs.meta["tags"]}
    )
    assert fresh["tags_seen"] == ["智能手机"]


def test_update_doc_es_failure_keeps_old_metadata_and_caches(monkeypatch):
    """ES 同步失败时：DB 不落新值、旧元数据不变、原有缓存不被误清。"""
    doc = _make_doc()
    db = _FakeDB(doc)
    vs = _StatefulVectorStore("旧名.md", "旧标签")
    vs.fail = True
    faq, llm_store = _install_cache_sandbox(
        monkeypatch, faq_seed={"q": "旧FAQ"}, llm_seed={"k": "旧LLM"}
    )
    monkeypatch.setattr("app.rag.vector_store.get_vector_store", lambda: vs)

    kb_cache = get_kb_query_cache()
    kb_cache.get_or_compute("kb_search", {"q": "缓存"}, lambda: {"success": True, "ver": "cached"})

    with pytest.raises(BizError):
        KbService(db).update_doc(12, KbDocUpdateReq(tags="智能手机", filename="新手机.md"))

    assert db.commits == 0
    assert doc.tags == "旧标签" and doc.filename == "旧名.md"
    assert vs.meta == {"doc_name": "旧名.md", "tags": ["旧标签"]}
    assert faq.get("q") == "旧FAQ" and llm_store == {"k": "旧LLM"}
    assert kb_cache.get_or_compute("kb_search", {"q": "缓存"}, lambda: {"success": True, "ver": "new"})["ver"] == "cached"


def test_update_doc_unchanged_or_clear_tags(monkeypatch):
    doc = _make_doc()
    db = _FakeDB(doc)
    vs = _StatefulVectorStore("旧名.md", "旧标签")
    faq, _ = _install_cache_sandbox(monkeypatch, faq_seed={"q": "FAQ"})
    monkeypatch.setattr("app.rag.vector_store.get_vector_store", lambda: vs)
    svc = KbService(db)

    # 提交相同内容不会误伤 FAQ 缓存
    svc.update_doc(12, KbDocUpdateReq(tags="旧标签", filename="旧名.md"))
    assert db.commits == 0 and faq.get("q") == "FAQ"

    # 空字符串清空标签后，旧标签过滤不再命中
    svc.update_doc(12, KbDocUpdateReq(tags=""))
    assert db.commits == 1 and doc.tags == ""
    assert _matches_tag_filter(vs.meta, ["旧标签"]) is False


def test_vector_store_update_metadata_by_doc_id(monkeypatch):
    captured = {}

    class _ES:
        def update_by_query(self, **kwargs):
            captured.update(kwargs)
            return {"updated": 5, "failures": [], "timed_out": False}

    monkeypatch.setattr("app.rag.vector_store.get_es", lambda: _ES())
    vs = EsVectorStore.__new__(EsVectorStore)
    n = vs.update_metadata_by_doc_id(12, filename="新手机.md", tags="智能手机, 数码")
    assert n == 5
    assert captured["index"] == "stellar_kb_chunks"
    assert captured["query"] == {"term": {"doc_id": "12"}}
    assert captured["refresh"] is True
    assert captured["script"]["params"] == {"doc_name": "新手机.md", "tags": ["智能手机", "数码"]}

    class _FailES:
        def update_by_query(self, **kwargs):
            return {"updated": 0, "failures": [{"cause": "script error"}], "timed_out": False}

    monkeypatch.setattr("app.rag.vector_store.get_es", lambda: _FailES())
    with pytest.raises(RuntimeError):
        vs.update_metadata_by_doc_id(12, filename="a.md", tags="t")


def test_admin_cache_stats_exposes_tool_cache_separately(monkeypatch):
    from app.agent import metrics as agent_metrics

    class _FakeRedis:
        def hgetall(self, key):
            return {
                "tool_cache:hits": "3", "tool_cache:misses": "1",
                "tool_cache:kb_search:hits": "3", "tool_cache:kb_search:misses": "1",
                "answer_cache_hit": "5", "cache_source:llm": "5",
            }

    monkeypatch.setattr(agent_metrics, "get_redis_sync", lambda: _FakeRedis())
    monkeypatch.setattr("app.rag.llm_cache.get_cache_metrics", lambda: {"l1_hits": 2, "l2_hits": 1})

    resp = asyncio.run(admin_api.cache_stats(current_user=SimpleNamespace(id=1)))
    data = resp["data"]
    assert data["tool_cache"]["total"]["hit_ratio"] == 0.75
    assert data["tool_cache"]["kb_search"]["total"] == 4
    assert data["l1_hits"] == 2 and data["l2_hits"] == 1
    assert "kb_query_cache" in data
