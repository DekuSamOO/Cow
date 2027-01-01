"""
scripts/price_alert.py
1 BTC ROAD 價格警報腳本（GitHub Actions 每小時觸發）

監控關鍵門檻：
  - BTC <= config.ALERT_PRICE_LOW（防守線）→ 防守事件：馬丁格爾轉換 + 補保證金
  - 事件期間 BTC 再下探到 DEFENSE_LADDER 某一階觸發價 → 該階到價推播（2026-11-20 立）。
    首響當下已觸及的階算「已通知」（首響推移表已標 🔴）；之後每階每事件只推一次，
    與 24h 決策窗獨立（窗關閉後仍會推——到新一階是新的決策點）；rearm 時清空。
  - BTC < config.PREREG_PESSIMISTIC_FLOOR → PREREG 事前保險絲：決策卡一律走「不防守」
    （2026-11-20 立；每次跌破推一次，rearm 時清除）

防重複推播：alert_state.json 的 armed_defense（遲滯）。跌破推一次後解除武裝，
要回升到「門檻＋ALERT_PRICE_REARM_GAP」才重新武裝；重新武裝後再跌破就是新事件，
同一天也照推（2026-12-26 使用者拍板；之前另有「每曆日最多一次」，當天第二次跌破會漏推）。

決策窗的提醒與收尾看的是「事件還在不在」（未達重新武裝價），不是「現在在不在線下」：
價格彈回防守線與重新武裝價之間時照樣計時（2026-12-27；之前會整段停擺、24 小時收尾也不推）。
"""

import json
import os
import sys
import threading
from core.http_client import safe_get
from core.secret_id import secret_id as _tier_id   # 觸發價的代號；不存「第幾階」：事件中重算階梯時，新觸發價要再推
import urllib3
from datetime import datetime, timezone


from config import (SSL_VERIFY, ALERT_PRICE_LOW, ALERT_PRICE_REARM_GAP,
                    DEFENSE_DECISION_WINDOW_H, DEFENSE_REMINDER_HOURS, DEFENSE_LADDER,
                    PREREG_PESSIMISTIC_FLOOR)
from service.notification.facade import (notify_defense_line, notify_defense_reminder,
                                         notify_defense_window_close, notify_defense_tier,
                                         notify_prereg_fuse)

if not SSL_VERIFY:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
_REPO_ROOT  = os.path.dirname(_SCRIPT_DIR)

# GitHub Actions artifact 下載後放在 repo 根目錄
STATE_FILE = os.path.join(_REPO_ROOT, "alert_state.json")

# 本場推送失敗清單（2026-11-20，余力 B 抓蟲 B5 No.1）：facade 的防守推播失敗只回 False／
# {'line': False}、不拋例外，舊版又丟掉回傳值 → 首響失敗仍「解除武裝」、提醒失敗仍前進 idx，
# 全量防守訊息永久遺失且 exit 0。改為失敗不前進 state（下一小時重送），並在 Actions 上寫標記檔。
_SEND_FAILURES: list = []
SEND_FAILURE_MARKER = os.path.join(_REPO_ROOT, "line_send_failures.txt")


# 決策窗的提醒與收尾看的是「事件過了多久」，推失敗下一場照時間重送，不必重看同一段價格；
# 其餘（首響、階梯、保險絲）看的是價格，推失敗要扣住取樣起點（見 main 結尾）
_WINDOW_LABEL = "決策窗"


# Actions 的執行紀錄是公開的：scripts/price_alert_ci.py 把本腳本的輸出全部收進加密檔，只有經 _public() 的行才會公開。
# 能公開的只有現價與抓現價的錯誤；哪一場觸發、推了什麼、哪則推播失敗都不行。
# 取樣區間的起點、最低價、抓取失敗訊息（含網址參數）也不行：抓取失敗後，下一場的起點會因是否在防守事件中而不同。
PUBLIC_LOG = os.path.join(_REPO_ROOT, "alert_public.log")
_PRICE_LABEL = "現價來源全部失敗"


def _public(msg: str) -> None:
    print(msg)
    if os.getenv("GITHUB_ACTIONS"):
        with open(PUBLIC_LOG, "a", encoding="utf-8") as f:
            f.write(msg + "\n")


