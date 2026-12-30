"""修复后只重跑 Agent R 组（单轮，rerank 开/关）。

复用归档 harness，把 GROUP_D 置空，只保留 R 组 8 题 × 2 变体 × 2 轮。
用法（cwd 为 rag-backend；需要 ES / MySQL / 商城 8082）：
  python scripts/ablation_20261201/run_agent_r_after_fix.py
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "scripts" / "ablation_archive_20261107"
HERE = Path(__file__).resolve().parent
for path in (ROOT, ARCHIVE):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

import run_agent_e2e_ablation as harness  # noqa: E402

harness.GROUP_D = []

if __name__ == "__main__":
    sys.exit(harness.main([
        "--repeats", "2",
        "--seed", "20261201",
        "--output", str(HERE / "results_agent_r_20261203_after_c03fix.json"),
    ]))
