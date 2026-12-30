"""
tests/test_redteam22_g1.py
紅隊 G1（回測與校準腳本缺陷 C1-4 / C1-5 / C1-6 / C1-7 / C1-8 / C1-12）離線單元測試。

全部使用自造小資料與可手算期望值，不讀資料庫、不連網。
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np
import pandas as pd

from core.relative_low import (
    LOW_LEVEL_COOL,
    LOW_LEVEL_STRONG,
    LOW_LEVEL_VALUE,
    compute_relative_low_score,
)
from tests.radar_decision_bench import evaluate
from tests.radar_eval_standard import (
    auc,
    eval_valid_mask,
    event_window_auc,
    swing_events,
    threshold_metrics,
)
import tests.relative_high_backtest as rhb
import tests.relative_low_backtest as rlb


def _unimodal_tent_close(n_total: int, peak_idx: int) -> pd.Series:
    """構造全序列唯一局部高點在 peak_idx（無任何局部低點）、且波動率恆正的單峰價格序列。"""
    idx = pd.date_range("2020-01-01", periods=n_total, freq="D")
    log_p = np.zeros(n_total, float)
    for i in range(n_total):
        osc = 0.0005 * ((-1) ** i)
        if i <= peak_idx:
            # 相鄰步進為 +0.001 或 +0.003，嚴格遞增
            log_p[i] = 0.002 * i + osc
        else:
            # 相鄰步進為 -0.007 或 -0.005，嚴格遞減；60 日跌幅 exp(-0.36)-1 ≈ -30.2%
            base_peak = 0.002 * peak_idx + 0.0005 * ((-1) ** peak_idx)
            log_p[i] = base_peak - 0.006 * (i - peak_idx) + (osc - 0.0005 * ((-1) ** peak_idx))
    return pd.Series(100.0 * np.exp(log_p), index=idx, name="close")


def test_c1_4_evaluate_preserves_warmup_before_scores_index():
    """C1-4：evaluate 應先在未裁切完整 close 上算 252 日波動率，保留 scores 起點前的暖機歷史。"""
    # 前 260 日為暖機日線，後 260 日為 scores（尾端 60 日前瞻窗＋30 日預警窗標不出事件，可評估共 170 日：0..169）
    # 唯一真頂在完整序列 310（即 scores 第 50 日，位於首 252 日內）
    close_full = _unimodal_tent_close(520, peak_idx=310)
    sc_idx = close_full.index[260:]
    scores = pd.DataFrame({"top": 0.0, "low": 0.0}, index=sc_idx)
    scores.iloc[50, scores.columns.get_loc("top")] = 80.0

    res = evaluate("TEST", scores, close_full, [50], [50], train_end="2025-01-01", quiet=True)
    top = res["top"]

    # 手算：可評估日 260 - 60 - 30 = 170；事件 1 次（index=50）；視窗 [20, 50] 共 31 日 → base_rate = 31/170
    assert top["n_days"] == 170
    assert top["n_events"] == 1
    assert top["base_rate"] == round(31 / 170, 4)
    row50 = top["rows"][0]
    assert row50["n_fire"] == 1
    assert row50["caught"] == 1
    assert row50["precision"] == 1.0
    assert row50["recall"] == 1.0
    assert row50["lift"] == round(170 / 31, 3)


def test_c1_4_nan_sigma_rows_excluded_from_false_positives_and_negatives():
    """C1-4：當 close 無更早歷史使前 252 列 sig=NaN 時，該區段高分不得被計入誤報或負樣本。"""
    # 共 400 日無額外暖機：0..251 共 252 列 sig=NaN，310..399 共 90 列標不出事件 → 有效母體僅 252..309（58 日）
    close = _unimodal_tent_close(400, peak_idx=300)
    scores = pd.DataFrame({"top": 0.0, "low": 0.0}, index=close.index)
    # 在 sig=NaN 盲區（i=100）放 90 分，在有效區真頂（i=300）放 90 分
    scores.iloc[100, scores.columns.get_loc("top")] = 90.0
    scores.iloc[300, scores.columns.get_loc("top")] = 90.0

    res = evaluate("NO_WARMUP", scores, close, [50], [50], train_end="2025-01-01", quiet=True)
    top = res["top"]

    assert top["n_days"] == 58
    assert top["n_events"] == 1
    row50 = top["rows"][0]
    # 舊程式會把 i=100 算進觸發母體得 n_fire=2, precision=0.5；修正後僅計有效母體得 n_fire=1, precision=1.0
    assert row50["n_fire"] == 1
    assert row50["precision"] == 1.0
    assert row50["recall"] == 1.0


def test_c1_5_swing_events_tail_cutoff_nan_and_plateau_dedup():
    """C1-5：swing_events 應截斷尾端不足 horizon 日樣本、容忍視窗單點 NaN，並對同價平頂／平底去重。"""
    v_top = np.full(100, 100.0)
    v_top[15] = np.nan             # 視窗內單點 NaN（舊版 w.max() 會整窗變 NaN 而漏抓）
    v_top[20] = 125.0              # 相鄰兩日同價平頂
    v_top[21] = 125.0
    v_top[40] = 95.0               # 95/125 - 1 = -24% <= -20%
    v_top[80] = 140.0              # 尾端 i=80 前瞻僅 19 日 < 60 日，不應納入
    v_top[95] = 100.0

    ev_top = swing_events(v_top, is_top=True, fixed_move=0.20, order=10, horizon=60)
    assert ev_top == [20]

    v_bot = np.full(100, 100.0)
    v_bot[15] = np.nan
    v_bot[20] = 80.0               # 相鄰兩日同價平底
    v_bot[21] = 80.0
    v_bot[40] = 100.0              # 100/80 - 1 = +25% >= +20%
    v_bot[80] = 70.0               # 尾端前瞻不足 60 日

    ev_bot = swing_events(v_bot, is_top=False, fixed_move=0.20, order=10, horizon=60)
    assert ev_bot == [20]


def test_c1_5_tail_scores_and_backtest_scans_exclude_incomplete_horizon():
    """C1-5：兩支回測事件掃描與 evaluate 分數母體皆應剔除尾端不足 60 日前瞻窗的樣本。"""
    high = np.full(100, 100.0)
    low = np.full(100, 100.0)
    close = np.full(100, 100.0)

    # i=25 具完整 60 日前瞻窗；i=75 僅剩 24 日前瞻窗（< 60 日）
    high[25], close[25] = 130.0, 130.0   # 100/130 - 1 = -23.1% <= -18%
    high[75], close[75] = 150.0, 150.0
    assert rhb.find_swing_tops(high, close, order=10, lookahead=60, drop_thresh=-0.18) == [25]

    close_b = np.full(100, 100.0)
    low[25], close_b[25] = 80.0, 80.0    # 100/80 - 1 = +25.0% >= +18%
    low[75], close_b[75] = 70.0, 70.0
    assert rlb.find_swing_bottoms(low, close_b, order=10, lookahead=60, rally_thresh=0.18) == [25]

    # evaluate 尾端 60 日內（scores offset 240 >= 200）的高分觸發不得被算成假陽性
    close_full = _unimodal_tent_close(520, peak_idx=310)
    scores = pd.DataFrame({"top": 0.0, "low": 0.0}, index=close_full.index[260:])
    scores.iloc[50, scores.columns.get_loc("top")] = 80.0
    scores.iloc[240, scores.columns.get_loc("top")] = 95.0  # 尾端未滿 60 日區段
    res = evaluate("TAIL", scores, close_full, [50], [50], train_end="2025-01-01", quiet=True)
    assert res["top"]["rows"][0]["n_fire"] == 1
    assert res["top"]["rows"][0]["precision"] == 1.0

    # threshold_metrics 搭配 eval_valid_mask 亦剔除尾端 60 日
    vm = eval_valid_mask(130, horizon=60)
    sc_100 = np.zeros(130)
    sc_100[25] = 60.0
    sc_100[85] = 90.0
    tm = threshold_metrics(sc_100, [25], is_top=True, thresholds=[50], valid_mask=vm)
    assert tm[0][1] == 1 and tm[0][2] == 1.0


def test_c1_6_timing_indicator_event_window_auc_and_quiet_metrics():
    """C1-6：只在轉折當天亮滿分的完美計時指標，事件窗峰值 AUC 應為 1.0，且 quiet=True 仍回傳門檻表。"""
    # 手算：150 日有效樣本，真頂 e=40，視窗 [10..40] 共 31 日，far 為 0..9(10日) + 71..149(79日) = 89 日
    s = np.zeros(150, float)
    s[40] = 80.0
    valid = np.ones(150, bool)

    # 舊池化日法：30 個 0 與 89 個 0 平手 → Mann-Whitney AUC 恆被壓在 16/31 ≈ 0.5161
    daily_pooled = auc(s[10:41], np.concatenate([s[:10], s[71:]]))
    assert abs(daily_pooled - (16.0 / 31.0)) < 1e-12

    # 新事件窗峰值法：正窗 [10..40] 峰值 [80]，far 切出 2 個 31 日不重疊窗峰值 [0, 0] → AUC = 1.0
    ev_auc = event_window_auc(s, [40], is_top=True, valid_mask=valid)
    assert ev_auc == 1.0

    # evaluate 在 quiet=True 下仍須回傳完整 rows（recall/lift/precision）與 event_auc_all
    close_full = _unimodal_tent_close(520, peak_idx=310)
    scores = pd.DataFrame({"top": 0.0, "low": 0.0}, index=close_full.index[260:])
    scores.iloc[50, scores.columns.get_loc("top")] = 80.0
    res = evaluate("TIMING_US", scores, close_full, [40], [40], train_end="2025-01-01", quiet=True)
    top = res["top"]
    assert top["auc_all"] == round(16.0 / 31.0, 3)
    assert top["event_auc_all"] == 1.0
    assert "rows" in top and len(top["rows"]) == 1
    assert top["rows"][0]["recall"] == 1.0
    assert top["rows"][0]["lift"] == round(170.0 / 31.0, 3)


def test_c1_7_prewarn_window_excludes_late_post_turn_scores():
    """C1-7：預警視窗須對齊頂 [e-30, e] 與底 [e-30, e+7]，排除轉折後 +10~+20 日的事後遲到高分。"""
    # 轉折後 +10 日才亮分：舊 [-3, +20] 會誤判命中，新視窗在頂／底兩側皆為 0.0
    late_comp = np.zeros(100, float)
    late_comp[60] = 0.85
    assert rhb.window_max_from_series(late_comp, center=50) == 0.0
    assert rlb.window_max_from_series(late_comp, center=50) == 0.0

    # 轉折前 -20 日提前預警：舊 [-3, +20] 漏抓，新 [e-30, ...] 正確抓到 0.75
    early_comp = np.zeros(100, float)
    early_comp[30] = 0.75
    assert rhb.window_max_from_series(early_comp, center=50) == 0.75
    assert rlb.window_max_from_series(early_comp, center=50) == 0.75

    # 轉折後 +5 日：頂側 grace=0 排除（0.0），底側 grace=7 容許（0.65）
    grace_comp = np.zeros(100, float)
    grace_comp[55] = 0.65
    assert rhb.window_max_from_series(grace_comp, center=50) == 0.0
    assert rlb.window_max_from_series(grace_comp, center=50) == 0.65


def test_c1_7_temporal_split_single_cutoff_embargo_and_no_test_leakage():
    """C1-7：單一日曆切點 + 60 日 embargo 同時切分正負樣本，且 train 負樣本不預知 embargo/test 轉折。"""
    idx = pd.date_range("2021-01-01", periods=330, freq="D")
    # valid_end = 270 → era_idx = 10..269（260 日）；train_cut_idx = 110，test_start_idx = 170
    clustered_pos = [20, 35, 50, 200]
    sp = rhb.split_pos_neg_temporal(idx, clustered_pos, fund_start=idx[0], seed=42)

    assert sp["train_cut_idx"] == 110
    assert sp["test_start_idx"] == 170
    assert sp["tr_pos"] == [20, 35, 50]
    assert sp["te_pos"] == [200]
    assert all(k < 110 for k in sp["tr_neg"])
    assert all(k >= 170 for k in sp["te_neg"])
    # train 最後一筆樣本 + 60 日前瞻窗仍嚴格在 test 第一筆樣本之前（零時間重疊與標籤洩漏）
    assert max(sp["tr_pos"] + sp["tr_neg"]) + 60 < min(sp["te_pos"] + sp["te_neg"])

    # 因果不變性測試：far_days=80 下，距 tr_pos=[20] >80 日的 train 候選僅 101..109；
    # 若在 embargo 區 i=130 新增轉折（其 60 日標籤需看 test 期價格），若偷看 i=130 則 101..109 全被濾光！
    sp_clean = rhb.split_pos_neg_temporal(
        idx, [20], fund_start=idx[0], far_days=80, train_cut_idx=110, seed=42)
    sp_with_future_turn = rhb.split_pos_neg_temporal(
        idx, [20, 130, 210], fund_start=idx[0], far_days=80, train_cut_idx=110, seed=42)
    assert len(sp_clean["tr_neg"]) == 2
    assert sp_with_future_turn["tr_pos"] == sp_clean["tr_pos"]
    assert sp_with_future_turn["tr_neg"] == sp_clean["tr_neg"]


def test_c1_8_relative_low_backtest_uses_production_scorers_pit_and_thresholds():
    """C1-8：relative_low_backtest 須委派 core.relative_low 現行函式、補傳 PiT 歷史並改測 LOW_LEVEL_*。"""
    # 舊硬編副本函式應已移除
    for stale_fn in ("funding_low_score", "fng_low_score", "tech_low_score", "cycle_low_score"):
        assert not hasattr(rlb, stale_fn)

    # 單調遞增價格（無底背離 d_s=0），驗證現行配分：
    # 資費 -0.02%/8h（年化 -21.9% <= -20%）→ 10 分（舊版 12 分）
    # RSI_14 = 18.0（<=20）→ 6 分（舊版 7 分）
    # F&G = 15.0（<=20，無歷史）→ 8 分
    # Mayer=1.5, SMA200W=2.5, PowerLaw=0.8 → 0 分（舊版對已廢除冪律 <2.0 誤給 5 分）
    dates = pd.date_range("2023-01-01", periods=260, freq="D")
    prices = 100.0 + np.arange(260, dtype=float)
    df = pd.DataFrame({
        "close": prices, "low": prices, "high": prices,
        "RSI_14": np.full(260, 18.0),
        "Mayer_Multiple": np.full(260, 1.5),
        "SMA200W_Ratio": np.full(260, 2.5),
        "PowerLaw_Ratio": np.full(260, 0.8),
    }, index=dates)
    assert rlb.score_fittable_dims_low(df.iloc[-1], df, funding_8h=-0.02, fng=15.0) == (10, 6, 8, 0)

    # PiT 分位驗證：RSI=35、F&G=35、SOPR=0.99 在絕對階梯皆為 0 分，但在前 259 日較高分布下為極低分位（>0 分）
    df_pit = df.copy()
    df_pit["RSI_14"] = np.array([55.0 + (i % 10) for i in range(259)] + [35.0])
    fng_items = [(dates[i].strftime("%Y-%m-%d"), 65.0 + (i % 10)) for i in range(259)]
    fng_items.append((dates[-1].strftime("%Y-%m-%d"), 35.0))
    sopr_items = [(dates[i].strftime("%Y-%m-%d"), 1.04 + (i % 5) * 0.01) for i in range(259)]
    sopr_items.append((dates[-1].strftime("%Y-%m-%d"), 0.99))

    ds = dates[-1].strftime("%Y-%m-%d")
    fng_h = rlb.pit_history_up_to(fng_items, ds, window=400)
    sopr_h = rlb.pit_history_up_to(sopr_items, ds, window=400)

    sc_no_pit, sig_no_pit = compute_relative_low_score(
        df_pit.iloc[-1], df_pit, funding_8h=-0.02, fng=35.0, sopr=0.99)
    sc_pit, sig_pit = rlb.score_low_with_pit(
        df_pit.iloc[-1], df_pit, funding_8h=-0.02, fng=35.0, sopr=0.99,
        fng_hist=fng_h, sopr_hist=sopr_h)
    assert sig_no_pit["sentiment"]["score"] == 0 and sig_no_pit["onchain"]["score"] == 0
    assert sig_pit["technical"]["score"] > 0
    assert sig_pit["sentiment"]["score"] > 0 and sig_pit["onchain"]["score"] > 0
    assert sc_pit > sc_no_pit

    # 門檻驗證：現行最高級 LOW_LEVEL_STRONG=56（舊死檔位 >=60 會把 56 分誤判 0% 命中）
    pos_s = [(56.0, 4.0), (54.0, 4.0), (45.0, 4.0), (30.0, 0.0)]
    neg_s = [(20.0, 0.0), (25.0, 0.0), (15.0, 0.0), (10.0, 0.0)]
    stats_1x = [r for r in rlb.onchain_perturbation_stats(pos_s, neg_s) if r["factor"] == 1.0][0]
    assert stats_1x["auc"] == 1.0
    assert stats_1x["hits"][LOW_LEVEL_COOL] == 75.0
    assert stats_1x["hits"][LOW_LEVEL_VALUE] == 50.0
    assert stats_1x["hits"][LOW_LEVEL_STRONG] == 25.0


def test_c1_12_relative_low_nonempty_macro_has_no_stale_fred_note():
    """C1-12：compute_relative_low_score 傳入非空 macro 時不得回傳已過時的『待 FRED 回補驗證』文案。"""
    row = {"Mayer_Multiple": 1.5, "SMA200W_Ratio": 2.5, "PowerLaw_Ratio": 1.0, "RSI_14": 50.0}
    sc, sig = compute_relative_low_score(
        row, None, macro={"cpi_cool": True, "jobs_weak": True, "event_within_days": 2})
    assert sc == 0
    assert "macro" not in sig
    for info in sig.values():
        assert "待 FRED 回補驗證" not in info.get("note", "")
