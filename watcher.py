"""
watcher.py · 通用標的監控入口

`python watcher.py` 進入後先輸入代號（BTCUSDT / 2330 / QQQ …），自動判定市場類別後
進入對應深度的監控儀表板：

  • BTC（BTCUSDT/BTC/…）   → 完整 BitcoinMonitor 雙向儀表板（逃頂五維＋抄底五維，原封不動）
  • 其他幣對（ETHUSDT…）   → 參數化 BitcoinMonitor（逃頂/抄底，停用 BTC 專屬維度，可得≤65/75）
  • 台股（2330…）          → UniversalMonitor：趨勢方向＋籌碼逃頂＋操作建議（趨勢×逃頂）
                              （籌碼源未就緒時退回通用軸）
  • 美股 / 海外股          → UniversalMonitor 通用軸（趨勢方向±100＋技術＋短線動能）

為何美股/海外股看不到逃頂/抄底：加密那兩條量表近半維度吃永續（資金費率/OI）與 BTC 鏈上/
減半週期，股票無對應資料；台股改用 TWSE/TPEx 籌碼/估值另建一套（core/relative_*_tw）。
美股版逃頂/抄底曾以純 OHLCV 實作、回測近雜訊已撤下（C1，見 render 內註解）；
台股版抄底四維重驗也全無訊號，2026-12-25 撤下（見 core/relative_low_tw 檔頭）。

通用軸資料源走 Yahoo v8 chart（service/ohlc_universal），與 Binance 無關，過公司 SSL。
評分邏輯重用 Cow core（trend_direction / indicators），與 BTC_WATCH 同一份單一真實來源。
"""
import os
import sys
import time
import datetime

import urllib3

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

_COW = os.path.dirname(os.path.abspath(__file__))
if _COW not in sys.path:
    sys.path.insert(0, _COW)

from core.indicators import calculate_technical_indicators          # noqa: E402
from core.trend_direction import compute_trend_score, trend_meta    # noqa: E402
from core.action_ensemble import compute_trend_stance, compute_composite_action  # noqa: E402
from core.relative_high_tw import (compute_relative_high_tw, reachable_max_tw, relative_high_tw_meta,  # noqa: E402
                                   vol_snapshot, VOL_WINDOW)
from service.ohlc_universal import (classify_symbol, dividend_adjusted, fetch_ohlc,            # noqa: E402
                                    fetch_live_quote, live_quote_freshness, KIND_LABEL,
                                    is_daily_bar_forming, resolve_live_volume,
                                    fetch_quote_meta, trading_session)
# W-7（2026-07-06）：畫框/面板/等待 helper 改吃 core/term_ui（單一真實來源），
# 不再綁死 BTC_WATCH 內部私名——BTC_WATCH 整形不會再靜默破 watcher。
from core.momentum import momentum_ref_rows                             # noqa: E402
from core.watch_plan import load_plans_cached, plan_panel_rows  # noqa: E402
from core.watch_alerts import (check_price_events, check_signal_change,   # noqa: E402
                               banner_rows, notify_beep, journal_append, journal_record)
from core.risk import atr_risk_rows as _atr_risk_rows                    # noqa: E402
from core.risk import compute_atr_risk as _compute_atr_risk, position_cap_row as _position_cap_row  # noqa: E402
from core.term_ui import (_title, _row, _edge, _dw, _bar, _bar_signed,   # noqa: E402
                          _panel, _short_momentum, _panel_trend, _panel_stance,
                          interruptible_wait, _pair_lines, _wrap_display,
                          _panel_block, _MIN_COL_W, _print_with_kline, kline_mas_for)
from BTC_WATCH import BitcoinMonitor                                     # noqa: E402


def _fmt_price(v: float) -> str:
    """跨標的價格格式：大數兩位、個位數多給小數（小市值幣）。"""
    if v >= 100:
        return f"{v:,.2f}"
    if v >= 1:
        return f"{v:,.4f}"
    return f"{v:.6f}"


def _mmr_line(m) -> str:
    """台股面板的大盤融資維持率一列（service.tw_chip.get_market_margin_ratio 的回傳；None＝抓不到）。
    只顯示不計分：tw_stock_climber in-sample 沒有足夠證據（vault 20261106findings_融資維持率對冠軍選股）。"""
    if not m:
        return "  大盤融資維持率 —（本輪抓不到官方檔）"
    # 標「前值＋日期」不寫「前日」：本機追加檔漏記幾天時，前一筆可能是好幾天前（2026-11-06 複審提出）
    prev = (f"前值 {m['prev']:.1f}%（{m['prev_date'][5:]}）"
            if m.get("prev") is not None and m.get("prev_date") else "前值 —")
    pct = f"近一年百分位 {m['pctile']:.0f}" if m.get("pctile") is not None else "近一年百分位 —（歷史不足）"
    return f"  大盤融資維持率 {m['ratio']:.1f}%（{prev}｜{pct}）〔上市含 ETF，{m['as_of']}；僅顯示不計分〕"


_CHIP_SOURCES = ("margin", "institutional", "valuation", "tdcc")   # get_chip_bundle 的四個資料源
_CHIP_ZH = {"margin": "融資", "institutional": "法人", "valuation": "估值", "tdcc": "集保"}
_CHIP_CARRY_MAX_DAYS = 7      # 單一來源抓不到時，上一輪的值最多沿用幾天（含連假；再久就當沒資料）


def _merge_chip(prev, prev_dates, new, today):
    """本輪籌碼逐來源補洞：某來源抓不到、上一輪有值且不超過 _CHIP_CARRY_MAX_DAYS 天 → 沿用。

    `get_chip_bundle` 四源各自吞例外，常見的是「證交所逾時（三個日檔全空）、集保有值」：
    整包覆寫會把好的融資／法人／估值洗成空，面板當 0 分。回傳 (bundle, dates, carried)：
    dates＝{來源: 資料日 YYYYMMDD}（集保記抓到的那天），下一輪當 prev_dates 傳回；
    carried＝這輪沿用舊值的 [(來源, 資料日)]。沒有沿用時 bundle 就是原本的 new
    （三個日檔全空時例外：as_of 改 None，不可把「今天」當成資料日）。"""
    dates, carried, old_vals = {}, [], {}
    for k in _CHIP_SOURCES:
        if new.get(k) is not None:
            dates[k] = today.strftime("%Y%m%d") if k == "tdcc" else new.get("as_of")
            continue
        old, d = (prev or {}).get(k), prev_dates.get(k)
        if old is None or not d:
            continue
        if (today - datetime.datetime.strptime(d, "%Y%m%d").date()).days > _CHIP_CARRY_MAX_DAYS:
            continue
        old_vals[k], dates[k] = old, d
        carried.append((k, d))
    # 三個日檔都不是新的 → as_of 不可寫成本輪的日期（全失敗時 get_chip_bundle 會回傳入的「今天」）
    no_daily = all(new.get(k) is None for k in _CHIP_SOURCES if k != "tdcc")
    if not carried and not no_daily:
        return new, dates, carried
    out = {**new, **old_vals}
    if no_daily:
        out["as_of"] = max((d for k, d in carried if k != "tdcc"), default=None)
    return out, dates, carried


