from datetime import datetime
from config import ALERT_PRICE_LOW, ALERT_PRICE_REARM_GAP, DEFENSE_LADDER, DEFENSE_DECISION_CARD
from service.notification import core as _core
from service.notification.core import (
    _send_line_message,
    _send_telegram_message,
    _is_line_configured,
    _is_telegram_configured
)

def notify_swing_signal(
    signal_type: str,
    price: float,
    ema20: float,
    dist_pct: float,
    stop_price: float,
    capital: float = 0.0,
    use_line: bool = True,
    use_telegram: bool = True,
) -> dict:
    """
    波段策略訊號推播（同時支援 LINE + Telegram）。
    """
    result = {'line': False, 'telegram': False}

    signal_map = {
        'BUY':  ("🟢", "買進訊號 (BUY)", "甜蜜點！趨勢向上且回踩均線"),
        'SELL': ("🔴", "賣出訊號 (SELL)", "跌破均線，短期趨勢轉弱"),
        'WAIT': ("🟡", "乖離過大 (WAIT)", f"偏離 {dist_pct:.2f}%，勿追高"),
    }
    emoji, title, desc = signal_map.get(signal_type.upper(), ("🔵", signal_type, ""))
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")

    # ── 組裝訊息內容（純文字版本，LINE & Telegram 共用）──────────────
    text_lines = [
        f"{emoji} 【Antigravity v4】{title}",
        "━━━━━━━━━━━━━━━━━━",
        f"📅 時間: {now_str}",
        f"💰 BTC 現價: ${price:,.0f}",
        f"📐 EMA20: ${ema20:,.0f} (乖離 {dist_pct:+.2f}%)",
        f"🛑 建議止損: ${stop_price:,.0f}",
        "",
        f"📝 {desc}",
    ]
    if capital > 0:
        text_lines.append(f"💼 總資金: ${capital:,.0f}")
    plain_text = "\n".join(text_lines)

    # ── LINE 推播 ──────────────────────────────────────────────────────
    if use_line and _is_line_configured():
        result['line'] = _send_line_message([{"type": "text", "text": plain_text}])

    # ── Telegram 推播（使用 HTML 格式增強可讀性）──────────────────────
    if use_telegram and _is_telegram_configured():
        tg_lines = [
            f"{emoji} <b>【Antigravity v4】{title}</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"📅 時間: <code>{now_str}</code>",
            f"💰 BTC 現價: <b>${price:,.0f}</b>",
            f"📐 EMA20: ${ema20:,.0f} (乖離 <b>{dist_pct:+.2f}%</b>)",
            f"🛑 建議止損: <b>${stop_price:,.0f}</b>",
            "",
            f"📝 {desc}",
        ]
        if capital > 0:
            tg_lines.append(f"💼 總資金: <b>${capital:,.0f}</b>")
        result['telegram'] = _send_telegram_message("\n".join(tg_lines))

    return result

