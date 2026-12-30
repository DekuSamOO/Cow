"""
tests/test_redteam22_g3.py
Red-Team G3 離線單元測試（C3-03 / C3-04 / C3-07 / C3-08 / C3-09 / C3-11）

全部使用自建小規模合成資料、可手算期望值，不讀資料庫、不連網。
每項測試在修正前舊程式皆會失敗，修正後通過。
"""
import copy
import math
import os
import sys
from datetime import datetime

import numpy as np
import pandas as pd

_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if _ROOT not in sys.path:
    sys.path.insert(0, _ROOT)

import core.bottom_floors as bf
from core.season_forecast import (
    _current_cycle_known_peak_mult,
    forecast_price,
    project_bear_bottom,
)
from core.trend_direction import WEIGHTS_TREND, compute_trend_score
from tests.bottom_floors_backtest import (
    pit_near_hashrate,
    pit_onchain_window_mean,
    pit_step_ahead_idx2,
)
from tests.bottom_reliability_sensitivity import evaluate_snapshot_sensitivity
from tests.ladder_redesign_calib import (
    evaluate_candidate,
    split_swings_and_negatives,
    trigger_rate_pct,
    verify_holdout_package,
)
from tests.trend_weight_calib import (
    DIR_DIMS,
    auc,
    compute_split_forward_returns,
    evaluate_adx_marginal_effect,
    is_weight_auc_order_consistent,
    select_non_overlapping_positions,
)


def _build_cycle4_spring_df() -> pd.DataFrame:
    """建立截至 2024-06-01 的第 4 輪春季合成日線（早於真頂 2025-10-06）。"""
    # 放入一筆第 3 輪高點 68,000，供 prev_ath 實算
    prev_idx = pd.DatetimeIndex([datetime(2021, 11, 10)])
    recent_idx = pd.date_range(end="2024-06-01", periods=210, freq="D")
    idx = prev_idx.append(recent_idx)
    closes = []
    for ts in idx:
        dt = ts.to_pydatetime()
        if dt == datetime(2021, 11, 10):
            closes.append(68000.0)
        elif dt < datetime(2024, 4, 19):
            closes.append(60000.0)
        elif dt == datetime(2024, 4, 19):
            closes.append(64000.0)  # 第 4 輪減半價
        elif dt < datetime(2024, 6, 1):
            closes.append(66000.0)  # 截至 2024-06-01 本輪最高價
        else:
            closes.append(65000.0)  # 2024-06-01 當日收盤價
    return pd.DataFrame({"close": closes}, index=idx)


# ── C3-03：season_forecast 靜態 CYCLE_HISTORY 需守門 ath_date <= as_of ──────

def test_c3_03_bull_peak_does_not_peek_future_peak_mult():
    df = _build_cycle4_spring_df()
    as_of = datetime(2024, 6, 1)

    # 2024-06-01 早於第 4 輪 ath_date (2025-10-06)，不得讀出未來 peak_mult=1.95
    assert _current_cycle_known_peak_mult(3, as_of=as_of) is None

    res = forecast_price(65000.0, df=df, as_of=as_of, season_engine="v2")
    assert res["forecast_type"] == "bull_peak"
    # 手算：前 3 輪 peak_mult=[94.2, 30.6, 8.03] 對數中位數=30.6，第 4 輪外推 30.6/3.5=8.742857...
    # 64,000 * 30.6 / 3.5 = 559,542.857... -> round = 559,543（舊版偷看 1.95 得 124,800）
    assert res["target_median"] == 559543.0

    # 當 as_of >= 2025-10-06 或不傳 as_of 時，應與現役行為一致回傳 1.95
    assert _current_cycle_known_peak_mult(3, as_of=datetime(2025, 10, 6)) == 1.95
    assert _current_cycle_known_peak_mult(3) == 1.95


def test_c3_03_project_bear_bottom_does_not_peek_future_ath():
    df = _build_cycle4_spring_df()
    as_of = datetime(2024, 6, 1)

    # 春季本輪高點 66,000 <= prev_ath 68,000，應退回 prev_ath=68,000（舊版偷看 124,658.54）
    bb_v2 = project_bear_bottom(65000.0, df=df, as_of=as_of, season_engine="v2")
    assert bb_v2["ath_ref"] == 68000.0

    # v1 路徑：66,000 <= 65,000 * 1.05 (68,250)，同樣應退回 prev_ath=68,000
    bb_v1 = project_bear_bottom(65000.0, df=df, as_of=as_of, season_engine="v1")
    assert bb_v1["ath_ref"] == 68000.0


# ── C3-04：bottom_floors_backtest 三處 PiT 修正 ─────────────────────────────