def _plan_key(sym: str) -> str:
    """watch_plan.json 的 key → 與 `self.display.upper()` 同語彙的比對鍵。
    使用者可能寫別名（`2330.TW`、`BTC-USD`、`ETHUSD`），只做 upper 會與輸入代號 `2330` 對不上：
    前景漏顯示計畫、背景把本標的當他檔重複抓價、日誌快照被丟掉（2026-12-02 異族審查 No.5）。
    classify_symbol 判不出來的 key 退回 upper，不擋（壞 key 由背景巡檢略過）。"""
    try:
        return classify_symbol(sym)["display"].upper()
    except ValueError:
        return (sym or "").upper()


def _is_transient_fetch_error(e: BaseException) -> bool:
    """fetch_ohlc 的 RuntimeError 是否為暫時性（網路／限流），值得重試。

    fetch_ohlc 把所有失敗都包成 `RuntimeError("無資料：…") from last_err`（不改它：其他
    消費者依賴此口徑），差別只在 `__cause__`：
      - None：Yahoo 有回應但 result 為空 → 真的無資料（代號錯／已下市）→ 不重試
      - HTTP 404：Yahoo 明確說查無此代號 → 不重試
      - 其餘（逾時、連線錯、SSL、429、5xx、回應格式壞）→ 暫時性，走重試上限
    舊版一律當代號無效，首抓遇網路瞬斷就回選單（2026-12-02 異族審查 No.1）。"""
    cause = getattr(e, "__cause__", None)
    if cause is None:
        return False
    status = getattr(getattr(cause, "response", None), "status_code", None)
    return status != 404


def _week52_range(df, price: float):
    """52 週高/低與現價位置 → (hi, lo, pos%)。極值併入 `price`（盤中即時價）：
    日線快取最多舊 1 小時，盤中創新高時「現價 > 52 週高」的矛盾畫面由此消除
    （2026-12-02 異族審查 No.2）。price 等於日線收盤時併入是 no-op（收盤必在當根高低內）。"""
    win = df.tail(252)
    hi = float(win["high"].max()) if "high" in win.columns else float(win["close"].max())
    lo = float(win["low"].min()) if "low" in win.columns else float(win["close"].min())
    hi, lo = max(hi, price), min(lo, price)
    pos = (price - lo) / (hi - lo) * 100 if hi > lo else 0.0
    return hi, lo, pos


def _composite_panel(trend0: int, high0: int):
    """composite 操作面板（趨勢方向＋逃頂；股票無有效抄底分數 → 傳 None）→ (ct_comp, comp_rows, act)。
    台股／美股分支邏輯完全相同（皆不傳 cycle_score，見呼叫端註解），抽共用避免複製貼上。
    act 一併回傳供警戒引擎偵測 action_key 變化（E2）。"""
    act = compute_composite_action(trend0, high0, None)
    _, comp_rows = _panel_stance("操作", f"{act['emoji']} {act['action']}", act["detail"])
    comp_rows.append(f"     {act['pos_label']}")
    ct_comp = f"操作  {act['emoji']} {act['action']}"
    return ct_comp, comp_rows, act


