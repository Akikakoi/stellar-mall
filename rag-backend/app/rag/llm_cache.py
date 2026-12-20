"""LLM 三层缓存：L1 Redis 精确 + L2 ES 语义 + L3 真实 LLM 调用。

用法：
    from app.rag.llm_cache import get_llm_cache

    cache = get_llm_cache()
    hit = await cache.get(query=..., model=..., ...)
    if hit:
        return hit
    answer = await call_llm(...)
    await cache.put(query=..., answer=..., ...)
"""
from __future__ import annotations

import asyncio
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, List, Optional

from app.config import settings
from app.core.logger import logger
from app.rag import llm_cache_semantic as _semantic_impl
from app.rag.llm_cache_context import (
    _context_keys_equal,
    _context_matches,
    _effective_threshold,
    _negation_polarity,
    _query_spec_signature,
    _safe_load_suggestions,
)
from app.rag.llm_cache_support import (
    _bloom_add,
    _bloom_may_exist,
    _BloomFilter,
    _CacheMetrics,
    _metrics,
    _pid_index_key,
    _redis_key,
    _sha256,
    _SyncFlight,
    single_flight_sync,
)

# 兼容旧引用：这些名称历史上直接从本模块导入（测试与其它模块在使用）。
__all__ = [
    "LLMCache",
    "get_llm_cache",
    "get_cache_sync",
    "put_cache_sync",
    "get_cache_metrics",
    "init_redis",
    "get_redis_sync",
    "is_redis_available",
    "close_redis",
    "single_flight_sync",
    "invalidate_llm_cache_nowait",
    "INTENT_PROMPT_HASH",
    "AGENT_PROMPT_HASH",
    "REWRITE_PROMPT_HASH",
    "_BloomFilter",
    "_CacheMetrics",
    "_SyncFlight",
    "_context_matches",
    "_context_keys_equal",
    "_effective_threshold",
    "_negation_polarity",
    "_query_spec_signature",
    "_safe_load_suggestions",
    "_sha256",
    "_redis_key",
    "_pid_index_key",
    "_metrics",
    "_semantic_search_sync",
]



# 方案C：缓存写入专用后台线程池。写入（embedding + ES 落库）较重且与当前请求无关，
# 放后台线程执行，避免阻塞 LLM 回答链路的返回。容量按 CPU 数限定。
_CACHE_WRITE_EXECUTOR: ThreadPoolExecutor = ThreadPoolExecutor(
    max_workers=min(4, max(1, os.cpu_count() or 2)),
    thread_name_prefix="llm-cache-write",
)

# ==============================================
# Redis 对象（模块级，启动时由 lifespan 注入）
# ==============================================
_redis_client: Any = None   # 异步客户端（FastAPI async 路径用）
_redis_sync: Any = None     # 同步客户端（LangGraph 线程池路径用）
_redis_available = False


async def init_redis() -> bool:
    """初始化 Redis 异步 + 同步客户端。成功返回 True，失败返回 False。"""
    global _redis_client, _redis_sync, _redis_available
    if not settings.LLM_CACHE_REDIS_ENABLED:
        logger.info("[LLMCache] L1 Redis 缓存已关闭")
        return False
    try:
        import redis.asyncio as aioredis  # type: ignore
        _redis_client = aioredis.from_url(
            settings.LLM_CACHE_REDIS_URL,
            max_connections=16,
            socket_timeout=2,
            socket_connect_timeout=1,
            retry_on_timeout=False,
            decode_responses=True,
        )
        pong = await _redis_client.ping()
        # 同时创建同步客户端（供线程池中的 LangGraph 节点使用）
        import redis as sync_redis
        _redis_sync = sync_redis.from_url(
            settings.LLM_CACHE_REDIS_URL,
            socket_timeout=2,
            socket_connect_timeout=1,
            decode_responses=True,
        )
        _redis_available = bool(pong)
        if _redis_available:
            logger.info(f"[LLMCache] L1 Redis 已连接: {settings.LLM_CACHE_REDIS_URL}")
        else:
            logger.warning("[LLMCache] L1 Redis PING 失败，降级为 ES-only 缓存")
    except Exception as e:
        _redis_available = False
        _redis_sync = None
        logger.warning(f"[LLMCache] L1 Redis 不可用 ({e})，降级为 ES-only 缓存")
    return _redis_available


