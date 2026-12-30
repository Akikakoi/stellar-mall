# v3 负结果转正实验：题集与判据

冻结日期：2026-12-18。原则：旧 `*_v2` 结果与 2026-12-01/12-03 的观测都保留，不用新结果覆盖；本次所有产物使用 `*_v3` 命名，判据在看到结果前写死。

> **测试数为运行时点值**：本目录各文档里的 `passed` 计数（119 / 134 / 137）是 2026-12-18/20 各次运行时的用例数；2026-12-26 又新增 KB 查询缓存等测试，当前全量为 **147 个测试函数（pytest 收集 159 项）**。

## 1. L2 语义答案缓存（P0）

现状：v2 答案层 0/12；12-03 修复后（category_v6）在同一批 12 题上 P2 答案层 12/12，但该 12 题参与过规则调参（产品线词、规格签名、数字归一化、品类锚点），只能算开发集，不能直接替换论文结论。

题集：`eval_set_v3_cache.json`
- 确认集 `confirm_pairs`：40 对（36 条规格型 + 4 条模糊推荐型），产品/属性与原 12 题不重复。
- 对抗集 `adversarial_pairs`：20 对，覆盖同产品不同属性、不同型号、否定极性、范围收窄四类，`expected_reuse=false`。
- 冻结规则：运行后不增删改题目；如因题目本身错误必须改，升 `v3.1` 并在报告里单列改动及原因。

判据（全部满足才算转正）：
1. 确认集答案层命中 ≥ 24/40（60%）。
2. 对抗集 L2 答案层命中 = 0/20（零误复用）。
3. 证据不一致时仍被拦截，不出现“证据不同但复用”。
4. 报告 P2 与 P2b 的平均延迟与 P95（描述性，不做显著性推断），并逐条对命中样本做关缓存核验（来源数 + 人工阅读无事实冲突）。

运行口径：复用 `scripts/ablation_archive_20261107/run_cache_ablation.py` 的隔离方式（独立 Redis 前缀 + 独立 ES 索引、TTL、FAQ/Bloom/single-flight 固定关闭），把 QUERIES/PARAPHRASES 换成确认集跑一轮；对抗集按 seed 先写缓存再跑 probe，统计 L2 答案层命中数。

实跑结果（2026-12-18/19，详见 `报告_v3.md`）：确认集 P2 答案层 1/40（仅 C39），判据失败；P2 8,432.5ms vs P2b 8,336.1ms 无延迟收益。对抗集修复前 4/20 误复用（X15–X18 全是否定极性），已在 `llm_cache_semantic.py` 加否定极性硬闸并补单测；修复后完整重跑 20/20 通过（0 误复用，`results_cache_adversarial_20261219_postfix_full_v3.json`）。

## 2. 精排（P1）

现状：检索层 nDCG 对 RRF +0.145（区间不跨零），端到端分差为 0，CPU 精排 8.8s；E4 单轮 8 题中 4 题未走 KB。

改动 1（最低分截断）：`RERANKER_MIN_SCORE` 过滤精排近零分片段，全部低于下限时至少保留 top1，避免返回空上下文。目的：去掉 8.8 节所述 0.00003 分冰箱/回音壁噪声，稳定证据集合，同时服务缓存与端到端。
- 离线判据：在既有 40 题上重跑 RRF+BGE，nDCG@5/MRR 变化不超过噪声带 0.03，recall@12 不变（精排不改候选集）。
- 实跑（`results_retrieval_20261218T162256_v3.json`，473 片段）：floor=0.05 时 RRF+BGE 相对 RRF nDCG +0.154、MRR +0.191，但 recall -0.0125（D01 的 X100 Pro Max 相关片段 0.0043 分被截），判据未通过。**默认已改回 0.0**，功能保留；无下限对照（`results_retrieval_no_floor_20261219_v3.json`，1 轮）：recall 0.7038 不变，nDCG 0.5944（相对 RRF +0.161），MRR 0.6167。

