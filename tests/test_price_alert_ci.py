# -*- coding: utf-8 -*-
"""公開紀錄與 artifact 不可看出「哪一場觸發防守」：對照當時行情就推得出防守價範圍。離線，數字一律顯假值。"""
import json
import os
import re
import shutil
import subprocess
import sys
import time

import pytest

import scripts.price_alert_ci as ci
from tests.test_eight_fixes_20261227 import GAP, LOW, pa  # noqa: F401  （pa 是 fixture）

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARMED = {"last_defense_date": None, "armed_defense": True, "last_check_at": "2026-07-14T03:00:00+00:00"}
EVENT = dict(ARMED, armed_defense=False, defense_event_start="2026-07-14T03:00:00+00:00", defense_reminder_idx=2,
             defense_window_closed=False, defense_tiers_notified=["a" * 16, "b" * 16], prereg_fuse_notified=True)


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(ci, "ROOT", str(tmp_path))
    monkeypatch.setenv(ci.KEY_ENV, "fake-token-for-test")
    monkeypatch.setattr(ci, "SLOT_SEC", 0.01)
    return tmp_path


def _seal(box, state, log=b"x"):
    (box / ci.STATE).write_text(json.dumps(state))
    (box / ci.LOG).write_bytes(log)
    rc = ci.seal()
    return rc, {n: (box / (n + ".enc")).read_bytes() for n in (ci.STATE, ci.LOG) if (box / (n + ".enc")).exists()}


def test_seal_then_open_gives_the_same_state(box):
    rc, enc = _seal(box, EVENT)
    assert rc == 0 and set(enc) == {ci.STATE, ci.LOG} and b"defense" not in enc[ci.STATE]
    (box / ci.STATE).unlink()
    assert ci.open_state() == 0
    assert json.loads((box / ci.STATE).read_text()) == EVENT
    assert not list(box.glob("*.enc"))                    # 舊的加密檔不可留到這場又被上傳


def test_file_size_does_not_tell_whether_there_was_an_event(box):
    """紀錄長短、狀態欄位多少，加密後大小都一樣（紀錄超長只留尾端）。"""
    sizes = [{n: len(b) for n, b in _seal(box, s, log)[1].items()}
             for s, log in ((ARMED, b"short"), (EVENT, "很長".encode() * 5_000), (EVENT, b"z" * 200_000))]
    assert sizes[0] == sizes[1] == sizes[2]


def test_changed_key_starts_from_empty_state_and_reports(box, monkeypatch, capsys):
    """試很多把錯的金鑰：約 1/256 的機率 openssl 會「解開」成亂碼，也必須認得出來。"""
    _, enc = _seal(box, EVENT)
    monkeypatch.setattr(ci, "crypt", lambda data, decrypt=False: b"\x93garbage")
    (box / (ci.STATE + ".enc")).write_bytes(enc[ci.STATE])
    assert ci.open_state() == ci.KEY_CHANGED and not (box / ci.STATE).exists()
    monkeypatch.undo()
    monkeypatch.setattr(ci, "ROOT", str(box))
    monkeypatch.setenv(ci.KEY_ENV, "another-key")
    (box / (ci.STATE + ".enc")).write_bytes(enc[ci.STATE])
    assert ci.open_state() == ci.KEY_CHANGED and not (box / ci.STATE).exists()


@pytest.mark.parametrize("broken", ["no_key", "no_openssl"])
def test_cannot_decrypt_here_is_not_a_changed_key(box, monkeypatch, broken):
    """這台沒有金鑰或 openssl＝還原失敗（不上傳、保住好的那份），不可當成換金鑰從空狀態蓋過去。"""
    _seal(box, EVENT)
    monkeypatch.setenv(ci.KEY_ENV, "") if broken == "no_key" else monkeypatch.setattr(ci, "_openssl", lambda: None)
    assert ci.open_state() not in (0, ci.KEY_CHANGED) and not (box / ci.STATE).exists()


