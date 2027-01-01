# -*- coding: utf-8 -*-
"""任務 X1 回歸測試（G3-11、G3-12、G3-13、G1-11、G1-12）。

全部離線：不連網、不讀真實資料庫，使用小型合成假資料或記憶體暫存表。
每一條在拿掉對應修法時均會失敗。
"""
import json
import os
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)
_SCRIPTS = os.path.join(_ROOT, "scripts")
if _SCRIPTS not in sys.path:
    sys.path.insert(0, _SCRIPTS)

import core.watch_plan as wp                      # noqa: E402
import scripts.defense_config_check as dcc        # noqa: E402
import scripts.stock_profile as sp                # noqa: E402
import scripts.tw_calib_extract as tce            # noqa: E402
import scripts.tw_dim_backtest as tdb             # noqa: E402
import scripts.tw_position_calib as tpc           # noqa: E402
import scripts.tw_universal_backtest as tub       # noqa: E402
import scripts.tw_variant_backtest as tvb         # noqa: E402
import scripts.tw_variant_extract as tve          # noqa: E402
import watcher                                    # noqa: E402


# ── G3-11：stock_profile 集保過期／零值過濾、render 空值顯示與 PE 基期 ──────

def test_g3_11_climber_tdcc_filters_zero_major_and_stale_rows():
    con = sqlite3.connect(":memory:")
    con.execute(
        "CREATE TABLE tdcc_holding "
        "(Stock_ID TEXT, Date TEXT, major_pct REAL, mid_pct REAL, retail_pct REAL)"
    )
    # 最新一筆為異常 0 值，前一週為有效值 → 應跳過 0 值取前一週
    con.executemany(
        "INSERT INTO tdcc_holding VALUES (?, ?, ?, ?, ?)",
        [
            ("2330", "20260807", 0.0, 0.0, 0.0),
            ("2330", "20260731", 84.5, 6.6, 8.9),
            ("2303", "20260807", 0.0, 10.0, 90.0),
            ("2454", "20260708", 71.2, 14.0, 14.8),
        ],
    )
    got = sp._climber_tdcc(con, "2330", pd.Timestamp("2026-08-11"))
    assert got is not None and got["as_of"] == "20260731" and got["major_pct"] == pytest.approx(84.5)

    # 僅有 major_pct = 0 的列 → 視為無資料
    assert sp._climber_tdcc(con, "2303", pd.Timestamp("2026-08-11")) is None

    # 距日線最後一天恰 34 天可採用，35 天（>34）視為過期回 None
    assert sp._climber_tdcc(con, "2454", pd.Timestamp("2026-08-11")) is not None
    assert sp._climber_tdcc(con, "2454", pd.Timestamp("2026-08-12")) is None
    con.close()


def test_g3_11_render_none_fields_show_dash_and_null_pe_omits_quarter():
    idx = pd.date_range("2026-08-10", periods=1, freq="D")
    df_1bar = pd.DataFrame(
        {"open": [100.0], "high": [100.0], "low": [100.0], "close": [100.0], "volume": [50_000.0]},
        index=idx,
    )
    st = sp.short_term_traits(df_1bar, is_tw=True)
    assert st["atr14_pct"] is None and st["gap_over_2pct_ratio"] is None
    st["amp_median_pct"] = None
    st["amp_p90_pct"] = None

    p = {
        "symbol": "9999",
        "name": "新上市測試股",
        "market": "台股",
        "exchange": "Taiwan",
        "currency": "TWD",
        "run_at": "2026-08-12 10:00",
        "data_as_of": "2026-08-10",
        "price": 100.0,
        "chg_pct": None,
        "hi_52w": 100.0,
        "lo_52w": 100.0,
        "pos_52w_pct": None,
        "history_from": "2026-08-10",
        "bars": 1,
        "tech_from": "2026-08-10",
        "tech_bars": 1,
        "tech_coverage": None,
        "market_cap": None,
        "shares_outstanding": None,
        "tech_source": "Yahoo v8（未還原收盤）",
        "short_term": st,
        "price_source": "Yahoo 即時報價",
        "patterns": {"available": False, "reason": "樣本不足"},
        "momentum_rows": [],
        "trend": {"score": 0, "label": "⚪ 盤整", "detail": []},
        "chip": {
            "as_of": "2026-08-10",
            "valuation": {
                "pe": None,
                "pb": None,
                "yield": None,
                "pe_fiscal_quarter": "2026Q3",
                "pe_fiscal_quarter_note": "跨源提示",
            },
            "tdcc": None,
        },
        "radar": {
            "high": {"score": 0, "reachable_max": 70, "label": "🟢 低檔", "dims": {}},
            "low": None,
            "low_note": "台股抄底分數已撤下",
            "coverage_note": None,
        },
        "revenue": None,
    }
    out = sp.render(p)
    assert "ATR(14) —" in out
    assert "中位 — / 90分位 —" in out
    assert "跳空 >2% 佔 —" in out
    assert "PE —｜PB —｜殖利率 —" in out
    assert "財報基期" not in out
    assert "None" not in out

    # PE 非 None（即使基期為 None）仍應印出財報基期
    p["chip"]["valuation"]["pe"] = 22.5
    p["chip"]["valuation"]["pe_fiscal_quarter"] = None
    out_pe = sp.render(p)
    assert "PE 22.5（財報基期 未知）" in out_pe


