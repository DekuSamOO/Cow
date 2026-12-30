"""
tests/ladder_redesign_calib.py
階梯重訂校準（2026-08-25）— 用「一條共用的 PiT 分位級距」取代各自手訂的絕對門檻。

手動執行（非 pytest，吃 db/cache 本機快取）：
  D:\\Users\\63191\\AppData\\Local\\anaconda3\\python.exe tests/ladder_redesign_calib.py

動機（radar_subitem_audit 的頭條發現）：
  原始指標 AUC 0.63~0.78 是好訊號，但上線的絕對階梯把它壓到 0.50~0.56。
  問題不在選錯指標，在門檻是絕對值、且校準自不同的市場環境。

設計紀律（吸取 2026-08-25 資費混合版撤回的教訓：手挑一檔就足以撐起整個結論）：
  **只有一條級距表，套用到所有子項，不逐項調參。**
    高值為極端： P>=95 -> 100% | >=90 -> 75% | >=80 -> 50% | >=65 -> 25% | >=50 -> 10%
    低值為極端： P<= 5 -> 100% | <=10 -> 75% | <=20 -> 50% | <=35 -> 25% | <=50 -> 10%
  分數 = round(該子項配分 x 比例)，與現行絕對階梯**取大值**
  （保留「跌破 200 週均」「MVRV-Z>=7」這類跨時代的結構意義）。

收案門檻（2026-12-30 口徑修正：移除逐項看 holdout 篩選）：
  1. 子集挑選**僅看 train**（`n_tr > c_tr` 即入選候選包），不讓 holdout 參與逐項剔除。
  2. 鎖定 train 入選子集後，於 holdout 做**單次整體驗收**（檢驗入選子集 holdout 平均 ΔAUC > 0）。

樣本與 AUC 沿用 funding_threshold_calib 既有方法論（H=60、ORDER=10、MOVE=0.18、seed=0），
並已修正「未來窗不足 60 日不標記」與「先依 TRAIN_END 切分再各自標記事件與抽負樣本」。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd

import tests.radar_subitem_audit as A
from core.pit_ladder import pit_percentile, percentile_score

TRAIN_END = "2024-01-01"

# (分數欄, 原始指標欄, 顯示名, 配分, 是頂側?, 高值為極端?, 可測旗標欄)
CANDIDATES = [
    ("T_rsi",      "raw_rsi",      "逃頂 RSI 超買",  7, True,  True,  None),
    ("T_mvrv",     "raw_mvrv",     "逃頂 MVRV-Z",    6, True,  True,  "has_mvrv"),
    ("T_sopr",     "raw_sopr",     "逃頂 SOPR",      8, True,  True,  "has_sopr"),
    ("T_fng",      "raw_fng",      "逃頂 F&G",      10, True,  True,  "has_fng"),
    ("L_rsi",      "raw_rsi",      "抄底 RSI 超賣",  6, False, False, None),
    ("L_mayer",    "raw_mayer",    "抄底 Mayer",    10, False, False, None),
    ("L_sma200w",  "raw_sma200w",  "抄底 200週均",   9, False, False, None),
    ("L_powerlaw", "raw_powerlaw", "抄底 冪律",      6, False, False, None),
    ("L_mvrv",     "raw_mvrv",     "抄底 MVRV-Z",    6, False, False, "has_mvrv"),
    ("L_sopr",     "raw_sopr",     "抄底 SOPR",      4, False, False, "has_sopr"),
    ("L_fng",      "raw_fng",      "抄底 F&G",      10, False, False, "has_fng"),
]

# ── 改動前的絕對階梯「凍結快照」（2026-08-25 獨立檢核 🟠 No.3）────────────────
# 為什麼要凍結：本腳本原本從 radar_subitem_audit.build_scores() 取「現行」基準，
# 但那支呼叫的是產品函式 —— 改動落地後 `cur` 就等於 `hyb`，決策依據自己把自己洗掉，
# 「11 項採用 3 項」（2026-12-30 口徑修正，尚未重跑）再也重現不出來。基準必須是**改動前那一刻**的階梯，且不隨產品碼變動。
# 下列階梯抄自 commit aaca4cd 的 core/relative_low.py 與 core/relative_high.py。
FROZEN_LADDERS = {
    "T_rsi":      (lambda v: 7 if v >= 80 else 5 if v >= 75 else 3 if v >= 70 else 0),
    "L_rsi":      (lambda v: 6 if v <= 20 else 4 if v <= 25 else 2 if v <= 30 else 0),
    "L_mayer":    (lambda v: 10 if v < 0.8 else 6 if v < 1.0 else 3 if v < 1.2 else 0),
    "L_sma200w":  (lambda v: 9 if v < 1.0 else 6 if v < 1.3 else 3 if v < 2.0 else 0),
    "L_powerlaw": (lambda v: 6 if v < 2.0 else 3 if v < 5.0 else 0),
}


def frozen_current(col, raw_series):
    """改動前的整數分數序列；沒有凍結快照的子項（SOPR/F&G/MVRV）沿用 audit 的欄位。"""
    fn = FROZEN_LADDERS.get(col)
    if fn is None:
        return None
    out = np.zeros(len(raw_series), dtype=float)
    for i, v in enumerate(raw_series):
        if v is None or (isinstance(v, float) and np.isnan(v)):
            continue
        out[i] = fn(float(v))
    return out


WINDOW = 365          # 滾動視窗（日）：週期型指標需一年以上才涵蓋一輪季節性
MIN_OBS = 180


def rolling_scores(raw, max_pts, high_extreme):
    """逐日 PiT 分位 → 重訂階梯分數（只用當日與之前）。"""
    out = np.zeros(len(raw), dtype=float)
    vals = [None if (v is None or (isinstance(v, float) and np.isnan(v))) else float(v)
            for v in raw]
    for i in range(len(vals)):
        if vals[i] is None:
            continue
        lo = max(0, i - WINDOW + 1)
        p = pit_percentile(vals[lo:i + 1], vals[i], min_obs=MIN_OBS, window=WINDOW)
        if p is None:
            continue
        out[i] = percentile_score(p, max_pts, high_extreme)
    return out


def split_swings_and_negatives(high, low, close, index_vals, train_end=TRAIN_END,
                               swings_fn=None, order=None, seed=0):
    """先依 train_end 切分 train / holdout，再各自獨立標記頂底與抽負樣本，防止跨切點價格與排除窗洩漏。"""
    if swings_fn is None:
        swings_fn = A.swings
    if order is None:
        order = A.ORDER
    n = len(close)
    tail = max(order, A.H)      # 負樣本也要有完整 H 日前瞻窗，否則段尾「還不知道」會被當成負樣本
    split = int(np.searchsorted(index_vals, np.datetime64(train_end)))
    split = max(0, min(split, n))

    # Train 區間 [0, split)：僅傳入切點前價格，未來窗與極值窗不跨入 holdout
    tops_tr = list(swings_fn(high[:split], close[:split], split, True)) if split > 0 else []
    bots_tr = list(swings_fn(low[:split], close[:split], split, False)) if split > 0 else []
    rng_tr = np.random.default_rng(seed)
    rr_tr = range(order, max(order, split - tail))
    pool_tp_tr = [k for k in rr_tr if all(abs(k - t) > 30 for t in tops_tr)]
    ntp_tr = (list(rng_tr.choice(pool_tp_tr, size=min(len(tops_tr) * 3, len(pool_tp_tr)), replace=False))
              if (tops_tr and pool_tp_tr) else [])
    pool_bt_tr = [k for k in rr_tr if all(abs(k - t) > 30 for t in bots_tr)]
    nbt_tr = (list(rng_tr.choice(pool_bt_tr, size=min(len(bots_tr) * 3, len(pool_bt_tr)), replace=False))
              if (bots_tr and pool_bt_tr) else [])

    # Holdout 區間 [split, n)：獨立標記後平移回全域索引，負樣本僅在 holdout 內抽取
    n_ho = n - split
    tops_ho = [split + k for k in swings_fn(high[split:], close[split:], n_ho, True)] if n_ho > 0 else []
    bots_ho = [split + k for k in swings_fn(low[split:], close[split:], n_ho, False)] if n_ho > 0 else []
    rng_ho = np.random.default_rng(seed + 1)
    rr_ho = range(split + order, max(split + order, n - tail))
    pool_tp_ho = [k for k in rr_ho if all(abs(k - t) > 30 for t in tops_ho)]
    ntp_ho = (list(rng_ho.choice(pool_tp_ho, size=min(len(tops_ho) * 3, len(pool_tp_ho)), replace=False))
              if (tops_ho and pool_tp_ho) else [])
    pool_bt_ho = [k for k in rr_ho if all(abs(k - t) > 30 for t in bots_ho)]
    nbt_ho = (list(rng_ho.choice(pool_bt_ho, size=min(len(bots_ho) * 3, len(pool_bt_ho)), replace=False))
              if (bots_ho and pool_bt_ho) else [])

    return {
        "split": split,
        "tops_tr": tops_tr, "bots_tr": bots_tr, "ntp_tr": ntp_tr, "nbt_tr": nbt_tr,
        "tops_ho": tops_ho, "bots_ho": bots_ho, "ntp_ho": ntp_ho, "nbt_ho": nbt_ho,
    }


def trigger_rate_pct(scores, mask) -> float:
    """以傳入基準序列（如凍結基準 cur）計算觸發率 %，避免誤讀已落地改後的 sc[col]。"""
    arr = np.asarray(scores, dtype=float)
    m = np.asarray(mask, dtype=bool)
    denom = max(int(np.sum(m)), 1)
    return float(np.sum((arr > 0) & m)) / denom * 100.0


def evaluate_candidate(cur, new, mask, ev_tr, nev_tr, ev_ho, nev_ho, auc_fn=None):
    """評估單一子項：僅依 train AUC (n_tr > c_tr) 決定入選子集，不讓 holdout 參與逐項篩選。"""
    if auc_fn is None:
        auc_fn = A.auc
    cur = np.asarray(cur, dtype=float)
    new = np.asarray(new, dtype=float)
    mask = np.asarray(mask, dtype=bool)
    hyb = np.maximum(cur, new)

    def _a(sel, ev, nev):
        return auc_fn([sel[i] for i in ev if mask[i]],
                      [sel[i] for i in nev if mask[i]])

    c_tr, n_tr = _a(cur, ev_tr, nev_tr), _a(hyb, ev_tr, nev_tr)
    c_ho, n_ho = _a(cur, ev_ho, nev_ho), _a(hyb, ev_ho, nev_ho)
    r_tr, r_ho = _a(new, ev_tr, nev_tr), _a(new, ev_ho, nev_ho)
    f_cur = trigger_rate_pct(cur, mask)
    f_new = trigger_rate_pct(hyb, mask)
    f_rep = trigger_rate_pct(new, mask)
    win_tr = bool((not np.isnan(n_tr)) and (not np.isnan(c_tr)) and n_tr > c_tr)
    return {
        "c_tr": c_tr, "n_tr": n_tr, "c_ho": c_ho, "n_ho": n_ho,
        "r_tr": r_tr, "r_ho": r_ho,
        "f_cur": f_cur, "f_new": f_new, "f_rep": f_rep,
        "win_tr": win_tr,
        "selected": win_tr,
    }


def verify_holdout_package(results):
    """對 train 鎖定的入選子集做 holdout 單次整體驗收（不逐項剔除 holdout 落敗項）。"""
    selected = [r for r in results if r["selected"]]
    deltas = [
        float(r["n_ho"] - r["c_ho"])
        for r in selected
        if (not np.isnan(r["c_ho"])) and (not np.isnan(r["n_ho"]))
    ]
    mean_delta = float(np.mean(deltas)) if deltas else float("nan")
    passed = bool(deltas and mean_delta > 0.0)
    return {
        "selected_count": len(selected),
        "evaluated_count": len(deltas),
        "mean_ho_delta": mean_delta,
        "passed": passed,
    }


def main():
    print("載入與逐日重放 …（沿用 radar_subitem_audit 的資料層）")
    btc, sc = A.build_scores()
    close = btc["close"].values
    high, low = btc["high"].values, btc["low"].values
    n = len(btc)
    sp = split_swings_and_negatives(high, low, close, btc.index.values, TRAIN_END)
    split = sp["split"]
    print("樣本 %d 日｜train 頂 %d／底 %d｜holdout 頂 %d／底 %d｜切點 %s"
          % (n, len(sp["tops_tr"]), len(sp["bots_tr"]), len(sp["tops_ho"]), len(sp["bots_ho"]), TRAIN_END))
    print("級距：高極端 P95/90/80/65/50 → 100/75/50/25/10%%；低極端鏡像。視窗 %d 日、min_obs %d"
          % (WINDOW, MIN_OBS))

    print("\n" + "=" * 104)
    print("%-16s%-5s%-9s%-9s%-9s%-9s%-9s%-9s  %s"
          % ("子項", "配分", "現train", "新train", "現hold", "新hold", "現觸發", "新觸發", "train選集"))
    print("=" * 104)
    adopt, reject, replace_rows, eval_results = [], [], [], []
    for col, rawcol, name, w, is_top, high_ex, flagcol in CANDIDATES:
        mask = sc[flagcol].values if flagcol else np.ones(len(sc), bool)
        ev_tr, nev_tr = (sp["tops_tr"], sp["ntp_tr"]) if is_top else (sp["bots_tr"], sp["nbt_tr"])
        ev_ho, nev_ho = (sp["tops_ho"], sp["ntp_ho"]) if is_top else (sp["bots_ho"], sp["nbt_ho"])
        raw_vals = pd.to_numeric(sc[rawcol], errors="coerce").values
        frozen = frozen_current(col, raw_vals)          # 改動前的凍結基準
        cur = frozen if frozen is not None else sc[col].astype(float).values
        new = rolling_scores(raw_vals, w, high_ex)
        res = evaluate_candidate(cur, new, mask, ev_tr, nev_tr, ev_ho, nev_ho)
        eval_results.append(res)
        c_tr, n_tr, c_ho, n_ho = res["c_tr"], res["n_tr"], res["c_ho"], res["n_ho"]
        f_cur, f_new = res["f_cur"], res["f_new"]
        # 取大值救不了「永遠滿分」的子項（max 恆等於絕對值）→ 另記純分位（取代）版
        replace_rows.append((name, w, c_tr, res["r_tr"], c_ho, res["r_ho"], f_cur, res["f_rep"]))
        if res["selected"]:
            vd = "✅ train入選"
            adopt.append((name, w, c_tr, n_tr, c_ho, n_ho))
        else:
            vd = "❌ train未過"
            reject.append((name, vd))
        print("%-18s%-5d%-11.3f%-11.3f%-11.3f%-11.3f%-9.1f%-9.1f  %s"
              % (name, w, c_tr, n_tr, c_ho, n_ho, f_cur, f_new, vd))

    ho_pkg = verify_holdout_package(eval_results)
    print("\ntrain 入選 %d 項 / 未入選 %d 項" % (len(adopt), len(reject)))
    for name, w, c_tr, n_tr, c_ho, n_ho in adopt:
        print("  ✅ %-14s train %.3f→%.3f (%+.3f)｜holdout %.3f→%.3f (%+.3f)"
              % (name, c_tr, n_tr, n_tr - c_tr, c_ho, n_ho, n_ho - c_ho))
    for name, vd in reject:
        print("  ❌ %-14s %s" % (name, vd))
    print("\n=== Holdout 單次整體驗收（鎖定 train 入選子集 %d 項，不逐項剔除）===" % ho_pkg["selected_count"])
    print("  holdout 可評項數 %d｜平均 ΔAUC = %+.3f → %s"
          % (ho_pkg["evaluated_count"], ho_pkg["mean_ho_delta"],
             "✅ 整包通過" if ho_pkg["passed"] else "❌ 整包未通過"))

    print("")
    print("=" * 104)
    print("附表：純分位「取代」版（給取大值救不了的常亮／死項參考；未套用雙邊門檻）")
    print("=" * 104)
    print("%-16s%-5s%-10s%-10s%-10s%-10s%-9s%-9s" %
          ("子項", "配分", "現train", "取代train", "現hold", "取代hold", "現觸發", "取代觸發"))
    for name, w, c_tr, r_tr, c_ho, r_ho, f_cur, f_new in replace_rows:
        flag = "  ← 雙邊皆贏" if (r_tr > c_tr and r_ho > c_ho) else ""
        print("%-18s%-5d%-12.3f%-12.3f%-12.3f%-12.3f%-9.1f%-9.1f%s"
              % (name, w, c_tr, r_tr, c_ho, r_ho, f_cur, f_new, flag))


if __name__ == "__main__":
    main()