def test_c3_04_pit_hashrate_and_step_ahead_and_onchain_window():
    # A 節：熊底日後 1 天有取樣點、前 4 天有取樣點，單向 PiT 必取前 4 天（舊版 abs 誤取未來）
    hr = {"2015-01-10": 300_000.0, "2015-01-15": 350_000.0}
    assert pit_near_hashrate(hr, "2015-01-14") == 300_000.0
    assert pit_near_hashrate({"2015-01-15": 350_000.0}, "2015-01-14") is None

    # B 節：前兩輪 [0.131, 0.157] 外插第 3 輪 0.225
    # 趨勢外插 = 0.131 + 0.026*2 = 0.183；前兩輪中位數 = (0.131+0.157)/2 = 0.144（誤差 -36%）
    r = pit_step_ahead_idx2([0.131, 0.157, 0.225])
    assert math.isclose(r["pred_trend"], 0.183, rel_tol=1e-12)
    assert math.isclose(r["pred_median"], 0.144, rel_tol=1e-12)
    assert math.isclose(r["err_median"], -0.36, rel_tol=1e-12)

    # C 節：截斷於 <= 2022-11-21，不納入 11-30 與 12-10 事後跌價（舊版均價 18,500）
    idx = pd.to_datetime(["2022-11-10", "2022-11-21", "2022-11-30", "2022-12-10"])
    df_oc = pd.DataFrame({"realized_price": [21000.0, 20000.0, 17000.0, 16000.0]}, index=idx)
    assert pit_onchain_window_mean(df_oc, "realized_price") == 20500.0


# ── C3-07：ladder_redesign_calib 先切分再標記、f_cur 用凍結基準、僅 train 選集 ─

def test_c3_07_split_before_swings_prevents_boundary_leakage():
    # 簡易決定性頂部標記器：order=1，未來窗 H=2 日內跌幅 >=20% 才標為頂；未來不足 2 日不標記
    def toy_swings(ext, close, length, is_top):
        out = []
        for i in range(1, length - 2):
            if is_top and ext[i] >= ext[i - 1] and ext[i] >= ext[i + 1]:
                fut_min = min(close[i + 1:i + 3])
                if (ext[i] - fut_min) / ext[i] >= 0.20:
                    out.append(i)
        return out

    dates = pd.date_range("2024-01-01", periods=10, freq="D").values
    # split=5（2024-01-06）：index 4 為 train 末日（140），index 5 為 holdout 首日暴跌至 90
    prices_a = np.array([100, 130, 100, 100, 140, 90, 90, 150, 100, 100], dtype=float)
    sp_a = split_swings_and_negatives(
        prices_a, prices_a, prices_a, dates,
        train_end="2024-01-06", swings_fn=toy_swings, order=1, seed=0,
    )
    # 先切再標記：index 4 在 train [0:5] 內無未來窗，不得偷看 index 5 暴跌標為頂（舊版全序列標出 [1, 4]）
    assert sp_a["split"] == 5
    assert sp_a["tops_tr"] == [1]
    assert sp_a["tops_ho"] == [7]

    # 任意改動 holdout 價格，train 頂部必須 100% 不變（負樣本的同款測試在 g5，那裡資料夠長）
    prices_b = np.array([100, 130, 100, 100, 140, 500, 500, 500, 500, 500], dtype=float)
    sp_b = split_swings_and_negatives(
        prices_b, prices_b, prices_b, dates,
        train_end="2024-01-06", swings_fn=toy_swings, order=1, seed=0,
    )
    assert sp_b["tops_tr"] == sp_a["tops_tr"]


