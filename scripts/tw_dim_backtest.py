"""
scripts/tw_dim_backtest.py  ·  台股維度校準 — S2 判別力分析（閘門）

讀 S1 panel，量化每個台股維度對「其後 60 日報酬」的判別力（AUC），決定 S3 改不改閾值。

正負樣本（簡化版，非 swing-only）：
  抄底視角：正樣本 = fwd_ret ≥ +18%（其後大漲＝好進場點）；測各維能否分辨。
  逃頂視角：正樣本 = fwd_ret ≤ -18%（其後大跌）；測各維能否分辨。
  ⚠️ 這是「每日報酬二分」近似，非加密版的 swing 高/低點標註——會把上升趨勢中的每天都算正樣本，
     較寬鬆。作為**第一輪判別力篩**夠用（看哪些維有號、哪些是雜訊）；S3 僅在訊號明確時才動。

AUC（Mann-Whitney U / n1n2）：0.5=無判別力；>0.55 偏有訊號；維度方向已對齊（高分→該情境）。
時序三段切分（2026-12-30 口徑修正，尚未重跑）：
  - in-sample 訓練／篩選集（<2024-01-01）：維度與分位篩選唯一依據，防過擬合。
  - 啟發／選模集（2024-01-01 ~ <2027-01-01）：舊版曾多輪用於選模，依 CONSTITUTION 第 9、23 條改標，非未見 OOS。
  - 未見單次驗證集 hold-out（≥2027-01-01）：預設封存，定案後加 --eval-holdout 單次驗證。
PE/PB 另測「個股自身分位」(per-stock expanding rank) vs 絕對值，比較 in-sample AUC（決策2 由資料決定）。
"""
import os
import sys
import argparse

import numpy as np
import pandas as pd
from scipy.stats import mannwhitneyu

_PANEL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "tw_calib_panel.parquet")
_SPLIT = "2024-01-01"
_HOLDOUT = "2027-01-01"   # 2024~2026 已於多輪選模耗用，劃 ≥2027-01-01 為全新未見單次驗證集
_REV = 0.18   # 舊版固定反向 18%（保留常數供相容，新評估改用波動率標準化門檻）
_FWD_DAYS = 60
_VOL_WIN = 60
_VOL_MINP = 20
_VOL_K = 1.0
_COOLDOWN = 20
_SURVIVOR_NOTE_TW = (
    "* 生還者偏差註記：climber DB 僅 join 現存 stock_list（缺已下市股），"
    "抄底反彈率偏高估、假底與崩盤風險偏低估，引用 AUC／Lift／報酬須附 * 號（CONSTITUTION 第 12 條）。"
)


def label_end_dates(
    df: pd.DataFrame,
    group_col: str = "Stock_ID",
    fwd_days: int = _FWD_DAYS,
    date_col: str | None = "Date",
) -> pd.Series:
    """每列的前瞻報酬用到哪一天（同檔往後第 fwd_days 列的日期）；要在抽樣、篩列之前算。"""
    ts = pd.Series(pd.to_datetime(df[date_col] if date_col is not None else df.index).to_numpy())
    end = ts.groupby(df[group_col].to_numpy(), sort=False).shift(-fwd_days)
    return pd.Series(end.to_numpy(), index=df.index)


def warn_stale_panel(df: pd.DataFrame) -> bool:
    """2026-12-30 前抽的面板，集保是資料日當天就看得到（實際約晚 7 天）；沒有版本欄就提醒重抽。"""
    stale = "tdcc_lag_days" not in df.columns
    if stale:
        print("⚠ 面板是舊版：集保未扣 7 天公布延遲，集保相關數字偏樂觀，請先重跑對應的 *_extract.py。")
    return stale


