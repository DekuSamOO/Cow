import json
import logging
from datetime import datetime
from config import ESCAPE_ALERT_THRESHOLD, ESCAPE_ALERT_TIERS
from core.season_forecast import STATS as _SEASON_STATS

logger = logging.getLogger(__name__)

# LINE Flex 單則硬上限 50KB（超限為 400 推播失敗）；超過軟上限即先砍新聞區塊自保。
_FLEX_SOFT_LIMIT_BYTES = 40 * 1024


def _payload_size_bytes(obj) -> int:
    return len(json.dumps(obj, ensure_ascii=False).encode("utf-8"))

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

LIGHT_REMAP = {
    "#00ff88": "#27AE60",
    "#ff4b4b": "#E74C3C",
    "#ffeb3b": "#F39C12",
    "#aaaaaa": "#888888",
    "#ffffff": "#2C3E50",
    "#ffcc66": "#E67E22",
}

def _light(c: str) -> str:
    return LIGHT_REMAP.get(c, c)

def _build_season_box(s):
    """季節徽章（如「❄️ 冬季 — 深熊底部」）+ 週期進度 + 本輪峰值。無季節時回 None。"""
    if s["season_zh"] == "N/A":
        return None

    season_key = "winter"
    for k, color in SEASON_BG_COLOR.items():
        if color == s["season_color"]:
            season_key = k
            break

    contents = [
        {"type": "text", "text": f"{s['season_emoji']} {s['season_zh']}",
         "color": s["season_color"], "weight": "bold", "size": "md"},
    ]
    if s["season_desc"]:
        contents.append({"type": "text", "text": s["season_desc"],
                         "color": "#666666", "size": "xs", "margin": "xs", "wrap": True})

    meta_text = f"距上次減半 {s['days_since_halving']} 天（{s['halving_date_str']}）｜週期進度 {s['cycle_progress_pct']}%"
    contents.append({"type": "text", "text": meta_text,
                     "color": "#888888", "size": "xxs", "margin": "sm", "wrap": True})

    if s["cycle_ath"] > 0:
        peak_line = f"📈 本輪峰值 ${s['cycle_ath']:,.0f}（{s['cycle_ath_date']}）｜距峰 {s['from_high_pct']:+.1f}%"
        contents.append({"type": "text", "text": peak_line,
                         "color": "#E67E22", "size": "xxs", "margin": "xs", "wrap": True})

    return {
        "type": "box", "layout": "vertical",
        "margin": "md",
        "backgroundColor": SEASON_LIGHT_BG.get(season_key, "#F8F8F8"),
        "cornerRadius": "8px",
        "paddingAll": "md",
        "contents": contents,
    }


def _build_floor_support_box(s):
    items = [
        ("200週均線", s["floor_ma200w"]),
        ("冪律下界", s["floor_power_law"]),
        ("礦工電費", s["floor_miner_cost"]),
    ]
    rows = []
    current_price = s.get("current_price") or 0
    for label, floor in items:
        # 寫成 not > 0：0、負值、NaN 都跳過（0 會除以零，整張卡建不出來）
        if floor is None or not floor > 0 or not current_price > 0:
            continue
        diff_pct = (current_price - floor) / floor * 100
        sign = "+" if diff_pct >= 0 else ""
        color = "#27AE60" if diff_pct >= 0 else "#E74C3C"
        rows.append({
            "type": "box", "layout": "horizontal", "margin": "xs",
            "contents": [
                {"type": "text", "text": label, "color": "#555555", "size": "xs", "flex": 3},
                {"type": "text", "text": f"${floor:,.0f}", "color": "#2C3E50", "size": "xs",
                 "weight": "bold", "align": "end", "flex": 3},
                {"type": "text", "text": f"{sign}{diff_pct:.1f}%", "color": color, "size": "xs",
                 "align": "end", "flex": 2},
            ],
        })

    if not rows:
        return None

    return {
        "type": "box", "layout": "vertical",
        "margin": "lg",
        "backgroundColor": "#F0F4FF",
        "cornerRadius": "8px",
        "paddingAll": "md",
        "contents": [
            {"type": "text", "text": "📊 底部支撐參考（日更）",
             "color": "#2C3E50", "size": "sm", "weight": "bold"},
            *rows,
            {"type": "text", "text": "綠=現價在支撐上方　紅=跌破支撐",
             "color": "#AAAAAA", "size": "xxs", "margin": "sm", "wrap": True},
        ],
    }

def _escape_color(score: int) -> str:
    """逃頂分數色，級距同 core escape_top_meta（曾停在重校前的 75/60，51 分「強烈逃頂」只顯示黃色）。"""
    # 函式內載入：price_alert 的防守推播也匯入本檔，不可因此依賴 pandas_ta
    from core.relative_high import TOP_LEVEL_HOT, TOP_LEVEL_NEUTRAL, TOP_LEVEL_SEVERE, TOP_LEVEL_WARM
    if score >= TOP_LEVEL_SEVERE: return "#C0392B"
    if score >= TOP_LEVEL_HOT: return "#E67E22"
    if score >= TOP_LEVEL_WARM: return "#F39C12"
    if score >= TOP_LEVEL_NEUTRAL: return "#888888"
    return "#27AE60"


def _build_escape_box(s):
    """逃頂雷達（波段相對高點）— 每日 Flex 固定區塊。與 dashboard C5-A / BTC_WATCH 同源。
    無 escape_signals（compute 失敗）時回 None。"""
    sig = s.get("escape_signals")
    if not sig:
        return None
    score = s.get("escape_score", 0) or 0
    level = s.get("escape_level", "")
    color = _escape_color(score)
    left_flex = max(1, min(99, int(score)))

    names = {"derivatives": "① 合約過熱", "technical": "② 技術衰竭",
             "onchain": "③ 鏈上派發", "sentiment": "④ 情緒過熱", "macro": "⑤ 總經逆風"}
    rows = []
    for k, nm in names.items():
        v = sig.get(k, {})
        sc, mx = v.get("score", 0), v.get("max", 0)
        tag = "（未擬合）" if k == "onchain" else ""
        rows.append({
            "type": "box", "layout": "horizontal", "margin": "xs", "contents": [
                {"type": "text", "text": nm + tag, "color": "#555555", "size": "xs", "flex": 6},
                {"type": "text", "text": f"{sc}/{mx}", "color": color if sc > 0 else "#AAAAAA",
                 "size": "xs", "weight": "bold", "align": "end", "flex": 4},
            ],
        })

    return {
        "type": "box", "layout": "vertical", "margin": "lg",
        "backgroundColor": "#FFF4F0", "cornerRadius": "8px", "paddingAll": "md",
        "contents": [
            {"type": "text", "text": "🚨 逃頂雷達（波段相對高點）", "weight": "bold",
             "color": "#2C3E50", "size": "sm"},
            {"type": "box", "layout": "horizontal", "margin": "sm", "contents": [
                {"type": "box", "layout": "vertical", "flex": 7, "contents": [
                    {"type": "text", "text": level, "color": color, "weight": "bold", "size": "md", "wrap": True},
                ]},
                {"type": "box", "layout": "vertical", "flex": 3, "alignItems": "flex-end", "contents": [
                    {"type": "text", "text": f"{score}/100", "color": color, "size": "xl", "weight": "bold"},
                ]},
            ]},
            {"type": "box", "layout": "horizontal", "margin": "sm", "height": "6px", "contents": [
                {"type": "box", "layout": "vertical", "flex": left_flex, "backgroundColor": color, "contents": []},
                {"type": "box", "layout": "vertical", "flex": 100 - left_flex, "backgroundColor": "#E0E0E0", "contents": []},
            ]},
            *rows,
            {"type": "text", "text": f"≥{ESCAPE_ALERT_THRESHOLD} 觸發逃頂警報｜風險量表非精準擇時，OI/BTC.D 歷史累積中",
             "color": "#AAAAAA", "size": "xxs", "margin": "sm", "wrap": True},
        ],
    }


