# -*- coding: utf-8 -*-
"""使用者 2026-12-27 同意修的 Cow 六件。全部離線，網路與推播一律替身。

防守數字一律用顯假值（公開檔禁真值，CLAUDE.md 已知陷阱 21）。
"""
import asyncio
import json
from datetime import datetime, timedelta, timezone

import numpy as np
import pandas as pd
import pytest

from tests.test_defense_channel import _load_price_alert
from tests.test_old_low_fixes_20261226 import _run_swing
from tests.test_review_followups_20261226 import _line_summary

UTC = timezone.utc


# ── 1. LINE 資費舊值 ────────────────────────────────────────────────────
def _ms(ts):
    return int(ts.timestamp() * 1000)


class _Resp:
    def __init__(self, payload, status=200):
        self._p, self.status_code = payload, status

    def json(self):
        return self._p


def _fake_client(binance_last_ok, bybit_ok, okx_ok=False):
    """假的 httpx.AsyncClient：幣安依 startTime 回每 8 小時一筆 0.01%；最後一頁可設成失敗。"""
    now = datetime.now(UTC)
    page = timedelta(hours=8 * 1000)

    class Client:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def get(self, url, params=None, timeout=None):
            if "binance" in url:
                start = datetime.fromtimestamp(params["startTime"] / 1000, UTC)
                if start + page >= now and not binance_last_ok:
                    return _Resp({}, 500)
                out, t = [], start
                while t < min(start + page, now):
                    out.append({"fundingTime": _ms(t), "fundingRate": "0.0001"})
                    t += timedelta(hours=8)
                return _Resp(out)
            if "bybit" in url:
                if not bybit_ok:
                    return _Resp({}, 500)
                rows = [{"fundingRateTimestamp": _ms(now - timedelta(hours=1 + 8 * i)), "fundingRate": "0.0007"}
                        for i in range(200)]
                return _Resp({"retCode": 0, "result": {"list": rows}})
            if not okx_ok:
                return _Resp({}, 500)
            rows = [{"fundingTime": _ms(now - timedelta(hours=1 + 8 * i)), "fundingRate": "0.0009"} for i in range(100)]
            return _Resp({"code": "0", "data": rows})
    return Client


def _fetch(monkeypatch, **kw):
    import service.onchain as oc
    monkeypatch.setattr(oc.httpx, "AsyncClient", _fake_client(**kw))
    return oc, asyncio.run(oc._fetch_funding_rate_async())


def test_all_pages_ok_uses_binance(monkeypatch):
    oc, df = _fetch(monkeypatch, binance_last_ok=True, bybit_ok=True)
    assert oc.latest_fresh_funding(df) == pytest.approx(0.01)


@pytest.mark.parametrize("bybit,okx,want", [(True, False, 0.07), (False, True, 0.09)])
def test_last_page_failure_uses_fallback(monkeypatch, bybit, okx, want):
    oc, df = _fetch(monkeypatch, binance_last_ok=False, bybit_ok=bybit, okx_ok=okx)
    assert df["fundingRate"].iloc[-1] == pytest.approx(want)
    assert oc.latest_fresh_funding(df) == pytest.approx(want)
    assert df["fundingRate"].iloc[0] == pytest.approx(0.01)      # 幣安的長歷史還在
    assert df.index.is_monotonic_increasing and df.index.is_unique


def test_last_page_failure_without_fallback_is_no_data(monkeypatch):
    oc, df = _fetch(monkeypatch, binance_last_ok=False, bybit_ok=False)
    assert not df.empty                                          # 歷史照留，只是最新值不可用
    assert oc.latest_fresh_funding(df) is None


