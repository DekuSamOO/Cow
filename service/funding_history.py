"""
service/funding_history.py · BTC 永續資金費率歷史（CSV 增量快取）

用途：提供 PiT（point-in-time）滾動分位所需的「過去 N 日年化資費」序列。
core/relative_low 的負費率子項 2026-08 改為「絕對階梯 ∪ 滾動分位」混合計分後，
評分當下需要一段歷史；core 維持純函數零網路，抓取與快取一律由本模組負責。

單位慣例（與 service/onchain._fetch_binance_funding_rate_async 一致，勿再乘一次 100）：
  CSV 欄位 fundingRate = **每 8h 費率的百分比**（API 原始小數 × 100），例如 0.01 表示 0.01%/8h。
  年化 = 每日均值 × 3 × 365（每日結算 3 次），與 core.relative_high.annualize_funding 同式。

離線行為：抓不到就用現有 CSV（best-effort），不拋例外、不讓監控畫面掛掉。

雲端（Streamlit Cloud／GitHub Actions）打 fapi 會被回 451，`db/cache/` 又不進版控，
所以另有一份進版控的近期檔 `db/funding_rate_recent.csv`（2026-12-25）：本機 collector 每天
`export_recent()` 更新、隨 `git add db/` 推上去，抓不到時由它補。作法同 db/etf_flow.json。
資料超過 `_MAX_STALE_HOURS` 沒更新 → 計分用的兩支函式回 None／[]，呼叫端退回即時單筆，
**不拿舊值頂替**。
"""
import os
import time
import logging

import pandas as pd

logger = logging.getLogger(__name__)

_COW = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_PATH = os.path.join(_COW, "db", "cache", "funding_rate_history.csv")
RECENT_PATH = os.path.join(_COW, "db", "funding_rate_recent.csv")   # 進版控，雲端讀這份
_RECENT_DAYS = 950                # 覆蓋最長的呼叫窗（BTC_WATCH 休眠標示 900 日）
# 自「最後一筆所屬 UTC 日 00:00」起算。collector 每天 01:00 UTC 跑、約 1 分鐘內推完 →
# 正常最舊 25 小時；漏跑當天最早一場推播（01:30 UTC）是 25.5 小時。界線放兩者中間，
# 漏跑當天三場就都退回即時值，不會照用前一天的。
_MAX_STALE_HOURS = 25.25
FAPI_URL = "https://fapi.binance.com/fapi/v1/fundingRate"
HISTORY_START = "2019-01-01"      # 幣安 BTCUSDT 永續資費史實際自 2019-09-10 起
_MIN_REFRESH_SEC = 3600           # 同進程內最短重抓間隔

_mem_cache = {"ts": 0.0, "series": None}


def _read_cache(path: str = None) -> pd.DataFrame:
    path = path or CACHE_PATH
    if not os.path.exists(path):
        return pd.DataFrame(columns=["date", "fundingRate"])
    try:
        df = pd.read_csv(path, parse_dates=["date"])
        return df.dropna().drop_duplicates("date").sort_values("date")
    except Exception as e:
        logger.warning("資費快取讀取失敗（%s）→ 視為空", e)
        return pd.DataFrame(columns=["date", "fundingRate"])


def _with_recent(df: pd.DataFrame) -> pd.DataFrame:
    """版控檔比手上資料新才併入（本機快取完整時不會用到）。只併進回傳值、不寫回 CACHE_PATH，
    否則換一台新機器時，全史重建會被近期檔的最後日期截斷。"""
    recent = _read_cache(RECENT_PATH)
    if recent.empty or (not df.empty and df["date"].iloc[-1] >= recent["date"].iloc[-1]):
        return df
    if df.empty:
        return recent
    return pd.concat([df, recent]).drop_duplicates("date").sort_values("date")


def _is_stale(s: pd.Series) -> bool:
    now = pd.Timestamp.now(tz="UTC").tz_localize(None)
    return (now - s.index[-1]) > pd.Timedelta(hours=_MAX_STALE_HOURS)


def _fetch_since(start_ms: int, symbol: str = "BTCUSDT") -> pd.DataFrame:
    """自 start_ms 起分頁抓取；任何失敗回空表（呼叫端退回既有快取）。"""
    try:
        import requests
        import urllib3
        urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)
    except Exception:
        return pd.DataFrame(columns=["date", "fundingRate"])

    rows, cur = [], start_ms
    s = requests.Session()
    s.verify = False          # 公司網路為 SSL 攔截（見 _governance/ENV-notes.md），非防火牆封鎖
    try:
        while True:
            r = s.get(FAPI_URL, params={"symbol": symbol, "startTime": cur, "limit": 1000},
                      timeout=30).json()
            if not isinstance(r, list) or not r:
                break
            rows += r
            if len(r) < 1000:
                break
            cur = int(r[-1]["fundingTime"]) + 1
            time.sleep(0.15)
    except Exception as e:
        logger.warning("資費歷史抓取中斷（%s）→ 用已取得的 %d 筆", e, len(rows))

    if not rows:
        return pd.DataFrame(columns=["date", "fundingRate"])
    df = pd.DataFrame({
        "date": pd.to_datetime([int(x["fundingTime"]) for x in rows], unit="ms"),
        "fundingRate": [float(x["fundingRate"]) * 100 for x in rows],   # → %/8h
    })
    return df.drop_duplicates("date").sort_values("date")


