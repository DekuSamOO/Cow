# -*- coding: utf-8 -*-
"""2026-12-26 抓蟲清單修正的回歸測試（No.5、28～34、37～39、41～47、49～51）。

全部離線：網路函式一律 monkeypatch，不會送出任何推播。每一條都是「舊程式會錯」的情境。
"""
import datetime as dt
import json
import subprocess
import types

import numpy as np
import pandas as pd
import pytest
import requests


# ── No.5 週報「本週」：7 個日曆天，不是 7 筆 ───────────────────────────
def _week_df(end="2026-12-27", n=20):
    idx = pd.date_range(end=end, periods=n, freq="D")
    c = pd.Series(np.arange(100.0, 100.0 + n), index=idx)
    return pd.DataFrame({"high": c + 0.5, "low": c - 0.5, "close": c})


def test_week_change_includes_monday():
    from scripts.daily_line_notify import week_price_stats
    df = _week_df()                                  # 週日 12-27 收 119；上週日 12-20 收 112
    r = week_price_stats(df, 119.0, today=dt.date(2026, 12, 27))
    assert r["week_change_pct"] == pytest.approx((119 / 112 - 1) * 100)   # 舊版用週一收 113
    assert r["week_low"] == 112.5 and r["week_high"] == 119.5             # 12-21～12-27


def test_week_change_uses_dates_not_rows():
    from scripts.daily_line_notify import week_price_stats
    today = dt.date(2026, 12, 27)
    df = _week_df()
    # 今天的日線還沒進來：基準仍是 12-20
    r = week_price_stats(df.iloc[:-1], 119.0, today=today)
    assert r["week_change_pct"] == pytest.approx((119 / 112 - 1) * 100)
    # 12-20 缺一根：往前找 12-19；缺太多天（>3）就不給
    r = week_price_stats(df.drop(pd.Timestamp("2026-12-20")), 119.0, today=today)
    assert r["week_change_pct"] == pytest.approx((119 / 111 - 1) * 100)
    gap = df[(df.index < "2026-12-16") | (df.index > "2026-12-20")]
    assert week_price_stats(gap, 119.0, today=today) == {}
    assert week_price_stats(df, None, today=today) == {}
    # 日線落後、現價衝出區間：高低要含現價
    assert week_price_stats(df.iloc[:-3], 200.0, today=today)["week_high"] == 200.0


# ── No.33 POST 重試與 LINE 去重鍵 ──────────────────────────────────────
def _http_error(code):
    resp = requests.Response()
    resp.status_code = code
    return requests.exceptions.HTTPError(f"HTTP {code}", response=resp)


class _FakePost:
    """依序丟出例外／回應，記下每次的 headers。"""

    def __init__(self, *steps):
        self.steps, self.headers = list(steps), []

    def __call__(self, *a, **k):
        self.headers.append(dict(k.get("headers") or {}))
        step = self.steps.pop(0)
        if isinstance(step, Exception):
            raise step
        r = requests.Response()
        r.status_code = step
        r._content = b"{}"
        return r


@pytest.fixture
def fake_post(monkeypatch):
    from core import http_client as hc
    monkeypatch.setattr(hc.time, "sleep", lambda *_: None)

    def install(*steps):
        fp = _FakePost(*steps)
        monkeypatch.setattr(hc.requests, "post", fp)
        monkeypatch.setattr(requests.Session, "post", lambda self, *a, **k: fp(*a, **k))
        return fp
    return install


@pytest.mark.parametrize("err", [requests.exceptions.ReadTimeout("t"),
                                 requests.exceptions.ConnectionError("reset"), _http_error(500)])
def test_post_default_never_resends_ambiguous_failure(fake_post, err):
    from core.http_client import safe_post
    fp = fake_post(err, 200, 200)
    with pytest.raises(requests.exceptions.RequestException):
        safe_post("https://example.test/send", json={})
    assert len(fp.headers) == 1


def test_post_retries_connect_timeout(fake_post):
    from core.http_client import safe_post
    fp = fake_post(requests.exceptions.ConnectTimeout("c"), 200)
    assert safe_post("https://example.test/send", json={}).status_code == 200
    assert len(fp.headers) == 2