def test_backup_does_not_overwrite_cached_binance(monkeypatch):
    """備援只補快取沒有的時點：快取裡原本是 Binance 的值，不可被 Bybit 蓋掉。"""
    import service.onchain as oc
    now = pd.Timestamp.now(tz="UTC").floor("s")
    grid = pd.date_range(end=now - pd.Timedelta(hours=1), periods=300, freq="8h")
    frame = lambda idx, v: pd.DataFrame({"fundingRate": v}, index=idx)

    async def binance():
        return frame(grid[:100], 0.02)                     # 後面的頁失敗

    async def backup():
        return frame(grid[-200:], 0.07)
    monkeypatch.setattr(oc, "_fetch_binance_funding_rate_async", binance)
    monkeypatch.setattr(oc, "_fetch_fallback_funding_rate_async", backup)
    stable = pd.DataFrame({"mcap": [1.0]}, index=[grid[0]])
    monkeypatch.setattr(oc.data_manager, "load_all_historical_data",
                        lambda: (pd.DataFrame(), stable, frame(grid[:-3].tz_localize(None), 0.01)))
    monkeypatch.setattr(oc.data_manager, "_df_to_sqlite", lambda *a: None)
    got = oc.fetch_aux_history.__wrapped__()[2]["fundingRate"]
    assert len(got) == 300
    assert (got.iloc[:100] == 0.02).all()                  # 這次抓到的 Binance 最優先
    assert (got.iloc[100:-3] == 0.01).all()                # 快取有的時點原封不動
    assert (got.iloc[-3:] == 0.07).all()                   # 快取也沒有的才用備援


def test_latest_fresh_funding_edges():
    import service.onchain as oc
    now = pd.Timestamp("2026-12-27 10:00")
    mk = lambda h, v=0.02: pd.DataFrame({"fundingRate": [v]}, index=[now - pd.Timedelta(hours=h)])
    assert oc.latest_fresh_funding(mk(11.9), now) == 0.02
    assert oc.latest_fresh_funding(mk(12.1), now) is None
    assert oc.latest_fresh_funding(mk(1, float("nan")), now) is None
    assert oc.latest_fresh_funding(mk(1, 0.0), now) == 0.0       # 真的 0 要留著
    assert oc.latest_fresh_funding(pd.DataFrame(), now) is None
    assert oc.latest_fresh_funding(None, now) is None
    aware = mk(1)
    aware.index = aware.index.tz_localize("UTC")
    assert oc.latest_fresh_funding(aware, now) == 0.02


def test_line_report_never_shows_stale_funding(monkeypatch):
    import scripts.daily_line_notify as d
    old = pd.DataFrame({"fundingRate": [0.0321]}, index=[pd.Timestamp.now(tz="UTC") - pd.Timedelta(days=200)])
    real = monkeypatch.setattr

    def patched(target, name=None, value=None, **k):   # 讓 _line_summary 的替身改回舊資料
        if target is d and name == "_fetch_funding_rate_history":
            value = lambda: old
        return real(target, name, value, **k) if value is not None else real(target, name, **k)
    monkeypatch.setattr = patched
    try:
        s, seen = _line_summary(monkeypatch, 0.0321, None)
    finally:
        del monkeypatch.setattr
    assert seen["f"] is None and s["funding_text"] == "⚪ 無資料"
    assert "0.0321" not in json.dumps(s, ensure_ascii=False, default=str)


# ── 2～4. price_alert ───────────────────────────────────────────────────
LOW, GAP = 99_999.0, 500.0
LADDER = ((88_888.0, "範例動作A", 0.1, 11_111.0, ""), (77_777.0, "範例動作B", 0.2, 10_000.0, ""))
MID, REARMED = LOW + 200, LOW + GAP + 1
T0 = datetime(2026, 7, 14, 3, 0, tzinfo=UTC)


