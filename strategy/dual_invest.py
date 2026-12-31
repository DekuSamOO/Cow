"""
strategy/dual_invest.py
雙幣理財策略引擎
- Black-Scholes APY 計算
- 梯形行權價建議
- 每日滾倉回測
純 Python，無 Streamlit 依賴

[Task #6] 動態無風險利率:
原始: r = 0.04  (寫死 4%，與市場脫節)
新版: 優先從 DeFiLlama Aave USDT 供應利率取得，
      網路失敗時 fallback 到 MakerDAO DSR，
      最終 fallback 到固定 4%。
利率每次呼叫 calculate_bs_apy() 都是動態獲取（帶本地快取避免重複請求）。
"""
import math
import time
import numpy as np
import pandas as pd
from core.http_client import safe_get
import urllib3          # [Task #1] SSL 警告靜默（與其他模組一致）
from datetime import timedelta

# 從集中設定檔讀取環境參數與雙幣策略參數
from config import SSL_VERIFY, DUAL_INVEST_COOLDOWN_DAYS

# [Task #1] 動態 SSL：本地端關閉警告；雲端 SSL_VERIFY=True 不需要關閉
if not SSL_VERIFY:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ──────────────────────────────────────────────────────────────────────────────
# [Task #6] 動態無風險利率快取
# 使用模組等級變數做簡單 TTL 快取（避免每次 BS 計算都發 HTTP 請求）
# TTL = 3600 秒（1 小時）
# ──────────────────────────────────────────────────────────────────────────────
_risk_free_rate_cache  = {"rate": None, "ts": 0.0}  # {rate: float, ts: unix timestamp}
_RISK_FREE_CACHE_TTL   = 3600  # 快取有效期（秒）
_RISK_FREE_FALLBACK    = 0.04  # 最終 fallback: 4%


def _fetch_defi_risk_free_rate() -> float | None:
    """
    單次請求 DeFiLlama pools API，依序搜尋：
      1. Aave V3 (Ethereum) USDT 供應利率（首選）
      2. MakerDAO DSR / sDAI（備援）

    合併為單次請求避免重複下載同一份大型 JSON（原為兩次獨立請求）。
    """
    try:
        resp = safe_get(
            "https://yields.llama.fi/pools",
            timeout=8,
            verify=SSL_VERIFY,
        )
        if resp.status_code != 200:
            return None

        pools = resp.json().get('data', [])
        aave_rate = None
        maker_rate = None

        for pool in pools:
            project = pool.get('project')
            chain   = pool.get('chain')
            symbol  = pool.get('symbol')
            apy_base = pool.get('apyBase')

            if (aave_rate is None
                    and project == 'aave-v3'
                    and chain == 'Ethereum'
                    and symbol == 'USDT'
                    and apy_base is not None and apy_base > 0):
                aave_rate = float(apy_base) / 100.0
                print(f"[DynRate] Aave V3 USDT APY: {apy_base:.2f}%")

            if (maker_rate is None
                    and project == 'makerdao'
                    and chain == 'Ethereum'
                    and symbol in ('DAI', 'sDAI')
                    and apy_base is not None and apy_base > 0):
                maker_rate = float(apy_base) / 100.0
                print(f"[DynRate] MakerDAO DSR: {apy_base:.2f}%")

            if aave_rate is not None and maker_rate is not None:
                break  # 兩者都找到，提前結束迴圈

        return aave_rate or maker_rate
    except Exception as e:
        print(f"[DynRate] DeFiLlama 利率抓取失敗: {e}")
    return None


def get_dynamic_risk_free_rate() -> float:
    """
    動態獲取無風險利率（帶 1 小時本地快取）。

    取得順序:
    1. 本地快取（TTL 1 小時內直接返回）
    2. DeFiLlama Aave V3 USDT 供應利率（首選）
    3. DeFiLlama MakerDAO DSR（備援）
    4. 固定 4%（最終 fallback）

    返回: float，年化利率（小數，如 0.052 = 5.2%）
    """
    global _risk_free_rate_cache

    now = time.time()

    # 快取命中：距上次更新不超過 TTL
    if (_risk_free_rate_cache["rate"] is not None
            and now - _risk_free_rate_cache["ts"] < _RISK_FREE_CACHE_TTL):
        return _risk_free_rate_cache["rate"]

    # 單次請求同時搜尋 Aave V3 USDT 和 MakerDAO DSR
    rate = _fetch_defi_risk_free_rate()

    # 驗證合理性：DeFi 利率通常在 0.5% ~ 20% 之間，超出範圍視為異常數據
    if rate is not None and 0.005 <= rate <= 0.20:
        _risk_free_rate_cache = {"rate": rate, "ts": now}
        return rate

    # Fallback：使用固定利率，但也更新快取避免頻繁重試
    print(f"[DynRate] 使用 fallback 利率: {_RISK_FREE_FALLBACK*100:.1f}%")
    _risk_free_rate_cache = {"rate": _RISK_FREE_FALLBACK, "ts": now}
    return _RISK_FREE_FALLBACK


