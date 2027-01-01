"""
scripts/stock_profile.py  ·  個股評價資料收集器（台股／美股通用）

供 `stock-evaluator` agent 使用：**決定性的資料收集放這裡、判讀留給 agent**。
理由是同一支股票在同一天跑兩次應該得到同一組數字——若讓 agent 每次自己拼 SQL 與
指標，數字會隨對話漂移，事後也無從追。本檔輸出 JSON（`--json`）或人類可讀報表。

用法：
    python scripts/stock_profile.py 2330
    python scripts/stock_profile.py AAPL --json

── 資料源分工（台股與美股深度天生不對等，不硬湊）────────────────────────────
  價格/現價/52週   ：Yahoo v8（`service.ohlc_universal`，兩市場同一條路徑，含當日）
  台股 技術/型態   ：tw_stock_climber DB 的 **Adj_Close**（climber 自身慣例，T-10 世代
                     起 detect_* 一律 Adj_Close；用未還原收盤會在除息前後產生假型態）
  台股 估值/籌碼   ：同 DB 的 PE/PB/Yield/三大法人/融資券/TDCC（2016 起全史）
  美股 技術/型態   ：Yahoo OHLCV（**無本地源**，故無估值/籌碼維度——這是事實不是疏漏）
  型態偵測         ：climber `analyzers.panel_indicators` 的純函式（兩市場共用同一份
                     判定邏輯，只是餵不同來源的 panel）

── 誠實邊界（agent 撰寫筆記時必須照抄）──────────────────────────────────────
  1. 「短線特性」欄位（流動性/波動/量能）是**描述性事實**，不是預測；門檻（如日均成交額
     一億）是市場慣例分級，**未經回測**。
  2. 已回測的只有 Cow 台股雷達各維（AUC 見 `_governance/FINDINGS-cow-radar-backtests.md`）。
     **美股沒有**——2026-07-02 回測 50 檔三維全近雜訊 AUC~0.5，Cow 已撤下該面板。
  3. 本檔**不輸出任何綜合「可炒性總分」**。把未回測維度加權成一個分數會讓人以為它經過
     驗證（CONSTITUTION 8-12 量化紀律）。要排序請用各欄位自己看。
"""
import argparse
import json
import os
import sqlite3
import sys
from datetime import date, datetime

import numpy as np
import pandas as pd

_COW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _COW not in sys.path:
    sys.path.insert(0, _COW)

# climber：同層 repo（比照 scripts/tw_variant_extract.py 的解析方式），可用環境變數覆蓋
_CLIMBER = os.getenv("TW_CLIMBER_REPO") or os.path.normpath(
    os.path.join(_COW, "..", "tw_stock_climber"))
_CLIMBER_DB = os.getenv("TW_CLIMBER_DB") or os.path.join(
    _CLIMBER, "db", "twse_official_data.db")

from core.indicators import calculate_technical_indicators          # noqa: E402
from core.momentum import momentum_ref_rows, time_series_momentum   # noqa: E402
from core.relative_high_tw import (compute_relative_high_tw, reachable_max_tw,   # noqa: E402
                                   relative_high_tw_meta, vol_snapshot)
from core.relative_universal import midrank_pctile                  # noqa: E402
from core.trend_direction import compute_trend_score, trend_meta    # noqa: E402
from service.ohlc_universal import (classify_symbol, fetch_ohlc,    # noqa: E402
                                    fetch_live_quote, fetch_quote_meta, KIND_LABEL)

# 流動性分級門檻（**市場慣例，非回測值**）：日均成交金額，台股新台幣／美股美元。
# 用途只是「這檔進得去出得來嗎」的量級感，不是選股訊號。
_LIQ_TIERS_TW = ((1e8, "充裕"), (1e7, "中等"), (0, "偏薄"))
_LIQ_TIERS_US = ((5e7, "充裕"), (5e6, "中等"), (0, "偏薄"))

# 「近 2 年」滾動窗的根數＝2 × 243（台股實測交易日/年；美股 251、幣 365，見
# `core/term_ui.py` 均線組註解）。**兩市場共用同一根數**：這個窗的用途是讓分位母體不被
# 名目成交額的長期成長汙染，美股少算 16 根不影響該目的，故不為此分市場再開一組常數。
_BARS_2Y = 486

# climber daily_quotes 取幾根：**不是隨手取的數**。量能/成交額分位的母體就是這段歷史，
# 餵 400 根等於拿 1.7 年的短母體去比，與 Cow 台股量能維的校準口徑（expanding，面板自
# 2016-01-01）不一致——那正是 2026-08-11 修掉的同一個病（見 README v3.36）。
# 3000 ≈ 12 年，涵蓋 climber DB 自 2016 起的全史。**改小此值＝改分位定義。**
_CLIMBER_DAYS = 3000


# ──────────────────────────────────────────────────────────────────────────
# 資料源
# ──────────────────────────────────────────────────────────────────────────

def _climber_conn():
    """climber DB 連線；找不到檔案回 None（美股本來就用不到，台股則降級並在輸出標明）。"""
    if not os.path.exists(_CLIMBER_DB):
        return None
    return sqlite3.connect(f"file:{_CLIMBER_DB}?mode=ro", uri=True)


