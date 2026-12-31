# -*- coding: utf-8 -*-
"""
core/leverage_window.py — 升槓桿窗口與熊底確認的單一真實來源（2026-08-25 立）。

三處共用：scripts/daily_line_notify.py（LINE 哨兵）、BTC_WATCH.py（終端機視覺化）、
未來的 dashboard。數字正本：vault
`Literature Note\\01 Crypto\\1a BTC部位SOP.md`（2026-08-26 更名並移入 Literature Note，
原放 `Work\\BTC幣本位網格去留評估\\`、原名「升槓桿窗口執行清單」；附錄 B／D-1）。

本模組只做純計算，不做 IO、不推播，方便測試對拍。

── 為何要有 signal_days ─────────────────────────────────────────────────
分批回測（`D1_batching.py:24-31` 的 `i = k*gap`）的 gap 是**訊號日**索引，
不是日曆日：閘門暫時不成立的日子只是不計數，不會重置建構。
2026-08-23 版哨兵用「日曆日 + 開窗即重置 lev_batches_sent=1」，兩者不一致——
歷史上 2018 那段窗口被 2~6 天的小反彈切成 7 截，實作會重置 6 次、六批永遠投不完。
本模組改為累計 signal_days，close 不清零，只有離開整個熊市階段才重置。

── 與回測差一個訊號日（已知，2026-12-26 使用者拍板維持）────────────────────
回測 `i = k*gap` 從 0 起算：第 2 批落在第 15 個訊號日；本模組 `due = sent*batch_days`
從 1 起算：第 14 個就推。第 2～6 批都早一個訊號日。只註明，不改節奏。
"""
from __future__ import annotations

# 連續關窗超過此**日曆天數**，視為換一個熊市階段 → 批次計數歸零。
# ⚠️ 單位是「天」不是「哨兵場次」：每日推播 workflow 一天跑三場（台北 09:23/13:39/18:27），
#    2026-09-07 修正前 `lev_closed_days` 在關窗那條沒有同日去重、每跑一場就 +1，
#    等於一天加 3 —— 90 天的門檻實際 30 個日曆天就到，會把「窗口暫時關掉、之後續接」
#    誤判成「換一個熊市階段」而重頭投第 1 批（同一個熊市可能投超過 6 批）。
#    實證：狀態 artifact 2026-08-25 為 2、2026-09-06 為 38，相隔 12 天恰好 +36＝12×3。
WINDOW_RESET_DAYS = 90
BEAR_DRAWDOWN = 0.30     # 「自 ATH 已跌逾 30%」之後才開始評判熊底（與回測同定義）

# D3 觸發當下的 c3 門檻。**2026-09-04 自 BEAR_DRAWDOWN 拆出並由 30% 調為 20%。**
#
# 為什麼要拆：原本 c3 直接重用 BEAR_DRAWDOWN，理由是「不引入新參數」。但這兩者管的
# 是不同的事——BEAR_DRAWDOWN 是「何時開始找低點」的資料前處理，c3 是「觸發當下仍在
# 熊市」的閘門，合理值不同。共用的副作用是**死結**：c1 要求 price >= low x 1.5、
# c3 要求 price <= ath x (1-c3)，當本輪熊市夠淺時兩者可行區間是空集合，D3 永遠不可能
# 成立。逐日重放 2017-08~2026-09，c3=30% 下共 594 天處於死結（含 2025-11-20 起至今）。
#
# 為什麼是 20%：
#   * **期望值選不出門檻**——以 BTC 幣數計價、H=730 天重放，c3 >= 2.5% 之後 E[幣數]
#     完全平坦（1.832x，到小數第三位相同）；只有 < 2.5% 會崩到 1.582x（2021-10-18
#     誤報漏進來、該輪強平）。門檻只能用結構理由選，不能用 EV 選。
#   * **20% 是死結曲線的膝點**：死結天數 20%→141、25%→382、30%→594；往下走則平緩
#     （20%→5% 只再省 39 天）。
#   * **誤報安全邊際 8 倍**：擋掉 2021-10-18 只需 2.5%。
#   * 歷史觸發集合：20% 下為 2019-04-02／2020-04-02／2023-02-19／2024-02-20，
#     多出的 2024-02-20 是 2023-02-19 確認後 456 天的重複觸發，生產端 `d3_confirmed`
#     只推一次，擋不擋都無害。
# 完整證據 → vault `Literature Note\\01 Crypto\\1b 熊市結束死結與 c3 門檻研究.md`。
D3_TRIGGER_DRAWDOWN = 0.20


