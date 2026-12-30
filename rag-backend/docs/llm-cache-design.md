# Stellar Mall LLM 缓存设计文档

> 版本：v1.0（历史设计文档）
> 日期：2026-08-01
> 作者：Stellar Mall 团队
> 状态：已落地（2026-11-19 按当前实现校正；实施计划等章节保留历史原貌）

> ℹ️ **与最初设计的关键差异**：
> - L2 语义缓存从 ChromaDB 迁到 Elasticsearch，判重由 BGE Reranker 0.95 改为本地余弦 0.90；证据指纹、规格签名、否定极性均一致时阈值放宽到 0.80（`LLM_CACHE_SEMANTIC_RERANK_THRESHOLD_EVIDENCE`）。
> - 2026-12-30 按当前实现校正：旧版 `_QueryCache`（现为 Agent 链路 FAQ 旁路）相似度阈值 0.97 → 0.92；调用点行号改为入口函数名；L2 索引名统一为 `stellar_llm_cache`。
> - Agent 路径已全量接入缓存：意图识别、答案生成、查询改写三层缓存 + FAQ 进程内旁路缓存。
> - 缓存命中按 `cache_source`（faq / llm）计入 Agent 指标，可用 `python scripts/agent_metrics.py` 导出；L1/L2 细分见 `get_cache_metrics()`。
> - Embedding 为 DashScope `text-embedding-v2`（1536 维），本地 BGE 降级路径实际不可用。
> - 依赖已全量锁定到 `==` 版本（含 ES 8.19.3、langgraph 1.2.9），见 requirements.txt。

---

## 一、文档概述

### 1.1 背景

Stellar Mall 的 RAG 智能问答子系统（rag-backend）通过 LangGraph Agent（确定性主图 + ReAct 子图）为用户提供商品咨询、订单查询等 AI 能力。每条请求至少经过 **2 次 LLM 调用**（意图识别 + 答案生成），每次调用耗时 1-5 秒、成本约 0.001-0.003 元。当前意图识别、答案生成、查询改写均已接入三层缓存，FAQ 另有进程内旁路缓存。

电商场景中，商品问答具有显著的 **长尾重复性**——热门商品（iPhone、充电器）承载 80% 以上咨询量，且用户问题高度集中（"多少钱""有什么功能""和 XX 比哪个好"）。引入 LLM 缓存可获得显著的延迟和成本收益。

### 1.2 目标

| 指标 | 当前值 | 目标值 |
|------|--------|--------|
| 平均端到端延迟（Agent 模式） | 3-7 秒 | <1 秒（缓存命中时） |
| 综合缓存命中率 | ~0%（Agent 路径） | 30-40% |
| 意图识别命中率 | 0% | 50-70% |
| 单次请求 LLM 成本 | ￥0.0027 | ￥0.0018（综合） |
| 缓存引入的额外延迟 | — | <50ms |

### 1.3 非目标

- 不涉及 Prompt 缓存（上下文前缀的 KV-cache），那是推理引擎层面的事
- 不涉及前端 HTTP 缓存（ETag / CDN）
- 不替换现有 `_QueryCache`，而是在其之上增强

---

## 二、现状分析

### 2.1 现有缓存

当前 `app/rag/retriever.py:406-464` 有一个 `_QueryCache` 类（现作为 Agent 链路的 FAQ 旁路）：

| 属性 | 当前值 |
|------|--------|
| 存储 | Python dict（内存 LRU） |
| 容量 | 128 条（`QUERY_CACHE_MAXSIZE`） |
| TTL | 300 秒（`QUERY_CACHE_TTL_SECONDS`） |
| 相似度阈值 | 0.92（`QUERY_CACHE_SIM_THRESHOLD`；早期默认 0.97 高于近重复带，已下调） |
| 匹配方式 | Embedding 余弦相似度 |
| 覆盖路径 | Agent 主链路 FAQ 旁路（`product_consult` + `kb_search`）；原 `chains.py` RAG 直连路径已于 2026-10 删除 |
| 持久化 | 无（重启丢失） |
| 多进程共享 | 不支持 |

