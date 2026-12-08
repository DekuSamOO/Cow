"""core.risk（ATR 風控框架，純函數）單元測試。watcher／LINE 推播共用同一份 compute_atr_risk。"""
import numpy as np
import pandas as pd

from core.risk import compute_atr_risk, atr_risk_rows


def _df(n=80, atr=5.0, high=120.0, low=80.0):
    idx = pd.date_range("2026-01-01", periods=n, freq="D")
    return pd.DataFrame({
        "high": np.full(n, high), "low": np.full(n, low),
        "close": np.full(n, 100.0), "ATR": np.full(n, atr),
    }, index=idx)


def test_compute_atr_risk_stops_and_levels():
    r = compute_atr_risk(_df(atr=5.0, high=120.0, low=80.0), price=100.0, k=2.0)
    assert r["stop_long"] == 90.0 and r["stop_short"] == 110.0    # 100 ∓ 2×5
    assert r["resistance"] == 120.0
    assert r["reward_risk"] == 2.0                                # (120-100)/(2*5)


def test_compute_atr_risk_support_override_used():
    r = compute_atr_risk(_df(low=80.0), price=100.0, support=95.0)
    assert r["support"] == 95.0        # 傳入支撐（動態地板）優先於近期低


def test_compute_atr_risk_no_reward_when_price_above_high():
    r = compute_atr_risk(_df(high=100.0), price=100.0)
    assert r["reward_risk"] is None    # 現價已在近 60 日高，無多方風報比


def test_compute_atr_risk_insufficient_data_returns_none():
    assert compute_atr_risk(None, 100.0) is None
    assert compute_atr_risk(_df(n=10), 100.0) is None             # < 20 根
    df = _df(); df = df.drop(columns=["ATR"])
    assert compute_atr_risk(df, 100.0) is None                    # 無 ATR 欄


def test_atr_risk_rows_formats_two_lines():
    rows = atr_risk_rows(_df(atr=5.0, high=120.0, low=80.0), price=100.0, k=2.0)
    assert len(rows) == 2
    joined = " ".join(rows)
    assert "ATR(14) $5" in joined
    assert "多↓$90" in joined and "空↑$110" in joined
    assert "1:2.0" in joined


def test_atr_risk_rows_empty_on_insufficient_data():
    assert atr_risk_rows(None, 100.0) == []


# ── 部位上限（風險預算反推）：案例出自 2026-12-08 finance-calc-reviewer 事前模式手算 ──
import math as _math

import pytest

from core.risk import position_cap_pct, position_cap_row, RISK_BUDGET_PCT


def _r(price, atr, k=2.0):
    return {"atr": atr, "atr_pct": atr / price * 100, "k": k}


def test_risk_budget_default_is_2pct():
    assert RISK_BUDGET_PCT == 2.0


@pytest.mark.parametrize("price,atr,expect", [
    (332.0, 31.0, 10.7097),    # a) 2408 實例：31/332×100=9.3373；×2=18.6747；2/18.6747×100
    (100.0, 5.0, 20.0),        # b) 2/10×100
    (100.0, 2.0, 50.0),        # c) 2/4×100
    (100.0, 20.0, 5.0),        # d) 2/40×100
    (100.0, 0.5, 200.0),       # e) 2/1×100（低波動，函數保留原值）
])
def test_position_cap_pct_hand_cases(price, atr, expect):
    assert position_cap_pct(atr / price * 100, k=2.0) == pytest.approx(expect, abs=1e-3)


@pytest.mark.parametrize("atr_pct", [0, -1, float("nan"), None, 50.0])   # 50×2=100 → 停損價=0
def test_position_cap_pct_invalid_returns_none(atr_pct):
    assert position_cap_pct(atr_pct, k=2.0) is None


def test_row_2408_within_band():
    rows = position_cap_row(_r(332.0, 31.0), pos_low=10, pos_high=30)
    assert rows == ["  部位上限      停損虧損上限 2% ÷ 停損距離 18.7% → 占操作資金 ≤ 10.7%"
                    "｜操作建議 10–30% → 取 10.7%"]


def test_row_cap_above_band_takes_pos_high():
    (row,) = position_cap_row(_r(100.0, 2.0), pos_low=10, pos_high=30)
    assert "≤ 50.0%" in row and "取 30%" in row


def test_row_cap_below_band_flagged():
    (row,) = position_cap_row(_r(100.0, 20.0), pos_low=10, pos_high=30)
    assert "取 5.0%（低於建議下限）" in row


def test_row_low_vol_capped_100_with_band():
    (row,) = position_cap_row(_r(100.0, 0.5), pos_low=10, pos_high=30)
    assert "≤ 100%（算出 200.0%，不加槓桿）" in row and "取 30%" in row


def test_row_low_vol_capped_100_no_band():          # 美股：無 pos 區間
    (row,) = position_cap_row(_r(100.0, 0.5))
    assert row.endswith("≤ 100%（算出 200.0%，不加槓桿）")


def test_row_no_band_plain():
    (row,) = position_cap_row(_r(332.0, 31.0))
    assert row.endswith("≤ 10.7%") and "操作建議" not in row


def test_row_empty_on_invalid():
    assert position_cap_row(None) == []
    assert position_cap_row(_r(100.0, 50.0)) == []    # 停損價 ≤ 0


def test_position_cap_pct_uses_k_and_budget_args():       # 防 k／R 被寫死成 2
    assert position_cap_pct(5.0, k=3.0) == pytest.approx(2 / 15 * 100)            # 13.333
    assert position_cap_pct(5.0, k=2.0, risk_budget_pct=1.0) == pytest.approx(10.0)


def test_row_rounding_consistent_at_lower_edge():          # cap 9.96 → 顯示 10.0，不可再標低於下限 10
    r = {"atr": 1.0, "atr_pct": 2 / (2 * 9.96) * 100, "k": 2.0}
    (row,) = position_cap_row(r, pos_low=10, pos_high=30)
    assert "取 10.0%" in row and "低於建議下限" not in row