def find_bear_low(closes, ath_value, start_pos=0, drawdown=BEAR_DRAWDOWN):
    """自 ATH 之後、且「已跌逾 drawdown」的區間裡找最低收盤。

    回傳 `(低點收盤, 低點在 closes 的位置)`；區間內沒有任何一天跌破門檻就回 `(None, None)`。
    不加這道跌幅門檻的話，熊市初期價格還在高檔就會被當成「低點」而誤判 D3。

    **只回位置不回天數**是刻意的：「距低點天數」的基準由呼叫端決定——BTC_WATCH 與
    daily_line_notify 都走 `core.sentinel_board.since_ath_fields`（日曆天、只看收完的日線）。
    注意兩邊的 closes 不同源：BTC_WATCH 是 Binance 永續（fapi）日 K，
    daily_line_notify 是 Cow DB 現貨合成日線。本函式只負責「30% 門檻 + 取最低」這段邏輯。
    """
    if ath_value is None or closes is None or len(closes) == 0:
        return None, None
    thresh = float(ath_value) * (1.0 - drawdown)
    lo_val, lo_pos = None, None
    for i in range(max(0, int(start_pos)), len(closes)):
        c = closes[i]
        if c is None or c > thresh:
            continue
        c = float(c)
        if lo_val is None or c < lo_val:      # 嚴格小於 → 同值取最早，與 idxmin 一致
            lo_val, lo_pos = c, i
    if lo_pos is None:
        return None, None
    return lo_val, lo_pos


def gate_status(ahr999, days_since_ath, ahr_max, min_days):
    """兩道閘門的當下狀態。回傳 dict；缺值時 ok=None（不可判定）。"""
    if ahr999 is None or days_since_ath is None:
        return {"ok": None, "g1": None, "g2": None,
                "ahr": ahr999, "dath": days_since_ath}
    g1 = ahr999 < ahr_max
    g2 = days_since_ath >= min_days
    return {"ok": bool(g1 and g2), "g1": bool(g1), "g2": bool(g2),
            "ahr": float(ahr999), "dath": int(days_since_ath)}


def trigger_price(price, ahr999, ahr_max):
    """瞬間跌到位時、AHR999 觸及門檻所需的價位。

    AHR999 = (P/SMA200) x (P/PowerLaw) 對 P 是二次式，故在 SMA200 與冪律線
    視為不變的短期近似下：P* = P x sqrt(ahr_max / ahr)。
    ⚠️ 這是**下界**：真跌下去 SMA200 會跟著下移、使 AHR999 降得比二次式慢，
    實際觸發價會比本值高（跌得越慢差越多）。用於顯示「還差多少」的量級，不作為下單價。
    """
    if not price or not ahr999 or ahr999 <= 0 or ahr_max <= 0:
        return None
    return float(price) * (float(ahr_max) / float(ahr999)) ** 0.5


