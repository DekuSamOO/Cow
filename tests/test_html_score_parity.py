"""
docs/cow-charts.html（評分的第二份實作）與 core/ 的自動對拍。

同一批固定輸入（固定亂數種子，不連網）同時餵給 Python 與 HTML 原碼（Node 直接執行頁面的
<script>，見 html_parity_runner.js），逐維比分數、滿分、分級文字。任一邊單獨改門檻就轉紅。

刻意保留的差異列在 WHITELIST（來源：README v3.77、CLAUDE.md〈單檔 HTML 版是評分的第二份實作〉），
而且要真的觀察得到、方向也要對——差異消失或反向一樣轉紅，白名單不會變成萬用通行證。

不在範圍：瀏覽器抓資料那一段（FinMind／OKX 與 Python 端來源不同）。
"""
import json
import math
import os
import random
import shutil
import subprocess
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from core import bear_bottom
from core import relative_high as rh
from core import relative_high_tw as tw
from core import relative_low as rl
from core import trend_direction as td
from core.divergence import detect_bottom_divergence_combo, detect_top_divergence_combo
from core.indicators import calculate_technical_indicators

ROOT = Path(__file__).resolve().parents[1]
HTML = Path(os.environ.get("COW_CHARTS_HTML", ROOT / "docs" / "cow-charts.html"))
RUNNER = ROOT / "tests" / "html_parity_runner.js"
NODE = shutil.which("node")

pytestmark = pytest.mark.skipif(NODE is None, reason="沒有 node，HTML 評分對拍沒有執行（不是通過）")

# HTML 維度順序 → Python 維度鍵
ESC = ["derivatives", "technical", "onchain", "sentiment", "macro"]
LOW = ["cycle", "derivatives", "technical", "sentiment", "onchain"]
TW = ["technical", "valuation", "volume", "leverage", "institution", "tdcc", "vol_price"]

# (面板, 維度) → HTML 相對 Python 的方向：-1 只會偏低、+1 只會偏高、0 兩向都可能
WHITELIST = {
    ("esc", "derivatives"): 0,    # OI 分位 0 分（低）；沒有 OI 分位所以不做假頂折減（高）
    ("esc", "onchain"): -1,       # ETF／SOPR／MVRV-Z 抓不到
    ("esc", "sentiment"): -1,     # BTC.D 抓不到
    ("esc", "macro"): -1,         # 總經行事曆未內建
    ("low", "derivatives"): -1,   # OI 1h 清洗抓不到
    ("low", "technical"): -1,     # RSI 沒有 PiT 分位那一半
    ("low", "sentiment"): -1,     # 恐懼貪婪沒有 PiT 分位那一半；BTC.D 抓不到
    ("low", "onchain"): -1,       # ETF／SOPR／MVRV-Z 抓不到
    ("tw", "tdcc"): -1,           # 集保 TDCC 抓不到
}
# 分級文字：HTML 用全形斜線、否決區標出門檻，其餘須與 Python 去掉 emoji 後相同
LEVEL_TEXT = {"實證否決區": f"實證否決區（≤{rl.LOW_VETO_VALIDATED}）", "盤整/無明確趨勢": "盤整／無明確趨勢"}


def _clean(x):
    if isinstance(x, dict):
        return {k: _clean(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, np.ndarray)):
        return [_clean(v) for v in x]
    if isinstance(x, (float, np.floating)):
        return None if math.isnan(x) else float(x)
    return int(x) if isinstance(x, np.integer) else x


def run_html(cases):
    r = subprocess.run([NODE, str(RUNNER), str(HTML)], input=json.dumps(_clean(cases)).encode("utf-8"),
                       capture_output=True, timeout=120)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")[-2000:]
    return json.loads(r.stdout)


def level_text(py_level):
    t = py_level.split(" ", 1)[1]
    return LEVEL_TEXT.get(t, t)


def py_panel(names, score, signals, level):
    return {"score": score, "level": level_text(level),
            "dims": [(n, signals[n]["score"], signals[n]["max"]) for n in names]}


def html_panel(names, p):
    assert len(p["dims"]) == len(names), "維度數目不同"
    return {"score": p["score"], "level": p["level"],
            "dims": [(n, d["score"], d["max"]) for n, d in zip(names, p["dims"])]}


