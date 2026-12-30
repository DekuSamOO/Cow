"""
tests/radar_eval_standard.py
逃頂／抄底雷達評估標準 — **單一真實來源**（2026-08-26 立）

規格正本：vault `Github\\Cow\\雷達評估標準.md`。本檔是它的可執行版本。
任何評估腳本一律 import 這裡的常數與函式，**不要各自複製一份 0.18**——
三套回測腳本抄同一個固定門檻、卻在三個波動天差地遠的市場上使用，正是本標準要修的問題。

核心：事件門檻改用「該標的自身的波動倍數」，precision 一律附隨機基準率。
"""
import numpy as np
import pandas as pd

# ── 事件定義（規格 No.2）────────────────────────────────────────────────────
ORDER = 10              # swing 視窗（±交易日），沿用既有腳本，改了舊結論全部不可比
H = 60                  # 前瞻視窗（交易日）
VOL_LOOKBACK = 252      # 估波動的回看視窗
K_TOP = 1.30            # 頂側倍數 → 跨標的中位 1.55 次/年
K_BOT = 1.90            # 底側倍數 → 跨標的中位 1.50 次/年（底側較鬆是因標的長期向上漂移）

# ── 決策視窗（規格 No.4）────────────────────────────────────────────────────
LEAD = 30               # 訊號要在事件前 LEAD 日內響過才算抓到
GRACE = 7               # 底側容許遲到（買晚一點可以，買早了就套）；頂側為 0
LEAD_NEAR = 7           # 底側較嚴的抓到率：前 7 日內響才算（提前 20～30 日買進多半先套牢）
SIGNAL_GAP = 7          # 相鄰觸發日相隔幾天內算同一次訊號（沿用 GRACE 的數值，未擬合）


def realized_sigma_h(close: pd.Series, h: int = H, lookback: int = VOL_LOOKBACK) -> pd.Series:
    """PiT 的 h 日已實現波動（比例）。只用 t 之前的資料，無前視。"""
    r = np.log(close).diff()
    return r.rolling(lookback).std() * np.sqrt(h)


def swing_events(close, is_top: bool, sigma_h=None, k=None,
                 fixed_move=None, order: int = ORDER, horizon: int = H) -> list:
    """swing 極值 + 其後 horizon 日反向幅度達標 → 事件索引清單。

    sigma_h + k：波動標準化門檻（**本標準的正式作法**）。
    fixed_move ：固定百分比門檻，僅供與舊口徑對拍用，**不得作為新結論的依據**。
    """
    v = np.asarray(close, float)
    n = len(v)
    if fixed_move is not None:
        thr = np.full(n, float(fixed_move))
    else:
        # 展開寫，勿改回巢狀三元式：`K_TOP if is_top else K_BOT if k is None else k`
        # 會被解析成 `K_TOP if is_top else (K_BOT if k is None else k)`，
        # is_top=True 時**傳入的 k 會被整個忽略**（2026-08-26 實測：k 從 1.3 掃到 3.5，
        # 頂側事件數紋風不動 9 次，就是這個優先序）。
        if k is None:
            kk = K_TOP if is_top else K_BOT
        else:
            kk = float(k)
        thr = np.asarray(sigma_h, float) * kk
    out = []
    # 尾端不足 horizon 日前瞻窗的樣本尚未走完評估期，截斷上限避免漏標未完成轉折（C1-5）
    end = min(n - order, n - horizon)
    for i in range(order, end):
        t = thr[i]
        if not np.isfinite(t) or t <= 0 or not np.isfinite(v[i]) or v[i] <= 0:
            continue
        # 平頂／平底去重：同一視窗半徑內同價雙極值只記首次，避免重複計為兩次事件且不抹除平頂（C1-5）
        if out and i - out[-1] <= order:
            continue
        w = v[i - order:i + order + 1]
        ext = np.nanmax(w) if is_top else np.nanmin(w)
        if v[i] != ext:
            continue
        fwd = v[i + 1:i + 1 + horizon]
        if len(fwd) < horizon or not np.isfinite(fwd).any():
            continue
        mv = (np.nanmin(fwd) / v[i] - 1) if is_top else (np.nanmax(fwd) / v[i] - 1)
        if (mv <= -t) if is_top else (mv >= t):
            out.append(i)
    return out


