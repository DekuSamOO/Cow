"""
scripts/us_universal_backtest.py  ·  美股逃頂/抄底三維校準（無前視決策母體 AUC／Lift）

美股框架（core/relative_high_us / relative_low_us）目前**整支從未在美股資料上回測**，
權重 technical 50 / vol_price 30 / structure 20 全是專家經驗值。本腳本用與台股
tw_universal_backtest 同系列方法（2026-12-30 口徑修正，尚未重跑：改以 in-sample <2024 校準，
2024~2026 改標啟發／選模集，≥2027 為封存未見 hold-out），在一籃美股上跑 AUC，
決定三維權重是否要按實測重配。

美股無免費籌碼源 → 三維全部只吃 OHLCV：
  technical  = relative_high_tw._score_technical_high / relative_low_tw._score_technical_low
               （需 RSI_14 + MACD → core.indicators.calculate_technical_indicators）
  vol_price  = relative_universal.score_volume_price_top/bottom
  structure  = relative_universal.score_structure_top/bottom

⚠️ 資料源 = Yahoo v8 chart（service.ohlc_universal.fetch_ohlc）——**公司網路 Yahoo 被 429 擋，
   需在家/雲端網路跑**。每檔間 sleep 避免限流。
用法：python scripts/us_universal_backtest.py [--tickers AAPL,MSFT,...] [--rng 10y] [--sleep 1.5]
"""
import os
import sys
import time
import argparse

import pandas as pd

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, _ROOT)
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from service.ohlc_universal import fetch_ohlc, classify_symbol, _session, _YF_CHART  # noqa: E402
from core.indicators import calculate_technical_indicators          # noqa: E402
from core.relative_high_tw import _score_technical_high             # noqa: E402
from core.relative_low_tw import _score_technical_low               # noqa: E402
from core.relative_universal import (score_volume_price_top, score_volume_price_bottom,  # noqa: E402
                                     score_structure_top, score_structure_bottom)
from tw_dim_backtest import (  # noqa: E402
    auc, split_time_periods, vol_event_labels, detect_swings_dedup,
    causal_cooldown_lift, label_end_dates, _HOLDOUT, _COOLDOWN,
)

_SPLIT = "2024-01-01"
_REV = 0.18
_W = 10
_FWD = 60
_STRUCT_WIN = 140

# 預設一籃流動性高、跨產業的美股（可用 --tickers 覆蓋）。校準用途，非投資建議。
# ⚠️ 事後挑選現存大型股含生還者偏差（缺已下市／衰敗成分股），所有報表數字一律標 * 警語。
_DEFAULT = ("AAPL,MSFT,NVDA,AMZN,GOOGL,META,TSLA,AVGO,JPM,V,UNH,XOM,JNJ,WMT,PG,MA,HD,"
            "CVX,ABBV,KO,PEP,COST,MRK,BAC,CRM,NFLX,AMD,INTC,DIS,CSCO,ORCL,QCOM,TXN,"
            "BA,CAT,GE,NKE,PFE,T,VZ,C,GS,MS,GM,F,PYPL,SBUX,MCD,IBM,GILD")
_SURVIVOR_NOTE_US = (
    "* 生還者偏差註記：預設 50 檔美股為事後挑選之現存大型贏家（非歷史 PiT 成分股，缺已下市／衰敗股，"
    "真頂率偏低），引用 AUC／Lift 須附 * 號（CONSTITUTION 第 12 條）。"
)
_ORIG_FETCH_OHLC = fetch_ohlc


