"""静态知识库查询结果缓存。

位于 KB 工具执行之前：按「工具名 + 规范化 query + 参数 + KB 版本」缓存
kb_search / kb_spec_compare / kb_specs_for_products 的返回结果；命中时跳过
embedding、ES 检索、精排与全库 Python 打分。

边界：
- 只缓存知识库静态文档结果（success=True），不缓存失败结果；价格、库存、
  订单等实时工具不经过本缓存（它们走各自接口，且仍受 LLM 答案层证据约束）。
- KB 内容变化时由 `invalidate_kb_query_cache()` 提升版本并清空条目；
  `retriever.invalidate_docs_cache()`（sync_spu / sync_doc / 知识库上传、删除、
  重索引都会调用）已自动触发，保证不返回过期知识。
- 精确匹配（query 仅做 NFKC + 空白归一），不做语义相似匹配，避免重蹈
  L2 语义答案缓存否定极性误复用的坑。
- 条目为进程内 LRU + TTL；版本号存 Redis（kb:query_cache:version）并在 key 中参与哈希，
  任一 worker 调用 invalidate 后其他 worker 立即读到新版本号、不再命中旧 key；
  Redis 不可用时降级为进程内版本号（此时多 worker 退化为各自 30 分钟 TTL 兜底）。
- 工具层命中/未命中单独计入 Agent Redis 指标的 `tool_cache:*` 字段，不混入答案层
  `answer_cache_hit` / `cache_source`。
"""
from __future__ import annotations

import copy
import hashlib
import json
import threading
import time
import unicodedata
from collections import OrderedDict
from typing import Any, Callable, Dict, Optional

from app.config import settings
from app.core.logger import logger


def normalize_kb_query(query: Any) -> str:
    """缓存键的 query 归一化：全半角统一 + 折叠空白，不改变语义。"""
    text = unicodedata.normalize("NFKC", str(query or ""))
    return " ".join(text.split())


_REDIS_VERSION_KEY = "kb:query_cache:version"
# Redis 读取异常后的短暂熔断窗口，避免每次工具调用都阻塞到 socket_timeout（2s）
_REDIS_FAIL_COOLDOWN_SECONDS = 30.0


