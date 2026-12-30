# Stellar Mall（星耀商城）

全栈电商平台，集成 AI 智能问答与 Agent 能力。

## 界面预览

| 首页 | 商品搜索 | 商品详情 |
|------|----------|----------|
| ![首页](docs/screenshots/home.png) | ![商品搜索](docs/screenshots/search.png) | ![商品详情](docs/screenshots/product.png) |

| 购物车 | 我的收藏 | AI 智能问答 |
|--------|----------|-------------|
| ![购物车](docs/screenshots/cart.png) | ![我的收藏](docs/screenshots/favorites.png) | ![AI 智能问答](docs/screenshots/rag.png) |

| 管理后台（订单管理） |
|----------------------|
| ![管理后台](docs/screenshots/admin-orders.png) |

## 技术栈

| 层级 | 技术 |
|------|------|
| 后端 | Spring Boot 3.3.6 + MyBatis + Maven 多模块 |
| 前端 | Vue 3 + Vite + Element Plus + Pinia + ECharts |
| 数据库 | MySQL 8.0 |
| 缓存 | Redis 7.2 |
| 搜索引擎 | Elasticsearch 8.13.4（IK 分词器，kNN 向量 + 倒排索引；商品搜索有 MySQL 降级，RAG 知识库检索无此降级） |
| 对象存储 | Aliyun OSS |
| AI/RAG | FastAPI + LangChain + LangGraph（5 节点状态机 + ReAct 子图）+ ES 混合检索（BM25 + kNN，RRF 融合）+ BGE Reranker |
| AI 缓存 | Redis 三层 LLM 缓存（L1 精确 + L2 ES 向量语义 + L3 模型），布隆过滤 + Single-flight + 异步写 + 本地余弦相似度打分 |
| 模型 | DeepSeek `deepseek-chat` / DashScope `qwen-plus`（可切换）+ `text-embedding-v2`（1536 维） |
| BI 智能分析 | ChatBI 自然语言查数 + AI 经营日报 |
| 支付 | 模拟支付（个人学习项目，不接入真实支付渠道；钱包为站内虚拟余额） |
| 鉴权 | JWT（用户端 + 管理端双密钥） |
| 基础设施 | Docker Compose（ES + Redis；MySQL 使用本机实例） |

## 项目结构

```
stellar-mall/
├── stellar-common/          # 公共模块（工具类、常量、异常定义）
├── stellar-pojo/            # 数据对象（Entity、DTO、VO、Mapper）
├── stellar-server/          # 主服务（Controller、Service、配置）
├── frontend/                # Vue 3 前端（商城 + 管理后台）→ [README](frontend/README.md)
├── rag-backend/             # RAG 智能问答服务（FastAPI）→ [README](rag-backend/README.md)
├── docker/                  # Docker 构建文件
├── docs/                    # 设计文档、截图、毕业论文材料包（thesis/）
├── docker-compose.yml       # 基础设施编排
└── start-mall.ps1           # Windows 一键启动脚本
```

## 核心功能

> **支付说明**：本项目是个人学习项目，支付与充值均为模拟流程，不接入微信/支付宝真实支付；钱包余额仅用于站内演示，不涉及真实资金。

### 电商基础
- 商品管理：SPU/SKU 模型，多级分类，多图上传，商品搜索（ES + MySQL 降级）
- 购物车：多规格选择，数量调整，批量操作
- 订单系统：下单、模拟支付、取消、退款、积分抵扣（微信/支付宝仅作模拟渠道展示）
- 地址簿：多地址管理，默认地址，收货地址联动
- 优惠券：领取、使用、过期管理
- 售后保障：延保 / 保险服务费全链路

### 积分系统
- 积分获取：签到、下单、评价等多场景自动发放
- 积分消费：订单抵扣（100 积分 = 1 元）、商城兑换
- 积分管理：365 天过期策略，乐观锁并发控制，完整流水追溯

