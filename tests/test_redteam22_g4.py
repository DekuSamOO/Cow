"""紅隊其餘 22 條 G4：雙幣回測期末、梯形校準、Walk-Forward 多層出場、蒙地卡羅回撤標示。全部離線。"""
import numpy as np
import pandas as pd
import pytest

FEE = 0.002      # 單邊手續費 0.1%＋滑點 0.1%


# ── C4-03 雙幣滾倉：最後一天到期要結算、期末要重估 ──────────────────────
def _dual_df(close, ema=100.0, sma=90.0):
    idx = pd.date_range("2026-06-01", periods=len(close), freq="D")      # 週一起
    return pd.DataFrame({"close": np.array(close, float), "ATR": 1.0, "BB_Upper": 101.0,
                         "BB_Lower": 99.0, "EMA_20": ema, "SMA_50": sma}, index=idx)


def test_dual_settles_order_expiring_on_last_day():
    from strategy.dual_invest import run_dual_investment_backtest
    log = run_dual_investment_backtest(_dual_df([100, 100]))             # 週一開 1 天期，週二＝最後一列
    assert list(log["Action"]) == ["Open", "Settlement"]
    assert log.iloc[-1]["Time"] == pd.Timestamp("2026-06-02")


def test_dual_marks_idle_usdt_to_final_close():
    from strategy.dual_invest import run_dual_investment_backtest
    # 週一賣高、週二 200 被行權轉 USDT；之後空頭濾網擋住開單，一路觀望到收盤 50
    log = run_dual_investment_backtest(_dual_df([100, 200, 200, 100, 50], ema=80.0))
    settle, last = log[log["Action"] == "Settlement"].iloc[-1], log.iloc[-1]
    assert settle["Asset"] == "USDT" and last["Action"] == "MarkToMarket"
    assert last["Equity_BTC"] == pytest.approx(settle["Balance"] / 50)
    assert last["Equity_BTC"] == pytest.approx(settle["Equity_BTC"] * 4)  # 200 → 50
    assert (log["Action"] == "Open").sum() == 1                           # 重估列不算交易


# ── C4-05 梯形校準：到期單點結算＋即時建議的濾網 ────────────────────────
def _ladder(monkeypatch, close, product, high=None, low=None, ema=100.0, sma=90.0, strike=110.0):
    import tests.dual_invest_ladder_calib as c
    monkeypatch.setattr(c, "calculate_ladder_strategy", lambda row, p, t_days, rate=None: [
        {"Type": "中性", "Strike": strike, "APY(年化)": "5%", "Distance": 10.0}])
    df = _dual_df(close, ema, sma)
    df["high"], df["low"] = high or df["close"], low or df["close"]
    return c._backtest(df, product)["中性"]["exer"]


def test_ladder_touch_without_expiry_is_not_exercised(monkeypatch):
    n = 74
    assert sum(_ladder(monkeypatch, [100] * n, "SELL_HIGH", high=[120.0] * n)) == 0
    assert sum(_ladder(monkeypatch, [100] * n, "BUY_LOW", low=[80.0] * n, strike=90.0)) == 0
    got = _ladder(monkeypatch, [120] * n, "SELL_HIGH")
    assert got and all(got)                                              # 到期收盤在行權價上＝行權


def test_ladder_skips_weekend_and_bearish(monkeypatch):
    n = 74                                                               # k＝60～70 共 11 天
    days = pd.date_range("2026-06-01", periods=n)[60:71]
    weekdays = int((days.weekday < 5).sum())
    assert weekdays < 11
    assert len(_ladder(monkeypatch, [100] * n, "SELL_HIGH")) == weekdays
    assert len(_ladder(monkeypatch, [100] * n, "SELL_HIGH", ema=80.0)) == weekdays
    assert len(_ladder(monkeypatch, [100] * n, "BUY_LOW", ema=80.0)) == 0


# ── C4-06 Walk-Forward 多層出場 ─────────────────────────────────────────
def _wf(monkeypatch, tweak, n=60, signal=30, **kw):
    """平盤 100、每日高低 101／99（ATR＝2）；第 signal 根收盤出訊號、signal+1 開盤進場。"""
    import strategy.walkforward_backtest as wf
    idx = pd.date_range("2025-01-01", periods=n)
    df = pd.DataFrame({"open": 100.0, "high": 101.0, "low": 99.0, "close": 100.0, "volume": 100.0}, index=idx)
    for c in ("EMA_20", "SMA_50", "SMA_200"):
        df[c] = 50.0
    df["RSI_14"], df["ADX"] = 60.0, 30.0
    tweak(df)
    mask = pd.Series(False, index=idx)
    mask.iloc[signal] = True
    monkeypatch.setattr(wf, "compute_entry_mask", lambda d, **k: mask.reindex(d.index))
    kw = {"exit_mode": "multi", "atr_sl_multiplier": 50.0, "atr_tp_multiplier": 50.0, **kw}
    r = wf.WalkForwardBacktester().run_walkforward(
        df, str(idx[0].date()), str(idx[-1].date()), initial_capital=10000, **kw)
    return r, (r["trades"].iloc[0] if len(r["trades"]) else None), idx


def _put(df, i, **kw):
    for k, v in kw.items():
        df.iloc[i, df.columns.get_loc(k)] = float(v)