class KBQueryCache:
    """线程安全的进程内 LRU 缓存，条目按 KB 版本隔离（版本号优先取 Redis 共享值）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._entries: "OrderedDict[str, tuple[float, Any]]" = OrderedDict()
        self._version = 0
        self._redis_down_until = 0.0
        self._hits = 0
        self._misses = 0

    def _redis_for_version(self):
        if time.monotonic() < self._redis_down_until:
            return None
        return _get_redis_client()

    def _current_version(self) -> int:
        client = self._redis_for_version()
        if client is not None:
            try:
                raw = client.get(_REDIS_VERSION_KEY)
                if raw is not None:
                    v = int(raw)
                    with self._lock:
                        self._version = v
                    return v
            except Exception as e:  # noqa: BLE001
                self._redis_down_until = time.monotonic() + _REDIS_FAIL_COOLDOWN_SECONDS
                logger.warning(f"[KBQueryCache] 读取 Redis KB 版本失败，降级进程内版本: {e}")
        with self._lock:
            return self._version

    @property
    def version(self) -> int:
        return self._current_version()

    def build_key(self, tool: str, params: Dict[str, Any]) -> str:
        version = self._current_version()
        raw = json.dumps(
            {"v": version, "tool": tool, "params": params},
            sort_keys=True,
            ensure_ascii=False,
            separators=(",", ":"),
            default=str,
        )
        digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()
        return f"{tool}:{version}:{digest}"

    def get(self, key: str) -> Any:
        if not settings.KB_QUERY_CACHE_ENABLED:
            return None
        now = time.time()
        ttl = settings.KB_QUERY_CACHE_TTL_SECONDS
        with self._lock:
            item = self._entries.get(key)
            if item is None:
                self._misses += 1
                return None
            expire_at, value = item
            if ttl <= 0 or now >= expire_at:
                self._entries.pop(key, None)
                self._misses += 1
                return None
            self._entries.move_to_end(key)
            self._hits += 1
            return copy.deepcopy(value)

    def put(self, key: str, value: Any) -> None:
        if not settings.KB_QUERY_CACHE_ENABLED:
            return
        ttl = settings.KB_QUERY_CACHE_TTL_SECONDS
        maxsize = int(settings.KB_QUERY_CACHE_MAXSIZE)
        if ttl <= 0 or maxsize <= 0:
            return
        expire_at = time.time() + ttl
        with self._lock:
            self._entries[key] = (expire_at, copy.deepcopy(value))
            self._entries.move_to_end(key)
            while len(self._entries) > maxsize:
                self._entries.popitem(last=False)

    def get_or_compute(
        self,
        tool: str,
        params: Dict[str, Any],
        producer: Callable[[], Any],
        cacheable: Optional[Callable[[Any], bool]] = None,
    ) -> Any:
        """命中直接返回副本；未命中执行 producer，成功结果写回缓存。"""
        key = self.build_key(tool, params)
        hit = self.get(key)
        if hit is not None:
            logger.info(f"[KBQueryCache] 命中 tool={tool} key={key[:24]}...")
            self._record_tool_metric(tool, True)
            return hit
        self._record_tool_metric(tool, False)
        result = producer()
        if cacheable is None:
            cacheable = lambda r: isinstance(r, dict) and bool(r.get("success"))  # noqa: E731
        if cacheable(result):
            self.put(key, result)
        return result

    @staticmethod
    def _record_tool_metric(tool: str, hit: bool) -> None:
        """工具层命中口径单独记账；指标异常绝不影响工具返回。"""
        if not settings.KB_QUERY_CACHE_ENABLED:
            return
        try:
            from app.agent.metrics import record_tool_cache
            record_tool_cache(tool, hit)
        except Exception as e:  # noqa: BLE001
            logger.warning(f"[KBQueryCache] 工具缓存指标记录失败: {e}")

    def invalidate(self, reason: str = "") -> None:
        """递增共享版本（Redis 可用时跨 worker 生效）并清空本进程条目。"""
        new_version: Optional[int] = None
        client = self._redis_for_version()
        if client is not None:
            try:
                new_version = int(client.incr(_REDIS_VERSION_KEY))
                self._redis_down_until = 0.0
            except Exception as e:  # noqa: BLE001
                self._redis_down_until = time.monotonic() + _REDIS_FAIL_COOLDOWN_SECONDS
                logger.warning(f"[KBQueryCache] Redis 版本递增失败，降级进程内版本: {e}")
        with self._lock:
            self._version = new_version if new_version is not None else self._version + 1
            self._entries.clear()
            current_version = self._version
        logger.info(
            f"[KBQueryCache] 失效并清空 reason={reason or 'manual'} version={current_version}"
        )

    def reset(self) -> None:
        """测试用：清空条目与统计，版本自增。"""
        with self._lock:
            self._version += 1
            self._entries.clear()
            self._hits = 0
            self._misses = 0

    def stats(self) -> Dict[str, Any]:
        with self._lock:
            hits, misses = self._hits, self._misses
            size, version = len(self._entries), self._version
        total = hits + misses
        return {
            "enabled": bool(settings.KB_QUERY_CACHE_ENABLED),
            "version": version,
            "size": size,
            "hits": hits,
            "misses": misses,
            "hit_ratio": round(hits / total, 4) if total else 0.0,
        }


def _get_redis_client():
    """延迟获取同步 Redis 客户端（未 init_redis 或不可用时为 None）。"""
    try:
        from app.rag.llm_cache import get_redis_sync
        return get_redis_sync()
    except Exception:
        return None


_kb_query_cache = KBQueryCache()


def get_kb_query_cache() -> KBQueryCache:
    return _kb_query_cache


def get_kb_query_cache_stats() -> Dict[str, Any]:
    stats = _kb_query_cache.stats()
    # version 展示当前生效版本（优先 Redis 共享版本，便于核对多 worker 是否已同步）
    stats["version"] = _kb_query_cache.version
    return stats


def invalidate_kb_query_cache(reason: str = "") -> None:
    """知识库内容变更后调用：提升版本并清空当前进程的 KB 查询结果缓存。"""
    _kb_query_cache.invalidate(reason)
