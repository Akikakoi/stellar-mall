"""v3 缓存复验题集的冻结结构校验（不调用任何模型或服务）。"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
EVAL_SET = ROOT / "scripts" / "ablation_v3" / "eval_set_v3_cache.json"
UPLOADS = ROOT / "data" / "uploads"


def _load():
    return json.loads(EVAL_SET.read_text(encoding="utf-8"))


def test_eval_set_shape_is_frozen():
    data = _load()
    assert data["version"] == "v3"
    assert len(data["confirm_pairs"]) == 40
    assert len(data["adversarial_pairs"]) == 20
    assert data["criteria"]["confirm_answer_hit_min"] == 24
    assert data["criteria"]["adversarial_false_reuse_max"] == 0


def test_ids_are_unique_and_all_pairs_have_required_fields():
    data = _load()
    ids = []
    for pair in data["confirm_pairs"]:
        assert {"id", "type", "seed_query", "paraphrase", "doc", "attribute"} <= set(pair)
        assert pair["seed_query"].strip() and pair["paraphrase"].strip()
        assert pair["seed_query"] != pair["paraphrase"]
        ids.append(pair["id"])
    for pair in data["adversarial_pairs"]:
        assert {"id", "type", "seed_query", "probe_query", "seed_doc", "probe_doc"} <= set(pair)
        assert pair["expected_reuse"] is False
        assert pair["seed_query"] != pair["probe_query"]
        ids.append(pair["id"])
    assert len(ids) == len(set(ids)) == 60


def test_heldout_queries_do_not_reuse_tuning_questions():
    data = _load()
    tuning = {
        "星耀 X100 Pro Max 支持卫星通信吗",
        "清逸 AirBook 14 的屏幕参数怎么样",
        "AX3000 路由器支持哪些无线协议",
        "20000mAh 移动电源可以带上飞机吗",
        "星耀 Band 9 支持多少种运动模式",
        "天玑 9300 芯片的平板有哪些",
        "能测心电图和血压趋势的智能手表",
        "戴着睡觉也没感觉的健康监测设备",
        "5500mAh 电池配 120W 快充的手机",
        "支持无线充电的折叠屏手机",
        "可以插存储卡扩容的平板电脑",
        "带 eSIM 独立打电话的智能手表",
    }
    heldout = {p["seed_query"] for p in data["confirm_pairs"]}
    heldout |= {p["paraphrase"] for p in data["confirm_pairs"]}
    assert not (heldout & tuning)


def test_referenced_kb_docs_exist_in_uploads_snapshot():
    if not UPLOADS.is_dir():
        return
    names = set()
    for entry in UPLOADS.iterdir():
        names.add(re.sub(r"^[0-9a-f]{10}_", "", entry.name))
    data = _load()
    for pair in data["confirm_pairs"]:
        assert pair["doc"] in names, pair["doc"]
    for pair in data["adversarial_pairs"]:
        assert pair["seed_doc"] in names, pair["seed_doc"]
        assert pair["probe_doc"] in names, pair["probe_doc"]