def test_c3_07_f_cur_uses_frozen_baseline_and_holdout_does_not_filter_items():
    mask = np.ones(8, dtype=bool)
    ev_tr, nev_tr = [0, 1], [2, 3]
    ev_ho, nev_ho = [4, 5], [6, 7]

    # 子項 1：cur 觸發 3/8=37.5%，hyb 觸發 6/8=75.0%；train 贏 (0.75->1.00)、holdout 輸 (1.00->0.50)
    cur1 = np.array([0, 7, 0, 0, 7, 7, 0, 0], dtype=float)
    new1 = np.array([5, 5, 0, 0, 5, 5, 7, 7], dtype=float)
    res1 = evaluate_candidate(cur1, new1, mask, ev_tr, nev_tr, ev_ho, nev_ho, auc_fn=auc)
    assert trigger_rate_pct(cur1, mask) == 37.5
    assert res1["f_cur"] == 37.5
    assert res1["f_new"] == 75.0
    assert res1["c_tr"] == 0.75 and res1["n_tr"] == 1.0
    assert res1["c_ho"] == 1.0 and res1["n_ho"] == 0.5
    # 僅依 train 選集：即使 holdout 落敗仍須留在入選子集內（舊版 win_tr and win_ho 會偷看剔除）
    assert res1["selected"] is True

    # 子項 2：train 贏 (0.75->1.00)、holdout 小贏 (0.75->1.00, Δ=+0.25)
    cur2 = np.array([0, 7, 0, 0, 0, 7, 0, 0], dtype=float)
    new2 = np.array([5, 5, 0, 0, 5, 5, 0, 0], dtype=float)
    res2 = evaluate_candidate(cur2, new2, mask, ev_tr, nev_tr, ev_ho, nev_ho, auc_fn=auc)
    assert res2["selected"] is True

    # 整包單次 holdout 驗收：平均 ΔAUC = (-0.50 + 0.25) / 2 = -0.125 < 0 -> 未通過
    pkg = verify_holdout_package([res1, res2])
    assert pkg["selected_count"] == 2
    assert math.isclose(pkg["mean_ho_delta"], -0.125, rel_tol=1e-12)
    assert pkg["passed"] is False


# ── C3-08：bottom_reliability_sensitivity 納入礦工雙錨與非等比相對擾動 ──────

def test_c3_08_sensitivity_includes_miner_anchors_and_non_proportional_shifts():
    saved = copy.deepcopy(bf._RELIABILITY)
    now = datetime(2022, 6, 1)  # MINER_EFF_ANCHORS 精確錨點 eff=40.0 J/TH，日產出 900 BTC
    # 手算：187,500,000 * 40 / 1000 * 24 * 0.05 / 900 = 10,000.0；implied = 10,800.0
    res = evaluate_snapshot_sensitivity(
        price=30000.0,
        df=None,
        now=now,
        hashrate_ths=187_500_000.0,
        onchain={"realized_price": 24000.0},
        single_factors=(0.5, 2.0, 3.0),
        n_random=20,
        seed=0,
    )
    assert bf._RELIABILITY == saved  # 確認全域權重完整還原

    assert "miner_elec" in res["active_keys"]
    assert "miner_implied" in res["active_keys"]
    assert "miner_allin" not in res["active_keys"]
    loo_map = {k: (ens, shift) for k, ens, shift in res["loo_rows"]}
    assert "miner_allin" not in loo_map
    assert "ma200w" not in loo_map and "ma200w" in res["missing_keys"]

    # 手算 baseline：5 錨排序 (10000:75, 10800:68, pl≈12148.63:66, season=14996.002:58, 24000:82)
    # 總權重 349、過半 174.5 -> 落於第 3 錨 power_law（舊版漏礦工雙錨誤得 14996.002）
    days = (now - datetime(2009, 1, 3)).days
    expected_pl = (10 ** (-17.01467 + 5.84 * math.log10(days))) * (10 ** -0.45)
    assert math.isclose(res["base_ens"], expected_pl, rel_tol=1e-9)

    # 移除 miner_elec 後剩餘總權重 274、過半 137.0 -> 跳至 season_bottom = 68789 * 0.218 = 14996.002
    assert math.isclose(loo_map["miner_elec"][0], 68789.0 * 0.218, rel_tol=1e-9)
    assert loo_map["miner_elec"][1] > 20.0

    # 單錨非等比倍增 miner_elec ×3.0（權重 225，總權重 499、過半 249.5）-> 移至 10,800.0（位移 != 0）
    sc_map = {(k, fac): (ens, shift) for k, fac, ens, shift in res["single_scale_rows"]}
    assert math.isclose(sc_map[("miner_elec", 3.0)][0], 10800.0, rel_tol=1e-9)
    assert sc_map[("miner_elec", 3.0)][1] < -10.0


# ── C3-09：trend_weight_calib ADX 邊際檢驗、平手權重偏序、切分與非重疊抽樣 ──

def test_c3_09_adx_marginal_effect_exposes_borrowed_sign_illusion():
    # 8 筆樣本：高 ADX=45 兩筆全反轉失誤，低 ADX=22 六筆全命中
    dir_raw = np.array([40, 40, 40, 40, -40, -40, -40, -40], dtype=float)
    adx_vals = np.array([45, 22, 22, 22, 45, 22, 22, 22], dtype=float)
    nets = np.array([55, 45, 45, 45, -55, -45, -45, -45], dtype=float)
    y = np.array([-0.05, 0.05, 0.06, 0.04, 0.05, -0.05, -0.06, -0.04], dtype=float)

    # 舊版借用 dir_sign 的 adx_score 單維 AUC = 9/16 = 0.5625 > 0.5（假正向）
    old_adx_score = np.array([15, 5, 5, 5, -15, -5, -5, -5], dtype=float)
    assert auc(old_adx_score[y > 0].tolist(), old_adx_score[y <= 0].tolist()) == 0.5625

    # 新版固定 dir_sign 檢驗：純 dir_raw AUC=12/16=0.75，加入 ADX 後降至 0.5625（ΔAUC=-0.1875 < 0）
    ev = evaluate_adx_marginal_effect(dir_raw, nets, adx_vals, y)
    assert ev["auc_dir_raw"] == 0.75
    assert ev["auc_net"] == 0.5625
    assert ev["marginal_auc_lift"] == -0.1875
    assert ev["conviction_auc"] == 0.0