def _migrate_legacy_closed_days(s):
    """一次性遷移：把 2026-09-07 之前那份「數場次」的 lev_closed_days 歸零。

    為什麼需要：同日去重只讓**往後**的計數恢復成日曆天，**存量灌水值不會自己校正**。
    線上 artifact 接手時是 38（實際關窗約 19 個日曆天），照舊值續算的話
    WINDOW_RESET_DAYS=90 會提早 19 天觸發，正是本次要修掉的那個病。

    辨識法：舊格式**沒有** lev_last_closed_date 這個鍵，而 lev_closed_days > 0。
    兩者同時成立就是舊狀態，且**只會發生一次**（本函式跑完就補上該鍵）。

    為什麼歸零而不是還原成真實天數：舊值是「場次數」，而每天幾場會隨 workflow
    排程改動（曾是 3 場，未來可能不同），**除不回去**——猜一個係數等於製造另一個
    無法驗證的數字。歸零的偏差方向是安全的：reset 只會**晚到**不會早到，
    而早到才是會弄丟批次連續性的那一邊（晚到只是多等幾天才視為換熊市階段）。
    """
    if s.get("lev_closed_days") and "lev_last_closed_date" not in s:
        s = dict(s)
        s["lev_closed_days"] = 0
        s["lev_closed_days_migrated"] = True   # 留痕，方便事後對帳
    return s


def advance_batches(state, is_open, today_iso, batch_days, batch_count):
    """依『訊號日』推進分批計數。回傳 (新 state, 該發第幾批 or None, 事件)。

    事件字串：'open'（關→開）／'batch'（窗口內到期）／'close'（開→關）／None。
    state 需含（皆可缺）：lev_window_open、lev_signal_days、lev_batches_sent、
    lev_window_start、lev_last_open_date、lev_closed_days、lev_last_closed_date。

    **同日重跑一律不重複計數，開窗與關窗兩條都是**（去重鍵分別為 lev_last_open_date
    與 lev_last_closed_date）——少了任何一邊，該邊的計數器就會變成「數場次」而不是
    「數天」（關窗那條在 2026-09-07 之前正是如此，實證見頂端 WINDOW_RESET_DAYS 註解）。
    """
    s = dict(state or {})
    s = _migrate_legacy_closed_days(s)
    was_open = bool(s.get("lev_window_open"))
    sig = int(s.get("lev_signal_days") or 0)
    sent = int(s.get("lev_batches_sent") or 0)
    closed_days = int(s.get("lev_closed_days") or 0)

    if is_open:
        # 同一天重複跑不重複計數（去重靠 lev_last_open_date）
        if s.get("lev_last_open_date") != today_iso:
            sig += 1
            s["lev_last_open_date"] = today_iso
        s["lev_signal_days"] = sig
        s["lev_closed_days"] = 0
        s["lev_window_open"] = True
        # 一天最多發一批（去重靠 lev_last_batch_date）。缺這道閘門時，
        # sig 大幅領先 sent 的狀態會在同一天連發多批：發完第 N 批後 sent+1、
        # due 隨之上移，若 sig 仍 >= 新的 due，同場次之後的下一場就再發一批。
        # 回測定義是「每 batch_days 個**訊號日**投 1/n」，一天投掉兩三批不在定義內。
        batched_today = (s.get("lev_last_batch_date") == today_iso)
        if not was_open:
            s.setdefault("lev_window_start", today_iso)
            if sent == 0:
                if batched_today:
                    return s, None, None
                s["lev_batches_sent"] = 1
                s["lev_last_batch_date"] = today_iso
                return s, 1, "open"
            # 窗口重開但批次已在進行 → 不重置，續接（本模組與舊版最大差異）
            return s, None, "reopen"
        due = sent * batch_days
        if sent < batch_count and sig >= due and not batched_today:
            s["lev_batches_sent"] = sent + 1
            s["lev_last_batch_date"] = today_iso
            return s, sent + 1, "batch"
        return s, None, None

    # 關窗
    s["lev_window_open"] = False
    if was_open:
        s["lev_closed_days"] = 1
        s["lev_last_closed_date"] = today_iso
        return s, None, "close"
    # 同一天重複跑不重複計數（與上方開窗那條對稱，去重靠 lev_last_closed_date）。
    # 缺這一段的後果與實證數字，見本檔頂端 WINDOW_RESET_DAYS 的註解（唯一正本，勿在此重述）。
    if s.get("lev_last_closed_date") == today_iso:
        return s, None, None
    closed_days += 1
    s["lev_closed_days"] = closed_days
    s["lev_last_closed_date"] = today_iso
    if closed_days > WINDOW_RESET_DAYS and sig > 0:
        s["lev_signal_days"] = 0
        s["lev_batches_sent"] = 0
        s.pop("lev_window_start", None)
        return s, None, "reset"
    return s, None, None


