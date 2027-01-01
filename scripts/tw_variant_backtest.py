"""
scripts/tw_variant_backtest.py  ·  台股維度 v0.3 弱維強化 — 變體判別力回測（無前視決策母體＋in-sample 選拔）

讀 tw_variant_panel.parquet（tw_variant_extract.py 產），對每個弱維的候選變體算判別力。
2026-12-30 口徑修正，尚未重跑：
  1. 主評估改用無前視決策母體（全有效交易日 AUC ＋ 跨過 train 門檻含 20 日冷卻期 Lift）
     搭配無前視波動率標準化事件門檻（k * σ_60 * √60），移除 center=True 偷看未來極值與固定 ±18% 混淆。
  2. 時序三段切分：變體選拔一律在 in-sample（<2024-01-01）完成；2024-01-01~<2027-01-01 改標
     「啟發／選模集（已多輪選模，非未見 OOS）」；≥2027-01-01 為封存未見 hold-out（--eval-holdout）。
  3. 去重 swing（detect_swings_dedup）排除平盤同價重複點，僅保留作轉折點輔助診斷，不作選模依據。
  4. TDCC 變體標〔樣本薄 2023-09起〕，train 扣標籤隔離只剩約一個月，不可作去留依據；不 grid、不調參。
  5. 法人、融資券當晚才公布 → 整組變體延後一個交易日（與 tw_calib_extract 同口徑）。

變體分組：P1 法人 / P2 TDCC / P3 融資逃頂 + 新候選維（量價/波動）。
broker_cost（主力成本）表為空 → 本輪 N/A，待 climber 補資料。
"""
import os
import sys
import argparse

import numpy as np
import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tw_dim_backtest import (  # noqa: E402
    auc, per_stock_pctile, split_time_periods, vol_event_labels, label_end_dates, warn_stale_panel,
    detect_swings_dedup, causal_cooldown_lift, _HOLDOUT, _COOLDOWN, _SURVIVOR_NOTE_TW,
)

_PANEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "tw_variant_panel.parquet")
_SPLIT = "2024-01-01"
_REV = 0.18
_W = 10
_TDCC_START = "2023-09-01"


# 當晚才公布的欄位：T 日收盤決策只看得到 T-1
_NEXT_DAY_COLS = ["inst_base", "inst_foreign", "inst_trust", "inst_streak", "inst_cum5", "inst_cum10",
                  "inst_cum20", "inst_turnover", "fin_chg_pct", "short_margin", "margin_pctile"]


def streak(s: pd.Series) -> pd.Series:
    """同向連續天數（買超為正、賣超為負）。單日雜訊過濾用。"""
    sign = np.sign(s.fillna(0)).astype(int)
    out = np.zeros(len(sign), dtype=float)
    run = 0
    prev = 0
    vals = sign.to_numpy()
    for i, v in enumerate(vals):
        if v == 0:
            run = 0
        elif v == prev:
            run += v
        else:
            run = v
        out[i] = run
        prev = v
    return pd.Series(out, index=s.index)