def _low_color(score: int) -> str:
    """抄底分數色（高分=低估=綠；低分=無底部訊號=紅），級距同 core relative_low_meta。"""
    from core.relative_low import LOW_LEVEL_COOL, LOW_LEVEL_NEUTRAL, LOW_LEVEL_VALUE
    if score >= LOW_LEVEL_VALUE: return "#27AE60"
    if score >= LOW_LEVEL_COOL: return "#F39C12"
    if score >= LOW_LEVEL_NEUTRAL: return "#888888"
    return "#C0392B"


_ESCAPE_DIM_NAMES = {"derivatives": "合約過熱", "technical": "技術衰竭", "onchain": "鏈上派發",
                     "sentiment": "情緒過熱", "macro": "總經逆風"}
_LOW_DIM_NAMES = {"cycle": "長週期深跌", "derivatives": "合約超冷", "technical": "技術回穩",
                  "sentiment": "情緒恐慌", "onchain": "鏈上吸籌"}


def _dominant_dim(signals, names) -> str:
    """|score|/max 比例最高的維度顯示名（資料不足回 —）。
    逃頂/抄底各維分數皆 ≥0，取絕對值不影響；趨勢分數有號，取 |score| 找主導維度。"""
    best, best_r = "—", 0.0
    for k, nm in names.items():
        v = (signals or {}).get(k, {})
        mx = v.get("max", 0)
        if mx:
            r = abs(v.get("score", 0)) / mx
            if r > best_r:
                best_r, best = r, nm
    return best


_TREND_DIM_NAMES = {"ma_structure": "均線結構", "macd": "MACD動能",
                    "slope": "斜率動能", "adx": "ADX確信"}


def _build_trend_strip(s):
    """🧭 趨勢方向橫幅（波段雷達第三軸）：等級 + 有號分數 + 置中方向條（左空右多）。
    與 dashboard、BTC_WATCH 同源 core/trend_direction。無 trend_signals 時回 None。"""
    sig = s.get("trend_signals")
    if not sig:
        return None
    net = int(s.get("trend_score", 0) or 0)
    color = s.get("trend_color") or "#9E9E9E"
    mag = max(1, min(99, abs(net)))
    gray = {"type": "box", "layout": "vertical", "flex": 100, "backgroundColor": "#E0E0E0", "contents": []}
    fill = {"type": "box", "layout": "vertical", "flex": mag, "backgroundColor": color, "contents": []}
    rest = {"type": "box", "layout": "vertical", "flex": 100 - mag, "backgroundColor": "#E0E0E0", "contents": []}
    if net >= 0:
        half_l, half_r = [dict(gray)], [fill, rest]
    else:
        half_l, half_r = [rest, fill], [dict(gray)]
    return {
        "type": "box", "layout": "vertical", "margin": "sm", "contents": [
            {"type": "box", "layout": "horizontal", "contents": [
                {"type": "text", "text": "🧭 趨勢", "size": "xxs", "color": "#888888", "flex": 2},
                {"type": "text", "text": f"{s.get('trend_level', '')} {net:+d}",
                 "size": "xxs", "weight": "bold", "color": color, "flex": 6, "align": "end"},
            ]},
            {"type": "box", "layout": "horizontal", "margin": "sm", "height": "6px", "spacing": "xs", "contents": [
                {"type": "box", "layout": "horizontal", "flex": 1, "contents": half_l},
                {"type": "box", "layout": "horizontal", "flex": 1, "contents": half_r},
            ]},
            {"type": "text", "text": f"主導：{_dominant_dim(sig, _TREND_DIM_NAMES)}｜{s.get('trend_action', '')}",
             "color": "#888888", "size": "xxs", "margin": "sm", "wrap": True},
        ],
    }


def _swing_side(title, score, level, light_color, dom, delta=None):
    """波段雷達單側（逃頂或抄底）：標題 + 分數（含昨日 Δ）+ 等級 + 分數條 + 主導維度。"""
    bar = max(1, min(99, int(score)))
    score_text = f"{score}/100"
    if delta is not None:
        arrow = "↑" if delta > 0 else ("↓" if delta < 0 else "→")
        score_text += f"（{arrow}{delta:+d}）"
    return {
        "type": "box", "layout": "vertical", "flex": 1, "contents": [
            {"type": "text", "text": title, "weight": "bold", "color": light_color, "size": "sm"},
            {"type": "text", "text": score_text, "color": light_color, "size": "xl", "weight": "bold"},
            {"type": "text", "text": level, "color": light_color, "size": "xxs", "wrap": True},
            {"type": "box", "layout": "horizontal", "margin": "sm", "height": "6px", "contents": [
                {"type": "box", "layout": "vertical", "flex": bar, "backgroundColor": light_color, "contents": []},
                {"type": "box", "layout": "vertical", "flex": 100 - bar, "backgroundColor": "#E0E0E0", "contents": []},
            ]},
            {"type": "text", "text": f"主導：{dom}", "color": "#888888", "size": "xxs", "margin": "sm", "wrap": True},
        ],
    }


def _build_swing_radar_box(s):
    """📍 波段雷達 — 逃頂／抄底左右並排雙計分。與 dashboard 波段雷達同源。無任一 signals 時回 None。"""
    esig = s.get("escape_signals")
    lsig = s.get("low_signals")
    if not esig and not lsig:
        return None
    e_score = s.get("escape_score", 0) or 0
    l_score = s.get("low_score", 0) or 0
    left = _swing_side("🚨 逃頂", e_score, s.get("escape_level", ""),
                       _escape_color(e_score), _dominant_dim(esig, _ESCAPE_DIM_NAMES),
                       delta=s.get("escape_delta"))
    right = _swing_side("🟢 抄底", l_score, s.get("low_level", ""),
                        _low_color(l_score), _dominant_dim(lsig, _LOW_DIM_NAMES),
                        delta=s.get("low_delta"))
    contents = [
        {"type": "text", "text": "📍 波段雷達", "weight": "bold", "color": "#2C3E50", "size": "sm"},
    ]
    trend_strip = _build_trend_strip(s)
    if trend_strip:
        contents.append(trend_strip)
        contents.append({"type": "separator", "margin": "sm"})
    contents.append(
        {"type": "box", "layout": "horizontal", "margin": "sm", "spacing": "md", "contents": [left, right]})
    # 三軸合成行動建議（與 dashboard 同源 core/action_ensemble；無資料時隱藏）
    if s.get("composite_action"):
        contents.append({
            "type": "text",
            "text": f"{s.get('composite_emoji', '🎯')} 今日行動：{s['composite_action']}"
                    f"｜{s.get('composite_pos', '')}",
            "color": _light(s.get("composite_color") or "#2C3E50"),
            "size": "xs", "weight": "bold", "margin": "sm", "wrap": True,
        })
        if s.get("composite_note"):
            contents.append({
                "type": "text", "text": s["composite_note"],
                "color": "#999999", "size": "xxs", "margin": "xs", "wrap": True,
            })
    contents.append(
        {"type": "text", "text": f"逃頂 ≥{ESCAPE_ALERT_THRESHOLD} 觸發警報 · 風險量表非精準擇時 · 倉位未擬合僅供參考",
         "color": "#AAAAAA", "size": "xxs", "margin": "sm", "wrap": True})
    return {
        "type": "box", "layout": "vertical", "margin": "lg",
        "backgroundColor": "#F8F9FA", "cornerRadius": "8px", "paddingAll": "md",
        "contents": contents,
    }


