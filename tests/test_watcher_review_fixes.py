"""watcher.py 異族審查修正（2026-12-02，No.1～No.11、No.13）回歸測試。

對應紀錄：Obsidian\\Github\\Cow\\歷程\\20261202review_watcher異族審查_修正.md
不打網路：Yahoo／TWSE 請求一律 monkeypatch（requests.Session.get/post 直接丟例外或回假資料）。
render 相關測試用正式的 `UniversalMonitor.render`，只把清屏、K 線側欄輸出、響鈴、日誌換掉，
抓它組好的畫面列來斷言——不在測試裡複製一份 render 邏輯（那等於驗自己寫的副本）。
"""
import datetime
import sys
import time

import numpy as np
import pandas as pd
import pytest
import requests

sys.path.insert(0, ".")
import watcher  # noqa: E402
from watcher import UniversalMonitor, _plan_key, _is_transient_fetch_error, _week52_range  # noqa: E402
from core import watch_plan as wp  # noqa: E402
from core.indicators import calculate_technical_indicators  # noqa: E402
from core.relative_high_tw import vol_snapshot  # noqa: E402
from core.risk import atr_risk_rows  # noqa: E402
from service.ohlc_universal import classify_symbol, is_daily_bar_forming, trading_session  # noqa: E402

_INFO_US = {"kind": "us_stock", "display": "QQQ", "yahoo": "QQQ", "is_btc": False}
_INFO_TW = {"kind": "tw_stock", "display": "2330", "yahoo": "2330.TW", "is_btc": False}
_INFO_AX = {"kind": "intl_stock", "display": "BHP.AX", "yahoo": "BHP.AX", "is_btc": False}


def _utc_epoch(*args):
    return datetime.datetime(*args, tzinfo=datetime.timezone.utc).timestamp()


# 澳洲 AEDT（UTC+11）10:00–16:00：開盤 2026-12-02 10:00 AEDT ＝ 2026-12-01 23:00 UTC
_AX_META = {"exchangeTimezoneName": "Australia/Sydney",
            "currentTradingPeriod": {"regular": {"start": _utc_epoch(2026, 12, 1, 23, 0),
                                                 "end": _utc_epoch(2026, 12, 2, 5, 0)}}}


def _ohlcv(n=300, start="2025-01-01"):
    """合成日線（含 ATR 等指標，走正式 calculate_technical_indicators）。"""
    idx = pd.date_range(start, periods=n, freq="D")
    close = 100 + np.sin(np.arange(n) / 10) * 5 + np.arange(n) * 0.01
    df = pd.DataFrame({"open": close, "high": close + 1, "low": close - 1,
                       "close": close, "volume": [1_000_000.0] * n}, index=idx)
    return calculate_technical_indicators(df)


def _plan(sym="2330", stop=90.0):
    return wp._parse_one(sym, {"direction": "long", "entry": [95, 97], "stop": stop,
                               "targets": [130]})


def _render(m, df, monkeypatch, live, plans=None, journal=None, load_raises=None):
    """跑正式 render，回傳畫面左欄各列。"""
    out = {}
    monkeypatch.setattr(watcher.os, "system", lambda *a: 0)
    monkeypatch.setattr(watcher, "fetch_live_quote", lambda s: dict(live) if s == m.yahoo else {})
    if load_raises is not None:
        monkeypatch.setattr(watcher, "load_plans_cached",
                            lambda: (_ for _ in ()).throw(load_raises))
    else:
        monkeypatch.setattr(watcher, "load_plans_cached", lambda: (plans or {}, []))
    monkeypatch.setattr(watcher, "_print_with_kline", lambda left, *a, **k: out.setdefault("left", left))
    monkeypatch.setattr(watcher, "notify_beep", lambda: None)
    if journal is not None:
        monkeypatch.setattr(watcher, "journal_append", lambda rec: journal.append(rec))
    else:
        monkeypatch.setattr(watcher, "journal_append", lambda rec: None)
    m.render(df)
    return out["left"]


class _Raiser:
    """給 _render 的 journal 參數用：append 時丟例外（模擬日誌寫入途中失敗）。"""

    def __init__(self, fn):
        self.append = fn


def _line(left, needle):
    hits = [r for r in left if needle in r]
    assert hits, f"畫面找不到「{needle}」"
    return hits[0]


# ── No.1：首抓網路錯誤不可當「代號無效」──────────────────────────────────────