def _climber_history(con, stock_id: str) -> pd.DataFrame:
    """climber daily_quotes → 近 `_CLIMBER_DAYS` 根，欄名轉 Cow 慣例的 lowercase。

    **close 用 Adj_Close**（climber T-10 世代慣例；未還原收盤會在除息前後造出假型態），
    且 **open/high/low 同乘 `Adj_Close/Close` 一起還原**——只還原 close 會讓
    `|high − close.shift()|` 這類跨欄比較吃到還原因子本身：2330 近 400 根的因子從
    0.9744 漂到 1.0000，等於憑空生出最多 2.6% 的假跳空與假 true range。
    climber 自己的 `build_price_panels` 只換 close 欄，本檔刻意不照抄那個混用。

    取幾根是分位定義的一部分，故寫成模組常數而非可調參數（見 `_CLIMBER_DAYS`）。
    SELECT 只取真的有人讀的欄位：估值 PE/PB/Yield、法人三欄、Margin_Balance。
    （Dealer_BuySell／Short_Balance 曾在此但全檔無消費端，留著會讓人以為自營商與
    券資比有被納入評分——實際沒有。要納入是加功能，不是改 SQL 就好。）"""
    q = ("SELECT Date, Open, High, Low, Close, Adj_Close, Volume, PE, PB, Yield, "
         "Foreign_BuySell, Trust_BuySell, Total_Inst_BuySell, "
         "Margin_Balance FROM daily_quotes "
         "WHERE Stock_ID = ? ORDER BY Date DESC LIMIT ?")
    df = pd.read_sql_query(q, con, params=[stock_id, _CLIMBER_DAYS])
    if df.empty:
        return df
    df = df.iloc[::-1].reset_index(drop=True)
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.set_index("Date")
    adj = df["Adj_Close"].fillna(df["Close"])
    ratio = (adj / df["Close"]).replace([np.inf, -np.inf], np.nan).fillna(1.0)
    df["close"] = adj
    for src, dst in (("Open", "open"), ("High", "high"), ("Low", "low")):
        df[dst] = df[src] * ratio
    return df.rename(columns={"Volume": "volume"})


def _climber_name(con, stock_id: str):
    row = con.execute("SELECT Name, Market FROM stock_list WHERE Stock_ID = ?",
                      [stock_id]).fetchone()
    return (row[0], row[1]) if row else (None, None)


# 集保資料距日線截止日最長容許天數（對齊線上 get_tdcc 與 tw_position_calib 口徑）
_TDCC_MAX_AGE_DAYS = 34


def _to_date(val) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = str(val).strip()
    if len(s) == 8 and s.isdigit():
        s = f"{s[:4]}-{s[4:6]}-{s[6:]}"
    return pd.Timestamp(s).date()


def _climber_tdcc(con, stock_id: str, as_of=None):
    row = con.execute(
        "SELECT Date, major_pct, mid_pct, retail_pct FROM tdcc_holding "
        "WHERE Stock_ID = ? AND major_pct > 0 ORDER BY Date DESC LIMIT 1",
        [stock_id],
    ).fetchone()
    if not row:
        return None
    if as_of is not None and abs((_to_date(as_of) - _to_date(row[0])).days) > _TDCC_MAX_AGE_DAYS:
        return None
    return {"as_of": row[0], "major_pct": row[1], "mid_pct": row[2], "retail_pct": row[3]}


# ──────────────────────────────────────────────────────────────────────────
# 指標
# ──────────────────────────────────────────────────────────────────────────

def _tier(value, tiers):
    for lo, label in tiers:
        if value >= lo:
            return label
    return tiers[-1][1]


def _midrank(s):
    """序列最後一筆在該序列中的 midrank 分位（0–1）；不足 60 點回 None。
    公式走 `core.relative_universal.midrank_pctile`（與台股量能維同一份口徑）——本檔把
    成交額分位與股數分位並列印給使用者比較，兩邊各寫一份就會靜默漂移。"""
    if s is None or len(s) < 60:
        return None
    return round(midrank_pctile(s.to_numpy(dtype=float)), 4)


def short_term_traits(df: pd.DataFrame, is_tw: bool, shares_out=None, currency=None) -> dict:
    """短線交易特性（**全部是描述性事實，非預測、未回測**）。

    收錄的每一項都必須能回答「這檔股票適不適合短進短出」這個機械問題：
      流動性  → 進得去出得來嗎（日均成交金額；門檻為市場慣例分級）
      波動    → 有沒有值得做的振幅（ATR%、日振幅分位）
      跳空    → 隔日開盤風險多大（停損會不會被跳過去）
      量能    → 現在是活的還是死的（分位＋量比，複用 Cow 量能維同一份實作）
      漲跌停  → 台股 ±10% 制度下的極端日頻率（美股無此制度，欄位為 None）
    """
    out = {}
    close, high, low, vol = df["close"], df["high"], df["low"], df["volume"]
    turnover = (close * vol).dropna()
    for w in (20, 60):
        out[f"turnover_{w}d"] = float(turnover.tail(w).mean()) if len(turnover) >= w else None
    # 非台股的成交額單位跟著 Yahoo meta 的幣別走：海外掛牌（如 LSE 的 GBp 便士計價）
    # 套美元門檻會差 100 倍 → 只有 TWD／USD 有分級，其餘明確給 None（未分級，不是「偏薄」）。
    unit = "TWD" if is_tw else (currency or "USD")
    tiers = {"TWD": _LIQ_TIERS_TW, "USD": _LIQ_TIERS_US}.get(unit)
    out["liquidity_tier"] = (_tier(out["turnover_20d"], tiers)
                             if out["turnover_20d"] is not None and tiers else None)
    out["turnover_unit"] = unit

    # ATR 直接讀 `calculate_technical_indicators` 已算好的欄，**不自己再算一份**。
    # 原本這裡自算 `tr.rolling(14).mean()`（SMA），但 core/indicators 產出的 `ATR` 是
    # pandas-ta 的 **Wilder RMA** → 同一支股票在 watcher 與本檔會印出兩個不同的
    # 「ATR(14) x.xx%/日」。`core/risk.py` 檔頭正是為了「避免公式在兩邊分別維護後漂移」
    # 而存在，這裡再寫一份等於當面違反它（2026-08-12 closer 審查抓到）。
    atr14 = df["ATR"].iloc[-1] if "ATR" in getattr(df, "columns", []) else None
    out["atr14_pct"] = (float(atr14 / close.iloc[-1] * 100)
                        if atr14 is not None and pd.notna(atr14) else None)

    amp = ((high - low) / close).tail(60).dropna() * 100
    out["amp_median_pct"] = float(amp.median()) if len(amp) else None
    out["amp_p90_pct"] = float(amp.quantile(0.9)) if len(amp) else None

    gap = (df["open"] / close.shift() - 1).abs().tail(60).dropna() * 100
    out["gap_over_2pct_ratio"] = float((gap > 2).mean()) if len(gap) else None

    snap = vol_snapshot(df)
    out["vol_pctile"] = round(snap["pctile"], 4) if snap else None
    out["vol_ratio_5_60"] = round(snap["ratio"], 3) if snap else None
    # ── 活躍度：三個指標，平穩性各不相同，**主指標只用平穩的那兩個** ──────────
    #
    # 走過的兩個彎路（留著當反例，不要再犯）：
    #  ① **股數分位**：volume 雖已還原股票分割，但股數本身隨股價長期漂移——NVDA 分年
    #     日量中位數 2016 3.97 億股 → 2026 1.59 億股（同期收盤 1.7 → 195.7），股數分位
    #     顯示「十年最低 0 分位」讀起來像沒人交易，實際日成交額 $26B 是最活躍的一檔。
    #  ② **全史成交額分位**：改用金額後方向相反但是同一種病——名目金額長期成長
    #     （2330 分年日成交額中位數 2016 38.3 億 → 2026 834.5 億，21.8x），expanding
    #     全史分位讓近年天數天然落在高分位。實測 2330 全史 94 vs 近 2 年滾動 68，
    #     **差 25 個百分點**（1101 對照組亦差 19）。那 94 分有一大截是股價成長不是活躍度。
    #
    # → 主指標改用**天生平穩**的兩個：週轉率（量 ÷ 已發行股數，無量綱、不隨價格漂移）
    #   與金額量比（自己比自己，分子分母同單位同期，通膨與股價成長自動相消）。
    #   全史金額分位降級為「名目金額的歷史位置」參考欄，另出近 2 年滾動版。
    #   股數分位維持不動——它是 Cow 台股量能維的**校準口徑**（AUC 0.648），不可換單位。
    to5 = turnover.rolling(5).mean().dropna()
    to60 = turnover.rolling(60).mean().dropna()
    out["turnover_ratio_5_60"] = (round(float(to5.iloc[-1] / to60.iloc[-1]), 3)
                                  if len(to60) and to60.iloc[-1] > 0 else None)
    out["turnover_pctile"] = _midrank(to5)                       # 全史（名目，會隨股價漂）
    out["turnover_pctile_2y"] = _midrank(to5.tail(_BARS_2Y))     # 近 2 年滾動（較平穩）

    ret = (close / close.shift() - 1).tail(60).dropna() * 100
    out["limit_move_days_60"] = int((ret.abs() >= 9.5).sum()) if is_tw and len(ret) else None
    out["turnover_rate_pct"] = (float(vol.tail(20).mean() / shares_out * 100)
                                if shares_out else None)
    return out


