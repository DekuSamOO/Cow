"""
scripts/daily_line_notify.py
用於 GitHub Actions 的戰情室自動推播腳本。
同步更新：補齊分數計算、MA200對比、0.03%費率燈號及五段式建議邏輯。
v2: 整合原 JustVibe 四季日報內容（季節徽章 + 底部支撐三指標），統一單一推播。
"""

import os
import json
import urllib3
from core.http_client import safe_get
from datetime import datetime, timezone, timedelta, date

SEASON_BG_COLOR = {
    "spring": "#27AE60",
    "summer": "#E67E22",
    "autumn": "#E74C3C",
    "winter": "#2980B9",
}

SEASON_LIGHT_BG = {
    "spring": "#E8F5E9",
    "summer": "#FFF3E0",
    "autumn": "#FFEBEE",
    "winter": "#E3F2FD",
}

SEASON_DESC = {
    "spring": "減半後 0–12 個月，市場低調吸籌",
    "summer": "減半後 12–18 個月，主升浪爆發",
    "autumn": "減半後 18–36 個月，獲利了結回落",
    "winter": "減半後 36–48 個月，長期底部整理",
}

# 把舊深色主題用的螢光色映射為白底可讀的深色版
LIGHT_REMAP = {
    "#00ff88": "#27AE60",
    "#ff4b4b": "#E74C3C",
    "#ffeb3b": "#F39C12",
    "#aaaaaa": "#888888",
    "#ffffff": "#2C3E50",
    "#ffcc66": "#E67E22",
}


def _light(c: str) -> str:
    """把深色主題的色值映射成白底可讀的版本；其他色不動。"""
    return LIGHT_REMAP.get(c, c)


# ==============================================================================
# 環境設定：與 config.py 共用 SSL_VERIFY 旗標，避免重複推導邏輯
# ==============================================================================
from config import SSL_VERIFY
if not SSL_VERIFY:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

from service.market_data import fetch_market_data
from service.onchain import _fetch_funding_rate_history, latest_fresh_funding
from core.indicators import calculate_technical_indicators, calculate_ahr999
from core.swing_signals import resonance_advice
from core.bear_bottom import calculate_bear_bottom_indicators, calculate_market_cycle_score
from core.season_forecast import forecast_price
from core.bottom_floors import compute_all_bottom_estimates
from core.risk import compute_atr_risk
from service.bottom_metrics import get_latest_bottom_metrics, fetch_hashrate_history_ths
from core.sentinel_board import (crosscheck_daily_rsi,
                                 HEDGE_BATCHES, HEDGE_G3_PEAK, HEDGE_G3_WINDOW,
                                 closed_daily_rsi, closed_daily_last)


def _get_cycle_meta(score: int):
    if score >= 75: return "🔥 狂熱牛頂", "#ff4b4b", "風險極高，建議分批止盈。"
    elif score >= 40: return "🐂 牛市主升段", "#ff9800", "趨勢多頭排列，可持有並設移動止盈。"
    elif score >= 15: return "🌱 初牛復甦", "#8bc34a", "市場轉暖，分批建倉機會。"
    elif score >= -15: return "⚪ 中性過渡", "#9e9e9e", "多空均衡，觀望為主。"
    elif score >= -40: return "📉 轉折回調", "#7986cb", "趨勢轉弱，建議輕倉。"
    elif score >= -75: return "❄️ 熊市築底", "#42a5f5", "開始定投積累。"
    else: return "🟦 歷史極值底部", "#00bcd4", "All-In 信號！歷史罕見買入機會。"

def week_price_stats(df, price, today=None) -> dict:
    """週報的「本週」價格：近 7 個日曆天（含今天）的高低，漲跌以 7 天前那天的收盤為基準。

    用日期取、不用筆數：`tail(7).iloc[0]` 拿到的是週一收盤，週一當天的漲跌整天不見。
    today＝UTC 日期（日線的日切）。7 天前附近沒有日線（往前超過 3 天才找得到）→ 不給漲跌，
    免得把更長區間的漲跌標成「本週」。回傳 {} 或 {week_high, week_low, week_change_pct}。"""
    if df is None or df.empty or not price:
        return {}
    today = today or datetime.now(timezone.utc).date()
    base_day = today - timedelta(days=7)
    days = df.index.date
    wk = df[(days > base_day) & (days <= today)]
    before = df[days <= base_day]["close"].dropna()
    if wk.empty or before.empty or (base_day - before.index[-1].date()).days > 3:
        return {}
    # 高低把現價算進去：日線落後時才不會出現「現價比本週最高還高」
    return {"week_high": max(float(wk["high"].max()), price), "week_low": min(float(wk["low"].min()), price),
            "week_change_pct": (price / float(before.iloc[-1]) - 1) * 100}


def get_decision_data(with_radars: bool = True):
    """with_radars=False：不算波段與四季雷達（少抓 F&G、ETF、FRED）。只要底部估值時用，免得被無關的來源拖到逾時。"""
    summary = {
        # current_price 取不到就是 None，不可用 0：0 會被當成「跌破強平緩衝」等真的低價去判定
        "price": "N/A", "current_price": None,
        "cycle_score": 0, "cycle_name": "N/A", "cycle_color": "#aaaaaa", "cycle_advice": "",
        "ma200_label": "N/A", "funding_text": "N/A", "funding_color": "#aaaaaa",
        "trend_text": "N/A", "trend_color": "#aaaaaa",
        "rsi_text": "N/A", "rsi_color": "#aaaaaa",
        "macd_text": "N/A", "macd_color": "#aaaaaa",
        "adx_text": "N/A", "adx_color": "#aaaaaa",
        "ema_dist_text": "N/A", "ema_dist_color": "#aaaaaa",
        "swing_advice": "N/A", "swing_advice_color": "#aaaaaa",
        "forecast_type": "bear_bottom", "target_low": 0, "target_median": 0, "target_high": 0,
        "label_low": "最深", "label_high": "最淺",
        "forecast_estimated_date": "N/A", "forecast_ath_ref": 0,
        # ── 四季區塊（自原 JustVibe 四季日報整合）──
        "season_emoji": "❓", "season_zh": "N/A", "season_color": "#888888", "season_desc": "",
        "halving_date_str": "N/A", "days_since_halving": 0, "cycle_progress_pct": 0,
        "cycle_ath": 0, "cycle_ath_date": "N/A", "from_high_pct": 0.0,
        # ── 底部支撐三指標 ──
        "floor_ma200w": None, "floor_power_law": None, "floor_miner_cost": None,
    }

    current_price = None
    try:
        # Coinbase 公開 API：GitHub Actions 伺服器在美國，Binance 會 451 Geo-block
        url = "https://api.coinbase.com/v2/prices/BTC-USD/spot"
        response = safe_get(url, verify=SSL_VERIFY, timeout=10)
        response.raise_for_status()
        current_price = float(response.json()['data']['amount'])
        print(f"✅ 成功透過 Coinbase API 抓取最新 BTC 價格: {current_price}")

    except Exception as e:
        print(f"❌ 抓取 Coinbase 即時價格失敗，錯誤原因: {e}")

    # 2026-11-13：Coinbase 失敗先試幣安現價，兩者都失敗才退回 K 棒收盤（並標記來源）。
    # 起因：本機 Coinbase 失敗時直接用了 fetch_market_data() 殘留的日線收盤 73,582，
    # 實際現價約 71,700，AHR999 被讀成 0.4055（實際約 0.385），開窗複核差點誤判。
    # Actions（美國 IP）幣安會 451，但雲端 Coinbase 正常，這一段主要服務本機查詢。
    price_source = "coinbase" if current_price is not None else None
    if current_price is None:
        try:
            r = safe_get("https://api.binance.com/api/v3/ticker/price",
                         params={"symbol": "BTCUSDT"}, verify=SSL_VERIFY, timeout=10)
            r.raise_for_status()
            current_price = float(r.json()["price"])
            price_source = "binance"
            print(f"✅ Coinbase 失敗，改用幣安現價: {current_price}")
        except Exception as e:
            print(f"❌ 幣安現價也失敗，錯誤原因: {e}")

    # 現價先記下：後面 K 線那段整段失敗時，只看現價的哨兵（網格強平緩衝）仍有值可判
    if current_price is not None:
        summary["current_price"] = current_price
        summary["price"] = f"${current_price:,.0f}"
        summary["price_source"] = price_source

    try:
        btc_df, _ = fetch_market_data()
        funding_df = _fetch_funding_rate_history()

        latest_funding = latest_fresh_funding(funding_df)   # 抓不到或太舊就是 None；用 0 會被當成「中性」
        if latest_funding is not None:
            # 門檻收回 core 單一來源（原硬編 0.03；見 core.relative_high.FUNDING_HOT_8H）
            from core.relative_high import FUNDING_HOT_8H
            f_is_hot = latest_funding >= FUNDING_HOT_8H
            summary["funding_text"] = f"{'🔴' if f_is_hot else '🟢'} {latest_funding:.4f}%"
            summary["funding_color"] = "#ff4b4b" if f_is_hot else "#00ff88"
        else:
            summary["funding_text"] = "⚪ 無資料"

        if not btc_df.empty:
            # 補齊所有指標計算以對齊羅盤分數
            btc_df = calculate_technical_indicators(btc_df)
            btc_df = calculate_ahr999(btc_df)
            btc_df = calculate_bear_bottom_indicators(btc_df)

            curr = btc_df.iloc[-1].copy()

            # 升槓桿哨兵用：AHR999 現值（原本只算不外露）。
            # curr 是 Series，缺欄位時 .get 直接回 None；NaN 靠 _a == _a 濾掉。
            _a = curr.get("AHR999")
            summary["ahr999_intraday"] = float(_a) if _a is not None and _a == _a else None
            # 閘門口徑＝**收完的日線**（2026-11-20，余力 D 紅隊 D1 No.2）：curr＝iloc[-1] 可能是
            # fetch_market_data 縫上去的今日盤中 K 棒，一天三場都吃盤中值、0.40 附近會同日開又關；
            # 研究（T1／C5／D1_batching）用日收盤。盤中值只留 ahr999_intraday／ahr999_at_price 顯示。
            summary["ahr999"], summary["ahr999_closed_date"] = closed_daily_last(btc_df, "AHR999")
            # D3 c1／c3 口徑＝收完的日線收盤（PREREG「收盤自本輪最低點反彈 ≥50%」；D1 No.1）
            summary["close_closed"], summary["close_closed_date"] = closed_daily_last(btc_df, "close")

            # Coinbase 與幣安都失敗 → 才用歷史 K 棒最後一筆收盤當備用，並標記為「舊價」。
            # 這個值可能是殘留的未收完日線，不是現價；顯示端要看 price_source 加警示。
            if current_price is None:
                current_price = float(curr['close'])
                price_source = "stale_close"
                print(f"⚠️ 現價兩個來源都失敗，退回 K 棒收盤 {current_price:,.1f}（可能是舊價）")
            summary["price_source"] = price_source
            # 只供顯示／本機複核（不改哨兵判定）：ahr999_intraday 是用最後一根 K 棒收盤算的，
            # K 棒若是殘留舊價，讀值會偏。這裡另給「以現價換算」的 AHR999：
            # AHR999 ∝ 價格²（SMA200 與冪律模型在同一天內視為不變），故 × (現價/K 棒收盤)²。
            _close_df = float(curr['close'])
            summary["df_close"] = _close_df
            if summary.get("ahr999_intraday") is not None and _close_df > 0:
                summary["ahr999_at_price"] = (summary["ahr999_intraday"]
                                              * (current_price / _close_df) ** 2)

            curr['close'] = current_price
            summary["price"] = f"${current_price:,.0f}"

            # 週報用：近 7 日價格統計（週日傍晚場次 maybe_send_weekly_summary 取用）
            summary.update(week_price_stats(btc_df, current_price))
            summary["current_price"] = current_price
            if latest_funding is not None:
                curr['funding_rate'] = latest_funding

            # MA200 狀態標籤
            ma200 = curr.get('SMA_200', 0)
            ma_is_higher = ma200 > current_price
            summary["ma200_label"] = f"{'🔴' if ma_is_higher else '🟢'} ${ma200:,.0f} ({'>' if ma_is_higher else '<'} 現價)"

            # 預測區塊（同步抓出季節資訊填入四季徽章）
            f_res = forecast_price(current_price, btc_df)
            if f_res:
                # B1（2026-07-06）消費端盤點：SEASON_ENGINE="v2" 時 forecast_type 可能是
                # 'observe'（target_* 皆 None，設計刻意不出目標價）。_build_forecast_box
                # 對 target_low/median/high 做 :,.0f 格式化，None 會 TypeError——退回 0
                # 避免推播崩潰（目前 SEASON_ENGINE 預設 "v1" 永不觸發此分支，本守門為
                # 未來切換 v2 預先鋪路）。
                summary.update({
                    "forecast_type": f_res["forecast_type"],
                    "target_low": f_res["target_low"] if f_res["target_low"] is not None else 0,
                    "target_median": f_res["target_median"] if f_res["target_median"] is not None else 0,
                    "target_high": f_res["target_high"] if f_res["target_high"] is not None else 0,
                    "label_low": "最深" if "bear" in f_res["forecast_type"] else "保守",
                    "label_high": "最淺" if "bear" in f_res["forecast_type"] else "樂觀",
                    "forecast_ath_ref": f_res.get("ath_ref") or 0,
                })
                est = f_res.get("estimated_date")
                if est:
                    summary["forecast_estimated_date"] = est.strftime("%Y-%m")

                season_info  = f_res.get("season_info") or {}
                eff_season   = f_res.get("effective_season") or {}
                market_state = f_res.get("market_state") or {}

                season_key = eff_season.get("season") or season_info.get("season") or "spring"
                summary["season_emoji"] = eff_season.get("emoji") or season_info.get("emoji") or "❓"
                summary["season_zh"]    = eff_season.get("season_zh") or season_info.get("season_zh") or "N/A"
                summary["season_color"] = SEASON_BG_COLOR.get(season_key, "#888888")
                summary["season_desc"]  = SEASON_DESC.get(season_key, "")

                halving_dt = season_info.get("halving_date")
                if halving_dt:
                    summary["halving_date_str"]  = halving_dt.strftime("%Y-%m-%d")
                summary["days_since_halving"] = season_info.get("days_since", 0)
                summary["cycle_progress_pct"] = int(min(season_info.get("cycle_progress", 0.0), 1.0) * 100)

                cycle_ath = market_state.get("cycle_ath", 0) or 0
                cycle_ath_dt = market_state.get("cycle_ath_date")
                summary["cycle_ath"] = cycle_ath
                if cycle_ath_dt:
                    summary["cycle_ath_date"] = cycle_ath_dt.strftime("%Y-%m-%d")
                    # 哨兵用：距 ATH 天數（升槓桿第二道閘門）、本波最低收盤與距低天數（D3、網格下限）。
                    # 只看收完的日線，天數也以那一天為準（2026-12-31，見 since_ath_fields）。
                    try:
                        from core.sentinel_board import since_ath_fields
                        summary.update({k: v for k, v in since_ath_fields(
                            btc_df, cycle_ath, cycle_ath_dt).items() if v is not None})
                    except Exception as e:
                        # 缺值時哨兵會走「資料缺值」告警，不阻斷主推播
                        print(f"X 距 ATH 天數與本波低點算不出來：{e}")
                if cycle_ath > 0:
                    summary["from_high_pct"] = (current_price - cycle_ath) / cycle_ath * 100

            # ── 最低價綜合評估（單一真實來源 core/bottom_floors，dashboard 共用）──
            now_utc = datetime.now(timezone.utc)
            hr_hist = fetch_hashrate_history_ths()
            latest_hash = hr_hist[max(hr_hist)] if hr_hist else None
            bottom_eval = compute_all_bottom_estimates(
                current_price, df=btc_df, now=now_utc,
                hashrate_ths=latest_hash,
                onchain=get_latest_bottom_metrics(),
            )
            summary["bottom_eval"] = bottom_eval
            # 舊 floor 欄位由同源 bottom_eval 回填（向後相容，避免兩邊漂移）
            _by = {e["key"]: e["value"] for e in bottom_eval["estimates"]}
            summary["floor_ma200w"]    = _by.get("ma200w")
            summary["floor_power_law"] = _by.get("power_law")
            summary["floor_miner_cost"] = bottom_eval.get("miner_elec")

            # ATR 風控框架（同源 core/risk，watcher 共用）：支撐用動態地板 final_low，
            # 算不出時 compute_atr_risk 內部退回近 60 日低點。
            summary["atr_risk"] = compute_atr_risk(
                btc_df, current_price, support=bottom_eval.get("final_low"))

            # 分數計算
            score = calculate_market_cycle_score(curr)
            summary["cycle_score"] = score
            summary["cycle_name"], summary["cycle_color"], summary["cycle_advice"] = _get_cycle_meta(score)

            # 波段雷達與五段式建議邏輯
            sma50 = curr.get('SMA_50', 0)
            is_bull_trend = current_price > ma200 and sma50 > ma200
            summary["trend_text"] = "🟢 多頭排列" if is_bull_trend else "🔴 空頭/震盪"
            summary["trend_color"] = "#00ff88" if is_bull_trend else "#ff4b4b"

            rsi = curr.get('RSI_14', 0)
            summary["rsi14"] = float(rsi) if rsi else None
            # ── 套保建倉哨兵（G3）的 RSI（2026-09-02 對齊回測）─────────────────
            # 口徑正本＝`core.sentinel_board.closed_daily_rsi`（收完的日線收盤，排除
            # 當日未收 K 棒；本 cron 執行時當日 K 棒通常還沒收）。**不要在這支重算**。
            # 原本這段用了**未定義的變數 `btc`**（該用 btc_df），NameError 被外層 except
            # 吞掉 → rsi_max 恆為 None → 哨兵自 2026-08-25 建立起從未有能力觸發；
            # 2026-09-02 由使用者發現 watcher 顯示 RSI 64 卻沒收到推播才查出來。
            try:
                (summary["rsi14_closed"], summary["rsi_peak"],
                 summary["rsi_closed_date"]) = closed_daily_rsi(btc_df)
            except Exception as e:
                print(f"X 套保 RSI（收盤口徑）計算失敗，哨兵將略過：{e}")
                summary["rsi14_closed"] = None
                summary["rsi_peak"] = None
            summary["rsi_text"] = f"{'🟢' if rsi > 50 else '🔴'} ({rsi:.1f})"
            summary["rsi_color"] = "#00ff88" if rsi > 50 else "#ff4b4b"

            macd, macd_sig = curr.get('MACD', 0), curr.get('MACD_Signal', 0)
            summary["macd_text"] = "🟢 金叉" if macd > macd_sig else "🔴 死叉"
            summary["macd_color"] = "#00ff88" if macd > macd_sig else "#ff4b4b"

            adx = curr.get('ADX_14', 0)
            summary["adx_text"] = f"{'🟢' if adx > 20 else '🔴'} ({adx:.1f})"
            summary["adx_color"] = "#00ff88" if adx > 20 else "#ff4b4b"

            ema20 = curr.get('EMA_20', 0)
            ema_dist = (current_price - ema20) / ema20 * 100 if ema20 > 0 else 0
            summary["ema_dist_text"] = f"{'🟢' if 0 <= ema_dist <= 1.5 else '🔴'} ({ema_dist:.1f}%)"
            summary["ema_dist_color"] = "#00ff88" if 0 <= ema_dist <= 1.5 else "#ff4b4b"

            # 綜合建議判斷
            if is_bull_trend:
                if 0 <= ema_dist <= 1.5 and rsi > 50 and macd > macd_sig and adx > 20:
                    # 與波段頁同一支函式：資費過熱、抓不到，或現價低於防守線時不寫「買點」。
                    # 防守線固定用 SMA50（波段頁的預設值；LINE 沒有選單可選）
                    summary["swing_advice"], summary["swing_advice_color"] = resonance_advice(
                        latest_funding, broken_stop="SMA 50" if current_price < sma50 else "")
                elif ema_dist > 1.5:
                    summary["swing_advice"] = "📈 趨勢偏多，離 EMA20 較遠，進場留意回檔"
                    summary["swing_advice_color"] = "#ffeb3b"
                else:
                    summary["swing_advice"] = "🟡 多頭排列，等待動能指標轉強"
                    summary["swing_advice_color"] = "#ffeb3b"
            else:
                if ema_dist < 0:
                    summary["swing_advice"] = "❄️ 跌破短期均線，建議觀望"
                    summary["swing_advice_color"] = "#ff4b4b"
                else:
                    summary["swing_advice"] = "⚪ 趨勢偏弱，空頭或震盪格局"
                    summary["swing_advice_color"] = "#aaaaaa"

            # ── 波段雷達（逃頂＋抄底）＋四季雷達頂錨（同源 core/relative_high + relative_low）──
            try:
                if with_radars:
                    summary.update(_compute_radars(btc_df, curr, latest_funding, current_price))
            except Exception as _ee:
                print(f"[WARN] radar score: {_ee}")

    except Exception as e: print(f"Data error: {e}")
    return summary

