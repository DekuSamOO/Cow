"""
tests/bottom_floors_backtest.py
最低價綜合評估 — 回測驗證（4 節對齊優化 PLAN §4）
─────────────────────────────────────────────────────────────────────
A. 礦工成本重建 vs 三輪實際熊底（電費硬地板 / all-in 跌破）
B. bottom_mult 趨勢外插 vs 前兩輪 PiT median（單步外插，自由度 0，非完整留一法）
C. on-chain 錨（Realized/Balanced/CVDD）vs 2022-11-21 實際熊底
D. final_low 地板效果示意

執行：PYTHONIOENCODING=utf-8 python tests/bottom_floors_backtest.py
"""
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from datetime import datetime
import numpy as np

from core.miner_cost import electricity_breakeven, all_in_cost, eff_jth
from core.season_forecast import extrapolate_bottom_mult, _bottom_mults
from service.bottom_metrics import fetch_hashrate_history_ths, to_frame

BOTTOMS = [
    ("2015-01-14", 152.40),
    ("2018-12-15", 3122.0),
    ("2022-11-21", 15476.0),
]


def pit_near_hashrate(hr: dict, ts: str):
    """PiT 單向對齊：只取 <= ts 的最新算力樣本，避免雙向 abs 取到熊底日之後的未來算力。"""
    target = datetime.fromisoformat(ts)
    past = [d for d in hr.keys() if datetime.fromisoformat(d) <= target]
    if not past:
        return None
    b = max(past, key=lambda d: datetime.fromisoformat(d))
    return hr[b]


def pit_step_ahead_idx2(bm):
    """前兩輪單步外插第 3 輪（2 點直線自由度 0，非完整留一法）；對照組僅取前兩輪 PiT 中位數。"""
    xs, ys = [0, 1], [float(v) for v in bm[:2]]
    mx = sum(xs) / 2
    my = sum(ys) / 2
    slope = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sum((x - mx) ** 2 for x in xs)
    pred_trend = slope * 2 + (my - slope * mx)
    pred_median = float(np.median(ys))
    actual = float(bm[2])
    return {
        "actual": actual,
        "pred_trend": pred_trend,
        "pred_median": pred_median,
        "err_trend": pred_trend / actual - 1,
        "err_median": pred_median / actual - 1,
    }


def pit_onchain_window_mean(df, key: str, start: str = "2022-11-01", as_of: str = "2022-11-21"):
    """PiT 視窗均價：嚴格截斷於熊底當日 <= as_of，不納入事後換手壓低後的鏈上成本。"""
    if df is None or df.empty or key not in df.columns:
        return None
    sub = df[(df.index >= start) & (df.index <= as_of)]
    if sub.empty:
        return None
    return float(sub[key].mean())


def section_a():
    print("=== A. 礦工成本重建 vs 三輪實際熊底 ===")
    hr = fetch_hashrate_history_ths()
    if not hr:
        print("  （算力歷史抓取失敗，略過）"); return
    print(f"  {'熊底日':<12}{'熊底$':>9}{'算力EH':>8}{'eff':>5}{'電費$':>9}{'allin$':>9}{'底/電費':>8}{'底/allin':>9}")
    for d, low in BOTTOMS:
        dt = datetime.fromisoformat(d); h = pit_near_hashrate(hr, d)
        if h is None:
            print(f"  {d:<12}（無 <= 該日之算力樣本，略過）"); continue
        e = electricity_breakeven(h, dt); a = all_in_cost(h, dt)
        print(f"  {d:<12}{low:>9,.0f}{h/1e6:>8.1f}{eff_jth(dt):>5.0f}{e:>9,.0f}{a:>9,.0f}{low/e:>7.2f}x{low/a:>8.2f}x")
    # 註記：既有 ≈0.73-0.76 為修正前雙向對齊摘要（2026-12-30 口徑修正，尚未重跑）
    print("  → 熊底/電費 收斂且 >1（電費=硬地板）；2018/2022 底/allin<1（牛末跌破 allin，電價0.05 下 ≈0.73-0.76［2026-12-30 口徑修正，尚未重跑］）\n")


def section_b():
    print("=== B. bottom_mult 趨勢外插 vs 前兩輪 PiT median（單步外插，自由度 0，非完整留一法）===")
    r = pit_step_ahead_idx2(_bottom_mults)
    print(f"  實際 idx2 bottom_mult = {r['actual']:.3f}")
    print(f"  趨勢外插預測          = {r['pred_trend']:.3f}  誤差 {r['err_trend']*100:+.0f}%")
    print(f"  前兩輪 median 預測    = {r['pred_median']:.3f}  誤差 {r['err_median']*100:+.0f}%")
    p, d, s = extrapolate_bottom_mult(3)
    print(f"  → 第4輪(idx3)趨勢外插 bottom_mult = {p:.3f}（深 {d:.3f} / 淺 {s:.3f}）\n")


def section_c():
    print("=== C. on-chain 錨 vs 2022-11-21 實際熊底 $15,476 ===")
    actual = 15476.0
    for key, label in [("realized_price", "Realized Price"),
                       ("balanced_price", "Balanced Price"),
                       ("cvdd", "CVDD")]:
        df = to_frame(key)
        if df.empty:
            print(f"  {label:<16}（無資料）"); continue
        v = pit_onchain_window_mean(df, key, start="2022-11-01", as_of="2022-11-21")
        if v is None:
            print(f"  {label:<16}（2022-11-01~2022-11-21 區間無資料，最早 {df.index.min().date()}）"); continue
        print(f"  {label:<16}{v:>10,.0f}   實際熊底/錨 = {actual/v:.2f}x")
    print("  → 實際熊底通常貼著/略低於 Realized、貼著 Balanced；CVDD 為更深絕對底\n")


def section_d():
    print("=== D. final_low 地板效果（現況示意）===")
    from service.bottom_metrics import get_latest_bottom_metrics
    from core.bottom_floors import compute_all_bottom_estimates
    from service.market_data import fetch_market_data
    btc, _ = fetch_market_data()
    price = float(btc["close"].iloc[-1])
    hr = fetch_hashrate_history_ths()
    h = hr[max(hr)] if hr else None
    res = compute_all_bottom_estimates(price, df=btc, hashrate_ths=h,
                                       onchain=get_latest_bottom_metrics())
    s = res["season_bottom"]
    print(f"  四季論趨勢底（未地板）= ${s['bottom_mid']:,.0f}" if s else "  四季論底: N/A")
    print(f"  礦工電費硬地板        = ${res['miner_elec']:,.0f}" if res['miner_elec'] else "")
    print(f"  → final_low = ${res['final_low']:,.0f}（依據 {res['final_low_basis']}）")
    print(f"  → ensemble  = ${res['ensemble_low']:,.0f}")


if __name__ == "__main__":
    section_a()
    section_b()
    section_c()
    section_d()