def calculate_bs_apy(S, K, T_days, sigma_annual, option_type='call', apy_floor=0.0, rate=None):
    """
    Black-Scholes 期權定價 → 年化 APY

    [Task #6] 無風險利率 r 改為動態獲取（取代寫死的 0.04）:
    - 優先使用 Aave V3 USDT 供應利率（DeFiLlama API）
    - 備援使用 MakerDAO DSR
    - 最終 fallback: 4%
    - 利率帶 1 小時本地快取，不影響 APY 計算效能

    回傳「公平年化」：讓整張產品現值等於本金的利率（2026-12-31，紅隊 C4-01）。
    買低鎖的是 USDT，公平值含這段期間的利息，所以一定 ≥ r；賣高鎖的是 BTC，不加 USDT 利率。
    rate：指定無風險利率；不給＝抓即時值。回測傳 0（閒置的 USDT 也沒計息，兩邊一致，
    而且結果不會隨執行當天的利率變）。
    """
    if T_days <= 0:
        return 0.0
    T = T_days / 365.0

    # [Task #6] 動態獲取無風險利率（帶快取，通常不會發出 HTTP 請求）
    r = get_dynamic_risk_free_rate() if rate is None else rate

    def norm_cdf(x):
        return 0.5 * (1 + math.erf(x / math.sqrt(2)))

    d1 = (np.log(S / K) + (r + 0.5 * sigma_annual ** 2) * T) / (sigma_annual * np.sqrt(T))
    d2 = d1 - sigma_annual * np.sqrt(T)

    if option_type == 'call':
        price = S * norm_cdf(d1) - K * np.exp(-r * T) * norm_cdf(d2)
        coupon = 1 / (1 - price / S) - 1
    else:
        price = K * np.exp(-r * T) * norm_cdf(-d2) - S * norm_cdf(-d1)
        coupon = 1 / (np.exp(-r * T) - price / K) - 1

    apy = coupon * (365 / T_days)
    # 2026-12-31 使用者拍板：畫面不再封底 5%（舊版把 0～5% 都顯示成 5%），預設 0＝不封底。
    # 有傳 apy_floor 時最後才套：先封底再加利息會把 3% 變成 8%
    return max(apy, apy_floor)