@pytest.fixture
def pa(tmp_path, monkeypatch):
    m = _load_price_alert()
    m.STATE_FILE = str(tmp_path / "alert_state.json")
    m.SEND_FAILURE_MARKER = str(tmp_path / "line_send_failures.txt")
    m.PUBLIC_LOG = str(tmp_path / "public.log")
    m.real_fetch, m.real_window_low = m.fetch_btc_price, m.fetch_window_low
    m.ALERT_PRICE_LOW, m.ALERT_PRICE_REARM_GAP = LOW, GAP
    m.DEFENSE_LADDER, m.PREREG_PESSIMISTIC_FLOOR = LADDER, 55_555.0
    m._fuse2_line_live = lambda: ""
    m.sent = sent = []
    m.notify_defense_line = lambda p, **k: sent.append(("full", p)) or {"line": True}
    m.notify_defense_reminder = lambda p, h, n: sent.append(("remind", n)) or True
    m.notify_defense_window_close = lambda p: sent.append(("close", p)) or True
    m.notify_defense_tier = lambda p, hits: sent.append(("tier", [i for i, _ in hits])) or True
    m.notify_prereg_fuse = lambda p: sent.append(("fuse", p)) or True
    m.fetch_window_low = lambda s, e: 10 ** 9            # 抓得到、但不影響判定

    def run(price, hours):
        m._SEND_FAILURES.clear()
        m._now = lambda: T0 + timedelta(hours=hours)
        if price is not None:
            m.fetch_btc_price = lambda: price
        m.main()
        return json.loads((tmp_path / "alert_state.json").read_text())
    m.run, m.tmp = run, tmp_path
    return m


def _kinds(pa):
    return [k for k, _ in pa.sent]


@pytest.mark.parametrize("later", [LOW - 100, LOW, MID, LOW + GAP - 1])
def test_window_keeps_ticking_below_rearm(pa, later):
    """線下與中間帶都照時間提醒、收尾，且每個里程碑只推一次。"""
    pa.run(LOW - 100, 0)
    for h in (1.1, 1.5, 1.9, 2.1, 6.1, 6.9, 24.1, 25, 26, 48):
        pa.run(later, h)
    assert pa.sent[0] == ("full", LOW - 100)
    assert [n for k, n in pa.sent if k == "remind"] == [1, 2, 4]
    assert _kinds(pa).count("close") == 1 and _kinds(pa).count("full") == 1


def test_rearm_ends_event_silently(pa):
    pa.run(LOW - 100, 0)
    st = pa.run(REARMED, 1.1)
    assert st["armed_defense"] is True and "defense_event_start" not in st
    pa.run(MID, 2.1)
    pa.run(MID, 25)
    assert _kinds(pa) == ["full"]                       # 重新武裝後在中間帶不提醒、不收尾
    pa.run(LOW - 1, 26)
    assert _kinds(pa) == ["full", "full"]


def test_bouncing_across_line_does_not_repeat(pa):
    pa.run(LOW - 100, 0)
    for i, h in enumerate((1.1, 1.2, 1.3, 2.1, 2.2, 24.1, 24.2, 30, 31)):
        pa.run(MID if i % 2 else LOW - 100, h)
    assert _kinds(pa).count("full") == 1 and _kinds(pa).count("close") == 1
    assert [n for k, n in pa.sent if k == "remind"] == [1, 2]


def test_failed_reminder_in_mid_band_is_retried(pa):
    pa.run(LOW - 100, 0)
    ok = pa.notify_defense_reminder
    pa.notify_defense_reminder = lambda *a: False
    assert pa.run(MID, 1.1)["defense_reminder_idx"] == 0
    pa.notify_defense_reminder = ok
    assert pa.run(MID, 1.5)["defense_reminder_idx"] == 1


def test_tier_and_fuse_stay_below_line_only(pa):
    pa.run(LOW - 100, 0)
    pa.PREREG_PESSIMISTIC_FLOOR = LOW + 10_000            # 中間帶也低於它：照舊不可在線上觸發
    pa.DEFENSE_LADDER = ((LOW + 300, "範例", 0.1, 1.0, ""),)
    pa.run(MID, 0.5)
    assert _kinds(pa) == ["full"]
    pa.run(LOW - 200, 0.6)
    assert _kinds(pa) == ["full", "tier", "fuse"]


def test_legacy_state_in_mid_band_is_quiet(pa):
    (pa.tmp / "alert_state.json").write_text(json.dumps({"armed_defense": False}))
    pa.run(MID, 5)
    assert pa.sent == []


