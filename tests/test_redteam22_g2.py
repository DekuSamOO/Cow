"""紅隊其餘 22 條 G2：台美股校準腳本（切分、母體、還原價、與線上同口徑）。全部離線、可手算。"""
import inspect
import os
import sys

import numpy as np
import pandas as pd
import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)


# ── C2-4 選拔只看 <2024，2024～2026 標選模集，2027 起封存 ────────────────
def test_split_three_way_and_holdout_sealed():
    import tw_dim_backtest as t
    dates = pd.to_datetime(["2023-12-29", "2024-01-02", "2026-12-31", "2027-01-04"])
    s = t.split_time_periods(pd.DataFrame({"Date": dates}), end_col=None)
    assert [len(s[k]) for k in ("train", "select", "holdout")] == [1, 2, 1]
    with pytest.raises(ValueError):
        t.split_time_periods(pd.DataFrame({"Date": dates}), split="2024-01-01", holdout="2024-01-01")


def test_dim_selection_uses_train_not_select():
    import tw_dim_backtest as t
    rows = []
    for year, a_good in (("2023", True), ("2025", False), ("2027", False)):
        for i, d in enumerate(pd.date_range(f"{year}-01-02", periods=60)):
            y = i % 2
            noise = (i // 2) % 2
            rows.append({"Date": d, "label_end": d, "y": float(y), "A": y if a_good else noise, "B": noise if a_good else y})
    dims = [("A", "A", True, True), ("B", "B", True, True)]
    m = t.evaluate_dim_splits(pd.DataFrame(rows), dims, "y", 2)["metrics"]
    assert set(m) == {"train", "select"}                       # 封存段預設不算
    assert m["train"]["A"][0] == 1.0 and m["train"]["B"][0] == pytest.approx(0.5)
    assert m["select"]["A"][0] == pytest.approx(0.5) and m["select"]["B"][0] == 1.0


# ── C2-6 事件門檻隨波動縮放、母體不看未來、平盤不重複 ───────────────────
def test_event_threshold_scales_with_volatility():
    import tw_dim_backtest as t
    # 日報酬 +10%、−10% 交錯：兩筆樣本標準差＝0.1×√2；4 天期門檻＝0.1×√2×2＝0.2828
    price = [100, 110, 99]
    df = pd.DataFrame({"price": price, "fwd_ret": [np.nan, -0.5, -0.25]})
    kw = dict(group_col=None, fwd_days=4, vol_win=2, min_periods=2, k=1.0)
    _, hi, thr = t.vol_event_labels(df, **kw)
    assert thr.iloc[2] == pytest.approx(0.2 * np.sqrt(2))
    assert hi.iloc[2] == 0.0                                    # 跌 25% 未達 28.3%；固定 18% 會算成真頂
    assert np.isnan(hi.iloc[1])                                 # 波動還沒暖機＝未知，不當負樣本


def test_flat_price_is_neither_top_nor_bottom():
    import tw_dim_backtest as t
    lo, hi = t.detect_swings_dedup(pd.DataFrame({"price": [50.0] * 9}), group_col=None, w=2)
    assert not lo.any() and not hi.any()
    _, hi = t.detect_swings_dedup(pd.DataFrame({"price": [10.0, 11, 12, 12, 11, 10]}), group_col=None, w=2)
    assert np.flatnonzero(hi).tolist() == [2]                   # 平頂只算第一天


def test_cooldown_lift_keeps_early_false_alarm():
    import tw_dim_backtest as t
    df = pd.DataFrame({"x": [1.0] * 10})
    y = pd.Series([1.0, 1, 0, 0, 0, 0, 0, 0, 0, 0])
    r = t.causal_cooldown_lift(df, "x", y, True, threshold=1.0, cooldown=3, group_col=None, min_triggers=1)
    # 第 0、3、6、9 天觸發共 4 次，只有第 0 天命中：0.25 ÷ 基準 0.2
    assert r["n_trig"] == 4 and r["lift"] == pytest.approx(1.25)


# ── C2-7 美股前瞻報酬用還原股息價、報表帶生還者偏差註記 ─────────────────
def test_us_forward_return_uses_dividend_adjusted_price():
    import us_universal_backtest as u
    n = 80
    close = [100.0 + i % 2 for i in range(40)] + [80.0 + i % 2 for i in range(40)]   # 第 40 天除息 20
    adj = [80.0 + i % 2 for i in range(n)]
    res = {"timestamp": [1_600_000_000 + 86400 * i for i in range(n)],
           "indicators": {"quote": [{"open": close, "high": close, "low": close, "close": close,
                                     "volume": [1000] * n}],
                          "adjclose": [{"adjclose": adj}]}}
    out = u._build_us_features(u._parse_yahoo_chart(res), "X", fwd_days=4)
    assert out["fwd_ret"].iloc[38] == pytest.approx(0.0)        # 未還原會算成 −20%
    assert out["close"].iloc[38] == 100.0                       # 指標仍用原始價，與線上一致


@pytest.mark.parametrize("name", ["tw_dim_backtest", "tw_swing_backtest", "tw_variant_backtest",
                                  "tw_universal_backtest", "tw_volwindow_calib", "tw_position_calib",
                                  "us_universal_backtest"])
def test_reports_print_survivorship_note(name):
    mod = __import__(name)
    assert "print(_SURVIVOR_NOTE_" in inspect.getsource(mod.main)


# ── C2-8 倉位校準：集保要到公布後才看得到、不傳抄底分數 ─────────────────
def test_position_calib_tdcc_visible_only_after_lag():
    import tw_position_calib as c
    df = pd.DataFrame({"PE": 10.0, "PB": 1.0, "fin_chg_pct": 0.0, "total_inst": 0.0},
                      index=pd.date_range("2026-03-06", periods=9))
    tdcc = pd.DataFrame({"Date": ["20260306"], "major_pct": [50.0], "retail_pct": [42.0]})
    d = c._attach_tdcc(df, tdcc)
    assert c._chip_at(d, 6)["tdcc"] is None                     # 3/12：資料日＋6 天
    assert c._chip_at(d, 7)["tdcc"] == {"major_pct": 50.0, "retail_pct": 42.0}
    from core.relative_high_tw import _score_tdcc_high
    assert _score_tdcc_high(c._chip_at(d, 7)["tdcc"])["score"] == 8
    empty = c._attach_tdcc(df, tdcc.iloc[:0])
    assert c._chip_at(empty, 7)["tdcc"] is None


def test_position_calib_passes_no_low_score():
    import tw_position_calib as c
    src = inspect.getsource(c.main)
    assert "compute_composite_action(trend_net, esc_score, None)" in src
    assert "compute_relative_low_tw" not in src


# ── C2-8 量能視窗：與線上 vol_pctile 逐日相同 ────────────────────────────
def _vol_df(n=200, start="2020-01-01"):
    rng = np.random.default_rng(3)
    v = rng.integers(1, 30, n).astype(float) * 100              # 值域小，刻意製造同值
    v[[70, 120]] = 0
    v[[90, 91]] = np.nan
    price = np.full(n, 50.0)
    price[100] = np.nan
    return pd.DataFrame({"Date": pd.date_range(start, periods=n), "Stock_ID": "9999",
                         "price": price, "Volume": v}, index=range(1000, 1000 + n))


@pytest.mark.parametrize("n", [1, 5])
def test_volwindow_matches_live_vol_pctile(n):
    import tw_volwindow_calib as c
    from core.relative_high_tw import vol_pctile
    df = _vol_df()
    got = c.live_vol_pctile(df, n)
    assert got.index.equals(df.index)
    checked = 0
    for k in range(len(df)):
        r = df.iloc[k]
        if pd.isna(r["price"]) or not r["Volume"] > 0:
            assert np.isnan(got.iloc[k]); continue
        past = df.iloc[:k + 1]
        past = past[past["price"].notna()].rename(columns={"Volume": "volume"})
        want = vol_pctile(past.assign(volume=past["volume"].where(past["volume"] > 0)), window=n)
        if want is None:
            assert np.isnan(got.iloc[k])
        else:
            assert got.iloc[k] == pytest.approx(want, abs=1e-12); checked += 1
    assert checked > 100


def test_volwindow_population_is_rolling_ten_years():
    import tw_volwindow_calib as c
    # 前 100 天爆量（2010）、中間空 11 年、後 100 天平量：超過 10 年的爆量不得留在母體
    d = pd.DatetimeIndex(pd.date_range("2010-01-01", periods=100)).append(pd.date_range("2021-06-01", periods=100))
    df = pd.DataFrame({"Date": d, "price": 1.0, "Volume": [9000.0] * 100 + [100.0] * 100})
    assert c.live_vol_pctile(df, 1).iloc[-1] == pytest.approx(0.5)      # 只剩同值 → midrank 0.5