def _build_risk_box(s):
    """🎯 風控停損參考（ATR 停損＋支撐壓力）— 同源 core/risk，與 watcher 一致。
    緊接在「今日行動」之後：行動建議講方向，這裡講萬一做了要怎麼設風控。
    每行一個概念（比照 `_build_floor_support_box` 的列表式排版，避免長句擠在窄欄位被截斷）。
    無 atr_risk 資料（ATR 欄缺/資料不足）時回 None。"""
    r = s.get("atr_risk")
    if not r:
        return None
    items = [
        ("停損（做多）", f"↓${r['stop_long']:,.0f}", None),
        ("停損（做空）", f"↑${r['stop_short']:,.0f}", None),
        ("支撐", f"${r['support']:,.0f}", f"{r['support_pct']:+.1f}%"),
        ("壓力", f"${r['resistance']:,.0f}", f"{r['resistance_pct']:+.1f}%"),
    ]
    rows = []
    for label, val, pct in items:
        contents = [
            {"type": "text", "text": label, "color": "#555555", "size": "xs", "flex": 4, "wrap": True},
            {"type": "text", "text": val, "color": "#2C3E50", "size": "xs", "weight": "bold",
             "align": "end", "flex": 3},
        ]
        if pct:
            contents.append({"type": "text", "text": pct, "color": "#2C3E50", "size": "xs",
                             "align": "end", "flex": 2})
        rows.append({"type": "box", "layout": "horizontal", "margin": "xs", "contents": contents})

    caption = f"ATR(14) ${r['atr']:,.0f}（近期日均波動 {r['atr_pct']:.1f}%）"
    if r.get("reward_risk") is not None:
        caption += f"｜上檔風報 1:{r['reward_risk']:.1f}"

    return {
        "type": "box", "layout": "vertical", "margin": "lg",
        "backgroundColor": "#FFF9E6", "cornerRadius": "8px", "paddingAll": "md",
        "contents": [
            {"type": "text", "text": "🎯 風控停損參考", "color": "#2C3E50", "size": "sm", "weight": "bold"},
            *rows,
            {"type": "text", "text": caption, "color": "#888888", "size": "xxs",
             "margin": "sm", "wrap": True},
            {"type": "text", "text": "停損用 ATR 抓正常波動幅度，非精準點位；僅供參考",
             "color": "#AAAAAA", "size": "xxs", "margin": "xs", "wrap": True},
        ],
    }


def _build_advice_box(label, text, color, note=None):
    """黃底建議 box（每日 Flex「策略建議」與逃頂警報「操作建議」共用）。
    note（選填）：三軸合成的信心註記（core/action_ensemble.CRYPTO_ACTION_NOTES），不傳則不顯示。"""
    contents = [
        {"type": "text", "text": label, "color": "#888888", "size": "xxs", "weight": "bold"},
        {"type": "text", "text": text, "color": color,
         "size": "sm", "weight": "bold", "wrap": True, "margin": "xs"},
    ]
    if note:
        contents.append({"type": "text", "text": note, "color": "#999999",
                          "size": "xxs", "wrap": True, "margin": "xs"})
    return {
        "type": "box", "layout": "vertical", "margin": "lg",
        "backgroundColor": "#FFF9E6", "paddingAll": "md", "cornerRadius": "8px",
        "contents": contents,
    }


# 逃頂警報分級樣式：等級名 → (header 標題, header 底色)。等級門檻見 config.ESCAPE_ALERT_TIERS。
_ESCAPE_TIER_STYLE = {
    "危急": ("🔥 BTC 逃頂危急", "#7B241C"),
    "警報": ("🚨 BTC 逃頂警報", "#C0392B"),
    "預警": ("⚠️ BTC 逃頂預警", "#E67E22"),
}


def escape_alert_tier(score):
    """逃頂警報分級：回傳 (tier_rank, tier_name)；未達最低門檻回 (0, None)。
    rank = 該級下限分數，數字越大越嚴重，供「升級才再推」比較用。"""
    for floor, name in ESCAPE_ALERT_TIERS:
        if score >= floor:
            return floor, name
    return 0, None


def build_escape_alert_flex(s):
    """≥ 門檻時的獨立逃頂警報，用與每日 Flex 同一個 _build_escape_box，header 依分級配色。
    回傳完整 flex message；無 escape_signals 時回 None。"""
    box = _build_escape_box(s)
    if box is None:
        return None
    date_str = datetime.now().strftime('%Y-%m-%d %H:%M')
    score = s.get("escape_score", 0) or 0
    _, tier_name = escape_alert_tier(score)
    title, header_color = _ESCAPE_TIER_STYLE.get(tier_name, _ESCAPE_TIER_STYLE["警報"])

    body_contents = [
        {"type": "text", "text": f"💰 BTC {s.get('price', '')}", "weight": "bold",
         "size": "lg", "color": "#E74C3C"},
    ]
    prev = s.get("escape_prev_score")
    if prev is not None:
        delta = score - prev
        body_contents.append({
            "type": "text", "text": f"較上次警報 {delta:+d} 分（{prev} → {score}）",
            "color": "#888888", "size": "xs", "margin": "sm",
        })
    body_contents.append(box)
    if s.get("escape_action"):
        body_contents.append(_build_advice_box("💡 操作建議", s["escape_action"], header_color))

    bubble = {
        "type": "bubble", "size": "giga",
        "header": {
            "type": "box", "layout": "vertical", "backgroundColor": header_color,
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": title, "weight": "bold",
                 "color": "#FFFFFF", "size": "xl"},
                {"type": "text", "text": f"更新時間: {date_str}", "color": "#FFFFFF",
                 "size": "xs", "margin": "sm"},
            ],
        },
        "body": {
            "type": "box", "layout": "vertical", "backgroundColor": "#FFFFFF",
            "spacing": "sm", "contents": body_contents,
        },
    }
    return {"type": "flex", "altText": f"{title} {score}/100", "contents": bubble}


def build_action_alert_flex(data, prev_label=None):
    """三軸合成行動翻轉的獨立 LINE Flex bubble（header 用 composite_color 配色）。
    與 build_escape_alert_flex 同層，集中所有 Flex 於本模組（單一真實來源）。"""
    color = data.get("composite_color", "#555555")
    action = data.get("composite_action", "")
    pos = data.get("composite_pos", "")
    body = [
        {"type": "text", "text": f"{prev_label or '—'}  →  {action}",
         "weight": "bold", "size": "md", "wrap": True, "color": color},
    ]
    if data.get("composite_detail"):       # LINE 拒收空字串 text，整張卡會送不出去
        body.append({"type": "text", "text": data["composite_detail"],
                     "size": "sm", "color": "#555555", "wrap": True, "margin": "sm"})
    if pos:
        body.append({"type": "text", "text": pos, "size": "xs", "color": "#999999", "margin": "sm"})
    if data.get("composite_note"):
        body.append({"type": "text", "text": data["composite_note"], "size": "xxs",
                     "color": "#999999", "wrap": True, "margin": "xs"})
    body.append({"type": "separator", "margin": "md"})
    body.append({"type": "text",
                 "text": f"趨勢 {data.get('trend_score')}｜逃頂 {data.get('escape_score')}｜抄底 {data.get('low_score')}",
                 "size": "xs", "color": "#888888", "wrap": True, "margin": "md"})
    bubble = {
        "type": "bubble",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": color,
                   "contents": [{"type": "text", "text": f"{data.get('composite_emoji', '')} 操作訊號翻轉",
                                 "color": "#ffffff", "weight": "bold", "size": "lg"}]},
        "body": {"type": "box", "layout": "vertical", "spacing": "none", "contents": body},
    }
    return {"type": "flex", "altText": f"操作訊號翻轉：{prev_label or '—'} → {action}", "contents": bubble}


