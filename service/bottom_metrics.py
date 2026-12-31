"""
service/bottom_metrics.py
鏈上底部錨指標服務 — Realized Price / Balanced Price / CVDD / MVRV-Z Score
─────────────────────────────────────────────────────────────────────
資料源：bitcoin-data.com（免費；約 4 年日線歷史；HTTP 429 會限流）
策略：
  1. 逐端點抓取，端點間 sleep 節流避開 429
  2. 成功結果落地 db/bottom_metrics_cache.json（跨 Streamlit cold start / 429 續用）
  3. 任一端點失敗 → 回退該端點的快取值；全失敗 → 回 None（呼叫端 graceful）

用途：core/bottom_floors 取各指標「最新值」當底部地板/錨點參考。
純資料層，無 Streamlit 依賴（dashboard 與 LINE script 共用）。
"""
import json
import os
import time
import logging
from datetime import datetime, timezone

import urllib3
import pandas as pd

from config import SSL_VERIFY
from core.http_client import safe_get

logger = logging.getLogger(__name__)

if not SSL_VERIFY:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_BASE  = "https://bitcoin-data.com/v1"
_CACHE = os.path.join(os.path.dirname(__file__), "..", "db", "bottom_metrics_cache.json")
_UA    = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}

# metric_key -> (endpoint, json value field)
# 註：sopr 為「相對高點/逃頂」用（SOPR 飆高 = 老韭菜/巨鯨倒貨派發）；
#     其餘為底部錨。同源同節流，故併於此單一服務。
_ENDPOINTS = {
    "realized_price": ("realized-price", "realizedPrice"),
    "balanced_price": ("balanced-price", "balancedPrice"),
    "cvdd":           ("cvdd",           "cvdd"),
    "mvrv_zscore":    ("mvrv-zscore",    "mvrvZscore"),
    "sopr":           ("sopr",           "sopr"),
}

_THROTTLE_SEC      = 4.0    # 端點間隔，避開 bitcoin-data.com burst 限流
_RATE_LIMIT_WAIT   = 20.0   # 遇 429 的長退避
_MAX_429_RETRY     = 3
_CACHE_MAX_AGE_H   = 12
_FAIL_COOLDOWN_H   = 2      # 抓失敗但有舊值可用的指標，隔多久再試（避免每次呼叫都撞 429 長退避）


def _load_json(path: str) -> dict:
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def _save_json(path: str, obj: dict) -> None:
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(obj, f)
    except Exception as e:
        logger.warning(f"[bottom_metrics] 快取寫入失敗（{path}）：{e}")


def _fetch_one(endpoint: str, val_key: str) -> dict:
    """抓單一端點 → {date_str: value}。
    改用 core.http_client.safe_get（統一 UA／重試）；backoff_factor 設為 429 長退避秒數，
    對限流／連線失敗做 20→40→80s 指數退避，最終失敗拋例外交由外層回退快取。"""
    url = f"{_BASE}/{endpoint}"
    r = safe_get(url, headers=_UA, timeout=25,
                 retries=_MAX_429_RETRY, backoff_factor=_RATE_LIMIT_WAIT,
                 verify=SSL_VERIFY)
    out = {}
    for row in r.json():
        d = row.get("d")
        v = row.get(val_key)
        if d and v is not None:
            try:
                out[d] = float(v)
            except (TypeError, ValueError):
                continue
    if not out:
        raise ValueError(f"{endpoint} 回傳空資料")
    return out


def fetch_bottom_metrics(force: bool = False) -> dict:
    """
    回傳 {metric_key: {date_str: value}}（含 latest helper 由呼叫端取用）。
    新鮮快取（< _CACHE_MAX_AGE_H 小時）直接用，不打 API；force=True 強制重抓。

    每個指標各記抓取時間（`_ts_by`）：舊版只有一個 `_ts`，五個端點成功一個就整份算新鮮，
    失敗的那幾個要再等 12 小時才重試，可能連續多天停在舊值。
    """
    cache = _load_json(_CACHE)
    now = time.time()
    ts_by = dict(cache.get("_ts_by") or {})
    fail_by = dict(cache.get("_fail_by") or {})

    def _due(key) -> bool:
        if force or key not in cache:
            return True
        if now - ts_by.get(key, 0) < _CACHE_MAX_AGE_H * 3600:
            return False
        return now - fail_by.get(key, 0) >= _FAIL_COOLDOWN_H * 3600

    due = [k for k in _ENDPOINTS if _due(k)]
    result = {k: cache[k] for k in _ENDPOINTS if k in cache}
    for i, key in enumerate(due):
        if i:
            time.sleep(_THROTTLE_SEC)
        ep, vk = _ENDPOINTS[key]
        try:
            result[key] = _fetch_one(ep, vk)
            ts_by[key] = time.time()
            fail_by.pop(key, None)
        except Exception as e:
            logger.warning(f"[bottom_metrics] {ep} 抓取失敗（{type(e).__name__}），回退快取")
            fail_by[key] = time.time()

    if due:
        cache.update(result)
        cache["_ts_by"], cache["_fail_by"] = ts_by, fail_by
        cache.pop("_ts", None)      # 舊格式的單一時間戳：改版後第一次全部重抓，之後不再使用
        _save_json(_CACHE, cache)

    return result