@pytest.mark.parametrize("code,kw,calls", [
    (400, dict(idempotent=True), 1), (429, dict(idempotent=True), 1),
    (429, dict(idempotent=True, retry_statuses=(429,)), 2), (503, dict(idempotent=True), 2)])
def test_post_status_rules(fake_post, code, kw, calls):
    from core.http_client import safe_post
    fp = fake_post(_http_error(code), 200)
    if calls == 1:
        with pytest.raises(requests.exceptions.HTTPError):
            safe_post("https://example.test/q", json={}, **kw)
    else:
        assert safe_post("https://example.test/q", json={}, **kw).status_code == 200
    assert len(fp.headers) == calls


@pytest.fixture
def line_open(monkeypatch):
    """放行閘門（HTTP 已被 fake_post 換掉，不會真的送出）。"""
    from service.notification import core as nc
    monkeypatch.setattr(nc, "_outbound_allowed", lambda *a, **k: True)
    return nc


def test_line_retry_shares_one_key_and_409_is_success(fake_post, line_open):
    fp = fake_post(requests.exceptions.ReadTimeout("t"), _http_error(409))
    assert line_open._push_line("tok", "uid", [{"type": "text", "text": "x"}]) is True
    keys = [h["X-Line-Retry-Key"] for h in fp.headers]
    assert len(keys) == 2 and keys[0] == keys[1]


def test_line_new_push_gets_new_key_and_4xx_not_retried(fake_post, line_open):
    fp = fake_post(200, _http_error(400), 200)
    msg = [{"type": "text", "text": "x"}]
    assert line_open._push_line("tok", "uid", msg) is True
    assert line_open._push_line("tok", "uid", msg) is False
    assert len(fp.headers) == 2
    assert fp.headers[0]["X-Line-Retry-Key"] != fp.headers[1]["X-Line-Retry-Key"]


# ── No.34 現價取不到＝None，不是 0 ─────────────────────────────────────
def test_builders_accept_missing_price():
    """現價是 None、地板卻算得出來（K 線有、即時價沒有）時，整張卡要組得出來。"""
    from service.notification.builders import build_flex_message
    from tests.test_flex_size import _minimal_summary
    s = {**_minimal_summary(), "price": "N/A", "current_price": None,
         "season_zh": "冬季", "floor_ma200w": 77777.0,
         "bottom_eval": {"final_low": 66666.0, "current_price": None,
                         "estimates": [{"key": "ma200w", "label": "測試", "value": 66666.0, "kind": "floor", "reliability": 1.0}]}}
    assert build_flex_message(s)["type"] == "flex"


def test_price_survives_kline_failure(monkeypatch):
    import scripts.daily_line_notify as d

    class _R:
        def raise_for_status(self):
            pass

        def json(self):
            return {"data": {"amount": "88888"}, "price": "88888"}
    monkeypatch.setattr(d, "safe_get", lambda *a, **k: _R())

    def boom(*a, **k):
        raise RuntimeError("K 線掛了")
    monkeypatch.setattr(d, "fetch_market_data", boom)
    assert d.get_decision_data()["current_price"] == 88888.0


def test_price_none_when_everything_fails(monkeypatch):
    import scripts.daily_line_notify as d

    def boom(*a, **k):
        raise RuntimeError("斷網")
    monkeypatch.setattr(d, "safe_get", boom)
    monkeypatch.setattr(d, "fetch_market_data", boom)
    assert d.get_decision_data()["current_price"] is None