def frame(ind):
    b = ind["bars"]
    return pd.DataFrame({"high": [x["h"] for x in b], "low": [x["l"] for x in b],
                         "close": [x["c"] for x in b], "volume": [x["v"] for x in b],
                         "RSI_14": ind["rsi"], "MACD": ind["macd"]}, dtype=float)


def bars_from(close, high=None, low=None, vol=None):
    high = close if high is None else high
    low = close if low is None else low
    vol = [1000.0] * len(close) if vol is None else vol
    return [{"o": c, "h": h, "l": lo, "c": c, "v": v} for c, h, lo, v in zip(close, high, low, vol)]


def flat_ind(n=60, **last):
    base = {"close": 100.0, "SMA_50": None, "SMA_200": None, "SMA_200_Slope": None, "RSI_14": None,
            "ADX": None, "MACD": None, "MACD_Signal": None, "Mayer": None, "W200": None}
    return {"bars": bars_from([100.0] * n), "rsi": [50.0] * n, "macd": [0.0] * n,
            "sma50": [None] * n, "last": {**base, **last}}


def py_crypto(ind, ext, **extra):
    L = ind["last"]
    row = {"RSI_14": L["RSI_14"], "Mayer_Multiple": L["Mayer"], "SMA200W_Ratio": L["W200"]}
    df = frame(ind)
    f8 = None if ext["funding8h"] is None else ext["funding8h"] * 100
    s1, g1 = rh.compute_escape_top_score(row, df, funding_8h=f8, fng=ext["fng"], **extra.get("esc", {}))
    s2, g2 = rl.compute_relative_low_score(row, df, funding_8h=f8, fng=ext["fng"],
                                           **{"rsi_pct_enabled": False, **extra.get("low", {})})
    return {"esc": py_panel(ESC, s1, g1, rh.escape_top_meta(s1)[0]),
            "low": py_panel(LOW, s2, g2, rl.relative_low_meta(s2)[0])}


def py_tw(ind, chip, tdcc=None):
    val = chip["valuation"]
    c = {"valuation": val, "margin": {"fin_chg_pct": chip["finChgPct"]},
         "institutional": {"total_net": chip["totalNet"]}, "tdcc": tdcc}
    s, g = tw.compute_relative_high_tw({"RSI_14": ind["last"]["RSI_14"]}, frame(ind), chip=c)
    return py_panel(TW, s, g, tw.relative_high_tw_meta(s)[0])


def py_trend(ind):
    L = ind["last"]
    row = {k: L[k] for k in ("close", "SMA_50", "SMA_200", "SMA_200_Slope", "MACD", "MACD_Signal", "ADX")}
    net, g = td.compute_trend_score(row, pd.DataFrame({"SMA_50": ind["sma50"]}, dtype=float))
    return {"net": net, "level": level_text(td.trend_meta(net)[0]), "ma": g["ma_structure"]["score"],
            "macd": g["macd"]["score"], "slope": g["slope"]["score"], "adx": g["adx"]["score"]}


def assert_same(pairs):
    bad = [(i, a, b) for i, (a, b) in enumerate(pairs) if a != b]
    assert not bad, f"{len(bad)}/{len(pairs)} 組不一致，前 3 組（序號, Python, HTML）：" + "".join(
        f"\n  {x}" for x in bad[:3])


NO_CHIP = {"valuation": None, "finChgPct": None, "totalNet": None}


