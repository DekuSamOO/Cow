"""
core/sentinel_board.py · 哨兵總覽（單一真實來源）

2026-08-25 建立。動機：LINE 哨兵目前有 6 個，但**它們的狀態只存在推播那一刻**——
在 watcher / BTC_WATCH 畫面上完全看不到「哪些已經響過、哪些還在待命、離觸發多遠」。
本模組把 `escape_alert_state.json` 的推播狀態與當下的live 條件併成一張表。

純顯示、零副作用：**只讀狀態檔，不寫、不推播**。推播邏輯仍只在
`scripts/daily_line_notify.py`（那支才有 send_line_message）。

6 個哨兵與其去重鍵：
  1 逃頂警報      escape_alert           分級門檻 config.ESCAPE_ALERT_TIERS
  2 行動翻轉      action_alert           last_action_key
  3 升槓桿窗口    leverage_window_alert  兩道閘門 + 批次計數
  4 熊底確認 D3   bear_bottom_confirm    d3_confirmed
  5 套保建倉      hedge_batch_alert      hedge_batch_1/2/3
  6 週報          weekly_summary         last_weekly_date

2026-09-07：原第 3 個「馬丁重啟」（`last_mart_restart_key`）整組移除，
哨兵由 7 個減為 6 個，其後編號各往前一位。移除理由見 README 更新紀錄。
"""
import json
import os
import subprocess
import time
from datetime import datetime, timezone
from typing import Optional

_COW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_FILE = os.path.join(_COW, "escape_alert_state.json")

# ⚠️ 狀態檔**不在本機**：LINE 哨兵跑在 GitHub Actions，狀態靠 artifact 在 run 之間傳遞
# （workflow 每次 run 從 artifacts API 取最新未過期的那份下載，跑完再 upload，retention 90 天）。
# 2026-08-25 實測：本機 escape_alert_state.json 根本不存在 → 面板把「有紀錄」的哨兵
# 也印成「尚無紀錄」（實際 last_action_label=順勢持有、last_weekly_date=2026-08-23）。
# → 這裡用 gh CLI 把 artifact 抓成本機快取，並**區分「讀不到狀態」與「該鍵沒紀錄」**。
REMOTE_CACHE = os.path.join(_COW, "db", "cache", "escape_alert_state.json")
ARTIFACT_NAME = "escape-alert-state"
# 2026-09-11：原有的 WORKFLOW 常數（"daily_line_notify.yml"）隨「先找最近一個成功 run」
# 那條路徑一起移除 —— 現在直接查 artifacts API，不再需要知道是哪支 workflow 產的。
REMOTE_TTL_SEC = 6 * 3600

HEDGE_BATCHES = ((1, 65, 0.0428), (2, 55, 0.0428), (3, 50, 0.0429))
HEDGE_G3_PEAK = 75          # G3 前提門檻值，完整定義見下方「RSI 判斷依據」
# 前提視窗天數。**20，對齊回測**：Work/BTC幣本位網格去留評估/scripts/V1_bottom_and_hedge.py:16
# 的 `hot = pd.Series(R).rolling(20).max()`，E3 掃描沿用同一個閘門。
# 2026-09-02 修正：原本實作寫 90 日，比回測寬鬆且無證據支持（E-1 表「G3 n=35」是
# 20 日窗算出來的）。改這個常數等於改策略觸發頻率，動它要先回頭重跑 V1/E3。
HEDGE_G3_WINDOW = 20

# RSI 判斷依據（呼叫端共用，勿各自實作 —— 實作就是下面的 closed_daily_rsi）：
# 呼叫端：`scripts/daily_line_notify.py`、`scripts/sop_status.py`、本檔 crosscheck_daily_rsi。
# 2026-09-21：`BTC_WATCH.py` 隨「套保」顯示欄一併移除，不再是呼叫端。
#   指標 = 日線 RSI-14（Wilder，pandas_ta.rsi(close, 14)，core/indicators.py:40）
#   口徑 = **收完的日線收盤**，排除當日未收 K 棒（回測 U2_expectation.py 是 15m
#          重採樣成 1D、close 取當日最後一筆，從沒測過盤中進場）
#   前提 = 近 HEDGE_G3_WINDOW 日 RSI 曾 > HEDGE_G3_PEAK
#   觸發 = RSI 嚴格小於門檻（65/55/50），每批各推一次