# ── G3-12：先剔除無收盤價列再算報酬／波動率／滾動均量，無停牌股結果不變 ──────

def test_g3_12_vol_event_labels_handles_suspension_and_preserves_normal_stock():
    # 無停牌股：交替漲跌；停牌股：前 25 日平盤 100，停牌 1 日（NaN），復牌跳空至 130
    n_norm = 35
    norm_prices = [100.0 * (1.02 if i % 2 else 0.98) for i in range(n_norm)]
    df_norm = pd.DataFrame({
        "Date": pd.date_range("2023-01-02", periods=n_norm, freq="B"),
        "Stock_ID": "1101",
        "price": norm_prices,
        "fwd_ret": [0.15] * n_norm,
    })

    clean_jump_prices = [100.0] * 25 + [130.0] * 10
    susp_jump_prices = [100.0] * 25 + [np.nan] + [130.0] * 10
    df_clean_jump = pd.DataFrame({
        "Date": pd.date_range("2023-01-02", periods=len(clean_jump_prices), freq="B"),
        "Stock_ID": "2330",
        "price": clean_jump_prices,
        "fwd_ret": [-0.25] * len(clean_jump_prices),
    })
    df_susp_jump = pd.DataFrame({
        "Date": pd.date_range("2023-01-02", periods=len(susp_jump_prices), freq="B"),
        "Stock_ID": "2330",
        "price": susp_jump_prices,
        "fwd_ret": [-0.25] * len(susp_jump_prices),
    })

    # 1) 沒有停牌列的股票：與直接對原序列 pct_change + rolling.std 手算完全一致
    expected_sigma = (
        pd.Series(norm_prices).pct_change(fill_method=None).rolling(20, min_periods=10).std()
        * np.sqrt(10)
    ).to_numpy()
    lo_n, hi_n, thr_n = tdb.vol_event_labels(df_norm, fwd_days=10, vol_win=20, min_periods=10, k=1.0)
    np.testing.assert_allclose(thr_n.to_numpy(), expected_sigma, rtol=1e-12, atol=1e-12, equal_nan=True)

    # 與含停牌股同批計算時，無停牌股結果仍絲毫不變
    both = pd.concat([df_norm, df_susp_jump], ignore_index=True)
    lo_b, hi_b, thr_b = tdb.vol_event_labels(both, fwd_days=10, vol_win=20, min_periods=10, k=1.0)
    np.testing.assert_allclose(thr_b.iloc[:n_norm].to_numpy(), thr_n.to_numpy(), rtol=1e-12, atol=1e-12, equal_nan=True)
    np.testing.assert_allclose(lo_b.iloc[:n_norm].to_numpy(), lo_n.to_numpy(), rtol=1e-12, atol=1e-12, equal_nan=True)
    np.testing.assert_allclose(hi_b.iloc[:n_norm].to_numpy(), hi_n.to_numpy(), rtol=1e-12, atol=1e-12, equal_nan=True)

    # 2) 含停牌列的股票：復牌跳空 +30% 被納入波動率（舊版復牌日 ret1=NaN 使 σ=0、thr=NaN）
    _, _, thr_clean = tdb.vol_event_labels(df_clean_jump, fwd_days=10, vol_win=20, min_periods=10, k=1.0)
    _, _, thr_susp = tdb.vol_event_labels(df_susp_jump, fwd_days=10, vol_win=20, min_periods=10, k=1.0)
    assert np.isnan(thr_susp.iloc[25])  # 停牌當列本身維持 NaN
    valid_thr = thr_susp.drop(index=25).reset_index(drop=True)
    assert valid_thr.iloc[25] > 0       # 復牌首日即算入 +30% 跳空波動
    np.testing.assert_allclose(valid_thr.to_numpy(), thr_clean.to_numpy(), rtol=1e-12, atol=1e-12, equal_nan=True)


