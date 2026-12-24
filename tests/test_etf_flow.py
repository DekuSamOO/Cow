"""service/etf_flow._summarize 單元測試 — 重點：佔位 0.0 不打斷連續流出/流入 streak。"""
from service import etf_flow
from service.etf_flow import _parse_html_to_daily, _summarize


def test_placeholder_zero_latest_does_not_break_outflow_streak():
    # 真實情境重現：一串流出，最新日是 Farside 佔位 0.0（06-30）
    data = {
        "2026-06-24": -469.0, "2026-06-25": -691.7, "2026-06-26": -444.5,
        "2026-06-29": -231.0, "2026-06-30": 0.0,
    }
    s = _summarize(data)
    # 0.0 被過濾 → latest 應為 06-29 的真實流出、streak 涵蓋全部 4 個流出日
    assert s["latest_date"] == "2026-06-29"
    assert s["latest"] == -231.0
    assert s["consecutive_outflow_days"] == 4
    assert s["consecutive_inflow_days"] == 0
    assert s["n"] == 4                      # 0.0 不計入


def test_zero_in_middle_spans_streak():
    # 0.0 夾在流出串中間 → 過濾後 streak 應跨越
    data = {"2026-06-01": -100.0, "2026-06-02": 0.0, "2026-06-03": -50.0}
    s = _summarize(data)
    assert s["consecutive_outflow_days"] == 2
    assert s["latest"] == -50.0


def test_inflow_streak_and_cum5d():
    data = {f"2026-06-1{i}": v for i, v in enumerate([10.0, 20.0, 30.0, 40.0, 50.0])}
    s = _summarize(data)
    assert s["consecutive_inflow_days"] == 5
    assert s["consecutive_outflow_days"] == 0
    assert s["cum_5d"] == 150.0


def test_all_zero_or_empty_is_no_data():
    assert _summarize({})["n"] == 0
    z = _summarize({"2026-06-30": 0.0, "2026-06-29": 0.0})
    assert z["n"] == 0 and z["latest"] is None and z["consecutive_outflow_days"] == 0


# ── 沒出齊的日子不採用（數字取自 Farside 2026-12 真實頁面）────────────────────────
_FUNDS = ("IBIT", "FBTC", "BITB", "TBIT", "GBTC", "BTC", "NEW")
_FULL = [
    ("15 Dec 2026", "(140.7)", "(111.4)", "0.0", "0.0", "0.0", "0.0", "-", "(250.8)"),
    ("16 Dec 2026", "(120.8)", "(137.9)", "0.0", "0.0", "(22.9)", "0.0", "-", "(281.6)"),
    ("17 Dec 2026", "(36.4)", "(33.0)", "(7.5)", "0.0", "(62.1)", "47.0", "-", "(89.4)"),
    ("18 Dec 2026", "18.6", "3.0", "0.0", "0.0", "0.0", "0.0", "-", "12.6"),
]
_PARTIAL_1221 = ("21 Dec 2026", "-", "-", "1.0", "-", "0.0", "8.7", "-", "9.7")
_FINAL_1221 = ("21 Dec 2026", "(102.0)", "(100.8)", "1.0", "(23.5)", "0.0", "8.7", "-", "(216.6)")
_BLANK_1222 = ("22 Dec 2026", "-", "-", "-", "-", "-", "-", "-", "0.0")


def _page(*rows):
    head = "".join(f"<th>{c}</th>" for c in ("Date", *_FUNDS, "Total"))
    body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def test_partial_latest_day_not_adopted():
    # IBIT／FBTC 還沒出：Total 顯示 +9.7，定案其實是 −216.6 → 不採用，最新停在 12-18
    out, pending = _parse_html_to_daily(_page(*_FULL, _PARTIAL_1221))
    assert pending == {"2026-12-21"} and max(out) == "2026-12-18"


def test_complete_latest_day_adopted_and_blank_next_day_pending():
    # 從沒公布過數字的基金（NEW）不算缺；隔天整列空白＝還沒開始公布
    out, pending = _parse_html_to_daily(_page(*_FULL, _FINAL_1221, _BLANK_1222))
    assert out["2026-12-21"] == -216.6 and pending == {"2026-12-22"}


def test_small_fund_missing_does_not_block_older_days():
    # TBIT 12-21 一直沒補、12-22 已有新數字 → 12-21 照用，只有最新的 12-22 不採用
    late = ("21 Dec 2026", "(102.0)", "(100.8)", "1.0", "-", "0.0", "8.7", "-", "(193.1)")
    nxt = ("22 Dec 2026", "-", "-", "(45.0)", "-", "0.0", "0.0", "-", "(45.0)")
    out, pending = _parse_html_to_daily(_page(*_FULL, late, nxt))
    assert out["2026-12-21"] == -193.1 and pending == {"2026-12-22"}


def test_delisted_fund_stops_blocking():
    # 某基金下市後一路「-」：超過 5 個交易日就不再列入檢查
    rows = [(f"{d:02d} Dec 2026", "10.0", "1.0", "0.0", "5.0" if d == 1 else "-", "0.0", "0.0", "-", "11.0")
            for d in (1, 2, 3, 4, 7, 8, 9)]
    assert _parse_html_to_daily(_page(*rows[:-1]))[1] == {"2026-12-08"}
    assert _parse_html_to_daily(_page(*rows))[1] == set()


def test_fetch_removes_partial_value_already_cached(monkeypatch):
    # 快取裡已存了半成品（舊版寫入）→ 清掉，不可留著當定案
    saved = {}
    monkeypatch.setattr(etf_flow, "_load", lambda: {"data": {"2026-12-21": 9.7, "2024-01-11": 655.3}})
    monkeypatch.setattr(etf_flow, "_save", saved.update)
    monkeypatch.setattr(etf_flow, "safe_get", lambda *a, **k: type("R", (), {
        "text": _page(*_FULL, _PARTIAL_1221)})())
    data = etf_flow.fetch_etf_flow(force=True)
    assert "2026-12-21" not in data and "2026-12-21" not in saved["data"]
    assert data["2024-01-11"] == 655.3 and data["2026-12-18"] == 12.6