def closed_daily_rsi(df, window: int = HEDGE_G3_WINDOW):
    """
    套保建倉哨兵吃的三個 RSI 值，回傳 `(rsi14_closed, rsi_peak, closed_date)`。

    口徑正本＝上方「RSI 判斷依據」，**呼叫端只傳日線 df，不得自行重算**。
    2026-09-02 抽出：`scripts/daily_line_notify.py` 與 `BTC_WATCH.py` 原本各手刻一份，
    而且兩份的長度守門已經不一致（前者沒有、後者 `len(df) >= window`）——
    「口徑只寫在註解裡、程式碼各自為政」正是這次 90→20 與 `btc`→`btc_df` 的同一種成因。

    資料不足（df 為 None／缺 RSI_14 欄／收完的日線不滿 window 根）一律回
    `(None, None, None)`：湊不滿整個視窗算出來的 peak 會低估，寧可讓哨兵報缺值略過，
    也不要拿一個偏低的峰值去判 G3 前提。
    """
    if df is None or "RSI_14" not in getattr(df, "columns", []):
        return None, None, None
    today = datetime.now(timezone.utc).date()
    closed = df[df.index.date < today]
    if len(closed) < window:
        return None, None, None
    return (float(closed["RSI_14"].iloc[-1]),
            float(closed["RSI_14"].tail(window).max()),
            str(closed.index[-1])[:10])


def closed_daily_last(df, col: str):
    """收完的日線（UTC 日切，排除當日未收 K 棒）中 `col` 的最後一筆，回傳 `(value, date)`。

    口徑同 `closed_daily_rsi`。2026-11-20 抽出（余力 D 紅隊 D1 No.1／No.2）：
    `fetch_market_data()` 在本地日線落後今天時會把**今日盤中 K 棒**縫到尾端，
    哨兵若取 `iloc[-1]`，升槓桿的 AHR999 與 D3 的 c1／c3 就吃到盤中值；
    研究（T1／C5／D1_batching／V1）與 PREREG 的定義都是「收盤」。
    缺欄位、沒有收完的列、或最後一筆是 NaN → `(None, None)`（呼叫端走缺值告警）。
    """
    if df is None or col not in getattr(df, "columns", []):
        return None, None
    today = datetime.now(timezone.utc).date()
    closed = df[df.index.date < today]
    if closed.empty:
        return None, None
    v = closed[col].iloc[-1]
    if v is None or v != v:
        return None, None
    return float(v), str(closed.index[-1])[:10]


def since_ath_fields(df, cycle_ath, ath_dt) -> dict:
    """距 ATH 天數、ATH 之後的最低收盤與距低天數，**只看收完的日線**（UTC 日切）。

    回傳鍵 `days_since_ath`／`bear_low_since_ath`／`bear_low_date`／`days_since_bear_low`，
    算不出的為 None。LINE 哨兵與 BTC_WATCH 共用這一份。

    2026-12-31：原本低點會吃到今日盤中 K 棒，插針就誤推「網格下限下移」，而且參考下限只降不升，
    寫低了不會自己回來；天數原本用「現在」相減，判定用的卻是昨天的收盤，等於多算一天。
    天數改以最後一根收完的日線為準，與 AHR999／D3 判定用的收盤同一天。
    """
    out = {"days_since_ath": None, "bear_low_since_ath": None,
           "bear_low_date": None, "days_since_bear_low": None}
    if df is None or ath_dt is None or "close" not in getattr(df, "columns", []):
        return out
    today = datetime.now(timezone.utc).date()
    closed = df["close"][df.index.date < today].dropna()
    if closed.empty:
        return out
    days = closed.index.date
    ath_day = ath_dt.date()
    out["days_since_ath"] = max(0, (days[-1] - ath_day).days)   # ATH 就在今天（未收）→ 0
    if not cycle_ath or cycle_ath <= 0:
        return out
    from core.leverage_window import find_bear_low
    keep = days >= ath_day
    low, pos = find_bear_low(closed.values[keep], cycle_ath)
    if low is not None:
        low_day = days[keep][pos]
        out["bear_low_since_ath"] = low
        out["bear_low_date"] = str(low_day)
        out["days_since_bear_low"] = (days[-1] - low_day).days
    return out