def split_time_periods(
    df: pd.DataFrame,
    split: str = _SPLIT,
    holdout: str = _HOLDOUT,
    date_col: str | None = "Date",
    end_col: str | None = "label_end",
) -> dict:
    """依時序切成三段互不重疊區間：train（in-sample 選模）∕ select（啟發／選模集）∕ holdout（未見單次驗證）。

    train、select 另外剔除「標籤用到下一段價格」的列（end_col ≥ 段尾），否則段尾約 60 個交易日的
    正負樣本是由下一段的價格決定的。沒有前瞻標籤的資料才傳 end_col=None。"""
    t_split = pd.Timestamp(split)
    t_hold = pd.Timestamp(holdout)
    if t_hold <= t_split:
        raise ValueError(f"holdout ({holdout}) 必須晚於 split ({split})，避免驗證集與選模集重疊")
    ts = pd.to_datetime(df[date_col]) if date_col is not None else pd.to_datetime(df.index)
    if date_col is None:
        m_train = ts < t_split
        m_sel = (ts >= t_split) & (ts < t_hold)
        m_hold = ts >= t_hold
    else:
        m_train = (ts < t_split).to_numpy()
        m_sel = ((ts >= t_split) & (ts < t_hold)).to_numpy()
        m_hold = (ts >= t_hold).to_numpy()
    if end_col is not None:
        if end_col not in df.columns:   # 不代算：這裡分不出傳進來的是不是已抽樣，抽樣後才算會錯
            raise KeyError(f"缺 {end_col} 欄：請在抽樣、篩列之前先用 label_end_dates 算好")
        end = pd.to_datetime(df[end_col])
        m_train = m_train & ~(end >= t_split).to_numpy()
        m_sel = m_sel & ~(end >= t_hold).to_numpy()
    return {
        "train": df[m_train],
        "select": df[m_sel],
        "holdout": df[m_hold],
    }


def auc(values: pd.Series, target: pd.Series, higher_means_positive: bool) -> tuple:
    """維度值對二元 target 的 AUC。higher_means_positive=該維高分是否對應正樣本。"""
    m = values.notna() & target.notna()
    v, y = values[m], target[m].astype(bool)
    n1, n0 = int(y.sum()), int((~y).sum())
    if n1 < 30 or n0 < 30:
        return None, n1, n0
    pos, neg = v[y], v[~y]
    # U：pos 值傾向大於 neg 的程度；方向不對則 1-AUC
    U = mannwhitneyu(pos, neg, alternative="two-sided").statistic
    a = U / (n1 * n0)
    if not higher_means_positive:
        a = 1 - a
    return a, n1, n0


def per_stock_pctile(df: pd.DataFrame, col: str) -> pd.Series:
    """個股自身 expanding 分位（只用當下及之前資料，無 look-ahead）。

    當天缺值 → 分位也是缺值；比較母體只算有值的日子。舊版拿 NaN 去比大小一律 False，
    沒有 PE 的日子（虧損股）會得到分位 0＝「史上最便宜」。分位＝有值的日子中 ≤ 當日值的比例；從沒缺值的股票，結果與舊版相同。"""
    return df.groupby("Stock_ID", sort=False)[col].transform(
        lambda s: s.expanding(min_periods=60).rank(method="max", pct=True).where(s.notna()))


def vol_event_labels(
    df: pd.DataFrame,
    fwd_col: str = "fwd_ret",
    price_col: str = "price",
    group_col: str | None = "Stock_ID",
    fwd_days: int = _FWD_DAYS,
    vol_win: int = _VOL_WIN,
    min_periods: int = _VOL_MINP,
    k: float = _VOL_K,
) -> tuple:
    """以當日及之前（無前視）日報酬波動率標準化事件門檻：thr = k * σ_t * √fwd_days。
    回傳 (real_low, real_high, thr)；缺前瞻報酬或波動率未暖機／為 0 之列回傳 NaN，不灌入負樣本。"""
    n = len(df)
    low_arr = np.full(n, np.nan, dtype=float)
    high_arr = np.full(n, np.nan, dtype=float)
    thr_arr = np.full(n, np.nan, dtype=float)
    if n == 0:
        return (
            pd.Series(low_arr, index=df.index),
            pd.Series(high_arr, index=df.index),
            pd.Series(thr_arr, index=df.index),
        )
    scale = float(k) * float(np.sqrt(fwd_days))
    sigma_arr = np.full(n, np.nan, dtype=float)
    p_vals = df[price_col].to_numpy(dtype=float)
    # 先剔除無收盤價的停牌／非交易列再算日報酬與滾動波動率；無停牌列的股票結果完全不變
    has_close = (df["Close"].notna().to_numpy() if "Close" in df.columns
                 else df["close"].notna().to_numpy() if "close" in df.columns
                 else np.ones(n, dtype=bool))
    ok_all = np.isfinite(p_vals) & has_close
    if group_col is not None and group_col in df.columns:
        for idxs in df.groupby(group_col, sort=False).indices.values():
            valid_idxs = idxs[ok_all[idxs]]
            if len(valid_idxs) == 0:
                continue
            s = pd.Series(p_vals[valid_idxs], dtype=float)
            ret1 = s.pct_change(fill_method=None)
            sigma_arr[valid_idxs] = ret1.rolling(vol_win, min_periods=min_periods).std().to_numpy()
    else:
        valid_idxs = np.flatnonzero(ok_all)
        if len(valid_idxs) > 0:
            s = pd.Series(p_vals[valid_idxs], dtype=float)
            ret1 = s.pct_change(fill_method=None)
            sigma_arr[valid_idxs] = ret1.rolling(vol_win, min_periods=min_periods).std().to_numpy()

    fin = np.flatnonzero(np.isfinite(sigma_arr))
    pos_idx = fin[sigma_arr[fin] > 0]
    thr_arr[pos_idx] = sigma_arr[pos_idx] * scale

    fwd_arr = df[fwd_col].to_numpy(dtype=float)
    valid = np.isfinite(fwd_arr) & np.isfinite(thr_arr)
    low_arr[valid] = (fwd_arr[valid] >= thr_arr[valid]).astype(float)
    high_arr[valid] = (fwd_arr[valid] <= -thr_arr[valid]).astype(float)
    return (
        pd.Series(low_arr, index=df.index),
        pd.Series(high_arr, index=df.index),
        pd.Series(thr_arr, index=df.index),
    )