def _parse_yahoo_chart(res: dict) -> pd.DataFrame:
    """解析 Yahoo v8 chart 單一 result：保留原始 OHLCV 供特徵計算，並抽取還原股息價 adj_close 算前瞻報酬。"""
    q = res["indicators"]["quote"][0]
    adj_blocks = res["indicators"].get("adjclose") or [{}]
    adj_list = adj_blocks[0].get("adjclose") if adj_blocks else None
    data = {
        "open": q["open"], "high": q["high"], "low": q["low"],
        "close": q["close"], "volume": q["volume"],
    }
    if adj_list is not None:
        data["adj_close"] = adj_list
    df = pd.DataFrame(data, index=pd.to_datetime(res["timestamp"], unit="s"))
    df = df[df["close"].notna()].copy()
    df.loc[df["volume"] <= 0, "volume"] = float("nan")
    if "adj_close" in df.columns:
        df["adj_close"] = pd.to_numeric(df["adj_close"], errors="coerce").fillna(df["close"].astype(float))
    else:
        df["adj_close"] = df["close"].astype(float)
    df.index = df.index.tz_localize(None)
    if df.empty:
        raise RuntimeError("無有效日線")
    return df


def _fetch_ohlc_adj(ticker: str, rng: str) -> pd.DataFrame:
    """抓 Yahoo v8 chart 日線並保留 adj_close；若測試端 monkeypatch fetch_ohlc 則呼叫替身。"""
    if fetch_ohlc is not _ORIG_FETCH_OHLC:
        return fetch_ohlc(ticker, rng=rng)
    yahoo_sym = classify_symbol(ticker)["yahoo"]
    r = _session().get(_YF_CHART + yahoo_sym, params={"range": rng, "interval": "1d"}, timeout=20)
    r.raise_for_status()
    result = r.json()["chart"]["result"]
    if not result:
        raise RuntimeError(f"無資料：{yahoo_sym}")
    return _parse_yahoo_chart(result[0])


def _build_us_features(
    df: pd.DataFrame,
    ticker: str = "",
    *,
    fwd_days: int = _FWD,
    vol_win: int = 60,
    vol_minp: int = 20,
    vol_k: float = 1.0,
    swing_w: int = _W,
) -> pd.DataFrame:
    """特徵用未還原 OHLC（對齊生產端），標籤／前瞻報酬改用還原股息價 adj_close（避免除息假下跌失真）。"""
    raw_adj = None
    for col in ("adj_close", "adjclose", "Adj_Close"):
        if col in df.columns:
            raw_adj = pd.to_numeric(df[col], errors="coerce")
            break
    out = calculate_technical_indicators(df.copy(), backtest_mode=True)
    if raw_adj is not None:
        out["adj_close"] = raw_adj.reindex(out.index)
        out["price"] = out["adj_close"].fillna(out["close"]).astype(float)
    else:
        out["price"] = out["close"].astype(float)
    out["fwd_ret"] = out["price"].shift(-fwd_days) / out["price"] - 1
    out["real_low"], out["real_high"], out["vol_thr"] = vol_event_labels(
        out, group_col=None, fwd_days=fwd_days, vol_win=vol_win, min_periods=vol_minp, k=vol_k)
    out["is_swing_low"], out["is_swing_high"] = detect_swings_dedup(
        out, group_col=None, w=swing_w)
    out["g_pos"] = range(len(out))
    out["ticker"] = ticker
    out["label_end"] = label_end_dates(out, group_col="ticker", fwd_days=fwd_days, date_col=None)
    return out


def _prep(ticker: str, rng: str) -> pd.DataFrame:
    """抓一檔美股日線 + 指標，回傳含還原價前瞻報酬、波動標準化標籤與去重 swing 輔助旗標的 df。"""
    df = _fetch_ohlc_adj(ticker, rng=rng)
    return _build_us_features(df, ticker=ticker)


def _scores_at(df: pd.DataFrame, rows: pd.DataFrame, side: str):
    """對 swing 點逐點算三維分數（吃近 _STRUCT_WIN 列的 trailing 窗）。side='low'/'high'。"""
    out = {"technical": {}, "vol_price": {}, "structure": {}}
    arr = df.reset_index(drop=True)
    pos_map = {ix: i for i, ix in enumerate(df.index)}
    for ix in rows.index:
        pos = pos_map[ix]
        win = arr.iloc[max(0, pos - _STRUCT_WIN):pos + 1]
        row = win.iloc[-1]
        if side == "low":
            out["technical"][ix] = _score_technical_low(row, win)["score"]
            out["vol_price"][ix] = score_volume_price_bottom(win)["score"]
            out["structure"][ix] = score_structure_bottom(win)["score"]
        else:
            out["technical"][ix] = _score_technical_high(row, win)["score"]
            out["vol_price"][ix] = score_volume_price_top(win)["score"]
            out["structure"][ix] = score_structure_top(win)["score"]
    return {k: pd.Series(v) for k, v in out.items()}


