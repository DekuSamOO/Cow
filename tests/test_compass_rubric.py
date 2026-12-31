"""羅盤頁〈完整評分標準〉逐格對計分函式（2026-12-31）。不連網。

表格的子項門檻是手寫文字，曾停在 2026-08 重校前的配分。這裡把每一格「門檻→分數」
解析出來、把門檻值餵進真正的計分函式，兩邊不同就轉紅。
"""
import os
import re
import subprocess
import sys

import pandas as pd
import pytest

from core import relative_high as rh
from core import relative_low as rl
from handler import tab_macro_compass as tab

CELL = re.compile(r"([≥≤<])\s*([−-]?\d+(?:\.\d+)?)[^→｜]*→(\d+)")


def _rows(md):
    """→ [(維度滿分或 None, 子項名, 子項滿分, 門檻文字)]"""
    out = []
    for line in md.splitlines():
        cols = [c.strip() for c in line.strip().strip("|").split("|")]
        m = re.match(r"(.+?) \((\d+)\)", cols[1]) if line.startswith("|") and len(cols) == 3 else None
        if m:
            dim = re.search(r"\*\*(\d+)\*\*", cols[0])
            out.append((int(dim.group(1)) if dim else None, m.group(1), int(m.group(2)), cols[2]))
    return out


def _fund(ann):
    return ann / (3 * 365)


HIGH = {
    "資金費率年化": lambda x: rh._score_derivatives(_fund(x), None)["sub"]["funding_score"],
    "OI 分位": lambda x: rh._score_derivatives(None, {"percentile": x})["sub"]["oi_score"],
    "RSI_14 超買": lambda x: rh._score_technical({"RSI_14": x}, None)["sub"]["rsi_score"],
    "ETF 連續流出": lambda x: rh._score_onchain({"n": 5, "consecutive_outflow_days": x}, None)["sub"]["etf_score"],
    "SOPR": lambda x: rh._score_onchain(None, x)["sub"]["sopr_score"],
    "MVRV-Z": lambda x: rh._score_onchain(None, None, x)["sub"]["mvrv_z_score"],
    "F&G 貪婪": lambda x: rh._score_sentiment(x, None)["sub"]["fng_score"],
    "BTC.D 下降": lambda x: rh._score_sentiment(None, {"change_pp": x})["sub"]["btcd_score"],
}
LOW = {
    "Mayer 倍數": lambda x: rl._score_cycle({"Mayer_Multiple": x})["sub"]["mayer_score"],
    "200週均線比": lambda x: rl._score_cycle({"SMA200W_Ratio": x})["sub"]["sma200w_score"],
    "負費率年化": lambda x: rl._score_derivatives_low(_fund(x), None)["sub"]["funding_score"],
    "OI 1h 清洗": lambda x: rl._score_derivatives_low(None, {"change_1h_pct": x})["sub"]["oi_score"],
    "RSI_14 超賣": lambda x: rl._score_technical_low({"RSI_14": x}, None)["sub"]["rsi_score"],
    "F&G 恐懼": lambda x: rl._score_sentiment_low(x, None)["sub"]["fng_score"],
    "BTC.D 上升": lambda x: rl._score_sentiment_low(None, {"change_pp": x})["sub"]["btcd_score"],
    "ETF 連續流入": lambda x: rl._score_onchain_low({"n": 5, "consecutive_inflow_days": x}, None)["sub"]["etf_score"],
    "SOPR 割肉": lambda x: rl._score_onchain_low(None, x)["sub"]["sopr_score"],
    "MVRV-Z 深度低估": lambda x: rl._score_onchain_low(None, None, x)["sub"]["mvrv_z_score"],
}
# 不是單一數值門檻，另外核對
SPECIAL = {"頂背離", "底背離", "通膨/就業 hawkish"}