@pytest.mark.parametrize("broken", ["no_key", "no_openssl"])
def test_never_uploads_plain_state_when_encryption_fails(box, monkeypatch, broken):
    _seal(box, ARMED)                                     # 先留下前一場的加密檔
    monkeypatch.setenv(ci.KEY_ENV, "") if broken == "no_key" else monkeypatch.setattr(ci, "_openssl", lambda: None)
    rc, enc = _seal(box, EVENT)
    assert rc == 1 and enc == {}


def test_old_plain_state_is_still_readable(box):
    (box / ci.STATE).write_text(json.dumps(EVENT))
    assert ci.open_state() == 0 and json.loads((box / ci.STATE).read_text()) == EVENT


@pytest.mark.parametrize("rc", [0, 1])
def test_run_hides_everything_but_public_lines(box, capfd, rc):
    """print、logging、traceback、子行程的輸出都不可漏到公開紀錄。"""
    (box / "scripts").mkdir()
    (box / "scripts" / "price_alert.py").write_text(
        "import logging, os, subprocess, sys\nlogging.basicConfig()\nprint('SECRET-print')\nlogging.warning('SECRET-log')\n"
        "sys.stdout.flush()\nsubprocess.run([sys.executable, '-c', 'print(\"SECRET-child\")'])\n"
        "open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'alert_public.log'), 'w', encoding='utf-8').write('公開行\\n')\n"
        + ("raise ValueError('SECRET-trace')\n" if rc else ""), encoding="utf-8")
    assert ci.run() == rc
    out = "".join(capfd.readouterr())
    log = (box / ci.LOG).read_text(encoding="utf-8", errors="replace")
    assert "公開行" in out and "SECRET" not in out and ("異常" in out) is bool(rc)
    for w in ("print", "log", "child") + (("trace",) if rc else ()):
        assert "SECRET-" + w in log


@pytest.mark.parametrize("rc", [0, 1])
def test_step_duration_is_the_same_for_fast_and_slow_runs(box, monkeypatch, capfd, rc):
    """首響那場要多抓一分半的資料；步驟起訖時間是公開的，每場都要補到同樣長。"""
    monkeypatch.setattr(ci, "SLOT_SEC", 4.0)
    (box / "scripts").mkdir()
    took = []
    for busy in (0, 2):
        (box / "scripts" / "price_alert.py").write_text("import sys, time\ntime.sleep(%d)\nsys.exit(%d)\n" % (busy, rc))
        t0 = time.monotonic()
        assert ci.run() == rc
        took.append(time.monotonic() - t0)
    assert all(3.9 <= t <= 4.8 for t in took), took


def test_slot_leaves_room_for_the_slowest_first_alert(pa):  # noqa: F811
    assert ci.SLOT_SEC >= pa.FUSE2_TIMEOUT_SEC + 60


def test_fuse2_fetch_has_a_time_limit(monkeypatch):
    """取數卡住時照推警報、寫「無法判定」；真的跑一次腳本結尾，確認不會等卡住的執行緒。"""
    code = ("import sys, time, types\n"
            "m = types.ModuleType('scripts.daily_line_notify')\n"
            "def slow(**k):\n    from concurrent.futures import ThreadPoolExecutor\n    ThreadPoolExecutor(1).submit(time.sleep, 30).result()\n"
            "m.get_decision_data = slow\nsys.modules['scripts.daily_line_notify'] = m\n"
            "import scripts.price_alert as pa\npa.FUSE2_TIMEOUT_SEC = 0.5\n"
            "pa.main = lambda: print(pa._fuse2_line_live())\npa._run_and_exit()\n")
    t0 = time.monotonic()
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, timeout=60,
                       env=dict(os.environ, PYTHONPATH=ROOT, PYTHONUTF8="1", DRY_RUN="1"))
    out = r.stdout.decode("utf-8")
    assert r.returncode == 0 and "無法判定" in out and "視同亮" in out, r.stderr.decode("utf-8", "replace")[-500:]
    assert time.monotonic() - t0 < 25