def test_g3_12_universal_extract_and_variants_drop_missing_close():
    n = 45
    dates_clean = pd.date_range("2023-01-02", periods=n, freq="B")
    closes = np.linspace(100.0, 122.0, n)
    vols = np.full(n, 1000.0)

    def _make_raw(sid, with_halt=False):
        rows = []
        d_iter = pd.date_range("2023-01-02", periods=n + (1 if with_halt else 0), freq="B")
        k = 0
        for step_i, dt_val in enumerate(d_iter):
            if with_halt and step_i == 22:
                rows.append({
                    "Date": dt_val, "Stock_ID": sid,
                    "Open": np.nan, "High": np.nan, "Low": np.nan,
                    "Close": np.nan, "Adj_Close": float(closes[k - 1]), "Volume": np.nan,  # 真實資料停牌日仍帶還原價
                    "PE": np.nan, "PB": np.nan,
                    "Foreign_BuySell": np.nan, "Trust_BuySell": np.nan,
                    "Dealer_BuySell": np.nan, "Total_Inst_BuySell": np.nan,
                    "Margin_Balance": np.nan, "Short_Balance": np.nan,
                })
                continue
            c = float(closes[k])
            v = float(vols[k])
            rows.append({
                "Date": dt_val, "Stock_ID": sid,
                "Open": c, "High": c + 1.0, "Low": c - 1.0,
                "Close": c, "Adj_Close": c, "Volume": v,
                "PE": 15.0, "PB": 1.8,
                "Foreign_BuySell": 50.0, "Trust_BuySell": 20.0,
                "Dealer_BuySell": 10.0, "Total_Inst_BuySell": 80.0,
                "Margin_Balance": 1000.0 + k, "Short_Balance": 100.0,
            })
            k += 1
        return pd.DataFrame(rows)

    df_clean = _make_raw("1101", with_halt=False)
    df_halt = _make_raw("2330", with_halt=True)

    # (a) tw_universal_backtest：復牌後 19 日的 vp_top / vp_bottom 不得全變 NaN，且無停牌股結果不變
    ev_only_clean = tub.evaluate_universal_df(
        df_clean, split="2024-01-01", holdout="2027-01-01",
        fwd_days=5, vol_win=10, vol_minp=5, struct_every=15,
    )
    ev_mixed = tub.evaluate_universal_df(
        pd.concat([df_clean, df_halt], ignore_index=True),
        split="2024-01-01", holdout="2027-01-01",
        fwd_days=5, vol_win=10, vol_minp=5, struct_every=15,
    )
    w_clean_ref = ev_only_clean["data"].reset_index(drop=True)
    w_clean_mix = ev_mixed["data"][ev_mixed["data"]["Stock_ID"] == "1101"].reset_index(drop=True)
    w_halt_mix = ev_mixed["data"][ev_mixed["data"]["Stock_ID"] == "2330"].reset_index(drop=True)

    assert len(w_halt_mix) == n
    assert w_halt_mix["vp_top"].iloc[22:41].notna().all()
    assert w_halt_mix["vp_bottom"].iloc[22:41].notna().all()
    pd.testing.assert_series_equal(w_clean_ref["vp_top"], w_clean_mix["vp_top"], check_names=False)
    pd.testing.assert_series_equal(w_halt_mix["vp_top"], w_clean_ref["vp_top"], check_names=False)

    # (b) tw_calib_extract 與 tw_variant_extract / tw_variant_backtest
    empty_tdcc = pd.DataFrame({"tdcc_date": [], "Stock_ID": [], "major_pct": [], "retail_pct": []})
    cal_clean = tce.build_features(df_clean.copy(), empty_tdcc)
    cal_halt = tce.build_features(df_halt.copy(), empty_tdcc)
    assert len(cal_halt) == n
    np.testing.assert_allclose(cal_halt["inst_ratio"].to_numpy(), cal_clean["inst_ratio"].to_numpy(), equal_nan=True)
    np.testing.assert_allclose(cal_halt["fin_chg_pct"].to_numpy(), cal_clean["fin_chg_pct"].to_numpy(), equal_nan=True)

    empty_tdcc_v = pd.DataFrame({
        "tdcc_date": [], "Stock_ID": [], "major_pct": [], "mid_pct": [], "retail_pct": [],
        "major_lots": [], "mid_lots": [], "retail_lots": [],
    })
    var_panel = tve.build(df_halt.copy(), empty_tdcc_v)
    assert len(var_panel) == n

    # 即使直接把含空值舊面板餵給 build_variants，也應先剔無收盤列再算 ret1 / avg_vol_20
    chip = dict(fwd_ret=0.05, major_pct=50.0, mid_pct=20.0, retail_pct=30.0,
                major_lots=500.0, mid_lots=200.0, retail_lots=300.0)
    raw_with_price = df_halt.assign(price=df_halt["Close"], **chip)
    vb_halt = tvb.build_variants(raw_with_price)
    vb_clean = tvb.build_variants(df_clean.assign(price=df_clean["Close"], **chip))
    assert len(vb_halt) == n
    np.testing.assert_allclose(
        vb_halt["ret1"].reset_index(drop=True).to_numpy(),
        vb_clean["ret1"].reset_index(drop=True).to_numpy(),
        equal_nan=True,
    )
    assert pd.notna(vb_halt["ret1"].iloc[22])


