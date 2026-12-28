"""每日收集器：推送失敗要讓排程看得到（結束碼非 0）。"""
import subprocess
import sys

import pytest

import collector.btc_price_collector as c


def _git(repo, *a):
    return subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True, text=True).stdout


@pytest.fixture
def repo(tmp_path, monkeypatch):
    remote, work = tmp_path / "remote.git", tmp_path / "repo"
    subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True, capture_output=True)
    subprocess.run(["git", "init", "-q", str(work)], check=True, capture_output=True)
    for k, v in (("user.name", "t"), ("user.email", "t@example.test"), ("core.hooksPath", "none")):
        _git(work, "config", k, v)
    _git(work, "remote", "add", "origin", str(remote))
    (work / "db").mkdir()
    (work / "db" / "a.db").write_text("1")
    _git(work, "add", "db")
    _git(work, "commit", "-qm", "init")
    monkeypatch.setattr(c, "_REPO_ROOT", str(work))
    monkeypatch.setattr(c.time, "sleep", lambda s: None)
    return work


def test_push_ok_and_no_change_are_success(repo):
    (repo / "db" / "a.db").write_text("2")
    assert c.git_push() is True
    assert c.git_push() is True          # 沒有新變更


def test_push_all_failed_returns_false_but_keeps_commit(repo, tmp_path):
    _git(repo, "remote", "set-url", "origin", str(tmp_path / "missing.git"))
    (repo / "db" / "a.db").write_text("2")
    assert c.git_push() is False
    assert _git(repo, "log", "-1", "--format=%s").startswith("data:")


def test_git_error_returns_false(repo, tmp_path, monkeypatch):
    monkeypatch.setattr(c, "_REPO_ROOT", str(tmp_path / "not_a_repo"))
    assert c.git_push() is False


@pytest.mark.parametrize("ok, code", [(True, None), (False, 1)])
def test_main_exit_code(monkeypatch, ok, code):
    monkeypatch.setattr(c, "collect_year", lambda y: 0)
    monkeypatch.setattr(c, "snapshot_market_state", lambda: None)
    monkeypatch.setattr(c, "git_push", lambda: ok)
    monkeypatch.setattr(sys, "argv", ["x", "--year", "2026", "--push"])
    if code is None:
        c.main()
    else:
        with pytest.raises(SystemExit) as e:
            c.main()
        assert e.value.code == code
