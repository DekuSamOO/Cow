"""總經旗標：FRED 抓不到時不可當成「就業弱」加分（2026-12-24 紅隊 C5-8）。"""
from core.relative_high import _score_macro
from core.relative_low import _score_macro_low
from service.macro_events import build_macro_flags

FB = {"is_fallback": True, "trend": "⚠️ 靜態備援值（2026-05-01）", "change_k": None, "change_pp": 0.0}


def _d(**kw):
    return {"is_fallback": False, **kw}


def test_all_fallback_gives_no_points_and_is_labelled():
    m = build_macro_flags(FB, FB, FB, FB, {"days": None})
    assert not any(m[k] for k in ("cpi_hot", "pce_hot", "cpi_cool", "pce_cool", "jobs_weak", "jobs_strong"))
    assert m["missing"] == ["CPI", "PCE", "非農", "失業率"]
    for r in (_score_macro_low(m), _score_macro(m)):
        assert r["score"] == 0 and "缺 CPI、PCE、非農、失業率" in r["label"]


def test_event_points_kept_when_fred_missing():
    r = _score_macro_low(build_macro_flags(FB, FB, FB, FB, {"days": 1}))
    assert r["score"] == 3 and r["sub"]["dovish_score"] == 0


def test_real_values_score_as_before():
    cool, hot = _d(trend="通膨降溫 ↓"), _d(trend="通膨升溫 ↑")
    weak = build_macro_flags(cool, cool, _d(change_k=20.0), _d(change_pp=0.1), {"days": 5, "type": "CPI"})
    assert weak["jobs_weak"] and not weak["jobs_strong"] and weak["missing"] == []
    assert _score_macro_low(weak)["score"] == 8 and "缺" not in _score_macro_low(weak)["label"]
    assert weak["next_event_type"] == "CPI"
    strong = build_macro_flags(hot, hot, _d(change_k=200.0), _d(change_pp=0.0), {})
    assert strong["jobs_strong"] and not strong["jobs_weak"] and _score_macro(strong)["score"] == 7


def test_real_zero_job_growth_is_weak():
    # 真的是 0（不是缺值）仍算疲弱：缺值與 0 必須分得開
    m = build_macro_flags(FB, FB, _d(change_k=0.0), FB)
    assert m["jobs_weak"] and "非農" not in m["missing"]


def test_one_side_missing_uses_the_other():
    assert build_macro_flags(FB, FB, FB, _d(change_pp=0.2))["jobs_weak"]
    assert not build_macro_flags(FB, FB, FB, _d(change_pp=0.0))["jobs_weak"]
    assert not build_macro_flags(None, None, None, None)["jobs_weak"]