def _swing_1d_arrays(arr: np.ndarray, w: int) -> tuple:
    s = pd.Series(arr, dtype=float)
    prev_max = s.shift(1).rolling(w, min_periods=1).max()
    prev_min = s.shift(1).rolling(w, min_periods=1).min()
    rev = s.iloc[::-1]
    next_max = rev.shift(1).rolling(w, min_periods=1).max().iloc[::-1]
    next_min = rev.shift(1).rolling(w, min_periods=1).min().iloc[::-1]
    cnt = s.rolling(2 * w + 1, center=True, min_periods=w + 1).count()
    ok = cnt.notna() & prev_max.notna() & next_max.notna()
    is_low = (ok & (s < prev_min) & (s <= next_min) & (s < next_max)).to_numpy(dtype=bool)
    is_high = (ok & (s > prev_max) & (s >= next_max) & (s > next_min)).to_numpy(dtype=bool)
    return is_low, is_high


def detect_swings_dedup(
    df: pd.DataFrame,
    price_col: str = "price",
    group_col: str | None = "Stock_ID",
    w: int = 10,
) -> tuple:
    """輔助診斷用 swing 轉折偵測（含未來 w 日視窗，僅供診斷、不可用於選模）：
    排除平盤／停牌同價列（不可同日既低又高）與同一波段平頂／平底重複點。"""
    n = len(df)
    low_arr = np.zeros(n, dtype=bool)
    high_arr = np.zeros(n, dtype=bool)
    if n == 0:
        return pd.Series(low_arr, index=df.index), pd.Series(high_arr, index=df.index)
    p_arr = df[price_col].to_numpy(dtype=float)
    if group_col is not None and group_col in df.columns:
        for idxs in df.groupby(group_col, sort=False).indices.values():
            lo, hi = _swing_1d_arrays(p_arr[idxs], w)
            low_arr[idxs] = lo
            high_arr[idxs] = hi
    else:
        lo, hi = _swing_1d_arrays(p_arr, w)
        low_arr[:] = lo
        high_arr[:] = hi
    return pd.Series(low_arr, index=df.index), pd.Series(high_arr, index=df.index)