def notify_dual_invest_apy(
    product_type: str,
    strike: float,
    apy_pct: float,
    current_price: float,
    t_days: int,
    threshold_pct: float = 20.0,
    use_line: bool = True,
    use_telegram: bool = True,
) -> dict:
    """
    雙幣理財 APY 達標推播（同時支援 LINE + Telegram）。
    """
    result = {'line': False, 'telegram': False}

    if apy_pct < threshold_pct:
        return result

    product_map = {
        'SELL_HIGH': ("📈", "高賣 (持有BTC)", "Call Option"),
        'BUY_LOW':   ("📉", "低買 (持有USDT)", "Put Option"),
    }
    emoji, product_name, option_type = product_map.get(
        product_type.upper(), ("💰", product_type, "Unknown")
    )

    distance_pct = abs(strike / current_price - 1) * 100
    direction    = "高於" if product_type == 'SELL_HIGH' else "低於"
    now_str      = datetime.now().strftime("%Y-%m-%d %H:%M")

    # ── 組裝訊息內容 ──────────────────────────────────────────────────
    text_lines = [
        f"{emoji} 【雙幣理財】APY 達標通知",
        "━━━━━━━━━━━━━━━━━━",
        f"📅 時間: {now_str}",
        f"📦 產品: {product_name} ({option_type})",
        f"💰 BTC 現價: ${current_price:,.0f}",
        f"🎯 行權價: ${strike:,.0f}（{direction}現價 {distance_pct:.1f}%）",
        f"⏰ 期限: {t_days} 天",
        f"🔥 年化 APY: {apy_pct:.1f}% (門檻 {threshold_pct:.0f}%)",
        "",
        "⚠️ 注意：此為模型估算值，請結合市場情況判斷。",
    ]
    plain_text = "\n".join(text_lines)

    if use_line and _is_line_configured():
        result['line'] = _send_line_message([{"type": "text", "text": plain_text}])

    if use_telegram and _is_telegram_configured():
        tg_lines = [
            f"{emoji} <b>【雙幣理財】APY 達標通知</b>",
            "━━━━━━━━━━━━━━━━━━",
            f"📅 時間: <code>{now_str}</code>",
            f"📦 產品: <b>{product_name}</b> ({option_type})",
            f"💰 BTC 現價: <b>${current_price:,.0f}</b>",
            f"🎯 行權價: <b>${strike:,.0f}</b>（{direction}現價 {distance_pct:.1f}%）",
            f"⏰ 期限: {t_days} 天",
            f"🔥 年化 APY: <b>{apy_pct:.1f}%</b>（門檻 {threshold_pct:.0f}%）",
            "",
            "⚠️ 注意：此為模型估算值，請結合市場情況判斷。",
        ]
        result['telegram'] = _send_telegram_message("\n".join(tg_lines))

    return result

def send_test_message(platform: str = "all") -> dict:
    """
    發送測試訊息，驗證推播設定是否正確。
    """
    result = {'line': False, 'telegram': False}
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    test_text = (
        "✅ 比特幣投資戰情室 推播連線成功！\n"
        f"時間: {now_str}\n"
        "波段訊號與 APY 達標通知已啟用。"
    )

    if platform in ('line', 'all') and _is_line_configured():
        result['line'] = _send_line_message([{"type": "text", "text": test_text}])

    if platform in ('telegram', 'all') and _is_telegram_configured():
        tg_text = (
            "✅ <b>比特幣投資戰情室 Telegram Bot 連線成功！</b>\n"
            f"時間: <code>{now_str}</code>\n"
            "波段訊號與 APY 達標通知已啟用。"
        )
        result['telegram'] = _send_telegram_message(tg_text)

    return result