# ── No.28 每日 commit 只帶 db/ ─────────────────────────────────────────
def test_git_push_commits_only_db(tmp_path, monkeypatch):
    import collector.btc_price_collector as c

    def git(*a, cwd=None):
        return subprocess.run(["git", "-C", str(cwd or repo), *a], check=True,
                              capture_output=True, text=True).stdout
    remote, repo = tmp_path / "remote.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
    subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
    for k, v in (("user.name", "t"), ("user.email", "t@example.test"), ("core.hooksPath", "none")):
        git("config", k, v)
    git("remote", "add", "origin", str(remote))
    (repo / "db").mkdir()
    (repo / "db" / "a.db").write_text("1")
    (repo / "wip.py").write_text("1")
    git("add", "db", "wip.py")
    git("commit", "-qm", "init")
    (repo / "db" / "a.db").write_text("2")
    (repo / "db" / "new.db").write_text("1")
    (repo / "wip.py").write_text("改到一半")
    git("add", "wip.py")                              # 別人已 staged 的半成品
    monkeypatch.setattr(c, "_REPO_ROOT", str(repo))
    c.git_push()
    assert sorted(git("show", "--name-only", "--format=", "HEAD").split()) == ["db/a.db", "db/new.db"]
    assert git("diff", "--cached", "--name-only").split() == ["wip.py"]      # 仍留在 staged


# ── No.29 籌碼逐來源沿用 ───────────────────────────────────────────────
_TODAY = dt.date(2026, 12, 25)
_FULL = {"as_of": "20261224", "margin": {"m": 1}, "institutional": {"i": 1},
         "valuation": {"pe": 20}, "tdcc": {"t": 1}}


def test_partial_chip_failure_carries_previous_sources():
    from watcher import _merge_chip
    b0, dates, carried = _merge_chip(None, {}, _FULL, _TODAY)
    assert b0 is _FULL and carried == []
    part = {"as_of": "20261225", "margin": None, "institutional": None, "valuation": None, "tdcc": {"t": 2}}
    b1, dates, carried = _merge_chip(b0, dates, part, _TODAY)
    assert b1["margin"] == {"m": 1} and b1["valuation"] == {"pe": 20} and b1["tdcc"] == {"t": 2}
    assert b1["as_of"] == "20261224"                  # 三個日檔都是舊的，不可標成今天
    assert [k for k, _ in carried] == ["margin", "institutional", "valuation"]
    # 太舊就放掉
    b2, _, carried = _merge_chip(b1, dates, part, _TODAY + dt.timedelta(days=9))
    assert b2["margin"] is None and carried == []


# ── No.30 低價標的不可被取整 ───────────────────────────────────────────
@pytest.mark.parametrize("price,atr", [(12.34, 0.31), (0.1234, 0.004), (0.00001234, 0.0000004)])
def test_atr_rows_keep_decimals_for_low_price(price, atr):
    from core.risk import atr_risk_rows
    n = 80
    df = pd.DataFrame({"high": price * 1.1, "low": price * 0.9, "close": price, "ATR": atr},
                      index=pd.date_range("2026-01-01", periods=n, freq="D"))
    text = atr_risk_rows(df, price=price, k=2.0)[0]
    lo = float(text.split("多↓$")[1].split(" ")[0])
    hi = float(text.split("空↑$")[1].split(" ")[0])
    assert lo == pytest.approx(price - 2 * atr, rel=0.01) and hi == pytest.approx(price + 2 * atr, rel=0.01)


def test_fmt_level_btc_unchanged():
    from core.risk import fmt_level
    assert fmt_level(99999.4) == "99,999" and fmt_level(850.0, 99999) == "850"
    assert fmt_level(-0.5, 12.0) == "-0.50"           # 停損算到負值也不可走到別的位數
    assert fmt_level(1.0, float("nan")) == "1.00" and fmt_level(float("nan")) == "nan"


