"""OnnxReranker 的批处理与归一化测试（注入假 tokenizer/session，不加载模型）。"""
from types import SimpleNamespace

import numpy as np

from app.rag.retriever import OnnxReranker


class _FakeTokenizer:
    def __init__(self):
        self.calls = []

    def __call__(self, batch, padding, truncation, max_length, return_tensors):
        self.calls.append({"n": len(batch), "max_length": max_length})
        n = len(batch)
        return {
            "input_ids": np.ones((n, 4), dtype=np.int64),
            "attention_mask": np.ones((n, 4), dtype=np.int64),
            "token_type_ids": np.zeros((n, 4), dtype=np.int64),
        }


class _FakeSession:
    def __init__(self):
        self.pos = 0
        self.base = [-1.0, 1.0, 0.0]

    def get_inputs(self):
        return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

    def run(self, _outputs, feeds):
        assert "token_type_ids" not in feeds  # 模型没有声明的输入不喂
        n = feeds["input_ids"].shape[0]
        chunk = self.base[self.pos:self.pos + n]
        self.pos += n
        return [np.array([[x] for x in chunk], dtype=np.float32)]


def _make():
    r = object.__new__(OnnxReranker)
    r.max_length = 512
    r.micro_batch = 2
    r.tokenizer = _FakeTokenizer()
    r.session = _FakeSession()
    r._input_names = {i.name for i in r.session.get_inputs()}
    return r


def test_batches_and_applies_sigmoid():
    r = _make()
    scores = r.compute_score([["q", "a"], ["q", "b"], ["q", "c"]], batch_size=2, normalize=True)
    assert len(scores) == 3
    expected = [1 / (1 + np.exp(1.0)), 1 / (1 + np.exp(-1.0)), 0.5]
    assert np.allclose(scores, expected, atol=1e-5)
    assert [c["n"] for c in r.tokenizer.calls] == [2, 1]
    assert all(c["max_length"] == 512 for c in r.tokenizer.calls)


def test_normalize_false_returns_logits():
    r = _make()
    scores = r.compute_score([["q", "a"], ["q", "b"]], batch_size=16, normalize=False)
    assert scores == [-1.0, 1.0]


class _LenTokenizer:
    def __call__(self, batch, padding, truncation, max_length, return_tensors):
        lens = np.asarray([[len(pair[1])] for pair in batch], dtype=np.int64)
        return {"input_ids": lens, "attention_mask": np.ones_like(lens)}


class _LenSession:
    def get_inputs(self):
        return [SimpleNamespace(name="input_ids"), SimpleNamespace(name="attention_mask")]

    def run(self, _outputs, feeds):
        logits = feeds["input_ids"][:, 0].astype(np.float32) * 0.01
        return [logits.reshape(-1, 1)]


def test_length_sorted_micro_batches_preserve_original_score_order():
    r = object.__new__(OnnxReranker)
    r.max_length = 512
    r.micro_batch = 2
    r.tokenizer = _LenTokenizer()
    r.session = _LenSession()
    r._input_names = {i.name for i in r.session.get_inputs()}
    # 原始顺序长度 30/10/20；内部会按 10/20、30 分桶，输出仍按原始顺序
    scores = r.compute_score([["q", "x" * 30], ["q", "x" * 10], ["q", "x" * 20]],
                             batch_size=16, normalize=False)
    assert np.allclose(scores, [0.30, 0.10, 0.20])
