# -*- coding: utf-8 -*-
"""2026-12-24 紅隊修正的回歸測試（C2-2、C2-10、C3-06、C5-2、C5-4、C5-7、C5-9）。

全部離線：網路函式一律 monkeypatch。每一條都是「舊程式會錯」的情境。
"""
import datetime as dt
import itertools
import types

import numpy as np
import pandas as pd
import pytest


def _resp(payload, code=200):
    return types.SimpleNamespace(status_code=code, json=lambda: payload)


# ── C5-2 未收完的 15 分 K 不寫進 DB ────────────────────────────────────
def test_collect_year_stops_at_last_closed_bar(monkeypatch):
    import collector.btc_price_collector as c
    now = dt.datetime.now(dt.timezone.utc)
    ends = []
    monkeypatch.setattr(c, "get_last_open_time", lambda y: None)
    monkeypatch.setattr(c, "get_row_count", lambda y: 0)
    monkeypatch.setattr(c, "_binance_klines", lambda s, e: ends.append(e) or [])
    c.collect_year(now.year)
    assert ends and all(e % c.INTERVAL_MS == 0 for e in ends)
    assert ends[0] <= now.timestamp() * 1000 + c.INTERVAL_MS


# ── C5-4 總 OI 缺一邊就是 None ─────────────────────────────────────────
@pytest.mark.parametrize("u_code,c_code,want", [(200, 200, 110.0), (200, 451, None), (451, 200, None)])
def test_total_oi_needs_both_sides(monkeypatch, u_code, c_code, want):
    import service.market_snapshot as ms

    def get(url, **k):
        return _resp({"openInterest": "100"}, u_code) if "fapi" in url else _resp({"openInterest": "10000"}, c_code)
    monkeypatch.setattr(ms, "safe_get", get)
    r = ms.fetch_total_oi(price=100000.0)
    assert r["oi_btc"] == want and (r["oi_usd"] is None) == (want is None)