def fetch_news_digest(limit: int = 10, top: int = 8) -> dict:
    """抓取新聞輿情摘要供推播：整體情緒燈號 + 前幾則重大新聞中文標題。
    任何失敗都回安全預設（推播照常，只是省略新聞區塊）。
    在 Actions（無 streamlit runtime）用 .__wrapped__ 繞過 @st.cache_data。
    """
    out = {"news_mood": None, "news_items": []}
    try:
        from service.news import fetch_crypto_news, summarize_sentiment, SENTIMENT_EMOJI
        feed = fetch_crypto_news.__wrapped__(limit)
        shown = (feed.items or [])[:top]   # 只取要推播的前 top 則
        if not shown:
            return out

        sent = summarize_sentiment(shown)  # 輿情計數與實際顯示則數一致
        if sent.mood:
            out["news_mood"] = f"{sent.mood}（多{sent.bull}／空{sent.bear}／中{sent.neutral}）"

        for it in shown:
            out["news_items"].append({
                "emoji": SENTIMENT_EMOJI.get(it.sentiment or "", "•"),
                "title": it.title_zh or it.title,
            })
    except Exception as e:
        print(f"[WARN] news digest: {e}")
    return out


def _compute_radars(btc_df, curr, latest_funding, price) -> dict:
    """
    波段雷達（逃頂＋抄底）＋四季雷達頂錨/牛頂熊底分，一次算齊（共用同一批外部資料）。
    與 dashboard 波段/四季雷達、BTC_WATCH 同源 core/relative_high + relative_low。
    GH Actions 無 live Binance OI（geo-block）→ oi_stats=None；其餘維度盡量補齊。
    macro 同時帶逃頂（hot/strong）與抄底（cool/weak）兩套欄位。
    """
    from core.relative_high import compute_relative_high
    from core.relative_low import compute_relative_low
    from core.trend_direction import compute_trend_direction
    from core.action_ensemble import compute_composite_action, CRYPTO_ACTION_NOTES
    from service.bottom_metrics import format_metric_dates, get_latest_bottom_metrics
    from service.market_snapshot import get_btcd_trend, get_snapshot_staleness_days
    from service.etf_flow import get_etf_flow_summary
    from service.macro_events import build_macro_flags
    from service.macro_data import (get_next_macro_event, fetch_us_cpi_yoy,
                                    fetch_us_pce_yoy, fetch_nfp, fetch_unrate)

    fng = None
    try:
        r = safe_get("https://api.alternative.me/fng/", timeout=8, verify=SSL_VERIFY)
        if r.status_code == 200:
            fng = float(r.json()["data"][0]["value"])
    except Exception:
        pass

    sopr = btcd = etf = macro = mvrv_z = None
    onchain_stale = ""
    try:
        _bm = get_latest_bottom_metrics()
        onchain_stale = format_metric_dates(_bm.get("stale"))
        sopr = _bm.get("sopr")
        mvrv_z = _bm.get("mvrv_zscore")   # 2026-07 已驗證計入 onchain 子分，見 core/relative_high.py
    except Exception: pass
    try: btcd = get_btcd_trend()
    except Exception: pass
    try: etf = get_etf_flow_summary()
    except Exception: pass
    try:
        cpi = fetch_us_cpi_yoy(); pce = fetch_us_pce_yoy()
        nfp = fetch_nfp(); unr = fetch_unrate(); nxt = get_next_macro_event()
        macro = build_macro_flags(cpi, pce, nfp, unr, nxt)
    except Exception:
        pass

    snapshot_stale = None
    try:
        snapshot_stale = get_snapshot_staleness_days()
    except Exception:
        pass

    # 資費歷史（抄底負費率子項的 PiT 分位用）；抓不到回 None → 退回絕對階梯，不影響推播
    try:
        from service.funding_history import funding_ann_hist as _fah
        _funding_hist = _fah(window=400) or None
    except Exception:
        _funding_hist = None
    # 計分用日均資費（與校準同口徑）；取不到沿用即時值。三方（BTC_WATCH/dashboard/本支）一致。
    try:
        from service.funding_history import funding_8h_daily_mean as _f8dm
        _score_funding = _f8dm()
    except Exception:
        _score_funding = None
    if _score_funding is None:
        _score_funding = latest_funding
    common = dict(funding_8h=_score_funding, oi_stats=None, etf_summary=etf,
                  sopr=sopr, fng=fng, btc_d_trend=btcd, macro=macro, mvrv_z=mvrv_z,
                  funding_ann_hist=_funding_hist)
    rh = compute_relative_high(price, curr, btc_df, **common)
    # SOPR / F&G 歷史只有抄底側吃（逃頂側已否決分位法）→ 不放進共用的 common
    try:
        from service.metric_history import sopr_hist as _sh, fng_hist as _fh
        _mh = {'sopr_hist': _sh() or None, 'fng_hist': _fh() or None}
    except Exception:
        _mh = {}
    rl = compute_relative_low(price, curr, btc_df, **common, **_mh)
    td = compute_trend_direction(curr, btc_df)
    ct_state = rh["cycle_top"]

    # 三軸合成行動建議（與 dashboard 同源 core/action_ensemble；傳 cycle 子分補強底部辨識）
    comp = compute_composite_action(td["trend_score"], rh["escape_score"], rl["low_score"],
                                    rl["low_signals"].get("cycle", {}).get("score"),
                                    notes=CRYPTO_ACTION_NOTES)
    return {
        # 波段雷達 · 逃頂
        "escape_score": rh["escape_score"], "escape_level": rh["escape_level"],
        "escape_color": rh["escape_color"], "escape_action": rh["escape_action"],
        "escape_signals": rh["escape_signals"],
        # 波段雷達 · 抄底
        "low_score": rl["low_score"], "low_level": rl["low_level"],
        "low_color": rl["low_color"], "low_action": rl["low_action"],
        "low_signals": rl["low_signals"],
        "trend_score": td["trend_score"], "trend_level": td["trend_level"],
        "trend_color": td["trend_color"], "trend_action": td["trend_action"],
        "trend_signals": td["trend_signals"],
        # 四季雷達 · 週期頂錨 + 牛頂/熊底分（cycle_top 只取可序列化的純量欄位）
        "top_estimates": rh["top_estimates"],
        "cycle_top": {"bull_total": ct_state.get("bull_total", 0),
                      "bear_total": ct_state.get("bear_total", 0),
                      "effective_season": ct_state.get("effective_season"),
                      "is_autumn": ct_state.get("is_autumn", False)},
        # 三軸合成（comp 為 None 時欄位缺省，builders 自動隱藏該行）
        **({"composite_emoji": comp["emoji"], "composite_action": comp["action"],
            "composite_detail": comp["detail"], "composite_key": comp["action_key"],
            "composite_pos": comp["pos_label"], "composite_color": comp["color"],
            "composite_note": comp.get("confidence_note")}
           if comp else {}),
        # 健康檢查：本機 OI 快照距今天數（>2 天時卡片顯示警告，揪出靜默失敗的排程）
        "snapshot_stale_days": snapshot_stale,
        # ETF 快取最新一筆距今天數（>5 天時卡片提示資料過舊，週末 1-3 天屬正常）
        "etf_stale_days": (etf or {}).get("stale_days"),
        # 鏈上指標（SOPR／MVRV-Z 等）過舊時的說明文字；沒有過舊＝空字串
        "onchain_stale_text": onchain_stale,
    }


