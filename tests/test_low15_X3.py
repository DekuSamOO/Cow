# -*- coding: utf-8 -*-
"""2027-01-01 余力收尾：推播與防守線的低嚴重度 6 條。離線；推播都是替身，數字一律顯假值。"""
import json
import types
from datetime import datetime, timedelta

import pytest
import yaml

from tests.test_eight_fixes_20261227 import LOW, MID, REARMED, pa  # noqa: F401
from tests.test_yoryoku_20261231_fixes import ROOT, _hours_ago, env, notify  # noqa: F401


# ── G1-02 斷鏈時：強平警報照推並加註，誤報重置不推 ─────────────────────
@pytest.fixture
def grid(monkeypatch):
    import config
    monkeypatch.setattr(config, "D3_GRID_LIQ_PRICE", 77_777.0, raising=False)
    monkeypatch.setattr(config, "D3_GRID_BUFFER_MULT", 1.1, raising=False)


@pytest.mark.parametrize("broken", [True, False])
def test_grid_buffer_alert_says_it_may_be_a_repeat(notify, env, grid, monkeypatch, broken):  # noqa: F811
    sent, _, _ = env
    if broken:
        monkeypatch.setenv("STATE_RESTORE_FAILED", "1")
    notify.maybe_send_d3_grid_buffer_alert({"current_price": 80_000.0})
    grid_msgs = [x for x in sent if "強平緩衝觸發" in x]
    assert len(grid_msgs) == 1                                        # 斷鏈也不可擋掉強平警報
    assert ("可能以前推過" in grid_msgs[0]) is broken


def test_false_alarm_reset_is_held_when_state_is_stale(notify, env, monkeypatch):  # noqa: F811
    sent, state, _ = env
    old = {"d3_confirmed": True, "d3_confirmed_date": "2026-11-01", "d3_confirmed_low": 60_000.0}
    data = {"bear_low_since_ath": 50_000.0, "current_price": 55_000.0, "close_closed": 55_000.0,
            "close_closed_date": str((notify._utc_now_naive() - timedelta(days=1)).date())}
    state.write_text(json.dumps(old))
    monkeypatch.setenv("STATE_ARTIFACT_CREATED_AT", _hours_ago(48))
    notify.maybe_send_bear_bottom_confirm_alert(data)
    assert not any("誤報重置" in x for x in sent) and json.loads(state.read_text())["d3_confirmed"] is True
    monkeypatch.setenv("STATE_ARTIFACT_CREATED_AT", _hours_ago(4))
    notify.maybe_send_bear_bottom_confirm_alert(data)
    assert any("誤報重置" in x for x in sent) and "d3_confirmed" not in json.loads(state.read_text())


# ── G1-04 同一根日線只算一個訊號日 ─────────────────────────────────────
def test_same_daily_bar_is_not_counted_as_two_signal_days(notify, env, monkeypatch):  # noqa: F811
    sent, state, _ = env

    def run(now, closed):
        monkeypatch.setattr(notify, "_utc_now_naive", lambda: now)
        monkeypatch.setattr(notify, "date", types.SimpleNamespace(today=now.date, fromisoformat=notify_date.fromisoformat))
        notify.maybe_send_leverage_window_alert({"ahr999": 0.30, "days_since_ath": 999, "current_price": 66_666.0,
                                                 "ahr999_closed_date": closed})
        return json.loads(state.read_text()).get("lev_signal_days") if state.exists() else None

    notify_date = notify.date
    assert run(datetime(2026, 12, 9, 18, 30), "2026-12-08") == 1
    n = len(sent)
    assert run(datetime(2026, 12, 10, 0, 16), "2026-12-08") == 1       # 延遲場次：還是同一根，不算、不告警
    assert len(sent) == n
    assert run(datetime(2026, 12, 10, 8, 30), "2026-12-09") == 2       # 當天後面的場次補算
    assert run(datetime(2026, 12, 10, 18, 30), "2026-12-09") == 2


# ── G1-06 文案寫真正的現價，判定仍用區間最低 ───────────────────────────
def test_reminder_gets_spot_while_judgement_uses_low(pa):  # noqa: F811
    got = []
    pa.notify_defense_reminder = lambda p, h, n: got.append(p) or True
    pa.notify_defense_window_close = lambda p: got.append(p) or True
    pa.notify_defense_line = lambda p, **k: got.append((p, k["spot"])) or {"line": True}
    pa.fetch_window_low = lambda s, e: LOW - 300
    pa.run(MID, 0)
    assert got == [(LOW - 300, MID)]
    st = pa.run(REARMED + 5_000, 1.1)
    assert got[-1] == REARMED + 5_000 and st["armed_defense"] is False     # 最低價還沒站回，不可提早重新武裝
    pa.run(REARMED + 5_000, 24.5)
    assert got[-1] == REARMED + 5_000 and len(got) == 3


