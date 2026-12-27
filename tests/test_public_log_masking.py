# -*- coding: utf-8 -*-
"""公開執行紀錄不可印出防守數字（repo 是 public，Actions log 任何人可看）。離線，數字一律顯假值。"""
import re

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
