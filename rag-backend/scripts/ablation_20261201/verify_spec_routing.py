"""验证规格型 query 修复后是否走 kb_search 并返回知识库来源。

用法（cwd 为 rag-backend；需要 MySQL / ES / 商城 8082）：
  python scripts/ablation_20261201/verify_spec_routing.py
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "scripts" / "ablation_archive_20261107"
for path in (ROOT, ARCHIVE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

QUERIES = [
    "天玑 9300 芯片的平板有哪些",
    "能测心电图和血压趋势的智能手表",
    "戴着睡觉也没感觉的健康监测设备",
    "5500mAh 电池配 120W 快充的手机",
    "可以插存储卡扩容的平板电脑",
    "带 eSIM 独立打电话的智能手表",
]


def main():
    import run_cache_ablation as rca
    from app.config import settings

    settings.LLM_CACHE_ENABLED = False
    settings.LLM_CACHE_REDIS_ENABLED = False
    settings.LLM_CACHE_SEMANTIC_ENABLED = False
    settings.QUERY_CACHE_TTL_SECONDS = 0

    agent = rca.make_agent(4)
    rows = []
    for query in QUERIES:
        result = agent(query)
        rows.append({
            "query": query,
            "intent": result.get("intent"),
            "tool": result.get("current_tool"),
            "sources": len(result.get("sources") or []),
            "answer": (result.get("answer") or "")[:120],
        })
        print(json.dumps(rows[-1], ensure_ascii=False))
    print("走 kb_search:", sum(r["tool"] == "kb_search" for r in rows), "/", len(rows))
    print("有来源:", sum(r["sources"] > 0 for r in rows), "/", len(rows))


if __name__ == "__main__":
    main()
