# -*- coding: utf-8 -*-
"""公開執行紀錄與狀態檔不可含防守數字（repo 是 public，Actions log 與 artifact 任何人可看）。離線，數字一律顯假值。"""
import hashlib
import hmac
import json
import re

import pytest

from tests.test_eight_fixes_20261227 import GAP, LADDER, LOW, pa  # noqa: F401  （pa 是 fixture）

SECRET = {LOW, LOW + GAP} | {float(x) for row in LADDER for x in row if isinstance(x, float) and x >= 1000}


def _leaked(text):
    nums = {float(n.replace(",", "")) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text)}
    return nums & SECRET


def test_checker_catches_every_format():
    """檢查器本身要抓得到：有無千分位、有無小數。"""
    assert _leaked("$99,999，") and _leaked("99999") and _leaked("99999.0") and not _leaked("$99,998")


def test_price_alert_log_has_no_defense_numbers(pa, capsys):  # noqa: F811
    """把每條分支都走一遍，每場的輸出都不可含防守價、重新武裝價、階梯觸發價與強平價。"""
    steps = [(LOW + 2_000, 0, "未觸及防守門檻"), (LOW - 100, 1, "防守事件"), (88_000.0, 2.1, "防守階梯到價"),
             (LOW + 100, 3.5, "決策窗"), (55_000.0, 4, "事前保險絲"), (LOW - 100, 26, "決策窗屆滿"),
             (LOW - 100, 27, "事件已收尾"), (LOW + GAP + 50, 28, "重新武裝")]
    for price, hours, marker in steps:
        pa.run(price, hours)
        out = "".join(capsys.readouterr())
        assert marker in out, (marker, out)               # 分支真的有走到
        assert not _leaked(out), (marker, _leaked(out))


def test_push_failure_log_has_no_defense_numbers(pa, capsys, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GITHUB_ACTIONS", "true")          # 失敗標記檔只在 Actions 寫；推播都是替身，另設 DRY_RUN 雙保險
    monkeypatch.setenv("DRY_RUN", "1")
    pa.notify_defense_line = lambda p, **k: {"line": False}
    pa.run(LOW - 100, 0)
    pa.notify_defense_line = lambda p, **k: {"line": True}
    pa.run(LOW - 100, 1)
    pa.notify_defense_tier = lambda p, hits: False
    pa.run(77_000.0, 2)
    out = "".join(capsys.readouterr()) + (pa.tmp / "line_send_failures.txt").read_text(encoding="utf-8")
    assert "失敗" in out and not _leaked(out)


# ── 狀態檔 alert_state.json（公開 artifact，保留 90 天）──
def _numbers(obj):
    """狀態檔裡所有數值（不看代號字串裡剛好連在一起的數字）。"""
    if isinstance(obj, dict):
        return {n for v in obj.values() for n in _numbers(v)}
    if isinstance(obj, list):
        return {n for v in obj for n in _numbers(v)}
    if isinstance(obj, bool) or obj is None:
        return set()
    try:
        return {float(obj)}
    except ValueError:
        return set()


@pytest.fixture
def token(monkeypatch):
    monkeypatch.delenv("DEFENSE_LINE_CHANNEL_ACCESS_TOKEN", raising=False)
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token-for-test")


def test_state_file_has_no_defense_numbers(pa, token):  # noqa: F811
    """整段防守事件走一遍，每場存下的狀態都不可含防守數字；已通知的階仍不重推。"""
    for price, hours in ((LOW - 100, 0), (88_000.0, 1.2), (87_000.0, 2.2), (77_000.0, 3.2), (76_000.0, 27)):
        st = pa.run(price, hours)
        assert not _numbers(st) & SECRET, st
        assert not _leaked(json.dumps({k: v for k, v in st.items() if k != "defense_tiers_notified"})), st      # 夾在文字裡的也抓
    assert len(st["defense_tiers_notified"]) == 2
    assert [v for k, v in pa.sent if k == "tier"] == [[1], [2]]


def test_state_file_is_clean_when_first_alert_is_already_below_a_tier(pa, token):  # noqa: F811
    """首響當下就已跌破第 1 階：這條路徑另外記錄，也不可存價格。"""
    st = pa.run(88_000.0, 0)
    assert len(st["defense_tiers_notified"]) == 1 and not _numbers(st) & SECRET, st


def test_tier_ids_cannot_be_enumerated_without_the_token(pa, token):  # noqa: F811
    """價格就那幾萬種，沒有金鑰的雜湊一試就出來：代號必須跟金鑰有關。"""
    pa.run(77_000.0, 0)
    ids = set(pa.run(77_000.0, 1.2)["defense_tiers_notified"])
    assert len(ids) == 2
    for x in (88_888.0, 77_777.0):
        for s in (f"{x}", f"{x:.0f}", f"{x:.2f}"):
            for h in (hashlib.sha256(s.encode()).hexdigest(), hmac.new(b"", s.encode(), "sha256").hexdigest()):
                assert not any(h.startswith(i) or i in h for i in ids)


def test_defense_channel_token_is_preferred_and_enough(pa, monkeypatch):  # noqa: F811
    """只有防守專用金鑰也要能用；兩把都有時用防守那把（日常那把換掉不影響）。"""
    monkeypatch.setenv("DEFENSE_LINE_CHANNEL_ACCESS_TOKEN", "fake-defense-token")
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "")
    a = pa._tier_id(88_888.0)
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token-for-test")
    assert pa._tier_id(88_888.0) == a != pa._tier_id(77_777.0)