def _utc_now_naive() -> datetime:
    """UTC 現在（naive）。日線與 ATH／低點日期都是 UTC 日切，天數差一律用它。"""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _closed_lag_days(closed_date) -> "int | None":
    """收完日線最後一筆距 UTC 今天幾天（正常＝1：昨天收完）。日期缺值回 None（不判定）。"""
    if not closed_date:
        return None
    try:
        d = datetime.strptime(str(closed_date)[:10], "%Y-%m-%d").date()
    except ValueError:
        return None
    return (_utc_now_naive().date() - d).days


# 15m DB 每天 01:00 UTC（台灣 09:00）才由本機 collector push。UTC 換日後、push 之前起跑的場次
# checkout 到的是前一天那份 DB，最後一根收完日線本來就落後 2 天——不是缺資料。
# GitHub cron 延遲可達半天以上（2026-12-02：05:39 UTC 場次延到隔天 00:16 才跑），
# 會落進這段空窗誤推「哨兵失明」。寬限到 01:15 UTC 吸收 push 本身的幾十秒～數分鐘。
_COLLECTOR_PUSH_GRACE_END_UTC = 1 * 60 + 15   # 分鐘（01:15 UTC）


def _closed_lag_is_stale(lag) -> bool:
    """收完日線是否真的落後（=該告警、本場不判定）。
    平常容許 1 天；UTC 00:00～01:15（collector 尚未 push）容許 2 天。落後 3 天以上一律算落後。"""
    if lag is None:
        return False
    now = _utc_now_naive()
    allowed = 2 if now.hour * 60 + now.minute < _COLLECTOR_PUSH_GRACE_END_UTC else 1
    return lag > allowed


class LineSendError(RuntimeError):
    """LINE 最終沒送出（HTTP 非 200、逾時、未設定、對外閘門擋下）。"""


# 本場推送失敗清單 → 結束時寫標記檔，workflow 在「上傳 state 之後」才據此判 job 失敗。
# 不直接 sys.exit(1)：腳本步驟一失敗，後面的 Upload state 會被跳過，同場其他已成功推送的
# 「只推一次」旗標就不會上傳 → 下一場重複推播（2026-11-20 使用者拍板甲案）。
_LINE_SEND_FAILURES: list = []
# 這幾種推播「有沒有觸發」本身就是私密的：失敗紀錄會印在公開的 Actions log，標題要換掉
_PRIVATE_TITLES = ("[網格破頂檢查點]", "[熊市結束網格]")
LINE_SEND_FAILURE_MARKER = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "line_send_failures.txt")


def _write_send_failure_marker() -> None:
    """只在 GitHub Actions 寫標記檔（本機閘門擋下也算失敗，不該在 repo 留檔）。"""
    if not _LINE_SEND_FAILURES:
        return
    print(f"X 本場共 {len(_LINE_SEND_FAILURES)} 則 LINE 推送失敗：{_LINE_SEND_FAILURES}")
    if not os.getenv("GITHUB_ACTIONS"):
        return
    with open(LINE_SEND_FAILURE_MARKER, "w", encoding="utf-8") as f:
        f.write("\n".join(_LINE_SEND_FAILURES) + "\n")


def send_line_message(flex_payload) -> bool:
    """LINE 推播出口。純文字 payload 一律先轉 Flex 卡片送（2026-11-20 全面改 Flex），
    卡片建構或推送失敗才退回原純文字——寧可醜也不可丟失（比照防守首響）。

    成功回 True；**最終仍失敗就拋 LineSendError**（2026-11-20 修）。
    底層 `_send_line_message` 失敗只回 False、不拋例外，舊版又丟掉回傳值，
    於是本檔所有 `try: send_line_message(...) except: return  # 不前進 state` 的守門
    都是死碼——LINE 失敗時「只推一次」旗標照樣寫成已推（余力 B 抓蟲 B5 No.5）。
    改成拋例外，讓那些既有守門真正生效，呼叫端不必逐一改寫。"""
    from service.notification.core import _send_line_message
    if flex_payload.get("type") == "text":
        from service.notification.builders import build_text_card_flex
        try:
            card = build_text_card_flex(flex_payload["text"])
        except Exception as e:  # noqa: BLE001 — 轉卡片失敗不能讓推播斷掉
            print(f"! 文字轉 Flex 失敗，改送純文字：{e}")
            card = None
        if card is not None:
            if _send_line_message([card]):
                return True
            print("! Flex 推送失敗，退回純文字再送一次")
    if _send_line_message([flex_payload]):
        return True
    alt = flex_payload.get("altText") or str(flex_payload.get("text", ""))[:40]
    if alt.startswith(_PRIVATE_TITLES):
        alt = "私密推播（標題不印在公開紀錄）"
    _LINE_SEND_FAILURES.append(alt.split("\n")[0] or flex_payload.get("type", "?"))
    raise LineSendError(f"LINE 推送失敗（payload type={flex_payload.get('type')}）")


# 獨立 state 檔（與 price_alert.py 的 alert_state.json 分開，避免兩 workflow 互相覆蓋）
_ESCAPE_STATE_FILE = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "escape_alert_state.json")


def _migrate_hedge_batch_1_date(s: dict) -> dict:
    """一次性校正：把第 1 批的首推日由 2026-09-10 改回真正的 2026-09-08。

    為什麼會錯：`hedge_batch_{n}_date` 記的是**推播日**，寫在推播成功之後。狀態鏈斷裂
    期間第 1 批被重推兩次（09-09 22:41、09-10 22:31 台北），每次都覆寫這個欄位，
    於是線上只剩最後一次重推的日期。真正的首推是 run 34188465889，
    2026-09-08T04:53:33Z（台北 12:53）印出「! 套保建倉第 1 批已推播。」。

    為什麼要改而不是放著：這個欄位是事後對帳「哨兵哪天喊的」的唯一依據，
    留著錯值等於把一次故障的殘留寫成事實。重推的根因已由 75b1f44 修掉，
    未來不會再被覆寫，所以只需要修這一筆存量。

    辨識法窄到只咬這一筆：旗標為真、且日期正好是被覆寫成的 2026-09-10。
    """
    if s.get("hedge_batch_1") and s.get("hedge_batch_1_date") == "2026-09-10":
        s = dict(s)
        s["hedge_batch_1_date"] = "2026-09-08"
        s["hedge_batch_1_date_migrated"] = True   # 留痕，方便事後對帳
    return s


def _load_escape_state() -> dict:
    if os.path.exists(_ESCAPE_STATE_FILE):
        try:
            with open(_ESCAPE_STATE_FILE) as f:
                return _migrate_hedge_batch_1_date(json.load(f))
        except Exception:
            pass
    return {}


def _save_escape_state(state: dict) -> None:
    with open(_ESCAPE_STATE_FILE, "w") as f:
        json.dump(state, f)


# ── score_history 的日期新鮮度（2026-09-11 立）──────────────────────────────
# 為什麼用「天數」不用「筆數」：狀態鏈一斷，留下來的筆數看起來還是滿的，
# 但它們可能橫跨兩三週——「8 筆」與「近 8 日」在有洞的時候不是同一件事。
SCORE_DELTA_MAX_GAP_DAYS = 3   # Δ 基準最多容忍 3 天前（容得下週末/單場漏跑，容不下斷鏈）
SCORE_HISTORY_KEEP_DAYS = 14   # 超過 14 天的舊分數直接丟，別讓它混進「本週」


def _date_gap_days(d1: str, d2: str) -> int:
    """兩個 YYYY-MM-DD 相距幾天（絕對值）；格式壞掉回一個大數＝視為過舊。"""
    try:
        return abs((date.fromisoformat(str(d1)[:10]) - date.fromisoformat(str(d2)[:10])).days)
    except Exception:
        return 10 ** 6


# ── 收完日線的落後上限（2026-09-11 立）──────────────────────────────────────
# `closed_daily_rsi()` 本來就排除當日未收的 K 棒，所以最新只可能是「昨天」＝落後 1 天。
# 落後 2 天以上代表資料源少了一天（實帳事故：collector 被中斷沒 push，雲端 checkout
# 到的 15m DB 少一天，哨兵拿前天的收盤當最新值算 RSI，第 2 批該響沒響且全程無聲）。
HEDGE_MAX_CLOSED_BAR_LAG_DAYS = 1


def _closed_bar_lag_days(closed_date):
    """收完的日線距今天（UTC）幾天；缺值或格式壞掉回 None（呼叫端一律當成不可信）。"""
    try:
        return (datetime.now(timezone.utc).date()
                - date.fromisoformat(str(closed_date)[:10])).days
    except Exception:
        return None


# ── 資料缺值告警（2026-09-07 立）────────────────────────────────────────────
# 立規原因＝P4 馬丁重啟哨兵的死法：偵測器取不到行情就 `print("...略過")` 收工，
# 於是「該響卻響不了」與「偵測到沒事」在畫面上長得一模一樣，靜默了兩週沒人知道。
# CLAUDE.md 陷阱 No.22 已把通則寫進去：**偵測器「取不到資料」時不可靜默。**
#
# 適用範圍＝**會影響下單決策的四個哨兵**：升槓桿窗口、熊底確認 D3、
# D3 網格緩衝、套保建倉。逃頂雷達與合成行動**刻意不納入**——SOP 附錄 F-4 已把
# 逃頂分數定為「僅供參考、不作賣出依據」，替一個不會據以下單的分數推缺值警報
# 只會製造雜訊，反而讓真正該看的那幾則被淹掉。
#
# 去重採本檔既有的「推一次、恢復時清旗標」模式（同 D3 死結告警）：
# 一天三場不會洗版，連續故障也只提醒一次；資料恢復就清旗標，下次再壞會重推。
_DATA_GAP_ALERTS = {
    "leverage": "低檔加碼哨兵",
    "d3": "熊市結束哨兵",
    "d3_grid": "熊市結束網格緩衝哨兵",
    "hedge": "套保建倉哨兵",
}


def _maybe_send_data_gap_alert(key: str, detail: str, dry_run: bool = False) -> None:
    """哨兵因資料缺值而無法判定時，推一則「哨兵目前是瞎的」警示（每次故障只推一次）。"""
    label = _DATA_GAP_ALERTS[key]
    flag = f"datagap_{key}"
    state = _load_escape_state()
    if state.get(flag):
        print(f"OK {label}：資料缺值持續中（已推播過，不重複）。")
        return
    lines = [
        f"[哨兵失明] {label} 取不到資料，本場無法判定",
        "",
        detail,
        "",
        "這**不是**「偵測到沒事」，是「偵測不了」——兩者處置不同。",
        "資料恢復後會自動清旗標，下次再故障會重新提醒。",
        "（前例：P4 馬丁重啟哨兵就是這樣靜默兩週，最後整組移除）",
    ]
    if dry_run:
        print(f"[dry-run] 資料缺值告警：{label}（未發送）")
        return
    try:
        send_line_message({"type": "text", "text": "\n".join(lines)})
    except Exception as e:
        print(f"X 資料缺值告警發送失敗: {e}")
        return
    state[flag] = True
    state[f"{flag}_date"] = str(date.today())
    _save_escape_state(state)
    print(f"! {label}：已推資料缺值告警。")