def causal_cooldown_lift(
    df: pd.DataFrame,
    col: str,
    target: pd.Series,
    higher_means_positive: bool,
    *,
    train_mask: pd.Series | np.ndarray | None = None,
    quantile: float = 0.80,
    threshold: float | None = None,
    cooldown: int = _COOLDOWN,
    group_col: str | None = "Stock_ID",
    min_triggers: int = 10,
) -> dict:
    """無前視決策母體（訊號跨過門檻之所有交易日＋個股因果冷卻期）事件命中率對基準率之 Lift。
    門檻僅由訓練集或顯式 threshold 決定，冷卻期只往後抑制，不偷看未來價格。"""
    empty = {"lift": None, "hit_rate": None, "base_rate": None, "n_trig": 0, "n_base": 0, "threshold": None}
    if col not in df.columns or len(df) == 0:
        return empty
    vals = df[col].astype(float)
    if threshold is not None:
        thr = float(threshold)
    else:
        if train_mask is not None:
            ref = vals.iloc[np.flatnonzero(np.asarray(train_mask, dtype=bool))].dropna()
        else:
            ref = vals.dropna()
        if ref.empty:
            return empty
        if higher_means_positive:
            thr = float(ref.quantile(quantile))
            rmin = float(ref.min())
            if thr <= rmin and (ref > rmin).any():
                thr = float(ref[ref > rmin].min())
        else:
            thr = float(ref.quantile(1.0 - quantile))
            rmax = float(ref.max())
            if thr >= rmax and (ref < rmax).any():
                thr = float(ref[ref < rmax].max())

    v_arr = vals.to_numpy(dtype=float)
    y_arr = target.to_numpy(dtype=float)
    valid_m = np.isfinite(v_arr) & np.isfinite(y_arr)
    n_base = int(valid_m.sum())
    if n_base == 0:
        return {**empty, "threshold": thr}
    base_rate = float((y_arr[valid_m] > 0.5).mean())

    fin_v = np.flatnonzero(np.isfinite(v_arr))
    fire_arr = np.zeros(len(df), dtype=bool)
    if higher_means_positive:
        fire_arr[fin_v] = v_arr[fin_v] >= thr
    else:
        fire_arr[fin_v] = v_arr[fin_v] <= thr

    kept_arr = np.zeros(len(df), dtype=bool)
    cd = max(1, int(cooldown))
    if group_col is not None and group_col in df.columns:
        for idxs in df.groupby(group_col, sort=False).indices.values():
            last_off = -cd - 1
            for off, pos in enumerate(idxs):
                if fire_arr[pos] and (off - last_off >= cd):
                    kept_arr[pos] = True
                    last_off = off
    else:
        last_off = -cd - 1
        for off in range(len(df)):
            if fire_arr[off] and (off - last_off >= cd):
                kept_arr[off] = True
                last_off = off

    trig_m = kept_arr & np.isfinite(y_arr)
    n_trig = int(trig_m.sum())
    hit_rate = float((y_arr[trig_m] > 0.5).mean()) if n_trig > 0 else None
    lift = (hit_rate / base_rate) if (n_trig >= min_triggers and base_rate > 0 and hit_rate is not None) else None
    return {
        "lift": lift,
        "hit_rate": hit_rate,
        "base_rate": base_rate,
        "n_trig": n_trig,
        "n_base": n_base,
        "threshold": thr,
    }


