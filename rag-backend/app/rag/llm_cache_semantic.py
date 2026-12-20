"""LLM 缓存的 L2 ES 语义检索与写入实现。"""
from __future__ import annotations

import json
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.config import settings
from app.core.logger import logger
from app.core.text_normalize import normalize_query_text
from app.rag.llm_cache_context import (
    _context_matches,
    _effective_threshold,
    _negation_polarity,
    _safe_load_suggestions,
)
from app.rag.llm_cache_support import _metrics, _sha256

_semantic_collection: Any = None
_semantic_available = False

# L2 容量淘汰节流：全表扫描淘汰是重操作，两次淘汰间隔不低于此秒数
_L2_EVICT_MIN_INTERVAL = 300.0
_l2_evict_last = [0.0]  # 上次淘汰时间戳（list 包装以便函数内直接赋值）


def get_semantic_collection():
    """获取或初始化 ES 语义缓存 collection（已从 Chroma 迁移，接口保持同构）。"""
    global _semantic_collection, _semantic_available
    if _semantic_collection is not None:
        return _semantic_collection if _semantic_available else None
    if not settings.LLM_CACHE_SEMANTIC_ENABLED:
        logger.info("[LLMCache] L2 语义缓存已关闭")
        return None
    try:
        from app.rag.es_client import ESCacheCollection
        _semantic_collection = ESCacheCollection()
        logger.info(f"[LLMCache] L2 ES 语义缓存索引已就绪 "
                    f"count={_semantic_collection.count()}")
        _semantic_available = True
        return _semantic_collection
    except Exception as e:
        _semantic_available = False
        logger.warning(f"[LLMCache] L2 ES 语义缓存不可用 ({e})")
        return None


