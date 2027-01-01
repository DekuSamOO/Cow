# -*- coding: utf-8 -*-
"""低優先 15 項 X2：G3-03 回測暖機與前視、G3-05 指標缺欄提示、G2-04 OI 快照、G3-10 單檔 HTML。

離線、不讀真的資料庫；資料都是小型假資料。每個測試在「拿掉修法」時都會失敗。
"""
import json
import re
import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
HTML = ROOT / "docs" / "cow-charts.html"


# ── G3-03 Walk-Forward：起點前的歷史要拿來暖機，且沒有前視 ─────────────────────
def _wf_df(closes=None, rsi_on=None, n=60, o=None, h=None, l=None):
    """五合一條件恆成立的日線（開盤＝前一日收盤）；RSI 只在 rsi_on 那幾天 >50，其餘不進場。

    rsi_on=None 代表每天都成立。SMA_50 固定 50 遠低於收盤 → 永不跌破防守線。
    """
    c = np.array(closes if closes is not None else 100.0 + 0.5 * np.arange(n), dtype=float)
    n = len(c)
    op = np.concatenate([[c[0]], c[:-1]]) if o is None else np.array(o, dtype=float)
    hi = np.maximum(op, c) if h is None else np.array(h, dtype=float)
    lo = np.minimum(op, c) if l is None else np.array(l, dtype=float)
    rsi = np.full(n, 60.0) if rsi_on is None else np.where(np.isin(np.arange(n), list(rsi_on)), 60.0, 40.0)
    return pd.DataFrame({
        "open": op, "high": hi, "low": lo, "close": c, "volume": np.ones(n),
        "SMA_200": np.full(n, 1.0), "EMA_20": c * 0.99, "RSI_14": rsi,
        "MACD_12_26_9": np.full(n, 1.0), "MACDs_12_26_9": np.zeros(n), "ADX": np.full(n, 30.0),
        "SMA_50": np.full(n, 50.0)}, index=pd.date_range("2024-01-01", periods=n, freq="D"))


def _wf(df, start_idx=0, **kw):
    from strategy.walkforward_backtest import WalkForwardBacktester
    return WalkForwardBacktester().run_walkforward(
        df, str(df.index[start_idx])[:10], str(df.index[-1])[:10], **kw)


def _day(df, k):
    return df.index[k].strftime("%Y-%m-%d")


@pytest.mark.parametrize("e", range(0, 15))
def test_wf_signals_in_first_14_days_enter_when_history_before_start(e):
    """起點前有 20 根歷史：起點前一天（e=0）與區間第 1～14 天（e=1..14）的訊號，隔天開盤都要進場。"""
    s = 20
    df = _wf_df(rsi_on={s + e - 1})
    got = _wf(df, start_idx=s)
    assert got["trade_count"] == 1, e
    assert got["trades"].iloc[0]["entry_date"] == _day(df, s + e)


def test_wf_no_entry_when_full_history_shorter_than_14_bars():
    """全史不足 14 根（ATR 算不出）時不進場；第 14 根之後才放行。"""
    df = _wf_df(n=60, rsi_on={5})                      # 訊號在第 5 根、隔天進場時全史才 6 根
    assert _wf(df)["trade_count"] == 0
    df = _wf_df(n=60)                                  # 每天都有訊號、從全史第 1 根開始
    got = _wf(df)
    assert got["trades"].iloc[0]["entry_date"] == _day(df, 14)     # 不是第 1 根
    got = _wf(df, start_idx=20)                        # 起點前 20 根歷史夠 → 區間第 1 天就進場
    assert got["trades"].iloc[0]["entry_date"] == _day(df, 20)


def _scenario(mod):
    """進場日＝第 30 根（第 29 根收盤出訊號），進場日開盤 114.5、前一日 ATR 0.5。

    mod=None：基本款；否則把進場日的高低收與之後所有價格換掉（進場日開盤不動，因為下單當下就知道）。
    """
    n = 50
    c = 100.0 + 0.5 * np.arange(n)
    o = np.concatenate([[c[0]], c[:-1]])
    h, l = np.maximum(o, c), np.minimum(o, c)
    if mod:
        h, l, c, o = h.copy(), l.copy(), c.copy(), o.copy()
        for i in range(30, n):
            if i > 30:
                o[i] = mod["later"]
            h[i], l[i], c[i] = (mod["h"], mod["l"], mod["c"]) if i == 30 else (mod["later"] + 5, mod["later"] - 5, mod["later"])
    return _wf_df(closes=c, rsi_on={29}, o=o, h=h, l=l)


def _trade(df):
    got = _wf(df, exit_mode="multi")
    assert got["trade_count"] == 1
    t = got["trades"].iloc[0]
    return t["entry_date"], t["entry_price"], t["exit_date"], t["exit_price"], t["exit_reason"]