def test_reminder_text_matches_price_position():
    import service.notification.facade as f
    from config import ALERT_PRICE_LOW
    below = f.build_defense_reminder(ALERT_PRICE_LOW - 10, 2, 2)
    at = f.build_defense_reminder(ALERT_PRICE_LOW, 2, 2)
    above = f.build_defense_reminder(ALERT_PRICE_LOW + 10, 2, 2)
    assert "仍低於防守線" in below and "回升" not in below
    assert "仍低於" not in at and "回升" not in at
    assert "仍低於" not in above and "回升到防守線" in above and "重新武裝" in above


def _windowed_low(lows, fail_at=()):
    """lows＝{小時: 低點}；只回落在取樣區間內的最低，fail_at 那幾場回 None。"""
    def f(start, end):
        if round((end - T0).total_seconds() / 3600, 2) in fail_at:
            return None
        hit = [v for h, v in lows.items() if start <= T0 + timedelta(hours=h) <= end]
        return min(hit + [LOW + 5_000])
    return f


def test_wick_missed_by_failed_fetch_is_caught_next_run(pa):
    pa.fetch_window_low = _windowed_low({1.5: LOW - 300}, fail_at=(2,))
    pa.run(LOW + 5_000, 1)
    st = pa.run(LOW + 5_000, 2)                         # 這場抓失敗，插針在 1.5 小時
    assert st["last_check_at"] == (T0 + timedelta(hours=1)).isoformat(timespec="seconds")
    assert pa.sent == []
    st = pa.run(LOW + 5_000, 3)
    assert pa.sent == [("full", LOW - 300)]
    assert st["last_check_at"] == (T0 + timedelta(hours=3)).isoformat(timespec="seconds")


def test_first_run_failed_fetch_keeps_its_start(pa):
    """還沒有上次取樣時間就失敗：記住這場本來要看的起點，下一場不可只往回看 90 分鐘。"""
    pa.fetch_window_low = _windowed_low({-1.2: LOW - 300}, fail_at=(0,))
    pa.run(LOW + 5_000, 0)
    pa.run(LOW + 5_000, 1)
    assert pa.sent == [("full", LOW - 300)]


def test_long_outage_still_capped(pa):
    pa.fetch_window_low = _windowed_low({1.5: LOW - 300}, fail_at=(2, 3, 4, 5, 6))
    pa.run(LOW + 5_000, 1)
    for h in (2, 3, 4, 5, 6):
        pa.run(LOW + 5_000, h)
    pa.run(LOW + 5_000, 7)                              # 只往回 300 分鐘＝第 2 小時
    assert pa.sent == []


def test_rearm_on_failed_fetch_does_not_realert_old_low(pa):
    """重新武裝那場剛好抓不到區間最低：下一場不可拿上一個事件的低點再響一次。"""
    pa.fetch_window_low = _windowed_low({0: LOW - 100, 0.2: LOW - 150}, fail_at=(1,))
    pa.run(LOW - 100, 0)
    assert pa.run(REARMED, 1)["armed_defense"] is True
    pa.run(REARMED, 2)
    assert _kinds(pa) == ["full"]


@pytest.mark.parametrize("fail_h,kind,rearm_h,break_h", [(2.1, "remind", 3.1, 4.1), (25, "close", 26, 27)])
def test_failed_window_push_does_not_delay_rearm(pa, fail_h, kind, rearm_h, break_h):
    """中間帶的提醒或收尾推失敗：靠事件時間重送，不可扣住取樣起點，否則下一場又看到舊低點、
    不重新武裝，之後再跌破就沒有首響（2026-12-27 審查）。"""
    pa.fetch_window_low = _windowed_low({0: LOW - 100, fail_h - 0.5: MID, break_h: LOW - 200})
    pa.run(LOW - 100, 0)
    if kind == "close":
        pa.run(MID, 23)
    ok_r, ok_c = pa.notify_defense_reminder, pa.notify_defense_window_close
    pa.notify_defense_reminder = pa.notify_defense_window_close = lambda *a: False
    st = pa.run(MID, fail_h)
    assert st["last_check_at"] == (T0 + timedelta(hours=fail_h)).isoformat(timespec="seconds")
    pa.notify_defense_reminder, pa.notify_defense_window_close = ok_r, ok_c
    assert pa.run(REARMED, rearm_h)["armed_defense"] is True
    pa.run(LOW - 200, break_h)
    assert _kinds(pa).count("full") == 2