### 2.2 当前 LLM 调用点

| 位置 | 文件 | 入口函数 | 调用方式 | 可否缓存 |
|------|------|----------|----------|----------|
| 意图识别 | `agent/nodes.py` | `intent_classification_node` | `llm.invoke()` 同步 | **是（高优）** |
| 答案生成（Agent） | `agent/nodes.py` | `generate_answer_node` | `llm.stream()` 流式 | **是（高优）** |
| 查询改写（指代消解） | `agent/nodes.py` | `_resolve_pronoun` | `llm.invoke()` 同步 | 是（中优） |
| 缺参追问 | `agent/nodes.py` | `ask_params_node` | `llm.invoke()` 同步 | 否（命中率极低） |
| 闲聊兜底 | `agent/nodes.py` | `_handle_small_talk` | `llm.invoke()` 同步 | 否（命中率极低） |

> 原“RAG 直连链路”（`app/rag/chains.py` 的改写 + Prompt + 流式生成）已于 2026-10 随 `rag_chat_service.py` 一起删除；`chains.py` 现仅保留 `_fix_garbled_tags`，对应的缓存点不复存在。行号会随重构漂移，故统一以入口函数为锚点。

### 2.3 现有基础设施

项目已具备以下可复用的组件：

- **Redis 7.2**（Java 后端同一实例，`docker-compose.yml`，宿主机 127.0.0.1:6380 → 容器 6379，db=11，maxmemory=256MB，淘汰策略 allkeys-lru）
- **Elasticsearch 8.13.4**（知识库检索 + L2 语义缓存，与商城搜索共用实例）
- **Embedding 服务**（DashScope `text-embedding-v2`，1536 维；本地 BGE 降级路径实际不可用）
- **BGE Reranker**（本地 `bge-reranker-v2-m3`，仅用于检索精排；L2 缓存判重用本地余弦）
- **商品同步管道**（`api/internal.py` SPU/DOC 同步，含 `spu_id` / `min_price` 等 metadata）

**不需要引入任何新组件**。

---

## 三、架构设计

### 3.1 三层缓存模型

```
用户请求
  │
  ▼
┌────────────────────────────────────────────────┐
│  L1: Redis 精确缓存                              │
│  Key: SHA256(query + model + temp + sys_hash)   │
│  延迟: <5ms                                     │
│  命中率: 5-10%（精确匹配）                        │
└──────────┬─────────────────────────────────────┘
           │ miss
           ▼
┌────────────────────────────────────────────────┐
│  L2: ES 语义缓存                                │
│  Index: stellar_llm_cache                       │
│  匹配: 向量召回 + 本地余弦 0.90（证据一致 0.80） │
│  延迟: ~50ms                                    │
│  命中率: 15-25%（语义相似）                       │
└──────────┬─────────────────────────────────────┘
           │ miss
           ▼
┌────────────────────────────────────────────────┐
│  L3: 真实 LLM 调用                               │
│  延迟: 1-5 秒                                   │
│  成本: ￥0.002-0.003 / 次                        │
│  结果异步回写 L1 + L2                            │
└────────────────────────────────────────────────┘
```

### 3.2 模块结构

```
app/
  rag/
    llm_cache.py          ← 新增：LLM 缓存核心模块
    chains.py             ← 修改：接入 L1/L2 缓存
  agent/
    nodes.py              ← 修改：接入 L1/L2 缓存
  config.py               ← 修改：新增缓存配置项
```

### 3.3 模块接口设计

`app/rag/llm_cache.py` 对外暴露三个核心函数：