def _weekly_stat_box(title, hi, lo, cur, cur_color, hi_is_good):
    """週報單一分數區塊：週高/週低/現值三格橫排。
    hi_is_good=True（抄底，高=低估=機會）週高綠；False（逃頂，高=過熱=風險）週高紅。"""
    def cell(lbl, val, color):
        return {"type": "box", "layout": "vertical", "flex": 1, "contents": [
            {"type": "text", "text": lbl, "color": "#888888", "size": "xxs", "align": "center"},
            {"type": "text", "text": f"{val:.0f}", "color": color, "size": "lg",
             "weight": "bold", "align": "center"},
        ]}
    hi_color = "#27AE60" if hi_is_good else "#C0392B"
    return {
        "type": "box", "layout": "vertical", "margin": "md", "backgroundColor": "#F8F9FA",
        "cornerRadius": "8px", "paddingAll": "md", "contents": [
            {"type": "text", "text": title, "weight": "bold", "color": "#2C3E50", "size": "sm"},
            {"type": "box", "layout": "horizontal", "margin": "sm", "contents": [
                cell("週高", hi, hi_color), cell("週低", lo, "#888888"),
                cell("現值", cur, cur_color),
            ]},
        ],
    }


def build_weekly_flex(data, esc, low, today):
    """
    週日傍晚週報 Flex（giga 單 bubble）。內容＝本週價格區間 + 逃頂/抄底分週高低 + 趨勢 + 行動。
    esc / low：本週逃頂 / 抄底分數序列（list，最後一筆為現值）；可為空。
    資料完全不足（無價格且無任何分數）時回 None → 呼叫端退回文字版。
    """
    has_price = data.get("week_change_pct") is not None
    if not has_price and not esc and not low:
        return None

    header_color = "#2C3E50"
    body = []

    if has_price:
        chg = data["week_change_pct"]
        arrow = "📈" if chg >= 0 else "📉"
        chg_color = "#27AE60" if chg >= 0 else "#E74C3C"
        body.append({"type": "box", "layout": "vertical", "contents": [
            {"type": "box", "layout": "horizontal", "contents": [
                {"type": "text", "text": f"{arrow} 本週 {chg:+.1f}%", "color": chg_color,
                 "size": "xl", "weight": "bold", "flex": 0},
                {"type": "text", "text": f"現價 {data.get('price', '—')}", "color": "#2C3E50",
                 "size": "sm", "align": "end", "gravity": "bottom"},
            ]},
            {"type": "text", "text": f"週高 ${data['week_high']:,.0f}　週低 ${data['week_low']:,.0f}",
             "color": "#888888", "size": "xs", "margin": "xs"},
        ]})

    if esc:
        body.append(_weekly_stat_box("🚨 逃頂分（週）", max(esc), min(esc), esc[-1],
                                     _escape_color(int(esc[-1])), hi_is_good=False))
    if low:
        body.append(_weekly_stat_box("🟢 抄底分（週）", max(low), min(low), low[-1],
                                     _low_color(int(low[-1])), hi_is_good=True))
    if data.get("trend_level"):
        body.append({"type": "text", "text": f"🧭 趨勢：{data['trend_level']}",
                     "color": "#2C3E50", "size": "sm", "margin": "md", "wrap": True})
    if data.get("composite_action"):
        body.append(_build_advice_box(
            "🎯 本週行動",
            f"{data['composite_action']}｜{data.get('composite_pos', '')}", header_color,
            note=data.get("composite_note")))

    bubble = {
        "type": "bubble", "size": "giga",
        "header": {
            "type": "box", "layout": "vertical", "backgroundColor": header_color,
            "paddingAll": "16px", "contents": [
                {"type": "text", "text": "📒 BTC 週報", "weight": "bold",
                 "color": "#FFFFFF", "size": "xl"},
                {"type": "text", "text": today, "color": "#FFFFFF", "size": "xs", "margin": "sm"},
            ],
        },
        "body": {
            "type": "box", "layout": "vertical", "backgroundColor": "#FFFFFF",
            "spacing": "sm", "contents": body,
        },
    }
    msg = {"type": "flex", "altText": f"📒 BTC 週報 {today}", "contents": bubble}
    if _payload_size_bytes(msg) > _FLEX_SOFT_LIMIT_BYTES:
        logger.warning("[weekly_flex] payload 超軟上限（週報無新聞區塊可砍），仍送出")
    return msg


def _build_forecast_box(s):
    ftype = s.get("forecast_type")

    # ── observe 分支（2026-09-02 補；四季論 v2 專屬型別）─────────────────────
    # v2 的 autumn×mid 等格輸出 forecast_type="observe"＝「轉折觀察期，不出目標價」，
    # target_low/median/high 皆為 None。
    #
    # ⚠️ 這裡原本是**二元判斷**（`is_bear = ... == "bear_bottom"`，其餘全走 else），
    # observe 會掉進 else 而渲染成「🚀 牛市最高價預測」，配上 daily_line_notify
    # 已把 None 轉成 0 的 target → 實際會推出「🚀 牛市最高價預測 $0 / $0 / $0」。
    # 不是崩潰，是**看起來很確定的錯訊息**，而且方向完全相反。
    # 2026-07-06 的消費端盤點只補了「不崩潰」（None→0），沒補「不誤導」，
    # 2026-09-02 切換前複查才抓到（`歷程\20260902findings_四季論v2象限擴充與回放.md`）。
    if ftype == "observe":
        note = s.get("forecast_note") or "市場方向未確認，兩側條件成立前不輸出目標價"
        return {
            "type": "box", "layout": "vertical", "margin": "lg",
            "backgroundColor": "#F5F5F5", "cornerRadius": "8px", "paddingAll": "md",
            "contents": [
                {"type": "text", "text": "🔭 轉折觀察期（不出目標價）",
                 "color": "#7F8C8D", "size": "sm", "weight": "bold"},
                {"type": "text", "text": note,
                 "color": "#888888", "size": "xxs", "margin": "sm", "wrap": True},
                {"type": "text",
                 "text": "四季論在此狀態下刻意不給價位——寧可不預測，也不出錯錨的數字。",
                 "color": "#888888", "size": "xxs", "margin": "xs", "wrap": True},
            ],
        }

    is_bear = ftype == "bear_bottom"
    title = "❄️ 熊市最低價預測" if is_bear else "🚀 牛市最高價預測"
    accent_color = "#2980B9" if is_bear else "#E67E22"
    bg = "#FFF8F0" if is_bear else "#F0FFF4"

    contents = [
        {"type": "text", "text": title, "color": accent_color, "size": "sm", "weight": "bold"},
        {"type": "box", "layout": "horizontal", "margin": "sm", "contents": [
            {"type": "box", "layout": "vertical", "contents": [
                {"type": "text", "text": s["label_low"], "color": "#666666", "size": "xxs", "align": "center"},
                {"type": "text", "text": f'${s["target_low"]:,.0f}', "color": "#2C3E50", "size": "xs", "align": "center"},
            ]},
            {"type": "box", "layout": "vertical", "contents": [
                {"type": "text", "text": "中位數", "color": accent_color, "size": "xxs", "align": "center"},
                {"type": "text", "text": f'${s["target_median"]:,.0f}', "color": accent_color, "size": "md", "weight": "bold", "align": "center"},
            ]},
            {"type": "box", "layout": "vertical", "contents": [
                {"type": "text", "text": s["label_high"], "color": "#666666", "size": "xxs", "align": "center"},
                {"type": "text", "text": f'${s["target_high"]:,.0f}', "color": "#2C3E50", "size": "xs", "align": "center"},
            ]},
        ]},
    ]

    if is_bear:
        ath_ref_str = f"${s['forecast_ath_ref']:,.0f}" if s.get("forecast_ath_ref") else "本輪 ATH"
        method_text = f"算法：歷史三輪「熊底/ATH」比值（13.1% / 15.7% / 22.5%）取四分位數，乘以參考 ATH {ath_ref_str}"
    else:
        method_text = "算法：歷史三輪「ATH/減半價」倍數取四分位數（含週期遞減），乘以本輪減半收盤價"
    contents.append({"type": "text", "text": method_text,
                     "color": "#888888", "size": "xxs", "margin": "sm", "wrap": True})

    if s.get("forecast_estimated_date") and s["forecast_estimated_date"] != "N/A":
        when_label = "預估底部時間" if is_bear else "預估高點時間"
        days_med = _SEASON_STATS["bottom_days_median"] if is_bear else _SEASON_STATS["peak_days_median"]
        contents.append({"type": "text",
                         "text": f"⏳ {when_label}：約 {s['forecast_estimated_date']}（歷史中位數減半後 {days_med} 天）",
                         "color": "#888888", "size": "xxs", "margin": "xs", "wrap": True})

    return {
        "type": "box", "layout": "vertical", "margin": "lg",
        "backgroundColor": bg,
        "cornerRadius": "8px",
        "paddingAll": "md",
        "contents": contents,
    }

