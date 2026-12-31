"""tests/test_dividend_adjust.py — 除息還原係數與台股逃頂雷達的還原口徑（2026-12-31，紅隊 C2-3）。期望值為手算。"""
import numpy as np
import pandas as pd
import pytest

from core.divergence import _local_extrema
from core.indicators import calculate_technical_indicators
from core.relative_universal import score_volume_price_top
from service.ohlc_universal import _adj_factors, dividend_adjusted


def _s(v):
    return pd.Series(v, index=pd.date_range("2026-01-01", periods=len(v)), dtype=float)


def _df(close, factor, volume=None):
    c = _s(close)
    return pd.DataFrame({"open": c, "high": c, "low": c, "close": c,
                         "volume": 1e5 if volume is None else volume, "adj_factor": factor}, index=c.index)


def test_factor_hand_case():
    k = _adj_factors(_s([100, 102, 100, 101]), [98.039216, 100, 100, 101])
    assert k.tolist() == pytest.approx([0.98039216, 0.98039216, 1, 1], abs=1e-8)


def test_factor_missing_values_use_segment_not_one():
    n = float("nan")
    k = _adj_factors(_s([1] * 7), [.98, .98, n, .98, 1, 1, n])
    assert k.tolist() == pytest.approx([.98] * 4 + [1] * 3, abs=1e-9)


def test_factor_last_segment_normalised():
    k = _adj_factors(_s([1] * 4), [.95, .95, .97, .97])
    assert k.tolist() == pytest.approx([.97938144, .97938144, 1, 1], abs=1e-8)


@pytest.mark.parametrize("adj", [None, [float("nan")] * 3])
def test_no_adjclose_means_unadjusted(adj):
    assert _adj_factors(_s([1, 2, 3]), adj).tolist() == [1, 1, 1]


def test_float_noise_does_not_create_pivots():
    high = _s([95, 96, 97, 98, 100, 98, 100, 97, 96, 95, 94])
    noisy = high * 0.97
    noisy.iloc[4] *= 1 + 3e-7                       # Yahoo 比值的浮點差
    assert _local_extrema(noisy.to_numpy(), 4, "high") == [4]      # 逐日比值就會這樣
    k = _adj_factors(high, noisy.tolist())
    assert _local_extrema((high * k).to_numpy(), 4, "high") == []


def test_ex_dividend_day_does_not_lower_rsi():
    close = list(range(100, 160)) + list(range(155, 160))
    k = [(159 - 5) / 159] * 60 + [1.0] * 5
    df = _df(close, k)
    raw = calculate_technical_indicators(df)["RSI_14"].iloc[60]
    adj = calculate_technical_indicators(dividend_adjusted(df))["RSI_14"].iloc[60]
    assert raw < 80 and adj == pytest.approx(100, abs=1e-4)


def test_volume_price_dim_not_fooled_by_ex_dividend():
    close = [100.0] * 20 + [102.0] * 5 + [98.0]     # 前收 102、除息 5
    vol = np.r_[np.full(21, 1e5), np.full(5, 2e5)]
    df = _df(close, [97 / 102] * 25 + [1.0], vol)
    assert score_volume_price_top(df)["sub"]["ret_now"] < 0
    assert score_volume_price_top(dividend_adjusted(df))["sub"]["ret_now"] == pytest.approx(98 / 97 - 1)
    assert dividend_adjusted(df)["volume"].tolist() == vol.tolist()


def test_watcher_top_radar_uses_one_adjusted_source():
    import watcher
    w = object.__new__(next(c for c in vars(watcher).values()
                            if isinstance(c, type) and hasattr(c, "_adjusted_view")))
    rng = np.random.default_rng(1)
    close = 100 + np.cumsum(rng.normal(0, 1, 300))
    plain = calculate_technical_indicators(_df(close, 1.0))
    assert w._adjusted_view(plain) is plain
    df = calculate_technical_indicators(_df(close, np.r_[np.full(290, .95), np.ones(10)]))
    before = df.copy()
    v = w._adjusted_view(df)
    assert v is w._adjusted_view(df) and v["close"].iloc[-1] == df["close"].iloc[-1]
    assert v["RSI_14"].iloc[-1] != df["RSI_14"].iloc[-1]
    pd.testing.assert_frame_equal(df, before)       # 原始日線（現價、52 週、停損用）不可被改


def test_watcher_render_feeds_adjusted_prices_to_top_radar(monkeypatch):
    """跑正式 render：逃頂雷達收到的 row 與 df 都要是還原價。"""
    import watcher
    from tests.test_watcher_review_fixes import _INFO_TW, _ohlcv, _render
    df = _ohlcv()
    df["adj_factor"] = np.r_[np.full(290, .95), np.ones(10)]
    m = watcher.UniversalMonitor(_INFO_TW)
    m._chip = {"margin": None, "institutional": None, "valuation": None, "tdcc": None, "as_of": "20261230"}
    m._chip_dates = {}
    got, real = {}, watcher.compute_relative_high_tw

    def spy(row, d, **k):
        got.update(row=row, df=d)
        return real(row, d, **k)
    monkeypatch.setattr(watcher, "compute_relative_high_tw", spy)
    _render(m, df, monkeypatch, live={})
    assert got["df"]["close"].iloc[0] == pytest.approx(df["close"].iloc[0] * .95)
    assert got["row"]["RSI_14"] == got["df"]["RSI_14"].iloc[-1] != df["RSI_14"].iloc[-1]


def test_fetch_ohlc_reads_adjclose(monkeypatch):
    """假 Yahoo 回應：第 2 列停牌（close 空）要剔除，係數仍要對到正確的日期。"""
    from service.ohlc_universal import fetch_ohlc
    from tests.test_ohlc_universal import _FakeResp, _chart_payload
    pay = _chart_payload([1e6] * 5)
    ind = pay["chart"]["result"][0]["indicators"]
    ind["quote"][0]["close"] = [100.0, None, 100.0, 100.0, 100.0]
    ind["adjclose"] = [{"adjclose": [95.0, None, 95.0, 100.0, 100.0]}]
    monkeypatch.setattr("requests.Session.get", lambda self, url, **k: _FakeResp(pay))
    assert fetch_ohlc("2330.TW")["adj_factor"].tolist() == pytest.approx([.95, .95, 1, 1])


def test_factor_zero_adjclose_is_missing():
    assert _adj_factors(_s([1] * 4), [.98, 0, 1, 1]).tolist() == pytest.approx([.98, .98, 1, 1])