```python
async def get_cached_answer(
    query: str,
    model: str,
    temperature: float,
    system_prompt_hash: str,
    context_hash: Optional[str] = None,
) -> Optional[Dict[str, Any]]:
    """
    查询缓存。按 L1 → L2 顺序检查，命中则返回缓存结果。
    
    返回值:
        {
            "answer": "...",
            "sources": [...],
            "intent": "...",
            "tokens_used": 123
        }
    未命中返回 None。
    """

async def put_cached_answer(
    query: str,
    model: str,
    temperature: float,
    system_prompt_hash: str,
    context_hash: Optional[str],
    answer: str,
    sources: List[dict],
    intent: str,
    tokens_used: int,
    product_ids: Optional[List[int]] = None,
) -> None:
    """异步写入 L1 + L2 缓存（不阻塞主流程）。"""

async def invalidate_by_product_ids(product_ids: List[int]) -> int:
    """按商品 ID 精准失效缓存。返回清除条数。"""

async def invalidate_by_prompt_hash(system_prompt_hash: str) -> int:
    """Prompt 模板变更时全量失效。"""
```

---

## 四、各层详细设计

### 4.1 L1 — Redis 精确缓存

#### 4.1.1 Key 设计

```
格式: llm:exact:{sha256_hex}
内容: query + "\n" + model + "\n" + str(temperature) + "\n" + system_prompt_hash + "\n" + context_hash

SHA256 输入示例（实际使用时拼接为单个字符串）:
"iPhone 15 多少钱\nqwen-plus\n0.3\na1b2c3d4\ne5f6g7h8"
```

**context_hash 的作用**：区分相同用户问题但不同检索结果（例如知识库更新后同一 query 召回不同文档）。如果缓存时不区分 context，可能导致返回过期答案。

- **RAG 路径**：`context_hash = sha256(",".join(sorted(doc_ids_of_retrieved_chunks)))`
- **Agent 路径**：`context_hash = sha256(json.dumps(tool_results, sort_keys=True))`

#### 4.1.2 Value 设计

```json
{
  "v": 1,
  "answer": "iPhone 15 目前售价 5999 元起...",
  "sources": [
    {"doc_name": "iPhone 15 规格.md", "chunk_index": 3, "score": 0.85}
  ],
  "intent": "product_consult",
  "tokens_used": 456,
  "ts": 1754067600
}
```

- `v`：版本号，便于后续数据结构升级
- `ts`：时间戳，用于监控和统计

#### 4.1.3 TTL

| 缓存类型 | TTL | 理由 |
|----------|-----|------|
| 意图识别 | 3600s（1小时） | 意图几乎不变 |
| 答案生成 | 7200s（2小时） | 商品信息半衰期 |
| 查询改写 | 1800s（30分钟） | 多轮对话上下文变化快 |

#### 4.1.4 连接复用

rag-backend 通过 `redis-py` 异步客户端连接 Redis（与 Java 后端共享同一 Redis 实例，使用 db=11）。使用连接池避免每次查询建连。

```python
import redis.asyncio as aioredis

# 初始化（在 FastAPI lifespan 中完成）
redis_client = aioredis.from_url(
    "redis://127.0.0.1:6380/11",   # 宿主机端口（容器内为 6379）
    max_connections=16,
    socket_timeout=2,
    socket_connect_timeout=1,
)
```

**容错**：Redis 不可用时所有读写操作静默降级（返回 None），不影响 LLM 主流程。

---

### 4.2 L2 — ES 语义缓存

#### 4.2.1 Collection 设计

**索引**：`stellar_llm_cache`（`CACHE_ES_INDEX`，由 `ESCacheCollection` 自动创建，与知识库索引 `stellar_kb_chunks` 独立）

```python
col = ESCacheCollection()
```

#### 4.2.2 Document 结构

存入时的 metadata 字段：

| 字段 | 类型 | 必填 | 说明 |
|------|------|------|------|
| `answer` | str | 是 | LLM 原始回答 |
| `query` | str | 是 | 用户原始问题（用于追溯和调试） |
| `model` | str | 是 | 模型名（`deepseek-chat` / `qwen-plus`） |
| `temperature` | float | 是 | 温度参数 |
| `system_prompt_hash` | str | 是 | Prompt 模板 SHA256 |
| `context_hash` | str | 是 | 检索结果/工具结果 SHA256 |
| `context_keys_json` | str | 否 | 证据指纹（排序去重后的 `context_keys`）；与规格签名、否定极性共同决定是否放宽到 0.80 |
| `intent` | str | 是 | 意图分类结果 |
| `sources_json` | str | 否 | JSON 序列化的引用来源 |
| `tokens_used` | int | 否 | Token 用量 |
| `created_at` | float | 是 | Unix 时间戳（用于 TTL 清理） |
| `hit_count` | int | 否 | 命中计数（默认 0，用于热度排序） |
| `product_ids` | str | 否 | 逗号分隔的商品 ID 列表（用于精准失效） |