def build_variants(df: pd.DataFrame) -> pd.DataFrame:
    # 先剔除無收盤價的非交易列，再算報酬、波動率與滾動均量
    if "Close" in df.columns:
        ok = df["Close"].notna() & (df["price"].notna() if "price" in df.columns else True)
    else:
        ok = df["price"].notna()
    df = df[ok].sort_values(["Stock_ID", "Date"]).copy()
    g = df.groupby("Stock_ID", sort=False)

    # 共用：近20日均量、流通量正規化基準
    df["avg_vol_20"] = g["Volume"].transform(lambda s: s.rolling(20, min_periods=5).mean())
    av = df["avg_vol_20"].where(df["avg_vol_20"] > 0)

    # ── P1 法人變體 ──
    df["inst_base"] = df["Total_Inst_BuySell"] / av * 100                      # 現役（對照）
    df["inst_foreign"] = df["Foreign_BuySell"] / av * 100                      # 外資分離
    df["inst_trust"] = df["Trust_BuySell"] / av * 100                          # 投信分離
    df["inst_streak"] = g["Total_Inst_BuySell"].transform(streak)             # 連續同向天數
    for n in (5, 10, 20):
        cum = g["Total_Inst_BuySell"].transform(lambda s: s.rolling(n, min_periods=max(2, n // 2)).sum())
        df[f"inst_cum{n}"] = cum / av * 100                                    # 累積N日淨額/均量
    df["inst_turnover"] = df["Total_Inst_BuySell"] / df["Volume"].where(df["Volume"] > 0) * 100  # 佔成交比

    # ── P2 TDCC 變體（樣本薄）──
    # 週變化：merge_asof 後日值僅週變，取與 ~5 交易日前差值近似「上一週 → 本週」Δ
    df["major_chg"] = g["major_pct"].transform(lambda s: s - s.shift(5))
    df["retail_chg"] = g["retail_pct"].transform(lambda s: s - s.shift(5))

    # ── P3 融資逃頂變體 ──
    df["fin_chg_pct"] = g["Margin_Balance"].transform(lambda s: s.pct_change(fill_method=None)) * 100  # 現役
    df["short_margin"] = df["Short_Balance"] / df["Margin_Balance"].where(df["Margin_Balance"] > 0)     # 券資比
    df["margin_pctile"] = per_stock_pctile(df, "Margin_Balance")               # 融資餘額個股分位

    # ── 新候選維（OHLCV 內，broker_cost 空表故略主力成本）──
    df["ret1"] = g["price"].transform(lambda s: s.pct_change(fill_method=None))
    df["volat20"] = g["ret1"].transform(lambda s: s.rolling(20, min_periods=10).std())
    df["volat_pctile"] = per_stock_pctile(df, "volat20")                       # 波動率分位
    df["vol_ratio"] = df["Volume"] / av                                        # 爆量倍數（/均量）
    df["vol_pctile"] = per_stock_pctile(df, "Volume")                          # 成交量分位
    df[_NEXT_DAY_COLS] = df.groupby("Stock_ID", sort=False)[_NEXT_DAY_COLS].shift(1)
    return df


_VARIANTS = [
    ("P1法人", "現役 買賣超/均量",   "inst_base",     True,  False, ""),
    ("P1法人", "外資 買賣超/均量",   "inst_foreign",  True,  False, ""),
    ("P1法人", "投信 買賣超/均量",   "inst_trust",    True,  False, ""),
    ("P1法人", "連續同向天數",       "inst_streak",   True,  False, ""),
    ("P1法人", "累積5日/均量",       "inst_cum5",     True,  False, ""),
    ("P1法人", "累積10日/均量",      "inst_cum10",    True,  False, ""),
    ("P1法人", "累積20日/均量",      "inst_cum20",    True,  False, ""),
    ("P1法人", "買賣超佔成交比",     "inst_turnover", True,  False, ""),
    ("P2集保", "現役 大戶比(絕對)",  "major_pct",     True,  False, "薄"),
    ("P2集保", "現役 散戶比(絕對)",  "retail_pct",    False, True,  "薄"),
    ("P2集保", "大戶比週Δ",          "major_chg",     True,  False, "薄"),
    ("P2集保", "散戶比週Δ",          "retail_chg",    False, True,  "薄"),
    ("P3融資", "現役 融資變化%",     "fin_chg_pct",   False, True,  ""),
    ("P3融資", "券資比",             "short_margin",  False, True,  "?向"),
    ("P3融資", "融資餘額分位",       "margin_pctile", False, True,  ""),
    ("新候選", "波動率分位",         "volat_pctile",  False, True,  "?向"),
    ("新候選", "爆量倍數/均量",      "vol_ratio",     False, True,  "?向"),
    ("新候選", "成交量分位",         "vol_pctile",    False, True,  "?向"),
]


def evaluate_variants(
    df: pd.DataFrame,
    *,
    variants: list | None = None,
    split: str = _SPLIT,
    holdout: str = _HOLDOUT,
    eval_holdout: bool = False,
    fwd_days: int = 60,
    vol_win: int = 60,
    vol_minp: int = 20,
    vol_k: float = 1.0,
    swing_w: int = _W,
    cooldown: int = _COOLDOWN,
    min_triggers: int = 10,
) -> dict:
    """離線可測入口：在無前視決策母體＋波動標準化門檻下評估各變體，並另產去重 swing 輔助診斷。"""
    variants = variants if variants is not None else _VARIANTS
    if "Close" in df.columns:
        ok = df["Close"].notna() & (df["price"].notna() if "price" in df.columns else True)
        df = df[ok]
    elif "price" in df.columns:
        df = df[df["price"].notna()]
    work = df.sort_values(["Stock_ID", "Date"]).copy()
    work["Date"] = pd.to_datetime(work["Date"])
    work["real_low"], work["real_high"], work["vol_thr"] = vol_event_labels(
        work, fwd_days=fwd_days, vol_win=vol_win, min_periods=vol_minp, k=vol_k)
    work["label_end"] = label_end_dates(work, fwd_days=fwd_days)
    work["is_swing_low"], work["is_swing_high"] = detect_swings_dedup(work, w=swing_w)

    splits = split_time_periods(work, split=split, holdout=holdout, date_col="Date")
    active_keys = ["train", "select"] + (["holdout"] if eval_holdout else [])
    train_df = splits["train"]

    thresholds = {"low": {}, "high": {}}
    for _, _, col, low_dir, high_dir, _ in variants:
        if col not in work.columns:
            continue
        thresholds["low"][col] = causal_cooldown_lift(
            train_df, col, train_df["real_low"], low_dir,
            cooldown=cooldown, min_triggers=min_triggers)["threshold"]
        thresholds["high"][col] = causal_cooldown_lift(
            train_df, col, train_df["real_high"], high_dir,
            cooldown=cooldown, min_triggers=min_triggers)["threshold"]

    res = {"data": work, "splits": splits, "causal": {}, "swing_diag": {}}
    for key in active_keys:
        sub = splits[key]
        c_low, c_high, s_low, s_high = {}, {}, {}, {}
        sub_lo = sub[sub["is_swing_low"] & sub["real_low"].notna()]
        sub_hi = sub[sub["is_swing_high"] & sub["real_high"].notna()]
        for _, _, col, low_dir, high_dir, _ in variants:
            if col not in sub.columns:
                continue
            thr_lo = thresholds["low"].get(col)
            thr_hi = thresholds["high"].get(col)
            lift_lo = (causal_cooldown_lift(
                sub, col, sub["real_low"], low_dir, threshold=thr_lo,
                cooldown=cooldown, min_triggers=min_triggers)
                if thr_lo is not None else {"lift": None, "n_trig": 0, "threshold": None})
            lift_hi = (causal_cooldown_lift(
                sub, col, sub["real_high"], high_dir, threshold=thr_hi,
                cooldown=cooldown, min_triggers=min_triggers)
                if thr_hi is not None else {"lift": None, "n_trig": 0, "threshold": None})
            c_low[col] = {"auc": auc(sub[col], sub["real_low"], low_dir), "lift": lift_lo}
            c_high[col] = {"auc": auc(sub[col], sub["real_high"], high_dir), "lift": lift_hi}
            s_low[col] = auc(sub_lo[col], sub_lo["real_low"], low_dir)
            s_high[col] = auc(sub_hi[col], sub_hi["real_high"], high_dir)
        res["causal"][key] = {"low": c_low, "high": c_high}
        res["swing_diag"][key] = {"low": s_low, "high": s_high}
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default=_SPLIT)
    ap.add_argument("--holdout", default=_HOLDOUT)
    ap.add_argument("--eval-holdout", action="store_true", help="解封單次驗證集（定案前勿開）")
    args = ap.parse_args()

    if not os.path.exists(_PANEL):
        print(f"[VB] 找不到 {_PANEL}，先跑 tw_variant_extract.py"); sys.exit(1)
    df = pd.read_parquet(_PANEL)
    df["Date"] = pd.to_datetime(df["Date"])
    warn_stale_panel(df)
    print("[VB] 建變體特徵（含 expanding 分位，稍慢）…")
    df = build_variants(df)

    ev = evaluate_variants(
        df, variants=_VARIANTS, split=args.split, holdout=args.holdout, eval_holdout=args.eval_holdout)
    splits = ev["splits"]
    labels = [
        ("train", f"IN-SAMPLE 訓練／篩選集（<{args.split}，變體選拔唯一依據）"),
        ("select", f"啟發／選模集（{args.split}~<{args.holdout}，已多輪選模，非未見 OOS）"),
    ]
    if args.eval_holdout:
        labels.append(("holdout", f"HOLD-OUT 未見單次驗證集（≥{args.holdout}）"))

    def report_causal(title, c_map, s_map):
        print(f"══ {title} ══")
        print(f"  {'組':<7}{'變體':<18}{'逐日AUC*':>8}{'冷卻Lift*':>9}{'觸發數':>8}{'正':>8}{'負':>8}{'診斷swing*':>10}  判讀")
        for grp, name, col, _, _, tag in _VARIANTS:
            if col not in c_map:
                continue
            a, n1, n0 = c_map[col]["auc"]
            lf = c_map[col]["lift"]
            sa, _, _ = s_map.get(col, (None, 0, 0))
            t = f" {tag}" if tag else ""
            if a is None:
                print(f"  {grp:<7}{name:<18}{'—':>8}{'—':>9}{lf['n_trig']:>8}{n1:>8}{n0:>8}{'—':>10}  樣本不足{t}")
                continue
            l_txt = "—" if lf["lift"] is None else f"{lf['lift']:.2f}x"
            s_txt = "—" if sa is None else f"{sa:.3f}"
            v = "🟢有訊號" if a >= 0.55 else ("🟡弱" if a >= 0.52 else "⚪雜訊")
            print(f"  {grp:<7}{name:<18}{a:>8.3f}{l_txt:>9}{lf['n_trig']:>8,}{n1:>8,}{n0:>8,}{s_txt:>10}  {v}{t}")
        print()

    for key, p_label in labels:
        report_causal(f"抄底主評估（無前視母體，≥+1σ）｜{p_label}", ev["causal"][key]["low"], ev["swing_diag"][key]["low"])
        report_causal(f"逃頂主評估（無前視母體，≤-1σ）｜{p_label}", ev["causal"][key]["high"], ev["swing_diag"][key]["high"])

    if not args.eval_holdout:
        print(f"🔒 hold-out（≥{args.holdout}，{len(splits['holdout']):,} 列）預設封存不印；定案後加 --eval-holdout 單次驗證。")
    print("註：變體選拔一律以 IN-SAMPLE（<2024）無前視決策母體結果為準；「診斷swing」含未來視窗（已去重平盤），僅供輔助對照。"
          "\n    ?向＝方向假設未定（看 |AUC-0.5|）。薄＝TDCC 2023-09起，train 只剩約一個月，不可作去留依據。broker_cost 空表→主力成本維本輪 N/A。")
    print(_SURVIVOR_NOTE_TW)


if __name__ == "__main__":
    main()