### AI 智能问答（RAG + Agent）
- 基于 LangGraph 的 5 节点确定性状态机（意图识别 → 参数校验 → 缺参追问 → 工具执行 → 回答生成），16 类意图分类
- 复合/多意图问题自动降级到 ReAct Agent（Thought → Action → Observation），暴露 10 个安全子集工具（知识库检索、订单/购物车/收藏夹/钱包/评价查询、商品搜索、SKU 解析、改数量、加购物车），工具注册表共 15 个（8 只读 / 2 可逆写 / 5 高危写），写操作带参数来源白名单 + 幂等守卫
- 规格对比/筛选类问题自动路由到知识库，叠加品类 tags 过滤 + 关键词改写，多商品补全规格参数
- Elasticsearch 同时承担知识库检索与语义缓存：BM25 + kNN 双路召回，Python 层 RRF(k=60) 融合，BGE Reranker（ONNX INT8）精排——默认精排 top-5、单产品规格查询 top-20（召回窗口取 `max(top_k, 12)`）；双路 top1 一致且 BM25 领先 ≥12% 时门控跳过精排
- 三层 LLM 缓存：L1 Redis 精确匹配 → L2 ES 向量语义匹配（余弦阈值 0.90；证据指纹、规格签名、否定极性均一致时放宽到 0.80）→ L3 模型调用；布隆过滤快速判负、Single-flight 防缓存击穿、缓存写入走后台线程池异步落库
- 知识库管理（管理端 CRUD + JWT 鉴权 + 图片/多媒体解析）
- 防幻觉约束（提示词级）：答案中的数字/商品名必须以工具返回为唯一来源，缺失数据如实告知；无事后数字核验

### BI 智能分析
- ChatBI：管理端自然语言查数，Druid AST 白名单校验（仅单条 SELECT、表/列白名单、禁通配列与危险函数）+ 独立只读账号执行（仅 8 张统计表 SELECT 权限）
- AI 经营日报：自动汇总关键经营指标生成运营日报

### 管理后台
- 商品管理：SPU/SKU 增删改查，Excel 导入导出，多图上传
- 订单管理、用户管理、积分规则配置
- 首页模块化渲染（轮播图、推荐位可配置）
- Knife4j API 文档（开发环境）

### 前端特性
- 暗色主题切换，响应式布局
- 商品详情页极简轮播图（仿小米/红米风格）
- 收藏页可配置每行 2/3/4/5 件
- 首页模块化组件，管理端可配置

## 快速开始

### 前置条件

- JDK 17+
- Maven 3.9+（或使用仓库 `mvnw.cmd`：它优先用 `.m2` wrapper 缓存，找不到再回退 PATH 上的 `mvn`）
- Node.js 18+
- Python 3.12+（CI 用 3.12，本机开发 3.14）
- Docker Desktop

### 1. 启动基础设施

```bash
docker compose up -d
```

启动 Redis（6380）、Elasticsearch（9200）。MySQL 不在 compose 内，需本机自行安装（默认 `127.0.0.1:3306`）。

### 2. 初始化数据库

在本机 MySQL（默认 `127.0.0.1:3306`）中创建 `stellar_mall` 数据库，然后依次导入：

```bash
mysql --default-character-set=utf8mb4 -uroot -p stellar_mall < stellar-server/src/main/resources/sql/stellar_mall_schema_current.sql
mysql --default-character-set=utf8mb4 -uroot -p stellar_mall < stellar-server/src/main/resources/sql/stellar_mall_init_data.sql
```

`stellar_mall_schema_current.sql` 是从已升级到 V29 的库导出的完整结构（41 张表），也是 CI 与 `scripts/backend_e2e.py` 使用的 schema 来源。

> **注意**：`stellar_mall_ddl.sql` 是历史基础结构，未包含 V18+ 的全部增量（如 `stellar_browse_history`、`stellar_service_item`、`stellar_site_config`），不能单独作为新库的完整 schema；也不要对同一新库同时执行完整 DDL 和 V2+ 迁移。`stellar_mall_init_data.sql` 为分类/SPU 显式指定了固定 id（分类 1–20、SPU 1–10），与 SKU 的 `spu_id` 对齐，避免新库自增 id 偏移导致商品查不到 SKU。

### 2.1 已有库的 Flyway 基线

实际库若已有完整 schema 但没有 `flyway_schema_history`，先运行检查脚本：

```bash
pip install pymysql
DB_PASSWORD=... python scripts/check_flyway_baseline.py
```

