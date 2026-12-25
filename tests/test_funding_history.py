"""service/funding_history 版控近期檔（db/funding_rate_recent.csv）與新鮮度守門。

背景（2026-12-25）：雲端打 fapi 回 451、db/cache/ 不進版控，日均資費在雲端一直取不到。
不打網路：`_fetch_since` 一律換掉；路徑一律指到 tmp_path。
"""
import os
import sys

import pandas as pd
import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from service import funding_history as fh  # noqa: E402

_EMPTY = pd.DataFrame(columns=["date", "fundingRate"])


def _today():
    return pd.Timestamp.now(tz="UTC").tz_localize(None).normalize()


def _hist(last_day_ago=0, days=30, rate=0.01):
    """每天 00/08/16 三筆，最後一筆＝last_day_ago 天前的 00:00（collector 01:00 UTC 抓到的樣子）。"""
    end = _today() - pd.Timedelta(days=last_day_ago)
    idx = pd.date_range(end - pd.Timedelta(days=days), end, freq="8h")
    return pd.DataFrame({"date": idx, "fundingRate": [rate] * len(idx)})


@pytest.fixture
def env(tmp_path, monkeypatch):
    monkeypatch.setattr(fh, "CACHE_PATH", str(tmp_path / "cache" / "full.csv"))
    monkeypatch.setattr(fh, "RECENT_PATH", str(tmp_path / "recent.csv"))
    monkeypatch.setattr(fh, "_mem_cache", {"ts": 0.0, "series": None})
    monkeypatch.setattr(fh, "_fetch_since", lambda *a, **k: _EMPTY.copy())   # 預設＝雲端 451
    return tmp_path


def test_cloud_reads_versioned_file_when_api_blocked(env):
    _hist(rate=0.02).to_csv(fh.RECENT_PATH, index=False)
    assert fh.funding_8h_daily_mean() == pytest.approx(0.02)
    hist = fh.funding_ann_hist(window=10)
    assert len(hist) == 10 and hist[-1] == pytest.approx(0.02 * 3 * 365)
    assert not os.path.exists(fh.CACHE_PATH)      # 近期檔不得寫進全史快取


def test_stale_boundary_sits_between_collector_and_first_push(env, monkeypatch):
    """最後一筆是 D 日 00:00：D+1 01:00 UTC（collector 還沒推）可用；
    D+1 01:30 UTC（漏跑當天第一場推播）不可用。"""
    _hist(last_day_ago=0).to_csv(fh.RECENT_PATH, index=False)
    s = fh.load_funding_ann_daily()
    real = pd.Timestamp

    class _TS(real):
        @classmethod
        def now(cls, tz=None):
            return real(_TS.fixed, tz=tz)

    monkeypatch.setattr(fh.pd, "Timestamp", _TS)
    _TS.fixed = s.index[-1] + pd.Timedelta(hours=25)
    assert not fh._is_stale(s)
    _TS.fixed = s.index[-1] + pd.Timedelta(hours=25, minutes=30)
    assert fh._is_stale(s)


def test_unfinished_day_uses_last_three_not_single_reading(env):
    """今天只有 00:00 一筆（−0.03），前兩筆 0.01／0.02 → 取三筆均值 0，不是 −0.03；昨天日均不變。"""
    df = _hist(rate=0.01)
    df.loc[df.index[-3:], "fundingRate"] = [0.01, 0.02, -0.03]
    df.to_csv(fh.RECENT_PATH, index=False)
    assert fh.funding_8h_daily_mean() == pytest.approx(0.0)
    hist = fh.funding_ann_hist()
    assert hist[-1] == pytest.approx(0.0)
    assert hist[-2] == pytest.approx((0.01 + 0.01 + 0.02) / 3 * 3 * 365)


def test_finished_day_is_plain_daily_mean(env):
    """當日三筆都在 → 就是那三筆的均值，不受近三筆規則影響。"""
    d = _today()
    idx = [d - pd.Timedelta(hours=8), d, d + pd.Timedelta(hours=8), d + pd.Timedelta(hours=16)]
    pd.DataFrame({"date": idx, "fundingRate": [0.9, 0.01, 0.02, 0.06]}).to_csv(fh.RECENT_PATH, index=False)
    assert fh.funding_8h_daily_mean() == pytest.approx(0.03)


def test_stale_file_returns_none_instead_of_old_value(env):
    _hist(last_day_ago=3).to_csv(fh.RECENT_PATH, index=False)
    assert fh.funding_8h_daily_mean() is None
    assert fh.funding_ann_hist() == []


def test_stale_local_cache_is_also_rejected(env):
    """本機快取停更（fapi 被擋數天）同樣不得拿舊值頂替。"""
    os.makedirs(os.path.dirname(fh.CACHE_PATH))
    _hist(last_day_ago=5).to_csv(fh.CACHE_PATH, index=False)
    assert fh.funding_8h_daily_mean() is None


def test_backtest_path_never_gets_truncated_recent_file(env):
    """refresh=False（回測／校準）只讀全史快取：沒有就回空，不可拿近期檔頂替。"""
    _hist().to_csv(fh.RECENT_PATH, index=False)
    assert fh.load_funding_ann_daily(refresh=False).empty


def test_no_file_at_all(env):
    assert fh.funding_8h_daily_mean() is None
    assert fh.funding_ann_hist() == []
    assert fh.export_recent() is None and not os.path.exists(fh.RECENT_PATH)


def test_export_trims_and_does_not_rewrite_without_new_data(env, monkeypatch):
    full = _hist(days=1200)
    monkeypatch.setattr(fh, "_fetch_since", lambda *a, **k: full.copy())
    assert fh.export_recent() == full["date"].iloc[-1]
    out = fh._read_cache(fh.RECENT_PATH)
    assert out["date"].iloc[0] == _today() - pd.Timedelta(days=fh._RECENT_DAYS)
    assert len(fh._read_cache()) == len(full)     # 全史快取不受裁切影響
    before = open(fh.RECENT_PATH, "rb").read()
    monkeypatch.setattr(fh, "_fetch_since", lambda *a, **k: _EMPTY.copy())
    assert fh.export_recent() is None
    assert open(fh.RECENT_PATH, "rb").read() == before


def test_new_machine_rebuild_starts_from_full_history(env, monkeypatch):
    """新機器沒有全史快取、但 repo 帶著近期檔：重建要從 HISTORY_START 起，不可從近期檔末日接。"""
    _hist().to_csv(fh.RECENT_PATH, index=False)
    seen = {}

    def fake(start_ms, symbol="BTCUSDT"):
        seen["start"] = pd.Timestamp(start_ms, unit="ms")
        return _EMPTY.copy()

    monkeypatch.setattr(fh, "_fetch_since", fake)
    fh.load_funding_ann_daily()
    assert seen["start"] == pd.Timestamp(fh.HISTORY_START)


def test_shipped_recent_file_is_versioned_and_covers_longest_window():
    path = os.path.join(fh._COW, "db", "funding_rate_recent.csv")
    df = fh._read_cache(path)
    assert (df["date"].iloc[-1] - df["date"].iloc[0]).days >= 900
    assert df["fundingRate"].abs().max() < 1      # 單位 %/8h；若誤存原始小數或再乘 100 會離譜
    assert df["fundingRate"].abs().median() > 0.0005