def get_redis_sync():
    """供 Agent 指标/幂等守卫复用的同步 Redis 客户端；不可用时返回 None。"""
    return _redis_sync if _redis_available else None


def is_redis_available() -> bool:
    return _redis_available


async def close_redis() -> None:
    """关闭 Redis 连接。"""
    global _redis_client, _redis_sync, _redis_available
    if _redis_client:
        try:
            await _redis_client.close()
        except Exception:
            pass
    if _redis_sync:
        try:
            _redis_sync.close()
        except Exception:
            pass
    _redis_client = None
    _redis_sync = None
    _redis_available = False



# ==============================================
# Prompt Hash 常量（启动时计算一次）
# ==============================================
# 这些 hash 在 import 时计算一次，变化时重启生效
INTENT_PROMPT_HASH = ""  # 延迟计算，避免循环 import
AGENT_PROMPT_HASH = ""
REWRITE_PROMPT_HASH = ""


def _init_prompt_hashes() -> None:
    """延迟计算 Prompt Hash（避免循环 import）。"""
    global INTENT_PROMPT_HASH, AGENT_PROMPT_HASH, REWRITE_PROMPT_HASH
    try:
        from app.agent.prompts import (
            AGENT_SYSTEM_PROMPT,
            CONTEXT_REWRITE_PROMPT,
            INTENT_CLASSIFICATION_PROMPT,
        )
        INTENT_PROMPT_HASH = _sha256(INTENT_CLASSIFICATION_PROMPT)
        AGENT_PROMPT_HASH = _sha256(AGENT_SYSTEM_PROMPT)
        REWRITE_PROMPT_HASH = _sha256(CONTEXT_REWRITE_PROMPT)
    except Exception:
        INTENT_PROMPT_HASH = _sha256("intent_fallback")
        AGENT_PROMPT_HASH = _sha256("agent_fallback")
        REWRITE_PROMPT_HASH = _sha256("rewrite_fallback")


# ==============================================
# 指标统计
# ==============================================
def get_cache_metrics() -> Dict[str, Any]:
    return _metrics.snapshot()



# ==============================================
# L1: Redis 精确缓存
# ==============================================
async def _redis_get(
    query: str, model: str, temperature: float,
    system_prompt_hash: str, context_hash: Optional[str],
    cache_type: str = "answer",
) -> Optional[Dict[str, Any]]:
    """从 Redis 精确缓存获取。"""
    if not _redis_available or not _redis_client:
        return None
    # 布隆快速负判定：从未写入过 → 直接 miss，省去 Redis 往返
    if not _bloom_may_exist(query, model, temperature, system_prompt_hash, context_hash, cache_type):
        return None
    t0 = time.monotonic()
    try:
        key = _redis_key(query, model, temperature, system_prompt_hash, context_hash, cache_type)
        raw = await _redis_client.get(key)
        if raw:
            data = json.loads(raw)
            elapsed = (time.monotonic() - t0) * 1000
            _metrics.incr("l1_hits")
            _metrics.record_latency("l1", elapsed)
            logger.debug(f"[LLMCache] L1 HIT  query={query[:30]}...  latency={elapsed:.1f}ms")
            return data
    except Exception as e:
        logger.warning(f"[LLMCache] L1 GET 异常: {e}")
    return None


async def _redis_put(
    query: str, model: str, temperature: float,
    system_prompt_hash: str, context_hash: Optional[str],
    data: Dict[str, Any], ttl: int = 7200, cache_type: str = "answer",
    product_ids: Optional[List[int]] = None,
) -> bool:
    """写入 Redis 精确缓存（异步）。携带 product_ids 时同步登记反向索引，供失效时精准删除。"""
    if not _redis_available or not _redis_client:
        return False
    try:
        key = _redis_key(query, model, temperature, system_prompt_hash, context_hash, cache_type)
        data["_cached_at"] = time.time()
        await _redis_client.setex(key, ttl, json.dumps(data, ensure_ascii=False))
        if product_ids:
            for pid in product_ids:
                ik = _pid_index_key(pid)
                await _redis_client.sadd(ik, key)
                await _redis_client.expire(ik, ttl)
        _metrics.incr("write_oks")
        _bloom_add(query, model, temperature, system_prompt_hash, context_hash, cache_type)
        return True
    except Exception as e:
        _metrics.write_fails += 1
        logger.warning(f"[LLMCache] L1 PUT 异常: {e}")
        return False