def event_window_mask(events: list, n: int, is_top: bool) -> np.ndarray:
    """事件視窗布林遮罩：頂 [e-LEAD, e]、底 [e-LEAD, e+GRACE]。"""
    m = np.zeros(n, bool)
    g = 0 if is_top else GRACE
    for e in events:
        m[max(0, e - LEAD):min(n, e + g + 1)] = True
    return m


def eval_valid_mask(n: int, sigma_h=None, horizon: int = H) -> np.ndarray:
    """可評估樣本遮罩：剔除波動率未暖機（sigma_h 為 NaN 或 <=0）與尾端標不出事件的列。

    事件只標得到 n-horizon 為止，而一次觸發要看後面 LEAD 天有沒有事件，所以觸發日再往前截 LEAD 天，
    否則最後 LEAD 天的觸發一律算誤報。"""
    m = np.arange(n) < max(0, n - horizon - LEAD)
    if sigma_h is not None:
        s = np.asarray(sigma_h, float)
        m = m & np.isfinite(s) & (s > 0)
    return m


def base_rate(events: list, n: int, is_top: bool, valid_mask=None) -> float:
    """**隨機訊號的 precision**＝事件視窗覆蓋全樣本的比例。

    沒有這個數字，precision 不能解讀：BTC 底側基準是 66%、SPY 底側是 10%，
    同樣報「precision 68%」，一個比亂猜差、一個是強訊號。
    """
    if valid_mask is not None:
        vm = np.asarray(valid_mask, bool)
        if not events or int(vm.sum()) == 0:
            return float("nan")
        return float(event_window_mask(events, n, is_top)[vm].mean())
    if not events or n == 0:
        return float("nan")
    return float(event_window_mask(events, n, is_top).mean())


def threshold_metrics(score: np.ndarray, events: list, is_top: bool, thresholds,
                      valid_mask=None) -> list:
    """每個門檻的決策品質 → [(門檻, 觸發日數, precision, lift, recall, 中位提前, 抓到數, 事件數)]。"""
    score = np.asarray(score, float)
    n = len(score)
    # 剔除無效樣本列（如波動率未暖機的 NaN 區段），避免無法標記事件卻計為誤報（C1-4）
    vm = np.isfinite(score) if valid_mask is None else (np.isfinite(score) & np.asarray(valid_mask, bool))
    br = base_rate(events, n, is_top, valid_mask=vm)
    win = event_window_mask(events, n, is_top)
    # 遮罩外的事件，預警窗被截掉一部分，不列入 recall 的分母
    ev = np.asarray([e for e in events if 0 <= e < n and (valid_mask is None or vm[e])], int)
    out = []
    for t in thresholds:
        fired = np.zeros(n, bool)
        fired[vm] = score[vm] >= t
        n_fire = int(fired.sum())
        if n_fire == 0 or len(ev) == 0:
            out.append((t, n_fire, np.nan, np.nan, np.nan, np.nan, 0, len(ev)))
            continue
        prec = float(win[fired].mean())
        lift = prec / br if (np.isfinite(br) and br > 0) else np.nan
        caught, leads = 0, []
        g = 0 if is_top else GRACE
        idx = np.arange(n)
        for e in ev:
            m = fired & (idx >= e - LEAD) & (idx <= e + g)
            if m.any():
                caught += 1
                leads.append(int(e - idx[m].min()))
        rec = caught / len(ev)
        out.append((t, n_fire, prec, lift, rec,
                    float(np.median(leads)) if leads else np.nan, caught, len(ev)))
    return out