def build_defense_message(price: float, now_str: str = None, spot: float = None) -> str:
    """
    防守推播文案 — 由 config.DEFENSE_LADDER 動態組裝（單一真實來源，數字勿在本檔寫死）。
    抽成純函數供測試對拍（2026-07-04 C-1 修正：舊版寫死「關 2 台馬丁→強平 $37,000」
    為過時計畫且數字錯置，詳見 _governance/AUDIT-SUMMARY C-1 與 vault 馬丁數學稽核）。
    依現價標示各階狀態：🔴=已觸發應執行、⚪=尚未觸發（完整推移表一次推送；
    2026-11-20 起後續下探到新一階另推 build_defense_tier_alert 短訊息）。

    2026-09-07：P4 馬丁止盈重啟偵測整組移除（使用者拍板）。原因見 README 更新紀錄——
    Actions 美國 IP 取不到行情恆回 None、從未推播過一則，且六台幣本位網格全關後
    本表語義已由「補保證金」降為「彈藥動員」，沒有階梯要防守。
    改為固定警語：本表觸發價/釋出量一律「執行前必對帳重算」。
    """
    now_str = now_str or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    lines = [
        f"🛡️ BTC 跌破 ${ALERT_PRICE_LOW:,.0f}（1 BTC ROAD 防守事件）",
        "━━━━━━━━━━━━━━━━",
        f"💰 現價: ${price:,.0f}" if spot is None or spot == price
        else f"💰 現價: ${spot:,.0f}｜上次檢查以來最低: ${price:,.0f}（以最低價判定）",
        "━━━━━━━━━━━━━━━━",
        "📋 防守推移表（🔴=已觸發）:",
    ]
    for i, (trig, action, add_btc, liq_after, note) in enumerate(DEFENSE_LADDER, 1):
        mark = "🔴" if price <= trig else "⚪"
        lines.append(f"{mark} 第{i}階 ${trig:,.0f}：{action}")
        lines.append(f"　　+{add_btc} BTC → 強平價 ~${liq_after:,.0f}")
        if note:
            lines.append(f"　　⚠ {note}")
    lines += [
        "━━━━━━━━━━━━━━━━",
        "🃏 決策卡（此刻做一次性政策選擇，對照戰情室 final_low 區間·悲觀/點估/樂觀 與 ensemble_low）:",
    ]
    for card_line in DEFENSE_DECISION_CARD:
        lines.append(f"　• {card_line}")
    lines += ["━━━━━━━━━━━━━━━━"]
    lines += ["🔁 馬丁若已止盈重啟，本表觸發價/釋出量作廢——執行前必對帳重算"]
    lines += [f"🕐 時間: {now_str}"]
    return "\n".join(lines)


def build_defense_burst_texts(n_burst: int) -> list[str]:
    """U5-①：三連響的第 2~n 響短文案（純函數供測試對拍）。"""
    return [
        f"🚨🚨 防守警報 第{i}響／共{n_burst}響——請回看上一則防守推移表。"
        f"警報後 {_u5_window_h()}h 未行動＝預設不防守（U5-② 決策卡）"
        for i in range(2, n_burst + 1)
    ]


def build_defense_reminder(price: float, elapsed_h: float, nth: int) -> str:
    """U5-①：決策窗內里程碑提醒（純函數供測試對拍）。"""
    left_h = max(0, _u5_window_h() - elapsed_h)
    if price < ALERT_PRICE_LOW:
        where = f"仍低於防守線 ${ALERT_PRICE_LOW:,.0f}"
    elif price == ALERT_PRICE_LOW:
        where = f"正好在防守線 ${ALERT_PRICE_LOW:,.0f}"
    elif price >= ALERT_PRICE_LOW + ALERT_PRICE_REARM_GAP:   # 現價已站回，但這段期間的最低價還沒
        where = (f"已回升到重新武裝價 ${ALERT_PRICE_LOW + ALERT_PRICE_REARM_GAP:,.0f} 以上，"
                 "整段都站穩後本事件才結束")
    else:   # 2026-12-27：彈回線上但事件未結束時也會提醒，不可再寫「仍低於」
        where = (f"已回升到防守線 ${ALERT_PRICE_LOW:,.0f} 之上，"
                 f"未達重新武裝價 ${ALERT_PRICE_LOW + ALERT_PRICE_REARM_GAP:,.0f}")
    return (
        f"⏰ 防守決策窗提醒（第{nth}則）\n"
        f"💰 BTC 現價: ${price:,.0f}（{where}）\n"
        f"⏳ 距預設裁定剩 {left_h:.0f} 小時——屆時未行動＝預設不防守（U5-②）\n"
        f"📋 推移表與決策卡見首響訊息"
    )


def build_defense_window_close(price: float) -> str:
    """U5-①：24h 決策窗屆滿收尾（純函數供測試對拍）。"""
    return (
        f"🔒 防守決策窗關閉（{_u5_window_h()}h 屆滿）\n"
        f"💰 BTC 現價: ${price:,.0f}\n"
        f"📌 依 U5-② 預設政策：未行動＝不防守，本事件不再提醒\n"
        f"（價格回升重新武裝後，下次跌破會重新開窗）"
    )


