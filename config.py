
"""
config.py — 比特幣投資戰情室 超參數集中管理

將原本散落各模組的硬編碼 (hardcode) 常數集中至此，
方便統一調整、測試與版本管控。

SSL 動態驗證機制說明
─────────────────────────────────────────────────────────
本地端開發（公司網路）：IS_STREAMLIT_CLOUD=false（預設）→ SSL_VERIFY=False
雲端部署（Streamlit Cloud）：在 Streamlit Cloud Secrets 或環境變數中設定
  IS_STREAMLIT_CLOUD=true → SSL_VERIFY=True

在 Streamlit Cloud 設定方式（任選其一）：
  1. Streamlit Cloud → App settings → Secrets：
     IS_STREAMLIT_CLOUD = "true"
  2. .env 檔案（本地測試雲端模式）：
     IS_STREAMLIT_CLOUD=true
─────────────────────────────────────────────────────────
"""
import os

# ==============================================================================
# 環境偵測 & SSL 驗證控制
# ==============================================================================
# 若環境變數 IS_STREAMLIT_CLOUD=true，代表當前為雲端部署，啟用 SSL 驗證
# 若未設定或為其他值，視為本地開發環境，關閉 SSL 驗證以繞過企業 Proxy
IS_STREAMLIT_CLOUD: bool = os.getenv("IS_STREAMLIT_CLOUD", "false").lower() == "true"

# 全域 SSL 驗證旗標：給 safe_get(..., verify=SSL_VERIFY) 使用
SSL_VERIFY: bool = IS_STREAMLIT_CLOUD

# ==============================================================================
# 新聞中文化（Gemini）總開關 — 成本剎車
# ==============================================================================
# 設 NEWS_I18N_ENABLED=false 可完全停用 Gemini 翻譯（新聞改顯示英文原文，0 API 呼叫）。
# 預設 true。即使開啟，仍有「持久化快取（翻過不重翻）＋ 4h 記憶體快取＋休眠 0 呼叫」三層省 token。
NEWS_I18N_ENABLED: bool = os.getenv("NEWS_I18N_ENABLED", "true").lower() == "true"

# ==============================================================================
# 資金管理 (Money Management)
# ==============================================================================
# 回測與倉位計算器的預設初始本金（USDT）
DEFAULT_INITIAL_CAPITAL: float = 10_000.0

# 每筆交易的預設風險百分比（佔總資金的 %）
DEFAULT_RISK_PER_TRADE: float = 1.0  # 1%

# ==============================================================================
# 技術指標參數 (Technical Indicator Parameters)
# ==============================================================================
# 長期趨勢均線（牛市濾網：收盤價需高於此線）
SMA_LONG_PERIOD: int = 200   # SMA 200

# 短期動能均線（進出場依據：Antigravity v4 核心）
EMA_SHORT_PERIOD: int = 20   # EMA 20

# 中期均線（雙幣理財牛熊濾網）
SMA_MID_PERIOD: int = 50     # SMA 50

# RSI 計算周期
RSI_PERIOD: int = 14

# ==============================================================================
# 波段策略進出場條件 (Swing Strategy Entry/Exit)
# ==============================================================================
# 進場甜蜜點：收盤價高於 EMA20 的最小乖離百分比（防止在 EMA20 以下進場）
ENTRY_DIST_MIN_PCT: float = 0.0   # 0%（貼近 EMA20）

# 趨勢過濾：RSI 需高於此值才視為多頭動能
EXIT_RSI_MIN: int = 50

# ==============================================================================
# Walk-Forward 回測策略 (Walk-Forward Backtest)
# ==============================================================================
# 出場模式：'simple' 或 'multi'
WALK_FORWARD_EXIT_MODES = {
    "simple": "簡化模式：只看防守線跌破",
    "multi": "進階模式：6層多重機制（Climax/ATR/Chandelier/EMA等）",
}
DEFAULT_WALK_FORWARD_EXIT_MODE: str = "simple"

# ==============================================================================
# 交易成本 (Transaction Costs)
# ==============================================================================
# 交易手續費率（Taker Fee）：幣安現貨預設 0.1%，VIP 用戶可調低
DEFAULT_FEE_RATE: float = 0.001   # 0.1%

# 滑點估算：下單時因市場深度不足導致的成交價偏差，保守估計 0.1%
DEFAULT_SLIPPAGE_RATE: float = 0.001  # 0.1%

# ==============================================================================
# 雙幣理財策略 (Dual Investment Strategy)
# ==============================================================================
# 結算後空窗期（天）：模擬真實操作中，結算後需觀察市場 1 天再重新開單
DUAL_INVEST_COOLDOWN_DAYS: int = 1