@pytest.mark.parametrize("md,funcs", [(tab._ESCAPE_RUBRIC_MD, HIGH), (tab._LOW_RUBRIC_MD, LOW)], ids=["逃頂", "抄底"])
def test_every_cell_matches_scoring(md, funcs):
    rows = _rows(md)
    assert {r[1] for r in rows} - SPECIAL == set(funcs)          # 不多列已移除的、不漏列新增的
    for _, name, top, text in rows:
        if name in SPECIAL:
            continue
        text = text.split("。")[0]
        cells = CELL.findall(text)
        ladder = [c for c in cells if (c[0] == "≥") == (cells[0][0] == "≥")]     # 同方向的才是階梯
        rest = {int(p) for p in re.findall(r"→(\d+)", text)[len(ladder):]}
        assert len(ladder) >= 2 and rest == {0}, name
        want = [int(c[2]) for c in ladder] + [0]
        for k, (op, thr, _) in enumerate(ladder):
            x, step = float(thr.replace("−", "-")), 1e-6 if op == "≥" else -1e-6
            assert funcs[name](x + step) == want[k], (name, op, thr, "內側")
            if "費率" not in name:                                # 年化換算有浮點誤差，不驗剛好相等
                assert funcs[name](x) == want[k + (op == "<")], (name, op, thr, "剛好等於")
            assert funcs[name](x - step) == want[k + 1], (name, op, thr, "外側")       # 門檻寫太嚴、漏列一檔會在這裡紅
        assert max(want) == top, name


@pytest.mark.parametrize("md,weights", [(tab._ESCAPE_RUBRIC_MD, rh.WEIGHTS), (tab._LOW_RUBRIC_MD, rl.WEIGHTS_LOW)],
                         ids=["逃頂", "抄底"])
def test_sub_items_add_up_to_dimension(md, weights):
    dims, sums = [], []
    for dim, _, top, _ in _rows(md):
        if dim is not None:
            dims.append(dim)
            sums.append(0)
        sums[-1] += top
    assert dims == sums and sorted(dims) == sorted(weights.values())


def test_divergence_and_macro_rows(monkeypatch):
    for mod, attr, fn, two, one in (
            (rh, "detect_top_divergence_combo", rh._score_technical, 18, (8, 12)),
            (rl, "detect_bottom_divergence_combo", rl._score_technical_low, 14, (6, 10))):
        for n, strength, want in ((2, 1.0, two), (1, 0.0, one[0]), (1, 1.0, one[1]), (0, 0.0, 0)):
            monkeypatch.setattr(mod, attr, lambda *a, n=n, s=strength, **k: {
                "n_confirm": n, "strength": s, "has_divergence": n > 0, "rsi": {}, "macd": {}})
            assert fn({}, object())["sub"]["divergence_score"] == want
    assert "雙頂背離→18｜單指標背離→8~12" in tab._ESCAPE_RUBRIC_MD
    assert "雙底背離→14｜單指標背離→6~10" in tab._LOW_RUBRIC_MD
    assert rh._score_macro({"cpi_hot": True})["score"] == 4 and rh._score_macro({"jobs_strong": True})["score"] == 3
    assert "通膨升溫 +4、就業強勁 +3" in tab._ESCAPE_RUBRIC_MD


def test_levels_follow_constants():
    for md, levels in ((tab._ESCAPE_RUBRIC_MD, (rh.TOP_LEVEL_SEVERE, rh.TOP_LEVEL_HOT, rh.TOP_LEVEL_WARM)),
                       (tab._LOW_RUBRIC_MD, (rl.LOW_LEVEL_STRONG, rl.LOW_LEVEL_VALUE, rl.LOW_LEVEL_COOL))):
        tail = md[md.index("等級"):]
        assert [int(x) for x in re.findall(r"≥(\d+)", tail)][:3] == list(levels)