def _build_score_box(s, left_flex):
    return {
        "type": "box", "layout": "vertical", "margin": "md",
        "backgroundColor": "#F8F9FA", "cornerRadius": "8px", "paddingAll": "md",
        "contents": [
            {"type": "text", "text": "🧭 長週期多空評分", "weight": "bold",
             "color": "#2C3E50", "size": "sm"},
            {"type": "box", "layout": "horizontal", "margin": "sm", "contents": [
                {"type": "box", "layout": "vertical", "flex": 7, "contents": [
                    {"type": "text", "text": s["cycle_name"], "color": s["cycle_color"],
                     "weight": "bold", "size": "md"},
                    *([{"type": "text", "text": s["cycle_advice"], "color": "#666666",
                        "size": "xs", "wrap": True}] if s["cycle_advice"] else []),      # 空字串 LINE 會整張退件
                ]},
                {"type": "box", "layout": "vertical", "flex": 3, "alignItems": "flex-end", "contents": [
                    {"type": "text", "text": f"{s['cycle_score']:+d}", "color": s["cycle_color"],
                     "size": "xxl", "weight": "bold"},
                ]},
            ]},
            {"type": "box", "layout": "horizontal", "margin": "md", "height": "8px", "contents": [
                {"type": "box", "layout": "vertical", "flex": left_flex,
                 "backgroundColor": s["cycle_color"], "contents": []},
                {"type": "box", "layout": "vertical", "flex": 100 - left_flex,
                 "backgroundColor": "#E0E0E0", "contents": []},
            ]},
        ],
    }

def _build_news_box(s):
    """加密新聞輿情區塊：整體情緒燈號 + 數則重大新聞中文標題。
    無新聞資料（無金鑰/抓取失敗）時回 None，整個區塊省略，不影響其餘推播。
    """
    mood = s.get("news_mood")
    items = s.get("news_items") or []
    if not mood and not items:
        return None

    contents = [
        {"type": "text", "text": "📰 加密新聞輿情", "weight": "bold",
         "color": "#2C3E50", "size": "sm"},
    ]
    if mood:
        contents.append({"type": "text", "text": mood, "color": "#555555",
                         "size": "xs", "margin": "xs", "wrap": True})
    for it in items:
        contents.append({"type": "text",
                         "text": f"{it.get('emoji', '•')} {it.get('title', '')}",
                         "color": "#666666", "size": "xxs", "margin": "xs", "wrap": True})

    return {
        "type": "box", "layout": "vertical", "margin": "lg",
        "backgroundColor": "#F5F0FF", "cornerRadius": "8px", "paddingAll": "md",
        "contents": contents,
    }


_KIND_COLOR = {
    "season":  "#E74C3C",   # 四季論趨勢底 / 模型（紅）
    "floor":   "#2980B9",   # 硬地板（藍）
    "anchor":  "#F1C40F",   # 錨點（黃）
    "warning": "#E67E22",   # 警示線（橙）
}


def _build_bottom_eval_box(s):
    """最低價綜合評估 — 單一 block，整合四季論趨勢底 + 4 floor + on-chain 錨 + 技術錨。
    資料源 core/bottom_floors（與 dashboard 同源）。無 bottom_eval 時回 None。"""
    be = s.get("bottom_eval")
    if not be or not be.get("estimates"):
        return None
    cp = be.get("current_price") or s.get("current_price") or 0

    header = [
        {"type": "text", "text": "📉 最低價綜合評估", "color": "#2C3E50", "size": "sm", "weight": "bold"},
    ]
    if be.get("final_low"):
        header.append({
            "type": "box", "layout": "horizontal", "margin": "sm", "contents": [
                {"type": "text", "text": "最終最低價估計", "color": "#555555", "size": "xs", "flex": 5},
                {"type": "text", "text": f"${be['final_low']:,.0f}", "color": "#C0392B",
                 "size": "md", "weight": "bold", "align": "end", "flex": 5},
            ],
        })
        basis = be.get("final_low_basis") or ""
        ens = be.get("ensemble_low")
        # C-R3：LINE 文案也帶悲觀~樂觀區間（外插 n=3，點估不可單獨消費）
        fld, fls = be.get("final_low_deep"), be.get("final_low_shallow")
        rng = f"區間 ${fld:,.0f}~${fls:,.0f}｜" if (fld and fls) else ""
        sub = f"{rng}依據 {basis}" + (f"｜多錨中位數 ${ens:,.0f}" if ens else "")
        header.append({"type": "text", "text": sub, "color": "#888888", "size": "xxs", "margin": "xs", "wrap": True})
        # PREREG 事前保險絲第二條（2026-12-01）：亮＝防守決策卡一律走「不防守」
        from core.bottom_floors import fuse2_text
        f2 = be.get("prereg_fuse2")   # 缺值也印一行「無法判定」，不靜默（finance-calc-reviewer 2026-12-01）
        header.append({"type": "text", "text": fuse2_text(f2),
                       # 紅＝亮、灰＝未亮、橘＝無法判定（不可看起來像沒亮）
                       "color": ("#E67E22" if (not f2 or f2["lit"] is None)
                                 else "#C0392B" if f2["lit"] else "#888888"),
                       "size": "xxs", "margin": "xs", "wrap": True})

        # ── P-2（2026-09-02 拍板 B 案）：observe 時標注四季論處於觀察期 ──────
        # `compute_all_bottom_estimates()` 直接呼叫 `project_bear_bottom()`，
        # **繞過 forecast_price 的象限判定**（season_engine 只影響它選哪個 ATH 當錨）。
        # 所以四季論 v2 判 observe（不出目標價）時，這裡的 final_low 仍會照印，
        # 同一張卡上會同時出現「不出目標價」與一個具體價位——語意打架。
        #
        # 拍板 B：**模型層照算**（那是原始估計，本來就該算），
        # **只在呈現層標明它現在的可信度**。選 B 不選 A 的理由：
        # A 會讓 `final_low = max(四季論, 礦工電費)` 退化成只剩電費地板、
        # `ensemble_low` 也少一個錨——為了語意一致而砍掉真實資訊，代價太大。
        if s.get("forecast_type") == "observe" and "四季論" in basis:
            header.append({
                "type": "text",
                "text": "⚠️ 四季論目前處於「轉折觀察期」，本估計僅供參考——"
                        "模型自己不出目標價時，這個依據它算出來的價位不應單獨當決策依據。",
                "color": "#C0392B", "size": "xxs", "margin": "xs", "wrap": True,
            })

    # LINE 版精簡：只取代表性幾項 = 最高估計 + 3 硬地板 + 最低估計（去重後依價排序）
    # 完整 10 項在 dashboard D2.5 顯示。
    ests = be["estimates"]
    non_warn = [e for e in ests if e["kind"] != "warning"]
    floors   = [e for e in ests if e["kind"] == "floor"]            # 3 硬地板
    season_e = next((e for e in ests if e["kind"] == "season"), None)  # 四季論趨勢底
    pick = {}
    if non_warn:
        hi = max(non_warn, key=lambda x: x["value"])               # 最高估計
        lo = min(non_warn, key=lambda x: x["value"])               # 最低估計
        picks = [hi, *floors, lo]
        if season_e:
            picks.append(season_e)                                 # 永遠含四季論趨勢底
        for e in picks:
            pick[e["key"]] = e

    rows = []
    for e in sorted(pick.values(), key=lambda x: -x["value"]):
        v = e["value"]
        buf = (cp - v) / v * 100 if v else 0
        bcolor = "#27AE60" if buf >= 0 else "#E74C3C"
        rows.append({
            "type": "box", "layout": "horizontal", "margin": "xs", "contents": [
                {"type": "text", "text": e["label"], "color": _KIND_COLOR.get(e["kind"], "#555555"),
                 "size": "xxs", "flex": 5},
                {"type": "text", "text": f"${v:,.0f}", "color": "#2C3E50", "size": "xxs",
                 "weight": "bold", "align": "end", "flex": 4},
                {"type": "text", "text": f"{'+' if buf >= 0 else ''}{buf:.0f}%", "color": bcolor,
                 "size": "xxs", "align": "end", "flex": 3},
            ],
        })

    footer = {"type": "text",
              "text": "藍=硬地板　紅=四季論趨勢底　黃=鏈上/技術錨　右欄=現價距該價（完整 10 項見 App）",
              "color": "#AAAAAA", "size": "xxs", "margin": "sm", "wrap": True}

    return {
        "type": "box", "layout": "vertical", "margin": "lg",
        "backgroundColor": "#F0F4FF", "cornerRadius": "8px", "paddingAll": "md",
        "contents": header + rows + [footer],
    }