def build_defense_tier_alert(price: float, hits: list) -> str:
    """防守事件期間下探到新一階的到價推播（2026-11-20 立；純函數供測試對拍）。

    hits：[(階序 1-based, DEFENSE_LADDER 列), ...]，數字一律來自該列（單一真實來源）。
    """
    lines = [f"🪜 防守階梯到價：BTC ${price:,.0f}", "━━━━━━━━━━━━━━━━"]
    for i, (trig, action, add_btc, liq_after, note) in hits:
        lines.append(f"🔴 第{i}階 ${trig:,.0f}：{action}")
        lines.append(f"　　+{add_btc} BTC → 強平價 ~${liq_after:,.0f}")
        if note:
            lines.append(f"　　⚠ {note}")
    lines += [
        "━━━━━━━━━━━━━━━━",
        "要不要做由你此刻決定（決策卡見首響）；不做＝維持現狀，這一階不會再提醒",
        # 2026-12-04：馬丁平倉後 BTC 留在現貨、階梯改「從現貨撥」仍有效，作廢條件改為「彈藥已投入批次」
        "🔁 馬丁若止盈重啟、或該階的 BTC 已投入批次，該階作廢——執行前必對帳重算",
    ]
    return "\n".join(lines)


def notify_defense_tier(price: float, hits: list) -> bool:
    """防守階梯到價推播（price_alert.py 驅動；走防守專用通道，未設時 fallback 日常）。"""
    return _send_defense_text(build_defense_tier_alert(price, hits))


def build_prereg_fuse_alert(price: float, floor: float) -> str:
    """PREREG 事前保險絲推播（2026-11-20 立；純函數供測試對拍）。
    正本：_governance/PREREG-season-falsification.md「三、與防守決策卡的連動」。"""
    return "\n".join([
        f"🧯 PREREG 事前保險絲：BTC ${price:,.0f} 跌破悲觀外插 ${floor:,.0f}",
        "━━━━━━━━━━━━━━━━",
        "若仍無止跌結構＝模型已被現實否證中，熊底讀值不可信",
        "→ 防守決策卡一律走「不防守」分支（錯得最便宜的方向）",
        "另一條徵兆要自己看：戰情室非週期地板（礦工成本、鏈上成本基礎）與四季論外插分歧 > 30%",
        "熊底確認後依 PREREG 否證條件評判四季論存活與否",
    ])


def notify_prereg_fuse(price: float) -> bool:
    """PREREG 事前保險絲推播（price_alert.py 驅動；走防守通道）。"""
    import config as _config
    return _send_defense_text(build_prereg_fuse_alert(price, _config.PREREG_PESSIMISTIC_FLOOR),
                              kind="fuse")


def _u5_window_h() -> int:
    import config as _config
    return getattr(_config, "DEFENSE_DECISION_WINDOW_H", 24)


def _send_defense_text(text: str, kind: str = "defense") -> bool:
    """U5-①：防守文字訊息統一出口（core 端專用憑證優先、未設 fallback 日常通道）。

    2026-11-20：先轉 Flex 卡片送；建構或推送失敗退回純文字（防守訊息寧可醜也不可丟失）。
    """
    try:
        from service.notification.builders import build_text_card_flex
        if _core._send_defense_line_message([build_text_card_flex(text, kind)]):
            return True
    except Exception as e:  # noqa: BLE001
        import logging as _logging
        _logging.getLogger(__name__).warning(f"[defense] 文字轉 Flex 失敗，退回文字：{e}")
    return _core._send_defense_line_message([{"type": "text", "text": text}])


