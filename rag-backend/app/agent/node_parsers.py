"""Agent 参数抽取纯函数：数量/勾选/订单号/售后原因及购物车、SKU 编号解析。"""
from __future__ import annotations

import re

from langchain_core.messages import AIMessage, HumanMessage


def _extract_qty(query: str) -> int | None:
    """从用户消息中提取目标数量（"改成 3"、"调整为2件"、"数量 5"）。"""
    patterns = [
        r"(?:数量|件数)[^0-9]{0,6}?([0-9]+)",
        r"(?:改成?|改为|调整为|设为|设置成?|变成)\s*([0-9]+)",
        r"([0-9]+)\s*件",
    ]
    for pat in patterns:
        m = re.search(pat, query or "")
        if m:
            n = int(m.group(1))
            if 1 <= n <= 999:
                return n
    return None


def _extract_checked(query: str) -> int | None:
    """从用户消息中提取勾选状态（"取消勾选"→0，"勾选/选中"→1）。"""
    if re.search(r"取消勾选|取消选择|不勾选", query or ""):
        return 0
    if re.search(r"勾选|选中|打勾", query or ""):
        return 1
    return None


def _extract_order_id(query: str, messages: list) -> str | None:
    """从用户消息中提取订单号。"""
    import re
    pattern = r'(?:订单号|单号|order[ _-]?no?|ORDER|NO)[：: ]*([A-Za-z0-9]{6,})'
    m = re.search(pattern, query, re.IGNORECASE)
    if m:
        return m.group(1)
    # 短数字订单 ID（如“订单87”）：完整订单号已被上面的 6+ 位规则接住，
    # 这里只接受 1~9 位纯数字，避免把“订单满100减10”里的金额当成订单 ID。
    pattern_short = r'(?:订单号|订单|订单id|order[ _-]?id)[：: #]*([0-9]{1,9})(?![0-9])'
    m_short = re.search(pattern_short, query, re.IGNORECASE)
    if m_short:
        return m_short.group(1)
    pattern2 = r'\b([A-Z]{2,}\d{8,}|\d{10,20})\b'
    m2 = re.search(pattern2, query)
    if m2:
        return m2.group(1)
    for msg in reversed(messages[-6:]):
        if isinstance(msg, HumanMessage):
            content = msg.content if isinstance(msg.content, str) else str(msg.content)
            m = re.search(pattern, content, re.IGNORECASE)
            if m:
                return m.group(1)
    return None


def _extract_after_sales_type(query: str) -> str | None:
    """从用户问题中提取售后类型。"""
    q = query.lower()
    if "退款" in q or "退钱" in q or "refund" in q:
        return "refund"
    if "退货" in q or "退回" in q or "return" in q:
        return "return"
    if "换货" in q or "换一个" in q or "exchange" in q:
        return "exchange"
    # 仅提到「售后/维修/质量」时无法判断具体类型，返回 None 让 check_params 追问
    return None


def _extract_reason(query: str) -> str | None:
    """从用户问题中提取售后原因。"""
    if len(query) > 5 and ("质量" in query or "坏了" in query or "不行" in query
                          or "不合适" in query or "不想要" in query or "色差" in query):
        return query[:100]
    return None


def _cart_listing_from_history(messages: list) -> list[str]:
    """从最近一轮客服清单消息（"1. XX ×2（编号 56）…"）恢复购物车条目 ID 顺序。
    state["cart_listing"] 只活在单次图执行内，跨轮次要靠历史消息重建。"""
    for msg in reversed(messages):
        if isinstance(msg, AIMessage):
            content = msg.content if isinstance(msg.content, str) else ""
            if "编号" in content:
                ids = re.findall(r"编号[:：]?\s*(\d+)", content)
                if ids:
                    return ids
    return []


def _extract_cart_item_id(query: str, messages: list) -> str | None:
    """从用户消息中提取购物车商品ID。"""
    import re
    # 匹配 "第N个" 或 "商品ID: N" 或纯数字ID
    patterns = [
        r'第\s*(\d+)\s*个',
        r'(?:购物车)?(?:商品)?ID[：: ]*(\d+)',
        r'编号[：: ]*(\d+)',
    ]
    for pat in patterns:
        m = re.search(pat, query)
        if m:
            return m.group(1)
    return None


def _extract_sku_id(query: str, messages: list) -> str | None:
    """从用户消息中提取 SKU 编号。

    支持以下场景：
    1. 显式表达：'SKU 编号 12' / 'sku_id=12' / '第 12 个' / '编号 12'
    2. 隐式回答：上一条客服消息询问了 SKU 编号，而用户用纯数字回答（"2"/"12"），
       此时数字即视为 SKU 编号
    """
    import re

    # 1) 显式匹配
    explicit_patterns = [
        r'SKU\s*(?:编号|ID|id)[：: =]*\s*(\d+)',
        r'sku[_-]?id[：: =]*\s*(\d+)',
        r'(?:SKU|sku)\s*[：: ]*\s*(\d+)',
        r'第\s*(\d+)\s*个(?:SKU|sku)?',
        r'编号[：: ]*(\d+)',
    ]
    for pat in explicit_patterns:
        m = re.search(pat, query, re.IGNORECASE)
        if m:
            return m.group(1)

    # 2) 隐式回答：纯数字 + 上一轮客服在追问 SKU
    if re.fullmatch(r'\s*\d{1,12}\s*', query):
        # 查找最近一条客服消息
        for msg in reversed(messages[-4:]):
            if isinstance(msg, AIMessage):
                content = msg.content if isinstance(msg.content, str) else str(msg.content)
                if "SKU" in content or "sku" in content or "规格编号" in content:
                    return query.strip()
                # 客服消息中没有 SKU 相关字样，停止查找
                return None
    return None
