# 星耀商城 RAG 智能问答服务 (Stellar Mall RAG Backend)

基于 FastAPI + LangChain + LangGraph 的电商智能客服后端，提供 RAG 知识问答、Agent 工具执行、知识库管理、ChatBI 查数与 AI 经营日报能力，并作为 MCP Server 暴露商城 Agent 工具。

## 技术栈

| 组件        | 说明                                                                  |
| --------- | ------------------------------------------------------------------- |
| 框架        | FastAPI 0.115 + Uvicorn                                             |
| AI 框架     | LangChain 1.3.13 + LangGraph 1.2.9（Agent 状态机 + ReAct 子图）             |
| 检索引擎      | Elasticsearch 8.13.4（服务端镜像）+ 8.19.3（Python 客户端），向量 + 倒排索引，RRF 融合 |
| 混合检索      | ES 向量检索 + BM25 关键词 + RRF(k=60) 融合 + BGE Reranker 精排（ONNX INT8、门控触发）  |
| Embedding | DashScope `text-embedding-v2`（1536 维）；本地 BGE 降级不可用                    |
| LLM       | DeepSeek `deepseek-chat`（当前 `.env`）/ 通义千问 `qwen-plus`（配置默认值），兼容任意 OpenAI-compatible 端点 |
| 缓存        | 三层 LLM 缓存：L1 Redis 精确 → L2 ES 语义 → L3 模型调用；另有 FAQ 进程内旁路缓存      |
| 数据库       | SQLAlchemy + PyMySQL（RAG 自有表在商城 MySQL，`stellar_rag_` 前缀）              |
| 交互协议      | REST API + SSE 流式 + MCP Server（stdio，只读工具）                          |

## 核心能力

### LangGraph Agent 状态机

5 节点确定性流程：`意图识别 → 参数检查/追问 → 工具执行 → 回答生成`，支持 16 类意图分类：

```text
[intent_classification] → 路由
    ├─→ 业务类 → [check_params] → 缺参 → [ask_params] → END
    │                             └→ 齐全 → [execute_tool] → [generate_answer] → END
    ├─→ small_talk → [generate_answer] → END
    └─→ other → [generate_answer] → [react_subgraph] → END
```
`other`（复合/多步问题）在主图内条件路由到 `react_subgraph`，事件统一经 `_emit_agent_event` 下发，服务层不再二次调用 ReAct。

### ReAct Agent（复合问题）

单意图走确定性管道；**复合/多意图问题**（如"看收藏夹→算总价→查钱包→加购物车"）自动降级到手动 ReAct 循环（Thought → Action → Observation），暴露 10 个安全子集工具：

* 只读：`kb_search`、`query_order`、`query_cart`、`query_favorite`、`query_wallet`、`query_reviews`、`product_search`、`resolve_sku`

* 可逆写：`update_cart_item`、`add_to_cart`

写操作强制 **参数来源白名单**（id 必须来自查询工具返回）+ **幂等守卫**（窗口内防重复提交），高危删除/清空/售后操作不注入工具集。

### 规格对比 / 筛选

* 规格比较类问题自动覆盖路由到知识库，叠加品类 `tags` 过滤 + 关键词改写，拉取多款商品的 spec 片段

* 商品搜索时智能补充知识库规格参数（充电功率、电池、屏幕等），供跨商品比较

* 防幻觉约束（提示词级）：答案数字/商品名以工具返回为唯一来源，缺失数据如实告知；没有事后数字比对或 NLI 校验

### 三层 LLM 缓存

| 层级 | 存储     | 说明                                 |
| -- | ------ | ---------------------------------- |
| L1 | Redis  | 精确命中，TTL 分级（答案/意图/改写）+ 布隆快速判负   |
| L2 | ES     | 语义命中，向量检索 + 相似度阈值，写入走后台线程池       |
| L3 | 模型调用   | 兜底，结果异步落库                          |
另有 FAQ 进程内旁路缓存（仅 `product_consult` + `kb_search` 静态知识，KB 变更时清空）。所有缓存命中均在 Agent 指标中按 `cache_source` 记账。

