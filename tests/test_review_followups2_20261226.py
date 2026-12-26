# -*- coding: utf-8 -*-
"""v3.85 審查另外找到的四個問題（2026-12-26 修，v3.86）。全部離線，不會推播。"""
import os
import types

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from tests.test_old_low_fixes_20261226 import _run_swing
from tests.test_review_followups_20261226 import _line_summary, _raw

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUY_TEXT = "絕佳進場買點"


# ── 1. 波段頁：寫買點時不可同時是賣出訊號 ──────────────────────────────
@pytest.mark.parametrize("rate", [0.01, 0.08, None])
def test_no_buy_text_below_stop(rate):
    _, text = _run_swing(rate, SMA_50=126.0)              # 現價 120，五項全過但低於 SMA50
    assert "賣出訊號 (SELL)" in text and BUY_TEXT not in text
    assert "現價低於防守線 (SMA 50)，先不進場" in text


@pytest.mark.parametrize("sma50,sell", [(119.9, False), (120.0, False), (120.1, True)])
def test_buy_text_boundary_matches_sell_rule(sma50, sell):
    _, text = _run_swing(0.01, SMA_50=sma50)
    assert ("賣出訊號 (SELL)" in text) is sell
    assert (BUY_TEXT in text) is (not sell)
    assert ("買進訊號 (BUY)" in text) is (not sell)


def test_nan_funding_reads_as_no_data_everywhere():
    _, text = _run_swing(float("nan"))
    assert "⚠️ 無資料" in text and "過熱" not in text and "資金費率無資料，先確認費率再進場" in text
    assert BUY_TEXT not in text and "買進訊號 (BUY)" not in text


def test_missing_stop_value_is_not_a_sell():
    _, text = _run_swing(0.01, SMA_50=float("nan"))       # 防守線缺值：照舊不算跌破
    assert "賣出訊號 (SELL)" not in text and BUY_TEXT in text


# ── 2. LINE 日報：策略建議要看資費 ─────────────────────────────────────
def test_preview_script_uses_same_advice():
    """手動預覽腳本是 LINE 日報的複本：買點文字只能來自共用函式。"""
    for f in ("daily_line_notify.py", "test_flex_message.py"):
        with open(os.path.join(ROOT, "scripts", f), encoding="utf-8") as h:
            src = h.read()
        assert BUY_TEXT not in src
        call = " ".join(src[src.index("= resonance_advice("):].split())
        assert call.startswith('= resonance_advice( latest_funding, '
                               'broken_stop="SMA 50" if current_price < sma50 else "")')


@pytest.mark.parametrize("rate,want", [
    (0.0499, BUY_TEXT), (0.0, BUY_TEXT), (-0.01, BUY_TEXT),
    (0.05, "資金費率過熱，先不進場"), (0.08, "資金費率過熱，先不進場"),
    (None, "資金費率無資料，先確認費率再進場"),
    (float("nan"), "資金費率無資料，先確認費率再進場"),
])
def test_line_advice_follows_funding(monkeypatch, rate, want):
    s = _line_five_pass(monkeypatch, rate)
    assert want in s["swing_advice"]
    assert (BUY_TEXT in s["swing_advice"]) is (want == BUY_TEXT)


@pytest.mark.parametrize("ratio,below,rate", [
    (0.9, False, 0.01), (1.0, False, 0.01), (1.0001, True, 0.01), (1.05, True, 0.01),
    (1.05, True, 0.08), (1.05, True, None), (float("nan"), False, 0.01),
])
def test_line_advice_follows_stop(monkeypatch, ratio, below, rate):
    """SMA50 ＝ 現價 × ratio。低於防守線優先於資費，與波段頁同順序。"""
    if ratio != ratio:                       # SMA50 缺值時 LINE 不算多頭排列，本來就走不到買點
        assert BUY_TEXT not in _line_five_pass(monkeypatch, rate, ratio)["swing_advice"]
        return
    text = _line_five_pass(monkeypatch, rate, ratio)["swing_advice"]
    assert ("現價低於防守線 (SMA 50)，先不進場" in text) is below
    assert (BUY_TEXT in text) is (not below and rate == 0.01)


def _line_five_pass(monkeypatch, rate, sma50_ratio=0.9):
    import scripts.daily_line_notify as d
    real = d.calculate_technical_indicators

    def five_pass(df):
        df = real(df)
        c = df["close"]
        for k, v in {"EMA_20": c / 1.01, "SMA_50": c * sma50_ratio, "SMA_200": c * 0.5, "RSI_14": 60.0,
                     "MACD": 2.0, "MACD_Signal": 1.0, "ADX_14": 30.0}.items():
            df[k] = v
        return df
    monkeypatch.setattr(d, "calculate_technical_indicators", five_pass)
    return _line_summary(monkeypatch, rate, None)[0]


# ── 3. 指標整組算失敗：回測分頁不給按、引擎不悄悄拿掉濾網 ──────────────
# （AppTest 會把函式本體存成暫存檔再執行，Windows 上本體內不可有中文）
def _backtest_app(name, drop):
    import importlib
    import numpy as np
    import pandas as pd
    from core.indicators import calculate_technical_indicators
    idx = pd.date_range("2024-01-01", periods=700, freq="D")
    c = 100 + 20 * np.sin(np.arange(700) / 25.0) + np.arange(700) / 10.0
    df = pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1.0}, index=idx)
    if drop != "all":
        df = calculate_technical_indicators(df).drop(columns=drop)
    importlib.import_module("handler.components.backtest_" + name).render(df)