def climber_patterns(df: pd.DataFrame, stock_id: str) -> dict:
    """climber `analyzers.panel_indicators` 的型態判定（策略二/三/四 = 最貼近「炒短線」）。
    只吃 panel（close/high/low/volume DataFrame），不需要 climber 的 DatabaseManager，
    故台股（climber DB）與美股（Yahoo）能共用**同一份判定邏輯**。
    climber repo 不在或 import 失敗 → 回 {"available": False, ...}，不中斷。"""
    if _CLIMBER not in sys.path:
        sys.path.insert(0, _CLIMBER)
    # climber import 時會 logging.info 印一行 [Settings] DB=… 到 stdout，污染 --json 輸出
    # （JSON 前多一行非 JSON 文字，呼叫端 json.loads 直接炸）。壓到 WARNING 以上。
    import logging
    logging.getLogger("TWStockClimber").setLevel(logging.WARNING)
    try:
        from analyzers.panel_indicators import compute_panel_patterns, compute_panel_features
    except Exception as e:      # noqa: BLE001
        return {"available": False, "reason": f"climber analyzers 不可用：{str(e)[:80]}"}
    sub = df.tail(252)
    panels = {k: pd.DataFrame({stock_id: sub[k].to_numpy(dtype=float)})
              for k in ("close", "high", "low", "volume")}
    panels["stock_ids"] = [stock_id]
    try:
        pat = compute_panel_patterns(panels).get(stock_id, {})
        feat = compute_panel_features(panels).get(stock_id, {})
    except Exception as e:      # noqa: BLE001
        return {"available": False, "reason": f"型態計算失敗：{str(e)[:80]}"}
    return {"available": True, "patterns": {k: bool(v) for k, v in pat.items()},
            "features": {k: (None if v is None or (isinstance(v, float) and np.isnan(v))
                             else float(v)) for k, v in feat.items()}}


# ──────────────────────────────────────────────────────────────────────────
# 主流程
# ──────────────────────────────────────────────────────────────────────────

