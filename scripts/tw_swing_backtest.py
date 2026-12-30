"""
scripts/tw_swing_backtest.py  ·  台股維度校準 — S2b 無前視決策母體校準＋去重 swing 輔助診斷

舊版（2026-12-30 口徑修正，尚未重跑）以 centered ±W 日視窗（center=True）偷看未來 10 日極值
過濾母體，剔除主升段續創高的提早誤報日，並用固定 ±18% 與非嚴格 `<=`/`>=` 讓平盤日雙重灌入負樣本。

現行修正版（CONSTITUTION 第 8、9、23、24 條）：
  1. **主評估（無前視決策母體）**：全有效交易日 AUC ＋ 訊號跨過 train 分位門檻（含 20 日因果冷卻期）
     之事件 Lift，搭配無前視波動率標準化事件門檻（k * σ_60 * √60），絕不偷看未來價格篩母體。
  2. **swing 輔助診斷**：僅作轉折點輔助觀察（明確標示含未來視窗、不可用於選模），並以
     `detect_swings_dedup` 排除平盤／停牌同價列與同一波段平頂平底重複點。
  3. **時序三段切分**：in-sample（<2024-01-01）作維度選拔依據；2024-01-01~<2027-01-01 改標
     「啟發／選模集（非未見 OOS）」；≥2027-01-01 為封存未見 hold-out（加 --eval-holdout 單次驗證）。
"""
import os
import sys
import argparse

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from tw_dim_backtest import (  # noqa: E402
    auc, per_stock_pctile, split_time_periods, vol_event_labels, label_end_dates, warn_stale_panel,
    detect_swings_dedup, causal_cooldown_lift, _HOLDOUT, _COOLDOWN, _SURVIVOR_NOTE_TW,
)

_PANEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "tw_calib_panel.parquet")
_SPLIT = "2024-01-01"
_REV = 0.18
_W = 10   # 輔助診斷 swing 窗：±10 交易日（含未來窗，不作選模依據）

_DIMS = [
    ("估值 PE(絕對)",   "PE",          False, True),
    ("估值 PB(絕對)",   "PB",          False, True),
    ("估值 PE(分位)",   "PE_pctile",   False, True),
    ("估值 PB(分位)",   "PB_pctile",   False, True),
    ("槓桿 融資變化%",  "fin_chg_pct",  False, True),
    ("法人 買賣超/量",  "inst_ratio",   True,  False),
    ("大戶 major_pct",  "major_pct",    True,  False),
    ("散戶 retail_pct", "retail_pct",   False, True),
]


def evaluate_swing_backtest(
    df: pd.DataFrame,
    *,
    dims: list | None = None,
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
    """離線可測入口：計算無前視決策母體（daily AUC + cooldown Lift，波動標準化門檻）與去重 swing 輔助診斷。"""
    dims = dims if dims is not None else _DIMS
    work = df.sort_values(["Stock_ID", "Date"]).copy()
    work["Date"] = pd.to_datetime(work["Date"])
    work["real_low"], work["real_high"], work["vol_thr"] = vol_event_labels(
        work, fwd_days=fwd_days, vol_win=vol_win, min_periods=vol_minp, k=vol_k)
    work["label_end"] = label_end_dates(work, fwd_days=fwd_days)
    work["is_swing_low"], work["is_swing_high"] = detect_swings_dedup(work, w=swing_w)

    splits = split_time_periods(work, split=split, holdout=holdout, date_col="Date")
    active_keys = ["train", "select"] + (["holdout"] if eval_holdout else [])
    train_df = splits["train"]

    # 門檻一律只由 train 擬合，防止 select/holdout 偷看自身分位
    thresholds = {"low": {}, "high": {}}
    for _, col, low_dir, high_dir in dims:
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
        for _, col, low_dir, high_dir in dims:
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
        print(f"[S2b] 找不到 panel，先跑 tw_calib_extract.py"); sys.exit(1)
    df = pd.read_parquet(_PANEL)
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.sort_values(["Stock_ID", "Date"])
    warn_stale_panel(df)

    print("[S2b] 計算 PE/PB 個股 expanding 分位…")
    df["PE_pctile"] = per_stock_pctile(df, "PE")
    df["PB_pctile"] = per_stock_pctile(df, "PB")

    ev = evaluate_swing_backtest(
        df, dims=_DIMS, split=args.split, holdout=args.holdout, eval_holdout=args.eval_holdout)
    splits = ev["splits"]
    labels = [
        ("train", f"IN-SAMPLE 訓練／篩選集（<{args.split}，選模依據）"),
        ("select", f"啟發／選模集（{args.split}~<{args.holdout}，已多輪選模，非未見 OOS）"),
    ]
    if args.eval_holdout:
        labels.append(("holdout", f"HOLD-OUT 未見單次驗證集（≥{args.holdout}）"))

    for key, p_label in labels:
        for side_key, side_title in (("low", "抄底（≥+1σ）"), ("high", "逃頂（≤-1σ）")):
            print(f"══ 主評估（無前視決策母體＋波動標準化門檻）｜{side_title}｜{p_label} ══")
            print(f"  {'維度':<16}{'逐日AUC*':>8}{'冷卻Lift*':>9}{'觸發數':>8}{'正樣本':>8}{'負樣本':>8}  判讀")
            c_map = ev["causal"][key][side_key]
            for name, col, _, _ in _DIMS:
                if col not in c_map:
                    continue
                a, n1, n0 = c_map[col]["auc"]
                lf = c_map[col]["lift"]
                a_txt = "  —  " if a is None else f"{a:.3f}"
                l_txt = "  —  " if lf["lift"] is None else f"{lf['lift']:.2f}x"
                v = ("樣本不足" if a is None else
                     ("🟢 有訊號" if a >= 0.55 else ("🟡 弱" if a >= 0.52 else "⚪ 近雜訊")))
                print(f"  {name:<16}{a_txt:>8}{l_txt:>9}{lf['n_trig']:>8,}{n1:>8,}{n0:>8,}  {v}")
            print()

        sub = splits[key]
        lo_n = int((sub["is_swing_low"] & sub["real_low"].notna()).sum())
        hi_n = int((sub["is_swing_high"] & sub["real_high"].notna()).sum())
        print(f"── 輔助診斷：去重 swing（含未來 {_W} 日窗，已排除平盤重複點，不作選模依據）｜{p_label}"
              f"（low={lo_n:,}, high={hi_n:,}）──")
        for side_key, side_title in (("low", "抄底 swing"), ("high", "逃頂 swing")):
            s_map = ev["swing_diag"][key][side_key]
            parts = []
            for name, col, _, _ in _DIMS:
                a, _, _ = s_map.get(col, (None, 0, 0))
                parts.append(f"{name}:{'—' if a is None else f'{a:.3f}'}")
            print(f"  [{side_title}] " + "｜".join(parts))
        print()

    if not args.eval_holdout:
        print(f"🔒 hold-out（≥{args.holdout}，{len(splits['holdout']):,} 列）預設封存不印；定案後加 --eval-holdout 單次驗證。")
    print("註：維度篩選一律依 IN-SAMPLE（<2024）無前視決策母體結果；swing 含未來窗僅供輔助診斷。TDCC 2023-09 起，train 扣標籤隔離只剩約一個月，不可作去留依據。")
    print(_SURVIVOR_NOTE_TW)


if __name__ == "__main__":
    main()