def strict_recalls(score, events: list, threshold, valid_mask=None) -> tuple:
    """底側兩個較嚴的抓到數 → (前 LEAD_NEAR 日內抓到數, 一次訊號只算一個底的抓到數)。

    主口徑（threshold_metrics 的 recall）不變，這兩個只用來看主口徑虛報多少；分母與主口徑相同。
    - 前者：觸發日落在 [e-LEAD_NEAR, e+GRACE]。長訊號一路亮到底部附近也算，不代表訊號是那時才開始。
    - 後者：相隔 SIGNAL_GAP 天內的觸發併成一次訊號，每次最多配一個底、每個底最多用一次。
      事件窗等長且兩邊都由早到晚，所以「拿最早還沒用過的」就是最大配對。
      門檻調低會讓訊號連成一片，這個數字可能反而下降，不可拿它選門檻。
    多檔串接時一定要傳 valid_mask（每檔尾端被遮掉，訊號才不會跨檔相連）。
    """
    score = np.asarray(score, float)
    n = len(score)
    vm = np.isfinite(score) if valid_mask is None else (np.isfinite(score) & np.asarray(valid_mask, bool))
    fired = np.zeros(n, bool)
    fired[vm] = score[vm] >= threshold
    days = np.flatnonzero(fired)
    ev = sorted(e for e in events if 0 <= e < n and (valid_mask is None or vm[e]))
    if not len(days) or not ev:
        return 0, 0
    near = sum(bool(fired[max(0, e - LEAD_NEAR):e + GRACE + 1].any()) for e in ev)
    signals = np.split(days, np.flatnonzero(np.diff(days) > SIGNAL_GAP) + 1)
    once = j = 0
    for e in ev:
        while j < len(signals) and signals[j][-1] < e - LEAD:
            j += 1
        if j < len(signals) and ((signals[j] >= e - LEAD) & (signals[j] <= e + GRACE)).any():
            once += 1
            j += 1
    return near, once


def auc(pos, neg) -> float:
    """Mann-Whitney AUC（處理同分：midrank）。沿用 radar_subitem_audit 的實作語意。"""
    pos = [p for p in pos if p is not None and np.isfinite(p)]
    neg = [x for x in neg if x is not None and np.isfinite(x)]
    if not pos or not neg:
        return float("nan")
    a = sorted([(v, 1) for v in pos] + [(v, 0) for v in neg], key=lambda x: x[0])
    ranks, i = {}, 0
    while i < len(a):
        j = i
        while j + 1 < len(a) and a[j + 1][0] == a[i][0]:
            j += 1
        for kk in range(i, j + 1):
            ranks[kk] = (i + j) / 2 + 1
        i = j + 1
    rs = sum(ranks[kk] for kk, (v, lbl) in enumerate(a) if lbl == 1)
    return (rs - len(pos) * (len(pos) + 1) / 2) / (len(pos) * len(neg))


def event_window_auc(score, events: list, is_top: bool, valid_mask=None,
                     lead: int = LEAD, grace: int = GRACE) -> float:
    """事件級窗口峰值 AUC：各事件決策窗最高分 vs 等長不重疊非事件窗最高分（C1-6）。

    計時指標只在轉折點附近短暫亮燈，若把 31/38 日視窗逐日池化為正樣本，窗內未亮日會把
    理論上限壓在近 0.5；改取各事件窗峰值對照等長非事件窗峰值衡量事件級判別力。
    """
    s = np.asarray(score, float)
    n = len(s)
    if not events or n == 0:
        return float("nan")
    vm = np.isfinite(s) if valid_mask is None else (np.isfinite(s) & np.asarray(valid_mask, bool))
    g = 0 if is_top else grace
    w_len = lead + g + 1

    ev_valid = [int(e) for e in events if 0 <= int(e) < n and vm[int(e)]]
    if not ev_valid:
        return float("nan")
    pos_peaks = []
    for e in ev_valid:
        lo, hi = max(0, e - lead), min(n, e + g + 1)
        seg = s[lo:hi][vm[lo:hi]]
        if len(seg):
            pos_peaks.append(float(np.max(seg)))

    far = np.ones(n, bool)
    pad = max(lead, g)
    for e in events:
        lo, hi = max(0, int(e) - lead), min(n, int(e) + pad + 1)
        far[lo:hi] = False
    neg_elig = far & vm
    neg_peaks = []
    i = 0
    while i < n:
        if not neg_elig[i]:
            i += 1
            continue
        j = i
        while j < n and neg_elig[j]:
            j += 1
        k = i
        while k + w_len <= j:
            neg_peaks.append(float(np.max(s[k:k + w_len])))
            k += w_len
        i = j
    return auc(pos_peaks, neg_peaks)