@pytest.mark.parametrize("name", ["notify_defense_tier", "notify_prereg_fuse", "notify_defense_line"])
def test_failed_price_push_still_holds_start(pa, name):
    """首響、階梯、保險絲看的是價格：推失敗仍要扣住起點，下一場才重送得出來。"""
    if name != "notify_defense_line":
        pa.run(LOW - 100, 0)
    pa.fetch_window_low = lambda s, e: 50_000.0
    setattr(pa, name, lambda *a, **k: False)
    st = pa.run(LOW - 100, 0.5)
    assert st.get("last_check_at") == (None if name == "notify_defense_line" else T0.isoformat(timespec="seconds"))


@pytest.mark.parametrize("fail_h", [1, 25])
def test_failed_fetch_during_event_does_not_delay_rearm(pa, fail_h):
    """跌破後（決策窗內、或已收尾）有一場抓不到區間最低：不可扣住起點，否則回升那場又看到舊低點、
    不重新武裝，再跌破就沒有首響（2026-12-27 最終審查）。"""
    pa.fetch_window_low = _windowed_low({0: LOW - 100, fail_h - 0.5: LOW - 150, fail_h + 2: LOW - 200}, fail_at=(fail_h,))
    pa.run(LOW - 100, 0)
    if fail_h > 24:
        pa.run(LOW - 100, 24.1)                         # 收尾
    pa.run(LOW - 100, fail_h)
    assert pa.run(REARMED, fail_h + 1)["armed_defense"] is True
    pa.run(LOW - 200, fail_h + 2)
    assert pa.sent[-1] == ("full", LOW - 200)


def test_first_alert_on_failed_fetch_moves_on(pa):
    """首響那場抓不到區間最低：事件已開始，起點照樣前進。"""
    pa.fetch_window_low = lambda s, e: None
    st = pa.run(LOW - 100, 0)
    assert pa.sent == [("full", LOW - 100)] and st["last_check_at"] == T0.isoformat(timespec="seconds")


def _price_sources(pa, monkeypatch, ok):
    calls = []

    class R:
        def __init__(self, p):
            self.p = p

        def raise_for_status(self):
            pass

        def json(self):
            return self.p

    def get(url, **k):
        for name, payload in (("coinbase", {"data": {"amount": "91000"}}),
                              ("kraken", {"error": [], "result": {"XXBTZUSD": {"c": ["92000.5", "1"]}}}),
                              ("binance", {"symbol": "BTCUSDT", "price": "93000"})):
            if name in url:
                calls.append(name)
                if name not in ok:
                    raise RuntimeError(name + " down")
                return R(ok[name] if isinstance(ok, dict) and ok[name] else payload)
        raise AssertionError(url)
    monkeypatch.setattr(pa, "safe_get", get)
    return calls


@pytest.mark.parametrize("ok,want,order", [
    (("coinbase", "kraken", "binance"), 91_000.0, ["coinbase"]),
    (("kraken", "binance"), 92_000.5, ["coinbase", "kraken"]),
    (("binance",), 93_000.0, ["coinbase", "kraken", "binance"]),
    ((), None, ["coinbase", "kraken", "binance"]),
])
def test_price_source_order(pa, monkeypatch, ok, want, order):
    calls = _price_sources(pa, monkeypatch, ok)
    assert pa.fetch_btc_price() == want and calls == order


@pytest.mark.parametrize("bad", ["0", "nan", "-5"])
def test_nonsense_price_falls_through(pa, monkeypatch, bad):
    _price_sources(pa, monkeypatch, {"coinbase": {"data": {"amount": bad}}, "kraken": None})
    assert pa.fetch_btc_price() == 92_000.5


