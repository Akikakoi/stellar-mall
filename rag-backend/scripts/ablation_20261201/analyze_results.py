"""汇总本轮消融结果并计算配对 bootstrap 区间。

只用标准库；读取同目录 results_*.json，输出可直接粘进报告的 Markdown 表。
用法（cwd 为 rag-backend）：
  python scripts/ablation_20261201/analyze_results.py
"""
from __future__ import annotations

import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
SEED = 20261201
BOOTSTRAP = 5000


def load(name):
    path = HERE / name
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def mean(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def bootstrap_ci(values, seed=SEED, n=BOOTSTRAP):
    values = [v for v in values if v is not None]
    if not values:
        return (None, None)
    rng = random.Random(seed)
    means = []
    for _ in range(n):
        sample = [values[rng.randrange(len(values))] for _ in values]
        means.append(sum(sample) / len(sample))
    means.sort()
    return (means[int(n * 0.025)], means[int(n * 0.975)])


def fmt(value, digits=3):
    return "—" if value is None else f"{value:.{digits}f}"


def by_id(rows, metric):
    """同一问题两轮先平均，返回 id -> 差值序列（只保留有值的轮次）。"""
    grouped = {}
    for row in rows:
        if row.get("status") not in (None, "ok"):
            continue
        if row.get("reference_conflict"):
            continue
        key = (row.get("id"), row.get("repeat"))
        grouped.setdefault(key, {})[row.get("variant")] = row
    per_id = {}
    for (item_id, _repeat), pair in grouped.items():
        if pair.get("full") is None or pair.get("ablated") is None:
            continue
        full, ablated = pair["full"], pair["ablated"]
        if not isinstance(full.get(metric), (int, float)) or not isinstance(ablated.get(metric), (int, float)):
            continue
        per_id.setdefault(item_id, []).append(full[metric] - ablated[metric])
    return {item_id: sum(vals) / len(vals) for item_id, vals in per_id.items()}


def paired_report(title, deltas, digits=3):
    values = list(deltas.values())
    low, high = bootstrap_ci(values)
    print(f"| {title} | {len(values)} | {fmt(mean(values), digits)} | [{fmt(low, digits)}, {fmt(high, digits)}] |")


def retrieval_section(data):
    if not data:
        return
    print("\n### 检索（40 题 × 2 轮）\n")
    print("| 变体 | recall@12 | MRR | nDCG@5 | 平均延迟 ms | 精排 ms |")
    print("|---|---:|---:|---:|---:|---:|")
    names = ["bm25_only", "vector_only", "rrf_hybrid", "rrf_hybrid_rerank"]
    for name in names:
        reps = data["variants"][name]
        print(f"| {name} | {mean(r['summary']['recall12'] for r in reps):.4f} | "
              f"{mean(r['summary']['mrr'] for r in reps):.4f} | "
              f"{mean(r['summary']['ndcg5'] for r in reps):.4f} | "
              f"{mean(r['summary']['latency_avg_ms'] for r in reps):.0f} | "
              f"{mean(r['summary']['rerank_ms_avg'] for r in reps):.0f} |")

    print("\n按题型 recall@12：\n")
    types = ["exact", "semantic", "multi_constraint", "multi_turn"]
    print("| 变体 | " + " | ".join(types) + " |")
    print("|---|" + "---:|" * len(types))
    for name in names:
        reps = data["variants"][name]
        cells = []
        for t in types:
            vals = [r["by_type"].get(t, {}).get("recall12") for r in reps]
            cells.append(fmt(mean(v for v in vals if v is not None)))
        print(f"| {name} | " + " | ".join(cells) + " |")

    print("\n配对差值（同题两轮平均后按 40 题 bootstrap，5000 次）：\n")
    print("| 对比 | n | 平均差值 | 95% 区间 |")
    print("|---|---:|---:|---|")
    for left, right in [("rrf_hybrid_rerank", "rrf_hybrid"), ("rrf_hybrid", "bm25_only")]:
        rows = []
        for rep in data["variants"][left]:
            for row in rep["per_query"]:
                rows.append({"id": row["id"], "repeat": row["repeat"], "variant": "full",
                             "status": "ok", **row})
        for rep in data["variants"][right]:
            for row in rep["per_query"]:
                rows.append({"id": row["id"], "repeat": row["repeat"], "variant": "ablated",
                             "status": "ok", **row})
        for metric in ("ndcg5", "mrr", "recall12"):
            paired_report(f"{left} − {right} {metric}", by_id(rows, metric), 4)


def rewrite_section(data):
    if not data:
        return
    print("\n### 改写（10 题 × 2 轮）\n")
    print("| 变体 | recall@12 | MRR | nDCG@5 | 平均延迟 ms |")
    print("|---|---:|---:|---:|---:|")
    for item in data["summary"]:
        print(f"| {item['variant']} | {item['recall12']:.4f} | {item['mrr']:.4f} | "
              f"{item['ndcg5']:.4f} | {item['latency_avg_ms']:.0f} |")
    rows = []
    for row in data["raw"]:
        rows.append({"id": row["id"], "repeat": row.get("repeat"), "variant": "ablated",
                     "status": "ok", **row})
    for row in data["rewrite_on"]:
        rows.append({"id": row["id"], "repeat": row.get("repeat"), "variant": "full",
                     "status": "ok", **row})
    print("\n配对差值（rewrite_on − raw）：\n")
    print("| 指标 | n | 平均差值 | 95% 区间 |")
    print("|---|---:|---:|---|")
    for metric in ("ndcg5", "mrr", "recall12"):
        paired_report(metric, by_id(rows, metric), 4)
    same = sum(1 for r in data["rewrites"] if r["rewritten"].strip() == r["raw"].strip())
    print(f"\n改写调用 {len(data['rewrites'])} 次，其中改写结果与原句相同 {same} 次。")


def agent_section(data):
    if not data:
        return
    print("\n### Agent 端到端（18 题 × 2 变体 × 2 轮，LLM-as-judge 0–5）\n")
    print("| 组/变体 | n | 计分 n | 平均分 | 平均延迟 ms | KB 工具计分 n | KB 平均分 |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for item in data["summary"]:
        print(f"| {item['variant']} | {item['n']} | {item['scored_n']} | "
              f"{fmt(item['avg_score'])} | {item['latency_avg_ms']:.0f} | "
              f"{item['kb_scored_n']} | {fmt(item['kb_avg_score'])} |")
    rows = []
    for row in data["rows"]:
        rows.append({**row, "variant": "full" if row["variant"] == "full" else "ablated"})
    print("\n配对差值（full − ablated；排除 A03/D06 知识库冲突题）：\n")
    print("| 组 | 指标 | n | 平均差值 | 95% 区间 |")
    print("|---|---|---:|---:|---|")
    for group, label in (("R", "R 单轮（rerank）"), ("D", "D 多轮（rewrite）")):
        subset = [row for row in rows if row["group"] == group]
        for metric, digits in (("score", 3), ("latency_ms", 0)):
            paired_report(f"{label} {metric}", by_id(subset, metric), digits)


def cache_section(data):
    if not data:
        return
    print("\n### 缓存（12 题单轮，隔离 Redis 前缀 + 独立 ES 索引）\n")
    print(f"status={data.get('status')} passed={data.get('passed')}\n")
    print("| 阶段 | 成功/n | 平均延迟 ms | L1 答案/意图 | L2 答案/意图 | miss | 写入失败 |")
    print("|---|---:|---:|---:|---:|---:|---:|")
    for phase in data.get("phases", []):
        layers = phase.get("layers")
        if not layers:
            print(f"| {phase['phase']} | {phase['n_success']}/{phase['n']} | — | — | — | — | — |")
            continue
        l1, l2 = layers["l1"], layers["l2"]
        print(f"| {phase['phase']} | {phase['n_success']}/{phase['n']} | "
              f"{phase.get('latency_avg_ms', 0):.0f} | "
              f"{l1['answer']['hits']}/{l1['intent']['hits']} | "
              f"{l2['answer']['hits']}/{l2['intent']['hits']} | "
              f"{phase['delta']['misses']} | "
              f"{l1['answer']['write_fails'] + l2['answer']['write_fails']} |")

    print("\nP4 single-flight 探针：\n")
    print("| 变体 | producer 调用 | 期望 | 观察到的等待者 | 通过 |")
    print("|---|---:|---:|---:|---|")
    for phase in data.get("phases", []):
        if phase["phase"].startswith("P4"):
            print(f"| {phase['phase']} | {phase['producer_calls']} | {phase['expected_producer_calls']} | "
                  f"{phase['observed_waiters']} | {phase['passed']} |")

    p2 = next((p for p in data["phases"] if p["phase"] == "P2_l2_on"), None)
    if p2:
        hits = [row for row in p2["detail"]
                if (row.get("layers") or {}).get("l2", {}).get("answer", {}).get("hits", 0) > 0]
        print(f"\nP2 答案层 L2 命中 {len(hits)} 条：\n")
        for row in hits:
            sources = len((row.get("result") or {}).get("sources") or [])
            print(f"- `{row['query']}`（sources={sources}）：{row['answer'][:60].replace(chr(10), ' ')}…")

    verify_path = next(iter(sorted(HERE.glob("verify_l2_answer_hits_*.json"))), None)
    verify = json.loads(verify_path.read_text(encoding="utf-8")) if verify_path else None
    if verify:
        print("\n答案层命中核验（关缓存重跑）：\n")
        print("| 问题 | 缓存 sources | 新答案 sources | 文本相似度 |")
        print("|---|---:|---:|---:|")
        for item in verify["details"]:
            print(f"| {item['query']} | {item['cached_sources']} | {item['fresh_sources']} | "
                  f"{item['text_ratio']:.3f} |")
        print("\n三条均为“未找到商品”的兜底回答，新答案同为未找到；命中不构成有效答案复用收益。")


def main():
    retrieval_section(load("results_retrieval_20261201.json"))
    rewrite_section(load("results_rewrite_20261201.json"))
    agent_section(load("results_agent_e2e_20261201.json"))
    cache_section(load("results_cache_20261201.json"))


if __name__ == "__main__":
    main()