# ── 測資（固定種子）────────────────────────────────────────────────────────────
def scalar_crypto_cases():
    """每個純量掃過全部門檻；資費取 x.25／x.75 避開兩邊單位換算的浮點誤差。"""
    out = []

    def add(ann=None, fng=None, **last):
        out.append({"k": "ind", "want": ["crypto"], "ind": flat_ind(**last),
                    "ext": {"funding8h": None if ann is None else ann / 109500, "fng": fng}})
    add()
    for a in np.arange(-30.25, 70, 0.5):
        add(ann=float(a))
    for t in range(-30, 71):                       # 緊貼每個整數門檻兩側 0.1%
        add(ann=t * 0.999 if t else 0.0)
        add(ann=t * 1.001)
    for f in range(0, 101):
        add(fng=f)
    for r in np.arange(0, 100.01, 0.5):
        add(RSI_14=float(r))
    for m in np.round(np.arange(0.5, 1.6, 0.01), 2):
        add(Mayer=float(m))
    for w in np.round(np.arange(0.5, 2.6, 0.01), 2):
        add(W200=float(w))
    R = random.Random(7)
    for _ in range(300):
        add(ann=R.choice([-25.25, -12.25, 0.75, 35.25, 60.25]), fng=R.choice([5, 15, 50, 85, 95]),
            RSI_14=R.choice([10.0, 28.0, 50.0, 77.0, 90.0]), Mayer=R.choice([0.7, 0.9, 1.1, 2.0]),
            W200=R.choice([0.9, 1.2, 1.7, 3.0]))
    return out


def scalar_tw_cases():
    out = []

    def add(ind=None, valuation=None, finChgPct=None, totalNet=None, **last):
        out.append({"k": "ind", "want": ["tw"], "ind": ind or flat_ind(**last),
                    "chip": {"valuation": valuation, "finChgPct": finChgPct, "totalNet": totalNet}})
    add()
    for r in np.arange(0, 100.01, 0.5):
        add(RSI_14=float(r))
    for pe in np.arange(-2, 60, 0.5):
        add(valuation={"pe": float(pe), "pb": None})
    for pb in np.round(np.arange(-0.2, 8, 0.1), 1):
        add(valuation={"pe": None, "pb": float(pb)})
    for c in np.round(np.arange(-3, 8, 0.1), 1):
        add(finChgPct=float(c))
    for net in range(-400, 101, 5):               # 均量固定 1000 → −40%～+10%
        add(totalNet=net)
    for net in (-5, 0, 5):                          # 沒有成交量 → 無均量基準
        ind = flat_ind()
        for b in ind["bars"]:
            b["v"] = None
        add(ind=ind, totalNet=net)
    R, g = random.Random(11), np.random.default_rng(11)
    for i in range(500):                            # 量能分位、量價背離、資料長度邊界
        n = R.choice([19, 20, 21, 59, 60, 63, 64, 65, 120, 220])
        vol = g.lognormal(8, 0.5, n)
        vol[-5:] *= R.choice([0.5, 1.0, 1.2, 1.4, 1.7, 2.0, 3.0])
        close = 100 * np.cumprod(1 + g.normal(0, 0.02, n))
        if i % 9 == 0:
            vol[R.randrange(n)] = np.nan
        if i % 7 == 0:                              # 近幾日缺量（兩邊抓資料時都把 0 量轉成空值）
            vol[[R.randrange(n), -R.randrange(1, 6)]] = np.nan
        if i % 5 == 0:                              # 大量同值 → 分位的並列處理
            vol = g.choice([1000.0, 2000.0], n, p=[0.1 * (i % 10) + 0.05, 0.95 - 0.1 * (i % 10)])
        ind = flat_ind(n)
        ind["bars"] = bars_from(list(close), vol=list(vol))
        add(ind=ind, totalNet=R.choice([None, -800, -300, 100]), valuation={"pe": 45.0, "pb": 6.0},
            finChgPct=R.choice([None, 0.5, 6.0]))
    return out


