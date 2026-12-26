# -*- coding: utf-8 -*-
"""v3.84 審查另外找到的三個問題（2026-12-26 修，v3.85）。全部離線，不會推播。"""
import json
import os

import numpy as np
import pandas as pd
import pytest
from streamlit.testing.v1 import AppTest

from tests.test_flex_size import _minimal_summary
from tests.test_old_low_fixes_20261226 import _run_swing

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ── 1. 策略建議不可和買進判定矛盾 ──────────────────────────────────────
@pytest.mark.parametrize("rate,want", [
    (0.0499, "絕佳進場買點"), (-0.01, "絕佳進場買點"),
    (0.05, "資金費率過熱，先不進場"), (0.08, "資金費率過熱，先不進場"),
    (None, "資金費率無資料，先確認費率再進場"),
])
def test_advice_follows_funding(rate, want):
    _, text = _run_swing(rate)
    assert want in text
    assert ("絕佳進場買點" in text) == ("買進訊號 (BUY)" in text)


@pytest.mark.parametrize("over,want", [
    ({"EMA_20": 110.0}, "離 EMA20 較遠"),                      # 乖離 9%
    ({"ADX": 10.0}, "等待動能指標轉強"),
    ({"SMA_200": 150.0}, "趨勢偏弱"),
    ({"SMA_200": 150.0, "EMA_20": 130.0}, "跌破短期均線"),
])
def test_other_advice_unaffected_by_funding(over, want):
    for rate in (0.01, 0.08, None):
        _, text = _run_swing(rate, **over)
        assert want in text and "共振" not in text


# ── 2. 技術指標整組算失敗：每一頁都要活著 ──────────────────────────────
def _raw(n=500):
    idx = pd.date_range("2025-01-01", periods=n, freq="D")
    c = np.linspace(100.0, 200.0, n)
    return pd.DataFrame({"open": c, "high": c + 1, "low": c - 1, "close": c, "volume": 1.0}, index=idx)


def test_whole_app_survives_indicator_failure(monkeypatch):
    """跑真正的 app.py：指標計算丟例外時，四個分頁都不當掉、也不給任何判斷。"""
    import core.indicators
    import service.market_data
    import service.news
    import service.onchain
    import service.realtime

    def boom(*a, **k):
        raise RuntimeError("indicator down")
    monkeypatch.setattr(core.indicators, "calculate_technical_indicators", boom)
    monkeypatch.setattr(service.market_data, "fetch_market_data", lambda: (_raw(), pd.DataFrame()))
    monkeypatch.setattr(service.onchain, "fetch_aux_history", lambda: (pd.DataFrame(),) * 3)
    monkeypatch.setattr(service.realtime, "fetch_realtime_data",
                        lambda: service.realtime.RealtimeData(price=200.0))
    monkeypatch.setattr(service.news, "fetch_crypto_news", lambda *a, **k: service.news.NewsFeed())
    at = AppTest.from_file(os.path.join(ROOT, "app.py"), default_timeout=60).run()
    assert not at.exception, at.exception
    warns = [w.value for w in at.warning]
    assert sum("本頁暫停顯示與判斷" in w for w in warns) == 3          # 總經、波段、雙幣
    assert any("無法驗證" in w for w in warns)                         # 牛市雷達：代表第四個分頁有畫到
    text = "\n".join(m.value for m in at.markdown)
    assert "策略建議" not in text and "深熊築底" not in text


def test_guard_passes_when_indicators_exist():
    from core.indicators import calculate_technical_indicators
    from handler.components._utils import stop_if_no_indicators
    assert stop_if_no_indicators(calculate_technical_indicators(_raw())) is False
    # 資料太短、指標是 NaN 但欄位存在：照舊顯示，不算「沒算出來」
    assert stop_if_no_indicators(calculate_technical_indicators(_raw(60))) is False


# ── 3. LINE 日報：資費抓不到 ＝ 無資料 ─────────────────────────────────
def _line_summary(monkeypatch, latest, daily_mean):
    import requests
    import scripts.daily_line_notify as d
    import service.funding_history as fh

    def offline(*a, **k):
        raise requests.exceptions.ConnectionError("offline")
    monkeypatch.setattr(requests.sessions.Session, "request", offline)
    monkeypatch.setattr("core.http_client.time.sleep", lambda *_: None)
    # 不可真的去抓：抓失敗會把「剛失敗」寫進 db/bottom_metrics_cache.json，延後正式的重抓
    monkeypatch.setattr(d, "get_latest_bottom_metrics", lambda *a, **k: {})
    monkeypatch.setattr(d, "fetch_hashrate_history_ths", lambda *a, **k: {})
    monkeypatch.setattr(d, "fetch_market_data", lambda: (_raw(900), pd.DataFrame()))
    monkeypatch.setattr(d, "_fetch_funding_rate_history", lambda: pd.DataFrame(
        {"fundingRate": [latest]}, index=[pd.Timestamp("2027-06-19")]) if latest is not None else pd.DataFrame())
    monkeypatch.setattr(fh, "funding_8h_daily_mean", lambda *a, **k: daily_mean)
    monkeypatch.setattr(fh, "funding_ann_hist", lambda *a, **k: None)
    seen = {}
    monkeypatch.setattr(d, "_compute_radars", lambda df, curr, f, price: seen.update(f=f, curr=curr) or {})
    s = d.get_decision_data()
    return s, seen


def test_line_funding_missing_is_none(monkeypatch):
    s, seen = _line_summary(monkeypatch, None, None)
    assert seen["f"] is None and s["funding_text"] == "⚪ 無資料"
    assert "funding_rate" not in seen["curr"].index


@pytest.mark.parametrize("rate", [0.0, 0.01])
def test_line_real_funding_kept(monkeypatch, rate):
    s, seen = _line_summary(monkeypatch, rate, None)
    assert seen["f"] == rate and f"{rate:.4f}%" in s["funding_text"]


def _card(funding_8h):
    from core.relative_high import _score_derivatives
    from service.notification.builders import build_flex_message
    s = _minimal_summary()
    s["escape_signals"] = {"derivatives": _score_derivatives(funding_8h, None)}
    s["escape_score"] = s["escape_signals"]["derivatives"]["score"]
    return s, json.dumps(build_flex_message(s), ensure_ascii=False)


def test_card_says_no_data_only_when_missing():
    s_none, card = _card(None)
    assert "資金費率無資料" in card and "⚪ 無資料" in s_none["escape_signals"]["derivatives"]["label"]
    s_zero, card = _card(0.0)
    assert "資金費率無資料" not in card
    assert s_none["escape_score"] == s_zero["escape_score"] == 0             # 分數不變
    # 舊格式／沒有子分數：不亂報
    from service.notification.builders import build_flex_message
    s = _minimal_summary()
    s["escape_signals"] = {"derivatives": {"score": 5, "max": 30}}
    assert "資金費率無資料" not in json.dumps(build_flex_message(s), ensure_ascii=False)
    assert "資金費率無資料" not in json.dumps(build_flex_message(_minimal_summary()), ensure_ascii=False)
