# -*- coding: utf-8 -*-
"""2026-11-16 抓蟲清單的低嚴重度舊案 11 條（2026-12-26 修）。

全部離線：網路函式一律替身，不會送出任何推播。每一條都是「舊程式會錯」的情境。
"""
import math
import sqlite3
import types
from datetime import datetime, timezone

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest


# ── B4 No.16 資費抓不到：不可用亂數判過熱 ───────────────────────────────
def _resolve(rate):
    from service.overview import resolve_overview_metrics
    from service.realtime import RealtimeData
    rt = RealtimeData(price=100.0, funding_rate=rate,
                      funding_rate_source="Binance" if rate is not None else None)
    return resolve_overview_metrics(rt, fallback_price=100.0, rsi14=50.0, sma50=90.0)


def test_missing_funding_is_none_not_random():
    m = _resolve(None)
    assert m.funding_rate is None and m.funding_is_real is False
    assert _resolve(0.0).funding_rate == 0.0 and _resolve(0.0).funding_is_real   # 真的 0 要留著
    assert _resolve(0.03).funding_rate == 0.03


def test_missing_funding_scores_as_no_data():
    from core.relative_high import _score_derivatives
    from core.relative_low import _score_derivatives_low
    for f in (_score_derivatives, _score_derivatives_low):
        r = f(_resolve(None).funding_rate, None)
        assert r["score"] == 0 and "資費 ⚪ 無資料" in r["label"]


# 波段頁：六項裡除了資費以外全部通過，over 用來改欄位。
# （AppTest 會把函式本體存成暫存檔再執行，Windows 上本體內不可有中文，否則整頁空白）
def _swing_app(funding, over):
    import numpy as np
    import pandas as pd
    import handler.tab_swing as sw
    idx = pd.date_range("2026-01-01", periods=120, freq="D")
    c = np.linspace(100.0, 120.0, 120)
    df = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c}, index=idx)
    for k, v in {"EMA_20": 119.0, "SMA_50": 110.0, "SMA_200": 90.0, "RSI_14": 60.0, "ADX": 30.0,
                 "MACD_12_26_9": 2.0, "MACDs_12_26_9": 1.0, "MACDh_12_26_9": 1.0, "ATR": 2.0,
                 "BB_Upper": 130.0, "BB_Lower": 105.0, **over}.items():
        df[k] = v
    sw.render(df, df.iloc[-1], funding, {"cex_flow": 0, "liq_map": []}, current_price=120.0)


def _run_swing(funding, **over):
    at = AppTest.from_function(_swing_app, kwargs={"funding": funding, "over": over}, default_timeout=60)
    at.run()
    assert not at.exception, at.exception
    assert at.metric, "頁面沒有畫出來"
    text = "\n".join(e.value for kind in ("markdown", "success", "warning", "info", "error")
                     for e in getattr(at, kind))
    return at, text


def test_swing_missing_funding_shows_no_data():
    _, text = _run_swing(None)
    assert "⚠️ 無資料" in text and "⚠️ 過熱" not in text
    assert "只缺資金費率" in text and "買進訊號 (BUY)" not in text   # 缺一項不算六項全過


def test_swing_missing_funding_stays_quiet_when_other_conditions_fail():
    _, text = _run_swing(None, ADX=10.0)
    assert "只缺資金費率" not in text and "HOLD / WAIT" in text


@pytest.mark.parametrize("rate,buy", [(0.0, True), (0.0499, True), (0.05, False), (0.08, False)])
def test_swing_buy_rule_unchanged_with_real_funding(rate, buy):
    _, text = _run_swing(rate)
    assert ("買進訊號 (BUY)" in text) is buy
    assert ("⚠️ 過熱" in text) is (not buy) and "無資料" not in text


# ── B4 No.17 本金 0、跌破防守線的虧損文字 ──────────────────────────────
def test_position_calculator_rejects_zero_capital():
    at, _ = _run_swing(0.01)
    cap = next(n for n in at.number_input if n.label == "總本金 (USDT)")
    assert cap.min == 1
    cap.set_value(1)
    at.button[0].click().run()
    assert not at.exception, at.exception


def test_loss_text_when_price_below_stop():
    def delta(**over):
        at, _ = _run_swing(0.01, **over)
        return next(m.delta for m in at.metric if m.label.startswith("建議防守價"))
    assert delta(SMA_50=108.0) == "預計虧損幅度 -10.00%"
    assert delta(SMA_50=126.0) == "現價已低於防守價 5.00%"