class UniversalMonitor:
    """非 BTC 標的的通用監控（趨勢方向＋技術＋短線動能）。資料走 Yahoo v8 chart。"""

    REFRESH_SEC = 60            # 畫面刷新（時鐘）
    DAILY_REFRESH_SEC = 3600    # 日線重抓+重算間隔（日 K 不會分鐘級變動，比照 BitcoinMonitor）
    RETRY_REFRESH_SEC = 300     # 日線刷新失敗（有快取沿用時）下次重試間隔
    CHIP_RETRY_SEC = 300        # 台股籌碼刷新失敗後的短週期重試間隔（不等下次每小時日線刷新）
    MAX_TRANSIENT_FAILS = 3     # 連續暫時性失敗達此次數 → 自動回代號選單（不無限重試）
    BG_QUOTE_SEC = 300          # 背景標的（watch_plan 其餘代號）觸價巡檢間隔
    BG_QUOTE_MAX = 8            # 每輪巡檢的背景標的上限
    LIVE_VOL_MAX_AGE_SEC = 10 * REFRESH_SEC   # 即時量快取最長沿用（逾時或跨日即作廢，不拿昨量充今量）
    # 為何背景要獨立節流：原本每 60s 主迴圈都把背景標的全掃一遍 → 本標的現價 1 發 +
    # 背景 8 發 = 9 req/min ≈ 540 req/hr，這 repo 有 Yahoo 429 限流前例（見
    # service/ohlc_universal 檔頭）。背景是「盯一檔不漏他檔」的兜底，不需要 60 秒粒度；
    # 改 300s 後降到約 2.6 req/min。代價是背景觸價最多晚 5 分鐘通知（本標的仍是 60s）。

    def __init__(self, info: dict):
        self.info = info            # {kind, display, yahoo, is_btc}
        self.display = info["display"]
        self.yahoo = info["yahoo"]
        self.kind_label = KIND_LABEL.get(info["kind"], info["kind"])
        self.is_tw = info["kind"] == "tw_stock"   # 台股有逃頂籌碼面板；美股僅通用軸
        # 幣對 24/7：今日日棒判定不能套美股收盤時段。⚠ 主入口 `_build_monitor` 把所有 crypto
        # 都路由到 BitcoinMonitor，走 main() 時此旗標恆為 False；保留是給外部腳本／測試直接
        # 以 crypto info 實例化 UniversalMonitor 時不要套錯時段（2026-12-02 異族審查 No.13 標註）。
        self.is_crypto = info["kind"] == "crypto"
        # 量的單位：Yahoo 個股量是股數；指數（^TWII）、期貨／外匯（ES=F、TWD=X）、幣對不是「股」
        self.vol_unit = ("" if self.is_crypto or self.yahoo.startswith("^") or "=" in self.yahoo
                         else "股")
        # 海外股（XNAS.L 等）：交易所時段從 Yahoo meta 取；取不到為 None → 兩個判斷函式退回
        # 美股時段。None 時之後每輪 render 再試、成功的每小時日線刷新也順帶更新（_refresh_session）
        self.session = None
        self._session_ts = 0.0
        self._refresh_session()
        self._daily_cache = None
        self._daily_fetched_at = 0.0        # 手上這份日線快取「實際取得」的時刻（算快取年齡用）
        self._next_daily_refresh_at = 0.0   # 下次嘗試刷新日線的時刻（成功 +1h、失敗/殘缺 +5 分）
        self._short_len = None              # 最近一次刷新回傳不足 50 根時的根數（新股提示用）
        self._chip = None           # 台股籌碼/估值（每小時隨日線刷新一次）
        self._chip_dates = {}       # 各籌碼來源的資料日（單一來源抓不到時沿用上一輪要用，見 _merge_chip）
        self._chip_err = None       # 最近一次籌碼刷新的失敗原因（成功即清；見 _refresh_chip）
        self._chip_lost = []        # 本輪沒抓到、也沒有舊值可用的來源（該維度當無資料）
        self._next_chip_retry_at = 0.0  # 籌碼失敗後的下次重試時刻（成功即歸零；見 _fetch 末段）
        self._mmr = None            # 大盤融資維持率（僅顯示不計分；抓不到沿用上一輪）
        self._bg_ts = 0.0           # 背景標的觸價巡檢的上次執行時刻（見 BG_QUOTE_SEC）
        self._shares_out = None     # 台股已發行股數（週轉率用；tw_chip 內部已日快取，這裡存最近一次結果）
        self._last_live_vol = None       # 即時成交量快取（Yahoo 該欄位偶爾單次缺漏，見 _resolve_volume）
        self._last_live_vol_ts = 0.0
        self._last_live_vol_day = None   # 快取那筆量所屬的交易所當地日期（跨日即作廢）
        self._stale_note = None          # 日線刷新失敗沿用舊快取時的畫面標註（成功刷新即清除）
        self._alert_state = {}           # E2 警戒武裝旗標（per symbol，session 記憶體）
        self._alert_banner = []          # 最近一批警戒事件顯示列（保留到下批事件覆蓋）

    def _fetch(self):
        """日線每小時重抓+重算一次（避免 60s 迴圈重抓 10y OHLC 與全套指標）；台股一併刷新籌碼。
        每小時刷新失敗但手上有快取 → 退回舊快取＋畫面標註（現價線本就獨立每 60s 抓，
        不因日線源短暫故障讓整頁被錯誤訊息取代），RETRY_REFRESH_SEC 後再試；
        無快取（首抓失敗）才拋給 run() 走重試/回上層。

        「快取取得時刻」與「下次重試時刻」分兩欄（2026-12-02 異族審查 No.6）：舊版拿同一個
        `_daily_ts` 兼兩職，失敗時把它推成重試計時器 → 斷 6 小時畫面仍寫「沿用 60 分鐘前快取」。
        回傳不足 50 根（上游截斷、不拋例外）比照失敗：有舊快取就標註＋退避 RETRY_REFRESH_SEC，
        舊版此路徑不標註也不推計時器，每 60 秒重打一次 10 年 OHLC。"""
        if self._daily_cache is None or time.time() >= self._next_daily_refresh_at:
            try:
                raw = fetch_ohlc(self.yahoo)
                # 根數不足先擋、不送指標：實測 20 根合成日線進 calculate_technical_indicators 會拋
                # 「Columns must be same length as key」，新股就被當成暫時性錯誤白重試（No.11）
                df = (calculate_technical_indicators(raw)
                      if raw is not None and len(raw) >= 50 else raw)
            except Exception as e:  # noqa: BLE001
                if self._daily_cache is None:
                    raise
                self._mark_stale(f"日線刷新失敗（{str(e)[:60]}）")
                return self._daily_cache
            if df is not None and not df.empty and len(df) >= 50:
                self._stale_note = None
                self._short_len = None
                self._daily_cache = df
                self._daily_fetched_at = time.time()
                self._next_daily_refresh_at = self._daily_fetched_at + self.DAILY_REFRESH_SEC
                if self.info["kind"] == "intl_stock":
                    self._refresh_session(force=True)   # 半日市等時段變動隨每小時刷新帶入
                if self.is_tw:
                    self._refresh_chip(df)
            else:
                self._short_len = 0 if df is None else len(df)
                if self._daily_cache is not None:
                    self._mark_stale(f"日線刷新只回 {self._short_len} 根（不足 50）")
        # 籌碼失敗的短週期重試：日線沒到刷新點也照樣補抓籌碼（No.4 後續；舊版要等 1 小時）
        elif (self.is_tw and self._chip_err and self._daily_cache is not None
              and time.time() >= self._next_chip_retry_at):
            self._refresh_chip(self._daily_cache)
        return self._daily_cache

    def _mark_stale(self, why: str):
        """刷新失敗／殘缺但有舊快取：標註真實快取年齡，RETRY_REFRESH_SEC 後再試。"""
        age_min = int((time.time() - self._daily_fetched_at) // 60)
        self._stale_note = f"  ⚠ {why}，沿用 {age_min} 分鐘前快取"
        self._next_daily_refresh_at = time.time() + self.RETRY_REFRESH_SEC

    def _refresh_session(self, force: bool = False):
        """海外股交易時段（Yahoo meta）。非海外股不打網路。
        force=False：只在目前為 None 時重抓（建構時／每輪 render）；
        force=True：每小時日線刷新成功時更新（抓不到就保留舊值，不退回 None）。
        舊版只在建構時抓一次，首抓遇瞬斷就整個 session 退回美股時段（2026-12-02 異族審查 No.9）。"""
        if self.info["kind"] != "intl_stock" or (self.session is not None and not force):
            return
        new = trading_session(fetch_quote_meta(self.yahoo))
        self._session_ts = time.time()
        if new is not None:
            self.session = new

    def _market_tz(self) -> str:
        """本標的的交易所時區名（日期判讀用）：海外股取 session、台股台北、幣對 UTC、其餘美東。"""
        if self.session:
            return self.session["tz"]
        if self.is_crypto:
            return "UTC"
        return "Asia/Taipei" if self.is_tw else "America/New_York"

    def _bar_date(self, ts):
        """日線索引（fetch_ohlc 口徑：UTC epoch 轉 naive）→ 該根所屬的交易日。
        海外股（有 session）轉交易所當地日期：澳／紐開盤落在 UTC 前一天，直接取 .date()
        會讓 forming 判定恆為 False（2026-12-02 異族審查 No.3）。台股／美股／幣對維持原口徑
        （開盤皆在 UTC 同一天，幣對本就以 UTC 為日界），不改 fetch_ohlc 的輸出。"""
        import pandas as pd
        if not isinstance(ts, (pd.Timestamp, datetime.datetime)):
            return ts
        ts = pd.Timestamp(ts)
        if self.session:
            if ts.tzinfo is None:
                ts = ts.tz_localize("UTC")
            return ts.tz_convert(self.session["tz"]).date()
        return ts.date()

    def _quote_day(self, ts_epoch):
        """即時報價時間戳（epoch 秒）→ 交易所當地日期；缺值回 None。"""
        if not ts_epoch:
            return None
        from zoneinfo import ZoneInfo
        return datetime.datetime.fromtimestamp(ts_epoch, ZoneInfo(self._market_tz())).date()

    def _today(self):
        from zoneinfo import ZoneInfo
        return datetime.datetime.now(ZoneInfo(self._market_tz())).date()

    def _resolve_volume(self, live: dict, now=None):
        """即時成交量 → (量, 標註, 所屬交易日)；量為 None＝整行不顯示。

        2026-12-02 異族審查 No.8 修正三件事（`resolve_live_volume` 本身不動，其「0 視同缺漏」
        的語意在此改由呼叫端分流）：
          ① 0 與 None 分開：0 是真讀數（開盤前／集合競價尚無成交），不再退回快取拿昨量充數；
          ② 快取跨日（報價日期換了）或逾 LIVE_VOL_MAX_AGE_SEC 即作廢；
          ③ 回傳量所屬的交易日，畫面依它標「今日／MM-DD」，不再硬寫「今日」。"""
        now = time.time() if now is None else now
        q_day = self._quote_day(live.get("ts"))
        if self._last_live_vol is not None and (
                now - self._last_live_vol_ts > self.LIVE_VOL_MAX_AGE_SEC
                or (q_day is not None and self._last_live_vol_day is not None
                    and q_day != self._last_live_vol_day)):
            self._last_live_vol = self._last_live_vol_day = None
        raw = live.get("volume")
        if raw is not None:
            self._last_live_vol, self._last_live_vol_ts, self._last_live_vol_day = raw, now, q_day
            return raw, "", q_day
        vol, note = resolve_live_volume(None, self._last_live_vol, self._last_live_vol_ts,
                                        self.REFRESH_SEC, now=now)
        return vol, note, (self._last_live_vol_day if vol is not None else None)

    def _day_label(self, day) -> str:
        if day is None:
            return "最新"
        return "今日" if day == self._today() else f"{day:%m-%d}"

    def _refresh_chip(self, df):
        """台股籌碼/估值刷新（對齊最新日線日期；TWSE 全量檔為 EOD，盤中用最後交易日）。

        **例外一律吸收**：此處原本沒有 try/except，TWSE/TPEx 一有連線問題就會把例外
        丟出 `_fetch` → `run()` 當成「擷取失敗」走 transient 重試分支（整頁換成錯誤訊息、
        等 10 秒、fails+1），但那時**價格/趨勢/量能/K 線全都是好的**，只是籌碼那一塊拿不到。
        2026-08-11 以模擬 TWSE 逾時實測確認此路徑。
        改為：保留上一輪 `_chip`（TWSE 是 EOD 檔，舊一天仍是真資料，畫面的
        `籌碼資料截至 as_of` 會如實顯示是哪天），只記錯誤讓說明欄標註；CHIP_RETRY_SEC（5 分）後由 _fetch 短週期重試，不等每小時日線刷新。

        **四源全 None 也算失敗**（2026-12-02 異族審查 No.4，實測確認）：`get_chip_bundle` 的各
        抓取函式自吞網路例外，斷線時**不拋例外**而是回 `{margin/institutional/valuation/tdcc:
        None, as_of}` 空殼。舊版拿它覆寫上一輪有效籌碼、清掉錯誤旗標，面板把估值等維度當 0 分
        → 操作建議可從「分批止盈」翻成「順勢持有」並觸發訊號變化響鈴。現在空殼當失敗：不覆寫、
        設 `_chip_err`；首輪就空殼則 `_chip` 維持 None，render 走通用軸分支。
        `get_chip_bundle` 本身的回傳行為不改（tw_chip 其他呼叫端依賴「抓不到為 None」語意）。"""
        from service.tw_chip import get_chip_bundle, get_market_margin_ratio, get_shares_outstanding
        try:
            bundle = get_chip_bundle(self.display, df.index[-1].strftime("%Y%m%d"))
            if not bundle or all(bundle.get(k) is None for k in _CHIP_SOURCES):
                raise RuntimeError("TWSE/TPEx 籌碼四源皆無回應")
            self._chip, self._chip_dates, carried = _merge_chip(
                self._chip, self._chip_dates, bundle, self._today())
            self._shares_out = get_shares_outstanding(self.display)
            # 部分來源沿用舊值、或沒抓到又沒舊值可用（剛開啟時）→ 都標註、都走短週期重試，直到補齊
            have_old = {k for k, _ in carried}
            self._chip_lost = [k for k in bundle.get("missing") or () if k not in have_old]
            notes = [f"{_CHIP_ZH[k]}用 {d[4:6]}-{d[6:]} 的" for k, d in carried]
            notes += [f"{_CHIP_ZH[k]}沒抓到" for k in self._chip_lost]
            self._chip_err = "、".join(notes) or None
            self._next_chip_retry_at = time.time() + self.CHIP_RETRY_SEC if notes else 0.0
        except Exception as e:      # noqa: BLE001 — 籌碼源故障不得中斷監控（見 docstring）
            self._chip_lost = []
            self._chip_err = str(e)[:70]
            self._next_chip_retry_at = time.time() + self.CHIP_RETRY_SEC
        # 大盤維持率與個股籌碼分開吸收例外：它多打兩個官方檔，失敗不該連累籌碼面板
        if self._chip:
            try:
                self._mmr = get_market_margin_ratio(
                    self._chip["as_of"] or df.index[-1].strftime("%Y%m%d")) or self._mmr
            except Exception:       # noqa: BLE001 — 僅顯示用，失敗沿用上一輪
                pass

    def _background_events(self, sym_key, plans_all, pending=None):
        """watch_plan 其餘標的的觸價巡檢（盯一檔不漏他檔）→ 事件列表。

        每 `BG_QUOTE_SEC` 才跑一輪、上限 `BG_QUOTE_MAX` 檔（限流理由見類別常數註解）；
        未屆期直接回 []（零網路請求）。**先剔本標的再取上限**，實際發數恆為 BG_QUOTE_MAX
        ——原本是先 `[:9]` 後 skip 本標的，本標的不在計畫內時會多打一發，與註解宣稱的
        「上限 8 檔」對不上。
        自成一個方法而非埋在 render 裡：render 要真實日線+終端機才跑得動，節流與上限
        這兩件事得能單獨驗（否則只能在測試裡複製一份迴圈，那等於驗自己寫的副本）。

        本標的判定用 `_plan_key` 正規化（`2330.TW` 與 `2330` 是同一檔，No.5）；武裝狀態也以
        正規化鍵存。`pending` 給了就把新狀態寫進它、由 render 在告警完成後才一併提交
        （兩階段提交，No.7）；None 時直接寫 `_alert_state`（單獨呼叫／測試用）。
        單一背景標的任何例外都只略過該檔，不連累主畫面（舊版只接 ValueError）。"""
        if time.time() - self._bg_ts < self.BG_QUOTE_SEC:
            return []
        self._bg_ts = time.time()
        target = self._alert_state if pending is None else pending
        events = []
        others = [(s, p) for s, p in plans_all.items() if _plan_key(s) != sym_key]
        for sym, p in others[:self.BG_QUOTE_MAX]:
            key = _plan_key(sym)
            try:
                q = fetch_live_quote(classify_symbol(sym)["yahoo"])
                if not q.get("price"):
                    continue
                evs, st_bg = check_price_events(p, q["price"], self._alert_state.get(key, {}))
            except Exception:       # noqa: BLE001 — 單一背景標的壞掉不得中斷本標的監控
                continue
            target[key] = st_bg
            events += [dict(e, msg=e["msg"] + "〔背景標的〕") for e in evs]
        return events

    def _adjusted_view(self, df):
        """逃頂雷達用的含息還原日線＋重算指標；同一份日線只算一次（日線每小時才換）。"""
        if df["adj_factor"].eq(1.0).all() if "adj_factor" in df.columns else True:
            return df                       # 沒配息 → 與原本完全相同
        cached = getattr(self, "_adj_view", None)
        if cached is None or cached[0] is not df:
            self._adj_view = cached = (df, calculate_technical_indicators(dividend_adjusted(df)))
        return cached[1]

    def render(self, df):
        os.system("cls" if os.name == "nt" else "clear")
        now = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        nxt = (datetime.datetime.now()
               + datetime.timedelta(seconds=self.REFRESH_SEC)).strftime("%H:%M:%S")
        row = df.iloc[-1]
        close = float(row["close"])
        trend = compute_trend_score(row, df)
        mom = _short_momentum(df)

        if self.info["kind"] == "intl_stock" and self.session is None:
            self._refresh_session()          # 建構時 meta 沒抓到 → 每輪再試（No.9）

        # 現價：每 60s 抓 Yahoo 即時報價（盤中即時、盤後為收盤）；與每小時的日線+指標分離。
        # 提前到 52 週位置／ATR 之前：兩者改吃當下有效價 eff_price（No.2），與交易計畫同一基準。
        live = fetch_live_quote(self.yahoo)
        eff_price = live["price"] if live.get("price") else close

        # 52 週高低（W-4：改用 high/low 欄含盤中影線，符合「52週高/低」一般理解口徑；
        # 原用 close 極值僅為「52週收盤高/低」，較窄）。極值併入即時價，見 _week52_range
        hi, lo, pos = _week52_range(df, eff_price)

        axis = "趨勢方向＋籌碼逃頂" if self.is_tw else "趨勢方向（順勢軸）"
        header = [
            f"  通用監控儀表板 · {self.kind_label} · {axis}",
            f"  監測時間  {now}     邏輯來源  Cow 單一來源（core）",
            f"  代號      {self.display}（{self.yahoo}）     現價 {self.REFRESH_SEC}s｜日線每小時",
        ]
        if live.get("price"):
            fr = live_quote_freshness(live, is_tw=self.is_tw, session=self.session)
            chg_txt = "" if fr["chg_pct"] is None else f"  {fr['chg_pct']:+.2f}%"
            price_line = f"  現價          {_fmt_price(live['price'])}{chg_txt}   {fr['label']}"
        else:
            price_line = f"  現價          {_fmt_price(close)}   （日線收盤）"
        # 「最新日線」若恰逢今日進行式棒（Yahoo 盤中即時更新的今日 1d bar），數字會跟「現價」
        # 完全重複（同日同價，看起來像多餘），改顯示前一個已結算交易日收盤，兩者才各有意義。
        # 最後一根是否為「今日進行式」：一處判定，日線行／量能分位／逃頂雷達共用
        # （量能側若不排除這根，會拿只累積到當下的當日量去比歷史整日量，見 vol_pctile）
        # 日期一律經 _bar_date：海外股轉交易所當地日（No.3），其餘與舊版相同
        forming = len(df) >= 2 and is_daily_bar_forming(self._bar_date(df.index[-1]), self.is_tw,
                                                        is_crypto=self.is_crypto,
                                                        session=self.session)
        if forming:
            daily_date, daily_close = self._bar_date(df.index[-2]), float(df.iloc[-2]["close"])
            daily_line = f"  前一交易日    {daily_date} 收 {_fmt_price(daily_close)}（{len(df)} 根）"
        else:
            daily_line = (f"  最新日線      {self._bar_date(df.index[-1])} 收 {_fmt_price(close)}"
                          f"（{len(df)} 根）")
        quote = [
            price_line,
            daily_line,
            f"  52週高/低     {_fmt_price(hi)} / {_fmt_price(lo)}   （位置 {pos:.0f}%）",
            f"  短線動能      {mom}",
        ]
        if self._stale_note:
            quote.append(self._stale_note)
        # 即時成交量（同一次 fetch_live_quote 內含，零額外網路成本）＋量能分位（個股自身歷史，複用
        # 台股高側「量能見頂」既有邏輯）＋週轉率（台股才有，需已發行股數，來源 TWSE/TPEx OpenAPI）。
        # Yahoo 回應偶爾單次缺漏 regularMarketVolume（價格欄位正常、僅此欄漏），退回快取避免
        # 每次刷新忽有忽無地閃爍；快取跨日／逾時作廢、0 是真讀數（見 _resolve_volume，No.8）。
        unit = f" {self.vol_unit}" if self.vol_unit else ""
        live_vol, vol_note, vol_day = self._resolve_volume(live)
        day_lbl = self._day_label(vol_day)
        if live_vol is not None:
            day_txt = "" if day_lbl == "今日" else f"（{day_lbl} 報價）"
            vol_line = f"  即時成交量    {live_vol:,.0f}{unit}{day_txt}{vol_note}"
            if self.is_tw and self._shares_out:
                vol_line += f"（週轉率 {live_vol / self._shares_out * 100:.2f}%）"
            quote.append(vol_line)
        # 口徑：近 N 日均量在「個股自身歷史同口徑均量」的排名（midrank 分位），**不是**量比倍數；
        # 盤中今日棒還沒累積完，均量只取已結算日（否則早盤把半天量拌進去，永遠顯示低分位）。
        # 分位與量比**並列兩行**：使用者會拿「今日量 ÷ N 日均量」去驗算分位（分母不同、不可
        # 互推），只寫分位必再被誤讀，故兩個問題各給各的數字（見 `vol_snapshot` docstring）。
        vol_snap = vol_snapshot(df, drop_last=forming)
        if vol_snap is not None:
            tail = "，今日未結算不計" if forming else ""
            # 母體起算日＝實際母體首筆（剔無量列＋rolling 暖機後），不是 df 第一根（No.8）
            since = self._bar_date(vol_snap["pop_start"]) if "pop_start" in vol_snap else ""
            quote.append(
                f"  量能分位      近{VOL_WINDOW}日均量 {vol_snap['ma']:,.0f}{unit} → "
                f"{vol_snap['pctile'] * 100:.0f}分位"
                f"（母體＝{since} 起每日的{VOL_WINDOW}日均量 {vol_snap['n_pop']:,} 筆{tail}）")
            ratio_line = (f"  量比          近{VOL_WINDOW}日均量 ÷ 近{vol_snap['ref_window']}日均量"
                          f" {vol_snap['ratio']:.2f}x")
            if live_vol is not None:
                ratio_line += (f"｜{day_lbl} {live_vol:,.0f}{unit} ＝ 近{VOL_WINDOW}日均量的"
                               f" {live_vol / vol_snap['ma']:.2f}x")
            quote.append(ratio_line)
        # 時間序列動能（3/6/12M 報酬）— 參考訊號，未計入加權（待回測）
        quote += momentum_ref_rows(df)
        # 風控框架（ATR 停損 + 近 60 日支撐壓力風報比）— 支撐用近期低（股票無動態地板）。
        # 基準價用 eff_price（No.2）：與交易計畫面板同一基準，不吃最多舊 1 小時的快取收盤
        quote += _atr_risk_rows(df, eff_price, support=None)

        # 交易計畫（E1）：watch_plan.json 有本代號計畫才顯示（無計畫＝畫面與從前完全相同）。
        # 距離以當下有效價計（有即時報價用即時、否則日線收盤）；檔案壞掉只出警示行不中斷監控。
        # key 以 _plan_key 正規化比對（No.5）；載入任何例外都降級成警示行（No.10）
        sym_key = self.display.upper()
        try:
            plans_all, plan_errs = load_plans_cached()   # 一次取用，背景巡檢（E2）也吃這份
        except Exception as e:      # noqa: BLE001 — 計畫檔再怎麼壞都不得中斷監控
            plans_all, plan_errs = {}, [f"watch_plan.json 載入失敗：{str(e)[:80]}"]
        plan = next((p for s, p in plans_all.items() if _plan_key(s) == sym_key), None)
        plan_rows = plan_panel_rows(plan, eff_price, fmt=_fmt_price) if plan else []
        plan_rows += [f"  ⚠ {e}" for e in plan_errs]
        _, trend_rows = _panel_trend(trend, "趨勢方向（順勢）",
                                     ("ma_structure", "macd", "slope", "adx"))
        ct_trend = f"趨勢  {trend[0]:+d}/±100  {_bar_signed(trend[0])}  {trend_meta(trend[0])[0]}"

        # 台股：逃頂（籌碼面）+ composite（趨勢×逃頂）；美股：僅趨勢×短線 stance
        top_rows = None
        high = None                     # E3 日誌快照用（fallback 分支無逃頂分數）
        ct_top = ""
        if self.is_tw and self._chip is not None:
            # 法人可能單獨沿用更舊的一天（_merge_chip）→ 均量要截到法人自己的資料日
            chip = {**self._chip, "inst_as_of": self._chip_dates.get("institutional")}
            adj_df = self._adjusted_view(df)      # row 與 df 要同一份：RSI 讀 row、背離讀 df
            high = compute_relative_high_tw(adj_df.iloc[-1], adj_df, chip=chip, forming_last=forming)
            cap = reachable_max_tw(high[1])
            _, top_rows = _panel(high, relative_high_tw_meta, cap, "逃頂訊號（台股籌碼）",
                                 ("technical", "valuation", "volume", "leverage", "institution",
                                  "tdcc", "vol_price"))
            ct_top = (f"逃頂  {high[0]}/100{f'（可得≤{cap}）' if cap < 100 else ''}  "
                      f"{_bar(high[0], 100)}  {relative_high_tw_meta(high[0])[0]}")
            # 抄底分數不進 composite（2026-12-25 撤下：四維總分 AUC 0.486），
            # 台股因此不會再出現回踩加倉／左側佈局這類「因為便宜」的建議。
            ct_comp, comp_rows, act = _composite_panel(trend[0], high[0])
            note = [f"  籌碼資料截至 {self._chip.get('as_of') or '—'}（TWSE EOD；今日未收/連假自動取最近交易日）",
                    "  ⚠ 台股逃頂 v0.5〔2026-07-02 全市場 swing 回測拍板〕：靠估值(PE/PB絕對",
                    "     AUC~0.63)+量能見頂(0.648)；已移除逃頂結構(0.483)。",
                    "     抄底分數已撤下（2026-12-25）：重驗總分 AUC 0.486，與亂猜無異。",
                    "     法人、量價背離(2026-11-20 修正回測 0.509)為弱維(AUC<0.55) 僅參考。",
                    "     技術、量價用含息還原價（除息缺口不算下跌），RSI 可能與上方短線動能不同；",
                    "     上列 AUC 是未還原口徑算的，尚未重跑。"]
            note.insert(1, _mmr_line(self._mmr))
            if self._chip_err:
                # 籌碼源本輪失敗但手上有舊 EOD 檔 → 續用並如實標註（上方 as_of 就是它的日期）
                # 沒有舊值可用的來源那一維是 0 分，不是「沒訊號」，不可寫成沿用
                how = "沒抓到的維度暫以 0 分計" if self._chip_lost else "沿用上表日期資料"
                note.insert(1, f"  ⚠ 本輪籌碼刷新失敗（{self._chip_err}），{how}；{self.CHIP_RETRY_SEC // 60} 分鐘內自動再試")
        else:
            # C1（2026-07-04 拍板，2026-07-06 落地）：美股/其他非台股標的的逃頂/抄底通用軸
            # 面板已撤下（曾以 relative_high_us/relative_low_us 純 OHLCV 實作，2026-07-02
            # 家用網路回測 50 檔三維全近雜訊 AUC~0.5，權重未獲實證）。台股籌碼未就緒時亦走此分支。
            act = compute_trend_stance(trend[0], mom)
            _, comp_rows = _panel_stance(
                "操作", f"{act['emoji']} {act['action']}", act["detail"])
            ct_comp = f"操作  {act['emoji']} {act['action']}"
            if self.is_tw:
                why = f"（{self._chip_err}）" if self._chip_err else ""
                note = [f"  ⚠ 台股籌碼資料尚未就緒{why} → 暫僅通用軸（趨勢方向＋技術＋短線動能）。"]
            else:
                note = ["  ⚠ 美股/其他標的無籌碼/估值免費源 → 僅通用軸（趨勢方向＋技術＋短線動能）。",
                        "     股票版逃頂/抄底（融資融券/法人/期權IV）列為後續 Phase。"]

        # 部位上限（2026-12-08）：風險預算 ÷ 停損距離反推，與操作面板建議倉位取小。
        # 要等 act 算完才知道 pos 區間，故不跟上方 _atr_risk_rows 一起放；美股 stance 無 pos → 只顯示上限。
        quote += _position_cap_row(_compute_atr_risk(df, eff_price), (act or {}).get("pos_low"),
                                   (act or {}).get("pos_high"))

        # ── E2 警戒引擎：本標的觸價/訊號變化＋watch_plan 其餘標的背景觸價（盯一檔不漏他檔）──
        # 兩階段提交（No.7）：新武裝狀態先收進 pending，橫幅／日誌／響鈴都完成後才寫回
        # _alert_state。中途任何例外 → 狀態不前進，下一輪同一價位會重新觸發，不會吞掉停損告警。
        events, pending = [], {}
        st_sym = self._alert_state.get(sym_key, {})
        if plan is not None:
            evs, st_sym = check_price_events(plan, eff_price, st_sym)
            events += evs
        evs, st_sym = check_signal_change(sym_key, (act or {}).get("action_key"),
                                          (act or {}).get("action"), st_sym)
        events += evs
        pending[sym_key] = st_sym
        events += self._background_events(sym_key, plans_all, pending=pending)
        if events:
            self._alert_banner = banner_rows(events)   # 保留顯示直到下批事件覆蓋
            # E3：事件＋觸發當下訊號快照落日誌（背景標的無本畫面分數 → 快照僅本標的事件附）
            snap = {"trend": trend[0], "high": high[0] if high else None,
                    "low": None, "action_key": (act or {}).get("action_key")}
            for e in events:
                journal_append(journal_record(e, snap if _plan_key(e["symbol"]) == sym_key else None))
            notify_beep()
        self._alert_state.update(pending)
        self._last_eff_price = eff_price               # e 鍵執行標記（E3）記價用

        # 兩欄並排：操作｜趨勢；台股另有逃頂（單獨佔全寬）
        panels = [(t, r) for t, r in ((ct_comp, comp_rows), (ct_trend, trend_rows),
                                      (ct_top, top_rows)) if r]

        w_full = max((_dw(c) for c in (header + quote + note + plan_rows + self._alert_banner)),
                     default=40)
        col_need = max((_dw(t) for t, _ in panels), default=40) + 4   # +4：┌─ … ─┐ 邊距
        col_need = max(col_need, _MIN_COL_W)   # 每欄至少 _MIN_COL_W（拉寬 + 容對齊後子項）
        W = max(w_full, 2 * col_need + 2, _dw("即時行情") + 4)
        wl = (W - 2) // 2
        wr = (W - 2) - wl

        left = [_edge("╔", "═", "╗", W), _row(header[0], W, "║"), _edge("╠", "═", "╣", W)]
        left += [_row(h, W, "║") for h in header[1:]]
        left.append(_edge("╚", "═", "╝", W))

        if self._alert_banner:
            left += ["", _title("⚠ 警戒", W)]
            left += [_row(r, W) for r in self._alert_banner]
            left.append(_edge("└", "─", "┘", W))

        left += ["", _title("即時行情", W)]
        left += [_row(r, W) for r in quote]
        left.append(_edge("└", "─", "┘", W))

        if plan_rows:
            left += ["", _title("交易計畫", W)]
            left += [_row(r, W) for r in plan_rows]
            left.append(_edge("└", "─", "┘", W))

        for i in range(0, len(panels), 2):
            left.append("")
            if i + 1 < len(panels):
                left.extend(_pair_lines(panels[i], panels[i + 1], wl, wr))
            else:                                    # 奇數面板（台股的逃頂）→ 佔全寬
                left.extend(_panel_block(panels[i][0], panels[i][1], W))

        left += ["", _title("說明", W)]
        for r in note:
            left += [_row(seg, W) for seg in _wrap_display(r, W)]
        left.append(_edge("└", "─", "┘", W))

        left += ["", f"  下次刷新 {nxt}    （b 重選代號｜e 記錄已執行｜q 結束）"]

        # 右側全高 K 線側欄（近 30 日日線，與 BitcoinMonitor 同一份 helper；
        # 終端機過窄/資料不足自動退回單欄）。均線組依市場類別取（台股 5/20/60/240 週月季年線，
        # 美股/幣 5/20/200 國際慣例——「根/年」不同，見 core.term_ui 的 KLINE_MAS 註解）。
        _print_with_kline(left, W, df, BitcoinMonitor.KLINE_DAYS,
                          mas=kline_mas_for(self.info["kind"]))

    def run(self):
        fails = 0                   # 連續暫時性失敗計數（成功一輪即歸零）
        while True:
            err = None
            try:
                df = self._fetch()
                insufficient = df is None or df.empty or len(df) < 50
            except RuntimeError as e:
                # fetch_ohlc「無資料」：真的無資料／404 才是永久性失敗（代號打錯/已下市），
                # 重試只會無限撞 Yahoo；底層是網路／限流（__cause__）則走暫時性重試（No.1）
                if not _is_transient_fetch_error(e):
                    print(f"[錯誤] {e}（代號可能有誤或已下市），回代號選單。")
                    return "back"
                insufficient, err = True, e.__cause__
            except Exception as e:  # noqa: BLE001
                insufficient, err = True, e
            if insufficient:
                if err is None:
                    # 沒有例外、只是根數不足（新上市／新掛牌）：確定性結果，10 秒後不會變多（No.11）
                    n = f"僅 {self._short_len} 根" if self._short_len is not None else "不足"
                    print(f"資料不足（{self.yahoo}）：日線{n}，未滿 50 根無法計算指標"
                          f"（新上市／新掛牌？），回代號選單。")
                    return "back"
                fails += 1
                msg = f"擷取失敗（{self.yahoo}）：{err}"
                if fails >= self.MAX_TRANSIENT_FAILS:
                    print(f"{msg}，連續 {fails} 次，回代號選單。")
                    return "back"
                print(f"{msg}，10 秒後重試…（b 回選單｜q 結束）")
                cmd = interruptible_wait(10, nav=True)
                if cmd in ("back", "quit"):     # 重試等待中只認 b/q；e（exec）無計畫可記，忽略（No.11）
                    return cmd
                continue
            fails = 0
            try:
                self.render(df)
            except Exception as e:  # noqa: BLE001 — 渲染例外不終結監控（多為即時報價/終端邊角）
                print(f"畫面更新失敗：{e}，{self.REFRESH_SEC}s 後重試…")
            cmd = interruptible_wait(self.REFRESH_SEC, nav=True)
            if cmd == "exec":       # e 鍵：記「已依計畫執行」後繼續監控，不中斷（E3）
                sym = self.display.upper()
                journal_append(journal_record(
                    {"symbol": sym, "event": "executed", "price": getattr(self, "_last_eff_price", None),
                     "msg": "使用者標記：已依計畫執行"}))
                self._alert_banner = [f"  {datetime.datetime.now():%H:%M}  {sym}  📝 已記錄執行標記"]
                continue
            if cmd:
                return cmd          # 'back'（回上層重選）/ 'quit'（結束）


def _prompt_symbol() -> str:
    print("═" * 56)
    print("  Cow 通用監控  ·  輸入代號進入儀表板")
    print("  範例：BTCUSDT / ETHUSDT / SOLUSDT（幣）｜2330 / 0050（台股）｜QQQ / NVDA（美股）")
    print("─" * 56)
    return input("  代號 > ").strip()


def _build_monitor(info: dict):
    """依市場類別建對應 monitor（nav=True → 儀表板內可按鍵回上層/結束）。"""
    if info["is_btc"]:
        return BitcoinMonitor(nav=True)             # 完整逃頂五維＋抄底五維（原封不動）
    if info["kind"] == "crypto":
        # 非 BTC 幣對：完整逃頂/抄底，但停用 BTC 專屬維度（ETF/SOPR/BTC.D/四季論/礦工/冪律）
        # 可得天花板：逃頂 derivatives30+technical25+F&G10=65；抄底 cycle25+deriv20+tech20+F&G10=75
        return BitcoinMonitor(
            symbol=info["binance"], coin_symbol=info["coin"], is_btc=False,
            top_cap=65, low_cap=75, oi_unit=info["base"], nav=True,
            title=f"{info['base']} 加密雙向監控 · 逃頂(可得≤65) + 抄底(可得≤75)",
        )
    return UniversalMonitor(info)                   # 股票：台股含籌碼逃頂，美股/海外股僅通用軸


def main():
    """輸入代號 → 進儀表板；儀表板內按 b 回此處重選、q 結束（Ctrl+C 亦可強制結束）。"""
    argv_raw = sys.argv[1] if len(sys.argv) > 1 else None
    while True:
        try:
            raw = argv_raw or _prompt_symbol()
        except (KeyboardInterrupt, EOFError):       # 提示符按 Ctrl+C / Ctrl+Z → 乾淨結束不吐 traceback
            print("\n結束。")
            return
        argv_raw = None                             # 命令列代號只用第一次；回上層後一律重新提示
        try:
            info = classify_symbol(raw)
        except ValueError as e:
            print(f"[錯誤] {e}")
            continue
        kind_label = KIND_LABEL.get(info["kind"], info["kind"])
        if info["is_btc"]:
            label = "BTC 完整雙向雷達（逃頂五維＋抄底五維）"
        elif info["kind"] == "crypto":
            label = f"{info['base']} 加密雙向雷達（逃頂/抄底，停用 BTC 專屬維度）"
        elif info["kind"] == "tw_stock":
            label = f"{kind_label} 籌碼逃頂＋操作建議（籌碼未就緒時退通用軸）"
        else:
            label = f"{kind_label} 通用軸（趨勢方向）"
        print(f"\n→ 判定：{info['display']}（{kind_label}）→ {label}\n")

        try:
            time.sleep(0.8)
            cmd = _build_monitor(info).run()
        except KeyboardInterrupt:
            print("\n結束。")
            return
        if cmd == "quit":
            print("\n結束。")
            return
        # cmd == 'back'（或 None）→ 回到迴圈頂端重選代號


if __name__ == "__main__":
    main()