def _http_error(status):
    resp = requests.Response()
    resp.status_code = status
    return requests.HTTPError(f"HTTP {status}", response=resp)


def _wrapped(cause):
    try:
        raise RuntimeError("無資料：QQQ") from cause
    except RuntimeError as e:
        return e


@pytest.mark.parametrize("cause,transient", [
    (None, False),                                  # Yahoo 有回應但 result 空 → 真無資料
    (_http_error(404), False),                      # 明確查無代號
    (requests.ConnectionError("reset"), True),
    (requests.Timeout("timeout"), True),
    (_http_error(429), True),                       # 限流
    (_http_error(503), True),
])
def test_transient_classification_by_cause(cause, transient):
    e = RuntimeError("無資料：QQQ") if cause is None else _wrapped(cause)
    assert _is_transient_fetch_error(e) is transient


def test_first_fetch_network_error_retries_then_backs_out(monkeypatch):
    """實鏈：Yahoo 連線錯 → 正式 fetch_ohlc 包成 RuntimeError → run() 走暫時性重試（上限 3 次），
    不是第 1 次就印「代號可能有誤或已下市」。"""
    m = UniversalMonitor(dict(_INFO_US))
    calls = []

    def boom(self, url, **kw):
        calls.append(url)
        raise requests.ConnectionError("SSL 瞬斷")

    monkeypatch.setattr("requests.Session.get", boom)
    waits = []
    monkeypatch.setattr(watcher, "interruptible_wait", lambda s, nav=False: waits.append(s))
    assert m.run() == "back"
    assert len(calls) == 3 and waits == [10, 10]


def test_first_fetch_404_still_backs_out_immediately(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))
    monkeypatch.setattr(m, "_fetch", lambda: (_ for _ in ()).throw(_wrapped(_http_error(404))))
    waits = []
    monkeypatch.setattr(watcher, "interruptible_wait", lambda s, nav=False: waits.append(s))
    assert m.run() == "back" and waits == []


# ── No.2：52 週位置與 ATR 風控改吃即時價 ─────────────────────────────────────

def test_week52_range_merges_live_price():
    df = pd.DataFrame({"high": [505.0, 500.0], "low": [400.0, 450.0], "close": [500.0, 480.0]})
    assert _week52_range(df, 510.0) == (510.0, 400.0, 100.0)       # 盤中創高 → 高點＝現價
    hi, lo, pos = _week52_range(df, 480.0)                          # 區間內 → 極值不變
    assert (hi, lo) == (505.0, 400.0) and pos == pytest.approx(80 / 105 * 100)


def test_render_atr_and_position_use_live_price(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))
    df = _ohlcv()
    live_px = float(df["high"].tail(252).max()) + 20                # 盤中急拉創 52 週新高
    left = _render(m, df, monkeypatch, {"price": live_px, "ts": time.time()})
    assert "（位置 100%）" in _line(left, "52週高/低")
    want = atr_risk_rows(df, live_px, support=None)
    stale = atr_risk_rows(df, float(df["close"].iloc[-1]), support=None)
    assert want and want != stale
    assert any(want[0].strip() in r for r in left)                   # 基準價＝即時價
    assert not any(stale[0].strip() in r for r in left)


# ── No.3：海外股 forming 判定用交易所當地日期 ────────────────────────────────

def _ax_monitor(monkeypatch, meta=_AX_META):
    monkeypatch.setattr(watcher, "fetch_quote_meta", lambda s: dict(meta))
    return UniversalMonitor(dict(_INFO_AX))


def test_bar_date_converts_to_exchange_local_date(monkeypatch):
    m = _ax_monitor(monkeypatch)
    bar = pd.Timestamp("2026-12-01 23:00")                           # fetch_ohlc 口徑：UTC naive
    assert m._bar_date(bar) == datetime.date(2026, 12, 2)
    now = datetime.datetime(2026, 12, 2, 10, 15)                     # 雪梨當地盤中
    assert is_daily_bar_forming(m._bar_date(bar), False, now=now, session=m.session) is True
    # 對照：舊版直接取 UTC 日期 → 恆判「已結算」
    assert is_daily_bar_forming(bar.date(), False, now=now, session=m.session) is False
    us = UniversalMonitor(dict(_INFO_US))
    assert us._bar_date(bar) == datetime.date(2026, 12, 1)           # 非海外股口徑不變