def trend_cases():
    out, R = [], random.Random(13)

    def add(sma50_arr=None, **last):
        ind = flat_ind(**last)
        ind["sma50"] = sma50_arr or [None] * 60
        out.append({"k": "ind", "want": ["trend"], "ind": ind})
    ratios = [0.9, 0.985, 0.9895, 0.9905, 0.995, 1.0, 1.005, 1.0095, 1.0105, 1.015, 1.1]
    for a in ratios:
        for b in ratios + [None]:
            add(close=100.0 * a, SMA_200=100.0, SMA_50=None if b is None else 100.0 * b)
    add(close=100.0, SMA_50=90.0)
    for m, s in ((1, 0.5), (1, 2), (-1, -2), (-1, -0.5), (0, -1), (0, 1), (1, 1), (None, 1), (1, None)):
        add(MACD=m, MACD_Signal=s)
    near = [s * t * k for t in (0.5, 1.0, 3.0) for s in (1, -1) for k in (0.97, 0.985, 0.995, 1.005, 1.015, 1.03)]
    for pct in [*np.round(np.arange(-5, 5.01, 0.1), 1), *near]:       # near＝緊貼門檻兩側
        add(SMA_200=100.0, SMA_200_Slope=float(pct))
    for pct in near:
        add(close=110.0, SMA_50=100.0 + pct, SMA_200=100.0)
        add(sma50_arr=[90.0 + i for i in range(39)] + [100.0] + [200.0] * 19 + [100.0 + pct])
    for n in (20, 21, 22, 60):
        for chg in np.round(np.arange(-3, 3.01, 0.1), 1):
            add(sma50_arr=[None] * 5 + [100.0] * (n - 1) + [100.0 + float(chg)])
    for up in (True, False):
        for adx in np.arange(0, 60, 0.5):
            k = 1 if up else -1
            add(close=100.0 + 10 * k, SMA_50=100.0 + 5 * k, SMA_200=100.0, ADX=float(adx))
    for _ in range(600):
        s200 = 100.0
        add(sma50_arr=[100.0] * 40 + [100.0 + R.choice([-2, 0, 2])] * 20, SMA_200=s200,
            SMA_50=s200 * R.choice(ratios), close=s200 * R.choice(ratios),
            SMA_200_Slope=R.choice([-4, -1, 0, 1, 4]), MACD=R.choice([-1, 1]), MACD_Signal=R.choice([-2, 0, 2]),
            ADX=R.choice([None, 10, 22, 30, 50]))
    return out


def two_peak_ind(price_pct, ind_drop, kind, gap=30, age=10, n=120, macd_drop=None):
    """剛好兩個樞紐的 K 線：價差、指標差、樞紐距今幾根都可指定。"""
    s = 1 if kind == "top" else -1
    price = np.array([100.0 + s * 0.001 * (i % 2) for i in range(n)])
    i2, i1 = n - 1 - age, n - 1 - age - gap
    rsi, macd = np.full(n, 50.0), np.zeros(n)
    for c, p in ((i1, 110.0), (i2, 110.0 * (1 + s * price_pct / 100))):
        p = p if s > 0 else p - 20.0 if c == i1 else 90.0 * (1 - price_pct / 100)
        for d in range(-6, 7):
            if 0 <= c + d < n:
                price[c + d] = p - s * abs(d) * 0.8
    rsi[i2] -= s * ind_drop
    if macd_drop is not None:
        macd[i2] -= s * macd_drop
    ind = flat_ind(n)
    ind.update(bars=bars_from(list(price)), rsi=list(rsi), macd=list(macd))
    return ind


def divergence_cases():
    inds, g, R = [], np.random.default_rng(17), random.Random(17)
    for kind in ("top", "bottom"):
        for age in range(0, 32):
            inds.append(two_peak_ind(2.0, 3.0, kind, age=age))
        for gap in (9, 30, 95, *range(100, 113), 115, 120, 125):
            inds.append(two_peak_ind(2.0, 3.0, kind, gap=gap, n=160))
        # 強度掃描，含 0.1、0.3、0.5、0.7、0.9（配分剛好落在 .5 的捨入邊界）
        for pct in np.round(np.arange(0.25, 6.1, 0.25), 2):
            for drop in (0.5, 1.0, 2.0, 4.0, 8.0):
                inds.append(two_peak_ind(float(pct), drop, kind))
        for drop in (1.0, 8.0):
            inds.append(two_peak_ind(2.0, 3.0, kind, macd_drop=drop))
    for _ in range(250):
        n = R.choice([12, 60, 119, 120, 121, 160])
        c = 100 * np.cumprod(1 + g.normal(0, 0.02, n))
        w = np.abs(g.normal(0, 0.01, (2, n)))
        rsi = 50 + 15 * np.sin(np.arange(n) / R.uniform(3, 12)) + g.normal(0, 4, n)
        rsi[:R.choice([0, 14])] = np.nan
        ind = flat_ind(n)
        ind.update(bars=bars_from(list(c), list(c * (1 + w[0])), list(c * (1 - w[1]))), rsi=list(rsi),
                   macd=list(g.normal(0, 2, n)))
        inds.append(ind)
    return [{"k": "ind", "want": ["div", "crypto", "tw"], "ind": i,
             "ext": {"funding8h": None, "fng": None}, "chip": NO_CHIP} for i in inds]