向量值：`query` 的 Embedding（复用现有 `text-embedding-v2` / `bge-large-zh-v1.5`）。

#### 4.2.3 检索与判重流程

```
query → Embedding
  → ES 语义缓存索引向量检索 (k=5)
  → 过滤：model、temperature、system_prompt_hash 完全匹配
  → 本地 numpy 余弦精排（query embedding vs 候选向量）
  → 否定极性不一致 → 直接拒绝（硬闸，与阈值无关）
  → 阈值：证据指纹 + 规格签名 + 否定极性均一致 = 0.80（LLM_CACHE_SEMANTIC_RERANK_THRESHOLD_EVIDENCE），否则 0.90（LLM_CACHE_SEMANTIC_RERANK_THRESHOLD）
  → 最高相似度 ≥ 阈值 → 命中
  → 否则 → miss
```

**为什么用本地余弦而非 Reranker 二次精排**：

| 方法 | 阈值 | 典型准确率 | 说明 |
|------|------|-----------|------|
| 本地余弦相似度 | 0.90（证据一致 0.80） | 已在生产验证 | 复用 query embedding，无额外模型往返 |
| BGE Reranker 精排 | — | — | 仅用于知识库检索精排，不参与缓存判重 |

L2 判重直接复用已算出的 query embedding 与候选向量做余弦，不额外加载 Reranker；检索侧 Reranker 仍由 `app/rag/retriever.py` 使用。

#### 4.2.4 容量与淘汰

- **最大容量**：5000 条（可配置）
- **淘汰策略**：
  - 惰性清理：检索时跳过 `created_at + TTL < now()` 的过期条目
  - 定期清理：每 30 分钟扫描一次，删除过期条目
  - 容量满时：淘汰 `hit_count` 最低的 20%

#### 4.2.5 TTL

| 缓存类型 | TTL |
|----------|-----|
| 意图识别 | 3600s |
| 答案生成 | 7200s |
| 查询改写 | 1800s |

与 L1 Redis TTL 保持一致。

---

### 4.3 L3 — 真实 LLM 调用（现状不变）

L1 + L2 全 miss 时走原有 LLM 调用流程。调用完成后 **异步** 回写 L1 和 L2：

```python
# 伪代码
answer = await llm_call(...)
asyncio.create_task(put_cached_answer(..., answer, ...))
return answer  # 不等待缓存写入完成
```

回写失败不影响用户应答（try-catch + 日志告警）。

---

## 五、接入点

### 5.1 意图识别缓存 — `agent/nodes.py:intent_classification_node`

> 下方伪代码为设计阶段命名；当前实现 API 为 `get_cache_sync()` / `put_cache_sync()`（`app/rag/llm_cache.py`）。

**优先级**：P1（预期命中率 50-70%）  
**缓存层**：L1（Redis 精确）+ L2（ES 语义）
**Key 特殊性**：意图识别不依赖 context（工具结果），key 不包含 context_hash

**接入伪代码**：

```python
def intent_classification_node(state):
    query = _get_last_user_query(state)
    
    # === 缓存查询 ===
    intent_result = await get_cached_answer(
        query=query,
        model=LLM_MODEL_NAME,
        temperature=LLM_TEMPERATURE,
        system_prompt_hash=INTENT_PROMPT_HASH,   # 固定常量
        context_hash=None,                        # 意图不依赖 context
    )
    if intent_result:
        return {
            "intent": intent_result["intent"],
            "intent_confidence": intent_result.get("confidence", 0.9),
        }
    
    # === 原逻辑：调用 LLM ===
    llm = get_langchain_chat()
    result = llm.invoke(...)
    intent = result.get("intent")
    confidence = result.get("confidence")
    
    # === 异步回写缓存 ===
    asyncio.create_task(put_cached_answer(
        query=query,
        model=LLM_MODEL_NAME,
        temperature=LLM_TEMPERATURE,
        system_prompt_hash=INTENT_PROMPT_HASH,
        context_hash=None,
        answer=json.dumps(result),
        sources=[],
        intent=intent,
        tokens_used=...,
    ))
    
    return {"intent": intent, "intent_confidence": confidence}
```

