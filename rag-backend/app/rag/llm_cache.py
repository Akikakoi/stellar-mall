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
import hashlib
import json
import os
import re
import threading
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.config import settings
from app.core.logger import logger
from app.core.text_normalize import normalize_query_text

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
def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _safe_load_suggestions(raw: Any) -> List[str]:
    """解析 L2 metadata 中的 suggestions_json；空/损坏/老条目返回空列表。"""
    if not raw:
        return []
    try:
        data = json.loads(raw)
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _context_matches(meta: Dict[str, Any], context_hash: Optional[str],
                     context_keys: Optional[List[str]]) -> bool:
    """L2 上下文匹配：优先比对证据集合，老条目回退到 context_hash。

    context_keys 是证据内容的稳定指纹（不含相似度分数、顺序、问句文本）。
    只有证据集合完全相同才允许复用；老条目没有该字段时保持原有严格行为。
    """
    if context_keys is not None:
        raw = meta.get("context_keys_json")
        if raw:
            try:
                cached_keys = json.loads(raw)
            except (TypeError, ValueError):
                cached_keys = None
            if isinstance(cached_keys, list):
                return set(cached_keys) == set(context_keys)
    if context_hash and meta.get("context_hash") and meta.get("context_hash") != context_hash:
        return False
    return True


# 规格属性签名：只有两句话指向同一组属性时，才允许对证据完全一致的候选放宽阈值。
# 目的：接住“同义改写但余弦 0.82~0.89”的答案复用，同时避免把“屏幕问题”的答案
# 复用到“电池问题”（两者可能共享同一批商品文档证据）。
_SPEC_SIGNATURE_PATTERNS = (
    ("芯片", r"芯片|处理器|CPU|骁龙|天玑|Gen\s*\d"),
    ("电池容量", r"电池|mAh|毫安|Wh"),
    ("续航", r"续航|待机|使用时间|小时"),
    ("充电功率", r"快充|充电功率|充电速度|\d+\s*W|瓦"),
    ("无线充电", r"无线充"),
    ("有线充电", r"有线充"),
    ("屏幕分辨率", r"分辨率|2K|3K|4K|PPI|像素密度"),
    ("屏幕刷新率", r"刷新率|Hz"),
    ("屏幕亮度", r"亮度|nit"),
    ("屏幕尺寸", r"尺寸|英寸|寸"),
    ("屏幕材质", r"OLED|LCD|AMOLED|面板"),
    ("影像", r"拍照|像素|摄像头|传感器|长焦|影像"),
    ("存储", r"内存|存储|RAM|ROM|容量"),
    ("存储扩展", r"存储卡|扩容|microSD"),
    ("无线协议", r"无线协议|WiFi|Wi-?Fi|802\.11"),
    ("蓝牙", r"蓝牙"),
    ("NFC", r"NFC"),
    ("5G", r"5G|4G|蜂窝"),
    ("eSIM", r"eSIM"),
    ("防水", r"防水|IP\d+|防护等级"),
    ("健康", r"心电图|ECG|血压|心率|血氧|睡眠|健康监测"),
    ("运动模式", r"运动模式|运动|健身|训练"),
    ("通话", r"打电话|通话"),
    ("形态", r"折叠屏|折叠|翻盖|直板"),
    ("降噪", r"降噪|ANC|分贝"),
    ("重量", r"重量|克|kg|轻"),
)
_NEGATION_RE = re.compile(
    r"不支持|不兼容|不能|不可以|无法|不具备|不提供|不防水|不是|没有|不含|不需要|未支持|禁止"
)
_QUESTION_FORM_REPLACEMENTS = (
    ("有没有", "有"), ("是否", "是"), ("能不能", "能"),
    ("可不可以", "可以"), ("会不会", "会"), ("要不要", "要"),
)


def _context_keys_equal(meta: Dict[str, Any], context_keys: Optional[List[str]]) -> bool:
    """候选是否与新条目共享完全相同的非空证据集合。"""
    if not context_keys:
        return False
    raw = meta.get("context_keys_json")
    if not raw:
        return False
    try:
        cached_keys = json.loads(raw)
    except (TypeError, ValueError):
        return False
    return isinstance(cached_keys, list) and bool(cached_keys) and set(cached_keys) == set(context_keys)