def apply_manual_adjustments(state, adjustments):
    """一次性人工校正分批計數（2026-11-19 立）。回傳 (新 state, 已套用 id 清單, 略過 id 清單)。

    為什麼需要：使用者自主提前投了一批（哨兵不知道），批號會從此少一號。
    只把 lev_batches_sent +1 不夠——下一批到期是 sent × batch_days，會往後延一整個間隔；
    所以訊號日要同步加上 add_signal_days，下一批才會留在原本的到期日。

    每筆 adjustment：id／window_start／expect_sent／add_batches／add_signal_days。
    **守門**：窗口開啟日與已投批數都要等於預期才套用——狀態被重置、artifact 拿到舊檔、
    或已經被別的方式改過時一律略過，不猜。
    **只套一次**：套過的 id 記在 lev_manual_adjust_applied，同日重跑或之後每天都不會再加。
    """
    s = dict(state or {})
    applied = list(s.get("lev_manual_adjust_applied") or [])
    done, skipped = [], []
    for adj in adjustments or ():
        aid = adj["id"]
        if aid in applied:
            continue
        sent = int(s.get("lev_batches_sent") or 0)
        if s.get("lev_window_start") != adj["window_start"] or sent != adj["expect_sent"]:
            skipped.append(aid)
            continue
        s["lev_batches_sent"] = sent + int(adj["add_batches"])
        s["lev_signal_days"] = int(s.get("lev_signal_days") or 0) + int(adj["add_signal_days"])
        applied.append(aid)
        done.append(aid)
    if done:
        s["lev_manual_adjust_applied"] = applied
    return s, done, skipped


