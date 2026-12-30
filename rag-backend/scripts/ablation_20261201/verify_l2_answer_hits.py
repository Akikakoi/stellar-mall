"""核验 P2_l2_on 答案层命中的缓存答案与关缓存重跑结果是否一致。

输入是本轮 run_cache_ablation.py 的结果 JSON。只对 L2 答案层命中的行重跑，
关闭 L1/L2/FAQ；输出同目录 verify_l2_answer_hits_*.json。

用法（cwd 为 rag-backend）：
  python scripts/ablation_20261201/verify_l2_answer_hits.py
"""
from __future__ import annotations

import argparse
import difflib
import json
import sys
import time
import uuid
from contextlib import ExitStack
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "scripts" / "ablation_archive_20261107"
HERE = Path(__file__).resolve().parent
for path in (ROOT, ARCHIVE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--cache-result", type=Path,
                        default=HERE / "results_cache_20261201.json")
    parser.add_argument("--output", type=Path)
    parser.add_argument("--user-id", type=int, default=4)
    args = parser.parse_args()

    source = json.loads(args.cache_result.read_text(encoding="utf-8"))
    phase = next((p for p in source["phases"] if p["phase"] == "P2_l2_on"), None)
    if phase is None:
        raise SystemExit("P2_l2_on phase not found")
    rows = [row for row in phase["detail"]
            if (row.get("layers") or {}).get("l2", {}).get("answer", {}).get("hits", 0) > 0]
    if not rows:
        raise SystemExit("P2_l2_on has no answer-layer hits to verify")

    import run_cache_ablation as rca
    from app.config import settings
    import app.rag.retriever as retriever
    import app.agent.nodes as nodes

    settings.LLM_CACHE_ENABLED = False
    settings.LLM_CACHE_REDIS_ENABLED = False
    settings.LLM_CACHE_SEMANTIC_ENABLED = False
    settings.QUERY_CACHE_TTL_SECONDS = 0
    faq = rca.NoFAQ()

    details = []
    with ExitStack() as stack:
        stack.enter_context(patch.object(retriever, "get_query_cache", lambda: faq))
        stack.enter_context(patch.object(nodes, "get_query_cache", lambda: faq))
        agent = rca.make_agent(args.user_id)
        for row in rows:
            query = row["query"]
            cached_answer = row.get("answer", "")
            start = time.perf_counter()
            fresh = agent(query)
            fresh_answer = fresh.get("answer", "") if isinstance(fresh, dict) else ""
            details.append({
                "query": query,
                "cached_answer": cached_answer,
                "fresh_answer": fresh_answer,
                "cached_sources": len((row.get("result") or {}).get("sources") or []),
                "fresh_sources": len(fresh.get("sources") or []) if isinstance(fresh, dict) else 0,
                "fresh_intent": fresh.get("intent") if isinstance(fresh, dict) else None,
                "fresh_tool": fresh.get("current_tool") if isinstance(fresh, dict) else None,
                "identical": cached_answer.strip() == fresh_answer.strip(),
                "text_ratio": difflib.SequenceMatcher(None, cached_answer, fresh_answer).ratio(),
                "latency_ms": (time.perf_counter() - start) * 1000,
            })

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S_%fZ")
    output = (args.output or HERE / f"verify_l2_answer_hits_{timestamp}_{uuid.uuid4().hex[:8]}.json").resolve()
    report = {
        "source": str(args.cache_result), "phase": "P2_l2_on", "n": len(details),
        "details": details,
        "caveats": [
            "关闭缓存重跑，答案仍可能因 LLM 采样与工具结果波动而不同",
            "text_ratio 只作辅助，正确性需人工阅读 cached_answer / fresh_answer",
        ],
    }
    with output.open("x", encoding="utf-8") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
    for item in details:
        print(f"- {item['query']}")
        print(f"  identical={item['identical']} ratio={item['text_ratio']:.3f} "
              f"tool={item['fresh_tool']} sources={item['fresh_sources']}")
        print(f"  cached: {item['cached_answer'][:100]}")
        print(f"  fresh : {item['fresh_answer'][:100]}")
    print(f"saved: {output}")


if __name__ == "__main__":
    main()
