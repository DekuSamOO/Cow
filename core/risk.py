"""
core/risk.py
ATR 風控框架 — 純函數，無 Streamlit/網路依賴

出自「技術指標的真實用途」筆記最被低估的實戰點：**停損位置用 ATR（1.5–3×）而非拍腦袋、
用支撐壓力判風險報酬比**。ATR 不預測方向，只界定「正常波動」尺度 → 停損別設在會被正常
波動掃掉的位置。

單一真實來源：watcher（BTC_WATCH.py／watcher.py）與 LINE 推播（service/notification/builders.py）
共用 compute_atr_risk()，避免公式在兩邊分別維護後漂移。
"""
import math


def compute_atr_risk(df, price, support=None, lookback=60, k=2.0):
    """ATR 停損 + 支撐壓力風報比。回傳 dict，資料不足回 None。

    {atr, atr_pct, k, stop_long, stop_short, support, support_pct,
     resistance, resistance_pct, lookback, reward_risk}
    reward_risk 僅在近 lookback 日仍有上檔空間（resistance > price）時給值，否則 None。
    """
    if df is None or getattr(df, "empty", True) or "ATR" not in getattr(df, "columns", []) \
       or len(df) < 20 or not price or price <= 0:
        return None
    atr = float(df["ATR"].iloc[-1])
    if math.isnan(atr) or atr <= 0:
        return None
    atr_pct = atr / price * 100
    stop_long, stop_short = price - k * atr, price + k * atr
    hh = float(df["high"].tail(lookback).max())           # 近 lookback 日壓力（前高）
    ll = float(df["low"].tail(lookback).min())             # 近 lookback 日支撐
    sup = support if (support and support > 0) else ll     # BTC 用動態地板、其餘用近期低
    reward, risk = hh - price, k * atr
    reward_risk = reward / risk if reward > 0 and risk > 0 else None
    return {
        "atr": atr, "atr_pct": atr_pct, "k": k,
        "stop_long": stop_long, "stop_short": stop_short,
        "support": sup, "support_pct": (sup / price - 1) * 100,
        "resistance": hh, "resistance_pct": (hh / price - 1) * 100,
        "lookback": lookback, "reward_risk": reward_risk,
    }


# 單筆打到停損出場時，虧損占「操作資金」的上限 %（2026-12-08 使用者委託研究拍定）。
# 操作資金＝拿來做股票波段的那筆資金池（2026-12-08 使用者拍板 B），不是全部資產（含美股／黃金／BTC／房產）。
# 依據：Elder 2% rule（原版分母是整個帳戶，這裡用操作資金 → 換算到總資產更保守）。
# 與 tw_stock_climber target_price.calculate_position_size_by_volatility 口徑不同：
# 那邊以 1×ATR 計風險（同條件部位是這裡的 2 倍），這裡以畫面顯示的 k×ATR 停損計。
RISK_BUDGET_PCT = 2.0


def position_cap_pct(atr_pct, k=2.0, risk_budget_pct=RISK_BUDGET_PCT):
    """風險預算反推部位上限 %：risk_budget_pct ÷ (k × atr_pct) × 100。

    兩個輸入都是百分比數字（9.34 代表 9.34%），回傳也是百分比數字。
    k × atr_pct 恰等於 (price − stop_long) / price × 100（atr_pct 以同一 price 為基準）。
    無效輸入（None/NaN/≤0）或停損距離 ≥ 100%（停損價 ≤ 0）回 None。
    cap > 100 保留原值（代表要加槓桿），由顯示端封頂。假設停損能照價成交、不計跳空。"""
    try:
        stop_dist = k * float(atr_pct)
    except (TypeError, ValueError):
        return None
    if math.isnan(stop_dist) or stop_dist <= 0 or stop_dist >= 100:
        return None
    return risk_budget_pct / stop_dist * 100


def position_cap_row(r, pos_low=None, pos_high=None, risk_budget_pct=RISK_BUDGET_PCT) -> list:
    """watcher 終端顯示「部位上限」一列。r＝compute_atr_risk 回傳；無效回 []。

    pos_low/pos_high＝操作面板建議倉位 %（compute_composite_action；美股 stance 無 → None）。
    兩者與部位上限同一分母（操作資金＝100%，見 RISK_BUDGET_PCT 註解），故可直接取 min。"""
    if not r:
        return []
    cap = position_cap_pct(r.get("atr_pct"), k=r.get("k", 2.0), risk_budget_pct=risk_budget_pct)
    if cap is None:
        return []
    dist = r["k"] * r["atr_pct"]
    # 比大小用顯示值（0.1 位），避免 9.96 顯示成 10.0 卻又標「低於下限 10」的自相矛盾
    cap1 = round(cap, 1)
    cap_txt = f"100%（算出 {cap:.1f}%，不加槓桿）" if cap1 > 100 else f"{cap1:.1f}%"
    row = (f"  部位上限      停損虧損上限 {risk_budget_pct:g}% ÷ 停損距離 {dist:.1f}%"
           f" → 占操作資金 ≤ {cap_txt}")
    if pos_high is not None:
        lo = pos_low if pos_low is not None else 0
        if cap1 >= pos_high:
            take = f"{pos_high:g}%"
        else:
            take = f"{cap1:.1f}%" + ("（低於建議下限）" if cap1 < lo else "")
        row += f"｜操作建議 {lo:g}–{pos_high:g}% → 取 {take}"
    return [row]


def fmt_level(v, ref=None) -> str:
    """停損／支撐這類價位的顯示格式。小數位數由 ref（通常是現價）決定，同一列才會一致：
    千元以上取整數、1 元以上兩位、不到 1 元留 4 位有效數字（低價股、小市值幣不可被取整成同一個價）。"""
    ref = abs(float(v if ref is None else ref))
    if ref >= 1000:
        nd = 0
    elif ref >= 1 or ref == 0 or not math.isfinite(ref):
        nd = 2
    else:
        nd = 3 - math.floor(math.log10(ref))
    return f"{v:,.{nd}f}"


def atr_risk_rows(df, price, support=None, lookback=60, k=2.0) -> list:
    """watcher 終端顯示用：格式化字串列。回傳 0–2 列；資料不足回 []。"""
    r = compute_atr_risk(df, price, support=support, lookback=lookback, k=k)
    if r is None:
        return []
    p = {key: fmt_level(r[key], price) for key in ("atr", "stop_long", "stop_short", "support", "resistance")}
    rows = [
        f"  風控框架      ATR(14) ${p['atr']} ({r['atr_pct']:.1f}%/日)"
        f"｜{r['k']:g}×ATR 停損：多↓${p['stop_long']} / 空↑${p['stop_short']}",
        f"  風報參考      支撐 ${p['support']} ({r['support_pct']:+.1f}%)"
        f"｜壓力(近{r['lookback']}日高) ${p['resistance']} ({r['resistance_pct']:+.1f}%)",
    ]
    if r["reward_risk"] is not None:
        rows[1] += f"｜多方風報 1:{r['reward_risk']:.1f}"
    return rows