### 5.2 Agent 答案生成缓存 — `agent/nodes.py:generate_answer_node`

**优先级**：P0（预期命中率 25-35%）  
**缓存层**：L1 + L2  
**context_hash**：`sha256(json.dumps(tool_result, sort_keys=True))`  
**system_prompt_hash**：`sha256(AGENT_SYSTEM_PROMPT)`

**接入伪代码**：

```python
def generate_answer_node(state):
    query = _get_last_user_query(state)
    intent = state.get("intent")
    tool_result = state.get("tool_results", {})
    
    # 生成 context_hash
    context_hash = sha256(json.dumps(tool_result, sort_keys=True))
    
    # === 缓存查询 ===
    cached = await get_cached_answer(
        query=query,
        model=LLM_MODEL_NAME,
        temperature=LLM_TEMPERATURE,
        system_prompt_hash=AGENT_PROMPT_HASH,
        context_hash=context_hash,
    )
    if cached:
        return {
            "final_answer": cached["answer"],
            "stream_chunks": list(cached["answer"]),  # 伪流式
            "from_cache": True,
        }
    
    # === 原逻辑：流式调用 LLM ===
    answer_chunks = []
    for chunk in llm.stream([sys_msg, user_msg]):
        ...
    full_answer = "".join(answer_chunks)
    
    # === 异步回写 ===
    product_ids = _extract_product_ids(tool_result)
    asyncio.create_task(put_cached_answer(
        query=query,
        model=LLM_MODEL_NAME,
        temperature=LLM_TEMPERATURE,
        system_prompt_hash=AGENT_PROMPT_HASH,
        context_hash=context_hash,
        answer=full_answer,
        sources=[],
        intent=intent,
        tokens_used=...,
        product_ids=product_ids,
    ))
    
    return {"final_answer": full_answer, "stream_chunks": answer_chunks}
```

### 5.3 RAG 答案生成缓存 — `rag/chains.py:astream_answer_with_sources`

**优先级**：P0  
**缓存层**：L1 + L2  
**context_hash**：`sha256(",".join(sorted([s.doc_id for s in ranked_docs])))`

历史接入点曾是 `chains.py:122-130`（该 RAG 直连链路已于 2026-10 删除，见 §2.2 说明）；当前 `_QueryCache` 的接入点是 `agent/nodes.py` 的 FAQ 旁路（`generate_answer_node` 内 `get_query_cache().get()/put()`）。改造方案原理不变：**把 FAQ 旁路的 `get_query_cache().get()` 替换为新的 `get_cached_answer()` 调用**。

```python
async def astream_answer_with_sources(query, ...):
    # 1) 先查缓存（替换原有 _QueryCache）
    cached = await get_cached_answer(
        query=query,
        model=LLM_MODEL_NAME,
        temperature=LLM_TEMPERATURE,
        system_prompt_hash=RAG_PROMPT_HASH,
        context_hash=None,  # 此时还没有检索结果，context_hash 在写缓存时补充
    )
    if cached:
        for ch in cached["answer"]:
            yield {"type": "token", "content": ch}
        yield {"type": "sources", "data": cached["sources"]}
        yield {"type": "done", "tokens": cached.get("tokens_used", 0)}
        return
    
    # 2-5) 原有流程...
    ...
    
    # 回写时带上 context_hash
    context_hash = sha256(",".join(sorted([s["doc_id"] for s in sources])))
    asyncio.create_task(put_cached_answer(
        query=query, ...,
        context_hash=context_hash,
        ...
    ))
```