def _record_send_failure(label: str) -> None:
    print(f"❌ {label} 推送失敗：state 不前進，下次執行重送")
    _SEND_FAILURES.append(label)


def _write_send_failure_marker() -> None:
    """只在 GitHub Actions 寫標記檔（本機閘門擋下也算失敗，不該在 repo 留檔）。"""
    if not _SEND_FAILURES:
        return
    print(f"X 本場共 {len(_SEND_FAILURES)} 項失敗：{_SEND_FAILURES}")
    if not os.getenv("GITHUB_ACTIONS"):
        return
    with open(SEND_FAILURE_MARKER, "w", encoding="utf-8") as f:
        # workflow 會把這個檔印在公開紀錄：是哪一則推播失敗不寫（寫了等於公開這場有觸發什麼）
        f.write("\n".join(sorted({x if x.startswith(_PRICE_LABEL) else "推播失敗（細節在加密紀錄）" for x in _SEND_FAILURES})) + "\n")


def _load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                state = json.load(f)
            if state.get("defense_tiers_notified"):      # 2026-12-27 前的狀態檔存的是價格 → 換成代號
                state["defense_tiers_notified"] = sorted(_notified_ids(state["defense_tiers_notified"]))
            return state
        except Exception:
            pass
    return {"last_defense_date": None}  # armed_defense 缺鍵時由呼叫端 .get(..., True) 視為已武裝


def _save_state(state: dict) -> None:
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def _now() -> datetime:
    """UTC now（抽函式供測試凍結時間；main 內日期/窗計時一律同源自此）。"""
    return datetime.now(timezone.utc)


def _due_reminder_idx(elapsed_h: float, sent_idx: int) -> int:
    """
    U5-①：回傳「已到期的最後一個里程碑 index＋1」（純函數供測試）。

    milestones = DEFENSE_REMINDER_HOURS（事件起算小時）。Actions 若停擺數小時，
    補推時只推最新一則、跳過中間積欠的（catch-up 不轟炸）。
    回傳值 > sent_idx 表示有新提醒要推；推播後把 state 的 idx 更新為回傳值。
    """
    idx = sent_idx
    for i in range(sent_idx, len(DEFENSE_REMINDER_HOURS)):
        if elapsed_h >= DEFENSE_REMINDER_HOURS[i]:
            idx = i + 1
    return idx


def _notified_ids(notified) -> set:
    """已通知清單 → 代號集合（舊狀態檔裡的價格順便換成代號）。"""
    return {t if isinstance(t, str) else _tier_id(t) for t in (notified or [])}


def _hit_tier_ids(price: float, ladder) -> list:
    """回傳現價已觸及（price <= 觸發價）的各階代號（純函數供測試）。"""
    return sorted({_tier_id(row[0]) for row in ladder if price <= float(row[0])})


def _new_tier_hits(price: float, ladder, notified) -> list:
    """回傳「已觸及但本事件尚未通知」的 (階序 1-based, 該列) 清單（純函數供測試）。"""
    done = _notified_ids(notified)
    return [(i, row) for i, row in enumerate(ladder, 1)
            if price <= float(row[0]) and _tier_id(row[0]) not in done]


def _maybe_push_tiers(price: float, state: dict) -> None:
    """事件期間（未武裝）到新一階就推；推播失敗不記為已通知，下次重試。"""
    hits = _new_tier_hits(price, DEFENSE_LADDER, state.get("defense_tiers_notified"))
    if not hits:
        return
    labels = "、".join(f"第{i}階" for i, _ in hits)       # 公開 log 不印防守數字（見 main 開頭）
    print(f"🪜 防守階梯到價：BTC ${price:,.0f} 觸及 {labels}，推播該階動作")
    if notify_defense_tier(price, hits):
        state["defense_tiers_notified"] = sorted(
            _notified_ids(state.get("defense_tiers_notified")) | {_tier_id(r[0]) for _, r in hits})
    else:
        _record_send_failure("防守階梯到價")