def test_wf_stop_and_target_ignore_entry_day_and_later_prices():
    """停損／目標只由「進場開盤價＋前一日 ATR」決定：114.5 ± 2×0.5／3×0.5＝113.5／116.0。

    改掉進場日的高低收與其後所有價格，成交價與理由不可變（舊版用進場日收盤與當日 ATR，有前視）。
    """
    # 停損：進場日最低 113.0 ≤ 113.5
    a = _trade(_scenario({"h": 115.5, "l": 113.0, "c": 113.2, "later": 90.0}))
    b = _trade(_scenario({"h": 120.0, "l": 110.0, "c": 130.0, "later": 300.0}))   # 進場日收盤、之後價格都變
    assert a == b
    assert a[2] == a[0] and a[3] == pytest.approx(113.5) and a[4] == "ATR停損 113.50"
    # 目標：進場日最高 ≥ 116.0、最低沒碰停損
    c_ = _trade(_scenario({"h": 117.0, "l": 114.0, "c": 114.6, "later": 90.0}))
    d = _trade(_scenario({"h": 140.0, "l": 114.2, "c": 60.0, "later": 300.0}))
    assert c_ == d
    assert c_[3] == pytest.approx(116.0) and c_[4].startswith("ATR目標 116.00")


def test_wf_first_day_loss_counts_in_drawdown_and_sharpe():
    """區間第一天開盤 100 進場、當天收 80、之後持平：回撤要約 20%，不可只剩手續費。"""
    s = 20
    c = np.concatenate([np.linspace(98.0, 100.0, s), [80.0] * 40])
    df = _wf_df(closes=c, rsi_on={s - 1})
    first = _wf(df, start_idx=s)                       # 崩跌當天起算
    before = _wf(df, start_idx=s - 1)                  # 早一天起算，答案應相同
    assert first["trades"].iloc[0]["entry_date"] == _day(df, s)
    assert first["stock_return"] == pytest.approx(before["stock_return"])
    assert abs(first["max_drawdown"]) == pytest.approx(20.0, abs=0.5)
    assert first["max_drawdown"] == pytest.approx(before["max_drawdown"], abs=0.01)
    assert first["sharpe"] < 0


# ── G3-05 stop_if_no_indicators：缺欄／最後一列 NaN ──────────────────────────
@pytest.fixture
def warns(monkeypatch):
    import handler.components._utils as u
    seen = []
    monkeypatch.setattr(u.st, "warning", lambda *a, **k: seen.append(a[0] if a else ""))
    return u, seen


def _ind_df(**over):
    d = {c: [1.0, 2.0, 3.0] for c in ("SMA_200", "SMA_50", "EMA_20", "RSI_14", "ATR", "BB_Upper")}
    d.update(over)
    return pd.DataFrame(d)


def test_stop_if_no_indicators_missing_extra_column(warns):
    u, seen = warns
    df = _ind_df().drop(columns=["BB_Upper"])
    assert u.stop_if_no_indicators(df, extra=("BB_Upper",)) is True
    assert len(seen) == 1 and "BB_Upper" in seen[0]
    assert u.stop_if_no_indicators(df) is False           # 沒要求這欄就不算缺


def test_stop_if_no_indicators_nan_last_row(warns):
    u, seen = warns
    df = _ind_df(BB_Upper=[1.0, 2.0, np.nan])
    assert u.stop_if_no_indicators(df, extra=("BB_Upper",), nan_last=True) is True
    assert "BB_Upper" in seen[-1]
    n = len(seen)
    assert u.stop_if_no_indicators(df, extra=("BB_Upper",)) is False     # 不帶 nan_last：行為不變
    assert len(seen) == n
    # 只有最後一列才算：前面有 NaN、最後一列正常 → 不擋
    assert u.stop_if_no_indicators(_ind_df(BB_Upper=[np.nan, 2.0, 3.0]), extra=("BB_Upper",), nan_last=True) is False


def test_stop_if_no_indicators_normal_and_base_columns(warns):
    u, seen = warns
    assert u.stop_if_no_indicators(_ind_df(), extra=("BB_Upper",), nan_last=True) is False
    assert seen == []
    assert u.stop_if_no_indicators(_ind_df().drop(columns=["ATR"])) is True     # 基本欄缺也照舊擋
    assert "ATR" in seen[-1]