# ── 狀態鏈斷裂守門（2026-09-11 立）──────────────────────────────────────────
# 立規原因＝套保第 1 批**重複推播兩次**（09-09 22:44、09-10 22:34）。
# 根因在 workflow：定位「最近一個成功 run」的那支 GitHub API 回傳了 08-31 的舊 run，
# 狀態被打回 10 天前，`hedge_batch_1` 旗標消失 → 已建過的批次又推一次建倉指示。
# workflow 已改走 artifacts API（見 .github/workflows/daily_line_notify.yml），
# 但**還原正確與否不能只靠一個外部 API 的排序**——這裡是第二道：
# 拿還原到的 artifact 的 created_at 比對現在，太舊就**不准送「只推一次」的建倉指示**。
#
# 為什麼不用 state 自己的時戳：`attach_score_deltas()` 每場開頭就會寫一次 state，
# 等哨兵跑到時「上次存檔時間」永遠是幾秒前，測不出還原到的是十天前的內容。
# 唯一沒被本次執行污染的時間點就是 artifact 的 created_at，所以由 workflow 傳進來。
#
# 門檻 30 小時：正常一天三場、最長間隔約 10 小時，30 小時＝連續三場都沒接上。
STATE_STALE_HOURS = 30


def _state_artifact_age_hours():
    """還原到的 state artifact 距今幾小時。本機執行或 workflow 沒傳值時回 None（不守門）。"""
    raw = (os.getenv("STATE_ARTIFACT_CREATED_AT") or "").strip()
    if not raw:
        return None
    try:
        t = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except Exception:
        return None
    if t.tzinfo is None:
        t = t.replace(tzinfo=timezone.utc)
    return (datetime.now(timezone.utc) - t).total_seconds() / 3600.0


def _stale_state_age():
    """還原到的狀態太舊（可能是舊快照）→ 回小時數；不算太舊、第一次跑、或已由人工確認 → None。"""
    if (os.getenv("STATE_ACCEPT_STALE") or "").strip().lower() == "true":
        return None     # 手動執行時勾了 accept_stale_state：使用者確認過這份狀態可以接著用
    age = _state_artifact_age_hours()
    if age is None or age <= STATE_STALE_HOURS:
        return None
    # 空 state＝第一次跑或 artifact 全過期，沒有「旗標被抹掉」的風險，照常放行。
    return age if _load_escape_state() else None


def check_state_chain_at_start() -> bool:
    """開場先驗狀態鏈（要在任何存檔之前）。太舊 → 告警，並叫 workflow 不要上傳這份狀態。

    2026-12-31：原本只有哨兵要推播時才驗，而且那場照樣把舊狀態存檔上傳，變成「剛剛產生」的
    artifact，下一場年齡只有 4 小時就放行，擋不到第二場。沒有哨兵要推的場次更是連告警都沒有。
    不上傳之後：若是 GitHub 回傳了舊快照，下一場會自己拿到正確的那份；若真的停擺超過門檻，
    要人工確認後手動跑一次並勾 accept_stale_state，才會恢復。
    """
    if _stale_state_age() is None:
        return False
    _state_chain_broken("開場檢查")
    env_file = os.getenv("GITHUB_ENV")
    if env_file:
        with open(env_file, "a", encoding="utf-8") as f:
            f.write("STATE_CHAIN_BROKEN=1\n")
    return True


def _state_chain_broken(label: str, dry_run: bool = False, private: bool = False) -> bool:
    """
    還原到的狀態太舊 → 回 True，呼叫端必須**放棄本場的「只推一次」推播**。

    順帶推一則告警：靜默才是這次真正的傷害來源（旗標消失沒人知道，於是重推建倉）。
    去重旗標寫在本場的 state，而斷鏈那場不上傳，所以下一場還斷著會再提醒——刻意的。
    private=True：走到這裡就代表有觸發，公開的執行紀錄不印是哪一個哨兵。
    """
    if private and os.getenv("GITHUB_ACTIONS"):
        label = "哨兵"
    # 2026-11-20（余力 D 紅隊 D2 No.2）：「artifact 存在但這場下載失敗」workflow 會設
    # STATE_RESTORE_FAILED=1——這時是空 state，但**不是**第一次跑，旗標確實被抹掉了，必須當斷鏈。
    # （workflow 同時跳過 Upload，避免空 state 蓋掉好的 artifact；並在上傳步驟後判 job 失敗。）
    if (os.getenv("STATE_RESTORE_FAILED") or "").strip() == "1":
        why = "state artifact 存在，但這場下載失敗，哨兵是從**空狀態**開始跑的"
    else:
        age = _stale_state_age()
        if age is None:
            return False
        why = f"還原到的 state artifact 是 {age:.0f} 小時前的（門檻 {STATE_STALE_HOURS} 小時）"
    state = _load_escape_state()
    print(f"X {label}：{why} → 本場不送任何『只推一次』的指示。")
    if state.get("state_chain_warned_date") == str(date.today()) or dry_run:
        if dry_run:
            print(f"[dry-run] 狀態鏈斷裂告警（未發送）")
        return True
    lines = [
        "[狀態鏈斷裂] 哨兵狀態不可靠（舊狀態或空狀態），本場暫停建倉類推播",
        "",
        f"{why}。",
        "狀態裡「已推播過」的旗標是缺的，照常跑會把**已經建過的批次再推一次**。",
        "",
        "該做的事：不要照舊訊息下單；去 GitHub Actions 看還原步驟印出的 artifact 時間。",
        "若只是排程停太久、沒有漏掉的紀錄：手動執行一次 Daily LINE Notifier 並勾選 accept_stale_state 就會恢復；",
        "沒處理的話每場都會暫停並提醒。",
        "前例：2026-09-09、09-10 兩晚就是這樣重推了套保第 1 批。",
    ]
    try:
        send_line_message({"type": "text", "text": "\n".join(lines)})
    except Exception as e:
        print(f"X 狀態鏈斷裂告警發送失敗: {e}")
        return True
    state["state_chain_warned_date"] = str(date.today())
    _save_escape_state(state)
    return True


def _clear_data_gap_flag(key: str, dry_run: bool = False) -> None:
    """資料恢復 → 清旗標，讓下一次故障能重新提醒（不因推過一次就永久靜音）。"""
    flag = f"datagap_{key}"
    state = _load_escape_state()
    if not state.get(flag):
        return
    state.pop(flag, None)
    state.pop(f"{flag}_date", None)
    if not dry_run:
        _save_escape_state(state)
    print(f"OK {_DATA_GAP_ALERTS[key]}：資料已恢復，缺值旗標已清。")


def attach_score_deltas(data: dict) -> None:
    """
    每日 Flex 的逃頂/抄底分數 Δ（vs 前一個推播日），寫入 data['escape_delta']/['low_delta']，
    並把今日分數存回 state（與逃頂警報共用 escape_alert_state.json，同一 artifact 持久化）。
    同日多次推播以首次寫入的當日分數為準更新，Δ 基準恆為「最近的前一日」。

    ⚠️ 2026-09-11 加上「日期新鮮度」兩道守門。起因：狀態鏈斷裂那 9 天
    （09-01~09-09，見 vault `Github/Cow/歷程/20260911fix_哨兵狀態鏈斷裂.md`）讓
    score_history 只剩 08-25~08-31 + 09-10，中間整段是洞。舊碼用「最近的前一筆」當
    Δ 基準、且只按排序留最後 8 筆，於是：
      · 09-10 那天的 Δ 是拿 **08-31** 當基準，畫面上照樣標成「vs 昨日」；
      · 留下的 8 筆橫跨 17 天，週報拿去算「週高/週低」等於在拼接資料上算。
    修法＝比日期不比筆數：基準過舊就不給 Δ、超過保留天數的舊筆直接丟。
    """
    state = _load_escape_state()
    hist = state.get("score_history") or {}
    today = str(date.today())
    prev_dates = sorted(d for d in hist if d < today)
    if prev_dates and _date_gap_days(prev_dates[-1], today) <= SCORE_DELTA_MAX_GAP_DAYS:
        prev = hist[prev_dates[-1]]
        if prev.get("escape") is not None and data.get("escape_score") is not None:
            data["escape_delta"] = int(data["escape_score"]) - int(prev["escape"])
        if prev.get("low") is not None and data.get("low_score") is not None:
            data["low_delta"] = int(data["low_score"]) - int(prev["low"])
    hist[today] = {"escape": data.get("escape_score"), "low": data.get("low_score")}
    # 先按「日期」丟掉過舊的，再按筆數留 8 筆（Δ 用昨日、週報用整週）
    fresh = {d: v for d, v in hist.items()
             if _date_gap_days(d, today) <= SCORE_HISTORY_KEEP_DAYS}
    state["score_history"] = {d: fresh[d] for d in sorted(fresh)[-8:]}
    _save_escape_state(state)


def maybe_send_escape_alert(data: dict) -> None:
    """
    逃頂評分 ≥ 門檻時推 LINE 警報，分級見 config.ESCAPE_ALERT_TIERS
    （2026-08-25 由 85/75/60 重校為 51/49/45——舊值全在實測上限 55 之上＝永遠不觸發）。
    防洗版三規則：
      1. 同曆日最多一次（原規則保留）。
      2. 跨日需「分數較上次推播 +ESCAPE_ALERT_REPUSH_DELTA」或「升級」才再推，
         連續多日同分不再重複轟炸。
      3. 低於門檻時解除武裝，下次再跨門檻視為新事件重新警報。
    """
    from config import ESCAPE_ALERT_THRESHOLD, ESCAPE_ALERT_REPUSH_DELTA
    from service.notification.builders import escape_alert_tier

    score = data.get("escape_score", 0) or 0
    state = _load_escape_state()

    if score < ESCAPE_ALERT_THRESHOLD:
        if state.get("last_escape_score") is not None:
            state.pop("last_escape_score", None)
            state.pop("last_escape_tier", None)
            _save_escape_state(state)
        print(f"✓ 逃頂評分 {score} < {ESCAPE_ALERT_THRESHOLD}，不觸發逃頂警報。")
        return

    today = str(date.today())
    tier_rank, tier_name = escape_alert_tier(score)
    last_score = state.get("last_escape_score")
    last_tier = state.get("last_escape_tier") or 0

    if state.get("last_escape_date") == today:
        print(f"ℹ️ 逃頂評分 {score} ≥ {ESCAPE_ALERT_THRESHOLD}，但今日已推播逃頂警報，略過。")
        return
    if (last_score is not None and tier_rank <= last_tier
            and score < last_score + ESCAPE_ALERT_REPUSH_DELTA):
        print(f"ℹ️ 逃頂評分 {score}（上次推播 {last_score}）未升級也未 +{ESCAPE_ALERT_REPUSH_DELTA}，"
              f"略過重複警報。")
        return

    try:
        from service.notification.builders import build_escape_alert_flex
        if last_score is not None:
            data["escape_prev_score"] = last_score
        flex = build_escape_alert_flex(data)
        if flex is None:
            print("⚠️ 逃頂警報 Flex 無法建構（缺 escape_signals），略過。")
            return
        send_line_message(flex)   # 失敗拋 LineSendError → 不寫去重 state，下場重試
        state.update({"last_escape_date": today, "last_escape_score": score,
                      "last_escape_tier": tier_rank})
        _save_escape_state(state)
        print(f"🚨 已發送逃頂警報 Flex（{tier_name}，評分 {score}）。")
    except Exception as e:
        print(f"❌ 逃頂警報發送失敗: {e}")


def maybe_send_action_alert(data: dict, dry_run: bool = False) -> None:
    """
    三軸合成「行動」翻轉時推一則 LINE（action_key 與上次不同才推）。
    合成行動由日線驅動、每日至多變一次，3 次/日的排程足以當日捕捉翻轉。
    去重：同 action_key 不重推；首次觀測只記錄不推；狀態存共用 escape_alert_state.json。
    """
    key = data.get("composite_key")
    if not key:
        print("✓ 無合成行動（trend 缺），略過行動警報。")
        return
    state = _load_escape_state()
    prev_key = state.get("last_action_key")
    prev_label = state.get("last_action_label")

    if prev_key == key:
        print(f"✓ 合成行動未變（{key}），略過。")
        return

    if prev_key is None:
        print(f"✓ 首次記錄合成行動「{data.get('composite_action')}」，不推播。")
    else:
        from service.notification.builders import build_action_alert_flex
        flex = build_action_alert_flex(data, prev_label)
        if dry_run:
            print(f"[dry-run] 行動翻轉 {prev_label} → {data.get('composite_action')}；Flex altText="
                  f"{flex['altText']}（未發送）")
        else:
            try:
                send_line_message(flex)
                print(f"🔔 已發送行動翻轉警報：{prev_label} → {data.get('composite_action')}")
            except Exception as e:
                print(f"❌ 行動警報發送失敗: {e}")
                return  # 發送失敗不前進 state，下次可重試

    state["last_action_key"] = key
    state["last_action_label"] = data.get("composite_action")
    if not dry_run:
        _save_escape_state(state)


