"""v3 E4 三判 runner：--set single 跑单轮 rerank 对照（full/no_rerank），
--set rewrite 跑 30 题多轮改写端到端复验（full/no_rewrite，两边 ONNX 精排相同）。

复用归档 harness 的隔离/补丁/运行逻辑，但精排改为严格 ONNX INT8 后端，
judge 改为三次独立调用并行 + 中位数，输出到 ablation_v3/ 独立 JSON。
用法（cwd 为 rag-backend；实跑需要 ES/Redis/MySQL + 后端 8082 + LLM 余额）：
  python scripts/ablation_v3/run_e4_v3.py --dry-run
  python scripts/ablation_v3/run_e4_v3.py --limit 1 --repeats 1   # 冒烟
  python scripts/ablation_v3/run_e4_v3.py --repeats 2
  python scripts/ablation_v3/run_e4_v3.py --set rewrite --repeats 2
  python scripts/ablation_v3/run_e4_v3.py --resume                # 续跑未完成文件
"""
from __future__ import annotations

import argparse
import hashlib
import json
import math
import random
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "scripts" / "ablation_archive_20261107"
HERE = Path(__file__).resolve().parent
for path in (ROOT, ARCHIVE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

EVAL_SET = HERE / "eval_set_v3_agent_single.json"
EVAL_SET_REWRITE = HERE / "eval_set_v3_rewrite_e2e.json"
GROUP = "S"
VARIANTS = ("full", "no_rerank")
BASELINE = "no_rerank"


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _mean(values):
    return sum(values) / len(values) if values else None


class StrictOnnxReranker:
    """脚本私有实例：严格 ONNX INT8，不静默回退 FlagReranker/余弦。"""

    def __init__(self, settings):
        self.settings = settings
        self.model = None

    def _ensure(self):
        if self.model is None:
            path = Path(self.settings.RERANKER_ONNX_MODEL_PATH)
            if not self.settings.RERANKER_ONNX_ENABLED or not path.is_file():
                raise RuntimeError(f"ONNX 精排不可用: enabled={self.settings.RERANKER_ONNX_ENABLED} "
                                   f"path={path}")
            from app.rag.retriever import OnnxReranker
            self.model = OnnxReranker(str(path), self.settings.RERANKER_MODEL_NAME,
                                      max_length=self.settings.RERANKER_MAX_LENGTH,
                                      micro_batch=self.settings.RERANKER_ONNX_MICRO_BATCH)
        return self.model

    def rerank(self, row, query, docs, top_k=None, disabled=False):
        docs = list(docs)
        top_k = self.settings.RERANK_TOP_K if top_k is None else top_k
        call = {"query": query, "candidate_count": len(docs), "top_k": top_k,
                "output_count": 0, "mode": "identity" if disabled else "ONNX_INT8_512",
                "candidate_metadata": [{"doc_name": d.metadata.get("doc_name"),
                                        "chunk_index": d.metadata.get("chunk_index")}
                                       for d in docs]}
        row["rerank_trace"].append(call)
        try:
            if disabled:
                ranked = [(d, 0.5) for d in docs[:top_k]]
            elif not docs:
                ranked = []
            else:
                model = self._ensure()
                row["rerank_attempts"] += 1
                scores = model.compute_score(
                    [[query, d.page_content] for d in docs],
                    batch_size=self.settings.RERANKER_BATCH_SIZE, normalize=True,
                )
                if len(scores) != len(docs) or not all(math.isfinite(float(s)) for s in scores):
                    raise ValueError("ONNX 精排分数数量不匹配或存在非有限分数")
                row["real_rerank_calls"] += 1
                ranked = sorted(zip(docs, scores), key=lambda ds: ds[1], reverse=True)[:top_k]
            call["output_count"] = len(ranked)
            return ranked
        except Exception as exc:
            call["error"] = str(exc)
            row["errors"].append({"stage": "rerank", "type": type(exc).__name__, "message": str(exc)})
            raise


def build_schedule(items, repeats, seed, limit=None, variants=VARIANTS, group=GROUP):
    use = items[:limit] if limit else items
    rng = random.Random(seed)
    schedule = []
    for repeat in range(1, repeats + 1):
        pairs = [(item, variant) for item in use for variant in variants]
        rng.shuffle(pairs)
        for item, variant in pairs:
            schedule.append({
                "order": len(schedule) + 1, "repeat": repeat, "group": group,
                "id": item["id"], "variant": variant, "item": dict(item),
            })
    return schedule


def _paired_by_id(rows, metric, baseline=BASELINE):
    """按 (id, variant) 对 repeats 求均值，再给 full - baseline 配对差值。"""
    grouped = {}
    for r in rows:
        if r["status"] != "ok":
            continue
        grouped.setdefault((r["id"], r["variant"]), []).append(r[metric])
    by_id = {}
    for (qid, variant), vals in grouped.items():
        by_id.setdefault(qid, {})[variant] = sum(vals) / len(vals)
    out = {}
    for qid, d in by_id.items():
        if "full" in d and baseline in d:
            out[qid] = d["full"] - d[baseline]
    return out


def _bootstrap_diffs(diffs_by_id, seed, iterations=5000):
    ids = sorted(diffs_by_id)
    if not ids:
        return None
    diffs = [diffs_by_id[i] for i in ids]
    rng = random.Random(seed)
    means = []
    for _ in range(iterations):
        sample = [diffs[rng.randrange(len(diffs))] for _ in diffs]
        means.append(sum(sample) / len(sample))
    means.sort()
    return {"n_ids": len(ids), "mean_diff": sum(diffs) / len(diffs),
            "ci_low": means[int(0.025 * iterations)],
            "ci_high": means[int(0.975 * iterations) - 1],
            "iterations": iterations}


def paired_bootstrap(rows, metric, seed, iterations=5000, baseline=BASELINE):
    return _bootstrap_diffs(_paired_by_id(rows, metric, baseline), seed, iterations)


def summarize_rows(rows, schedule, variants=VARIANTS):
    summaries = []
    for variant in variants:
        subset = [r for r in rows if r["variant"] == variant]
        valid = [r for r in subset if r["status"] == "ok"]
        kb = [r for r in valid if r.get("kb_tool_used")]
        agreement = sum(
            1 for r in valid
            if len({v["score"] for v in (r.get("judge_votes") or [])}) == 1
            and len(r.get("judge_votes") or []) == 3
        )
        summaries.append({
            "variant": variant,
            "n": len(subset),
            "expected_n": sum(1 for j in schedule if j["variant"] == variant),
            "error_count": sum(1 for r in subset if r["status"] != "ok"),
            "scored_n": len(valid),
            "avg_score": _mean([r["score"] for r in valid]),
            "judge_unanimous_n": agreement,
            "kb_scored_n": len(kb),
            "kb_avg_score": _mean([r["score"] for r in kb]),
            "latency_avg_ms": _mean([r["latency_ms"] for r in valid]),
            "nonempty_without_kb": sum(1 for r in subset if r.get("nonempty_without_kb")),
            "rerank_exercised_n": sum(1 for r in subset if r.get("rerank_exercised")),
            "rerank_attempts": sum(r.get("rerank_attempts", 0) for r in subset),
            "real_rerank_calls": sum(r.get("real_rerank_calls", 0) for r in subset),
        })
    return summaries


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--set", choices=("single", "rewrite"), default="single",
                        help="single=E4 单轮 rerank 对照；rewrite=30 题多轮改写端到端复验")
    parser.add_argument("--output", type=Path, default=None)
    parser.add_argument("--repeats", type=int, default=2)
    parser.add_argument("--seed", type=int, default=20261219)
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--ids", default="", help="逗号分隔的题目 ID（如 S22,S29 / R03,R12），只跑指定题")
    parser.add_argument("--judge_votes", type=int, default=3)
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if args.repeats < 1 or args.judge_votes < 1:
        raise SystemExit("repeats / judge_votes 必须 >= 1")

    if args.set == "rewrite":
        eval_set = EVAL_SET_REWRITE
        group = "D"
        variants = ("full", "no_rewrite")
        baseline = "no_rewrite"
        rerank_policy = "full=ONNX+rewrite on; no_rewrite=ONNX+rewrite off (both StrictOnnxReranker)"
    else:
        eval_set = EVAL_SET
        group = "S"
        variants = ("full", "no_rerank")
        baseline = "no_rerank"
        rerank_policy = "full=StrictOnnxReranker(ONNX INT8 512); no_rerank=identity top_k"
    if args.output is None:
        args.output = HERE / (
            f"results_agent_{'single' if args.set == 'single' else 'rewrite'}_"
            f"{datetime.now(timezone.utc):%Y%m%dT%H%M%SZ}_v3.json")

    data = json.loads(eval_set.read_text(encoding="utf-8"))
    items = data["queries"]
    if args.ids:
        wanted = [x.strip() for x in args.ids.split(",") if x.strip()]
        known = {x["id"] for x in items}
        unknown = [x for x in wanted if x not in known]
        if unknown:
            raise SystemExit(f"未知题目 ID: {unknown}")
        items = [x for x in items if x["id"] in set(wanted)]
    schedule = build_schedule(items, args.repeats, args.seed, args.limit or None,
                              variants=variants, group=group)
    eval_sha = _sha256(eval_set)
    n_agent = len(schedule)
    n_judge = n_agent * args.judge_votes
    if args.dry_run:
        print(json.dumps({
            "set": args.set, "group": group,
            "eval_set": str(eval_set.relative_to(ROOT)), "eval_sha256": eval_sha[:16],
            "n_queries": len(items[:args.limit] if args.limit else items),
            "repeats": args.repeats, "variants": list(variants), "baseline": baseline,
            "agent_calls": n_agent, "judge_calls": n_judge,
            "note": "judge 三判并行；agent 调用串行；不含 ONNX 预热与 HTTP",
        }, ensure_ascii=False, indent=2))
        return 0

    import run_agent_e2e_ablation as archive  # noqa: E402

    # 哪些行已经完成（支持续跑）；同时保留原先 schedule 校验。
    completed = False
    if args.output.exists():
        if not args.resume:
            raise SystemExit(f"拒绝覆盖已有产物: {args.output}（续跑请加 --resume）")
        out = json.loads(args.output.read_text(encoding="utf-8"))
        if out.get("eval_set_sha256") != eval_sha or out.get("seed") != args.seed \
                or out.get("repeats") != args.repeats or out.get("judge_votes") != args.judge_votes \
                or out.get("eval_set_kind") != args.set:
            raise SystemExit("续跑产物与当前 set/题集/seed/repeats/judge_votes 不一致，拒绝续跑")
        if out.get("schedule") != schedule:
            raise SystemExit("续跑产物的 schedule 与当前参数不一致，拒绝续跑")
        prior_status_complete = out.get("completed") is True or out.get("status") == "complete"
        prior_has_errors = any(r.get("status") != "ok" for r in out.get("rows", []))
        completed = prior_status_complete and not prior_has_errors
        if completed:
            print(json.dumps({"output": str(args.output), "status": "already complete"},
                             ensure_ascii=False, indent=2))
            return 0
        # 续跑只跳过成功行；上次因网络/API 中断的 error 行保留在历史里会被丢弃并重跑
        prior_rows = out.get("rows", [])
        dropped = [r for r in prior_rows if r.get("status") != "ok"]
        if dropped:
            out["dropped_error_rows_before_resume"] = int(
                out.get("dropped_error_rows_before_resume", 0) or 0) + len(dropped)
        rows = [r for r in prior_rows if r.get("status") == "ok"]
        out["rows"] = rows
    else:
        out = {
            "version": "v3",
            "run_id": hashlib.sha256(f"{eval_sha}:{time.time()}".encode()).hexdigest()[:16],
            "created_at": datetime.now(timezone.utc).isoformat(),
            "eval_set": str(eval_set.relative_to(ROOT)),
            "eval_set_kind": args.set,
            "eval_set_sha256": eval_sha,
            "seed": args.seed,
            "repeats": args.repeats,
            "limit": args.limit or None,
            "ids_filter": args.ids or None,
            "judge_votes": args.judge_votes,
            "judge_policy": f"{args.judge_votes} 次独立调用并行，取整数分数中位数；votes 与 raw 全部保留",
            "group": group,
            "variants": list(variants),
            "baseline_variant": baseline,
            "harness": "service/agent (not HTTP)",
            "cache_policy": "LLM/FAQ/query-embedding/docs bypass; reversible process-local patches",
            "latency_scope": "graph + ReAct; excludes ONNX warmup and judge; no HTTP/auth/SSE",
            "rerank_policy": rerank_policy,
            "criteria": data.get("criteria", {}),
            "schedule": schedule,
            "rows": [],
            "status": "running",
            "completed": False,
        }
        rows = []

    def checkpoint():
        out["rows"] = rows
        out["summaries"] = summarize_rows(rows, schedule, variants)
        out["row_count"] = len(rows)
        out["expected_row_count"] = len(schedule)
        out["error_count"] = sum(1 for r in rows if r.get("status") != "ok")
        out["finished_at"] = datetime.now(timezone.utc).isoformat()
        args.output.write_text(json.dumps(out, ensure_ascii=False, indent=2, default=str,
                                         allow_nan=False), encoding="utf-8")

    checkpoint()
    done = {(r["repeat"], r["id"], r["variant"]) for r in rows}
    try:
        rt = archive.load_runtime()
        out["models"] = {name: getattr(rt.settings, name) for name in (
            "LLM_MODEL_NAME", "LLM_TEMPERATURE", "RERANKER_MODEL_NAME", "RERANKER_DEVICE",
            "RERANKER_ONNX_ENABLED", "RERANKER_ONNX_MODEL_PATH", "RERANKER_MAX_LENGTH",
            "RERANKER_MIN_SCORE", "RETRIEVER_TOP_K", "RERANK_TOP_K",
        )}
        mall_token = rt.token.make_mall_user_token(user_id=4)
        backend = StrictOnnxReranker(rt.settings)

        # 严格 3 判：并行调用，全部解析成功才返回中位数；任何失败都抛出并记入 row.errors。
        def judge_three(rt_, item, answer, row):
            payload = {"context": item.get("context", ""), "query": item["query"],
                       "reference": item["reference"], "answer": answer,
                       "reference_conflict": archive.REFERENCE_CONFLICTS.get(item["id"])}
            messages = [
                rt_.messages.SystemMessage(content=archive.JUDGE_SYSTEM),
                rt_.messages.HumanMessage(content=json.dumps(payload, ensure_ascii=False)),
            ]

            def one(idx):
                resp = rt_.llm.get_langchain_chat().invoke(messages)
                raw = resp.content if hasattr(resp, "content") else str(resp)
                parsed = archive.parse_judgment(raw)
                return {"vote": idx + 1, "raw": raw, "score": parsed["score"], "reason": parsed["reason"]}

            if args.judge_votes == 1:
                votes = [one(0)]
            else:
                with ThreadPoolExecutor(max_workers=args.judge_votes) as pool:
                    votes = list(pool.map(one, range(args.judge_votes)))
            ordered = sorted(votes, key=lambda v: v["score"])
            median = ordered[len(ordered) // 2]
            return {
                "score": median["score"],
                "reason": median["reason"],
                "judge_raw": [v["raw"] for v in votes],
                "judge_votes": votes,
            }

        archive.judge = judge_three
        # 原归档 summary 会按 R/D 分组；直接复用 run_sample，汇总由本脚本做。
        archive.REFERENCE_CONFLICTS = {}

        warmup_row = {"rerank_trace": [], "errors": [], "rerank_attempts": 0, "real_rerank_calls": 0}
        warmup_start = time.perf_counter()
        backend.rerank(warmup_row, "模型预热", [
            archive.SimpleNamespace(page_content="手机产品参数", metadata={}) for _ in range(4)
        ], top_k=1)
        out["warmup_ms"] = (time.perf_counter() - warmup_start) * 1000
        out["warmup_errors"] = warmup_row["errors"]

        for job in schedule:
            key = (job["repeat"], job["id"], job["variant"])
            if key in done:
                continue
            row = archive.run_sample(rt, job, mall_token, backend)
            rows.append(row)
            done.add(key)
            checkpoint()
            print(f"[{job['order']}/{len(schedule)}] repeat={job['repeat']} {job['variant']} "
                  f"{job['id']} {row['status']} score={row['score']} "
                  f"KB={row['kb_tool_used']} BGE/ONNX={row['real_rerank_calls']} "
                  f"lat={row['latency_ms']:.0f}ms", flush=True)

        out["completed"] = True
        out["status"] = "complete"
        out["completed_at"] = datetime.now(timezone.utc).isoformat()
    except (Exception, KeyboardInterrupt) as exc:
        out["fatal_error"] = {"type": type(exc).__name__, "message": str(exc)}
        out["status"] = "interrupted"

    # 汇总 + 配对 bootstrap
    out["summaries"] = summarize_rows(rows, schedule, variants)
    out["paired"] = {}
    valid_pairs = {}
    for metric in ("score", "latency_ms"):
        diffs = _paired_by_id(rows, metric, baseline)
        valid_pairs[metric] = len(diffs)
        out["paired"][metric] = paired_bootstrap(rows, metric, args.seed, baseline=baseline)
    out["pairs_summary"] = {
        "valid_pairs": valid_pairs.get("score", 0),
        "expected_pairs": sum(1 for j in schedule if j["variant"] == "full"),
        "baseline_variant": baseline,
    }
    # 两个变体都走 KB 的子集；同样先对 repeats 求均值再配对
    kb_rows = [r for r in rows if r["status"] == "ok" and r.get("kb_tool_used")]
    kb_diff_by_id = _paired_by_id(kb_rows, "score", baseline)
    kb_lat_by_id = _paired_by_id(kb_rows, "latency_ms", baseline)
    kb_pairs = []
    for qid in sorted(kb_diff_by_id):
        kb_pairs.append({"id": qid, "diff": kb_diff_by_id[qid],
                         "latency_diff_ms": kb_lat_by_id.get(qid)})
    out["kb_pairs"] = kb_pairs
    out["kb_pairs_summary"] = _bootstrap_diffs(kb_diff_by_id, args.seed)

    # 敏感性 1：剔除“两变体所有 repeat 都得 0 分”的题（通常是路由/标签缺失，非精排差异）
    by_id_scores = {}
    for r in rows:
        if r["status"] == "ok":
            by_id_scores.setdefault(r["id"], {}).setdefault(r["variant"], []).append(r["score"])
    all_zero_ids = sorted(
        qid for qid, d in by_id_scores.items()
        if d.get("full") and d.get(baseline)
        and all(s == 0 for s in d["full"] + d[baseline])
    )
    sens_rows = [r for r in rows if r["id"] not in all_zero_ids]
    out["sensitivity_excluding_all_zero"] = {
        "excluded_ids": all_zero_ids,
        "score": _bootstrap_diffs(_paired_by_id(sens_rows, "score", baseline), args.seed),
        "latency_ms": _bootstrap_diffs(_paired_by_id(sens_rows, "latency_ms", baseline), args.seed),
    }
    # 敏感性 2：只保留实际触发过精排 trace 的题
    rr_ids = sorted({r["id"] for r in rows if r.get("rerank_exercised")})
    rr_rows = [r for r in rows if r["id"] in rr_ids]
    out["rerank_exercised_summary"] = {
        "ids": rr_ids,
        "score": _bootstrap_diffs(_paired_by_id(rr_rows, "score", baseline), args.seed),
        "latency_ms": _bootstrap_diffs(_paired_by_id(rr_rows, "latency_ms", baseline), args.seed),
    }

    all_three = all(
        len(r.get("judge_votes") or []) == args.judge_votes
        for r in rows if r.get("status") == "ok"
    ) if rows else False
    score_ci = (out["paired"].get("score") or {}).get("ci_low")
    out["criteria_result"] = {
        "score_ci_lower_gt_zero": bool(score_ci is not None and score_ci > 0),
        "all_ok_rows_have_all_votes": all_three,
        "no_row_errors": out["error_count"] == 0 and len(rows) == len(schedule),
        "non_kb_routes_reported": True,
        "item_level_pairs_reported": True,
        "primary_comparison": f"full_minus_{baseline}",
    }
    out["passed"] = bool(out["completed"] and all(out["criteria_result"].values()))
    checkpoint()
    print(json.dumps({k: out.get(k) for k in (
        "row_count", "expected_row_count", "error_count", "completed",
        "summaries", "paired", "kb_pairs_summary", "criteria_result", "passed",
    )}, ensure_ascii=False, indent=2))
    print(f"结果已写入 {args.output}")
    return 0 if out["completed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