def _query_spec_signature(text: str) -> frozenset[str]:
    """抽取问题涉及的规格属性集合；空集合表示无法判断，不放宽阈值。"""
    if not text:
        return frozenset()
    return frozenset(label for label, pattern in _SPEC_SIGNATURE_PATTERNS
                     if re.search(pattern, text, re.IGNORECASE))


def _negation_polarity(text: str) -> bool:
    """归一化“有没有/是否”等问句形式后，判断是否含否定语义。"""
    normalized = text or ""
    for src, dst in _QUESTION_FORM_REPLACEMENTS:
        normalized = normalized.replace(src, dst)
    return bool(_NEGATION_RE.search(normalized))


def _effective_threshold(query: str, meta: Dict[str, Any],
                         context_keys: Optional[List[str]]) -> float:
    """命中阈值：证据集合完全一致 + 规格签名一致 + 否定极性一致时放宽。"""
    base = settings.LLM_CACHE_SEMANTIC_RERANK_THRESHOLD
    relaxed = getattr(settings, "LLM_CACHE_SEMANTIC_RERANK_THRESHOLD_EVIDENCE", base)
    if relaxed >= base or not _context_keys_equal(meta, context_keys):
        return base
    cached_query = str(meta.get("query") or "")
    query_sig = _query_spec_signature(query)
    cached_sig = _query_spec_signature(cached_query)
    if not query_sig or query_sig != cached_sig:
        return base
    if _negation_polarity(query) != _negation_polarity(cached_query):
        return base
    return relaxed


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
class _CacheMetrics:
    """线程安全的指标收集器。

    写入方有三个：FastAPI 事件循环线程、LangGraph 线程池节点、缓存后台写线程池，
    因此计数与延迟采样都必须过锁；延迟队列用 deque(maxlen=100) 自动限长。
    """

    def __init__(self):
        self._lock = threading.Lock()
        self.l1_hits = 0
        self.l2_hits = 0
        self.misses = 0
        self.write_oks = 0
        self.write_fails = 0
        self.l1_latency_ms: deque = deque(maxlen=100)  # 最近 100 次
        self.l2_latency_ms: deque = deque(maxlen=100)

    def incr(self, attr: str, n: int = 1) -> None:
        with self._lock:
            setattr(self, attr, getattr(self, attr) + n)

    def record_latency(self, layer: str, elapsed_ms: float) -> None:
        with self._lock:
            (self.l1_latency_ms if layer == "l1" else self.l2_latency_ms).append(elapsed_ms)

    def snapshot(self) -> Dict[str, Any]:
        with self._lock:
            l1_list = list(self.l1_latency_ms)
            l2_list = list(self.l2_latency_ms)
            l1_hits, l2_hits, misses = self.l1_hits, self.l2_hits, self.misses
            write_oks, write_fails = self.write_oks, self.write_fails
        total = l1_hits + l2_hits + misses
        avg_l1 = sum(l1_list[-50:]) / max(len(l1_list[-50:]), 1)
        avg_l2 = sum(l2_list[-50:]) / max(len(l2_list[-50:]), 1)
        return {
            "l1_hits": l1_hits,
            "l2_hits": l2_hits,
            "misses": misses,
            "hit_ratio": round((l1_hits + l2_hits) / max(total, 1), 4),
            "write_oks": write_oks,
            "write_fails": write_fails,
            "avg_l1_latency_ms": round(avg_l1, 2),
            "avg_l2_latency_ms": round(avg_l2, 2),
        }


_metrics = _CacheMetrics()


def get_cache_metrics() -> Dict[str, Any]:
    return _metrics.snapshot()


