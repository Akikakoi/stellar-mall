"""v3 检索消融：在当前知识库快照上重跑 RRF 与 RRF+BGE，验证精排最低分截断与 ONNX 加速。

复用归档脚本的检索与指标实现，不修改原脚本，输出到 ablation_v3/ 的独立 JSON。
用法（cwd 为 rag-backend）：
  python scripts/ablation_v3/run_retrieval_v3.py --repeats 2 --seed 20261218
"""
from __future__ import annotations

import argparse
import json
import random
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "scripts" / "ablation_archive_20261107"
HERE = Path(__file__).resolve().parent
for path in (ROOT, ARCHIVE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import run_retrieval_ablation as harness  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path,
                        default=HERE / f"results_retrieval_{datetime.now():%Y%m%dT%H%M%S}_v3.json")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20261218)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--reranker-model-dir", default="",
                        help="可选：覆盖精排模型目录（如 data/models/bge-reranker-base）")
    parser.add_argument("--onnx-model-path", default="",
                        help="可选：覆盖 ONNX 模型路径")
    args = parser.parse_args()

    from app.config import settings
    from app.rag import retriever

    if args.reranker_model_dir:
        settings.RERANKER_MODEL_NAME = args.reranker_model_dir
    if args.onnx_model_path:
        settings.RERANKER_ONNX_MODEL_PATH = args.onnx_model_path

    queries = json.loads(harness.EVAL_SET.read_text(encoding="utf-8"))["queries"]
    if args.limit:
        queries = queries[:args.limit]
    corpus = harness.preflight(queries)
    if args.output.exists():
        raise SystemExit(f"拒绝覆盖已有产物: {args.output}")

    reranker = retriever._get_reranker()
    variant_names = [("rrf_hybrid", "rrf", False), ("rrf_hybrid_rerank", "rrf", True)]
    results = {
        "metadata": {
            **corpus,
            "repeats": args.repeats,
            "seed": args.seed,
            "metric_version": 2,
            "candidate_budget": harness.TOP_K,
            "latency_scope": "cold query embedding + ES + warm reranker; no HTTP",
            "reranker_impl": type(reranker).__name__ if reranker is not None else None,
            "reranker_min_score": settings.RERANKER_MIN_SCORE,
            "reranker_onnx_enabled": settings.RERANKER_ONNX_ENABLED,
            "reranker_onnx_model_path": settings.RERANKER_ONNX_MODEL_PATH,
            "reranker_model_dir": settings.RERANKER_MODEL_NAME,
            "reranker_max_length": settings.RERANKER_MAX_LENGTH,
            "frozen_criteria": "nDCG@5/MRR 对归档基线变化不超过噪声带 0.03；recall@12 不变（精排不改候选集）；精排延迟单独报告。",
            "generated_at": datetime.now(timezone.utc).isoformat(),
        },
        "variants": {},
    }
    harness.warmup()
    rng = random.Random(args.seed)
    for repeat in range(1, args.repeats + 1):
        order = list(variant_names)
        rng.shuffle(order)
        for name, mode, use_rerank in order:
            print(f"== repeat={repeat} variant={name} ==", flush=True)
            res = harness.eval_variant(queries, mode, use_rerank)
            for row in res["per_query"]:
                row["repeat"] = repeat
            results["variants"].setdefault(name, []).append(res)
            args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    results["status"] = "complete"
    args.output.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")

    for name, reps in results["variants"].items():
        for r, res in enumerate(reps, 1):
            print(name, r, json.dumps(res["summary"], ensure_ascii=False))
    print(f"结果已写入 {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