# ── G3-13：缺 label_end 報錯；tw_position_calib 三段隔離封存 ──

def test_g3_13_missing_label_end_raises_clear_error():
    """缺 label_end 不代算（抽樣後才算會讓跨界列混進 train），直接報錯並講清楚要怎麼補。"""
    df = pd.DataFrame({"Date": pd.date_range("2023-06-01", periods=5), "Stock_ID": "2330",
                       "PE": 10.0, "t_high": 1.0})
    with pytest.raises(KeyError, match="label_end_dates"):
        tdb.evaluate_dim_splits(df, [("估值 PE", "PE", False, True)], "t_high", 3)
    res = df.rename(columns={"Date": "date", "Stock_ID": "stock"})
    with pytest.raises(KeyError, match="label_end_dates"):
        tpc.evaluate_position_splits(res)


def test_g3_13_tw_position_calib_reuses_split_and_purges_cross_boundary_samples():
    # 確認直接複用 tw_dim_backtest 的同一份函式，未另寫切分邏輯
    assert tpc.label_end_dates.__module__.endswith("tw_dim_backtest")
    assert tpc.split_time_periods.__module__.endswith("tw_dim_backtest")

    res = pd.DataFrame([
        # 純 train（label_end 在 2024 前）
        {"stock": "2330", "date": pd.Timestamp("2023-06-01"), "label_end": pd.Timestamp("2023-08-25"),
         "action_key": "RIDE", "pos_mid": 70.0, "fwd_20": 0.05, "fwd_60": 0.12},
        # date < 2024 但 fwd_60 用到 2024 價格 → 必須隔離，不可進 train
        {"stock": "2330", "date": pd.Timestamp("2023-11-15"), "label_end": pd.Timestamp("2024-02-15"),
         "action_key": "RIDE", "pos_mid": 70.0, "fwd_20": 0.20, "fwd_60": 0.40},
        # 純 select（2024~2026 且 label_end < 2027）
        {"stock": "2330", "date": pd.Timestamp("2025-03-03"), "label_end": pd.Timestamp("2025-05-28"),
         "action_key": "RIDE", "pos_mid": 70.0, "fwd_20": 0.03, "fwd_60": 0.08},
        # date < 2027 但 fwd_60 用到 2027 hold-out 價格 → 必須隔離，不可進 select
        {"stock": "2330", "date": pd.Timestamp("2026-11-10"), "label_end": pd.Timestamp("2027-02-10"),
         "action_key": "RIDE", "pos_mid": 70.0, "fwd_20": -0.10, "fwd_60": -0.25},
        # label_end 空值（60 日窗超出資料尾端），但 fwd_20 有值且可能跨界 → 不可進 train
        {"stock": "9999", "date": pd.Timestamp("2023-12-20"), "label_end": pd.NaT,
         "action_key": "RIDE", "pos_mid": 70.0, "fwd_20": 0.30, "fwd_60": np.nan},
        # 2027 hold-out 段
        {"stock": "2330", "date": pd.Timestamp("2027-02-01"), "label_end": pd.Timestamp("2027-05-03"),
         "action_key": "RIDE", "pos_mid": 70.0, "fwd_20": 0.01, "fwd_60": 0.02},
    ])
    ev = tpc.evaluate_position_splits(res, split="2024-01-01", holdout="2027-01-01", eval_holdout=False)
    assert list(ev["splits"]["train"]["date"]) == [pd.Timestamp("2023-06-01")]
    assert list(ev["splits"]["select"]["date"]) == [pd.Timestamp("2025-03-03")]
    assert list(ev["splits"]["holdout"]["date"]) == [pd.Timestamp("2027-02-01")]
    assert set(ev["tables"].keys()) == {"train", "select"}


