"""Mall(Java) → RAG(Python) SPU 同步报文的跨语言契约测试。

与 stellar-server/src/test/java/com/stellar/ragsync/RagSyncPayloadContractTest.java
共用仓库根目录的 contracts/rag_sync_spu.json：Java 侧保证发出的字段集合，
Python 侧保证能接收并保留同一套字段。任一侧改字段名/删字段都会有一边失败。
"""
from __future__ import annotations

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from app.api.internal import SyncResponse, SyncSpuRequest

CONTRACT_FILE = Path(__file__).resolve().parents[2] / "contracts" / "rag_sync_spu.json"

# 与 Java 侧构造的 SPU 样例对应的完整报文（必发字段 + 可选字段都给值）
SAMPLE_PAYLOAD = {
    "spu_id": 42,
    "name": "契约测试商品",
    "subtitle": "副标题",
    "category_path": "手机",
    "main_image": "https://example.com/a.png",
    "description_md": "这是一段商品详情",
    "spec_table_markdown": "| 规格 | 价格 | 库存 |\n| --- | --- | --- |\n| 黑色 | ¥99.50 | 10 |\n",
    "tags": ["mall_spu", "on_shelf"],
    "min_price": 99.5,
    "sku_count": 1,
    "status": 1,
}


@pytest.fixture(scope="module")
def contract() -> dict:
    assert CONTRACT_FILE.exists(), f"跨语言契约文件不存在: {CONTRACT_FILE}"
    return json.loads(CONTRACT_FILE.read_text(encoding="utf-8"))


def test_java_payload_fields_are_accepted_by_python_model(contract: dict) -> None:
    required = set(contract["request_required"])
    optional = set(contract["request_optional"])
    assert required | optional == set(SAMPLE_PAYLOAD), "样例报文与契约文件字段不一致"

    # Java 必发字段必须都是 Python 模型字段，否则同步时会 422
    missing = required - set(SyncSpuRequest.model_fields)
    assert not missing, f"Java 必发字段在 SyncSpuRequest 中不存在: {sorted(missing)}"

    request = SyncSpuRequest(**SAMPLE_PAYLOAD)
    dumped = request.model_dump()
    assert required <= set(dumped)
    for field in required:
        assert dumped[field] == SAMPLE_PAYLOAD[field], f"字段 {field} 在模型校验后被改变"


def test_python_model_keeps_min_length_contract(contract: dict) -> None:
    # Java 侧兜底文本保证 description_md 非空；Python 侧必须保持 min_length=1 的约束
    assert "description_md" in contract["request_required"]
    with pytest.raises(ValidationError):
        SyncSpuRequest(**{**SAMPLE_PAYLOAD, "description_md": ""})


def test_sync_response_exposes_contract_fields(contract: dict) -> None:
    response_required = set(contract["response_required"])
    missing = response_required - set(SyncResponse.model_fields)
    assert not missing, f"SyncResponse 缺少契约响应字段: {sorted(missing)}"

    response = SyncResponse(
        ok=True, biz_type="SPU", biz_id="42", processed_chunk_count=1, message="upsert SPU 42 1 chunks"
    )
    dumped = response.model_dump()
    assert response_required <= set(dumped)
    # Java 端 DefaultRagSyncClient.doPost 依赖 ok 为布尔语义
    assert isinstance(dumped["ok"], bool)
    assert isinstance(dumped["processed_chunk_count"], int)