# ==============================================================================
# 通知門檻 (Notification Thresholds)
# ==============================================================================
# 雙幣 APY 推播門檻：年化報酬率超過此值才觸發 LINE/Telegram 通知（%）
DEFAULT_APY_THRESHOLD: float = 20.0  # 20%

# ── S-1 覆蓋層（2026-07-06）：敏感防守數字（觸發價/釋出量/強平價/資金計畫）改私有來源載入 ──
# 公開版本檔只留結構與載入邏輯，真實數字不進版控。
# 本地：複製 config_private.py.example → config_private.py（已 .gitignore）填入真值。
# GitHub Actions：Repository Secret `DEFENSE_CONFIG_JSON`（JSON blob，schema 見 .example 檔）。
# fail-loud（憲法第 3 條）：兩者皆缺，於「首次實際使用」時 raise，絕不 fallback 假數字/空表。
# 用 module __getattr__（PEP 562）延遲載入，故 `import config` 存取其他常數（如 SSL_VERIFY）
# 不受影響——只有真正讀取 ALERT_PRICE_LOW/DEFENSE_LADDER/DEFENSE_DECISION_CARD 才觸發載入
# （等同「用到防守數字才要求私有來源存在」，未設定時該功能停止，其餘功能不受拖累）。
# 數字正本：vault「1a 1 BTC ROAD.md」「二、防守機制」(二)執行順序與強平價推移；驗算：vault「1b 馬丁格爾數學稽核.md」。
# ⚠️ 防守為條件式／決策卡設計說明見 config_private.py.example 與 vault 正本，
#   本檔不再重複列出（數字已不在此處，說明留在私有檔與 vault）。
_DEFENSE_ATTRS = frozenset(
    ("ALERT_PRICE_LOW", "DEFENSE_LADDER", "DEFENSE_DECISION_CARD", "D3_GRID_LIQ_PRICE")
)
_defense_cache = None


def _load_defense_config():
    global _defense_cache
    if _defense_cache is not None:
        return _defense_cache
    json_blob = os.getenv("DEFENSE_CONFIG_JSON")
    if json_blob:
        import json as _json
        data = _json.loads(json_blob)
        _defense_cache = (
            float(data["alert_price_low"]),
            tuple(tuple(row) for row in data["defense_ladder"]),
            tuple(data["defense_decision_card"]),
            # D3 網格緩衝哨兵（2026-08-26）：「可選」鍵，缺值=無活躍 D3 網格，哨兵略過。
            # ⚠️ 2026-09-07：舊的 "mart_tp_baseline" 鍵已隨馬丁哨兵移除，本載入器不再讀取。
            #    Actions secret 若仍留著該鍵，會被直接忽略，不需另外改 secret。
            data.get("d3_grid_liq_price"),
        )
        return _defense_cache
    try:
        import config_private as _cp
        _alp, _dl, _ddc = (
            _cp.ALERT_PRICE_LOW, _cp.DEFENSE_LADDER, _cp.DEFENSE_DECISION_CARD,
        )
        _d3glp = getattr(_cp, "D3_GRID_LIQ_PRICE", None)
    except ImportError as e:
        raise RuntimeError(
            "敏感防守數字缺失（S-1 覆蓋層，憲法第 3 條 fail-loud，拒絕假數字/空表）：\n"
            "  本地：複製 config_private.py.example 為 config_private.py 並填入真值\n"
            "  GitHub Actions：設定 Repository Secret DEFENSE_CONFIG_JSON\n"
            "防守推播已停止，直到私有來源就緒。"
        ) from e
    _defense_cache = (_alp, _dl, _ddc, _d3glp)
    return _defense_cache


def load_grid_tops() -> tuple:
    """網格破頂檢查點的 [(名稱, 上限, App 強平價), ...]（2026-12-01）。

    可選：DEFENSE_CONFIG_JSON 的 "grid_tops" 鍵，或 config_private.GRID_TOPS；兩者都缺＝空表、哨兵略過
    （純提醒功能，不 fail-loud）。不進防守指紋：它不影響防守階梯與警報價。
    """
    blob = os.getenv("DEFENSE_CONFIG_JSON")
    if blob:
        import json as _json
        return tuple(tuple(r) for r in (_json.loads(blob).get("grid_tops") or ()))
    try:
        import config_private as _cp
    except ImportError:
        return ()
    return tuple(tuple(r) for r in getattr(_cp, "GRID_TOPS", ()))