def _report(title, frame, lift_map=None):
    print(f"══ {title} ══")
    print(f"  {'維度':<18}{'AUC*':>7}{'冷卻Lift*':>9}{'真':>8}{'假':>8}  判讀")
    for name, col in (("technical 技術", "technical"), ("vol_price 量價", "vol_price"),
                      ("structure 結構", "structure")):
        a, n1, n0 = auc(frame[col], frame["real"], True)
        lf = (lift_map or {}).get(col, {})
        l_txt = "—" if not lf or lf.get("lift") is None else f"{lf['lift']:.2f}x"
        if a is None:
            print(f"  {name:<18}{'—':>7}{l_txt:>9}{n1:>8}{n0:>8}  樣本不足"); continue
        v = "🟢 有訊號(≥.55)" if a >= 0.55 else ("🟡 弱(≥.52)" if a >= 0.52 else
                                                ("⚪ 近雜訊" if a >= 0.48 else "🔴 方向反(<.48)"))
        print(f"  {name:<18}{a:>7.3f}{l_txt:>9}{n1:>8,}{n0:>8,}  {v}")
    print()


def evaluate_us_df(
    alldf: pd.DataFrame,
    *,
    split: str = _SPLIT,
    holdout: str = _HOLDOUT,
    eval_holdout: bool = False,
    sample_every: int = 1,
    cooldown: int = _COOLDOWN,
    min_triggers: int = 10,
) -> dict:
    """離線可測入口：在無前視因果決策母體（g_pos % sample_every == 0）與波動標準化門檻下評估美股三維。"""
    step = max(1, int(sample_every))

    def _fill(rows, side):
        if rows.empty:
            out = rows.copy()
            for k in ("technical", "vol_price", "structure"):
                out[k] = pd.Series(dtype=float)
            return out
        blocks = []
        for tk, sub_rows in rows.groupby("ticker", sort=False):
            dsub = alldf[alldf["ticker"] == tk]
            sc = _scores_at(dsub, sub_rows, side)
            block = sub_rows.copy()
            for k in ("technical", "vol_price", "structure"):
                block[k] = sc[k].to_numpy()
            blocks.append(block)
        return pd.concat(blocks)

    causal_base = alldf[(alldf["g_pos"] % step == 0) & alldf["real_high"].notna()].copy()
    causal_low = _fill(causal_base, "low")
    causal_low["real"] = causal_low["real_low"]
    causal_high = _fill(causal_base, "high")
    causal_high["real"] = causal_high["real_high"]

    sp_low = split_time_periods(causal_low, split=split, holdout=holdout, date_col=None)
    sp_high = split_time_periods(causal_high, split=split, holdout=holdout, date_col=None)
    active_keys = ["train", "select"] + (["holdout"] if eval_holdout else [])
    cd_eff = -(-cooldown // step)

    thrs_lo, thrs_hi = {}, {}
    for col in ("technical", "vol_price", "structure"):
        thrs_lo[col] = causal_cooldown_lift(
            sp_low["train"], col, sp_low["train"]["real"], True,
            cooldown=cd_eff, group_col="ticker", min_triggers=min_triggers)["threshold"]
        thrs_hi[col] = causal_cooldown_lift(
            sp_high["train"], col, sp_high["train"]["real"], True,
            cooldown=cd_eff, group_col="ticker", min_triggers=min_triggers)["threshold"]

    res = {"splits_low": sp_low, "splits_high": sp_high, "causal": {}}
    for key in active_keys:
        sub_lo, sub_hi = sp_low[key], sp_high[key]
        l_lo, l_hi = {}, {}
        for col in ("technical", "vol_price", "structure"):
            tl, th = thrs_lo[col], thrs_hi[col]
            l_lo[col] = (causal_cooldown_lift(
                sub_lo, col, sub_lo["real"], True, threshold=tl,
                cooldown=cd_eff, group_col="ticker", min_triggers=min_triggers)
                if tl is not None else {"lift": None, "n_trig": 0, "threshold": None})
            l_hi[col] = (causal_cooldown_lift(
                sub_hi, col, sub_hi["real"], True, threshold=th,
                cooldown=cd_eff, group_col="ticker", min_triggers=min_triggers)
                if th is not None else {"lift": None, "n_trig": 0, "threshold": None})
        res["causal"][key] = {"lifts_low": l_lo, "lifts_high": l_hi}
    return res


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--tickers", default=_DEFAULT)
    ap.add_argument("--rng", default="10y")
    ap.add_argument("--sleep", type=float, default=1.5, help="每檔間隔秒（避 Yahoo 429）")
    ap.add_argument("--split", default=_SPLIT)
    ap.add_argument("--holdout", default=_HOLDOUT)
    ap.add_argument("--eval-holdout", action="store_true", help="解封單次驗證集（定案前勿開）")
    ap.add_argument("--sample-every", type=int, default=5, help="無前視因果決策抽樣間隔（交易日）")
    args = ap.parse_args()

    tickers = [t.strip().upper() for t in args.tickers.split(",") if t.strip()]
    print(f"[1] 抓 {len(tickers)} 檔美股日線（rng={args.rng}，每檔 sleep {args.sleep}s）…")
    frames, fails = [], []
    for i, t in enumerate(tickers, 1):
        try:
            frames.append(_prep(t, args.rng))
            print(f"    [{i}/{len(tickers)}] {t} ✓")
        except Exception as e:
            fails.append(t); print(f"    [{i}/{len(tickers)}] {t} ✕ {e}")
        time.sleep(args.sleep)
    if not frames:
        print("全部抓取失敗（多半是公司網路 Yahoo 被擋）→ 換家用/雲端網路再跑。"); sys.exit(1)
    if fails:
        print(f"    失敗 {len(fails)} 檔：{','.join(fails)}")

    alldf = pd.concat(frames)
    ev = evaluate_us_df(
        alldf, split=args.split, holdout=args.holdout,
        eval_holdout=args.eval_holdout, sample_every=args.sample_every)
    labels = [
        ("train", f"IN-SAMPLE 訓練／篩選集（<{args.split}，配重校準唯一依據）"),
        ("select", f"啟發／選模集（{args.split}~<{args.holdout}，已多輪選模，非未見 OOS）"),
    ]
    if args.eval_holdout:
        labels.append(("holdout", f"HOLD-OUT 未見單次驗證集（≥{args.holdout}）"))

    print("###### 美股三維主評估：無前視因果決策母體＋波動標準化門檻（配重以 IN-SAMPLE 為準）######\n")
    print(f"（現行專家權重：technical 50 / vol_price 30 / structure 20）\n")
    for key, p_label in labels:
        sub_lo = ev["splits_low"][key]
        sub_hi = ev["splits_high"][key]
        c_info = ev["causal"][key]
        print(f"[2] {p_label}：無前視決策樣本 {len(sub_hi):,} 列（真底 {int((sub_lo['real'] > 0.5).sum()):,}｜"
              f"真頂 {int((sub_hi['real'] > 0.5).sum()):,}）\n")
        _report(f"抄底主評估（無前視母體，≥+1σ）｜{p_label}", sub_lo, lift_map=c_info["lifts_low"])
        _report(f"逃頂主評估（無前視母體，≤-1σ）｜{p_label}", sub_hi, lift_map=c_info["lifts_high"])
    if not args.eval_holdout:
        n_ho = len(ev["splits_high"]["holdout"])
        print(f"🔒 hold-out（≥{args.holdout}，{n_ho:,} 列）預設封存不印；定案後加 --eval-holdout 單次驗證。")
    print("判讀：以 IN-SAMPLE（<2024）無前視決策母體為準，AUC≥0.55 該維有效、可加權；<0.48 方向反→移除。")
    print(_SURVIVOR_NOTE_US)


if __name__ == "__main__":
    main()