def _tick_decision_window(price: float, state: dict) -> None:
    """事件進行中：到里程碑就提醒、滿 24 小時就收尾（每則只推一次；推失敗不前進，下次重送）。

    price 是當下現價，只寫進文案，不拿來判定。"""
    elapsed_h = (_now() - datetime.fromisoformat(state["defense_event_start"])).total_seconds() / 3600.0
    if elapsed_h >= DEFENSE_DECISION_WINDOW_H:
        print(f"🔒 決策窗屆滿（{elapsed_h:.1f}h ≥ {DEFENSE_DECISION_WINDOW_H}h），推播窗關閉（預設不防守）")
        if notify_defense_window_close(price):
            state["defense_window_closed"] = True
        else:
            _record_send_failure(f"{_WINDOW_LABEL}屆滿")
        return
    sent_idx = state.get("defense_reminder_idx", 0)
    due_idx = _due_reminder_idx(elapsed_h, sent_idx)
    if due_idx > sent_idx:
        print(f"⏰ 決策窗提醒：事件後 {elapsed_h:.1f}h，推播第 {due_idx} 則里程碑提醒")
        if notify_defense_reminder(price, elapsed_h, due_idx):
            state["defense_reminder_idx"] = due_idx
        else:
            _record_send_failure(f"{_WINDOW_LABEL}第 {due_idx} 則提醒")
    else:
        print(f"ℹ️  決策窗內（{elapsed_h:.1f}h），下個里程碑未到，略過。")


# 現價來源依序試，前一個失敗才用下一個（GitHub Actions 是美國 IP，Binance 可能回 451，所以排最後）
_PRICE_SOURCES = (
    ("Coinbase", "https://api.coinbase.com/v2/prices/BTC-USD/spot",
     lambda j: j["data"]["amount"]),
    ("Kraken", "https://api.kraken.com/0/public/Ticker?pair=XBTUSD",
     lambda j: j["result"]["XXBTZUSD"]["c"][0]),
    ("Binance", "https://api.binance.com/api/v3/ticker/price?symbol=BTCUSDT",
     lambda j: j["price"]),
)


def fetch_btc_price() -> float | None:
    """取得 BTC 現價：依 _PRICE_SOURCES 順序，全部失敗回 None。"""
    for name, url, pick in _PRICE_SOURCES:
        try:
            resp = safe_get(url, timeout=10, verify=SSL_VERIFY)
            resp.raise_for_status()
            price = float(pick(resp.json()))
            if not 0 < price < float("inf"):      # 0、負數、NaN 都不是價格，不可拿去判防守線
                raise ValueError(f"價格不合理：{price}")
            _public(f"✅ BTC 現價（{name}）: ${price:,.0f}")
            return price
        except Exception as e:  # noqa: BLE001
            _public(f"❌ {name} 取得 BTC 現價失敗: {e}")
    return None


WINDOW_FALLBACK_MIN = 90    # 沒有上次取樣時間時往回看幾分鐘（排程每小時一次、實際常延遲半小時）
WINDOW_MAX_MIN = 300        # Coinbase candles 單次上限 300 根 1 分 K


def _window_start(state: dict, end: datetime) -> datetime:
    """取樣區間起點：上次取樣時間（上限往回 300 分鐘）；沒有紀錄就往回 90 分鐘（純函數供測試）。"""
    from datetime import timedelta
    floor = end - timedelta(minutes=WINDOW_MAX_MIN)
    last = state.get("last_check_at")
    if last:
        try:
            return max(datetime.fromisoformat(last), floor)
        except ValueError:
            pass
    return end - timedelta(minutes=WINDOW_FALLBACK_MIN)


def fetch_window_low(start: datetime, end: datetime) -> float | None:
    """取樣區間內 Coinbase BTC-USD 1 分 K 的最低價（2026-12-07 立）。

    12-05 No.7 在兩次整點取樣之間被插針強平（06:47 取 45,564、07:48 取 45,552，07:05 插到約 42K），
    只看當下現價會整段漏掉。任何失敗回 None → 呼叫端退回只用現價，絕不擋警報。"""
    try:
        resp = safe_get(
            "https://api.exchange.coinbase.com/products/BTC-USD/candles",
            params={"granularity": 60, "start": start.isoformat(timespec="seconds"),
                    "end": end.isoformat(timespec="seconds")},
            timeout=10,
            verify=SSL_VERIFY,
        )
        resp.raise_for_status()
        lows = [float(c[1]) for c in resp.json() if isinstance(c, list) and len(c) >= 2]
        return min(lows) if lows else None
    except Exception as e:  # noqa: BLE001
        print(f"⚠️ 取樣區間最低價取得失敗（改只用現價）: {e}")
        return None