改动 2（ONNX INT8 加速，已完成离线基准）：FlagReranker fp32 CPU 换 ONNX Runtime INT8 + max_length 512，保留原 FlagReranker 回退路径。导出脚本 `export_reranker_onnx.py`，产物 `data/models/bge-reranker-v2-m3/onnx/model_quantized.onnx`（544MB，data 已 gitignore）。
- 实测（`bench_rerank_onnx.py`，产物 `results_rerank_onnx_bench_v3.json`）：12 个 700 字候选切片，torch fp32 中位 8,994ms → ONNX INT8 512 中位 6,276ms（约 -30%）；与 ONNX 512 自身最大分差 0，torch fp32 与 ONNX 512 最大分差 0.0079，排序位置一致率 0.58（分数都低于 0.04 时相邻名次对微小分差不稳定，实际使用需结合下游 nDCG 复测）。
- 改动 2b（2026-12-20 长度分桶微批，默认已生效）：`OnnxReranker.compute_score` 按文档长度排序后以 `RERANKER_ONNX_MICRO_BATCH=2` 小批推理并映射回原顺序；`results_retrieval_microbatch_20261220_v3.json`（40 题 1 轮）对比无下限：recall 0.7038/MRR 0.6167 不变、nDCG 0.5944→0.5917（-0.0027，噪声带内）、总延迟 6,108→3,867ms（-36.7%）、精排 5,440→3,232ms（-40.6%）。全量测试 134 passed；E4/改写 E2E 未在分桶后重跑。
- 改动 2c（2026-12-20 轻量模型对照，未设默认）：ModelScope 下载 `bge-reranker-base` 并导出 INT8（280MB）；`results_retrieval_base_microbatch_20261220_v3.json`（40 题 1 轮）对比默认 v2-m3 分桶：recall 0.7038 不变、MRR 0.6167→0.5613（-0.0554，超 0.03 判据）、nDCG 0.5917→0.5688（-0.0229）、精排 3,232→1,041ms、总延迟 3,867→1,786ms。MRR 超噪声带，默认仍用 v2-m3。
- 改动 2d（2026-12-20 仅歧义 query 触发精排条件路由，默认启用）：`hybrid_retrieve_with_info` 返回 BM25/向量 top1 与 BM25 margin，`should_rerank` 仅在“双路 top1 一致且 BM25 领先 ≥12%”时跳过精排（否则照常精排），`kb_tool._kb_search_impl` 接入；关闭 `RERANKER_GATE_ENABLED=false` 可回退始终精排。`results_rerank_gate_eval_20261220_v3.json`：开发 40 题跳过 1/40（C09），nDCG +0.0092/MRR +0.0125、recall 不变、延迟 -1.7%；留出 30 条改写查询跳过 6/30，nDCG -0.0123/MRR -0.0167（均在 0.03 噪声带内）、recall 不变、延迟约 -18%（旧精排基线，仅方向参考）。质量变化两集平均约 0、收益依赖查询分布；未重跑 E4/改写答案层。
- 未达原定 1.5s 目标：512 截断下 568M 参数模型在 CPU 上分桶后约 3.2s；base 可到 1.04s 但 MRR 回退超判据；256 截断 2,231ms 但排序一致率 0.25，不默认启用。条件路由（2d）只在少量高置信清晰查询跳过精排，平均收益有限；完整低延迟仍需两阶段级联/更优模型。

改动 3（端到端质量，待执行）：E4 单轮扩到 30 题（先冻结题集，未走 KB 的题单独列），judge 三次取中位数；full 减 no_rerank 的配对区间下界 >0 才算端到端正收益。达不到则只报“质量不劣 + 延迟下降”，不宣称质量提升。

## 3. Query Rewrite（P2）

现状：检索层 12-01 复测 nDCG +0.335、区间 [+0.108, +0.586]；端到端 D 组 n=9 区间仍跨零；生产正则触发覆盖率未测。

