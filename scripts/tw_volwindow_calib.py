"""
scripts/tw_volwindow_calib.py  ·  量能見頂維「幾日均量」視窗校準（無前視決策母體；swing 只作診斷）

2026-12-30 口徑修正，尚未重跑：分位改成與 `core.relative_high_tw.vol_pctile` 同一套——先剔
無收盤／零量／空值列再算 N 日均量、ties 各算半個（midrank）、母體為往前滾動 10 年。
舊版在含空值的 N 日窗整段變 NaN、ties 全算、母體自 2016 起無限變長，`VOL_WINDOW=5` 的 AUC 是舊口徑量的。

問題（2026-08-10 當時）：量能維吃**單日**成交量的個股分位（`core.relative_high_tw.vol_pctile`）。
單日量雜訊大——一根爆量就跳滿格、隔天縮回又掉光，且 live 盤中最後一根還是未結算的
部分量。本腳本用既有 `tw_variant_panel.parquet` 面板，比較「N 日均量分位」
N∈{1,3,5,10,20} 的 swing 逃頂判別力，由資料決定 N（現役為 `VOL_WINDOW`，N=1 作對照）。

方法沿用 `tw_variant_backtest.py`（2026-12-30 口徑修正，尚未重跑：原與 v0.5 拍板數字可比之設定改為
in-sample <2024 選窗、2024~2026 改標啟發／選模集、≥2027 為未見 hold-out）——面板路徑／
split／反向門檻／swing 窗**直接 import 該檔常數**，不複製字面值，避免日後單邊改動後
兩支腳本靜默失去可比性。

雙向混淆測試（CONSTITUTION 10）：同時報抄底側 AUC。若兩側都 >0.55，代表該變體抓的是
「接下來會大動」而非方向，不可當逃頂維採用（券資比/波動率分位即因此被否決）。
"""
import os
import sys
import argparse

import pandas as pd

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from core.relative_high_tw import vol_pctile, VOL_WINDOW            # noqa: E402
from tw_dim_backtest import (  # noqa: E402
    auc, split_time_periods, vol_event_labels, label_end_dates, detect_swings_dedup,
    causal_cooldown_lift, _HOLDOUT, _COOLDOWN, _SURVIVOR_NOTE_TW,
)
from tw_variant_backtest import _PANEL, _SPLIT, _W             # noqa: E402

_MINP = 60
_WINDOWS = (1, 3, 5, 10, 20)
_POP_YEARS = 10   # 線上 fetch_ohlc 的 rng="10y"；改一邊就要改另一邊


def live_vol_pctile(sub: pd.DataFrame, n: int, min_periods: int = _MINP) -> pd.Series:
    """單一個股逐日的 N 日均量分位，口徑同線上 `vol_pctile`，含當日、無 look-ahead。
    `sub` 需依日期排序，含 Date／price／Volume。被剔除的日子回 NaN（不進 AUC）。
    平均名次 r＝小於的筆數＋(同值筆數＋1)/2，所以 midrank＝(r − 0.5)/母體筆數。
    與線上唯一差別：歷史超過 10 年時，母體最前面 N−1 筆均量線上因視窗切斷算不出來，這裡有。"""
    ok = (sub["price"].notna() & (sub["Volume"] > 0)).to_numpy()
    v = pd.Series(sub["Volume"].to_numpy(dtype=float)[ok], index=pd.DatetimeIndex(sub["Date"])[ok])
    ma = (v.rolling(n).mean() if n > 1 else v).dropna()
    # 日期視窗左開右閉，天數多 1 才含得到滿 10 年那一天
    win = ma.rolling(f"{round(_POP_YEARS * 365.25) + 1}D", min_periods=min_periods)
    pct = (win.rank(method="average") - 0.5) / win.count()
    out = pd.Series(float("nan"), index=sub.index)
    keep = sub.index[ok]
    out.loc[keep[len(keep) - len(pct):]] = pct.to_numpy()
    return out