@pytest.mark.parametrize("fail_at", [None, 1, 2, 3, 4])
def test_public_lines_are_the_same_with_or_without_event(pa, monkeypatch, fail_at):  # noqa: F811
    """同一段行情，防守線設高（整段觸發）或設低（從未觸發），公開的內容必須一字不差。

    某一場抓不到區間最低價時，下一場的取樣起點會因武裝與否而不同，所以起點、區間最低價、失敗訊息（含網址）都不可公開。"""
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("DRY_RUN", "1")
    seen, kinds = [], []
    for low in (LOW, 1_000.0):
        pa.ALERT_PRICE_LOW, pa.PREREG_PESSIMISTIC_FLOOR = low, 55_555.0 if low == LOW else 500.0
        pa.sent.clear()
        for f in ("alert_state.json", "public.log"):
            (pa.tmp / f).unlink(missing_ok=True)
        price, nth = [0.0], [0]

        def get(url, params=None, **k):
            if "candles" not in url:
                return _Resp(price[0])
            if nth[0] == fail_at:
                raise OSError(f"500 Server Error for url: {url}?start={params['start']}")
            hours = (pa.datetime.fromisoformat(params["end"]) - pa.datetime.fromisoformat(params["start"])).total_seconds() / 3600
            return _Resp(price[0], [[0, price[0] - hours]])          # 區間越長，最低價越低
        monkeypatch.setattr(pa, "safe_get", get)
        monkeypatch.setattr(pa, "fetch_btc_price", pa.real_fetch)
        monkeypatch.setattr(pa, "fetch_window_low", pa.real_window_low)
        for nth[0], (p, h) in enumerate(((LOW - 100, 0), (88_000.0, 1.2), (LOW + 100, 3), (54_000.0, 4), (LOW - 100, 26), (LOW + GAP + 50, 28))):
            price[0] = p
            pa.run(None, h)
        seen.append((pa.tmp / "public.log").read_text(encoding="utf-8"))
        kinds.append({k for k, _ in pa.sent})
    assert seen[0] == seen[1] and seen[0].count("BTC 現價") == 6 and len(seen[0].splitlines()) == 6
    assert kinds[0] >= {"full", "tier", "fuse"} and kinds[1] == set()          # 兩種情況真的不一樣


class _Resp:
    def __init__(self, price, candles=None):
        self.price, self.candles = price, candles

    def raise_for_status(self):
        pass

    def json(self):
        return self.candles or {"data": {"amount": str(self.price)}}


def test_workflow_only_exposes_encrypted_files():
    yaml = pytest.importorskip("yaml")
    with open(os.path.join(ROOT, ".github", "workflows", "price_alert.yml"), encoding="utf-8") as f:
        steps = yaml.safe_load(f)["jobs"]["check_price"]["steps"]
    up = next(s for s in steps if "upload-artifact" in s.get("uses", ""))
    assert up["with"]["path"].split() == [ci.STATE + ".enc", ci.LOG + ".enc"]
    runs = "\n".join(s.get("run", "") for s in steps)
    assert "price_alert_ci.py run" in runs and not re.search(r"scripts/price_alert\.py|alert_private|cat alert", runs)
    names = [s.get("name") for s in steps]
    seal = steps[names.index("Encrypt alert state")]
    assert names.index("Run Price Alert") < names.index("Encrypt alert state") < steps.index(up)
    assert seal["if"] == up["if"] == "always() && env.STATE_RESTORE_FAILED != '1'" and "continue-on-error" not in seal
    assert "price_alert_ci.py seal" in seal["run"]
    last = steps[names.index("Fail if any LINE push failed")]
    assert steps.index(last) > steps.index(up) and all(x in last["run"] for x in ("STATE_RESTORE_FAILED", "STATE_KEY_CHANGED"))
    for s in (seal, steps[names.index("Restore alert state from latest artifact")]):
        assert ci.KEY_ENV in s["env"]


