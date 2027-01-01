"""
scripts/tw_universal_backtest.py  ·  台股「通用量價/結構」新維校準（無前視決策母體 AUC／Lift；swing 只作診斷）

針對 relative_high_tw/relative_low_tw v0.3/v0.4 疊加、**從未回測**的兩個通用維度：
  vol_price（量價背離，core.relative_universal.score_volume_price_top/bottom）
  structure（結構轉折，core.relative_universal.score_structure_top/bottom）
用與 tw_swing_backtest 相同系列方法（2026-12-30 口徑修正，尚未重跑：改以 in-sample <2024-01-01
做去留裁決，2024-01-01~<2027-01-01 改標啟發／選模集，≥2027-01-01 為封存未見 hold-out），
決定這兩維要「轉正式權重 / 標弱維 / 移除」。

同時附帶：tdcc 大戶抄底維（CLAUDE.md 記 AUC 0.423 方向反；2026-12-30 口徑修正，尚未重跑）的確認——用**已快取 panel**
（tw_calib_panel.parquet，含 major_pct）算，跳過 tw_swing_backtest 慢的 PE/PB expanding 分位。

資料源：本地 climber DB（唯讀，含 OHLC）——**公司網路可跑**，不需外部網路。
用法：python scripts/tw_universal_backtest.py [--min-date 2016-01-01] [--max-stocks N]
"""
import os
import sys
import argparse

import numpy as np
import pandas as pd

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from core.relative_universal import (score_structure_top, score_structure_bottom)  # noqa: E402
from tw_dim_backtest import (  # noqa: E402  單一來源，不重造 AUC
    auc, split_time_periods, vol_event_labels, detect_swings_dedup,
    causal_cooldown_lift, label_end_dates, warn_stale_panel,
    _HOLDOUT, _COOLDOWN, _SURVIVOR_NOTE_TW,
)

# S-3（2026-07-06）：改相對路徑，假設 tw_stock_climber 與 Cow 為同層 sibling repo；
# 可用環境變數 TW_CLIMBER_DB 覆蓋（非 sibling 佈局時）。
_CLIMBER_DB = os.getenv("TW_CLIMBER_DB") or os.path.normpath(
    os.path.join(_ROOT, "..", "tw_stock_climber", "db", "twse_official_data.db"))
_PANEL = os.path.join(_ROOT, "scripts", "data", "tw_calib_panel.parquet")
_SPLIT = "2024-01-01"
_REV = 0.18
_W = 10          # swing 窗：±10 交易日（與 tw_swing_backtest 一致）
_FWD = 60
_STRUCT_WIN = 140  # structure 每點只吃近 140 列（lookback120+order4+buffer），控制單次成本


# ── 量價向量化（與 core.relative_universal 門檻一致，但 batch 版）─────────────────
def _vp_scores(g_vol, g_close, close: pd.Series):
    """回傳 (vp_top, vp_bottom) 分數 Series（全列向量化，門檻鏡像 relative_universal）。

    量比用成交量 groupby、報酬用**收盤價** groupby。2026-11-20 修（余力 B 抓蟲 B5 No.14）：
    舊版只收一個 groupby 且呼叫端傳的是成交量 → c5／c10 變成「5／10 日前成交量」，
    ret_now＝股價÷5 日前成交股數−1 ≈ −1 恆成立，逃頂退化成只看爆量、抄底幾乎全 0。
    2026-07-02 的「逃頂 0.566 轉正式／抄底 0.500 移除」兩個結論的輸入因此都是錯的。
    逐列與生產函式對拍見 tests/test_tw_universal_vp_parity.py。

    與生產端唯一差異（刻意保留）：資料不足／v20<=0／c5 或 c10 為 0／視窗內有缺值時，
    批次給 NaN（該列從 AUC 剔除），生產給 0 分。climber DB 的成交量空值一律與收盤空值同列
    （停牌／非交易日；2016 起 231,109 列、≥2024 僅 169 列），對 AUC 影響可忽略（2026-11-20 實查）。"""
    v5 = g_vol.transform(lambda s: s.rolling(5).mean())
    v20 = g_vol.transform(lambda s: s.rolling(20).mean())
    vol_ratio = (v5 / v20.where(v20 > 0))
    c5 = g_close.transform(lambda s: s.shift(5))
    c10 = g_close.transform(lambda s: s.shift(10))
    ret_now = close / c5.where(c5 != 0) - 1
    ret_prior = c5 / c10.where(c10 != 0) - 1

    top = pd.Series(0, index=close.index, dtype=float)
    top[(vol_ratio >= 1.3) & (ret_now < ret_prior)] = 8
    top[(vol_ratio >= 1.5) & (ret_now < ret_prior) & (ret_now < 0)] = 15
    top[vol_ratio.isna() | ret_now.isna() | ret_prior.isna()] = np.nan

    bot = pd.Series(0, index=close.index, dtype=float)
    bot[(vol_ratio <= 0.75) & (ret_now >= 0)] = 8
    bot[(vol_ratio <= 0.6) & (ret_now > 0)] = 15
    bot[vol_ratio.isna() | ret_now.isna() | ret_prior.isna()] = np.nan
    return top, bot


