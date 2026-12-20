"""生产改写触发规则测试（回指正则 + 无实体省略追问宽触发，与 check_params_node 共用）。"""
from app.agent import nodes
from app.agent.nodes import (
    _needs_entityless_rewrite,
    _needs_pronoun_rewrite,
    _needs_rewrite_trigger,
    _query_has_product_entity,
)


def test_pronoun_and_deictic_cues_trigger():
    for q in ("它的吸力有多大", "这款多久能出蒸汽", "这台多久不用倒垃圾",
              "该款支持快充吗", "同款有货吗", "这个多少钱", "那个怎么样"):
        assert _needs_pronoun_rewrite(q), q


def test_non_pronoun_text_does_not_trigger():
    for q in ("其他手机有哪些", "其它型号呢", "极净 CleanBot S1 吸力多大",
              "有免安装的台式款吗，能洗几套", "一次能烘多少公斤，除菌吗"):
        assert not _needs_pronoun_rewrite(q), q


def test_v3_frozen_rewrite_queries_trigger_recall():
    import json
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "scripts" / "ablation_v3" / "eval_set_v3_rewrite.json"
    qs = json.loads(p.read_text(encoding="utf-8"))["queries"]
    missed = [q["id"] for q in qs if not _needs_pronoun_rewrite(q["query"])]
    assert missed == ["R03", "R12"]
    assert (len(qs) - len(missed)) / len(qs) >= 0.90


def test_wide_trigger_covers_entityless_ellipsis_followups():
    # 无回指词的省略追问由宽触发兜底：R03/R12 必须命中
    for q in ("有免安装的台式款吗，能洗几套", "一次能烘多少公斤，除菌吗"):
        assert _needs_entityless_rewrite(q) is True
        assert _needs_rewrite_trigger(q) is True
        assert _query_has_product_entity(q) is False


def test_wide_trigger_does_not_fire_on_self_contained_entity_queries():
    for q in (
        "星耀 X100 Pro Max 支持卫星通信吗",
        "极净 CleanBot S1 扫地机器人的吸力有多大",
        "适合专业摄影爱好者、传感器底很大的旗舰手机",
        "预算一千多，给孩子买的第一部 5G 手机",
        "极净 DryBox 智能烘干机怎么样",
        "星耀 Tab Book 12.6 二合一平板支持触控笔吗",
        "路由 AX3000 支持哪些无线协议",
    ):
        assert _query_has_product_entity(q) is True, q
        assert _needs_entityless_rewrite(q) is False, q
        assert _needs_rewrite_trigger(q) is False, q


def test_wide_trigger_covers_all_30_frozen_queries():
    import json
    from pathlib import Path
    p = Path(__file__).resolve().parents[1] / "scripts" / "ablation_v3" / "eval_set_v3_rewrite.json"
    qs = json.loads(p.read_text(encoding="utf-8"))["queries"]
    missed = [q["id"] for q in qs if not _needs_rewrite_trigger(q["query"])]
    assert missed == []
    reasons = [
        "pronoun_cue" if _needs_pronoun_rewrite(q["query"]) else "entityless_followup"
        for q in qs
    ]
    assert reasons.count("pronoun_cue") == 28
    assert reasons.count("entityless_followup") == 2
    assert nodes._needs_entityless_rewrite("有免安装的台式款吗，能洗几套") is True