def _redis_get_sync(
    query: str, model: str, temperature: float,
    system_prompt_hash: str, context_hash: Optional[str],
    cache_type: str = "answer",
) -> Optional[Dict[str, Any]]:
    """从 Redis 精确缓存获取（同步，供线程池中的 LangGraph 节点使用）。"""
    if not _redis_available or not _redis_sync:
        return None
    # 布隆快速负判定：从未写入过 → 直接 miss，省去 Redis 往返
    if not _bloom_may_exist(query, model, temperature, system_prompt_hash, context_hash, cache_type):
        return None
    t0 = time.monotonic()
    try:
        key = _redis_key(query, model, temperature, system_prompt_hash, context_hash, cache_type)
        raw = _redis_sync.get(key)
        if raw:
            data = json.loads(raw)
            elapsed = (time.monotonic() - t0) * 1000
            _metrics.incr("l1_hits")
            _metrics.record_latency("l1", elapsed)
            logger.debug(f"[LLMCache] L1 HIT(sync)  query={query[:30]}...  latency={elapsed:.1f}ms")
            return data
    except Exception as e:
        logger.warning(f"[LLMCache] L1 GET(sync) 异常: {e}")
    return None


def _redis_put_sync(
    query: str, model: str, temperature: float,
    system_prompt_hash: str, context_hash: Optional[str],
    data: Dict[str, Any], ttl: int = 7200, cache_type: str = "answer",
    product_ids: Optional[List[int]] = None,
) -> bool:
    """写入 Redis 精确缓存（同步）。携带 product_ids 时同步登记反向索引，供失效时精准删除。"""
    if not _redis_available or not _redis_sync:
        return False
    try:
        key = _redis_key(query, model, temperature, system_prompt_hash, context_hash, cache_type)
        data["_cached_at"] = time.time()
        _redis_sync.setex(key, ttl, json.dumps(data, ensure_ascii=False))
        if product_ids:
            for pid in product_ids:
                ik = _pid_index_key(pid)
                _redis_sync.sadd(ik, key)
                _redis_sync.expire(ik, ttl)
        _metrics.incr("write_oks")
        _bloom_add(query, model, temperature, system_prompt_hash, context_hash, cache_type)
        return True
    except Exception as e:
        _metrics.write_fails += 1
        logger.warning(f"[LLMCache] L1 PUT(sync) 异常: {e}")
        return False



# ==============================================
# L2: ES 语义缓存
# ==============================================
def _get_semantic_collection():
    """获取或初始化 ES 语义缓存 collection（已从 Chroma 迁移，接口保持同构）。"""
    return _semantic_impl.get_semantic_collection()