def _struct_at_points(df: pd.DataFrame, rows: pd.DataFrame):
    """對指定 rows（swing 點）逐點算 structure 分數（只吃近 _STRUCT_WIN 列，控成本）。
    回傳 (struct_top Series, struct_bottom Series)，index 對齊 rows。"""
    # 每檔的 OHLC（檔內整數位置 g_pos 已於 main 加好），供切窗
    by_stock = {sid: sub.reset_index(drop=True) for sid, sub in
                df[["Stock_ID", "g_pos", "high", "low", "close"]].groupby("Stock_ID", sort=False)}
    st_top, st_bot = {}, {}
    for idx, r in rows.iterrows():
        sub = by_stock.get(r["Stock_ID"])
        if sub is None:
            st_top[idx] = np.nan; st_bot[idx] = np.nan; continue
        pos = int(r["g_pos"])
        win = sub.iloc[max(0, pos - _STRUCT_WIN):pos + 1][["high", "low", "close"]]
        st_top[idx] = score_structure_top(win)["score"]
        st_bot[idx] = score_structure_bottom(win)["score"]
    return pd.Series(st_top), pd.Series(st_bot)


def _report(title, frame, cols_dirs, lift_map=None):
    print(f"══ {title} ══")
    print(f"  {'維度':<20}{'AUC*':>7}{'冷卻Lift*':>9}{'真':>8}{'假':>8}  判讀")
    for name, col, hmp in cols_dirs:
        a, n1, n0 = auc(frame[col], frame["real"], hmp)
        lf = (lift_map or {}).get(col, {})
        l_txt = "—" if not lf or lf.get("lift") is None else f"{lf['lift']:.2f}x"
        if a is None:
            print(f"  {name:<20}{'—':>7}{l_txt:>9}{n1:>8}{n0:>8}  樣本不足"); continue
        v = "🟢 有訊號(≥.55)" if a >= 0.55 else ("🟡 弱(≥.52)" if a >= 0.52 else
                                                ("⚪ 近雜訊" if a >= 0.48 else "🔴 方向反(<.48)"))
        print(f"  {name:<20}{a:>7.3f}{l_txt:>9}{n1:>8,}{n0:>8,}  {v}")
    print()