# 日報同一套取數在雲端近 100 場中位數 92 秒、最久 129 秒（2026-12-27 查）。
# 加上推播，要在 price_alert_ci.SLOT_SEC 之內結束，否則步驟耗時會露出「這場是首響」
FUSE2_TIMEOUT_SEC = 150


def _fuse2_line_live() -> str:
    """防守事件當下算一次 PREREG 保險絲②（2026-12-01 使用者拍板 3A）。

    price_alert 與日報的 state 各自獨立，所以不讀日報結果、當場取數；任何失敗或逾時都回「無法判定」，
    絕不擋防守推播（防守警報寧可少一行也不可丟失）。"""
    box = {}

    def work():
        try:
            from core.bottom_floors import fuse2_text
            from scripts.daily_line_notify import get_decision_data
            be = (get_decision_data(with_radars=False) or {}).get("bottom_eval") or {}
            box["text"] = fuse2_text(be.get("prereg_fuse2"))
        except Exception as e:  # noqa: BLE001
            box["error"] = e

    try:
        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(FUSE2_TIMEOUT_SEC)
        if "text" in box:
            return box["text"]
        raise box.get("error") or TimeoutError()
    except Exception as e:  # noqa: BLE001
        return f"PREREG 保險絲②：無法判定（取數失敗 {type(e).__name__}）→ 🟠 視同亮：防守一律不注資"


