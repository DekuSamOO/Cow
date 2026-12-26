#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
strategy/walkforward_backtest.py
================================
BTC 波段交易 Walk-Forward Backtester（無先視偏誤）

設計哲學（改編自 tw_stock_climber v4.8）：
  1. 逐日推進迴圈，每個時間點 t 只能看到 Date <= t 的資料
  2. 每 N 日掃描一次進場條件（Antigravity v4.1：5 合 1 過濾）
  3. 多層出場機制：Climax Exit → ATR 停損/目標 → Chandelier → Time Stop → EMA 停損
  4. 交易摩擦成本：手續費 + 滑點（無融資/証交稅）

出場條件優先級：
  ① Climax Exit（爆量正乖離或長上影線）→ 隔日強制出場
  ② ATR 停損 → 立即出場
  ③ ATR 目標價 → 停利出場
  ④ Chandelier Exit（追蹤止利 = 最高 - 2×ATR）
  ⑤ Time Stop（≥15日 且 淨報酬 < 5%）
  ⑥ EMA 停損（跌破防守線）
"""
import logging
import math
import numpy as np
import pandas as pd
from typing import Dict, List, Optional, Any
from core.swing_signals import compute_entry_mask, compute_exit_mask
from strategy.swing import calculate_max_drawdown
from config import (
    WALK_FORWARD_EXIT_MODES,
    DEFAULT_FEE_RATE,
    DEFAULT_SLIPPAGE_RATE
)

logger = logging.getLogger('Cow.walkforward')


class WalkForwardBacktester:
    """BTC 波段策略 Walk-Forward 回測器（防先視偏誤）"""


    def __init__(self):
        # 365：BTC 為 365 日市場（刻意值，有契約測試保護）。
        # 註：swing.py 日頻 Sharpe 用 252，兩引擎年化因子不同 → 跨引擎 Sharpe 不可直接比較
        # （差約 sqrt(365/252)≈1.20 倍）。此為已知次要差異，不在本次調整範圍。
        self.annual_days = 365
        self.risk_free   = 0.02
        logger.info('WalkForwardBacktester 初始化')

    def sharpe_ratio(self, returns: pd.Series) -> float:
        """計算年化夏普比率"""
        if returns.empty or returns.std() == 0:
            return 0.0
        daily_rf = self.risk_free / self.annual_days
        excess = returns - daily_rf
        sharpe = excess.mean() / excess.std() * np.sqrt(self.annual_days)
        return round(float(sharpe), 2)

    def _build_daily_equity(self, bt_df: pd.DataFrame, trades: List[Dict[str, Any]],
                            initial_capital: float) -> pd.Series:
        """重建含空手期的逐日市值曲線（對齊 swing.py:182：空手記現金、持倉記 position×close）。

        用於 Sharpe/MDD。先前只用「持倉期報酬」(close[entry:exit].pct_change()) 算，
        空手期被排除 → 波動分母低估、Sharpe 偏高、MDD 偏小（系統性偏樂觀）。改用全期市值曲線。
        """
        dates = bt_df.index
        closes = bt_df['close'].values
        n = len(dates)
        equity = np.full(n, float(initial_capital), dtype=float)
        idx_of = {d.strftime('%Y-%m-%d'): k for k, d in enumerate(dates)}
        cash = float(initial_capital)
        k = 0
        for tr in trades:                                   # trades 依時間順序 append
            e_idx = idx_of.get(tr['entry_date'])
            x_idx = idx_of.get(tr['exit_date'])
            if e_idx is None or x_idx is None or x_idx < e_idx:
                continue
            e_idx = max(e_idx, k)
            equity[k:e_idx] = cash                          # 進場前：空手＝現金
            pos = float(tr.get('position', 0.0))
            equity[e_idx:x_idx + 1] = pos * closes[e_idx:x_idx + 1]   # 持倉期：逐日市值
            cash = float(tr.get('final_balance', cash))     # 出場後：現金
            k = x_idx + 1
        if k < n:
            equity[k:] = cash                               # 收尾空手期
        return pd.Series(equity, index=dates)

    def run_walkforward(
        self,
        df: pd.DataFrame,
        start_date: str,
        end_date: str,
        initial_capital: float = 10_000,
        scan_freq: int = 1,
        exit_ma: str = "SMA_50",
        # 進場參數
        entry_dist_min_pct: float = 0.0,
        entry_dist_max_pct: Optional[float] = None,  # None = 無上限（與 swing.py 一致）
        rsi_min: int = 50,
        adx_min: int = 20,
        # 出場參數
        exit_mode: str = "simple",       # 'simple' (只用EMA) 或 'multi' (六層機制)
        atr_period: int = 14,
        atr_sl_multiplier: float = 2.0,   # 停損倍數
        atr_tp_multiplier: float = 3.0,   # 目標價倍數
        min_hold_days: int = 3,
    ) -> Dict[str, Any]:
        """
        ⭐ Walk-Forward 無先視偏誤回測

        :param df:                    BTC 日線 DataFrame（含所有技術指標）
        :param start_date:            回測起始日期（YYYY-MM-DD）
        :param end_date:              回測截止日期（YYYY-MM-DD）
        :param initial_capital:       初始資金（USDT）
        :param scan_freq:             進場掃描頻率（交易日數，簡化模式固定=1）
        :param exit_ma:               出場防守線（SMA_50 / EMA_20 / SMA_200）
        :param entry_dist_min_pct:    EMA20 最小乖離 (%)
        :param entry_dist_max_pct:    EMA20 最大乖離 (%)，None = 無上限
        :param rsi_min:               RSI 最小值（預設 50）
        :param adx_min:               ADX 最小值（預設 20）
        :param atr_period:            ATR 週期（預設 14）
        :param atr_sl_multiplier:     ATR 停損倍數（預設 2.0）
        :param atr_tp_multiplier:     ATR 目標倍數（預設 3.0）
        :param min_hold_days:         最少持倉天數（預設 3）
        :return:                      回測結果字典（含 trades 明細）
        """
        # 驗證參數
        if exit_mode not in WALK_FORWARD_EXIT_MODES:
            raise ValueError(
                f"exit_mode 必須為 {list(WALK_FORWARD_EXIT_MODES.keys())}，"
                f"不支援 {exit_mode!r}"
            )
        if entry_dist_max_pct is not None and entry_dist_max_pct < entry_dist_min_pct:
            raise ValueError(
                f"entry_dist_max_pct ({entry_dist_max_pct}) 不得小於 "
                f"entry_dist_min_pct ({entry_dist_min_pct})"
            )

        # Step 1：篩選日期區間
        mask = (df.index >= pd.Timestamp(start_date)) & (df.index <= pd.Timestamp(end_date))
        bt_df = df.loc[mask].copy()

        if bt_df.empty or len(bt_df) < atr_period + 10:
            logger.warning(f'WalkForward：資料不足（{len(bt_df)} 天）')
            return self._empty_result(start_date, end_date, initial_capital)

        # Step 2：預計算輔助序列
        close = bt_df['close'].values
        dates = bt_df.index

        # EMA20 乖離
        ema20 = bt_df['EMA_20'].ffill().values
        dist_pct = np.where(ema20 > 0, (close / ema20 - 1) * 100, np.nan)

        # ATR（供停損/目標 + Chandelier 用）
        high = bt_df['high'].values
        low = bt_df['low'].values
        prev_close = np.concatenate([[close[0]], close[:-1]])
        tr = np.maximum(
            high - low,
            np.maximum(np.abs(high - prev_close), np.abs(low - prev_close))
        )
        atr_series = pd.Series(tr).rolling(atr_period, min_periods=1).mean().values

        # MA20（供 Climax Exit 正乖離判斷）
        ma20 = bt_df['close'].rolling(20, min_periods=1).mean().values

        # 成交量（供 Climax Exit 爆量判斷）
        volume = bt_df.get('volume', pd.Series(1, index=bt_df.index)).values
        vol_ma20 = pd.Series(volume).rolling(20, min_periods=1).mean().values

        # 防守線（出場用）
        if exit_ma not in bt_df.columns:
            exit_ma = 'EMA_20'
        defend_line = bt_df[exit_ma].ffill().values
        open_vals = bt_df['open'].values

        entry_signal = compute_entry_mask(
            bt_df,
            entry_dist_min_pct=entry_dist_min_pct,
            entry_dist_max_pct=entry_dist_max_pct,
            rsi_min=rsi_min,
            adx_min=adx_min
        ).values
        entry_signal_shifted = np.concatenate([[False], entry_signal[:-1]])  # shift(1)

        # 簡化模式出場訊號：對齊 swing.py — 以「昨日收盤 < 防守線」觸發，今日開盤執行
        is_exit_arr = compute_exit_mask(bt_df, exit_ma=exit_ma).values
        exit_signal_shifted = np.concatenate([[False], is_exit_arr[:-1]])  # shift(1)

        # 迴圈前預解析，避免每日重複字串比對
        use_simple_mode = (exit_mode == "simple")

        # Step 4：時間迴圈
        trades: List[Dict[str, Any]] = []
        capital = initial_capital
        in_trade = False
        entry_idx = 0
        entry_price = 0.0
        entry_reason = ""
        highest_high = 0.0
        trade_stop_loss = None
        trade_target = None
        climax_pending = False
        _pending_climax_reason = ""

        for day_num, (i, date) in enumerate(zip(range(len(bt_df)), dates)):
            cur_price = close[i]
            cur_high = high[i]
            cur_low = low[i]
            date_str = date.strftime('%Y-%m-%d')

            if i < atr_period:
                continue  # 跳過 ATR 未計算的早期日期

            if in_trade:
                # ── 更新持倉最高價 ──
                highest_high = max(highest_high, cur_high)
                hold_days = day_num - entry_idx

                # ── 出場判斷 ──
                do_exit = False
                exit_reason = ""
                multi_exit_price = None      # ATR 停損/目標的精確結算價（其餘多層出場用收盤）

                # 簡化模式：與 swing.py 完全對齊
                # exit_signal_shifted[i] = 昨日收盤 < 防守線 → 今日開盤出場
                if use_simple_mode:
                    if exit_signal_shifted[i]:
                        do_exit = True
                        exit_reason = f'跌破{exit_ma} {defend_line[i-1]:.2f}'
                else:
                    # 多層機制：六層出場條件
                    # ① Climax Exit（隔日執行）
                    if climax_pending:
                        do_exit = True
                        exit_reason = _pending_climax_reason
                        climax_pending = False
                    else:
                        climax_today = False

                        # 正乖離 > 30%
                        if not math.isnan(ma20[i]) and ma20[i] > 0:
                            if cur_price > ma20[i] * 1.3:
                                climax_today = True
                                _pending_climax_reason = (
                                    f'極端出貨：正乖離MA20達'
                                    f'{(cur_price/ma20[i]-1)*100:.1f}%（Climax Exit，隔日強制）'
                                )

                        # 爆量 + 長上影線
                        if not climax_today and not math.isnan(vol_ma20[i]) and vol_ma20[i] > 0:
                            if volume[i] > 5 * vol_ma20[i]:
                                open_val = open_vals[i]
                                body = abs(cur_price - open_val)
                                upper_shadow = cur_high - max(cur_price, open_val)
                                if upper_shadow > body * 0.5 or cur_price < open_val:
                                    climax_today = True
                                    _pending_climax_reason = (
                                        f'極端出貨：爆量{volume[i]/vol_ma20[i]:.1f}倍+'
                                        f'{"長上影線" if upper_shadow>body*0.5 else "收黑"}（Climax Exit）'
                                    )

                        if climax_today:
                            climax_pending = True

                        # ② ATR 停損（盤中最低觸發，以停損價結算；跳空跌破則以開盤結算，較保守）
                        if trade_stop_loss is not None and cur_low <= trade_stop_loss:
                            do_exit = True
                            multi_exit_price = (open_vals[i] if open_vals[i] <= trade_stop_loss
                                                else trade_stop_loss)
                            exit_reason = f'ATR停損 {trade_stop_loss:.2f}'

                        # ③ ATR 目標（盤中最高觸發，以目標價結算；跳空衝過則以開盤結算）
                        # 同日若停損與目標皆觸發 → ② 先判定，保守採停損
                        elif trade_target is not None and cur_high >= trade_target:
                            multi_exit_price = (open_vals[i] if open_vals[i] >= trade_target
                                                else trade_target)
                            upside = (multi_exit_price / entry_price - 1) * 100
                            do_exit = True
                            exit_reason = f'ATR目標 {trade_target:.2f}（+{upside:.1f}%）'

                        # ④⑤⑥ 各自獨立判斷、前面沒觸發才往下（2026-12-26）。舊版接成 elif：
                        # 滿 min_hold_days 後永遠進 ④ 那支，沒跌破也不會再看 ⑤⑥。
                        # ④ Chandelier Exit
                        if not do_exit and hold_days >= min_hold_days and atr_series[i] > 0:
                            chandelier_stop = highest_high - 2.0 * atr_series[i]
                            if cur_price < chandelier_stop:
                                do_exit = True
                                exit_reason = f'Chandelier止利 {chandelier_stop:.2f}'

                        # ⑤ Time Stop（15日 + 報酬 < 5%）
                        if not do_exit and hold_days >= 15:
                            gross_ret = (cur_price / entry_price - 1) * 100
                            # 只扣出場這一邊：entry_price 已含進場成本
                            friction = (DEFAULT_FEE_RATE + DEFAULT_SLIPPAGE_RATE) * 100
                            net_ret = gross_ret - friction
                            if net_ret < 5.0:
                                do_exit = True
                                exit_reason = f'時間停損：持倉{hold_days}日，報酬{net_ret:.1f}%'

                        # ⑥ EMA 停損
                        if not do_exit and hold_days >= min_hold_days and cur_price < defend_line[i]:
                            do_exit = True
                            exit_reason = f'跌破{exit_ma} {defend_line[i]:.2f}'

                if do_exit:
                    # 計算損益（含摩擦成本）
                    # 簡化模式：出場均為 pending 次日 → 以今日開盤執行（對齊 swing.py）
                    # 進階模式：ATR 停損/目標 → 以停損/目標價結算（multi_exit_price）；
                    #           其餘多層出場（Climax/Chandelier/Time/EMA）→ 以今日收盤執行
                    if use_simple_mode:
                        exec_exit = open_vals[i]
                    elif multi_exit_price is not None:
                        exec_exit = multi_exit_price
                    else:
                        exec_exit = cur_price
                    friction_out = DEFAULT_FEE_RATE + DEFAULT_SLIPPAGE_RATE
                    exit_price_net = exec_exit * (1.0 - friction_out)
                    balance = position * exit_price_net
                    pnl = balance - capital
                    pnl_pct = (exit_price_net / entry_price - 1) * 100

                    trades.append({
                        'entry_date': dates[entry_idx].strftime('%Y-%m-%d'),
                        'exit_date': date_str,
                        'entry_price': entry_price,
                        'exit_price': exec_exit,
                        'hold_days': hold_days,
                        'entry_reason': entry_reason,
                        'exit_reason': exit_reason,
                        'position': position,
                        'pnl': round(pnl, 2),
                        'pnl_pct': round(pnl_pct, 2),
                        'final_balance': round(balance, 2),
                    })

                    capital = balance
                    in_trade = False
                    trade_stop_loss = None
                    trade_target = None
                    highest_high = 0.0
                    # 註：Sharpe/MDD 改由 _build_daily_equity 從全期市值曲線計算（含空手期），
                    # 不再於此累積「持倉期報酬」

            else:
                # ── 進場掃描（每 scan_freq 天）──
                if day_num % scan_freq == 0 and entry_signal_shifted[i]:
                    # 進場執行：次日開盤（訊號昨日收盤確認，今日開盤下單，對齊 swing.py）
                    friction_in = DEFAULT_FEE_RATE + DEFAULT_SLIPPAGE_RATE
                    entry_price_net = open_vals[i] * (1.0 + friction_in)
                    position = capital / entry_price_net

                    if position <= 0:
                        continue

                    entry_price = entry_price_net
                    in_trade = True
                    entry_idx = day_num
                    entry_reason = f'Antigravity 5合1 ({exit_ma}防守)'
                    highest_high = open_vals[i]
                    climax_pending = False

                    # 計算 ATR 動態停損/目標
                    cur_atr = atr_series[i]
                    if cur_atr > 0:
                        trade_stop_loss = cur_price - atr_sl_multiplier * cur_atr
                        trade_target = cur_price + atr_tp_multiplier * cur_atr
                    else:
                        trade_stop_loss = None
                        trade_target = None

        # 若持倉至結尾
        if in_trade:
            last_close = close[-1]
            last_date = dates[-1]
            friction_out = DEFAULT_FEE_RATE + DEFAULT_SLIPPAGE_RATE
            exit_price_net = last_close * (1.0 - friction_out)
            balance = position * exit_price_net
            pnl = balance - capital
            pnl_pct = (exit_price_net / entry_price - 1) * 100

            trades.append({
                'entry_date': dates[entry_idx].strftime('%Y-%m-%d'),
                'exit_date': last_date.strftime('%Y-%m-%d'),
                'entry_price': entry_price,
                'exit_price': last_close,
                'hold_days': len(bt_df) - 1 - entry_idx,
                'entry_reason': entry_reason,
                'exit_reason': '持有至回測結尾',
                'position': position,
                'pnl': round(pnl, 2),
                'pnl_pct': round(pnl_pct, 2),
                'final_balance': round(balance, 2),
            })
            capital = balance

        # Step 5：統計結果
        trades = [t for t in trades if t['exit_date'] != '']

        if not trades:
            logger.info(f'WalkForward {start_date}～{end_date}：無進場訊號')
            return self._empty_result(start_date, end_date, initial_capital,
                                      bh_roi=(close[-1] / close[0] - 1) * 100)

        final_balance = round(capital, 2)
        roi = (capital / initial_capital - 1) * 100

        # Buy & Hold 基準
        start_idx = 0
        end_idx = len(bt_df) - 1
        bh_start = close[start_idx]
        bh_end = close[end_idx]
        bh_roi = (bh_end / bh_start - 1) * 100
        alpha = roi - bh_roi

        # Sharpe / MDD：用含空手期的全期市值曲線（對齊 swing.py，消除偏樂觀）
        sharpe = 0.0
        mdd = 0.0
        equity_daily = self._build_daily_equity(bt_df, trades, initial_capital)
        daily_rets = equity_daily.pct_change().dropna()
        if len(daily_rets) > 0:
            sharpe = self.sharpe_ratio(daily_rets)
            mdd = calculate_max_drawdown(equity_daily.values)

        # 勝率
        win_trades = [t for t in trades if t['pnl'] > 0]
        win_rate = len(win_trades) / len(trades) * 100 if trades else 0.0

        result = {
            'mode': 'walk_forward',
            'start_date': start_date,
            'end_date': end_date,
            'initial_capital': initial_capital,
            'final_balance': final_balance,
            'stock_return': round(roi, 2),
            'benchmark_return': round(bh_roi, 2),
            'alpha': round(alpha, 2),
            'trade_count': len(trades),
            'win_rate': round(win_rate, 1),
            'sharpe': sharpe,
            'max_drawdown': round(mdd, 2),
            'trades': pd.DataFrame(trades),
        }

        logger.info(
            f'WalkForward 完成：{len(trades)} 次交易，'
            f'報酬 {roi:.2f}%，Alpha {alpha:.2f}%，'
            f'Sharpe {sharpe:.2f}，MDD {mdd:.2f}%'
        )

        return result

    @staticmethod
    def _empty_result(start_date: str, end_date: str, initial_capital: float,
                      bh_roi: float = 0.0) -> Dict[str, Any]:
        """沒有交易的結果：資金原封不動，買進持有照實給（欄位與正常結果一致，頁面才不會缺鍵）"""
        return {
            'mode': 'walk_forward',
            'start_date': start_date,
            'end_date': end_date,
            'initial_capital': initial_capital,
            'final_balance': round(float(initial_capital), 2),
            'stock_return': 0.0,
            'benchmark_return': round(bh_roi, 2),
            'alpha': round(-bh_roi, 2),
            'trade_count': 0,
            'win_rate': 0.0,
            'sharpe': 0.0,
            'max_drawdown': 0.0,
            'trades': pd.DataFrame(),
        }
