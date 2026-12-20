"""v3 Query Rewrite 生产正则触发审计（只读、不调用 LLM）。

直接 import 生产 app.agent.nodes._needs_pronoun_rewrite（与 check_params_node 同一个
正则），对 30 条冻结追问统计正则触发召回；同时报告 history 前置条件。
用法（cwd 为 rag-backend）：
  python scripts/ablation_v3/audit_rewrite_trigger_v3.py
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

EVAL_SET = HERE / "eval_set_v3_rewrite.json"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path,
                        default=HERE / "results_rewrite_trigger_audit_v3.json")
    args = parser.parse_args()
    if args.output.exists():
        raise SystemExit(f"拒绝覆盖已有产物: {args.output}")

    from app.agent import nodes
    from app.config import settings

    data = json.loads(EVAL_SET.read_text(encoding="utf-8"))
    queries = data["queries"]
    threshold = 0.90

    records = []
    for q in queries:
        context = q.get("context", "") or ""
        cue_match = nodes._PRONOUN_TRIGGER_RE.search(q["query"])
        pronoun_cue = nodes._needs_pronoun_rewrite(q["query"])
        entityless = nodes._needs_entityless_rewrite(q["query"])
        triggered = nodes._needs_rewrite_trigger(q["query"])
        reason = "pronoun_cue" if pronoun_cue else ("entityless_followup" if triggered else None)
        records.append({
            "id": q["id"],
            "phenomenon": q.get("phenomenon"),
            "query": q["query"],
            "context": context,
            "oracle": q["oracle"],
            "regex_triggered": pronoun_cue,
            "entityless_triggered": entityless,
            "triggered": triggered,
            "trigger_reason": reason,
            "has_product_entity": nodes._query_has_product_entity(q["query"]),
            "matched_cue": cue_match.group(0) if cue_match else None,
            "has_history": bool(context.strip()),
            "would_call_resolve_pronoun": bool(
                settings.QUERY_REWRITE_ENABLED and triggered and bool(context.strip())),
            "_precondition_note": "check_params_node 还要求 tool_name in (kb_search, product_search)；本题集为产品咨询，默认满足",
        })

    by_phenomenon = {}
    for ph in sorted({r["phenomenon"] for r in records}):
        subset = [r for r in records if r["phenomenon"] == ph]
        hit = sum(r["triggered"] for r in subset)
        by_phenomenon[ph] = {"n": len(subset), "triggered": hit,
                             "recall": hit / len(subset)}
    hits = sum(r["triggered"] for r in records)
    missed = [r for r in records if not r["triggered"]]
    recall = hits / len(records)
    out = {
        "version": "v3",
        "run_at": datetime.now(timezone.utc).isoformat(),
        "eval_set": str(EVAL_SET.relative_to(ROOT)),
        "eval_set_sha256": hashlib.sha256(EVAL_SET.read_bytes()).hexdigest(),
        "audit_scope": "production combined trigger (_needs_rewrite_trigger = pronoun cue OR entityless follow-up); history present + QUERY_REWRITE_ENABLED; no LLM call; tool_name precondition assumed from frozen KB product_consult set",
        "source": "app.agent.nodes._needs_rewrite_trigger / _needs_pronoun_rewrite / _needs_entityless_rewrite",
        "settings": {"QUERY_REWRITE_ENABLED": settings.QUERY_REWRITE_ENABLED},
        "summary": {
            "n": len(records), "triggered": hits, "missed": len(missed),
            "trigger_recall": recall, "threshold": threshold,
            "pass": recall >= threshold,
            "pronoun_triggered": sum(r["regex_triggered"] for r in records),
            "entityless_triggered": sum(r["entityless_triggered"] for r in records),
            "by_trigger_reason": dict(Counter(r["trigger_reason"] for r in records)),
            "by_phenomenon": by_phenomenon,
            "by_matched_cue": dict(Counter(r["matched_cue"] for r in records if r["matched_cue"])),
        },
        "misses": [{"id": r["id"], "phenomenon": r["phenomenon"],
                    "query": r["query"], "context": r["context"],
                    "reason": "no_trigger_rule_matched"}
                   for r in missed],
        "records": records,
    }
    out["criteria_result"] = {
        "trigger_recall_ge_0_90": recall >= threshold,
        "all_have_history": all(r["has_history"] for r in records),
    }
    out["passed"] = all(out["criteria_result"].values())
    args.output.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({
        "output": str(args.output),
        "summary": out["summary"],
        "misses": out["misses"],
        "criteria_result": out["criteria_result"],
        "passed": out["passed"],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