def _season_cell(label, value, dist, dist_color, accent):
    return {"type": "box", "layout": "vertical", "flex": 1, "contents": [
        {"type": "text", "text": label, "color": "#888888", "size": "xxs", "align": "center"},
        {"type": "text", "text": f"${value:,.0f}", "color": accent, "size": "md", "weight": "bold", "align": "center"},
        {"type": "text", "text": dist, "color": dist_color, "size": "xxs", "align": "center"},
    ]}


def _build_season_radar_box(s):
    """🗓️ 四季雷達 — 季節 + 週期頂底並排 + 通道條 + 頂錨依據 + 牛頂/熊底分 + 定位句。
    整合舊「季節徽章」，頂用 top_estimates 中位、底用 bottom_eval.final_low。無 season_zh 時回 None。"""
    if s.get("season_zh", "N/A") == "N/A":
        return None
    cp = s.get("current_price", 0) or 0
    tops = s.get("top_estimates") or []
    be = s.get("bottom_eval") or {}
    ct = s.get("cycle_top") or {}
    top_vals = sorted(t["value"] for t in tops)
    top_repr = top_vals[len(top_vals) // 2] if top_vals else None
    bottom_repr = be.get("final_low")

    contents = [
        {"type": "text", "text": "🗓️ 四季雷達", "weight": "bold", "color": "#2C3E50", "size": "sm"},
    ]

    cells = []
    if top_repr and cp:
        d = (top_repr / cp - 1) * 100
        cells.append(_season_cell("週期頂（中位錨）", top_repr, f"距頂 +{d:.0f}%", "#27AE60", "#E74C3C"))
    if bottom_repr and cp:
        d = (cp / bottom_repr - 1) * 100
        dc = "#27AE60" if d >= 0 else "#E74C3C"
        cells.append(_season_cell("四季論底", bottom_repr, f"距底 {'+' if d>=0 else ''}{d:.0f}%", dc, "#2980B9"))
    if cells:
        contents.append({"type": "box", "layout": "horizontal", "margin": "md", "spacing": "md", "contents": cells})

    if top_repr and bottom_repr and cp and top_repr > bottom_repr:
        pos = max(1, min(99, int((cp - bottom_repr) / (top_repr - bottom_repr) * 100)))
        contents.append({"type": "text", "text": f"現價 ${cp:,.0f}（通道 {pos}% 位置）",
                         "color": "#888888", "size": "xxs", "margin": "md"})
        contents.append({"type": "box", "layout": "horizontal", "margin": "xs", "height": "8px", "contents": [
            {"type": "box", "layout": "vertical", "flex": pos, "backgroundColor": "#2980B9", "contents": []},
            {"type": "box", "layout": "vertical", "flex": 100 - pos, "backgroundColor": "#E74C3C", "contents": []},
        ]})
        contents.append({"type": "box", "layout": "horizontal", "contents": [
            {"type": "text", "text": "底", "color": "#2980B9", "size": "xxs"},
            {"type": "text", "text": "頂", "color": "#E74C3C", "size": "xxs", "align": "end"},
        ]})

    # 頂錨依據明細（頂部價格依據列出）
    if tops:
        anchor_txt = "｜".join(f"{t['label']} ${t['value']:,.0f}" for t in tops[:3])
        contents.append({"type": "text", "text": f"頂依據：{anchor_txt}",
                         "color": "#999999", "size": "xxs", "margin": "md", "wrap": True})

    bull = ct.get("bull_total", 0)
    bear = ct.get("bear_total", 0)
    eff = ct.get("effective_season")
    contents.append({"type": "text", "text": f"牛頂分 {bull}/100 ┃ 熊底分 {bear}/100",
                     "color": "#555555", "size": "xs", "margin": "md", "weight": "bold"})
    if eff == "autumn":
        pos_txt = "🍂 高點已過、底部未至 → 逐步減倉"
    elif bull >= 60:
        pos_txt = "🔥 接近整輪大頂 → 分批止盈"
    elif eff == "winter" or bear >= 50:
        pos_txt = "❄️ 築底階段 → 定期定額囤幣"
    elif eff == "spring":
        pos_txt = "🌱 復甦初期 → 分批建倉"
    else:
        pos_txt = "☀️ 主升/中段 → 持有設移動止盈"
    contents.append({"type": "text", "text": pos_txt, "color": "#666666", "size": "xxs", "margin": "xs", "wrap": True})

    return {
        "type": "box", "layout": "vertical", "margin": "md",
        "backgroundColor": "#FFF8F0", "cornerRadius": "8px", "paddingAll": "md",
        "contents": contents,
    }


def build_flex_message(s):
    date_str = datetime.now().strftime('%Y-%m-%d %H:%M')
    left_flex = max(1, min(99, int((s["cycle_score"] + 100) / 2)))

    body_contents = [
        {"type": "text", "text": f"💰 BTC {s['price']}", "weight": "bold",
         "size": "xxl", "color": "#27AE60"},
    ]

    # 0. 健康檢查：本機 OI 快照排程靜默失敗 / ETF 快取過舊，從卡片直接看到
    stale_days = s.get("snapshot_stale_days")
    if stale_days is not None and stale_days > 2:
        body_contents.append({
            "type": "text", "text": f"⚠️ OI 快照已 {stale_days} 天未更新（檢查本機排程）",
            "color": "#E74C3C", "size": "xs", "wrap": True, "margin": "sm",
        })
    etf_stale = s.get("etf_stale_days")
    # 最新交易日沒出齊時不採用（etf_flow），遇到連假後第二天會差到 5 天，屬正常
    if etf_stale is not None and etf_stale > 5:
        body_contents.append({
            "type": "text", "text": f"⚠️ ETF 流量資料為 {etf_stale} 天前（本機跑 collector 可刷新）",
            "color": "#E67E22", "size": "xs", "wrap": True, "margin": "sm",
        })

    if s.get("onchain_stale_text"):
        body_contents.append({
            "type": "text", "text": f"⚠️ 鏈上指標過舊：{s['onchain_stale_text']}，分數仍用舊值",
            "color": "#E67E22", "size": "xs", "wrap": True, "margin": "sm",
        })

    # 計分用的資費（日均與最新一筆）都抓不到：該項是 0 分，要講明是沒資料而不是不過熱
    fund_sub = ((s.get("escape_signals") or {}).get("derivatives") or {}).get("sub") or {}
    if "funding_ann" in fund_sub and fund_sub["funding_ann"] is None:
        body_contents.append({
            "type": "text", "text": "⚠️ 資金費率無資料，逃頂／抄底分未含這一項",
            "color": "#E67E22", "size": "xs", "wrap": True, "margin": "sm",
        })

    # 1. 季節徽章（冬季 — 深熊底部）
    season_box = _build_season_box(s)
    if season_box:
        body_contents.append(season_box)

    # 2. 長週期多空評分
    body_contents.append(_build_score_box(s, left_flex))

    # 3. 波段雷達（逃頂 + 抄底並排）
    swing_box = _build_swing_radar_box(s)
    if swing_box:
        body_contents.append(swing_box)

    # 3b. 風控框架（ATR 停損 + 支撐壓力風報比）— 緊接在今日行動之後
    risk_box = _build_risk_box(s)
    if risk_box:
        body_contents.append(risk_box)

    # 4. 四季雷達（季節 + 週期頂底 + 通道 + 頂錨依據 + 牛頂/熊底分）
    season_radar = _build_season_radar_box(s)
    if season_radar:
        body_contents.append(season_radar)

    # 5. 最低價綜合評估（底部完整明細，同源 core/bottom_floors）
    bottom_box = _build_bottom_eval_box(s)
    if bottom_box:
        body_contents.append(bottom_box)
    elif s.get("season_zh", "N/A") == "N/A":
        # 向後相容：無 bottom_eval（舊呼叫端）時退回原預測 + floor box
        body_contents.append(_build_forecast_box(s))
        floor_box = _build_floor_support_box(s)
        if floor_box:
            body_contents.append(floor_box)

    # 6. 加密新聞輿情
    news_box = _build_news_box(s)
    if news_box:
        body_contents.append(news_box)

    # 7. 策略建議
    body_contents.append(
        _build_advice_box("💡 策略建議", s["swing_advice"], _light(s["swing_advice_color"]))
    )

    flex_bubble = {
        "type": "bubble", "size": "giga",
        "header": {
            "type": "box", "layout": "vertical", "backgroundColor": "#E74C3C",
            "paddingAll": "16px",
            "contents": [
                {"type": "text", "text": "🦅 戰情室決策速報", "weight": "bold",
                 "color": "#FFFFFF", "size": "xl"},
                {"type": "text", "text": f"更新時間: {date_str}", "color": "#FFFFFF",
                 "size": "xs", "margin": "sm"},
            ],
        },
        "body": {
            "type": "box", "layout": "vertical", "backgroundColor": "#FFFFFF",
            "spacing": "sm",
            "contents": body_contents,
        },
    }
    msg = {"type": "flex", "altText": f"🦅 決策速報: BTC {s['price']}", "contents": flex_bubble}

    # 大小防線：超過軟上限先移除新聞區塊（資訊性最低、體積最大的區塊）
    size = _payload_size_bytes(msg)
    if size > _FLEX_SOFT_LIMIT_BYTES and news_box is not None:
        body_contents.remove(news_box)
        new_size = _payload_size_bytes(msg)
        logger.warning(f"[flex] payload {size}B 超過軟上限 {_FLEX_SOFT_LIMIT_BYTES}B，"
                       f"已移除新聞區塊 → {new_size}B")
        size = new_size
    if size > _FLEX_SOFT_LIMIT_BYTES:
        logger.warning(f"[flex] payload {size}B 仍超過軟上限（LINE 硬上限 50KB），推播可能失敗")
    else:
        logger.info(f"[flex] payload size = {size} bytes")
    return msg


_DEFENSE_RED = "#C0392B"


def _defense_stage_box(i, trig, action, add_btc, liq_after, note, hit):
    """防守階梯單階卡片：已觸發（現價 <= 觸發價）淡紅底＋🔴，未觸發灰底＋⚪。"""
    contents = [
        {"type": "box", "layout": "horizontal", "contents": [
            {"type": "text", "text": f"{'🔴' if hit else '⚪'} 第{i}階", "weight": "bold",
             "size": "sm", "color": _DEFENSE_RED if hit else "#555555", "flex": 0},
            {"type": "text", "text": f"${trig:,.0f}", "weight": "bold", "size": "sm",
             "align": "end", "color": _DEFENSE_RED if hit else "#555555"},
        ]},
        {"type": "text", "text": action, "size": "sm", "wrap": True, "color": "#2C3E50",
         "margin": "xs"},
        {"type": "text", "text": f"+{add_btc} BTC → 強平 ~${liq_after:,.0f}", "size": "sm",
         "weight": "bold", "color": "#2C3E50", "margin": "xs", "wrap": True},
    ]
    if note:
        contents.append({"type": "text", "text": f"⚠ {note}", "size": "xxs", "wrap": True,
                         "color": "#888888", "margin": "xs"})
    return {"type": "box", "layout": "vertical", "margin": "sm", "paddingAll": "md",
            "cornerRadius": "8px", "backgroundColor": "#FDEDEC" if hit else "#F8F9FA",
            "contents": contents}


def build_defense_flex(price, now_str=None, fuse_line=None, spot=None):
    """防守警報 LINE Flex（2026-11-13；取代純文字首響，文字版 build_defense_message 仍供 Telegram／測試）。

    數字一律由 config.DEFENSE_LADDER／ALERT_PRICE_LOW／DEFENSE_DECISION_CARD 動態組裝，
    本函式不寫死任何部位數字（公開 repo；真值在 config_private／DEFENSE_CONFIG_JSON secret）。
    防守設定改為函式內延遲載入：本模組被日常推播 import 時，不會因缺 secret 而 fail-loud。
    """
    from config import ALERT_PRICE_LOW, DEFENSE_LADDER, DEFENSE_DECISION_CARD
    now_str = now_str or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    n_hit = sum(1 for row in DEFENSE_LADDER if price <= row[0])

    body = [
        {"type": "box", "layout": "horizontal", "contents": [
            {"type": "text", "text": "現價", "size": "sm", "color": "#888888",
             "gravity": "bottom", "flex": 0},
            {"type": "text", "text": f"${price if spot is None else spot:,.0f}", "size": "xxl", "weight": "bold",
             "color": _DEFENSE_RED, "align": "end"},
        ]},
        {"type": "text", "text": f"已觸及 {n_hit}／{len(DEFENSE_LADDER)} 階", "size": "xs",
         "color": "#888888", "align": "end"},
    ]
    if spot is not None and spot != price:
        body.append({"type": "text", "text": f"上次檢查以來最低 ${price:,.0f}，以最低價判定", "size": "xs",
                     "color": _DEFENSE_RED, "align": "end", "wrap": True})
    if fuse_line:   # PREREG 保險絲②當場讀值（2026-12-01 使用者拍板 3A）：亮＝一律不注資，放最上面
        body.append({"type": "text", "text": fuse_line, "size": "sm", "weight": "bold", "wrap": True,
                     "color": _DEFENSE_RED if "亮：" in fuse_line else "#555555", "margin": "md"})
    body += [
        {"type": "separator", "margin": "md"},
        {"type": "text", "text": "📋 防守階梯（強平＝只做該階、被補那台注資後的估算）", "weight": "bold",
         "size": "sm", "color": "#2C3E50", "margin": "md", "wrap": True},
    ]
    for i, (trig, action, add_btc, liq_after, note) in enumerate(DEFENSE_LADDER, 1):
        body.append(_defense_stage_box(i, trig, action, add_btc, liq_after, note,
                                       price <= trig))
    body += [
        {"type": "separator", "margin": "lg"},
        {"type": "text", "text": "🃏 決策卡（對照戰情室 final_low 與 ensemble_low）",
         "weight": "bold", "size": "sm", "color": "#2C3E50", "margin": "md", "wrap": True},
    ]
    for line in DEFENSE_DECISION_CARD:
        body.append({"type": "text", "text": f"• {line}", "size": "xs", "wrap": True,
                     "color": "#555555", "margin": "sm"})

    bubble = {
        "type": "bubble", "size": "giga",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": _DEFENSE_RED,
                   "contents": [
                       {"type": "text", "text": f"🛡️ BTC 跌破 ${ALERT_PRICE_LOW:,.0f}",
                        "color": "#ffffff", "weight": "bold", "size": "lg", "wrap": True},
                       {"type": "text", "text": "1 BTC ROAD 防守事件", "color": "#ffffff",
                        "size": "xs"},
                   ]},
        "body": {"type": "box", "layout": "vertical", "spacing": "none", "contents": body},
        "footer": {"type": "box", "layout": "vertical", "contents": [
            {"type": "text", "text": "🔁 馬丁若已止盈重啟，本表觸發價/釋出量作廢——執行前必對帳重算",
             "size": "xxs", "wrap": True, "color": _DEFENSE_RED},
            {"type": "text", "text": f"🕐 {now_str}", "size": "xxs", "color": "#999999",
             "margin": "xs"},
        ]},
    }
    alt = f"🛡️ 防守警報：BTC ${price:,.0f} 跌破 ${ALERT_PRICE_LOW:,.0f}（已觸及 {n_hit} 階）"
    return {"type": "flex", "altText": alt[:400], "contents": bubble}