def crosscheck_daily_rsi(window: int = HEDGE_G3_WINDOW):
    """對拍源的 RSI：**15m DB 重採樣成 1D**，回傳 `(rsi14, rsi_peak, closed_date)`。

    為什麼需要第二個源（2026-09-03 實測發現）：
      `closed_daily_rsi()` 吃的是 `fetch_market_data()` 那條日線，
      但**回測（`U2_expectation.py`）用的是 15m 重採樣成 1D**——上方「RSI 判斷依據」
      自己就這麼寫。兩條序列的收盤價常常相同、**RSI 卻不同**：RSI 是路徑依賴的
      （Wilder 平滑吃整段歷史），起點與缺漏日處理不同就會分岔。

      2026 年 246 天實測：收盤價 163 天完全相同；RSI 差中位 0、標準差 1.26、**最大 11.35**；
      **對門檻的判定不同 —— 75:0 天／65:2 天／55:2 天／50:1 天**。
      99% 的日子兩源同調，**但門檻附近就是會分岔，而那正好是要下單的日子**。
      2026-09-02 就是其中一天：生產 64.83（觸發）vs 回測 65.26（未觸發），門檻 65 夾在中間。

    這是 **train/serve 口徑不一致**（與資費口徑那次同型）。根治要統一資料源並重跑
    V1/E3，尚未做；在那之前先用對拍當守門：**兩源都成立才推建倉**。

    取不到資料一律回 `(None, None, None)`（呼叫端須把它與「對拍不通過」分開處理，
    不可當成靜默否決——2026-08-25~09-02 那次哨兵靜默 8 天就是這種吞掉造成的）。
    """
    # 延遲 import：本模組會被 BTC_WATCH 等 CLI 匯入，頂層拉 pandas 會拖慢啟動
    # （Cow CLAUDE.md 陷阱〈檔案頂層 import 會拖進重依賴〉）。
    try:
        import glob
        import sqlite3

        import pandas as pd

        from core.indicators import calculate_technical_indicators
        from service.local_db_reader import drop_incomplete_last_day
    except Exception:
        return None, None, None

    try:
        paths = sorted(glob.glob(os.path.join(_COW, "db", "btcusdt_15m_*.db")))[-3:]
        if not paths:
            return None, None, None
        frames = []
        for p in paths:
            con = sqlite3.connect(p)
            try:
                tbl = pd.read_sql(
                    "SELECT name FROM sqlite_master WHERE type='table'", con)["name"]
                if tbl.empty:
                    continue
                t = tbl.iloc[0]
                cols = pd.read_sql("SELECT * FROM %s LIMIT 1" % t, con).columns.tolist()
                low = {c.lower(): c for c in cols}
                tcol = next((low[k] for k in
                             ("open_time", "timestamp", "time", "date", "ts") if k in low), None)
                need = {k: low[k] for k in ("open", "high", "low", "close") if k in low}
                if tcol is None or len(need) < 4:
                    continue
                df = pd.read_sql(
                    "SELECT %s FROM %s" % (", ".join([tcol] + list(need.values())), t), con)
                frames.append(df.rename(
                    columns={tcol: "t", **{v: k for k, v in need.items()}}))
            finally:
                con.close()
        if not frames:
            return None, None, None

        raw = pd.concat(frames, ignore_index=True)
        ts = raw["t"]
        if pd.api.types.is_numeric_dtype(ts):
            raw["t"] = pd.to_datetime(
                ts, unit="ms" if ts.max() > 1e12 else "s", utc=True).dt.tz_localize(None)
        else:
            raw["t"] = pd.to_datetime(ts, errors="coerce")
        raw = raw.dropna(subset=["t"]).sort_values("t").set_index("t")

        daily = raw.resample("1D").agg({"open": "first", "high": "max",
                                        "low": "min", "close": "last"}).dropna()
        # 最後一天沒收滿就丟掉——本檔自己重採樣，所以要自己擋一次
        # （`read_btc_daily()` 那條路徑有同一道守門，兩邊吃的是同一批 15m DB）。
        daily = drop_incomplete_last_day(daily, raw.index[-1])
        daily = calculate_technical_indicators(daily)
        return closed_daily_rsi(daily, window)
    except Exception:
        return None, None, None


