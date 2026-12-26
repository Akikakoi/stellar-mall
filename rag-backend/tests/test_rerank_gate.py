"""精排条件路由（歧义/高置信门控）测试。"""
from langchain_core.documents import Document

from app.agent.tools import kb_tool
from app.config import settings
from app.rag import retriever


def test_should_rerank_skips_only_high_confidence_agreement(monkeypatch):
    monkeypatch.setattr(settings, "RERANKER_GATE_ENABLED", True)
    monkeypatch.setattr(settings, "RERANKER_GATE_BM25_MARGIN_PCT", 12.0)
    assert retriever.should_rerank({"top1_agree": True, "bm25_margin_pct": 20.0}) is False
    assert retriever.should_rerank({"top1_agree": True, "bm25_margin_pct": 11.9}) is True
    assert retriever.should_rerank({"top1_agree": False, "bm25_margin_pct": 50.0}) is True
    assert retriever.should_rerank({}) is True
    assert retriever.should_rerank(None) is True


def test_should_rerank_switch_off_always_reranks(monkeypatch):
    monkeypatch.setattr(settings, "RERANKER_GATE_ENABLED", False)
    assert retriever.should_rerank({"top1_agree": True, "bm25_margin_pct": 99.0}) is True


def test_kb_search_impl_skips_or_calls_rerank_by_gate(monkeypatch):
    # 本用例验证同一 query 在门控特征变化时的分支，需关闭静态 KB 查询缓存避免第二次命中
    monkeypatch.setattr(settings, "KB_QUERY_CACHE_ENABLED", False)
    doc = Document(page_content="星耀 X100 电池 5000mAh",
                   metadata={"doc_name": "x.md", "chunk_index": 0})
    called = []
    state = {"info": {"top1_agree": True, "bm25_margin_pct": 20.0}}

    monkeypatch.setattr(kb_tool, "hybrid_retrieve_with_info",
                        lambda *a, **k: ([doc], state["info"]))
    monkeypatch.setattr(kb_tool, "rerank",
                        lambda *a, **k: called.append(a) or [(doc, 0.88)])

    res = kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=True)
    assert res["success"] and res["count"] == 1
    assert called == []
    assert res["sources"][0]["score"] == 1.0  # 门控跳过 → RRF 折算分

    state["info"] = {"top1_agree": False, "bm25_margin_pct": 2.0}
    res = kb_tool._kb_search_impl("星耀 X100 电池多大", top_k=5, use_rerank=True)
    assert len(called) == 1
    assert res["sources"][0]["score"] == 0.88