def refresh_cache(symbol: str = "BTCUSDT") -> pd.DataFrame:
    """增量更新 CSV 快取並回傳全量（8h 粒度、%/8h）。"""
    old = _read_cache()
    if old.empty:
        start_ms = int(pd.Timestamp(HISTORY_START).timestamp() * 1000)
    else:
        start_ms = int(old["date"].iloc[-1].timestamp() * 1000) + 1
    new = _fetch_since(start_ms, symbol)
    if new.empty:
        return old
    df = pd.concat([old, new]).drop_duplicates("date").sort_values("date")
    try:
        os.makedirs(os.path.dirname(CACHE_PATH), exist_ok=True)
        df.to_csv(CACHE_PATH, index=False)
    except Exception as e:
        logger.warning("資費快取寫入失敗（%s）→ 僅本次記憶體可用", e)
    return df


def export_recent(symbol: str = "BTCUSDT"):
    """
    更新快取並把最近 `_RECENT_DAYS` 日寫進版控檔（collector 每日呼叫）。
    回傳版控檔最後一筆時間；沒有比現有版控檔新的資料就不動檔案、回 None。
    """
    df = refresh_cache(symbol)
    old = _read_cache(RECENT_PATH)
    if df.empty or (not old.empty and df["date"].iloc[-1] <= old["date"].iloc[-1]):
        return None
    last = df["date"].iloc[-1]
    df = df[df["date"] >= last.normalize() - pd.Timedelta(days=_RECENT_DAYS)]
    tmp = RECENT_PATH + ".tmp"
    df.to_csv(tmp, index=False, lineterminator="\n")
    os.replace(tmp, RECENT_PATH)      # 寫到一半被中斷也不會留下半份檔被 git add 進去
    return last


def load_funding_ann_daily(refresh: bool = True, symbol: str = "BTCUSDT") -> pd.Series:
    """
    回傳「每日年化資費（%）」序列，index 為日期。
    refresh=False 純讀全史快取（測試/回測用，零網路），**不併近期檔**：校準腳本靠「空的」
    判斷要重建全史，併了會默默拿 950 日的截短樣本去校準。
    """
    now = time.time()
    if refresh and (now - _mem_cache["ts"]) < _MIN_REFRESH_SEC and _mem_cache["series"] is not None:
        return _mem_cache["series"]
    df = _with_recent(refresh_cache(symbol)) if refresh else _read_cache()
    if df.empty:
        return pd.Series(dtype=float)
    rates = df.set_index("date")["fundingRate"]
    s = rates.resample("D").mean().dropna()
    if (rates.index >= s.index[-1]).sum() < 3:
        # 最後一日還沒結滿 3 筆：改用近三筆均值（全是已結算的，沒有前視）。只拿 00:00 單筆當
        # 日均，2023 起抄底資費子分 ≥6 的日子會從 22 日變 50 日，固定偏向「抄底分變高」。
        s.iloc[-1] = rates.tail(3).mean()
    s = s * 3 * 365
    if refresh:
        _mem_cache["ts"] = now
        _mem_cache["series"] = s
    return s


def funding_ann_hist(window: int = 400, refresh: bool = True, symbol: str = "BTCUSDT") -> list:
    """
    給 core.relative_low 用的純量序列：最近 window 日的年化資費（含今日、不含未來）。
    抓不到資料或資料過舊回空 list → core 端自動退回純絕對階梯（行為同 2026-08 之前）。
    """
    s = load_funding_ann_daily(refresh=refresh, symbol=symbol)
    if s.empty or _is_stale(s):
        return []
    return [float(v) for v in s.tail(window).values]


def funding_8h_daily_mean(refresh: bool = True, symbol: str = "BTCUSDT"):
    """
    最新一日的**日均**資費（%/8h）——給計分用，與校準口徑一致（當日未滿 3 筆時＝近三筆均值）。

    2026-08-25 獨立檢核 🟠 No.6：校準與稽核都用 `resample('D').mean()` 的日均年化，
    但 BTC_WATCH.get_funding_rate() 回的是單筆 lastFundingRate，
    單筆年化的波動比日均大 **1.15 倍**（新環境 std 5.04 vs 4.38、最低 -16.62% vs -11.06%）
    → 生產值更常落在分布尾端，子項實際觸發率會**高於**校準值。
    面板顯示仍用即時單筆（那才是「現在的費率」），**計分改吃這個**。
    取不到或資料過舊回 None → 呼叫端退回即時值（行為同 2026-08 之前）。
    """
    s = load_funding_ann_daily(refresh=refresh, symbol=symbol)
    if s.empty or _is_stale(s):
        return None
    return float(s.iloc[-1]) / (3 * 365)
