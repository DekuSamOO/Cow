"""
tests/relative_low_backtest.py
相對底部（抄底）權重敏感度分析 — 分層 train/test
鏡像 tests/relative_high_backtest.py（逃頂版），方法論完全對稱。

手動執行（非 pytest）：
  D:\\Users\\63191\\AppData\\Local\\anaconda3\\python.exe tests/relative_low_backtest.py

方法（對齊逃頂版已拍板決策，反向對稱）：
  1. 標記相對底部：日線 swing low(order=10)，其後 60 天內反彈 ≥18% 為正樣本。
  2. 僅對「有足夠歷史」的維度回測擬合（統一呼叫 core.relative_low 正式子評分函式）：
       - 合約超冷（負資金費率年化 0-10，2021+，service/onchain fund_hist）
       - 技術回穩（底背離 14 + RSI 絕對∪PiT分位 6 = 0-20，全期）
       - 情緒恐慌（F&G 絕對∪PiT分位 0-10，2018+，alternative.me 全史）
       - 長週期深跌（Mayer 13 + 200週均 12 = 0-25，全期日線；冪律子項已於 2026-08-25 移除）
     onchain(ETF/SOPR/MVRV-Z) 因區間較短另於 validate_unfitted_dims 驗證；macro 已移除。
  3. 樣本切分：時間序前半 train、後半 test（時序資料不洗牌，避免前視）。
  4. 對四個可擬合維度的「相對權重」做 grid search（步長 0.1、和=1，在 train 上最大化 AUC），
     在 test 上驗證 AUC，回報是否優於現行專家權重 → 據此決定六維配重。

AUC 以 Mann-Whitney U 實作（不引入 sklearn），與逃頂版同函式。
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import warnings; warnings.filterwarnings("ignore")
import numpy as np
import pandas as pd

from core.relative_low import (
    _score_cycle, _score_derivatives_low, _score_technical_low,
    _score_sentiment_low, compute_relative_low_score,
    LOW_LEVEL_COOL, LOW_LEVEL_VALUE, LOW_LEVEL_STRONG,
)
from tests.radar_eval_standard import LEAD, GRACE
from tests.relative_high_backtest import split_pos_neg_temporal

RALLY_THRESH = 0.18      # 60 天內反彈門檻（對稱逃頂的 -0.18 回撤）
HORIZON = 60
ORDER = 10               # swing low 視窗（相對「重要」低點）
LOOKAHEAD_LABEL = 60
FITTABLE_MAXES_LOW = np.array([10.0, 20.0, 10.0, 25.0])
ONCHAIN_THRESHOLDS_LOW = (LOW_LEVEL_COOL, LOW_LEVEL_VALUE, LOW_LEVEL_STRONG)


# ── AUC（Mann-Whitney U）— 與逃頂版同實作 ────────────────────────────────────
def auc(pos, neg):
    pos = [p for p in pos if p is not None and not np.isnan(p)]
    neg = [n for n in neg if n is not None and not np.isnan(n)]
    if not pos or not neg:
        return float("nan")
    allv = [(v, 1) for v in pos] + [(v, 0) for v in neg]
    allv.sort(key=lambda x: x[0])
    ranks = {}
    i = 0
    while i < len(allv):
        j = i
        while j + 1 < len(allv) and allv[j + 1][0] == allv[i][0]:
            j += 1
        r = (i + j) / 2 + 1
        for k in range(i, j + 1):
            ranks[k] = r
        i = j + 1
    rank_sum_pos = sum(ranks[idx] for idx, (v, lab) in enumerate(allv) if lab == 1)
    n1, n0 = len(pos), len(neg)
    u = rank_sum_pos - n1 * (n1 + 1) / 2
    return u / (n1 * n0)


# ── 各維度子分數（直接委派 core.relative_low 正式實作，杜絕與現行產品脫節，C1-8）──
def pit_history_up_to(sorted_items, date_key: str, window: int = 400):
    """擷取截至 date_key（含）的最近 window 筆 PiT 歷史清單，無資料回 None（C1-8）。"""
    vals = [v for k, v in sorted_items if k <= date_key][-window:]
    return vals or None


def score_fittable_dims_low(row, df, funding_8h=None, fng=None,
                            funding_ann_hist=None, fng_hist=None) -> tuple:
    """呼叫 core.relative_low 現行四維子評分函式（不含已移除冪律、含 RSI/F&G PiT 分位，C1-8）。"""
    fs = _score_derivatives_low(funding_8h, None, funding_ann_hist=funding_ann_hist)["score"]
    tech = _score_technical_low(row, df)["score"]
    gs = _score_sentiment_low(fng, None, fng_hist=fng_hist)["score"]
    cyc = _score_cycle(row)["score"]
    return fs, tech, gs, cyc


def score_low_with_pit(row, df, *, funding_8h=None, fng=None, sopr=None,
                       funding_ann_hist=None, fng_hist=None, sopr_hist=None) -> tuple:
    """呼叫正式 compute_relative_low_score 並補傳 fng_hist / sopr_hist PiT 歷史（C1-8）。"""
    return compute_relative_low_score(
        row, df, funding_8h=funding_8h, fng=fng, sopr=sopr,
        funding_ann_hist=funding_ann_hist, fng_hist=fng_hist, sopr_hist=sopr_hist)


def onchain_perturbation_stats(pos_s, neg_s, factors=(0.0, 0.5, 1.0, 1.5),
                               thresholds=ONCHAIN_THRESHOLDS_LOW) -> list:
    """以現行 LOW_LEVEL_* 門檻（取代死檔位 60）評估 onchain 權重擾動下的 AUC 與命中率（C1-8）。"""
    out = []
    for fac in factors:
        pv = [sc - o + o * fac for sc, o in pos_s]
        nv = [sc - o + o * fac for sc, o in neg_s]
        hits = {thr: float(np.mean([v >= thr for v in pv]) * 100) if pv else float("nan")
                for thr in thresholds}
        out.append({"factor": fac, "auc": auc(pv, nv), "hits": hits})
    return out


def find_swing_bottoms(low, close, order: int = ORDER,
                       lookahead: int = LOOKAHEAD_LABEL,
                       rally_thresh: float = RALLY_THRESH) -> list:
    """標記相對底部：剔除尾端不足 lookahead 日前瞻窗的候選日，避免未走完行情漏標（C1-5）。"""
    low = np.asarray(low, float)
    close = np.asarray(close, float)
    n = len(close)
    bottoms = []
    end = min(n - order, n - lookahead)
    for i in range(order, end):
        w = low[i - order:i + order + 1]
        if np.isfinite(low[i]) and np.isfinite(close[i]) and close[i] > 0:
            if low[i] == np.nanmin(w) and (w == low[i]).sum() == 1:
                fut = close[i + 1:i + lookahead + 1]
                if len(fut) >= lookahead and np.isfinite(fut).any() and (np.nanmax(fut) / close[i] - 1) >= rally_thresh:
                    bottoms.append(i)
    return bottoms


def prewarn_window_bounds(center: int, n: int, lead: int = LEAD, grace: int = GRACE) -> tuple:
    """抄底預警視窗 [center - lead, center + grace]（[e-30, e+7]），對齊 radar_eval_standard（C1-7）。"""
    return max(0, center - lead), min(n - 1, center + grace)


def window_max_from_series(comp_scores, center: int, lead: int = LEAD, grace: int = GRACE) -> float:
    """取預警視窗 [center - lead, center + grace] 內的最高複合分（C1-7）。"""
    arr = np.asarray(comp_scores, float)
    lo, hi = prewarn_window_bounds(center, len(arr), lead=lead, grace=grace)
    seg = arr[lo:hi + 1]
    return float(np.nanmax(seg)) if len(seg) and np.isfinite(seg).any() else float("nan")


def main():
    import logging; logging.disable(logging.CRITICAL)
    import requests, urllib3
    urllib3.disable_warnings()
    from service.market_data import fetch_market_data
    from service.onchain import fetch_aux_history
    from core.indicators import calculate_technical_indicators, calculate_ahr999
    from core.bear_bottom import calculate_bear_bottom_indicators

    print("載入資料 …")
    btc, _ = fetch_market_data()
    btc = calculate_technical_indicators(btc)
    btc = calculate_ahr999(btc)
    btc = calculate_bear_bottom_indicators(btc)

    # 資金費率歷史（日均 8h%）
    _, _, fund = fetch_aux_history()
    fund_daily = pd.Series(dtype=float)
    if fund is not None and not fund.empty and "fundingRate" in fund.columns:
        f = fund.copy()
        if f.index.tz is not None:
            f.index = f.index.tz_localize(None)
        fund_daily = f["fundingRate"].resample("D").mean()

    # F&G 全史
    fng_map = {}
    try:
        r = requests.get("https://api.alternative.me/fng/?limit=0&format=json",
                         timeout=20, verify=False)
        for it in r.json().get("data", []):
            d = pd.to_datetime(int(it["timestamp"]), unit="s").strftime("%Y-%m-%d")
            fng_map[d] = float(it["value"])
    except Exception as e:
        print("F&G 歷史抓取失敗：", e)

    # 標記相對底部：swing low + 其後 60 天反彈 >= 18%
    low = btc["low"].values.astype(float)
    close = btc["close"].values.astype(float)
    n = len(btc)
    bottoms = find_swing_bottoms(low, close)

    # 可擬合集合：資金費率時代（2021+），以單一日曆切點 + 60 日 embargo 同時切分正負樣本（C1-7）
    fund_start = fund_daily.index.min() if not fund_daily.empty else pd.Timestamp("2021-01-01")
    sp = split_pos_neg_temporal(btc.index, bottoms, fund_start)
    fit_bottoms = sp["fit_pos"]
    tr_bottoms, te_bottoms = sp["tr_pos"], sp["te_pos"]
    tr_neg_idx, te_neg_idx = sp["tr_neg"], sp["te_neg"]
    neg_idx = sp["neg_idx"]
    print(f"全期相對底部 {len(bottoms)} 個；資金費率時代(>= {fund_start.date()}) {len(fit_bottoms)} 個（可擬合）")
    if not tr_bottoms or not tr_neg_idx:
        print("樣本不足，無法擬合。"); return

    # 特徵：[funding/10, tech/20, fng/10, cycle/25]（直接呼叫 core.relative_low，C1-8）
    fng_items = sorted(fng_map.items())
    fund_ann_series = (fund_daily.dropna() * 3 * 365).sort_index() if not fund_daily.empty else pd.Series(dtype=float)

    def feats_at(k):
        dt = btc.index[k]
        d = dt.strftime("%Y-%m-%d")
        f8 = None
        if not fund_daily.empty:
            fv = float(fund_daily.get(dt.normalize(), np.nan))
            f8 = None if np.isnan(fv) else fv
        fund_h = (fund_ann_series.loc[:dt.normalize()].tail(900).tolist() or None) if not fund_ann_series.empty else None
        fng_h = pit_history_up_to(fng_items, d, window=400)
        return score_fittable_dims_low(btc.iloc[k], btc.iloc[:k + 1],
                                       funding_8h=f8, fng=fng_map.get(d, np.nan),
                                       funding_ann_hist=fund_h, fng_hist=fng_h)

    tr_p = np.array([feats_at(k) for k in tr_bottoms], float).reshape(-1, 4)
    te_p = np.array([feats_at(k) for k in te_bottoms], float).reshape(-1, 4)
    tr_n = np.array([feats_at(k) for k in tr_neg_idx], float).reshape(-1, 4)
    te_n = np.array([feats_at(k) for k in te_neg_idx], float).reshape(-1, 4)
    P = np.vstack([tr_p, te_p]) if (len(tr_p) or len(te_p)) else np.empty((0, 4))
    N = np.vstack([tr_n, te_n]) if (len(tr_n) or len(te_n)) else np.empty((0, 4))

    names = ["合約超冷·負費率(0-10)", "技術回穩·底背離+超賣(0-20)", "F&G恐慌(0-10)", "長週期深跌(0-25)"]
    print("\n=== 各維度單獨判別力（AUC，>0.5 表示底部分數較高）===")
    for j, name in enumerate(names):
        a = auc(P[:, j].tolist(), N[:, j].tolist())
        print(f"  {name:30s} 底均 {P[:,j].mean():5.1f} / 非底均 {N[:,j].mean():5.1f}  AUC={a:.3f}")

    cut_dt = btc.index[sp["train_cut_idx"]].date()
    te_dt = btc.index[min(sp["test_start_idx"], n - 1)].date()
    print(f"\n切分（train < {cut_dt}；embargo {LOOKAHEAD_LABEL} 日；test >= {te_dt}）："
          f"train 底 {len(tr_p)}/非底 {len(tr_n)}；test 底 {len(te_p)}/非底 {len(te_n)}")

    maxes = FITTABLE_MAXES_LOW
    def composite(arr, w):
        return (arr / maxes) @ np.array(w)

    # grid search 四維相對權重（步長 0.1、和=1），最大化 train AUC
    best = None
    for a_ in range(0, 11):
        for b_ in range(0, 11 - a_):
            for c_ in range(0, 11 - a_ - b_):
                d_ = 10 - a_ - b_ - c_
                w = (a_ / 10, b_ / 10, c_ / 10, d_ / 10)
                tr_auc = auc(composite(tr_p, w).tolist(), composite(tr_n, w).tolist())
                if best is None or tr_auc > best[1]:
                    best = (w, tr_auc)
    w, tr_auc = best
    te_auc = auc(composite(te_p, w).tolist(), composite(te_n, w).tolist())

    # 現行產品四可擬合子項實際配分（funding 10 / tech 20 / fng 10 / cycle 25 → 正規化）
    exp_w = FITTABLE_MAXES_LOW / FITTABLE_MAXES_LOW.sum()
    exp_tr = auc(composite(tr_p, exp_w).tolist(), composite(tr_n, exp_w).tolist())
    exp_te = auc(composite(te_p, exp_w).tolist(), composite(te_n, exp_w).tolist())

    print("\n=== 權重 grid search（四可擬合維度相對權重 funding/tech/fng/cycle）===")
    print(f"  最佳(train)權重 = {w}  train AUC={tr_auc:.3f}  test AUC={te_auc:.3f}")
    print(f"  現行配分相對權重 (10/20/10/25) train AUC={exp_tr:.3f}  test AUC={exp_te:.3f}")
    fit_total = int(FITTABLE_MAXES_LOW.sum())
    scaled = tuple(round(x * fit_total) for x in w)
    print(f"  擬合權重換算到 {fit_total} 分尺度（funding/tech/fng/cycle）= {scaled}")
    print("\n結論：" + (
        "擬合權重在 test 上優於專家權重，建議採實證配重。" if te_auc > exp_te + 0.02 else
        "擬合權重未顯著優於專家權重（樣本小），維持專家配重較穩健。"))
    print("註：onchain(ETF/SOPR) / 總經未納入擬合（無資料源／需發布行事曆），維持灰燈/專家權重。")

    # ── 窗口式評估：對齊 radar_eval_standard 底側預警視窗 [e-30, e+7]，並分列 train/test（C1-7）──
    print(f"\n=== 窗口式評估（底部前後 [-{LEAD}, +{GRACE}] 天取最高複合分，專家相對權重，分列 train/test）===")
    def window_max_composite(center):
        lo, hi = prewarn_window_bounds(center, n, lead=LEAD, grace=GRACE)
        best_s = 0.0
        for k in range(lo, hi + 1):
            best_s = max(best_s, float(composite(np.array(feats_at(k), float), exp_w)))
        return best_s
    for split_name, p_idx, n_idx in (("train", tr_bottoms, tr_neg_idx), ("test", te_bottoms, te_neg_idx)):
        if not p_idx or not n_idx:
            print(f"  [{split_name}] 樣本不足，略過")
            continue
        pos_win = [window_max_composite(k) for k in p_idx]
        neg_win = [window_max_composite(k) for k in n_idx]
        print(f"  [{split_name}] 窗口最高分 底均 {np.mean(pos_win):.3f} / 非底均 {np.mean(neg_win):.3f}  AUC={auc(pos_win, neg_win):.3f}")
        for thr in (0.35, 0.45, 0.55):
            hit = np.mean([s >= thr for s in pos_win]) * 100
            fp  = np.mean([s >= thr for s in neg_win]) * 100
            print(f"    門檻 {thr:.2f}: 底部命中率 {hit:.0f}%  非底誤報率 {fp:.0f}%")
    print("  （僅含負費率/技術/F&G/長週期 四維；實際系統再疊加 onchain/總經，僅作灰燈展示）")

    # ── 未擬合兩維（onchain / macro）驗證（2026-06-16；專家配重 + 敏感度）──────────
    validate_unfitted_dims(btc, fit_bottoms, neg_idx, fund_daily, fng_map)


def _load_sopr_cache():
    """讀 committed db/bottom_metrics_cache.json 的 SOPR 歷史（避免再打 bitcoin-data 觸發 429）。"""
    p = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "db", "bottom_metrics_cache.json")
    try:
        import json
        c = json.load(open(p, encoding="utf-8"))
        return {d: float(v) for d, v in (c.get("sopr") or {}).items()}
    except Exception as e:
        print("  SOPR 快取讀取失敗：", e)
        return {}


def validate_unfitted_dims(btc, fit_bottoms, neg_idx, fund_daily, fng_map):
    """
    抄底雷達兩處未擬合維度（onchain=鏈上吸籌、macro=總經順風）的「專家配重 + 敏感度」驗證。

    方法（資料受限下能做的最誠實驗證）：
      onchain：直接呼叫真正的 compute_relative_low_score，餵歷史 SOPR（committed 快取，
               2022-06+），比較
                 (1) onchain 子分數單維 AUC（方向是否正確：底部 SOPR 子分應較高）
                 (2) 合成分數「加 onchain vs 不加」的 AUC（增量是否無害/有益）
                 (3) onchain 權重擾動（×0 / ×0.5 / ×1 / ×1.5）下合成 AUC 與門檻命中穩定性
               ETF：歷史僅 2024+ 且無逐日歷史快照 → 標資料不足，僅現役方向檢查（不納 AUC）。
      macro ：無歷史事件 flag 源 → 回測樣本中 macro 子分恆 0，無法影響歷史判別；
               其 live 值為「event-window 規則式」(deterministic by design)，非統計可擬合。
    結論據此決定是否移除 core/relative_low.UNFITTED_DIMS_LOW 標記。
    """
    print("\n" + "=" * 72)
    print("未擬合兩維驗證（onchain / macro）— 專家配重 + 敏感度")
    print("=" * 72)

    sopr_map = _load_sopr_cache()
    if not sopr_map:
        print("無 SOPR 快取 → onchain 無法驗證，維持 UNFITTED。")
        return
    sopr_start = pd.Timestamp(min(sopr_map))
    print(f"SOPR 歷史：n={len(sopr_map)}，{min(sopr_map)} ~ {max(sopr_map)}")
    fng_items = sorted(fng_map.items())
    sopr_items = sorted(sopr_map.items())
    fund_ann_series = (fund_daily.dropna() * 3 * 365).sort_index() if not fund_daily.empty else pd.Series(dtype=float)

    def sample(k):
        """回傳 (合成分_with_onchain, onchain子分, 是否在SOPR期內)。補傳 PiT fng_hist / sopr_hist（C1-8）。"""
        d = btc.index[k]
        ds = d.strftime("%Y-%m-%d")
        f8 = None
        if not fund_daily.empty:
            fv = float(fund_daily.get(d.normalize(), np.nan))
            f8 = None if np.isnan(fv) else fv
        fng_val = fng_map.get(ds)
        fng_h = pit_history_up_to(fng_items, ds, window=400)
        fund_h = (fund_ann_series.loc[:d.normalize()].tail(900).tolist() or None) if not fund_ann_series.empty else None
        in_sopr = d >= sopr_start
        sopr_val = sopr_map.get(ds) if in_sopr else None
        sopr_h = pit_history_up_to(sopr_items, ds, window=400) if in_sopr else None
        sc, sig = score_low_with_pit(btc.iloc[k], btc.iloc[:k + 1],
                                     funding_8h=f8, fng=fng_val, sopr=sopr_val,
                                     funding_ann_hist=fund_h, fng_hist=fng_h, sopr_hist=sopr_h)
        return sc, sig["onchain"]["score"], in_sopr

    pos = [sample(k) for k in fit_bottoms]
    neg = [sample(k) for k in neg_idx]
    # 僅 SOPR 期內樣本做 onchain 比較（公平）
    pos_s = [(sc, oc) for sc, oc, ok in pos if ok]
    neg_s = [(sc, oc) for sc, oc, ok in neg if ok]
    print(f"SOPR 期內樣本：底 {len(pos_s)} / 非底 {len(neg_s)}")
    if len(pos_s) < 4 or len(neg_s) < 4:
        print("SOPR 期內樣本過少（<4），onchain 驗證不可靠 → 維持 UNFITTED。")
        macro_note()
        return

    # (1) onchain 子分數單維 AUC（方向）
    oc_auc = auc([o for _, o in pos_s], [o for _, o in neg_s])
    print(f"\n[onchain 方向] SOPR 子分 底均 {np.mean([o for _,o in pos_s]):.2f} / "
          f"非底均 {np.mean([o for _,o in neg_s]):.2f}  AUC={oc_auc:.3f}  "
          f"（>0.5＝底部 SOPR 子分較高，方向正確）")

    # (2) 合成分數「加 onchain vs 不加」AUC（onchain 子分僅 SOPR，故 without = with − onchain子分）
    with_auc = auc([sc for sc, _ in pos_s], [sc for sc, _ in neg_s])
    wo_auc = auc([sc - o for sc, o in pos_s], [sc - o for sc, o in neg_s])
    print(f"[onchain 增量] 合成 AUC：加 onchain {with_auc:.3f} vs 不加 {wo_auc:.3f}  "
          f"Δ={with_auc - wo_auc:+.3f}（≥-0.005＝無害）")

    # (3) onchain 權重擾動（子分 × factor），看 AUC 與現行 LOW_LEVEL_* 門檻命中穩定（C1-8）
    print(f"[onchain 擾動] onchain 權重 ×factor 下合成 AUC / 現行門檻"
          f"（{LOW_LEVEL_COOL}/{LOW_LEVEL_VALUE}/{LOW_LEVEL_STRONG}）底部命中率：")
    for row_stat in onchain_perturbation_stats(pos_s, neg_s):
        fac = row_stat["factor"]
        a = row_stat["auc"]
        h = row_stat["hits"]
        print(f"    ×{fac:<3}  AUC={a:.3f}  "
              f"底部≥{LOW_LEVEL_COOL} 命中 {h[LOW_LEVEL_COOL]:.0f}%｜"
              f"≥{LOW_LEVEL_VALUE} 命中 {h[LOW_LEVEL_VALUE]:.0f}%｜"
              f"≥{LOW_LEVEL_STRONG} 命中 {h[LOW_LEVEL_STRONG]:.0f}%")

    macro_note()

    # ── 結論判定 ────────────────────────────────────────────────────────────────
    onchain_ok = (oc_auc > 0.5) and (with_auc - wo_auc >= -0.005)
    print("\n" + "-" * 72)
    print("結論：")
    print(f"  onchain（鏈上吸籌/SOPR）：方向 {'正確' if oc_auc > 0.5 else '不正確'}"
          f"（AUC {oc_auc:.3f}）、增量 {'無害' if with_auc - wo_auc >= -0.005 else '有害'}"
          f"（Δ {with_auc - wo_auc:+.3f}）→ "
          f"{'可移除 UNFITTED（標 SOPR 方向驗證 2026-06）' if onchain_ok else '維持 UNFITTED'}")
    print("  macro（總經順風）：無歷史事件源、回測恆 0 不影響判別；live 為 event-window 規則式，"
          "敏感度上對歷史合成無害 → 由規則正確性背書（非統計擬合）。")
    print("  → 建議：onchain 依驗證結果處置；macro 改標『規則式/敏感度檢核』而非『無資料源』。")


def macro_note():
    print("\n[macro] 本檔回測樣本 macro=None（不打 FRED）→ macro 子分恆 0、對本檔 AUC 無影響。"
          "\n        dovish/hawkish flags 的 FRED point-in-time 回測已獨立完成於"
          "\n        tests/relative_low_macro_backtest.py（2026-07，家用網路 FRED 可達）："
          "\n          抄底 dovish：全期 AUC 0.448（方向反）/ 費率era 0.562（弱）→ 落後確認、維持低權規則式；"
          "\n          逃頂 hawkish：全期 AUC 0.607 / 費率era 0.660 → 頂部與升息環境同步，方向明確有效。")


if __name__ == "__main__":
    main()