# ── B3 No.5 地板為 0／NaN：跳過那一列，卡片照建 ─────────────────────────
@pytest.mark.parametrize("bad", [0, 0.0, -5.0, float("nan"), None])
def test_floor_box_skips_unusable_floor(bad):
    from service.notification.builders import _build_floor_support_box as box
    s = {"floor_ma200w": bad, "floor_power_law": 50.0, "floor_miner_cost": 200.0, "current_price": 100.0}
    text = str(box(s))
    assert "200週均線" not in text and "nan" not in text
    assert "+100.0%" in text and "-50.0%" in text
    assert box({**s, "floor_power_law": bad, "floor_miner_cost": bad}) is None
    assert box({**s, "current_price": float("nan")}) is None


# ── B3 No.7 結束日要含整天，且不多讀隔天 ───────────────────────────────
def test_read_15m_includes_whole_end_day(tmp_path, monkeypatch):
    import service.local_db_reader as r
    for year, start in ((2025, "2025-12-30"), (2026, "2026-01-01")):
        idx = pd.date_range(start, periods=96 * 2, freq="15min", tz="UTC")
        with sqlite3.connect(tmp_path / f"btcusdt_15m_{year}.db") as con:
            pd.DataFrame({"open_time": [int(t.timestamp() * 1000) for t in idx], "open": 1.0, "high": 1.0,
                          "low": 1.0, "close": 1.0, "volume": 1.0}).to_sql("klines", con, index=False)
        con.close()
    monkeypatch.setattr(r, "DB_DIR", str(tmp_path))
    read = r.read_btc_15m.__wrapped__
    d = read("2025-12-31", "2025-12-31")
    assert len(d) == 96 and str(d.index[-1]) == "2025-12-31 23:45:00"   # 舊版只有 1 根；跨年也不多讀
    assert len(read("2025-12-31", "2026-01-01")) == 192


# ── B4 No.4 買低距離的分母改成現價 ─────────────────────────────────────
def test_ladder_distance_uses_spot_for_both_sides(monkeypatch):
    import strategy.dual_invest as di
    monkeypatch.setattr(di, "get_dynamic_risk_free_rate", lambda: 0.04)
    row = pd.Series({"ATR": 5.0, "close": 100.0, "BB_Upper": 105.0, "BB_Lower": 95.0})
    for side, sign in (("SELL_HIGH", 1), ("BUY_LOW", -1)):
        for t in di.calculate_ladder_strategy(row, side):
            assert t["Distance"] > 0
            assert 100.0 * (1 + sign * t["Distance"] / 100) == pytest.approx(t["Strike"])


# ── B4 No.5 日頻 Sharpe 用 365 天年化 ───────────────────────────────────
def _daily(n=400, seed=3):
    idx = pd.date_range("2024-01-01", periods=n, freq="D")
    c = 100 * np.exp(np.cumsum(np.random.default_rng(seed).normal(0.002, 0.02, n)))
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c}, index=idx)


def test_swing_sharpe_annualised_by_365(monkeypatch):
    import strategy.swing as s
    df = _daily()
    for k, v in {"SMA_200": 1.0, "SMA_50": 1.0, "EMA_20": 1.0, "RSI_14": 60.0, "ADX": 30.0,
                 "MACD_12_26_9": 2.0, "MACDs_12_26_9": 1.0}.items():
        df[k] = v
    # 進場後一路抱到底、零成本 → 權益＝收盤價，Sharpe 可以手算
    monkeypatch.setattr(s, "compute_entry_mask", lambda d, *a, **k: pd.Series(True, index=d.index))
    monkeypatch.setattr(s, "compute_exit_mask", lambda d, *a, **k: pd.Series(False, index=d.index))
    _, final, _, n, _, stats = s.run_swing_strategy_backtest(
        df, df.index[0], df.index[-1], fee_rate=0.0, slippage_rate=0.0)
    # 訊號延一天：第一天空手（報酬 0），第二天開盤＝收盤價買進（報酬 0），之後與收盤價同步
    assert n == 1 and final == pytest.approx(10_000 * df["close"].iloc[-1] / df["close"].iloc[1])
    r = df["close"].pct_change().dropna()
    r.iloc[0] = 0.0
    assert stats["sharpe"] == pytest.approx(r.mean() / r.std() * math.sqrt(365))


# ── B4 No.6 只有一筆未平倉：筆數是 1 不是 0 ─────────────────────────────
def test_multitf_counts_single_open_trade():
    from strategy.swing import run_multitf_backtest
    days = pd.date_range("2026-01-01", periods=3, freq="D")
    daily = pd.DataFrame({"close": 100.0, "SMA_200": 50.0}, index=days)
    idx = pd.date_range("2026-01-01", periods=96 * 3, freq="15min")
    c = 100 * 1.001 ** np.arange(len(idx))                       # 一路漲：進場後不會出場
    bars = pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "volume": 1.0}, index=idx)
    trades, _, roi, n, _, stats = run_multitf_backtest(daily, bars, days[0], days[-1], rsi_min_15m=40)
    assert list(trades["Type"]) == ["Buy"] and roi > 0
    assert n == 1 and stats["win_rate"] == 100.0 and stats["open_pnl_pct"] > 0   # 2026-12-31 起未平倉也計入勝率