# 週報只在「傍晚 cron」觸發的 run 發。GitHub Actions 把觸發的 cron 放進 github.event.schedule，
# workflow 以 CRON_SCHEDULE 注入。一天僅一個 run 帶此值 → 即使排程延遲多個 run 都落在 ≥17 點，
# 也只有傍晚 cron 那個 run 會發 → 根治重複（不依賴跨 run artifact state，那個本就失效）。
_WEEKLY_CRON = "27 10 * * *"   # 台灣 18:27 場次（與 daily_line_notify.yml 第三個 cron 一致）


def maybe_send_leverage_window_alert(data: dict, dry_run: bool = False) -> None:
    """升槓桿窗口哨兵（2026-08-23 立）：AHR999 與距 ATH 兩道閘門同時成立才開窗。

    正本：vault「1a BTC部位SOP」情境一（閘門證據「1b 要開槓桿時間點策略研究」、分批證據「1b 低檔加碼分批執行研究」）。三種推播：
      1. 窗口開啟（關→開）：發第 1 批指示
      2. 窗口開啟中且距上批 >= LEVERAGE_BATCH_DAYS：發第 N 批（至多 LEVERAGE_BATCH_COUNT 批）
      3. 窗口關閉（開→關）：發收尾，剩餘批次留到下一個窗口（回測：停止優於補完）
    去重與狀態沿用 escape_alert_state.json（同一 artifact 持久化）。
    """
    from config import (LEVERAGE_AHR999_MAX, LEVERAGE_MIN_DAYS_FROM_ATH,
                        LEVERAGE_BATCH_DAYS, LEVERAGE_BATCH_COUNT,
                        LEVERAGE_MANUAL_ADJUSTMENTS)

    from config import (GRID_FLOOR_ROUND_USD, D3_GRID_STEP, D3_GRID_COUNT)
    from core.leverage_window import (gate_status, advance_batches, trigger_price,
                                      apply_manual_adjustments, batch_plan_lines)

    gate = gate_status(data.get("ahr999"), data.get("days_since_ath"),
                       LEVERAGE_AHR999_MAX, LEVERAGE_MIN_DAYS_FROM_ATH)
    if gate["ok"] is None:
        _maybe_send_data_gap_alert(
            "leverage",
            f"AHR999＝{data.get('ahr999')!r}／距 ATH 天數＝{data.get('days_since_ath')!r}"
            "（任一為 None 就無法判定兩道閘門）。"
            "情境一是目前唯一活著的出路，這則哨兵瞎掉＝低檔加碼成立了也不會有人通知。",
            dry_run=dry_run)
        return
    # 收完日線落後 >1 天＝主源少了一天，AHR999 是舊值（2026-11-20，余力 D 紅隊 D2 No.9；
    # 原本只有套保做這道檢查，套保停用後升槓桿沒人管）。
    _lag = _closed_lag_days(data.get("ahr999_closed_date"))
    if _closed_lag_is_stale(_lag):
        _maybe_send_data_gap_alert(
            "leverage",
            f"收完日線最後一筆是 {data.get('ahr999_closed_date')}（落後 {_lag} 天），"
            "AHR999 是舊值，本場不判定成立／解除與批次。",
            dry_run=dry_run)
        return
    # 寬限時段（UTC 換日後、collector 還沒 push）拿到的是前天那根，前一場已經算過一個訊號日；
    # 今天日期又是新的，照跑會把同一根日線算成兩天。不告警也不判定，等當天後面的場次。
    if _lag is not None and _lag > 1:
        print("OK 低檔加碼：今天的收完日線還沒更新，本場不計訊號日，等下一場。")
        return
    _clear_data_gap_flag("leverage", dry_run=dry_run)

    # 新週期重置（2026-12-01）：D3 確認後 cycle ATH 換新＝已進下一輪，舊旗標不得讓本輪哨兵靜音。
    from core.leverage_window import d3_flag_stale
    _st0 = _load_escape_state()
    if d3_flag_stale(_st0.get("d3_confirmed"), _st0.get("d3_confirmed_date"), data.get("cycle_ath_date")):
        if dry_run:
            print(f"[dry-run] 熊市結束旗標屬上一週期（確認 {_st0.get('d3_confirmed_date')} < 新週期起點（新高或減半） "
                  f"{data.get('cycle_ath_date')}），會清除（未存檔）")
        else:
            for k in ("d3_confirmed", "d3_confirmed_date", "d3_confirmed_low"):
                _st0.pop(k, None)
            _save_escape_state(_st0)
            print(f"! 熊市結束旗標屬上一週期（新週期起點＝新高或減半 {data.get('cycle_ath_date')}），已清除。")

    # 情境一／二互斥（2026-11-20，余力 D 紅隊 D2 No.6）：D3 熊底已確認＝已進情境二，
    # 升槓桿窗口只顯示、不再推批次（剩餘 B 依 SOP 併入情境二 F-2 網格）。
    if _load_escape_state().get("d3_confirmed"):
        print("OK 熊市結束已成立（情境二），低檔加碼只顯示、不推批次。")
        return

    # 升槓桿批次也是「只推一次」的計數（lev_batches_sent）：還原到舊／空 state 會重推已投的批次，
    # 或在 lev_window_open=False 的舊 state 上重推「[開啟] 第 1/6 批」（2026-11-20，余力 D 紅隊 D2 No.1）。
    # 斷鏈時整場不前進、不存檔。
    if _state_chain_broken("低檔加碼", dry_run=dry_run):
        return

    state = _load_escape_state()
    # 一次性人工校正要在讀 prev_sent 之前套，否則本場的「已投 N 批」文案會是校正前的數字
    state, adj_done, adj_skipped = apply_manual_adjustments(state, LEVERAGE_MANUAL_ADJUSTMENTS)
    for aid in adj_done:
        print(f"! 低檔加碼人工校正 {aid} 已套用：已投 {state.get('lev_batches_sent')} 批、"
              f"訊號日 {state.get('lev_signal_days')}。")
    for aid in adj_skipped:
        print(f"X 低檔加碼人工校正 {aid} 略過：成立日或已投批數與預期不符，未改狀態。")
    ahr, dath = gate["ahr"], gate["dath"]
    today = date.today()
    price = data.get("current_price") or 0
    n = LEVERAGE_BATCH_COUNT
    prev_sent = int(state.get("lev_batches_sent") or 0)
    state, batch, event = advance_batches(
        state, gate["ok"], str(today), LEVERAGE_BATCH_DAYS, n)
    sig = int(state.get("lev_signal_days") or 0)

    def _plan(b: int) -> list:
        """這批的金額除數、規則一下限／上限、馬丁與開單後提醒（2026-11-20 補）。"""
        return batch_plan_lines(data.get("bear_low_since_ath"), b, n,
                                GRID_FLOOR_ROUND_USD, D3_GRID_STEP, D3_GRID_COUNT)

    def _push(lines: list) -> bool:
        """訊息一律以行陣列組裝，換行交給 join——本檔既有慣用法，
        且原始碼不出現反斜線（本檔曾被反斜線逸出咬壞過）。"""
        if dry_run:
            print(f"[dry-run] 低檔加碼哨兵：{lines[0]}（未發送）")
            return True
        try:
            send_line_message({"type": "text", "text": "\n".join(lines)})
            return True
        except Exception as e:
            print(f"X 低檔加碼哨兵發送失敗: {e}")
            return False

    # 發送失敗一律就地 return：state 不存檔，下次執行會重試同一批（不會跳批）
    if event == "open" and batch:
        if not _push([
            "[開啟] 低檔加碼",
            f"AHR999 {ahr:.3f} < {LEVERAGE_AHR999_MAX}｜距 ATH {dath} 天 >= {LEVERAGE_MIN_DAYS_FROM_ATH}",
            f"BTC ${price:,.0f}",
            "",
            f"投入第 1/{n} 批（每批 1/{n}，間隔 {LEVERAGE_BATCH_DAYS} 個「訊號日」）",
            "配置：2X 無額外保證金，強平價 = 開單價 x 0.667（2026-08-24 拍板）",
            "開單後務必讀 App 實際強平價比對，差 > 1% 且無法解釋即停止",
            "開單前（SOP 情境一步驟 3）：同時全平套保（F-1）、關屯幣寶，取回的 BTC 併入 B；馬丁可延後到後續批次再平",
            "",
            *_plan(1),
        ]):
            return
        print(f"! 低檔加碼成立（AHR999 {ahr:.3f}／距 ATH {dath} 天），已發第 1 批。")

    elif event == "reopen":
        print(f"OK 低檔加碼重新成立（訊號日 {sig}，已投 {prev_sent}/{n} 批），批次計數延續不重置。")

    elif event == "batch" and batch:
        if not _push([
            f"[第 {batch}/{n} 批] 低檔加碼",
            f"AHR999 {ahr:.3f}｜距 ATH {dath} 天｜BTC ${price:,.0f}",
            f"累計訊號日 {sig}（自 {state.get('lev_window_start')} 成立；期間解除不重置）",
            "",
            *_plan(batch),
        ]):
            return
        print(f"! 低檔加碼第 {batch}/{n} 批提醒已發送。")

    elif event == "close":
        why = (f"AHR999 {ahr:.3f} >= {LEVERAGE_AHR999_MAX}"
               if ahr >= LEVERAGE_AHR999_MAX
               else f"距 ATH {dath} 天 < {LEVERAGE_MIN_DAYS_FROM_ATH}")
        if not _push([
            "[暫停] 低檔加碼",
            f"{why}｜BTC ${price:,.0f}",
            f"本輪已投 {prev_sent}/{n} 批，累計訊號日 {sig}。",
            f"批次計數保留不歸零：重新成立會從第 {prev_sent + 1} 批續投。",
            "連續未成立超過 90 天才視為換一個熊市階段、計數歸零。",
            "剩餘 B 先以現貨持有；若熊市結束比下一次低檔加碼先到 -> 剩餘 B 當天併入情境二 F-2 網格",
        ]):
            return
        print(f"! 低檔加碼暫停（{why}），批次計數保留。")

    elif event == "reset":
        print("OK 低檔加碼：連續未成立逾 90 天，批次計數歸零。")

    elif gate["ok"]:
        # 窗口開啟中但未到下一批（或六批已發完）——與「窗口未開」語意不同，不可共用文案
        if prev_sent >= n:
            print(f"OK 低檔加碼成立中，{n} 批已發完，不再提醒。")
        else:
            print(f"OK 低檔加碼成立中（訊號日 {sig}／下批需 "
                  f"{prev_sent * LEVERAGE_BATCH_DAYS}），已投 {prev_sent}/{n} 批。")

    else:
        tp = trigger_price(price, ahr, LEVERAGE_AHR999_MAX)
        gap = "" if not tp or not price else f"，需 {(tp / price - 1.0) * 100:+.1f}% -> ${tp:,.0f}"
        print(f"OK 低檔加碼未成立（AHR999 {ahr:.3f}／距 ATH {dath} 天{gap}）。")

    if not dry_run:
        _save_escape_state(state)


def _maybe_send_d3_deadlock_alert(d3: dict, dry_run: bool = False) -> None:
    """D3 死結告警（2026-09-04 立）：c1 與 c3 互斥時推播一次。

    為什麼要這則：D3 的 c1（自低點彈 >=50%）與 c3（距 cycle ATH >=30%）在熊市夠淺時
    **可行區間為空集合**——「彈 50%」的價位已經漲出「距 ATH 30%」的熊市定義。
    此時情境二**結構性不可觸發**，但舊版哨兵只會報「反彈不足／天數不足」，
    看起來像還在等，其實是等不到。逐日重放 2017-08~2026-09 共 594 天處於此狀態，
    2025-11-20 起的這一段到 2026-09-04 已連續 288 天，**從未被任何一則推播提過**。

    這是**揭露不是判定**：不改 D3 的 ok，只讓使用者知道情境二這條路現在是斷的，
    以便決定要不要調 c3 門檻（分析見 vault `1b 熊市結束死結與 c3 門檻研究`）。

    去重：狀態存 escape_alert_state.json 的 `d3_deadlock_warned`，
    **死結解除時清旗標**——下一次再發生會重新推，不會因為推過一次就永久靜音。
    """
    key = "d3_deadlock_warned"
    state = _load_escape_state()

    if not d3.get("deadlock"):
        if state.get(key):                      # 死結已解除 → 清旗標，讓下次能再推
            state.pop(key, None)
            state.pop(f"{key}_date", None)
            if not dry_run:
                _save_escape_state(state)
            print("OK 熊市結束死結已解除（c1 與 c3 恢復有解），旗標已清。")
        return

    if state.get(key):
        print("OK 熊市結束死結持續中（已推播過，不重複）。")
        return

    c3_ceil = d3["cycle_ath"] * (1 + d3["drawdown_req"])
    lines = [
        "[熊市結束死結] 情境二目前結構性不可觸發",
        "",
        f"c1 需 BTC >= ${d3['price_req']:,.0f}（自低點 ${d3['low']:,.0f} 彈 "
        f"+{d3['rebound_req'] * 100:.0f}%）",
        f"c3 需 BTC <= ${c3_ceil:,.0f}（距 cycle ATH ${d3['cycle_ath']:,.0f} "
        f"達 {abs(d3['drawdown_req']) * 100:.0f}%）",
        "",
        "兩者可行區間是空集合 —— 不管價格走到哪裡，熊市結束都不會成立。",
        f"要有解，c3 門檻最多只能設到 {d3['deadlock_max_c3'] * 100:.2f}%"
        f"（現行 {abs(d3['drawdown_req']) * 100:.0f}%）。",
        "",
        "這不是「還在等」，是「等不到」。情境一（低檔加碼）是目前唯一活著的出路。",
        "完整分析與門檻選項 → vault `1b 熊市結束死結與 c3 門檻研究`",
    ]
    if dry_run:
        print("[dry-run] 熊市結束死結告警：" + lines[0] + "（未發送）")
        return
    try:
        send_line_message({"type": "text", "text": "\n".join(lines)})
    except Exception as e:
        print(f"X 熊市結束死結告警發送失敗: {e}")
        return
    state[key] = True
    state[f"{key}_date"] = str(date.today())
    _save_escape_state(state)
    print("! 熊市結束死結告警已推播。")