async def _semantic_search(
    query: str,
    model: str,
    temperature: float,
    system_prompt_hash: str,
    cache_type: str = "answer",
    context_hash: Optional[str] = None,
    query_emb: Optional[List[float]] = None,
    context_keys: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    return await _semantic_impl.semantic_search(
        _get_semantic_collection,
        query=query,
        model=model,
        temperature=temperature,
        system_prompt_hash=system_prompt_hash,
        cache_type=cache_type,
        context_hash=context_hash,
        query_emb=query_emb,
        context_keys=context_keys,
    )


def _semantic_search_sync(
    query: str,
    model: str,
    temperature: float,
    system_prompt_hash: str,
    cache_type: str = "answer",
    context_hash: Optional[str] = None,
    query_emb: Optional[List[float]] = None,
    context_keys: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    return _semantic_impl.semantic_search_sync(
        _get_semantic_collection,
        query=query,
        model=model,
        temperature=temperature,
        system_prompt_hash=system_prompt_hash,
        cache_type=cache_type,
        context_hash=context_hash,
        query_emb=query_emb,
        context_keys=context_keys,
    )


async def _semantic_put(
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
    cache_type: str = "answer",
    suggestions: Optional[List[str]] = None,
    context_keys: Optional[List[str]] = None,
) -> bool:
    return await _semantic_impl.semantic_put(
        _get_semantic_collection,
        query=query,
        model=model,
        temperature=temperature,
        system_prompt_hash=system_prompt_hash,
        context_hash=context_hash,
        answer=answer,
        sources=sources,
        intent=intent,
        tokens_used=tokens_used,
        product_ids=product_ids,
        cache_type=cache_type,
        suggestions=suggestions,
        context_keys=context_keys,
    )



# ==============================================
# 方案C：后台异步缓存写入执行体
# ==============================================
def _do_put_sync(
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
    cache_type: str = "answer",
    suggestions: Optional[List[str]] = None,
    context_keys: Optional[List[str]] = None,
) -> None:
    """在后台线程池中真正执行 L1 + L2 写入。与 async put() 等价，只做写、不做读。"""
    try:
        if not settings.LLM_CACHE_ENABLED or not answer or not answer.strip():
            return
        # L1: 同步写 Redis
        ttl = settings.LLM_CACHE_REDIS_TTL_ANSWER if cache_type == "answer" else settings.LLM_CACHE_REDIS_TTL_INTENT
        data = {
            "v": 1,
            "answer": answer,
            "sources": sources,
            "intent": intent,
            "tokens_used": tokens_used,
            "ts": int(time.time()),
            "suggestions": suggestions or [],
        }
        _redis_put_sync(query, model, temperature, system_prompt_hash, context_hash, data, ttl, cache_type,
                        product_ids=product_ids)
        # L2: ES 语义写入（内部是同步 client，但方法为 async，用 asyncio.run 驱动）
        try:
            asyncio.run(_semantic_put(
                query=query, model=model, temperature=temperature,
                system_prompt_hash=system_prompt_hash, context_hash=context_hash,
                answer=answer, sources=sources, intent=intent,
                tokens_used=tokens_used, product_ids=product_ids,
                cache_type=cache_type, suggestions=suggestions,
                context_keys=context_keys,
            ))
        except RuntimeError as e:
            # 后台写线程不应有运行中的事件循环；出现说明调用环境异常，记日志便于排查
            logger.warning(f"[LLMCache] L2 写入被跳过（当前线程已有事件循环）: {e}")
    except Exception as e:
        logger.warning(f"[LLMCache] 异步写入失败(后台): {e}")


# ==============================================
# 公开 API
# ==============================================
class LLMCache:
    """LLM 三层缓存统一接口"""

    async def get(
        self,
        query: str,
        model: str,
        temperature: float,
        system_prompt_hash: str,
        context_hash: Optional[str] = None,
        cache_type: str = "answer",
        context_keys: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """查询缓存：L1 → L2，命中返回结果，未命中返回 None。"""
        if not settings.LLM_CACHE_ENABLED:
            return None

        # L1: Redis 精确缓存
        result = await _redis_get(query, model, temperature, system_prompt_hash, context_hash, cache_type)
        if result:
            return result

        # L2: ES 语义缓存
        result = await _semantic_search(query, model, temperature, system_prompt_hash, cache_type, context_hash,
                                        context_keys=context_keys)
        if result:
            # 语义命中后，顺便回写 L1（不阻塞）。
            # 必须透传调用方的 context_hash：L1 key 由 (query, ..., context_hash) 共同决定，
            # 回写用 None 会生成一个永不匹配的 key（纯浪费一次 Redis 写 + 污染布隆过滤器）。
            asyncio.create_task(_redis_put(
                query, model, temperature, system_prompt_hash, context_hash,
                result, settings.LLM_CACHE_REDIS_TTL_ANSWER, cache_type,
            ))
            return result

        # 全部 miss
        _metrics.incr("misses")
        return None

    async def put(
        self,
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
        cache_type: str = "answer",
        suggestions: Optional[List[str]] = None,
        context_keys: Optional[List[str]] = None,
    ) -> None:
        """异步写入 L1 + L2（不阻塞主流程）。"""
        if not settings.LLM_CACHE_ENABLED:
            return
        if not answer or not answer.strip():
            return

        ttl = settings.LLM_CACHE_REDIS_TTL_ANSWER if cache_type == "answer" else settings.LLM_CACHE_REDIS_TTL_INTENT
        data = {
            "v": 1,
            "answer": answer,
            "sources": sources,
            "intent": intent,
            "tokens_used": tokens_used,
            "ts": int(time.time()),
            "suggestions": suggestions or [],
        }

        # L1 写入
        await _redis_put(query, model, temperature, system_prompt_hash, context_hash, data, ttl, cache_type,
                         product_ids=product_ids)
        # L2 写入
        await _semantic_put(
            query=query, model=model, temperature=temperature,
            system_prompt_hash=system_prompt_hash, context_hash=context_hash,
            answer=answer, sources=sources, intent=intent,
            tokens_used=tokens_used, product_ids=product_ids,
            cache_type=cache_type, suggestions=suggestions,
            context_keys=context_keys,
        )

    def get_sync(
        self,
        query: str,
        model: str,
        temperature: float,
        system_prompt_hash: str,
        context_hash: Optional[str] = None,
        cache_type: str = "answer",
        query_emb: Optional[List[float]] = None,
        context_keys: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """同步查询缓存（供线程池中的 LangGraph 节点使用）。

        L1 用 sync Redis；L2 用 ES（同步 client）+ 本函数内直算，不新建事件循环。

        :param query_emb: 可选的预计算查询向量，透传给 L2 避免重复 embedding。
        """
        if not settings.LLM_CACHE_ENABLED:
            return None

        # L1: 同步 Redis（纯同步，无 loop）
        result = _redis_get_sync(query, model, temperature, system_prompt_hash, context_hash, cache_type)
        if result:
            return result

        # L2: ES 语义缓存——走同步实现，避免 asyncio.run 每次新建/销毁事件循环
        result = _semantic_search_sync(
            query, model, temperature, system_prompt_hash, cache_type, context_hash, query_emb,
            context_keys=context_keys,
        )
        if result:
            # 语义命中后回写 L1（同步）。透传 context_hash，保证回写 key 与后续读取 key 一致。
            ttl = settings.LLM_CACHE_REDIS_TTL_ANSWER if cache_type == "answer" else settings.LLM_CACHE_REDIS_TTL_INTENT
            _redis_put_sync(query, model, temperature, system_prompt_hash, context_hash, result, ttl, cache_type)
            return result

        _metrics.incr("misses")
        return None

    def put_sync(
        self,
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
        cache_type: str = "answer",
        suggestions: Optional[List[str]] = None,
        context_keys: Optional[List[str]] = None,
    ) -> None:
        """异步化写入 L1 + L2：提交到后台线程池，不阻塞主回答链路。

        方案C：本地 embedding + ES 落库较重（秒级），放后台线程执行；
        写入对当前请求无感知，成功后对后续请求仍可命中。
        """
        _CACHE_WRITE_EXECUTOR.submit(
            _do_put_sync,
            query, model, temperature, system_prompt_hash, context_hash,
            answer, sources, intent, tokens_used, product_ids, cache_type,
            suggestions, context_keys,
        )

    async def invalidate_by_product_ids(self, product_ids: List[int]) -> int:
        """按商品 ID 精准失效语义缓存 + Redis 精确缓存。返回清除条数。"""
        col = _get_semantic_collection()
        if col is None and not (_redis_available and _redis_client):
            return 0
        if not product_ids:
            return 0
        cleared_l2 = 0
        cleared_l1 = 0
        # L2: ES 语义缓存按元数据过滤删除
        if col is not None:
            try:
                all_data = col.get(include=["metadatas"])
                all_ids = all_data.get("ids", [])
                all_metas = all_data.get("metadatas", [])
                ids_to_delete = []
                for i, meta in enumerate(all_metas):
                    if not meta:
                        continue
                    cached_pids = str(meta.get("product_ids", ""))
                    for pid in product_ids:
                        if f",{pid}," in f",{cached_pids},":
                            ids_to_delete.append(all_ids[i])
                            break
                if ids_to_delete:
                    col.delete(ids=ids_to_delete)
                cleared_l2 = len(ids_to_delete)
            except Exception as e:
                logger.warning(f"[LLMCache] 精准失效 L2 异常: {e}")
        # L1: Redis 通过 pid 反向索引集找到关联精确 key 后删除
        if _redis_available and _redis_client:
            try:
                for pid in product_ids:
                    ik = _pid_index_key(pid)
                    members = await _redis_client.smembers(ik)
                    if members:
                        cache_keys = [m if isinstance(m, str) else m.decode("utf-8") for m in members]
                        cleared_l1 += int(await _redis_client.delete(*cache_keys))
                    await _redis_client.delete(ik)
            except Exception as e:
                logger.warning(f"[LLMCache] 精准失效 L1 异常: {e}")
        if cleared_l1 or cleared_l2:
            logger.info(f"[LLMCache] 精准失效: product_ids={product_ids}  "
                        f"L2_cleared={cleared_l2}  L1_cleared={cleared_l1}")
        return cleared_l1 + cleared_l2

    async def invalidate_all(self) -> int:
        """清空所有语义缓存 + Redis 精确缓存。返回清除条数。"""
        col = _get_semantic_collection()
        cleared_l2 = 0
        if col is not None:
            try:
                cleared_l2 = col.count()
                all_ids = col.get(include=[])["ids"]
                if all_ids:
                    col.delete(ids=all_ids)
            except Exception as e:
                logger.warning(f"[LLMCache] 全量失效 L2 异常: {e}")
        # Redis L1: 精确缓存 key 与 pid 反向索引全部删除（llm:exact:* 一个前缀全覆盖）
        cleared_l1 = 0
        if _redis_available and _redis_client:
            try:
                keys = []
                async for k in _redis_client.scan_iter(match="llm:exact:*", count=500):
                    keys.append(k)
                if keys:
                    cleared_l1 = int(await _redis_client.delete(*keys))
            except Exception as e:
                logger.warning(f"[LLMCache] 全量失效 L1 异常: {e}")
        if cleared_l1 or cleared_l2:
            logger.info(f"[LLMCache] 全量失效: L2_cleared={cleared_l2}  L1_cleared={cleared_l1}")
        return cleared_l1 + cleared_l2


# ==============================================
# 单例
# ==============================================
_llm_cache_instance: Optional[LLMCache] = None


def get_llm_cache() -> LLMCache:
    """获取 LLMCache 单例（同步初始化）。"""
    global _llm_cache_instance
    if _llm_cache_instance is None:
        _llm_cache_instance = LLMCache()
        _init_prompt_hashes()
    return _llm_cache_instance


# 同步便捷方法（供 LangGraph 节点使用，在设计文档中称为 get_cache_sync / put_cache_sync）
def get_cache_sync(
    query: str, model: str, temperature: float,
    system_prompt_hash: str, context_hash: Optional[str] = None,
    cache_type: str = "answer",
    query_emb: Optional[List[float]] = None,
    context_keys: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """同步查询缓存（供 LangGraph 线程池节点使用）。

    :param query_emb: 可选预计算查询向量，透传 L2 避免重复 embedding。
    """
    return get_llm_cache().get_sync(
        query, model, temperature, system_prompt_hash, context_hash, cache_type,
        query_emb, context_keys=context_keys,
    )


def put_cache_sync(
    query: str, model: str, temperature: float,
    system_prompt_hash: str, context_hash: Optional[str],
    answer: str, sources: List[dict], intent: str, tokens_used: int,
    product_ids: Optional[List[int]] = None, cache_type: str = "answer",
    suggestions: Optional[List[str]] = None,
    context_keys: Optional[List[str]] = None,
) -> None:
    """同步写入缓存（供 LangGraph 线程池节点使用）。"""
    try:
        get_llm_cache().put_sync(
            query, model, temperature, system_prompt_hash, context_hash,
            answer, sources, intent, tokens_used, product_ids, cache_type,
            suggestions, context_keys=context_keys,
        )
    except Exception:
        pass


def invalidate_llm_cache_nowait() -> None:
    """全量失效三层缓存（L1 Redis + L2 ES），同步上下文安全调用。

    用途：知识库内容变更等"影响面大、无法按商品精准失效"的场景。
    内部自动适配事件循环：已有运行中 loop 时投递后台任务，否则同步驱动。
    """
    try:
        cache = get_llm_cache()
        try:
            loop = asyncio.get_running_loop()
            loop.create_task(cache.invalidate_all())
        except RuntimeError:
            asyncio.run(cache.invalidate_all())
    except Exception as e:
        logger.warning(f"[LLMCache] 全量失效调用失败: {e}")