def walk(n, seed, vol=0.025):
    g = np.random.default_rng(seed)
    c = 100 * np.exp(np.cumsum(g.normal(0.0005, vol, n) + 0.004 * np.sin(np.arange(n) / 60)))
    o = np.r_[c[0], c[:-1]]
    return [{"o": float(a), "h": float(max(a, b) * (1 + x)), "l": float(min(a, b) * (1 - y)), "c": float(b),
             "v": float(v)}
            for a, b, x, y, v in zip(o, c, abs(g.normal(0, .008, n)), abs(g.normal(0, .008, n)),
                                     g.lognormal(8, .5, n))]


# ── 測試 ─────────────────────────────────────────────────────────────────────
def test_level_ladders():
    kinds = {"esc": rh.escape_top_meta, "low": rl.relative_low_meta, "twHigh": tw.relative_high_tw_meta}
    keys = [(k, s) for k in kinds for s in range(0, 101)]
    res = run_html([{"k": "meta", "kind": k, "score": s} for k, s in keys])
    assert_same([((k, s, level_text(kinds[k](s)[0])), (k, s, h)) for (k, s), h in zip(keys, res)])


def test_crypto_thresholds():
    cases = scalar_crypto_cases()
    assert_same([(py_crypto(c["ind"], c["ext"]), {"esc": html_panel(ESC, h["esc"]), "low": html_panel(LOW, h["low"])})
                 for c, h in zip(cases, run_html(cases))])


def test_tw_chip_day_and_missing_points():
    """籌碼比日線晚一天時的法人均量，以及「拿不到的分數」合計，兩邊要相同。"""
    idx = pd.date_range("2026-11-02", periods=70, freq="B")
    ind = flat_ind(70)
    ind["bars"] = [{**b, "date": str(d.date())} for b, d in
                   zip(bars_from([100.0] * 70, vol=[1000.0] * 69 + [21000.0]), idx)]
    cases, want = [], []
    for as_of in (None, str(idx[-2].date()), str(idx[-1].date())):
        for val in (None, {"pe": None, "pb": 2.0}, {"pe": -3.0, "pb": None}, {"pe": 20.0, "pb": 2.0}):
            cases.append({"k": "ind", "want": ["tw"], "ind": ind, "asOf": as_of,
                          "chip": {"valuation": val, "finChgPct": 0.0, "totalNet": -90}})
            df = frame(ind).set_index(idx)
            _, g = tw.compute_relative_high_tw({}, df, chip={
                "valuation": val, "margin": {"fin_chg_pct": 0.0}, "institutional": {"total_net": -90}, "as_of": as_of})
            want.append((g["institution"]["score"], tw.reachable_max_tw(g)))
    got = [(r["tw"]["dims"][4]["score"], min(100, 108 - r["tw"]["naMax"])) for r in run_html(cases)]
    assert got == want
    assert {w[0] for w in want} == {1, 2}      # 有沒有截到籌碼日，分數真的不同


def test_tw_thresholds():
    cases = scalar_tw_cases()
    assert_same([(py_tw(c["ind"], c["chip"]), html_panel(TW, h["tw"])) for c, h in zip(cases, run_html(cases))])


def test_trend_thresholds():
    cases = trend_cases()
    assert_same([(py_trend(c["ind"]), h["trend"]) for c, h in zip(cases, run_html(cases))])


def test_divergence():
    cases = divergence_cases()
    pairs, hits = [], 0
    for c, h in zip(cases, run_html(cases)):
        df = frame(c["ind"])
        t, b = detect_top_divergence_combo(df), detect_bottom_divergence_combo(df)
        hits += t["n_confirm"] + b["n_confirm"]
        crypto = py_crypto(c["ind"], c["ext"])
        pairs.append(((t["n_confirm"], b["n_confirm"], crypto, py_tw(c["ind"], c["chip"])),
                      (h["top"]["n"], h["bottom"]["n"],
                       {"esc": html_panel(ESC, h["esc"]), "low": html_panel(LOW, h["low"])},
                       html_panel(TW, h["tw"]))))
    assert hits > 200, "背離樣本太少，這個測試等於沒測"
    assert_same(pairs)