# 免費版的 Realized Price／MVRV-Z／SOPR 固定晚 7 天：端點自己回 "delayed": true、
# "Real-time data (last 7 days) requires an active subscription"（2026-12-31 實查）。
# 所以超過 9 天才算異常要提醒；平常只在總經頁列出各指標的日期
_STALE_DAYS = 9
_LABELS = {"realized_price": "Realized Price", "balanced_price": "Balanced Price", "cvdd": "CVDD",
           "mvrv_zscore": "MVRV-Z", "sopr": "SOPR"}


def format_metric_dates(dates: dict) -> str:
    """{指標: 最後日期} → 「MVRV-Z、SOPR 到 2026-12-24」；同一天的併在一起，空的回空字串。"""
    by_date = {}
    for key, d in (dates or {}).items():
        by_date.setdefault(d, []).append(_LABELS.get(key, key))
    return "；".join(f"{'、'.join(names)} 到 {d}" for d, names in sorted(by_date.items()))


def get_latest_bottom_metrics(force: bool = False) -> dict:
    """
    回傳各指標最新一筆值（float）：
      {realized_price, balanced_price, cvdd, mvrv_zscore, sopr, asof, dates, stale}
    缺漏的指標為 None。asof＝各指標最後日期中最新的那個，**不代表每個指標都到這天**；
    dates＝{指標: 最後日期}；stale＝其中過舊的（值照樣回傳，計分沒有排除，由畫面標明）。
    """
    raw = fetch_bottom_metrics(force=force)
    out = {k: None for k in _ENDPOINTS}
    asof = None
    dates, stale = {}, {}
    today = datetime.now(timezone.utc).date()
    for key, series in raw.items():
        if not series:
            continue
        last_d = max(series.keys())
        out[key] = series[last_d]
        dates[key] = last_d
        if asof is None or last_d > asof:
            asof = last_d
        try:
            if (today - datetime.strptime(last_d[:10], "%Y-%m-%d").date()).days > _STALE_DAYS:
                stale[key] = last_d
        except ValueError:
            logger.warning(f"[bottom_metrics] {key} 日期格式不明：{last_d}")
    out["asof"] = asof
    out["dates"] = dates
    out["stale"] = stale
    return out


_HASHRATE_URL   = "https://api.blockchain.info/charts/hash-rate"
_HASHRATE_CACHE = os.path.join(os.path.dirname(__file__), "..", "db", "hashrate_history.json")


def fetch_hashrate_history_ths(force: bool = False) -> dict:
    """
    全網算力歷史 {date_str: hashrate_TH/s}（blockchain.info charts，全期日線）。
    含 12h 持久化快取；失敗回退快取。供礦工成本歷史重建。
    """
    cache = _load_json(_HASHRATE_CACHE)
    if (not force and cache.get("_ts")
            and (time.time() - cache["_ts"]) < _CACHE_MAX_AGE_H * 3600
            and cache.get("data")):
        return cache["data"]

    try:
        r = safe_get(
            _HASHRATE_URL,
            params={"timespan": "all", "format": "json", "sampled": "true"},
            headers=_UA, timeout=30, verify=SSL_VERIFY,
        )
        from datetime import datetime as _dt, timezone as _tz
        data = {}
        for pt in r.json().get("values", []):
            d = _dt.fromtimestamp(pt["x"], tz=_tz.utc).strftime("%Y-%m-%d")
            data[d] = float(pt["y"])   # 已是 TH/s
        if not data:
            raise ValueError("hash-rate 回傳空資料")
        _save_json(_HASHRATE_CACHE, {"_ts": time.time(), "data": data})
        return data
    except Exception as e:
        logger.warning(f"[bottom_metrics] 算力歷史抓取失敗（{type(e).__name__}），回退快取")
        return cache.get("data", {})


def to_frame(metric_key: str, force: bool = False) -> pd.DataFrame:
    """單一指標轉 DataFrame（index=date naive, 欄=value），供回測/疊圖。"""
    raw = fetch_bottom_metrics(force=force)
    series = raw.get(metric_key) or {}
    if not series:
        return pd.DataFrame()
    df = pd.DataFrame(
        sorted(series.items()), columns=["date", metric_key]
    )
    df["date"] = pd.to_datetime(df["date"])
    return df.set_index("date")