def __getattr__(name):
    if name in _DEFENSE_ATTRS:
        alp, dl, ddc, d3glp = _load_defense_config()
        return {"ALERT_PRICE_LOW": alp, "DEFENSE_LADDER": dl,
                "DEFENSE_DECISION_CARD": ddc,
                "D3_GRID_LIQ_PRICE": d3glp}[name]
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


# 遲滯（hysteresis）：警報觸發後解除武裝，回升超過門檻＋此值才重新武裝，
# 防止價格在門檻附近震盪時隔日反覆推播（單次跌破只提醒一次）。
ALERT_PRICE_REARM_GAP: float = 500.0

# ── U5-①（2026-07-14）：防守警報重複策略（獨立通道的 LINE 版）──
# 同一支 LINE bot 無法分聲音，改以「重複策略」與日常推播區隔（U5 原文：聲音/重複策略
# 不同）：觸發時三連響 burst＋決策窗內按里程碑重推＋24h 屆滿收尾（接 U5-② 預設不防守）。
# 若日後建立防守專用 LINE channel，只需設 DEFENSE_LINE_CHANNEL_ACCESS_TOKEN／
# DEFENSE_LINE_USER_ID（env/secret），零代碼改動即分流（見 service/notification/core.py）。
DEFENSE_BURST_COUNT: int = 3            # 觸發時連響次數（含主訊息；獨立 push 呼叫才會逐響）
DEFENSE_DECISION_WINDOW_H: int = 24     # 決策窗小時數（U5-②：屆滿未行動＝預設不防守）
DEFENSE_REMINDER_HOURS: tuple = (1, 2, 3, 6, 12, 18, 24)  # 窗內重推里程碑（事件起算小時）

# ==============================================================================
# 相對高點（逃頂）LINE 警報門檻
# ==============================================================================
# 逃頂綜合評分 ≥ 此值才推播（抖進每日推播，每日最多一次）。
# 門檻 60（escape_top_meta「明確過熱」）為保守設計：歷史可回測維度（資金費率/技術/情緒）
# 在頂部最高僅 ~24-43 分，要達 60 必須 OI/ETF/背離等強訊號同時觸發＝多重確認頂部，
# 誤報極低、不洗版。回測顯示單看可回測維度無法分辨頂部（頂/非頂分數重疊），故此門檻
# 非統計最佳化，而是「需多維共振才觸發」；待 OI 快照累積數月後可重校。
# ── 升槓桿窗口哨兵（2026-08-23 立；正本 vault「1a BTC部位SOP」情境一，證據「1b 要開槓桿時間點策略研究」）──
# 進場閘門＝AHR999 < 門檻 且 距 ATH ≥ 天數。實證（Cow DB 三次熊底 2018/2022/2026）：
# 單條 AHR999<0.40 首訊平均距真底 +31.4%；加距 ATH≥300 天後改善到 +16.6%，
# 且三次全部觸發零錯過。資金費 30 日均<0 更準（+8.8%）但只能驗證 2 次且疊加會錯過本輪，
# 故降級為人工加碼參考，不進哨兵。
LEVERAGE_AHR999_MAX: float = 0.40
LEVERAGE_MIN_DAYS_FROM_ATH: int = 300
# 窗口內分批節奏：回測 6 種方案，每 14 天 1/6（6 批）最佳（平均成本距真底 +12.4%，
# 一次全押為 +16.6%）。窗口關閉即停止投入，剩餘留到下一個窗口。
# 哨兵第 2 批起比回測早一個訊號日推（見 core/leverage_window.py 檔頭），已知、維持。
LEVERAGE_BATCH_DAYS: int = 14
LEVERAGE_BATCH_COUNT: int = 6
# 一次性人工校正（2026-11-19 使用者裁定）：第 2 批在訊號日 8 自主提前投入，哨兵不知道。
# 已投批數 +1 讓批號對齊；訊號日 +14 讓下一批（實際第 3 批）留在原第 2 批的到期日推播。
# 套過的 id 記在 state 的 lev_manual_adjust_applied，不會重複；守門與理由見
# core/leverage_window.py::apply_manual_adjustments。正本 vault「1a 1 BTC ROAD」情境一批次紀錄。
LEVERAGE_MANUAL_ADJUSTMENTS: tuple = (
    {"id": "20261119_batch2_early", "window_start": "2026-11-12",
     "expect_sent": 1, "add_batches": 1, "add_signal_days": 14},
)