def profile(raw_symbol: str) -> dict:
    try:
        info = classify_symbol(raw_symbol)
    except ValueError as e:   # 空字串、單獨 USDT 等無效代號：印一行錯誤、exit 1，不吐 traceback
        raise SystemExit(f"[錯誤] {e}") from None
    is_tw = info["kind"] == "tw_stock"
    if info["kind"] == "crypto":
        raise SystemExit("本工具只評價股票；幣對請用 watcher.py / BTC_WATCH.py")

    yq = fetch_ohlc(info["yahoo"])                 # 10y 日線（Cow 單一價格路徑）
    meta = fetch_quote_meta(info["yahoo"])
    live = fetch_live_quote(info["yahoo"])
    con = _climber_conn() if is_tw else None

    # 技術/型態用的 df：台股走 climber Adj_Close（除息還原），美股走 Yahoo
    src_note, tech_df = "Yahoo v8（未還原收盤）", yq
    if is_tw and con is not None:
        cdf = _climber_history(con, info["display"])
        if not cdf.empty and len(cdf) >= 120:
            src_note, tech_df = f"climber DB Adj_Close（至 {cdf.index[-1].date()}）", cdf
    ind = calculate_technical_indicators(tech_df)
    row = ind.iloc[-1]

    # 來源追蹤：比照 Cow service 層慣例（`fetch_realtime_data` 的 price_source）——
    # 退回判斷**只做一次、結果存成欄位**，下游（agent／`render`）直接讀 `price_source`，
    # 不必各自對 `live` 再推論一遍（leaky abstraction，見專案 CLAUDE.md〈service 層
    # fallback chain〉）。⚠️ 判斷本身目前落在本檔而非 service：`fetch_live_quote` 只回
    # 原始欄位、不含來源標記，watcher 也各自判一次——真正的單一出口要等 service 層補
    # `resolve_live_price`（比照既有的 `resolve_live_volume`）。
    # 2026-08-12 驗收：2330 的 price 與 prev_close 恰好同值、chg 0.00%，從輸出無從分辨
    # 是即時報價還是回退到收盤。
    price_source = "Yahoo 即時報價" if live.get("price") else "日線收盤（即時報價取得失敗）"
    price = live.get("price") or float(yq["close"].iloc[-1])
    # 52 週高低：用 **Yahoo 未還原序列 + 日曆 365 天**。
    #  · 未還原：與上面的 `price`（即時成交價，本來就是未還原）同基準。拿 climber 的
    #    還原序列算低點、再跟未還原現價比位置，才是真的混用口徑。
    #  · 日曆 365 天而非 tail(252)：252 「根」對台股是 54 週、對幣對只有 36 週
    #    （watcher 亦有同款潛在陷阱，見 README v3.37）。「52 週」就該用時間定義。
    win = yq[yq.index >= yq.index[-1] - pd.Timedelta(days=365)]
    hi52, lo52 = float(win["high"].max()), float(win["low"].min())

    shares_out = None
    if is_tw:
        try:
            from service.tw_chip import get_shares_outstanding
            shares_out = get_shares_outstanding(info["display"])
        except Exception:      # noqa: BLE001 — 週轉率屬加值欄位
            shares_out = None

    out = {
        "symbol": info["display"],
        "yahoo_symbol": info["yahoo"],
        "market": KIND_LABEL.get(info["kind"], info["kind"]),
        "name": meta.get("longName") or meta.get("shortName"),
        "exchange": meta.get("fullExchangeName"),
        "currency": meta.get("currency"),
        # ⚠️ `run_at` 是**執行時鐘**，不是資料時間。盤中跑，現價/漲跌%/52週位置/市值都會漂
        # （實測同日 09:25 與 09:29 兩次：2,400.00 → 2,405.00）。真正的資料截止日看
        # `data_as_of`（技術面/型態/雷達）與 `chip.as_of`／`chip.tdcc.as_of`（籌碼）。
        # 消費端標時間戳必須三個都標，只標執行時鐘會產生「假新鮮」的時間戳。
        # 舊欄位 `as_of` 已移除（語意曖昧、和 chip.as_of 同名不同義，留著遲早再騙人一次）。
        "run_at": datetime.now().strftime("%Y-%m-%d %H:%M"),
        "price": price,
        "price_source": price_source,
        "prev_close": live.get("prev_close"),
        "hi_lo_52w_basis": "Yahoo 未還原收盤，日曆 365 天（與即時現價同基準）",
        "chg_pct": ((price / live["prev_close"] - 1) * 100
                    if live.get("prev_close") else None),
        "hi_52w": hi52, "lo_52w": lo52,
        "pos_52w_pct": (price - lo52) / (hi52 - lo52) * 100 if hi52 > lo52 else None,
        "history_from": str(yq.index[0].date()),
        "bars": len(yq),
        # 分位母體＝tech_df（台股是 climber、美股是 Yahoo），與 history_from 可能不同來源、
        # 不同長度。2026-08-12 驗收抓到 render 拿 history_from 去標分位母體 → 台股顯示
        # 「2016 起全史」但實際只有 400 根 ≈1.7 年。**標示母體一律用這兩個欄位。**
        "tech_from": str(tech_df.index[0].date()),
        "tech_bars": len(tech_df),
        # 涵蓋率＝實際根數 ÷ 該區間應有的交易日數。「X 起 N 根」字面為真卻會**暗示連續性**：
        # climber 的 6782 首列是 2021-01-13、共 893 根，看起來像 5.6 年連續資料，實際
        # 2021 年只有 1 列、2022 年 25 列，2023 才開始完整 → 分位母體其實是 3.6 年。
        # 低涵蓋率不影響分位算得對不對，但會讓「母體＝2021 起」這個標示騙人。
        "tech_coverage": _coverage(tech_df, is_tw),
        "data_as_of": str(tech_df.index[-1].date()),   # 技術面/型態/雷達的資料截止日
        "market_cap": price * shares_out if shares_out else None,
        "shares_outstanding": shares_out,
        "tech_source": src_note,
        # 傳 `ind` 不是 `tech_df`：ATR 要讀 calculate_technical_indicators 算好的欄
        # （單一真實來源，見 short_term_traits 內註解）。其餘欄位 ind 都繼承自 tech_df。
        "short_term": short_term_traits(ind, is_tw, shares_out, meta.get("currency")),
        "patterns": climber_patterns(tech_df, info["display"]),
        # 顯示用（含對齊空白）與機器用分開：`momentum_rows` 是預排版字串，消費端要拿
        # 3M/6M/12M 三個數字得剖字串（2026-08-12 驗收）→ 機器用的走 `_momentum_block`
        # （為何刻意不帶 stance 見該函式）。
        "momentum_rows": momentum_ref_rows(ind),
        "momentum": _momentum_block(ind),
    }

    trend = compute_trend_score(row, ind)
    out["trend"] = {"score": trend[0], "label": trend_meta(trend[0])[0],
                    "detail": [f"{v['score']:+d}/±{v['max']} {v['label']}"
                               for v in trend[1].values()] if isinstance(trend[1], dict) else []}

    if is_tw and con is not None:
        cdf_last = tech_df.iloc[-1]
        chip = {
            "valuation": {"pe": _f(cdf_last.get("PE")), "pb": _f(cdf_last.get("PB")),
                          "yield": _f(cdf_last.get("Yield"))},
            "institutional": {"total_net": _f(cdf_last.get("Total_Inst_BuySell")),
                              "foreign": _f(cdf_last.get("Foreign_BuySell")),
                              "trust": _f(cdf_last.get("Trust_BuySell")),
                              # 單位比照 short_term.turnover_unit 的既有做法明寫出來：
                              # climber daily_quotes 的三大法人買賣超存的是**股數**，
                              # 不標的話消費端無從分辨是張/股/仟股（2026-08-12 驗收）。
                              "unit": "股"},
            "margin": {"fin_chg_pct": _margin_chg(tech_df)},
            "tdcc": _climber_tdcc(con, info["display"], tech_df.index[-1]),
            "as_of": str(tech_df.index[-1].date()),
        }
        # 財報基期跨源補欄（climber 沒有這欄，只有 TWSE/TPEx 估值日檔有）→ 見 `_pe_fiscal_quarter`。
        chip["valuation"].update(
            {"pe_fiscal_quarter": (fq := _pe_fiscal_quarter(
                info["display"], chip["as_of"], chip["valuation"]["pe"]))["quarter"],
             "pe_fiscal_quarter_raw": fq["raw"],
             "pe_fiscal_quarter_note": fq["note"]})
        out["chip"] = chip
        # 月營收**刻意放在 chip 外**：chip 會整包餵進雷達評分，而月營收無歷史序列不可回測。
        out["revenue"] = _monthly_revenue(info["display"])
        name, market = _climber_name(con, info["display"])
        # 台股**中文名優先**：Yahoo 對台股回的是英文登記名（6782 → "Visco Vision Inc."），
        # 消費端要用中文名寫報告標題時，若只拿得到英文名就得憑記憶翻譯——而憑記憶陳述
        # 正是規範禁止的。climber `stock_list` 有全名，有就蓋掉 Yahoo 的。
        out["name_en"] = out["name"]
        out["name"] = name or out["name"]
        out["tw_market"] = market
        h = compute_relative_high_tw(row, ind, chip=chip)
        out["radar"] = {
            "high": {"score": h[0], "reachable_max": reachable_max_tw(h[1]), "label": relative_high_tw_meta(h[0])[0],
                     "dims": _dims(h[1])},
            # 抄底 2026-12-25 撤下：四維全無訊號（總分 AUC 0.486，見 core/relative_low_tw 檔頭）。
            # 保留 key 給 None，--json 消費端才分得出「撤下」與「漏抓」。
            "low": None,
            "low_note": "台股抄底分數已撤下（重驗總分 AUC 0.486，與亂猜無異），不提供",
            # 涵蓋率警語也要掛在雷達：量能維吃的是同一個受涵蓋率影響的分位，
            # 只看雷達區塊的讀者原本無從得知母體有缺漏（2026-08-12 驗收）。
            "coverage_note": (
                f"⚠ 量能維的分位母體涵蓋率僅 {out['tech_coverage']*100:.0f}%，"
                "分位只能讀成「有資料那幾年內偏高/偏低」"
                if (out.get("tech_coverage") or 1) < 0.9 else None),
        }
    else:
        out["chip"] = None
        out["radar"] = None
        # 月營收是 MOPS 台股專有源；美股要等值資料得走付費財報 API → 明確給 None 而非省略欄位，
        # 讓 --json 消費端兩個市場拿到同一組 key（省略欄位會逼消費端寫 `if "revenue" in p`）。
        out["revenue"] = None
        out["radar_note"] = ("非台股無免費籌碼/估值源；純 OHLCV 三維雷達 2026-07-02 以美股 "
                             "50 檔回測 AUC~0.5 近雜訊，Cow 已撤下該面板 → 本報告不提供雷達分數")
    if con is not None:
        con.close()
    return out


