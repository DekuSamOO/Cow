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
  ① Climax Exit（爆量正乖離或長上影線）→ 次日開盤強制出場
  ② ATR 停損 → 盤中觸價出場（進場當日就生效）
  ③ ATR 目標價 → 盤中觸價停利（進場當日就生效）
  ④ Chandelier Exit（追蹤止利 = 最高 - 2×ATR）→ 次日開盤出場
  ⑤ Time Stop（≥15日 且 淨報酬 < 5%）→ 次日開盤出場
  ⑥ EMA 停損（跌破防守線）→ 次日開盤出場
  ①④⑤⑥ 要等收盤才能確認，當天收盤價已經買賣不到（2026-12-30 起改次日開盤；舊版以當日收盤成交）。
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
        # swing.py 日頻 Sharpe 自 v3.84 起也用 365；但那邊沒扣無風險利率（這裡扣 2%），
        # 跨引擎 Sharpe 仍有小差異。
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
            equity[e_idx:x_idx] = pos * closes[e_idx:x_idx]           # 持倉期：逐日市值
            cash = float(tr.get('final_balance', cash))
            # 出場日已在開盤或盤中賣掉，當天記現金（同 swing.py）；用收盤估值會把賣掉後的漲跌算進回撤
            equity[x_idx] = cash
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

        # 指標一律在「全史」df 上算好再切回測區間：區間前段才有完整暖機，
        # 不會吃掉起點後 atr_period 天的交易，也不會用不足 20 日的均量。
        # 全史本身不足時指標為 NaN → 不進場。
        # ATR（供停損/目標 + Chandelier 用）
        high = bt_df['high'].values
        low = bt_df['low'].values
        close_full = df['close'].values
        high_full = df['high'].values
        low_full = df['low'].values
        prev_close_full = np.concatenate([[close_full[0]], close_full[:-1]])
        tr_full = np.maximum(
            high_full - low_full,
            np.maximum(np.abs(high_full - prev_close_full), np.abs(low_full - prev_close_full))
        )
        atr_full = pd.Series(tr_full).rolling(atr_period, min_periods=atr_period).mean()
        atr_series = atr_full.values[mask]
        prev_atr_series = atr_full.shift(1).values[mask]    # 前一日 ATR（含區間前一天）

        # MA20（供 Climax Exit 正乖離判斷）
        ma20 = df['close'].rolling(20, min_periods=20).mean().values[mask]

        # 成交量（供 Climax Exit 爆量判斷）
        volume_full = df['volume'].values if 'volume' in df.columns else np.ones(len(df))
        vol_ma20 = pd.Series(volume_full).rolling(20, min_periods=20).mean().values[mask]
        volume = volume_full[mask]

        # 防守線（出場用）
        if exit_ma not in bt_df.columns:
            exit_ma = 'EMA_20'
        defend_line = bt_df[exit_ma].ffill().values
        open_vals = bt_df['open'].values

        # 訊號在全史上算、shift(1) 後再切區間：起點第一天用的是前一日（區間外）已知資料，無前視
        entry_signal = compute_entry_mask(
            df,
            entry_dist_min_pct=entry_dist_min_pct,
            entry_dist_max_pct=entry_dist_max_pct,
            rsi_min=rsi_min,
            adx_min=adx_min
        ).values
        # 已跌破防守線就不進場（同 swing.py 與即時頁）
        is_exit_arr = compute_exit_mask(df, exit_ma=exit_ma).values
        entry_signal = entry_signal & ~is_exit_arr
        entry_signal_shifted = np.concatenate([[False], entry_signal[:-1]])[mask]  # shift(1)

        # 簡化模式出場訊號：對齊 swing.py — 以「昨日收盤 < 防守線」觸發，今日開盤執行
        exit_signal_shifted = np.concatenate([[False], is_exit_arr[:-1]])[mask]  # shift(1)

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
        pending_exit_reason = ""      # 昨日收盤確認的出場訊號，今日開盤執行

        for day_num, (i, date) in enumerate(zip(range(len(bt_df)), dates)):
            cur_price = close[i]
            cur_high = high[i]
            cur_low = low[i]
            date_str = date.strftime('%Y-%m-%d')

            if not in_trade:
                # ── 進場掃描（每 scan_freq 天）──
                if day_num % scan_freq != 0 or not entry_signal_shifted[i]:
                    continue
                if np.isnan(prev_atr_series[i]):
                    continue  # 全史 ATR 還沒算出來（歷史不足）→ 不進場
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
                pending_exit_reason = ""

                # ATR 停損/目標以「進場開盤價＋前一日 ATR」計算：開盤下單當下只看得到這些，
                # 進場日盤中才能拿來觸發（舊版用進場日收盤與當日 ATR，盤中還不存在）
                prev_atr = prev_atr_series[i]
                if prev_atr > 0:
                    trade_stop_loss = open_vals[i] - atr_sl_multiplier * prev_atr
                    trade_target = open_vals[i] + atr_tp_multiplier * prev_atr
                else:
                    trade_stop_loss = None
                    trade_target = None

                if use_simple_mode:
                    continue      # 簡化模式沒有盤中出場，進場日不必再判斷

            # ── 更新持倉最高價 ──
            highest_high = max(highest_high, cur_high)
            hold_days = day_num - entry_idx

            # ── 出場判斷 ──
            do_exit = False
            exit_reason = ""
            exec_exit = open_vals[i]     # 收盤確認的訊號一律次日開盤成交；盤中觸價的在下面改寫

            # 簡化模式：與 swing.py 完全對齊
            # exit_signal_shifted[i] = 昨日收盤 < 防守線 → 今日開盤出場
            if use_simple_mode:
                if exit_signal_shifted[i]:
                    do_exit = True
                    exit_reason = f'跌破{exit_ma} {defend_line[i-1]:.2f}'
            else:
                # 多層機制：六層出場條件
                # 昨日收盤已確認的出場（①④⑤⑥）→ 今日開盤就賣，不再等盤中
                if pending_exit_reason:
                    do_exit = True
                    exit_reason = pending_exit_reason
                    pending_exit_reason = ""

                # ② ATR 停損（盤中最低觸發，以停損價結算；跳空跌破則以開盤結算，較保守）
                elif trade_stop_loss is not None and cur_low <= trade_stop_loss:
                    do_exit = True
                    exec_exit = min(open_vals[i], trade_stop_loss)
                    exit_reason = f'ATR停損 {trade_stop_loss:.2f}'

                # ③ ATR 目標（盤中最高觸發，以目標價結算；跳空衝過則以開盤結算）
                # 同日若停損與目標皆觸發 → ② 先判定，保守採停損
                elif trade_target is not None and cur_high >= trade_target:
                    do_exit = True
                    exec_exit = max(open_vals[i], trade_target)
                    upside = (exec_exit / entry_price - 1) * 100
                    exit_reason = f'ATR目標 {trade_target:.2f}（+{upside:.1f}%）'

                else:
                    # 以下用今日收盤判斷，成立就記下理由、明日開盤執行
                    # ① 正乖離 > 30%
                    if not math.isnan(ma20[i]) and ma20[i] > 0:
                        if cur_price > ma20[i] * 1.3:
                            pending_exit_reason = (
                                f'極端出貨：正乖離MA20達'
                                f'{(cur_price/ma20[i]-1)*100:.1f}%（Climax Exit，隔日強制）'
                            )

                    # ① 爆量 + 長上影線
                    if not pending_exit_reason and not math.isnan(vol_ma20[i]) and vol_ma20[i] > 0:
                        if volume[i] > 5 * vol_ma20[i]:
                            open_val = open_vals[i]
                            body = abs(cur_price - open_val)
                            upper_shadow = cur_high - max(cur_price, open_val)
                            if upper_shadow > body * 0.5 or cur_price < open_val:
                                pending_exit_reason = (
                                    f'極端出貨：爆量{volume[i]/vol_ma20[i]:.1f}倍+'
                                    f'{"長上影線" if upper_shadow>body*0.5 else "收黑"}（Climax Exit）'
                                )

                    # ④⑤⑥ 各自獨立判斷、前面沒觸發才往下（2026-12-26）。舊版接成 elif：
                    # 滿 min_hold_days 後永遠進 ④ 那支，沒跌破也不會再看 ⑤⑥。
                    # ④ Chandelier Exit
                    if not pending_exit_reason and hold_days >= min_hold_days and atr_series[i] > 0:
                        chandelier_stop = highest_high - 2.0 * atr_series[i]
                        if cur_price < chandelier_stop:
                            pending_exit_reason = f'Chandelier止利 {chandelier_stop:.2f}'

                    # ⑤ Time Stop（15日 + 報酬 < 5%）
                    if not pending_exit_reason and hold_days >= 15:
                        gross_ret = (cur_price / entry_price - 1) * 100
                        # 只扣出場這一邊：entry_price 已含進場成本
                        friction = (DEFAULT_FEE_RATE + DEFAULT_SLIPPAGE_RATE) * 100
                        net_ret = gross_ret - friction
                        if net_ret < 5.0:
                            pending_exit_reason = f'時間停損：持倉{hold_days}日，報酬{net_ret:.1f}%'

                    # ⑥ EMA 停損
                    if not pending_exit_reason and hold_days >= min_hold_days and cur_price < defend_line[i]:
                        pending_exit_reason = f'跌破{exit_ma} {defend_line[i]:.2f}'

            if do_exit:
                # 計算損益（含摩擦成本）
                # 成交價 exec_exit：ATR 停損/目標＝盤中觸價；其餘＝昨日收盤確認、今日開盤執行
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
        # 曲線最前面補期初資金：區間第一天開盤就進場時，當天的損益才算得到（同 swing.py 的 equity_curve）
        equity_curve = pd.Series([float(initial_capital)] + equity_daily.tolist())
        daily_rets = equity_curve.pct_change().dropna()
        if len(daily_rets) > 0:
            sharpe = self.sharpe_ratio(daily_rets)
            mdd = calculate_max_drawdown(equity_curve.to_numpy())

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