def _verify(df: pd.DataFrame) -> None:
    """對排序後前三檔（固定、可重現）逐列比對：批次寫法 vs 直接呼叫線上 `vol_pctile`（餵到當天為止的資料）。
    `Volume` 有空值與零量列，先照 `fetch_ohlc` 的做法處理（剔無收盤列、零量轉 NaN）再餵線上函式。"""
    ids = sorted(df["Stock_ID"].unique())[:3]
    for sid in ids:
        sub = df[df["Stock_ID"] == sid].head(600)
        got = live_vol_pctile(sub, VOL_WINDOW)
        live = sub[sub["price"].notna()].rename(columns={"Volume": "volume"})[["volume"]].astype(float)
        live["volume"] = live["volume"].where(live["volume"] > 0)
        ref = pd.Series(float("nan"), index=sub.index)
        for k in range(len(live)):
            if pd.notna(live["volume"].iloc[k]):
                r = vol_pctile(live.iloc[:k + 1])
                ref.loc[live.index[k]] = float("nan") if r is None else r
        m = ref.notna() | got.notna()
        diff = float((ref[m].fillna(-1) - got[m].fillna(-1)).abs().max())
        print(f"[VW] verify {sid}: n={int(m.sum())} 列，max|批次-線上|={diff:.2e} "
              f"→ {'一致' if diff < 1e-12 else '⚠ 不一致'}")


