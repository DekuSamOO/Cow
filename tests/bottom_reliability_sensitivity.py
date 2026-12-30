"""
tests/bottom_reliability_sensitivity.py
BOTTOM_RELIABILITY 權重敏感度 — config.BOTTOM_RELIABILITY 的可靠度權重（主觀設定）
對 ensemble_low（強錨加權中位數）的影響有多大？

手動執行（非 pytest）：
  D:\\Users\\63191\\AppData\\Local\\anaconda3\\python.exe tests/bottom_reliability_sensitivity.py

方法（2026-12-30 口徑修正）：
  於歷史三輪熊底（2015-01-14 / 2018-12-15 / 2022-11-21）與最新快照多時點，帶入 PiT 真實歷史算力與鏈上錨，
  僅針對「實際進入 ensemble_low 的有效錨」（排除 miner_allin 與當期缺值錨）檢驗：
  (1) leave-one-out：逐一將有效錨權重設 0，觀察 ensemble_low 位移；
  (2) 非等比相對權重擾動：單錨倍增/減半（×0.5 / ×2.0 / ×3.0）、等權重/平方拉開/反轉排序、以及隨機種子 Dirichlet 相對擾動
     （取代舊版所有權重同乘常數的代數恆等變換）。
限制：2015／2018 兩個快照的四季論錨，倍數與天數出自之後才走完的週期，不是當時就知道的值，
      那兩個時點的位移只能看相對大小。
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import copy
import logging
import warnings
from datetime import datetime
import numpy as np
import pandas as pd

from service.market_data import fetch_market_data
from service.bottom_metrics import (
    get_latest_bottom_metrics,
    fetch_hashrate_history_ths,
    to_frame,
)
from core.indicators import calculate_technical_indicators, calculate_ahr999
from core.bear_bottom import calculate_bear_bottom_indicators
import core.bottom_floors as bf

_BASE = copy.deepcopy(bf._RELIABILITY)
_NON_ENSEMBLE_KEYS = frozenset(("miner_allin",))
_HISTORICAL_BOTTOMS = ("2015-01-14", "2018-12-15", "2022-11-21")
_ONCHAIN_KEYS = ("realized_price", "balanced_price", "cvdd")


def pit_hashrate_at(hr_by_date: dict, dt: datetime):
    """單向取 <= dt 的最新算力（TH/s），不偷看未來取樣點。"""
    if not hr_by_date:
        return None
    past = [d for d in hr_by_date.keys() if datetime.fromisoformat(d) <= dt]
    if not past:
        return None
    b = max(past, key=lambda d: datetime.fromisoformat(d))
    return hr_by_date[b]


def pit_onchain_at(frames: dict, dt: datetime) -> dict:
    """從各鏈上指標歷史序列取 <= dt 的最新有效值。"""
    ts = pd.Timestamp(dt)
    out = {}
    for k, df_k in (frames or {}).items():
        if df_k is None or df_k.empty or k not in df_k.columns:
            continue
        idx = df_k.index.tz_localize(None) if getattr(df_k.index, "tz", None) is not None else df_k.index
        sub = df_k.loc[idx <= ts, k].dropna()
        if not sub.empty:
            out[k] = float(sub.iloc[-1])
    return out


def _ensemble(price, df, onchain, now=None, hashrate_ths=None):
    """傳入真實算力與基準時刻計算底部綜合評估（修正舊版硬編 hashrate_ths=None 漏算礦工雙錨）。"""
    res = bf.compute_all_bottom_estimates(
        price, df=df, now=now, hashrate_ths=hashrate_ths, onchain=onchain
    )
    return res.get("ensemble_low"), res.get("final_low"), res.get("final_low_basis"), res


def evaluate_snapshot_sensitivity(
    price: float,
    df=None,
    now: datetime = None,
    hashrate_ths: float = None,
    onchain: dict = None,
    base_weights: dict = None,
    single_factors=(0.5, 2.0, 3.0),
    n_random: int = 100,
    seed: int = 0,
):
    """單一時點敏感度評估：排除非 ensemble 項與缺值錨，並以改變相對比例之擾動取代無效的同乘常數。"""
    weights = copy.deepcopy(base_weights if base_weights is not None else _BASE)
    saved = bf._RELIABILITY          # 還原同一個物件：別處以 is 比對
    try:
        bf._RELIABILITY = copy.deepcopy(weights)
        base_ens, base_fl, basis, base_res = _ensemble(
            price, df, onchain, now=now, hashrate_ths=hashrate_ths
        )
        if base_ens is None:
            return None

        active_keys = [
            e["key"] for e in base_res.get("estimates", [])
            if e["key"] not in _NON_ENSEMBLE_KEYS
        ]
        missing_keys = [
            k for k in weights
            if k not in _NON_ENSEMBLE_KEYS and k not in active_keys
        ]

        # 1. Leave-one-out：僅針對當期實際進入 ensemble 的有效錨
        loo_rows = []
        for k in active_keys:
            w_loo = copy.deepcopy(weights)
            w_loo[k] = 0
            bf._RELIABILITY = w_loo
            ens, _, _, _ = _ensemble(price, df, onchain, now=now, hashrate_ths=hashrate_ths)
            if ens:
                loo_rows.append((k, ens, (ens / base_ens - 1.0) * 100.0))

        # 2a. 單錨相對倍增/縮減（只改單一有效錨權重，改變其相對佔比）
        single_scale_rows = []
        for k in active_keys:
            for fac in single_factors:
                w_sc = copy.deepcopy(weights)
                w_sc[k] = weights[k] * fac
                bf._RELIABILITY = w_sc
                ens, _, _, _ = _ensemble(price, df, onchain, now=now, hashrate_ths=hashrate_ths)
                if ens:
                    single_scale_rows.append((k, fac, ens, (ens / base_ens - 1.0) * 100.0))

        # 2b. 結構性相對分佈擾動（等權重 / 平方拉大差距 / 權重反轉）
        ens_vals = [weights[k] for k in weights if k not in _NON_ENSEMBLE_KEYS]
        max_w, min_w = (max(ens_vals), min(ens_vals)) if ens_vals else (100.0, 50.0)
        profiles = [
            ("equal_weights", {k: (1.0 if k not in _NON_ENSEMBLE_KEYS else v) for k, v in weights.items()}),
            ("contrast_sq",   {k: ((v / 100.0) ** 2 * 100.0) for k, v in weights.items()}),
            ("inverted_rank", {k: (max_w + min_w - v if k not in _NON_ENSEMBLE_KEYS else v)
                               for k, v in weights.items()}),
        ]
        profile_rows = []
        for pname, w_prof in profiles:
            bf._RELIABILITY = w_prof
            ens, _, _, _ = _ensemble(price, df, onchain, now=now, hashrate_ths=hashrate_ths)
            if ens:
                profile_rows.append((pname, ens, (ens / base_ens - 1.0) * 100.0))

        # 2c. Dirichlet 隨機相對權重擾動（固定 seed 可重現）
        random_shifts = []
        if active_keys and n_random > 0:
            rng = np.random.default_rng(seed)
            for _ in range(n_random):
                mults = rng.dirichlet(np.ones(len(active_keys))) * len(active_keys)
                w_rnd = copy.deepcopy(weights)
                for k, m in zip(active_keys, mults):
                    w_rnd[k] = weights[k] * float(m)
                bf._RELIABILITY = w_rnd
                ens, _, _, _ = _ensemble(price, df, onchain, now=now, hashrate_ths=hashrate_ths)
                if ens:
                    random_shifts.append((ens / base_ens - 1.0) * 100.0)

        max_loo = max((abs(s) for _, _, s in loo_rows), default=0.0)
        max_single = max((abs(s) for _, _, _, s in single_scale_rows), default=0.0)
        max_prof = max((abs(s) for _, _, s in profile_rows), default=0.0)
        max_rnd = max((abs(s) for s in random_shifts), default=0.0)
        p95_rnd = float(np.percentile(np.abs(random_shifts), 95)) if random_shifts else 0.0

        return {
            "price": price,
            "base_ens": base_ens,
            "base_fl": base_fl,
            "basis": basis,
            "active_keys": active_keys,
            "missing_keys": missing_keys,
            "loo_rows": loo_rows,
            "single_scale_rows": single_scale_rows,
            "profile_rows": profile_rows,
            "random_shifts": random_shifts,
            "max_loo_shift": max_loo,
            "max_single_shift": max_single,
            "max_profile_shift": max_prof,
            "max_random_shift": max_rnd,
            "p95_random_shift": p95_rnd,
            "max_overall_shift": max(max_loo, max_single, max_prof, max_rnd),
        }
    finally:
        bf._RELIABILITY = saved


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

    hr_hist = fetch_hashrate_history_ths()
    if not hr_hist:
        raise RuntimeError("算力歷史取得失敗，中止敏感度檢驗（拒絕退回 hashrate_ths=None 漏算礦工雙錨）")

    latest_onchain = get_latest_bottom_metrics()
    if not latest_onchain or not any(latest_onchain.get(k) for k in _ONCHAIN_KEYS):
        raise RuntimeError("最新 onchain 指標取得失敗或全空，中止敏感度檢驗（拒絕靜默少算 3 項鏈上錨）")
    oc_frames = {k: to_frame(k) for k in _ONCHAIN_KEYS}

    snapshots = []
    for d_str in _HISTORICAL_BOTTOMS:
        dt = datetime.fromisoformat(d_str)
        sub = btc[btc.index <= pd.Timestamp(dt)]
        if not sub.empty:
            snapshots.append((f"歷史熊底 {d_str}", dt, sub, pit_onchain_at(oc_frames, dt)))
    latest_dt = btc.index[-1].to_pydatetime()
    snapshots.append((f"最新快照 {latest_dt.strftime('%Y-%m-%d')}", latest_dt, btc, latest_onchain))

    overall_max_loo = 0.0
    overall_max_rel = 0.0
    for title, dt, sub_df, oc in snapshots:
        price = float(sub_df.iloc[-1]["close"])
        h_ths = pit_hashrate_at(hr_hist, dt)
        res = evaluate_snapshot_sensitivity(
            price, df=sub_df, now=dt, hashrate_ths=h_ths, onchain=oc
        )
        if res is None:
            print(f"\n[{title}] ensemble_low 取不到，略過。")
            continue
        overall_max_loo = max(overall_max_loo, res["max_loo_shift"])
        overall_max_rel = max(
            overall_max_rel,
            res["max_single_shift"], res["max_profile_shift"], res["max_random_shift"],
        )
        miss_txt = "、".join(res["missing_keys"]) if res["missing_keys"] else "無"
        print(f"\n==================== {title} ====================")
        print(f"現價 ${price:,.0f}｜算力 {(h_ths or 0)/1e6:,.1f} EH/s｜有效錨 {len(res['active_keys'])} 項（缺值未進：{miss_txt}）")
        print(f"baseline：ensemble_low ${res['base_ens']:,.0f}｜final_low ${res['base_fl']:,.0f}（{res['basis']}）")

        print("  [1] leave-one-out（僅有效 ensemble 錨）：")
        for k, ens, shift in sorted(res["loo_rows"], key=lambda x: -abs(x[2])):
            flag = "  ← 主導" if abs(shift) >= 3 else ""
            print(f"    移除 {k:14s} ensemble ${ens:,.0f}  位移 {shift:+5.1f}%{flag}")

        print("  [2] 非等比相對權重擾動：")
        for pname, ens, shift in res["profile_rows"]:
            print(f"    {pname:14s} ensemble ${ens:,.0f}  位移 {shift:+5.1f}%")
        if res["single_scale_rows"]:
            top_sc = max(res["single_scale_rows"], key=lambda x: abs(x[3]))
            print(f"    單錨倍增最大位移：{top_sc[0]} ×{top_sc[1]} → ${top_sc[2]:,.0f}（{top_sc[3]:+5.1f}%）")
        print(f"    Dirichlet 隨機擾動（n=100）：P95 |位移| {res['p95_random_shift']:.1f}%｜最大 |位移| {res['max_random_shift']:.1f}%")

    print("\n結論：", end="")
    if overall_max_loo < 3 and overall_max_rel < 5:
        print(f"跨時點檢驗下 ensemble_low 對 reliability 權重穩健（最大 LOO 位移 {overall_max_loo:.1f}%、"
              f"最大相對擾動位移 {overall_max_rel:.1f}%）。")
    else:
        print(f"跨時點檢驗發現權重敏感區間（最大 LOO 位移 {overall_max_loo:.1f}%、"
              f"最大相對擾動位移 {overall_max_rel:.1f}%）→ 主導錨權重不宜僅憑單日快照宣稱毋須校準。")


if __name__ == "__main__":
    main()