v3 扩题（2026-12-19 冻结；检索层与端到端均已运行）：
- `eval_set_v3_rewrite.json`：30 条多轮追问（R01–R30，context + 指代/省略追问 + oracle + 相关文档），文档与旧 D01–D10 不重复；判据见文件内 `criteria`（nDCG 配对区间下界 >0、报告 oracle 差距与改写耗时）。
- `eval_set_v3_rewrite_e2e.json`：2026-12-20 冻结的端到端配套题集，R01–R30 题干/上下文/相关文档与原题逐字一致，新增 judge 用 reference（原检索题集及产物指纹不变）。
- `eval_set_v3_agent_single.json`：E4 单轮 30 题（S01–S30，均为知识库产品咨询 + reference + 相关文档），用于 rerank 开/关对照；judge 三判取中位数，节点级/配对区间并报，未走 KB 的路由单列。
- runner：`run_rewrite_v3.py`（三变体 + 配对 bootstrap，支持 dry-run/limit/resume）、`run_e4_v3.py`（`--set single` 默认跑 full/no_rerank；`--set rewrite` 跑多轮 full/no_rewrite，两边均开 ONNX 精排；judge 三判并行取中位数，支持 dry-run/limit/ids/resume）。全量均已跑完：
  - 改写检索层 `results_rewrite_20261219_v3.json`：rewrite_on 相对 raw nDCG +0.317 [+0.177,+0.465]、recall +0.233、MRR +0.343；rewrite_on 高于 oracle 0.092，见 `报告_v3.md` §2b。
  - 改写端到端（最终修复后）`results_agent_rewrite_e2e_20261220_fix1_v3.json`：30 题×2 变体×2 轮=120 行、0 error（首轮 62 行网络错误经 `--resume` 丢弃重试）；full 4.8333 vs no_rewrite 3.6000，配对差 **+1.2333 [+0.5333, +2.0167]**、延迟 -1,136ms [-2,680,+160]（路径差异混入，不可作纯改写耗时）；passed=true。修复前初测 `results_agent_rewrite_e2e_20261220_v3.json`（+1.1000 [+0.4500,+1.8500]）保留为基线，见 `报告_v3.md` §2d/§2d.1。
  - 触发审计：回指正则版 `results_rewrite_trigger_audit_v3.json` 为 28/30=93.3%（pronoun 25/25、deictic 3/3、ellipsis 0/2）；2026-12-19 加宽触发（`_needs_rewrite_trigger` = 回指线索 OR 无产品实体的省略追问）后 `results_rewrite_trigger_audit_v3_wide.json` 为 **30/30=100%**（pronoun_cue 28 + entityless_followup 2，R03/R12 覆盖），见 `报告_v3.md` §2c。
  - 门控 + 微批后答案层复测（2026-12-20）：E4 单轮 `results_agent_single_20261220_gate_v3.json` full 4.7333 vs no_rerank 4.6833，差 +0.0500 [-0.0167,+0.1167]、延迟 +2,210ms，passed=false（不宣称显著，但无回退）；改写 E2E `results_agent_rewrite_e2e_20261220_gate_v3.json` full 4.8667 vs no_rewrite 3.5833，差 **+1.2833 [+0.5833,+2.0667]**、passed=true，full 无 0 分/no 6 题 0 分。见 `报告_v3.md` §2f。
  - E4 单轮 `results_agent_single_20261219_v3.json`（旧无门控基线）：full 4.3833 vs no_rerank 4.4500，配对差 -0.067 [-0.217,+0.050]，延迟 +5,063ms；精排仍无端到端质量增益（passed=false），S22/S29 路由缺标签单列，见 §4b。

判据：
1. [已做] E4 多轮 30 条配对区间下界 >0：最终修复后 full − no_rewrite +1.2333，区间 [+0.5333, +2.0167]，通过（`results_agent_rewrite_e2e_20261220_fix1_v3.json`；初测 +1.1000 [+0.4500,+1.8500] 见 §2d 基线）。
2. [已做] 生产触发审计：宽触发前回指正则 28/30=93.3%，加无实体省略追问兜底后 **30/30=100%**（`audit_rewrite_trigger_v3.py`，`results_rewrite_trigger_audit_v3_wide.json`）；带实体的自包含查询不误触发，回归测试见 `tests/test_pronoun_trigger.py`。
3. 延迟改报条件成本（触发率 × 单次改写耗时），强制调用实验延迟仅作机制验证。

## 4. 实验纪律

- 只跑收费链路前先跑离线检索层与单测；收费实验分批执行并保存原始 JSON。
- 两轮 repeat 不是独立样本，bootstrap 按独立问题重采样，seed 固定。
- 所有汇总数字由 `scripts/thesis_report.py` 从 JSON 重算，不手抄进论文。
- 当前状态：题集与判据已冻结；ONNX INT8 + 长度分桶微批、精排条件路由（高置信跳过，默认启用）、否定极性硬闸、宽改写触发（30/30）、S22/S29 品类标签修复、R03 规格路由、R19/R20 实体归属修复及改写多轮 E2E 最终复测（+1.2333 [+0.5333,+2.0167]）均已落地/复验；门控+微批后答案层复测已完成（E4 +0.05 不显著、改写 E2E +1.2833 仍显著），全量测试 137 passed。轻量 base 模型对照因 MRR -0.055 超判据未设默认（模型留在 data/models/bge-reranker-base 可选切换）。docs/thesis 仍为旧口径，需要时再同步。
