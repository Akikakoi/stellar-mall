"""前后端接口契约检查：对真实后端发起轻量请求，校验关键接口响应结构与
scripts/contracts/api_contracts.json 中登记的契约是否一致。

背景：前端单测/E2E 全部 mock API，backend_e2e.py 只断言业务行为，
后端把字段改名/删除时两边都不会失败（例如 skuPrice 改成 price）。
本脚本作为契约快照闸门，在 CI 的 backend-e2e job 里于 backend_e2e.py 之后执行，
依赖其预置的 ci-user 账号与商品种子数据。

契约规则（子集匹配，见 api_contracts.json）：
- dict：响应必须包含声明的每个 key 且类型一致；多余 key 忽略
- list：响应非空时，每个元素都要匹配元素 schema
- 响应值为 null：跳过类型校验（后端允许空值，前端已有兜底）

仅依赖 stdlib。用法：
    BASE_URL=http://127.0.0.1:8082 python scripts/contract_check.py
"""
from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.request

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8082").rstrip("/")
USER_EMAIL = "ci-user@stellar.test"
USER_PASSWORD = "123456"

CONTRACTS_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), "contracts", "api_contracts.json"
)


def call(method: str, path: str, body: dict | None = None, token: str | None = None) -> dict:
    """发请求并返回完整 envelope（{code,msg,data}）；非 200 或业务失败直接抛异常。"""
    data = None if body is None else json.dumps(body).encode("utf-8")
    request = urllib.request.Request(BASE_URL + path, data=data, method=method)
    request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("authentication", token)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            raw = response.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        raise AssertionError(
            f"{method} {path} HTTP {exc.code}: {exc.read().decode('utf-8', 'ignore')}"
        ) from exc
    payload = json.loads(raw)
    if not isinstance(payload, dict) or payload.get("code") != 1:
        raise AssertionError(f"{method} {path} 业务失败: {payload}")
    return payload


def require(condition: bool, message: str) -> None:
    if not condition:
        raise AssertionError(message)


_TYPE_NAMES = {dict: "object", list: "array", str: "string", bool: "boolean"}


def _describe(value: object) -> str:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    return _TYPE_NAMES.get(type(value), type(value).__name__)


def _matches(expected: str, value: object) -> bool:
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "string":
        return isinstance(value, str)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "array":
        return isinstance(value, list)
    if expected == "object":
        return isinstance(value, dict)
    raise AssertionError(f"契约文件存在未知类型声明: {expected}")


def validate(name: str, payload: object, schema: object, path: str = "$", errors: list[str] | None = None) -> None:
    if errors is None:
        errors = []
    if payload is None:
        return
    if isinstance(schema, dict):
        if not isinstance(payload, dict):
            errors.append(f"{path}: 期望 object，实际 {_describe(payload)}")
            return
        for key, sub_schema in schema.items():
            if key not in payload:
                errors.append(f"{path}.{key}: 响应缺少契约字段")
                continue
            validate(name, payload[key], sub_schema, f"{path}.{key}", errors)
    elif isinstance(schema, list):
        if not isinstance(payload, list):
            errors.append(f"{path}: 期望 array，实际 {_describe(payload)}")
            return
        for i, item in enumerate(payload):
            validate(name, item, schema[0] if schema else {}, f"{path}[{i}]", errors)
    else:
        if not _matches(str(schema), payload):
            errors.append(f"{path}: 期望 {schema}，实际 {_describe(payload)}（值: {payload!r}）")
    if errors:
        raise AssertionError(f"接口 [{name}] 契约不匹配:\n  " + "\n  ".join(errors))


def main() -> int:
    with open(CONTRACTS_PATH, encoding="utf-8") as f:
        contracts = json.load(f)

    checked: list[str] = []

    def check(name: str, payload: object) -> None:
        validate(name, payload, contracts[name])
        checked.append(name)

    # 1) 登录（envelope + token 结构）
    login = call("POST", "/user/user/login", {"email": USER_EMAIL, "password": USER_PASSWORD})
    check("login", login)
    token = login["data"]["token"]

    # 2) 用户信息
    check("user_me", call("GET", "/user/user/me", token=token))

    # 3) 商品分页（SearchResultVO：total + records）
    page = call("GET", "/user/spu/page?page=1&pageSize=6", token=token)
    check("spu_page", page)
    records = page["data"]["records"]
    require(bool(records), "商品分页返回空列表，无法继续契约校验")
    spu_id = records[0]["id"]

    # 4) 商品详情（含 skuList）
    detail = call("GET", f"/user/spu/{spu_id}", token=token)
    check("spu_detail", detail)
    skus = detail["data"].get("skuList") or detail["data"].get("skus") or []
    require(bool(skus), f"SPU {spu_id} 详情未返回 SKU 列表")
    sku = skus[0]

    # 5) 购物车：先加购再校验列表结构
    call("POST", "/user/cart", {"skuId": sku["id"], "qty": 1}, token=token)
    cart = call("GET", "/user/cart", token=token)
    check("cart_list", cart)
    require(bool(cart["data"]), "加购后购物车仍为空")

    # 6) 下单 → 订单详情（含 items）→ 订单列表
    order = call(
        "POST",
        "/user/order/submit",
        {
            "address": "契约校验地址",
            "consignee": "契约用户",
            "phone": "13800138000",
            "payMethod": 1,
            "clearCart": True,
            "items": [{"skuId": sku["id"], "quantity": 1, "price": sku["price"]}],
        },
        token=token,
    )
    order_id = (order.get("data") or {}).get("id")
    require(order_id is not None, f"下单响应缺少订单 id: {order}")

    check("order_detail", call("GET", f"/user/order/{order_id}", token=token))
    check("order_list", call("GET", "/user/order/list", token=token))

    # 7) 推荐位（首页 RecommendRail 消费的形状）
    check("recommend", call("GET", "/user/spu/recommend?limit=6", token=token))

    # 8) 分类树
    check("category_list", call("GET", "/user/category/list", token=token))

    # 清理：取消刚创建的订单，避免污染下次运行的订单列表
    try:
        call("POST", f"/user/order/{order_id}/cancel", token=token)
    except Exception as exc:  # noqa: BLE001 - 清理失败不影响契约结论
        print(f"[contract] 警告：清理订单 {order_id} 失败: {exc}", file=sys.stderr)

    print(f"[contract] 通过 {len(checked)} 个接口契约校验: {', '.join(checked)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except AssertionError as exc:
        print(f"[contract] FAILED: {exc}", file=sys.stderr)
        sys.exit(1)
