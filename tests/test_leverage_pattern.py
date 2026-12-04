"""core.leverage_pattern：OI 雙單位與槓桿型態標籤（純函式＋取數解析，零網路）。

手算案例取自 2026-12-03 急跌（幣安 12-03 11→20 時台北）：價 59,400→50,855、
OI 105,436→120,884 BTC、主動買/賣比 0.76～0.92 → 應判「追空堆積」。
"""
import BTC_WATCH
from core import leverage_pattern as lev


# ── pct_change ───────────────────────────────────────────────────────────
def test_pct_change_hand_case():
    # 105,436 → 120,884：120884 / 105436 − 1 = 0.14652 → +14.65%
    assert abs(lev.pct_change(105436, 120884) - 14.652) < 0.01


def test_pct_change_bad_input():
    assert lev.pct_change(None, 1) is None
    assert lev.pct_change(0, 1) is None
    assert lev.pct_change(1, None) is None


# ── classify ─────────────────────────────────────────────────────────────
def test_classify_1203_is_short_chasing():
    # 價 59,400→50,855 = −14.4%；OI +14.65%；主動買/賣 0.84
    price = lev.pct_change(59400, 50855)
    assert lev.classify(price, 14.65, 0.84)[0] == "追空堆積"


def test_classify_all_quadrants():
    assert lev.classify(-3, 3, 1.2)[0] == "跌中接多堆積"
    assert lev.classify(-3, -3, 0.8)[0] == "多單出清"
    assert lev.classify(3, 3, 1.2)[0] == "追多堆積"
    assert lev.classify(3, 3, 0.8)[0] == "漲中放空堆積"
    assert lev.classify(3, -3, 1.2)[0] == "空單回補"
    assert lev.classify(0.2, 3, 1.0)[0] == "盤整堆積"
    assert lev.classify(0.2, -3, 1.0)[0] == "盤整去槓桿"
    assert lev.classify(0.2, 0.2, 1.0)[0] == "平靜"


def test_classify_taker_exactly_one_is_neutral():
    # 比值剛好 1 不判主動方：不能被歸成「追空」或「追多」
    assert lev.classify(-3, 3, 1.0)[0] == "跌中堆積"
    assert lev.classify(3, 3, 1.0)[0] == "漲中堆積"


def test_classify_threshold_boundaries():
    # 門檻本身算「有動」（>=），門檻內算持平
    assert lev.classify(-1.0, 1.0, 0.9)[0] == "追空堆積"
    assert lev.classify(-0.99, 1.0, 0.9)[0] == "盤整堆積"
    assert lev.classify(-1.0, 0.99, 0.9)[0] == "價跌、槓桿持平"


def test_classify_all_nine_price_oi_cells_covered():
    # 價格×OI 各三態＝9 格，每格都要有自己的標籤；「平靜」只能出現在兩者都持平那一格
    # （2026-12-04 前「價格有動、OI 持平」兩格掉到「平靜」，畫面出現「平靜｜價 -2.4%」）
    cells = {}
    for p in (-3, 0.2, 3):
        for o in (-3, 0.2, 3):
            cells[(p, o)] = lev.classify(p, o, 0.9)[0]
    assert cells[(-3, 0.2)] == "價跌、槓桿持平"
    assert cells[(3, 0.2)] == "價漲、槓桿持平"
    assert [k for k, v in cells.items() if v == "平靜"] == [(0.2, 0.2)]
    assert len(set(cells.values())) == 9


def test_classify_missing_input():
    assert lev.classify(None, 1, 1) is None
    assert lev.classify(1, None, 1) is None
    assert lev.classify(1, 1, None) is None


# ── 顯示字串 ─────────────────────────────────────────────────────────────
def test_oi_24h_text_flags_unit_gap():
    s = lev.oi_24h_text(14.7, 2.0)       # 12-03 實際兩口徑
    assert "幣 +14.7%" in s and "USD +2.0%" in s and "⚠USD失真" in s


def test_oi_24h_text_no_flag_when_close():
    assert "⚠" not in lev.oi_24h_text(3.0, 4.0)


def test_oi_24h_text_missing():
    assert lev.oi_24h_text(None, 1.0) is None