**静态 KB 查询结果缓存**（`app/rag/kb_query_cache.py`，开关 `KB_QUERY_CACHE_ENABLED`）：位于知识库工具执行前，按“工具名 + 归一化 query + 参数 + KB 版本”精确缓存 `kb_search` / `kb_spec_compare` / `kb_specs_for_products` 的成功结果，命中时跳过 embedding、ES 检索、精排与全库打分；只缓存知识库静态文档结果，不涉及价格/库存/订单等实时工具。知识库写入（`sync_spu` / `sync_doc`、上传/删除/重索引、文档元数据更新）与 `/admin/cache/clear` 统一失效；缓存条目为进程内 LRU + TTL（默认 512 条 / 1800 秒），**版本号存于 Redis（`kb:query_cache:version`）实现多 worker 共享失效**（全量文档缓存 `_docs_cache` 同样按共享版本校验；Redis 不可用时降级进程内版本号）。指标分三层口径：`/admin/cache/stats` 的 `kb_query_cache` 为当前 worker 进程内统计，`tool_cache` 为 Redis 按日跨 worker 聚合的工具层命中率（同时写入 `agent:metrics:YYYY-MM-DD` 的 `tool_cache:*` 字段，可用 `scripts/agent_metrics.py` 导出），均与答案层 `answer_cache_hit` / `cache_source` 分开。修改文档标签/文件名（`KbService.update_doc`）会原地同步 ES `doc_name/tags`（无需重算 embedding）并全量清理 FAQ/docs/LLM/KB 查询缓存，检索立即生效。

配套优化：**布隆过滤**快速判负、**Single-flight** 防缓存击穿、缓存写入走**后台线程池异步落库**不阻塞主链路、意图识别感知多轮上下文（短回答带语境时不走缓存）。详细设计见 [`docs/llm-cache-design.md`](docs/llm-cache-design.md)。

### 其他

* 知识库管理（多格式文档：PDF / Word / TXT / MD / CSV + 图片解析）

* ChatBI：自然语言查数，SQL 生成前做列名/敏感字段黑名单校验

* AI 经营日报：自动汇总关键经营指标

* Mall 内部同步桥：Mall Java 增量同步商品文档到知识库

* 联合健康检查：RAG 主库 + Mall MySQL / Redis / API 探活

* MCP Server：通过 `python -m app.mcp_server` 将商城**只读**查询能力（商品/订单/购物车/收藏/钱包/评价/知识库/SKU）暴露为 MCP 工具。**刻意不开放任何写操作**——取消订单/确认收货/清空购物车/删除购物车项/申请售后等高危写操作只能走 C 端 Agent 的 HTTP 接口，由服务端确认机制把关；IDE 侧模型自己填 `confirm=true` 不构成真实人类确认，故 MCP 侧不提供写工具。

## 项目结构

```
rag-backend/
├── app/
│   ├── agent/             # LangGraph 状态机 + ReAct 子图
│   │   ├── graph.py          # 主状态图构建（other → react_subgraph）
│   │   ├── react_subgraph.py # ReAct 子图（统一执行入口与事件）
│   │   ├── react_agent.py    # 手写 ReAct 循环（流式 + 同步）
│   │   ├── react_safety.py   # 写操作白名单 + Redis 幂等 + 确认判定
│   │   ├── nodes.py          # 节点逻辑（意图/检查/执行/生成）
│   │   ├── tool_registry.py  # 工具元数据/风险分级/意图映射 单一来源
│   │   ├── metrics.py        # 意图/执行/缓存命中指标
│   │   ├── prompts.py        # 意图分类 / 系统提示词
│   │   ├── state.py          # AgentState 类型
│   │   └── tools/            # Agent 工具（订单/购物车/售后/收藏/钱包/搜索/SKU/评价/KB）
│   ├── api/               # REST 路由（auth/conversation/chat/knowledge_base/admin/
│   │                      #   internal 同步桥/daily_report/chat_bi/embed）
│   ├── core/              # 数据库、异常、日志、限流、安全
│   ├── models/            # SQLAlchemy 模型
│   ├── rag/               # ES 检索/embedding/LLM/llm_cache(三层缓存)/chains
│   ├── services/          # 业务层（agent/auth/conversation/kb/chat_bi/admin...）
│   ├── config.py          # pydantic-settings 配置
│   ├── dependencies.py    # 认证依赖
│   ├── main.py            # FastAPI 入口
│   └── mcp_server.py      # MCP Server
├── docs/
│   └── llm-cache-design.md   # 缓存设计（历史设计文档，已落地，部分细节见 README）
├── scripts/
│   └── agent_metrics.py      # 导出 Agent 意图/执行/缓存命中指标
├── tests/                 # pytest 测试（147 个测试函数，pytest 收集 159 项）
├── requirements.txt
├── .env.example
└── README.md
```