@pytest.mark.parametrize("bb", ["missing", "nan_last"])
def test_dual_invest_page_stops_without_bollinger(monkeypatch, bb):
    """頁面要真的把布林通道欄位交給檢查；缺了就停在提示，不往下算梯形策略。"""
    import handler.tab_dual_invest as tab

    class Reached(Exception):
        pass

    def go_on(*a, **k):
        raise Reached
    monkeypatch.setattr(tab, "st", type("S", (), {"markdown": staticmethod(lambda *a, **k: None), "__getattr__": lambda self, n: go_on})())
    monkeypatch.setattr("handler.components._utils.st.warning", lambda *a, **k: None)
    full = _ind_df(BB_Lower=[1.0, 2.0, 3.0])
    bad = full.drop(columns=["BB_Lower"]) if bb == "missing" else _ind_df(BB_Lower=[1.0, 2.0, np.nan])
    tab.render(bad, {})                                                  # 直接 return，不可丟例外
    with pytest.raises(Exception):
        tab.render(full, {})                                             # 欄位齊全就會往下走


# ── G2-04 market_snapshot：price／oi_btc／oi_usd 同進退 ──────────────────────
def _snap(monkeypatch, prev, oi):
    from service import market_snapshot as ms
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    saved = {}
    monkeypatch.setattr(ms, "_load", lambda: {today: dict(prev)} if prev is not None else {})
    monkeypatch.setattr(ms, "_save", lambda obj: saved.update(obj))
    monkeypatch.setattr(ms, "fetch_total_oi", lambda price=None: dict(oi))
    return ms, today, saved


_OI_FAIL = {"oi_btc": None, "oi_usd": None, "price": 51_000.0}


@pytest.mark.parametrize("arg_price", [None, 51_000.0])
def test_snapshot_oi_failure_keeps_old_price_and_oi_together(monkeypatch, arg_price):
    """當日已有 OI、這次 OI 失敗 → 三欄一起沿用舊值，不寫出現價與 oi_usd 對不上的快照。"""
    prev = {"price": 50_000.0, "oi_btc": 100.0, "oi_usd": 5_000_000.0, "funding_rate": 0.01}
    ms, today, saved = _snap(monkeypatch, prev, _OI_FAIL)
    got = ms.append_daily_snapshot(price=arg_price, funding_rate=0.02, btc_dominance=50.0)
    assert (got["price"], got["oi_btc"], got["oi_usd"]) == (50_000.0, 100.0, 5_000_000.0)
    assert got["funding_rate"] == 0.02 and got["btc_dominance"] == 50.0       # 非 OI 欄位照常更新
    assert saved[today] == got


@pytest.mark.parametrize("prev", [None, {}, {"price": 49_000.0, "oi_btc": None, "oi_usd": None, "funding_rate": 0.01}])
def test_snapshot_without_old_oi_still_updates_price(monkeypatch, prev):
    """當日沒有舊 OI：價格照樣用這次的值，不被舊價格卡住；OI 維持空。"""
    ms, today, saved = _snap(monkeypatch, prev, _OI_FAIL)
    got = ms.append_daily_snapshot(funding_rate=None, btc_dominance=None)
    assert got["price"] == 51_000.0 and got["oi_btc"] is None and got["oi_usd"] is None
    assert saved[today]["price"] == 51_000.0
    if prev and prev.get("funding_rate") is not None:
        assert got["funding_rate"] == 0.01                                    # 逐欄補值仍有效


def test_snapshot_oi_success_uses_new_values(monkeypatch):
    prev = {"price": 50_000.0, "oi_btc": 100.0, "oi_usd": 5_000_000.0}
    ms, _, _ = _snap(monkeypatch, prev, {"oi_btc": 120.0, "oi_usd": 6_120_000.0, "price": 51_000.0})
    got = ms.append_daily_snapshot()
    assert (got["price"], got["oi_btc"], got["oi_usd"]) == (51_000.0, 120.0, 6_120_000.0)