def test_backfill_skips_days_without_coin_side(monkeypatch):
    import service.market_snapshot as ms
    today = dt.datetime.now(dt.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    ts = [int((today - dt.timedelta(days=d)).timestamp() * 1000) for d in (3, 2)]
    saved = {}
    monkeypatch.setattr(ms, "_load", lambda: {})
    monkeypatch.setattr(ms, "_save", saved.update)
    monkeypatch.setattr(ms, "safe_get", lambda url, **k: _resp(
        [{"timestamp": t, "sumOpenInterest": "100"} for t in ts] if "fapi" in url
        else [{"timestamp": ts[0], "sumOpenInterestValue": "10"}]))
    assert ms.backfill_oi_history(30) == 1
    assert [v["oi_btc"] for v in saved.values()] == [110.0]


# ── C5-4／C5-9 即時面板 ────────────────────────────────────────────────
def _realtime(monkeypatch, coin_code=200, binance_price=True):
    import service.realtime as rt
    monkeypatch.setattr(rt, "st", types.SimpleNamespace(session_state={}))

    def get(url, **k):
        if "fapi.binance.com/fapi/v1/openInterest" in url:
            return _resp({"openInterest": "100"})
        if "dapi.binance.com" in url:
            return _resp({"openInterest": "10000"}, coin_code)
        if "stablecoins.llama.fi" in url:
            return _resp({"peggedAssets": [
                {"symbol": "USDT", "circulating": {"peggedUSD": 100e9}},
                {"symbol": "USDe", "circulating": {"peggedUSD": 7e9}},
                {"symbol": "EURC", "circulating": {"peggedEUR": 5e9}},
                {"symbol": "X", "circulating": None}, {"symbol": "Y"}]})
        if "kraken" in url:
            return _resp({"error": [], "result": {"XXBTZUSD": {"c": ["100000.0"], "o": "100000.0", "v": ["1", "1"],
                                                              "h": ["1", "1"], "l": ["1", "1"], "p": ["1", "1"]}}})
        if binance_price and "api.binance.com" in url:
            return _resp({"price": "100000", "lastPrice": "100000", "priceChangePercent": "0"})
        return _resp({}, 451)
    monkeypatch.setattr(rt, "safe_get", get)
    if hasattr(rt, "ccxt"):
        monkeypatch.setattr(rt, "ccxt", None)
    f = rt.fetch_realtime_data
    return getattr(f, "__wrapped__", f)()


def test_realtime_stablecoins_use_all_usd_pegged(monkeypatch):
    assert _realtime(monkeypatch).stablecoin_mcap == pytest.approx(107.0)


def test_realtime_oi_none_when_coin_side_missing(monkeypatch):
    d = _realtime(monkeypatch, coin_code=451)
    assert d.open_interest is None and d.open_interest_usd is None


def test_realtime_oi_uses_backup_price(monkeypatch):
    # 幣安現價抓不到、由備援補上時，幣本位仍要換算進去（舊版只剩 U 本位 100）
    d = _realtime(monkeypatch, binance_price=False)
    assert d.price and d.open_interest == pytest.approx(100 + 10000 * 100 / d.price)


# ── C5-7 短窗備援 ──────────────────────────────────────────────────────
def _aux(monkeypatch, cached, fetched):
    import service.onchain as oc
    one = pd.DataFrame({"x": [1.0]}, index=[pd.Timestamp("2026-01-01")])
    saved = []
    monkeypatch.setattr(oc.data_manager, "load_all_historical_data", lambda: (one, one, cached.copy()))
    monkeypatch.setattr(oc.data_manager, "_df_to_sqlite", lambda df, name: saved.append(len(df)))

    async def binance():
        return pd.DataFrame()

    async def backup():
        return fetched.copy()
    monkeypatch.setattr(oc, "_fetch_binance_funding_rate_async", binance)
    monkeypatch.setattr(oc, "_fetch_fallback_funding_rate_async", backup)
    oc.fetch_aux_history.clear()
    out = oc.fetch_aux_history()[2]
    oc.fetch_aux_history.clear()
    return out, saved


def test_backup_only_funding_is_not_persisted_as_history(monkeypatch):
    now = pd.Timestamp.now(tz="UTC").floor("s")
    short = pd.DataFrame({"fundingRate": 0.01}, index=pd.date_range(end=now, periods=200, freq="8h"))
    out, saved = _aux(monkeypatch, pd.DataFrame(), short)
    assert len(out) == 200 and saved == []            # 這次照用，但不存成全史


def test_backup_only_does_not_overwrite_binance_values(monkeypatch):
    now = pd.Timestamp.now(tz="UTC").tz_localize(None).floor("s")
    cached = pd.DataFrame({"fundingRate": [1.0, 2.0]}, index=[now - pd.Timedelta(hours=32), now - pd.Timedelta(hours=24)])
    backup = pd.DataFrame({"fundingRate": [9.0, 3.0]},
                          index=pd.DatetimeIndex([now - pd.Timedelta(hours=24), now]).tz_localize("UTC"))
    out, saved = _aux(monkeypatch, cached, backup)
    assert out["fundingRate"].tolist() == [1.0, 2.0, 3.0] and saved == [3]


# ── C2-2 長假與上櫃出表時間差 ──────────────────────────────────────────
def _market(monkeypatch, twse_days, tpex_days, listed=(), otc=(), offline=False):
    import service.tw_chip as tc
    tc._cache.clear()
    calls = []

    def fetch(endpoint, params, key_idx=0, base=tc._TWSE):
        d = params["date"].replace("/", "")
        d = d if len(d) == 8 else str(int(d[:-4]) + 1911) + d[-4:]
        calls.append((endpoint, d))
        if offline:
            return {}
        tc._cache[(base, endpoint, params["date"])] = (tc.time.time(), {})
        days, syms = (twse_days, listed) if base == tc._TWSE else (tpex_days, otc)
        return {s: ["1"] * 24 for s in ("0000", *syms)} if d in days else {}
    monkeypatch.setattr(tc, "_fetch_market_file", fetch)
    monkeypatch.setattr(tc, "get_tdcc", lambda s: None)
    return tc, calls


def test_first_day_after_long_holiday_finds_last_session(monkeypatch):
    # 2/11 封關、2/23 開紅盤當天盤中：往前 12 天才有資料
    tc, _ = _market(monkeypatch, {"20260211"}, set(), listed=("2330",))
    b = tc.get_chip_bundle("2330", "20260223")
    assert b["as_of"] == "20260211" and b["margin"] and b["institutional"] and b["valuation"]


def test_otc_waits_for_tpex(monkeypatch):
    # TWSE 今天已出、TPEx 還沒 → 三檔一起用前一個交易日
    tc, _ = _market(monkeypatch, {"20261229", "20261230"}, {"20261229"}, otc=("6488",))
    b = tc.get_chip_bundle("6488", "20261230")
    assert b["as_of"] == "20261229" and all(b[k] for k in ("margin", "institutional", "valuation"))


def test_otc_missing_from_published_file_is_not_moved_back(monkeypatch):
    # 櫃買三檔都出了，只是這檔當天沒有法人進出、不在法人表 → 用當天，不可退到前一天的舊值
    tc, _ = _market(monkeypatch, {"20261229", "20261230"}, {"20261229", "20261230"}, otc=("1240",))
    real = tc.get_institutional
    monkeypatch.setattr(tc, "get_institutional", lambda s, d: None if d == "20261230" else real(s, d))
    b = tc.get_chip_bundle("1240", "20261230")
    assert b["as_of"] == "20261230" and b["institutional"] is None and b["margin"]


def test_second_file_offline_also_gives_up(monkeypatch):
    tc, calls = _market(monkeypatch, set(), set())
    # 第一檔抓得到（會進快取）、第二檔連不上：只看第一檔的快取就會以為沒斷線，15 天全試完

    def fetch(ep, p, *a, **k):
        calls.append((ep, p["date"]))
        if "BWIBBU" not in ep:
            return {}
        tc._cache[(tc._TWSE, ep, p["date"])] = (tc.time.time(), {"x": []})
        return {"x": []}
    monkeypatch.setattr(tc, "_fetch_market_file", fetch)
    assert tc._latest_published(dt.date(2026, 12, 30), 15) is None
    assert len({d for _, d in calls}) == tc._PROBE_MAX_FAILS


def test_radar_backtest_script_dims_match_scores():
    # 腳本自己寫死維度清單；少改一處會 KeyError（要連網才跑得到，這裡只對清單）
    import ast
    import pathlib
    from core.relative_high import WEIGHTS
    from core.relative_low import WEIGHTS_LOW
    src = (pathlib.Path(__file__).parents[1] / "scripts" / "backtest_radar_at_date.py").read_text(encoding="utf-8")
    dims = [{e.value for e in n.args[4].elts} for n in ast.walk(ast.parse(src))
            if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_print_panel"]
    assert dims == [set(WEIGHTS), set(WEIGHTS_LOW)]


def test_listed_stock_without_margin_is_not_moved_back(monkeypatch):
    tc, _ = _market(monkeypatch, {"20261229", "20261230"}, set(), listed=("2330",))
    monkeypatch.setattr(tc, "get_margin", lambda s, d: None)
    assert tc.get_chip_bundle("2330", "20261230")["as_of"] == "20261230"


def test_offline_gives_up_after_seven_days(monkeypatch):
    tc, calls = _market(monkeypatch, set(), set(), offline=True)
    b = tc.get_chip_bundle("2330", "20261230")
    assert b["as_of"] == "20261230" and b["margin"] is None
    assert len({d for _, d in calls}) == tc._PROBE_MAX_FAILS


# ── C2-10 大盤融資維持率的「近一年」與台股量價維說明 ───────────────────
def test_margin_ratio_percentile_uses_calendar_year(monkeypatch, tmp_path):
    import service.tw_chip as tc
    tc._mmr_cache.clear()
    end = dt.date(2026, 12, 29)
    days = [end - dt.timedelta(days=3 * i) for i in range(1, 300)]      # 每 3 天一筆：252 筆會橫跨兩年
    seed = tmp_path / "seed.csv"
    monkeypatch.setattr(tc, "_load_mmr_history", lambda *a: {d.isoformat(): 150.0 for d in days}, raising=False)
    monkeypatch.setattr(tc, "compute_market_margin_ratio", lambda d: (160.0, 900))
    seed.write_text("date,ratio" + chr(10) + chr(10).join(f"{d.isoformat()},150.0" for d in reversed(days)) + chr(10),
                    encoding="utf-8")
    r = tc.get_market_margin_ratio("20261229", seed_path=str(seed), live_path=str(tmp_path / "live.csv"))
    assert r["n_hist"] == 122                          # 365 天內 121 筆＋當日


def test_tw_vol_price_note_says_backtested():
    from core.relative_high_tw import compute_relative_high_tw
    close = np.linspace(100, 120, 80)
    df = pd.DataFrame({"high": close, "low": close, "close": close, "volume": 1000.0, "RSI_14": 50.0, "MACD": 0.0})
    note = compute_relative_high_tw({"RSI_14": 50.0}, df, chip={})[1]["vol_price"]["note"]
    assert "0.509" in note and "未回測" not in note


# ── C3-06 市場軸防抖：邊界持續震盪時不可每天翻 ─────────────────────────
def _axis_states(monkeypatch, seq):
    """依日期回傳原始狀態（不靠呼叫順序），逐日往後算出每天的生效狀態。"""
    import core.season_forecast as sf
    table = {"bull": (-0.05, True), "mid": (-0.15, False), "bear": (-0.25, False), "deep_bear": (-0.35, False),
             "mid_up": (-0.25, True)}

    def ams(price, df, halving):
        dd, up = table[seq[len(df) - 1]]
        return {"drawdown_from_ath": dd, "is_above_sma200": up}
    monkeypatch.setattr(sf, "analyze_market_state", ams)
    df = pd.DataFrame({"close": 1.0}, index=pd.date_range("2026-01-01", periods=len(seq)))
    return [sf._derive_market_axis(df.iloc[:n], sf.HALVING_DATES[3]) for n in range(1, len(seq) + 1)]


def test_axis_does_not_flip_daily_under_long_dither(monkeypatch):
    seq = ["bear"] * 4 + ["mid", "bear"] * 15
    states = [s for s, _ in _axis_states(monkeypatch, seq)]
    assert set(states[3:]) == {"bear"}                 # 舊版第 20 天起會 mid／bear 每天輪流


def test_axis_matches_full_history_replay(monkeypatch):
    """獨立算法對拍：從第一天一路推到底的狀態機，應與逐日倒推的結果相同（首次連 3 日之後）。"""
    rng = np.random.default_rng(30)
    kinds = ["bull", "mid", "bear", "deep_bear", "mid_up"]
    for _ in range(12):
        seq = list(itertools.chain.from_iterable(
            [kinds[rng.integers(5)]] * int(rng.choice([1, 1, 1, 2, 3, 5])) for _ in range(40)))
        got = [s for s, _ in _axis_states(monkeypatch, seq)]
        raw = ["mid" if k == "mid_up" else k for k in seq]
        state, settled = None, False
        for i, k in enumerate(seq):
            if i >= 2 and raw[i] == raw[i - 1] == raw[i - 2]:
                state, settled = raw[i], True
            elif settled and k in ("bull", "mid_up") and state in ("bear", "deep_bear"):
                state = raw[i]
            if settled:
                assert got[i] == state, (i, seq[max(0, i - 20): i + 1])


def test_axis_trace_is_still_the_last_window(monkeypatch):
    import core.season_forecast as sf
    seq = ["bear"] * 4 + ["mid", "bear"] * 15
    _, trace = _axis_states(monkeypatch, seq)[-1]
    assert trace == seq[-sf._M_WINDOW_DAYS:]


# ── C3-05 礦機效率 2026-12-30 重驗 ─────────────────────────────────────
def test_miner_efficiency_latest_anchor():
    from core.miner_cost import eff_jth
    assert eff_jth(dt.datetime(2026, 12, 30)) == eff_jth(dt.datetime(2027, 6, 1)) == 19.0
    assert eff_jth(dt.datetime(2026, 1, 1)) == 24.0 and eff_jth(dt.datetime(2025, 1, 1)) > 24.0    # 舊日期不變


# ── C2-5 籌碼晚一天時，法人的均量也要停在籌碼那一天 ─────────────────────
def _tw_df(vols):
    idx = pd.date_range("2026-11-02 01:00", periods=len(vols), freq="B")
    return pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": vols}, index=idx)


@pytest.mark.parametrize("fmt", ["%Y%m%d", "%Y-%m-%d"])
def test_institution_volume_base_stops_at_chip_date(fmt):
    from core.relative_high_tw import compute_relative_high_tw
    from core.relative_low_tw import compute_relative_low_tw
    df = _tw_df([1000.0] * 30 + [21000.0])           # 今天爆量；昨天為止 20 日均量 1000
    day = df.index[-2].strftime(fmt)
    for chip, want in (({"as_of": day}, -30.0), ({"as_of": df.index[-1].strftime(fmt)}, -15.0),
                       ({"as_of": df.index[-1].strftime(fmt), "inst_as_of": day}, -30.0), ({}, -15.0)):
        chip = {**chip, "institutional": {"total_net": -300.0}}
        for fn in (compute_relative_high_tw, compute_relative_low_tw):
            got = fn({}, df, chip=chip)[1]["institution"]["sub"]["ratio_pct"]
            assert got == pytest.approx(want), (fn.__name__, chip)


def test_calibration_panel_uses_previous_day_chips():
    from scripts.tw_calib_extract import build_features
    n = 30
    dq = pd.concat([pd.DataFrame({
        "Date": pd.date_range("2026-01-01", periods=n), "Stock_ID": sid, "Close": 10.0, "Adj_Close": 10.0,
        "Volume": 100.0 * k, "PE": 10.0, "PB": 1.0, "Total_Inst_BuySell": [float(i) for i in range(n)],
        "Margin_Balance": [100.0 * 1.01 ** (i * (i + 1) / 2) for i in range(n)]}) for sid, k in (("1101", 1), ("2330", 2))],
        ignore_index=True)
    out = build_features(dq, pd.DataFrame({"tdcc_date": [], "Stock_ID": [], "major_pct": [], "retail_pct": []}))
    for sid, k in (("1101", 1), ("2330", 2)):
        p = out[out["Stock_ID"] == sid].reset_index(drop=True)
        assert pd.isna(p["inst_ratio"][0]) and pd.isna(p["fin_chg_pct"][0])          # 不可拿到前一檔的尾巴
        assert p["inst_ratio"][10] == pytest.approx(9 / k)                          # 第 9 天的買賣超 ÷ 均量
        assert p["fin_chg_pct"][10] == pytest.approx((1.01 ** 9 - 1) * 100)          # 第 9 天的日變化


# ── C2-9 缺本益比時標出可得上限（分數不變）───────────────────────────
@pytest.mark.parametrize("val, want", [({"pe": 20, "pb": 2}, 100), ({"pe": None, "pb": 2}, 92),
                                       ({"pe": -5, "pb": 2}, 92), ({"pe": None, "pb": None}, 78), (None, 78)])
def test_reachable_max_tw(val, want):
    from core.relative_high_tw import compute_relative_high_tw, reachable_max_tw
    chip = {"valuation": val, "margin": {"fin_chg_pct": 0.0}, "institutional": {"total_net": 0.0},
            "tdcc": {"retail_pct": 10.0}}
    df = _tw_df([1000.0] * 80)
    assert reachable_max_tw(compute_relative_high_tw({}, df, chip=chip)[1]) == want
    chip["tdcc"] = None
    assert reachable_max_tw(compute_relative_high_tw({}, df, chip=chip)[1]) == min(100, want if want == 100 else want - 8)