def main() -> None:
    # repo 是 public，Actions log 與 artifact 任何人可看：防守價、重新武裝價、階梯觸發價一律不 print、不存進 state；
    # 在 Actions 上，除了 _public() 的行，其餘輸出與狀態檔都加密（守門 tests/test_public_log_masking.py、test_price_alert_ci.py）
    price = fetch_btc_price()
    if price is None:
        # 這一場等於沒有盯盤，不可綠燈帶過：寫標記檔讓 workflow 在上傳狀態「之後」判失敗並發告警
        # （直接 exit 1 會跳過上傳）。狀態不動，下一場從上次取樣時間補查。
        names = "／".join(n for n, _, _ in _PRICE_SOURCES)
        _public(f"::error title=price_alert::{_PRICE_LABEL}（{names}），本場沒有檢查防守線")
        _SEND_FAILURES.append(f"{_PRICE_LABEL}（{names}），本場沒有檢查防守線")
        _write_send_failure_marker()
        sys.exit(0)

    state = _load_state()
    # 2026-12-07 使用者拍板：門檻判定改用「上次取樣以來的最低價」與現價取低者（抓兩次取樣之間的插針）。
    #   下方所有判定與推播都用這個價；回升重新武裝也跟著要求區間最低價站回門檻之上（較保守）。
    check_end = _now()
    window_start = _window_start(state, check_end)
    spot = price      # 真正的現價，只給文案用；判定一律用 price
    window_low = fetch_window_low(window_start, check_end)
    if window_low is not None:   # 每場都印，加密紀錄才看得出區間最低價有沒有真的抓到
        print(f"取樣區間 {window_start:%m-%d %H:%M}～{check_end:%H:%M} UTC 最低 ${window_low:,.0f}")
    if window_low is not None and window_low < price:
        print(f"📉 取樣區間最低 ${window_low:,.0f}（現價 ${price:,.0f}），判定改用區間最低")
        price = window_low
    today = _now().date().isoformat()
    armed = state.get("armed_defense", True)  # 舊 state 檔無此鍵 → 視為已武裝

    # ── 防守事件：防守線警報（遲滯：單次跌破只推一次全量，回升超過門檻+GAP 才重新武裝）──
    # U5-①（2026-07-14）：全量警報後進入 24h 決策窗——窗內按 DEFENSE_REMINDER_HOURS
    # 里程碑重推短提醒，屆滿推「窗關閉＝預設不防守（U5-②）」後本事件靜默直到 rearm。
    rearm_price = ALERT_PRICE_LOW + ALERT_PRICE_REARM_GAP
    window_open = bool(not armed and state.get("defense_event_start") and not state.get("defense_window_closed"))
    if price <= ALERT_PRICE_LOW:
        if armed:
            print(f"🛡️  防守事件：BTC ${price:,.0f} 跌到防守線，發送防守警報（三連響）")
            # 以 LINE 為準：只有 Telegram 送到也算失敗——維持武裝、下一小時整組重送
            # （重複一則 Telegram 的代價遠小於全量防守訊息遺失）
            if (notify_defense_line(price, fuse_line=_fuse2_line_live(), spot=spot) or {}).get("line"):
                state["last_defense_date"] = today
                state["armed_defense"] = False  # 解除武裝：全量警報只推一次，後續走決策窗提醒
                state["defense_event_start"] = _now().isoformat(timespec="seconds")
                state["defense_reminder_idx"] = 0
                state["defense_window_closed"] = False
                # 首響推移表已標出當下觸及的階，視為已通知，避免同一場再推一次
                state["defense_tiers_notified"] = _hit_tier_ids(price, DEFENSE_LADDER)
            else:
                _record_send_failure("防守首響")
        elif window_open:
            _tick_decision_window(spot, state)
        else:
            reason = "事件已收尾（回升到重新武裝價才重新武裝）"
            print(f"ℹ️  BTC ${price:,.0f} 在防守線或以下，{reason}，略過。")
        # 階梯到價：只在事件進行中（已推過首響、尚未 rearm）判斷，與決策窗是否關閉無關
        if not state.get("armed_defense", True) and state.get("defense_event_start"):
            _maybe_push_tiers(price, state)
        # PREREG 事前保險絲：跌破悲觀外插 → 決策卡一律走不防守（每次跌破推一次，rearm 清除）
        if price < PREREG_PESSIMISTIC_FLOOR and not state.get("prereg_fuse_notified"):
            print(f"🧯 PREREG 事前保險絲：BTC ${price:,.0f} < 悲觀外插 ${PREREG_PESSIMISTIC_FLOOR:,.0f}")
            if notify_prereg_fuse(price):
                state["prereg_fuse_notified"] = True
            else:
                _record_send_failure("PREREG 保險絲")
    else:
        if not armed and price >= rearm_price:
            state["armed_defense"] = True
            state.pop("defense_event_start", None)   # U5-①：清事件狀態，下次跌破重新開窗
            state.pop("defense_reminder_idx", None)
            state.pop("defense_window_closed", None)
            state.pop("defense_tiers_notified", None)
            state.pop("prereg_fuse_notified", None)
            print(f"🔄 BTC ${price:,.0f} 回到重新武裝價，防守警報重新武裝。")
        elif window_open:   # 防守線與重新武裝價之間：事件還沒結束，提醒與收尾照時間走（階梯與保險絲不在線上判）
            _tick_decision_window(spot, state)
        else:
            print(f"✓ BTC ${price:,.0f}，未觸及防守門檻。")

    # 本場有「看價格」的推播失敗就不前進取樣起點：下一場重看同一段區間最低價，失敗的推播才重送得出來。
    # 決策窗的提醒與收尾不算：扣住的話，下一場又看到舊低點、不重新武裝，再跌破就沒有首響
    # 武裝中抓不到區間最低價也不前進（停在這場的起點），下一場補查同一段，中間的插針才不會漏；
    # 事件中（含這場剛首響或剛重新武裝）起點照樣前進，否則回升那場又看到舊低點、不重新武裝，再跌破就沒有首響，
    # 或拿上一個事件的低點再響一次（代價：事件中抓不到的那段若插到新一階會漏）。
    if all(f.startswith(_WINDOW_LABEL) for f in _SEND_FAILURES):
        next_start = window_start if window_low is None and armed and state.get("armed_defense", True) else check_end
        state["last_check_at"] = next_start.isoformat(timespec="seconds")
    _save_state(state)
    _write_send_failure_marker()


def _run_and_exit() -> None:
    main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)      # 取數逾時的執行緒可能還卡著，不等它（狀態與標記檔在 main() 裡已寫完）


if __name__ == "__main__":
    _run_and_exit()
