"""离线对比精排三态：torch fp32、ONNX INT8（512）、ONNX INT8（256）。

不依赖 ES / Redis / MySQL，只读本地知识库文档构造 12 个候选片段（对应
RETRIEVER_TOP_K=12），输出耗时与分数排序一致性到 JSON，供 v3 报告引用。

用法（cwd 为 rag-backend）：
  python scripts/ablation_v3/bench_rerank_onnx.py
"""
from __future__ import annotations

import glob
import json
import statistics
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODEL_DIR = ROOT / "data" / "models" / "bge-reranker-v2-m3"
ONNX_PATH = MODEL_DIR / "onnx" / "model_quantized.onnx"
OUT = ROOT / "scripts" / "ablation_v3" / "results_rerank_onnx_bench_v3.json"

QUERY = "星耀 X100 Pro Max 支持卫星通信吗"


def _build_pairs():
    files = sorted(glob.glob(str(ROOT / "data" / "uploads" / "*")))[:6]
    chunks = []
    for f in files:
        text = Path(f).read_text(encoding="utf-8", errors="ignore")
        chunks += [text[i:i + 700] for i in range(0, len(text), 700)][:2]
    chunks = (chunks * 3)[:12]
    return [[QUERY, c] for c in chunks]


def _ranks(vals):
    order = sorted(range(len(vals)), key=lambda i: vals[i], reverse=True)
    out = [0] * len(vals)
    for r, i in enumerate(order):
        out[i] = r
    return out


def main() -> int:
    import numpy as np
    import torch
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    import sys

    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    from app.rag.retriever import OnnxReranker

    pairs = _build_pairs()
    tokenizer = AutoTokenizer.from_pretrained(str(MODEL_DIR))

    def torch_scores():
        enc = tokenizer(pairs, padding=True, truncation=True, max_length=512,
                        return_tensors="pt")
        with torch.no_grad():
            logits = model(**enc).logits.squeeze(-1)
        return torch.sigmoid(logits).tolist()

    result = {
        "run_at": datetime.now(timezone.utc).isoformat(),
        "query": QUERY,
        "n_pairs": len(pairs),
        "note": "候选片段为本地上传文档前 12 个 700 字切片，仅验证推理加速与排序一致性，不代表检索质量。",
        "variants": [],
    }

    model = AutoModelForSequenceClassification.from_pretrained(str(MODEL_DIR))
    model.eval()
    torch_scores()  # 预热
    torch_times = []
    torch_vals = None
    for _ in range(3):
        t0 = time.perf_counter()
        torch_vals = torch_scores()
        torch_times.append(round((time.perf_counter() - t0) * 1000, 1))
    result["variants"].append({
        "name": "torch_fp32", "max_length": 512,
        "latency_ms": torch_times, "latency_ms_median": statistics.median(torch_times),
        "scores": [round(float(x), 5) for x in torch_vals],
    })
    del model

    onnx_vals_by_len = {}
    for max_len in (512, 256):
        reranker = OnnxReranker(str(ONNX_PATH), str(MODEL_DIR), max_length=max_len)
        reranker.compute_score(pairs, batch_size=16, normalize=True)  # 预热
        times, vals = [], None
        for _ in range(3):
            t0 = time.perf_counter()
            vals = reranker.compute_score(pairs, batch_size=16, normalize=True)
            times.append(round((time.perf_counter() - t0) * 1000, 1))
        onnx_vals_by_len[max_len] = vals
        result["variants"].append({
            "name": f"onnx_int8_ml{max_len}", "max_length": max_len,
            "latency_ms": times, "latency_ms_median": statistics.median(times),
            "scores": [round(float(x), 5) for x in vals],
        })

    base = onnx_vals_by_len[512]
    for v in result["variants"]:
        vals = v["scores"]
        v["rank_agreement_with_onnx512"] = sum(
            a == b for a, b in zip(_ranks(vals), _ranks(base))
        ) / len(base)
        v["max_abs_score_diff_vs_onnx512"] = round(
            float(np.max(np.abs(np.asarray(vals) - np.asarray(base)))), 5
        )

    OUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