def evaluate_universal_df(
    df: pd.DataFrame,
    *,
    split: str = _SPLIT,
    holdout: str = _HOLDOUT,
    eval_holdout: bool = False,
    struct_every: int = 1,
    fwd_days: int = _FWD,
    vol_win: int = 60,
    vol_minp: int = 20,
    vol_k: float = 1.0,
    swing_w: int = _W,
    cooldown: int = _COOLDOWN,
    min_triggers: int = 10,
) -> dict:
    """離線可測入口：無前視決策母體（vp 全日、structure 因果等距抽樣）＋波動標準化門檻＋去重 swing 輔助診斷。"""
    # 先剔除無收盤價的停牌／非交易列，再算報酬、波動率與滾動均量
    close_src = "Close" if "Close" in df.columns else ("close" if "close" in df.columns else "price")
    work = df[df[close_src].notna()].sort_values(["Stock_ID", "Date"]).reset_index(drop=True).copy()
    work["Date"] = pd.to_datetime(work["Date"])
    work["g_pos"] = work.groupby("Stock_ID", sort=False).cumcount()
    work["close"] = work["Close"].astype(float) if "Close" in work.columns else work["close"].astype(float)
    work["high"] = work["High"].astype(float) if "High" in work.columns else work["high"].astype(float)
    work["low"] = work["Low"].astype(float) if "Low" in work.columns else work["low"].astype(float)
    if "price" not in work.columns:
        adj = work["Adj_Close"] if "Adj_Close" in work.columns else work["close"]
        work["price"] = adj.fillna(work["close"]).astype(float)
    if "fwd_ret" not in work.columns:
        gp = work.groupby("Stock_ID", sort=False)["price"]
        work["fwd_ret"] = gp.shift(-fwd_days) / work["price"] - 1
    work["label_end"] = label_end_dates(work, fwd_days=fwd_days)

    vol_col = "Volume" if "Volume" in work.columns else "volume"
    g_close = work.groupby("Stock_ID", sort=False)["close"]
    g_vol = work.groupby("Stock_ID", sort=False)[vol_col]
    work["vp_top"], work["vp_bottom"] = _vp_scores(g_vol, g_close, work["close"])
    work["real_low"], work["real_high"], work["vol_thr"] = vol_event_labels(
        work, fwd_days=fwd_days, vol_win=vol_win, min_periods=vol_minp, k=vol_k)
    work["is_swing_low"], work["is_swing_high"] = detect_swings_dedup(work, w=swing_w)

    # structure 很慢，只算等距決策點（g_pos % struct_every == 0）與去重 swing 診斷點。兩者分欄存放：
    # swing 點要看未來 10 日才挑得出來，混進主評估欄就是前視。
    step = max(1, int(struct_every))
    causal_struct_mask = (work["g_pos"] % step == 0) & work["real_high"].notna()
    need_struct = work[causal_struct_mask | ((work["is_swing_low"] | work["is_swing_high"]) & work["fwd_ret"].notna())]
    st_top, st_bot = _struct_at_points(work, need_struct)
    work["swing_struct_top"] = st_top.reindex(work.index)
    work["swing_struct_bottom"] = st_bot.reindex(work.index)
    work["struct_top"] = work["swing_struct_top"].where(causal_struct_mask)
    work["struct_bottom"] = work["swing_struct_bottom"].where(causal_struct_mask)
    # 冷卻期以「傳入的列」計數：先篩成等距列，20 個交易日＝20/step 列（不整除就進位）
    cd_struct = -(-cooldown // step)

    def _grid(frame):
        return frame[frame["g_pos"] % step == 0]

    splits = split_time_periods(work, split=split, holdout=holdout, date_col="Date")
    active_keys = ["train", "select"] + (["holdout"] if eval_holdout else [])
    tr = splits["train"]
    tr_g = _grid(tr)
    thrs = {
        "vp_bottom": causal_cooldown_lift(tr, "vp_bottom", tr["real_low"], True, cooldown=cooldown, min_triggers=min_triggers)["threshold"],
        "struct_bottom": causal_cooldown_lift(tr_g, "struct_bottom", tr_g["real_low"], True, cooldown=cd_struct, min_triggers=min_triggers)["threshold"],
        "vp_top": causal_cooldown_lift(tr, "vp_top", tr["real_high"], True, cooldown=cooldown, min_triggers=min_triggers)["threshold"],
        "struct_top": causal_cooldown_lift(tr_g, "struct_top", tr_g["real_high"], True, cooldown=cd_struct, min_triggers=min_triggers)["threshold"],
    }
    res = {"data": work, "splits": splits, "causal": {}, "swing_diag": {}}
    for key in active_keys:
        sub = splits[key]
        lifts_lo, lifts_hi = {}, {}
        sub_g = _grid(sub)
        for col, cd, s in (("vp_bottom", cooldown, sub), ("struct_bottom", cd_struct, sub_g)):
            t_val = thrs[col]
            lifts_lo[col] = (causal_cooldown_lift(s, col, s["real_low"], True, threshold=t_val, cooldown=cd, min_triggers=min_triggers)
                             if t_val is not None else {"lift": None, "n_trig": 0, "threshold": None})
        for col, cd, s in (("vp_top", cooldown, sub), ("struct_top", cd_struct, sub_g)):
            t_val = thrs[col]
            lifts_hi[col] = (causal_cooldown_lift(s, col, s["real_high"], True, threshold=t_val, cooldown=cd, min_triggers=min_triggers)
                             if t_val is not None else {"lift": None, "n_trig": 0, "threshold": None})
        res["causal"][key] = {
            "vp_bottom": {"auc": auc(sub["vp_bottom"], sub["real_low"], True), "lift": lifts_lo["vp_bottom"]},
            "struct_bottom": {"auc": auc(sub["struct_bottom"], sub["real_low"], True), "lift": lifts_lo["struct_bottom"]},
            "vp_top": {"auc": auc(sub["vp_top"], sub["real_high"], True), "lift": lifts_hi["vp_top"]},
            "struct_top": {"auc": auc(sub["struct_top"], sub["real_high"], True), "lift": lifts_hi["struct_top"]},
            "lifts_low": lifts_lo,
            "lifts_high": lifts_hi,
        }
        sub_lo = sub[sub["is_swing_low"] & sub["real_low"].notna()]
        sub_hi = sub[sub["is_swing_high"] & sub["real_high"].notna()]
        res["swing_diag"][key] = {
            "vp_bottom": auc(sub_lo["vp_bottom"], sub_lo["real_low"], True),
            "struct_bottom": auc(sub_lo["swing_struct_bottom"], sub_lo["real_low"], True),
            "vp_top": auc(sub_hi["vp_top"], sub_hi["real_high"], True),
            "struct_top": auc(sub_hi["swing_struct_top"], sub_hi["real_high"], True),
        }
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--min-date", default="2016-01-01")
    ap.add_argument("--db", default=_CLIMBER_DB)
    ap.add_argument("--max-stocks", type=int, default=0, help="0=全部；除錯可限檔數")
    ap.add_argument("--split", default=_SPLIT)
    ap.add_argument("--holdout", default=_HOLDOUT)
    ap.add_argument("--eval-holdout", action="store_true", help="解封單次驗證集（定案前勿開）")
    ap.add_argument("--struct-every", type=int, default=5, help="structure 無前視等距決策抽樣間隔（交易日）")
    args = ap.parse_args()

    if not os.path.exists(args.db):
        print(f"找不到 climber DB：{args.db}"); sys.exit(1)

    import sqlite3
    print(f"[1] 讀 climber DB（min_date={args.min_date}）…")
    con = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True)
    try:
        df = pd.read_sql_query(
            "SELECT Date, Stock_ID, High, Low, Close, Adj_Close, Volume FROM daily_quotes "
            "WHERE Date >= ? AND Close IS NOT NULL ORDER BY Stock_ID, Date",
            con, params=[args.min_date])
    finally:
        con.close()
    if args.max_stocks:
        keep = df["Stock_ID"].drop_duplicates().head(args.max_stocks)
        df = df[df["Stock_ID"].isin(keep)]
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.sort_values(["Stock_ID", "Date"]).reset_index(drop=True)
    df["g_pos"] = df.groupby("Stock_ID", sort=False).cumcount()   # 檔內整數位置（供 structure 切窗）
    # 特徵用原始 OHLC（鏡像 production：watcher df 的 close/high/low 為未還原價）
    df["close"] = df["Close"].astype(float)
    df["high"] = df["High"].astype(float)
    df["low"] = df["Low"].astype(float)
    # 標籤/報酬用還原價（除息不造成假跳空）
    df["price"] = df["Adj_Close"].fillna(df["Close"]).astype(float)
    print(f"    {len(df):,} 列、{df['Stock_ID'].nunique()} 檔；計算無前視量價／結構分數與波動標準化標籤…")
    ev = evaluate_universal_df(
        df, split=args.split, holdout=args.holdout, eval_holdout=args.eval_holdout,
        struct_every=args.struct_every)
    splits = ev["splits"]
    labels = [
        ("train", f"IN-SAMPLE 訓練／篩選集（<{args.split}，去留裁決唯一依據）"),
        ("select", f"啟發／選模集（{args.split}~<{args.holdout}，已多輪選模，非未見 OOS）"),
    ]
    if args.eval_holdout:
        labels.append(("holdout", f"HOLD-OUT 未見單次驗證集（≥{args.holdout}）"))

    print("###### 通用新維主評估：無前視決策母體＋波動標準化門檻（去留以 IN-SAMPLE 為準）######\n")
    for key, p_label in labels:
        sub = splits[key]
        c_info = ev["causal"][key]
        lo_frame = sub.assign(real=sub["real_low"])
        hi_frame = sub.assign(real=sub["real_high"])
        _report(f"抄底主評估（無前視母體，≥+1σ）｜{p_label}", lo_frame, [
            ("vol_price 量價(抄底)", "vp_bottom", True),
            ("structure 結構(抄底)", "struct_bottom", True),
        ], lift_map=c_info["lifts_low"])
        _report(f"逃頂主評估（無前視母體，≤-1σ）｜{p_label}", hi_frame, [
            ("vol_price 量價(逃頂)", "vp_top", True),
            ("structure 結構(逃頂)", "struct_top", True),
        ], lift_map=c_info["lifts_high"])

        s_info = ev["swing_diag"][key]
        print(f"  [輔助診斷：去重 swing（含未來 {_W} 日窗，不作去留依據）｜{p_label}] "
              f"抄底 vp={s_info['vp_bottom'][0] if s_info['vp_bottom'][0] is not None else '—'} / "
              f"struct={s_info['struct_bottom'][0] if s_info['struct_bottom'][0] is not None else '—'}｜"
              f"逃頂 vp={s_info['vp_top'][0] if s_info['vp_top'][0] is not None else '—'} / "
              f"struct={s_info['struct_top'][0] if s_info['struct_top'][0] is not None else '—'}\n")

    # ── 附帶：tdcc 大戶抄底方向確認（用快取 panel，跳過慢 pctile）──
    if os.path.exists(_PANEL):
        print("###### 附帶：tdcc 大戶抄底維方向確認（快取 panel，無前視母體＋波動標準化門檻）######\n")
        p = pd.read_parquet(_PANEL)
        p = p[p["price"].notna()].copy()
        p["Date"] = pd.to_datetime(p["Date"])
        p = p.sort_values(["Stock_ID", "Date"]).reset_index(drop=True)
        p["real_low"], p["real_high"], _ = vol_event_labels(p, fwd_days=_FWD)
        p["label_end"] = label_end_dates(p, fwd_days=_FWD)
        warn_stale_panel(p)
        print("  集保 2023-09 起才有，train 扣標籤隔離只剩約一個月：這段不可作去留依據。")
        p_splits = split_time_periods(p, split=args.split, holdout=args.holdout, date_col="Date")
        tr_p = p_splits["train"]
        thr_maj = causal_cooldown_lift(tr_p, "major_pct", tr_p["real_low"], True)["threshold"]
        thr_ret = causal_cooldown_lift(tr_p, "retail_pct", tr_p["real_high"], True)["threshold"]
        for key, p_label in labels:
            pt = p_splits[key]
            lf_maj = (causal_cooldown_lift(pt, "major_pct", pt["real_low"], True, threshold=thr_maj)
                      if thr_maj is not None else {})
            lf_ret = (causal_cooldown_lift(pt, "retail_pct", pt["real_high"], True, threshold=thr_ret)
                      if thr_ret is not None else {})
            _report(f"抄底：大戶 major_pct 高→真底?｜{p_label}", pt.assign(real=pt["real_low"]), [
                ("大戶 major_pct(抄底)", "major_pct", True),
            ], lift_map={"major_pct": lf_maj})
            _report(f"逃頂：散戶 retail_pct 高→真頂?｜{p_label}", pt.assign(real=pt["real_high"]), [
                ("散戶 retail_pct(逃頂)", "retail_pct", True),
            ], lift_map={"retail_pct": lf_ret})
    else:
        print(f"（無快取 panel {_PANEL}，略過 tdcc 確認；可先跑 tw_calib_extract.py）")

    if not args.eval_holdout:
        print(f"🔒 hold-out（≥{args.holdout}，{len(splits['holdout']):,} 列）預設封存不印；定案後加 --eval-holdout 單次驗證。")

    print("判讀：AUC≥0.55 轉正式權重（按比例重分配）；0.48–0.55 標弱維給低權；<0.48 方向反→移除或反向。")
    print(_SURVIVOR_NOTE_TW)


if __name__ == "__main__":
    main()