def evaluate_dim_splits(
    df: pd.DataFrame,
    dims: list,
    target_col: str,
    dir_idx: int,
    *,
    split: str = _SPLIT,
    holdout: str = _HOLDOUT,
    eval_holdout: bool = False,
) -> dict:
    """回傳各時序區間的單維 AUC：預設僅算 train（選模依據）與 select（啟發／選模集），holdout 預設封存。"""
    splits = split_time_periods(df, split=split, holdout=holdout, date_col="Date")
    active_keys = ["train", "select"] + (["holdout"] if eval_holdout else [])
    out = {"splits": splits, "metrics": {}}
    for key in active_keys:
        sub = splits[key]
        res_k = {}
        for name, col, low_dir, high_dir in dims:
            if col not in sub.columns:
                continue
            hmp = low_dir if dir_idx == 2 else high_dir
            res_k[col] = auc(sub[col], sub[target_col], hmp)
        out["metrics"][key] = res_k
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--split", default=_SPLIT)
    ap.add_argument("--holdout", default=_HOLDOUT)
    ap.add_argument("--eval-holdout", action="store_true", help="解封單次驗證集（定案前勿開）")
    args = ap.parse_args()

    if not os.path.exists(_PANEL):
        print(f"[S2] 找不到 panel，先跑 tw_calib_extract.py：{_PANEL}"); sys.exit(1)
    df = pd.read_parquet(_PANEL)
    df = df[df["price"].notna()].copy()
    df["Date"] = pd.to_datetime(df["Date"])
    df = df.sort_values(["Stock_ID", "Date"])

    # 波動率標準化事件 target（無前視日報酬波動率 σ_60 * √60，消除固定 ±18% 高低波股混淆）
    df["t_low"], df["t_high"], _ = vol_event_labels(df)
    df["label_end"] = label_end_dates(df)
    warn_stale_panel(df)

    # PE/PB 個股分位（決策2 比較用；expanding 較慢，僅對非空列算）
    print("[S2] 計算 PE/PB 個股 expanding 分位…")
    df["PE_pctile"] = per_stock_pctile(df, "PE")
    df["PB_pctile"] = per_stock_pctile(df, "PB")

    splits = split_time_periods(df, split=args.split, holdout=args.holdout, date_col="Date")
    train, select, holdout = splits["train"], splits["select"], splits["holdout"]
    print(f"[S2] train（in-sample 選模集 <{args.split}）{len(train):,} 列｜"
          f"select（啟發／選模集 {args.split}~<{args.holdout}，非未見 OOS）{len(select):,} 列｜"
          f"holdout（未見驗證集 ≥{args.holdout}）{len(holdout):,} 列\n")

    # (維度, 欄位, 抄底高分=便宜?方向, 逃頂高分=貴?方向)
    #   higher_means_positive：抄底時「該維高分對應其後大漲」、逃頂時「對應其後大跌」
    #   PE/PB 低=便宜→抄底（故 higher_means_positive_low=False，即低值→正）；高=貴→逃頂（True）
    dims = [
        ("估值 PE(絕對)",   "PE",         False, True),
        ("估值 PB(絕對)",   "PB",         False, True),
        ("估值 PE(分位)",   "PE_pctile",  False, True),
        ("估值 PB(分位)",   "PB_pctile",  False, True),
        ("槓桿 融資變化%",  "fin_chg_pct", False, True),   # 融資暴減→抄底；暴增→逃頂
        ("法人 買賣超/量",  "inst_ratio",  True,  False),  # 買超(+)→抄底；賣超(-)→逃頂
        ("大戶 major_pct",  "major_pct",   True,  False),  # 大戶高→吸籌(抄底)；散戶高→逃頂(另測)
        ("散戶 retail_pct", "retail_pct",  False, True),
    ]

    period_frames = [
        (f"IN-SAMPLE 訓練／篩選集（<{args.split}，維度選拔依據）", train),
        (f"啟發／選模集（{args.split}~<{args.holdout}，已多輪選模，非未見 OOS）", select),
    ]
    if args.eval_holdout:
        period_frames.append((f"HOLD-OUT 未見單次驗證集（≥{args.holdout}）", holdout))

    def report(title, target_col, dir_idx):
        for p_label, frame in period_frames:
            print(f"══ {title}｜{p_label} ══")
            print(f"  {'維度':<16}{'AUC*':>7}{'正樣本':>9}{'負樣本':>9}  判讀")
            for name, col, low_dir, high_dir in dims:
                hmp = low_dir if dir_idx == 2 else high_dir
                a, n1, n0 = auc(frame[col], frame[target_col], hmp)
                if a is None:
                    print(f"  {name:<16}{'—':>7}{n1:>9}{n0:>9}  樣本不足"); continue
                verdict = "🟢 有訊號" if a >= 0.55 else ("🟡 弱" if a >= 0.52 else "⚪ 近雜訊")
                print(f"  {name:<16}{a:>7.3f}{n1:>9,}{n0:>9,}  {verdict}")
            print()

    report("抄底：其後60日 ≥ +1σ 波動標準化門檻", "t_low", 2)
    report("逃頂：其後60日 ≤ -1σ 波動標準化門檻", "t_high", 3)
    if not args.eval_holdout:
        print(f"🔒 hold-out（≥{args.holdout}，{len(holdout):,} 列）預設封存不印；定案後加 --eval-holdout 單次驗證。")

    # TDCC 樣本警示
    tdcc_tr = train["major_pct"].notna().sum()
    tdcc_sel = select["major_pct"].notna().sum()
    print(f"⚠ TDCC（major_pct）2023-09 起：train 非空 {tdcc_tr:,} 列、啟發／選模集非空 {tdcc_sel:,} 列——train 扣掉標籤隔離只剩約一個月，"
          "集保維的 in-sample 結果不可作去留依據。")
    print("註：正樣本為「每日報酬二分」近似（非 swing-only），偏寬鬆；維度選拔一律看 IN-SAMPLE（<2024），"
          "S3 僅對明確>0.55 的維調整。")
    print(_SURVIVOR_NOTE_TW)


if __name__ == "__main__":
    main()