本机实际库评估结果：41 张表、无 Flyway 历史，V2–V28 所需表和列齐全，`is_refunded` 已存在，因此可安全 baseline 到 **28**。脚本输出通过后，用一次性启动参数让 Flyway 建历史并执行 V29：

```bash
--spring.flyway.enabled=true --spring.flyway.baseline-on-migrate=true --spring.flyway.baseline-version=28
```

之后保持 Flyway 开启即可按 V29+ 增量升级；执行前请备份数据库。

> Flyway 10.x 启动时会读取 `performance_schema.user_variables_by_thread`。业务账号通常没有该权限，且 Druid 会把探测失败的连接标记为不可用，导致后续 `foreign_key_checks` 查询报 “connection disabled”。`application-dev.yml.example` 已为 Flyway 配置独立的 `url/user/password`（Spring Boot 会使用 `SimpleDriverDataSource`），让该探测失败可被正常降级；若你的 Flyway 仍走业务数据源，需要给账号授予该表的 SELECT 权限，或用 root 执行迁移。

### 3. 配置密钥

后端 `stellar-server/src/main/resources/application-dev.yml`（参考 `.example` 文件）：
- 数据库连接信息
- Aliyun OSS AccessKey
- JWT 签名密钥
- ChatBI 只读数据源：执行 `stellar-server/src/main/resources/sql/stellar_chatbi_readonly.sql` 创建 `stellar_chatbi` 账号（新库可直接执行 `stellar_mall_accounts.sql`，已包含该账号），并通过 `CHATBI_DB_URL` / `CHATBI_DB_USERNAME` / `CHATBI_DB_PASSWORD`（或 `stellar.chatbi.*`）配置；未配置时开发环境回退主数据源并告警，生产 profile 强制要求配置（缺失启动失败）
- 支付说明：模拟支付无需商户号、证书或真实支付配置

RAG 后端 `rag-backend/.env`（参考 `.env.example`）：
- DashScope API Key
- JWT 密钥（需与后端一致）
- 内部同步密钥

> **Java 侧**：JWT 与 RAG 同步密钥生产必须通过环境变量覆盖；仍使用 `CHANGE_ME...`、`<占位符>` 或长度不足会在启动时直接失败（测试通过 `allow-insecure-defaults=true` 显式放行）。
> **RAG 侧**：同名字段只打印 WARNING 并继续启动（`app/config.py` 的弱值检查），没有 fail-fast 与放行开关；上线前需自行保证密钥强度。

### 4. 一键启动（Windows）

```powershell
.\start-mall.ps1
```

自动完成配置一致性校验、MySQL/Redis 可达性检查、端口占用清理与 Java 模块依赖安装，并依次启动后端（8082）、RAG 服务（8000）、前端（5173）。前端与 Python 依赖需预先 `npm install` / `pip install -r requirements.txt`。

### 5. 手动启动

**后端（PowerShell，在仓库根目录执行）：**
```powershell
.\mvnw.cmd install -pl stellar-pojo,stellar-common -DskipTests
cd stellar-server
..\mvnw.cmd spring-boot:run
```
（仓库只提供 Windows 的 `mvnw.cmd`，没有 Unix `mvnw`；Linux/macOS 把 `mvnw.cmd` 换成 `mvn` 即可。）

