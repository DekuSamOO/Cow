# -*- coding: utf-8 -*-
"""PREREG 事前保險絲第二條（2026-12-01）：非週期地板 vs 四季論外插分歧 > 30% → 亮。

數字一律用顯假值（本 repo 公開，config_private.py.example 禁令）。
"""
from core.bottom_floors import FUSE2_KEYS, fuse2_text, prereg_fuse2


def _e(key, value, rel=50):
    return {"key": key, "value": float(value), "reliability": rel}


def _all(value, **override):
    """五錨齊全、預設同值；override 指定個別錨，值給 None＝缺。"""
    vals = {**dict.fromkeys(FUSE2_KEYS, value), **override}
    return [_e(k, v) for k, v in vals.items() if v is not None]


def test_fuse2_lit_when_divergence_over_30pct():
    # 非週期加權中位數 20,000（五錨等權取中）vs 四季論 10,000 → 分歧 100%，亮
    est = _all(20_000, miner_elec=15_000, cvdd=25_000) + [
        _e("season_bottom", 10_000), _e("power_law", 99_999)]   # 非 FUSE2 錨不參與
    r = prereg_fuse2(est, 10_000.0)
    assert r["non_cycle"] == 20_000.0 and r["n"] == 5
    assert abs(r["divergence"] - 1.0) < 1e-9 and r["lit"] is True


def test_fuse2_boundary_30pct_not_lit():
    # 剛好 30% 不亮（> 30% 才亮）；30.01% 亮
    assert prereg_fuse2(_all(13_000), 10_000.0)["lit"] is False
    assert prereg_fuse2(_all(13_001), 10_000.0)["lit"] is True
    # 低於四季論同樣算分歧（取絕對值）
    assert prereg_fuse2(_all(6_000), 10_000.0)["lit"] is True


def test_fuse2_denominator_takes_larger_divergence():
    """2026-12-01 使用者拍板 2B：分母取 min(非週期, 四季論)＝兩種分歧取較大者。
    非週期 7,600 vs 四季論 10,000：÷四季論 24% 不亮，÷非週期 31.6% 亮 → 取大者＝亮。"""
    r = prereg_fuse2(_all(7_600), 10_000.0)
    assert abs(r["divergence"] - 2_400 / 7_600) < 1e-12 and r["lit"] is True
    # 非週期 7,700：÷非週期 29.9% 也不到 → 不亮
    assert prereg_fuse2(_all(7_700), 10_000.0)["lit"] is False


def test_fuse2_text_and_defense_card_line():
    assert "無法判定" in fuse2_text(None)
    lit = fuse2_text({"non_cycle": 20_000.0, "season": 10_000.0, "divergence": 1.0, "lit": True})
    assert "亮：防守一律不注資" in lit and "100%" in lit
    assert "未亮" in fuse2_text({"non_cycle": 11_000.0, "season": 10_000.0, "divergence": 0.1, "lit": False})


def test_fuse2_missing_inputs_return_none():
    assert prereg_fuse2([_e("realized", 20_000)], None) is None
    assert prereg_fuse2([_e("power_law", 20_000)], 10_000.0) is None
    assert prereg_fuse2([], 10_000.0) is None


def test_fuse2_missing_anchor_that_could_flip_is_undetermined():
    # 只剩一錨、讀值沒亮：缺的四錨足以翻案 → 無法判定，不可報「未亮」
    r = prereg_fuse2([_e("miner_elec", 10_500)], 10_000.0)
    assert r["lit"] is None and r["n"] == 1 and len(r["missing"]) == 4
    txt = fuse2_text(r)
    assert "無法判定" in txt and "1/5 錨" in txt and "Realized" in txt and "未亮" not in txt
    # 只剩一錨、讀值亮：同樣不能確定
    assert prereg_fuse2([_e("realized", 30_000)], 10_000.0)["lit"] is None


def test_fuse2_missing_anchor_that_cannot_flip_still_decides():
    # 缺 CVDD：不管它是多少，中位數仍落在其他四錨的範圍內 → 照常判定並標 4/5
    lit = prereg_fuse2(_all(20_000, cvdd=None), 10_000.0)
    assert lit["lit"] is True and "4/5 錨，缺 CVDD" in fuse2_text(lit) and "🔴 亮" in fuse2_text(lit)
    off = prereg_fuse2(_all(11_000, cvdd=None), 10_000.0)
    assert off["lit"] is False and "未亮" in fuse2_text(off)


def test_fuse2_lit_on_opposite_sides_is_undetermined():
    # 缺值取極低落在四季論下方亮、取極高落在上方亮：中間經過「未亮」→ 仍是無法判定
    est = [_e("miner_elec", 5_000), _e("realized", 20_000)]
    assert prereg_fuse2(est, 10_000.0)["lit"] is None


def test_fuse2_decision_matches_any_real_value_of_missing_anchor():
    """窮舉對拍：判定得出來時，缺的錨代入任何值，用五錨齊全重算的結論都相同。"""
    import itertools
    grid = (3_000, 7_000, 9_500, 12_000, 14_000, 40_000)
    decided = 0
    for vals in itertools.product((7_000, 9_500, 12_000, 14_000), repeat=4):
        base = dict(zip(FUSE2_KEYS[:4], vals, strict=True))
        got = prereg_fuse2([_e(k, v) for k, v in base.items()], 10_000.0)["lit"]
        full = {prereg_fuse2([_e(k, v) for k, v in base.items()] + [_e("cvdd", x)], 10_000.0)["lit"] for x in grid}
        if got is None:
            assert len(full) > 1
        else:
            decided += 1
            assert full == {got}
    assert 0 < decided < 256


def test_undetermined_is_treated_as_lit_everywhere(monkeypatch):
    """2026-12-25 使用者拍板：無法判定時視同亮、不注資；日報、防守卡、取數失敗三處文案一致，防守卡用紅字。"""
    import scripts.daily_line_notify as dn
    import scripts.price_alert as pa
    from service.notification.builders import _DEFENSE_RED, build_defense_flex

    def _boom(**k):
        raise RuntimeError("x")
    monkeypatch.setattr(dn, "get_decision_data", _boom)
    lines = [fuse2_text(None), fuse2_text(prereg_fuse2([_e("miner_elec", 10_500)], 10_000.0)), pa._fuse2_line_live()]
    for line in lines:
        assert "無法判定" in line and "視同亮：防守一律不注資" in line
        body = build_defense_flex(1.0, now_str="TEST", fuse_line=line)["contents"]["body"]["contents"]
        assert [x["color"] for x in body if x.get("text") == line] == [_DEFENSE_RED]