def _read_json(path) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f) or {}
    except Exception:
        return None


def fetch_remote_state(timeout: int = 20) -> Optional[dict]:
    """
    用 gh CLI 下載最新一份狀態 artifact，落地成本機快取。
    需要 gh 已登入；任何失敗都回 None（呼叫端沿用舊快取），**不擋畫面**。

    ⚠️ 2026-09-11 改寫：原本先用 `gh run list --status success --limit 1` 找「最近一個
    成功 run」再下載它的 artifact —— **那支 API 會回傳過期結果**。workflow 裡同一段
    寫法害 2026-09-09／09-10 兩晚還原到 08-31 的狀態，`hedge_batch_1` 旗標消失，
    套保第 1 批重複推播兩次（見 vault `Github/Cow/歷程/20260911fix_哨兵狀態鏈斷裂.md`）。
    這裡改成直接查 artifacts API：`?name=` 過濾後自己依 created_at 取最新的未過期者。
    """
    try:
        os.makedirs(os.path.dirname(REMOTE_CACHE), exist_ok=True)
        jq = ('[.artifacts[] | select(.expired == false)] | sort_by(.created_at) '
              '| last | .id')
        art_id = subprocess.run(
            ["gh", "api",
             "repos/:owner/:repo/actions/artifacts?name=%s&per_page=100" % ARTIFACT_NAME,
             "--jq", jq],
            cwd=_COW, capture_output=True, text=True, timeout=timeout).stdout.strip()
        if not art_id or art_id == "null":
            return None
        blob = subprocess.run(
            ["gh", "api", "repos/:owner/:repo/actions/artifacts/%s/zip" % art_id],
            cwd=_COW, capture_output=True, timeout=timeout).stdout
        if not blob:
            return None
        import io
        import zipfile
        with zipfile.ZipFile(io.BytesIO(blob)) as z:
            payload = z.read(z.namelist()[0]).decode("utf-8")
        with open(REMOTE_CACHE, "w", encoding="utf-8") as f:
            f.write(payload)
        return _read_json(REMOTE_CACHE)
    except Exception:
        return None


def load_state(allow_remote: bool = False):
    """
    讀推播狀態（只讀不寫）。回傳 (state, source)：
      source="local"        本機有狀態檔（一般只在 CI 上才有）
      source="remote"       用的是 GH Actions artifact 快取（附抓取時間）
      source="unavailable"  兩者都沒有 → **不可把缺鍵解讀成「沒發生過」**
    allow_remote=True 時，快取超過 REMOTE_TTL_SEC 會嘗試用 gh 更新（失敗沿用舊的）。
    """
    local = _read_json(STATE_FILE)
    if local is not None:
        return local, "local"
    age = time.time() - os.path.getmtime(REMOTE_CACHE) if os.path.exists(REMOTE_CACHE) else None
    if allow_remote and (age is None or age > REMOTE_TTL_SEC):
        fetched = fetch_remote_state()
        if fetched is not None:
            return fetched, "remote"
    cached = _read_json(REMOTE_CACHE)
    if cached is not None:
        return cached, "remote"
    return {}, "unavailable"


def _mark(done: bool, unavailable: bool = False) -> str:
    if unavailable:
        return "❔ 狀態未知"
    return "✅ 已推" if done else "⏳ 待命"


