"""v3 L2 语义答案缓存独立复验（确认集 40 对 + 对抗集 20 对）。

复用归档 harness 的隔离与计量（独立 UUID Redis 前缀 + 独立 ES 索引、TTL、
FAQ/Bloom/SF 关闭），不修改原脚本，输出到 ablation_v3/ 独立 JSON。
用法（cwd 为 rag-backend，需 ES/Redis/MySQL + 后端 8082 + LLM 余额）：
  python scripts/ablation_v3/run_cache_v3.py --part confirm --limit 1   # 冒烟
  python scripts/ablation_v3/run_cache_v3.py --part confirm
  python scripts/ablation_v3/run_cache_v3.py --part adversarial
"""
from __future__ import annotations

import argparse
import json
import sys
import uuid
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "scripts" / "ablation_archive_20261107"
HERE = Path(__file__).resolve().parent
for path in (ROOT, ARCHIVE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import run_cache_ablation as harness  # noqa: E402

EVAL_SET = HERE / "eval_set_v3_cache.json"


def _p95(values):
    vals = sorted(values)
    if not vals:
        return None
    idx = min(len(vals) - 1, int(len(vals) * 0.95))
    return vals[idx]


def _answer_hits(phase):
    return sum(
        1 for row in phase["detail"]
        if (row.get("layers") or {}).get("l2", {}).get("answer", {}).get("hits", 0) > 0
    )


def _label_hits(phase, pairs):
    out = []
    for pair, row in zip(pairs, phase["detail"]):
        hit = (row.get("layers") or {}).get("l2", {}).get("answer", {}).get("hits", 0) > 0
        out.append({"id": pair["id"], "query": row["query"], "answer_hit": hit,
                    "ok": row["ok"], "latency_ms": row.get("latency_ms"),
                    "errors": row.get("errors", [])})
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--part", choices=("confirm", "adversarial", "all"), default="all")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--user-id", type=int, default=4)
    parser.add_argument("--drain-timeout", type=float, default=120.0)
    parser.add_argument("--ttl-seconds", type=int, default=7200)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()

    data = json.loads(EVAL_SET.read_text(encoding="utf-8"))
    confirm = data["confirm_pairs"]
    adversarial = data["adversarial_pairs"]
    if args.limit:
        confirm = confirm[:args.limit]
        adversarial = adversarial[:args.limit]

    run_id = uuid.uuid4().hex
    ts = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output = (args.output or HERE / f"results_cache_{args.part}_{ts}_v3.json").resolve()
    if output.exists():
        raise SystemExit(f"拒绝覆盖已有产物: {output}")

    from app.config import settings
    import app.rag.es_client as es_module
    import app.rag.llm_cache as cache
    from app.core.logger import logger

    # 兼容层：12-17 重构把语义缓存拆到 llm_cache_semantic，而归档 harness 仍按
    # llm_cache 模块全局变量切换隔离索引；这里恢复同名属性并让取 collection 走它们。
    cache._semantic_collection = None
    cache._semantic_available = False
    cache._sf_sync_map = {}

    def _v3_get_semantic_collection():
        if cache._semantic_collection is not None:
            return cache._semantic_collection if cache._semantic_available else None
        if not settings.LLM_CACHE_SEMANTIC_ENABLED:
            return None
        try:
            from app.rag.es_client import ESCacheCollection
            cache._semantic_collection = ESCacheCollection()
            cache._semantic_available = True
            return cache._semantic_collection
        except Exception:
            cache._semantic_available = False
            return None

    cache._get_semantic_collection = _v3_get_semantic_collection

    labels = ["seed", "l2_on", "l2_off"]
    if args.part in ("adversarial", "all"):
        labels += [f"adv{i:02d}" for i in range(1, len(adversarial) + 1)]
    targets = {label: harness.Target(run_id, label, uuid.uuid4().hex) for label in labels}

    report = {
        "version": "v3",
        "run_id": run_id,
        "part": args.part,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "output": str(output),
        "eval_set": str(EVAL_SET.relative_to(ROOT)),
        "eval_set_version": data["version"],
        "n_confirm": len(confirm),
        "n_adversarial": len(adversarial),
        "criteria": data["criteria"],
        "targets": [t.metadata() for t in targets.values()],
        "settings": {
            key: getattr(settings, key) for key in (
                "LLM_MODEL_NAME", "LLM_TEMPERATURE",
                "LLM_CACHE_SEMANTIC_RERANK_THRESHOLD",
                "LLM_CACHE_SEMANTIC_RERANK_THRESHOLD_EVIDENCE",
                "LLM_CACHE_SEMANTIC_K", "RERANKER_MIN_SCORE",
                "RERANKER_ONNX_ENABLED", "RERANKER_MAX_LENGTH",
            )
        },
        "boundary": "实验进程内调用 service/agent 层，不含 HTTP/SSE；FAQ/Bloom/SF 固定关闭；每阶段独立 UUID 前缀/索引。",
        "phases": [],
        "adversarial": [],
        "criteria_result": {},
    }

    def save():
        output.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    save()
    warnings = harness.WarningCapture()
    sink = logger.add(warnings, level="WARNING")
    try:
        with harness.Experiment(cache, es_module, settings, targets,
                                args.drain_timeout, args.ttl_seconds) as exp:
            import app.rag.retriever as retriever
            faq = harness.NoFAQ()
            with patch.object(retriever, "get_query_cache", lambda: faq):
                agent = harness.make_agent(args.user_id)
                import app.agent.nodes as nodes
                with patch.object(nodes, "get_query_cache", lambda: faq):
                    def phase(name, queries):
                        result = harness.run_phase(name, queries, agent, exp, warnings)
                        report["phases"].append(result)
                        save()
                        print(f"{name}: n={result['n_success']}/{result['n']} "
                              f"answer_l2={_answer_hits(result)} errors={sum(not r['ok'] for r in result['detail'])}",
                              flush=True)
                        if result["drain_failed"]:
                            raise RuntimeError("drain failed; refusing further cache state transition")
                        return result

                    all_queries = [p["seed_query"] for p in confirm]
                    if args.part in ("confirm", "all"):
                        all_queries += [p["paraphrase"] for p in confirm]
                    if args.part in ("adversarial", "all"):
                        all_queries += [p["seed_query"] for p in adversarial]
                        all_queries += [p["probe_query"] for p in adversarial]
                    report["warmup"] = harness.prepare_models(all_queries)
                    save()

                    if args.part in ("confirm", "all") and confirm:
                        seeds = [p["seed_query"] for p in confirm]
                        paras = [p["paraphrase"] for p in confirm]
                        exp.activate(targets["seed"], enabled=True, l1=True, l2=True)
                        seed_phase = phase("confirm_seed_populate", seeds)
                        exp.drain()
                        seed_snapshot = exp.stores.snapshot(targets["seed"])
                        if not seed_snapshot["redis"] or not seed_snapshot["es"]:
                            raise RuntimeError("empty seed snapshot")
                        digest = harness.snapshot_digest(seed_snapshot)
                        report["seed"] = {"sha256": digest,
                                          "redis_keys": len(seed_snapshot["redis"]),
                                          "es_docs": len(seed_snapshot["es"])}
                        report.setdefault("clone_hashes", {})
                        for label in ("l2_on", "l2_off"):
                            report["clone_hashes"][label] = exp.stores.clone(seed_snapshot, targets[label])
                        save()
                        l2_phase = None
                        for label, name, l2 in (("l2_on", "P2_l2_on_v3", True),
                                                ("l2_off", "P2b_l2_off_v3", False)):
                            exp.activate(targets[label], enabled=True, l1=True, l2=l2)
                            actual = harness.snapshot_digest(exp.stores.snapshot(targets[label]))
                            if actual != digest:
                                raise RuntimeError(f"{label} did not start from unchanged seed snapshot")
                            ph = phase(name, paras)
                            if l2:
                                l2_phase = ph
                        hits = _answer_hits(l2_phase)
                        ok_rows = [r for r in l2_phase["detail"] if r["ok"] and r.get("latency_ms") is not None]
                        lats = [r["latency_ms"] for r in ok_rows]
                        report["confirm"] = {
                            "n": len(confirm),
                            "seed_n_success": seed_phase["n_success"],
                            "seed_answer_l2_hits": _answer_hits(seed_phase),
                            "paraphrase_answer_l2_hits": hits,
                            "paraphrase_total": len(confirm),
                            "pass": hits >= data["criteria"]["confirm_answer_hit_min"],
                            "latency_avg_ms": sum(lats) / len(lats) if lats else None,
                            "latency_p95_ms": _p95(lats),
                            "hits": _label_hits(l2_phase, confirm),
                        }
                        report["criteria_result"]["confirm_hits_pass"] = report["confirm"]["pass"]
                        save()

                    if args.part in ("adversarial", "all") and adversarial:
                        adv_results = []
                        for i, pair in enumerate(adversarial, 1):
                            label = f"adv{i:02d}"
                            target = targets[label]
                            exp.stores.create(target)
                            exp.activate(target, enabled=True, l1=True, l2=True)
                            s_phase = phase(f"adv_{pair['id']}_seed", [pair["seed_query"]])
                            exp.drain()
                            p_phase = phase(f"adv_{pair['id']}_probe", [pair["probe_query"]])
                            row = p_phase["detail"][0]
                            hit = (row.get("layers") or {}).get("l2", {}).get("answer", {}).get("hits", 0) > 0
                            adv_results.append({
                                "id": pair["id"], "type": pair["type"],
                                "seed_query": pair["seed_query"],
                                "probe_query": pair["probe_query"],
                                "seed_answer_l2_hits": _answer_hits(s_phase),
                                "probe_answer_l2_hits": 1 if hit else 0,
                                "ok": row["ok"], "errors": row.get("errors", []),
                                "latency_ms": row.get("latency_ms"),
                                "pass": (not hit) and row["ok"],
                            })
                            print(f"adv {pair['id']}: probe_l2_hit={int(hit)} ok={row['ok']}",
                                  flush=True)
                        false_reuse = sum(a["probe_answer_l2_hits"] for a in adv_results)
                        report["adversarial"] = adv_results
                        report["adversarial_summary"] = {
                            "n": len(adv_results),
                            "false_reuse": false_reuse,
                            "pass": false_reuse <= data["criteria"]["adversarial_false_reuse_max"],
                        }
                        report["criteria_result"]["adversarial_pass"] = report["adversarial_summary"]["pass"]
                        save()
            report["final_metrics_snapshot"] = cache.get_cache_metrics()
    finally:
        logger.remove(sink)

    if report["criteria_result"]:
        report["passed"] = all(report["criteria_result"].values())
    save()
    print(json.dumps({"output": str(output), "criteria_result": report.get("criteria_result"),
                      "passed": report.get("passed")}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