def test_render_passes_local_date_to_forming(monkeypatch):
    m = _ax_monitor(monkeypatch)
    df = _ohlcv()
    df.index = df.index + pd.Timedelta(hours=23)                     # 每根都落在 UTC 23:00
    seen = []
    monkeypatch.setattr(watcher, "is_daily_bar_forming",
                        lambda d, *a, **k: seen.append(d) or False)
    _render(m, df, monkeypatch, {})
    assert seen == [(df.index[-1] + pd.Timedelta(hours=11)).date()]


# ── No.4：籌碼四源全 None 的空殼視為失敗 ────────────────────────────────────

_EMPTY_SHELL = {"margin": None, "institutional": None, "valuation": None, "tdcc": None,
                "as_of": "20261202"}


def _tw_monitor(monkeypatch, n=60):
    m = UniversalMonitor(dict(_INFO_TW))
    df = pd.DataFrame({"close": range(n), "volume": [100] * n},
                      index=pd.date_range("2026-01-01", periods=n, freq="D"))
    monkeypatch.setattr(watcher, "fetch_ohlc", lambda *a, **k: df)
    monkeypatch.setattr(watcher, "calculate_technical_indicators", lambda d: d)
    import service.tw_chip as tw_chip
    monkeypatch.setattr(tw_chip, "get_market_margin_ratio", lambda *a, **k: None)
    monkeypatch.setattr(tw_chip, "get_shares_outstanding", lambda *a, **k: 1000)
    return m, tw_chip


def test_empty_chip_shell_does_not_overwrite_previous(monkeypatch):
    m, tw_chip = _tw_monitor(monkeypatch)
    good = {"as_of": "20261201", "valuation": {"pe": 45.0, "pb": 6.0},
            "margin": None, "institutional": None, "tdcc": None}
    monkeypatch.setattr(tw_chip, "get_chip_bundle", lambda *a, **k: good)
    m._fetch()
    assert m._chip is good and m._chip_err is None
    m._next_daily_refresh_at = 0.0
    monkeypatch.setattr(tw_chip, "get_chip_bundle", lambda *a, **k: dict(_EMPTY_SHELL))
    m._fetch()
    assert m._chip is good                          # 舊的有效籌碼保留（估值不會被當 0 分）
    assert m._chip_err and "四源" in m._chip_err    # 畫面會標註本輪失敗


def test_empty_chip_shell_on_first_round_keeps_none(monkeypatch):
    m, tw_chip = _tw_monitor(monkeypatch)
    monkeypatch.setattr(tw_chip, "get_chip_bundle", lambda *a, **k: dict(_EMPTY_SHELL))
    m._fetch()
    assert m._chip is None                          # render 走通用軸 fallback 分支
    assert m._chip_err and "四源" in m._chip_err


def test_real_get_chip_bundle_offline_shell_is_rejected(monkeypatch):
    """實鏈：TWSE/TPEx/TDCC 全斷線時正式 get_chip_bundle 回空殼（不拋例外）——watcher 要擋下。"""
    m, tw_chip = _tw_monitor(monkeypatch)

    def boom(self, url, **kw):
        raise requests.ConnectionError("斷線")

    monkeypatch.setattr("requests.Session.get", boom)
    monkeypatch.setattr("requests.Session.post", boom)
    shell = tw_chip.get_chip_bundle("2330", "20991231", lookback=1)
    assert all(shell[k] is None for k in ("margin", "institutional", "valuation", "tdcc"))
    prev = {"as_of": "20261201", "valuation": {"pe": 13.0}}
    m._chip = prev
    m._fetch()                                      # 走正式 get_chip_bundle（未 mock）
    assert m._chip is prev and m._chip_err and "四源" in m._chip_err


# ── No.5：計畫 key 正規化 ───────────────────────────────────────────────────

@pytest.mark.parametrize("raw,key", [("2330.TW", "2330"), ("2330", "2330"), ("btc-usd", "BTCUSDT"),
                                     ("ETHUSD", "ETHUSDT"), ("qqq", "QQQ"), ("", "")])
def test_plan_key_normalizes_aliases(raw, key):
    assert _plan_key(raw) == key


def test_background_skips_self_alias(monkeypatch):
    m = UniversalMonitor(dict(_INFO_TW))
    calls = []
    monkeypatch.setattr(watcher, "fetch_live_quote", lambda s: calls.append(s) or {})
    m._background_events("2330", {"2330.TW": _plan("2330.TW"), "QQQ": _plan("QQQ")})
    assert calls == ["QQQ"]                         # 本標的別名不再被當背景標的重複抓價