# ── D3 熊底確認後的 2X 網格參數（2026-08-26；1a BTC部位SOP 情境二 F-2）──
D3_GRID_STEP: float = 1.0074        # 每格漲幅 0.74%
D3_GRID_COUNT: int = 100            # 網格數（App「格數」＝價格線數）；上限 = 下限 x D3_GRID_STEP^(D3_GRID_COUNT-1)，見 leverage_window.grid_upper
# 強平價粗估乘數：開單價 x 此值。⚠️ 只是估算量級，No.6 名義 L 該是 0.667、
# App 實際強平價落在 0.554（差 17%），開單後一律以 App 訂單詳情覆蓋，差 >1% 停下。
D3_GRID_LIQ_MULT_2X: float = 0.667
D3_GRID_BUFFER_MULT: float = 1.10   # 馬丁緩衝觸發 = 網格「App 實際強平價」x 此值
# 規則一（vault「1a 1 BTC ROAD」三、其他規則）：網格下限＝前波新低「向下取整到整數關卡」。
# 使用者 2026-09-22／11-20 確認：不是固定公式，就是「新低往下抓個整數」，下限由使用者自訂。
# 本值只用來讓推播給一個**參考值**（向下取整到此倍數），與使用者過去的抓法一致；
# 實際開單以使用者自訂為準。情境一批次、D3 網格、網格下限下移哨兵共用。
GRID_FLOOR_ROUND_USD: float = 5_000.0
# PREREG「三、與防守決策卡的連動」事前保險絲：價格 < 悲觀外插 → 防守決策卡一律走「不防守」。
# 2026-07-06 凍結值（_governance/PREREG-season-falsification.md 二、否證條件基準值），
# 熊底確認前任何修改＝作廢重簽；這是模型外插值不是部位數字。price_alert 每事件推一次。
PREREG_PESSIMISTIC_FLOOR: float = 24_776.0

# 逃頂警報的**主閘門**（擋在分級之前；分級見下方 ESCAPE_ALERT_TIERS）。
# 2026-08-25：原值 60 也在實測上限 55 之上 → 就算分級門檻改對了，這道閘門仍會把警報整個擋死。
# 一律與 ESCAPE_ALERT_TIERS 的最低級對齊，**不要各訂各的**（兩處漂移正是這次沒一次修對的原因）。
ESCAPE_ALERT_THRESHOLD: int = 45

# 逃頂警報分級（降冪）：(下限分數, 等級名)。顏色與標題映射見 notification/builders.py。
# 2026-08-25 重校：原本是 ((85,"危急"),(75,"警報"),(60,"預警"))，但實測 2019-09~2026-08
# 共 2542 日，逃頂總分**最高只到 55** → 三級**全部永遠不會觸發**，這個 LINE 警報等於一直關著
# （與資費階梯、冪律子項、分級門檻同型的「死檔位」問題，見 tests/radar_subitem_audit.py）。
# 新門檻直接對齊 core.relative_high.escape_top_meta 的重校值（51/49/45），**不另訂數字**，
# 兩邊共用同一組刻度：稀有度 0.55% / 1.18% / 2.05%（約一年數次，適合推播頻率）。
ESCAPE_ALERT_TIERS: tuple = ((51, "危急"), (49, "警報"), (45, "預警"))

# 跨日再推條件：連續多日超門檻時，分數較上次推播 ≥ 此差值（或升級）才再推，避免每天重複。
# 2026-08-25：隨 ESCAPE_ALERT_TIERS 一併收斂。原值 5 是配合舊的 60/75/85（級距間隔 15/10）；
# 新級距 45/49/51 的最小間隔只有 2 → delta=5 會讓「跨日同級再推」這條規則**永遠用不到**
# （同級內移動 5 分必然已經升級），又是一個死規則。**delta 一律 <= 最小級距間隔。**
ESCAPE_ALERT_REPUSH_DELTA: int = 2