def _bash():
    if os.name != "nt":
        return shutil.which("bash")
    d = os.path.dirname(shutil.which("git") or "")         # Windows 用 Git 內附的，不用 WSL 的 bash
    tries = [os.path.join(p, "bin", "bash.exe") for p in (os.path.dirname(d), os.path.dirname(os.path.dirname(d)))]
    return next((x for x in tries if os.path.exists(x)), None)


@pytest.mark.skipif(not _bash(), reason="沒有 bash")
@pytest.mark.parametrize("rc,flag", [(0, ""), (3, "STATE_KEY_CHANGED=1"), (1, "STATE_RESTORE_FAILED=1"), (137, "STATE_RESTORE_FAILED=1")])
def test_restore_step_opens_state_and_tells_crash_from_changed_key(tmp_path, rc, flag):
    """真的用 bash 跑 workflow 那一段（gh、unzip、python 換成替身）。解密程式當掉不可當成換金鑰：那會在事件中重推首響。"""
    yaml = pytest.importorskip("yaml")
    with open(os.path.join(ROOT, ".github", "workflows", "price_alert.yml"), encoding="utf-8") as f:
        steps = yaml.safe_load(f)["jobs"]["check_price"]["steps"]
    run = next(s for s in steps if s.get("name") == "Restore alert state from latest artifact")["run"]
    fake = ('gh() { [[ "$2" == *"/zip" ]] || echo "1 2026-12-27T00:00:00Z"; }\nunzip() { :; }\n'
            'python() { echo "$*" >> called; return %d; }\n' % rc)
    r = subprocess.run([_bash(), "--noprofile", "--norc", "-e", "-o", "pipefail", "-c", fake + run], cwd=tmp_path, capture_output=True,
                       env=dict(os.environ, GITHUB_ENV="env.txt", GITHUB_REPOSITORY="x/y"))
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    assert (tmp_path / "called").read_text().split() == ["scripts/price_alert_ci.py", "open"]
    env = tmp_path / "env.txt"
    assert (env.read_text().strip() if env.exists() else "") == flag


# ── 熊市結束網格的強平價（LINE 日報）──
@pytest.mark.parametrize("on_ci", [True, False])
def test_d3_grid_liq_price_is_not_public(monkeypatch, capsys, on_ci):
    import config
    import scripts.daily_line_notify as dln
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token-for-test")
    monkeypatch.setenv("GITHUB_ACTIONS", "true") if on_ci else monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    state, sent, outs = {}, [], []
    monkeypatch.setattr(dln, "_load_escape_state", lambda: dict(state))
    monkeypatch.setattr(dln, "_save_escape_state", lambda s: (state.clear(), state.update(s)))
    monkeypatch.setattr(dln, "send_line_message", lambda m: sent.append(m["text"]))
    monkeypatch.setattr(config, "D3_GRID_LIQ_PRICE", 77_777.0, raising=False)
    for price in (99_999.0, 80_000.0, 79_000.0):          # 未觸發 → 觸發 → 不重複
        dln.maybe_send_d3_grid_buffer_alert({"current_price": price})
        outs.append(capsys.readouterr().out)
    assert len(sent) == 1 and "77,777" in sent[0]
    assert not re.search(r"77,?777|85,?55", json.dumps(state)) and any(k.startswith("d3_grid_buffer_triggered@") for k in state)
    if on_ci:
        assert len(set(outs)) == 1 and not re.search(r"\d{2},?\d{3}", outs[0])      # 觸發與否、數字都看不出來
    else:
        assert "77,777" in outs[0]
    monkeypatch.setattr(config, "D3_GRID_LIQ_PRICE", 76_000.0, raising=False)       # 換新一輪網格 → 重新武裝
    dln.maybe_send_d3_grid_buffer_alert({"current_price": 79_000.0})
    assert len(sent) == 2