def test_render_finds_plan_by_alias_and_keeps_snapshot(monkeypatch):
    m = UniversalMonitor(dict(_INFO_TW))
    df = _ohlcv()
    journal = []
    left = _render(m, df, monkeypatch, {"price": 89.0, "ts": time.time()},
                   plans={"2330.TW": _plan("2330.TW", stop=90.0)}, journal=journal)
    assert any("交易計畫" in r for r in left)
    stops = [r for r in journal if r["event"] == "stop"]
    assert stops and stops[0]["trend"] is not None  # 本標的事件附了訊號快照


# ── No.6：快取年齡與重試計時分欄；短表也退避 ─────────────────────────────────

def test_stale_age_reflects_real_cache_age(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(watcher.time, "time", lambda: clock["t"])
    monkeypatch.setattr(watcher, "calculate_technical_indicators", lambda d: d)
    monkeypatch.setattr(watcher, "fetch_ohlc", lambda *a, **k: _ohlcv(60))
    m._fetch()                                      # t0 首抓成功
    monkeypatch.setattr(watcher, "fetch_ohlc",
                        lambda *a, **k: (_ for _ in ()).throw(ConnectionError("Yahoo 503")))
    for minute in range(60, 361):                   # 之後 6 小時每分鐘一輪
        clock["t"] = 1_000_000.0 + minute * 60
        m._fetch()
    assert "沿用 3" in m._stale_note and "分鐘前快取" in m._stale_note
    age = int(m._stale_note.split("沿用 ")[1].split(" 分鐘")[0])
    assert age >= 355                               # 舊版永遠顯示 60


def test_short_refresh_marks_stale_and_backs_off(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))
    clock = {"t": 1_000_000.0}
    monkeypatch.setattr(watcher.time, "time", lambda: clock["t"])
    monkeypatch.setattr(watcher, "calculate_technical_indicators", lambda d: d)
    monkeypatch.setattr(watcher, "fetch_ohlc", lambda *a, **k: _ohlcv(60))
    good = m._fetch()
    calls = []
    monkeypatch.setattr(watcher, "fetch_ohlc", lambda *a, **k: calls.append(1) or _ohlcv(10))
    for i in range(10):                             # 屆期後 10 輪、每輪 60 秒
        clock["t"] = 1_000_000.0 + m.DAILY_REFRESH_SEC + i * 60
        assert m._fetch() is good
    assert len(calls) == 2                          # 第 0 輪＋5 分鐘後一次（舊版 10 次）
    assert m._stale_note and "10 根" in m._stale_note


# ── No.7：告警狀態兩階段提交 ────────────────────────────────────────────────

def test_alert_state_not_committed_when_journal_fails(monkeypatch):
    m = UniversalMonitor(dict(_INFO_TW))
    df = _ohlcv()
    plans = {"2330": _plan("2330", stop=90.0)}
    def bad_journal(rec):
        raise TypeError("not JSON serializable")

    with pytest.raises(TypeError):
        _render(m, df, monkeypatch, {"price": 89.0, "ts": time.time()}, plans=plans,
                journal=_Raiser(bad_journal))
    assert m._alert_state.get("2330", {}).get("armed_stop", True) is True   # 停損仍武裝
    journal = []
    _render(m, df, monkeypatch, {"price": 89.0, "ts": time.time()}, plans=plans, journal=journal)
    assert any(r["event"] == "stop" for r in journal)                        # 下一輪照樣告警
    assert m._alert_state["2330"]["armed_stop"] is False


def test_background_symbol_exception_isolated(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))

    def quote(s):
        if s == "BAD":
            raise KeyError("meta")
        return {"price": 89.0}

    monkeypatch.setattr(watcher, "fetch_live_quote", quote)
    evs = m._background_events("QQQ", {"BAD": _plan("BAD"), "NVDA": _plan("NVDA", stop=90.0)})
    assert [e["symbol"] for e in evs] == ["NVDA"]


# ── No.8：即時量的日期／快取／單位，量能母體起算日 ─────────────────────────────

def test_zero_volume_is_a_real_reading_not_cache(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))
    now = time.time()
    m._last_live_vol, m._last_live_vol_ts, m._last_live_vol_day = 35_000_000, now - 30, m._today()
    vol, note, _ = m._resolve_volume({"price": 1.0, "ts": now, "volume": 0}, now=now)
    assert vol == 0                                 # 舊版回 35,000,000（昨量充今量）