def _dims(signals: dict) -> dict:
    """雷達各維 → **結構化** dict，不是渲染字串。

    2026-08-12 驗收：原本存的是 `"20/30 背離 🔴 RSI+MACD 雙頂；RSI ⚪ 中性(53)"`，
    消費端要拿 20 與 30 得跨 emoji 與全形分號做字串剖析——`--json` 宣稱結構化輸出，
    實際只是把終端排版塞進 JSON。

    一併帶出各維的 `sub`（維度自己算出的原始數值），這也順帶補上法人維的不對稱：
    融資維有 `chip.margin.fin_chg_pct` 數值欄，法人「+9% 均量」這個經 20 日均量正規化
    的比率卻只存在渲染字串裡 → 現在在 `dims.institution.sub.ratio_pct` 有全精度值。"""
    return {k: {"score": v.get("score"), "max": v.get("max"), "label": v.get("label"),
                "note": v.get("note"), "sub": v.get("sub") or {}}
            for k, v in signals.items()}


def _momentum_block(df) -> dict:
    """JSON 的 `momentum` 區塊：**只給 rets，刻意不帶 `stance`/`label`**。

    TSM 當訊號在 BTC 上已回測否決（`tests/momentum_backtest.py` 2026-07，無預測力、
    打不贏 B&H），`momentum_ref_rows` 本來就刻意不掛燈號以免被讀成交易訊號——JSON 這邊
    要是把 stance 放回去，等於從後門把否決掉的東西又送到消費端手上。
    獨立成函式是為了讓這個「不准送出去」的不變量能被直接測到（`tests/test_stock_profile.py`）；
    內嵌在 `profile()` 的 dict literal 裡時，測試只能自己重打一份而驗不到真東西。"""
    rets = time_series_momentum(df).get("rets") or {}
    return {"returns_pct": {k: (None if v is None else round(v * 100, 2))
                            for k, v in rets.items()},
            "note": "過去報酬為中性事實；TSM 當訊號已回測否決，故不提供 stance"}


def _coverage(df, is_tw: bool):
    """實際根數 ÷ 該起訖區間應有的交易日數（台股 243 根/年、美股 251、實測 Yahoo 10y）。
    <1 代表期間有整段缺漏，母體不如首列日期看起來那麼長。區間過短回 None（分母不穩）。"""
    span_days = (df.index[-1] - df.index[0]).days
    if span_days < 120:                 # 過濾後 expected 恆為正，無須再防除以零
        return None
    expected = span_days / 365.25 * (243 if is_tw else 251)
    return round(min(len(df) / expected, 1.0), 3)


def _f(v):
    try:
        f = float(v)
        return None if np.isnan(f) else f
    except (TypeError, ValueError):
        return None


# 兩筆融資餘額相隔超過這麼多天就視為跨越資料斷層，不當成「日變化」用
_MARGIN_MAX_GAP_DAYS = 5