# ── No.31／45 雷達回放 ─────────────────────────────────────────────────
def test_low_replay_matches_live_call():
    """回放某一天的抄底分數，必須等於「那天當下」線上的算法（完整歷史＋資費與 F&G 歷史）。"""
    from core.bear_bottom import calculate_bear_bottom_indicators
    from core.indicators import calculate_ahr999, calculate_technical_indicators
    from core.radar_replay import low_score_series
    from core.relative_high import annualize_funding
    from core.relative_low import compute_relative_low_score
    rng = np.random.default_rng(7)
    n = 620
    idx = pd.date_range("2024-01-01", periods=n)
    close = 60000 * np.exp(np.cumsum(rng.normal(-0.0005, 0.025, n)))
    df = pd.DataFrame({"open": close, "high": close * 1.01, "low": close * 0.99,
                       "close": close, "volume": 100.0}, index=idx)
    df = calculate_bear_bottom_indicators(calculate_ahr999(calculate_technical_indicators(df)))
    fund = pd.Series(rng.normal(0.005, 0.004, n), index=idx)
    fng = {d.strftime("%Y-%m-%d"): float(v) for d, v in zip(idx, rng.integers(10, 60, n))}
    got = low_score_series(df, fund_daily=fund, fng_map=fng, start=560)
    fser = pd.Series(list(fng.values()), index=idx)
    for i in range(560, n, 7):
        live, _ = compute_relative_low_score(
            df.iloc[i], df.iloc[:i + 1], funding_8h=fund.iloc[i], fng=fser.iloc[i],
            funding_ann_hist=annualize_funding(fund.iloc[:i + 1]).tail(365).tolist(),
            fng_hist=fser.iloc[:i + 1].tail(365).tolist())
        assert got.iloc[i - 560] == live, idx[i]


def test_forward_stats_excludes_unfinished_events():
    from core.radar_replay import threshold_forward_stats
    idx = pd.date_range("2024-01-01", periods=200)
    scores = pd.Series(0.0, index=idx)
    scores.iloc[50:52] = 70.0
    scores.iloc[190:] = 70.0                          # 離結尾只剩 9 天，60 日結果還沒走完
    close = pd.Series(100.0, index=idx)
    close.iloc[51:100] = 75.0
    r = threshold_forward_stats(scores, close, thresholds=[60], horizon=60, mode="top").iloc[0]
    assert r["事件數"] == 1 and r["未滿期"] == 1 and r["命中率"] == 1.0


# ── No.32／44 Walk-Forward ─────────────────────────────────────────────
def _wf_df(close):
    idx = pd.date_range("2025-01-01", periods=len(close), freq="D")
    c = pd.Series(close, index=idx, dtype=float)
    df = pd.DataFrame({"open": c, "high": c * 1.002, "low": c * 0.998, "close": c, "volume": 100.0})
    for col, span in (("EMA_20", 20), ("SMA_50", 50), ("SMA_200", 200)):
        df[col] = c.ewm(span=span, adjust=False).mean()
    df["RSI_14"], df["ADX"] = 60.0, 30.0
    return df


def _run_wf(monkeypatch, df, entry_day=None, **kw):
    import strategy.walkforward_backtest as wf
    mask = pd.Series(False, index=df.index)
    if entry_day is not None:
        mask.iloc[entry_day] = True
    monkeypatch.setattr(wf, "compute_entry_mask", lambda d, **k: mask.reindex(d.index))
    return wf.WalkForwardBacktester().run_walkforward(
        df, start_date=str(df.index[0].date()), end_date=str(df.index[-1].date()),
        initial_capital=10000, **kw)


def test_time_stop_reachable_after_min_hold_days(monkeypatch):
    """橫盤 15 日報酬 <5% 要走時間停損；舊版滿最短持有日後永遠卡在 Chandelier 那支。"""
    r = _run_wf(monkeypatch, _wf_df([100.0] * 90), entry_day=30, exit_mode="multi",
                exit_ma="SMA_200")
    t = r["trades"]
    assert len(t) == 1 and "時間停損" in t.iloc[0]["exit_reason"]
    # 理由寫的報酬＝實際這筆的淨報酬（進場成本已含在 entry_price，不可再扣一次）
    said = float(t.iloc[0]["exit_reason"].split("報酬")[1].rstrip("%"))
    assert said == pytest.approx(t.iloc[0]["pnl_pct"], abs=0.06)


def test_no_trade_result_has_all_fields(monkeypatch):
    df = _wf_df(np.linspace(100, 150, 90))
    traded = _run_wf(monkeypatch, _wf_df([100.0] * 90), entry_day=30, exit_mode="multi", exit_ma="SMA_200")
    r = _run_wf(monkeypatch, df)
    assert set(traded) <= set(r)
    assert r["final_balance"] == 10000 and r["trade_count"] == 0
    assert r["benchmark_return"] == 50.0 and r["alpha"] == -50.0