## 快速开始

### 前置依赖

* Python 3.12+（本机开发用 3.14，CI 用 3.12；依赖已全量锁定到 `==` 版本，见 requirements.txt）

* Redis（LLM 缓存 L1 + Agent 幂等/指标，可选，缺失时降级为仅 L2 + 进程内幂等）

* Elasticsearch 8.13.4（检索与 L2 语义缓存；ES 离线时**没有** MySQL 降级，`kb_search` 直接返回 `success=False`，全量文档的进程缓存首次加载仍依赖 ES）

### 1. 安装依赖

```bash
cd rag-backend
pip install -r requirements.txt
```

### 2. 配置环境

复制 `.env.example` 为 `.env`，重点配置：

```bash
LLM_API_KEY=sk-xxxx                    # 对话模型 Key（如 DeepSeek）
LLM_BASE_URL=https://api.deepseek.com/v1
LLM_MODEL_NAME=deepseek-chat
DASHSCOPE_API_KEY=sk-xxxx              # 百炼 Key，仅用于 Embedding（DeepSeek 不提供）
# 与 Mall Java 后端必须完全一致的密钥：
STELLAR_ADMIN_SECRET_KEY=...           # 对应 Mall stellar.jwt.admin-secret-key
STELLAR_USER_SECRET_KEY=...            # 对应 Mall stellar.jwt.user-secret-key
STELLAR_RAG_INTERNAL_SYNC_SECRET=...   # 对应 Mall stellar.rag.internal-sync-secret
MALL_API_BASE_URL=http://127.0.0.1:8082
CORS_ALLOW_ORIGINS=*                    # 开发默认 *；生产 APP_ENV=production 时必须显式域名白名单
```

> 生产环境（`APP_ENV=production`）下，4 个密钥（`SECRET_KEY` 与 3 个共享密钥）任意一个为弱值或
> `CORS_ALLOW_ORIGINS` 为 `*`/空都会在启动时直接失败；所有 JWT（含 Mall 签发）必须携带 `exp`。

### 3. 启动服务

```bash
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

首次启动会自动：初始化数据库、创建 `admin`/`demo` 账号、预热 RAG 组件与样例数据。也可配合根目录 `start-mall.ps1` 一键启动全部服务。

### 4. 访问文档

| 地址                             | 说明             |
| ------------------------------ | -------------- |
| <http://localhost:8000/docs>   | Swagger API 文档 |
| <http://localhost:8000/redoc>  | ReDoc API 文档   |
| <http://localhost:8000/health> | 联合健康检查         |

### 5. 以 MCP Server 运行

```bash
# stdio 模式（TRAE IDE / Claude Desktop）
python -m app.mcp_server
# 或使用 mcp CLI
mcp run app/mcp_server.py
```

## 测试

```bash
cd rag-backend
python -m pytest tests -v
```

查看 Agent 意图/执行/缓存命中指标（需 Redis）：

```bash
python scripts/agent_metrics.py --days 7
```

## 评测

历史实验的结论、口径与边界按知识库快照分开读（266 / 413 / 473 片段三套快照**不可相减**）：

- [`消融实验报告_20261201`](scripts/ablation_20261201/消融实验报告_20261201.md)：413 片段快照 + 缓存/Agent 修复复测
- [`报告_v3`](scripts/ablation_v3/报告_v3.md)：473 片段独立确认集复验
- [`消融实验报告（v2）`](scripts/ablation/消融实验报告.md)：266 片段历史快照
- [`健全性实验报告`](scripts/health/健全性实验报告.md)

413 片段快照主要结果：检索 recall@12/nDCG@5 为 BM25 0.781/0.514、RRF 0.741/0.460（本轮未超过 BM25）、RRF+BGE 0.741/0.605（nDCG 相对 RRF +0.145，配对区间 +0.065~+0.234）；意图分类 98.8%（160 条）；L1 缓存 12/12 命中。
L2 答案层：v2（266 片段）0/12 是历史负结果；413 片段调参集在“证据指纹 + 规格签名 + 否定极性一致时阈值 0.90→0.80”后 12/12，但该 12 题参与过调参，只作过拟合警示；v3 独立确认集 1/40、对抗集 0/20 误复用。

