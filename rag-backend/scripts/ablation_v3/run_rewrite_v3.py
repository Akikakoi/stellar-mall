"""v3 Query Rewrite 扩题（30 题，raw / rewrite_on / oracle）检索消融。

复用归档脚本的检索与改写实现，不改原脚本；输出到 ablation_v3/ 独立 JSON。
用法（cwd 为 rag-backend；实跑需要 ES/Redis/MySQL + 改写 LLM 余额）：
  python scripts/ablation_v3/run_rewrite_v3.py --dry-run
  python scripts/ablation_v3/run_rewrite_v3.py --limit 1 --repeats 1   # 冒烟
  python scripts/ablation_v3/run_rewrite_v3.py --repeats 2
  python scripts/ablation_v3/run_rewrite_v3.py --resume                # 续跑未完成文件
"""
from __future__ import annotations

import argparse
import hashlib
import json
import random
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "scripts" / "ablation_archive_20261107"
HERE = Path(__file__).resolve().parent
for path in (ROOT, ARCHIVE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

EVAL_SET = HERE / "eval_set_v3_rewrite.json"
VARIANTS = ("raw", "rewrite_on", "oracle")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _mean(rows, field):
    vals = [r[field] for r in rows if r.get(field) is not None]
    return sum(vals) / len(vals) if vals else None


def summarize_variant(rows, name):
    return {
        "variant": name,
        "n": len(rows),
        "recall12": _mean(rows, "recall12"),
        "mrr": _mean(rows, "mrr"),
        "ndcg5": _mean(rows, "ndcg5"),
        "latency_avg_ms": _mean(rows, "latency_ms"),
        "rewrite_ms_avg": _mean(rows, "rewrite_ms"),
    }


def _per_question(rows, repeat_ids):
    """按 (variant, id) 先对 repeats 求均值，供按独立问题重采样。"""
    out = {}
    for r in rows:
        out.setdefault((r["id"], r["variant"]), []).append(r)
    return {k: {m: sum(x[m] for x in v) / len(v)
                for m in ("recall12", "mrr", "ndcg5", "latency_ms")} for k, v in out.items()}


def paired_bootstrap(rows, variant_a, variant_b, metric, ids, seed, iterations=5000):
    """paired bootstrap：b - a，同题内先平均 repeat，再按独立问题有放回抽样。"""
    grouped = _per_question(rows, None)
    diffs = []
    for qid in ids:
        a = grouped.get((qid, variant_a), {}).get(metric)
        b = grouped.get((qid, variant_b), {}).get(metric)
        if a is None or b is None:
            continue
        diffs.append(b - a)
    if not diffs:
        return None
    rng = random.Random(seed)
    means = []
    for _ in range(iterations):
        sample = [diffs[rng.randrange(len(diffs))] for _ in diffs]
        means.append(sum(sample) / len(sample))
    means.sort()
    lo = means[int(0.025 * iterations)]
    hi = means[int(0.975 * iterations) - 1]
    return {"n": len(diffs), "mean_diff": sum(diffs) / len(diffs),
            "ci_low": lo, "ci_high": hi, "iterations": iterations}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path,
                        default=HERE / f"results_rewrite_{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_v3.json")
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20261219)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.repeats < 1:
        raise SystemExit("repeats 必须 >= 1")

    data = json.loads(EVAL_SET.read_text(encoding="utf-8"))
    queries = data["queries"]
    if args.limit:
        queries = queries[:args.limit]
    eval_sha = _sha256(EVAL_SET)

    if args.dry_run:
        print(json.dumps({
            "eval_set": str(EVAL_SET.relative_to(ROOT)), "eval_sha256": eval_sha[:16],
            "n_queries": len(queries), "repeats": args.repeats,
            "variants": list(VARIANTS),
            "retrieval_evals": len(queries) * len(VARIANTS) * args.repeats,
            "rewrite_llm_calls": len(queries) * args.repeats,
            "oracle_retrieval_evals": len(queries) * args.repeats,
            "estimated_wall_minutes_at_6s_per_eval": round(
                len(queries) * len(VARIANTS) * args.repeats * 6 / 60, 1),
        }, ensure_ascii=False, indent=2))
        return 0

    import run_rewrite_ablation as archive_rewrite  # noqa: E402

    from app.config import settings  # noqa: E402

    corpus = archive_rewrite.preflight(queries)
    eval_sha_full = _sha256(EVAL_SET)

    complete = False
    if args.output.exists():
        if not args.resume:
            raise SystemExit(f"拒绝覆盖已有产物: {args.output}（续跑请加 --resume）")
        out = json.loads(args.output.read_text(encoding="utf-8"))
        if out.get("eval_set_sha256") != eval_sha_full:
            raise SystemExit("续跑文件与当前题集 sha256 不一致，拒绝续跑")
        if out.get("seed") != args.seed or out.get("repeats") != args.repeats:
            raise SystemExit("续跑文件的 seed/repeats 与参数不一致，拒绝续跑")
        complete = out.get("status") == "complete"
        if complete:
            print(json.dumps(out.get("summary"), ensure_ascii=False, indent=2))
            print(f"该产物已完成，拒绝覆盖: {args.output}")
            return 0
    else:
        out = {
            "version": "v3",
            "run_id": hashlib.sha256(f"{eval_sha_full}:{time.time()}".encode()).hexdigest()[:16],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "eval_set": str(EVAL_SET.relative_to(ROOT)),
            "eval_set_sha256": eval_sha_full,
            "seed": args.seed,
            "repeats": args.repeats,
            "limit": args.limit or None,
            "status": "running",
            "metadata": {
                **corpus,
                "eval_sha256": eval_sha_full,
                "metric_version": 2,
                "retrieval_mode": "rrf_hybrid + rerank (ONNX INT8 512)",
                "rewrite_scope": "forced _resolve_pronoun helper, not production trigger coverage",
                "latency_scope": "cold embedding + ES + warm reranker + rewrite LLM (rewrite_on only)",
                "llm_cache_enabled": False,
                "criteria": data.get("criteria", {}),
            },
            "results": {name: [] for name in VARIANTS},
            "rewrites": [],
        }
        out["metadata"].update({k: getattr(settings, k) for k in (
            "LLM_MODEL_NAME", "LLM_TEMPERATURE", "RERANKER_MIN_SCORE",
            "RERANKER_ONNX_ENABLED", "RERANKER_MAX_LENGTH", "RETRIEVER_TOP_K",
        )})
        args.output.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    def save():
        args.output.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")

    done = {(r["repeat"], r["id"], r["variant"]) for name in VARIANTS for r in out["results"][name]}
    archive_rewrite.warmup()
    previous_cache = settings.LLM_CACHE_ENABLED
    settings.LLM_CACHE_ENABLED = False
    rng = random.Random(args.seed)
    try:
        for repeat in range(1, args.repeats + 1):
            for q in queries:
                order = list(VARIANTS)
                rng.shuffle(order)
                for name in order:
                    if (repeat, q["id"], name) in done:
                        continue
                    query = q["oracle"] if name == "oracle" else q["query"]
                    rewrite_ms = 0.0
                    if name == "rewrite_on":
                        started = time.perf_counter()
                        query = archive_rewrite.rewrite_with_evidence(query, f"用户: {q['context']}")
                        rewrite_ms = (time.perf_counter() - started) * 1000
                        out["rewrites"].append({
                            "id": q["id"], "repeat": repeat, "raw": q["query"],
                            "rewritten": query, "rewrite_ms": rewrite_ms,
                        })
                    row = archive_rewrite.eval_one(query, q)
                    row.update({
                        "repeat": repeat, "variant": name, "phenomenon": q.get("phenomenon"),
                        "rewrite_ms": rewrite_ms,
                    })
                    row["latency_ms"] = row["latency_ms"] + rewrite_ms
                    out["results"][name].append(row)
                    done.add((repeat, q["id"], name))
                    save()
                    print(f"repeat={repeat} {q['id']} {name}: recall={row['recall12']:.3f} "
                          f"MRR={row['mrr']:.3f} nDCG={row['ndcg5']:.3f} "
                          f"lat={row['latency_ms']:.0f}ms", flush=True)
    finally:
        settings.LLM_CACHE_ENABLED = previous_cache

    ids = [q["id"] for q in queries]
    rows = [r for name in VARIANTS for r in out["results"][name]]
    out["summary"] = [summarize_variant(out["results"][name], name) for name in VARIANTS]
    out["by_repeat"] = {
        str(rep): [summarize_variant([r for r in out["results"][name] if r["repeat"] == rep], name)
                   for name in VARIANTS]
        for rep in range(1, args.repeats + 1)
    }
    out["comparisons"] = {}
    for a, b in (("raw", "rewrite_on"), ("raw", "oracle"), ("rewrite_on", "oracle")):
        key = f"{b}_minus_{a}"
        out["comparisons"][key] = {
            metric: paired_bootstrap(rows, a, b, metric, ids, args.seed)
            for metric in ("recall12", "mrr", "ndcg5", "latency_ms")
        }
    ndcg_cmp = out["comparisons"]["rewrite_on_minus_raw"]["ndcg5"]
    out["criteria_result"] = {
        "ndcg5_rewrite_vs_raw_ci_lower_gt_zero": bool(
            ndcg_cmp and ndcg_cmp["ci_low"] > 0),
        "oracle_gap_reported": True,
        "rewrite_latency_reported": True,
    }
    out["passed"] = all(out["criteria_result"].values())
    out["rewrite_attempts"] = len(out["rewrites"])
    out["status"] = "complete"
    out["completed_at"] = datetime.now(timezone.utc).isoformat()
    save()
    print(json.dumps({"summary": out["summary"], "comparisons": out["comparisons"],
                      "criteria_result": out["criteria_result"], "passed": out["passed"]},
                     ensure_ascii=False, indent=2))
    print(f"结果已写入 {args.output}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