def _margin_chg(df):
    """融資餘額**日變化%**（climber DB 才有 Margin_Balance）。資料不可用時回 None。

    ⚠️ 這個值會直接餵進 `compute_relative_high_tw` 的 `leverage` 維（2026-12-25 前也餵抄底側，
    已撤下），門檻是在**日變化**上校準的（正本
    `scripts/tw_calib_extract.py` 用 `Margin_Balance.pct_change()`＝日變化）。
    餵不同口徑進去就是拿別的尺去量校準好的門檻。

    舊版寫 `m.iloc[-1] / m.iloc[-6]`（宣稱「近 5 日」）踩了兩層錯，2026-08-12 實查：
      ① 口徑本身就不是日變化；
      ② 更糟的是 `dropna()` 會**把資料斷層吃掉**——climber 的 Margin_Balance 自
         2026-07-10 起整段斷掉、只剩 07-31 孤立一筆，於是「近 5 個資料點」實際跨了
         **28 天**，2330 得到 −15.13%、6782 −5.49%，兩檔都因此拿到 leverage 滿分 40
         並被標成「斷頭清洗」，直接撐起抄底 53／76 分。

    修法：只認**相鄰兩筆**且日期相距 ≤ `_MARGIN_MAX_GAP_DAYS` 天（容連假）。跨斷層一律
    回 None，寧可整維沒資料（該維會顯示「⚪ 無資料」給 0 分）也不要靜默餵錯尺度的數字。
    """
    if "Margin_Balance" not in getattr(df, "columns", []):
        return None
    m = pd.to_numeric(df["Margin_Balance"], errors="coerce").dropna()
    if len(m) < 2 or m.iloc[-2] == 0:
        return None
    gap_days = (m.index[-1] - m.index[-2]).days
    if gap_days > _MARGIN_MAX_GAP_DAYS:
        return None                      # 跨資料斷層 → fail-loud，不假裝是日變化
    return float((m.iloc[-1] / m.iloc[-2] - 1) * 100)


def _pe_fiscal_quarter(symbol: str, as_of: str, climber_pe):
    """
    這份 PE 的**財報基期**＝近四季（TTM）EPS 的**截止季**（`2026Q2`），不是單季 EPS 的季別。
    回 {quarter, raw, note}，三欄都可能是 None。

    為什麼要跨源對帳：`chip.valuation` 的 PE/PB/殖利率讀的是 **climber DB**，但基期欄
    climber 沒有，只有 TWSE `BWIBBU_d`／TPEx `peQryDate` 的第 8 欄有。兩邊是不同資料源，
    直接把 TWSE 的基期貼到 climber 的 PE 上，等於假設兩者必然同步——實測同日同值只證明
    **那一天**一致，不構成通則。
    故：兩邊 PE 差距 > 0.01 就**不給基期**，改回一句 note 說明不一致（fail-loud），
    寧可「基期未知」也不要標一個可能屬於別份 PE 的季別。

    基期本身的用途：同一天不同股票的基期可以不同（2026-08-11 實測 6782 `115/2`、
    2330 `115/1`），而「PE 低＝便宜」在循環股高峰期會反過來——沒有基期就查不出這件事。
    """
    try:
        from service.tw_chip import get_valuation
        v = get_valuation(symbol, as_of.replace("-", ""))
    except Exception as e:          # noqa: BLE001 — 基期屬加值欄位，抓不到不該讓整份報告掛掉
        return {"quarter": None, "raw": None, "note": f"財報基期查詢失敗（{type(e).__name__}），基期未知"}
    if not v:
        return {"quarter": None, "raw": None,
                "note": f"TWSE/TPEx 估值檔在 {as_of} 查無此檔 → 基期未知"}
    live_pe = v.get("pe")
    if climber_pe is not None and live_pe is not None and abs(float(climber_pe) - float(live_pe)) > 0.01:
        return {"quarter": None, "raw": v.get("pe_fiscal_quarter_raw"),
                "note": (f"⚠ 跨源 PE 不一致（climber {climber_pe} vs TWSE/TPEx {live_pe}，"
                         f"同為 {as_of}）→ 不套用基期 {v.get('pe_fiscal_quarter_raw')}，基期未知")}
    return {"quarter": v.get("pe_fiscal_quarter"),
            "raw": v.get("pe_fiscal_quarter_raw"), "note": None}


def _monthly_revenue(symbol: str):
    """
    最新一期月營收（MOPS 彙總）。抓不到回 None——與其他加值欄一致，不讓它拖垮整份報告。

    ⚠️ 這是**描述性事實**，端點只有最新一期、無歷史序列 → 不可回測，因此
    **絕不進雷達、不進趨勢分、不進任何加權**。放在 `out["revenue"]` 而不是 `out["chip"]`
    也是這個原因：`chip` 底下的東西會被 `compute_relative_*_tw` 吃進去評分，月營收不該進那條路。
    """
    try:
        from service.tw_chip import get_monthly_revenue
        return get_monthly_revenue(symbol)
    except Exception:               # noqa: BLE001
        return None


# ──────────────────────────────────────────────────────────────────────────
# 輸出
# ──────────────────────────────────────────────────────────────────────────

def _fmt_money(v, unit):
    """金額中文化。台股要有「兆」這一階——2330 市值 6.2e13，只到「億」會印成
    621,080 億元，量級瞬間讀不出來。"""
    if v is None:
        return "—"
    if unit == "TWD":
        if v >= 1e12:
            return f"{v/1e12:.2f} 兆元"
        return f"{v/1e8:.2f} 億元" if v >= 1e8 else f"{v/1e4:,.0f} 萬元"
    if unit not in (None, "USD"):         # 海外掛牌（GBp／EUR／HKD…）：不冒用 $ 符號
        return f"{v/1e6:,.1f}M {unit}"
    if v >= 1e9:
        return f"${v/1e9:,.2f}B"
    return f"${v/1e6:,.1f}M"