def notify_defense_line(price: float, fuse_line: str = None, spot: float = None) -> dict:
    """
    price 是判定用的價（可能是兩次檢查之間的最低價）；spot 是當下現價，只用在文案。
    BTC 跌至防守線（config.ALERT_PRICE_LOW = 防守第 1 階觸發價）推播 —
    1 BTC ROAD 防守事件。文案見 build_defense_message（config.DEFENSE_LADDER 單一來源）。

    U5-①（2026-07-14）：走防守專用發送（core._send_defense_line_message，未設專用
    憑證時 fallback 日常通道）＋三連響 burst——主訊息後再獨立 push 兩則短訊息，
    手機連響 N 次與日常單響區隔（重複策略）。

    2026-11-13：LINE 首響改送 Flex（build_defense_flex）。Flex 建構或推送失敗
    （例如 LINE 回 400 版面錯誤）時退回純文字再送一次——防守警報寧可醜也不可丟失。
    Telegram 與三連響短訊息維持純文字。
    """
    result = {'line': False, 'telegram': False, 'burst': 0, 'format': None}
    import config as _config
    text = build_defense_message(price, spot=spot)
    if fuse_line:   # PREREG 保險絲②當場讀值（2026-12-01），文字版放第二行
        _tl = text.splitlines()
        text = chr(10).join(_tl[:1] + [fuse_line] + _tl[1:])

    try:
        from service.notification.builders import build_defense_flex
        flex = build_defense_flex(price, fuse_line=fuse_line, spot=spot)
        result['line'] = _core._send_defense_line_message([flex])
        result['format'] = 'flex' if result['line'] else None
    except Exception as e:  # noqa: BLE001 — 任何建構錯誤都退回文字，不讓警報斷掉
        import logging as _logging
        _logging.getLogger(__name__).warning(f"[defense] Flex 建構失敗，退回文字：{e}")
    if not result['line']:
        result['line'] = _send_defense_text(text)
        result['format'] = 'text' if result['line'] else None
    if result['line']:
        import time as _time
        n_burst = getattr(_config, "DEFENSE_BURST_COUNT", 3)
        for burst_text in build_defense_burst_texts(n_burst):
            _time.sleep(2)   # 獨立 push 呼叫間隔，讓手機逐響而非合併通知
            if _send_defense_text(burst_text):
                result['burst'] += 1
    if _is_telegram_configured():
        result['telegram'] = _send_telegram_message(text)

    return result


def notify_defense_reminder(price: float, elapsed_h: float, nth: int) -> bool:
    """U5-①：決策窗內里程碑提醒（price_alert.py 每小時 cron 驅動）。"""
    text = build_defense_reminder(price, elapsed_h, nth)
    return _send_defense_text(text)


def notify_defense_window_close(price: float) -> bool:
    """U5-①：決策窗屆滿收尾推播（之後本事件靜默直到 rearm）。"""
    text = build_defense_window_close(price)
    return _send_defense_text(text)


def notify_bear_bottom_score(
    score: int,
    signals_summary: str = "",
    threshold: int = 60,
) -> dict:
    """
    熊市底部評分達標推播。
    """
    result = {'line': False, 'telegram': False}
    if score < threshold:
        return result

    if score >= 75:
        level, action = "🔴 歷史極值底部 (All-In!)", "強烈建議大量積累"
    elif score >= 60:
        level, action = "🟠 明確底部區間", "建議重倉分批佈局"
    else:
        level, action = "🟡 可能底部區", "謹慎小倉試探"

    sig_line = f"\n📋 指標摘要: {signals_summary}" if signals_summary else ""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    text = (
        f"🐻 熊市底部獵人警報！\n"
        f"━━━━━━━━━━━━━━━━\n"
        f"🏆 評分:  {score}/100\n"
        f"📊 狀態: {level}\n"
        f"💡 建議: {action}\n"
        f"⚙️  門檻: ≥ {threshold} 分{sig_line}\n"
        f"━━━━━━━━━━━━━━━━\n"
        f"🕐 時間: {now_str}\n"
        f"⚠️ 此為自動推播，非投資建議"
    )
    
    if _is_line_configured():
        result['line'] = _send_line_message([{"type": "text", "text": text}])
    if _is_telegram_configured():
        result['telegram'] = _send_telegram_message(text)

    return result
