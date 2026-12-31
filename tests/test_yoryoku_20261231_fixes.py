# -*- coding: utf-8 -*-
"""2026-12-31 余力抓蟲：高 1＋中 8 的回歸測試。離線；推播都是替身，數字一律顯假值。"""
import datetime as dt
import importlib.util
import json
import os
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def notify():
    spec = importlib.util.spec_from_file_location("dln_1231", ROOT / "scripts" / "daily_line_notify.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def env(notify, tmp_path, monkeypatch):
    state = tmp_path / "escape_alert_state.json"
    monkeypatch.setattr(notify, "_ESCAPE_STATE_FILE", str(state))
    monkeypatch.setattr(notify, "_LINE_SEND_FAILURES", [])
    monkeypatch.setattr(notify, "LINE_SEND_FAILURE_MARKER", str(tmp_path / "fail.txt"))
    for k in ("STATE_ARTIFACT_CREATED_AT", "STATE_RESTORE_FAILED", "STATE_ACCEPT_STALE", "GITHUB_ACTIONS"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("GITHUB_ENV", str(tmp_path / "gh_env"))
    monkeypatch.setenv("LINE_CHANNEL_ACCESS_TOKEN", "fake-token")
    monkeypatch.delenv("DEFENSE_LINE_CHANNEL_ACCESS_TOKEN", raising=False)
    sent = []
    import service.notification.core as core
    monkeypatch.setattr(core, "_send_line_message", lambda msgs: sent.append(json.dumps(msgs[0], ensure_ascii=False)) or True)
    return sent, state, tmp_path / "gh_env"


def _hours_ago(h):
    return (datetime.now(timezone.utc) - timedelta(hours=h)).strftime("%Y-%m-%dT%H:%M:%SZ")


# ── G3-01 總經頁與 LINE／BTC_WATCH 傳一樣的四個分數 ───────────────────────
def test_macro_page_passes_cycle_score(monkeypatch):
    import handler.tab_macro_compass as tab
    seen = []
    monkeypatch.setattr(tab, "compute_composite_action", lambda *a, **k: seen.append(a))
    tab._render_composite_action({"trend_score": -40}, {"escape_score": 5},
                                 {"low_score": 30, "low_signals": {"cycle": {"score": 22}}})
    tab._render_composite_action(None, None, None)
    assert seen == [(-40, 5, 30, 22), (None, None, None, None)]


def test_cycle_score_really_changes_the_action():
    """漏傳會有差：同樣三軸，週期分數高低給出不同行動。"""
    from core.action_ensemble import compute_composite_action as f
    grid = [(t, e, lo) for t in range(-90, 91, 30) for e in (0, 30, 60) for lo in (0, 20, 40)]
    assert any(f(*g, 25)["action"] != f(*g, None)["action"] for g in grid)


# ── G1-01 狀態鏈斷裂：開場就驗、不上傳，下一場仍然擋 ─────────────────────
def test_stale_state_blocks_upload_and_warns_even_without_sentinel(notify, env, monkeypatch):
    sent, state, gh_env = env
    state.write_text(json.dumps({"lev_batches_sent": [1]}), encoding="utf-8")
    monkeypatch.setenv("STATE_ARTIFACT_CREATED_AT", _hours_ago(200))
    assert notify.check_state_chain_at_start() is True
    assert "STATE_CHAIN_BROKEN=1" in gh_env.read_text(encoding="utf-8")
    assert len(sent) == 1 and "狀態鏈斷裂" in sent[0] and "accept_stale_state" in sent[0]
    assert notify._state_chain_broken("低檔加碼") is True and len(sent) == 1      # 同場哨兵仍被擋，不重複告警


@pytest.mark.parametrize("age,content,accept", [
    (4, {"a": 1}, ""), (29.5, {"a": 1}, ""), (200, None, ""), (200, {"a": 1}, "true"), (None, {"a": 1}, "")])
def test_state_chain_ok_cases(notify, env, monkeypatch, age, content, accept):
    """年齡正常、第一次跑、人工確認過、本機沒傳年齡 → 都放行，也不寫旗標。"""
    sent, state, gh_env = env
    if content is not None:
        state.write_text(json.dumps(content), encoding="utf-8")
    if age is not None:
        monkeypatch.setenv("STATE_ARTIFACT_CREATED_AT", _hours_ago(age))
    monkeypatch.setenv("STATE_ACCEPT_STALE", accept)
    assert notify.check_state_chain_at_start() is False
    assert notify._state_chain_broken("低檔加碼") is False
    assert not sent and not gh_env.exists()


def test_start_check_runs_before_anything_saves_state():
    src = (ROOT / "scripts" / "daily_line_notify.py").read_text(encoding="utf-8")
    main = src[src.index('if __name__ == "__main__":'):]
    assert main.index("check_state_chain_at_start()") < main.index("get_decision_data()") < main.index("attach_score_deltas(")


# ── G1-05 上傳失敗要判失敗；G1-01 斷鏈那場不上傳 ─────────────────────────
def _steps(name):
    y = yaml.safe_load((ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8"))
    return y, next(iter(y["jobs"].values()))["steps"]


@pytest.mark.parametrize("name", ["daily_line_notify.yml", "price_alert.yml"])
def test_upload_failure_turns_job_red(name, tmp_path):
    bash = shutil.which("bash")
    if bash is None:
        pytest.skip("沒有 bash")
    _, steps = _steps(name)
    up = next(i for i, s in enumerate(steps) if s.get("id") == "upload_state")
    fail = next(i for i, s in enumerate(steps) if s["name"] == "Fail if any LINE push failed")
    assert steps[up]["uses"].startswith("actions/upload-artifact") and up < fail
    assert steps[fail]["env"]["UPLOAD_OUTCOME"] == "${{ steps.upload_state.outcome }}"
    script = tmp_path / "s.sh"
    script.write_text(steps[fail]["run"], encoding="utf-8", newline="\n")

    def rc(**kw):
        e = {k: v for k, v in os.environ.items()
             if k not in ("STATE_RESTORE_FAILED", "STATE_CHAIN_BROKEN", "STATE_KEY_CHANGED")}
        return subprocess.run([bash, script.as_posix()], cwd=tmp_path, env={**e, **kw},
                              capture_output=True, timeout=60).returncode
    assert rc(UPLOAD_OUTCOME="success") == 0
    assert rc(UPLOAD_OUTCOME="failure") == 1
    assert rc(UPLOAD_OUTCOME="skipped", STATE_RESTORE_FAILED="1") == 1
    if name.startswith("daily"):
        assert rc(UPLOAD_OUTCOME="skipped", STATE_CHAIN_BROKEN="1") == 1


def test_daily_workflow_skips_upload_when_chain_broken():
    y, steps = _steps("daily_line_notify.yml")
    up = next(s for s in steps if s.get("id") == "upload_state")
    assert "env.STATE_CHAIN_BROKEN != '1'" in up["if"] and "always()" in up["if"]
    inputs = y[True]["workflow_dispatch"]["inputs"]            # YAML 1.1 把 on 讀成 True
    assert inputs["accept_stale_state"]["default"] is False
    run = next(s for s in steps if "daily_line_notify.py" in s.get("run", ""))
    assert "accept_stale_state" in run["env"]["STATE_ACCEPT_STALE"]


# ── G1-03 低點與天數只看收完的日線 ────────────────────────────────────────
def _daily(closes):
    """最後一筆是今天（UTC，還沒收）。"""
    end = pd.Timestamp(datetime.now(timezone.utc).date())
    return pd.DataFrame({"close": closes}, index=pd.date_range(end=end, periods=len(closes), freq="D"))


def test_intraday_spike_is_not_the_bear_low():
    from core.sentinel_board import since_ath_fields
    df = _daily([100.0, 80.0, 60.0, 65.0, 50.0])        # ATH 在 4 天前；今天盤中 50
    got = since_ath_fields(df, 100.0, df.index[0].to_pydatetime())
    assert got == {"days_since_ath": 3, "bear_low_since_ath": 60.0,       # 昨天－ATH 日＝3 天
                   "bear_low_date": str(df.index[2])[:10], "days_since_bear_low": 1}


@pytest.mark.parametrize("tz", [None, timezone.utc])
def test_since_ath_edge_cases(tz):
    from core.sentinel_board import since_ath_fields
    none = {"days_since_ath": None, "bear_low_since_ath": None, "bear_low_date": None, "days_since_bear_low": None}
    df = _daily([90.0, 95.0, 100.0])
    today = df.index[-1].to_pydatetime().replace(tzinfo=tz)
    assert since_ath_fields(df, 100.0, today) == {**none, "days_since_ath": 0}      # ATH 就在今天
    assert since_ath_fields(df.iloc[-1:], 100.0, today) == none                       # 沒有收完的日線
    assert since_ath_fields(None, 100.0, today) == none and since_ath_fields(df, 100.0, None) == none
    # 收完的低點在昨天、日線最後一筆就是昨天（盤中棒沒縫上）→ 距低 0 天
    df2 = _daily([100.0, 90.0, 60.0, 61.0]).iloc[:-1]
    assert since_ath_fields(df2, 100.0, df2.index[0].to_pydatetime())["days_since_bear_low"] == 0


def test_btc_watch_uses_the_same_function():
    src = (ROOT / "BTC_WATCH.py").read_text(encoding="utf-8")
    assert "since_ath_fields(df" in src and "find_bear_low(" not in src


# ── G1-13 公開紀錄看不出破頂 ──────────────────────────────────────────────
TOPS = (("No.X", 99_999.0, 11_111.0), ("No.Y", 88_888.0, 22_222.0))


def _run_top(notify, monkeypatch, close):
    import config
    monkeypatch.setattr(config, "load_grid_tops", lambda: TOPS)
    day = str(datetime.now(timezone.utc).date() - timedelta(days=1))
    notify.maybe_send_grid_top_alert({"close_closed": close, "close_closed_date": day})


def test_grid_top_public_log_and_state_look_the_same(notify, env, monkeypatch, capsys):
    sent, state, _ = env
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    logs, files = [], []
    for close in (80_000.0, 90_000.0, 90_000.0, 100_000.0):      # 沒破、破 Y、不重推、破 X
        _run_top(notify, monkeypatch, close)
        logs.append(capsys.readouterr().out)
        files.append(state.read_text(encoding="utf-8"))
    assert len(sent) == 2 and "No.Y" in sent[0] and "No.X" in sent[1] and "No.Y" not in sent[1]
    assert len(set(logs)) == 1 and not any(w in logs[0] for w in ("No.X", "No.Y", "2", "皆未"))
    assert not any("No." in f for f in files)
    assert len({len(f) for f in files}) == 1                                 # 長度一樣
    tags = [t for f in files for t in json.loads(f)["grid_top_seal"]["tags"]]
    assert len(tags) == len(set(tags)) == 4 * 16       # 任兩場沒有相同代號，看不出哪一場多了誰


def test_grid_top_failure_does_not_leak_title(notify, env, monkeypatch, capsys):
    import service.notification.core as core
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setattr(core, "_send_line_message", lambda msgs: False)
    _run_top(notify, monkeypatch, 90_000.0)
    notify._write_send_failure_marker()
    out = capsys.readouterr().out + Path(notify.LINE_SEND_FAILURE_MARKER).read_text(encoding="utf-8")
    assert "私密推播" in out and "破頂檢查點]" not in out and "No.Y" not in out
    assert not env[1].exists()                                   # 沒送出 → 不記成已推


def test_grid_top_reads_old_plaintext_state(notify, env, monkeypatch):
    sent, state, _ = env
    state.write_text(json.dumps({"grid_top_notified": ["No.Y"]}), encoding="utf-8")
    _run_top(notify, monkeypatch, 90_000.0)
    assert not sent and "No.Y" not in state.read_text(encoding="utf-8")
    _run_top(notify, monkeypatch, 90_000.0)
    assert not sent                                              # 轉存後仍記得推過


def test_grid_top_private_when_chain_broken(notify, env, monkeypatch, capsys):
    env[1].write_text(json.dumps({"a": 1}), encoding="utf-8")
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("STATE_RESTORE_FAILED", "1")
    _run_top(notify, monkeypatch, 90_000.0)
    assert "破頂" not in capsys.readouterr().out


# ── G3-02、G3-04 波段回測 ─────────────────────────────────────────────────
def _bars(closes, exit_line):
    """五合一條件恆成立的日線；開盤＝前一日收盤。"""
    c = np.array(closes, dtype=float)
    o = np.concatenate([[c[0]], c[:-1]])
    n = len(c)
    return pd.DataFrame({
        "open": o, "high": np.maximum(o, c), "low": np.minimum(o, c), "close": c, "volume": np.ones(n),
        "SMA_200": np.full(n, 1.0), "EMA_20": c * 0.99, "RSI_14": np.full(n, 60.0),
        "MACD_12_26_9": np.full(n, 1.0), "MACDs_12_26_9": np.zeros(n), "ADX": np.full(n, 30.0),
        "SMA_50": np.array(exit_line, dtype=float)}, index=pd.date_range("2024-01-01", periods=n, freq="D"))


def _swing(df, **kw):
    from strategy.swing import run_swing_strategy_backtest as f
    return f(df, df.index[0], df.index[-1], 10_000, exit_ma="SMA_50", **kw)


def test_no_entry_while_below_stop_line():
    df = _bars([85.0] * 40, [88.0] * 40)          # 高於 EMA20、低於防守線
    trades, final, roi, n, _, _ = _swing(df)
    assert trades.empty and n == 0 and final == 10_000 and roi == 0
    from strategy.walkforward_backtest import WalkForwardBacktester
    import inspect
    fn = next(m for k, m in inspect.getmembers(WalkForwardBacktester(), inspect.ismethod)
              if "exit_mode" in inspect.signature(m).parameters)
    for mode in ("simple", "multi"):
        got = fn(df, start_date="2024-01-01", end_date=str(df.index[-1])[:10], exit_ma="SMA_50", exit_mode=mode)
        assert got["trade_count"] == 0, mode


def test_open_losing_trade_counts_in_win_rate():
    """手算（零成本）：
    第 1 天收盤 100 成立 → 第 2 天開盤 100 買；第 3 天收 110 跌破防守線 111 → 第 4 天開盤 110 賣，+10%。
    第 4 天收 120 成立 → 第 5 天開盤 120 買；之後收 90、防守線 80 沒跌破 → 期末未平倉 90／120－1＝－25%。
    勝率 1／2＝50%、平均獲利 +10%、平均虧損 －25%；最終資產 10,000×1.1×0.75＝8,250。"""
    df = _bars([100, 105, 110, 120, 90, 90], [50, 50, 111, 50, 80, 80])
    trades, final, roi, n, _, s = _swing(df, fee_rate=0.0, slippage_rate=0.0)
    assert list(trades["Type"]) == ["Buy", "Sell", "Buy"] and n == 2
    assert s["win_rate"] == 50 and s["avg_profit"] == pytest.approx(10) and s["avg_loss"] == pytest.approx(-25)
    assert s["open_pnl_pct"] == pytest.approx(-25) and final == pytest.approx(8_250)


def test_open_trade_is_net_of_both_costs():
    """單邊成本 1%：100 買、100 收 → (100×0.99)／(100×1.01)－1＝－1.980198%。"""
    _, _, _, n, _, s = _swing(_bars([100] * 5, [50] * 5), fee_rate=0.01, slippage_rate=0.0)
    assert n == 1 and s["win_rate"] == 0 and s["avg_loss"] == pytest.approx(-1.980198, abs=1e-6)


def test_no_open_trade_no_note():
    _, _, _, n, _, s = _swing(_bars([100, 105, 110, 90, 90], [50, 50, 111, 95, 95]), fee_rate=0.0, slippage_rate=0.0)
    assert n == 1 and s["open_pnl_pct"] is None and s["win_rate"] == 100


def test_trade_stats_empty_and_top_params_filter():
    from handler.components.backtest_swing import top_params
    from strategy.swing import _trade_stats
    n, s = _trade_stats([])
    assert n == 0 and s["win_rate"] == s["avg_profit"] == s["avg_loss"] == 0
    rows = [{"交易次數": 1, "勝率(%)": 100.0}, {"交易次數": 3, "勝率(%)": 60.0}, {"交易次數": 5, "勝率(%)": 70.0}]
    assert list(top_params(rows, "勝率(%)")["勝率(%)"]) == [70.0, 60.0]
    assert top_params(rows[:1], "勝率(%)").empty


# ── G1-08 剛開啟就缺籌碼 ─────────────────────────────────────────────────
def test_merge_chip_without_old_values_does_not_claim_today():
    from watcher import _merge_chip
    new = {"margin": None, "institutional": None, "valuation": None, "tdcc": {"x": 1}, "as_of": "20261231"}
    out, dates, carried = _merge_chip(None, {}, new, dt.date(2026, 12, 31))
    assert out["as_of"] is None and out["tdcc"] == {"x": 1} and carried == []


@pytest.fixture
def tw(monkeypatch):
    import watcher
    from service import tw_chip
    m = watcher.UniversalMonitor({"kind": "tw_stock", "display": "2330", "yahoo": "2330.TW", "market": "TW"}
                                 if not hasattr(watcher, "classify_symbol") else watcher.classify_symbol("2330"))
    monkeypatch.setattr(tw_chip, "get_shares_outstanding", lambda s: None)
    mmr = []
    monkeypatch.setattr(tw_chip, "get_market_margin_ratio", lambda d: mmr.append(d))
    df = pd.DataFrame({"close": [1.0]}, index=[pd.Timestamp("2026-12-31")])
    return m, tw_chip, df, mmr


def test_first_round_missing_sources_warn_and_retry(tw, monkeypatch):
    m, tw_chip, df, mmr = tw
    part = {"margin": None, "institutional": None, "valuation": None, "tdcc": {"x": 1}, "as_of": "20261231",
            "missing": ["margin", "institutional", "valuation"]}
    monkeypatch.setattr(tw_chip, "get_chip_bundle", lambda *a, **k: dict(part))
    m._refresh_chip(df)
    assert m._chip_err == "融資沒抓到、法人沒抓到、估值沒抓到" and m._next_chip_retry_at > 0
    assert m._chip["as_of"] is None and mmr == ["20261231"]
    full = {"margin": {}, "institutional": {}, "valuation": {}, "tdcc": {"x": 1}, "as_of": "20261230", "missing": []}
    monkeypatch.setattr(tw_chip, "get_chip_bundle", lambda *a, **k: dict(full))
    m._refresh_chip(df)
    assert m._chip_err is None and m._next_chip_retry_at == 0 and m._chip["as_of"] == "20261230"


def test_etf_without_valuation_is_not_a_failure(tw, monkeypatch):
    """ETF 本來就沒有估值：檔案有抓到就不可一直喊失敗、每 5 分鐘重試。"""
    m, tw_chip, df, _ = tw
    rows = {"margin": {"y": 1}, "institutional": {"y": 1}, "valuation": None}
    monkeypatch.setattr(tw_chip, "_latest_published", lambda d, n: "20261230")
    monkeypatch.setattr(tw_chip, "_fetch_market_file", lambda ep, p, **k: {"0050": []} if "T86" in ep else {"9999": []})
    for k, v in rows.items():
        monkeypatch.setattr(tw_chip, f"get_{k}", lambda s, d, v=v: v)
    monkeypatch.setattr(tw_chip, "get_tdcc", lambda s: {"x": 1})
    b = tw_chip.get_chip_bundle("0050", "20261231")
    assert b["valuation"] is None and b["missing"] == []
    m.display = "0050"
    m._refresh_chip(df)
    assert m._chip_err is None and m._next_chip_retry_at == 0
    monkeypatch.setattr(tw_chip, "_latest_published", lambda d, n: None)       # 市場檔沒抓齊
    monkeypatch.setattr(tw_chip, "get_tdcc", lambda s: None)
    assert tw_chip.get_chip_bundle("0050", "20261231")["missing"] == ["valuation", "tdcc"]


# ── G3-09 單檔 HTML 切換標的 ─────────────────────────────────────────────
def test_html_switching_symbol_resets_layers_and_range(tmp_path):
    node = shutil.which("node")
    if node is None:
        pytest.skip("沒有 node")
    js = tmp_path / "t.js"
    js.write_text(r"""
var fs=require("fs"),vm=require("vm"),html=fs.readFileSync(process.argv[2],"utf8");
var src=html.match(/<script>([\s\S]*?)<\/script>/)[1];
var sb={document:{querySelector:function(){throw "NO_DOM";}}};vm.createContext(sb);
try{vm.runInContext(src,sb);}catch(e){if(e!=="NO_DOM")throw e;}
var L={k:true,vol:true,atr:true,high:true,low:true,foreign:true,trust:false,fin:false,short:false,funding:true,oi:false};
function on(kind){var u=sb.usableLayers({kind:kind},L);return Object.keys(u).filter(function(k){return u[k];}).join();}
var R=function(p,f,t){return sb.fitRange({preset:p,from:f,to:t},"2020-01-01","2026-12-27");};
process.stdout.write(JSON.stringify({us:on("us"),crypto:on("crypto"),tw:on("tw"),kept:L.foreign&&L.funding,
 p:R("3M","2026-09-25","2026-12-25"),all:R("all",null,null),c:R("custom","2026-01-05","2026-02-05"),
 c2:R("custom","2019-01-01","2027-01-01")}));
""", encoding="utf-8")
    r = subprocess.run([node, str(js), str(ROOT / "docs" / "cow-charts.html")], capture_output=True, timeout=60)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    got = json.loads(r.stdout.decode("utf-8"))
    assert got["us"] == "k,vol,atr"
    assert got["crypto"] == "k,vol,atr,high,low,funding" and got["tw"] == "k,vol,atr,high,foreign"
    assert got["kept"] is True                                    # 勾選狀態不動，切回來還在
    assert got["p"] == {"preset": "3M", "from": "2026-09-27", "to": "2026-12-27"}
    assert got["all"]["from"] == "2020-01-01" and got["all"]["to"] == "2026-12-27"
    assert got["c"] == {"preset": "custom", "from": "2026-01-05", "to": "2026-02-05"}      # 自訂不動
    assert got["c2"] == {"preset": "custom", "from": "2026-09-27", "to": "2026-12-27"}     # 超出範圍 → 近 3 個月


def test_html_main_chart_draws_only_usable_layers():
    src = (ROOT / "docs" / "cow-charts.html").read_text(encoding="utf-8")
    assert "drawMain(cv,model,v,usableLayers(info,state.layers)," in src and "drawMain(cv,model,v,state.layers," not in src