def evaluate_volwindows(
    df: pd.DataFrame,
    *,
    windows: tuple = _WINDOWS,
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
    """對已算好 volpct{n} 欄之面板，以無前視決策母體＋波動標準化門檻評估各視窗，並附去重 swing 輔助診斷。"""
    work = df.sort_values(["Stock_ID", "Date"]).reset_index(drop=True).copy()
    work["Date"] = pd.to_datetime(work["Date"])
    work["real_low"], work["real_high"], work["vol_thr"] = vol_event_labels(
        work, fwd_days=fwd_days, vol_win=vol_win, min_periods=vol_minp, k=vol_k)
    work["label_end"] = label_end_dates(work, fwd_days=fwd_days)
    work["is_swing_low"], work["is_swing_high"] = detect_swings_dedup(work, w=swing_w)

    splits = split_time_periods(work, split=split, holdout=holdout, date_col="Date")
    active_keys = ["train", "select"] + (["holdout"] if eval_holdout else [])
    tr = splits["train"]
    thrs = {}
    for n in windows:
        col = f"volpct{n}"
        if col in work.columns:
            thrs[col] = causal_cooldown_lift(
                tr, col, tr["real_high"], True, cooldown=cooldown, min_triggers=min_triggers)["threshold"]

    res = {"data": work, "splits": splits, "causal": {}, "swing_diag": {}}
    for key in active_keys:
        sub = splits[key]
        sub_lo = sub[sub["is_swing_low"] & sub["real_low"].notna()]
        sub_hi = sub[sub["is_swing_high"] & sub["real_high"].notna()]
        c_k, s_k = {}, {}
        for n in windows:
            col = f"volpct{n}"
            if col not in sub.columns:
                continue
            t_val = thrs.get(col)
            lf_hi = (causal_cooldown_lift(
                sub, col, sub["real_high"], True, threshold=t_val,
                cooldown=cooldown, min_triggers=min_triggers)
                if t_val is not None else {"lift": None, "n_trig": 0, "threshold": None})
            c_k[n] = {
                "high_auc": auc(sub[col], sub["real_high"], True),
                "low_auc": auc(sub[col], sub["real_low"], True),
                "high_lift": lf_hi,
            }
            s_k[n] = {
                "high_auc": auc(sub_hi[col], sub_hi["real_high"], True),
                "low_auc": auc(sub_lo[col], sub_lo["real_low"], True),
            }
        res["causal"][key] = c_k
        res["swing_diag"][key] = s_k
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--verify-only", action="store_true")
    ap.add_argument("--split", default=_SPLIT)
    ap.add_argument("--holdout", default=_HOLDOUT)
    ap.add_argument("--eval-holdout", action="store_true", help="解封單次驗證集（定案前勿開）")
    args = ap.parse_args()

    if not os.path.exists(_PANEL):
        print(f"[VW] 找不到 {_PANEL}，先跑 tw_variant_extract.py"); sys.exit(1)
    df = pd.read_parquet(_PANEL, columns=["Date", "Stock_ID", "price", "fwd_ret", "Volume"])
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.sort_values(["Stock_ID", "Date"]).reset_index(drop=True)
    print(f"[VW] panel {len(df):,} 列｜{df['Stock_ID'].nunique():,} 檔｜"
          f"{df['Date'].min().date()}~{df['Date'].max().date()}")

    _verify(df)
    if args.verify_only:
        return

    groups = [g for _, g in df.groupby("Stock_ID", sort=False)]
    for n in _WINDOWS:
        print(f"[VW] 算 {n} 日均量分位…", flush=True)
        df[f"volpct{n}"] = pd.concat([live_vol_pctile(g, n) for g in groups])

    ev = evaluate_volwindows(
        df, windows=_WINDOWS, split=args.split, holdout=args.holdout, eval_holdout=args.eval_holdout)
    splits = ev["splits"]
    labels = [
        ("train", f"IN-SAMPLE 訓練／篩選集（<{args.split}，視窗選拔唯一依據）"),
        ("select", f"啟發／選模集（{args.split}~<{args.holdout}，已多輪選模，非未見 OOS）"),
    ]
    if args.eval_holdout:
        labels.append(("holdout", f"HOLD-OUT 未見單次驗證集（≥{args.holdout}）"))

    for key, p_label in labels:
        c_k = ev["causal"][key]
        s_k = ev["swing_diag"][key]
        print(f"\n══ 量能分位視窗掃描（主評估：無前視母體＋波動標準化門檻）｜{p_label} ══")
        print(f"  {'視窗':<12}{'逃頂AUC*':>9}{'冷卻Lift*':>9}{'抄底AUC*':>9}{'真頂':>8}{'假頂':>8}{'診斷swing*':>10}  判讀")
        for n in _WINDOWS:
            if n not in c_k:
                continue
            a_hi, n1_hi, n0_hi = c_k[n]["high_auc"]
            a_lo, _, _ = c_k[n]["low_auc"]
            lf_hi = c_k[n]["high_lift"]
            sa_hi, _, _ = s_k[n]["high_auc"]
            name = f"{n}日均量" + ("（現役）" if n == VOL_WINDOW else "")
            if a_hi is None:
                print(f"  {name:<12}{'樣本不足':>9}"); continue
            flag = "✅ >0.55" if a_hi > 0.55 else "⚪ 弱"
            if a_lo is not None and a_lo > 0.55:
                flag += "  ⚠ 抄底側也>0.55（雙向＝會大動，非方向）"
            lo_txt = "—" if a_lo is None else f"{a_lo:.3f}"
            l_txt = "—" if lf_hi["lift"] is None else f"{lf_hi['lift']:.2f}x"
            s_txt = "—" if sa_hi is None else f"{sa_hi:.3f}"
            print(f"  {name:<12}{a_hi:>9.3f}{l_txt:>9}{lo_txt:>9}{n1_hi:>8,}{n0_hi:>8,}{s_txt:>10}  {flag}")

    if not args.eval_holdout:
        print(f"\n🔒 hold-out（≥{args.holdout}，{len(splits['holdout']):,} 列）預設封存不印；定案後加 --eval-holdout 單次驗證。")
    print("\n  註：視窗選拔以 IN-SAMPLE（<2024）無前視決策母體為準；「診斷swing」含未來窗（已去重平盤）僅供輔助對照。"
          "\n      抄底側 AUC 用於雙向混淆檢查，非該變體的抄底維採用值。")
    print(_SURVIVOR_NOTE_TW)


if __name__ == "__main__":
    main()