# ==============================================
# 缓存穿透防护：进程内布隆过滤器
# ==============================================
class _BloomFilter:
    """进程内布隆过滤器，用于 L1 精确缓存命中前的快速负判定。

    思路：对从未写入过的 key，Redis/ES 查询永远是浪费。对一个忠实实现
    布隆只存在"必然不存在"与"可能存在并需要进一步查询"两种结论，因此用它
    拦截穿透查询（缓存穿透）可省掉大量无效的 L1 Redis 往返。

    注意：
    - 进程内结构，进程重启后为空。重启后首次命中旧进程写入的 L1 条目时会
      因布隆<尚无>而被跳过一次，走 L2 / 真实 LLM，随后回写自愈——可接受。
    - 位数组默认 64K bit ≈ 8KB，7 个哈希函数，对小规模精确缓存足够。
    - 用 threading.Lock 保证 async（事件循环线程）与 sync（LangGraph 线程池）
      两条写路径同时访问时的线程安全。
    """

    def __init__(self, num_bits: int, num_hashes: int):
        self.num_bits = int(num_bits)
        self.num_hashes = int(num_hashes)
        self._bits = bytearray((self.num_bits + 7) // 8)

    @staticmethod
    def _double_hashes(key: str, num_bits: int, num_hashes: int) -> List[int]:
        # blake2b 16 字节派生两个 64 位哈希，用加倍哈希（double hashing）展开为多个下标
        digest = hashlib.blake2b(key.encode("utf-8"), digest_size=16).digest()
        h1 = int.from_bytes(digest[:8], "big")
        h2 = int.from_bytes(digest[8:], "big") | 1  # 置为奇数，避免 k*h2 恒为 0
        return [(h1 + k * h2) % num_bits for k in range(num_hashes)]

    def add(self, key: str) -> None:
        for idx in self._double_hashes(key, self.num_bits, self.num_hashes):
            byte_idx = idx >> 3
            bit_idx = idx & 7
            self._bits[byte_idx] |= 1 << bit_idx

    def contains(self, key: str) -> bool:
        for idx in self._double_hashes(key, self.num_bits, self.num_hashes):
            byte_idx = idx >> 3
            bit_idx = idx & 7
            if not (self._bits[byte_idx] & (1 << bit_idx)):
                return False
        return True


_bloom: Optional[_BloomFilter] = None
_bloom_lock = threading.Lock()


def _ensure_bloom() -> Optional[_BloomFilter]:
    """惰性初始化布隆过滤器；关闭时返回 None。"""
    global _bloom
    if not settings.LLM_CACHE_BLOOM_ENABLED:
        return None
    if _bloom is None:
        with _bloom_lock:
            if _bloom is None:
                _bloom = _BloomFilter(
                    settings.LLM_CACHE_BLOOM_NUM_BITS,
                    settings.LLM_CACHE_BLOOM_NUM_HASHES,
                )
    return _bloom


def _bloom_may_exist(
    query: str, model: str, temperature: float,
    system_prompt_hash: str, context_hash: Optional[str], cache_type: str,
) -> bool:
    """布隆判定：返回 True 表示「可能存在」，需要继续查 L1；False 表示「必然不存在」可直接 miss。"""
    bloom = _ensure_bloom()
    if bloom is None:
        return True  # 未启用 → 不拦任何查询
    key = _redis_key(query, model, temperature, system_prompt_hash, context_hash, cache_type)
    with _bloom_lock:
        return bloom.contains(key)


def _bloom_add(
    query: str, model: str, temperature: float,
    system_prompt_hash: str, context_hash: Optional[str], cache_type: str,
) -> None:
    """成功写入 L1 后回填布隆。"""
    bloom = _ensure_bloom()
    if bloom is None:
        return
    key = _redis_key(query, model, temperature, system_prompt_hash, context_hash, cache_type)
    with _bloom_lock:
        bloom.add(key)


# ==============================================
# 缓存击穿防护：Single-Flight（同一查询并发去重）
# ==============================================
# 等待 leader 的最长时限。leader（真实 LLM 调用）若异常挂起/线程被杀，
# 等待者超时后自行执行 producer 兜底，并清掉残留的 map 条目，避免永久阻塞与泄漏。
_SF_WAIT_TIMEOUT = 120.0


class _SyncFlight:
    __slots__ = ("done", "result", "error")

    def __init__(self):
        self.done = threading.Event()
        self.result: Any = None
        self.error: Optional[BaseException] = None


def _single_flight_sync(key: str, producer: Callable[[], Any]):
    """同步版 single-flight（供 LangGraph 线程池节点使用）。"""
    if not settings.LLM_CACHE_SINGLE_FLIGHT_ENABLED:
        return producer()

    with _sf_sync_lock:
        flight = _sf_sync_map.get(key)
        leader = flight is None
        if leader:
            flight = _SyncFlight()
            _sf_sync_map[key] = flight

    if not leader:
        # 非 leader：限时阻塞等待 leader 完成并复用结果
        if not flight.done.wait(timeout=_SF_WAIT_TIMEOUT):
            # leader 挂起（未来得及清理 map 条目）：移除残留后自己执行兜底
            with _sf_sync_lock:
                if _sf_sync_map.get(key) is flight and not flight.done.is_set():
                    _sf_sync_map.pop(key, None)
            logger.warning(f"[LLMCache] single-flight(sync) 等待超时({key[:40]}...)，兜底自行执行")
            return producer()
        if flight.error is not None:
            raise flight.error
        return flight.result

    try:
        result = producer()
        flight.result = result
        return result
    except BaseException as e:
        flight.error = e
        raise
    finally:
        flight.done.set()
        with _sf_sync_lock:
            if _sf_sync_map.get(key) is flight:
                _sf_sync_map.pop(key, None)


_sf_sync_map: Dict[str, _SyncFlight] = {}
_sf_sync_lock = threading.Lock()


def single_flight_sync(key: str, producer: Callable[[], Any]):
    """同步 single-flight（供 LangGraph 线程池节点使用）。"""
    return _single_flight_sync(key, producer)


# ==============================================
# L1: Redis 精确缓存
# ==============================================
def _redis_key(
    query: str,
    model: str,
    temperature: float,
    system_prompt_hash: str,
    context_hash: Optional[str],
    cache_type: str = "answer",
) -> str:
    """生成 Redis key。"""
    raw = f"{query}\n{model}\n{temperature:.2f}\n{system_prompt_hash}\n{context_hash or ''}"
    return f"llm:exact:{cache_type}:{_sha256(raw)}"


def _pid_index_key(pid: int) -> str:
    """商品 ID → 精确缓存 key 的反向索引（SET），供商品变更时精准清 L1。"""
    return f"llm:exact:idx:pid:{pid}"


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
_semantic_collection: Any = None
_semantic_available = False

# L2 容量淘汰节流：全表扫描淘汰是重操作，两次淘汰间隔不低于此秒数
_L2_EVICT_MIN_INTERVAL = 300.0
_l2_evict_last = [0.0]  # 上次淘汰时间戳（list 包装以便函数内直接赋值）


def _get_semantic_collection():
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
    """从 ES 语义缓存检索。

    流程：query embedding → ES 向量检索 (k) → 过滤匹配 model/temp/sys_hash → 相似度精排 → 阈值判定。

    :param query_emb: 可选的预计算查询向量。调用方（如 retrieve 链路）若已算过同一
        query 的 embedding，应透传复用，避免重复调用云端 embedding（单次约 1.3s）。
    """
    # 开关守卫：_get_semantic_collection 的单例只在首次初始化时检查开关，
    # 运行时翻转 LLM_CACHE_SEMANTIC_ENABLED 后此处必须重新判断，否则开关失效
    if not settings.LLM_CACHE_SEMANTIC_ENABLED:
        return None
    col = _get_semantic_collection()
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
    """_semantic_search 的纯同步实现（供 get_sync 使用，避免 asyncio.run 开销）。

    与 async 版的检索/过滤/精排逻辑保持一致；ES 检索走同步实现，
    因此这里无需事件循环。二者返回值结构相同。
    """
    # 开关守卫：与 async 版一致，关闭 L2 语义缓存时同步路径同样不再查询
    if not settings.LLM_CACHE_SEMANTIC_ENABLED:
        return None
    col = _get_semantic_collection()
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
    """写入 ES 语义缓存。"""
    col = _get_semantic_collection()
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