def d3_status(current_price, low_since, low_date_iso, days_since_low,
              rebound_req=0.50, days_req=90, cycle_ath=None,
              trigger_drawdown=D3_TRIGGER_DRAWDOWN):
    """熊底確認（D3＝PREREG 預簽定義 c1＋c2，**再加 SOP 追加的 c3**）：自最低點反彈 >= 50% 且距最低點 >= 90 天。

    ⚠ PREREG（`_governance\\PREREG-season-falsification.md`）的熊底確認「唯一定義」只有 c1＋c2；
    c3 是 SOP 為擋 2021-10-18 型誤報追加的閘門。PREREG 評判只看 c1＋c2，PREREG 不動（要改就作廢重簽）。
    （2026-11-20 補註，余力 D 紅隊 D3 No.14）

    回測（三次熊底、限「自 ATH 已跌逾 30%」後才評判）：中位延遲 +99 天、
    **提早喊底 0/2**；而「站回 200 週均線」「自低點彈 30%」等快訊號提早 51~304 天、
    觸發價比真底高 40~197%。故採用 D3、不自創更快的條件。

    ── c3：仍在熊市（2026-08-25 新增）────────────────────────────────────────
    原定義只要求「過去存在一個自 ATH 跌逾 30% 的低點」，**沒有要求觸發當下仍在熊市**。
    用生產的 season_forecast.cycle_ath 逐日重放，D3 歷史觸發 5 次，其中
    **2021-10-18 在 62,010 觸發、距 cycle ATH 僅 −2.5%**，一個月後見 69k 大頂，
    隨後跌至 15,781（−74.6%）並於 2022-05-11 跌破當時所用的低點 ——
    照 SOP 那天要把全部 USDT 換成現貨，是最糟的時點。

    分辨點（觸發當下距 cycle ATH）——⚠️ 數字依重放的去重規則而異，兩種都列，結論一致：
        以「同輪只記首次（365 日去重）」重放：−74.6% / −64.4% / −64.1% / −22.6%
        以「不去重、逐次記錄」重放：        −74.6% / −70.8% / −64.1% / −64.3%
        誤報一律是 **−2.5%** —— **唯一在 ATH 附近觸發的那次**。
    ⚠️ 誠實標註：上面 −22.6% 那次（2024-02-20）**會被本閘門一併擋掉**，
       它是 2023-02-19 已確認底部之後 456 天的重複觸發；生產端哨兵只推一次
       （狀態 d3_confirmed），擋掉重複觸發無害。所以不是「完全分離」，
       而是「誤報一定被擋、被擋的另一次是無害的重複觸發」。
    → 加一道「觸發當下仍需距 cycle ATH >= trigger_drawdown」的閘門。

    ⚠️ **2026-09-04 更正：原本這裡重用 BEAR_DRAWDOWN(30%)「不引入新參數」，該決定已被推翻。**
    重用造成 c1 與 c3 互斥的**死結**（見下方死結偵測段），且 BEAR_DRAWDOWN 管的是
    「何時開始找低點」、c3 管的是「觸發當下仍在熊市」，本來就是兩件事。
    現已拆為獨立的 `D3_TRIGGER_DRAWDOWN = 0.20`（模組頂端有完整選值理由）。
    `find_bear_low` 仍用 BEAR_DRAWDOWN(30%)，**不受本次調整影響**。

    ── c3 門檻怎麼選（2026-09-04）──────────────────────────────────────────
    **不能用期望值選**：以 BTC 幣數計價、H=730 天重放四個週期，c3 >= 2.5% 之後
    E[幣數] 完全平坦（1.832x，到小數第三位相同），只有 < 2.5% 崩到 1.582x。
    平坦的原因是門檻唯一改變的 2024-02-20 排在同週期 2023-02-19 之後，
    而生產端只推一次 —— **門檻改了，實際動作的那一次沒變**。
    且整條曲線的台階由**單一事件**（2021-10-18 誤報）決定、n=4 週期，
    這個樣本數不足以分辨 20%/25%/30%。故改用結構理由（死結頻率 vs 誤報邊際）選 20%。
    完整掃描 → vault `Literature Note\\01 Crypto\\1b 熊市結束死結與 c3 門檻研究.md`。

    cycle_ath=None → 不套用 c3（向後相容；但生產端一律要傳，否則等於沒有這道閘門）。
    """
    if not low_since or not current_price:
        return {"ok": None}
    cur = float(current_price)
    reb = cur / float(low_since) - 1.0
    c1 = reb >= rebound_req
    c2 = (days_since_low or 0) >= days_req
    dd = None
    c3 = True
    if cycle_ath:
        dd = cur / float(cycle_ath) - 1.0
        c3 = dd <= -float(trigger_drawdown)

    # ── 死結偵測（2026-09-04 新增）────────────────────────────────────────
    # c1 要求 price >= low x (1+rebound_req)；c3 要求 price <= ath x (1-trigger_drawdown)。
    # 這兩條的可行區間會是**空集合**——當本輪熊市夠淺（低點離 ATH 不夠遠）時，
    # 「從低點彈 50%」的價位已經漲出「距 ATH c3%」的熊市定義，D3 永遠不可能成立。
    # 逐日重放 2017-08~2026-09：c3=30%（舊值）下共 594 天處於此狀態，c3=20%（現值）降到 141 天
    # （2021-05~10、2021-12~2022-05、2025-11-20 起至今），**而哨兵從未說過**
    # ——它只報「反彈不足／天數不足」，看起來像是還在等，其實是等不到。
    # 這裡只**偵測與揭露**，不改變任何判定：ok 的計算完全不受影響。
    #   deadlock          : 目前 c1 與 c3 是否互斥
    #   deadlock_max_c3   : 要讓兩者有解，c3 門檻最大只能設到多少（1 - (1+reb_req)*low/ath）
    deadlock, max_c3 = None, None
    if cycle_ath:
        ath_f = float(cycle_ath)
        c1_floor = float(low_since) * (1.0 + rebound_req)   # c1 的最低可行價
        c3_ceil = ath_f * (1.0 - float(trigger_drawdown))      # c3 的最高可行價
        deadlock = bool(c1_floor > c3_ceil)
        max_c3 = 1.0 - (1.0 + rebound_req) * float(low_since) / ath_f

    return {
        "ok": bool(c1 and c2 and c3), "c1": bool(c1), "c2": bool(c2), "c3": bool(c3),
        "rebound": reb, "rebound_req": rebound_req,
        "days": int(days_since_low or 0), "days_req": days_req,
        "low": float(low_since), "low_date": low_date_iso,
        "price_req": float(low_since) * (1.0 + rebound_req),
        "drawdown_from_ath": dd, "drawdown_req": -float(trigger_drawdown),
        "cycle_ath": (None if cycle_ath is None else float(cycle_ath)),
        "deadlock": deadlock, "deadlock_max_c3": max_c3,
    }