def sentinel_rows(top_score: Optional[int] = None,
                  gate: Optional[dict] = None,
                  d3: Optional[dict] = None,
                  rsi14: Optional[float] = None,
                  rsi_peak: Optional[float] = None,
                  state: Optional[dict] = None,
                  allow_remote: bool = False) -> list:
    """
    回傳哨兵總覽的顯示行（list[str]）。所有參數皆選填 —— 取不到的項目照樣列出，
    標成「—」而不是整段消失（死項要看得見，這正是 2026-08-25 稽核的教訓）。
    """
    if state is None:
        st, source = load_state(allow_remote=allow_remote)
    else:
        st, source = state, "local"
    unavailable = (source == "unavailable")

    def _hist(key, label):
        """有狀態才敢說「尚無紀錄」；讀不到狀態時必須說讀不到，不可裝作沒發生過。"""
        if unavailable:
            return "狀態讀不到（在 GH Actions artifact）"
        v = st.get(key)
        return f"上次 {v}" if v else "尚無紀錄"

    rows = []

    # 1 逃頂警報
    try:
        from config import ESCAPE_ALERT_TIERS
        tiers = ESCAPE_ALERT_TIERS
    except Exception:
        tiers = ()
    if tiers and top_score is not None:
        hit = next((n for f, n in tiers if top_score >= f), None)
        floors = "/".join(str(f) for f, _ in tiers)
        rows.append(f"1 逃頂警報    分數 {top_score}／門檻 {floors}"
                    + (f"  🔴 {hit}" if hit else "  ⚪ 未達"))
    else:
        rows.append("1 逃頂警報    —")

    # 2 行動翻轉
    rows.append("2 行動翻轉    " + _hist("last_action_label", "行動翻轉"))

    # 3 升槓桿窗口
    if gate and gate.get("ok") is not None and gate.get("ahr") is not None:
        g1 = "✅" if gate.get("g1") else "✕"
        g2 = "✅" if gate.get("g2") else "✕"
        # ahr/dath 缺值時走下面的「—」分支：不可在 f-string 直接格式化 None（獨立檢核 🟡 No.10）
        rows.append(f"3 低檔加碼  AHR999 {float(gate['ahr']):.3f}{g1}  距ATH {gate.get('dath')}天{g2}"
                    + ("  🟢 成立中" if gate.get("ok") else "  ⚪ 未成立"))
    else:
        rows.append("3 低檔加碼  —")

    # 4 熊底確認 D3（含 2026-08-25 新增的 c3「仍在熊市」閘門）
    if d3 and d3.get("ok") is not None:
        c1 = "✅" if d3.get("c1") else "✕"
        c2 = "✅" if d3.get("c2") else "✕"
        c3 = "" if d3.get("c3", True) else "  ⚠c3未過(距ATH太近)"
        rows.append(f"4 熊市結束  反彈 {d3.get('rebound', 0) * 100:+.1f}%{c1}"
                    f"  距低 {d3.get('days', 0)}天{c2}{c3}  {_mark(st.get('d3_confirmed'), unavailable)}")
    else:
        rows.append("4 熊市結束  —  " + _mark(st.get("d3_confirmed"), unavailable))

    # 5 套保建倉（G3 前提 + 三批）
    if rsi14 is not None and rsi_peak is not None:
        armed = rsi_peak > HEDGE_G3_PEAK
        done = [n for n, _, _ in HEDGE_BATCHES if st.get(f"hedge_batch_{n}")]
        nxt = next((f"<{thr}" for n, thr, _ in HEDGE_BATCHES
                    if n not in done and rsi14 >= thr), None)
        pre = "G3✅" if armed else f"G3✕(近{HEDGE_G3_WINDOW}日峰 {rsi_peak:.0f}，需>{HEDGE_G3_PEAK})"
        rows.append(f"5 套保建倉    RSI {rsi14:.1f}  {pre}"
                    f"  已建 {'?' if unavailable else len(done)}/3" + (f"  下一批 RSI {nxt}" if nxt and armed else ""))
    else:
        done = [n for n, _, _ in HEDGE_BATCHES if st.get(f"hedge_batch_{n}")]
        rows.append(f"5 套保建倉    —  已建 {'?' if unavailable else len(done)}/3")

    # 6 週報
    rows.append("6 週報        " + _hist("last_weekly_date", "週報"))

    # 狀態來源與新鮮度：讀不到 vs 有紀錄，使用者必須分得出來
    if unavailable:
        rows.append("   ⚠ 推播狀態讀不到 → 上面的『已推/已建』一律不可信"
                    "（需 gh 已登入；watcher 進場畫面會自動抓，每 6 小時一次）")
    elif source == "remote":
        try:
            age_h = (time.time() - os.path.getmtime(REMOTE_CACHE)) / 3600
            rows.append(f"   （推播狀態來自 GH Actions artifact 快取，{age_h:.1f} 小時前抓取）")
        except Exception:
            rows.append("   （推播狀態來自 GH Actions artifact 快取）")
    return rows