**注意**：RAG 路径的缓存查询在两阶段进行：
- **检索前**：不带 `context_hash`，仅语义匹配问题本身
- **写入时**：带上实际的 `context_hash`，后续检索结果相同时精确命中

### 5.4 查询改写缓存 — `rag/chains.py:_rewrite_query_if_needed`

**优先级**：P1  
**缓存层**：仅 L1（改写结果短，语义维度低）  
**Key**：`sha256(query + "\n".join(history))`

### 5.5 不需要缓存的部分

- **缺参追问**（`agent/nodes.py:444`）：高随机性，命中率 <5%
- **闲聊兜底**（`agent/nodes.py:806`）：低频，不值得
- **工具调用本身**：走 Mall Java 后端 API，自身已有 Spring Cache

---

## 六、失效策略

### 6.1 自动过期（TTL）

| 缓存 | TTL | 机制 |
|------|-----|------|
| L1 Redis 答案 | 7200s | Redis `EXPIRE`，到期自动删除 |
| L1 Redis 意图 | 3600s | Redis `EXPIRE` |
| L1 Redis 改写 | 1800s | Redis `EXPIRE` |
| L2 ES 答案 | 7200s | TTL 字段过滤 + 容量淘汰 |
| L2 ES 意图 | 3600s | 同 |

### 6.2 精准失效（按商品 ID）

**触发条件**：Mall 后端 SPU 信息变更（价格、库存、规格等）。

**流程**：
```
Mall Java 后端 SPU 更新
  → 发布事件 / 调用 rag-backend 内部接口
  → rag-backend: invalidate_by_product_ids([123, 456])
    → L2 ES：metadata.product_ids 含任一 ID → 标记失效
    → L1 Redis：精确 key 已自动过期（2h TTL），无需额外操作
```

**实现方式**：利用你现有的 `api/internal.py` 商品同步管道。在 SPU 同步成功后追加一行清除逻辑：

```python
# internal.py sync_spu 函数末尾
await invalidate_by_product_ids([spu_id])
```

### 6.3 批量失效

| 场景 | 操作 | 影响范围 |
|------|------|----------|
| Prompt 模板变更 | `invalidate_by_prompt_hash(old_hash)` | 仅旧模板的缓存 |
| 知识库全量重建 | 重建后显式 `invalidate_bm25_cache()` | L2 ES 按 product_ids 精准失效，L1 自然过期 |
| 模型升级（qwen-plus → qwen-max） | 全量清除 | L1 + L2 全部 |

### 6.4 缓存穿透防护

对于恶意高频查询相同 miss 的问题，加 **布隆过滤器** 或记录 miss 计数：

```
intent_cache_miss:qwen-plus:0.3:INTENT_HASH:total   → 记录 miss 总数
intent_cache_miss:qwen-plus:0.3:INTENT_HASH:{query_hash}  → 单 query miss 计数（TTL=60s）
```

连续 miss 同一 query 超过 3 次 → 暂时不写缓存（可能是异常流量）。

---

## 七、配置项

在 `app/config.py` 新增以下配置：

```python
# ============ LLM 缓存 ============

# L1 Redis 缓存
LLM_CACHE_REDIS_ENABLED: bool = True
LLM_CACHE_REDIS_TTL_ANSWER: int = 7200       # 答案缓存 TTL（秒）
LLM_CACHE_REDIS_TTL_INTENT: int = 3600       # 意图缓存 TTL（秒）

# L2 ES 语义缓存
LLM_CACHE_SEMANTIC_ENABLED: bool = True
LLM_CACHE_SEMANTIC_MAXSIZE: int = 5000        # 最大条目数
LLM_CACHE_SEMANTIC_TTL_ANSWER: int = 7200     # 答案缓存 TTL（秒）
LLM_CACHE_SEMANTIC_TTL_INTENT: int = 3600     # 意图缓存 TTL（秒）
LLM_CACHE_SEMANTIC_RERANK_THRESHOLD: float = 0.90  # 本地余弦相似度命中阈值
LLM_CACHE_SEMANTIC_RERANK_THRESHOLD_EVIDENCE: float = 0.80  # 证据一致时的放宽阈值
LLM_CACHE_SEMANTIC_K: int = 5                 # 召回候选数

# 全局开关
LLM_CACHE_ENABLED: bool = True                # 总开关
```