def maybe_send_bear_bottom_confirm_alert(data: dict, dry_run: bool = False) -> None:
    """熊底確認哨兵 D3（2026-08-25 立）：自最低點反彈 >= 50% 且距最低點 >= 90 天。

    判準來源＝`_governance/PREREG-season-falsification.md` 的預簽定義。回測（三次熊底，
    限「自 ATH 已跌逾 30%」後才評判）：中位延遲 +99 天、**提早喊底 0/2**；
    而「站回 200 週均線」「自低點彈 30%」等快訊號提早 51~304 天、觸發價比真底高
    40~197%（2026-05-10 就會在 82,210 喊底，之後跌到 58,625）——故不採用。

    觸發語意：**本輪熊市視為結束 → 升槓桿窗口可能不再開**。
    只推一次，狀態存 escape_alert_state.json 的 d3_confirmed。

    ⚠️ **2026-08-26 改寫**：舊版文案叫使用者把馬丁 USDT 全額換現貨；使用者拍板改成
    「用現貨＋屯幣寶開 2X 網格、馬丁留著當強平緩衝」（vault `1a BTC部位SOP.md` 附錄 F-2，
    回測見 `Work\\BTC幣本位網格去留評估\\scripts\\X1_d3_relaunch_grid.py`）。

    **2026-08-26 二次改寫**：網格下限/上限/格數改為算出確切數字（`core.leverage_window
    .d3_grid_plan`，純算術：下限=前波新低、上限=下限×1.0074^99（100 格＝99 個間距，2026-11-20 更正），不依賴使用者保證金額，
    可以自動算）。強平價**仍只給粗估**——那需要「開單價」且歷史對過 App 實際強平價
    落差達 17%（config_private.py 附註），本函式不試圖假裝算得準，只給量級並保留
    「以 App 實際值覆蓋」的警語。保證金 BTC 數量（現貨＋屯幣寶）本函式仍不試圖算，
    Cow 沒有交易所餘額 API，那格繼續是人工欄位。
    """
    from core.leverage_window import d3_status, d3_grid_plan
    import config as _config

    lo = data.get("bear_low_since_ath")
    price = data.get("current_price")              # 推播文案顯示用
    # c1／c3 判定口徑＝收完的日線收盤（2026-11-20，余力 D 紅隊 D1 No.1）：PREREG 定義「收盤自
    # 本輪最低點反彈 ≥50%」，V1 研究也用 close；舊版用 Coinbase 即時現價，任一場插針就會一次性
    # 推「熊底確認」且旗標不撤。
    judge = data.get("close_closed")
    if lo is None or price is None or judge is None:
        _maybe_send_data_gap_alert(
            "d3", f"本波低點＝{lo!r}／現價＝{price!r}／收完日線收盤＝{judge!r}"
                  "（任一為 None 就無法判定 c1/c2/c3）。",
            dry_run=dry_run)
        return
    # 收完日線落後 >1 天＝收盤是舊值（2026-11-20，余力 D 紅隊 D2 No.9）
    _lag = _closed_lag_days(data.get("close_closed_date"))
    if _closed_lag_is_stale(_lag):
        _maybe_send_data_gap_alert(
            "d3", f"收完日線最後一筆是 {data.get('close_closed_date')}（落後 {_lag} 天），"
                  "收盤是舊值，本場不判定 c1/c3。",
            dry_run=dry_run)
        return

    # D3 誤報重置（SOP F-6；2026-11-20，余力 D 紅隊 D2 No.7）：已確認後收盤跌破「確認當時的低點」
    # ＝那次確認是誤報，清旗標並推一則重置，之後依新低點重新判定。舊版旗標寫入後永不清除。
    _st = _load_escape_state()
    _cl = _st.get("d3_confirmed_low")
    if _st.get("d3_confirmed") and _cl and judge < float(_cl):
        if _state_chain_broken("熊市結束誤報重置", dry_run=dry_run):
            return          # 舊狀態裡的旗標可能早就清過了
        if dry_run:
            print(f"[dry-run] 熊市結束誤報重置：收盤 {judge:,.0f} < 確認時低點 {float(_cl):,.0f}（未發送）")
            return
        try:
            send_line_message({"type": "text", "text": "\n".join([
                "[熊市結束誤報重置] 熊市結束撤回",
                f"收完日線收盤 ${judge:,.0f} 跌破 {_st.get('d3_confirmed_date')} 確認當時的低點 ${float(_cl):,.0f}。",
                "依 SOP F-6：那次熊市結束視為誤報，情境二暫停；之後以新低點重新判定 c1／c2／c3。",
                "已開的熊市結束網格與注資照 SOP 情境二處理，不因本則自動動作。",
            ])})
        except Exception as e:
            print(f"X 熊市結束誤報重置推播失敗（不清旗標，下次重試）: {e}")
            return
        for k in ("d3_confirmed", "d3_confirmed_date", "d3_confirmed_low"):
            _st.pop(k, None)
        _save_escape_state(_st)
        print("! 熊市結束誤報重置已推播，旗標已清。")
        return

    # cycle_ath 必傳：沒有它就等於少掉 c3「仍在熊市」閘門（2026-08-25 新增）
    d3 = d3_status(judge, lo, data.get("bear_low_date"),
                   data.get("days_since_bear_low"),
                   cycle_ath=(data.get("cycle_ath") or None))
    if d3.get("ok") is None:
        _maybe_send_data_gap_alert(
            "d3", "d3_status 回傳 ok=None（低點日期或距低天數缺值），三道條件全部無法判定。",
            dry_run=dry_run)
        return
    _clear_data_gap_flag("d3", dry_run=dry_run)
    if not d3["ok"]:
        _dd = d3.get("drawdown_from_ath")
        _c3 = "" if d3.get("c3", True) else (
            f"；**c3 未過：距 cycle ATH {_dd * 100:+.1f}%／需 <= "
            f"{d3['drawdown_req'] * 100:.0f}%（仍在 ATH 附近，不視為熊底）**")
        _dl = "" if not d3.get("deadlock") else (
            f"；⚠️ **死結：c1 與 c3 互斥，情境二目前結構性不可觸發**"
            f"（c1 需 >= ${d3['price_req']:,.0f}，c3 需 <= "
            f"${d3['cycle_ath'] * (1 + d3['drawdown_req']):,.0f}）")
        print(f"OK 熊市結束未達成（反彈 {d3['rebound'] * 100:+.1f}%／需 "
              f"+{d3['rebound_req'] * 100:.0f}%；距低 {d3['days']} 天／需 "
              f"{d3['days_req']}{_c3}{_dl}）。")
        _maybe_send_d3_deadlock_alert(d3, dry_run=dry_run)
        return

    # 與套保批次同理：d3_confirmed 也是「只推一次」的旗標，還原到舊 state 會讓它消失。
    if _state_chain_broken("熊市結束", dry_run=dry_run):
        return

    state = _load_escape_state()
    if state.get("d3_confirmed"):
        print("OK 熊市結束已推播過，不重複。")
        return

    # lo/price 已在函式開頭 guard 過非 None，d3_grid_plan 這裡必定回傳 dict
    # 規則一：下限＝前波新低往下抓整數（2026-11-20 對齊；舊版直接用新低本身）
    from core.leverage_window import rule1_grid_floor
    plan = d3_grid_plan(rule1_grid_floor(lo, _config.GRID_FLOOR_ROUND_USD) or lo, price,
                         _config.D3_GRID_STEP, _config.D3_GRID_COUNT,
                         _config.D3_GRID_LIQ_MULT_2X)

    lines = [
        "[熊市結束] 已成立",
        f"自 {d3['low_date']} 低點 ${d3['low']:,.0f} 反彈 {d3['rebound'] * 100:+.1f}%"
        f"（需 +{d3['rebound_req'] * 100:.0f}%）",
        f"距最低點 {d3['days']} 天（需 {d3['days_req']}）｜BTC ${price:,.0f}",
        "",
        "語意：本輪熊市視為結束 -> 低檔加碼可能不再成立。",
        "",
        "動作（2026-08-26 拍板，取代舊版「馬丁全額換現貨」）：",
        "1. 套保機器人若還有未平批次，先到者全平，未建批次取消",
        "2. 用現貨+屯幣寶（不含馬丁）開 2X 幣本位網格：",
        f"   下限參考 ${plan['lower']:,.0f}（前波新低 ${lo:,.0f} 往下抓整數，規則一；實際由你自訂）",
        f"   上限 ${plan['upper']:,.0f}（下限 x {_config.D3_GRID_STEP}^{plan['grid_count'] - 1}）"
        f"｜格數 {plan['grid_count']}",
        f"   強平價粗估 ${plan['liq_estimate']:,.0f}（現價 x {_config.D3_GRID_LIQ_MULT_2X}，"
        "⚠️僅估算，開單後務必讀 App 實際強平價覆蓋，差 >1% 且無法解釋才停下）",
        "   保證金＝現貨+屯幣寶當下持有全部 BTC（自己讀 App/Notion，不設止盈止損）",
        "3. 兩台馬丁繼續跑，不要現在關，當強平緩衝：",
        "   價格跌到「網格 App 實際強平價 x 1.10」時哨兵會另推一則提醒注資",
        "   （開網格後記得把 App 實際強平價填進 config_private.D3_GRID_LIQ_PRICE）",
        "4. 每月定投維持 10,000 TWD，不因熊市結束加碼；分批止盈不設",
        "",
        "※ 本輪若情境一已開過窗、B 沒投完（2026-11-12 拍板）：",
        "   保證金改為「剩餘未投的 B」（屯幣寶已在低檔加碼成立時關閉、已投批次照跑）；",
        "   馬丁若已平倉 -> 沒有緩衝，第 3 點不適用、不用回填 D3_GRID_LIQ_PRICE；",
        "   馬丁若依 SOP 延後、此時還沒平（2026-11-13 拍板）-> 不併入網格，照第 3 點留著當緩衝、照常回填",
        "",
        "完整規則：vault Literature Note/01 Crypto/1a BTC部位SOP.md 情境二",
        "註：範圍與強平價估算是自動算的，實際開單/注資仍是人工執行；"
        "PREREG 亦要求同步評判四季論存活與否。",
    ]
    if dry_run:
        print("[dry-run] 熊市結束：" + lines[0] + "（未發送）")
        return
    try:
        send_line_message({"type": "text", "text": "\n".join(lines)})
    except Exception as e:
        print(f"X 熊市結束發送失敗: {e}")
        return
    state["d3_confirmed"] = True
    state["d3_confirmed_date"] = str(date.today())
    state["d3_confirmed_low"] = float(lo)          # 誤報重置的基準（F-6）
    _save_escape_state(state)
    print("! 熊市結束已推播。")


