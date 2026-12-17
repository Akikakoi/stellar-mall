"""查询文本归一化：中文数字、单位与空格。

目的：让“两万毫安”和“20000mAh”在规格路由、检索与 L2 缓存 embedding 中
落到同一个表示，减少同义改写因数字写法不同造成的相似度损失。
只做确定性的文本替换，不改变问题语义；单独的“两/三/几款”不会被改写。
"""
from __future__ import annotations

import re

_CN_DIGITS = {
    "零": 0, "一": 1, "二": 2, "两": 2, "三": 3, "四": 4,
    "五": 5, "六": 6, "七": 7, "八": 8, "九": 9,
}
_CN_SMALL_UNITS = {"十": 10, "百": 100, "千": 1000}
_CN_BIG_UNITS = {"万": 10000, "亿": 100000000}
_CN_NUM_RE = re.compile(r"[零一二三四五六七八九十百千万亿两]+")
_ARABIC_WAN_RE = re.compile(r"(\d+(?:\.\d+)?)\s*万")
_DIGIT_UNIT_SPACE_RE = re.compile(r"(\d)\s+(mAh|kWh|kW|Wh|W)", re.IGNORECASE)
_UNIT_RULES = (
    (re.compile(r"毫安时|毫安", re.IGNORECASE), "mAh"),
    (re.compile(r"千瓦时", re.IGNORECASE), "kWh"),
    (re.compile(r"千瓦", re.IGNORECASE), "kW"),
    (re.compile(r"瓦时", re.IGNORECASE), "Wh"),
    (re.compile(r"瓦特|瓦", re.IGNORECASE), "W"),
)


def _cn_to_int(text: str) -> int | None:
    """中文数字转整数；无法解析时返回 None。"""
    # 口语“一万五”=15000、“两万五”=25000
    short = re.fullmatch(r"([一二两三四五六七八九])万([一二三四五六七八九])", text)
    if short:
        return _CN_DIGITS[short.group(1)] * 10000 + _CN_DIGITS[short.group(2)] * 1000

    total = 0
    section = 0
    number = 0
    for char in text:
        if char in _CN_DIGITS:
            number = _CN_DIGITS[char]
        elif char in _CN_SMALL_UNITS:
            if number == 0:
                number = 1
            section += number * _CN_SMALL_UNITS[char]
            number = 0
        elif char in _CN_BIG_UNITS:
            section = (section + number) * _CN_BIG_UNITS[char]
            total += section
            section = 0
            number = 0
        else:
            return None
    return total + section + number


def _replace_cn_number(match: re.Match) -> str:
    text = match.group(0)
    # 只有带十/百/千/万/亿的量词、且含实际数字才改写；
    # 避免把“两款手机”改成“2款手机”，也避免把“1.5万”里的“万”单独改成 0。
    if not any(unit in text for unit in "十百千万亿"):
        return text
    if not any(char in _CN_DIGITS for char in text):
        return text
    value = _cn_to_int(text)
    return str(value) if value is not None else text


def normalize_query_text(text: str) -> str:
    """归一化中文数字、容量/功率单位与数字-单位之间的空格。"""
    if not isinstance(text, str) or not text:
        return text or ""
    normalized = _CN_NUM_RE.sub(_replace_cn_number, text)
    normalized = _ARABIC_WAN_RE.sub(
        lambda m: str(int(float(m.group(1)) * 10000)), normalized)
    for pattern, replacement in _UNIT_RULES:
        normalized = pattern.sub(replacement, normalized)
    normalized = _DIGIT_UNIT_SPACE_RE.sub(r"\1\2", normalized)
    return re.sub(r"\s+", " ", normalized).strip()