def test_volume_cache_dropped_across_day_and_after_max_age(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))
    now = time.time()
    yday = m._today() - datetime.timedelta(days=1)
    m._last_live_vol, m._last_live_vol_ts, m._last_live_vol_day = 35_000_000, now - 30, yday
    assert m._resolve_volume({"price": 1.0, "ts": now}, now=now)[0] is None          # 跨日作廢
    m._last_live_vol, m._last_live_vol_ts, m._last_live_vol_day = 35_000_000, now - 601, None
    assert m._resolve_volume({}, now=now)[0] is None                                 # 逾 10 分作廢
    m._last_live_vol, m._last_live_vol_ts, m._last_live_vol_day = 35_000_000, now - 30, m._today()
    assert m._resolve_volume({"price": 1.0, "ts": now}, now=now)[0] == 35_000_000    # 單次 blip 仍沿用


def test_volume_label_uses_quote_date_not_today(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))
    df = _ohlcv()
    old_ts = time.time() - 3 * 86400                 # 三天前的收盤報價（週末／開盤前情境）
    left = _render(m, df, monkeypatch, {"price": 100.0, "ts": old_ts, "volume": 1_200_000})
    ratio = _line(left, "量比")
    assert "｜今日" not in ratio
    assert f"｜{m._quote_day(old_ts):%m-%d} 1,200,000 股" in ratio
    left2 = _render(m, df, monkeypatch, {"price": 100.0, "ts": time.time(), "volume": 1_200_000})
    assert "｜今日 1,200,000 股" in _line(left2, "量比")


def test_vol_snapshot_pop_start_and_render_since(monkeypatch):
    df = _ohlcv()
    df.loc[df.index[:10], "volume"] = np.nan          # 早年無量列
    snap = vol_snapshot(df)
    assert snap["pop_start"] == df.index[10 + 5 - 1]   # 剔無量 10 根＋5 日暖機
    m = UniversalMonitor(dict(_INFO_US))
    left = _render(m, df, monkeypatch, {})
    assert f"母體＝{df.index[14].date()} 起" in _line(left, "量能分位")


@pytest.mark.parametrize("yahoo,unit", [("QQQ", "股"), ("^TWII", ""), ("ES=F", ""), ("2330.TW", "股")])
def test_volume_unit_not_shares_for_index_futures(yahoo, unit):
    m = UniversalMonitor({"kind": "us_stock", "display": yahoo, "yahoo": yahoo, "is_btc": False})
    assert m.vol_unit == unit


# ── No.9：海外股時段抓不到時之後重抓 ────────────────────────────────────────

def test_intl_session_retried_on_render(monkeypatch):
    m = _ax_monitor(monkeypatch, meta={})             # 建構時 meta 瞬斷
    assert m.session is None
    monkeypatch.setattr(watcher, "fetch_quote_meta", lambda s: dict(_AX_META))
    _render(m, _ohlcv(), monkeypatch, {})
    assert m.session and m.session["tz"] == "Australia/Sydney"


def test_intl_session_hourly_refresh_keeps_old_on_failure(monkeypatch):
    m = _ax_monitor(monkeypatch)
    old = m.session
    monkeypatch.setattr(watcher, "fetch_quote_meta", lambda s: {})
    monkeypatch.setattr(watcher, "fetch_ohlc", lambda *a, **k: _ohlcv(60))
    monkeypatch.setattr(watcher, "calculate_technical_indicators", lambda d: d)
    m._fetch()
    assert m.session == old                         # 抓不到不退回 None


# ── No.10：計畫檔頂層非物件 ─────────────────────────────────────────────────

@pytest.mark.parametrize("text", ['[{"symbol": "2330"}]', "null", '"x"', "3"])
def test_load_plans_rejects_non_object_top_level(tmp_path, text):
    f = tmp_path / "watch_plan.json"
    f.write_text(text, encoding="utf-8")
    plans, errors = wp.load_plans(str(f))
    assert plans == {} and errors and "頂層須為物件" in errors[0]


def test_render_survives_plan_loader_exception(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))
    left = _render(m, _ohlcv(), monkeypatch, {"price": 100.0, "ts": time.time()},
                   load_raises=AttributeError("'list' object has no attribute 'items'"))
    assert any("watch_plan.json 載入失敗" in r for r in left)