def render(p: dict) -> str:
    st, L = p["short_term"], []
    L.append(f"# {p['symbol']} {p['name'] or ''}（{p['market']}）")
    L.append(f"執行時間 {p['run_at']}｜{p.get('exchange') or ''} {p.get('currency') or ''}")
    tdcc_as_of = ((p.get("chip") or {}).get("tdcc") or {}).get("as_of")
    rev = p.get("revenue")
    L.append(f"**資料截止**：技術面/型態/雷達 {p['data_as_of']}"
             + (f"｜籌碼估值 {p['chip']['as_of']}" if p.get("chip") else "")
             + (f"｜TDCC {tdcc_as_of}" if tdcc_as_of else "")
             # 月營收是第四個資料時間，且它有兩個日期（資料月份 vs 出表日）——兩個都要標，
             # 只標資料月份會讓人以為月底就拿得到，實際隔月 10 號前才出表。
             + (f"｜月營收 {rev['data_month']}（出表 {rev['published_at']}）" if rev else "")
             + "｜現價為即時（盤中每次執行都會變）")
    L.append("")
    L.append("## 基本資訊")
    price_s = f"{p['price']:,.2f}" if p.get("price") is not None else "—"
    chg = f"{p['chg_pct']:+.2f}%" if p.get("chg_pct") is not None else "—"
    L.append(f"- 現價 {price_s}（{chg}）　來源：{p.get('price_source') or '—'}")
    hi_s = f"{p['hi_52w']:,.2f}" if p.get("hi_52w") is not None else "—"
    lo_s = f"{p['lo_52w']:,.2f}" if p.get("lo_52w") is not None else "—"
    L.append(f"- 52週高/低 {hi_s} / {lo_s}"
             + (f"（位置 {p['pos_52w_pct']:.0f}%）" if p.get("pos_52w_pct") is not None else "")
             + f"　〔{p.get('hi_lo_52w_basis') or ''}〕")
    if p.get("market_cap"):
        so_s = (f"{p['shares_outstanding']:,.0f}"
                if p.get("shares_outstanding") is not None else "—")
        L.append(f"- 市值 {_fmt_money(p['market_cap'], st['turnover_unit'])}"
                 f"（已發行 {so_s} 股）")
    bars_s = f"{p['bars']:,}" if p.get("bars") is not None else "—"
    L.append(f"- 資料涵蓋 {p.get('history_from') or '—'} 起 {bars_s} 根日線｜技術面來源：{p.get('tech_source') or '—'}")
    L.append("")
    L.append("## 短線交易特性〔描述性事實，非預測；門檻為市場慣例分級，未回測〕")
    L.append(f"- 流動性　20日均成交額 {_fmt_money(st['turnover_20d'], st['turnover_unit'])}"
             f"｜60日 {_fmt_money(st['turnover_60d'], st['turnover_unit'])}"
             + (f"　→ **{st['liquidity_tier']}**" if st["liquidity_tier"]
                else f"　→ 未分級（分級門檻只有 TWD／USD，本檔為 {st['turnover_unit']}）"
                if st["turnover_unit"] not in ("TWD", "USD") else "　→ —"))
    if st["turnover_rate_pct"] is not None:
        L.append(f"- 週轉率　20日均量 ÷ 已發行股數 = {st['turnover_rate_pct']:.2f}%/日")
    atr_s = f"{st['atr14_pct']:.2f}%/日" if st.get("atr14_pct") is not None else "—"
    amp_med_s = f"{st['amp_median_pct']:.2f}%" if st.get("amp_median_pct") is not None else "—"
    amp_p90_s = f"{st['amp_p90_pct']:.2f}%" if st.get("amp_p90_pct") is not None else "—"
    L.append(f"- 波動度　ATR(14) {atr_s}"
             f"｜近60日**盤中**振幅 中位 {amp_med_s} / 90分位 {amp_p90_s}")
    # 這兩個數字**不可相減當作跳空幅度**：ATR 是 14 日平均、振幅是 60 日中位數，窗口與
    # 統計量都不同，且振幅右偏（中位 << 90 分位）本就讓均值高於中位。
    # 舊版這裡有一句無條件樣板「ATR 明顯較大＝波動主要在開盤那一跳」，不看任何數字、
    # 對跳空僅 5% 的 6782 也照印，等於用固定文字冒充判讀（2026-08-12 驗收抓到）。
    # 要談跳空就直接看下一行的實測比率。
    L.append("　　　　　（兩者窗口/統計量不同，不可相減；隔夜風險看下一行實測跳空比率）")
    gap_s = (f"{st['gap_over_2pct_ratio']*100:.0f}%"
             if st.get("gap_over_2pct_ratio") is not None else "—")
    L.append(f"- 跳空　　近60日開盤跳空 >2% 佔 {gap_s}"
             "（停損被跳過去的風險）")
    # 母體一律標 tech_from/tech_bars（分位真正算在 tech_df 上），**不可用 history_from**
    # ——台股 tech_df 來自 climber、Yahoo 只提供價格，兩者長度不同（2026-08-12 驗收抓到
    # 台股顯示「2016 起全史」但實際只有 400 根 ≈1.7 年）。
    tbars_s = f"{p['tech_bars']:,}" if p.get("tech_bars") is not None else "—"
    pop = f"母體＝{p.get('tech_from') or '—'} 起 {tbars_s} 根"
    cov = p.get("tech_coverage")
    if cov is not None and cov < 0.9:
        pop += f"，**但涵蓋率僅 {cov*100:.0f}%**（期間有整段缺漏，母體沒有起始日看起來那麼長）"
    if st["turnover_ratio_5_60"] is not None:
        L.append(f"- **活躍度**　近5日/近60日**成交額**量比 {st['turnover_ratio_5_60']:.2f}x"
                 "　← 判讀「現在活不活」看這個（自己比自己，不受股價成長汙染）")
    if st["turnover_pctile_2y"] is not None:
        tp_full_s = (f"{st['turnover_pctile']*100:.0f} 分位"
                     if st.get("turnover_pctile") is not None else "—")
        L.append(f"- 金額位置　5日均成交額：近2年滾動 {st['turnover_pctile_2y']*100:.0f} 分位"
                 f"｜全史 {tp_full_s}（{pop}）")
        L.append("　　　　　（**全史分位是名目金額的歷史位置，不是活躍度**——名目成交額長期"
                 "成長，2330 分年中位數 2016 38 億→2026 835 億，全史 94 vs 近2年 68 差 25 個"
                 "百分點，那一截是股價成長不是變活躍）")
    if st["vol_pctile"] is not None:
        vr_s = f"{st['vol_ratio_5_60']:.2f}x" if st.get("vol_ratio_5_60") is not None else "—"
        L.append(f"- 量能　　5日均**股數** {st['vol_pctile']*100:.0f} 分位（{pop}）"
                 f"｜5日/60日**股數**量比 {vr_s}")
        L.append("　　　　　（股數口徑僅供對照 Cow 台股量能維的校準值 AUC 0.648，不可換單位；"
                 "股價長期漲跌會讓股數分位失真，判讀活躍度一律看上面的成交額量比）")
    if st["limit_move_days_60"] is not None:
        L.append(f"- 極端日　近60日單日 ±9.5% 以上 {st['limit_move_days_60']} 天（台股 ±10% 制度）")
    L.append("")
    tr_s = f"{p['trend']['score']:+d}" if p["trend"].get("score") is not None else "—"
    L.append(f"## 趨勢（Cow 通用軸）\n- {tr_s}/±100　{p['trend'].get('label') or '—'}")
    for d in p["trend"]["detail"]:
        L.append(f"  - {d}")
    for r in p["momentum_rows"]:
        L.append(f"- {r.strip()}")
    L.append("")
    pat = p["patterns"]
    L.append("## 型態（climber 策略二/三/四判定邏輯）")
    if not pat.get("available"):
        L.append(f"- ⚠ {pat.get('reason')}")
    else:
        hit = [k for k, v in pat["patterns"].items() if v]
        L.append(f"- 成立：{'、'.join(hit) if hit else '（無）'}")
        L.append(f"- 未成立：{'、'.join(k for k, v in pat['patterns'].items() if not v) or '（無）'}")
    L.append("")
    if p["radar"]:
        L.append("## 已回測雷達（台股籌碼，AUC 見 FINDINGS-cow-radar-backtests）")
        if p["radar"].get("coverage_note"):
            L.append(f"- {p['radar']['coverage_note']}")
        r = p["radar"]["high"]
        cap = r.get("reachable_max", 100)
        cap = f"（缺資料，可得≤{cap}）" if cap < 100 else ""
        r_score = r["score"] if r.get("score") is not None else "—"
        L.append(f"- **逃頂 {r_score}/100{cap}　{r.get('label') or '—'}**")
        for k, v in r["dims"].items():
            ds = v["score"] if v.get("score") is not None else "—"
            dm = v["max"] if v.get("max") is not None else "—"
            L.append(f"  - {k}：{ds}/{dm} {v.get('label') or '—'}")
        L.append(f"- {p['radar'].get('low_note') or '—'}")
        c = p["chip"]
        v = c["valuation"]
        # PE 一律連基期一起印（僅當 PE 本身為 None 時不印基期，避免出現「PE —（財報基期 2026Q3）」）。
        pe_val = v.get("pe")
        fq = v.get("pe_fiscal_quarter")
        pe_s = "—" if pe_val is None else f"{pe_val}（財報基期 {fq or '未知'}）"
        pb_s = "—" if v.get("pb") is None else v["pb"]
        yld_s = "—" if v.get("yield") is None else v["yield"]
        L.append(f"- 籌碼估值截至 {c.get('as_of') or '—'}："
                 f"PE {pe_s}｜PB {pb_s}｜殖利率 {yld_s}")
        if pe_val is not None and v.get("pe_fiscal_quarter_note"):
            L.append(f"  - {v['pe_fiscal_quarter_note']}")
        if c.get("tdcc"):
            td = c["tdcc"]
            maj_s = f"{td['major_pct']}%" if td.get("major_pct") is not None else "—"
            ret_s = f"{td['retail_pct']}%" if td.get("retail_pct") is not None else "—"
            L.append(f"  - TDCC {td.get('as_of') or '—'}：大戶 {maj_s}／散戶 {ret_s}")
    else:
        L.append(f"## 已回測雷達\n- ⚠ {p.get('radar_note') or '—'}")

    if rev:
        L.append("")
        L.append("## 月營收〔描述性事實〕")
        # 這個警語不可省略：月營收長得很像可以拿來評分的東西，但端點只給最新一期，
        # 沒有歷史就跑不出回測，加權進分數＝製造虛假的驗證感（CONSTITUTION 8-12）。
        L.append(f"- ⚠ {rev.get('limitation') or '—'}")
        unit = st["turnover_unit"]
        L.append(f"- 資料年月 {rev.get('data_month') or '—'}（出表 {rev.get('published_at') or '—'}，來源 {rev.get('source') or '—'}）"
                 + (f"｜產業別 {rev['industry']}" if rev.get("industry") else ""))
        rev_amt = _fmt_money(
            rev["revenue_ktwd"] * 1000 if rev.get("revenue_ktwd") is not None else None, unit)
        cum_amt = _fmt_money(
            rev["cum_revenue_ktwd"] * 1000 if rev.get("cum_revenue_ktwd") is not None else None, unit)
        L.append(f"- 當月營收 {rev_amt}"
                 + (f"｜MoM {rev['mom_pct']:+.2f}%" if rev.get("mom_pct") is not None else "")
                 + (f"｜YoY {rev['yoy_pct']:+.2f}%" if rev.get("yoy_pct") is not None else ""))
        L.append(f"- 累計營收（年初至 {rev.get('data_month') or '—'}）{cum_amt}"
                 + (f"｜YoY {rev['cum_yoy_pct']:+.2f}%" if rev.get("cum_yoy_pct") is not None else ""))
        # 成長率照抄來源欄位，不由三個金額回推——來源自己算的才是官方口徑。
        L.append("　　　　　（金額原始單位為仟元，此處已換算；成長率為來源官方欄位，非本程式回推）")
        if rev.get("note"):
            L.append(f"- 備註：{rev['note']}")
    return "\n".join(L)


def main():
    # Windows 中文主控台預設 cp950，印不出 🟢🟡🔴 與 JSON 的非 ASCII → UnicodeEncodeError、
    # exit 1、零輸出。2026-08-12 stock-evaluator 首次驗收時兩支 agent 都被這個擋住：
    # 開發期每次測試都習慣性前綴 PYTHONIOENCODING=utf-8，等於每次都繞過了這個 bug，
    # 要有人在乾淨環境跑才會現形。呼叫端不該需要記得設環境變數，故在此自理。
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):   # 已被重導向/包裝過的串流沒有此方法
            pass
    ap = argparse.ArgumentParser(description="個股評價資料收集（台股／美股）")
    ap.add_argument("symbol", help="代號：2330 / 6782 / AAPL / NVDA")
    ap.add_argument("--json", action="store_true", help="輸出 JSON 供程式消費")
    a = ap.parse_args()
    p = profile(a.symbol)
    print(json.dumps(p, ensure_ascii=False, indent=2, default=str) if a.json else render(p))


if __name__ == "__main__":
    main()