# ── No.37 總經頁逃頂用日均資費 ─────────────────────────────────────────
def test_macro_compass_escape_uses_daily_funding():
    import inspect
    import handler.tab_macro_compass as t
    src = inspect.getsource(t)
    call = src[src.index("rh = compute_relative_high("):]
    assert "_radar_funding_8h()" in call[:call.index("\n        )")]


# ── No.38 OI 快照 ──────────────────────────────────────────────────────
@pytest.fixture
def snap(tmp_path, monkeypatch):
    import service.market_snapshot as ms
    monkeypatch.setattr(ms, "_CACHE", str(tmp_path / "snap.json"))
    return ms


def test_backfill_fills_null_oi_and_keeps_other_fields(snap, monkeypatch):
    now = dt.datetime.now(dt.timezone.utc)
    d1, d2 = ((now - dt.timedelta(days=k)).strftime("%Y-%m-%d") for k in (1, 2))
    snap._save({d1: {"price": 88888.0, "oi_btc": None, "funding_rate": 0.01, "btc_dominance": 55.0},
                d2: {"price": 77777.0, "oi_btc": 5.0}})

    class _R:
        def __init__(self, rows):
            self.rows = rows

        def json(self):
            return self.rows
    ts = [int((now - dt.timedelta(days=k)).timestamp() * 1000) for k in (1, 2)]
    monkeypatch.setattr(snap, "safe_get", lambda url, **k: _R(
        [{"timestamp": t, "sumOpenInterest": "100", "sumOpenInterestValue": "10"} for t in ts]))
    assert snap.backfill_oi_history(30) == 1
    s = snap._load()
    assert s[d1]["oi_btc"] == 110.0 and s[d1]["price"] == 88888.0 and s[d1]["btc_dominance"] == 55.0
    assert s[d2]["oi_btc"] == 5.0                     # 已有值的不覆蓋


def test_same_day_rerun_does_not_erase_oi(snap, monkeypatch):
    monkeypatch.setattr(snap, "fetch_total_oi", lambda price=None: {"oi_btc": 9.0, "oi_usd": 1.0, "price": 88888.0})
    snap.append_daily_snapshot(btc_dominance=55.0)
    monkeypatch.setattr(snap, "fetch_total_oi", lambda price=None: {"oi_btc": None, "oi_usd": None, "price": None})
    r = snap.append_daily_snapshot(btc_dominance=56.0)
    assert r["oi_btc"] == 9.0 and r["price"] == 88888.0 and r["btc_dominance"] == 56.0


# ── No.39 資費快取過舊要補抓 ───────────────────────────────────────────
def test_stale_funding_cache_is_refreshed_and_merged(monkeypatch):
    import service.onchain as oc
    now = pd.Timestamp.now(tz="UTC").tz_localize(None).floor("s")
    old = pd.DataFrame({"fundingRate": [1.0, 2.0]},
                       index=[now - pd.Timedelta(days=9), now - pd.Timedelta(days=8)])
    new = pd.DataFrame({"fundingRate": [2.5, 3.0]},
                       index=[now - pd.Timedelta(days=8) + pd.Timedelta(milliseconds=4), now])
    saved = []
    one = pd.DataFrame({"x": [1.0]}, index=[now])
    monkeypatch.setattr(oc.data_manager, "load_all_historical_data", lambda: (one, one, old.copy()))
    monkeypatch.setattr(oc.data_manager, "_df_to_sqlite", lambda df, name: saved.append((name, len(df))))
    monkeypatch.setattr(oc, "_fetch_funding_rate_history", lambda: new.copy())
    oc.fetch_aux_history.clear()
    f = oc.fetch_aux_history()[2]
    assert f["fundingRate"].tolist() == [1.0, 2.5, 3.0] and saved == [("funding_history", 3)]
    # 補抓失敗 → 沿用舊值，不可變成空的
    monkeypatch.setattr(oc, "_fetch_funding_rate_history", lambda: pd.DataFrame())
    oc.fetch_aux_history.clear()
    assert oc.fetch_aux_history()[2]["fundingRate"].tolist() == [1.0, 2.0]
    oc.fetch_aux_history.clear()