def test_end_to_end_from_bars(monkeypatch):
    """從 K 棒開始：兩邊各自算指標、各自評分。"""
    # 月線 RSI 不進這幾個面板，逐日 PiT 重算卻占掉大半時間 → 略過
    monkeypatch.setattr(bear_bottom, "_monthly_rsi_pit", lambda c, length=14: c * np.nan)
    cases, py = [], []
    for seed in range(6):
        full = walk(1500, seed)
        for n in (50, 60, 80, 100, 150, 210, 219, 220, 221, 450, 800, 1450, 1500):   # 50 根＝頁面接受的下限
            bars = full[:n]
            ext = {"funding8h": 0.0003, "fng": 20 + seed * 12}
            chip = {"valuation": {"pe": 26.0, "pb": 2.5}, "finChgPct": 1.5, "totalNet": -400.0}
            cases.append({"k": "bars", "want": ["crypto", "tw", "trend", "last"], "bars": bars, "ext": ext, "chip": chip})
            df = pd.DataFrame(bars, index=pd.date_range("2021-01-01", periods=n)).rename(
                columns={"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume"})
            df = bear_bottom.calculate_bear_bottom_indicators(calculate_technical_indicators(df))
            r = df.iloc[-1]
            ind = {"bars": bars, "rsi": df["RSI_14"], "macd": df["MACD"], "sma50": df["SMA_50"],
                   "last": {**{k: r[k] for k in ("close", "SMA_50", "SMA_200", "SMA_200_Slope", "RSI_14", "ADX",
                                                 "MACD", "MACD_Signal", "EMA_20", "ATR")},
                            "Mayer": r["Mayer_Multiple"], "W200": r["SMA200W_Ratio"]}}
            py.append((_clean(ind["last"]), py_crypto(ind, ext), py_tw(ind, chip), py_trend(ind)))
    pairs = []
    for (last, crypto, twp, trend), h in zip(py, run_html(cases)):
        for k, v in last.items():
            assert (v is None) == (h["last"][k] is None), k
            assert v is None or h["last"][k] == pytest.approx(v, rel=1e-6, abs=1e-6), k
        pairs.append(((crypto, twp, trend),
                      ({"esc": html_panel(ESC, h["esc"]), "low": html_panel(LOW, h["low"])},
                       html_panel(TW, h["tw"]), h["trend"])))
    assert_same(pairs)


def test_known_differences_only_where_whitelisted():
    """Python 餵齊 HTML 拿不到的資料：差異只准出現在白名單，方向要對，而且每一項都要真的出現。"""
    R, cases, py = random.Random(23), [], []
    macro_hi = {"cpi_hot": True, "jobs_strong": True, "event_within_days": 1}
    macro_lo = {"cpi_cool": True, "jobs_weak": True, "event_within_days": 1}
    for i in range(120):
        n = 260
        ind = flat_ind(n, RSI_14=R.choice([33.0, 40.0, 75.0]), Mayer=0.9, W200=1.2)
        ind["rsi"] = [45.0 + 20 * math.sin(j / 9) for j in range(n)]
        ext = {"funding8h": R.choice([-6.25, 5.25, 35.25]) / 109500, "fng": R.choice([28, 35, 60])}
        case = {"k": "ind", "want": ["crypto", "tw"], "ind": ind, "ext": ext, "chip": NO_CHIP}
        cases.append(case)
        extra = {"esc": dict(oi_stats={"percentile": R.choice([50, 90])}, sopr=1.06, mvrv_z=5.5,
                             etf_summary={"n": 9, "consecutive_outflow_days": 5}, btc_d_trend={"change_pp": -1.2},
                             macro=macro_hi),
                 "low": dict(oi_stats={"change_1h_pct": -6}, sopr=0.94, mvrv_z=0.5, macro=macro_lo,
                             etf_summary={"n": 9, "consecutive_inflow_days": 5}, btc_d_trend={"change_pp": 1.2},
                             fng_hist=[50 + 20 * math.sin(j / 9) for j in range(n)], rsi_pct_enabled=True)}
        py.append({**py_crypto(ind, ext, **extra), "tw": py_tw(ind, NO_CHIP, tdcc={"retail_pct": 35})})
    seen = {}
    for p, h in zip(py, run_html(cases)):
        for side, names in (("esc", ESC), ("low", LOW), ("tw", TW)):
            for (name, ps, pm), (_, hs, hm) in zip(p[side]["dims"], html_panel(names, h[side])["dims"]):
                assert pm == hm, (side, name, "滿分不同")
                if ps != hs:
                    seen.setdefault((side, name), set()).add(1 if hs > ps else -1)
    assert set(seen) == set(WHITELIST), "差異的維度與白名單不符"
    for key, signs in seen.items():
        want = {-1, 1} if WHITELIST[key] == 0 else {WHITELIST[key]}
        assert signs == want, (key, "差異方向與白名單不符", signs)


