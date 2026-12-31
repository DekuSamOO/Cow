"""抓蟲 G2（2026-12-31）：鏈上指標各帶日期、OI 空快照不算更新、K 線抓取失敗要回報。不連網。"""
import sys
from datetime import datetime, timedelta, timezone

import pytest

import collector.btc_price_collector as c
from core.bottom_floors import compute_all_bottom_estimates
from service import bottom_metrics as bm
from service import market_snapshot as ms


def _day(n):
    return (datetime.now(timezone.utc).date() - timedelta(days=n)).isoformat()


# ---------- C2-01 ----------
def test_each_old_metric_is_listed_with_its_own_date(monkeypatch):
    raw = {"cvdd": {_day(1): 1.0}, "balanced_price": {_day(3): 2.0},
           "sopr": {_day(12): 0.5, _day(10): 1.1}, "mvrv_zscore": {_day(7): 0.3}, "realized_price": {}}
    monkeypatch.setattr(bm, "fetch_bottom_metrics", lambda force=False: raw)
    out = bm.get_latest_bottom_metrics()
    assert out["asof"] == _day(1) and out["stale"] == {"sopr": _day(10)}     # 晚 7 天是免費版常態，不提醒
    assert out["dates"] == {"cvdd": _day(1), "balanced_price": _day(3), "sopr": _day(10), "mvrv_zscore": _day(7)}
    assert out["sopr"] == 1.1 and out["realized_price"] is None      # 值照舊回傳，計分不變


def test_date_text_groups_same_day():
    assert bm.format_metric_dates({"sopr": "2026-12-24", "cvdd": "2026-12-20", "mvrv_zscore": "2026-12-24"}) == \
        "CVDD 到 2026-12-20；SOPR、MVRV-Z 到 2026-12-24"
    assert bm.format_metric_dates({}) == bm.format_metric_dates(None) == ""


def test_bottom_eval_passes_dates_through():
    out = compute_all_bottom_estimates(77777, onchain={"cvdd": 30000.0, "dates": {"cvdd": "2026-12-01"}})
    assert out["onchain_dates"] == {"cvdd": "2026-12-01"}
    assert compute_all_bottom_estimates(77777)["onchain_dates"] == {}


def test_line_card_shows_stale_metrics():
    from service.notification.builders import build_flex_message
    from tests.test_flex_size import _minimal_summary
    s = _minimal_summary()
    assert "鏈上指標過舊" not in str(build_flex_message(s))
    s["onchain_stale_text"] = "SOPR 停在 2026-12-24"
    assert "鏈上指標過舊：SOPR 停在 2026-12-24" in str(build_flex_message(s))


# ---------- C2-02 ----------
@pytest.mark.parametrize("hist, want", [
    ({0: None, 3: 5.0}, 3), ({0: 5.0, 3: 5.0}, 0), ({0: None}, None), ({}, None)])
def test_snapshot_without_oi_is_not_fresh(monkeypatch, hist, want):
    monkeypatch.setattr(ms, "_load", lambda: {_day(n): {"oi_btc": v, "price": 1} for n, v in hist.items()})
    assert ms.get_snapshot_staleness_days() == want


# ---------- C2-03 ----------
def test_fetch_failure_differs_from_up_to_date(monkeypatch, tmp_path):
    monkeypatch.setattr(c, "DB_DIR", str(tmp_path))
    monkeypatch.setattr(c, "get_last_open_time", lambda y: None)

    def boom(*a):
        raise RuntimeError("451")
    monkeypatch.setattr(c, "_binance_klines", boom)
    assert c.collect_year(2026) is None
    monkeypatch.setattr(c, "_binance_klines", lambda *a: [])
    assert c.collect_year(2026) == 0


@pytest.mark.parametrize("push", [True, False])
def test_failed_year_still_pushes_the_rest_then_exits_1(monkeypatch, push):
    done = []
    monkeypatch.setattr(c, "collect_year", lambda y: None if y == 2025 else 3)
    monkeypatch.setattr(c, "snapshot_market_state", lambda: done.append("snap"))
    monkeypatch.setattr(c, "git_push", lambda: done.append("push") or True)
    this_year = datetime.now(timezone.utc).year
    monkeypatch.setattr(sys, "argv", ["x", "--from-year", str(min(2025, this_year))] + (["--push"] if push else []))
    with pytest.raises(SystemExit) as e:
        c.main()
    assert e.value.code == 1 and done == (["snap", "push"] if push else ["snap"])
