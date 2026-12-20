"""LLM 缓存基础设施：哈希、指标、布隆过滤器、single-flight 与 Redis key。"""
from __future__ import annotations

import hashlib
import threading
from collections import deque
from typing import Any, Callable, Dict, List, Optional

from app.config import settings
from app.core.logger import logger


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()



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