**与现有配置的共存**：`QUERY_CACHE_*` 与 `LLM_CACHE_*` 独立运作。`_QueryCache` 未被弃用，而是收敛为 Agent 链路的 FAQ 旁路（仅 `product_consult` + `kb_search` 静态知识，阈值 `QUERY_CACHE_SIM_THRESHOLD=0.92`）；实时数据类工具结果只走 L1/L2/L3 三层缓存。

---

## 八、监控与运维

### 8.1 统计指标

通过日志埋点 + Prometheus 指标暴露：

| 指标 | 说明 | 采集方式 |
|------|------|----------|
| `llm_cache_hit_total{layer=l1|l2}` | L1/L2 命中次数 | Counter |
| `llm_cache_miss_total` | 未命中次数 | Counter |
| `llm_cache_hit_ratio` | 综合命中率 | `hit / (hit + miss)` |
| `llm_cache_latency_ms{layer=l1|l2}` | 各层查询延迟 | Histogram |
| `llm_cache_write_failures_total` | 写入失败次数 | Counter |
| `llm_cache_size{layer=l1|l2}` | 缓存条目数 | Gauge |
| `llm_cache_revenue_saved` | 节省的 LLM 费用 | 估算（命中数 × 单次成本） |

### 8.2 日志规范

```
[LLMCache] L1_HIT    query="iPhone 15 多少钱" latency_ms=2
[LLMCache] L2_HIT    query="苹果15 价格"      latency_ms=48  best_score=0.93
[LLMCache] MISS      query="宇宙飞船怎么买"    latency_ms=55
[LLMCache] WRITE_OK  query="iPhone 15 多少钱" layers=L1+L2
[LLMCache] WRITE_ERR query="..."             error="Redis timeout"
```

### 8.3 管理端点

在 `api/admin.py` 新增缓存管理接口（需 ADMIN 角色）：

```
GET  /api/admin/cache/stats          → 缓存统计（LLM 缓存 + kb_query_cache 本进程指标 + tool_cache 跨 worker 工具层命中率）
POST /api/admin/cache/clear          → 清空 L1+L2 LLM 缓存、KB 查询缓存（共享版本递增）与当前进程 FAQ 缓存
POST /api/admin/cache/invalidate     → 按 product_ids 精准失效
```

### 8.4 Redis key 分析

定期执行 Redis `INFO KEYSPACE` 和 `--bigkeys` 分析：

```bash
redis-cli -n 11 INFO keyspace
redis-cli -n 11 --bigkeys
```

监控 db=11 的内存占用，确保不会挤占 Java 后端的 Redis 缓冲区（当前 maxmemory=256MB，预估 LLM 缓存占用 <20MB）。

---

## 九、实施计划

### Phase 1：基础设施（1 天）

- [ ] 新建 `app/rag/llm_cache.py` 模块，实现 `get_cached_answer()` / `put_cached_answer()` / `invalidate()` 三个接口
- [ ] 在 FastAPI `lifespan` 中初始化 Redis 异步客户端
- [x] 在 ES 中创建语义缓存索引（已由 `ESCacheCollection` 完成）
- [ ] 新增 `config.py` 配置项
- [ ] 编写单元测试

### Phase 2：接入 Agent 路径（1 天）

- [ ] 意图识别节点接入缓存
- [ ] 答案生成节点接入缓存
- [ ] 保持流式 SSE 兼容（缓存命中时模拟伪流式输出）
- [ ] 端到端测试（命中 / 未命中 / Redis 降级）

### Phase 3：接入 RAG 路径（0.5 天）

- [ ] `chains.py` 替换 `_QueryCache` 为新的 `get_cached_answer()`
- [ ] 查询改写接入 L1 缓存

### Phase 4：失效与监控（1 天）

- [ ] `api/internal.py` 同步流程接入 `invalidate_by_product_ids()`
- [ ] 日志埋点
- [ ] 管理端点
- [ ] Grafana 面板配置