def maybe_send_grid_floor_shift_alert(data: dict, dry_run: bool = False) -> None:
    """網格下限下移哨兵（2026-11-20 立）：本波低點被跌破、且參考下限（往下抓整數）跟著下移時推一次。

    為什麼盯「參考下限」不盯低點本身：熊市裡低點幾乎天天刷新，每次都推會洗版；
    真正影響決策的是「下一批／D3 網格的下限要改」——只有跨過整數關卡才改。
    同時提醒：既有網格若用舊下限，價格已在區間下方（不再買進）；D3 的低點與距低天數重算。
    首次執行只記錄不推（沒有比較基準）；低點回升不會讓下限上移（本波低點只會往下）。
    """
    from config import GRID_FLOOR_ROUND_USD, D3_GRID_STEP, D3_GRID_COUNT
    from core.leverage_window import rule1_grid_floor

    lo = data.get("bear_low_since_ath")
    floor = rule1_grid_floor(lo, GRID_FLOOR_ROUND_USD)
    if floor is None:
        return   # 低點缺值由 D3 哨兵的資料缺值告警負責，這裡不重複喊

    state = _load_escape_state()
    prev = state.get("grid_floor_ref")
    if prev is None or floor >= float(prev):
        if prev is None:
            print(f"OK 網格下限哨兵：初始化參考下限 ${floor:,.0f}（本波低點 ${lo:,.0f}）。")
            state["grid_floor_ref"] = floor
            if not dry_run:
                _save_escape_state(state)
        else:
            print(f"OK 網格下限未下移（參考 ${float(prev):,.0f}，本波低點 ${lo:,.0f}）。")
        return

    if _state_chain_broken("網格下限下移", dry_run=dry_run):
        return

    from core.leverage_window import grid_upper, grid_upper_label
    upper = grid_upper(floor, D3_GRID_STEP, D3_GRID_COUNT)
    lines = [
        "[網格下限下移] 本波低點創新低",
        f"本波低點 ${lo:,.0f}（{data.get('bear_low_date')}），跌破舊參考下限 ${float(prev):,.0f}",
        "",
        f"下一批／熊市結束網格下限參考改為 ${floor:,.0f}（往下抓整數，實際由你自訂）",
        f"上限參考 ${upper:,.0f}（{grid_upper_label(D3_GRID_STEP, D3_GRID_COUNT)}）",
        "既有網格若下限是舊值：價格已在區間下方，下方買單已全部成交、不再買進（不是強平）",
        "熊市結束改以新低點重算：c1 價位下移、距低天數歸零",
    ]
    if dry_run:
        print("[dry-run] 網格下限下移：" + lines[0] + "（未發送）")
        return
    try:
        send_line_message({"type": "text", "text": "\n".join(lines)})
    except Exception as e:
        print(f"X 網格下限下移推播失敗: {e}")
        return   # 不前進 state，下次重試
    state["grid_floor_ref"] = floor
    _save_escape_state(state)
    print(f"! 網格下限下移推播已發送：${float(prev):,.0f} -> ${floor:,.0f}。")


def maybe_send_grid_top_alert(data: dict, dry_run: bool = False) -> None:
    """網格破頂檢查點（2026-12-01）：任一台收完日線收盤 > 區間上限 → 推一次「記下強平價」。

    破頂後網格是零部位、不會再賺，但保證金仍在，下一輪熊市跌破這個強平價會全損（H-2 尾端風險）。
    每台只推一次（state grid_top_seal，封存名單）；資料落後不判定。
    執行紀錄與狀態檔都是公開的：台數、有沒有破頂、哪一天破頂都不可看得出來
    （對照當天收盤就推得出區間上限，2026-12-31）。
    """
    from config import load_grid_tops
    from core.leverage_window import grid_top_hits
    from core.secret_id import open_names, seal_names

    def note(msg):
        print("OK 網格破頂檢查點：已檢查，結果不印在公開紀錄。" if os.getenv("GITHUB_ACTIONS") else msg)

    tops = load_grid_tops()
    if not tops:
        return
    _lag = _closed_lag_days(data.get("close_closed_date"))
    if _closed_lag_is_stale(_lag):
        return   # 資料缺值告警由 D3／升槓桿哨兵負責
    state = _load_escape_state()
    # 關單後從 GRID_TOPS 刪掉的台不再算「已推過」（同名重開時會再推；2026-12-01 審查）。
    _live = [t[0] for t in tops]
    _old = state.get("grid_top_notified") or ()          # 舊格式（明文台名），讀到就轉存
    _done = sorted(set(open_names(state.get("grid_top_seal"), _live)) | {n for n in _live if n in _old})

    def save(names):
        # 每場都重寫（換鹽），看不出哪一場有變；狀態鏈斷的那場 workflow 不上傳，重寫無妨
        state.pop("grid_top_notified", None)
        state["grid_top_seal"] = seal_names(names)
        _save_escape_state(state)

    hits = grid_top_hits(data.get("close_closed"), tops, _done)
    if not hits:
        note(f"OK 網格破頂檢查點：{len(tops)} 台皆未破頂。")
        if not dry_run:
            save(_done)
        return
    if _state_chain_broken("網格破頂", dry_run=dry_run, private=True):
        return
    lines = ["[網格破頂檢查點] 收完日線收盤破區間上限",
             f"收盤 ${float(data.get('close_closed')):,.0f}（{data.get('close_closed_date')}）", ""]
    for n, u, l in hits:
        lines.append(f"{n}：上限 ${u:,.0f}，記下 App 強平價（約 ${l:,.0f}）")
    lines += ["", "破頂後網格是零部位，但保證金還在；下一輪熊市跌破上面的強平價會全損。",
              "照 SOP〈網格破頂檢查點〉：記下強平價 → 下一輪頂確認時叫 taian 算要跌多少才會碰到。只提醒、不自動出場。"]
    if dry_run:
        print("[dry-run] " + lines[0] + "（未發送）")
        return
    try:
        send_line_message({"type": "text", "text": "\n".join(lines)})
    except Exception as e:
        note(f"X 網格破頂推播失敗: {e}")
        return
    save(set(_done) | {h[0] for h in hits})
    note(f"! 網格破頂檢查點已推播：{[h[0] for h in hits]}")


def maybe_send_d3_grid_buffer_alert(data: dict, dry_run: bool = False) -> None:
    """D3 網格緩衝觸發哨兵（2026-08-26 立；`1a BTC部位SOP.md` 情境二 F-2）。

    D3 網格開單後（`config_private.D3_GRID_LIQ_PRICE` 由使用者讀 App 訂單詳情填入
    實際強平價），每日比對現價是否跌到「該強平價 x D3_GRID_BUFFER_MULT(1.10)」——
    到了就推播一次，提醒兩台馬丁一次全平換現貨、全部注入網格追加保證金
    （新強平價＝`1/Liq_new = 1/Liq_old + ΔM_BTC/Q`，公式在此僅原樣引用自 SOP，
    不重新推導；ΔM_BTC 是馬丁釋出的 BTC 量、Q 是網格名目量，這兩個數字仍是人工欄位）。

    D3_GRID_LIQ_PRICE 為 None（沒有活躍網格）時整段略過——這是多數時候的常態，
    只有 D3 觸發、使用者實際開了網格之後才會有值。只觸發一次
    （比照 SOP「只注一次」），狀態存 escape_alert_state.json 的 d3_grid_buffer_triggered，
    去重 key 含 liq 值的代號（core/secret_id.py），換了新一輪網格（新 liq 值）會重新武裝。
    """
    import config as _config

    liq = getattr(_config, "D3_GRID_LIQ_PRICE", None)
    price = data.get("current_price")
    if liq is None:
        print("OK 熊市結束網格緩衝：目前無活躍熊市結束網格（D3_GRID_LIQ_PRICE 未設），略過。")
        return
    if price is None:
        _maybe_send_data_gap_alert(
            "d3_grid",
            f"有活躍熊市結束網格（強平價 ${float(liq):,.0f}）但現價缺值，"
            "無法判定是否跌破緩衝觸發點。",
            dry_run=dry_run)
        return
    _clear_data_gap_flag("d3_grid", dry_run=dry_run)

    from core.secret_id import secret_id

    def note(msg):      # Actions 的執行紀錄是公開的：強平價、門檻與觸發與否只在本機印
        print("OK 熊市結束網格緩衝：已檢查，結果不印在公開紀錄。" if os.getenv("GITHUB_ACTIONS") else msg)

    liq = float(liq)
    threshold = liq * _config.D3_GRID_BUFFER_MULT
    key = f"d3_grid_buffer_triggered@{secret_id(liq)}"      # 狀態檔是公開 artifact，存代號不存強平價
    state = _load_escape_state()
    if state.get(key):
        note(f"OK 熊市結束網格緩衝：本輪（強平價 ${liq:,.0f}）已推播過，不重複。")
        return

    if price > threshold:
        note(f"OK 熊市結束網格緩衝未觸發：現價 ${price:,.0f} > 門檻 ${threshold:,.0f}"
             f"（強平價 ${liq:,.0f} x {_config.D3_GRID_BUFFER_MULT}）。")
        return

    lines = [
        "[熊市結束網格] 強平緩衝觸發",
        f"現價 ${price:,.0f} <= 門檻 ${threshold:,.0f}"
        f"（網格強平價 ${liq:,.0f} x {_config.D3_GRID_BUFFER_MULT}）",
        "",
        "動作（1a BTC部位SOP 情境二 F-2，只注一次）：",
        "1. 兩台馬丁一次全平換現貨（不要分批平）",
        "2. 全部注入網格追加保證金，拉低強平價：",
        "   1/Liq_new = 1/Liq_old + ΔM_BTC/Q",
        "   （ΔM_BTC＝馬丁釋出的 BTC 量；Q＝網格名目量，自己讀 App）",
        "3. 注資完成後，把新強平價回填 config_private.D3_GRID_LIQ_PRICE",
        "   （或若不想再監控下一輪緩衝，設回 None）",
        "",
        "完整規則：vault Literature Note/01 Crypto/1a BTC部位SOP.md 情境二 F-2",
        "註：這是提醒不是自動執行，注資與回填仍是人工動作。",
    ]
    # 強平警報寧可重複也不擋；但動作「只注一次」，狀態不可靠時要講明可能推過了
    if _state_chain_broken("熊市結束網格緩衝", dry_run=dry_run, private=True):
        lines[1:1] = ["⚠️ 哨兵狀態不可靠，這則可能以前推過：已經平馬丁注資過就不要再做一次。", ""]
    if dry_run:
        print("[dry-run] 熊市結束網格緩衝：" + lines[0] + "（未發送）")
        return
    try:
        send_line_message({"type": "text", "text": "\n".join(lines)})
    except Exception as e:
        note(f"X 熊市結束網格緩衝發送失敗: {e}")
        return
    state[key] = True
    state[f"{key}_date"] = str(date.today())
    _save_escape_state(state)
    note("! 熊市結束網格緩衝已推播。")