def format_threshold_rows(score, events, is_top: bool, thresholds,
                          valid_mask=None) -> dict:
    """計算門檻決策表結構化結果（不印出，確保 quiet 模式也不跳過 recall/lift，C1-6）。"""
    score = np.asarray(score, float)
    n = len(score)
    vm = np.isfinite(score) if valid_mask is None else (np.isfinite(score) & np.asarray(valid_mask, bool))
    br = base_rate(events, n, is_top, valid_mask=vm)
    rows = []
    for t, nf, prec, lift, rec, lead, caught, n_ev in threshold_metrics(
            score, events, is_top, thresholds, valid_mask=vm):
        near, once = (None, None) if is_top else strict_recalls(score, events, t, valid_mask=vm)
        ok = not is_top and np.isfinite(rec)
        rows.append({"threshold": t, "n_fire": nf,
                     "precision": None if not np.isfinite(prec) else round(prec, 4),
                     "lift": None if not np.isfinite(lift) else round(lift, 3),
                     "recall": None if not np.isfinite(rec) else round(rec, 4),
                     "caught": caught, "n_events": n_ev,
                     "caught_near": near, "caught_once": once,
                     "recall_near": round(near / n_ev, 4) if ok else None,
                     "recall_once": round(once / n_ev, 4) if ok else None,
                     "median_lead": None if not np.isfinite(lead) else lead})
    return {"base_rate": None if not np.isfinite(br) else round(br, 4), "rows": rows}


def print_threshold_table(name, score, events, is_top, thresholds, indent="  ",
                          valid_mask=None):
    """統一的門檻表輸出格式（跨資產類別一致，方便對拍）。"""
    score = np.asarray(score, float)
    n = len(score)
    vm = np.isfinite(score) if valid_mask is None else (np.isfinite(score) & np.asarray(valid_mask, bool))
    br = base_rate(events, n, is_top, valid_mask=vm)
    print("%s%s　事件 %d 次｜**隨機基準 precision = %.0f%%**"
          % (indent, name, sum(bool(vm[e]) for e in events), br * 100))
    print("%s%-6s %-9s %-11s %-8s %-13s %s%s"
          % (indent, "門檻", "觸發日數", "precision", "lift", "recall", "中位提前",
             "" if is_top else "　前%d日抓到　一次一底" % LEAD_NEAR))
    for t, nf, prec, lift, rec, lead, caught, n_ev in threshold_metrics(
            score, events, is_top, thresholds, valid_mask=vm):
        near, once = (None, None) if is_top else strict_recalls(score, events, t, valid_mask=vm)
        print("%s%-6d %-9d %-11s %-8s %-13s %s%s"
              % (indent, t, nf,
                 "—" if not np.isfinite(prec) else "%.0f%%" % (prec * 100),
                 "—" if not np.isfinite(lift) else "%.2fx" % lift,
                 "—" if not np.isfinite(rec) else "%.0f%% (%d/%d)" % (rec * 100, caught, n_ev),
                 "—" if not np.isfinite(lead) else "%.0f 日" % lead,
                 "" if is_top or not n_ev else "　%d/%d　%d/%d" % (near, n_ev, once, n_ev)))
    return format_threshold_rows(score, events, is_top, thresholds, valid_mask=vm)