# ── No.11：重試等待忽略 e 鍵；新股直接回選單 ─────────────────────────────────

def test_exec_key_during_retry_is_ignored(monkeypatch):
    m = UniversalMonitor(dict(_INFO_US))
    fetches = []
    monkeypatch.setattr(m, "_fetch", lambda: fetches.append(1) or (_ for _ in ()).throw(ValueError("x")))
    monkeypatch.setattr(watcher, "interruptible_wait", lambda s, nav=False: "exec")
    assert m.run() == "back"                        # 舊版第一次等待就回傳 "exec"
    assert len(fetches) == m.MAX_TRANSIENT_FAILS


def test_new_listing_short_history_backs_out_with_count(monkeypatch, capsys):
    """正式 calculate_technical_indicators 不 mock：20 根原始日線送進去會拋例外，
    _fetch 必須在指標計算前就以根數擋下，否則新股又被當成暫時性錯誤重試。"""
    m = UniversalMonitor(dict(_INFO_US))
    n = 20
    raw = pd.DataFrame({"open": [10.0] * n, "high": [11.0] * n, "low": [9.0] * n,
                        "close": [10.0] * n, "volume": [1000.0] * n},
                       index=pd.date_range("2026-11-01", periods=n, freq="D"))
    monkeypatch.setattr(watcher, "fetch_ohlc", lambda *a, **k: raw)
    waits = []
    monkeypatch.setattr(watcher, "interruptible_wait", lambda s, nav=False: waits.append(s))
    assert m.run() == "back" and waits == []
    assert "僅 20 根" in capsys.readouterr().out


# ── No.13：USD／USDT 空 base ────────────────────────────────────────────────

def test_classify_bare_usd_is_us_stock():
    info = classify_symbol("USD")
    assert info["kind"] == "us_stock" and info["display"] == "USD" and info["yahoo"] == "USD"


@pytest.mark.parametrize("raw", ["USDT", "-USD", "usdt"])
def test_classify_quote_unit_only_raises(raw):
    with pytest.raises(ValueError):
        classify_symbol(raw)


@pytest.mark.parametrize("raw,base", [("ETHUSD", "ETH"), ("SOLUSDT", "SOL"), ("DOGE-USD", "DOGE")])
def test_classify_crypto_base_never_empty(raw, base):
    info = classify_symbol(raw)
    assert info["kind"] == "crypto" and info["base"] == base


def test_main_rejects_bare_usdt_without_building_monitor(monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["watcher.py", "USDT"])
    built = []
    monkeypatch.setattr(watcher, "_build_monitor", lambda info: built.append(info))
    monkeypatch.setattr(watcher, "_prompt_symbol", lambda: (_ for _ in ()).throw(EOFError()))
    assert watcher.main() is None
    assert built == [] and "[錯誤]" in capsys.readouterr().out


def test_trading_session_fixture_sane():
    s = trading_session(_AX_META)
    assert s == {"tz": "Australia/Sydney", "open": datetime.time(10, 0), "close": datetime.time(16, 0)}


# ── No.4 後續：籌碼失敗後短週期重試（不等每小時日線刷新）──────────────────────

def test_chip_failure_retries_on_short_cycle_without_refetching_daily(monkeypatch):
    m, tw_chip = _tw_monitor(monkeypatch)
    daily_calls = []
    df = watcher.fetch_ohlc()
    monkeypatch.setattr(watcher, "fetch_ohlc", lambda *a, **k: daily_calls.append(1) or df)
    chip_calls = []
    good = {"as_of": "20261201", "valuation": {"pe": 45.0}, "margin": None,
            "institutional": None, "tdcc": None}
    replies = [dict(_EMPTY_SHELL), dict(_EMPTY_SHELL), good]
    monkeypatch.setattr(tw_chip, "get_chip_bundle",
                        lambda *a, **k: chip_calls.append(1) or replies[len(chip_calls) - 1])
    m._fetch()                                      # 首輪：日線成功、籌碼空殼
    assert m._chip is None and m._chip_err and m._next_chip_retry_at > time.time()
    m._fetch()                                      # 重試窗口未到 → 不打籌碼、不打日線
    assert len(chip_calls) == 1 and len(daily_calls) == 1
    m._next_chip_retry_at = 0.0                     # 模擬 CHIP_RETRY_SEC 已過
    m._fetch()                                      # 仍空殼 → 再排下一次
    assert len(chip_calls) == 2 and m._chip is None and m._next_chip_retry_at > time.time()
    m._next_chip_retry_at = 0.0
    m._fetch()                                      # 恢復 → 補上籌碼、清旗標
    assert m._chip is good and m._chip_err is None and m._next_chip_retry_at == 0.0
    assert len(daily_calls) == 1                    # 全程沒有提前重抓 10 年日線
    m._fetch()                                      # 成功後不再額外打籌碼
    assert len(chip_calls) == 3