# ── 通用「文字行 → Flex 卡片」（2026-11-20：哨兵純文字推播全面改 Flex）────────────
# 各哨兵仍以「行陣列」組文案（既有慣例、測試與 Telegram 共用），送 LINE 前才轉卡片；
# 轉換或推送失敗由呼叫端退回純文字（比照防守首響：寧可醜也不可丟失）。

_CARD_KINDS = {
    # kind: (表頭底色, 表頭副標)
    "defense":  ("#C0392B", "1 BTC ROAD 防守"),
    "fuse":     ("#6E2C00", "PREREG 事前保險絲"),
    "leverage": ("#1F6FB2", "情境一：低檔加碼"),
    "d3":       ("#7D3C98", "情境二：熊市結束"),
    "grid":     ("#B9770E", "網格參數"),
    "hedge":    ("#117A65", "套保"),
    "system":   ("#566573", "哨兵系統狀態"),
}

# 依標題行開頭推斷種類（呼叫端沒給 kind 時用；順序＝優先序）
_CARD_KIND_PREFIXES = (
    ("[哨兵失明]", "system"), ("[狀態鏈斷裂]", "system"), ("🔐", "system"),
    ("[網格下限", "grid"), ("[熊市結束網格]", "defense"),
    ("[熊市結束", "d3"), ("[熊市結束]", "d3"),
    ("[開啟] 低檔加碼", "leverage"), ("[暫停] 低檔加碼", "leverage"),
    ("[套保", "hedge"), ("🧯", "fuse"),
)