# ── G3-10 單檔 HTML：外資／投信各自累計、加密分數不切 560 ───────────────────
_PROBE = r"""
(function(){
  function mk(n){ var bars=[],d0=Date.UTC(2024,0,1);
    for(var i=0;i<n;i++){ var c=100+i*0.1+5*Math.sin(i/7);
      bars.push({date:new Date(d0+i*86400000).toISOString().slice(0,10),o:c-0.3,h:c+1,l:c-1,c:c,v:1000+(i%13)*50}); }
    return bars; }
  function blank(){ return {foreignNet:null,trustNet:null,totalNet:null,finBalance:null,finChgPct:null,shortBalance:null,valuation:null}; }
  var out={};
  // 1) 外資／投信累計：某天只有一邊有值
  var bars=mk(60),chip={};
  function put(i,f,t){ var c=blank(); c.foreignNet=f; c.trustNet=t; chip[bars[i].date]=c; }
  put(38,1000,null); put(40,null,5000); put(41,2000,null); put(42,1000,3000);
  var twData={bars:bars,chipByDate:chip,chipCutoff:null};
  var m=buildMainModel({kind:"tw"},twData,indicators(bars)).series;
  out.foreign=[37,38,40,41,42,59].map(function(i){return m.foreign[i];});
  out.trust=[39,40,41,42,59].map(function(i){return m.trust[i];});
  // 2) 分數序列起點：台股 560、加密不切
  var n=700,b2=mk(n),chip2={};
  b2.forEach(function(b){ chip2[b.date]=blank(); });
  var tw=scoreSeries({kind:"tw"},{bars:b2,chipByDate:chip2,chipCutoff:null});
  out.twFirst=tw.high.findIndex(function(v){return v!=null;});
  var cdata={bars:b2,fundingByDate:{},fundingNow:null,fngByDate:{},fngNow:null};
  var cr=scoreSeries({kind:"crypto"},cdata);
  out.crFirstHigh=cr.high.findIndex(function(v){return v!=null;});
  out.crFirstLow=cr.low.findIndex(function(v){return v!=null;});
  // 3) 快取：算過之後 dayView 不可再重算面板（滑鼠移動走這條）
  var real=panelsAt; panelsAt=function(){ throw new Error("recompute"); };
  try{ dayView({kind:"crypto"},cdata,40); out.cached="ok"; }catch(e){ out.cached=String(e.message); }
  panelsAt=real;
  out.n=n;
  return JSON.stringify(out);
})()
"""
_RUNNER = r"""
var fs=require("fs"),vm=require("vm"),html=fs.readFileSync(process.argv[2],"utf8");
var src=html.match(/<script>([\s\S]*?)<\/script>/)[1];
var sb={document:{querySelector:function(){throw "NO_DOM";}}};vm.createContext(sb);
try{vm.runInContext(src,sb);}catch(e){if(e!=="NO_DOM")throw e;}
process.stdout.write(vm.runInContext(fs.readFileSync(process.argv[3],"utf8"),sb));
"""


@pytest.fixture(scope="module")
def page(tmp_path_factory):
    node = shutil.which("node")
    if node is None:
        pytest.skip("沒有 node")
    d = tmp_path_factory.mktemp("html")
    (d / "run.js").write_text(_RUNNER, encoding="utf-8")
    (d / "probe.js").write_text(_PROBE, encoding="utf-8")
    r = subprocess.run([node, str(d / "run.js"), str(HTML), str(d / "probe.js")], capture_output=True, timeout=180)
    assert r.returncode == 0, r.stderr.decode("utf-8", "replace")
    return json.loads(r.stdout.decode("utf-8"))


def test_html_foreign_and_trust_accumulate_independently(page):
    # 外資 38 日起算（+1）、40 日外資 null 沿用、41 日 +2、42 日 +1 → 1,1,3,4
    assert page["foreign"] == [None, 1, 1, 3, 4, 4]
    # 投信 40 日起算（+5）、41 日投信 null 沿用、42 日 +3 → 5,5,8；舊版外資 null 那天投信被丟掉
    assert page["trust"] == [None, 5, 5, 8, 8]


def test_html_score_series_tw_keeps_560_crypto_is_not_cut(page):
    assert page["twFirst"] == page["n"] - 560                   # 台股維持最近 560 根
    assert page["crFirstHigh"] == 30 and page["crFirstLow"] == 30   # 加密從第 30 根起全有分數


def test_html_day_view_reads_cache_for_old_crypto_days(page):
    assert page["cached"] == "ok"                               # 早於最近 560 根的那天也是讀快取，不重算


def _html():
    return HTML.read_text(encoding="utf-8")


def test_html_source_fixes_present_without_js_runtime():
    """沒有 node 也能跑的原始碼層級檢查。"""
    src = _html()
    body = re.search(r"function scoreSeries\(.*?\n\}", src, re.S).group(0)
    assert re.search(r'for\(var i=\(info\.kind==="tw"\?Math\.max\(30,n-560\):30\);i<n;', body)
    assert "560" in body and "Math.max(30,n-560);i<n" not in body          # 不再無差別切 560
    assert "tc+=(c.trustNet||0)" not in src                                # 投信不再綁外資


def test_html_mouse_move_never_recomputes_scores():
    src = _html()
    # 逐日分數序列只在載入時算一次：scoreSeries 只有定義＋buildMainModel 一處呼叫；buildMainModel 只有 renderMain 呼叫
    assert src.count("scoreSeries(") == 2 and src.count("buildMainModel(") == 2
    move = src[src.index('cv.addEventListener("mousemove",function(e){'):]
    move = move[:move.index('cv.addEventListener("mouseleave",function(){$("#tip")')]
    assert len(move) > 500                                      # 確實切到主圖的 mousemove 處理常式
    assert "scoreSeries(" not in move and "buildMainModel(" not in move and "indicators(" not in move