def test_fresh_funding_cache_not_refetched():
    import service.onchain as oc
    now = pd.Timestamp("2026-12-26 09:00")
    f = pd.DataFrame({"fundingRate": [1.0]}, index=[pd.Timestamp("2026-12-26 00:00")])
    assert oc._funding_is_stale(f, now) is False
    assert oc._funding_is_stale(f, now + pd.Timedelta(hours=4)) is True
    # 最後一筆是新的，但中間缺了 53 天 → 仍要補
    idx = [now - pd.Timedelta(days=d) for d in (55, 54, 1, 0)]
    assert oc._funding_is_stale(pd.DataFrame({"fundingRate": 1.0}, index=idx), now) is True


def test_funding_sqlite_roundtrip_with_mixed_milliseconds(tmp_path, monkeypatch):
    """真實結算時間有的帶毫秒、有的不帶；寫進快取後要讀得回來。"""
    import sqlite3
    import service.historical_data_manager as hm
    monkeypatch.setattr(hm, "_get_db_connection", lambda: sqlite3.connect(tmp_path / "h.db"))
    idx = pd.DatetimeIndex(["2026-12-25 00:00:00", "2026-12-25 08:00:00.007", "2026-12-25 16:00:00"], name="date")
    for ix in (idx, idx.tz_localize("UTC")):
        hm._df_to_sqlite(pd.DataFrame({"fundingRate": [1.0, 2.0, 3.0]}, index=ix), "funding_history")
        assert hm._df_from_sqlite("funding_history")["fundingRate"].tolist() == [1.0, 2.0, 3.0]


# ── No.41 鏈上指標各自記時間 ───────────────────────────────────────────
def test_failed_metric_retries_without_waiting_for_others(tmp_path, monkeypatch):
    import service.bottom_metrics as bm
    p = tmp_path / "bm.json"
    monkeypatch.setattr(bm, "_CACHE", str(p))
    clock = [1_800_000_000.0]
    monkeypatch.setattr(bm.time, "time", lambda: clock[0])
    monkeypatch.setattr(bm.time, "sleep", lambda *_: None)
    keys = list(bm._ENDPOINTS)
    bad_ep = bm._ENDPOINTS[keys[0]][0]
    p.write_text(json.dumps({**{k: {"2026-12-18": 1.0} for k in keys}, "_ts": clock[0] - 60}))
    calls, down = [], [True]

    def fetch(ep, vk):
        calls.append(ep)
        if ep == bad_ep and down[0]:
            raise requests.exceptions.HTTPError("429")
        return {"2026-12-25": 2.0}
    monkeypatch.setattr(bm, "_fetch_one", fetch)
    r = bm.fetch_bottom_metrics()                     # 舊格式的 _ts 不可信 → 全部重抓
    assert len(calls) == len(keys) and r[keys[0]] == {"2026-12-18": 1.0} and r[keys[1]] == {"2026-12-25": 2.0}
    calls.clear()
    bm.fetch_bottom_metrics()                         # 冷卻中：失敗的也不連打
    assert calls == []
    clock[0] += 2 * 3600 + 1
    down[0] = False
    assert bm.fetch_bottom_metrics()[keys[0]] == {"2026-12-25": 2.0}
    assert calls == [bad_ep]                          # 只補失敗的那個