def compact_rows(gate, d3, price, ahr_max, min_days, batch_days=None,
                 sent=None, batch_count=None, signal_days=None):
    """兩行橫向摘要（給 BTC_WATCH 的即時行情區用，不另開面板佔垂直高度）。"""
    def ok(b):
        return "OK" if b else "--"

    rows = []
    if gate.get("ok") is None:
        rows.append("  低檔加碼      AHR999/距ATH 缺值，無法判定")
    else:
        tp = trigger_price(price, gate["ahr"], ahr_max)
        if gate["ok"]:
            # 開窗態的尾段必須夠短：兩欄面板把版面下限壓在 2*_MIN_COL_W+2，
            # 這兩行是塞在「即時行情」全寬區的閒置橫向空間裡，超寬就會撐開整個畫面。
            tail = "成立"
            if sent is not None and batch_count:
                tail += " {}/{}批".format(sent, batch_count)
            if signal_days is not None and batch_days:
                tail += "  訊號日 {}/{}".format(
                    signal_days, (sent or 0) * batch_days)
        elif tp and price:
            tail = "未成立  需 {:+.1f}% -> ${:,.0f}".format(
                (tp / price - 1.0) * 100.0, tp)
        else:
            tail = "未成立"
        rows.append(
            "  低檔加碼      AHR999 {:.3f} [{}]<{:.2f}   距ATH {}天 [{}]>={}   {}".format(
                gate["ahr"], ok(gate["g1"]), ahr_max,
                gate["dath"], ok(gate["g2"]), min_days, tail))
    if d3.get("ok") is None:
        rows.append("  熊市結束      低點資料不足")
    else:
        # 一定要把「低點的價與日期」印出來：反彈幅度與 price_req 都是相對它算的，
        # 少了這個錨點，讀者會把 price_req 誤讀成「熊底要在這個價位」（實際是
        # 「站上這個價才算確認那個低點是真底」）。2026-08-25 使用者實際踩過這個誤解。
        d = d3.get("low_date") or ""
        rows.append(
            "  熊市結束      低點 ${:,.0f} ({})  自低點 {:+.1f}% [{}]>=+{:.0f}%"
            "（需 ${:,.0f}）  距今 {}天 [{}]>={}".format(
                d3["low"], d[5:] if len(d) >= 10 else d,
                d3["rebound"] * 100, ok(d3["c1"]), d3["rebound_req"] * 100,
                d3["price_req"], d3["days"], ok(d3["c2"]), d3["days_req"]))
    return rows