def calculate_ladder_strategy(row, product_type, t_days=3, price=None, rate=None):
    """
    生成 3 檔梯形行權價建議 (含 BS APY 預估)
    product_type: 'SELL_HIGH' | 'BUY_LOW'
    t_days: 產品期限（天），用於計算 APY，預設 3 天
    price: 現價；給了就用它算行權價下限、距離與 APY（live 顧問用），
           不給＝日線最後收盤（回測／校準用，行為不變）。ATR、布林、R/S 仍取自日線。

    Distance：現價要漲（賣高）或跌（買低）百分之幾才碰到行權價，兩邊分母都是現價、都是正值。

    資金權重 激進30%/中性30%/保守40%：2026-06-17 已回測（tests/dual_invest_ladder_calib.py）並
    經使用者拍板**維持**。實證權利金懸崖——僅激進檔賺真權利金（SELL_HIGH~25.6%/BUY_LOW~10.4%），
    中性/保守貼 APY 地板~5%（太價外）。偏保守權重＝把雙幣當「紀律性買低賣高」工具而非收益工具，
    少被行權、保部位為刻意取捨（非未擬合疏漏）。要改偏好重跑 calib 即可。
    ⚠ 2026-12-30 口徑修正，尚未重跑：當時行權率以盤中觸價判定、也沒排除週末與空頭，會高估；
    校準腳本已改看到期日收盤並套同一組濾網。上面的權利金數字也是當時的樣本。
    ⚠ 2026-12-31 起買低含本金利息、且不再封底 5%，上面的 5% 與 10.4% 都是舊口徑。
    """
    atr = row['ATR']
    close = row['close'] if price is None else float(price)
    vol_factor = 1.2 if (atr / close) > 0.02 else 1.0

    # 年化波動率 (ATR 估算)
    sigma = max((atr / close) * math.sqrt(365), 0.3)
    opt_type = 'call' if product_type == "SELL_HIGH" else 'put'

    def _apy_str(strike):
        apy = calculate_bs_apy(close, strike, t_days, sigma, opt_type, rate=rate) * 100
        return f"{apy:.1f}%"

    targets = []

    if product_type == "SELL_HIGH":
        base = max(row['BB_Upper'], row.get('R1', row['BB_Upper']))
        s1 = max(base + atr * 1.0 * vol_factor, close * 1.015)
        s2 = max(base + atr * 2.0 * vol_factor, row.get('R2', 0), s1 * 1.01)
        s3 = max(base + atr * 3.5 * vol_factor, s2 * 1.01)
        targets = [
            {"Type": "激進", "Strike": s1, "Weight": "30%",
             "Distance": (s1 / close - 1) * 100, "APY(年化)": _apy_str(s1)},
            {"Type": "中性", "Strike": s2, "Weight": "30%",
             "Distance": (s2 / close - 1) * 100, "APY(年化)": _apy_str(s2)},
            {"Type": "保守", "Strike": s3, "Weight": "40%",
             "Distance": (s3 / close - 1) * 100, "APY(年化)": _apy_str(s3)},
        ]
    elif product_type == "BUY_LOW":
        base = min(row['BB_Lower'], row.get('S1', row['BB_Lower']))
        s1 = min(base - atr * 1.0 * vol_factor, close * 0.985)
        s2 = min(base - atr * 2.0 * vol_factor, row.get('S2', 999_999), s1 * 0.99)
        s3 = min(base - atr * 3.5 * vol_factor, s2 * 0.99)
        targets = [
            {"Type": "激進", "Strike": s1, "Weight": "30%",
             "Distance": (1 - s1 / close) * 100, "APY(年化)": _apy_str(s1)},
            {"Type": "中性", "Strike": s2, "Weight": "30%",
             "Distance": (1 - s2 / close) * 100, "APY(年化)": _apy_str(s2)},
            {"Type": "保守", "Strike": s3, "Weight": "40%",
             "Distance": (1 - s3 / close) * 100, "APY(年化)": _apy_str(s3)},
        ]

    return targets


def get_current_suggestion(df, ma_short_col='EMA_20', ma_long_col='SMA_50', t_days=3, price=None):
    """生成當前雙幣理財建議（含梯形行權價與 APY 估算）。
    price：即時價，行權價／距離／APY 全部以它為準；None 退回日線最後收盤。
    趨勢與週末濾網仍看日線。"""
    if df.empty:
        return None
    curr_row = df.iloc[-1]
    curr_time = curr_row.name
    weekday = curr_time.weekday()

    is_bearish = curr_row[ma_short_col] < curr_row[ma_long_col]
    is_weekend = weekday >= 5

    sell_ladder = [] if is_weekend else calculate_ladder_strategy(curr_row, "SELL_HIGH", t_days, price)
    buy_ladder = [] if (is_weekend or is_bearish) else calculate_ladder_strategy(curr_row, "BUY_LOW", t_days, price)

    reasons = []
    if is_weekend:
        reasons.append("⚠️ **週末濾網**: 流動性較差，建議觀望。")
    if is_bearish:
        reasons.append("⚠️ **趨勢濾網**: 短均線 < 長均線 (空頭)，禁止 Buy Low。")
    reasons.append(
        f"**MA**: 短均(${curr_row[ma_short_col]:,.0f}) "
        f"{'<' if is_bearish else '>'} 長均(${curr_row[ma_long_col]:,.0f})"
    )
    reasons.append(f"**RSI**: {curr_row['RSI_14']:.1f}")
    if 'J' in curr_row:
        reasons.append(f"**KDJ(J)**: {curr_row['J']:.1f}")
    if 'ADX' in curr_row:
        reasons.append(f"**ADX**: {curr_row['ADX']:.1f} ({'強趨勢' if curr_row['ADX'] > 25 else '盤整'})")

    return {
        "time": curr_time,
        "close": curr_row['close'] if price is None else float(price),
        "sell_ladder": sell_ladder,
        "buy_ladder": buy_ladder,
        "explanation": reasons,
    }