def _card_kind_of(title: str) -> str:
    for prefix, kind in _CARD_KIND_PREFIXES:
        if title.startswith(prefix):
            return kind
    if title.startswith("[第 ") and "低檔加碼" in title:
        return "leverage"
    if title[:1] in ("🛡", "🚨", "⏰", "🔒", "🪜"):
        return "defense"
    return "system"


def _md_bold_spans(line: str):
    """把 **粗體** 轉成 span（LINE 文字不吃 markdown，舊純文字推播的 ** 會原樣顯示）。
    沒有 ** 回 None（呼叫端直接用 text）；** 不成對時整行當純文字、去掉星號。"""
    if "**" not in line:
        return None
    parts = line.split("**")
    if len(parts) % 2 == 0:
        return None
    spans = []
    for i, p in enumerate(parts):
        if p:
            span = {"type": "span", "text": p}
            if i % 2 == 1:
                span["weight"] = "bold"
            spans.append(span)
    return spans or None


def _card_line(line: str) -> dict:
    """單行 → Flex 元件。縮排行（半形兩格／全形空白開頭）＝次要說明，※／註／（ 開頭＝附註。"""
    raw = line.rstrip()
    indent = raw[:1] in (" ", "　")
    s = raw.strip()
    note = s[:1] in ("※", "（", "(") or s.startswith("註") or s.startswith("完整規則")
    size, color = ("xs", "#555555") if indent else (("xxs", "#888888") if note else ("sm", "#2C3E50"))
    node = {"type": "text", "wrap": True, "size": size, "color": color, "margin": "xs"}
    spans = _md_bold_spans(s)
    if spans:
        node["text"] = s.replace("**", "")
        node["contents"] = spans
    else:
        node["text"] = s.replace("**", "") or " "
    if indent:
        return {"type": "box", "layout": "vertical", "paddingStart": "lg", "contents": [node]}
    return node


def build_text_card_flex(text, kind: str = None, now_str: str = None) -> dict:
    """純文字推播 → LINE Flex 卡片（純函數供測試；2026-11-20 立）。

    text：整段文字（第一行＝標題）或行陣列。空行／「━」分隔線 → separator。
    kind：見 _CARD_KINDS；None 依標題推斷。altText＝標題（通知列預覽看得到重點）。
    """
    lines = text.split("\n") if isinstance(text, str) else list(text)
    while lines and not lines[0].strip():
        lines.pop(0)
    if not lines:
        raise ValueError("空訊息不能轉卡片")
    title = lines[0].strip().replace("**", "")
    kind = kind if kind in _CARD_KINDS else _card_kind_of(title)
    color, subtitle = _CARD_KINDS[kind]

    body, pending_sep = [], False
    for ln in lines[1:]:
        if not ln.strip() or set(ln.strip()) <= {"━", "─", "-"}:
            pending_sep = bool(body)
            continue
        if pending_sep:
            body.append({"type": "separator", "margin": "md"})
            pending_sep = False
        body.append(_card_line(ln))
    alt = title
    if not body:
        # 單行訊息（如三連響第 2、3 響）：表頭放種類名，那一行進 body——LINE 拒收空字串 text，
        # 也不留只有空白的元件
        body = [_card_line(title)]
        title = subtitle

    now_str = now_str or datetime.now().strftime("%Y-%m-%d %H:%M")
    bubble = {
        "type": "bubble", "size": "giga",
        "header": {"type": "box", "layout": "vertical", "backgroundColor": color,
                   "contents": [
                       {"type": "text", "text": title, "color": "#ffffff", "weight": "bold",
                        "size": "md", "wrap": True},
                   ] + ([] if title == subtitle else [
                       {"type": "text", "text": subtitle, "color": "#ffffff", "size": "xxs"},
                   ])},
        # 明確白底：深色文字配色以白底設計，不吃手機深色模式的預設底色
        "body": {"type": "box", "layout": "vertical", "spacing": "none",
                 "backgroundColor": "#FFFFFF", "contents": body},
        "footer": {"type": "box", "layout": "vertical", "backgroundColor": "#FFFFFF", "contents": [
            {"type": "text", "text": f"🕐 {now_str}", "size": "xxs", "color": "#999999"},
        ]},
    }
    return {"type": "flex", "altText": alt[:400], "contents": bubble}