# ── G1-11：watch_plan 型別邊界、entry 驗證、鍵名正規化共用與去重不雙響 ─────────

_VALID_LONG = {
    "direction": "long",
    "entry": [950, 970],
    "stop": 920,
    "targets": [1050, 1120],
    "size_pct": 15,
}


def test_g1_11_bad_size_pct_type_only_invalidates_that_symbol(tmp_path):
    f = tmp_path / "watch_plan.json"
    payload = {
        "2330": {**_VALID_LONG, "size_pct": [15]},
        "QQQ": {"direction": "long", "entry": [500, 510], "stop": 485, "targets": [540]},
    }
    f.write_text(json.dumps(payload), encoding="utf-8")
    plans, errors = wp.load_plans(str(f))
    assert list(plans.keys()) == ["QQQ"]
    assert len(errors) == 1 and "2330" in errors[0]


@pytest.mark.parametrize("bad_plan", [
    {"direction": "short", "entry": "950", "stop": 1000, "targets": []},
    {"direction": "long", "entry": "950", "stop": -1, "targets": []},
    {"direction": "long", "entry": [950], "stop": 920, "targets": [1050]},
    {"direction": "long", "entry": [950, 960, 970], "stop": 920, "targets": [1050]},
    {"direction": "long", "entry": [0, 970], "stop": -10, "targets": [1050]},
    {"direction": "short", "entry": [0, 10], "stop": 20, "targets": []},
    {"direction": "long", "entry": [-20, -10], "stop": -30, "targets": [10]},
])
def test_g1_11_entry_must_be_len2_list_or_tuple_of_positive_numbers(bad_plan):
    with pytest.raises(ValueError):
        wp._parse_one("2330", bad_plan)

    # 長度 2 的 tuple 且皆為正數則合法
    ok_tuple = wp._parse_one("2330", {**_VALID_LONG, "entry": (950, 970)})
    assert (ok_tuple.entry_low, ok_tuple.entry_high) == (950.0, 970.0)


def test_g1_11_shared_plan_key_get_plan_alias_and_no_double_alert(tmp_path, monkeypatch):
    assert watcher._plan_key is wp.plan_key
    monkeypatch.setattr(wp, "_cache", {"path": None, "mtime": None, "plans": {}, "errors": []})

    # 別名寫入後，以標準代號或別名呼叫 get_plan 皆可查到
    f_alias = tmp_path / "alias_plan.json"
    f_alias.write_text(json.dumps({"2330.TW": _VALID_LONG}), encoding="utf-8")
    p_std = wp.get_plan("2330", str(f_alias))
    p_ali = wp.get_plan("2330.TW", str(f_alias))
    assert p_std is not None and p_std == p_ali and p_std.symbol == "2330"

    # 同檔同時寫 "2330" 與 "2330.TW"：只取一筆並回報錯誤
    f_dup = tmp_path / "dup_plan.json"
    f_dup.write_text(json.dumps({
        "2330": _VALID_LONG,
        "2330.TW": {**_VALID_LONG, "stop": 915},
    }), encoding="utf-8")
    plans, errors = wp.load_plans(str(f_dup))
    assert list(plans.keys()) == ["2330"]
    assert plans["2330"].stop == pytest.approx(920.0)
    assert len(errors) == 1 and "2330.TW" in errors[0]

    # 即使直接傳未去重 dict 進 watcher._background_events，同一標的也不可雙響
    quoted = []
    monkeypatch.setattr(watcher, "fetch_quote_meta", lambda *a, **k: {})
    monkeypatch.setattr(
        watcher, "fetch_live_quote",
        lambda sym: (quoted.append(sym), {"price": 900.0})[1],
    )
    mon = watcher.UniversalMonitor({"kind": "us_stock", "display": "QQQ", "yahoo": "QQQ", "is_btc": False})
    p1 = wp._parse_one("2330", _VALID_LONG)
    p2 = wp._parse_one("2330.TW", {**_VALID_LONG, "stop": 915})
    evs = mon._background_events("QQQ", {"2330": p1, "2330.TW": p2})
    assert len(quoted) == 1
    assert len(evs) == 1


