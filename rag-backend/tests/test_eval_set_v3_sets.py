"""v3 扩题集（Query Rewrite 30 + E4 单轮 30）冻结结构校验。"""
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HERE = ROOT / "scripts" / "ablation_v3"
UPLOADS = ROOT / "data" / "uploads"
OLD_EVAL = ROOT / "scripts" / "ablation_archive_20261107" / "eval_set.json"


def _load(name):
    return json.loads((HERE / name).read_text(encoding="utf-8"))


def _doc_names():
    """上传文件名 → 题集标注（ES doc_name）；少数文件的中文标题与文件名不同。"""
    alias = {"stellar_thinkbook16.md": "星耀 ThinkBook 16 商务本 产品规格.md"}
    if not UPLOADS.is_dir():
        return None
    raw = {re.sub(r"^[0-9a-f]{10}_", "", p.name) for p in UPLOADS.iterdir()}
    return {alias.get(x, x) for x in raw}


def test_rewrite_set_is_frozen_30_items():
    data = _load("eval_set_v3_rewrite.json")
    qs = data["queries"]
    assert data["version"] == "v3"
    assert data["criteria"]["n"] == 30 and data["criteria"]["seed"] == 20261219
    assert len(qs) == 30
    assert len({q["id"] for q in qs}) == 30
    assert [q["id"] for q in qs] == [f"R{i:02d}" for i in range(1, 31)]
    for q in qs:
        assert {"id", "type", "context", "query", "oracle", "relevant"} <= set(q)
        assert q["type"] == "multi_turn"
        assert q["context"].strip() and q["query"].strip() and q["oracle"].strip()
        assert q["query"] != q["oracle"]
        assert q["relevant"] and all(isinstance(x, str) and x.endswith(".md") for x in q["relevant"])
    # 结巴 / 指代类追问：至少一半必须包含指代或省略现象
    assert sum(q.get("phenomenon") in ("pronoun", "deictic", "ellipsis") for q in qs) >= 25


def test_agent_single_set_is_frozen_30_items():
    data = _load("eval_set_v3_agent_single.json")
    qs = data["queries"]
    assert data["version"] == "v3"
    assert data["criteria"]["n"] == 30 and data["criteria"]["judge_votes"] == 3
    assert len(qs) == 30
    assert [q["id"] for q in qs] == [f"S{i:02d}" for i in range(1, 31)]
    for q in qs:
        assert {"id", "type", "query", "reference", "relevant"} <= set(q)
        assert q["type"] == "single_turn_kb"
        assert len(q["query"].strip()) >= 8 and len(q["reference"].strip()) >= 10
        assert q["query"] != q["reference"] and q["relevant"]


def test_rewrite_e2e_companion_matches_frozen_questions_and_has_references():
    base = _load("eval_set_v3_rewrite.json")["queries"]
    e2e = _load("eval_set_v3_rewrite_e2e.json")["queries"]
    assert len(e2e) == 30
    by_id = {q["id"]: q for q in base}
    assert [q["id"] for q in e2e] == [f"R{i:02d}" for i in range(1, 31)]
    for q in e2e:
        src = by_id[q["id"]]
        # 题干/上下文/相关文档必须与检索层冻结题完全一致，仅新增 reference
        assert q["context"] == src["context"]
        assert q["query"] == src["query"]
        assert q["relevant"] == src["relevant"]
        assert q["reference"].strip() and len(q["reference"]) >= 10
    docs = _doc_names()
    if docs is not None:
        missing = [x for q in e2e for x in q["relevant"] if x not in docs]
        assert not missing, missing


def test_all_referenced_docs_exist_and_do_not_reuse_old_tuning_docs():
    docs = _doc_names()
    if docs is None:
        return
    rw = _load("eval_set_v3_rewrite.json")["queries"]
    sg = _load("eval_set_v3_agent_single.json")["queries"]
    old = json.loads(OLD_EVAL.read_text(encoding="utf-8"))["queries"]
    old_d = {d for q in old if q["type"] == "multi_turn" for d in q["relevant"]}
    old_r = {d for q in old if q["type"] != "multi_turn" for d in q["relevant"]} - {
        "星耀 Tab Max 14.6 产品规格.md", "星耀 X200 5G 影像旗舰.md",
    }
    rw_docs = {d for q in rw for d in q["relevant"]}
    sg_docs = {d for q in sg for d in q["relevant"]}
    assert not (rw_docs - docs), sorted(rw_docs - docs)
    assert not (sg_docs - docs), sorted(sg_docs - docs)
    assert not (rw_docs & old_d), sorted(rw_docs & old_d)
    # E4 单轮以新文档为主；少量与旧检索集同产品但不同属性可以接受
    assert len(sg_docs & old_r) <= 2