def test_side_rules_in_text():
    """75 折與※（分位取較高分）只標在真的有這條規則的子項上。"""
    d = rh._score_derivatives
    assert d(_fund(30.01), {"percentile": 69})["score"] == round(14 * 0.75)
    assert d(_fund(30.01), {"percentile": 70})["score"] == 14 + 4 and d(_fund(29.9), {"percentile": 69})["score"] == 6
    assert "資費 ≥30% 但 OI 低於 70 分位時，資費分打 75 折" in tab._ESCAPE_RUBRIC_MD
    hist = [float(v) for v in range(40, 440)]                    # 今天的 41 高過所有絕對門檻，但排在最低 5%
    marked = {"RSI_14 超賣": rl._score_technical_low({"RSI_14": 41.0}, pd.DataFrame({"RSI_14": hist[::-1]}))["sub"]["rsi_score"],
              "F&G 恐懼": rl._score_sentiment_low(41.0, None, hist[::-1])["sub"]["fng_score"],
              "SOPR 割肉": rl._score_onchain_low(None, 41.0, None, hist[::-1])["sub"]["sopr_score"]}
    tops = {r[1]: r[2] for r in _rows(tab._LOW_RUBRIC_MD)}
    assert marked == {k: tops[k] for k in marked}
    assert set(re.findall(r"\| ([^|]+?) \(\d+\)※", tab._LOW_RUBRIC_MD)) == set(marked)


def test_tvl_does_not_claim_a_trend():
    for path in (tab.__file__, tab.__file__.replace("handler", "@").split("@")[0] + "app.py"):
        src = open(path, encoding="utf-8").read()
        assert "持續增長" not in src and "鏈上活躍" not in src


@pytest.mark.parametrize("real", [True, False])
def test_tvl_card_unit_and_missing(real):
    """上游單位是十億美元；抓不到時 overview 給模擬值，畫面不可拿來當真資料。"""
    src = open(tab.__file__, encoding="utf-8").read()
    expr = src[src.index("_tvl_display, _tvl_delta, _tvl_source = ("):src.index("    _etf_delta = ")]
    ov = type("O", (), {"tvl_is_real": real, "tvl_source": "DeFiLlama"})
    ns = {"ov": ov, "tvl_val": 5.234}
    exec(expr, ns)                                               # noqa: S102 - 只執行自家原始碼那一段
    assert (ns["_tvl_display"], ns["_tvl_source"]) == (("$5.23B", "DeFiLlama") if real else ("—", "即時 API 連線失敗"))
    app = open(tab.__file__.replace("handler", "@").split("@")[0] + "app.py", encoding="utf-8").read()
    assert 'f"${_tvl_val:.2f}B"' in app and "_tvl_val:.2f}M" not in app


def test_line_cards_state_the_real_alert_threshold():
    """卡片註腳曾寫「≥60 觸發警報」，實際閘門是 config 的 45。"""
    from config import ESCAPE_ALERT_THRESHOLD as thr
    from service.notification import builders as b
    src = open(b.__file__, encoding="utf-8").read()
    assert b.ESCAPE_ALERT_THRESHOLD == thr and "≥60 觸發" not in src
    assert src.count("≥{ESCAPE_ALERT_THRESHOLD} 觸發") == 2


def test_line_card_colors_match_level_light():
    """卡片顏色要和等級名稱前的燈號同色，0～100 每一分都對。"""
    from service.notification import builders as b
    light = {"🔴": "#C0392B", "⛔": "#C0392B", "🟠": "#E67E22", "🟡": "#F39C12", "⚪": "#888888", "🟢": "#27AE60"}
    for n in range(101):
        assert b._escape_color(n) == light[rh.escape_top_meta(n)[0][0]], ("逃頂", n)
        assert b._low_color(n) == light[rl.relative_low_meta(n)[0][0]], ("抄底", n)


def test_defense_push_does_not_need_pandas_ta():
    """防守推播（price_alert）會匯入 builders；顏色門檻不可讓它多依賴一個套件。"""
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    code = "import sys; sys.modules['pandas_ta'] = None; import service.notification as n; assert n.build_flex_message"
    r = subprocess.run([sys.executable, "-c", code], cwd=root, capture_output=True, timeout=60,
                       env=dict(os.environ, PYTHONPATH=root, PYTHONUTF8="1", DRY_RUN="1"))
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-300:]