def test_c3_09_tied_weights_and_embargoed_non_overlapping_returns():
    # slope 與 adx 同為權重 15，adx AUC 較高時不應因 dict 順序判為不一致
    aucs_tied = {"ma_structure": 0.65, "macd": 0.60, "slope": 0.54, "adx": 0.57}
    assert is_weight_auc_order_consistent(WEIGHTS_TREND, aucs_tied, list(aucs_tied.keys())) is True
    # 嚴格高權重維度（ma=40 < macd=30）倒掛時必須判 False
    aucs_bad = {"ma_structure": 0.58, "macd": 0.62, "slope": 0.54}
    assert is_weight_auc_order_consistent(WEIGHTS_TREND, aucs_bad, DIR_DIMS) is False

    # split=5、h=2：k=3,4 的前瞻窗跨入 >=5，train 必須置 NaN embargo；進場採 open[k+1]
    close = np.array([100, 102, 110, 115, 120, 200, 220, 242, 250, 260], dtype=float)
    opens = np.array([100, 100, 105, 112, 118, 125, 200, 220, 245, 255], dtype=float)
    bars = np.arange(10)
    y = compute_split_forward_returns(close, bars, split_idx=5, h=2, open_prices=opens)
    assert math.isclose(y[0], 110.0 / 100.0 - 1.0, rel_tol=1e-12)  # close[2]/open[1]-1 = +10%
    assert np.isnan(y[3]) and np.isnan(y[4])                       # 跨切點 embargo
    assert math.isclose(y[5], 242.0 / 200.0 - 1.0, rel_tol=1e-12)  # holdout 首筆 +21%

    # train 有效樣本 k=[0,1,2]，以 step=2 抽非重疊區塊必得 [0, 2]（跳過重疊的 k=1）
    tr_valid = (bars < 5) & (~np.isnan(y))
    blk = select_non_overlapping_positions(bars, tr_valid, step=2)
    assert blk.tolist() == [0, 2]


# ── C3-11：trend_direction._score_slope 依 row.name 截斷 df ─────────────────

def test_c3_11_compute_trend_score_truncates_df_at_row_name():
    idx = pd.date_range("2024-01-01", periods=50, freq="D")
    s50 = np.full(50, 95.0)
    s50[:6] = 100.0
    s50[25] = 90.0    # 第 25 日近 20 日變化：(90-100)/100 = -10% -> SMA50 降 (-5 分)
    s50[26:30] = 100.0
    s50[30:49] = 110.0
    s50[49] = 120.0   # 全表末端第 49 日近 20 日變化：(120-100)/100 = +20% -> SMA50 升 (+5 分)

    full_df = pd.DataFrame(
        {
            "close": 130.0,         # 130 > SMA50(90) > SMA200(80) -> ma = +40
            "SMA_50": s50,
            "SMA_200": 80.0,
            "SMA_200_Slope": 0.0,   # p_s = 0
            "MACD": 10.0,           # 零軸上金叉 -> macd = +30
            "MACD_Signal": 5.0,
            "MACD_Hist": 5.0,
            "ADX": 30.0,            # 中趨勢 -> adx = +10
        },
        index=idx,
    )

    # 傳入未截斷全期 full_df 評第 25 日：應得 40 + 30 - 5 + 10 = 75（舊版偷看末端得 85）
    net_full, sig_full = compute_trend_score(full_df.iloc[25], full_df)
    net_trunc, sig_trunc = compute_trend_score(full_df.iloc[25], full_df.iloc[:26])
    assert sig_full["slope"]["score"] == -5
    assert net_full == 75
    assert net_full == net_trunc
    assert sig_full["slope"] == sig_trunc["slope"]

    # 評最新一列（即時運作路徑）維持 40 + 30 + 5 + 10 = 85 不變
    net_latest, sig_latest = compute_trend_score(full_df.iloc[-1], full_df)
    assert sig_latest["slope"]["score"] == 5
    assert net_latest == 85