# ── No.42 CSV 尾端盤中殘值 ─────────────────────────────────────────────
def test_stale_csv_tail_is_replaced_by_stitch(tmp_path, monkeypatch):
    import core.data_sources as ds
    import service.market_data as md
    today = pd.Timestamp(dt.datetime.now(dt.timezone.utc).date())

    def bars(days, close):
        return pd.DataFrame({c: close for c in ("open", "high", "low", "close", "volume")},
                            index=[today - pd.Timedelta(days=d) for d in days])
    csv = tmp_path / "BTC.csv"
    bars([3, 2, 1, 0], 100.0).to_csv(csv)             # 昨天、今天那兩根是盤中殘值
    monkeypatch.setattr(md, "BTC_CSV", str(csv))
    monkeypatch.setattr(md, "get_yf_session", lambda: None)
    monkeypatch.setattr(md.yf, "download", lambda *a, **k: pd.DataFrame())
    asked = []

    def chain(data):
        return lambda session: types.SimpleNamespace(
            fetch=lambda start: asked.append(start) or ds.FallbackResult(data, "假來源", 1))
    monkeypatch.setattr(ds, "build_btc_history_chain", chain(bars([3, 2], 110.0)))   # 本地庫只到前天
    monkeypatch.setattr(ds, "build_btc_stitch_chain", chain(bars([1, 0], 120.0)))
    getattr(md.fetch_market_data, "clear", lambda: None)()
    btc, _ = md.fetch_market_data()
    getattr(md.fetch_market_data, "clear", lambda: None)()
    assert btc["close"].tolist() == [110.0, 110.0, 120.0, 120.0]
    assert asked[1] == str((today - pd.Timedelta(days=1)).date())


# ── No.43 雙幣回測暖機列 ───────────────────────────────────────────────
def test_dual_backtest_has_no_nan_equity():
    from core.indicators import calculate_technical_indicators
    from strategy.dual_invest import run_dual_investment_backtest
    rng = np.random.default_rng(3)
    c = 60000 * np.exp(np.cumsum(rng.normal(0, 0.02, 160)))
    df = pd.DataFrame({"open": c, "high": c * 1.01, "low": c * 0.99, "close": c, "volume": 1.0},
                      index=pd.date_range("2025-01-01", periods=160))
    log = run_dual_investment_backtest(calculate_technical_indicators(df))
    assert len(log) > 20
    assert log["Balance"].notna().all()
    assert log.loc[log["Action"] == "Settlement", "Equity_BTC"].notna().all()


# ── No.46／47 不可把亂數或模擬值當成真資料 ─────────────────────────────
def test_no_random_yield_and_mock_flow_is_labelled():
    import inspect
    import handler.tab_dual_invest as di
    import handler.tab_swing as sw
    import service.realtime as rt
    assert "random" not in inspect.getsource(rt) and "defi_yield" not in inspect.getsource(rt)
    assert "get_dynamic_risk_free_rate()" in inspect.getsource(di.render)
    src = inspect.getsource(sw)
    assert "吸籌)" not in src and "CEX 資金流向（模擬" in src and "清算熱區（模擬" in src


# ── No.49 盤中更新要換快取鍵 ───────────────────────────────────────────
def test_swing_cache_key_changes_with_live_bar():
    from handler.tab_swing import _make_swing_cache_key
    df = _week_df().assign(open=1.0)
    k0 = _make_swing_cache_key(df, "SMA_50")
    df2 = df.copy()
    df2.iloc[-1, df2.columns.get_loc("close")] += 1
    assert _make_swing_cache_key(df2, "SMA_50") != k0 == _make_swing_cache_key(df.copy(), "SMA_50")


# ── No.50 缺值不可當成史上最便宜 ───────────────────────────────────────
def test_pctile_nan_stays_nan_and_values_match_definition():
    from scripts.tw_dim_backtest import per_stock_pctile
    rng = np.random.default_rng(1)
    v = pd.Series(np.round(rng.normal(20, 5, 200), 1))
    v.iloc[[80, 150]] = np.nan
    df = pd.DataFrame({"Stock_ID": "9999", "PE": v})
    got = per_stock_pctile(df, "PE")
    assert got.iloc[[80, 150]].isna().all()
    for i in (70, 120, 199):
        past = v.iloc[:i + 1].dropna()
        assert got.iloc[i] == pytest.approx((past <= v.iloc[i]).mean())


# ── No.51 校準視窗與線上同長 ───────────────────────────────────────────
def test_position_calib_window_matches_live_history():
    import inspect
    import scripts.tw_position_calib as c
    assert c._LIVE_HIST >= 2400
    assert "pos + 1 - _LIVE_HIST" in inspect.getsource(c.main)
