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

防重複推播：使用 alert_state.json 記錄今日已推播的警報，
每個警報每個曆日最多推一次，避免 BTC 在門檻附近震盪時狂轟。
"""

import json
import os
import sys
from core.http_client import safe_get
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


def _record_send_failure(label: str) -> None:
    print(f"❌ {label} 推送失敗：state 不前進，下次執行重送")
    _SEND_FAILURES.append(label)


def _write_send_failure_marker() -> None:
    """只在 GitHub Actions 寫標記檔（本機閘門擋下也算失敗，不該在 repo 留檔）。"""
    if not _SEND_FAILURES:
        return
    print(f"X 本場共 {len(_SEND_FAILURES)} 則推送失敗：{_SEND_FAILURES}")
    if not os.getenv("GITHUB_ACTIONS"):
        return
    with open(SEND_FAILURE_MARKER, "w", encoding="utf-8") as f:
        f.write("\n".join(_SEND_FAILURES) + "\n")


def _load_state() -> dict:
    if os.path.exists(STATE_FILE):
        try:
            with open(STATE_FILE) as f:
                return json.load(f)
        except Exception:
            pass
    return {"last_defense_date": None}  # armed_defense 缺鍵時由呼叫端 .get(..., True) 視為已武裝


def _save_state(state: dict) -> None:
    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


def _now() -> datetime:
    """UTC now（抽函式供測試凍結時間；main 內日期/窗計時一律同源自此）。"""
    return datetime.now(timezone.utc)


def _should_alert(last_date: str | None) -> bool:
    """當日曆日與上次推播日期不同時才推播（每天最多一次）。"""
    return last_date != _now().date().isoformat()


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


def _hit_tier_triggers(price: float, ladder) -> list:
    """回傳現價已觸及（price <= 觸發價）的各階觸發價（純函數供測試）。"""
    return [float(row[0]) for row in ladder if price <= float(row[0])]


def _new_tier_hits(price: float, ladder, notified) -> list:
    """回傳「已觸及但本事件尚未通知」的 (階序 1-based, 該列) 清單（純函數供測試）。"""
    done = {float(t) for t in (notified or [])}
    return [(i, row) for i, row in enumerate(ladder, 1)
            if price <= float(row[0]) and float(row[0]) not in done]


def _maybe_push_tiers(price: float, state: dict) -> None:
    """事件期間（未武裝）到新一階就推；推播失敗不記為已通知，下次重試。"""
    hits = _new_tier_hits(price, DEFENSE_LADDER, state.get("defense_tiers_notified"))
    if not hits:
        return
    labels = "、".join(f"第{i}階 ${float(r[0]):,.0f}" for i, r in hits)
    print(f"🪜 防守階梯到價：BTC ${price:,.0f} 觸及 {labels}，推播該階動作")
    if notify_defense_tier(price, hits):
        state["defense_tiers_notified"] = sorted(
            set(state.get("defense_tiers_notified") or []) | {float(r[0]) for _, r in hits},
            reverse=True)
    else:
        _record_send_failure("防守階梯到價")


def fetch_btc_price() -> float | None:
    """透過 Coinbase 公開 API 取得 BTC 現價（GitHub Actions 環境適用）。"""
    try:
        resp = safe_get(
            "https://api.coinbase.com/v2/prices/BTC-USD/spot",
            timeout=10,
            verify=SSL_VERIFY,
        )
        resp.raise_for_status()
        price = float(resp.json()["data"]["amount"])
        print(f"✅ BTC 現價: ${price:,.0f}")
        return price
    except Exception as e:
        print(f"❌ 取得 BTC 現價失敗: {e}")
        return None


def _fuse2_line_live() -> str:
    """防守事件當下算一次 PREREG 保險絲②（2026-12-01 使用者拍板 3A）。

    price_alert 與日報的 state 各自獨立，所以不讀日報結果、當場取數；任何失敗都回「無法判定」，
    絕不擋防守推播（防守警報寧可少一行也不可丟失）。"""
    try:
        from core.bottom_floors import fuse2_text
        from scripts.daily_line_notify import get_decision_data
        be = (get_decision_data() or {}).get("bottom_eval") or {}
        return fuse2_text(be.get("prereg_fuse2"))
    except Exception as e:  # noqa: BLE001
        return f"PREREG 保險絲②：無法判定（取數失敗 {type(e).__name__}）"


def main() -> None:
    price = fetch_btc_price()
    if price is None:
        print("無法取得現價，本次跳過警報檢查。")
        sys.exit(0)

    state = _load_state()
    today = _now().date().isoformat()
    armed = state.get("armed_defense", True)  # 舊 state 檔無此鍵 → 視為已武裝

    # ── 防守事件：防守線警報（遲滯：單次跌破只推一次全量，回升超過門檻+GAP 才重新武裝）──
    # U5-①（2026-07-14）：全量警報後進入 24h 決策窗——窗內按 DEFENSE_REMINDER_HOURS
    # 里程碑重推短提醒，屆滿推「窗關閉＝預設不防守（U5-②）」後本事件靜默直到 rearm。
    rearm_price = ALERT_PRICE_LOW + ALERT_PRICE_REARM_GAP
    if price <= ALERT_PRICE_LOW:
        if armed and _should_alert(state.get("last_defense_date")):
            print(f"🛡️  防守事件：BTC ${price:,.0f} <= ${ALERT_PRICE_LOW:,.0f}，發送防守警報（三連響）")
            # 以 LINE 為準：只有 Telegram 送到也算失敗——維持武裝、下一小時整組重送
            # （重複一則 Telegram 的代價遠小於全量防守訊息遺失）
            if (notify_defense_line(price, fuse_line=_fuse2_line_live()) or {}).get("line"):
                state["last_defense_date"] = today
                state["armed_defense"] = False  # 解除武裝：全量警報只推一次，後續走決策窗提醒
                state["defense_event_start"] = _now().isoformat(timespec="seconds")
                state["defense_reminder_idx"] = 0
                state["defense_window_closed"] = False
                # 首響推移表已標出當下觸及的階，視為已通知，避免同一場再推一次
                state["defense_tiers_notified"] = _hit_tier_triggers(price, DEFENSE_LADDER)
            else:
                _record_send_failure("防守首響")
        elif not armed and state.get("defense_event_start") and not state.get("defense_window_closed"):
            elapsed_h = (_now() - datetime.fromisoformat(state["defense_event_start"])
                         ).total_seconds() / 3600.0
            if elapsed_h >= DEFENSE_DECISION_WINDOW_H:
                print(f"🔒 決策窗屆滿（{elapsed_h:.1f}h ≥ {DEFENSE_DECISION_WINDOW_H}h），推播窗關閉（預設不防守）")
                if notify_defense_window_close(price):
                    state["defense_window_closed"] = True
                else:
                    _record_send_failure("決策窗屆滿")
            else:
                sent_idx = state.get("defense_reminder_idx", 0)
                due_idx = _due_reminder_idx(elapsed_h, sent_idx)
                if due_idx > sent_idx:
                    print(f"⏰ 決策窗提醒：事件後 {elapsed_h:.1f}h，推播第 {due_idx} 則里程碑提醒")
                    if notify_defense_reminder(price, elapsed_h, due_idx):
                        state["defense_reminder_idx"] = due_idx
                    else:
                        _record_send_failure(f"決策窗第 {due_idx} 則提醒")
                else:
                    print(f"ℹ️  決策窗內（{elapsed_h:.1f}h），下個里程碑未到，略過。")
        else:
            reason = ("今日已推播" if armed
                      else f"事件已收尾（回升至 ${rearm_price:,.0f} 才重新武裝）")
            print(f"ℹ️  BTC ${price:,.0f} <= ${ALERT_PRICE_LOW:,.0f}，{reason}，略過。")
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
            print(f"🔄 BTC ${price:,.0f} >= ${rearm_price:,.0f}，防守警報重新武裝。")
        else:
            print(f"✓ BTC ${price:,.0f} > ${ALERT_PRICE_LOW:,.0f}，未觸及防守門檻。")

    _save_state(state)
    _write_send_failure_marker()


if __name__ == "__main__":
    main()