async def semantic_search(
    collection_getter: Callable[[], Any],
    query: str,
    model: str,
    temperature: float,
    system_prompt_hash: str,
    cache_type: str = "answer",
    context_hash: Optional[str] = None,
    query_emb: Optional[List[float]] = None,
    context_keys: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """从 ES 语义缓存检索。

    流程：query embedding → ES 向量检索 (k) → 过滤匹配 model/temp/sys_hash → 相似度精排 → 阈值判定。

    :param query_emb: 可选的预计算查询向量。调用方（如 retrieve 链路）若已算过同一
        query 的 embedding，应透传复用，避免重复调用云端 embedding（单次约 1.3s）。
    """
    # 开关守卫：_get_semantic_collection 的单例只在首次初始化时检查开关，
    # 运行时翻转 LLM_CACHE_SEMANTIC_ENABLED 后此处必须重新判断，否则开关失效
    if not settings.LLM_CACHE_SEMANTIC_ENABLED:
        return None
    col = collection_getter()
    if col is None:
        return None
    t0 = time.monotonic()
    try:
        if query_emb is None:
            from app.rag.embeddings import get_embeddings
            emb = get_embeddings()
            q_emb = emb.embed_query(normalize_query_text(query))
        else:
            q_emb = query_emb

        k = min(settings.LLM_CACHE_SEMANTIC_K, col.count()) if col.count() > 0 else 0
        if k == 0:
            return None
        results = col.query(query_embeddings=[q_emb], n_results=k,
                            include=["documents", "metadatas", "distances", "embeddings"])

        ids_list = results.get("ids", [[]])[0]
        metas_list = results.get("metadatas", [[]])[0]
        embeddings = results.get("embeddings", [[]])[0]

        if not ids_list:
            return None

        # 过滤：model、temperature、system_prompt_hash 必须匹配
        candidates: List[Tuple[int, Dict[str, Any]]] = []
        for i, meta in enumerate(metas_list):
            if not meta:
                continue
            # 精确匹配模型参数
            if (meta.get("model") != model
                    or abs(float(meta.get("temperature", 0)) - temperature) > 0.01
                    or meta.get("system_prompt_hash") != system_prompt_hash
                    or meta.get("cache_type") != cache_type):
                continue
            # context_hash 过滤：若调用方传了 context_hash，必须精确匹配
            # （防止"X100 Pro"的答案被语义检索返回给"X100 Pro Max"）
            if not _context_matches(meta, context_hash, context_keys):
                continue
            # 检查 TTL
            created_at = float(meta.get("created_at", 0))
            ttl = settings.LLM_CACHE_SEMANTIC_TTL_ANSWER if cache_type == "answer" else settings.LLM_CACHE_SEMANTIC_TTL_INTENT
            if time.time() - created_at > ttl:
                continue
            candidates.append((i, meta))

        if not candidates:
            return None

        # 方案B：直接用 query embedding + ES 已存向量做余弦精排，
        # 复用本已算出的 q_emb，不再走 rag.retriever.rerank（会再次触发云端 embedding，单次约 1.3s）。
        # 语义缓存排序只要求"候选间相似度倒序取 top1"，本地余弦即可，无需 CrossEncoder。
        import numpy as np
        q_np = np.asarray(q_emb, dtype=np.float32).reshape(1, -1)
        best_idx = None
        best_score = 0.0
        for pos, (idx, _meta) in enumerate(candidates):
            if idx >= len(embeddings):
                continue
            d_np = np.asarray(embeddings[idx], dtype=np.float32).reshape(1, -1)
            score = float((d_np @ q_np.T).ravel()[0] / (
                np.linalg.norm(d_np) * np.linalg.norm(q_np) + 1e-9))
            if score > best_score:
                best_score = score
                best_idx = pos

        if best_idx is None:
            return None

        best_meta = candidates[best_idx][1]
        # 否定极性硬闸：即使余弦高于 0.90 也拒绝（"支持吗"与"不支持吗"余弦很高，
        # v3 对抗集实测会误复用）；与阈值放宽逻辑无关，始终生效。
        cached_query = str(best_meta.get("query") or "")
        if _negation_polarity(query) != _negation_polarity(cached_query):
            logger.debug(f"[LLMCache] L2 reject: negation polarity mismatch  query={query[:30]}...")
            return None
        threshold = _effective_threshold(query, best_meta, context_keys)
        if best_score < threshold:
            logger.debug(f"[LLMCache] L2 miss: best_score={best_score:.4f} < threshold={threshold}")
            return None

        # 更新命中计数
        try:
            hit_count = int(best_meta.get("hit_count", 0)) + 1
            col.update(
                ids=[ids_list[candidates[best_idx][0]]],
                metadatas=[{**best_meta, "hit_count": hit_count}],
            )
        except Exception:
            pass

        elapsed = (time.monotonic() - t0) * 1000
        _metrics.incr("l2_hits")
        _metrics.record_latency("l2", elapsed)
        logger.info(f"[LLMCache] L2 HIT  query={query[:30]}...  "
                     f"best_score={best_score:.3f}  latency={elapsed:.1f}ms")

        return {
            "answer": best_meta.get("answer", ""),
            "sources": json.loads(best_meta.get("sources_json", "[]")),
            "intent": best_meta.get("intent", ""),
            "tokens_used": int(best_meta.get("tokens_used", 0)),
            # 老条目无 suggestions_json → 返回空列表，由调用方退回规则模板
            "suggestions": _safe_load_suggestions(best_meta.get("suggestions_json")),
        }
    except Exception as e:
        logger.warning(f"[LLMCache] L2 语义检索异常: {e}")
        elapsed = (time.monotonic() - t0) * 1000
        _metrics.incr("misses")
    return None


def semantic_search_sync(
    collection_getter: Callable[[], Any],
    query: str,
    model: str,
    temperature: float,
    system_prompt_hash: str,
    cache_type: str = "answer",
    context_hash: Optional[str] = None,
    query_emb: Optional[List[float]] = None,
    context_keys: Optional[List[str]] = None,
) -> Optional[Dict[str, Any]]:
    """_semantic_search 的纯同步实现（供 get_sync 使用，避免 asyncio.run 开销）。

    与 async 版的检索/过滤/精排逻辑保持一致；ES 检索走同步实现，
    因此这里无需事件循环。二者返回值结构相同。
    """
    # 开关守卫：与 async 版一致，关闭 L2 语义缓存时同步路径同样不再查询
    if not settings.LLM_CACHE_SEMANTIC_ENABLED:
        return None
    col = collection_getter()
    if col is None:
        return None
    t0 = time.monotonic()
    try:
        if query_emb is None:
            from app.rag.embeddings import get_embeddings
            q_emb = get_embeddings().embed_query(normalize_query_text(query))
        else:
            q_emb = query_emb

        total = col.count()
        k = min(settings.LLM_CACHE_SEMANTIC_K, total) if total > 0 else 0
        if k == 0:
            return None
        results = col.query(query_embeddings=[q_emb], n_results=k,
                            include=["documents", "metadatas", "distances", "embeddings"])

        ids_list = results.get("ids", [[]])[0]
        metas_list = results.get("metadatas", [[]])[0]
        embeddings = results.get("embeddings", [[]])[0]

        if not ids_list:
            return None

        # 过滤：model、temperature、system_prompt_hash、cache_type 必须匹配
        candidates: List[Tuple[int, Dict[str, Any]]] = []
        for i, meta in enumerate(metas_list):
            if not meta:
                continue
            if (meta.get("model") != model
                    or abs(float(meta.get("temperature", 0)) - temperature) > 0.01
                    or meta.get("system_prompt_hash") != system_prompt_hash
                    or meta.get("cache_type") != cache_type):
                continue
            if not _context_matches(meta, context_hash, context_keys):
                continue
            created_at = float(meta.get("created_at", 0))
            ttl = settings.LLM_CACHE_SEMANTIC_TTL_ANSWER if cache_type == "answer" else settings.LLM_CACHE_SEMANTIC_TTL_INTENT
            if time.time() - created_at > ttl:
                continue
            candidates.append((i, meta))

        if not candidates:
            return None

        # 复用本已算出的 q_emb + ES 已存向量做余弦精排，不再触发云端 embedding
        import numpy as np
        q_np = np.asarray(q_emb, dtype=np.float32).reshape(1, -1)
        best_idx = None
        best_score = 0.0
        for pos, (idx, _meta) in enumerate(candidates):
            if idx >= len(embeddings):
                continue
            d_np = np.asarray(embeddings[idx], dtype=np.float32).reshape(1, -1)
            score = float((d_np @ q_np.T).ravel()[0] / (
                np.linalg.norm(d_np) * np.linalg.norm(q_np) + 1e-9))
            if score > best_score:
                best_score = score
                best_idx = pos

        if best_idx is None:
            return None

        best_meta = candidates[best_idx][1]
        cached_query = str(best_meta.get("query") or "")
        if _negation_polarity(query) != _negation_polarity(cached_query):
            logger.debug(f"[LLMCache] L2(sync) reject: negation polarity mismatch  query={query[:30]}...")
            return None
        threshold = _effective_threshold(query, best_meta, context_keys)
        if best_score < threshold:
            logger.debug(f"[LLMCache] L2(sync) miss: best_score={best_score:.4f} < threshold={threshold}")
            return None

        try:
            hit_count = int(best_meta.get("hit_count", 0)) + 1
            col.update(
                ids=[ids_list[candidates[best_idx][0]]],
                metadatas=[{**best_meta, "hit_count": hit_count}],
            )
        except Exception:
            pass

        elapsed = (time.monotonic() - t0) * 1000
        _metrics.incr("l2_hits")
        _metrics.record_latency("l2", elapsed)
        logger.info(f"[LLMCache] L2 HIT(sync)  query={query[:30]}...  "
                    f"best_score={best_score:.3f}  latency={elapsed:.1f}ms")

        return {
            "answer": best_meta.get("answer", ""),
            "sources": json.loads(best_meta.get("sources_json", "[]")),
            "intent": best_meta.get("intent", ""),
            "tokens_used": int(best_meta.get("tokens_used", 0)),
            # 老条目无 suggestions_json → 返回空列表，由调用方退回规则模板
            "suggestions": _safe_load_suggestions(best_meta.get("suggestions_json")),
        }
    except Exception as e:
        logger.warning(f"[LLMCache] L2 语义检索(sync)异常: {e}")
        _metrics.incr("misses")
    return None


async def semantic_put(
    collection_getter: Callable[[], Any],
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
    """写入 ES 语义缓存。"""
    col = collection_getter()
    if col is None:
        return False
    try:
        from app.rag.embeddings import get_embeddings
        emb = get_embeddings()
        q_emb = emb.embed_query(normalize_query_text(query))

        # 生成唯一 ID
        raw_id = f"{query}{model}{temperature:.2f}{system_prompt_hash}{context_hash or ''}"
        doc_id = f"cache_{_sha256(raw_id)[:16]}_{int(time.time())}"

        metadata = {
            "query": query[:500],  # 截断，避免 metadata 过大
            "answer": answer,
            "model": model,
            "temperature": temperature,
            "system_prompt_hash": system_prompt_hash,
            "context_hash": context_hash or "",
            "context_keys_json": json.dumps(sorted(set(context_keys)), ensure_ascii=False) if context_keys else "",
            "intent": intent,
            "sources_json": json.dumps(sources, ensure_ascii=False),
            "tokens_used": tokens_used,
            "created_at": time.time(),
            "hit_count": 0,
            "product_ids": ",".join(str(p) for p in product_ids) if product_ids else "",
            "cache_type": cache_type,
            "suggestions_json": json.dumps(suggestions or [], ensure_ascii=False),
        }

        col.add(
            ids=[doc_id],
            embeddings=[q_emb],
            documents=[query[:500]],
            metadatas=[metadata],
        )

        # 容量控制：超过 maxsize 时淘汰 hit_count 最低的 20%（300s 节流，避免每次 put 全表扫）
        if time.time() - _l2_evict_last[0] >= _L2_EVICT_MIN_INTERVAL:
            maxsize = settings.LLM_CACHE_SEMANTIC_MAXSIZE
            if col.count() > maxsize:
                _l2_evict_last[0] = time.time()
                try:
                    all_data = col.get(include=["metadatas"])
                    all_ids = all_data.get("ids", [])
                    all_metas = all_data.get("metadatas", [])
                    if len(all_ids) > maxsize:
                        # 按 hit_count 排序，淘汰最低的 20%
                        pairs = list(zip(all_ids, all_metas))
                        pairs.sort(key=lambda x: int((x[1] or {}).get("hit_count", 0)))
                        evict_count = max(1, int(len(pairs) * 0.2))
                        evict_ids = [p[0] for p in pairs[:evict_count]]
                        col.delete(ids=evict_ids)
                        logger.info(f"[LLMCache] L2 容量淘汰: evicted={evict_count}  "
                                    f"current={col.count()}  max={maxsize}")
                except Exception:
                    pass

        _metrics.incr("write_oks")
        logger.debug(f"[LLMCache] L2 PUT  query={query[:30]}...  id={doc_id}")
        return True
    except Exception as e:
        _metrics.write_fails += 1
        logger.warning(f"[LLMCache] L2 PUT 异常: {e}")
        return False

