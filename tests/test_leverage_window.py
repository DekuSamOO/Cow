# -*- coding: utf-8 -*-
"""
tests/test_leverage_window.py — 升槓桿窗口 / 熊底確認 D3 的守門（2026-08-25）。

守五件事：
  1. 兩道閘門的判定與缺值處理
  2. trigger_price 的二次式關係（AHR999 對價格是二次式）
  3. **分批計數以「訊號日」累計，短暫關窗不重置**——這是 2026-08-25 修正的
     核心 bug：舊版「開窗即 lev_batches_sent=1」會被 2~6 天的小反彈重置，
     2018 那段窗口被切成 7 截即重置 6 次、六批永遠投不完。
  4. find_bear_low 的 30% 跌幅門檻（LINE 哨兵與 BTC_WATCH 共用這一份）
  5. D3 兩個條件（反彈幅度、距最低天數）須同時成立
數字一律不寫進本檔真值（公開版控），全部用顯假值。
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.leverage_window import (  # noqa: E402
    gate_status, trigger_price, advance_batches, d3_status, compact_rows,
    find_bear_low, WINDOW_RESET_DAYS, d3_grid_plan,
    BEAR_DRAWDOWN, D3_TRIGGER_DRAWDOWN, apply_manual_adjustments,
)

AHR_MAX, MIN_DAYS = 0.40, 300
BATCH_DAYS, BATCH_N = 14, 6


def test_gate_status_basic():
    assert gate_status(0.30, 350, AHR_MAX, MIN_DAYS)["ok"] is True
    assert gate_status(0.50, 350, AHR_MAX, MIN_DAYS)["ok"] is False   # 閘門一不過
    assert gate_status(0.30, 200, AHR_MAX, MIN_DAYS)["ok"] is False   # 閘門二不過
    # 邊界：嚴格小於 / 大於等於
    assert gate_status(AHR_MAX, 350, AHR_MAX, MIN_DAYS)["g1"] is False
    assert gate_status(0.30, MIN_DAYS, AHR_MAX, MIN_DAYS)["g2"] is True


def test_gate_status_missing_is_undecidable():
    for a, dd in ((None, 350), (0.30, None), (None, None)):
        assert gate_status(a, dd, AHR_MAX, MIN_DAYS)["ok"] is None


def test_trigger_price_is_quadratic():
    """AHR999 = (P/SMA200)x(P/PL) 對 P 是二次式 → 門檻價 = P x sqrt(ahr_max/ahr)。"""
    p, ahr = 80_000.0, 0.64
    tp = trigger_price(p, ahr, 0.16)      # 目標為現值的 1/4 → 價格應減半
    assert abs(tp - p * 0.5) < 1e-6
    # 已在門檻之下 → 回傳值高於現價（代表「不必再跌」）
    assert trigger_price(p, 0.20, 0.40) > p
    assert trigger_price(0, 0.5, 0.4) is None
    assert trigger_price(p, None, 0.4) is None


def test_batches_advance_on_signal_days_only():
    """開窗第 1 天發第 1 批；其後每滿 BATCH_DAYS 個訊號日才發下一批。"""
    st, sent_days = {}, 0
    fired = []
    for day in range(1, 60):
        st, batch, ev = advance_batches(st, True, f"2026-09-{day:02d}", BATCH_DAYS, BATCH_N)
        sent_days += 1
        if batch:
            fired.append((sent_days, batch))
    assert fired[0] == (1, 1)
    assert fired[1] == (BATCH_DAYS, 2)          # 第 14 個訊號日
    assert fired[2] == (2 * BATCH_DAYS, 3)
    assert len(fired) <= BATCH_N


def test_short_close_does_not_reset_batches():
    """核心迴歸：窗口被兩天小反彈切斷後重開，批次計數必須延續。"""
    st = {}
    st, b1, ev1 = advance_batches(st, True, "2026-09-01", BATCH_DAYS, BATCH_N)
    assert (b1, ev1) == (1, "open")
    for d in ("2026-09-02", "2026-09-03"):      # 解除兩天
        st, b, ev = advance_batches(st, False, d, BATCH_DAYS, BATCH_N)
    assert st["lev_batches_sent"] == 1, "解除不得清掉已投批次"
    st, b, ev = advance_batches(st, True, "2026-09-04", BATCH_DAYS, BATCH_N)
    assert ev == "reopen" and b is None, "重開不得當成新窗口再發第 1 批"
    assert st["lev_batches_sent"] == 1
    # 續跑到累計滿 BATCH_DAYS 個訊號日才發第 2 批
    sig = st["lev_signal_days"]
    day = 5
    while st["lev_signal_days"] < BATCH_DAYS:
        st, b, ev = advance_batches(st, True, f"2026-09-{day:02d}", BATCH_DAYS, BATCH_N)
        day += 1
    assert b == 2 and st["lev_batches_sent"] == 2
    assert sig < BATCH_DAYS   # 證明中間確實有累積過程，不是一次跳到位


def _iso(n):
    """關窗計數測試用的**真實連續日期**（不可用 f"d{i}" 這種假日期——
    假日期每個都不同，同日去重的缺口會被測試繞過，2026-09-07 就是這樣漏掉的）。"""
    from datetime import date, timedelta
    return str(date(2026, 10, 1) + timedelta(days=n))


def test_long_close_resets():
    st = {"lev_window_open": True, "lev_signal_days": 30, "lev_batches_sent": 3}
    st, b, ev = advance_batches(st, False, _iso(0), BATCH_DAYS, BATCH_N)
    assert ev == "close" and st["lev_batches_sent"] == 3
    for i in range(1, WINDOW_RESET_DAYS + 3):
        st, b, ev = advance_batches(st, False, _iso(i), BATCH_DAYS, BATCH_N)
    assert st["lev_batches_sent"] == 0 and st["lev_signal_days"] == 0


def test_closed_days_counts_calendar_days_not_runs():
    """紅線：WINDOW_RESET_DAYS 的單位是**日曆天**，不是哨兵場次。

    每日推播 workflow 一天跑三場。2026-09-07 修正前，關窗那條沒有同日去重、
    每跑一場 +1，導致 90 天的門檻 30 個日曆天就到——窗口暫時關掉再重開會被
    誤判成「換一個熊市階段」，批次計數歸零、重頭投第 1 批。
    """
    st = {}
    for i in range(3):                       # 3 個日曆天
        for _ in range(3):                   # 每天三場
            st, _b, _ev = advance_batches(st, False, _iso(i), BATCH_DAYS, BATCH_N)
    assert st["lev_closed_days"] == 3, (
        f"三天三場應只計 3 天，實得 {st['lev_closed_days']}（每場都加＝數場次不是數天）")


def test_close_event_day_also_deduped():
    """關窗第一天（close 事件當天）之後同日重跑，不得再往上加。"""
    st = {"lev_window_open": True, "lev_signal_days": 5, "lev_batches_sent": 1}
    st, _b, ev = advance_batches(st, False, _iso(0), BATCH_DAYS, BATCH_N)
    assert ev == "close" and st["lev_closed_days"] == 1
    for _ in range(2):                       # 同一天剩下兩場
        st, _b, _ev = advance_batches(st, False, _iso(0), BATCH_DAYS, BATCH_N)
    assert st["lev_closed_days"] == 1, "close 當天的另外兩場不得重複計數"
    st, _b, _ev = advance_batches(st, False, _iso(1), BATCH_DAYS, BATCH_N)
    assert st["lev_closed_days"] == 2, "隔天才該加到 2"


def test_reopen_after_close_dedupe_keeps_batches():
    """同日去重不得誤傷『關窗不歸零、重開續接』這條主規則。"""
    st = {}
    st, b1, ev1 = advance_batches(st, True, "2026-09-01", BATCH_DAYS, BATCH_N)
    assert (b1, ev1) == (1, "open")
    for _ in range(3):                       # 關窗一天、跑滿三場
        st, _b, _ev = advance_batches(st, False, "2026-09-02", BATCH_DAYS, BATCH_N)
    assert st["lev_closed_days"] == 1 and st["lev_batches_sent"] == 1
    st, b, ev = advance_batches(st, True, "2026-09-03", BATCH_DAYS, BATCH_N)
    assert ev == "reopen" and b is None and st["lev_batches_sent"] == 1


def test_same_day_rerun_does_not_double_count():
    st = {}
    st, _, _ = advance_batches(st, True, "2026-09-01", BATCH_DAYS, BATCH_N)
    first = st["lev_signal_days"]
    st, _, _ = advance_batches(st, True, "2026-09-01", BATCH_DAYS, BATCH_N)
    assert st["lev_signal_days"] == first, "同一天重跑不得重複計訊號日"


def test_find_bear_low_requires_deep_drawdown():
    """低點只在「自 ATH 已跌逾 30%」的區間裡找；沒跌夠深就不該給出低點。"""
    ath = 100.0
    # 只跌到 -20%：尚未跌逾門檻 → 不可判定
    assert find_bear_low([100.0, 90.0, 80.0], ath) == (None, None)
    # 跌破 70 之後的最低收盤才算數（65 雖非全序列最低點以外的干擾，仍須取 60）
    val, pos = find_bear_low([100.0, 75.0, 65.0, 60.0, 85.0], ath)
    assert (val, pos) == (60.0, 3)
    # start_pos 之前的低點不得入選（ATH 之前的熊市低點不屬於本輪）
    val, pos = find_bear_low([50.0, 100.0, 68.0], ath, start_pos=1)
    assert (val, pos) == (68.0, 2)
    # 同值取最早，與 pandas idxmin 一致
    assert find_bear_low([100.0, 60.0, 60.0], ath)[1] == 1
    assert find_bear_low([], ath) == (None, None)
    assert find_bear_low([100.0, 60.0], None) == (None, None)


def test_d3_requires_both_conditions():
    low, req = 100.0, 0.50
    assert d3_status(160.0, low, "2026-01-01", 120)["ok"] is True     # 兩條件皆過
    assert d3_status(160.0, low, "2026-01-01", 30)["ok"] is False     # 天數不足
    assert d3_status(130.0, low, "2026-01-01", 120)["ok"] is False    # 反彈不足
    r = d3_status(130.0, low, "2026-01-01", 120)
    assert abs(r["price_req"] - low * (1 + req)) < 1e-9
    assert d3_status(100.0, None, None, 0)["ok"] is None


def test_compact_rows_shape_and_width():
    """兩行、且不得超過兩欄面板決定的版面下限寬度（否則會撐寬 BTC_WATCH）。"""
    from core.term_ui import _dw, _MIN_COL_W
    limit = 2 * _MIN_COL_W + 2
    gate = gate_status(0.541, 323, AHR_MAX, MIN_DAYS)
    d3 = d3_status(80_000.0, 58_000.0, "2026-06-30", 56)
    rows = compact_rows(gate, d3, 80_000.0, AHR_MAX, MIN_DAYS)
    assert len(rows) == 2
    for r in rows:
        assert _dw(r) <= limit, f"哨兵行寬 {_dw(r)} > 版面下限 {limit}，會撐寬版面"
    # 窗口開啟時應顯示批次進度而非觸發價
    open_rows = compact_rows(gate_status(0.30, 350, AHR_MAX, MIN_DAYS), d3,
                             80_000.0, AHR_MAX, MIN_DAYS,
                             batch_days=BATCH_DAYS, sent=2, batch_count=BATCH_N,
                             signal_days=20)
    assert "成立" in open_rows[0] and "2/6" in open_rows[0]
    for r in open_rows:
        assert _dw(r) <= limit
    # D3 那行必須印出「低點的價與日期」——少了這個錨點，反彈幅度與確認價
    # 都失去參照，讀者會把確認價誤讀成「熊底應該在這個價位」（實際踩過的誤解）
    assert "58,000" in rows[1] and "06-30" in rows[1], "熊市結束行缺少低點錨點"
    assert "87,000" in rows[1], "熊市結束行缺少確認價（低點 x 1.5）"


def test_compact_rows_handles_missing():
    rows = compact_rows({"ok": None}, {"ok": None}, None, AHR_MAX, MIN_DAYS)
    assert len(rows) == 2 and "無法判定" in rows[0]


def test_d3_grid_plan_bounds_and_liq_estimate():
    """下限=前波新低本身；上限=下限 x step^(count−1)（App 格數＝價格線數）；強平估算=開單價 x liq_mult。"""
    plan = d3_grid_plan(lower_bound=50_000.0, open_price=80_000.0,
                         grid_step=1.0074, grid_count=100, liq_mult=0.667)
    assert plan["lower"] == 50_000.0
    assert abs(plan["upper"] - 50_000.0 * (1.0074 ** 99)) < 1e-6
    assert plan["grid_count"] == 100
    assert abs(plan["liq_estimate"] - 80_000.0 * 0.667) < 1e-6
    # 上限必須高於下限（100 格、每格漲 0.74% 是正報酬率）
    assert plan["upper"] > plan["lower"]


def test_grid_upper_matches_app_line_convention():
    """App「N 格」＝N 條價格線＝N−1 個間距：用 App 實測相鄰比反推，上限要回到原區間頂。
    （假數字區間 10,000～20,000；比例關係與 2026-11-13 實測同型，不放真實部位數字）"""
    from core.leverage_window import grid_upper
    ratio = (20_000.0 / 10_000.0) ** (1 / 99)        # App 掛單相鄰比（100 條線）
    assert abs(grid_upper(10_000.0, ratio, 100) - 20_000.0) < 1e-6
    # 舊式 ^N 會多算一格、超過區間頂
    assert 10_000.0 * ratio ** 100 > 20_000.0 * 1.005


def test_d3_grid_plan_missing_inputs_returns_none():
    assert d3_grid_plan(None, 80_000.0, 1.0074, 100, 0.667) is None
    assert d3_grid_plan(50_000.0, None, 1.0074, 100, 0.667) is None


# ── D3 死結偵測 + c3 門檻拆參數（2026-09-04）──────────────────────────────
# 背景：c3 原本重用 BEAR_DRAWDOWN(30%)，造成 c1 與 c3 互斥的死結。
# 已拆成獨立的 D3_TRIGGER_DRAWDOWN(20%)，find_bear_low 仍用 BEAR_DRAWDOWN(30%)。
# 紅線：
#   1. 互斥時必須偵測到（不可靜默）
#   2. 新預設值必須解除 2026-09 的實況死結
#   3. 放寬門檻**不得**放行 2021-10-18 誤報
#   4. 偵測與調參**不得**改變 c1/c2 的判定邏輯
#   5. 兩個門檻必須是獨立參數（改 c3 不可動到找低點的定義）

_ATH_2026, _LOW_2026 = 124_658.54, 58_538.0      # 2026-09-04 實況


def test_d3_deadlock_detected_when_gates_mutually_exclusive():
    """舊值 30% 下，2026-09 實況是死結 —— 這就是原本沒被說出來的問題。"""
    r = d3_status(80_986.0, _LOW_2026, "2026-06-30", 66,
                  cycle_ath=_ATH_2026, trigger_drawdown=0.30)
    assert r["deadlock"] is True, "互斥卻沒偵測到 —— 這就是原本的靜默死結"
    assert r["price_req"] > _ATH_2026 * 0.70          # c1 下限 > c3 上限
    assert abs(r["deadlock_max_c3"] - (1 - 1.5 * _LOW_2026 / _ATH_2026)) < 1e-12
    assert 0.294 < r["deadlock_max_c3"] < 0.296      # ≈29.56%


def test_d3_new_default_resolves_the_2026_deadlock():
    """紅線 2：改用 D3_TRIGGER_DRAWDOWN(20%) 之後，同一組資料必須不再死結。"""
    r = d3_status(80_986.0, _LOW_2026, "2026-06-30", 66, cycle_ath=_ATH_2026)
    assert D3_TRIGGER_DRAWDOWN == 0.20
    assert r["deadlock"] is False, "新門檻沒解除死結，等於這次調整白做"
    # 可行區間非空：c1 下限 87,807 <= c3 上限 99,727
    assert r["price_req"] < _ATH_2026 * (1 - D3_TRIGGER_DRAWDOWN)
    # 但今天仍未觸發（c1/c2 都還沒到）—— 調門檻不等於馬上進場
    assert r["ok"] is False and r["c1"] is False and r["c2"] is False


def test_d3_misfire_2021_10_18_still_blocked_at_new_threshold():
    """紅線 3：放寬到 20% 後，2021-10-18 那次誤報仍必須被 c3 擋掉。

    當時：price 62,010、cycle ATH ≈63,600（距 ATH −2.5%）、低點 29,800。
    c1（+108%）與 c2 都成立，**只有 c3 能擋**——擋不住就會在大頂前一個月全押。
    """
    r = d3_status(62_010.0, 29_800.0, "2021-07-20", 90, cycle_ath=63_600.0)
    assert r["c1"] is True and r["c2"] is True, "前提：這次誤報 c1/c2 本來就會過"
    assert r["c3"] is False, "20% 門檻放行了 2021-10-18 誤報 —— 絕不可接受"
    assert r["ok"] is False


def test_d3_deadlock_clears_when_c3_relaxed():
    """同一組低點/ATH，門檻放寬就有解 —— 證明死結來自門檻不是資料。"""
    assert d3_status(80_986.0, _LOW_2026, "2026-06-30", 66,
                     cycle_ath=_ATH_2026, trigger_drawdown=0.30)["deadlock"] is True
    r25 = d3_status(80_986.0, _LOW_2026, "2026-06-30", 66,
                    cycle_ath=_ATH_2026, trigger_drawdown=0.25)
    assert r25["deadlock"] is False
    assert r25["price_req"] < _ATH_2026 * 0.75


def test_d3_deadlock_false_when_bear_is_deep_enough():
    """夠深的熊市（低點離 ATH 夠遠）不該被誤報成死結。"""
    r = d3_status(45_000.0, 30_000.0, "2026-01-01", 120, cycle_ath=100_000.0)
    assert r["deadlock"] is False
    assert r["ok"] is True                    # 且此時熊市結束本來就該成立


def test_d3_deadlock_is_none_without_cycle_ath():
    """沒傳 cycle_ath 就沒有 c3，也就談不上死結 —— 必須回 None 不是 False。"""
    r = d3_status(160.0, 100.0, "2026-01-01", 120)
    assert r["deadlock"] is None and r["deadlock_max_c3"] is None


def test_d3_thresholds_are_separate_parameters():
    """紅線 5：c3 與「找低點」必須是兩個獨立參數，改 c3 不可動到 find_bear_low。"""
    assert BEAR_DRAWDOWN == 0.30 and D3_TRIGGER_DRAWDOWN == 0.20
    assert BEAR_DRAWDOWN != D3_TRIGGER_DRAWDOWN, "拆參數的意義就在兩者可以不同"
    # find_bear_low 仍以 30% 為準：ATH 100 時，71 不算低點、69 才算
    assert find_bear_low([100.0, 71.0], 100.0) == (None, None)
    assert find_bear_low([100.0, 69.0], 100.0)[0] == 69.0


def test_d3_deadlock_does_not_change_verdict():
    """紅線 4：加了偵測之後，ok/c1/c2/c3 的判定必須與獨立算式一致。"""
    for px, days in ((80_986.0, 66), (95_000.0, 200), (60_000.0, 10)):
        r = d3_status(px, _LOW_2026, "2026-06-30", days, cycle_ath=_ATH_2026)
        # 用獨立算式重算一次，不重用 d3_status 的中間值
        exp_c1 = (px / _LOW_2026 - 1) >= 0.50
        exp_c2 = days >= 90
        exp_c3 = (px / _ATH_2026 - 1) <= -D3_TRIGGER_DRAWDOWN
        assert r["c1"] is exp_c1 and r["c2"] is exp_c2 and r["c3"] is exp_c3
        assert r["ok"] is bool(exp_c1 and exp_c2 and exp_c3)


# ── 第三把鑰匙：批次同日去重（2026-09-07）────────────────────────────────
# 前兩把是 lev_last_open_date（訊號日）與 lev_last_closed_date（關窗天數）。
# 第三條計數路徑 lev_batches_sent 原本沒有日期去重：sig 大幅領先 sent 時，
# 發完第 N 批後 sent+1、due 上移，若 sig 仍 >= 新 due，同一天的下一場就再發一批。
# 回測定義是「每 batch_days 個**訊號日**投 1/n」，一天投掉兩三批不在定義內。

def test_only_one_batch_per_calendar_day():
    """紅線：sig 大幅領先 sent 時，同一天跑三場也只能發一批。"""
    st = {"lev_window_open": True, "lev_signal_days": 40, "lev_batches_sent": 1,
          "lev_last_open_date": "2026-09-01"}
    fired = []
    for _ in range(3):                      # 同一天三場
        st, b, ev = advance_batches(st, True, "2026-09-01", BATCH_DAYS, BATCH_N)
        if b:
            fired.append(b)
    assert fired == [2], f"同一天只能發一批，實得 {fired}"
    assert st["lev_batches_sent"] == 2


def test_next_day_can_fire_next_batch():
    """同日去重不得卡死正常推進：隔天該發的還是要發。"""
    st = {"lev_window_open": True, "lev_signal_days": 40, "lev_batches_sent": 1,
          "lev_last_open_date": "2026-09-01"}
    st, b, _ = advance_batches(st, True, "2026-09-01", BATCH_DAYS, BATCH_N)
    assert b == 2
    st, b, _ = advance_batches(st, True, "2026-09-02", BATCH_DAYS, BATCH_N)
    assert b == 3, "隔天應能發第 3 批"


def test_first_batch_on_open_also_deduped():
    """開窗當天（open 事件）之後同日重跑，不得再發一批。"""
    st = {}
    st, b, ev = advance_batches(st, True, "2026-09-01", BATCH_DAYS, BATCH_N)
    assert (b, ev) == (1, "open")
    for _ in range(2):
        st, b2, _ev = advance_batches(st, True, "2026-09-01", BATCH_DAYS, BATCH_N)
        assert b2 is None, "低檔加碼成立當天的另外兩場不得再發批次"
    assert st["lev_batches_sent"] == 1


# ── 舊格式狀態遷移（2026-09-07）──────────────────────────────────────────

def test_legacy_closed_days_is_zeroed_once():
    """線上 artifact 接手時 lev_closed_days=38（數的是場次），必須歸零重算。

    同日去重只讓**往後**的計數正確，存量灌水值不會自己校正——照舊值續算的話
    WINDOW_RESET_DAYS=90 會提早約 19 天觸發，正是本次要修掉的那個病。
    """
    legacy = {"lev_window_open": False, "lev_closed_days": 38}     # 無 lev_last_closed_date
    st, _b, _ev = advance_batches(legacy, False, _iso(0), BATCH_DAYS, BATCH_N)
    assert st["lev_closed_days"] == 1, f"舊值應歸零後重新計第 1 天，實得 {st['lev_closed_days']}"
    assert st.get("lev_closed_days_migrated") is True, "遷移要留痕，方便事後對帳"
    # 遷移只做一次：之後照常一天加一
    st, _b, _ev = advance_batches(st, False, _iso(1), BATCH_DAYS, BATCH_N)
    assert st["lev_closed_days"] == 2


def test_new_format_state_is_not_migrated():
    """已是新格式（有 lev_last_closed_date）就不得再歸零，否則計數永遠回不到 90。"""
    st = {"lev_window_open": False, "lev_closed_days": 50,
          "lev_last_closed_date": _iso(0)}
    st, _b, _ev = advance_batches(st, False, _iso(1), BATCH_DAYS, BATCH_N)
    assert st["lev_closed_days"] == 51
    assert "lev_closed_days_migrated" not in st


# ── 一次性人工校正（2026-11-19 立）：使用者自主提前投一批，哨兵批號要對齊 ──
# 顯假值：窗口開啟日用 2099 年，不寫真實日期。
_ADJ = ({"id": "t_early", "window_start": "2099-01-01",
         "expect_sent": 1, "add_batches": 1, "add_signal_days": BATCH_DAYS},)


def _open_state(sig, sent=1):
    return {"lev_window_open": True, "lev_signal_days": sig, "lev_batches_sent": sent,
            "lev_window_start": "2099-01-01", "lev_last_open_date": _iso(0),
            "lev_last_batch_date": "2099-01-01"}


def test_manual_adjust_keeps_next_batch_on_original_due_day():
    """核心：校正後下一批要落在「原本第 2 批」的到期日，批號是 3。
    只加批數不加訊號日，下一批會延後整整 BATCH_DAYS 天——這就是要擋的錯。"""
    sig0 = 8
    # 對照組：不校正，哪一天會推下一批
    ref = _open_state(sig0)
    ref_day = None
    for i in range(1, 40):
        ref, b, _ev = advance_batches(ref, True, _iso(i), BATCH_DAYS, BATCH_N)
        if b:
            ref_day, ref_batch = i, b
            break
    assert ref_batch == 2

    st, done, skipped = apply_manual_adjustments(_open_state(sig0), _ADJ)
    assert done == ["t_early"] and skipped == []
    assert st["lev_batches_sent"] == 2 and st["lev_signal_days"] == sig0 + BATCH_DAYS
    for i in range(1, 40):
        st, b, _ev = advance_batches(st, True, _iso(i), BATCH_DAYS, BATCH_N)
        if b:
            assert (i, b) == (ref_day, 3), "校正後下一批應同一天到期、批號 +1"
            break
    else:
        raise AssertionError("校正後 40 個訊號日內都沒推下一批")


def test_manual_adjust_applies_only_once():
    st, done, _s = apply_manual_adjustments(_open_state(8), _ADJ)
    st2, done2, skipped2 = apply_manual_adjustments(st, _ADJ)
    assert done == ["t_early"] and done2 == [] and skipped2 == []
    assert st2["lev_batches_sent"] == 2 and st2["lev_signal_days"] == 8 + BATCH_DAYS


def test_manual_adjust_skips_when_state_does_not_match():
    """窗口開啟日或已投批數不符（狀態被重置、拿到舊 artifact）一律不動。"""
    for st0 in (_open_state(8, sent=2),
                dict(_open_state(8), lev_window_start="2099-02-01"),
                {}):
        st, done, skipped = apply_manual_adjustments(st0, _ADJ)
        assert done == [] and skipped == ["t_early"]
        assert st.get("lev_batches_sent") == st0.get("lev_batches_sent")
        assert st.get("lev_signal_days") == st0.get("lev_signal_days")
        assert "lev_manual_adjust_applied" not in st


def test_production_adjustment_is_well_formed():
    """config 裡的正式校正：欄位齊全、訊號日增量等於一個批次間隔。"""
    from config import LEVERAGE_MANUAL_ADJUSTMENTS, LEVERAGE_BATCH_DAYS
    ids = [a["id"] for a in LEVERAGE_MANUAL_ADJUSTMENTS]
    assert len(ids) == len(set(ids))
    for a in LEVERAGE_MANUAL_ADJUSTMENTS:
        assert set(a) == {"id", "window_start", "expect_sent", "add_batches", "add_signal_days"}
        assert a["add_signal_days"] == a["add_batches"] * LEVERAGE_BATCH_DAYS


# ── 規則一網格下限與批次推播行（2026-11-20 立；顯假值）──

def test_rule1_grid_floor_rounds_down_to_barrier():
    from core.leverage_window import rule1_grid_floor
    assert rule1_grid_floor(87_654.0, 5_000.0) == 85_000.0
    assert rule1_grid_floor(89_999.99, 5_000.0) == 85_000.0
    assert rule1_grid_floor(85_000.0, 5_000.0) == 85_000.0      # 剛好在關卡上不再往下
    assert rule1_grid_floor(84_999.0, 5_000.0) == 80_000.0
    assert rule1_grid_floor(None, 5_000.0) is None
    assert rule1_grid_floor(0, 5_000.0) is None


def test_batch_plan_lines():
    from core.leverage_window import batch_plan_lines
    t = "\n".join(batch_plan_lines(87_654.32, 3, 6, 5_000.0, 1.0074, 100))
    assert "剩餘 4 批（含本批）" in t
    assert "網格下限參考 $85,000" in t and "$87,654" in t and "自訂" in t
    assert f"網格上限 ${85_000 * 1.0074 ** 99:,.0f}" in t
    assert "1.0074^99" in t
    assert "馬丁" in t and "LIQ_BASE" in t
    assert "剩餘 1 批" in "\n".join(batch_plan_lines(87_654.32, 6, 6, 5_000.0, 1.0074, 100))
    gap = "\n".join(batch_plan_lines(None, 2, 6, 5_000.0, 1.0074, 100))
    assert "本波低點資料缺" in gap and "網格上限" not in gap


def test_grid_top_hits():
    """2026-12-01 網格破頂檢查點：收盤 > 上限才算（等於不算）；推過的台不重推；收盤缺值回空。"""
    from core.leverage_window import grid_top_hits
    tops = (("No.X", 99_999.0, 11_111.0), ("No.Y", 88_888.0, 22_222.0))
    assert grid_top_hits(88_888.0, tops, []) == []
    assert grid_top_hits(90_000.0, tops, []) == [("No.Y", 88_888.0, 22_222.0)]
    assert grid_top_hits(100_000.0, tops, ["No.Y"]) == [("No.X", 99_999.0, 11_111.0)]
    assert grid_top_hits(None, tops, []) == [] and grid_top_hits(100_000.0, (), []) == []


def test_d3_flag_stale_new_cycle():
    """2026-12-01：D3 確認後 cycle ATH 換新＝舊旗標屬上一週期；同日、較早、缺值、'N/A' 都不算。"""
    from core.leverage_window import d3_flag_stale
    assert d3_flag_stale(True, "2027-03-01", "2029-10-05") is True
    assert d3_flag_stale(True, "2027-03-01", "2027-03-01") is False
    assert d3_flag_stale(True, "2027-03-01", "2025-10-06") is False
    assert d3_flag_stale(False, "2027-03-01", "2029-10-05") is False
    assert d3_flag_stale(True, None, "2029-10-05") is False
    assert d3_flag_stale(True, "2027-03-01", "N/A") is False


def test_batch_plan_lines_leverage_and_martin_deadline():
    """2026-12-01 拍板第 4 批起 2.5X（PREREG-H4）；2026-12-07 No.7 強平後改回六批全 2X；
    剩 2 批時兩台馬丁全平（SOP 步驟 3）。"""
    from core.leverage_window import batch_plan_lines, batch_leverage
    def t(b):
        return "\n".join(batch_plan_lines(87_654.32, b, 6, 5_000.0, 1.0074, 100))
    for b in range(1, 7):
        assert batch_leverage(b) == ("2X", 0.667), b
        assert "槓桿 2X" in t(b) and "2.5X" not in t(b) and "x 0.667" in t(b), b
    # 逆合約做多、無額外保證金：強平/開單價＝L/(L+1)，常數要跟式子對得上
    assert round(2 / 3, 3) == 0.667 and round(2.5 / 3.5, 3) == 0.714
    assert "先平馬1" in t(4) and "兩台馬丁全平" not in t(4)
    assert "兩台馬丁全平" in t(5) and "先平馬1" not in t(5)
    assert "兩台馬丁全平" not in t(6) and "先平馬1" not in t(6) and "應已在剩 2 批時全平" in t(6)