def rule1_grid_floor(low, round_usd):
    """規則一：網格下限＝前波新低往下抓整數——推播用的參考值（round_usd 的倍數）。

    使用者自訂下限、不是固定公式（2026-11-20 使用者：「我只是抓整數」），
    本函式只給一個與過去抓法一致的參考值。

    低點剛好落在關卡上照樣取該關卡——「下方」指不高於新低。
    low 缺值或非正數回 None（呼叫端要改推「自己照規則一算」）。
    """
    if low is None or round_usd is None or float(low) <= 0 or float(round_usd) <= 0:
        return None
    step = float(round_usd)
    return float(int(float(low) // step)) * step


def grid_upper(lower, grid_step, grid_count):
    """規則二：等比網格上限＝下限 x grid_step^(grid_count − 1)。

    派網 App 的「格數 N」＝N 條價格線＝**N−1 個間距**（2026-11-13 實測：100 格網格的
    App 掛單相鄰比＝(上限/下限)^(1/99)）。舊式 ^N 多算一格，上限偏高約 0.74%
    （2026-11-20 余力 C 事實對齊 C1 No.4 更正，finance-calc-reviewer 獨立驗算一致）。
    """
    return float(lower) * (float(grid_step) ** (int(grid_count) - 1))


def grid_upper_label(grid_step, grid_count):
    """推播用的公式字樣，與 grid_upper 同步（例：`下限 x 1.0074^99`）。"""
    return f"下限 x {grid_step}^{int(grid_count) - 1}"


def batch_plan_lines(low, batch, n, round_usd, grid_step, grid_count):
    """情境一批次推播的「這批怎麼開」行（純函數供測試；2026-11-20 立）。

    正本：vault「1a BTC部位SOP」情境一步驟 3、4、6 與〈部署期間與之後的定投〉階段 1。
    B 與定投到帳量只有使用者知道（Cow 不讀部位），所以金額只給除數、不給數字。
    文字一律不放真實部位數字（本檔進公開版控）。
    """
    remaining = max(1, int(n) - int(batch) + 1)
    lines = [f"這批金額＝(剩餘 B＋已到帳定投) ÷ 剩餘 {remaining} 批（含本批）"]
    floor = rule1_grid_floor(low, round_usd)
    if floor is None:
        lines.append("網格下限：本波低點資料缺，照規則一自己抓（前波新低往下抓整數）")
    else:
        upper = grid_upper(floor, grid_step, grid_count)
        lines.append(f"網格下限參考 ${floor:,.0f}（本波低點 ${float(low):,.0f} 往下抓整數，"
                     "規則一；實際由你自訂）")
        lines.append(f"網格上限 ${upper:,.0f}（參考{grid_upper_label(grid_step, grid_count)}，"
                     f"{int(grid_count)} 格＝{int(grid_count) - 1} 個間距，等比）")
    lev, mult = batch_leverage(batch)
    lines.insert(1, f"槓桿 {lev} 無額外保證金，強平粗估＝開單價 x {mult}（開單後以 App 為準）")
    # 2026-12-04：Cow 不知道馬丁開關（不讀部位），文字一律寫成「若還開著」；
    # 已平倉時 BTC 留在現貨，防守階梯改「從現貨撥」，等批次用掉那筆才拿掉該階。
    if remaining == 2:
        lines.append("馬丁（若還開著）：本批＝剩 2 批，兩台馬丁全平（SOP 步驟 3 最晚點，不論盈虧）")
    elif remaining > 2:
        lines.append("馬丁（若還開著）：現貨不夠開滿這批 -> 先平馬1 補缺口（SOP 步驟 3）；夠就可再延後")
    else:
        lines.append("馬丁（若還開著）：照 SOP 步驟 3 應已在剩 2 批時全平；還沒平就現在全平")
    lines += [
        "  馬丁平倉的 BTC 併入剩餘 B；這批用到那筆 BTC 時，把 Cow 防守階梯對應那一階拿掉、"
        "更新 secret、跑指紋驗證（SOP 步驟 6）",
        "開單後：讀 App 實際強平價；比現行防守那台更高 -> 改 LIQ_BASE 與階梯",
    ]
    return lines


# 2026-12-01 使用者拍板（Cow PREREG-H4、LEDGER-hypothesis H-4）：情境一第 4 批起改 2.5X。
# 強平粗估沿用 2X 的名義式 L/(L+1)（2X＝0.667）→ 2.5X＝0.714；只是數量級，開單後以 App 為準。
# 2026-12-07 使用者拍板：No.7 於 12-05 插針強平後，第 4 批先改回 2X（「禮拜六突然插針嚇到我了」）；
#   同日再拍板「5、6批都用2X」→ 六批全 2X。起點設 7（＝超出 6 批）讓 2.5X 分支不再觸發，
#   機制保留以便日後重新登記假說時沿用，不刪常數。
LATE_BATCH_FROM = 7
LATE_BATCH_LEVERAGE = ("2.5X", 0.714)
EARLY_BATCH_LEVERAGE = ("2X", 0.667)


def d3_flag_stale(confirmed, confirmed_date, cycle_ath_date):
    """D3 已確認旗標是否屬於上一個週期（2026-12-01；H1 回測審查「實盤哨兵缺口」）。

    旗標原本只有 F-6 誤報會清；D3 確認後若 cycle ATH 日期晚於確認日，代表已進下一輪週期，
    舊旗標會讓情境一升槓桿哨兵整輪靜音。cycle ATH＝「當前減半日以後的最高收盤」，所以實際觸發條件是
    「創新高，或已過下一次減半日」（減半當天 cycle ATH 日期重置）。日期非 ISO（如 'N/A'）一律回 False。
    """
    if not confirmed or not confirmed_date or not cycle_ath_date:
        return False
    a, c = str(cycle_ath_date)[:10], str(confirmed_date)[:10]
    if len(a) != 10 or len(c) != 10 or a[4] != '-' or c[4] != '-':
        return False
    return a > c


def grid_top_hits(close, grid_tops, notified):
    """網格破頂檢查點（2026-12-01；SOP〈二、日常 SOP〉「網格破頂檢查點」、Cow LEDGER-hypothesis H-2）。

    grid_tops＝[(名稱, 區間上限, App 強平價), ...]；收完日線收盤 > 上限、且還沒推過的台回傳清單。
    只提醒「記下強平價、下一輪頂確認時叫 taian 算」，不自動出場（H-1 已否決 A＋B）。
    """
    if close is None:
        return []
    done = set(notified or ())
    return [(n, float(u), float(l)) for n, u, l in (grid_tops or ())
            if n not in done and float(close) > float(u)]


def batch_leverage(batch):
    """第 batch 批的槓桿與強平粗估倍數（純函數供測試）。"""
    return LATE_BATCH_LEVERAGE if int(batch) >= LATE_BATCH_FROM else EARLY_BATCH_LEVERAGE


def d3_grid_plan(lower_bound, open_price, grid_step, grid_count, liq_mult):
    """D3 觸發後的 2X 網格參數（`1a BTC部位SOP.md` 情境二 F-2）。

    下限＝前波新低本身；上限＝grid_upper（下限 x grid_step^(grid_count−1)）；強平價為**粗估**
    （開單價 x liq_mult）。⚠️ liq_mult 不可信到能省略 App 覆蓋這一步——
    No.6 名義 L 該是 0.667、App 實際強平價落在 0.554（見 config_private.py 附註），
    差距達 17%。本函式只給「先算個數量級」的估算，開單後仍必須讀 App 訂單詳情
    的實際強平價比對，差 > 1% 就停下（SOP 步驟 5，本函式不重複那段流程）。
    """
    if lower_bound is None or open_price is None:
        return None
    lower = float(lower_bound)
    upper = grid_upper(lower, grid_step, grid_count)
    return {
        "lower": lower,
        "upper": upper,
        "grid_count": int(grid_count),
        "liq_estimate": float(open_price) * float(liq_mult),
    }