def test_no_token_never_stores_a_guessable_id(pa, monkeypatch):  # noqa: F811
    monkeypatch.setenv("DEFENSE_LINE_CHANNEL_ACCESS_TOKEN", "")
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "")
    assert pa._tier_id(88_888.0) != hmac.new(b"", b"88888.00", hashlib.sha256).hexdigest()[:16]
    assert pa._tier_id(88_888.0) == pa._tier_id(88_888.0)            # 同一場內仍要一致


def test_same_price_tiers_are_stored_once(pa, token):  # noqa: F811
    pa.DEFENSE_LADDER = (LADDER[0], LADDER[0], LADDER[1])
    assert len(pa.run(88_000.0, 0)["defense_tiers_notified"]) == 1


def test_ladder_changed_during_event_is_pushed_again(pa, token):  # noqa: F811
    """事件中重算階梯：新的觸發價沒通知過，照樣要推（存「第幾階」就會漏）。"""
    pa.run(LOW - 100, 0)
    pa.run(88_000.0, 1.2)
    pa.DEFENSE_LADDER = ((88_500.0, "範例動作A", 0.1, 11_111.0, ""),) + tuple(LADDER[1:])
    pa.run(88_000.0, 1.5)
    pa.run(88_000.0, 1.7)
    assert [v for k, v in pa.sent if k == "tier"] == [[1], [1]]


def test_old_state_with_prices_is_converted_without_repush(pa, token):  # noqa: F811
    """換版當下事件還在進行：舊狀態檔存的是價格 → 不重推，而且這一場就換成代號（價格在線上、沒推播也一樣）。"""
    for price in (88_000.0, LOW + 100):
        (pa.tmp / "alert_state.json").write_text(json.dumps({
            "armed_defense": False, "defense_event_start": "2026-07-14T03:00:00+00:00", "defense_reminder_idx": 0,
            "defense_window_closed": False, "defense_tiers_notified": [88_888.0]}))
        st = pa.run(price, 0.5)
        assert pa.sent == [] and len(st["defense_tiers_notified"]) == 1 and not _numbers(st) & SECRET, st


def test_token_changed_during_event_only_repeats_once(pa, token, monkeypatch):  # noqa: F811
    """事件中換金鑰：代號對不起來 → 多推一次（寧可重複、不可漏），之後不再重推。"""
    pa.run(LOW - 100, 0)
    pa.run(88_000.0, 1.2)
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "another-fake-token")
    pa.run(88_000.0, 1.5)
    pa.run(88_000.0, 1.7)
    assert [v for k, v in pa.sent if k == "tier"] == [[1], [1]]
