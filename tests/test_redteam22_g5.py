"""紅隊其餘 22 條 G5：審查後補的行為測試（標籤隔離、等距母體冷卻、公布延遲、尾端遮罩）。全部離線。"""
import json
import os
import sqlite3
import sys

import numpy as np
import pandas as pd
import pytest

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (_ROOT, os.path.join(_ROOT, "scripts")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

KW = dict(fwd_days=10, vol_win=20, vol_minp=10, swing_w=3, min_triggers=1)
SPLIT = pd.Timestamp("2024-01-01")


def _panel(after=1.0, stocks=("1101", "2330"), n=420):
    """兩檔隨機走勢，切點前約 300 個工作日；after≠1 時只改切點之後的價格。"""
    out = []
    for j, sid in enumerate(stocks):
        rng = np.random.default_rng(j)
        d = pd.bdate_range("2022-11-07", periods=n)
        p = 100 * np.exp(np.cumsum(rng.normal(0, 0.02, n)))
        p = np.where(d >= SPLIT, p * after, p)
        x = pd.DataFrame({"Date": d, "Stock_ID": sid, "price": p, "Close": p, "Adj_Close": p,
                          "High": p * 1.01, "Low": p * 0.99, "Volume": rng.integers(100, 900, n).astype(float)})
        x["fwd_ret"] = x["price"].shift(-10) / x["price"] - 1
        x["feat"] = rng.normal(size=n)
        x["volpct5"] = x["feat"].rank(pct=True)
        out.append(x)
    return pd.concat(out, ignore_index=True)


# ── 標籤隔離：train 的標籤不得用到切點之後的價格 ────────────────────────
def test_split_drops_rows_whose_label_crosses_the_cut():
    import tw_dim_backtest as t
    df = pd.DataFrame({"Date": list(pd.date_range("2023-12-27", periods=8)) * 2,     # 27～31、1/1～1/3
                       "Stock_ID": ["A"] * 8 + ["B"] * 8})
    df["label_end"] = t.label_end_dates(df, fwd_days=2)
    s = t.split_time_periods(df)
    # 往後 2 天：12/29 用到 12/31 可留，12/30 用到 1/1 要剔除；兩檔各 3 列
    assert s["train"].groupby("Stock_ID")["Date"].max().tolist() == [pd.Timestamp("2023-12-29")] * 2
    assert len(s["train"]) == 6 and len(s["select"]) == 6
    with pytest.raises(KeyError):
        t.split_time_periods(df.drop(columns="label_end"))                # 忘了算就報錯，不默默放行


def _evaluate(name, after):
    if name == "us":
        import us_universal_backtest as u
        parts = []
        for tk, g in _panel(after).groupby("Stock_ID"):
            o = pd.DataFrame({"open": g["price"], "high": g["High"], "low": g["Low"], "close": g["price"],
                              "volume": g["Volume"]}).set_index(pd.DatetimeIndex(g["Date"]))
            parts.append(u._build_us_features(o, tk, fwd_days=10, vol_win=20, vol_minp=10, swing_w=3))
        ev = u.evaluate_us_df(pd.concat(parts), sample_every=5, min_triggers=1)
        tr = ev["splits_high"]["train"]
        return ev["causal"]["train"], tr[["technical", "vol_price", "structure", "real"]].to_csv()
    df = _panel(after)
    if name == "universal":
        import tw_universal_backtest as m
        ev = m.evaluate_universal_df(df.drop(columns="fwd_ret"), struct_every=5, **KW)
    elif name == "swing":
        import tw_swing_backtest as m
        ev = m.evaluate_swing_backtest(df, dims=[("f", "feat", True, False)], **KW)
    elif name == "variant":
        import tw_variant_backtest as m
        ev = m.evaluate_variants(df, variants=[("g", "f", "feat", True, False, "")], **KW)
    else:
        import tw_volwindow_calib as m
        ev = m.evaluate_volwindows(df, windows=(5,), **KW)
    return (ev["causal"]["train"], ev["swing_diag"]["train"]), ev["splits"]["train"][["real_low", "real_high"]].to_csv()


@pytest.mark.parametrize("name", ["universal", "swing", "variant", "volwindow", "us"])
def test_train_result_ignores_prices_after_the_cut(name):
    (m0, y0), (m1, y1) = _evaluate(name, 1.0), _evaluate(name, 3.0)       # 切點後整段漲成三倍
    assert y0.count("1.0") > 20                                           # 不是空集合
    assert y0 == y1
    assert repr(m0) == repr(m1)


# ── structure 只用等距決策點、冷卻期是 20 個交易日 ──────────────────────
def test_struct_uses_grid_rows_only_and_cools_down_twenty_days(monkeypatch):
    import tw_universal_backtest as u
    monkeypatch.setattr(u, "score_structure_top", lambda w: {"score": 10})
    monkeypatch.setattr(u, "score_structure_bottom", lambda w: {"score": 10})
    df = _panel(stocks=("1101",)).iloc[:108].drop(columns="fwd_ret")
    r = u.evaluate_universal_df(df, struct_every=5, fwd_days=2, vol_win=3, vol_minp=3, swing_w=3, min_triggers=1)
    d = r["data"]
    assert (d.loc[d["struct_top"].notna(), "g_pos"] % 5 == 0).all()
    assert (d.loc[d["swing_struct_top"].notna(), "g_pos"] % 5 != 0).any()  # 診斷欄才有挑過的 swing 點
    # 波動暖機 3 天 → 等距點 5、10…105 共 21 個；每 20 天最多一次：5、25、45、65、85、105
    lift = r["causal"]["train"]["struct_top"]["lift"]
    assert lift["n_base"] == 21 and lift["n_trig"] == 6


# ── 公布延遲：法人與融資隔天才看得到、集保 7 天後且不超過 34 天 ─────────
def test_variant_chip_columns_lag_one_day():
    import tw_variant_backtest as v
    n = 90
    rng = np.random.default_rng(1)
    df = pd.DataFrame({"Date": pd.bdate_range("2023-01-02", periods=n), "Stock_ID": "1101", "price": 10.0 + rng.random(n)})
    for c in ("Volume", "Margin_Balance", "Short_Balance"):
        df[c] = rng.integers(100, 900, n).astype(float)
    for c in ("Total_Inst_BuySell", "Foreign_BuySell", "Trust_BuySell"):
        df[c] = rng.integers(-50, -1, n).astype(float)
    df["major_pct"], df["retail_pct"] = 50.0, 40.0
    alt = df.copy()
    k = 80
    for c in ("Total_Inst_BuySell", "Foreign_BuySell", "Trust_BuySell"):
        alt.loc[k, c] = 5000.0
    alt.loc[k, "Margin_Balance"], alt.loc[k, "Short_Balance"] = 9999.0, 7.0
    a, b = v.build_variants(df), v.build_variants(alt)
    cols = v._NEXT_DAY_COLS
    pd.testing.assert_frame_equal(a.loc[:k, cols], b.loc[:k, cols])       # 當天看不到
    assert (a.loc[k + 1, cols] != b.loc[k + 1, cols]).all()               # 隔天全部看得到
    assert a.loc[k, "vol_ratio"] == pytest.approx(df["Volume"][k] / df["Volume"][k - 19:k + 1].mean())


@pytest.mark.parametrize("name", ["tw_calib_extract", "tw_variant_extract"])
def test_extract_tdcc_visible_between_7_and_34_days(name):
    m = __import__(name)
    n = 45
    dq = pd.DataFrame({"Date": pd.date_range("2026-03-06", periods=n).strftime("%Y-%m-%d"), "Stock_ID": "1101"})
    for c in ("Open", "High", "Low", "Close", "Adj_Close", "Volume", "PE", "PB", "Foreign_BuySell", "Trust_BuySell",
              "Dealer_BuySell", "Total_Inst_BuySell", "Margin_Balance", "Short_Balance"):
        dq[c] = 10.0
    td = pd.DataFrame({"tdcc_date": ["20260306"], "Stock_ID": ["1101"]})
    for c in ("major_pct", "mid_pct", "retail_pct", "major_lots", "mid_lots", "retail_lots"):
        td[c] = 50.0
    out = (m.build_features if name == "tw_calib_extract" else m.build)(dq, td)
    assert np.flatnonzero(out["major_pct"].notna()).tolist() == list(range(7, 35))
    import tw_dim_backtest as t
    assert t.warn_stale_panel(out) is False
    assert t.warn_stale_panel(out.drop(columns="tdcc_lag_days")) is True


def test_tdcc_retest_uses_same_visibility_and_seals_holdout(monkeypatch, tmp_path, capsys):
    import tw_tdcc_retest as r
    day = pd.DataFrame({"Date": pd.date_range("2026-03-06", periods=45), "Stock_ID": "1101"})
    wk = pd.DataFrame({"Stock_ID": ["1101"], "tdcc_date": pd.to_datetime(["2026-03-06"]),
                       "major_pct": [50.0], "major_delta": [1.0], "consec_up": [1]})
    assert np.flatnonzero(r.attach_weekly(day, wk)["major_delta"].notna()).tolist() == list(range(7, 35))
    _assert_sealed(r, monkeypatch, tmp_path, capsys, lambda: monkeypatch.setattr(r, "load_tdcc_weekly", lambda: wk))


def test_label_sweep_seals_holdout(monkeypatch, tmp_path, capsys):
    import tw_label_sweep as r
    monkeypatch.setattr(r, "build_variants", lambda d: d.assign(**{
        c: d["price"] for c in ("fin_chg_pct", "vol_pctile", "vol_ratio", "short_margin", "volat_pctile")}))
    _assert_sealed(r, monkeypatch, tmp_path, capsys, lambda: None)


def _assert_sealed(mod, monkeypatch, tmp_path, capsys, setup):
    for n in (800, 560):                      # 560＝資料只到 2027-02，90 日標籤還沒走完、30／60 日已經有值
        _run_sealed(mod, monkeypatch, tmp_path, capsys, setup, n)


def test_bench_load_stock_tdcc_visibility(tmp_path):
    import tests.radar_bench_tw as b
    n = b.WARMUP + 320
    d = pd.date_range("2025-01-01", periods=n)
    q = pd.DataFrame({"Date": d.strftime("%Y-%m-%d"), "Stock_ID": "1101"})
    p = 100 + np.sin(np.arange(n))
    for c in ("Open", "High", "Low", "Close", "Volume", "PE", "PB", "Margin_Balance", "Total_Inst_BuySell"):
        q[c] = p
    con = sqlite3.connect(tmp_path / "t.db")
    q.to_sql("daily_quotes", con, index=False)
    pd.DataFrame({"Date": [d[300].strftime("%Y%m%d")], "Stock_ID": "1101", "major_pct": 50.0,
                  "retail_pct": 40.0}).to_sql("tdcc_holding", con, index=False)
    tdcc = b.load_stock(con, "1101")[-1]
    con.close()
    seen = tdcc.index[tdcc["major_pct"].notna()]
    assert (seen[0], seen[-1], len(seen)) == (d[307], d[334], 28)


def test_cycle_score_keeps_warmup_history():
    import tests.cycle_dim_integration as c
    close = _saw(3000)["close"]
    top = pd.Series(0.0, index=close.index[1500:])
    new = c.evaluate("1101", close, top)[5]
    want = c.cycle_series(close).reindex(top.index).fillna(0).round().clip(0, 100)
    assert (new == want).all() and new.iloc[:300].abs().sum() > 0


def _run_sealed(mod, monkeypatch, tmp_path, capsys, setup, n):
    """整支跑兩次：2027 年起的價格改成三倍，印出來的東西必須一字不變。"""
    setup()
    f = tmp_path / "p.parquet"
    f.write_bytes(b"x")
    monkeypatch.setattr(mod, "_PANEL", str(f))
    outs = []
    for k in (1.0, 3.0):
        parts = []
        for j in range(40):
            rng = np.random.default_rng(j)
            d = pd.bdate_range("2025-01-01", periods=n)
            p = 100 * np.exp(np.cumsum(rng.normal(0, 0.03, n))) * np.where(d >= pd.Timestamp("2027-01-01"), k, 1.0)
            parts.append(pd.DataFrame({"Date": d, "Stock_ID": f"{1101 + j}", "price": p, "PE": p, "PB": p}))
        df = pd.concat(parts, ignore_index=True)
        df["fwd_ret"] = df.groupby("Stock_ID")["price"].shift(-60) / df["price"] - 1
        monkeypatch.setattr(mod.pd, "read_parquet", lambda *_a, _d=df: _d.copy())
        mod.main()
        outs.append(capsys.readouterr().out)
    assert outs[0] == outs[1] and "swing low 0" not in outs[0]


def test_position_calib_ignores_stale_tdcc():
    import tw_position_calib as c
    df = pd.DataFrame({"PE": 10.0}, index=pd.date_range("2026-03-06", periods=45))
    d = c._attach_tdcc(df, pd.DataFrame({"Date": ["20260306"], "major_pct": [50.0], "retail_pct": [42.0]}))
    assert np.flatnonzero(d["major_pct"].notna()).tolist() == list(range(7, 35))


# ── 尾端標不出事件的日子不得算誤報、不得當負樣本 ────────────────────────
def test_tail_triggers_are_unknown_not_false_alarms():
    from tests.radar_eval_standard import eval_valid_mask, threshold_metrics
    n = 200
    s = np.zeros(n)
    s[[50, 120]] = 90.0                       # 事件只標得到 139；第 120 天要看到 150 才知道對不對
    vm = eval_valid_mask(n, horizon=60)
    assert np.flatnonzero(vm).tolist() == list(range(110))
    row = threshold_metrics(s, [60, 130], True, [50], valid_mask=vm)[0]
    assert row[1] == 1 and row[2] == 1.0 and row[4] == 1.0 and row[7] == 1   # 130 的預警窗被截，不進 recall 分母


# ── C1-9 底側兩個較嚴的抓到率（手算案例：finance-calc-reviewer 事前推導）──
@pytest.mark.parametrize("ev, fire, main, near, once", [
    ([100, 120], [95], (2, 2), 1, 1),                                    # 兩底距 20 日、只響一次
    ([100, 120], [95, 97], (2, 2), 1, 1),                                # 閃爍斷一天仍是同一次
    ([100, 120], [95, 102], (2, 2), 1, 1),                               # 相隔 7 天＝同一次（102 剛好在第一底窗內）
    ([100, 120], [95, 103], (2, 2), 1, 2),                               # 相隔 8 天＝兩次
    ([100, 120, 200], [70, 92, 93, 107, 127, 208], (2, 3), 2, 2),        # 窗緣：208 超出 200＋7
    ([100, 140], list(range(90, 136)), (2, 2), 2, 1),                    # 一次長訊號蓋兩底
    ([100, 140], [95, 130], (2, 2), 1, 2),
    ([100, 120], [], (0, 2), 0, 0),
    ([], [95], (0, 0), 0, 0),
])
def test_strict_recalls_hand_cases(ev, fire, main, near, once):
    from tests.radar_eval_standard import format_threshold_rows
    s = np.zeros(300)
    s[fire] = 100.0
    vm = np.ones(300, bool)
    r = format_threshold_rows(s, ev, False, [50], valid_mask=vm)["rows"][0]
    assert (r["caught"], r["n_events"]) == main
    assert (r["caught_near"], r["caught_once"]) == (near, once)
    if fire and ev:
        assert r["recall_near"] == round(near / len(ev), 4) and r["recall_once"] == round(once / len(ev), 4)
    else:
        assert r["recall"] is r["recall_near"] is r["recall_once"] is None
    top = format_threshold_rows(s, ev, True, [50], valid_mask=vm)["rows"][0]
    assert top["recall_near"] is top["recall_once"] is None              # 頂側不適用


def test_strict_recalls_respect_mask(capsys):
    from tests.radar_eval_standard import print_threshold_table
    s = np.zeros(300)
    s[[99, 212]] = 100.0
    r = print_threshold_table("底", s, [100, 205, 215], False, [50], valid_mask=np.arange(300) < 210)["rows"][0]
    assert (r["caught"], r["caught_near"], r["caught_once"], r["n_events"]) == (1, 1, 1, 2)
    out = capsys.readouterr().out
    assert "前7日抓到" in out and "一次一底" in out


def test_ladder_negatives_have_full_forward_window():
    from tests.ladder_redesign_calib import split_swings_and_negatives
    n = 400
    x = np.ones(n)
    sp = split_swings_and_negatives(x, x, x, pd.date_range("2023-06-15", periods=n).values, train_end="2024-01-01",
                                    swings_fn=lambda a, c, k, top: list(range(20, 60, 2)), order=10)
    assert sp["split"] == 200
    for k in ("ntp_tr", "nbt_tr"):
        assert len(sp[k]) == 51 and max(sp[k]) == 139        # 最後一個頂 58，隔 30 天以上＝89～139 共 51 天，全抽
    for k in ("ntp_ho", "nbt_ho"):
        assert max(sp[k]) == 339


def test_ladder_train_side_ignores_holdout_prices():
    from tests.ladder_redesign_calib import split_swings_and_negatives
    c = _saw(900)["close"].to_numpy()
    d = pd.date_range("2022-05-16", periods=900).values                  # 第 595 天＝2024-01-01
    c2 = np.where(np.arange(900) >= 595, c * 3, c)
    a, b = (split_swings_and_negatives(x, x, x, d) for x in (c, c2))
    assert a["split"] == 595 and a["tops_tr"] and a["ntp_tr"] and a["nbt_tr"]
    assert all(a[k] == b[k] for k in ("tops_tr", "bots_tr", "ntp_tr", "nbt_tr"))


def test_sensitivity_restores_the_same_reliability_object(monkeypatch):
    import core.bottom_floors as bf
    import tests.bottom_reliability_sensitivity as b
    before = bf._RELIABILITY
    monkeypatch.setattr(b, "_ensemble", lambda *a, **k: (None, None, None, None))
    b.evaluate_snapshot_sensitivity(1.0, None)
    assert bf._RELIABILITY is before


# ── 三支台股腳本整支跑一次（假資料）：尾端 90 天的觸發不得出現在結果裡 ──
def _saw(n=1500, half=75):
    """每 150 天一個尖頂、跌幅約 36% 的鋸齒走勢。"""
    step = np.where((np.arange(n) // half) % 2 == 0, 0.006, -0.006) + 0.0005 * (-1.0) ** np.arange(n)
    c = 100 * np.exp(np.cumsum(step))
    return pd.DataFrame({"close": c}, index=pd.bdate_range("2018-01-01", periods=n))


@pytest.fixture
def fake_tw(monkeypatch, tmp_path):
    import tests.radar_bench_tw as b
    db = tmp_path / "x.db"
    sqlite3.connect(db).close()
    df = _saw()
    sc = pd.DataFrame({"top": 0.0, "low": 0.0}, index=df.index[250:])
    sc.iloc[-90:] = 90.0                                                 # 只有尾端 90 天亮燈
    monkeypatch.setattr(b, "TW_DB", str(db))
    monkeypatch.setattr(b, "DEFAULT_STOCKS", ["1101", "2330"])
    monkeypatch.setattr(b, "load_stock", lambda con, sid: (df, None, None, None, None, None))
    monkeypatch.setattr(b, "replay", lambda *a: sc)
    return b, db, df, sc


def test_bench_tw_masks_tail(fake_tw, monkeypatch, tmp_path):
    b, _, df, sc = fake_tw
    out = tmp_path / "o.json"
    monkeypatch.setattr(sys, "argv", ["x", "--json", str(out)])
    b.main()
    r = json.loads(out.read_text(encoding="utf-8"))
    from tests.radar_eval_standard import eval_valid_mask, realized_sigma_h
    want = int(eval_valid_mask(len(sc), realized_sigma_h(df["close"]).reindex(sc.index).values).sum())
    assert r["1101"]["top"]["n_days"] == want > 1000 and r["1101"]["top"]["n_events"] >= 4
    assert r["1101"]["top"]["auc"] == 0.5                                # 有效期內全是 0 分
    assert all(x["n_fire"] == 0 for x in r["_merged_top"]["rows"])


def test_cycle_integration_masks_tail(fake_tw, capsys, monkeypatch):
    import tests.cycle_dim_integration as c
    _, _, df, sc = fake_tw
    monkeypatch.setattr(c, "cycle_series", lambda close: pd.Series(0.0, index=close.index))
    r = c.run_market("假資料", {"1101": (df["close"], sc["top"])}, [30, 65])
    assert r["auc_old"] == r["auc_new"] == 0.5
    rows = [x.split() for x in capsys.readouterr().out.splitlines() if x.split()[:1] in (["30"], ["65"])]
    from tests.radar_eval_standard import eval_valid_mask, realized_sigma_h
    want = eval_valid_mask(len(sc), realized_sigma_h(df["close"]).reindex(sc.index).values)
    got = c.evaluate("1101", df["close"], sc["top"])[-1]
    assert (got == want).all() and want.sum() > 1000                     # 暖機歷史沒被丟掉
    assert len(rows) == 2 and all(x[1] == "0" for x in rows)             # 舊分數觸發日數


def test_low_dim_audit_masks_tail(fake_tw, capsys, monkeypatch):
    import tests.tw_low_dim_audit as a
    b, db, df, sc = fake_tw
    d = pd.DataFrame(0.0, index=sc.index, columns=["total", *a.WEIGHTS_LOW_TW])
    d.iloc[-90:] = 90.0
    for k in ("TW_DB", "DEFAULT_STOCKS", "load_stock"):
        monkeypatch.setattr(a, k, getattr(b, k))
    monkeypatch.setattr(a, "replay_dims", lambda *x: d)
    a.main()
    line = next(x for x in capsys.readouterr().out.splitlines() if x.startswith("總分"))
    assert line.split()[-1] == "0.500"
