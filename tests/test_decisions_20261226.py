# -*- coding: utf-8 -*-
"""2026-12-26 使用者拍板的四項（No.35、40、48、舊案 B2 No.8）。全部離線，不會推播。"""
from datetime import timedelta

import pandas as pd
import pytest

from tests.test_defense_channel import _run_at, pa, patched  # noqa: F401（fixture）


# ── No.35 同一天重新武裝後再跌破：要再推 ───────────────────────────────
def test_second_break_same_day_alerts_again(patched, monkeypatch):  # noqa: F811
    pa_, _, sent, clock, t0 = patched
    low, up = pa_.ALERT_PRICE_LOW, pa_.ALERT_PRICE_LOW + pa_.ALERT_PRICE_REARM_GAP
    _run_at(pa_, monkeypatch, low - 100, clock, t0)
    _run_at(pa_, monkeypatch, up + 1, clock, t0 + timedelta(hours=2))
    t2 = t0 + timedelta(hours=4)
    assert t2.date() == t0.date()
    _run_at(pa_, monkeypatch, low - 50, clock, t2)
    assert sent["full"] == [low - 100, low - 50]


def test_flapping_below_rearm_line_stays_one_alert(patched, monkeypatch):  # noqa: F811
    """沒回升過重新武裝線，在門檻上下來回都算同一個事件。"""
    pa_, _, sent, clock, t0 = patched
    low, up = pa_.ALERT_PRICE_LOW, pa_.ALERT_PRICE_LOW + pa_.ALERT_PRICE_REARM_GAP
    for i, p in enumerate([low - 1, up - 1, low - 1, up - 1, low - 1]):
        _run_at(pa_, monkeypatch, p, clock, t0 + timedelta(minutes=10 * i))
    assert len(sent["full"]) == 1


# ── No.40 BTC_WATCH 與總經頁同一支 OI 分位 ─────────────────────────────
class _Resp:
    def __init__(self, v):
        self.v = v

    def json(self):
        return self.v


class _Sess:
    """5m 給 13 筆、1d 給 30 筆 U 本位歷史（最後一筆最高 → 舊算法必為 100 分位）。"""

    def get(self, url, params=None, timeout=None):
        n = params["limit"]
        return _Resp([{"sumOpenInterest": str(100 + i)} for i in range(n)])


@pytest.fixture
def watch(monkeypatch):
    import BTC_WATCH as bw
    import service.market_snapshot as ms
    # 90 天快照：現值 200 在其中排第 45 → 50 分位
    vals = [155.0 + i for i in range(90)]
    monkeypatch.setattr(ms, "_series", lambda f: vals)

    def make(**kw):
        m = bw.BitcoinMonitor(**kw)
        monkeypatch.setattr(m, "_session", lambda: _Sess())
        return m
    return make, ms


def test_btc_watch_uses_same_oi_stats_as_macro_page(watch):
    make, ms = watch
    got = make().get_oi_stats({"total_oi": 200.0, "u_oi": 180.0, "coin_oi_btc": 20.0})
    ref = ms.get_oi_stats(200.0)
    assert got["percentile"] == ref["percentile"] == pytest.approx(46 / 90 * 100)
    assert got["is_near_high"] == bool(ref["is_near_high"]) is False
    assert got["pct_days"] == 90 and got["change_1h_pct"] == pytest.approx(12.0)


@pytest.mark.parametrize("kw,md", [
    ({}, {"total_oi": 180.0, "u_oi": 180.0, "coin_oi_btc": 0.0}),                       # 幣本位抓失敗
    ({"symbol": "ETHUSDT", "is_btc": False}, {"total_oi": 200.0, "u_oi": 180.0, "coin_oi_btc": 20.0}),
    ({}, {"total_oi": 20.0, "u_oi": 0.0, "coin_oi_btc": 20.0}),              # U 本位抓失敗
    ({}, None),
])
def test_oi_falls_back_to_30d(watch, kw, md):
    got = watch[0](**kw).get_oi_stats(md)
    assert got["percentile"] == 100.0 and got["is_near_high"] and got["pct_days"] == 30


def test_oi_falls_back_when_snapshots_too_few(watch, monkeypatch):
    make, ms = watch
    monkeypatch.setattr(ms, "_series", lambda f: [1.0] * 5)
    assert make().get_oi_stats({"total_oi": 200.0, "u_oi": 180.0, "coin_oi_btc": 20.0})["pct_days"] == 30


# ── No.48 建議文字不再與買進條件互相矛盾；買進條件本身沒動 ─────────────
def test_swing_advice_text_not_contradicting_buy():
    import inspect
    import handler.tab_swing as sw
    import scripts.daily_line_notify as d
    for m in (sw, d):
        src = inspect.getsource(m)
        assert "不宜追高" not in src and "離 EMA20 較遠，進場留意回檔" in src
    assert ("can_long = bull_ma and bull_rsi and bull_macd and adx_trending "
            "and not_overheated and above_ema20") in inspect.getsource(sw)


# ── 舊案 B2 No.8：差一個訊號日是已知差異，節奏不可被順手改掉 ───────────
def test_batch_cadence_unchanged():
    from core.leverage_window import advance_batches
    st, fired = {}, []
    for i, d in enumerate(pd.date_range("2026-01-01", periods=80), 1):
        st, n, _ = advance_batches(st, True, d.date().isoformat(), 14, 6)
        if n:
            fired.append((i, n))
    assert fired == [(1, 1), (14, 2), (28, 3), (42, 4), (56, 5), (70, 6)]
