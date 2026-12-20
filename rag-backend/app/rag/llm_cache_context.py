"""LLM 缓存上下文匹配、规格属性签名与阈值放宽等纯函数。"""
from __future__ import annotations

import json
import re
from typing import Any, Dict, List, Optional

from app.config import settings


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
