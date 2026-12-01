# -*- coding: utf-8 -*-
"""PREREG 事前保險絲第二條（2026-12-01）：非週期地板 vs 四季論外插分歧 > 30% → 亮。

數字一律用顯假值（本 repo 公開，config_private.py.example 禁令）。
"""
from core.bottom_floors import prereg_fuse2


def _e(key, value, rel=50):
    return {"key": key, "value": float(value), "reliability": rel}


def test_fuse2_lit_when_divergence_over_30pct():
    # 非週期加權中位數 20,000（三錨等權取中）vs 四季論 10,000 → 分歧 100%，亮
    est = [_e("miner_elec", 15_000), _e("realized", 20_000), _e("cvdd", 25_000),
           _e("season_bottom", 10_000), _e("power_law", 99_999)]   # 非 FUSE2 錨不參與
    r = prereg_fuse2(est, 10_000.0)
    assert r["non_cycle"] == 20_000.0 and r["n"] == 3
    assert abs(r["divergence"] - 1.0) < 1e-9 and r["lit"] is True


def test_fuse2_boundary_30pct_not_lit():
    # 剛好 30% 不亮（> 30% 才亮）；30.01% 亮
    assert prereg_fuse2([_e("balanced", 13_000)], 10_000.0)["lit"] is False
    assert prereg_fuse2([_e("balanced", 13_001)], 10_000.0)["lit"] is True
    # 低於四季論同樣算分歧（取絕對值）
    assert prereg_fuse2([_e("balanced", 6_000)], 10_000.0)["lit"] is True


def test_fuse2_denominator_takes_larger_divergence():
    """2026-12-01 使用者拍板 2B：分母取 min(非週期, 四季論)＝兩種分歧取較大者。
    非週期 7,600 vs 四季論 10,000：÷四季論 24% 不亮，÷非週期 31.6% 亮 → 取大者＝亮。"""
    r = prereg_fuse2([_e("balanced", 7_600)], 10_000.0)
    assert abs(r["divergence"] - 2_400 / 7_600) < 1e-12 and r["lit"] is True
    # 非週期 7,700：÷非週期 29.9% 也不到 → 不亮
    assert prereg_fuse2([_e("balanced", 7_700)], 10_000.0)["lit"] is False


def test_fuse2_text_and_defense_card_line():
    from core.bottom_floors import fuse2_text
    assert "無法判定" in fuse2_text(None)
    lit = fuse2_text({"non_cycle": 20_000.0, "season": 10_000.0, "divergence": 1.0, "lit": True})
    assert "亮：防守一律不注資" in lit and "100%" in lit
    assert "未亮" in fuse2_text({"non_cycle": 11_000.0, "season": 10_000.0, "divergence": 0.1, "lit": False})


def test_fuse2_missing_inputs_return_none():
    assert prereg_fuse2([_e("realized", 20_000)], None) is None
    assert prereg_fuse2([_e("power_law", 20_000)], 10_000.0) is None
    assert prereg_fuse2([], 10_000.0) is None