### Phase 5：灰度与迭代（持续）

- [ ] 先在开发环境验证 1 周，观察命中率
- [ ] 根据实际命中率调参（阈值、TTL、容量）
- [ ] 全量上线后监控 2 周，确认收益
- [ ] 根据数据决定是否引入布隆过滤器、预生成缓存等高级特性

---

## 十、风险与预案

| 风险 | 概率 | 影响 | 预案 |
|------|------|------|------|
| Redis 连接超时 | 低 | 缓存全 miss，走原始 LLM | 超时设为 1s，降级不影响主流程 |
| ES 检索变慢 | 中 | L2 查询耗时增加 | 超时即降级，只返回 L1 结果 |
| 缓存返回过期答案 | 中 | 用户看到错误信息 | 2h TTL + 商品变更精准失效 |
| 本地余弦计算开销 | 低 | 大候选集下耗时上升 | 限制 K（当前 5），命中回写 L1 |
| 缓存内存占用过大 | 低 | Redis OOM | maxmemory-policy=allkeys-lru 自动淘汰 |

---

## 十一、效果预估（基于 1000 次/天问答量）

### 11.1 成本

| 项目 | 无缓存 | 有缓存（35%命中率） | 节省 |
|------|--------|---------------------|------|
| 每日 LLM 调用次数 | 2000 次 | 1300 次 | -35% |
| 每日 LLM 费用 | ¥2.70 | ¥1.86 | -¥0.84/天 |
| 每月 LLM 费用 | ¥81 | ¥56 | -¥25/月 |
| Embedding 增量成本 | ¥0 | ~¥0.05/天 | — |

### 11.2 延迟

| 阶段 | 无缓存 | 缓存命中 | 提升 |
|------|--------|----------|------|
| 意图识别 | 800-1500ms | <10ms | 99% |
| 答案生成 | 2000-5000ms | <10ms | 99% |
| 缓存查询 | — | 5-50ms | — |
| **端到端** | **3-7s** | **0.3-0.6s** | **85-90%** |

### 11.3 首字延迟（TTFB）用户体验对比

```
无缓存: 用户输入 → ...等待... → 2-3秒后首字出现 → 逐字输出
有缓存: 用户输入 → 100ms 内 → 完整答案直接呈现（伪流式）
```

---

## 附录 A：Prompt Hash 常量定义

```python
# 这些 hash 在系统启动时计算一次，缓存在内存中
import hashlib

# agent/prompts.py 中的 prompt 模板
INTENT_PROMPT_HASH = hashlib.sha256(INTENT_CLASSIFICATION_PROMPT.encode()).hexdigest()
AGENT_PROMPT_HASH = hashlib.sha256(AGENT_SYSTEM_PROMPT.encode()).hexdigest()

# rag/chains.py 中的 prompt 模板
RAG_PROMPT_HASH = hashlib.sha256(SYSTEM_PROMPT.encode()).hexdigest()
REWRITE_PROMPT_HASH = hashlib.sha256(REWRITE_PROMPT.encode()).hexdigest()
```

## 附录 B：Redis 连接配置

```python
# rag-backend 连接 Java 后端共享的 Redis（db=11）
REDIS_URL = "redis://127.0.0.1:6380/11"   # 宿主机端口（容器内为 6379）
REDIS_MAX_CONNECTIONS = 16
REDIS_SOCKET_TIMEOUT = 2       # 不宜太长，缓存 miss 走 LLM
REDIS_SOCKET_CONNECT_TIMEOUT = 1
REDIS_RETRY_ON_TIMEOUT = False  # 不重试，缓存 miss 可接受
```

## 附录 C：ES 按商品 ID 失效示例

```python
# 按 product_ids 精准失效（ES terms 查询，避免子串误匹配）
body = {"query": {"terms": {"product_ids": [123, 456]}}}
# 存储时 product_ids 为数组字段，不用逗号拼接
```

---

> **文档维护**：本文档随 LLM 缓存功能的一同迭代。重大架构变更请更新本文档并通知团队。