def test_check_completes_when_primary_down(pa, monkeypatch):
    _price_sources(pa, monkeypatch, ("kraken",))
    st = pa.run(None, 0)
    assert pa.sent[0] == ("full", 92_000.5) and st["armed_defense"] is False


@pytest.mark.parametrize("on_ci", [True, False])
def test_all_sources_down_leaves_record(pa, monkeypatch, capsys, on_ci):
    """三個來源全失敗：狀態不動（下一場補查），log 有 error，CI 上留標記讓該場判失敗。"""
    monkeypatch.setenv("GITHUB_ACTIONS", "true") if on_ci else monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    before = json.dumps({"armed_defense": True, "last_check_at": T0.isoformat()})
    (pa.tmp / "alert_state.json").write_text(before)
    _price_sources(pa, monkeypatch, ())
    pa._SEND_FAILURES.clear()
    with pytest.raises(SystemExit) as e:
        pa.main()
    assert e.value.code == 0                            # 不可直接 exit 1：會跳過上傳狀態
    assert "::error" in capsys.readouterr().out
    assert (pa.tmp / "alert_state.json").read_text() == before and pa.sent == []
    mark = pa.tmp / "line_send_failures.txt"
    assert mark.exists() is on_ci
    if on_ci:
        assert "現價" in mark.read_text(encoding="utf-8")


# ── 5. 波段頁：賣出訊號與「進場留意回檔」不可同時出現 ────────────────────
def test_far_from_ema_but_below_stop_is_not_entry_hint():
    _, text = _run_swing(0.01, EMA_20=110.0, SMA_50=125.0)       # 乖離 9%、現價 120 低於防守線 125
    assert "賣出訊號 (SELL)" in text
    assert "進場留意回檔" not in text and "低於防守線" in text and "先不進場" in text


def test_far_from_ema_above_stop_unchanged():
    _, text = _run_swing(0.01, EMA_20=110.0)
    assert "進場留意回檔" in text and "賣出訊號" not in text


# ── 6. 多週期回測：均線未滿 200 天不允許進場 ────────────────────────────
@pytest.mark.parametrize("kw", [dict(), dict(daily_use_golden=True),
                                dict(daily_use_sma200=False, daily_use_golden=True)])
def test_no_entry_before_sma200_exists(kw):
    from strategy.swing import run_multitf_backtest
    n = 230
    days = pd.date_range("2025-01-01", periods=n, freq="D")
    c = pd.Series(np.linspace(100.0, 200.0, n), index=days)
    daily = pd.DataFrame({"close": c, "SMA_50": c.rolling(50).mean(), "SMA_200": c.rolling(200).mean()})
    idx = pd.date_range(days[0], periods=96 * n, freq="15min")
    wave = 100 * (1 + 0.02 * np.sin(np.arange(len(idx)) / 10)) * np.linspace(1, 2, len(idx))
    bars = pd.DataFrame({"open": wave, "high": wave, "low": wave, "close": wave, "volume": 1.0}, index=idx)
    trades = run_multitf_backtest(daily, bars, days[0], days[-1], rsi_min_15m=0, **kw)[0]
    first = trades.loc[trades["Type"] == "Buy", "Date"].min()
    # 第 200 天（索引 199）收盤才有年線 → 隔天（索引 200）起才能進場
    assert days[200] <= first < days[201]


def test_no_daily_filter_still_trades_early():
    from strategy.swing import run_multitf_backtest
    days = pd.date_range("2025-01-01", periods=5, freq="D")
    daily = pd.DataFrame({"close": 100.0, "SMA_200": np.nan}, index=days)
    idx = pd.date_range(days[0], periods=96 * 5, freq="15min")
    c = 100 * 1.001 ** np.arange(len(idx))
    bars = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=idx)
    trades = run_multitf_backtest(daily, bars, days[0], days[-1], rsi_min_15m=0, daily_use_sma200=False)[0]
    assert trades["Date"].iloc[0] < days[2]