**RAG 服务：**
```bash
cd rag-backend
pip install -r requirements.txt
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

**前端：**
```bash
cd frontend
npm install
npm run dev
```

### 6. 访问

| 地址 | 说明 |
|------|------|
| http://localhost:5173 | 商城首页 |
| http://localhost:5173/admin/login | 管理后台 |
| http://localhost:8082/doc.html | API 文档（Knife4j） |
| http://localhost:8000/docs | RAG 服务文档（Swagger） |

## 评测与实验

评测口径、完整数据表、统计区间与复现命令按知识库快照分开读（266 / 413 / 473 片段三套快照**不可相减**）：

- [`消融实验报告_20261201`](rag-backend/scripts/ablation_20261201/消融实验报告_20261201.md)：413 片段快照（2026-12-01/03）+ 缓存与 Agent 修复复测
- [`报告_v3`](rag-backend/scripts/ablation_v3/报告_v3.md)：473 片段独立确认集复验（2026-12-18/20，题集与判据运行前冻结）
- [`消融实验报告（v2）`](rag-backend/scripts/ablation/消融实验报告.md)：266 片段历史快照（2026-11-07）
- [`健全性实验报告`](rag-backend/scripts/health/健全性实验报告.md)

| 实验 | 快照 | 规模 | 主要结论 |
|------|------|------|----------|
| 检索消融 | 413（v3 473 复验方向一致） | 40 题 × 4 变体 × 2 轮 | BM25 recall@12 0.781 / nDCG@5 0.514；RRF 0.741 / 0.460，本轮未超过 BM25；精排只改排序不改召回（nDCG 0.605，相对 RRF +0.145，配对 95% CI +0.065~+0.234），代价是 CPU 精排 8.8s；v3 无下限 RRF+BGE 相对 RRF nDCG +0.161（+0.082~+0.247），ONNX INT8 + 分桶微批把 40 题精排均值压到 3.2s |
| 指代改写 | 473（v3） | 30 题 × 3 变体 × 2 轮 | nDCG@5 0.616 → 0.932（+0.317，配对区间 +0.177~+0.465，下界首次大于 0）；生产触发审计 30/30（旧回指正则 28/30）。v2（266 片段、10 题）旧口径 0.509 → 0.757、区间跨零，不宣称显著 |
| 三层缓存 | 266 / 413 / 473 | 12 题 × 5 阶段 + 6 条全新 query + 2 个探针，隔离 Redis/ES | v2 答案层 0/12（11 条在阈值前被证据指纹拦下，负结果）；413 片段调参集 P2 答案层 12/12（1,349ms vs 4,069ms），但该 12 题参与过规则调参，只作过拟合警示不作结论；v3 独立确认集 1/40、对抗集 0/20 误复用 |
| 意图分类 | 266（v2） | 16 类 × 10 条 | 准确率 98.8%，无跨意图误判，2 条滑向 `other`（保守策略），规则快路径覆盖 28/160 |
| Agent 端到端 | 413（R）/ 473（改写） | 单轮 8 题 + 多轮 10 题，各 2 变体 × 2 轮 | 精排 R 4.286 vs 4.286（同轮分差 0，延迟 +1,165ms，仍无端到端质量增益）；多轮改写 v3 +1.2833（+0.583~+2.067），首次区间下界大于 0 |
| 故障注入 | — | 10 个检查点 | 9/10 通过，暴露“Redis 离线时登录 500”并已修复降级 |
| 安全扫描 | — | 12 项 | 12/12 通过（JWT 变造、水平越权、限流） |

> 绝对延迟为本机 CPU 环境（BGE reranker 无 GPU）实测：v2 批次为 2026-11，413/v3 批次为 2026-12（v3 已启用 ONNX INT8 + 分桶微批），仅作同环境相对比较；样本量小，单项差异 <0.1 指标或 <0.3 分应视为噪声。Agent 绝对分跨轮受 judge 波动影响，可比较的是同轮 full − no_rerank 差值与配对区间。

## 测试与 CI

| 层 | 命令 | CI job |
|----|------|--------|
| 后端单测/集成测试 | `mvn test -pl stellar-server -am` | `backend-test` |
| RAG 离线单测 | `pip install -r rag-backend/requirements-ci.txt && cd rag-backend && python -m pytest tests -q` | `rag-test` |
| 前端类型检查 + 单测 | `cd frontend && npm run typecheck && npm test` | `frontend-test` |
| 前端 mock E2E | `cd frontend && npm run test:e2e:ci` | `frontend-e2e` |
| 真实后端全链路 | `BASE_URL=http://127.0.0.1:8082 python scripts/backend_e2e.py` | `backend-e2e` |

`backend-e2e` 使用真实 MySQL + Redis 和 `ci` profile，覆盖：登录、积分过期扫描、管理端商品 CRUD、优惠券创建/领取/限领、优惠券+积分下单、模拟支付、发货/收货、评价与重复评价拦截、购物车下单与取消回滚、仅退款售后（钱包到账、优惠券退回、库存不回滚）、重复确认退款幂等、登出后 refresh/access 失效。运行前需导入 `stellar_mall_schema_current.sql`、`stellar_mall_init_data.sql`、`scripts/ci_seed.sql`。

## License

MIT