def _run_backtest(name, drop):
    at = AppTest.from_function(_backtest_app, kwargs={"name": name, "drop": drop}, default_timeout=60).run()
    assert not at.exception, at.exception
    return at


@pytest.mark.parametrize("name", ["swing", "dual", "multitf", "walkforward", "radar"])
def test_backtest_tab_stops_without_indicators(name):
    at = _run_backtest(name, "all")
    assert any("無法回測" in w.value for w in at.warning)
    assert not at.button, "缺指標時不該還有按鈕可按"


@pytest.mark.parametrize("name", ["multitf", "radar"])
def test_guard_does_not_block_normal_data(monkeypatch, name):
    import handler.components.backtest_multitf as m
    monkeypatch.setattr(m, "has_local_data", lambda: True)
    at = _run_backtest(name, [])
    assert at.button and not any("無法回測" in w.value for w in at.warning)


def test_dual_backtest_also_needs_bollinger():
    at = _run_backtest("dual", ["BB_Upper", "BB_Lower"])
    assert any("BB_Upper、BB_Lower" in w.value for w in at.warning) and not at.button


@pytest.mark.parametrize("name", ["swing", "dual", "walkforward"])
def test_backtest_tab_still_runs_with_indicators(name):
    at = _run_backtest(name, [])
    assert not any("無法回測" in w.value for w in at.warning)
    at.button[0].click().run()
    assert not at.exception, at.exception
    assert at.metric, "按下去要有結果"


def test_multitf_refuses_to_drop_requested_filter():
    from strategy.swing import run_multitf_backtest
    daily = _raw(10)
    m15 = daily.resample("15min").ffill()
    span = (daily.index[0], daily.index[-1])
    with pytest.raises(ValueError, match="SMA_200"):
        run_multitf_backtest(daily, m15, *span)
    with pytest.raises(ValueError, match="SMA_50"):
        run_multitf_backtest(daily.assign(SMA_200=1.0), m15, *span, daily_use_golden=True)
    # 沒要求濾網就不需要欄位；欄位齊全時照跑
    run_multitf_backtest(daily, m15, *span, daily_use_sma200=False)
    run_multitf_backtest(daily.assign(SMA_200=1.0, SMA_50=2.0), m15, *span, daily_use_golden=True)


# ── 4. AHR999 缺值 ＝ 無資料，不是高估 ─────────────────────────────────
@pytest.mark.parametrize("v,text,state", [
    (np.nan, "—", "⚪ 無資料"), (None, "—", "⚪ 無資料"),
    (0.449, "0.449", "🟢 抄底區間"), (0.45, "0.450", "🟡 合理區間"),
    (1.199, "1.199", "🟡 合理區間"), (1.2, "1.200", "🔴 高估區間"),
])
def test_ahr999_card(v, text, state):
    from handler.tab_macro_compass import _ahr999_card
    assert _ahr999_card(v) == (text, state)


def test_macro_page_without_ahr999(monkeypatch):
    """跑真正的 app.py：均線都在、只有 AHR999 沒算出來。外部抓取全用替身（不連網、不寫快取）。"""
    import requests
    import core.indicators
    import handler.tab_macro_compass as mc
    import service.funding_history as fh
    import service.market_data
    import service.metric_history as mh
    import service.news
    import service.onchain
    import service.realtime

    def offline(*a, **k):
        raise requests.exceptions.ConnectionError("offline")
    monkeypatch.setattr(requests.sessions.Session, "request", offline)
    # 只換 http_client 自己看到的 time：直接換 time.sleep 會動到全域，AppTest 的等待迴圈會變成空轉
    monkeypatch.setattr("core.http_client.time", types.SimpleNamespace(sleep=lambda *_: None))
    for name in ("fetch_usdjpy", "fetch_us_cpi_yoy", "fetch_us_pce_yoy", "fetch_nfp", "fetch_unrate",
                 "get_latest_bottom_metrics", "fetch_hashrate_history_ths"):
        monkeypatch.setattr(mc, name, lambda *a, **k: {})
    for name in ("get_etf_flow_summary", "get_oi_stats", "get_btcd_trend", "get_next_macro_event"):
        monkeypatch.setattr(mc, name, lambda *a, **k: None)
    monkeypatch.setattr(mc, "fetch_m2_series", lambda: pd.DataFrame())
    monkeypatch.setattr(fh, "funding_8h_daily_mean", lambda *a, **k: None)
    monkeypatch.setattr(fh, "funding_ann_hist", lambda *a, **k: None)
    monkeypatch.setattr(mh, "sopr_hist", lambda *a, **k: None)
    monkeypatch.setattr(mh, "fng_hist", lambda *a, **k: None)
    monkeypatch.setattr(service.market_data, "fetch_market_data", lambda: (_raw(900), pd.DataFrame()))
    monkeypatch.setattr(service.onchain, "fetch_aux_history", lambda: (pd.DataFrame(),) * 3)
    monkeypatch.setattr(service.realtime, "fetch_realtime_data",
                        lambda: service.realtime.RealtimeData(price=200.0))
    monkeypatch.setattr(service.news, "fetch_crypto_news", lambda *a, **k: service.news.NewsFeed())
    real = core.indicators.calculate_ahr999
    monkeypatch.setattr(core.indicators, "calculate_ahr999", lambda df: real(df).drop(columns="AHR999"))
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    assert not at.exception, at.exception
    card = [m.value for m in at.markdown if "metric-card" in m.value and "AHR999 囤幣指標" in m.value]
    assert len(card) == 1 and "⚪ 無資料" in card[0] and "高估" not in card[0] and "nan" not in card[0]