# ── B4 No.10／11 Walk-Forward 標籤與說明 ───────────────────────────────
def _wf_app():
    import numpy as np
    import pandas as pd
    import handler.components.backtest_walkforward as w
    idx = pd.date_range("2024-01-01", periods=900, freq="D")
    c = np.linspace(100.0, 200.0, 900)
    w.render(pd.DataFrame({"open": c, "high": c, "low": c, "close": c, "SMA_50": c,
                           "SMA_200": c, "EMA_20": c, "RSI_14": 60.0, "ATR": 1.0}, index=idx))


def test_walkforward_label_sign_and_help(monkeypatch):
    import handler.components.backtest_walkforward as w
    trades = pd.DataFrame({"entry_date": ["2026-01-02", "2026-02-02"], "exit_date": ["2026-01-20", "2026-02-20"],
                           "entry_price": [150.0, 160.0], "exit_price": [142.0, 180.0], "pnl_pct": [-5.3, 12.4]})
    fake = types.SimpleNamespace(run_walkforward=lambda **k: {
        "final_balance": 1.0, "stock_return": 0.0, "benchmark_return": 0.0, "alpha": 0.0, "trade_count": 2,
        "win_rate": 50.0, "sharpe": 0.0, "max_drawdown": 0.0, "trades": trades})
    monkeypatch.setattr(w, "WalkForwardBacktester", lambda: fake)
    figs = []
    monkeypatch.setattr(w.st, "plotly_chart", lambda fig, **k: figs.append(fig))
    at = AppTest.from_function(_wf_app, default_timeout=60).run()
    at.button(key="wf_run").click().run()
    assert not at.exception, at.exception
    entry = next(t for t in figs[-1].data if t.name == "進場")
    assert list(entry.text) == ["-5", "+12"]
    assert "進場價（當日開盤）-" in at.slider(key="wf_atr_sl").help
    assert "進場價（當日開盤）+" in at.slider(key="wf_atr_tp").help


# ── B4 No.12 指標沒算出來時，牛市雷達分頁不可當掉 ───────────────────────
def _bull_app(drop):
    import numpy as np
    import pandas as pd
    import handler.components.backtest_bull_radar as b
    idx = pd.date_range("2023-01-01", periods=500, freq="D")
    c = np.linspace(100.0, 200.0, 500)
    df = pd.DataFrame({"close": c, "SMA_200": c - 20, "SMA_50": c - 5, "SMA_200_Slope": 1.0, "AHR999": 0.3},
                      index=idx)
    b.render(df.drop(columns=drop))


@pytest.mark.parametrize("drop,metrics,note", [
    ([], 4, None),
    (["AHR999"], 4, "AHR999 沒算出來"),
    (["SMA_200_Slope"], 0, "SMA_200_Slope"),
    (["SMA_200", "SMA_50", "SMA_200_Slope", "AHR999"], 0, "SMA_200、SMA_50"),
])
def test_bull_radar_survives_missing_indicators(drop, metrics, note):
    at = AppTest.from_function(_bull_app, kwargs={"drop": drop}, default_timeout=60).run()
    assert not at.exception, at.exception
    assert len(at.metric) == metrics
    notes = " ".join(e.value for e in list(at.warning) + list(at.caption) if e.value.startswith("⚠️"))
    assert (note in notes) if note else notes == ""


# ── B5 No.11 一則新聞沒時區，不可拖垮整批 ──────────────────────────────
def test_news_without_timezone_does_not_drop_the_batch(monkeypatch):
    import scripts.move_attribution as ma
    kw = ma.NEWS_KEYWORDS[0]

    def item(title, when):
        return f"<item><title>{title} {kw}</title><pubDate>{when}</pubDate></item>"
    rss = ("<rss><channel>" + item("naive", "Sat, 26 Dec 2026 03:00:00 -0000")
           + item("taipei", "Sat, 26 Dec 2026 12:00:00 +0800")
           + item("naive-out", "Sat, 26 Dec 2026 09:00:00 -0000")
           + item("broken", "not a date") + "</channel></rss>").encode()
    monkeypatch.setattr(ma, "_get", lambda *a, **k: types.SimpleNamespace(content=rss))
    t0, t1 = (datetime(2026, 12, 26, h, tzinfo=timezone.utc) for h in (2, 5))
    hits = ma.fetch_news(t0, t1)
    assert len(hits) == 6                                            # 三個來源 × 視窗內兩則
    assert {h[2].split()[0] for h in hits} == {"naive", "taipei"}
    assert min(h[0] for h in hits) == datetime(2026, 12, 26, 3, tzinfo=timezone.utc)   # -0000 當 UTC