# ── No.1 殘留：.TW／.TWO 多候選時暫時性錯誤優先保留 ─────────────────────────

@pytest.mark.parametrize("tw_err,two_err,transient", [
    (requests.Timeout("逾時"), _http_error(404), True),       # 上市逾時、上櫃查無 → 仍是網路問題
    (_http_error(404), requests.Timeout("逾時"), True),
    (_http_error(404), _http_error(404), False),              # 兩邊都查無 → 代號無效
])
def test_fetch_ohlc_keeps_transient_cause_across_tw_candidates(monkeypatch, tw_err, two_err, transient):
    import service.ohlc_universal as ou
    monkeypatch.setattr(ou, "_RESOLVED", {})

    def fake_get(self, url, **kw):
        raise two_err if url.endswith(".TWO") else tw_err

    monkeypatch.setattr("requests.Session.get", fake_get)
    with pytest.raises(RuntimeError) as ei:
        ou.fetch_ohlc("2330.TW")
    assert _is_transient_fetch_error(ei.value) is transient


# ── 台股抄底雷達撤下（2026-12-25）：不顯示、不進合成行動 ─────────────────────
def test_tw_low_radar_not_shown_and_not_in_action(monkeypatch):
    """籌碼給到舊抄底接近滿分（融資暴減、法人大買、PE/PB 極低）、趨勢給多頭：
    舊版會因抄底 ≥54 出「回踩加倉 70–100%」；撤下後只看趨勢×逃頂。"""
    m = UniversalMonitor(dict(_INFO_TW))
    m._chip = {"valuation": {"pe": 8, "pb": 0.9}, "margin": {"fin_chg_pct": -6.0},
               "institutional": {"total_net": 300_000_000}, "tdcc": None, "as_of": "2026-12-24"}
    monkeypatch.setattr(watcher, "compute_trend_score", lambda *a, **k: (
        35, {k2: {"score": 0, "max": 25, "label": "", "value": ""} for k2 in
             ("ma_structure", "macd", "slope", "adx")}))
    df = _ohlcv()
    df["RSI_14"] = 18.0
    from core.relative_low_tw import compute_relative_low_tw
    assert compute_relative_low_tw(df.iloc[-1], df, chip=m._chip)[0] >= 54    # 情境真的會觸發舊錯
    text = chr(10).join(_render(m, df, monkeypatch, {"price": 100.0, "ts": time.time()}))
    assert "逃頂訊號" in text or "逃頂  " in text
    assert "抄底  " not in text and "抄底訊號" not in text
    assert "回踩加倉" not in text and "順勢持有" in text
    assert "抄底分數已撤下" in text


def test_tw_panel_shows_reachable_max_and_uses_institution_day(monkeypatch):
    """虧損股沒有本益比 → 標可得上限；法人單獨沿用舊的一天 → 均量跟著截到那一天。"""
    m = UniversalMonitor(dict(_INFO_TW))
    df = _ohlcv()
    df["RSI_14"] = 50.0
    day = df.index[-3].strftime("%Y%m%d")
    m._chip = {"valuation": {"pe": None, "pb": 2.5}, "margin": {"fin_chg_pct": 0.0},
               "institutional": {"total_net": -10}, "tdcc": {"retail_pct": 10.0}, "as_of": "20991231"}
    m._chip_dates = {"institutional": day}
    seen = {}
    real = watcher.compute_relative_high_tw

    def spy(*a, **k):
        seen.update(k["chip"])
        return real(*a, **k)
    monkeypatch.setattr(watcher, "compute_relative_high_tw", spy)
    text = chr(10).join(_render(m, df, monkeypatch, {"price": 100.0, "ts": time.time()}))
    assert "可得≤92" in text and seen["inst_as_of"] == day
    m._chip["valuation"]["pe"] = 20.0
    assert "可得≤" not in chr(10).join(_render(m, df, monkeypatch, {"price": 100.0, "ts": time.time()}))