def test_texts_show_spot_and_low_separately():
    import service.notification.facade as f
    from config import ALERT_PRICE_LOW, ALERT_PRICE_REARM_GAP
    from service.notification.builders import build_defense_flex
    low, spot = ALERT_PRICE_LOW - 111, ALERT_PRICE_LOW + 222
    text = f.build_defense_message(low, now_str="T", spot=spot)
    assert f"現價: ${spot:,.0f}" in text and f"最低: ${low:,.0f}" in text
    assert "最低" not in f.build_defense_message(low, now_str="T").split("防守推移表")[0]
    card = json.dumps(build_defense_flex(low, now_str="T", spot=spot), ensure_ascii=False)
    assert f'"${spot:,.0f}"' in card and f"最低 ${low:,.0f}" in card
    assert "以最低價判定" not in json.dumps(build_defense_flex(low, now_str="T", spot=low), ensure_ascii=False)
    far = f.build_defense_reminder(ALERT_PRICE_LOW + ALERT_PRICE_REARM_GAP + 1, 2, 2)
    assert "未達" not in far and "仍低於" not in far and "重新武裝價" in far


# ── G1-07 保險絲②不等無關的來源 ───────────────────────────────────────
def test_fuse2_does_not_fetch_radar_sources(monkeypatch):
    import scripts.daily_line_notify as d
    import scripts.price_alert as p
    got = {}
    monkeypatch.setattr(d, "get_decision_data", lambda **k: got.update(k) or {})
    p._fuse2_line_live()
    assert got == {"with_radars": False}


@pytest.mark.parametrize("flag", [True, False])
def test_with_radars_switch_keeps_bottom_eval(monkeypatch, flag):
    from tests.test_review_followups_20261226 import _line_summary
    import scripts.daily_line_notify as d
    real = d.get_decision_data
    monkeypatch.setattr(d, "get_decision_data", lambda: real(with_radars=flag))
    s, seen = _line_summary(monkeypatch, 0.01, None)
    assert bool(seen) is flag and s["bottom_eval"]


# ── G1-09 空字串不可進卡片 ────────────────────────────────────────────
def _empty_texts(o):
    if isinstance(o, dict):
        hit = [o] if o.get("type") == "text" and not str(o.get("text") or "").strip() else []
        return hit + [x for v in o.values() for x in _empty_texts(v)]
    return [x for v in o for x in _empty_texts(v)] if isinstance(o, list) else []


def test_cards_never_contain_empty_text():
    from service.notification.builders import build_action_alert_flex, build_flex_message
    from tests.test_flex_size import _minimal_summary
    assert _minimal_summary()["cycle_advice"] == ""                  # 抓不到 K 線時就是空的
    assert _empty_texts(build_flex_message(_minimal_summary())) == []
    assert _empty_texts(build_action_alert_flex({"composite_action": "測試"})) == []
    full = json.dumps(build_flex_message({**_minimal_summary(), "cycle_advice": "建議甲"}), ensure_ascii=False)
    assert "建議甲" in full


# ── G1-10 金鑰順序一致 ────────────────────────────────────────────────
def test_state_crypto_uses_same_key_order_as_secret_id(monkeypatch):
    import scripts.price_alert_ci as ci
    if not ci._openssl():
        pytest.skip("沒有 openssl")
    monkeypatch.setenv("DEFENSE_LINE_CHANNEL_ACCESS_TOKEN", "defense-key")
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "")
    blob = ci.crypt(b'{"a": 1}')                                     # 只設防守通道也要能加密
    assert blob and ci.crypt(blob, decrypt=True) == b'{"a": 1}'
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "daily-key")      # 之後補上日常那把，仍解得開
    assert ci.crypt(blob, decrypt=True) == b'{"a": 1}'
    monkeypatch.setenv("DEFENSE_LINE_CHANNEL_ACCESS_TOKEN", "")
    assert ci.crypt(blob, decrypt=True) != b'{"a": 1}'


def test_workflows_pass_defense_key_wherever_the_daily_key_goes():
    key = "DEFENSE_LINE_CHANNEL_ACCESS_TOKEN"
    wf = {n: yaml.safe_load((ROOT / ".github" / "workflows" / n).read_text(encoding="utf-8"))
          for n in ("price_alert.yml", "daily_line_notify.yml")}
    for job in wf["price_alert.yml"]["jobs"].values():
        steps = [s for s in job["steps"] if "LINE_CHANNEL_ACCESS_TOKEN" in (s.get("env") or {})]
        assert len(steps) == 5 and all(key in s["env"] for s in steps), [s["name"] for s in steps]
    runs = [s for j in wf["daily_line_notify.yml"]["jobs"].values() for s in j["steps"]
            if "scripts/daily_line_notify.py" in (s.get("run") or "")]
    assert runs and all(key in s["env"] for s in runs)


# ── G1-10 驗證指紋走防守通道 ────────────────────────────────────────────────
@pytest.mark.parametrize("flex_ok", [True, False])
def test_config_check_push_uses_defense_channel(monkeypatch, capsys, flex_ok):
    import scripts.defense_config_check as chk
    import service.notification.core as nc
    sent = []

    def defense(messages):
        sent.append(messages[0]["type"])
        return flex_ok or messages[0]["type"] == "text"
    monkeypatch.setattr(nc, "_send_defense_line_message", defense)
    monkeypatch.setattr(nc, "_send_line_message", lambda m: pytest.fail("不可走日常通道"))
    monkeypatch.setattr(chk, "defense_fingerprint", lambda: "f" * 16)
    monkeypatch.setattr("sys.argv", ["defense_config_check.py", "--push"])
    with pytest.raises(SystemExit) as e:
        chk.main()
    assert e.value.code == 0
    assert sent == (["flex"] if flex_ok else ["flex", "text"])
    assert "f" * 16 not in capsys.readouterr().out        # 公開 log 不落指紋