def run_dual_investment_backtest(
    df,
    call_risk=0.5,
    put_risk=0.5,
    cooldown_days=DUAL_INVEST_COOLDOWN_DAYS,
):
    """
    雙幣理財逐日滾倉回測
    以 BTC 計價，模擬每日選擇 SELL_HIGH 或 BUY_LOW

    [Backtest Realism] 空窗期（Cooldown）模擬:
    ─────────────────────────────────────────────────────────────────
    cooldown_days: 結算後等待天數，才重新判定開單（預設 1 天）。

    真實操作中，結算後需要：
      1. 確認收到結算資產（鏈上確認 / 平台到帳）
      2. 觀察市場情緒再決定下一單方向
    直接在結算當天立即開下一單，會導致回測過度樂觀。

    實作方式：
      - 結算後記錄 cooldown_end_time = curr_time + timedelta(days=cooldown_days)
      - 在 IDLE 狀態中，若 curr_time < cooldown_end_time 則跳過開單
    ─────────────────────────────────────────────────────────────────

    返回: trade_log DataFrame；最後一列若是 Action="MarkToMarket"，是期末按收盤價重估的權益，不是交易
    """
    if df.empty:
        return pd.DataFrame()

    ma_short, ma_long = 'EMA_20', 'SMA_50'
    # 從指標都算得出來的第一天開始：暖機期的 ATR／布林是空值，拿去算行權價會得到空值，
    # 第一筆結算後整條權益就一路是空值
    ready = df[['close', 'ATR', 'BB_Upper', 'BB_Lower', ma_short, ma_long]].notna().all(axis=1)
    if not ready.any():
        return pd.DataFrame()
    daily = df.loc[ready.idxmax():].copy()

    trade_log = []
    current_asset = "BTC"
    balance = 1.0
    state = "IDLE"
    lock_end_time = None
    strike_price = 0.0
    product_type = ""
    locked_yield = 0.0   # C-7：權利金收益率於開單時鎖定，結算段只讀不算

    # [Backtest Realism] 追蹤空窗期結束時間（結算後 cooldown_days 天內禁止開單）
    # 初始化為 None，代表回測開始時無空窗限制
    cooldown_end_time = None

    indices = daily.index
    for i in range(len(indices)):      # 含最後一列：當天到期的單要結算（到期日超出資料的本來就不開）
        curr_time = indices[i]
        curr_row = daily.loc[curr_time]

        # ── 結算邏輯 ──────────────────────────────────────────────────────
        if state == "LOCKED":
            # 尚未到結算時間，繼續等待
            if curr_time < lock_end_time:
                continue

            # 到達結算日：行權判定用結算日 fixing，**收益率用開單時鎖定值**。
            # C-7 修正（2026-07-06）：舊版在此以結算日 S（≈fixing）重新定價權利金，
            # 造成權利金與行權結果同向相關——SELL_HIGH 被行權時 call 深入價內、
            # price≈內在價值，period_yield ≈ (fixing−K)/fixing 恰好把被行權的機會損失
            # 加回來 →「被行權幾乎零成本」，BUY_LOW 鏡像同病，Equity 曲線系統性向上偏。
            # 真實產品收益率在開單時鎖定（開單日 S、當時波動率），見開單段 locked_yield。
            fixing = curr_row['close']
            period_yield = locked_yield

            if product_type == "SELL_HIGH":
                total_btc = balance * (1 + period_yield)
                if fixing >= strike_price:
                    balance = total_btc * strike_price
                    current_asset = "USDT"
                    note, color = "😭 被行權 (轉USDT)", "red"
                else:
                    balance = total_btc
                    current_asset = "BTC"
                    note, color = "✅ 賺幣成功", "green"
            else:
                total_usdt = balance * (1 + period_yield)
                if fixing <= strike_price:
                    balance = total_usdt / strike_price
                    current_asset = "BTC"
                    note, color = "🤩 抄底成功 (轉BTC)", "purple"
                else:
                    balance = total_usdt
                    current_asset = "USDT"
                    note, color = "💰 賺U成功", "orange"

            equity_btc = balance if current_asset == "BTC" else balance / fixing
            trade_log.append({
                "Action": "Settlement", "Time": curr_time, "Fixing": fixing,
                "Strike": strike_price, "Asset": current_asset, "Balance": balance,
                "Note": note, "Color": color, "Equity_BTC": equity_btc, "Step_Y": strike_price,
            })

            # [Backtest Realism] 設定空窗期：結算當天起算，cooldown_days 天後才能開單
            # 例如 cooldown_days=1：今天結算，明天才能開下一單
            cooldown_end_time = curr_time + timedelta(days=cooldown_days)
            state = "IDLE"

        # ── 開單邏輯 ──────────────────────────────────────────────────────
        if state == "IDLE":
            # [Backtest Realism] 空窗期濾網：若尚在冷卻期內則跳過開單
            # 模擬真實操作中結算後需要觀察市場、確認到帳的等待行為
            if cooldown_end_time is not None and curr_time < cooldown_end_time:
                continue

            weekday = curr_time.weekday()
            if weekday >= 5:
                # 週末流動性差，不開單
                continue

            duration = 3 if weekday == 4 else 1  # 週五開 3 天期（跨週末）
            next_settlement = curr_time + timedelta(days=duration)
            if next_settlement > daily.index[-1]:
                continue

            is_bearish = curr_row[ma_short] < curr_row[ma_long]
            atr_pct = curr_row['ATR'] / curr_row['close']
            dyn = 0.8 if atr_pct > 0.015 else (1.2 if atr_pct < 0.005 else 1.0)

            if current_asset == "BTC":
                buf = curr_row['ATR'] * (1 + call_risk) * dyn
                if curr_row.get('ADX', 0) > 25:
                    buf *= 1.5
                if curr_row.get('J', 50) < 20:
                    buf *= 1.2
                base = max(curr_row['BB_Upper'], curr_row.get('R1', curr_row['BB_Upper']))
                strike_price = max(base + buf, curr_row['close'] * 1.01)
                product_type = "SELL_HIGH"
            else:
                if is_bearish:
                    continue
                buf = curr_row['ATR'] * (1 + put_risk) * dyn
                if curr_row.get('ADX', 0) > 25:
                    buf *= 1.5
                base = min(curr_row['BB_Lower'], curr_row.get('S1', curr_row['BB_Lower']))
                strike_price = min(base - buf, curr_row['close'] * 0.99)
                product_type = "BUY_LOW"

            # C-7/C-8 修正（2026-07-06）：權利金於**開單時**定價並鎖定——
            # S=開單日 close、σ=開單日 ATR proxy 年化 √365（C-8：本 df 為日線，
            # 舊版 √(365×24)×0.5≈46.8 是小時線因子誤用，σ 膨脹 ~2.45×；
            # 與 live 建議端 calculate_ladder_strategy 的 √365 統一）。
            # 回測端 apy_floor=0.0（C-9）：不保底 5% APY。
            vol_open = (curr_row['ATR'] / curr_row['close']) * np.sqrt(365)
            locked_yield = calculate_bs_apy(
                curr_row['close'], strike_price, duration, vol_open,
                'call' if product_type == "SELL_HIGH" else 'put',
                apy_floor=0.0, rate=0.0,
            ) * (duration / 365)

            state = "LOCKED"
            lock_end_time = next_settlement
            equity_btc = balance if current_asset == "BTC" else balance / curr_row['close']
            trade_log.append({
                "Action": "Open", "Time": curr_time, "Fixing": curr_row['close'],
                "Strike": strike_price, "Asset": current_asset, "Balance": balance,
                "Type": product_type, "Note": f"開單 {product_type}", "Color": "blue",
                "Equity_BTC": equity_btc, "Step_Y": strike_price,
            })

    # 期末重估：空手觀望到結束時，最後一筆紀錄可能是幾週前，持有 USDT 換算的 BTC 權益已經不同
    if trade_log and trade_log[-1]["Time"] < indices[-1]:
        last_close = daily['close'].iloc[-1]
        trade_log.append({
            "Action": "MarkToMarket", "Time": indices[-1], "Fixing": last_close,
            "Strike": np.nan, "Asset": current_asset, "Balance": balance,
            "Note": "期末按收盤價重估（非交易）", "Color": "gray",
            "Equity_BTC": balance if current_asset == "BTC" else balance / last_close,
            "Step_Y": np.nan,
        })

    return pd.DataFrame(trade_log)