def test_wf_ema_stop_fills_next_open(monkeypatch):
    def tweak(df):
        _put(df, 36, SMA_50=99.9, close=99.5)          # 收盤跌破防守線（未到 Chandelier 97 一帶）
        _put(df, 37, open=90, high=91, low=89, close=95)
    r, t, idx = _wf(monkeypatch, tweak)
    assert "跌破SMA_50" in t["exit_reason"]
    assert t["exit_date"] == str(idx[37].date()) and t["exit_price"] == 90.0
    assert r["final_balance"] == pytest.approx(10000 * 90 * (1 - FEE) / (100 * (1 + FEE)), abs=0.01)


def test_wf_climax_exits_at_next_open(monkeypatch):
    def tweak(df):
        _put(df, 33, close=150, high=150)              # 正乖離遠超過 30%
        _put(df, 34, open=140, high=141, low=60, close=70)
    _, t, idx = _wf(monkeypatch, tweak)
    assert "極端出貨" in t["exit_reason"]
    assert t["exit_date"] == str(idx[34].date()) and t["exit_price"] == 140.0


def test_wf_stop_active_on_entry_day_and_uses_known_values(monkeypatch):
    # 進場日 31：開盤 100、前一日 ATR 2 → 停損 100−2×2＝96；當天最低 90 觸發。收盤 120 不得影響停損線
    _, t, idx = _wf(monkeypatch, lambda df: _put(df, 31, low=90, high=120, close=120),
                    atr_sl_multiplier=2.0)
    assert t["entry_date"] == t["exit_date"] == str(idx[31].date())
    assert t["exit_price"] == pytest.approx(96.0) and t["hold_days"] == 0


def test_wf_chandelier_counts_entry_day_high(monkeypatch):
    # 進場日最高 110（不到目標），之後平盤 100：止利線＝110−2×ATR，ATR 最多 (11+13×2)/14 → 線在 104 以上
    _, t, idx = _wf(monkeypatch, lambda df: _put(df, 31, high=110))
    assert "Chandelier" in t["exit_reason"]
    assert t["exit_date"] == str(idx[35].date())       # 滿 3 日（34 收盤）確認、35 開盤賣


# 進場日 31 開盤 100、前一日 ATR 2；停損 100−2×2＝96、目標 100＋2×2＝104
@pytest.mark.parametrize("day33, price, reason", [
    (dict(high=110), 104.0, "ATR目標"),                              # 盤中碰到目標 → 目標價
    (dict(open=106, high=110, low=105, close=108), 106.0, "ATR目標"),  # 跳空衝過 → 開盤價
    (dict(high=110, low=90), 96.0, "ATR停損"),                       # 同日雙碰 → 保守算停損
    (dict(open=90, high=91, low=88, close=90), 90.0, "ATR停損"),     # 跳空跌破 → 開盤價
])
def test_wf_intraday_target_and_stop_fills(monkeypatch, day33, price, reason):
    _, t, idx = _wf(monkeypatch, lambda df: _put(df, 33, **day33), atr_sl_multiplier=2.0, atr_tp_multiplier=2.0)
    assert reason in t["exit_reason"] and t["exit_date"] == str(idx[33].date())
    assert t["exit_price"] == pytest.approx(price)
    assert t["final_balance"] == pytest.approx(10000 * price * (1 - FEE) / (100 * (1 + FEE)), abs=0.01)


def test_wf_time_stop_confirms_day_15_and_fills_next_open(monkeypatch):
    _, t, idx = _wf(monkeypatch, lambda df: _put(df, 47, open=98))   # 平盤到第 46 根＝滿 15 天
    assert "時間停損" in t["exit_reason"] and t["exit_date"] == str(idx[47].date()) and t["exit_price"] == 98.0


def test_wf_signal_on_last_bar_never_trades(monkeypatch):
    r, t, _ = _wf(monkeypatch, lambda df: None, signal=59)            # 沒有次日開盤可買
    assert t is None and r["final_balance"] == 10000
    _, t, idx = _wf(monkeypatch, lambda df: None, signal=58)          # 最後一根開盤買、收盤結算
    assert t["entry_date"] == t["exit_date"] == str(idx[59].date()) and t["exit_reason"] == "持有至回測結尾"


def test_wf_exit_day_equity_is_cash():
    """100 買、出場日 90 賣掉後收盤反彈到 200：當天權益是賣出所得，不是收盤市值。"""
    from strategy.walkforward_backtest import WalkForwardBacktester
    idx = pd.date_range("2025-01-01", periods=4)
    df = pd.DataFrame({"close": [100.0, 100.0, 200.0, 200.0]}, index=idx)
    eq = WalkForwardBacktester()._build_daily_equity(df, [{
        "entry_date": "2025-01-02", "exit_date": "2025-01-03", "position": 10.0, "final_balance": 900.0}], 1000.0)
    assert eq.tolist() == [1000.0, 1000.0, 900.0, 900.0]


# ── C4-08 蒙地卡羅回撤要標明口徑 ────────────────────────────────────────
def test_monte_carlo_labels_drawdown_basis():
    from core.backtest_robustness import monte_carlo_trades
    out = monte_carlo_trades([10.0, 10.0], n_sims=20, seed=1)
    assert out["mdd_pct"]["p95"] == 0.0                # 全賺＝平倉點看不到任何回撤，所以一定要標口徑
    assert "不含持倉浮虧" in out["mdd_basis"]
    assert "不含持倉浮虧" in monte_carlo_trades([])["mdd_basis"]