# ==============================================================================
# 底部模型演算法參數（單一可調來源；core/bottom_floors、core/miner_cost 讀此處）
# 注：四季論各輪 peak/bottom mult 為歷史實測值（非可調參數），留在 core/season_forecast。
# ==============================================================================
# 各底部算法可靠度權重（滿分 100；綜合歷史抓底命中度 + 資料品質 + 理論紮實度 + 樣本數）。
# 用於 ensemble 加權中位數；miner_allin 為警示線（註定被跌破）不納入 ensemble。
BOTTOM_RELIABILITY: dict = {
    "realized":      82,   # Realized Price：全網成本基礎，熊底貼著它
    "ma200w":        80,   # 200 週均線：四輪一致、零假設
    "balanced":      78,   # Balanced Price：歷史大底精準錨
    "miner_elec":    75,   # 礦工電費硬地板：三輪從未跌破
    "miner_implied": 68,   # 電費 × MINER_BOTTOM_MULT 實證延伸
    "power_law":     66,   # 冪律下界：長期公允下緣
    "cvdd":          64,   # CVDD：歷史絕對底，近年偏保守
    "puell_floor":   64,   # Puell 底：礦工投降價，與電費硬地板互證、零新資料源
    "ahr999_floor":  62,   # AHR999 抄底頂：便宜區上界
    "mayer_floor":   60,   # Mayer 底：啟發式比例
    "season_bottom": 58,   # 四季論趨勢底：週期邏輯佳但 n=3 脆弱
    "miner_allin":   50,   # all-in 警示線（不納入 ensemble）
}
# 礦工電費歷史熊底倍數（2015/2018/2022 熊底/電費中位數 ≈ 1.10 的保守取值）
MINER_BOTTOM_MULT: float = 1.08
# Puell Multiple 底部門檻（日礦工發行美元 / 其365日均；歷史熊底 0.3~0.5，礦工投降）
PUELL_BOTTOM: float = 0.5
# Mayer Multiple 歷史底部區（價/2年線）
MAYER_BOTTOM_RATIO: float = 0.6
# AHR999 抄底區上界
AHR999_DCA_CEIL: float = 0.45
# 全網平均電價（USD/kWh）— 2026-06 對齊 Cambridge CBECI production-cost 標準值 0.05
# （舊值 0.055；改後 tests/bottom_floors_backtest.py section_a 三輪底/電費仍 >1，硬地板性質守）
MINER_ELECTRICITY_RATE: float = 0.05
# all-in / 純電費 加成（礦機折舊 + 場地 + 運維；業界估 1.5~2.0）
MINER_ALLIN_FACTOR: float = 1.6
# 全網平均礦機效率 anchor（ISO日期, J/TH）——業界粗估，分段線性插值；
# ⚠️ 礦工成本模型最大不確定來源，新機型世代交替時應更新末端 anchor
# 末筆 19.0（2026-12-30 使用者拍板）：Cambridge CBECI 每日功率 ÷ 全網算力（各取 14 日均）反推，
# 2026 下半年約 18~20；CBECI 上下界寬（約 9~36），且反推值會隨幣價跌（低效機關機）而降，不追當月值。
# 這個值也會牽動保險絲②（各底部算法的分歧度，scripts/price_alert_ci.py）。
MINER_EFF_ANCHORS: tuple = (
    ("2013-01-01", 2000.0),
    ("2014-06-01",  800.0),
    ("2016-01-01",  250.0),
    ("2017-06-01",  130.0),
    ("2018-12-01",   95.0),
    ("2020-06-01",   60.0),
    ("2022-06-01",   40.0),
    ("2024-04-01",   28.0),
    ("2026-01-01",   24.0),
    ("2026-12-01",   19.0),
)

# ==============================================================================
# 四季論引擎版本（B1，2026-07-06 新增）
# ==============================================================================
# "v1"＝舊 _derive_real_season 散裝校正邏輯（保留為 fallback，改回一個字即可）；
# "v2"＝**十六**象限二維狀態機（core/season_forecast.derive_effective_state，設計書
# Github\Cow\season_v2_design.md）——結構性根治 C-2（v1 在「時間入秋、市場未確認」
# 象限會誤出熊底預測）。
#
# ── 2026-09-03：切換為 "v2"（使用者拍板，受保護設定變更）─────────────────────
# 切換前置全部走完，證據 → Github\Cow\歷程\20260902findings_四季論v2象限擴充與回放.md
#   ① 市場軸 3→4 級（補 deep_bear）＋防抖逃生門：既有門檻一個都沒動
#      回放差異 1,439→433 天、observe 型目標格佔比 15.5%→63.5%、發現 B 12→0 天
#   ② 準則 2 修訂為 2a 下跌段須一致／2b 反彈段允許轉 observe：兩輪熊底全過
#      （2018-19 下跌 45 天、2022 FTX 下跌 21 天，**皆 0 分歧**——v2 沒在還在跌時閉嘴）
#   ③ 消費端盤點補了兩個洞：
#      P-1 builders._build_forecast_box 原為二元判斷，observe 會渲染成
#          「🚀 牛市最高價預測 $0/$0/$0」（方向相反且看起來很確定）→ 已補 observe 分支
#      P-2 bottom_floors 不受**象限判定**影響（直接呼叫 project_bear_bottom），
#          observe 時 final_low 仍會印 → 拍板 B 案：保留數字、呈現層加註記
#          （2026-12-25 起 ATH 錨的選法跟著本開關走，兩邊不再各錨各的）
#   驗收：Cow 全套 545 passed, 0 failed
#
# ⚠️ 回滾：改回 "v1" 即可，v1 路徑完整保留、零改動。
SEASON_ENGINE: str = "v2"
