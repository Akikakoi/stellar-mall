"""精排最低分截断测试（不加载真实模型）。"""
from types import SimpleNamespace

from app import config as app_config  # noqa: F401  确保 settings 配置已加载
from app.config import settings
from app.rag import retriever
from app.rag.retriever import _rerank_with_cross_encoder


class _FakeReranker:
    def __init__(self, scores):
        self._scores = scores

    def compute_score(self, pairs, batch_size=None, normalize=None):
        assert len(pairs) == len(self._scores)
        return self._scores


def _docs(n):
    return [SimpleNamespace(page_content=f"doc-{i}") for i in range(n)]


def test_low_score_docs_are_dropped_before_top_k(monkeypatch):
    monkeypatch.setattr(settings, "RERANKER_MIN_SCORE", 0.05)
    docs = _docs(6)
    # 顺序故意打乱：验证按分数排序后再截断
    scores = [0.02, 0.81, 0.00003, 0.33, 0.009, 0.57]
    ranked = _rerank_with_cross_encoder(_FakeReranker(scores), "q", docs, top_k=5)
    names = [d.page_content for d, _ in ranked]
    assert names == ["doc-1", "doc-5", "doc-3"]
    assert all(s >= 0.05 for _, s in ranked)


def test_all_below_floor_keeps_best_one(monkeypatch):
    monkeypatch.setattr(settings, "RERANKER_MIN_SCORE", 0.05)
    docs = _docs(3)
    ranked = _rerank_with_cross_encoder(_FakeReranker([0.001, 0.02, 0.003]), "q", docs, top_k=5)
    assert len(ranked) == 1
    assert ranked[0][0].page_content == "doc-1"
    assert ranked[0][1] == 0.02


def test_floor_zero_keeps_original_top_k(monkeypatch):
    monkeypatch.setattr(settings, "RERANKER_MIN_SCORE", 0.0)
    docs = _docs(6)
    scores = [0.02, 0.81, 0.00003, 0.33, 0.009, 0.57]
    ranked = _rerank_with_cross_encoder(_FakeReranker(scores), "q", docs, top_k=4)
    assert len(ranked) == 4
    assert [d.page_content for d, _ in ranked] == ["doc-1", "doc-5", "doc-3", "doc-0"]


def test_floor_applied_when_rerank_entrypoint_used(monkeypatch):
    monkeypatch.setattr(settings, "RERANKER_MIN_SCORE", 0.05)
    monkeypatch.setattr(retriever, "_get_reranker", lambda: _FakeReranker([0.01, 0.9, 0.004, 0.4]))
    ranked = retriever.rerank("q", _docs(4), top_k=3)
    assert [d.page_content for d, _ in ranked] == ["doc-1", "doc-3"]
