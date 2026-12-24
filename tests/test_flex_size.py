"""build_flex_message 的 payload 大小防線測試（不發送 LINE）。"""
import sys
import os
import json

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from service.notification.builders import (build_flex_message, _FLEX_SOFT_LIMIT_BYTES,
                                            _payload_size_bytes as _size)


def _minimal_summary():
    return {
        "price": "$100,000", "cycle_score": 0, "cycle_name": "N/A",
        "cycle_color": "#aaaaaa", "cycle_advice": "",
        "ma200_label": "N/A", "funding_text": "N/A", "funding_color": "#aaaaaa",
        "trend_text": "N/A", "trend_color": "#aaaaaa",
        "rsi_text": "N/A", "rsi_color": "#aaaaaa",
        "macd_text": "N/A", "macd_color": "#aaaaaa",
        "adx_text": "N/A", "adx_color": "#aaaaaa",
        "ema_dist_text": "N/A", "ema_dist_color": "#aaaaaa",
        "swing_advice": "N/A", "swing_advice_color": "#aaaaaa",
        "forecast_type": "bear_bottom", "target_low": 0, "target_median": 0, "target_high": 0,
        "label_low": "最深", "label_high": "最淺",
        # 季節區塊欄位（N/A = 區塊省略），對齊 scripts/daily_line_notify.get_decision_data 預設
        "season_emoji": "❓", "season_zh": "N/A", "season_color": "#888888", "season_desc": "",
        "halving_date_str": "N/A", "days_since_halving": 0, "cycle_progress_pct": 0,
        "cycle_ath": 0, "cycle_ath_date": "N/A", "from_high_pct": 0.0,
        "floor_ma200w": None, "floor_power_law": None, "floor_miner_cost": None,
    }


def test_normal_payload_under_limit():
    msg = build_flex_message(_minimal_summary())
    assert msg["type"] == "flex"
    assert _size(msg) <= _FLEX_SOFT_LIMIT_BYTES


def test_oversized_news_box_is_dropped():
    s = _minimal_summary()
    # 灌爆新聞區塊讓整體超過 40KB → 應自動移除新聞區塊
    s["news_mood"] = "測試"
    s["news_items"] = [{"emoji": "📰", "title": "超長標題" * 200} for _ in range(60)]
    msg = build_flex_message(s)
    body_texts = json.dumps(msg, ensure_ascii=False)
    assert "加密新聞輿情" not in body_texts
    assert _size(msg) <= _FLEX_SOFT_LIMIT_BYTES


def test_composite_action_line_rendered():
    s = _minimal_summary()
    s["escape_signals"] = {"derivatives": {"score": 5, "max": 30}}
    s["escape_score"] = 20
    s["composite_emoji"] = "🟢"
    s["composite_action"] = "順勢持有"
    s["composite_pos"] = "建議倉位 60–80%（未擬合）"
    s["composite_color"] = "#27AE60"
    rendered = json.dumps(build_flex_message(s), ensure_ascii=False)
    assert "今日行動：順勢持有" in rendered
    # 無 composite 欄位時不顯示
    s2 = _minimal_summary()
    s2["escape_signals"] = {"derivatives": {"score": 5, "max": 30}}
    assert "今日行動" not in json.dumps(build_flex_message(s2), ensure_ascii=False)


def test_risk_box_rendered_when_atr_risk_present():
    s = _minimal_summary()
    s["atr_risk"] = {
        "atr": 2192.0, "atr_pct": 3.7, "k": 2.0,
        "stop_long": 54401.0, "stop_short": 63167.0,
        "support": 61608.0, "support_pct": 4.8,
        "resistance": 82829.0, "resistance_pct": 40.9,
        "lookback": 60, "reward_risk": 5.5,
    }
    rendered = json.dumps(build_flex_message(s), ensure_ascii=False)
    assert "🎯 風控停損參考" in rendered
    assert "$54,401" in rendered and "$63,167" in rendered
    assert "風報 1:5.5" in rendered
    # 無 atr_risk（缺 ATR 欄/資料不足）時不顯示
    s2 = _minimal_summary()
    assert "🎯 風控停損參考" not in json.dumps(build_flex_message(s2), ensure_ascii=False)


def test_snapshot_stale_warning_rendered():
    s = _minimal_summary()
    s["snapshot_stale_days"] = 5
    msg = build_flex_message(s)
    assert "OI 快照已 5 天未更新" in json.dumps(msg, ensure_ascii=False)
    # 未過期（<=2 天）不顯示
    s["snapshot_stale_days"] = 1
    msg2 = build_flex_message(s)
    assert "未更新" not in json.dumps(msg2, ensure_ascii=False)


def test_etf_stale_warning_rendered():
    s = _minimal_summary()
    s["etf_stale_days"] = 7
    assert "ETF 流量資料為 7 天前" in json.dumps(build_flex_message(s), ensure_ascii=False)
    # 連假後第二天、最新交易日還沒出齊（<=5 天）屬正常，不顯示
    s["etf_stale_days"] = 5
    assert "ETF 流量資料" not in json.dumps(build_flex_message(s), ensure_ascii=False)


def test_fuse2_line_color_undetermined_is_not_grey():
    """保險絲②「無法判定」用橘色，不可和「未亮」同為灰字（事發當下會被讀成沒亮）。"""
    def color(lit):
        f2 = {"non_cycle": 20_000.0, "season": 10_000.0, "divergence": 1.0, "lit": lit, "n": 3,
              "missing": ["realized", "cvdd"]}
        s = _minimal_summary()
        s["bottom_eval"] = {**(s.get("bottom_eval") or {}), "final_low": 20_000.0,
                            "estimates": [{"key": "realized", "label": "Realized", "value": 20_000.0,
                                           "kind": "anchor", "note": "", "reliability": 50}],
                            "prereg_fuse2": f2}
        found = []

        def walk(x):
            if isinstance(x, dict):
                if "保險絲②" in str(x.get("text", "")):
                    found.append(x["color"])
                for v in x.values():
                    walk(v)
            elif isinstance(x, list):
                for v in x:
                    walk(v)
        walk(build_flex_message(s))
        assert len(found) == 1
        return found[0]
    assert len({color(True), color(False), color(None)}) == 3