def sentinel_compact(top_score=None, gate=None, d3=None,
                     state: Optional[dict] = None, allow_remote: bool = False) -> list:
    """
    兩行橫向摘要版（給垂直空間吃緊的 BTC 儀表板用）。

    2026-09-21：「套保」欄整組移除（使用者指示）。本輪三批已建滿 3/3、G3 前提已過期，
    而 `hedge_batch_*` 旗標全 repo 沒有重設路徑，這一欄永遠停在 `套保 3/3G3✕`。
    **只移除顯示，LINE 哨兵本體不動**——`maybe_send_hedge_batch_alert` 仍每日照跑
    （2026-10-05 起已在 `daily_line_notify.py` 主流程停用，見該處註解），
    完整版 `sentinel_rows()` 的「5 套保建倉」列也保留。要復原就把這欄照舊寫回來。

    為什麼要有：完整版 6 列 + 標題 + 來源 = 9 列，而儀表板**改動前就已經 51 列**、
    本來就超過一般終端機高度；再加 10 列等於把表頭與即時行情推出畫面
    （2026-08-25 實測 51 → 61 列）。橫向沒撐開是因為兩欄區把 W 壓在 102 欄、
    哨兵最寬才 62 —— 那是運氣不是設計，所以這裡也一併把寬度壓在 102 以內。
    完整版留給 watcher 進場畫面（那頁沒有東西跟它搶垂直空間）。
    """
    if state is None:
        st, source = load_state(allow_remote=allow_remote)
    else:
        st, source = state, "local"
    unavailable = (source == "unavailable")

    def tick(ok):
        return "✅" if ok else "✕"

    # 第一行：三個「會觸發動作」的哨兵當下條件（原有第四個「套保」2026-09-21 移除）
    try:
        from config import ESCAPE_ALERT_TIERS
        floor = min(f for f, _ in ESCAPE_ALERT_TIERS)
    except Exception:
        floor = None
    esc = f"逃頂 {top_score}/{floor}{tick(top_score >= floor)}"         if (top_score is not None and floor is not None) else "逃頂 —"
    win = f"加碼 {tick(gate.get('ok'))}" if gate and gate.get("ok") is not None else "加碼 —"
    if d3 and d3.get("ok") is not None:
        bear = "" if d3.get("c3", True) else "⚠近ATH"
        d3s = f"熊市結束 {tick(d3.get('ok'))}({d3.get('rebound', 0) * 100:+.0f}%/{d3.get('days', 0)}天){bear}"
    else:
        d3s = "熊市結束 —"

    # 第二行：純狀態類（不會有即時條件）+ 狀態來源
    if unavailable:
        line2 = "狀態讀不到（在 GH Actions artifact）→ 已推/已建不可信"
    else:
        act = st.get("last_action_label") or "—"
        # `[5:]` 是要把 "2026-08-26" 去掉年份成 "08-26"；**不可套在 fallback 上**
        # ——"—"[5:] 會切成空字串，畫面會憑空缺一塊（2026-08-26 修；當時後面還接著
        # 「｜馬丁 X」欄，缺口夾在中間更明顯。該欄已於 2026-09-07 隨馬丁哨兵一併移除）。
        _wk = st.get("last_weekly_date")
        wk = _wk[5:] if _wk else "—"
        src = ""
        if source == "remote":
            try:
                src = f"｜狀態源 artifact {(time.time() - os.path.getmtime(REMOTE_CACHE)) / 3600:.1f}h 前"
            except Exception:
                src = "｜狀態源 artifact"
        line2 = f"行動 {act}｜週報 {wk}{src}"

    # ⚠️ 標籤欄一律補到**顯示寬度 16**（含開頭兩個空白），與同區其他行對齊
    #    （現價／升槓桿哨兵／熊底確認 D3／哨兵狀態…全部是 16）。
    #    "LINE 哨兵" 含半形字母，字面看起來跟四個中文字一樣長、實際只有 15，
    #    原本補 6 格 → 17，整行右移一格。**改字串時用 core.term_ui._dw 量，不要目測。**
    return [f"  LINE 哨兵     {esc}  {win}  {d3s}",
            f"  哨兵狀態      {line2}"]