def test_pattern_row():
    s = lev.pattern_row(-14.4, 14.65, 0.84)
    assert s.startswith("  槓桿型態 4h")
    assert "追空堆積" in s and "價 -14.4%" in s and "OI +14.7%" in s and "主動買/賣 0.84" in s
    assert "描述性、未回測" in s


def test_pattern_row_missing_shows_failure():
    assert "✕ 擷取失敗" in lev.pattern_row(None, 1, 1)


def test_pattern_row_never_uses_retail_or_whale_direction_words():
    # H005（F001 前進觀察）與 H009（已否決）的方向解讀不得出現在顯示裡
    for args in [(-3, 3, 0.8), (3, 3, 1.2), (-3, -3, 1), (3, -3, 1), (0, 0, 1)]:
        s = lev.pattern_row(*args)
        for w in ("散戶", "大戶", "反指標", "偏空", "偏多"):
            assert w not in s


# ── BitcoinMonitor.get_leverage_structure 解析（假 session，零網路）──────────
class _Resp:
    def __init__(self, data):
        self._d = data

    def json(self):
        return self._d


class _Sess:
    def __init__(self, oi, taker, kl):
        self.oi, self.taker, self.kl = oi, taker, kl

    def get(self, url, params=None, timeout=None):
        if url.endswith("/openInterestHist"):
            return _Resp(self.oi)
        if url.endswith("/takerlongshortRatio"):
            return _Resp(self.taker)
        if url.endswith("/klines"):
            return _Resp(self.kl)
        raise AssertionError(url)


def _monitor(sess):
    m = BTC_WATCH.BitcoinMonitor()
    m._session = lambda: sess
    return m


def test_get_leverage_structure_parses():
    # OI 289 筆：幣計 100→110（+10%）、USD 價格同時 −10% → USD 計 100×100 → 110×90（−1%）
    oi = [{"sumOpenInterest": "100", "sumOpenInterestValue": "10000"}] * 240
    oi += [{"sumOpenInterest": "105", "sumOpenInterestValue": "9900"}] * 48
    oi += [{"sumOpenInterest": "110", "sumOpenInterestValue": "9900"}]
    taker = [{"buyVol": "40", "sellVol": "50"}] * 48          # 0.80
    kl = [[0, 0, 0, 0, "100"]] + [[0, 0, 0, 0, "95"]] * 48    # −5%
    out = _monitor(_Sess(oi, taker, kl)).get_leverage_structure()
    assert abs(out["oi24_coin"] - 10.0) < 1e-9
    assert abs(out["oi24_usd"] - (-1.0)) < 1e-9
    # 4h：倒數第 49 筆（=105）→ 最後一筆（=110）
    assert abs(out["oi4h_coin"] - (110 / 105 - 1) * 100) < 1e-9
    assert abs(out["taker4h"] - 0.8) < 1e-9
    assert abs(out["price4h"] - (-5.0)) < 1e-9


def test_get_leverage_structure_taker_is_volume_weighted():
    # 兩筆：40/50 與 400/100 → 量加總 440/150＝2.933，不是比值平均 (0.8+4)/2＝2.4
    taker = [{"buyVol": "40", "sellVol": "50"}, {"buyVol": "400", "sellVol": "100"}] * 24
    out = _monitor(_Sess([], taker, [])).get_leverage_structure()
    assert abs(out["taker4h"] - 440 / 150) < 1e-9


def test_get_leverage_structure_short_history_returns_none():
    out = _monitor(_Sess([{"sumOpenInterest": "1", "sumOpenInterestValue": "1"}] * 10,
                         [{"buyVol": "1", "sellVol": "1"}] * 3, [[0, 0, 0, 0, "1"]] * 3)
                   ).get_leverage_structure()
    assert out == {"oi24_coin": None, "oi24_usd": None, "oi4h_coin": None,
                   "price4h": None, "taker4h": None}


def test_get_leverage_structure_network_error_is_none():
    class Boom:
        def get(self, *a, **k):
            raise ConnectionError("x")
    out = _monitor(Boom()).get_leverage_structure()
    assert all(v is None for v in out.values())
