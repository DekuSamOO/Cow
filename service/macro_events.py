"""
service/macro_events.py
總經事件行事曆（FOMC/CPI/PCE/非農）— 本地鏡像，與 Notion「BTC 總經事件」DB 同源

⚠️ 刻意獨立成零重依賴的小模組（只用 stdlib：os/json/logging/datetime）。原本這支函式
   跟 service/macro_data.py 的 FRED/yfinance 抓取函式放在一起，但那個檔案頂層寫死
   `import streamlit as st`（給其他函式的 `@st.cache_data` 裝飾器用）+ `import yfinance`。
   `get_next_macro_event()` 本身只讀本地 JSON，完全不需要這兩個重依賴，但**只要 import
   那個檔案就會連帶 import streamlit**（裝飾器在檔案載入時就要解析），而 `import streamlit`
   在公司網路環境下實測會卡住逾時（>10s 無回應，`import yfinance` 也要 7.6s）——watcher.py
   （BTC_WATCH.py._gather_externals，每小時刷新一次）沒有任何 timeout 保護，這步卡住會讓
   整個刷新（甚至整個 60s 迴圈）停住，非拋例外、try/except 攔不到。
   watcher.py／daily_line_notify.py 只需要「事件倒數天數」這一個資料，改吃這支輕量模組，
   徹底不必付這個 import 代價；service/macro_data.py 仍 re-export 供 dashboard 既有呼叫端
   （handler/tab_macro_compass.py）不必改 import 路徑。
"""
import os
import json
import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

_MACRO_EVENTS_PATH = os.path.join(os.path.dirname(__file__), "..", "db", "macro_events.json")


def build_macro_flags(cpi, pce, nfp, unrate, event=None) -> dict:
    """四個 FRED 指標 → 逃頂／抄底雷達共用的總經旗標（dashboard 與 LINE 日報同一份，勿各自重算）。

    抓不到（is_fallback 靜態備援或變動值 None）一律當「不知道」：不給分，並列進 missing 讓畫面標示。
    舊版寫 `change_k or 0`，缺值變成「新增就業 0」→ 就業疲弱恆成立、抄底分數固定多 3 分。
    """
    def _val(d, key):
        d = d or {}
        return None if d.get("is_fallback") else d.get(key)

    cpi_t, pce_t = _val(cpi, "trend"), _val(pce, "trend")
    nfp_k, unr_pp = _val(nfp, "change_k"), _val(unrate, "change_pp")
    event = event or {}
    return {
        # 逃頂側（過熱 = 逆風）
        "cpi_hot": "升溫" in (cpi_t or ""),
        "pce_hot": "升溫" in (pce_t or ""),
        "jobs_strong": (nfp_k is not None and nfp_k > 150) or (unr_pp is not None and unr_pp < 0),
        # 抄底側（降溫 = 順風）；新增就業疲弱或失業上升 = 降息傾向
        "cpi_cool": "降溫" in (cpi_t or ""),
        "pce_cool": "降溫" in (pce_t or ""),
        "jobs_weak": (nfp_k is not None and nfp_k < 50) or (unr_pp is not None and unr_pp > 0),
        # 共用
        "missing": [n for n, v in (("CPI", cpi_t), ("PCE", pce_t), ("非農", nfp_k), ("失業率", unr_pp))
                    if v is None],
        "event_within_days": event.get("days"),
        "next_event_type": event.get("type"),
    }


def get_next_macro_event(now=None) -> dict:
    """
    讀 db/macro_events.json，回傳最近的「未來（含當日）」重大總經事件：
      {days, date, type, importance}；無資料/無未來事件時 days=None。
    供 core/relative_high「總經逆風」維度的 event_within_days（事件臨近風險）。
    app 無 Notion 權限，故讀本地鏡像（每年底人工補下一年度）。
    """
    if now is None:
        now = datetime.now(timezone.utc).date()
    elif isinstance(now, datetime):
        now = now.date()
    try:
        with open(_MACRO_EVENTS_PATH, "r", encoding="utf-8") as f:
            events = json.load(f).get("events", [])
    except Exception as e:
        logger.warning(f"[macro_events] 讀取失敗：{e}")
        return {"days": None, "date": None, "type": None, "importance": None}

    future = []
    for ev in events:
        try:
            d = datetime.strptime(ev["date"], "%Y-%m-%d").date()
        except Exception:
            continue
        if d >= now:
            future.append((d, ev))
    if not future:
        return {"days": None, "date": None, "type": None, "importance": None}
    future.sort(key=lambda x: x[0])
    d, ev = future[0]
    return {"days": (d - now).days, "date": ev["date"],
            "type": ev.get("type"), "importance": ev.get("importance")}