# ── G1-12：defense_config_check 先驗 schema 非 0 結束、空階梯不崩、不印價格數字 ──

_EXAMPLE_PY = """\
ALERT_PRICE_LOW = 70000
LIQ_BASE = 50000
DEFENSE_LADDER = [
    (65000, 'act', 0.1, 45000, 'note'),
]
DEFENSE_DECISION_CARD = ['1', '2', '3', '4', '5', '6']
D3_GRID_LIQ_PRICE = None
"""


def test_g1_12_non_push_validates_schema_before_fingerprint_and_exits_nonzero(
    tmp_path, monkeypatch, capsys
):
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (tmp_path / "config_private.py.example").write_text(_EXAMPLE_PY, encoding="utf-8")
    monkeypatch.setattr(dcc, "__file__", str(scripts_dir / "defense_config_check.py"))
    monkeypatch.setattr(sys, "argv", ["defense_config_check.py"])
    monkeypatch.delenv("DEFENSE_CONFIG_JSON", raising=False)

    # 若非 push 模式仍先呼叫 defense_fingerprint，這裡會直接炸 AssertionError
    def _must_not_run():
        raise AssertionError("schema 檢查失敗時不應呼叫 defense_fingerprint")

    monkeypatch.setattr(dcc, "defense_fingerprint", _must_not_run)

    # (1) config_private.py 不存在 → 印出診斷並以非 0 結束
    with pytest.raises(SystemExit) as ei:
        dcc.main()
    assert ei.value.code != 0
    out_missing_file = capsys.readouterr().out
    assert "config_private.py 不存在" in out_missing_file

    # (2) config_private.py 缺必要常數 → 印出缺鍵診斷並以非 0 結束
    (tmp_path / "config_private.py").write_text("ALERT_PRICE_LOW = 70000\n", encoding="utf-8")
    with pytest.raises(SystemExit) as ei2:
        dcc.main()
    assert ei2.value.code != 0
    out_missing_key = capsys.readouterr().out
    assert "缺 example 有的鍵" in out_missing_key
    assert "70000" not in out_missing_key


def test_g1_12_empty_ladder_row_no_index_error_and_output_hides_defense_prices(
    tmp_path, monkeypatch, capsys
):
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (tmp_path / "config_private.py.example").write_text(_EXAMPLE_PY, encoding="utf-8")
    monkeypatch.setattr(dcc, "__file__", str(scripts_dir / "defense_config_check.py"))
    monkeypatch.setattr(sys, "argv", ["defense_config_check.py"])
    monkeypatch.delenv("DEFENSE_CONFIG_JSON", raising=False)
    monkeypatch.setattr(dcc, "defense_fingerprint", lambda: "deadbeef01234567")

    # (1) 空階梯列 [()] 不可拋 IndexError
    (tmp_path / "config_private.py").write_text(
        "ALERT_PRICE_LOW = 68912\n"
        "LIQ_BASE = 54321\n"
        "DEFENSE_LADDER = [()]\n"
        "DEFENSE_DECISION_CARD = ['1', '2', '3', '4', '5', '6']\n"
        "D3_GRID_LIQ_PRICE = None\n",
        encoding="utf-8",
    )
    problems_empty = dcc.validate_local_schema()
    assert any("每列應 5 欄" in p for p in problems_empty)

    # (2) 價位順序錯誤與緩衝不足 20% 時，診斷與主程式輸出皆不可洩漏私密防守價格數字
    (tmp_path / "config_private.py").write_text(
        "ALERT_PRICE_LOW = 58765\n"
        "LIQ_BASE = 54321\n"
        "DEFENSE_LADDER = [(53210, 'act', 0.1, 49876, 'note')]\n"
        "DEFENSE_DECISION_CARD = ['1', '2', '3', '4', '5', '6']\n"
        "D3_GRID_LIQ_PRICE = None\n",
        encoding="utf-8",
    )
    with pytest.raises(SystemExit) as ei:
        dcc.main()
    assert ei.value.code != 0
    out = capsys.readouterr().out
    assert "LIQ_BASE" in out and "不足 20%" in out
    for secret_num in ("58765", "54321", "53210", "49876"):
        assert secret_num not in out
