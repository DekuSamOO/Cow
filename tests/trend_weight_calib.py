"""
tests/trend_weight_calib.py
趨勢方向四維權重驗證 — 檢驗 core/trend_direction.WEIGHTS_TREND(ma40/macd30/slope15/adx15)
的權重排序是否與「各維對短中期前瞻報酬的判別力」一致。

手動執行（非 pytest）：
  D:\\Users\\63191\\AppData\\Local\\anaconda3\\python.exe tests/trend_weight_calib.py

方法（2026-12-30 口徑修正）：
  逐日 compute_trend_score → 依 TRAIN_END 切分 train / holdout（切點前預留 h 日 embargo 防跨界洩漏），
  以次日開盤進場（open[k+1] → close[k+h]）並抽樣非重疊 h 日區塊（獨立樣本）檢驗：
  (1) 方向三維（ma_structure / macd / slope）各自獨立有號分 → 「前瞻報酬 > 0」單維 AUC，
     以支援同權重平手的偏序規則對照權重排序。
  (2) ADX 維度不具獨立方向（其正負號複製前三維合成 dir_sign），改於固定 dir_sign 下檢驗：
     a. 加入 ADX 加權與 <20 打 0.6 折後的 net 相對純 dir_raw 的邊際 ΔAUC；
     b. 原始無號 ADX 對「前三維方向命中（dir_sign × 報酬 > 0）」的確信度 AUC。
  (3) 合成 net 分桶 → 非重疊前瞻報酬中位與勝率。
純驗證、不改權重（如排序明顯不符才建議微調）。
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import logging
import warnings
import numpy as np

from service.market_data import fetch_market_data
from core.indicators import calculate_technical_indicators, calculate_ahr999
from core.bear_bottom import calculate_bear_bottom_indicators
from core.trend_direction import compute_trend_score, WEIGHTS_TREND

DIMS = ["ma_structure", "macd", "slope", "adx"]
DIR_DIMS = ["ma_structure", "macd", "slope"]
TRAIN_END = "2024-01-01"


def auc(pos, neg):
    pos = [p for p in pos if p is not None and not np.isnan(p)]
    neg = [n for n in neg if n is not None and not np.isnan(n)]
    if not pos or not neg:
        return float("nan")
    a = [(v, 1) for v in pos] + [(v, 0) for v in neg]
    a.sort(key=lambda x: x[0]); r = {}; i = 0
    while i < len(a):
        j = i
        while j + 1 < len(a) and a[j + 1][0] == a[i][0]:
            j += 1
        rr = (i + j) / 2 + 1
        for k in range(i, j + 1):
            r[k] = rr
        i = j + 1
    rs = sum(r[k] for k, (v, l) in enumerate(a) if l == 1)
    return (rs - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def is_weight_auc_order_consistent(weights: dict, aucs: dict, dims=None) -> bool:
    """檢驗嚴格高權重維度的 AUC 是否 >= 低權重維度；同權重平手時不依 dict 順序強加先後限制。"""
    keys = list(dims) if dims is not None else list(aucs.keys())
    for d1 in keys:
        for d2 in keys:
            if weights[d1] > weights[d2]:
                a1, a2 = aucs.get(d1, float("nan")), aucs.get(d2, float("nan"))
                if np.isnan(a1) or np.isnan(a2) or a1 < a2:
                    return False
    return True


def compute_split_forward_returns(close, bar_indices, split_idx: int, h: int, open_prices=None):
    """計算不跨 train/holdout 切點的前瞻 h 日報酬；若有 open 欄位則採次日開盤 open[k+1] 可執行進場。"""
    close = np.asarray(close, dtype=float)
    opens = np.asarray(open_prices, dtype=float) if open_prices is not None else None
    n = len(close)
    out = np.full(len(bar_indices), np.nan, dtype=float)
    for pos, k in enumerate(bar_indices):
        exit_idx = k + h
        # Train 樣本必須在 split_idx 前收完前瞻窗，禁止跨切點偷看 holdout 價格
        if k < split_idx and exit_idx >= split_idx:
            continue
        if exit_idx >= n or k + 1 >= n:
            continue
        entry = opens[k + 1] if (opens is not None and not np.isnan(opens[k + 1]) and opens[k + 1] > 0) else close[k]
        if np.isnan(entry) or entry <= 0 or np.isnan(close[exit_idx]):
            continue
        out[pos] = close[exit_idx] / entry - 1.0
    return out


def select_non_overlapping_positions(bar_indices, valid_mask, step: int):
    """在有效樣本中以至少間隔 step 根日線抽取非重疊區塊，避免重疊視窗虛增獨立樣本數 n。"""
    chosen = []
    last_k = None
    for pos, (k, ok) in enumerate(zip(bar_indices, valid_mask)):
        if not ok:
            continue
        if last_k is None or k - last_k >= step:
            chosen.append(pos)
            last_k = k
    return np.array(chosen, dtype=int)


def evaluate_adx_marginal_effect(dir_raw, nets, adx_vals, y):
    """固定前三維合成方向 dir_sign，檢驗加入 ADX 加權與 <20 打 0.6 折相對純 dir_raw 的邊際提升。"""
    dir_raw = np.asarray(dir_raw, dtype=float)
    nets = np.asarray(nets, dtype=float)
    adx_vals = np.asarray(adx_vals, dtype=float)
    y = np.asarray(y, dtype=float)
    m = ~np.isnan(y)

    auc_dir_raw = auc(dir_raw[m & (y > 0)].tolist(), dir_raw[m & (y <= 0)].tolist())
    auc_net = auc(nets[m & (y > 0)].tolist(), nets[m & (y <= 0)].tolist())

    dir_sign = np.where(dir_raw > 0, 1.0, np.where(dir_raw < 0, -1.0, 0.0))
    m_dir = m & (dir_sign != 0) & (~np.isnan(adx_vals))
    hit = (dir_sign * y) > 0
    conviction_auc = auc(
        adx_vals[m_dir & hit].tolist(),
        adx_vals[m_dir & (~hit)].tolist(),
    )
    ge20 = m_dir & (adx_vals >= 20.0)
    lt20 = m_dir & (adx_vals < 20.0)
    return {
        "auc_dir_raw": auc_dir_raw,
        "auc_net": auc_net,
        "marginal_auc_lift": auc_net - auc_dir_raw,
        "conviction_auc": conviction_auc,
        "hit_rate_adx_ge20": float(hit[ge20].mean()) if ge20.any() else float("nan"),
        "hit_rate_adx_lt20": float(hit[lt20].mean()) if lt20.any() else float("nan"),
    }


def main():
    warnings.filterwarnings("ignore")
    logging.disable(logging.CRITICAL)
    print("載入資料 …")
    btc, _ = fetch_market_data()
    btc = calculate_technical_indicators(btc)
    btc = calculate_ahr999(btc)
    btc = calculate_bear_bottom_indicators(btc)
    if btc.index.tz is not None:
        btc.index = btc.index.tz_localize(None)
    close = btc["close"].values.astype(float)
    open_prices = btc["open"].values.astype(float) if "open" in btc.columns else None
    n = len(btc)
    split = int(np.searchsorted(btc.index.values, np.datetime64(TRAIN_END)))

    nets, dir_raws, adx_vals = [], [], []
    dim_scores = {d: [] for d in DIMS}
    valid = []
    for k in range(250, n):
        sub = btc.iloc[max(0, k - 140):k + 1]
        net, sig = compute_trend_score(btc.iloc[k], sub)
        nets.append(net)
        for d in DIMS:
            dim_scores[d].append(sig[d]["score"])
        dir_raws.append(sig["ma_structure"]["score"] + sig["macd"]["score"] + sig["slope"]["score"])
        raw_adx = sig["adx"]["sub"].get("adx")
        adx_vals.append(np.nan if raw_adx is None else float(raw_adx))
        valid.append(k)

    nets = np.array(nets, float)
    dir_raws = np.array(dir_raws, float)
    adx_vals = np.array(adx_vals, float)
    valid_arr = np.array(valid, int)

    for h in (10, 20):
        y_all = compute_split_forward_returns(close, valid_arr, split_idx=split, h=h, open_prices=open_prices)
        for seg_name, seg_mask in [("Train (<" + TRAIN_END + ")", valid_arr < split),
                                   ("Holdout (>=" + TRAIN_END + ")", valid_arr >= split)]:
            m_ov = seg_mask & (~np.isnan(y_all))
            idx_blk = select_non_overlapping_positions(valid_arr, m_ov, step=h)
            print(f"\n=== 前瞻 {h} 日｜{seg_name} ===（非重疊區塊 n={len(idx_blk)}，重疊日數={int(m_ov.sum())}）")
            if len(idx_blk) == 0:
                print("  （無有效非重疊樣本）")
                continue

            yb = y_all[idx_blk]
            print("  [1] 獨立方向三維有號分 → 『報酬>0』單維 AUC（對照權重偏序）：")
            aucs = {}
            for d in DIR_DIMS:
                sb = np.array(dim_scores[d], float)[idx_blk]
                a = auc(sb[yb > 0].tolist(), sb[yb <= 0].tolist())
                aucs[d] = a
                print(f"    {d:13s} 權重 {WEIGHTS_TREND[d]:>2}  AUC={a:.3f}")
            consistent = is_weight_auc_order_consistent(WEIGHTS_TREND, aucs, DIR_DIMS)
            w_order = sorted(DIR_DIMS, key=lambda d: -WEIGHTS_TREND[d])
            a_order = sorted(DIR_DIMS, key=lambda d: -(aucs[d] if aucs[d] == aucs[d] else 0))
            print(f"    方向三維權重排序 {w_order} vs AUC 排序 {a_order}  "
                  f"{'✓ 一致' if consistent else '✗ 不一致（可考慮微調）'}")

            adx_ev = evaluate_adx_marginal_effect(dir_raws[idx_blk], nets[idx_blk], adx_vals[idx_blk], yb)
            print("  [2] 固定 dir_sign 下 ADX 加權與 <20 打折之邊際效果：")
            print(f"    純 dir_raw AUC={adx_ev['auc_dir_raw']:.3f} → 完整 net AUC={adx_ev['auc_net']:.3f} "
                  f"(邊際 ΔAUC={adx_ev['marginal_auc_lift']:+.3f})")
            print(f"    無號 ADX 對方向命中確信度 AUC={adx_ev['conviction_auc']:.3f}｜"
                  f"命中率 ADX>=20: {adx_ev['hit_rate_adx_ge20']*100:.1f}% vs ADX<20: {adx_ev['hit_rate_adx_lt20']*100:.1f}%")

            nb = nets[idx_blk]
            print("  [3] 合成 net 分桶（非重疊區塊）→ 前瞻報酬中位：")
            for lo, hi, lbl in [(-101, -50, "強空"), (-50, -20, "空"), (-20, 20, "中性"),
                                (20, 50, "多"), (50, 101, "強多")]:
                mm = (nb >= lo) & (nb < hi)
                if mm.sum() >= 3:
                    print(f"    {lbl:6s} n={mm.sum():4d}  報酬中位 {np.median(yb[mm])*100:+5.1f}%  "
                          f"勝率 {(yb[mm]>0).mean()*100:3.0f}%")

    print("\n結論：分別於 train 與 holdout 非重疊區塊檢視方向三維排序、ADX 邊際 ΔAUC 及 net 分桶單調性。")


if __name__ == "__main__":
    main()