def maybe_send_hedge_batch_alert(data: dict, dry_run: bool = False) -> None:
    """
    套保分批建倉哨兵（2026-08-25 立）— G3 觸發，分三批。

    規則正本：vault `Literature Note/01 Crypto/1a BTC部位SOP.md`（2026-08-26 更名並移入 Literature Note，
    原放 `Work/BTC幣本位網格去留評估/`、原名「升槓桿窗口執行清單」）情境一的「套保機器人」小節。
      規模 0.1285 BTC（現貨的一半）｜產品＝**全倉套保**（非分段/網格套保）
      G3 前提：日線 RSI **曾 >HEDGE_G3_PEAK**（近 HEDGE_G3_WINDOW 日）後回落
      三批：RSI <65 / <55 / <50，依序 0.0428 / 0.0428 / 0.0429 BTC（正本 core/sentinel_board.HEDGE_BATCHES）
      口徑：**收完的日線收盤**（排除當日未收 K 棒），依據見 core/sentinel_board.py 檔頭
      平倉（優先於一切）：AHR999<0.40 開窗，或 D3 熊底確認 → **全部平倉**

    為什麼要哨兵：這三個觸發原本只寫在附錄裡，靠人每天自己看 RSI，漏看就錯過批次。
    每批只推一次，狀態存 escape_alert_state.json 的 hedge_batch_{n}。

    **兩源對拍（2026-09-03 新增，使用者指示「兩源都通過才發推播」）**：
      主源＝`fetch_market_data()` 日線；對拍源＝15m DB 重採樣成 1D（**回測用的那一套**）。
      兩源 RSI 在門檻附近會分岔（2026 年 246 天：65 門檻 2 天判定不同），
      而分岔的日子正好是要下單的日子。**只有一邊成立＝該訊號沒被回測驗證過。**
      - 兩源都成立 → 推建倉（訊息標「兩源對拍通過」）
      - 分歧／對拍源不可得 → **不推建倉**，改推一則「先不要建倉」警示，
        用 `hedge_batch_{n}_xcheck_warned` 保證每批只警示一次（不洗版、但**絕不靜默**）
      - 警示旗標**不會**擋住後續的正式推播：分歧解除當天照樣推建倉
    """
    rsi = data.get("rsi14_closed")      # 收完的日線收盤，不是盤中值
    rsi_max = data.get("rsi_peak")
    price = data.get("current_price")
    if rsi is None or rsi_max is None:
        _maybe_send_data_gap_alert(
            "hedge",
            f"收盤 RSI＝{rsi!r}／近 {HEDGE_G3_WINDOW} 日峰值＝{rsi_max!r}"
            "（任一為 None 就無法判定 G3 前提與三批門檻）。",
            dry_run=dry_run)
        return
    lag = _closed_bar_lag_days(data.get("rsi_closed_date"))
    if lag is None or lag > HEDGE_MAX_CLOSED_BAR_LAG_DAYS:
        _maybe_send_data_gap_alert(
            "hedge",
            f"收完日線停在 {data.get('rsi_closed_date')!r}（落後 {lag!r} 天，"
            f"上限 {HEDGE_MAX_CLOSED_BAR_LAG_DAYS} 天）。**RSI 用的不是最新的收盤**，"
            "門檻判定不可信，本輪不推任何建倉指示。",
            dry_run=dry_run)
        return
    _clear_data_gap_flag("hedge", dry_run=dry_run)
    if rsi_max <= HEDGE_G3_PEAK:
        print(f"OK 套保建倉：G3 前提未成立（近 {HEDGE_G3_WINDOW} 日 RSI 最高 {rsi_max:.1f}，"
              f"需 >{HEDGE_G3_PEAK}）。")
        return

    # 狀態鏈守門必須在讀 hedge_batch_* 旗標**之前**：旗標缺不缺，取決於還原到的
    # 是不是最新那份 state（2026-09-11 重複推播第 1 批的根因就在這一步）。
    if _state_chain_broken("套保建倉", dry_run=dry_run):
        return

    state = _load_escape_state()
    due = [(n, thr, qty) for n, thr, qty in HEDGE_BATCHES
           if rsi < thr and not state.get(f"hedge_batch_{n}")]
    if not due:
        print(f"OK 套保建倉：無新批次（RSI {rsi:.1f}）。")
        return

    n, thr, qty = due[0]          # 一次只推一批，避免同日連推三則

    # ── 兩源對拍守門（2026-09-03 新增，使用者指示）─────────────────────────
    # 主源＝fetch_market_data 的日線；對拍源＝15m DB 重採樣成 1D（**回測用的那一套**）。
    # 兩源的收盤價常常相同、RSI 卻不同（路徑依賴）。2026 年 246 天實測：
    # 對門檻的判定不同 —— 65:2 天／55:2 天／50:1 天，而分岔的日子正好是要下單的日子。
    # 2026-09-02 就是其中一天（主源 64.83 觸發、對拍 65.26 未觸發，門檻 65 夾在中間）。
    # 規則：**兩源都成立才推建倉**。分歧或對拍源不可得 → 不推建倉，但**推一則警示**
    # ——絕不靜默（2026-08-25~09-02 哨兵靜默 8 天的教訓）。
    x_rsi, x_peak, x_date = crosscheck_daily_rsi()

    # ⚠️ 先分辨「資料還沒到」與「兩源分歧」——這兩件事處置完全不同（2026-09-03）。
    # 15m DB 每天 **01:00 UTC** 才由本機 collector push，而三場檢查在
    # 00:23 / 05:39 / 10:27 UTC。**第一場（台灣 08:23）checkout 到的是前一天那份 DB**，
    # 它的最後一根完整日線比主源少一天。那不是分歧，是還沒到——
    # 當天稍晚兩場就會補上，此時推「先不要建倉」只是製造雜訊。
    main_date = data.get("rsi_closed_date")
    lag_days = None
    if x_date and main_date:
        try:
            lag_days = (date.fromisoformat(main_date) - date.fromisoformat(x_date)).days
        except Exception:
            lag_days = None
    if lag_days is not None and lag_days == 1:
        print(f"OK 套保建倉：第 {n} 批主源成立，但對拍源落後 1 天"
              f"（主源 {main_date} / 對拍 {x_date}）——15m DB 尚未 push，"
              f"當天稍晚場次會補上。本場不推任何訊息。")
        return

    if x_rsi is None:
        xc_ok, xc_why = False, "對拍源不可得（15m DB 讀不到或資料不足）"
    elif lag_days is not None and lag_days >= 2:
        xc_ok, xc_why = False, (f"對拍源落後 {lag_days} 天（主源 {main_date} / 對拍 {x_date}）"
                                f"——不是時序落差，是 collector 可能斷了")
    elif not (x_peak > HEDGE_G3_PEAK):
        xc_ok, xc_why = False, (f"對拍源 G3 前提不成立（近 {HEDGE_G3_WINDOW} 日峰 "
                                f"{x_peak:.2f}，需 >{HEDGE_G3_PEAK}）")
    elif not (x_rsi < thr):
        xc_ok, xc_why = False, (f"對拍源 RSI {x_rsi:.2f} 未跌破 {thr}"
                                f"（{x_date}；主源 {rsi:.2f}，差 {abs(rsi - x_rsi):.2f}）")
    else:
        xc_ok, xc_why = True, f"對拍源 RSI {x_rsi:.2f} < {thr}（{x_date}）"

    if not xc_ok:
        print(f"OK 套保建倉：第 {n} 批主源成立但**未通過兩源對拍** → 不推建倉。{xc_why}")
        warn_key = f"hedge_batch_{n}_xcheck_warned"
        if state.get(warn_key) or dry_run:
            if dry_run:
                print(f"[dry-run] 對拍分歧警示第 {n} 批（未發送）")
            return
        wlines = [
            f"[套保建倉] 第 {n} 批 — 踩線但**兩源對拍未通過，先不要建倉**",
            f"主源 日線 RSI {rsi:.1f} < {thr}（{data.get('rsi_closed_date', '?')} 收盤）",
            xc_why,
            "",
            "為什麼卡住：哨兵吃的日線與**回測驗證用的 15m 重採樣日線**是兩條序列，",
            "RSI 路徑依賴、在門檻附近會分岔。只有一邊成立＝這個訊號沒被回測驗證過。",
            "",
            "該做的事：**不要建倉**，等下一根收完的日線兩源一致再說。",
            "（本警示每批只推一次，不會每天洗版）",
        ]
        try:
            send_line_message({"type": "text",
                               "text": "\n".join(x for x in wlines if x != "")})
            state[warn_key] = True
            state[f"{warn_key}_date"] = str(date.today())
            _save_escape_state(state)
            print(f"! 套保建倉第 {n} 批：已推對拍分歧警示。")
        except Exception as e:
            print(f"X 對拍分歧警示發送失敗: {e}")
        return

    lines = [
        f"[套保建倉] 第 {n} 批觸發（**兩源對拍通過**）",
        f"日線 RSI {rsi:.1f} < {thr}（{data.get('rsi_closed_date', '?')} 收盤）",
        xc_why,
        f"近 {HEDGE_G3_WINDOW} 日曾達 {rsi_max:.1f} > {HEDGE_G3_PEAK}（G3 前提成立）",
        f"BTC ${price:,.0f}" if price else "",
        "",
        f"動作：開 {qty} BTC 的**全倉套保**（幣本位 1x 做空）。",
        "不要用分段/網格套保：它是漲上去才逐格賣，跌下來等於沒避險。",
        "",
        "平倉條件（優先於一切）：AHR999<0.40 低檔加碼成立、或熊市結束 -> 全部平倉。",
        "用途只有一個：保住低檔加碼成立時的購買力，不是賺資金費。",
    ]
    if dry_run:
        print(f"[dry-run] 套保建倉第 {n} 批（未發送）")
        return
    try:
        send_line_message({"type": "text",
                           "text": "\n".join(x for x in lines if x != "")})
    except Exception as e:
        print(f"X 套保建倉發送失敗: {e}")
        return
    state[f"hedge_batch_{n}"] = True
    state[f"hedge_batch_{n}_date"] = str(date.today())
    _save_escape_state(state)
    print(f"! 套保建倉第 {n} 批已推播。")


def maybe_send_weekly_summary(data: dict, now=None) -> None:
    """
    週日「傍晚 cron 場次」加推一則週報，每週一次。
    內容：本週價格區間/漲跌、逃頂/抄底分數週高低（score_history 近 7 個日曆天）、趨勢與今日行動。
    """
    tw_now = now or datetime.now(timezone(timedelta(hours=8)))
    if tw_now.weekday() != 6:
        return
    # 限週日「傍晚」場次：時段閘門對本地/手動執行（CRON_SCHEDULE 空）也生效，
    # 避免週日早上跑就誤發（下方 cron 閘門只擋排程的非傍晚 run，擋不住本地）。
    if tw_now.hour < 17:
        return
    # 排程觸發：限傍晚 cron（免多個延遲 run 重複發）；手動 dispatch / 本地執行（CRON_SCHEDULE 空）放行
    cron = os.getenv("CRON_SCHEDULE", "")
    if cron and cron != _WEEKLY_CRON:
        print(f"ℹ️ 非傍晚 cron（{cron}），略過週報。")
        return
    state = _load_escape_state()
    today = tw_now.strftime("%Y-%m-%d")
    if state.get("last_weekly_date") == today:
        print("ℹ️ 本週週報已推播，略過。")
        return

    # 「本週」＝近 7 個日曆天，**用日期篩不是用筆數**：狀態鏈一斷，留存的筆數還是滿的，
    # 但可能橫跨兩三週，照舊寫法會把兩週前的分數算進「週高/週低」（2026-09-11 修）。
    hist = state.get("score_history") or {}
    week_dates = [d for d in sorted(hist) if _date_gap_days(d, today) <= 6]
    hist_vals = [hist[d] for d in week_dates]
    esc = [v["escape"] for v in hist_vals if v.get("escape") is not None]
    low = [v["low"] for v in hist_vals if v.get("low") is not None]

    # 優先 Flex 週報；資料不足回 None、或發送失敗 → 退回文字版（保留既有純文字格式）
    from service.notification.builders import build_weekly_flex
    flex = build_weekly_flex(data, esc, low, today)
    sent = False
    n_fail_before = len(_LINE_SEND_FAILURES)
    if flex is not None:
        try:
            send_line_message(flex)
            sent = True
            print("📒 已發送週報（Flex）。")
        except Exception as e:
            print(f"⚠️ 週報 Flex 發送失敗，改用文字版：{e}")

    if not sent:
        lines = [f"📒 BTC 週報（{today}）", "━━━━━━━━━━━━━━━━"]
        if data.get("week_change_pct") is not None:
            arrow = "📈" if data["week_change_pct"] >= 0 else "📉"
            lines.append(f"{arrow} 本週 {data['week_change_pct']:+.1f}%　現價 {data.get('price', '—')}")
            lines.append(f"週高 ${data['week_high']:,.0f}｜週低 ${data['week_low']:,.0f}")
        if esc:
            lines.append(f"🚨 逃頂分：週高 {max(esc):.0f}／週低 {min(esc):.0f}（現 {esc[-1]:.0f}，n={len(esc)}日）")
        if low:
            lines.append(f"🟢 抄底分：週高 {max(low):.0f}／週低 {min(low):.0f}（現 {low[-1]:.0f}）")
        if data.get("trend_level"):
            lines.append(f"🧭 趨勢：{data['trend_level']}")
        if data.get("composite_action"):
            lines.append(f"🎯 行動：{data['composite_action']}｜{data.get('composite_pos', '')}")
        if len(lines) <= 2:
            print("ℹ️ 週報資料不足，略過。")
            return
        try:
            send_line_message({"type": "text", "text": "\n".join(lines)})
            sent = True
            del _LINE_SEND_FAILURES[n_fail_before:]   # 文字版送到了，Flex 那次不算失敗
            print("📒 已發送週報（文字）。")
        except Exception as e:
            print(f"❌ 週報發送失敗: {e}")
            return

    state["last_weekly_date"] = today
    _save_escape_state(state)


if __name__ == "__main__":
    from dotenv import load_dotenv
    from service.notification.builders import build_flex_message
    load_dotenv()
    check_state_chain_at_start()   # 要在任何存檔之前
    data = get_decision_data()
    data.update(fetch_news_digest())
    attach_score_deltas(data)  # 逃頂/抄底分數 vs 昨日 Δ，顯示於波段雷達區塊
    try:
        send_line_message(build_flex_message(data))
    except LineSendError as e:
        # 主卡片沒送出也要繼續跑下面的哨兵——各哨兵失敗時自己不前進 state
        print(f"X 每日主卡片推送失敗：{e}")
    # 逃頂警報：抖進每日推播，超門檻才額外推一則（分級 + 去重 + 遲滯）
    maybe_send_escape_alert(data)
    # 行動翻轉警報：三軸合成行動 key 變動才推一則（去重 + 首次只記錄）
    maybe_send_action_alert(data)
    # 升槓桿窗口：AHR999 + 距 ATH 兩道閘門，開/關/分批提醒（2026-08-23）
    maybe_send_leverage_window_alert(data)
    maybe_send_bear_bottom_confirm_alert(data)
    # 本波低點跌破整數關卡 → 下一批／D3 網格下限參考下移（2026-11-20）
    maybe_send_grid_floor_shift_alert(data)
    # 網格破頂檢查點：收盤破任一台上限 → 推一次「記下強平價」（2026-12-01，SOP／H-2）
    maybe_send_grid_top_alert(data)
    # D3 網格開單後的強平緩衝監控（2026-08-26；無活躍網格時整段略過）
    maybe_send_d3_grid_buffer_alert(data)
    # 套保建倉哨兵：2026-10-05 停用（使用者指示「短期不會再開套保機器人，關閉相關通知跟哨兵」）。
    # 本輪三批已建滿 3/3，10-03／10-04 週末只剩「資料缺值告警」在推。函式與測試保留，
    # 要復原就把下一行取消註解。平倉提醒仍由升槓桿窗口／D3 哨兵負責，不受影響。
    # maybe_send_hedge_batch_alert(data)
    # 週報：週日傍晚場次加推一則（每週一次）
    maybe_send_weekly_summary(data)
    # 有推送失敗 → 寫標記檔，workflow 上傳 state 後再判 job 失敗（不在這裡 exit 1）
    _write_send_failure_marker()