def test_html_unavailable_dims_score_zero():
    """HTML 拿不到的維度必須是 0 分且標 na，不可偷偷給分。"""
    h = run_html([{"k": "ind", "want": ["crypto", "tw"], "ind": flat_ind(RSI_14=85.0),
                   "ext": {"funding8h": 0.001, "fng": 95}, "chip": NO_CHIP}])[0]
    for side, names, blocked in (("esc", ESC, ("onchain", "macro")), ("low", LOW, ("onchain",)),
                                 ("tw", TW, ("tdcc",))):
        for n, d in zip(names, h[side]["dims"]):
            if n in blocked:
                assert d["score"] == 0 and d["na"], (side, n)


def test_missing_data_flag():
    """na 決定畫面顯示「—」還是分數：沒資料必須標缺，有資料不可標缺（瀏覽器抓不到的維度永遠標缺）。"""
    always = {("esc", "onchain"), ("esc", "macro"), ("low", "onchain"), ("tw", "tdcc")}
    empty = {"k": "ind", "want": ["crypto", "tw"], "ind": flat_ind(), "ext": {"funding8h": None, "fng": None}, "chip": NO_CHIP}
    full = {**empty, "ind": flat_ind(300, RSI_14=50.0, Mayer=1.0, W200=1.5), "ext": {"funding8h": 0.0001, "fng": 50},
            "chip": {"valuation": {"pe": 15.0, "pb": 1.5}, "finChgPct": 0.5, "totalNet": 100.0}}
    # 只缺一半：長週期兩個指標有一個就算有資料
    half = {**full, "ind": flat_ind(300, RSI_14=50.0, W200=1.5)}
    got = []
    for h in run_html([empty, full, half]):
        got.append({(side, n) for side, names in (("esc", ESC), ("low", LOW), ("tw", TW))
                    for n, d in zip(names, h[side]["dims"]) if d["na"]})
    assert got[0] == always | {("esc", "derivatives"), ("esc", "sentiment"), ("low", "cycle"), ("low", "derivatives"),
                               ("low", "sentiment"), ("tw", "valuation"), ("tw", "volume"), ("tw", "leverage"), ("tw", "institution")}
    assert got[1] == got[2] == always


def test_weight_tables_match_actual_max():
    """台股與趨勢的權重表不直接參與計分（各維滿分另外寫死）→ 表與實際滿分必須一致，否則改表不會有反應。"""
    _, g = tw.compute_relative_high_tw({"RSI_14": 50.0}, frame(flat_ind()), chip={})
    assert {k: v["max"] for k, v in g.items()} == tw.WEIGHTS_HIGH_TW
    top = dict.fromkeys(td.WEIGHTS_TREND, 0)
    for c in trend_cases():
        got = py_trend(c["ind"])
        for k, h in (("ma_structure", "ma"), ("macd", "macd"), ("slope", "slope"), ("adx", "adx")):
            top[k] = max(top[k], abs(got[h]))
    assert top == td.WEIGHTS_TREND
