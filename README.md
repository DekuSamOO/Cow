# Cow — 比特幣投資戰情室 v3.97

> **單檔 HTML 圖表版**：在 PC 直接雙擊 `docs/cow-charts.html` 用瀏覽器開啟即可查詢（預設 2408，需連網抓公開 API；簡化版評分，抓不到的圖留空標原因）。支援台股、加密幣對、美股（美股靠公開 CORS 代理，公司網路實測抓不到）；與 Python 版的分數差異見〈版本紀錄〉v3.77。

> [!info] 2026-12-03 改名
> 升槓桿窗口（開窗）→ **低檔加碼**；熊底確認（D3）→ **熊市結束**。程式識別字（`leverage_window`、`d3_*`、`D3_GRID_LIQ_PRICE`）與筆記檔名未改；歷史紀錄保留當時名稱。

> 比特幣多週期量化分析工具，整合技術指標、鏈上數據、期權與波段策略。

**Live App:** https://mfyyo9qf5mymsrouxkfdgj.streamlit.app

---

## 功能總覽

| Tab | 名稱 | 核心功能 |
|-----|------|----------|
| 1 | 🧭 長週期羅盤 | -100~+100 牛熊複合評分 + 油表 Gauge、AHR999/MVRV/Pi Cycle 等 8 大指標底部探測（含**指標明細分解 expander**）、三層分析框架（散戶/機構/宏觀）、市場相位判斷、M2/CPI/日圓、**四季理論目標價預測** |
| 2 | 🌊 波段狙擊 | Antigravity v4.1 進出場信號（EMA20+SMA200+RSI+MACD+ADX 五合一過濾）、**2x3 條件監控儀表板**、動態策略建議、自訂防守線（SMA50/EMA20/SMA200）、倉位計算機（固定比例風險） |
| 3 | 💰 雙幣理財 | Black-Scholes APY 試算、行權價梯形視覺化、動態無風險利率 |
| 4 | ⏳ 時光機回測 | 自訂區間波段 PnL（可調參數滑桿 + 🔬 最佳參數搜尋，並行加速）、雙幣滾倉回測、牛市雷達準確度驗證（含 MA50 視覺化）、**📈 多週期回測（日線宏觀過濾 + 15m 精確進場，防先視偏誤）**、**🚀 Walk-Forward 無先視回測（逐日推進，可選簡化或六層進階出場機制）** |
| 📰 | 加密新聞輿情 | Dashboard 速覽下方：Cointelegraph/CoinDesk/Decrypt 多來源聚合去重、**Gemini 中文化標題＋小結**、AI 情緒燈號、分類 filter、CoinGecko 24h 熱搜 |
| 🤖 | 決策速報推播 | 透過 GitHub Actions（cron-job.org 準時觸發）一天 3 次 (台灣 **09:30 / 13:30 / 18:30**) 自動抓取大盤與指標數據，發送高質感 Flex Message 決策面板至 LINE（含**新聞輿情區塊**）|

---

## 架構

```text
app.py              入口點（組合各層，不含業務邏輯；今日大盤速覽 6 大 Metric 以 @st.fragment(run_every=60) 每 60 秒自動更新）
config.py           集中設定（均線週期、交易成本、倉位風控參數、WALK_FORWARD_EXIT_MODES、警報門檻/分級/遲滯常數、低檔加碼哨兵閘門 `LEVERAGE_AHR999_MAX`/`LEVERAGE_MIN_DAYS_FROM_ATH`/`LEVERAGE_BATCH_DAYS`/`LEVERAGE_BATCH_COUNT`、底部模型演算法參數：可靠度權重/礦工電價/效率 anchors 等單一可調來源）
BTC_WATCH.py        BTC 雙向監控終端儀表板**正本**（2026-06-10 起由 Crypto repo 移入本 repo 維護）：純幣安 fapi/dapi + path import core 的逃頂五維/抄底五維/趨勢方向四維評分，60 秒刷新。頂部「操作訊號（三軸融合）」banner 由 core/action_ensemble.compute_composite_action 算出（傳 cycle 子分；三軸皆有才顯示，含建議倉位）。`BitcoinMonitor` 已參數化（symbol/coin_symbol/is_btc/top_cap/low_cap/title/oi_unit/nav，全部預設 BTC 向後相容）：非 BTC 時停用 ETF/SOPR/BTC.D/四季論/礦工/冪律等 BTC 專屬維度、地板改 Mayer 估值底；nav=True（由 watcher 進入）時 interruptible_wait 偵測鍵盤 b 回上層／q 結束／e 執行標記（e 的日誌行為僅 UniversalMonitor 有，本檔 run 忽略；單獨執行 nav=False 純 sleep，行為不變）。右側全高 **K 線側欄**（近 30 日日線，取自既有 _daily_cache 零額外請求；ANSI 綠漲紅跌、實體█/影線│，色碼不進 _dw 版寬計算；終端機過窄或資料不足時自動退回單欄畫面，非 BTC 幣對亦適用）。**低檔加碼／熊市結束哨兵兩行摘要**（2026-08-25）：`_compute_sentinels` 隨日線每小時算一次（judgment 全部委由 `core/leverage_window`，此處不重寫任何門檻），`_sentinel_rows` 只做排版並塞進「即時行情」區右側的閒置橫向空間——刻意不另開面板：兩欄面板已把版寬撐到 `2*_MIN_COL_W+2`，而該區各行僅約 50-58 寬，放這裡不撐寬版面也不增加垂直高度（`tests/test_leverage_window.py::test_compact_rows_shape_and_width` 守住寬度上限）。僅 BTC 有意義（AHR999／冪律為 BTC 校準），其他幣對留空不佔版面
watcher.py          通用標的監控入口：`python watcher.py` 輸入代號 → classify_symbol 自動判市場路由 —— BTC→完整 BitcoinMonitor；其他幣對→參數化 BitcoinMonitor(is_btc=False, top_cap=65/low_cap=75) 跑逃頂/抄底；台股→UniversalMonitor 台股分支（趨勢方向±100＋台股逃頂**七維面板**〔v0.5，2026-07-02 全市場 swing 回測拍板：核心六維＋量價背離疊加；抄底四維 2026-12-25 撤下〕＋操作訊號 banner（趨勢×逃頂），籌碼/估值隨日線每小時隨 service.tw_chip.get_chip_bundle 刷新；四源全 None 的斷線空殼視為失敗、保留上一輪並 5 分鐘短週期重試）；美股（海外股 `intl_stock` 亦同，但盤中／收盤判定改讀 Yahoo meta 的交易所時區與時段，見 `trading_session`）→UniversalMonitor 通用軸（趨勢方向±100＋技術＋短線動能，操作列由 `compute_trend_stance` 給；美股純 OHLCV 逃頂/抄底面板 2026-07-06 已撤下〔C1，回測近雜訊〕，台股籌碼未就緒時亦走此分支）。即時成交量＋台股週轉率（成交量÷已發行股數，`service.tw_chip.get_shares_outstanding`）與量能分位（**近 5 日均量**在個股自身歷史同口徑均量的 midrank 排名，非量比倍數；盤中排除尚未結算的今日棒）隨現價同步顯示。main 為 while 迴圈（儀表板內 b 重選代號／e 記錄已執行／q 結束）；畫框/面板/K 線側欄/可中斷等待 helper（_panel/_panel_stance/_print_with_kline 等）共用 `core/term_ui.py` 單一來源（W-7，2026-07-06 自 BTC_WATCH 抽出，BTC_WATCH 僅保留相容 re-export）；三軸融合 `_composite_panel` 定義於本檔；右側全高 **K 線側欄**同 BTC_WATCH（`_print_with_kline` 共用 helper，近 30 日日線、終端機過窄/資料不足自動退回單欄）。**波段執行可靠度三件套（2026-07-04，v3.30）**：①「交易計畫」面板——`watch_plan.json`（已入 .gitignore，範本 `watch_plan.example.json`）預寫進場區/停損/目標/倉位/有效期，面板顯示各價位距現價 % 與風報比 R，盤中改檔下一輪 60s 生效；②警戒引擎（core/watch_alerts）——觸價（入進場區/破停損/達目標）與 composite 訊號變化本地響鈴＋橫幅，遲滯防抖（觸發解除武裝、回撤 0.5% 才重武裝），每輪並順帶檢查 watch_plan 其餘標的觸價（背景警戒，盯一檔不漏他檔，上限 8 檔）；③觸發/執行日誌 `logs/watch_journal.jsonl`（gitignore；事件含觸發當下 trend/逃頂/抄底/action 快照，e 鍵記「已依計畫執行」）。穩定性（2026-07-04 稽核批1/2）：代號打錯（永久失敗）直接回選單不無限重試、暫時性失敗 3 次自動回上層且重試等待期間 b/q 可用、日線刷新失敗沿用 <1h 舊快取＋畫面標註（現價線獨立每 60s 不受影響）、prompt Ctrl+C/EOF 乾淨結束；上櫃股 resolved symbol 快取（不再每輪白打 .TW 404）。**異族審查修正（2026-12-02，v3.75）**：首抓依錯誤原因分流（網路／429／5xx 重試，404／無資料才判代號無效）、新股不足 50 根直接回選單、快取年齡顯示真實值、52 週位置與 ATR 風控列吃即時價、海外股以交易所當地日期判今日棒、計畫檔代號正規化（`2330.TW`＝`2330`）、告警狀態於日誌與響鈴完成後才提交、即時量依報價日期標「今日／MM-DD」

docs/
  SECURITY.md             安全原則與威脅模型：保護什麼、防誰、哪些不必過度保守
  PRODUCT.md、DESIGN.md   產品與設計原則（草稿；標【猜】的未經確認）
  cow-charts.html         單檔瀏覽器圖表版（2026-12-13）：純前端、canvas 自繪不依賴 CDN，雙擊即開；瀏覽器直抓公開 API（台股 FinMind、加密 OKX＋alternative.me、美股 Yahoo 直連→三個公開 CORS 代理依序試）。三張卡：①主圖（K 線／成交量／EMA20±2ATR 通道／逃頂分／抄底分／外資・投信累計／融資・融券餘額／資金費率／OI 同一張疊加，勾選開關＋1M/3M/6M/1Y/全部＋自訂起訖日）②週／月位置區間 ③多維雷達。評分是 `relative_high*`／`relative_low*`／`trend_direction` 的 **JS 重抄版**（無法 import Python），瀏覽器抓不到的維度不加分、顯示「—」並標出缺多少分；主圖滑到哪天其他卡片就顯示那天（點一下固定）；**改 Python 權重／門檻時要同步改此檔**（見 CLAUDE.md〈單檔 HTML 版是評分的第二份實作〉）
  tw-us-data-sources.md   台股/美股資料源細節正本（2026-08-05 自 CLAUDE.md 搬出）：TWSE/TPEx 端點與欄序、Accept-Encoding 勿帶 br、MI_MARGN 前日+今日餘額、TDCC GET→POST CSRF 爬法與持股分級、上櫃 TPEx fallback 三日檔、股本 API 兩坑

collector/
  btc_price_collector.py  本地端 15m K 線收集器（Binance + Kraken 雙源，年度 SQLite 分割，支援 --push；每日市場快照末順手強制刷新 db/etf_flow.json 與 db/funding_rate_recent.csv，git_push 一併提交；任一年份抓取失敗或推送失敗時結束碼 1）

db/                 年度分割 SQLite 資料庫（本地收集後 push 至雲端，Streamlit 直接讀 repo 內 db）
  btcusdt_15m_2017.db   （Binance 上市年起；2013-2016 無法回補，見 collector [C-19]）
  ...
  btcusdt_15m_2026.db

core/
  indicators.py       技術指標 + AHR999 計算（純函數，無 Streamlit 依賴）
                      AHR999 使用 Giovanni Santostasi 冪律：10^(-17.01467 + 5.84×log10(days))
  bear_bottom.py      熊市底部 8 大指標評分引擎 + -100~+100 牛熊複合評分（含 breakdown 分解）
  season_forecast.py  四季理論目標價預測引擎（v1.6：牛市側以「當前週期已知 peak_mult」重錨等比遞減外推、保留 p25/p75 band 比例；熊底 bottom_mult 仍週期趨勢外插，抽 project_bear_bottom 為熊市分支單一來源）
  bottom_floors.py    最低價綜合評估「單一真實來源」compute_all_bottom_estimates（四季論趨勢底 + 4 floor + 鏈上錨 + 技術錨；LINE 推播與 dashboard 共用）
  miner_cost.py       礦工成本純數學模型（btc_per_day 依減半切換、eff_jth 分段插值、電費盈虧/all-in 成本，無 IO 依賴）
  gemini_client.py    Gemini REST API 輕量封裝（關閉 thinking budget 省 token、x-goog-api-key header，供新聞中文化）
  divergence.py       價格 vs 動能（RSI/MACD）頂/底背離偵測（純 pandas/numpy，無 Streamlit 依賴；detect_top/bottom_divergence_combo 供逃頂與抄底雷達共用）；新增 `detect_swing_structure`（複用既有 `_local_extrema` 樞紐掃描，判斷 HH_HL/LH_LL/mixed 波段結構，供 relative_universal 結構轉折維度使用）
  relative_universal.py 通用逃頂/抄底子訊號單一真實來源（純 OHLCV，零網路請求，不依賴任何市場專屬籌碼資料）：`score_volume_price_top/bottom`（量增價縮＝出貨／量縮價增＝賣壓竭盡）+ `score_structure_top/bottom`（複用 divergence.detect_swing_structure 判斷前高未過/前低未破）+ `rescale_dim`（子維分數按比例縮放到新配額，供疊加進其他框架）+ `high_meta_ladder`/`low_meta_ladder`（逃頂/抄底 5 級門檻階梯，TW/US 共用）+ `avg_vol`（近 N 日均量，台股逃頂/抄底「法人買賣超÷均量」正規化的共用分母；2026-08-10 自 relative_high_tw/relative_low_tw 兩份逐字拷貝收斂而來，避免改一邊漏一邊讓同一次 render 的兩張面板用不同分母）+ `midrank_pctile`（最後一筆在序列中的 midrank 分位，ties 各算半個故定值序列回 0.5；**分位口徑單一真實來源**，`relative_high_tw.vol_pctile`（股數分位）與 `scripts/stock_profile.py`（成交額分位）共用，兩者在同一份報表上並列給使用者比較，實作分家會靜默漂移）。台股（relative_high_tw/low_tw）、美股（relative_high_us/low_us）皆共用此模組，避免各市場各寫一份重複邏輯。全數規則式、尚未回測校準。
  relative_high.py    相對高點（逃頂雷達）單一真實來源：Layer A 五維逃頂評分(0-100，合約/技術/鏈上/情緒/總經) + Layer B 長週期大頂 + 高點價位錨；常數 WEIGHTS/FUNDING_ANN_YELLOW(過熱起點 30%)/FUNDING_ANN_RED(滿分線 50%，2026-06 以幣安資費史回歸重校) 供 BTC_WATCH path import，無 Streamlit 依賴
  relative_low.py     相對底部（抄底雷達）單一真實來源：五維抄底評分(0-96，長週期深跌25/合約超冷20/技術回穩20/情緒恐慌15/鏈上16〔ETF 6＋SOPR 4＋MVRV-Z 6〕，總經維 2026-12-30 移除，權重經 relative_low_backtest 拍板)；compute_relative_low_score/relative_low_meta 供 BTC_WATCH path import，無 Streamlit 依賴。**分級六級（2026-08-26）**：≥56 強力抄底／≥54 明確低估／≥45 偏冷觀察／≥26 中性／6~25 無底部訊號〔**此段未經驗證**〕／**≤5 `⛔ 實證否決區`**——最低級是本雷達**唯一通過獨立驗收的用法**（`LOW_VETO_VALIDATED=5`）：BTCUSDT 設計端否決 31.3% 的日子、其後 180 日中位 +1.3% vs 未否決 +27.5%（p=2.0e-07），獨立驗收改測**非 BTC 幣對**（ETH −15.6%／SOL −16.3%／BNB −11.8%／XRP −32.5%，**4/4 方向一致**）。⚠️ 這是**否決條件不是進場條件**；6~25 刻意分開顯示，合併會讓兩段看起來證據力相同
  trend_direction.py  趨勢方向（波段雷達第三軸）單一真實來源：四維**有號**評分（均線結構±40/MACD±30/斜率±15/ADX±15）→ 淨分 [-100,+100]，ADX<20 方向三維打 0.6 折防盤整假突破；compute_trend_score/trend_meta/compute_trend_direction 供 dashboard/BTC_WATCH/LINE 共用，無 Streamlit 依賴
  radar_replay.py     三雷達歷史每日分數回放（逐日重放逃頂/抄底/趨勢分數，REPLAY_WINDOW＝365 日視窗切片避免 O(n²)；抄底另餵資費與 F&G 歷史，與線上同算法）+ threshold_forward_stats（門檻向上跨越事件 → 其後 60 日報酬分布，±18% 命中定義與權重擬合一致、cooldown 防重複計數、未滿 60 日的事件不計）；僅用歷史可得輸入（OI/ETF/SOPR/BTC.D/總經與線上灰燈一致給 0 → 分數為保守下界），無 Streamlit 依賴
  action_ensemble.py  三軸合成行動建議**單一真實來源**（dashboard tab_macro_compass／LINE 推播／BTC_WATCH／watcher 共用，杜絕漂移）：compute_composite_action（趨勢方向 × 逃頂 × 抄底 → 11 種行動 + 建議倉位區間【專家設定，未擬合】；選填第 4 參數 cycle_score≥22「跌破2年均×0.8 且 跌破200週均」視同明確低估，補強即時 low 被 OI/ETF/SOPR 缺項拉低時的底部辨識，2 年回測歸納見 scripts/backtest_composite.py）；compute_trend_stance（股票/無衍生品標的精簡版：趨勢×短線動能 → 順勢持有/回檔/反彈/減碼/觀望）。邊界與 trend_meta/escape_top_meta/relative_low_meta/ESCAPE_ALERT_THRESHOLD 對齊，無 Streamlit 依賴。**2026-08-26 新增選填參數 `notes`**：依觸發分支（逃頂驅動／抄底驅動／純趨勢）回傳對應的 `confidence_note`——逃頂驅動的 TAKE_PROFIT/HOLD_TIGHTEN/REDUCE/FADE_RALLY 用的複合分數 train/holdout 符號會反轉（見 relative_high.py 檔頭），抄底驅動的 ADD/BOTTOM_FISH/WATCH_REVERSAL/ACCUMULATE 只有 ≤5 分否決區通過獨立驗收；crypto 呼叫端統一吃 `CRYPTO_ACTION_NOTES` 常數，不傳 `notes` 行為與舊版相同（向後相容）
  relative_high_tw.py 台股相對高點（逃頂雷達）純函數 v0.5〔2026-07-02 全市場 swing 回測拍板〕：七維（技術衰竭30/估值過高30/量能見頂18/槓桿過熱10/法人派發4/籌碼鬆動8＋疊加 量價背離8，核心六維 100＋弱維疊加，理論總分108 clamp 100），把加密專屬維度（funding/OI/鏈上）替換為台股對應（融資融券/三大法人/PE-PB絕對值/TDCC/成交量）+ `core.relative_universal` 通用量價訊號；技術維度複用 core/divergence、法人以近20日均量正規化。校準關鍵：估值 15→30（逃頂最強維，swing AUC PE 0.627/PB 0.640，絕對值大勝個股分位 0.452）、法人 25→10（雜訊 AUC 0.519）；量價背離 2026-07-02 回測 AUC 0.566 5→8 轉正式，**2026-11-20 查出該回測把成交量當收盤（bug），修正重跑 0.509 → 改標弱維、權重 8 不動**；結構轉折 AUC 0.483（雜訊/微反）移除不計分（純函數仍在 relative_universal 供美股用）。`WEAK_DIMS_HIGH_TW`=(leverage,institution,tdcc,vol_price) 標 AUC<0.55 弱維、`UNFITTED_DIMS_HIGH_TW`=()（已無未擬合維）。量能維吃 `vol_pctile`（**近 `VOL_WINDOW`=5 日均量**的個股 expanding 分位；2026-08-10 `scripts/tw_volwindow_calib.py` 以 2079 檔／446 萬列／OOS≥2024 掃描 1/3/5/10/20 日視窗，逃頂 AUC 0.648/0.650/0.648/0.646/0.638、抄底側全 ≤0.521 無雙向混淆——**5 日不是更準而是更穩**，單日一根爆量即跳滿格隔天掉光，10/20 日則稀釋訊號；不取名目最高的 3 日，+0.002 屬雜訊）。`compute_relative_high_tw(..., forming_last=)` 供 live 盤中排除未結算今日棒，量能/量價/法人均量三個吃「量」的維度改用已結算日，回測腳本不傳此參數故 PiT 口徑不變。量能顯示用 `vol_snapshot`（純顯示不計分，回 `{ma, pctile, ratio, ref_window, n_pop, pop_start}`；`pop_start` 為母體首筆日期，v3.75）與 `vol_pctile` 共用 `_vol_series`（清洗）＋ `_vol_population`（母體＝歷史每日的同口徑 N 日均量）兩個單一出口——`n_pop` 直接取母體長度而非另立公式推導，畫面標的「共 N 筆」不可能與實際排名母體對不上。compute_relative_high_tw + relative_high_tw_meta，供 watcher 台股分支 import
  relative_low_tw.py  ⛔ **2026-12-25 撤下、只供回測腳本**（重驗總分 AUC 0.486）。台股相對底部（抄底雷達）純函數 v0.4〔2026-07-02 全市場 swing 回測拍板＋反指標維移除〕：四維（槓桿清洗40/技術回穩30/法人吸籌20/估值深跌10，總分恰 100）；鏡像 relative_high_tw。校準關鍵：槓桿 20→30→40（抄底最強維，融資斷頭清洗 swing 真底vs假底 AUC 0.564）、技術回穩 25→30、估值 25→10（雜訊 AUC 0.45，台股便宜≠反彈＝價值陷阱，與加密「底部靠估值」相反）。2026-07-02 三項處置：大戶吸籌（TDCC）AUC 0.422（方向反）整維移除、量價背離/結構轉折抄底 AUC 0.500/0.516（雜訊）移除，釋出的 15 分用 `rescale_dim` 重配給最強兩維（不動內部分級）。**台股底部與加密非對稱：頂部靠估值貴、底部靠融資清洗。** PE/PB 用絕對值分級，`WEAK_DIMS_LOW_TW`=(institution,valuation)、`UNFITTED_DIMS_LOW_TW`=()（已無未擬合維）。compute_relative_low_tw + relative_low_tw_meta。⛔ **2026-08-26 端到端重驗：四維全數無訊號，不得作為進場依據**（`tests/tw_low_dim_audit.py`，14 檔合併 n=30,955 日）——leverage 0.490／technical 0.509／institution 0.489／valuation 0.480、總分 AUC 0.486，端到端 lift 在 15/30/45/55/65/75 六個門檻全部落在 0.96~1.15x。與上述 0.564 衝突的原因是**標籤口徑**：舊校準用固定 ±18%（台股個股僅 0.8~1.3σ），改用波動標準化後訊號消失。**舊數字不是算錯，是問錯問題。** 不重配權重——四維都沒訊號
  watch_plan.py       交易計畫檔（watch_plan.json）載入/驗證/衍生計算，純函數零網路（E1，2026-07-04）：TradePlan dataclass（entry 區間/stop/targets/size_pct/valid_until）＋載入即擋的價位順序驗證（long 須 stop<entry≤targets 遞增、short 鏡像；壞計畫收 errors 不拋，監控不因打錯字中斷；頂層非物件〔陣列／null〕同樣收 errors，v3.75）＋R 風報比＋過期判定；`load_plans_cached` mtime 快取（watcher 60s 輪詢、檔案沒動不重讀、盤中改檔下輪生效）＋`plan_panel_rows` 面板列。watch_plan.json 必留在 .gitignore（公開 repo，個人部位計畫不入庫）
  watch_alerts.py     警戒引擎（E2/E3，2026-07-04）純函數核心：`check_price_events`（入進場區/破停損/達目標，各自獨立武裝；遲滯防抖沿用 scripts/price_alert.py 實戰 pattern——觸發解除武裝、離開觸發價位 0.5% 才重武裝，免費源延遲價震盪不狂響；過期計畫不觸發）＋`check_signal_change`（composite action_key 變化、同 key 去重、首次觀測不觸發）＋`journal_append`/`journal_record`（logs/watch_journal.jsonl 一行一事件，含觸發當下訊號快照；寫入失敗靜默不干擾盯盤）＋`notify_beep`（winsound 兩短音、非 Windows 退終端 bell）。通知本地 only，LINE 推播明確不在 v1
  relative_high_us.py／relative_low_us.py 美股相對高低點（逃頂/抄底雷達）純函數 v0.1〔2026-07 新建〕：美股個股槓桿/法人/IV 無免費源，改用純 OHLCV 三維（技術背離50＋量價背離30＋結構轉折20，理論/實際總分皆 100）——技術維度複用 `relative_high_tw._score_technical_high`／`relative_low_tw._score_technical_low`（跨市場外插）並以 `rescale_dim` 換算到本框架宣告的 max 50（原函式固定 max 30/25，須 rescale 才不會讓實際上限被鎖在 80/75）；量價/結構維度來自 `core.relative_universal`。全數規則式、尚未在美股資料上跑過回測。compute_relative_high_us/low_us + relative_high_us_meta/relative_low_us_meta。⛔ **2026-08-26 端到端重驗：確認零訊號，維持撤下**（八檔 SPY/QQQ/AAPL/NVDA/MSFT/AMZN/GOOGL/META，波動標準化事件門檻）——逃頂計時 AUC 中位 **0.500**、體制 r 中位 **+0.011（方向還反了，4/8）**；抄底 0.521／+0.035（6/8）。**重啟條件三條寫在 `relative_high_us.py` 檔頭 docstring，缺一不可**
  sentinel_board.py   六個 LINE 哨兵的**總覽與共用常數單一來源**（2026-08-25 立；原七個，馬丁重啟哨兵已於 2026-09-07 移除）：純顯示零副作用，只讀 `escape_alert_state.json`（本機沒有時用 gh CLI 抓 GH Actions artifact，6 小時 TTL）。套保建倉哨兵的三個常數也收在這裡供 `daily_line_notify` 與 `BTC_WATCH` 共用——`HEDGE_BATCHES`（65/55/50，依序 0.0428／0.0428／0.0429 BTC，合計＝規模上限 0.1285）、`HEDGE_G3_PEAK`=75、`HEDGE_G3_WINDOW`=20。**檔頭寫著 RSI 判斷依據正本**：日線 RSI-14（Wilder）、口徑為**收完的日線收盤**（排除當日未收 K 棒）、前提為近 20 日曾 >75、觸發為嚴格小於門檻；**口徑的實作正本＝`closed_daily_rsi(df, window)`**（回 `(rsi14_closed, rsi_peak, closed_date)`，收完的日線不滿 window 根就回三個 None——湊不滿整個視窗算出的 peak 會低估，寧可讓哨兵報缺值略過；2026-11-20 另抽 `closed_daily_last(df, col)` 供低檔加碼 AHR999 與熊市結束 c1／c3 同口徑取收完日線最後一筆），`daily_line_notify` 與 `sop_status` **都呼叫它、不各自實作**（`BTC_WATCH` 原本也是呼叫端，2026-09-21 隨「套保」顯示欄一併移除）：口徑只寫在註解裡而程式碼各自為政，正是這次 90→20 與 `btc`→`btc_df` 的同一種成因。20 日對齊回測 `V1_bottom_and_hedge.py` 的 `rolling(20).max()`；實作一度寫成 90 日（從未被回測支持），2026-09-02 掃過 20/40/60/90 四個視窗確認分不出來後改回 20
  leverage_window.py  低檔加碼 + 熊市結束 **單一真實來源**（2026-08-25 立，`scripts/daily_line_notify.py` 的 LINE 哨兵與 `BTC_WATCH.py` 的終端機摘要共用；純計算、零 IO、零 Streamlit 依賴）：`gate_status`（AHR999／距 ATH 兩道閘門，缺值回 ok=None 不可判定）＋`trigger_price`（AHR999 對價格是二次式 → 門檻價 = P×sqrt(ahr_max/ahr)，**是下界**，真跌下去 SMA200 會跟著下移故實際觸發價更高，只作「還差多少」的量級顯示不作下單價）＋`advance_batches`（分批推進，見下）＋`find_bear_low`（自 ATH 之後、且**已跌逾 `BEAR_DRAWDOWN`=30%** 的區間裡取最低收盤；不加這道跌幅門檻，熊市初期價格還在高檔就會被當成低點而誤判熊市結束。只回「值與位置」不回天數——兩個呼叫端的天數基準本就不同：BTC_WATCH 手上是完整日線用 K 棒位移，LINE 哨兵是 cron 執行、當日 K 棒可能還沒收故用日曆天）＋`d3_status`（熊市結束＝自最低點反彈 ≥50% 且距最低點 ≥90 天，PREREG 預簽定義；**另有 c3「觸發當下距 cycle ATH ≥ `D3_TRIGGER_DRAWDOWN`=20%」**，擋掉 2021-10-18 那種在 ATH 附近觸發的誤報——2026-09-04 自 `BEAR_DRAWDOWN` 拆出並由 30% 降為 20%，`find_bear_low` 仍用 30% 不受影響；回傳 `deadlock`／`deadlock_max_c3` 揭露 c1 與 c3 的可行區間是否為空集合，**只揭露不改 `ok`**）＋`d3_grid_plan`（熊市結束後 L=2 網格：下限＝前波新低、上限＝下限×1.0074^(格數−1)〔App「格數」＝價格線數，見 `grid_upper`〕、強平價粗估＝開單價×0.667；粗估不可取代開單後讀 App 實際強平價）＋`compact_rows`（兩行橫向摘要，見 BTC_WATCH 版面說明）。另含情境一分批推播用的 `rule1_grid_floor`（網格下限抓整數參考值）／`grid_upper`／`batch_plan_lines`、`batch_leverage`（現行六批全 2X、強平粗估 0.667；2026-12-01 曾拍板第 4 批起 2.5X，12-07 No.7 強平後撤回，`LATE_BATCH_FROM`=7 讓 2.5X 分支不觸發）、`apply_manual_adjustments`（一次性人工校正分批計數）、`d3_flag_stale`（熊市結束旗標屬上一週期判定）、`grid_top_hits`（網格破頂檢查點，只提醒不自動出場）。**`advance_batches` 以「訊號日」累計而非日曆日**：回測 `D1_batching.py` 的 gap 是訊號日索引，閘門暫時不成立的日子只是不計數、不重置建構；舊版用「日曆日＋低檔加碼成立即重置」，2018 那段低檔加碼被 2~6 天的小反彈切成 7 截＝重置 6 次、六批永遠投不完。低檔加碼解除只暫停不歸零，連續解除超過 `WINDOW_RESET_DAYS`=90 天才視為換一個熊市階段而重置
  leverage_pattern.py 槓桿結構標籤（OI 雙單位變化＋價格×OI×主動方），watcher／BTC_WATCH 顯示用，不計分
  secret_id.py        防守數字的代號：公開狀態檔記「這個價格通知過了」但不寫出價格
  term_ui.py          終端機畫框／排版／面板／K 線側欄／可中斷等待通用層（W-7，2026-07-06 自 BTC_WATCH.py 抽出），BTC_WATCH.py 與 watcher.py 共用單一來源
  momentum.py         時間序列動能（Time-Series Momentum, MOP 2012）純函數；參考訊號，未計入加權評分
  risk.py             ATR 風控框架純函數（停損位置用 ATR 倍數、風險報酬比），watcher／LINE 推播共用
  swing_signals.py    Antigravity 波段進場（`compute_entry_mask`，5 合 1 過濾）／出場防守線（`compute_exit_mask`）布林遮罩，strategy/swing.py 與 walkforward_backtest.py 共用；`resonance_advice` 決定「策略建議」買點文字，波段頁與 LINE 日報共用
  pit_ladder.py       PiT 滾動分位階梯單一來源（2026-08-25 立，動機見 tests/radar_subitem_audit.py）
  data_sources.py     `FallbackChain` 資料源依序備援鏈（`build_btc_history_chain`／`build_btc_stitch_chain` 供 service/market_data 使用）
  http_client.py      `safe_get`／`safe_post` 統一請求封裝（自動重試、超時控制、User-Agent；POST 預設只重試連線未建立，見 `safe_post` 說明）
  backtest_robustness.py 回測穩健性指標純函數（Deflated Sharpe Ratio、Monte Carlo），對治 UI 滑桿人肉 grid search 過擬合

service/
  local_db_reader.py  讀取本地 SQLite（15m 原始 / 重採樣日線），TTL 快取，全面 UTC 時區
  market_data.py      BTC / DXY 歷史數據（四層備援：本地DB→Yahoo→Binance→Kraken）
                      + T 日數據縫合，全面 UTC 時區（修正 UTC+8 偏移 8 小時 bug）。
                      **每次更新重抓最後 `REFETCH_TAIL_DAYS`=3 天覆蓋**：舊版只從 last_date+1
                      往後接，而 last_date 那一列寫入時當日 K 棒往往還沒收（存下的是盤中殘值），
                      於是那根殘值永遠不會被修正——近 300 天對 Binance 實測有 17 天收盤差 >0.5%
                      （最大 3.64%），其中 2026-09-01 差 1.64% 足以讓「RSI<65」這種門檻判斷反向
  onchain.py          鏈上輔助數據（非同步 httpx 並行，TVL/穩定幣/資金費率歷史）
  historical_data_manager.py TVL/穩定幣市值/資金費率歷史緩存（SQLite、指數退避重試；原根層級 data_manager.py，由 onchain.py 以 `data_manager` 名稱匯入）
  funding_history.py  BTC 永續資金費率歷史 CSV 增量快取，供 PiT 滾動分位所需的「過去 N 日年化資費」序列（core 維持零網路）；另有進版控的近期檔 db/funding_rate_recent.csv 給雲端讀（collector 每日 `export_recent()` 更新，漏跑當天即不採用）
  metric_history.py   指標歷史序列（SOPR／F&G）供抄底子項 PiT 滾動分位使用（2026-08-25 立）
  macro_events.py     總經事件行事曆（FOMC/CPI/PCE/非農）本地鏡像，與 Notion「BTC 總經事件」DB 同源；只用 stdlib 的零重依賴小模組；`build_macro_flags` 把 FRED 四指標轉成雷達旗標（缺值不給分）
  realtime.py         即時報價（Binance→Kraken→本地DB 三層備援）
                      含資金費率（Binance→Bybit→OKX 三層）與 OI（只有 Binance，U 本位＋幣本位加總），Header 偽裝與 SSL 繞過
                      各欄位追蹤 price_source / funding_rate_source / tvl_source
                      fetch_fng_history()：F&G 全史（alternative.me limit=0），供雷達回放與權重回測共用
  macro_data.py       宏觀數據（FRED M2/CPI/PCE/非農/失業率、Yahoo 日圓、CoinGecko BTC.D；另有量子威脅靜態評估函式，目前沒有畫面使用）+ 全面靜態備援 _FALLBACK 字典 (v1.1)；FRED CSV 改取首欄當日期欄（修 observation_date 改名後靜默走備援的 bug）
  mock.py             代理指標與模擬數據（API 失敗降級備援）
  overview.py         今日大盤速覽指標降級解析（主流程與 fragment 共用 helper，含 funding/tvl is_real 旗標；資金費率抓不到時為 None，不用模擬值）
  news.py             加密新聞多來源聚合去重（Cointelegraph/CoinDesk/Decrypt + CoinGecko 24h 熱搜）；_is_btc_crypto 嚴格過濾，只留比特幣/加密大盤、剔除山寨幣個別新聞
  news_i18n.py        Gemini 批次中文化（標題＋小結＋情緒）+ db/news_i18n.json 持久化快取（翻過不重翻）
  bottom_metrics.py   鏈上底部錨指標（bitcoin-data.com：Realized/Balanced/CVDD/MVRV-Z/SOPR）+ blockchain.info 歷史算力；429 長退避 + 12h json 快取（各指標分開記時間），純資料層；回傳各指標最後日期（Realized／MVRV-Z／SOPR 免費版固定晚 7 天），超過 9 天列為過舊
  market_snapshot.py  每日市場快照（OI U本位+幣本位加總、BTC.D、資金費率、價格落地 db/market_snapshot.json）；自建合約/情緒歷史供逃頂雷達算 OI 分位/BTC.D 趨勢，純資料層
  etf_flow.py         美國現貨 BTC ETF 每日淨流量真實值（Farside read_html 解析）；抓得到更新 db/etf_flow.json，最新交易日沒出齊（有基金還是「-」）先不採用；403 時回退快取（雲端讀 repo 內 db pattern），供逃頂「鏈上派發」維度；summary 含 stale_days（最新一筆距今天數，>5 天 Flex 顯示資料過舊警示）
  ohlc_universal.py   通用 OHLC 資料層（watcher.py 與 scripts/universal_watch_poc.py 共用單一來源）：classify_symbol 自動判市場（純數字4-6碼／`.TW`／`.TWO`→台股／海外交易所後綴〔`.L`／`.HK`／`.T` 等，白名單 `_INTL_SUFFIXES`〕→海外股 `intl_stock`、代號原樣送 Yahoo／含USDT/USD→幣安幣對〔幣別須非空：單獨 `USD` 為美股、單獨 `USDT`／`-USD` 拋 ValueError，v3.75〕／其餘→美股〔class share `BRK.B`→`BRK-B`〕，BTC 各寫法標 is_btc=True）；fetch_ohlc 直連 Yahoo v8 chart JSON（不用 yfinance 套件，避公司 IP 429 + crumb/SSL），同端點吃幣對/美股/台股日線。台股 `.TW`（上市）查無資料自動改試 `.TWO`（上櫃 Yahoo 後綴）—— classify 無法離線預知上市/上櫃，故於 fetch 層解析；成功即 break（上市股不浪費第二次請求），全候選失敗才 `RuntimeError(... from last_err)` 保留原始錯誤（多候選時暫時性錯誤優先於 404 保留，免得「上市逾時＋上櫃 404」被判代號無效，v3.75）。`fetch_live_quote` 除 price/ts/prev_close 外新增回傳 `volume`（meta.regularMarketVolume，同一次請求內、零額外網路成本，供 watcher 即時成交量/週轉率顯示）。`fetch_quote_meta(yahoo_symbol)` 回**整份 meta**（名稱/交易所/幣別等 `fetch_live_quote` 四個鍵之外的欄位），供 `scripts/stock_profile.py` 取基本資料——原本該檔自己複製一份請求迴圈並跨模組 import 私名 `_session`/`_tw_candidates`/`_YF_CHART`（與稽核 W-7 同一個錯），候選清單/UA/`_RESOLVED` 語意的正本只能有一份；本函式刻意**不寫 `_RESOLVED`**（成功條件只是「拿得到 meta」，比其餘兩支寬鬆，用它釘選候選會讓後續請求先試一個只有殼的 symbol）。**效率（2026-07-04 稽核批2）**：`_RESOLVED` resolved symbol 快取——上櫃股解析成功一次後直打 `.TWO`，不再每 60s 刷新都先吃一發注定 404 的 `.TW`（暫時性失敗不清快取）；`_session` 改模組級 lazy 單例（連線重用，60s 輪詢不重做 TCP+TLS 握手，公司 SSL 攔截環境握手更貴）。`is_daily_bar_forming(last_bar_date, is_tw, now=, is_crypto=)` 判斷最後一根是否為「今日進行式」（供 watcher 日線顯示與量能口徑共用）：股票需「交易時段中 ＆ 最後一根＝今天」；`is_crypto=True` 走 **UTC 日界且不看時段**（幣對 24/7 無收盤，套美股時段會讓每天 17.5 小時把仍在累積的今日棒當成已結算）。`trading_session(meta)` 從 Yahoo meta 的 `exchangeTimezoneName`＋`currentTradingPeriod.regular` 轉出交易所當地時段（LSE 08:00–16:30），`is_daily_bar_forming`／`live_quote_freshness` 帶 `session=` 時改用它判盤中，不給則行為不變
  tw_chip.py          台股籌碼/估值資料層（供 watcher 台股逃頂/抄底評分，替代加密的 funding/OI/鏈上）：get_chip_bundle(symbol, date, lookback=15) → {margin, institutional, valuation, tdcc, as_of}，每源獨立 best-effort 抓不到回 None。**EOD 日期 walk-back**：TWSE 日檔為盤後 EOD 公布，呼叫端常傳「今日」但今日未收/連假（如端午）會整片 None → 往前找「最近已公布交易日」（最多 lookback 天，跳過週末/未公布日），且探針要求**三日檔（BWIBBU 估值＋MI_MARGN 融資＋T86 法人）皆已公布**才採用該 `as_of`（三檔公布時間不同步，僅探 BWIBBU 會把 as_of 鎖在融資未出的當日 → 融資整片 None），三日檔對齊同一 `as_of`、減少多源×多日撞 TWSE 限流（探針命中即預熱快取、採用日不重抓）。TWSE 官方「市場全量單日檔」每小時快取 + filter symbol —— MI_MARGN(融資融券，單回應即含前日/今日餘額算變化)／T86(三大法人買賣超)／BWIBBU_d(本益比PB，上市)；Accept-Encoding 避 br（T86 brotli 解碼問題）。**上櫃籌碼四維 TPEx fallback**：估值/融資/法人三日檔皆「上市 TWSE → 上市查無（上櫃股）轉打對應 TPEx 端點」，`_fetch_market_file` 加 `base` 參數（預設 _TWSE，cache key 含 base 避撞檔；TPEx 日期皆 `_tpex_date` 轉 yyyy/mm/dd）——估值 `_get_valuation_tpex`（TPEx peQryDate，欄序 PE=2/殖利率=5/PB=6、無收盤價故 close=None）、融資 `_get_margin_tpex`（TPEx margin/balance，欄序 2前資/6資餘額/10前券/14券餘額，TWSE/TPEx 共用 `_margin_dict`）、法人 `_get_institutional_tpex`（TPEx insti/dailyTrade，欄序 4外資/13投信/22自營合計/23三大法人合計，與 TWSE T86 的 4/10/11/18 不同故分開）。→ 上櫃股（6488/8069）籌碼四維（融資/法人/估值/大戶）全部可用、逃頂/抄底不再灰燈（6488 抄底 15→38），上市路徑不變。TDCC 集保大戶分布鏡像 tw_stock_climber 的 GET→POST CSRF 爬法（SYNCHRONIZER_TOKEN）、pd.read_html 解析、大戶≥1000張/中實戶/散戶≤50張分級，同週同檔記憶體快取不重抓（`_fetch_tdcc_week` 抓單週、`get_tdcc` 自最近週五往前最多 `max_back_weeks=4` 週逐週試到已公布為止，因 TDCC 公布有延遲、最新週五常查無；傳明確 date_str 時只查該週）。**鏡像概念但不 import tw_stock_climber**（Cow 自包含、雲端可跑）。新增 `get_shares_outstanding(symbol)`（週轉率用已發行股數）：TWSE OpenAPI `t187ap03_L`（上市），查無轉打 TPEx OpenAPI `mopsfin_t187ap03_O`（上櫃），全市場單日檔回應大（~1MB+）實測 20–45 秒故 timeout 60s、日快取 `_SHARES_TTL=86400`（股本變動極不頻繁），失敗退回舊快取而非清空。⚠️ **NOT VERIFIED**：本函式僅 `tests/test_tw_chip_shares.py` mock 測試過，公司網路環境本次未做真實網路呼叫驗證，正式環境首次使用建議觀察週轉率數字是否合理。`get_monthly_revenue(symbol)`：最新一期每月營收（上市 TWSE OpenAPI `t187ap05`，查無轉 TPEx；端點無 date 參數，**僅最新一期、無歷史**，只作描述性事實、不得餵進雷達評分），供 `scripts/stock_profile.py`。**大盤融資維持率（v3.61，watcher 僅顯示不計分）**：`get_market_margin_ratio(as_of)` → {as_of, ratio, prev, prev_date, pctile, n_hist, n_stock}；`compute_market_margin_ratio` ＝ Σ(上市全部證券〔含 ETF〕融資今日餘額張×1000×收盤) ÷ 融資金額×100，分子分母同範圍（融資金額本身含 ETF 融資，只算股票會低估約 9pp 且偏差逐年變）；`_twse_margin_all` 一次取 MI_MARGN ALL 的逐檔表＋「融資金額(仟元)」彙總、`_twse_close_map` 取 MI_INDEX ALLBUT0999 收盤（`_fetch_twse_tables` 共用每小時快取）。近一年百分位用種子檔 `db/tw_margin_ratio_seed.csv`（官方逐日同口徑 2016-01-04～2026-11-05，之後不再改）＋本機 `data/tw_margin_ratio_live.csv`（gitignore，每算出新的一天追加）近 365 天，不足 120 筆不給。已知偏差：停牌無收盤價者融資仍在分母、擔保品不進分子 → 往低偏（全期中位數 0.017%，最大 2024-08-22 −2.7pp）
  notification/       LINE/Telegram 推播模組（core 發送——**所有對外推播都過 `core._outbound_allowed()` 單一閘門**：本機預設擋下並印摘要、GitHub Actions 照送、明確 `DRY_RUN=0` 才允許本機真送（2026-09-04）、builders 組 Flex：每日決策面板/逃頂警報分級配色/🎯 今日行動行/ETF 過舊警示/40KB 大小防線、facade 對外介面）。**2026-08-26**：今日行動行、操作訊號翻轉警報、週報三處皆附上 `composite_note`（信心註記，見 core/action_ensemble），與 dashboard/終端機同步不漂移

strategy/
  swing.py              Antigravity v4.1 波段策略引擎（防先視偏誤、日頻 Sharpe、多週期回測引擎）
  walkforward_backtest.py  Walk-Forward 無先視回測器（逐日推進、六層出場機制、績效統計）
  dual_invest.py        雙幣期權策略引擎（Black-Scholes，動態無風險利率）

scripts/
  move_attribution.py      BTC 異常波動歸因（2026-10-30）：視窗內 15 分 K 收盤價最大峰谷當事件區間，六幣（BTC/ETH/SOL/XRP/BNB/DOGE）比同步（起動時間差 ≤30 分）、照比例（對 BTC 的 beta，取前 30 天 1h 報酬、時間戳對齊）、殘差 z（|z|≥2 標「個別幣多跌一截」），疊加幣安−Coinbase 價差、BTC 永續 OI、資金費率、`db/macro_events.json` 與美股開收盤時點、標普期貨／美元指數／美債（Yahoo）、RSS 新聞標題，判定「全市場／BTC 個別／混合」。只讀公開 API 與本地 JSON、不寫檔不推播；門檻為描述性、未經回測，**不改任何 SOP 動作**；待庵 agent〈波動歸因模式〉呼叫。`--hours`、`--end`（台北時間）、`--json`；測試 `tests/test_move_attribution.py`
  daily_line_notify.py     GitHub Actions 雲端自動推播腳本（Kraken 備援，台灣 09:30 / 13:30 / 18:30 一天 3 次，含新聞輿情、逃頂警報分級/分數Δ/遲滯狀態機、OI 快照過期警告、週日傍晚場次加推文字週報，時段閘門 hour<17 早退使本地/手動執行也僅傍晚才發；另含 maybe_send_leverage_window_alert 每日低檔加碼哨兵，AHR999 與距 ATH 兩道閘門同時成立即啟動低檔加碼、**分批以「訊號日」累計、解除只暫停不歸零；成立與解除兩條計數皆同日去重（計日曆天不計場次）**；另含 maybe_send_bear_bottom_confirm_alert 熊市結束哨兵，成立即只推一次、語意為「本輪熊市視為結束→低檔加碼可能不再觸發」，推播直接附 `d3_grid_plan` 算好的 L=2 網格下限/上限/格數/強平粗估，**馬丁不換現貨、續跑當網格的強平緩衝**（2026-08-26 拍板取代舊版「馬丁全額換現貨」，vault `1a BTC部位SOP` 情境二 F-2）；推播另附例外註記：本輪情境一已觸發過低檔加碼、B 沒投完時，保證金改為剩餘 B、馬丁已平倉無緩衝、不回填 `D3_GRID_LIQ_PRICE`（2026-11-12 拍板）；c1 與 c3 互斥時另推一次熊市結束死結告警（`_maybe_send_d3_deadlock_alert`，解除即清旗標）；另含 maybe_send_d3_grid_buffer_alert，現價跌破 `config_private.D3_GRID_LIQ_PRICE × 1.10` 推一次「兩台馬丁全平注資」（`D3_GRID_LIQ_PRICE` 為 None 時整段略過）。低檔加碼與熊市結束的判定邏輯與門檻皆委由 `core/leverage_window`，本檔只負責取數與組推播文案；另含 maybe_send_hedge_batch_alert 套保分批建倉哨兵 G3，門檻與視窗取自 `core/sentinel_board`，RSI 一律用**收完的日線收盤**、每批只推一次、**兩源對拍通過才推建倉**（主源 `fetch_market_data` 日線 vs 對拍源 15m DB 重採樣成 1D＝回測口徑；分歧或對拍源不可得改推「先不要建倉」每批一次；對拍源只落後 1 天視為 DB 尚未 push、本場不推），收完日線落後超過 `HEDGE_MAX_CLOSED_BAR_LAG_DAYS`=1 天不推建倉。**共用守門兩道**：`_maybe_send_data_gap_alert`（低檔加碼／熊市結束／熊市結束網格緩衝／套保建倉四個會影響下單的哨兵取不到資料就推「[哨兵失明]」，恢復清旗標；逃頂與合成行動刻意不納入）、`_state_chain_broken`（還原到的 state artifact 超過 `STATE_STALE_HOURS`=30 小時就不送「只推一次」的建倉類指示、改推「[狀態鏈斷裂]」，套用於套保建倉與熊市結束））
  price_alert_ci.py        price_alert 在 GitHub Actions 上的外殼：公開執行紀錄只留與防守無關的內容
  price_alert.py           GitHub Actions 每小時價格警報（cron-job.org 每小時第 47 分 dispatch、GitHub cron 第 17 分備援；防守線＝config.ALERT_PRICE_LOW；文案由 config.DEFENSE_LADDER 三階推移表動態組裝，armed 遲滯：跌破推一次、回升門檻+$500 才重新武裝，重新武裝後同一天再跌破也會再推（v3.83）。觸發價/釋出量等真實數字自 2026-07-06 起改由私有來源載入，見 config_private.py.example。**2026-08-21 起 ALERT_PRICE_LOW 與第 1 階觸發價解耦**——馬丁止盈重啟會讓階梯觸發價上飄並改變執行順序，警報價則刻意不跟漲，定位為「高於全部三階、留足台股 T+2 的獨立預警價」，守門判準為 >= 而非 ==。**2026-11-13 起 LINE 首響改送 Flex**（`builders.build_defense_flex`），Flex 被拒時自動退回純文字；三連響與 Telegram 維持文字。**防守事件期間**：再下探到 `DEFENSE_LADDER` 某一階觸發價另推該階到價（2026-11-20，每階每事件一次、rearm 清空）；警報後 `DEFENSE_DECISION_WINDOW_H`=24 小時決策窗內依 `DEFENSE_REMINDER_HOURS`（1/2/3/6/12/18/24 小時）重推提醒、屆滿未行動＝預設不防守；跌破 `PREREG_PESSIMISTIC_FLOOR` 推 PREREG 事前保險絲〔決策卡一律走「不防守」〕；推送失敗不前進 state、下一小時重送）
  test_flex_message.py     本地端測試 LINE Flex Message 排版的除錯腳本（送出前過 `service.notification.core._outbound_allowed()` 閘門：本機預設只印摘要、不送；明確設 `DRY_RUN=0` 才會真送）
  test_compare_backtest.py 驗證腳本：對相同參數同時執行 swing.py 與 Walk-Forward，確認結果量級一致
  stock_profile.py         個股評價資料收集器（台股／美股／海外掛牌〔如 LSE 的 `XNAS.L`〕通用，供 `stock-evaluator` agent；`--json` 供程式消費；非台股的成交額單位跟 Yahoo meta 幣別走，流動性分級只有 TWD／USD 兩組門檻，其他幣別明示「未分級」）：一支代號進、結構化 profile 出（無效代號如空字串、單獨 `USDT` 只印一行錯誤、exit 1）。**決定性資料收集在程式、判讀留給 agent**——同一支股票同一天跑兩次必須得到同一組數字。價格走 Yahoo（`service.ohlc_universal`，兩市場同一路徑）／台股技術面走 tw_stock_climber DB 的 **Adj_Close**（open/high/low 同乘還原因子一起還原）＋估值籌碼 TDCC／美股僅 OHLCV（無免費籌碼源，這是事實不是疏漏）／型態呼叫 climber `analyzers.panel_indicators` 純函式（兩市場共用同一份判定邏輯）。輸出含 `run_at`（執行時鐘）／`data_as_of`／`chip.as_of`／`chip.tdcc.as_of` 四個時間戳分明、`price_source` 來源追蹤、`tech_coverage` 母體涵蓋率、結構化 `radar.*.dims`（含各維 `sub` 原始數值）。**刻意不輸出綜合「可炒性總分」**（把未回測維度加權會讓人以為它經過驗證，CONSTITUTION 8-12）
  tw_volwindow_calib.py    量能維均量視窗校準（離線手動跑）：掃 1/3/5/10/20 日均量視窗的逃頂/抄底 AUC，拍板 `VOL_WINDOW=5`
  tw_calib_extract.py      台股維度校準 S1：抽取 panel（多檔×多日 PE/PB/融資變化/法人占量/TDCC 大戶散戶 + fwd_ret），存 scripts/data/tw_calib_panel.parquet（gitignore），供 S2/S2b 回測（離線手動跑，非 pytest）
  tw_dim_backtest.py       台股維度校準 S2：每日前瞻 60 日報酬對波動標準化門檻（±1σ）標註，各維單維 AUC（auc/per_stock_pctile 為 S2b 共用單一來源）。發現 PE/PB 絕對值勝個股分位
  tw_swing_backtest.py     台股維度校準 S2b：主評估用每個交易日＋20 日冷卻期（不看未來），±10 日轉折點只作輔助診斷。複用 tw_dim_backtest.auc。拍板配重：逃頂估值最強(AUC~0.63)、抄底融資清洗最強(0.564)（舊 swing 口徑，尚未重跑）、台股底部與加密非對稱
  tw_variant_extract.py    台股維度 v0.3 弱維強化：擴充 panel 抽取（原始法人分欄／融資融券等，離線、唯讀 climber DB），供 tw_variant_backtest 回測變體
  tw_variant_backtest.py   台股維度 v0.3 弱維強化：讀 tw_variant_panel.parquet，對各弱維候選變體算 AUC／冷卻 Lift，只用 2024 前選拔，並對照現役 baseline
  tw_label_sweep.py        台股維度 v0.3 P4 labeling 穩健性 sweep：掃反向門檻 12/15/18/25% × 持有 30/60/90 日，確認 AUC 排序不隨 labeling 翻轉
  tw_tdcc_retest.py        TDCC 維度重測：大戶週變化／連增版 vs 靜態持股比 level 的判別力
  tw_universal_backtest.py 台股「通用量價/結構」新維校準（無前視母體 AUC／Lift）：relative_high_tw/low_tw 疊加的 vol_price／structure 兩維（v0.5 拍板依據）
  tw_position_calib.py     台股「三軸 composite → 建議倉位」擬合起手驗證（climber DB 全歷史）
  us_universal_backtest.py 美股逃頂/抄底三維校準（無前視母體 AUC／Lift，方法同 tw_universal_backtest）
  backtest_composite.py    2 年回測 core.action_ensemble 三軸合成行動（含 cycle 深跌補強），印訊號轉換日與其後 30/60 日漲跌——歸納/驗證用、非調參
  backtest_radar_at_date.py 用目前的逃頂/抄底算法回測指定歷史日期當天的分數（`python scripts/backtest_radar_at_date.py 2026-05-06`，可多個日期）
  universal_watch_poc.py   PoC：證明趨勢方向與技術指標（除 AHR999）為通用 OHLC、可延伸到其他幣對／台股／美股（與 watcher.py 共用 service/ohlc_universal）
  sop_status.py            BTC 部位 SOP 現況一次查完（2026-09-11 立）：把已寫死在程式的規則與口徑（套保批次、低檔加碼等）一次印出
  defense_config_check.py  防守數字三處同步哨兵（2026-07-14 立）：本地 config_private.py／.example schema／GitHub Secret DEFENSE_CONFIG_JSON 以同一條載入路徑算指紋比對
  security/leak_scanner.py 本地敏感資訊掃描（檢查 .env 是否被 .gitignore 排除、掃 .log/.txt/.env/.json/.csv 內含 api key／secret／token 等樣式並遮蔽顯示）

handler/
  layout.py          頁面設置、側欄（只保留日期區間，策略參數移至各 Tab）、行動裝置窄幅 CSS（≤880px 欄位換行＋字級縮小）
  tab_macro_compass.py Tab 1：長週期羅盤（雙 Gauge + 評分公式 expander + 三層框架 + 底部 8 指標 + 四季季節徽章/時間軸 + D2 底部支撐綜合評估（明細表收進 expander）+ D3 目標價走勢圖 + 波段雷達三軸：趨勢方向橫幅/逃頂與抄底分頁/三軸合成今日行動橫幅，與 LINE 推播同源 core）
  tab_swing.py       Tab 2：波段狙擊（3 行式 K 線子圖、2x3 條件儀表板、動態建議、倉位計算）
  tab_dual_invest.py Tab 3：雙幣理財（行權價梯形視覺化）
  tab_backtest.py    Tab 4：時光機回測（6 個子 Tab：波段 PnL、雙幣滾倉、牛市雷達、多週期回測、Walk-Forward 無先視、波段雷達回放；各子 Tab 實作在 components/）
  _cache.py          `CowCacheNamespace`：統一管理 Streamlit session_state 命名空間（避免散落字串鍵名衝突）
  components/
    backtest_swing.py        Sub-Tab 1：波段策略 PnL（含參數最佳化網格搜尋）
    backtest_dual.py         Sub-Tab 2：雙幣理財長期滾倉回測
    backtest_bull_radar.py   Sub-Tab 3：牛市雷達準確度驗證（同時繪製 MA200 + MA50）
    backtest_multitf.py      Sub-Tab 4：多週期回測（日線 + 15m）
    backtest_walkforward.py  Sub-Tab 5：Walk-Forward 無先視回測（逐日推進、防先視偏誤）
    backtest_radar.py        Sub-Tab 6：波段雷達歷史回放（逃頂／抄底／趨勢分數序列與門檻跨越統計）
    macro_utils.py           長週期羅盤共用工具函數（由 tab_macro_compass.py 引用）
    _utils.py                各 sub-tab 共享的小函數

tests/
  test_bear_bottom.py   熊市底部指標單元測試
  test_dual_invest.py   雙幣期權策略單元測試
  test_hedge_batch_alert.py  套保建倉哨兵 G3 單元測試（收盤口徑/嚴格小於/去重/單一來源常數，
                        另含 bytecode+AST 靜態守衛：`core/`+`scripts/` **全目錄**禁止讀取哪裡都沒綁定的全域名稱）
  test_market_data.py   數據來源與備援鏈單元測試
  test_news.py          新聞聚合/去重/情緒彙總/中文化降級單元測試（monkeypatch 不打真 API）
  core/test_bottom_floors.py  最低價綜合評估離線單元測試（礦工成本/趨勢外插/final_low/可靠度加權中位數 ensemble/_weighted_median + 權重敏感度與 config 單一來源，注入 onchain/hashrate，11 項）
  core/test_divergence.py     價格 vs 動能頂/底背離＋波段結構（detect_swing_structure）偵測單元測試（合成雙峰/階梯狀高低點資料，確定性）
  core/test_relative_high.py  相對高點逃頂評分單元測試（年化資費/極端高分/平靜低分/缺料 graceful/維度上限/價位錨排序，7 項）
  core/test_trend_direction.py 趨勢方向評分單元測試（權重總和/強多/強空/盤整折扣/clamp/缺料 graceful/介面 shape，8 passed）
  bottom_floors_backtest.py   最低價地板回測（2015/2018/2022 熊底 vs 礦工電費/all-in 驗證）
  relative_high_backtest.py   逃頂權重敏感度分析（分層 train/test，AUC 以 Mann-Whitney U；僅擬合資費/技術/F&G 三維，OI/ETF/總經維持專家權重）
  relative_low_backtest.py    抄底權重敏感度分析（鏡像逃頂版；swing low+60日反彈≥18% 為正樣本，擬合負費率/技術/F&G/長週期四維，grid 過擬合→採專家配重。長週期深跌 AUC 0.662 最強）
  funding_threshold_calib.py  資費門檻校準（離線手動跑，非 pytest）：以幣安資費史(2020-12+, ~2000日)回歸，各年化資費桶→其後60日最大回撤/反彈 + 頂/底單維 AUC + Youden 門檻，重訂逃頂正費率/抄底負費率給分階梯
  test_alert_logic.py         逃頂警報分級/去重/遲滯與分數Δ狀態機、週報時段閘門與去重，以及**資料缺值不得靜默**紅線（低檔加碼／熊市結束／套保缺值必推「哨兵失明」、不洗版、恢復清旗標；逃頂與合成行動缺值維持安靜）（monkeypatch 攔截 LINE 發送，19 項）。原 P4 馬丁重啟告警的測試已隨 2026-09-07 移除
  test_flex_size.py           build_flex_message 40KB 大小防線、OI 快照過期/ETF 過舊警告與今日行動行測試（7 項）
  test_leverage_window.py     低檔加碼／熊市結束純函數守門（39 項，零網路、數字全用顯假值）：兩道閘門判定與缺值 ok=None、trigger_price 的二次式關係、**分批以訊號日累計且短暫解除不重置**（核心迴歸，另守同日重跑不重複計數與逾 90 天才歸零）、find_bear_low 的 30% 跌幅門檻（含同值取最早、start_pos 之前不入選）、熊市結束兩條件須同時成立，以及 **compact_rows 兩行不得超過 `2*_MIN_COL_W+2` 顯示寬度**（撐寬會毀掉 BTC_WATCH 全螢幕版面）
  core/test_radar_replay.py   三雷達歷史回放單元測試（合成資料：序列因果性/F&G 與資費注入/門檻事件統計，4 passed）
  core/test_action_ensemble.py 三軸合成行動決策矩陣測試（多空盤整分流/11 行動分支/邊界與警報門檻對齊/None 缺料處理，35 項〔10 函式含參數化展開〕）
  core/test_relative_tw.py    台股逃頂/抄底評分純函數測試（固定輸入零網路：缺料全灰燈/v0.4 抄底四維校準高分＋tdcc 已移除斷言/估值絕對值分級/meta 分級/逃頂核心六維 sum=100＋vol_price 疊加理論 108、抄底四維恰 100/score clamp 100）
  core/test_relative_universal.py 通用量價背離/結構轉折純函數測試（rescale_dim 換算/資料不足灰燈/量增價縮出貨判讀/量縮價增賣壓竭盡判讀）
  core/test_relative_us.py    美股相對高低點三維評分測試（technical rescale 到宣告 max/vol_price+structure 換算/score clamp 0-100/meta 分級單調）
  test_tw_chip_shares.py      get_shares_outstanding 單元測試（TWSE/TPEx OpenAPI 全 mock 零網路：命中/上櫃 fallback/日快取/抓取失敗退回舊快取）
  core/test_kline_ma.py       K 線側欄疊均線測試（11 項，零網路合成資料）：右框線逐列等寬／框內畫線而框外只給圖例＋箭頭／逐格對拍 K 棒不被均線蓋掉／歷史不足整條略過／`_dw_ansi` 不計色碼／圖例換行／終端過窄退回單欄／分市場天期（tw 5-20-60-240、us/crypto 5-20-200、未知類別回國際慣例組）／各線字元互異
  test_watcher_stability.py   watcher 韌性測試：永久失敗回選單／暫時失敗 3 次回上層且等待可按鍵／日線刷新失敗沿用舊快取／prompt Ctrl+C 乾淨結束／**籌碼源故障不中斷監控**（不拋、保留上一輪 bundle、成功清旗標）／**背景巡檢節流**（先剔本標的再取上限故發數恆為 BG_QUOTE_MAX、BG_QUOTE_SEC 窗內零請求、事件標記與 alert state 保留）
  test_watcher_review_fixes.py watcher 異族審查修正回歸（59 項，2026-12-02，全 mock 不連網）：首抓錯誤分流／籌碼空殼不覆寫＋短週期重試／52 週與 ATR 吃即時價／海外股當地日期／計畫 key 正規化／快取年齡與退避／告警兩階段提交／即時量口徑／時段重抓／計畫檔頂層非物件／新股不足 50 根／`USD`／`USDT` 分類／`.TW`→`.TWO` 錯誤優先序
  test_stock_profile.py       stock_profile 純函數測試（24 項，合成資料、零網路零 DB）：兆元量級／USD 分級／非 USD 幣別（GBp）不分級且單位照 meta／成交額分位不受股數漂移影響〔幾何序列造「金額恆定但股數萎縮」〕／台美流動性門檻不共用／漲跌停欄美股須為 None 非 0／週轉率缺股數回 None／ATR 含跳空而振幅不含／融資欄缺失回 None／母體標示走 tech_from 非 history_from／無條件樣板句已移除／三個資料截止日／涵蓋率警示與區間過短回 None／量比平穩而全史分位飽和／位置交叉檢查只在單維獨大＋高位置才觸發／來源追蹤有印出／dims 結構化且帶 sub／`_momentum_block` 不外送被回測否決的 stance／render 讀結構化 dims 後樣式不變／無效代號 SystemExit 一行錯誤不吐 traceback
  radar_eval_standard.py      **雷達評估標準的單一真實來源**（2026-08-26 立；規格正本 vault `Github\Cow\雷達評估標準.md`）：事件門檻改用**波動標準化**（k_top=1.30／k_bot=1.90 × 該標的當下 60 日 σ），取代三套腳本原本共用的固定 ±18%／60 日——實測該門檻在 BTC 是 0.69σ、在 SPY 是 2.38σ，事件密度差 10 倍、隨機基準 precision 差 6.6 倍，**三個市場的 AUC/precision 從來就不可互相比較**。另提供 base_rate（隨機基準）與 lift（precision÷基準，跨市場唯一可比的數字）
  event_scale_survey.py       「18% 在各市場是幾倍波動」尺度調查 + k 掃描（10 個標的，定出 k_top/k_bot）
  radar_decision_bench.py     加密＋美股**總分**端到端門檻決策品質（觸發日數／precision／lift／recall／中位提前）。與 radar_subitem_audit 分工：後者量單一子項有沒有訊號，本檔量「照這個分數操作會對幾次、漏幾次」
  radar_bench_tw.py           台股端到端基線（自 climber DB 逐日組回 chip bundle 重放總分；既有台股腳本只量單維 AUC）
  tw_low_dim_audit.py         台股抄底逐維體檢（觸發率／滿分率／AUC；四維全數 ≤0.509 的證據來源）
  top_cycle_dim_calib.py      加密逃頂 cycle 維設計與 holdout 驗收（**H2 未過 → 否決落地**；逐維體制 r 的證據來源）
  radar_veto_filter.py        否決濾網效果量測（V1 顯著較差／V2 下檔也較差／V3 否決比例 2~40%；含回放快取）
  cycle_dim_universal.py      純價格週期錨跨市場驗證（價/200週均：台股 −0.338／美股 −0.465／BTC −0.422）
  cycle_dim_integration.py    錨整合進雷達的兩種方式（加項／閘門）——**皆否決**，體制訊號不該加進計時分數
  veto_rules_acceptance.py    兩條否決規則的**獨立驗收**（判準事前寫死）：加密抄底 ≤5 分以非 BTC 幣對驗收 **4/4 通過**；價/200週均分位以全新標的池驗收 **美股 3/6 未過 → 否決不上面板**
  test_outbound_gate.py       對外推播閘門（2026-09-04 立）：本機預設擋下、GH Actions 照送、`DRY_RUN` 真假值分流、擋下不靜默；另含靜態掃描所有推播端點呼叫端皆過閘門、test_flex_message 發送受閘門管控（20 項）
  test_line_send_failure.py   LINE 推送失敗時「只推一次」的哨兵不得前進 state（2026-11-20 立）
  test_sentinel_closed_and_chain.py 哨兵判定口徑＝收完日線（低檔加碼 AHR999、熊市結束 c1／c3 吃 `closed_daily_last`）＋狀態鏈守門補齊（2026-11-20）
  test_score_history_freshness.py score_history 的日期新鮮度與第 1 批首推日校正（2026-09-11 立）
  test_incomplete_last_day.py 殘缺的最後一根日線不得當成收完的日線（2026-09-11 立，實帳事故後）
  test_sop_status_freshness.py 主源那根收完日線是殘值時，`sop_status` 不得給門檻判定（2026-09-16 立）
  test_prereg_fuse2.py        PREREG 事前保險絲第二條（非週期地板 vs 四季論外插分歧 > 30% → 亮；缺錨會影響結論時無法判定、視同亮；顯假值）
  test_defense_channel.py     防守警報 LINE 重複策略：狀態機／三連響／fallback（不實際發送）
  test_defense_config_check.py 防守三處同步哨兵：指紋純函數與 schema 驗證（不實際發送、不讀 secret）
  test_defense_flex.py        防守警報 LINE Flex 守門（2026-11-13）：由 DEFENSE_LADDER 動態組裝、階標記隨現價、版面合法
  test_defense_ladder.py      防守推移表守門（2026-07-04 C-1）：強平價與逆合約公式自洽、警報門檻 >= 第 1 階、階梯單調遞減
  test_text_card_flex.py      通用「文字行 → Flex 卡片」守門（2026-11-20 哨兵純文字推播全面改 Flex；顯假值）
  test_funding_history.py     資費近期檔：雲端 fallback、過舊守門、未滿三筆用近三筆均值、裁切與不重寫
  test_etf_flow.py            service/etf_flow._summarize：佔位 0.0 不打斷連續流出/流入 streak；最新日沒出齊不採用
  test_macro_flags.py         build_macro_flags：FRED 缺值不給分並標示缺項；事件臨近只提示、抄底側不計總經
  test_redteam22_g1.py～g5.py  2026-12-24 紅隊其餘 22 條（回測與校準腳本：切分、隔離、遮罩、公布延遲、次日開盤成交）
  test_compass_rubric.py      羅盤頁計分標準表逐格對計分函式、TVL 單位與缺資料顯示、LINE 註腳門檻與分數顏色（13 項，零網路）
  test_yoryoku_20261231_g2.py  2026-12-31 抓蟲 G2（鏈上指標日期、OI 空快照、K 線抓取失敗結束碼）
  test_yoryoku_20261231_fixes.py 2026-12-31 抓蟲第一批（高 1＋中 8：推播狀態鏈、哨兵天數、波段回測口徑）
  test_eight_fixes_20261227.py 2026-12-27 使用者同意修的六件
  test_decisions_20261226.py  2026-12-26 使用者拍板的四項
  test_old_low_fixes_20261226.py 2026-11-16 抓蟲清單低嚴重度舊案 11 條
  test_review_followups_20261226.py、test_review_followups2_20261226.py v3.84／v3.85 審查另外找到的問題
  test_collector_push_exit.py 收集器推送失敗時結束碼非 0
  test_price_alert_ci.py      公開紀錄與 artifact 看不出哪一場觸發防守
  test_public_log_masking.py  公開執行紀錄與狀態檔不含防守數字
  test_leverage_pattern.py    槓桿結構標籤（手算案例，零網路）
  test_dividend_adjust.py     除息還原係數與台股逃頂雷達的還原口徑（手算）
  test_yoryoku_20261230_fixes.py  2026-12-24 紅隊修正（OI 單邊、短窗資費、長假籌碼、市場軸防抖等）
  test_macro_events.py        service/macro_events.get_next_macro_event 單元測試
  test_momentum.py            core/momentum.time_series_momentum 單元測試
  test_html_score_parity.py   `docs/cow-charts.html` 與 `core/` 評分逐維對拍（以 html_parity_runner.js 執行 HTML 原碼，需 node）
  test_atr_risk.py            BTC_WATCH._atr_risk_rows re-export 煙霧測試（完整行為見 tests/core/test_risk.py）
  test_ohlc_universal.py      ohlc_universal 的 live_quote_freshness／_is_tw_trading_hours／is_daily_bar_forming／resolve_live_volume（台股/美股盤中判定分流）
  test_ohlc_universal_cache.py ohlc_universal 效率測試（W-3 resolved symbol 快取／W-6 Session 單例，不打網路）
  test_cache_consistency.py   Cache 一致性契約測試（P2-1：`@st.cache_data(ttl=60)` 與 `run_every=60` 衝突、service 層 fallback 來源追蹤）
  test_signal_parity.py       `core/swing_signals` 進出場遮罩契約測試（`compute_entry_mask`／`compute_exit_mask`，合成資料逐日斷言觸發與否）
  test_stock_profile_pe_fiscal.py stock_profile._pe_fiscal_quarter 跨源對帳（PE 與財報基期不一致時拒絕輸出；tw_chip 全 mock）
  test_tw_chip_fiscal_revenue.py tw_chip 財報基期與月營收（民國轉換、上市→上櫃 fallback、失敗退回舊快取；requests 全 mock）
  test_tw_chip_margin_ratio.py tw_chip 大盤融資維持率（get_market_margin_ratio；TWSE 全 mock）
  test_tw_universal_vp_parity.py tw_universal_backtest 批次量價分數須與生產函式逐列一致（2026-11-20 立）
  test_yoryoku_20261226_fixes.py 2026-12-26 抓蟲清單修正回歸（38 項，全離線；推播、資料新鮮度、顯示、回測）
  test_watcher_mmr_line.py    watcher._mmr_line 台股面板「大盤融資維持率」一列的顯示（純字串）
  test_wrap_display.py        BTC_WATCH._wrap_display 續行縮排自動偵測
  core/test_indicators.py     core/indicators.calculate_technical_indicators 單元測試
  core/test_season_forecast.py core/season_forecast 的 get_current_season／forecast_price（含無 df 退化為 observe）
  core/test_season_v2.py      四季論 v2 十二象限狀態機守門（B1，2026-07-06）
  core/test_forecast_box_observe.py `_build_forecast_box` 的 observe 分支守門（2026-09-02）
  core/test_funding_scoring.py 資金費率計分（2026-08-25 重校）：抄底負費率＝絕對階梯 ∪ PiT 滾動分位、逃頂側不得改成相對分位
  core/test_ladder_redesign.py 階梯重訂（2026-08-25）：共用 PiT 分位級距、抄底 RSI／SOPR／F&G 分位補分、冪律子項移除計分
  core/test_radar_reference.py 逃頂/抄底雷達「參考訊號 → 正式計分」轉換（MVRV-Z 入 onchain 子分）
  core/test_hedge_crosscheck.py 套保建倉哨兵「兩源對拍」守門（2026-09-03）
  core/test_sentinel_board.py 哨兵總覽（2026-08-25）：純顯示、不得有副作用
  core/test_risk.py           core.risk（ATR 風控框架）單元測試
  core/test_backtest_robustness.py core/backtest_robustness 單元測試（DSR + Monte Carlo）
  core/test_watch_plan.py     core/watch_plan（E1 交易計畫檔）測試，純函數不打網路
  core/test_watch_alerts.py   core/watch_alerts（E2 警戒引擎）：觸發一次、防抖、重武裝
  core/test_watch_journal.py  E3 觸發日誌＋e 鍵執行標記測試（不打網路）
  strategy/test_swing.py      strategy.swing 的 calculate_max_drawdown 純函數
  strategy/test_swing_backtest_realism.py swing 回測兩個偏樂觀 bug（多週期停損偷看收盤、MDD 只用賣出後餘額；2026-11-20 修）
  strategy/test_walkforward.py WalkForwardBacktester 的 sharpe_ratio 純方法
  radar_subitem_audit.py      逃頂／抄底雷達全子項體檢（2026-08-25，離線手動跑）：找「有欄位但實際拿不到分」的子項
  ladder_redesign_calib.py    階梯重訂校準（2026-08-25，離線手動跑）：以共用 PiT 分位級距取代各自手訂的絕對門檻
  low_meta_recalib.py         抄底總分分級門檻重校（2026-08-25，離線手動跑）：階梯重訂後保持各級稀有度不變
  funding_percentile_calib.py 資金費率計分重校（2026-08-25，離線手動跑）：絕對年化階梯 vs PiT 滾動分位，逃頂／抄底雙側
  alert_threshold_calib.py    逃頂/抄底警報門檻校準（離線手動跑）：用 radar_replay 歷史回放驗證/重校 ESCAPE_ALERT_THRESHOLD
  relative_high_sopr_backtest.py 逃頂 onchain 的 SOPR 子項驗證（離線手動跑）
  relative_low_macro_backtest.py 總經 dovish/hawkish flags 回測（離線手動跑）
  relative_ref_signals_backtest.py 社群參考訊號（MVRV-Z 逃頂/抄底、Hash Ribbons 抄底）敏感度驗證（離線手動跑）
  trend_weight_calib.py       趨勢方向四維權重驗證（離線手動跑）：WEIGHTS_TREND 排序是否與各維前瞻判別力一致
  position_calib.py           倉位區間擬合（離線手動跑）：用 radar_replay 檢驗 action_ensemble 各分支建議倉位
  momentum_backtest.py        Time-Series Momentum（MOP 2012）對 BTC 的實證檢驗（離線手動跑，本地 15m DB 重採樣日線）
  bottom_reliability_sensitivity.py config.BOTTOM_RELIABILITY 權重敏感度（離線手動跑）：對 ensemble_low 的影響
  dual_invest_ladder_calib.py 雙幣梯形權重「資料半」：各檔歷史行權率＋權利金 APY 證據（離線手動跑）
  dual_buylow_attrib.py       雙幣 BUY_LOW 不行權歸因分解（2026-07-13，離線手動跑）；輸出存 dual_buylow_attrib_result.txt
  dual_buylow_attrib_result.txt 上列歸因腳本的執行結果文字檔
  season_v2_replay.py         四季論 v1 vs v2 回放對照（B1 採用前必做，離線手動跑）
  season_v2_inspect.py        四季論 v2 推進第一步：人工抽查（2026-09-02）
  season_v2_criterion2.py     四季論 v2 準則 2 修訂案的實證（2026-09-02）
  c16_frozen_kline_backfill.py C-16 一次性歷史凍結 K 線修復（2026-07-07）：逐根重抓回補已凍結的歷史壞棒
```

---

## 核心指標說明

### Tab 1：🧭 長週期羅盤

將總體經濟、鏈上數據與技術分析融合，提供由宏觀到微觀的完整市場週期定位。

#### 1. 綜合牛熊狀態 (Market Cycle Score)
由 8 組對稱指標組成，計算出 **-100 ~ +100 的牛熊複合評分**（`bull_total - bear_total`）。
* **-100** = 極度深熊（All-In 信號）
* **0** = 中性區間
* **+100** = 狂熱牛頂（逃頂信號）

搭配 Plotly `go.Indicator` 油表雙量程顯示，並輔以 0-5 級的「市場相位量表」。

油錶圖下方新增 **📐 多空評分計算公式** 展開面板，可即時查看 8 大指標各自的當前值、熊底貢獻分數、牛頂貢獻分數與淨貢獻（牛-熊），方便驗證分數合理性。分數若長時間維持穩定屬正常現象，代表鏈上週期確實處於同一區間。

#### 2. 三層分析框架 (Micro to Macro)
| 層次 | 指標 | 說明 |
|------|------|------|
| **散戶視角 (Level 1)** | 趨勢結構 | SMA50 vs SMA200 黃金/死亡交叉 + 年線斜率 |
| | 道氏理論 | 20日高點 vs 前20日高點（HH/LH 判斷） |
| | 情緒指數 | Alternative.me Fear & Greed，或 RSI/動能代理 |
| **機構視角 (Level 2)** | AHR999 | (Price/SMA200)×(Price/冪律估值)，< 0.45 = 歷史抄底 |
| | MVRV Z-Score | (Price - SMA200) / 200日標準差，< 0 = 低估 |
| | BTC 生態 TVL | DeFiLlama 鏈上鎖倉量，只看當下數值（沒有和前期比較）；抓不到時顯示「資料暫缺」 |
| | ETF 淨流量(24h) | 價格變化 Proxy 模擬估算（非 Farside 真值），正＝機構買盤／負＝機構拋壓 |
| | 資金費率 | 幣安永續合約當期費率，> 0.0274%（`FUNDING_HOT_8H`＝年化 30%）= 多頭過熱；0.01%~0.0274% = 溢價偏多；三家交易所都抓不到時顯示「無資料」 |
| **宏觀視角 (Level 3)** | BTC vs DXY | 90日滾動相關係數，< -0.5 = 正常負相關 |
| | 全球穩定幣市值 | 流動性代理（僅於主圖第 5 列子圖顯示走勢，無門檻判讀卡） |
| | 美國 M2 | FRED WM2NS 週頻，流動性環境評估 |
| | 日圓匯率 | USD/JPY，套息交易 (Carry Trade) 風險指標 |
| | 美國 CPI YoY | FRED，通膨年增率與趨勢 |

#### 3. 熊市底部探測 (8 大指標)
專門用於尋找歷史級別的長期買點，總分 100 分。分級：75 以上歷史極值底部、60–74 明確底部區間、45–59 可能底部區、25–44 震盪修正區、未滿 25 牛市／高估區。
包含：**AHR999** (滿分20)、**MVRV Z-Score** (18)、**Pi Cycle Gap** (15)、**200週均線比值** (15)、**Puell Multiple** (12)、**月線 RSI** (10)、**冪律支撐倍數** (5)、**Mayer Multiple** (5)。

#### 4. 四季理論目標價預測
基於比特幣減半週期（約4年）劃分四季，整合歷史漲跌倍數遞減規律與冪律模型，預測未來 12 個月目標價。
* **春 (月0-11)**：多頭啟動 / **夏 (月12-23)**：FOMO蔓延 / **秋 (月24-35)**：空頭確立 / **冬 (月36-47)**：恐慌拋售。
* 時間季節之外再看市場狀態（`SEASON_ENGINE = "v2"`，時間 × 市場共十二種組合），兩者不一致時以組合後的有效季節為準；判不準的組合不給目標價。
* **牛市高點**：減半日價格 × 歷史漲幅倍數，每輪除以 3.5 遞減；本輪高點已出現時，改以實際倍數校正。
* **熊市低點**：前幾輪跌幅的趨勢外推。兩者都給保守、中位、樂觀三個價位。

---

### Tab 2：🌊 波段狙擊 (Antigravity v4.1)

專為中期波段交易設計，結合趨勢過濾與動能確認，並具備嚴格的出場防守機制。

#### 1. 進場條件 (儀表板 6 項全部滿足才亮燈；回測引擎為其中五合一，不含資金費率)
改用 **2x3 條件監控儀表板** 顯示，全數通過即觸發買進建議：
1. **趨勢向上**：Price > SMA200 (年線多頭)
2. **動能偏多**：RSI_14 > 50
3. **MACD 金叉**：MACD > Signal
4. **趨勢成型**：ADX > 20 (過濾無方向盤整)
5. **資金健康**：資金費率 < 0.05% (未過熱)
6. **站上短均**：Price ≥ EMA20 (解除原乖離限制，改抓突破)

#### 2. 動態出場防守線
使用者可從 UI 下拉選單自訂波段防守線（**SMA 50**, **EMA 20**, **SMA 200**）。當價格跌破選定均線時，即觸發紅色出場信號。選擇 EMA 20 時，進場參考線與防守線合併為同一條線，圖例自動更新為「EMA 20 (進場 ＆ 防守線)」，不重複繪製。

#### 3. 輔助決策模組
* **綜合策略建議**：依據當前乖離率、RSI、趨勢狀態，動態給出「絕佳進場買點」（資費過熱、無資料或現價已跌破防守線時改為提醒，不寫買點）、「離 EMA20 較遠，進場留意回檔」、「跌破短期均線觀望」等文字與顏色提示。
* **未平倉量 (OI)**：本頁目前沒有顯示；OI 用在 Tab 1 的逃頂與抄底評分。
* **倉位計算機（固定比例風險，非 Kelly 公式）**：輸入總本金與單筆風險（預設 2%、上限 10%），依據進場價與止損價距離（風險金額÷停損距離），自動計算開倉 BTC 數量與槓桿倍數；超過 1.5 倍時以 1.5 倍為上限，並重算實際風險。

---

### Tab 3：💰 雙幣理財顧問

協助評估 CEX 雙幣理財產品（BTC/USDT 結構型期權），透過 Black-Scholes 定價與視覺化梯形圖，比較各檔行權價的 APY 高低（模型粗估，不能判斷平台報價划不划算）。

#### 1. 行權價梯形視覺化
以近 60 日 K 線為背景，疊加 SELL_HIGH（看漲行權，紅色水平線）與 BUY_LOW（看跌行權，綠色水平線）梯度，輔以 **ATR 隱含波動帶**（`±ATR × √t_days`）標示持有期間的預期波動範圍。一眼判斷行權價落在波動帶內外，評估行使風險。

#### 2. APY 試算與機會成本雷達
* **Black-Scholes 定價**：依據 ATR 估的波動率（通常偏高）、無風險利率（DeFiLlama Aave V3 USDT 動態抓取）、行權價距離，計算各檔理論期權價值與對應 APY。
* **APY 對比長條圖**：各檔行權價 APY 與 DeFi 活存利率並排；活存虛線只適用買低（賣高是 BTC 計價）。

#### 3. 使用範例
1. 選擇產品類型（SELL_HIGH / BUY_LOW）與持有天數（1/3/7/14/30 天，預設 3）
2. 梯形圖顯示各檔行權價位置，對比 ATR 波動帶判斷行使風險
3. APY 長條圖只用來比較同一方向各檔的高低
4. 選波動帶外的行權價；買低再拿平台實際報價和活存利率比，低於活存就不做

---

### Tab 4：⏳ 時光機回測

包含 6 個子分頁，提供從簡單波段到嚴格防先視偏誤的完整回測工具箱。

#### 子分頁 1：📉 波段策略 PnL
在任意歷史區間內驗證 Antigravity 策略績效：
* **可調參數**：EMA20 乖離閾值、RSI 閾值（40-65）、ADX 閾值（10-35）、波段防守線（SMA50/EMA20/SMA200）
* **🔬 最佳參數搜尋**：Grid Search 並行掃描所有參數組合（ThreadPoolExecutor × 4），可針對「最高勝率」或「最高 ROI」最佳化
* **輸出**：資金曲線圖、交易明細（含進出場價、持倉天數、報酬率）、Sharpe Ratio（日線市值曲線計算）、CSV 下載

#### 子分頁 2：💰 雙幣滾倉回測
模擬歷史上持續滾動操作雙幣理財的長期績效，對比買入持有 (Buy & Hold)。**單檔策略，和 Tab 3 的三檔即時建議不是同一套**，績效不能互相套用。

#### 子分頁 3：🐂 牛市雷達準確度
檢查「收盤 > SMA200、SMA50 > SMA200、SMA200 上升」三條件同時成立時，和 4 段事先指定的牛市區間（2017、2020-10～2021-04、2023-10～2024-03、2024-10～2025-01）吻合多少：
* 列出整體準確度、牛市捕捉率、誤報天數、踏空天數。
* AHR999 抄底門檻可用滑桿調整（0.3～1.5）。
* 牛市區間是人工指定的，數字只能看吻合度，不代表預測能力。

#### 子分頁 4：📈 多週期回測 (Multi-TF)
結合日線宏觀過濾 + 15 分鐘精確進場，消除純日線回測的時間解析度不足：
* 日線層（SMA200 / 金叉）做多頭環境過濾，`shift(1)` 確認後才允許進場
* 15m 層執行 EMA/RSI 進場判斷，同樣 `shift(1)` 執行（次根 K 線開盤成交）
* 支援固定停損百分比，買賣點疊加日線圖展示

#### 子分頁 5：🚀 Walk-Forward 無先視回測
最嚴格的回測模式，採逐日推進迴圈，每日只能看到當日及以前的資料：

| 模式 | 出場機制 | 適用場景 |
|------|----------|----------|
| **簡化模式** | 防守線 EMA 跌破（昨日收盤 < 均線 → 今日開盤出場） | 長期持倉、結果與 swing.py 可比較驗證 |
| **進階模式** | 六層優先級出場（Climax→ATR停損→ATR目標→Chandelier→Time Stop→EMA） | 短中期波段、精細風控 |

六層出場優先級：
1. **Climax Exit**：收盤高於 20 日均線 30% 以上；或成交量超過 20 日均量 5 倍，且長上影線（超過實體一半）或收黑
2. **ATR 停損**：當日**最低價**跌破 `進場開盤價 - N×前一日ATR`（盤中觸發），以停損價結算；跳空跌破則以開盤價結算（較保守）
3. **ATR 目標**：當日**最高價**達 `進場開盤價 + M×前一日ATR`（盤中觸發），以目標價結算；跳空衝過則以開盤價結算。同日若停損與目標皆觸發 → 保守採停損
4. **Chandelier Exit**：追蹤止利（進場後最高價 − 2×ATR）。第 1、4、5、6 層都是收盤確認、次日開盤賣出
5. **Time Stop**：持倉 ≥ 15 日且淨報酬 < 5%，強制出場
6. **EMA 停損**：跌破防守均線（最後防線）

> **績效統計（Sharpe / MDD）** 以含空手期的全期市值曲線計算（對齊 swing.py），空手期記現金、持倉期逐日市值，避免舊版「只用持倉期報酬」低估波動、Sharpe 偏高、MDD 偏小的系統性偏樂觀。

#### 子分頁 6：📡 波段雷達回放
逐日重放逃頂/抄底/趨勢方向的歷史分數序列（與 dashboard / LINE / BTC_WATCH 同源 `core` 邏輯）：
* 選雷達 + 回放年數（2-10 年）按鈕觸發，session 快取同設定只算一次（4 年約 2-3 秒）
* 價格（log）疊分數雙列圖；趨勢雷達另出多空佔比統計
* **門檻跨越事件統計**：分數向上跨越 45/60/75 → 其後 60 日報酬分布與命中率（±18% 命中定義與權重擬合一致），作為未來重校 `ESCAPE_ALERT_THRESHOLD` 的依據
* 回放僅用歷史可得輸入（技術/長週期全期、資金費率 2021+、F&G 2018+；OI/ETF/SOPR/BTC.D/總經灰燈給 0）→ **分數為保守下界**（可得天花板：逃頂 55、抄底 65）

---

## 使用範例

### 場景 1：判斷當前是否適合加倉
1. 打開 **Tab 1（長週期羅盤）**，查看牛熊評分（-100~+100）
2. 評分 < -30 且熊市底部探測 > 60 分 → 歷史級別買點，可重倉
3. 展開「📐 多空評分計算公式」確認各指標貢獻，避免單一指標失真
4. 切換到 **Tab 2（波段狙擊）**，確認 2x3 條件儀表板全部綠燈
5. 用倉位計算機（固定比例風險）輸入本金與停損距離，計算建議倉位

### 場景 2：驗證策略參數後再實戰
1. 打開 **Tab 4（時光機回測）→ 子分頁 5（Walk-Forward）**
2. 選擇「簡化模式」，設定回測區間（建議 2+ 年）
3. 調整 EMA20 乖離上限、RSI 閾值，觀察 ROI 與 Sharpe 變化
4. 切到子分頁 1（波段 PnL）點選「🔬 尋找最佳參數」做 Grid Search 驗證（Walk-Forward 子分頁無此按鈕）
5. 對比子分頁 1（波段 PnL）的結果，確認兩者交易次數一致（排查先視偏誤）

### 場景 3：評估雙幣理財產品
1. 打開 **Tab 3（雙幣理財）**，選擇 SELL_HIGH（看漲期權）或 BUY_LOW（看跌期權）
2. 設定產品期限（如 7 天）
3. 梯形圖查看各行權價落點：選擇在 ATR 波動帶外的行權價（被行使概率較低）
4. 看平台實際報價：買低的報價低於 DeFi 活存利率就不值得做（圖上的 APY 是模型粗估，不是報價）

### 場景 4：設定每日自動推播
```bash
# 1. Fork 本 Repo 並在 GitHub 設定 Secrets
#    LINE_CHANNEL_ACCESS_TOKEN=<你的 Token>
#    LINE_USER_ID=<你的 User ID>
#    GOOGLE_API_KEY=<Gemini 金鑰，供新聞中文化；不設則推播新聞顯示英文>
#    DEFENSE_CONFIG_JSON=<防守數字 JSON，格式見 config_private.py.example；daily_line_notify.yml／price_alert.yml 皆讀>
#    DEFENSE_LINE_CHANNEL_ACCESS_TOKEN／DEFENSE_LINE_USER_ID=<選填：price_alert 防守警報專用頻道>

# 2. 本地測試 Flex Message 排版（經推播閘門：本機預設只印摘要不送；要真送須明確 DRY_RUN=0）
python scripts/test_flex_message.py

# 3. 推送後由 cron-job.org 在每日 09:30 / 13:30 / 18:30（台灣時間）觸發 GitHub Actions 自動發送
```

---

## 數據來源

| 類別 | 來源 | 說明 |
|------|------|------|
| BTC 15m K 線 | **本地 SQLite DB** (0th) | 由 collector 預先收集並 push 至 repo，Streamlit 直接讀取 |
| BTC 歷史 OHLCV | 本地 DB → Yahoo Finance → Binance → Kraken | 四層備援；沒有本地資料時從 2015-01-01 起抓 |
| 即時價格 | Binance → **Kraken** → **本地 15m DB** | 三層備援；企業防火牆封鎖 Binance 時自動切換，UI 標示目前來源 |
| 即時資金費率 | Binance → **Bybit** → **OKX** | 三層備援；Binance fapi 遭封鎖時自動切換，UI 標示目前來源 |
| 即時 OI | Binance（U 本位＋幣本位） | 沒有備援；缺任一邊就留空，不拿單邊當總量 |
| 鏈上 TVL | DeFiLlama API | Bitcoin DeFi 生態鎖倉量 |
| 穩定幣市值 | DeFiLlama API | 全球穩定幣流通量 |
| 恐懼貪婪指數 | Alternative.me | 市場情緒代理 |
| M2 / CPI / PCE / 非農 / 失業率 | FRED 公開 CSV API | 宏觀流動性與通膨/就業指標 |
| 日圓匯率 | Yahoo Finance → FRED | USD/JPY |
| BTC 市值佔比 (BTC.D) | CoinGecko /global | 山寨輪動/資金末端訊號 |
| 鏈上 SOPR／MVRV-Z／Realized Price | bitcoin-data.com | 獲利了結/巨鯨派發（逃頂鏈上錨）；免費版固定晚 7 天 |
| 美國現貨 BTC ETF 淨流量 | Farside Investors | 機構資金進出（逃頂鏈上派發維度，db 快取回退） |
| DeFi 無風險利率 | DeFiLlama (Aave V3 USDT) | 雙幣策略動態折現 |

---

## 本地執行

```bash
pip install -r requirements.txt
# 設定 API Key（可選，不設定仍可運作）
cp .env.example .env
# 填入 BINANCE_API_KEY, LINE_CHANNEL_ACCESS_TOKEN 等
streamlit run app.py
```

---

## 🤖 LINE 決策速報自動推播設定 (GitHub Actions)

本功能將每日市場快照升級為「決策輔助面板」，透過 GitHub Actions 定時觸發，無需本機常駐即可自動發送高質感 LINE Flex Message。

**排程：** 2026-12-03 起由外部 **cron-job.org** 單一工作（crontab `30 9,13,18 * * *`；12-03～12-14 曾為每 6 小時，LINE 月額度用盡後 2026-12-15 改回一天 3 次）準時呼叫 `workflow_dispatch` 觸發（工作時區 Asia/Taipei），`daily_line_notify.yml` 已不設 GitHub `schedule`——近 30 天 GitHub 排程三場實際都晚 6～8 小時（早場常下午才到）。`price_alert.yml` 同樣由 cron-job.org 每小時第 47 分觸發，GitHub cron 第 17 分留作備援。
- 台灣時間 **09:30／13:30／18:30**（一天 3 次）。時段不可落在 08:00～09:00：日線 08:00 收、本機 collector 09:00 才 push 當日 15m DB（2026-09-16 套保第 3 批曾因 08:23 場讀到前一天 DB 漏推）；當日收盤由 09:30 場起判得到
- 週日 18:30 這場加推週報（dispatch 時 `CRON_SCHEDULE` 為空，週報閘門以「週日且台北 ≥17 點」放行，一天只此一場）
- 監控：本機夜間健檢 `~/.claude/nightly/nightly_health.py` 依時段檢查有沒有跑、workflow 有沒有被停用。回退＝加回三行 cron（UTC `23 1`／`39 5`／`27 10`＝舊 09:23／13:39／18:27）並停用 cron-job.org 戰情工作。

**設定步驟：**
1. GitHub Repo → **Settings → Secrets and variables → Actions**
2. 新增 `LINE_CHANNEL_ACCESS_TOKEN`、`LINE_USER_ID`，以及 `GOOGLE_API_KEY`（新聞中文化；未設則推播新聞顯示英文標題）；另需 `DEFENSE_CONFIG_JSON`（防守數字，格式見 `config_private.py.example`，`daily_line_notify.yml` 與 `price_alert.yml` 皆讀），`price_alert.yml` 另可設選填的 `DEFENSE_LINE_CHANNEL_ACCESS_TOKEN`／`DEFENSE_LINE_USER_ID`（防守警報專用頻道）。
3. 推送後由 cron-job.org 依上列時刻觸發（需一把只限本 repo、Actions 讀寫的 fine-grained PAT，貼在 cron-job.org 工作的 `Authorization` 標頭；現行那把 **2027-12-02 到期**，到期 dispatch 回 401、戰情與 price_alert 全停；Notion_auto 用另一把），亦可手動觸發 `workflow_dispatch` 測試。
4. **Streamlit Cloud** 網頁版若要中文新聞，另需在 App settings → Secrets 加 `GOOGLE_API_KEY = "..."`。

**失敗告警：** `daily_line_notify.yml` 與 `price_alert.yml` 任一步驟失敗時，會以 `if: failure()` step 直接 curl 推送 LINE 文字告警（含 run 連結），避免排程靜默失敗無人知。`daily_line_notify.py`／`price_alert.py` 的 LINE 推送最終失敗時，腳本**不直接 exit 1**（那會跳過上傳 state，同場已推過的「只推一次」旗標沒上傳 → 下一場重複推播），改寫 `line_send_failures.txt`，由 `Fail if any LINE push failed` 步驟在**上傳 state 之後**判 job 失敗；失敗那則因 state 未前進，下一場自動重送。每日 Flex 卡片另在本機 OI 快照 >2 天未更新時顯示「⚠️ OI 快照已 N 天未更新」健康警告。

**本地端除錯：**
```bash
# 使用 test_flex_message.py 在本地預覽 Flex Message 排版；發送經 _outbound_allowed() 閘門，
# 本機預設只印摘要、不實際發送至 LINE（要真送須明確設 DRY_RUN=0）
python scripts/test_flex_message.py
```

---

## 歷史數據收集器

Streamlit Cloud 因 IP 封鎖等原因有時無法取得完整歷史數據。
**解法：在本地端一次性收集，commit push 到 GitHub，雲端直接讀取 repo 內的 SQLite 檔案。**

```bash
# 日常增量更新（自動 push 至 Repo）
python collector/btc_price_collector.py --push

# 只更新特定年份
python collector/btc_price_collector.py --year 2021 --push
```

### 四層備援優先序
1. `0th` 本地 SQLite DB（最穩，毫秒級讀取）
2. `1st` Yahoo Finance（加入 User-Agent 偽裝）
3. `2nd` Binance REST（部分 Cloud IP 受封鎖）
4. `3rd` Kraken（無地理封鎖）

---

## Streamlit 防休眠設定

Streamlit Community Cloud 在 **12 小時無流量**後自動休眠（官方文件，2026-12-31 查）。

`.github/workflows/keepalive.yml` 寫的是每日兩次 Ping，但**目前在 GitHub 上是停用狀態**，這條自動喚醒沒有在跑。
* 要恢復：到 GitHub Actions 啟用該 workflow，並確認 Repo Secrets 有 `STREAMLIT_APP_URL`。兩次 Ping 剛好隔 12 小時，排程稍有延遲就可能來不及，恢復時宜加密頻率。

---

## 版本紀錄

### v4.00 (2027-01-01)

抓蟲低優先 15 條。評分權重、警報門檻與防守觸發條件沒動；Walk-Forward 回測數字會變。

- **fix(walkforward)**: 起點前的歷史拿來算 ATR 與訊號，區間前 14 天不再一律跳過；區間第一天就進場時，當天損益算進 MDD 與 Sharpe。例：2023-01-01～2024-03-14、SMA_50、簡化模式，報酬 157.72% → 170.95%
- **fix(line)**: 低檔加碼哨兵：當天的收完日線還沒更新時，不再把同一根日線算成兩個訊號日
- **fix(line)**: 防守警報把「現價」與「上次檢查以來最低」分開寫；價格回到重新武裝價以上時，提醒改寫清楚；熊市結束狀態檔斷鏈時不重置
- **fix(line)**: 強平緩衝警報遇到狀態檔斷鏈照樣推，但加註可能重複；空字串欄位不送（LINE 會整張拒收）
- **fix(ci)**: 防守通道金鑰接進 workflow；失敗告警與設定指紋改走防守通道，沒設定就照舊走日常通道
- **fix(config)**: `defense_config_check.py` 先驗格式再算指紋，有問題結束碼為 1；訊息不再印出防守價
- **fix(watch)**: `2330` 與 `2330.TW` 視為同一檔，不重複警報；計畫檔單筆寫錯只略過那一筆
- **fix(snapshot)**: OI 抓失敗時，價格與 OI 一起沿用舊值
- **fix(page)**: 雙幣理財頁缺布林通道時停在提示；單檔 HTML 外資、投信各自累計，加密分數從第 30 根起全算
- **fix(tw-scripts)**: 台股校準腳本先剔除停牌列再算報酬與均量；`tw_position_calib.py` 依標籤終點切三段並封存 2027 以後。**既有的 `tw_calib_panel.parquet` 要重抽才會生效**
- **fix(profile)**: 個股概況的集保資料排除 0 值與超過 34 天的舊資料；新上市股缺值顯示「—」
- **test**: 新增 `tests/test_low15_X1.py`、`test_low15_X2.py`、`test_low15_X3.py`

### v3.99 (2026-12-31)

LINE 卡片的分數顏色對齊現行等級。只改顏色，計分與推播時機沒動。

- **fix(line)**: 逃頂顏色由舊的 75／60 改為 51／49（紅／橙）；抄底轉綠由 60 改為 54，灰色下限由 25 改為 26。級距直接取計分程式的等級常數
- **test**: 逐分核對 0～100，卡片顏色要和等級名稱前的燈號同色

### v3.98 (2026-12-31)

修顯示錯誤。計分程式、權重與門檻沒動。

- **fix(compass)**: 計分標準表更正。逃頂鏈上 20→26、抄底鏈上 10→16，補 MVRV-Z，移除已停用的冪律，Mayer／200 週均線改 13／12；逃頂等級由舊的 75／60 改為 51／49，油表色帶一併對齊
- **fix(compass)**: 表上補寫資費 75 折、分位計分、LINE 警報看的是哪個分數，以及抄底的 OI 1 小時清洗在本頁與 LINE 沒有資料、一律 0 分
- **fix(tvl)**: 拿掉沒有根據的「持續增長」「鏈上活躍」；首頁單位 M 改 B（原本少 1000 倍）；羅盤頁抓不到時改顯示「資料暫缺」，原本把模擬值標成 DeFiLlama
- **fix(line)**: 卡片註腳「≥60 觸發警報」改為實際的逃頂 45 分起；抄底沒有這種警報，字樣移除
- **test**: 新增 `tests/test_compass_rubric.py`，表格和計分函式不一致就轉紅

### v3.97 (2026-12-31)

抓蟲 3 條（中 1、低 2）。權重、門檻與計分沒動。

- **fix(onchain)**: 總經羅盤頁列出每個鏈上指標各自的日期。Realized Price、MVRV-Z、SOPR 免費版固定晚 7 天，原本畫面標的是最新那個指標的日期，看起來像當天的值。超過 9 天才在 LINE 卡片與 BTC_WATCH 表頭提醒
- **還沒決定**：逃頂／抄底分仍用晚 7 天的 SOPR 與 MVRV-Z，要不要排除另外處理
- **fix(snapshot)**: 「OI 快照幾天沒更新」只看有 OI 值的日期，當天沒抓到不再算有更新
- **fix(collector)**: K 線抓取失敗時結束碼改為 1；其餘年份與快照照樣存檔、推送
- **test**: 新增 `tests/test_yoryoku_20261231_g2.py`
- **docs**: README 全文對照程式更正：CryptoCompare 已移除、OI 沒有備援、牛市雷達與四季預測的實際算法、防休眠排程目前停用等

### v3.96 (2026-12-31)

抓蟲 9 條（高 1、中 8）。權重與門檻沒動。

**LINE 每日推播與排程**
- **fix(notify)**: 還原到太舊的狀態時，開場就告警、該場不上傳狀態並顯示失敗。原本照樣上傳，下一場就當成新的放行，可能重推建倉指示
- **恢復方式**：若只是排程停超過 30 小時，手動執行 Daily LINE Notifier 並勾選 `accept_stale_state`；沒處理的話每場都會暫停並提醒
- **fix(ci)**: 兩個 workflow 的狀態檔上傳失敗改判失敗，不再顯示綠燈
- **fix(sentinel)**: 本波低點、距 ATH 天數、距低天數只看收完的日線，LINE 與 BTC_WATCH 共用 `since_ath_fields`。天數比舊版少 1 天，和判定用的收盤同一天
- **fix(log)**: 網格檢查點的公開紀錄與狀態檔不再看得出結果

**波段回測（數字會變）**
- **fix(backtest)**: 已跌破防守線時不進場，和即時頁一致。防守線選 SMA_50 時交易次數變少，以前記的數字不能直接比；EMA_20、SMA_200 不變
- **fix(backtest)**: 期末還沒平倉的那筆計入勝率與平均損益（扣出場成本），畫面會註明；參數最佳化的前 10 名只列交易至少 3 次的

**網頁與盯盤**
- **fix(macro)**: 總經羅盤頁的合成行動補上週期分數，和 LINE、BTC_WATCH 一致
- **fix(watcher)**: 剛開啟就抓不到台股籌碼時會標明缺哪一項，並每 5 分鐘重試；ETF 本來就沒有估值，不算失敗
- **fix(html)**: `docs/cow-charts.html` 切換標的時日期跟著新標的走，不適用的序列不畫
- **test**: 新增 `tests/test_yoryoku_20261231_fixes.py`

### v3.95 (2026-12-31)

紅隊剩餘兩條。權重與門檻沒動。

**台股逃頂雷達（watcher；分數會變）**
- **fix(watcher)**: 技術維與量價維改用含息還原價，除息缺口不再算成下跌。60 檔、2023-02～2026-12 共 56,871 個股票日，6.5% 的分數會變（ETF 26.7%、個股 5.1%），多半是舊版低估
- 現價、停損、52 週高低、交易計畫照舊用原始價。畫面已註明：RSI 可能與短線動能不同；各維 AUC 是未還原口徑，尚未重跑
- **還沒改**：`docs/cow-charts.html` 台股仍用未還原價，除息股的逃頂分會和 watcher 不同

**雙幣理財（數字會變）**
- **fix(dual)**: 公平年化改用精確式，買低把鎖住的 USDT 利息算進去，所以不會低於活存利率；賣高鎖的是 BTC，不加
- **fix(dual)**: 拿掉 5% 顯示下限，低的就照實顯示
- **fix(dual)**: 滾倉回測的無風險利率固定用 0，結果不再隨執行當天的利率變；期末權益和舊版不同
- **docs(dual)**: 畫面改寫成「只適合比較同一方向各檔的高低，不能判斷平台報價划不划算」，因為波動用 ATR 估、近一年約為 14 天滾動實際波動的 1.7 倍（中位數）
- **test**: 新增 `tests/test_dividend_adjust.py`，`tests/test_dual_invest.py` 補手算案例

### v3.94 (2026-12-30)

紅隊清單其餘 22 條。**雷達分數、權重、門檻都沒動**；修的是回測與校準腳本。以前用這些腳本跑出的數字是舊口徑，除另有註明外都還沒重跑。

**回測頁（數字會變）**
- **fix(walkforward)**: 進階模式中，收盤才確認的出場改次日開盤成交（舊版當天收盤）；進場當日就檢查停損與目標，兩者改以進場開盤價與前一日 ATR 計算；出場日的權益改記現金
- **fix(dual)**: 雙幣滾倉補最後一天到期的結算，期末閒置 USDT 以最後收盤折回 BTC；頁面標明「單檔策略，和三檔即時建議不是同一套」
- **docs(robustness)**: 蒙地卡羅回撤標明只看平倉結算點，不含持倉浮虧

**校準腳本**
- **fix(backtest)**: 選拔只用 2024 年前；2024～2026 改標「已用於選模」，2027 年起封存。標籤用到下一段價格的列剔除
- **fix(backtest)**: 台美股單維評估改用每個交易日（台股結構維與美股每 5 日取一點）＋20 日冷卻期，事件門檻隨波動縮放；事後挑出的轉折點只作診斷
- **fix(backtest)**: 尾端還不知道結果的日子不再算成誤報或負樣本；價格平盤不重複計事件
- **feat(bench)**: 抄底側門檻表多兩欄較嚴的抓到率：「前 7 日內才算」「一次訊號只算一個底」；主口徑（前 30 日到後 7 日）不變
- **fix(tw)**: 校準面板的集保延 7 天才可見、超過 34 天當缺值；變體的法人、融資延一天。**現有面板要重抽**，沒重抽時腳本會印警告
- **fix(us)**: 前瞻報酬改用還原股息價
- **fix(season)**: 回放舊日期時不再讀到之後的高點；`compute_trend_score` 只看到當日為止
- **fix(calib)**: 雙幣梯形校準改以到期日收盤判定行權，排除週末與空頭；底部可靠度敏感度改測相對權重

- **test**: 新增 `tests/test_redteam22_g1.py`～`g5.py`

### v3.93 (2026-12-30)

紅隊清單修正。

**資料**
- **fix(collector)**: 15 分 K 只收已收完的，不再把剛開盤的那一根寫進 DB
- **fix(oi)**: 總未平倉量缺 U 本位或幣本位任一邊就留空，不再拿單邊當總量（即時面板、每日快照、歷史回補）；幣安現價被擋（如 451）、由備援補上時，幣本位照樣換算
- **fix(onchain)**: 沒有快取又只抓到 Bybit／OKX 短窗資費時不存成歷史；整批走備援時不覆蓋同時點的幣安舊值
- **fix(realtime)**: 穩定幣市值加總全部美元穩定幣，與歷史圖同一個母體（舊版只加 5 檔，數字會變大）
- **fix(tw)**: 籌碼往前找 15 天（舊版 7 天，春節後第一天會找不到）；上櫃股在櫃買還沒出表時三檔一起用前一個交易日；連線失敗最多試 7 天
- **fix(tw)**: 大盤融資維持率百分位改用近 365 天（舊版取最近 252 筆，漏記時會超過一年）；台股量價維說明改為「弱・回測 AUC 0.509」

**四季論**
- **fix(season)**: 市場軸防抖在門檻邊界持續震盪超過 15 天時，改從最近一次連續 3 日同態起算，不再每天翻。2017-08 起 3,223 天回放，新舊結果相同

**雷達評分**
- **fix(radar)**: 重大數據臨近不再加分（逃頂、抄底會同時加），逃頂側改為文字提示；抄底側總經維整維移除（通膨降溫／就業轉弱對底部 AUC 0.448，方向相反）。逃頂總經 10→7 分；BTC_WATCH 可得上限 99→96，其他幣對 68／72→65／75（抄底原本漏算 2026-08-25 併回的 6 分）
- **feat(tw)**: 台股逃頂面板與個股報告缺資料時標「可得≤N」（虧損股沒有本益比＝92，PE、PB 都沒有＝78）；分數與門檻不變。`docs/cow-charts.html` 的「N 分的維度無資料」也把缺的本益比算進去
- **fix(tw)**: 法人買賣超除以均量時，均量只算到法人資料那一天（舊版 13:31 收盤後到晚間出表前，拿前一日買賣超除以含今天的均量）
- **fix(backtest)**: 台股校準與雷達基線的融資、法人改用前一日的值（當晚才公布，舊版偷看一天）。重跑：swing 逃頂 AUC 融資 0.536→0.533、法人 0.511 不變；總分 65 分門檻 lift 1.56x→1.50x（14 檔，差距在雜訊內），配重不動；倉位階梯校準的等級相關樣本內／外 +0.62／+0.20→+0.22／+0.54，指標不穩定，維持未擬合

**礦工成本**
- **chore(config)**: 全網礦機效率新增 2026-12-01 錨點 19.0 J/TH（原本停在 24.0），以 Cambridge CBECI 功率與全網算力反推；礦工電費地板約降兩成

- **test**: 新增 `tests/test_yoryoku_20261230_fixes.py`

### v3.92 (2026-12-30)
- **fix(html)**: `docs/cow-charts.html` 的 EMA／RSI／ATR／ADX／MACD 訊號線起算方式改成與 Python 端（pandas-ta）相同，四捨五入改用同一種規則；原本歷史短或分數剛好落在 .5 時，兩邊會不同分。
- **test**: 新增 `tests/test_html_score_parity.py`（以 `tests/html_parity_runner.js` 執行 HTML 原碼），同一批輸入逐維比對 Python 與 HTML 的分數；任一邊改動使分數不同就轉紅（不影響分數的改動、HTML 沒有的功能測不到）。需要 node，沒有時 skip。

### v3.91 (2026-12-28)
- **fix(collector)**: 每日收集器推送 GitHub 失敗時改回結束碼 1（舊版印「Push 全部失敗」後仍回 0，工作排程器與夜間健檢都看不出來；2026-12-26 實際發生）。K 線與快照照常寫進本機，只有「沒上雲」這件事會被報出來。

### v3.90 (2026-12-27)

- **fix(privacy)**: 價格警報的公開紀錄不再看得出哪一場觸發（原本對照行情就推得出防守價範圍）。`scripts/price_alert_ci.py` 把腳本輸出收進加密檔，公開紀錄只留現價；每場固定跑 4 分鐘（首響要多抓資料，耗時會露出是哪一場；推播不延後）；狀態檔與輸出補成固定長度、用 LINE 金鑰加密後才上傳。判定與推播內容沒動，只多一個上限：首響當場取保險絲②超過 150 秒就寫「無法判定」，先把警報送出
- **feat(tool)**: 在自己的電腦看最近一場細節：`python scripts/price_alert_ci.py show`
- **fix(privacy)**: 熊市結束網格的強平價不再印在公開紀錄，狀態檔改存代號（`core/secret_id.py`，與防守階梯共用；兩把 LINE 金鑰都沒有時用一次性隨機值）
- **注意**: 換 LINE 金鑰後第一場解不開舊狀態，會判失敗提醒一次、從空狀態開始（解密程式自己壞掉則當還原失敗，不蓋掉上一份）；防守事件進行中換金鑰會重推一次首響。事件進行中不要退回 v3.89 以前

### v3.89 (2026-12-27)

- **fix(privacy)**: 價格警報的狀態檔 `alert_state.json`（公開 artifact，保留 90 天）不再存防守階梯的觸發價，改存用 LINE 金鑰算出的代號。通知行為不變（每階每事件一次、事件中重算階梯會再推）；舊狀態檔讀到時自動換成代號
- **test**: `tests/test_public_log_masking.py` 加查狀態檔

### v3.88 (2026-12-27)

- **fix(privacy)**: 價格警報的執行紀錄不再印出防守價、重新武裝價與階梯觸發價（公開 repo 的 Actions log 任何人可看）。只改 log 文字，判定、推播內容與狀態都沒動
- **test**: 新增 `tests/test_public_log_masking.py`，每條分支的輸出都檢查一遍

### v3.87 (2026-12-27)

抓蟲清單裡的六件。評分權重、買進條件、防守線與階梯都沒改。

- **fix(notify)**: LINE 日報的資金費率不再顯示舊值。Binance 最後一頁抓失敗時，表尾會是幾個月前的資費；現在最新一筆超過 12 小時就改抓 Bybit／OKX 接在後面，都抓不到就顯示「無資料」（`service/onchain.py::latest_fresh_funding`）。Binance 只有部分頁失敗時，備援只補快取沒有的時點，不蓋掉既有的 Binance 值。單頁失敗會寫進 log
- **fix(alert)**: 跌破防守線後價格彈回線上、但還沒到重新武裝價時，決策窗的提醒與 24 小時收尾照樣發，以前會整段停住。提醒文字會寫明「已回升到防守線之上，未達重新武裝價」。階梯與 PREREG 保險絲仍只在線下判斷。提醒或收尾推播失敗時照時間重送，不扣住取樣起點，才不會拖到重新武裝
- **fix(alert)**: 武裝中若取樣區間最低價抓失敗，不再前進取樣起點，下一場補查同一段，中間的插針不會漏（單次最多往回 300 分鐘，照舊）。例外：防守事件進行中（到重新武裝為止）起點照樣前進，避免舊低點擋住重新武裝、或再響一次；代價是那段若插到新一階會漏
- **fix(alert)**: 現價來源改為 Coinbase → Kraken → Binance 依序備援，並擋掉 0、負數、NaN。三個都失敗時該場判失敗並發既有的失敗告警，以前是綠燈結束、沒人知道那小時沒盯盤
- **fix(swing)**: 已跌破防守線（下方是賣出訊號）時，「策略建議」不再寫「進場留意回檔」。2017-08-17～2026-12-25 重跑，949 天裡的矛盾由 20 天變 0 天
- **fix(backtest)**: 多週期回測在年線未滿 200 天時不允許進場（以前補 0，等於濾網全開）。勾年線濾網時，前 199 天的進場由 1,352 次變 0；年線首日之後的回測數字不變
- **test**: 新增 `tests/test_eight_fixes_20261227.py`

### v3.86 (2026-12-26)

v3.85 審查另外找到的四個問題。評分權重與買進條件都沒改。

- **fix(swing)**: 現價低於所選防守線時，「策略建議」不再寫「絕佳進場買點」，改寫「技術面共振，但現價低於防守線，先不進場」，與下方的賣出訊號一致
- **fix(notify)**: LINE 日報的「策略建議」納入資金費率，與波段頁共用 `core/swing_signals.py::resonance_advice`；過熱（≥ 0.05%）或抓不到時不寫買點。也看防守線：現價低於 SMA50（固定，即波段頁預設值）時改寫「先不進場」
- **fix(backtest)**: 技術指標整組算失敗時，回測分頁的波段、雙幣、多週期、Walk-Forward、雷達回放顯示「無法回測」並停住。以前雙幣與 Walk-Forward 會當掉、多週期會拿掉年線濾網照跑、雷達回放整段是 0 分。`run_multitf_backtest` 被要求用某個濾網卻缺欄位時直接報錯
- **fix(dashboard)**: AHR999 缺值時顯示「無資料」，不再顯示「高估區間」
- **test**: 新增 `tests/test_review_followups2_20261226.py`

### v3.85 (2026-12-26)

v3.84 審查另外找到的三個問題。評分權重與買進條件都沒改。

- **fix(swing)**: 「策略建議」文字卡納入資金費率。其餘 5 項都過但資費過熱或無資料時，改寫「技術面共振，但資金費率過熱／無資料」，不再寫「絕佳進場買點」。現價低於所選防守線時仍可能一邊寫買點、一邊是賣出訊號，這次沒處理
- **fix(dashboard)**: 技術指標整組算失敗時，總經頁、波段頁、雙幣頁顯示提示並停在那裡，不再當掉整個網頁；也不拿現價代替均線硬判相位
- **fix(notify)**: LINE 日報的資費抓不到時記為空值，不再當成 0（中性）；計分用的日均資費也沒有時，卡片上方顯示「資金費率無資料」。分數不變（0 與空值都是 0 分）
- **test**: 新增 `tests/test_review_followups_20261226.py`

### v3.84 (2026-12-26)

2026-11-16 抓蟲清單的低嚴重度舊案 11 條。評分權重與買進條件都沒改。

- **fix(swing)**: 資金費率三家都抓不到時顯示「無資料」。舊版用亂數代替，會隨機判成「過熱」擋掉買進訊號，也會隨機判成健康；同一個亂數在日均資費也抓不到時還會進總經頁的逃頂分（最多多 20 分）。現在缺值就是缺值：不給買進訊號，其餘 5 項都通過時另外提示「只缺資金費率」。上方的「策略建議」文字卡本來就不看資費，這次沒改
- **fix(swing)**: 倉位計算機本金最小為 1（填 0 會當掉）；現價低於防守價時不再顯示「--x%」
- **fix(notify)**: 每日卡片的支撐價為 0 或 NaN 時略過那一列；舊版遇到 0 整張卡建不出來，遇到 NaN 會印出 nan
- **fix(data)**: `read_btc_15m(end_date=…)` 含結束日整天，舊版只取到 00:00 那一根；多週期回測因此多算最後一天
- **fix(dual)**: 買低的「距離」改以現價為分母，與賣高一致（行權價低 10% 就顯示 10%，舊版顯示 11.1%）
- **fix(backtest)**: 波段回測的 Sharpe 用 √365 年化（舊版 √252，數字約低 17%，排名不變）；多週期回測只有一筆未平倉時交易次數不再是 0
- **fix(walkforward)**: 圖上虧損單標籤不再是「+-5」；停損線／目標線的說明改為以進場當日收盤價起算（計算方式沒改）
- **fix(backtest)**: AHR999 沒算出來時，牛市雷達分頁顯示提示而不是當掉。均線也沒算出來時這個分頁同樣有擋，但前面的總經頁、波段頁仍會先當掉（尚未處理）
- **fix(attribution)**: 新聞時間沒有時區（`-0000`）時當作 UTC，不再讓整批新聞消失
- **test**: 新增 `tests/test_old_low_fixes_20261226.py`

### v3.83 (2026-12-26)

使用者拍板的四項。評分權重、買進條件、分批節奏都沒改。

- **fix(alert)**: 防守線同一天「跌破 → 回升到重新武裝線 → 再跌破」，第二次照樣推完整警報（舊版每曆日最多一次，要隔天才推）。沒回升到重新武裝線的來回震盪仍只算一次
- **fix(watch)**: BTC_WATCH 的 OI 分位改用與總經頁相同的 `service.market_snapshot.get_oi_stats`（90 日、U＋幣本位），逃頂分的 OI 項因此會變。快照不足、U 或幣本位 OI 任一邊抓失敗，或非 BTC 幣對，仍用近 30 日 U 本位；畫面標出實際用了幾日
- **fix(swing)**: 波段建議文字「乖離過大不宜追高」改為「離 EMA20 較遠，進場留意回檔」，不再與同頁的買進條件互相矛盾；買進條件沒有加乖離上限
- **docs(leverage)**: 註明低檔加碼第 2 批起比回測早一個訊號日推，維持現行節奏
- **test**: 新增 `tests/test_decisions_20261226.py`

### v3.82 (2026-12-26)

抓蟲清單修正。評分權重、警報門檻、進出場規則都沒改。

**推播與排程**
- **fix(notify)**: 推播逾時不再重複送。`safe_post` 預設只在「連線都沒建立」時重試；LINE 帶 `X-Line-Retry-Key`，逾時與 5xx 可安全重送，回 409 視為已送達；4xx 不重試。Telegram 沒有去重機制，逾時就不重送。**剩下的限制**：卡片送失敗會改送文字版，那是另一則訊息，卡片其實已送達時仍可能收到兩則
- **fix(notify)**: 週報「本週漲跌」改以 7 天前的收盤為基準。舊版用最近 7 筆的第一筆收盤，漏掉週一當天的漲跌
- **fix(notify)**: 現價抓不到時是空值，不再是 0；K 線抓不到時仍保留現價，只看現價的哨兵照常判斷
- **fix(collector)**: 每日自動 commit 只含 `db/`，不會把別人已 staged 的檔一起推上公開 repo

**資料新鮮度**
- **fix(data)**: 本地庫只到前天時，昨天那根日線一併重抓。舊版沿用昨天盤中存下的未收盤值
- **fix(onchain)**: `bottom_metrics` 五個指標各自記抓取時間。舊版只要一個成功就整份算新鮮，失敗的會連續多天停在舊值；失敗的改為 2 小時後再試
- **fix(onchain)**: 資費歷史超過 12 小時沒更新、或近 400 天內有缺口，就補抓並與舊值合併（舊版只有空的才抓）；SQLite 快取改用 ISO8601 解析，舊版遇到帶毫秒的結算時間會整張讀不出來
- **fix(snapshot)**: 有快照但 OI 是空的日子也會回補；同日重跑抓不到的欄位沿用當天稍早的值
- **fix(watcher)**: 台股籌碼單一來源抓不到時沿用上一輪（最多 7 天），畫面標出用的是哪天的，5 分鐘後重試

**顯示**
- **fix(risk)**: 停損、支撐、壓力依現價決定小數位數，低價股與小市值幣不再被取整；BTC 的顯示不變
- **fix(macro)**: 總經頁的逃頂資費改用日均值，與抄底段、LINE、BTC_WATCH 一致
- **fix(dual)**: 雙幣頁的機會成本改用與定價相同的 DeFiLlama 利率。舊版是 5%±0.5 的亂數
- **fix(swing)**: 「CEX 資金流向」「清算熱區」標明是模擬值，不再給吸籌／拋壓判讀；盤中價格變動時圖表會更新

**回測與研究腳本**（線上訊號不受影響）
- **fix(replay)**: 抄底分數回放改餵滿 365 天視窗與資費、F&G 歷史，和線上同一套算法；門檻統計剔除還沒滿期的事件，另列「未滿期」。`alert_threshold_calib`（基準率同步剔除未滿期）、`position_calib` 重跑的數字會變
- **fix(walkforward)**: 進階出場的時間停損與均線停損原本永遠輪不到，現在會生效（時間停損的報酬只扣出場成本，進場成本已含在進場價），進階模式的回測數字因此變差；沒有交易時頁面不再出錯。預設的簡化模式不變
- **fix(dual)**: 雙幣回測從指標齊全的第一天開始，權益曲線不再整條空值
- **fix(tw)**: `per_stock_pctile` 沒有本益比的日子不再算成「史上最便宜」；`tw_position_calib` 的視窗加長到與 watcher 相同的 10 年
- **test**: 新增 `tests/test_yoryoku_20261226_fixes.py`（38 項，全離線），逐檔退回舊碼都會轉紅

### v3.81 (2026-12-25)

- **fix(season)**: 春季（減半後 12 個月內）的熊底錨改成「上一輪與本輪高點取大」，處理 v3.80 留下的限制。舊版看現價有沒有比本輪高點低 5%，價格在門檻附近時錨會在兩輪高點之間來回翻：以日收盤逐日回放（不使用當時還不知道的本輪 ATH），2020-21 春季有 37 天單日變動逾 5%（最大 +233%），2024-25 春季 15 天；新版 11 天、1 天，都是價格真的創新高，沒有任何一天下降。`forecast_price` 的春季熊底格同步。只影響 v2、只影響春季，現在的數字不變。盤中創新高時，錨的說明文字改寫現價，不再印舊高點。**剩下的限制**：滿 12 個月時本輪高點若仍低於上一輪，春轉夏那天錨會一次換成較低的本輪高點（前兩輪沒發生）

### v3.80 (2026-12-25)

- **fix(tw)**: 台股抄底雷達撤下。2026-08-26 重驗四維全無訊號（總分 AUC 0.486），但 watcher 仍把總分餵進合成行動，過門檻會出「回踩加倉」。watcher、`stock_profile`、`docs/cow-charts.html` 都不再顯示，合成行動改只看趨勢×逃頂；`stock_profile --json` 的 `radar.low` 固定為 `null`、另附 `low_note`。`core/relative_low_tw.py` 只留給回測腳本
- **fix(season)**: `project_bear_bottom` 的 ATH 錨改跟 `SEASON_ENGINE` 走。舊版在現價離本輪高點 5% 以內時退回上一輪 ATH，熊底估計會突然掉一截（例：2025Q4 為 $19,364，應為 $33,035）。離高點遠時數字不變；`"v1"` 回滾行為不變。春季（減半後 12 個月內）見 v3.81
- **fix(funding)**: 新增進版控的 `db/funding_rate_recent.csv`（近 950 日），由本機 collector 每日更新。雲端打 fapi 回 451，日均資費一直取不到、只能用即時單筆。當天還沒結滿三筆時用近三筆均值（只拿 00:00 單筆會讓抄底分偏高）；collector 漏跑當天就退回即時值，不拿舊值頂替
- **fix(dual)**: 雙幣顧問的行權價、距離、APY 改用畫面上的即時價（舊版用日線最後收盤）；圖表快取改隨現價更新，圖與表格數字一致。回測不受影響
- **docs**: 更正逃頂／抄底分級門檻「只影響分級文案」的註解：推播與合成行動都用同一組門檻。門檻未改

### v3.79 (2026-12-25)

- **fix(etf)**: 最新一個交易日還有基金沒公布（Farside 顯示「-」）就先不採用，並清掉快取裡的半成品；資料過舊警示由 >4 天改 >5 天。舊版每天 09:00 會把沒出齊的總額當定案推上雲端（12-21：+9.7，定案 −216.6）。代價：雲端的 ETF 流向固定停在前一個出齊的交易日
- **fix(macro)**: FRED 抓不到時總經旗標改當「不知道」，不再把缺值當成「新增就業 0」而讓抄底分數固定多 3 分；雷達的總經欄標示缺哪幾項。旗標判斷抽成 `service/macro_events.build_macro_flags`，dashboard 與 LINE 日報共用
- **fix(floors)**: PREREG 保險絲②缺錨時，先確認缺的錨不管是多少都不會改變結論才判定，否則顯示「無法判定 → 視同亮：防守一律不注資」（日報橘字、防守卡紅字）；文案印有效錨數（n/5）與缺項。30% 門檻與群組讀法不變

### v3.78 (2026-12-23)
**圖表版 `docs/cow-charts.html`：滑到哪天整頁就顯示那天，並修正缺資料被當 0 分、漲跌顏色相反。**

- **feat(docs)**: 主圖滑到某一天，摘要卡、維度明細、週／月位置、雷達同步改成那天收盤後的狀態（只用到那天為止的 K 棒，不看未來）；點一下固定、←／→ 換天、Esc 或「回到最新」還原。分數與主圖上的逃頂／抄底線同一個來源（`panelsAt`）。
- **fix(docs)**: 台股盤後法人先公布、融資與估值較晚，舊版只要當天有法人就採用，融資與估值變「無資料」記 0 分。改為三種都公布的最近一天整組採用（最多退 7 天，規則同 `service/tw_chip.py::get_chip_bundle`），並標出用的是哪天；主圖分數線的最新一天同步改用此規則。實例 2408（2026-12-23 盤後）：逃頂 2→4、抄底 20→25。
- **fix(docs)**: 沒有資料的維度顯示「—」並標出缺多少分，雷達標「缺」；總分算法不變（缺的維度仍不加分），門檻與權重未動。
- **fix(docs)**: 前一檔還在載入就按另一檔時，較晚回來的前一檔不再蓋掉畫面（成功與失敗都只認最後一次查詢）。
- **fix(docs)**: 漲跌色統一為紅漲綠跌（K 線、成交量、趨勢分原本相反），集中在 `--up`／`--down` 兩個變數。
- **驗證**：新舊兩版對同一份資料逐日對拍——2408 共 535 天只有籌碼未到齊的最新一天不同、BTCUSDT 560 天全同；QQQ 以事先下載的資料測互動（瀏覽器直抓仍失敗）。Python 程式未改，未跑測試。

### v3.77 (2026-12-13)
**新增單檔 HTML 圖表版 `docs/cow-charts.html`：瀏覽器雙擊即開，台股／加密／美股共用一頁。**（commit `1f33446`～`0c77c66`）

- **feat(docs)**: 純前端單檔（約 1,290 行），canvas 自繪、不依賴 CDN；資料由瀏覽器直抓公開 API——台股 FinMind（日線約 3 年＋法人／融資融券／PE·PB 約 2 年）、加密 OKX（日線最多 1,500 根、資金費率、OI）＋alternative.me 恐懼貪婪、美股 Yahoo chart（無 CORS 標頭，依序試直連與 allorigins／corsproxy.io／codetabs 三個公開代理）。抓不到的圖留空並寫出原因，不編造。
- **feat(docs)**: 主圖把 K 線相關序列疊在同一張圖（不分子圖）：左軸價格，逃頂／抄底分 0–100 與其他序列各自正規化後共用右軸；11 個圖層勾選開關（依市場停用不適用的層）＋1M／3M／6M／1Y／全部快選與自訂起訖日。另有週／月位置區間卡與逃頂／抄底多維雷達卡；歷史逃頂／抄底分逐日重算最近 560 根。
- **評分口徑**：台股逃頂七維／抄底四維、加密逃頂五維／抄底六維、趨勢方向四維，門檻與權重於 2026-12-13 逐項對照 `core/relative_high.py`、`relative_low.py`、`relative_high_tw.py`、`relative_low_tw.py`、`relative_universal.py`、`divergence.py` 一致。**與 Python 版的已知差異**（①～③都讓 HTML 版偏低；唯一反向是 Python 有 OI 分位時的 OI×Funding 假頂折減，HTML 版沒有 OI 分位所以不折）：①瀏覽器抓不到的維度記 0 分——台股 TDCC 集保、加密 ETF／SOPR／MVRV-Z／BTC.D／總經／OI 分位；②**抄底側的資費、RSI、恐懼貪婪只用絕對階梯**（2026-12-30 更正：資費不算差異，Python 的資費分位 2026-08-25 起已不計分），Python 是「絕對階梯 ∪ PiT 滾動分位」取大（2026-08-25 重訂），所以本恐慌環境下 HTML 版抄底分會低於 Python；③OKX 資金費率歷史只回約 3 個月（實測 97 天），更早日期的歷史逃頂／抄底分不含資費子項。
- **驗證**（2026-12-13，公司網路、無頭 Chrome 實跑）：2408（764 根）、BTCUSDT（1,500 根）正常出圖與評分，主圖、位置卡、雷達卡皆有內容；QQQ 直連與三個代理全部 `Failed to fetch`，頁面照設計留空並列出四個失敗原因。Python 程式未改，測試不受影響。

### v3.76 (2026-12-03)
**排程改由 cron-job.org 準時觸發：GitHub schedule 延遲 6～8 小時、price_alert 12-02 整天 0 次。**

- **ci(schedule)**: `daily_line_notify.yml` 移除 GitHub `schedule`（三行 cron），只留 `workflow_dispatch`，由 cron-job.org 單一工作每 6 小時呼叫（crontab `0 */6 * * *`＝台北 00:00／06:00／12:00／18:00；使用者 12-03 拍板：三支工作太麻煩，舊時段 09:23／13:39／18:27 取消）。依據：近 30 天三場實際觸發落在台北 15～17、20～23、00～04 時（每場晚 6～8 小時）；`price_alert` 每日觸發 10 月 4～7 次→12-01 1 次→12-02 0 次（約 40 小時停擺，12-03 workflow disable→enable 並改 cron-job.org 每小時第 47 分 dispatch，GitHub cron 第 17 分保留備援）。程式未改：週報閘門對 dispatch（`CRON_SCHEDULE` 空）本就以「週日且台北 ≥17 點」放行。
- **ops**: 本機夜間健檢改依時段檢查 `daily_line_notify`（最近一個過 40 分寬限的場次之後要有 run）、加查 workflow 是否被停用；`price_alert` 門檻 3 小時。方案與回退：vault `Github/Cow/歷程/20261203plan_price_alert外部觸發.md`。

### v3.75 (2026-12-02)
**watcher 異族審查 12 項修正：籌碼空殼不再覆寫、首抓網路錯誤可重試、告警狀態兩階段提交。**（審查 No.1～No.11、No.13；No.12 屬策略口徑未改）

- **fix(watcher)**: ①`get_chip_bundle` 斷線回四源全 None 空殼（不拋例外）改視為失敗：不覆寫上一輪籌碼、標註失敗，首輪空殼走通用軸，失敗後每 5 分鐘短週期重試籌碼（不等每小時日線刷新）（舊版估值等維度被當 0 分，操作建議可由「分批止盈」翻成「順勢持有」）；②首抓 `RuntimeError` 依 `__cause__` 分流，網路／429／5xx 走暫時性重試，只有無資料／404 判代號無效；③告警武裝狀態改在橫幅／日誌／響鈴完成後才提交，背景單一標的任何例外只略過該檔；④計畫 key 以 `classify_symbol` 正規化比對（`2330.TW`＝`2330`）；⑤日線快取「取得時刻」與「下次重試」分欄，回傳不足 50 根也標註並退避 5 分鐘；⑥新股不足 50 根直接回選單（先擋根數再算指標——實測 20 根送指標會拋例外），重試等待忽略 e 鍵；⑦52 週位置與 ATR 風控列改吃即時價；⑧海外股 forming 用交易所當地日期判（澳／紐開盤在 UTC 前一天），時段抓不到時每輪重抓、每小時刷新；⑨即時量依報價日期標「今日／MM-DD」、快取跨日或逾 10 分作廢、0 量不再拿昨量充數、量能母體起算日改用實際母體首筆、指數／期貨不寫「股」；⑩檔頭 docstring 與台股進場文案更新。
- **fix(core)**: `watch_plan.load_plans` 頂層非物件（陣列／null）回錯誤訊息不拋例外；`relative_high_tw.vol_snapshot` 多回 `pop_start`（純新增 key，既有呼叫端不受影響）。
- **fix(service)**: `ohlc_universal.classify_symbol` 幣對 base 必須非空：單獨 `USD` 走美股分支，單獨 `USDT`／`-USD` 拋 `ValueError`；`fetch_ohlc` 多候選（`.TW`→`.TWO`）時暫時性錯誤優先於 404 保留為 `__cause__`（上市逾時＋上櫃 404 不再被判代號無效；訊息與回傳口徑不變）。
- **fix(scripts)**: `stock_profile.profile` 攔 `classify_symbol` 的 ValueError（空字串、單獨 `USDT`），改 `SystemExit` 一行錯誤、exit 1，不吐 traceback。
- **test**: 新增 `tests/test_watcher_review_fixes.py`（57 項，不連網）；`test_stock_profile.py` 新增 2 項（對修改前 2 紅）；`test_watcher_stability.py` 6 項隨新行為調整（1 項改名）。全套 **827 passed**（另 1 項需連網的 `test_market_data::test_fetch_binance_daily_recent` 在斷網環境失敗，HEAD 版同樣失敗）；負向驗證：拿掉空殼判定 3 紅；拿掉籌碼短週期重試、`fetch_ohlc` 錯誤優先序各 1 紅；新測試檔對 HEAD 版程式 34 紅。

### v3.74 (2026-11-20)
**哨兵中優先缺口補齊：情境互斥、D3 誤報重置、日線新鮮度、UTC 天數、workflow 併發與崩潰上傳、強平不變量。**（余力 D 紅隊 D1 No.6、D2 No.3／4／6／7／9、D4 No.7）

- **fix(sentinel)**: ①D3 已確認（情境二）→ 升槓桿只顯示不推批次；②D3 確認時記 `d3_confirmed_low`，之後收完日線收盤跌破它即推「[D3 誤報重置]」並清旗標（SOP F-6；舊版旗標永不清）；③升槓桿與 D3 補「收完日線落後 >1 天」新鮮度檢查（原本只有已停用的套保有）；④距 ATH／距低點天數改用 UTC（本機台北跑會多一天）；⑤D3 推播停損措辭補「且無法解釋」與 SOP 一致。
- **ci**: 兩支 workflow 加 `concurrency`（同組排隊不平行，避免手動 dispatch 撞排程雙推）；上傳步驟改 `always() && STATE_RESTORE_FAILED != '1'`——腳本中途崩潰時已存檔的旗標照樣上傳，還原失敗那場仍不上傳。
- **guard**: `test_defense_ladder.py`／`defense_config_check.py` 加不變量 `LIQ_BASE < 第 1 階 ≤ 警報價` 且警報 ≥ LIQ_BASE×1.2（新批次強平更高時提醒改階梯）。
- **test**: `test_sentinel_closed_and_chain.py` +8；全套 **748 passed**；負向驗證：拿掉互斥 1 紅、拿掉誤報重置 1 紅、拿掉新鮮度檢查 2 紅。防守設定指紋不變（不需重傳 secret）。

### v3.73 (2026-11-20)
**哨兵判定改吃收完日線；狀態鏈守門補齊升槓桿與「還原失敗」。**（余力 D 紅隊 D1 No.1／No.2、D2 No.1／No.2）

- **fix(sentinel)**: 新增 `core.sentinel_board.closed_daily_last(df, col)`（UTC 日切、排除當日未收 K 棒，口徑同 `closed_daily_rsi`）。升槓桿閘門的 AHR999 改吃收完日線（舊版 `iloc[-1]` 可能是 `fetch_market_data` 縫上的今日盤中 K 棒，一天三場都吃盤中值）；D3 熊底確認 c1／c3 改吃收完日線收盤（PREREG 定義「收盤」；舊版用 Coinbase 即時現價，插針即一次性推「熊底確認」且旗標不撤）。盤中值改存 `ahr999_intraday`／`ahr999_at_price` 只供顯示；`sop_status.py`、`BTC_WATCH.py` 同步。2026-11-12 起收完日線 AHR999 皆 <0.40，改動對現行開窗無即時影響。
- **fix(state-chain)**: 升槓桿哨兵推送前接 `_state_chain_broken`（舊版只有 D3／套保接，套保停用後無任何哨兵檢查 artifact 年齡）。workflow 區分「查無 artifact（合法空 state）」與「查清單失敗／artifact 存在但下載失敗」：後者設 `STATE_RESTORE_FAILED=1` → Python 視為斷鏈（擋只推一次的指示並告警「空狀態」）、**跳過 Upload**（空 state 不得蓋掉好的 artifact）、上傳步驟後判 job 失敗。`price_alert.yml` 同步（防守本場仍以空 state 照跑：寧可重推首響也不漏推）。
- **test**: 新增 `tests/test_sentinel_closed_and_chain.py`（8 項：排除今日列、缺值、D3 插針不確認／收盤確認才推／缺收盤告警、舊 state 擋升槓桿、還原失敗擋升槓桿、第一次跑照常開窗）。全套 **739 passed**；負向驗證：D3 改回現價 2 紅、拿掉升槓桿守門 2 紅、拿掉還原失敗判斷 1 紅。workflow 抽出腳本 `bash -n` 通過，失敗檢查步驟三情境結束碼 0／1／1。

### v3.72 (2026-11-20)
**三個回測／歷史計算的 look-ahead 與口徑錯修正。**（余力 B 抓蟲 B2 No.1、B4 No.1／No.2、B5 No.14）

- **fix(bear_bottom)**: 月線 RSI 改逐日 point-in-time（`_monthly_rsi_pit`：已收完各月收盤＋當月截至當日收盤）。舊版 `resample('MS').last()` 讓歷史每天吃到月底收盤；不改用 `'ME'`（會讓即時推播退化成上個月 RSI，實測 43.55→50.31）。即時最後一列不變（新舊皆 43.553）；本機 BTC 3,382 天中熊底歷史分數 603 天不同（平均差 0.49、最大 10，集中 2017～2019，含開頭 13 個月改 NaN）；**逃頂／抄底回放分數 3,133 天差異 0 天，逃頂門檻 51/49/45 不需重校**。
- **fix(swing)**: 多週期回測停損改「收盤跌破 → 次根開盤成交」（舊版本根收盤判定、本根開盤成交）；兩個引擎 MDD 改用逐根／逐日市值曲線（舊版只取賣出後餘額，持倉中浮虧全漏）。
- **fix(tw_universal_backtest)**: `_vp_scores` 報酬改用收盤價 groupby（舊版拿成交量 groupby 當收盤，ret_now≈−1 恆成立）。重跑 out-of-sample ≥2024：**逃頂量價 AUC 0.566→0.509**（近雜訊）、抄底量價 0.500（不變）。依腳本判讀規則（0.48–0.55 標弱維給低權），`relative_high_tw` 量價改標**弱維、權重 8 不動**（`WEAK_DIMS_HIGH_TW` 僅標示用，不影響分數）；抄底量價維持移除。
- **test**: `test_bear_bottom.py` +7（截斷不變性、同月後日收盤不影響前日、最後一列＝舊值、月底＝標準月線 RSI、缺值、資料不足、序列涵蓋計分區）；新增 `tests/strategy/test_swing_backtest_realism.py`（2）、`tests/test_tw_universal_vp_parity.py`（生產函式逐列對拍＋6 個門檻邊界手算）。全套 **731 passed**；負向驗證：三處各換回舊版皆轉紅。三處皆經 finance-calc-reviewer 審查（通過／有保留通過，保留項已補）。

### v3.71 (2026-11-20)
**防守警報推送失敗不再「解除武裝」；price_alert 狀態還原改走 artifacts API。**（余力 B 抓蟲 B5 No.1、No.3）

- **fix(price_alert)**: 舊版丟掉 facade 回傳值——首響 LINE 失敗仍 `armed_defense=False`，全量防守訊息永久遺失且 exit 0；決策窗提醒／窗關閉失敗也照樣前進。改為首響以 `result['line']` 判定（只有 Telegram 送到也算失敗、維持武裝下一小時重送），提醒／窗關閉失敗不前進；階梯到價、PREREG 保險絲原本就會重試，改為一併記入失敗清單。推送失敗寫 `line_send_failures.txt`（僅 Actions）。
- **ci(price_alert.yml)**: 還原 state 由 `gh run list --status success --limit 1` 改查 artifacts API 依 `created_at` 取最新（同 daily；該 API 曾回 10 天前的 run，且推送失敗的 run 現在會被判失敗，只認成功 run 會讓狀態倒退）；新增 `Fail if any LINE push failed` 排在 `Upload alert state` 之後。
- **test**: `test_defense_channel.py` +4（首響失敗維持武裝並重送、提醒／窗關閉失敗不前進、標記檔僅 Actions、全成功不留標記）；fixture 的假首響改回 `{"line": True}`。全套 **715 passed**；負向驗證：只拿掉 3 處回傳值判斷 → 3 項紅。

### v3.70 (2026-11-20)
**LINE 推送失敗不再被記成「已推」。**（余力 B 抓蟲 B5 No.5）

- **fix(notify)**: 底層 `_send_line_message` 失敗只回 False、不拋例外，`send_line_message` 又丟掉回傳值 → 本檔所有「發送失敗不前進 state」的 `try/except` 都是死碼，LINE token 過期或額度用完那場，升槓桿第 N 批、D3 成立、網格緩衝、資料缺值等「只推一次」旗標照樣寫成已推。改為 `send_line_message` 最終失敗拋 `LineSendError`，既有守門因此生效；逃頂警報改走同一出口；每日主卡片失敗只印錯、不中斷後續哨兵。
- **ci**: 推送失敗寫 `line_send_failures.txt`（僅 GitHub Actions），workflow 新增 `Fail if any LINE push failed` 排在 `Upload escape alert state` 之後；週報 Flex 被拒但文字版送達不算失敗。
- **test**: 新增 `tests/test_line_send_failure.py`（11 項：出口拋例外、資料缺值／升槓桿第 1 批／逃頂去重／行動翻轉在失敗時不前進且恢復後重送、標記檔三情境、週報退回文字）。全套 **711 passed**；負向驗證：換回舊版 7 項全紅、單拿掉週報清除 1 項紅。

### v3.69 (2026-11-20)
**哨兵純文字推播全面改 LINE Flex 卡片（失敗自動退回純文字）。**

- **feat(notify)**: `builders.build_text_card_flex()`——行陣列文案轉 Flex：第一行當表頭（依標題前綴判種類上色：防守紅／保險絲深褐／升槓桿藍／D3 紫／網格琥珀／套保綠／系統灰），空行與 `━` 轉分隔線，縮排行＝次要說明，`※`／`（` 開頭＝附註，`**粗體**` 轉 span；單行訊息改由種類名當表頭；body／footer 明確白底；altText＝原標題。
- **接線**：`daily_line_notify.send_line_message` 遇純文字 payload 先送卡片，建構或推送失敗再送原文字；`facade._send_defense_text`（三連響第 2、3 響、決策窗提醒／關閉、階梯到價、PREREG 保險絲）同樣處理；`defense_config_check.py --push` 指紋也改卡片。Telegram 維持純文字；workflow 的「執行失敗」curl 告警刻意維持純文字（Python 掛掉時的最後一道，手組 Flex JSON 被拒會連告警都丟）。
- **test**: 新增 `tests/test_text_card_flex.py`（22 項：16 種標題判色、內容不遺失、粗體、單行、空字串、Flex 失敗退回文字）；`test_alert_logic.py`／`test_defense_flex.py` 改讀卡片文字。全套 **700 passed**；`flex-preview` 6 種代表卡結構驗證全過。

### v3.68 (2026-11-20)
**哨兵落差補齊：網格下限下移、PREREG 事前保險絲、D3 下限對齊規則一、G3 殘留顯示移除。**

- **feat(sentinel)**: `maybe_send_grid_floor_shift_alert`：本波低點創新低且「往下抓整數」的參考下限跨過關卡時推一次（同一關卡內不重推；首次只記錄；推播失敗不前進 state）。提醒下一批／D3 網格下限參考改值、既有網格已在區間下方、D3 低點與距低天數重算。
- **feat(price_alert)**: PREREG 事前保險絲——跌破 `config.PREREG_PESSIMISTIC_FLOOR`（2026-07-06 凍結的悲觀外插）推一次「決策卡一律走不防守」，重新武裝時清除。決策卡（secret）同步補一行保險絲兩條件。
- **fix**: D3 推播的網格下限由「前波新低本身」改為與規則一一致的參考值（往下抓整數，實際由使用者自訂）；批次推播用語同步改為「參考」。關窗推播補「D3 先到 → 剩餘 B 併入 F-2 網格」。
- **chore**: `sop_status.py` 不再列套保 G3 批次判定（SOP 10-05 停用、11-13 全平），只留 RSI 兩源對拍。`tests/test_defense_ladder.py` 不再寫死 3 階（馬丁平倉後階梯會變短）。
- **test**: +4（下限下移／失敗重試／保險絲每事件一次／保險絲文案）。全套 **678 passed**；負向驗證：停用兩個新哨兵判斷後 2 項失敗。

### v3.67 (2026-11-20)
**哨兵對齊情境一建倉：防守階梯逐階到價推播、批次推播補「這批怎麼開」。**

- **feat(price_alert)**: 防守事件期間（首響後、尚未重新武裝）價格下探到 `DEFENSE_LADDER` 新一階，另推一則該階動作短訊息（`facade.build_defense_tier_alert`／`notify_defense_tier`）。首響當下已觸及的階算已通知；每階每事件只推一次；與 24h 決策窗獨立（窗關閉後到新一階仍推）；推播失敗不記已通知、下次重試；重新武裝時清空 `defense_tiers_notified`。舊版只在首響列「已觸及 n/3 階」，之後下探不再推。
- **feat(sentinel)**: 升槓桿開窗／第 N 批推播新增 `core.leverage_window.batch_plan_lines()`：這批金額除數（剩餘批數，B 由使用者自填）、規則一網格下限（本波低點向下取整到 `config.GRID_FLOOR_ROUND_USD` 關卡）與上限、馬丁平倉後要拿掉防守階並同步 secret、開單後比對強平價。舊版第 2 批起只寫「配置同前」。
- **test**: `test_defense_channel.py` +3（階梯生命週期／推播失敗重試／文案）、`test_leverage_window.py` +2（規則一取整／批次行）。全套 **674 passed**；負向驗證：拿掉階梯呼叫與取整後 4 項失敗。
- **ops**: `DEFENSE_CONFIG_JSON` secret 依 `config_private.py` 重新上傳（前次 2026-09-22，未跟上 11-13 改版）。

### v3.66 (2026-11-19)
**升槓桿分批計數一次性人工校正：使用者自主提前投入一批後，哨兵批號與實際對齊。**

- **feat(sentinel)**: `core/leverage_window.py` 新增 `apply_manual_adjustments()`，`config.LEVERAGE_MANUAL_ADJUSTMENTS` 定義校正（已投批數 +1、訊號日 +1 個批次間隔）。只加批數不加訊號日，下一批會延後整整一個間隔；兩個一起加，下一批留在原本的到期日、批號 +1。
- **守門**：窗口開啟日與已投批數都等於預期才套用，否則略過並印出 `X ... 略過`；套過的 id 記在 state 的 `lev_manual_adjust_applied`，不會重複。`maybe_send_leverage_window_alert` 在讀 `prev_sent` 之前套用，本場文案即為校正後數字。
- **test**: `tests/test_leverage_window.py` 新增 4 項（到期日不變且批號 +1／只套一次／狀態不符略過／正式設定欄位齊全）。全套 **669 passed**；負向驗證：只加批數不加訊號日 2 項失敗、停用校正 3 項失敗。
- **docs**: CLAUDE.md、README、程式註解與推播文字中的 vault 路徑改為分類號子資料夾（`Literature Note/01 Crypto/…`、`04 程式技術/…`）。

### v3.65 (2026-11-18)
**升槓桿開窗推播文字對齊 vault SOP（規則以 SOP 為準）。**

- **fix(notify)**: 強平價比對句由「差 > 1% 立即停止」改為「差 > 1% 且無法解釋即停止」，與 SOP 步驟 5 及〈中止條件〉No.2 同一條（網格實際強平結構性低於開單價 × 0.667，用逐格模型算得出即屬可解釋）。
- **fix(notify)**: 刪除「資金費 30 日均 < 0 可提前投下一批」——SOP 步驟 4 只有每 14 訊號日投 1/6，此條在研究卡僅 C 級（排進節奏只改善 0.4pp、n=1），推播不得給出 SOP 外的動作。

### v3.64 (2026-11-13)
**現價取不到時不再悄悄用舊價；D3 推播例外註記補上「馬丁延後」分支。**

- **fix(notify)**: `get_decision_data` 現價改為 Coinbase → 幣安現價 → K 棒收盤三段備援，`summary["price_source"]` 記錄來源（coinbase／binance／stale_close）；退到 K 棒收盤時印出「可能是舊價」警示。
  起因：本機 Coinbase 失敗時曾直接用殘留的日線收盤，AHR999 被讀成高於門檻、開窗複核差點誤判（實際已低於門檻）。Actions（美國 IP）幣安會 451，但雲端 Coinbase 正常，幣安這段主要服務本機查詢。
- **feat(ops)**: `summary` 新增 `df_close` 與 `ahr999_at_price`（AHR999 × (現價/K 棒收盤)²，只供顯示與本機複核，**不改哨兵判定**）；`scripts/sop_status.py` 顯示現價來源，K 棒收盤與現價差 >0.5% 時加印以現價換算的 AHR999。
- **docs(notify)**: D3 推播「情境一開過窗後才遇 D3」註記拆成兩支：馬丁已平倉＝無緩衝、不回填；馬丁依 SOP 延後還沒平＝照 F-2 當緩衝、照常回填（vault `1a BTC部位SOP` 2026-11-13 拍板）。
- **驗證**：以 monkeypatch 模擬「只有 Coinbase 失敗」與「兩者都失敗」兩條路徑，來源標記與換算值皆正確（臨時腳本，未進版控；備援路徑尚無自動測試）。全套 **665 passed**。

### v3.63 (2026-11-13)
**防守警報首響改為 LINE Flex；設定回到「有槓桿部位要防守」。**

- **feat(notify)**: 新增 `service/notification/builders.build_defense_flex`——紅色標題、現價、逐階卡片（🔴 已觸發／⚪ 未觸發、注資量、注資後強平估算、附註）、決策卡、重算警語。
  數字全由 `DEFENSE_LADDER`／`ALERT_PRICE_LOW`／`DEFENSE_DECISION_CARD` 動態組裝，函式內延遲載入防守設定（日常推播 import 本模組不會因缺 secret 而 fail-loud）。
- **feat(notify)**: `facade.notify_defense_line` 首響改送 Flex；Flex 建構失敗或 LINE 拒收（例如 400）→ **退回純文字再送一次**（防守警報寧可醜也不可丟失）。三連響短訊息、Telegram 維持純文字；回傳多一個 `format` 欄（flex／text）。
- **背景**：情境一開窗後已有新的槓桿部位，防守設定（`config_private.py`／secret `DEFENSE_CONFIG_JSON`）同步改版；真實數字只在私有來源與 vault，本檔不列。
- **test**: 新增 `tests/test_defense_flex.py`（5 項：逐階數字齊全、標記隨現價、版面安全〔altText ≤400、無空字串 text、payload <40KB〕、Flex 被拒退回文字、首響為 Flex）。負向對照：停用退回機制後對應測試轉紅。全套 **665 passed**。

### v3.62 (2026-11-12)
**D3 熊底確認推播加一段例外註記：情境一開過窗、B 沒投完之後才遇到 D3。**

- **docs(notify)**: `maybe_send_bear_bottom_confirm_alert` 推播文末加註：此時保證金改為「剩餘未投的 B」（屯幣寶已在開窗時關閉、已投批次照跑）；
  馬丁已在開窗當天平倉 → 沒有緩衝，推播第 3 點不適用、不用回填 `D3_GRID_LIQ_PRICE`。
- **依據**：vault `1a BTC部位SOP`（2026-11-12 拍板）；回測 `Work\BTC幣本位網格去留評估\scripts\Z1_leftover_after_close.py`——剩餘後才遇 D3 的 2 個獨立樣本，併入一年後幣數 +25%／+34%、續等 +1%／+7%，0 強平（樣本極少，C 級）。
- **只改文案、不改判定**：D3 判定、旗標、只推一次的邏輯都沒動。全套 **660 passed**（文案本身無測試覆蓋）。

### v3.61 (2026-11-06)
**watcher 台股面板加一列「大盤融資維持率」**（僅顯示、不計分）。

- **feat(service)**: `tw_chip.get_market_margin_ratio`／`compute_market_margin_ratio`——上市全部證券（含 ETF）融資擔保品市值 ÷ 融資金額。
  分子分母同範圍：融資金額含 ETF 融資，初版只算股票被 finance-calc-reviewer 抓到（11-04：只算股票 155.45%、全部 164.66%）。
  近一年百分位：種子檔 `db/tw_margin_ratio_seed.csv`（TWSE 官方逐日 MI_MARGN ALL × MI_INDEX 重建，2,632 天 0 失敗）＋本機追加檔。
- **feat(watcher)**: `_mmr_line` 顯示「大盤融資維持率 X%（前值 Y%（MM-DD）｜近一年百分位 Z）」；抓不到沿用上一輪，例外與個股籌碼分開吸收。
  標「前值＋日期」不寫「前日」：本機檔漏記幾天時，前一筆可能是好幾天前。同一交易日只算一次（`_mmr_cache`，失敗不快取），每小時籌碼刷新不重抓兩個大檔。
- **不計分的理由**：tw_stock_climber in-sample 測試（df88d4604292，302 筆）三個預先寫死的主比較皆樣本不足，CONSTITUTION 第 11 條不得加權（vault `Github\tw_stock_climber\歷程\20261106findings_融資維持率對冠軍選股.md`）。
- **限制**：停牌／無收盤價證券往低偏（最大 −2.7pp）；口徑與財經M平方、證交所「整戶擔保維持率」不同，數字不可互比。
- **test**: `test_tw_chip_margin_ratio`（7 項，含「漏算 ETF 會紅」與「拿掉同日快取會紅」兩個負向對照、融資／融券同名欄取第一個）、`test_watcher_mmr_line`（3 項）。全套 **660 passed**。

### v3.60 (2026-10-07)
**watcher 海外股改用交易所自己的時段判盤中**（補 v3.59 的已知限制）。

修正前 `XNAS.L` 一律套美股 09:30–16:00 美東時段：倫敦 08:00–14:30 開盤中被判「已收盤」，
16:30 收盤後到美股收盤反而判成盤中。今日棒的進行式判定錯了，量能分位就會拿半天的量去比整日量。

- **feat(service)**: `ohlc_universal.trading_session(meta)`——不寫死各交易所時間表，直接讀
  Yahoo meta 的 `exchangeTimezoneName`＋`currentTradingPeriod.regular` 起訖 epoch，轉成當地鐘點；
  欄位缺漏回 `None`。`is_daily_bar_forming`／`live_quote_freshness` 新增 `session=` 參數，
  不給時行為與舊版完全相同。盤中但報價延遲時，如實標「盤中（資料延遲 N分）」，不落到「已收盤」。
- **fix(watcher)**: `UniversalMonitor` 對 `intl_stock` 在初始化時抓一次 meta 取時段，
  傳給上述兩個判斷；取不到就退回美股時段。
- **限制**：港股、東證的午休不拆段；週末一律視為休市（週日開市的交易所不適用）。
  與台股、美股時段判斷同屬顯示分流，不含假日行事曆。
- **test**: `test_ohlc_universal` 新增 9 項（LSE meta 解析、缺欄位三例、倫敦早盤／收盤後／週末、
  延遲報價與非時段報價的標示）。全套 **636 passed**。實測倫敦 17:22（美股盤中）：
  `XNAS.L` 判已收盤、`0700.HK` 取得 09:30–16:10 時段、`VST` 仍為盤中即時。

### v3.59 (2026-10-07)
**海外交易所代號（`.L`／`.HK`／`.T`…）可以評價了**：`stock_profile.py XNAS.L` 原本直接
`RuntimeError: 無資料：XNAS-L`。

`classify_symbol` 為了 class share（`BRK.B`→`BRK-B`）把「非 `.TW` 的 `.`」一律轉成 `-`，
`XNAS.L` 因此變成 `XNAS-L`，Yahoo 回 404。

- **fix(service)**: `ohlc_universal.classify_symbol` 新增海外交易所後綴白名單 `_INTL_SUFFIXES`，
  命中即 `kind="intl_stock"`、代號原樣送 Yahoo，排在 class share 轉換之前。用白名單而非後綴長度，
  是因為 `.L`／`.T`／`.V`／`.F` 跟 class share 一樣是單字元。`KIND_LABEL` 加「海外股」。
  順手補 `.TWO`：已帶上櫃後綴的代號原本會被轉成 `6509-TWO`。
- **fix(scripts)**: `stock_profile`
  - 市場標籤改讀 `KIND_LABEL`，不再非台即美。
  - `short_term_traits` 新增 `currency` 參數，成交額單位跟 Yahoo meta 幣別走。
  - 流動性分級只有 TWD／USD 兩組門檻：LSE 的 GBp（便士）套美元門檻會差 100 倍，所以其他幣別
    回 `None`，render 標「未分級」。
  - `_fmt_money` 對非 USD 幣別不再冒用 `$`。
  - 雷達說明由「美股無免費籌碼源」改為「非台股」。
- **已知限制（未改）**：watcher 對 `intl_stock` 走美股分支，交易時段判定（`is_daily_bar_forming`／
  `live_quote_freshness`）仍套美股時段。
- **test**: `test_ohlc_universal` 參數化矩陣加 4 例（`XNAS.L`／`0700.HK`／`7203.T`／`6509.TWO`），
  `test_stock_profile` 加 GBp 不分級 1 例。全套 **627 passed**。
  實跑 `stock_profile.py`：`XNAS.L`（LSE USD，中等）、`VOD.L`（LSE GBp，未分級）、`BRK.B`（美股，
  仍轉 `BRK-B`）、`2330`（台股不變）。

### v3.58 (2026-09-21)
**BTC 儀表板「LINE 哨兵」那行移除「套保」欄**（使用者指示，只刪顯示不動哨兵）。

本輪三批已建滿 3/3（09-08／09-11／09-16）、G3 前提已過期（近 20 日 RSI 峰值 72.99 < 75），
而 `hedge_batch_*` 旗標全 repo 沒有重設路徑，這一欄永遠停在 `套保 3/3G3✕`。

- **refactor(ui)**: `core/sentinel_board.sentinel_compact()` 移除 `rsi14`／`rsi_peak` 兩個參數與
  「套保」欄渲染；`BTC_WATCH._sentinel_board_rows()` 一併拿掉為了餵這欄才做的 `closed_daily_rsi()`
  呼叫，不留死碼。該行由四欄變三欄：`逃頂 25/45✕  窗口 ✕  D3 ✕(+39%/83天)`，顯示寬 62 → 52。
- **不受影響**：LINE 套保建倉哨兵 `maybe_send_hedge_batch_alert` 仍每日照跑；完整版
  `sentinel_rows()` 的「5 套保建倉」列保留；`HEDGE_BATCHES`／`HEDGE_G3_PEAK`／`HEDGE_G3_WINDOW`
  三個常數仍是單一來源。**要復原就把那一欄照舊寫回來**（理由寫在 `sentinel_compact` docstring）。
- **test**: `tests/core/test_sentinel_board.py` 三處 `sentinel_compact` 呼叫移除已刪參數。
  全套 **620 passed**。
- **docs**: 本檔「架構」段 `closed_daily_rsi` 呼叫端由「`daily_line_notify` 與 `BTC_WATCH`」
  更正為「`daily_line_notify` 與 `sop_status`」；`core/sentinel_board.py` 檔頭同步。

### v3.57 (2026-09-16)
**早場哨兵判不到當日收盤 + 主源殘值沒人擋**——套保第 3 批該推沒推，使用者自己看盤才發現。

事故：09-15 收完日線 RSI 48.26（Cow 15m DB）／48.15（Binance fapi）皆 <50，第 3 批確實觸發
（09-15 正是 G3 視窗第 20 根、最後一天）。但 `sop_status.py` 兩次查詢都回「未達門檻」（主源 53.75），
08:23 那場雲端哨兵也沒跑出來；使用者 08:57 依派網 app 自行建倉 0.0428 BTC @ 75,722.9。

- **fix(schedule)**: 早場 cron `23 0 * * *`（台北 08:23）→ `23 1 * * *`（台北 09:23）。
  本機 collector 台北 09:00 才 push 當日 15m DB，08:23 那場 `actions/checkout` 到的是前一天那份，
  **結構上讀不到剛在台北 08:00 收完的那根日線**。只調小時、保留畸零分鐘 23（憲法第 6 條）。
- **feat(sop_status)**: 新增主源殘值守門 `_main_source_stale()`——拿 15m DB 同日收盤與主源對帳，
  差 >`MAIN_SOURCE_MAX_CLOSE_GAP_PCT`=0.3% 就標「判定不可信」，三批判定一律改標，不再印「未達門檻」。
  為什麼不是看日期：殘值那列日期是 09-15、落後天數完全正常（lag=1），**壞的是內容**
  （收 77,216、量 397，截在台北 15:00）；既有的 `HEDGE_MAX_CLOSED_BAR_LAG_DAYS` 與兩源對拍都擋不到
  （對拍只在「主源認為該批到期」時才啟動，主源偏高就整批不算到期）。
  門檻 0.3% 來自 989 個可比對日實測：差異中位／90 分位／99 分位皆 0.000%，只有事故日 2.077% 超標。
- **test**: 新增 `tests/test_sop_status_freshness.py` 5 案（殘值要標／正常放行／門檻內放行／
  15m DB 當日未收齊要標／門檻釘死）。負向驗證：門檻放寬到 999 後，殘值案例與門檻案例確實轉紅。
  全套 **620 passed**。
- **docs**: README／`core/leverage_window.py` 註解的時段字樣同步為 09:23。

### v3.56 (2026-09-16)
**CLAUDE.md 瘦身 336→137 行**——專題陷阱搬進 `.claude/rules/`，Read 到對應檔才載入。

- **docs**: 依官方「CLAUDE.md 目標 200 行內、越長遵守度越低」與 Lost in the Middle／IFScale 的注意力證據，
  把「只在改特定檔時才用得到」的陷阱**逐字**搬進 7 個 path-scoped 規則檔：`streamlit-ui`（陷阱 1/2/3/5/7）、
  `service-data`（fallback chain＋4/6/16/17）、`radar-core`（三大核心實作細節、改 WEIGHTS 三件事、8/9/10/22）、
  `tw-us-watcher`（台股/美股守則＋18/19/20）、`news-gemini`（12/13/14）、`requirements`（15）、`testing`（23）。
- CLAUDE.md 只留跨功能守則（執行指令、每日自動 push 通道、對外推播閘門、單一真實來源、
  OI×Funding 折減與反指標移除、陷阱 11/21、受保護決策）＋**標題索引表**，外部引用照舊引標題即可找到。
- **chore(.gitignore)**: `.claude/` → `.claude/*` ＋ `!.claude/rules/`，否則搬出來的規則不進版控。
- **verify**: 獨立腳本比對舊版所有反引號／粗體／數字片段，377 個事實片段在新版全集 **0 缺漏**；
  7 個規則檔的 `paths` 逐條對得到實際檔案。

### v3.55 (2026-09-15)
**行情快取改絕對路徑**——同一支 `sop_status.py` 在不同目錄跑，D3 低點不一樣。

- **fix(market_data)**: `BTC_CSV` 原為相對路徑 `"db/cache/BTC_HISTORY.csv"`，快取跟著執行目錄走：
  在 vault 目錄跑會在 vault 另建一份快取；Cow 目錄那份舊快取的 **06-30 列是殘缺日線**
  （收 59,836.28、量 711 BTC；15m DB 真值 58,624.71、量約 1.96 萬），且卡在歷史中間、
  `REFETCH_TAIL_DAYS` 永遠重抓不到。結果本機在 Cow 目錄跑讀到本波低點 59,577.01 @ 06-28，
  在 vault 目錄跑讀到 58,624.71 @ 06-30；vault ROAD 閘門表因此記錯一週（距低 90 天日期差 2 天）。
  → 改為 `os.path.join(_REPO_ROOT, "db", "cache", "BTC_HISTORY.csv")`，比照 `local_db_reader.DB_DIR`。
- **ops**: 本機舊快取備份後刪除，由 `fetch_market_data()` 自 15m DB 重建（06-30 收 58,624.71）。
  雲端哨兵本來就沒有這份快取（gitignore、每次重建），**推播判定不受影響**
  （2026-09-15 哨兵 log「距低 77 天」＝ 06-30）。
- **verify**: 從 vault 目錄執行 `sop_status.py`，vault 不再產生 `db/`，低點 58,624.71 @ 06-30 與雲端一致；
  全套 **615 passed**。

### v3.54 (2026-09-11)
**殘缺的最後一根日線被當成收完的日線**——套保第 2 批該響沒響，而且全程無聲。
這是本日第三個、也是唯一一個**算錯數字**的缺陷（前兩個是狀態接力與殘留）。

事故鏈：collector 每天 09:00 本地跑、抓到當日 01:00 UTC 就 push，所以 15m DB 的
**最後一天永遠是只有 5 根 K 棒的殘根**。平常無害（那是「今天」，`closed_daily_rsi()`
本來就排除當日）。2026-09-11 那天 collector 被 Ctrl+C 中斷（`LastTaskResult`
`0xC000013A`）沒 push，雲端 checkout 到的 DB 最後一天變成 **09-10 的殘根**，
隔天它就成了「昨天」而逃過當日排除：

```
09-10 只有 00:00~01:00 的資料 → 收盤 78,180.69（真值 76,568.72，差 2.1%）
→ 哨兵算出 RSI 58.97（真值 52.83）→ 第 2 批（<55）不算到期 → 不推、不警示。
```

- **fix(local_db_reader)**: 新增 `drop_incomplete_last_day()`，`read_btc_daily()`
  重採樣後丟掉「資料沒收到當天 23:45」的最後一根。**只丟最後一根**：中間缺天是
  交易所停機之類的歷史事實，一起丟等於改寫回測輸入。
- **fix(sentinel_board)**: `crosscheck_daily_rsi()` 自己也重採樣一次，套同一道守門。
- **feat(notify)**: 新增收完日線的落後守門 `HEDGE_MAX_CLOSED_BAR_LAG_DAYS`=1。
  `closed_daily_rsi()` 排除當日，最新只可能是昨天；落後 2 天以上代表資料源少了一天，
  改推「哨兵失明」告警並**不推任何建倉指示**，不再拿舊收盤照算。
- **為什麼兩源對拍擋不到**：對拍守門只在「主源認為這批到期」時才啟動。主源偏高
  就整批不算到期，連「先不要建倉」都不會推。**主源自己錯的時候那道守門是空的**——
  而且在雲端兩源其實同源（chain 第一順位是 Local SQLite，讀的就是同一份 15m DB）。
- **test**: 新增 `tests/test_incomplete_last_day.py` 10 條（殘根要丟／收滿不丟／
  邊界在 23:45／中間缺天不連坐／空表安全／過期不得靜默／新鮮不得誤擋）。
  全套 615 passed；**負向驗證**：兩道守門各自停用，各 2 failed。
  以事故當時那份 DB 重播：修復前印 RSI 58.97 且靜默，修復後丟掉殘根 → 落後 2 天 →
  改推告警。
- **fix(test)**: `test_hedge_batch_alert.py` 與 `tests/core/test_hedge_crosscheck.py`
  原本寫死 `rsi_closed_date="2026-09-02"`，新守門一上線會整批誤判成過期。
  改成相對今天算，對拍日期改用 `x_lag_days` 表達落差。

### v3.53 (2026-09-11)
**斷鏈留下的兩筆殘留修乾淨**——v3.52 修掉了「狀態為什麼會回到十天前」，
但**那十天在 state 裡留下的東西還在**，而且兩處都在用「筆數」思考、看不出中間有洞。

- **fix(notify)**: `score_history` 的 Δ 基準加新鮮度守門。舊碼取「最近的前一筆」，
  斷鏈後那筆是 **08-31**，於是 09-10 的 Δ 實際是跟十天前比，畫面上照樣標成「vs 昨日」。
  → 超過 `SCORE_DELTA_MAX_GAP_DAYS`=3 天就不給 Δ（容得下週末或單場漏跑，容不下斷鏈）。
- **fix(notify)**: `score_history` 的保留策略由「排序後留 8 筆」改成
  **先按日期丟掉 `SCORE_HISTORY_KEEP_DAYS`=14 天以上的，再留 8 筆**。
  舊寫法在有洞時筆數看起來還是滿的——線上那份是 8 筆橫跨 17 天、中間缺 9 天。
- **fix(notify)**: 週報的「本週」改用日期界定（近 7 個日曆天），不再把
  `score_history` 全部筆數當成本週。舊寫法會把兩週前的分數算進「週高／週低」。
- **fix(notify)**: 一次性校正 `hedge_batch_1_date`。這個欄位記的是**推播日**
  （推播成功後才寫），第 1 批被重推兩次、每次覆寫，線上只剩最後一次重推的 09-10。
  真正的首推是 run `34188465889`（2026-09-08T04:53:33Z）。
  → `_migrate_hedge_batch_1_date()` 校正回 09-08 並留痕，辨識法窄到只咬那一筆。
  比照 `_migrate_legacy_closed_days()` 的作法。
- **fix(sop_status)**: 批次狀態的字面由「已建（…）」改成「已推播（…）」——
  哨兵不知道使用者實際幾點下單，舊字面害人把推播日讀成建倉日（兩批實際都是
  使用者跑在哨兵前面幾小時建的）。另外 `score_history` 改印筆數與日期跨度，
  有洞時直接標「⚠️ 有洞：缺 N 天」，不再只印最後一天。
- **test**: 新增 `tests/test_score_history_freshness.py` 10 條。全套 605 passed；
  **負向驗證**：四道守門逐一停用，各自 1~2 failed，沒有空轉的紅線。
- **fix(test)**: `test_alert_logic.py::test_attach_score_deltas` 的基準日原本寫死
  `2020-01-01`，名義上叫「前一日」實際是六年前，新守門一上線就整條不給 Δ。
  改成相對今天算。
- **不做的兩件**：①「首推日 write-once」查過是死碼——重推只發生在旗標消失時，
  而旗標與日期同存於一份 state、會一起消失，`setdefault` 在那情境永遠空跑；
  ② 09-01~09-09 那九天的分數不回填——分數吃當時的行情狀態，用今天的資料重算
  是 look-ahead，會製造一個無法驗證的數字，改成把洞標示出來。

### v3.52 (2026-09-11)
**哨兵狀態鏈斷裂修復**——套保第 1 批在 09-09、09-10 兩晚各重推了一則建倉指示，
但那批早在 09-08 就已建倉。**根因不在判定邏輯，在狀態怎麼跨 run 接力。**

- **fix(workflow)**: `.github/workflows/daily_line_notify.yml` 的還原步驟原本用
  `gh run list --workflow=... --status success --limit 1` 找「最近一個成功 run」，
  再下載它的 `escape-alert-state` artifact。**那支 API 回傳了過期結果**：兩個晚場的
  log 都印著 `restored state from run 33361776478`（2026-08-31 的 run），
  而當下真正最新的成功 run 是同日稍早那兩場。還原到十天前的狀態 →
  `hedge_batch_1` 旗標不存在 → 哨兵認定第 1 批沒推過 → 再推一次。
  佐證：該份 artifact 的 `score_history` 從 08-31 直接跳到 09-10、`last_weekly_date`
  停在 08-30（09-06 那個週日的週報沒被記錄）。同一命令在本機與另外兩場都正確，
  屬 workflow-runs API 的讀取一致性問題。
  → 改為直接查 artifacts API（`?name=` 過濾），自己依 `created_at` 取最新一個未過期的，
  用 artifact id 下載 zip 解開，**不再依賴 run 的排序**。
- **fix(sentinel_board)**: `fetch_remote_state()` 有**同一個**寫法，哨兵總覽面板因此
  長期顯示 08-25 的舊狀態（`hedge_batch_1` 看不到）。一併改走 artifacts API；
  隨之移除不再需要的 `WORKFLOW` 常數。
- **feat(notify)**: 新增第二道守門 `_state_chain_broken()`。還原步驟把 artifact 的
  `created_at` 寫進 `GITHUB_ENV`，Python 端比對現在時間，超過 `STATE_STALE_HOURS`=30
  就**不送任何「只推一次」的建倉指示**，改推一則「[狀態鏈斷裂]」告警。
  套用於套保建倉與熊底確認 D3 兩個哨兵。
  不用 state 自己的存檔時間，因為 `attach_score_deltas()` 每場開頭就會重寫一次 state，
  「上次存檔時間」永遠是幾秒前——唯一沒被本次執行污染的時間點是 artifact 的 `created_at`。
- **feat(scripts)**: 新增 `scripts/sop_status.py`，一次印出 BTC 部位 SOP 的全部現況
  （行情／AHR999／主源對拍源 RSI／G3 前提與到期日／三批狀態／開窗與 D3 閘門／狀態檔全鍵）。
  口徑全部沿用生產路徑，不自己重算。
- **test**: `tests/test_hedge_batch_alert.py` 新增四條——舊狀態不可推建倉／舊狀態不可靜默／
  新鮮狀態不可被誤擋／本機無環境變數時守門不生效。44 passed；
  **負向驗證**：把守門改成恆回 False，2 failed 且 log 重現 `! 套保建倉第 1 批已推播。`

### v3.51 (2026-09-07)
**P4 馬丁止盈重啟哨兵整組移除**（使用者拍板）＋ **升槓桿關窗計數器修正**。

- **remove(notify)**: 刪除 `maybe_send_mart_restart_alert()`、`detect_mart_restart()`、
  `_mart_restart_lines()` 與私有設定 `MART_TP_BASELINE`。LINE 哨兵由 7 個減為 6 個
  （`core/sentinel_board.py` 清單與顯示列同步重編號）。
  三個移除理由，缺一都不足以刪：
  ① **取不到資料**——GitHub Actions 的美國 IP 遇 Binance 451、Kraken 備援也空，
     `detect_mart_restart` 恆回 `None`，抽查 2026-08-23/08-24/09-03~09-06 六場全印
     「馬丁重啟偵測不可用（行情取數失敗），略過」；
  ② **從未推播過一則**——狀態 artifact 裡沒有 `last_mart_restart_key`，
     而兩台馬丁 2026-08-24／08-25 就已跨過推斷止盈價（基線 08-22，後高 $82,300）；
  ③ **追蹤對象已退場**——六台幣本位網格全關、無槓桿部位，`DEFENSE_LADDER` 語義
     已由「補保證金」降為「彈藥動員」，沒有階梯要防守。
  防守推播的「執行前必對帳重算」提醒**保留為固定一行**（它是靜態警語不是哨兵），
  由 `tests/test_defense_ladder.py::test_message_keeps_static_recalc_warning` 守住。
- **fix(ops)**: 同步指紋由五元組改回四元組（拿掉 `mart_tp_baseline`）。
  本地與 Actions 走同一份程式碼，兩邊同時改變、指紋照樣一致；
  Secret `DEFENSE_CONFIG_JSON` 裡殘留的 `mart_tp_baseline` 鍵會被忽略，**不必動 secret**。
- **fix(leverage)**: `advance_batches` 關窗那條補同日去重（`lev_last_closed_date`）。
  修正前 `lev_closed_days` **數的是哨兵場次不是日曆天**——工作流一天跑三場、每場 +1，
  `WINDOW_RESET_DAYS = 90` 實際 30 個日曆天就到，會把「窗口暫時關掉、之後續接」
  誤判成「換一個熊市階段」而重頭投第 1 批（同一個熊市可能投超過 6 批，
  違反 vault「1b 低檔加碼分批執行研究」七方案對決選出的「最多 6 批」）。
  實證：狀態 artifact 2026-08-25 為 2、2026-09-06 為 38，相隔 12 天恰好 +36＝12×3。
  開窗那條本來就有去重（`lev_last_open_date`），本次補上對稱的那一半。
- **test**: 舊 `test_long_close_resets` 用 `f"d{i}"` 假日期（每個都不同），
  同日去重的缺口被繞過；改用真實連續日期，並新增三條紅線：
  「三天三場只計 3 天」「close 當天的另外兩場不重複計數」「同日去重不得誤傷重開續接」。
- **fix(notify)**: **資料缺值不得靜默**——把 P4 的死法變成機制而不是自律。
  新增 `_maybe_send_data_gap_alert()`／`_clear_data_gap_flag()`，套在**會影響下單決策的
  四個哨兵**（升槓桿窗口／熊底 D3／D3 網格緩衝／套保建倉）：取不到資料就推一則
  「哨兵失明」警示，資料恢復即清旗標。逃頂雷達與合成行動**刻意不納入**
  （SOP F-4 已定為不作賣出依據，替它們推缺值警報只會淹掉真正該看的）。
  連帶推翻 `test_skips_when_rsi_missing` 的舊斷言「資料缺值時只能沉默略過」。
- **fix(leverage)**: 補上**第三把同日去重鑰匙** `lev_last_batch_date`。
  前兩把（`lev_last_open_date`／`lev_last_closed_date`）之外，`lev_batches_sent`
  這條路徑原本也沒去重：`sig` 大幅領先 `sent` 時，發完第 N 批後 `due` 上移、
  若 `sig` 仍 >= 新 `due`，同一天的下一場就再發一批（實測 `sig=40, sent=1` ＋
  生產參數 14/6 → 同日連發第 2、3 批）。回測定義是「每 14 個**訊號日**投 1/6」，
  一天投掉兩三批不在定義內。正常路徑不可達，但門檻常數可調，屬 correctness 缺陷。
- **fix(leverage)**: 舊格式狀態一次性遷移 `_migrate_legacy_closed_days()`。
  同日去重只讓**往後**的計數恢復成日曆天，**存量灌水值不會自己校正**——線上
  artifact 接手時是 38（實際關窗約 19 個日曆天），照舊值續算會讓
  `WINDOW_RESET_DAYS=90` 提早約 19 天觸發。辨識法：無 `lev_last_closed_date` 鍵
  且 `lev_closed_days > 0`。**歸零而非還原真實天數**：舊值是「場次數」，
  每天幾場會隨排程改動、除不回去，猜係數等於製造另一個無法驗證的數字；
  歸零的偏差方向安全（reset 只會晚到不會早到，而早到才會弄丟批次連續性）。
  留痕 `lev_closed_days_migrated` 方便事後對帳。

### v3.50.3 (2026-09-04)
> 2026-09-15 補記：v3.50.1～v3.50.3 當時只 commit、沒更新 README。以小版號補上，既有版號不重編。

**對外推播加確定性閘門，本機預設不送**（`8e16af6`）。
2026-09-02 一支 subagent 在本機直接跑 `scripts/daily_line_notify.py`，把當日完整 Flex 卡片推到使用者手機。
成因在環境不在 agent：`__main__` 沒有 dry_run、憑證由 `.env` 自動載入，「本機試一下」就等於真送。

- **fix(notify)**: 閘門 `_outbound_allowed()` 放在 `service/notification/core.py`，由 `_push_line` 與
  `_send_telegram_message` 呼叫——日常 LINE／防守 LINE／Telegram 三條對外路徑的咽喉點。
  判定順序：`DRY_RUN` 明確設值就照它（`0/false/no/off`＝允許真送，其餘非空值＝擋）；
  否則只有 `GITHUB_ACTIONS` 有值才真送；其餘一律擋下，並印出擋下原因與內容摘要（不靜默）。
- **test**: 新增 `tests/test_outbound_gate.py` 18 項（本機絕不可送／CI 必須照送／三條路徑都要蓋到），
  負向驗證：停用閘門後 8 項失敗。全套 **585 passed**（原 567）。
- **docs**: CLAUDE.md 補 danger 區塊與判定表。

### v3.50.2 (2026-09-04)
**D3 死結偵測，c3 門檻拆成獨立參數並由 30% 調為 20%**（`700afe0`）。
D3 的 c1（自低點彈 ≥50%）與 c3（距 cycle ATH ≥30%）在熊市夠淺時可行區間是空集合——情境二結構性不可觸發。
逐日重放 2017-08~2026-09 共 594 天處於此狀態，2025-11-20 起已連續 288 天，而哨兵只報「反彈不足／天數不足」。

- **fix(leverage)**: 新增 `D3_TRIGGER_DRAWDOWN = 0.20`，`d3_status` 參數 `bear_drawdown` → `trigger_drawdown`。
  `BEAR_DRAWDOWN`（30%）只管 `find_bear_low` 找低點，**低點定義不變**。
- **feat(leverage)**: `d3_status` 回傳新增 `deadlock`／`deadlock_max_c3`，只揭露、不改 `ok`。
- **feat(notify)**: 新增 `_maybe_send_d3_deadlock_alert`——死結時狀態行加註並推播一次，解除時清旗標。
- **為什麼是 20%**：以 BTC 幣數計價、H=730 天重放四個週期，c3 ≥2.5% 之後 E[幣數] 完全平坦（1.832x），
  **不能用期望值選**；改用結構理由——20% 是死結曲線膝點（594 → 141 天），且保有 8 倍誤報安全邊際
  （擋掉 2021-10-18 只需 2.5%）。完整證據 → vault `Literature Note/01 Crypto/1b 熊市結束死結與 c3 門檻研究.md`。
- **test**: `tests/test_leverage_window.py` 新增 8 項，含紅線「20% 仍須擋掉 2021-10-18 誤報」。
  全套 **567 passed**；負向驗證：停用偵測 2 項失敗、門檻改回 30% 2 項失敗。

### v3.50.1 (2026-09-03)
**套保建倉改為兩源對拍通過才推播**（`baee451`、`3f3143e`）。
哨兵吃 `fetch_market_data()` 的日線，回測（`U2_expectation.py`）用 15m 重採樣成 1D。
兩條序列收盤價常相同、RSI 卻不同（Wilder 平滑路徑依賴）。2026 年 246 天實測：
對門檻判定不同 65:2 天／55:2 天／50:1 天；2026-09-02 主源 64.83（觸發）vs 對拍 65.26（未觸發）。
這是 train/serve 口徑不一致。

- **feat(sentinel_board)**: 新增 `crosscheck_daily_rsi()`——15m DB 重採樣成 1D 後沿用 `closed_daily_rsi` 口徑；
  pandas/sqlite3 延遲 import；取不到資料回 `(None, None, None)`，由呼叫端與「對拍不通過」分開處理。
- **fix(notify)**: 兩源都成立才推建倉（訊息標「兩源對拍通過」）；分歧或對拍源不可得 → 不推建倉、
  改推「先不要建倉」，`hedge_batch_{n}_xcheck_warned` 保證每批只警示一次；警示旗標不擋後續正式推播。
- **fix(notify)**: 先分辨「資料還沒到」與「兩源分歧」。15m DB 每天 01:00 UTC 才 push，早場在 00:23 UTC——
  對拍源**落後 1 天**視為時序落差，本場不推也不設旗標；**落後 ≥2 天**才推警示（collector 可能斷了）；
  日期一致才做對拍判定。
- **test**: 新增 `tests/core/test_hedge_crosscheck.py` 12 項（分歧不可推建倉／分歧不可靜默／
  警示旗標不可擋住正式推播／落後 1 天須靜默／落後 2 天須出聲／日期一致照常判定）；
  `tests/test_hedge_batch_alert.py` 補 stub 對拍源（原本會讀真實 DB，變成非確定性測試）。
  全套 **559 passed**；負向驗證：停用守門 4/9 失敗、停用落差分支 1/12 失敗。
- ⚠️ 對拍是守門不是根治：根治要統一資料源並重跑 V1/E3，記在 vault `Work/TASKS.md`。
  另見 v3.54：雲端兩源最近幾天讀的是同一份 15m DB，DB 本身殘缺時對拍擋不到。

### v3.50 (2026-09-03)
**四季論引擎切換為 v2**（`config.SEASON_ENGINE: "v1" → "v2"`，受保護設定，使用者拍板）。
v2 自 2026-07-06 實作完成後一直沒啟用——回放三準則只過一條，兩個未解問題卡在那裡。
本版把兩個問題都修掉、把寫錯的那條準則改對，然後才切。

- **feat(season)**: 市場軸 **3 級 → 4 級**（新增 `deep_bear`：`dd < -0.30 且 not up`），
  象限表 **12 → 16 格**。原因：v2 最深只到 `bear`，**-30% 與 -83% 落在同一格**——
  2018-12-15 的 `dd=-83.2%` 歷史級崩盤，v2 仍只給 `autumn`。
  這造成 v1/v2 回放 1,439 天差異裡有 **1,019 天（70.8%）純粹來自這個缺級**。
  **既有門檻（-10%/-20%）與防抖天數（3 日）一個字都沒動**，只新增一級。
- **fix(season)**: 防抖加**逃生門**——站上年線即刻脫離空頭 family，不等 3 日；**只開單向**
  （進入仍需連續 3 日）。理由是語意自洽：`bear` 的定義本身含 `not up`，
  讓 `up200=True` 的日子維持 `bear` 是內部矛盾。實測 2021-08/10/12 與 2025-03 共 12 天
  因防抖卡住而**把牛市回檔判成熊底**（v1 `bull_peak` vs v2 `bear_bottom`），修後**歸零**。
- **fix(notify)**: `builders._build_forecast_box` 原為**二元判斷**（非 `bear_bottom` 即當牛市），
  `observe` 會渲染成「🚀 牛市最高價預測」，配上 `daily_line_notify` 已有的 `None→0` 轉換，
  實際會推出「**🚀 牛市最高價預測 $0 / $0 / $0**」——不崩潰，但方向完全相反。新增 observe 分支。
- **feat(notify)**: `_build_bottom_eval_box` 在 `observe` 且依據含「四季論」時加註記。
  因為 `bottom_floors` 直接呼叫 `project_bear_bottom()`、**不受 `SEASON_ENGINE` 影響**，
  切 v2 後同一張卡會同時出現「不出目標價」與 `final_low $33,035`。
  處置採「保留數字＋標明僅供參考」，不砍數字（砍了 `final_low` 會退化成只剩電費地板）。
- **test**: 新增 `tests/core/test_forecast_box_observe.py`（8 項，含 P-1/P-2 守門，
  並做過**負向驗證**：停用修法後 3/5 失敗）、`tests/season_v2_criterion2.py`（準則 2a/2b 實證）、
  `tests/season_v2_inspect.py`（人工抽查工具）。`test_season_v2.py` 24 → 35 項。
  **全套 547 passed, 0 failed**。
- **docs**: 回放三準則現況——準則 1 由不符轉**符合**（observe 型目標格 15.5% → **63.5%**）、
  準則 3 通過（切換次數 v1 79 / v2 37）；**準則 2 改寫為 2a/2b**（下跌段須一致／反彈段允許轉
  `observe`），原措辭與 v2 設計目標從第一天就矛盾。兩輪熊底**下跌段皆 0 分歧**。
- ⚠️ **回滾**：改回 `"v1"` 即可，v1 路徑零改動、已實測。

### v3.49 (2026-09-02)
套保建倉哨兵（v3.48 前一版建立）**自建立起從未有能力觸發**：組 summary 時用了未定義的變數
`btc`（該用 `btc_df`），NameError 被外層 `except Exception` 吞掉 → `rsi_max` 恆為 None →
每天都在第一個 guard 就 return。而 `BTC_WATCH` 的哨兵總覽是自己算 RSI 峰值，畫面顯示一切正常，
**8 天沒人發現**；2026-09-02 使用者看到 watcher 顯示 RSI 64 卻沒收到推播才查出來。
本版連同「哨兵吃的是哪一根 K 棒」「前提視窗幾天」兩處研究與實作不一致一併修正。

- **fix(notify)**: `daily_line_notify.py` 的 `btc` → 收盤口徑計算，套保哨兵才有可能發出推播。
- **fix(notify)**: 哨兵改吃**收完的日線收盤**（新增 `rsi14_closed` / `rsi_peak`），不再用
  `curr`（cron 執行時當日 K 棒通常還沒收）。依據：回測 `U2_expectation.py` 是 15m 重採樣成
  1D、close 取當日最後一筆，進場價也是當日收盤，**從沒測過盤中破門檻就進場**。
- **fix(core)**: G3 前提視窗 90 日 → `HEDGE_G3_WINDOW`=20，對齊回測 `V1_bottom_and_hedge.py`
  的 `rolling(20).max()`。90 是實作階段自己長出來的、從未被回測支持。2026-09-02 用同一套方法
  掃 20/40/60/90：逐日口徑排 20 第一、進場事件口徑排 90 第一，**兩種計數方式給相反答案**，
  12 格判讀有 9 格的 moving-block bootstrap 區間標成分不出來；90 的優勢可完整歸因到
  「峰值 61~90 天前」單一分桶（n=5~22、事件擠在少數幾段行情、年齡剖面非單調）→ 判定無證據支持
  更動，維持回測原定義 20。
- **refactor(core)**: `HEDGE_BATCHES` 收回 `core/sentinel_board` 單一來源（原本 sentinel_board
  與 daily_line_notify 各寫一份 65/55/50）；`rsi_max_90d` 更名 `rsi_peak`——名稱寫死天數是
  下一次漂移的溫床。同輪把「取收完的日線收盤＋近 window 日峰值」抽成 `closed_daily_rsi()`：
  `daily_line_notify` 與 `BTC_WATCH` 原本各手刻一份，且兩份的長度守門條件已經不一致
  （前者沒有、後者 `len(df) >= window`），是下一次口徑漂移的溫床。
- **fix(market_data)**: 新增 `REFETCH_TAIL_DAYS`=3，每次更新重抓最後 3 天覆蓋，盤中殘值不再
  永久留在 `BTC_HISTORY.csv`（詳見「架構」段）。連帶移除「本地已追上今天就整段跳過抓取」那條
  舊捷徑——它正是殘值永遠不被修正的原因（`last_date` 那一列本身就可能是殘值，跳過等於不修它）；
  代價是每次呼叫都會走一次來源鏈，由外層 `@st.cache_data(ttl=300)` 吸收。
  ⚠️ 歷史上已寫壞的 16 天不會自動修復。
- **fix(watch)**: `BTC_WATCH` 哨兵總覽那一列改用同一口徑，讓畫面顯示＝哨兵實際會怎麼判；
  面板其他 RSI 讀值（逃頂／抄底計分）維持即時值不變。
- **test**: 新增 `tests/test_hedge_batch_alert.py` 11 條。其中靜態守衛用 bytecode + AST 兩套
  機制找「讀取了哪裡都沒綁定的全域名稱」，掃 **`core/` 與 `scripts/` 全目錄（50 檔）**、不是只
  釘住這次踩雷的兩個檔（只釘兩檔擋住的是那個實例、不是 bug 的類別，下一支新腳本照樣能再犯）；
  **拿修好前的檔案反向測過會 fail**（`修好之前: ['btc']`／`修好之後: （無未綁定名稱）`）——
  擋的是原 bug 的類別（NameError 被 except 吞掉、哨兵靜默死掉不報錯），不是只擋 `btc` 這一個實例。
  **526 passed**（原 515）。

### v3.48 (2026-08-26)
D3 熊底確認的網格緩衝機制（`1a BTC部位SOP.md` 情境二 F-2）原本只推文字提醒叫使用者
自己照公式算、自己盯盤等緩衝觸發點。本版把「算網格範圍」與「盯緩衝觸發點」兩件事接上
自動化，實際下單／注資／餘額仍是人工（Cow 沒有交易所下單與餘額 API）。

- **feat(core)**: `core/leverage_window.py` 新增 `d3_grid_plan()`——純計算，下限＝前波新低
  本身、上限＝下限×1.0074^格數、強平價粗估＝開單價×0.667。⚠️ 強平價僅估算：No.6 名義 L
  該是 0.667、App 實際強平價落在 0.554（差 17%），開單後仍須以 App 訂單詳情覆蓋。
- **feat(notify)**: `maybe_send_bear_bottom_confirm_alert()` 改為在 D3 推播裡直接算出並附上
  確切的下限/上限/格數/強平價估算數字，取代舊版「只給公式」。
- **feat(notify)**: 新增 `maybe_send_d3_grid_buffer_alert()` 並掛進 `__main__`——每日比對現價
  vs `config_private.D3_GRID_LIQ_PRICE × 1.10`，跌破且未觸發過才推播「該平兩台馬丁注資了」，
  只觸發一次（比照 SOP「只注一次」），去重 key 含強平價本身，換一輪新強平價會重新武裝。
  `D3_GRID_LIQ_PRICE` 為 `None`（多數時候，無活躍 D3 網格）時整段略過。
- **feat(config)**: `config.py` 新增 4 個公開常數（`D3_GRID_STEP`／`D3_GRID_COUNT`／
  `D3_GRID_LIQ_MULT_2X`／`D3_GRID_BUFFER_MULT`）；S-1 私有層（`config_private.py` /
  `DEFENSE_CONFIG_JSON`）新增可選欄位 `D3_GRID_LIQ_PRICE`，容錯寫法比照既有
  `MART_TP_BASELINE`（缺值＝功能停用，不觸發 fail-loud）。
- **feat(ops)**: `scripts/defense_config_check.py` 的同步指紋從四元組擴為五元組，納入
  `D3_GRID_LIQ_PRICE`——它跟其餘欄位一樣是「本地改了、secret 忘了同步」會直接推錯
  （或該推不推）的真值，理當被同一份 drift 偵測覆蓋。
- **test**: `tests/test_leverage_window.py` 新增 `d3_grid_plan` 的顯假值單元測試；
  `tests/test_defense_config_check.py` 補五元組 drift 偵測。**515 passed**（原 513）。

### v3.47 (2026-08-26)
v3.46 把「逃頂/抄底複合分數的驗證狀態不對稱」寫進了 code 註解與 README，但畫面/推播上的
使用者看不到——分數還沒到門檻時一切正常，一旦觸發 TAKE_PROFIT 或 ADD 這類分支，使用者
不會知道那個建議背後的複合分數其實 train/holdout 符號會反轉、或只有否決端過了獨立驗收。
本版把這件事**從註解搬到畫面**，不動任何決策矩陣或門檻。

- **feat(action)**: `core/action_ensemble.compute_composite_action` 新增選填參數 `notes`，
  回傳新增 `confidence_note` 欄位——依觸發分支（ESCAPE_DRIVEN／VALUE_DRIVEN／純趨勢）附對應
  文字。crypto 呼叫端統一吃新常數 `CRYPTO_ACTION_NOTES`（集中管理，避免各呼叫端各寫一份漂移）；
  不傳 `notes` 行為與舊版完全相同（向後相容，`tests/position_calib.py`／`scripts/tw_position_calib.py`
  等既有呼叫端不受影響）。
- **feat(action)**: `BTC_WATCH.py`（終端機）／`handler/tab_macro_compass.py`（Streamlit）／
  `scripts/daily_line_notify.py` + `service/notification/builders.py`（LINE：每日卡片、操作訊號
  翻轉警報、週報）四處全部接上 `confidence_note`，確保三邊看到的信心註記一致。
  `_build_advice_box` 新增選填 `note` 參數（向後相容，另外兩個既有呼叫端不受影響）。
- **fix(watcher)**: `watcher.py` 進場畫面（輸入代號那一步）移除哨兵總覽——七個 LINE 哨兵
  全是 BTC 專屬，塞進 2330 或 NVDA 的選代號畫面只是雜訊。`_sentinel_board()` 無其他呼叫端，
  一併刪除，不留死碼。BTC 儀表板內部既有的哨兵摘要（`BTC_WATCH._sentinel_board_rows`）不受影響。
- **test**: `tests/core/test_action_ensemble.py` 新增 8 個測試（`notes` 預設 `None` 的向後相容、
  三種觸發分支各自對到正確註記文字）。**513 passed**（原 505）。

### v3.46 (2026-08-26)
建立**三資產類別分開的雷達評估標準**並用它把加密／台股／美股六個雷達全部重測一次。
淨結果：**只有一條規則通過獨立驗收並上線**（加密抄底 `⛔ 實證否決區`），其餘全部依事前判準否決。
本版**沒有改動任何權重或計分邏輯**，改的是分級文案、文件與新增的評估工具。

- **feat(standard)**: 事件門檻改用**波動標準化**（`tests/radar_eval_standard.py`，k_top=1.30／
  k_bot=1.90 × 該標的當下 60 日 σ），取代三套回測腳本原本共用的固定 ±18%／60 日。
  實測該門檻在 BTC 是 **0.69σ**、在 SPY 是 **2.38σ**，事件密度差 10 倍、隨機基準 precision
  差 6.6 倍（BTC 底側 66% vs SPY 底側 10%）→ **三個市場的 AUC/precision 從來就不可互相比較**。
  新增 `base_rate`（隨機基準）與 `lift`（precision÷基準，跨市場唯一可比的數字）。
- **feat(standard)**: 標準另分「**體制指標** vs **計時指標**」兩類，量法不同。
  加密雷達是體制指標（2022 全年抄底 40~62，並非只在 11/21 底部那天）→ 主指標為
  「分數分桶 → 其後報酬單調性」；台股/美股是 swing 導向的計時指標 → 用 precision／lift／recall。
  **用錯量法會把有效雷達判成無效**（事件標記量體制指標必得 AUC≈0.5）。
- **feat(low)**: 抄底分級新增第六級 **`⛔ 實證否決區`**（`LOW_VETO_VALIDATED=5`）。
  設計端（BTCUSDT）否決 31.3% 的日子、其後 180 日中位 **+1.3% vs 未否決 +27.5%**（p=2.0e-07）；
  獨立驗收改測**非 BTC 幣對**（標的與分數組成皆不同）：ETH −15.6%／SOL −16.3%／BNB −11.8%／
  XRP −32.5%，**4/4 方向一致**、跨檔中位 −16.0%。**刻意與 6~25 的「無底部訊號」分開**——
  後者未經驗證（≤10/15/20/25 的否決比例 44~71%，判準 V3 全未過），合併會讓兩段看起來證據力相同。
- **fix(dashboard)**: `tab_macro_compass` 的抄底分級表停留在 2026-08-25 重校**前**的
  75/60/45/25（實際已是 56/54/45/26），**與程式差整整一級**。改為由 `core.relative_low`
  的具名常數生成，不再寫死數字。
- **docs(tw/us)**: 台股抄底四維經端到端重驗**全數無訊號**（leverage 0.490／technical 0.509／
  institution 0.489／valuation 0.480，總分 0.486，六個門檻 lift 全落在 0.96~1.15x），
  標註不得作為判斷依據、**不重配權重**（沒有任何一維可以接收釋出的配額）。
  美股兩側兩種量法皆零訊號 → **維持撤下**，並在檔尾寫明三條重啟條件。
- **docs(high)**: 加密逃頂逐維體制驗證寫入 `core/relative_high.py` 檔頭：
  technical **+0.166**（最有害）／onchain +0.096／sentiment +0.043 方向皆相反，
  總分符號在 train(+0.105)/holdout(−0.133) **兩段翻號**。曾試「新增純價格 cycle 維並移除
  三個有害維」，train 改善到 −0.124 但 **holdout −0.126 未優於現行 −0.133 → 事前判準 H2 未過，
  否決落地**。**配重維持現狀，holdout 驗收次數已用掉一次，勿再重跑同一假說。**
- **fix(ui)**: BTC 儀表板**縮一列**。`quote` 區的「數據時效 即時 60s｜日線·地板·外部 …」
  與表頭第 3 行的「刷新週期 60 秒」講同一件事，合併到表頭（原寬 39 → 68，最壞情況帶
  逾時警示 84，仍在版寬下限 `2*_MIN_COL_W+2`=102 之內不撐寬版面）。
  儀表板原本剛好比終端機高一列，上下各被吃掉一行。
- **fix(ui)**: 「LINE 哨兵」那行**左右跑掉**。即時行情區標籤欄慣例為顯示寬度 **16**
  （現價／資金費率／升槓桿哨兵／熊底確認 D3 皆是），但 `"  LINE 哨兵      "` 實測 **17**
  ——`LINE` 是半形字母，**字面看起來與四個中文字等長、實際只有 15**，補 6 格就多一欄。
  改補 5 格。既有兩個版面測試只驗「幾行」與「多寬」、**沒有人驗標籤欄對齊**，故補測試。
- **fix(ui)**: 哨兵狀態行「週報 ｜馬丁」中間憑空缺一塊——`(x or "—")[5:]` 的 `[5:]`
  本意是把 `2026-08-26` 去年份成 `08-26`，套在 fallback `"—"` 上會切成空字串。
- **test**: 新增 9 支評估腳本（見架構區 tests 清冊）與 4 個回歸測試（2 個防止把
  「實證否決區」與未驗證的 6~25 段順手合併、2 個守住哨兵標籤欄對齊）。**502 passed**（原 498）。

### v3.45 (2026-08-25)
升槓桿哨兵抽出**單一真實來源** `core/leverage_window.py`，修三個會讓哨兵「該響時不響、
響了也說錯話」的缺陷，並新增熊底確認 D3 哨兵與 BTC_WATCH 終端機兩行摘要。
**真實部位數字一律只在 `config_private.py`／`DEFENSE_CONFIG_JSON` secret／vault，本檔與所有公開檔不列。**
- **fix(notify)**: **分批計數會被小反彈整組重置**（本次最嚴重）。回測 `D1_batching.py` 的
  gap 用的是**訊號日**索引——閘門暫時不成立的日子只是不計數、不重置建構；而 v3.44 實作用
  「日曆日 ＋ 開窗即 `lev_batches_sent=1`」，兩者不一致。實際後果：2018 那段窗口被 2~6 天的
  小反彈切成 7 截＝重置 6 次，**六批永遠投不完**。改為累計 `lev_signal_days`，關窗只暫停
  不歸零，連續關窗逾 `WINDOW_RESET_DAYS`=90 天才視為換一個熊市階段而重置。
- **fix(notify)**: **推播文案已過時**。舊文案寫「開新 2x 前確認：預估強平價 ≤ 當時價 × 0.5」
  與一整段 No.6 的去留指示——2026-08-24 已拍板改 2X 無額外保證金（強平價＝開單價 × 0.667）、
  且 No.6 已平倉。文案照舊等於在窗口真的開啟時給出錯誤的下單參數。已全數改寫並加上
  「開單後務必讀 App 實際強平價比對，差 > 1% 立即停止」（v3.65 改為「且無法解釋即停止」）。
- **fix(notify)**: `event is None` 同時涵蓋「窗口沒開」與「窗口開啟中但未到下一批」，
  會在窗口開啟時誤印「窗口未開」。兩者語意不同、不可共用文案，已拆成獨立分支；
  窗口未開時順帶用 `trigger_price` 印出「還差多少 % 到門檻價」。
- **feat(core)**: 新增 `core/leverage_window.py`——閘門、觸發價、分批推進、熊底低點、D3 判定、
  兩行摘要全部收在此處，純計算零 IO，供 LINE 哨兵與 BTC_WATCH 共用（詳見「架構」段）。
- **feat(notify)**: 新增 `maybe_send_bear_bottom_confirm_alert()`（熊底確認 D3）並掛進
  `__main__`。判準取 `_governance/PREREG-season-falsification.md` 的**預簽**定義：自最低點
  反彈 ≥50% 且距最低點 ≥90 天。回測三次熊底（限「自 ATH 已跌逾 30%」後才評判）中位延遲
  +99 天、**提早喊底 0/2**；而「站回 200 週均線」「自低點彈 30%」等快訊號提早 51~304 天、
  觸發價比真底高 40~197%（2026-05-10 就會喊底，之後還跌了三成）——**故不自創更快的條件**。
  觸發語意＝本輪熊市視為結束 → 升槓桿窗口可能不再開 → 馬丁的 USDT 該考慮換現貨。
- **feat(watch)**: `BTC_WATCH.py` 新增哨兵兩行橫向摘要，塞進「即時行情」區右側的閒置空間
  （不另開面板、不增加垂直高度）。判定隨日線每小時算一次而非每 60s 重算——那串
  argmax／布林遮罩／argmin 都是 O(n) 全表掃描（df 常態約 1500 列），放進 render 等於
  每小時白算 59 次。
- **fix(test)**: `tests/test_defense_ladder.py` 的 skip 邏輯把「`config_private.py` 不存在」
  與「存在但 `LIQ_BASE is None`＝無槓桿部位」混為一談，訊息寫「檔案缺失」但其實檔案在。
  拆成三態，且無部位時改驗**無部位的不變量**（`POSITION_USD` 須同為 None、階梯 `liq_after`
  須全為 0.0）——若有非 0 值，代表設定正在描述一個不存在的部位，必須擋下。
  同時修 `__main__` 直呼舊測試名（該函式已於 2026-08-21 改名，此處未同步）。
- **refactor(simplify)**: 收尾 `/simplify` 四角度平行審查後套用，**零行為變更**（已用舊
  pandas 寫法獨立重算對拍 ATH 天數／低點值／低點日期／距低天數四項，全部一致）：
  ①「自 ATH 跌逾 30% 後的最低收盤」原本在 `BTC_WATCH` 與 `daily_line_notify` 各手刻一份、
  30% 門檻硬編兩處，抽成 `find_bear_low()` 收進單一來源；②`d3_status` 的首參原名
  `close_series` 卻只讀 `[-1]`，害呼叫端得包 `[price]` 這種殼子，改為誠實的 `current_price`；
  ③`maybe_send_leverage_window_alert` 隔空 60 行的 `ok` 旗標改為就地 `if not _push(...): return`；
  ④`BTC_WATCH._sentinel_rows` 整段吞光一切的 `except Exception` 會讓欄位改名／常數搬家這類
  程式錯誤靜默消失，改為在每小時的日線刷新路徑印出原因。
- **test**: 新增 `tests/test_leverage_window.py`（11 項，零網路、數字全用顯假值），
  全套 **459 passed, 2 deselected**。`scripts/defense_config_check.py` schema OK、
  指紋與 Actions Secret 對拍一致（指紋不落公開檔，同 v3.43 既有政策）。

### v3.44 (2026-08-23)
幣本位網格 No.5（2x、強平距現價僅 −39%）已關閉改開 No.6（1x＋額外保證金，強平 −64.4%），
本版為 No.6 建立「升槓桿窗口哨兵」，補上「升槓桿條件達成但系統不會通知」的缺口。
**真實部位數字一律只在 `config_private.py`／`DEFENSE_CONFIG_JSON` secret／vault，本檔與所有公開檔不列。**
- **feat(config)**: 新增升槓桿窗口四常數 —— `LEVERAGE_AHR999_MAX = 0.40`、
  `LEVERAGE_MIN_DAYS_FROM_ATH = 300`、`LEVERAGE_BATCH_DAYS = 14`、`LEVERAGE_BATCH_COUNT = 6`。
  實證依據（Cow DB 三次熊底 2018/2022/2026）：單條 AHR999<0.40 首訊平均距真底 +31.4%，
  加上距 ATH ≥ 300 天閘門後改善到 +16.6%、進場後最深續跌由 −31.2% 改善到 −19.7%，
  且三次全部觸發零錯過。分批節奏回測 6 種方案，每 14 天 1/6（6 批）最佳（平均成本距真底 +12.4%）。
- **feat(notify)**: `scripts/daily_line_notify.py` 新增 `maybe_send_leverage_window_alert()`
  並掛進 `__main__` 每日主流程。三種推播：窗口開啟（關→開，發第 1 批指示）、
  窗口開啟中且距上批 ≥ 14 天（發第 N 批，至多 6 批）、窗口關閉（開→關，剩餘批次停止投入，
  回測顯示停止優於補完）。狀態與去重沿用共用的 `escape_alert_state.json` artifact。
  補回 `summary["ahr999"]` 與 `summary["days_since_ath"]` 兩欄位——AHR999 原本只算不外露，
  既有告警只有 `price <= ALERT_PRICE_LOW` 一個觸發點，升槓桿條件達成原本不會有任何通知。
- **decision(notify)**: 「資金費率持續負值」自哨兵**降級為人工加碼參考**。
  抓 Binance USDT-M 全歷史資金費（7,616 筆）回測後，它雖更準（+8.8%）但只能驗證 2 次
  （2018 熊底早於資料起點），且與距 ATH 閘門疊加會錯過本輪 → 不進自動閘門。

### v3.43 (2026-08-21)
1 BTC ROAD 防守階梯依派網 App 掛單詳情重算，並修補 P4 偵測器掛錯觸發點的缺口。
**真實數字一律只在 `config_private.py`／`DEFENSE_CONFIG_JSON` secret／vault，本檔與所有公開檔不列。**
- **fix(config)**: `DEFENSE_LADDER` 整表重算（私有來源）。兩台馬丁在高位連續止盈重啟，
  最後加倉價上飄到台股階觸發價之下，**執行順序因此反轉、台股改為打頭陣**；
  釋出量、加保後強平價、`LIQ_BASE`、`MART_TP_BASELINE` 與決策卡門檻同步連動。
  舊表整組作廢。已跑 `scripts/defense_config_check.py` 與 Actions Secret 對拍一致
  （指紋不落公開檔——取值空間有限有窮舉風險，同 `price_alert.yml` 既有政策）。
- **fix(alerts)**: `ALERT_PRICE_LOW` 經使用者複審**維持原值不跟漲**，自此與第 1 階觸發價解耦，
  語義改為「高於全部三階的獨立預警價」——留足台股 T+2 的賣股時間。
  `tests/test_defense_ladder.py` 守門判準由 `==` 放寬為 `>=`，並加守「警報須高於全部階梯」。
- **fix(notify)**: **P4 重啟偵測原本掛在錯的觸發點上**——`detect_mart_restart()` 只被
  `notify_defense_line()` 呼叫，而後者只在價格跌破警報價才執行，等於「要用防守階梯的那一刻，
  才發現階梯早就壞了」。實際後果：對帳基線失效一個多月無人知曉（價格從沒跌破警報價，
  偵測邏輯就從沒跑過），最後靠人工對帳才發現。改由
  `daily_line_notify.maybe_send_mart_restart_alert()` **每日驅動**，重啟後 24h 內告警；
  去重 key＝（對帳基線日, 已重啟馬丁名單），人工更新基線後可再次告警。
  **通則：偵測器的觸發條件不可與「它要保護的那件事」同時成立**（CLAUDE.md 陷阱 No.22）。
- **fix(security)**: `config_private.py.example` 的 JSON schema 範例**原本抄了真實防守數字**，
  2026-07-06 S-1 私有化只搬走 `config.py` 卻在隔壁公開檔的註解留了副本＝私有化做一半，
  本次改為顯假值（99999/88888/77777）。禁令入 CLAUDE.md 陷阱 No.21：
  `.example`／README／CLAUDE.md／測試檔／commit message 一律只寫假值，結構可真、數字不准真。
- **test**: `tests/test_alert_logic.py` 新增 6 項守新告警（無重啟不推、偵測不可用不炸、
  重啟推一次並記 key、同狀態不重推、更新基線後可再推、**已接進 `__main__` 主流程**）。
  全套 **448 passed, 2 deselected**。

### v3.42 (2026-08-12)
本 session 收尾的**零行為變更**整理（`/simplify`：四個角度平行審查 → 去重後套用）。
`stock_profile.py` 連改三輪留下的殘留為主，**未動任何配重、門檻、分位口徑**。
- **refactor(service)**: 新增公開 `fetch_quote_meta`，`scripts/stock_profile.py` 的 `_yahoo_meta`
  刪除改吃它。原本該檔跨模組 import 三個私名（`_session`／`_tw_candidates`／`_YF_CHART`）
  並複製一份候選迴圈——與稽核 W-7（watcher 曾直接 import `_vol_pctile`）同一個錯，
  service 端調 UA／timeout／`_RESOLVED` 語意時第三份不會跟上。
- **refactor(core)**: 分位公式收斂成 `relative_universal.midrank_pctile` 單一出口
  （`vol_pctile` 的股數分位與 `stock_profile` 的成交額分位原本各寫一份**逐字相同**的
  midrank，而兩個數字就並列在同一份報表上給使用者比較）。
- **refactor(core)**: 新增 `_vol_population`，`vol_pctile`／`vol_snapshot` 共用同一份母體。
  修掉兩件事：①`vol_snapshot` 原本先自己 `_vol_series` 一次、再呼叫 `vol_pctile` 又清洗一次；
  ②`n_pop` 原本用 `len(v) - window + 1` **第二條公式**推導母體筆數 —— 今天數值恰好相同，
  但 `vol_pctile` 的母體規則一改，watcher 畫面上「母體＝… N 筆」就會**靜默說謊**，
  而那行字的存在目的正是讓使用者相信母體。移除無任何消費端的回傳鍵 `ref_ma`（＝`ma/ratio`）。
- **fix(test)**: `test_momentum_json_omits_backtest_rejected_stance` 原本 monkeypatch 掉
  `time_series_momentum` 後**自己組一個 dict 再對它斷言**，完全沒執行到 `stock_profile`
  的任何一行——`momentum` 真把 stance 加回去它照樣綠燈，**是假證據**。
  抽出 `_momentum_block()` 讓這個「不准送出去」的不變量真的可測，並先斷言引擎本身確實
  產出 stance／label（否則「輸出沒有 stance」可能只是因為引擎根本沒產生它）。
- **clean(scripts)**: 死參數 `_climber_history(days=)` → 常數 `_CLIMBER_DAYS`（它是分位定義
  的一部分，掛成參數等於邀請呼叫端去傳）；SELECT 移除全檔無消費端的 `Dealer_BuySell`／
  `Short_Balance`（留著會讓人以為自營商與券資比有進評分）；魔數 `486` → `_BARS_2Y`；
  死變數 `sig`；`_coverage` 不可達的 `else None`；`_yahoo_meta` docstring 宣稱含 52 週高低
  （反向指引——52 週刻意改用日曆 365 天，見 `profile()` 註解）。
- **clean(term-ui/watcher)**: `_pack_segs` 空輸入守衛（該函式本來就回 `[]`）與 docstring 矛盾；
  框線補白的 `max(0, …)` 恆不觸發且在 `n_rows` 次迴圈裡重算同一值 → 提到迴圈外；
  `render()` 內 `snap` 曾在同一函式綁定兩次指兩件無關的事（量能快照／E3 訊號快照）→
  前者改名 `vol_snap`；`load_plans_cached()` 同一輪呼叫兩次各丟一半回傳值 → 合併成一次。
- **verify**: `pytest tests/ -q` → **420 passed, 2 deselected**（與整理前逐項相同）。
  另做**獨立對拍**（不使用被改的那套邏輯）：把整理前的 `vol_pctile`／`vol_snapshot` 原碼
  逐字抄成 `_old_*`，在 9 種長度 × 3 seed × 5 種資料形態（含 NaN／零量／定值序列／無 volume 欄）
  × window(1/3/5/20) × drop_last × ref_window 共 **4,384 組**上比對 → **位元級相同、0 筆不一致**。
  端到端實跑 `stock_profile.py 2330 --json` 通過（全史分位 0.9352／近 2 年 0.6821／
  逃頂 43／抄底 53，與整理前記載一致）。
- **審查發現但刻意未動（會改行為，需使用者裁定）**：
  1. **ATR 有兩份實作**。`stock_profile.short_term_traits` 自算 `tr.rolling(14).mean()`（SMA），
     但 `profile()` 上一行才跑完 `calculate_technical_indicators`，`core/indicators.py` 的
     `ATR` 是 pandas-ta 的 **Wilder RMA**；`core/risk.py` 檔頭正是為避免這種漂移而存在。
     → 同一支股票在 watcher 與 stock_profile 會印出**兩個不同的「ATR(14) x.xx%/日」**。
  2. **`fin_chg_pct` 口徑不一致**。repo 每一處都是**日**變化（`service/tw_chip.py:144`、
     `scripts/tw_calib_extract.py:54`〔校準正本〕、`tw_position_calib.py:80`、
     `tw_variant_backtest.py:76`「現役」，且 `relative_low_tw.py:52`／`relative_high_tw.py:198`
     的 note 明寫「融資餘額日變化」），但 `stock_profile._margin_chg` 是**近 5 日**變化
     （`m.iloc[-1]/m.iloc[-6]-1`），仍以同一個 key 餵給 `compute_relative_low_tw`——而抄底
     leverage 是滿分 40 的最強維、門檻 −1/−3/−5% 是在日變化上校準的。5 日累積變化分布較寬，
     等於系統性把該維推向高分，可能正是 `_low_position_note` 要處理的「leverage 單維獨大」成因。
  3. 其餘僅記錄：`price_source` 判斷仍落在消費端（service 缺 `resolve_live_price`，
     watcher 也各判一次）、chip bundle 的 key 與 `tw_chip.get_chip_bundle` 契約已漂
     （`yield` vs `yield_pct`、`foreign` vs `foreign_net`、tdcc `as_of` vs `date`）、
     `is_tw: bool` 未改用 `kind` 查表、climber DB 路徑解析全 repo 已有 6 份、
     窄終端機下 K 線圖仍是「先畫完再丟棄」。

### v3.42 (2026-08-12)
修掉 closer 審查標記的兩項口徑漂移。**兩項都改變分數，非零行為變更。**
- **fix（影響抄底 40 分維，已產出的報告因此作廢）**: `_margin_chg` 由「近 5 日變化」改為
  **真正的日變化**，且**兩筆相隔 > 5 天即回 None**（fail-loud）。
  該值直接餵 `compute_relative_low_tw` 的 `leverage` 維——抄底側**滿分 40 的最強維**，
  門檻 −1/−3/−5% 是在**日變化**上校準的（AUC 0.564，正本 `tw_calib_extract` 用
  `Margin_Balance.pct_change()`）。舊寫法踩兩層錯：①口徑本身不是日變化 ②更糟的是
  `dropna()` 會**把資料斷層吃掉**——climber 的 `Margin_Balance` 自 2026-07-10 起整段斷掉、
  只剩 07-31 孤立一筆（2026-08 起 13,652 列全 NULL），於是「近 5 個資料點」實際跨了
  **28 天**。實測衝擊：
  | | 抄底（修前） | 抄底（修後） |
  |---|---|---|
  | 2330 | 53「明確低估」（leverage 40/40「斷頭清洗」） | **13「🔴 無底部訊號」**（leverage 0/40 無資料） |
  | 6782 | 76「強力低估」（leverage 40/40） | **36「🟡 偏冷觀察」**（leverage 0/40） |
  這也解釋了 `_low_position_note` 一直警告的「leverage 單維獨大」——不只是配重問題，
  **輸入本身就是錯尺度**。寧可整維無資料，也不要靜默餵一個跨月數字假裝是日變化。
  ⚠️ **climber 的 `Margin_Balance` 資料斷層是 climber 管線問題**，本次未動 climber。
- **fix**: `short_term_traits` 的 ATR 改**讀 `calculate_technical_indicators` 已算好的
  `ATR` 欄**，不再自算。原本自算 `tr.rolling(14).mean()`（SMA）而 core 產出的是
  pandas-ta 的 **Wilder RMA** → 同一支股票在 watcher 與 stock_profile 印出兩個不同的
  「ATR(14) x.xx%/日」，而 `core/risk.py` 檔頭正是為了「避免公式在兩邊分別維護後漂移」
  而存在。修後三檔對拍 watcher `compute_atr_risk` 逐位一致（2330 2.7973%／6782 3.1640%／
  1101 2.2268%）。
- **test**: 新增 3 項（日變化非累積／跨斷層回 None 且容連假 3 天／ATR 只讀欄不自算）；
  `test_atr_and_intraday_amplitude_are_different_questions` 改寫為
  `test_gap_ratio_and_amplitude_measure_different_things`——ATR 已不是本檔責任，
  對它斷言等於在錯的層測試。`pytest tests/ -q` → **422 passed, 2 deselected**。

### v3.41 (2026-08-12)
`stock-evaluator` 第三輪驗收：**兩支 agent 均回報「無實質缺陷」，判讀口徑已收斂**；
補掉最後兩個 `--json` 結構缺口。
- **fix**: `radar.*.dims` 由**渲染字串**改為結構化 dict（`score`/`max`/`label`/`note`/`sub`）。
  原本存的是 `"20/30 背離 🔴 RSI+MACD 雙頂；RSI ⚪ 中性(53)"`，消費端要拿 20 與 30 得跨
  emoji 與全形分號剖字串——`--json` 宣稱結構化輸出，實際只是把終端排版塞進 JSON。
- **fix**: 帶出各維的 `sub`（維度自算的原始數值），順帶補掉**法人維的不對稱**：融資維有
  `chip.margin.fin_chg_pct` 數值欄，法人「+9% 均量」這個經 20 日均量正規化的比率卻只活在
  渲染字串裡 → 現在 `dims.institution.sub.ratio_pct` 有全精度值（9.234779…），可回溯、
  可跨日程式化比較。
- **fix**: 新增結構化 `momentum.returns_pct`（`momentum_rows` 是含對齊空白的預排版字串）。
  ⚠️ **刻意只給 rets、不帶 `stance`/`label`**：TSM 當訊號在 BTC 上已回測否決
  （`tests/momentum_backtest.py` 2026-07，無預測力、打不贏 B&H），`momentum_ref_rows`
  本來就刻意不掛燈號以免被讀成交易訊號——JSON 若把 stance 放回去，等於從後門把否決掉的
  東西送到消費端手上。
- **doc**: agent 定義 §四 標題「四個機械問題」→ 五個（v3.40 加了第 5 點卻漏改計數）。
- **test**: 新增 3 項（dims 結構化且帶 sub／momentum 不含被否決的 stance／render 讀結構化
  dims 後樣式不變）。`pytest tests/ -q` → **420 passed, 2 deselected**。

### v3.40 (2026-08-12)
`stock-evaluator` 第二輪驗收：活躍度指標換成平穩量測，＋9 項修正。
- **fix（我上一輪修錯方向）**: 活躍度主指標由「成交額分位」改為 **`turnover_ratio_5_60`
  （成交額量比）**。v3.38 把股數分位換成金額分位，理由是股數隨股價漂移——但**名目金額
  同樣漂移，只是方向相反**：2330 分年日成交額中位數 2016 38.3 億 → 2026 834.5 億
  （**21.8x**），expanding 全史分位讓近年天數天然落在高分位。實測 **2330 全史 94 vs
  近 2 年滾動 68，差 25 個百分點**（1101 對照組亦差 19），那一截是股價成長不是活躍度。
  → 主指標改用天生平穩的量比（自己比自己，分子分母同單位同期）與週轉率（無量綱）；
  新增 `turnover_pctile_2y`（滾動 2 年）；全史分位降級為「名目金額的歷史位置」參考欄。
  股數分位維持不動（Cow 台股量能維校準口徑 AUC 0.648，不可換單位）。
  agent 定義加**仲裁規則**：量比與分位矛盾時一律以量比為準（2330 量比 0.64x 縮量
  vs 全史分位 94 就是這個情況）。
- **fix**: 新增 `price_source`，比照 Cow service 層既有的來源追蹤慣例。驗收時 2330 的
  `price` 與 `prev_close` 恰好同值、漲跌 0.00%，**從輸出無從分辨是即時報價還是回退到收盤**。
- **fix**: 52 週高低由 `yq.tail(252)` 改為 **日曆 365 天**，並新增 `hi_lo_52w_basis` 標明
  「Yahoo 未還原、與即時現價同基準」。252「根」對台股是 54 週；不標基準則會被誤認為與
  技術面（climber 還原序列）口徑不一致。
- **fix**: 抄底的位置交叉檢查**下沉到引擎**（`radar.low.position_note`）——原本這道防線
  只寫在 agent prompt 裡，只存在於 prompt 的門檻遲早會被漏掉。leverage 維佔總分過半且
  52 週位置 ≥60% 時自動出警語。涵蓋率警語同步掛到 `radar.coverage_note`（原本只掛在
  活躍度那兩行，只看雷達區塊的讀者不會知道母體有缺漏）。
- **fix**: 移除語意曖昧的 `as_of`（與 `chip.as_of` 同名不同義，留著遲早再騙人一次），
  改用 `run_at`／`data_as_of`；`chip.institutional` 補 `unit`（climber 存的是**股數**，
  不標的話消費端無從分辨張/股/仟股）。
- **test**: 新增 3 項（量比平穩而全史分位飽和／位置交叉檢查只在單維獨大＋高位置才觸發／
  來源追蹤有印出）。`pytest tests/ -q` → **417 passed, 2 deselected**。

### v3.39 (2026-08-12)
`stock-evaluator` agent 首次驗收，修掉它抓到的六個缺陷。
兩支 agent（2330 新建卡／6782 複評）在乾淨環境跑，共回報 12 項、去重後 6 項成立且全修。
- **fix（阻斷級）**: `main()` 加 `sys.stdout/stderr.reconfigure(encoding="utf-8")`。
  Windows 中文主控台預設 cp950，印不出 🟢🟡🔴 → `UnicodeEncodeError`、exit 1、**零輸出**，
  `render()` 與 `--json` 兩種模式都炸。**開發期每次測試都習慣性前綴 `PYTHONIOENCODING=utf-8`，
  等於每次都繞過這個 bug**——要有人在乾淨環境跑才會現形。
- **fix（同 v3.36 的病再犯一次）**: 分位母體標示改用 `tech_from`/`tech_bars`，不可用
  `history_from`。分位真正算在 `tech_df` 上（台股＝climber、美股＝Yahoo），但 render 拿
  Yahoo 的起日去標 → 台股顯示「2016 起全史」，實際只有 400 根 **≈1.7 年**。
  同時把 `_climber_history` 的 `days` 400 → **3000**（涵蓋 climber 2016 全史，與台股量能維
  的校準口徑對齊）。**修完數字實質改變**：2330 活躍度 62 → 94 分位；6782 量能維 18/18
  「爆量見頂」→ 6/18「偏高」，逃頂總分連帶下修。
- **fix（新增 `tech_coverage`）**: 「X 起 N 根」字面為真卻**暗示連續性**——climber 的 6782
  首列 2021-01-13、893 根看似 5.6 年，實際 2021 年只有 1 列、2022 年 25 列，2023 才完整。
  涵蓋率 <90% 時畫面明示「涵蓋率僅 N%，母體沒有起始日看起來那麼長」。
- **fix（用固定文字冒充判讀）**: 移除 `render()` 裡一句**無條件**樣板
  「ATR 明顯較大＝波動主要發生在開盤那一跳」——它不看任何數字，對跳空僅 5% 的 6782 也照印。
  且兩數口徑不可相減（ATR 是 14 日**平均**、振幅是 60 日**中位數**，右偏分布下均值本就高於
  中位）。改為指向 `gap_over_2pct_ratio` 這個直接量測。agent 定義裡複製的同一條錯誤推論一併刪。
- **fix（假時間戳）**: `as_of` 是執行時鐘不是資料時間 → 新增 `run_at`／`data_as_of`，
  報表頭列同時標技術面、籌碼、TDCC 三個截止日並註明現價為即時（盤中同日 09:25 與 09:29
  實測現價 2,400 → 2,405，「同一天跑兩次同一組數字」只對收盤來源的欄位成立）。
- **fix（台股中文名）**: Yahoo 對台股回英文登記名（6782 → "Visco Vision Inc."），
  改為 climber `stock_list` 的中文全名優先、英文存 `name_en`。原本消費端要寫中文標題
  只能憑記憶翻譯，而規範明文禁止憑記憶陳述。
- **vault**: 個股評價報告改放 **`stock report\`**（與 `Literature Note\` 同層），檔名統一
  `YYYY-MM-DD 代號`。Literature Note 是知識（寫一次長期有效），個股評價是會過期的觀測
  快照，混在一起會稀釋知識層。`7a Obsidian操作語法` 的 3 系列因此**不新增 `3b`**（已回退）。
- **test**: 新增 4 項（母體標示來源／無條件樣板句已移除／三個資料截止日／涵蓋率警示與
  區間過短回 None）。`pytest tests/ -q` → **414 passed, 2 deselected**。

### v3.38 (2026-08-12)
新增個股評價資料收集器（台股／美股通用），供 `stock-evaluator` agent 使用。
- **feat(scripts)**: `scripts/stock_profile.py` —— 一支代號進、結構化 profile 出
  （`--json` 供程式消費）。**決定性資料收集在程式、判讀留給 agent**：同一支股票同一天
  跑兩次必須得到同一組數字，讓 agent 每次自己拼 SQL 會讓數字隨對話漂移、事後無從追。
  資料源分工：價格走 Yahoo（兩市場同一路徑）／台股技術面走 climber DB **Adj_Close**
  ＋估值籌碼 TDCC／美股僅 OHLCV（**無本地籌碼源，這是事實不是疏漏**）／型態呼叫
  climber `analyzers.panel_indicators` 純函式（兩市場共用同一份判定邏輯）。
- **fix**: 讀 climber DB 時 **open/high/low 與 close 一起乘 `Adj_Close/Close` 還原**。
  只換 close 欄會讓 `|high − close.shift()|` 這類跨欄比較吃到還原因子本身——2330 近 400 根
  的因子自 0.9744 漂到 1.0000，等於憑空生出最多 2.6% 的假跳空與假 true range。
  climber 自身 `build_price_panels` 只換 close，本檔刻意不照抄該混用。
- **新增「成交額分位」，與既有「股數分位」並列**：Yahoo volume 雖已還原股票分割，
  但**股數本身會隨股價長期漂移** → NVDA 分年日量中位數 2016 3.97 億股 → 2026 1.59 億股
  （同期收盤 1.7 → 195.7），股數分位顯示 **0 分位**（十年最低），讀起來像「沒人在交易」，
  實際日成交額 $26.3B 是全市場最活躍之一（**成交額分位 79**）。跨年代比較一律看金額；
  股數分位保留是因為它是 Cow 台股量能維的**校準口徑**（AUC 0.648），不可換單位。
- **刻意不做**：不輸出任何綜合「可炒性總分」。把未回測維度加權成一個分數會讓人以為它
  經過驗證（CONSTITUTION 8-12）。美股也不給雷達分數（2026-07-02 回測 50 檔三維
  AUC~0.5 近雜訊，Cow 已撤下該面板）。
- **test**: 新增 `tests/test_stock_profile.py` 9 項（兆元量級／USD 分級／成交額分位不受
  股數漂移影響〔幾何序列造「金額恆定但股數萎縮」〕／台美流動性門檻不共用／漲跌停欄美股須
  為 None 非 0／週轉率缺股數回 None／ATR 含跳空而振幅不含／融資欄缺失回 None）。
  `pytest tests/ -q` → **410 passed, 2 deselected**。

### v3.37 (2026-08-11)
K 線側欄疊均線（分市場天期）＋ watcher 韌性/限流修正 ＋ 量能分位校準對拍。
- **feat(term-ui)**: `_kline_panel_lines` 新增均線疊圖，天期/字元/顏色由常數單一來源
  （`mas` 參數可覆寫，函式內無硬編碼天期）。各線字元刻意都不同（`·` `-` `+` `=`），
  不是只靠顏色——`_enable_windows_ansi` 對舊主控台是靜默降級，那時顏色全失效。
  新增 `_ma_series`／`_ma_legend_segs`／`_pack_segs`／`_dw_ansi`／`kline_mas_for`。
- **feat(term-ui)**: **分市場均線組**（`kline_mas_for(kind)`）——台股 **5/20/60/240**
  （週/月/季/年線）、美股與幣對 5/20/200。理由見下方「研究」段：台股 243 根/年 →
  年線是 240 不是 200；季線 60 有 94% 的交易日落在近 30 日框內（MA200 只有 39%），
  是真的會跟價格互動的那條。`_print_with_kline` 新增 `mas` 參數，watcher 依 `kind` 傳入。
- **fix(watcher)**: **籌碼源故障不再中斷監控**。`get_chip_bundle` 原本在 `_fetch` 的
  try/except **外面** → TWSE/TPEx 一有連線問題就把例外丟給 `run()`，被當成「擷取失敗」
  走 transient 重試（整頁換成錯誤訊息、等 10 秒、fails+1），但那時價格/趨勢/量能/K 線
  全都是好的。抽出 `_refresh_chip` 吸收例外：**保留上一輪 `_chip`**（TWSE 是 EOD 檔，
  舊一天仍是真資料，畫面 `籌碼資料截至 as_of` 會如實顯示是哪天），說明欄加一行標註，
  下次日線刷新自動再試。以模擬 TWSE 逾時實測確認。
- **fix(watcher)**: **背景標的巡檢節流**。原本每 60s 主迴圈都把 watch_plan 其餘標的全掃
  一遍 → 本標的現價 1 發 + 背景 8 發 = 9 req/min ≈ **540 req/hr**（此 repo 有 Yahoo 429
  前例）。新增 `BG_QUOTE_SEC=300`／`BG_QUOTE_MAX=8`，降到約 2.6 req/min；代價是背景觸價
  最多晚 5 分鐘（本標的仍 60s）。同時修正 `[:9]` 先 slice 後 skip 的差一——改為**先剔本
  標的再取上限**，實際發數恆為 8（原註解宣稱「上限 8 檔」但本標的不在計畫內時會打 9 發）。
  巡檢邏輯抽成 `_background_events` 方法，節流與上限才驗得到（否則測試只能複製一份迴圈
  驗自己寫的副本）。
- **設計（有實證，非拍腦袋）**：
  - **疊圖優先序 K 棒 > 短天期 > 長天期**。同一格只放得下一個字元，K 棒永遠贏——被蓋掉
    就讀不出當天漲跌；均線的關鍵資訊本來就是它沒被 K 棒蓋住的那段（上方＝壓力、下方＝支撐）。
  - **框外均線不畫線，改在圖例標值＋乖離＋`↑`/`↓`**。實測 8 檔 × 10 年逐日，MA 落在近 30 日
    框內的比例：MA5/10/20 **100%**、MA60 94%、MA120 59%、**MA200 僅 39%**、MA240 34%。
    MA200 有六成交易日在框外，硬 clamp 到邊緣會讓「年線遠在下方 24%」看起來像
    「價格剛好站上年線」，是會直接害人誤判的假訊號。
  - **歷史不足以讓整段 n_days 都有值的天期整條略過**（畫半截會被讀成「均線從這天才開始」）。
- **fix(term-ui)**: `_print_with_kline` 的終端寬度判斷由固定 `W + 45` 改為**側欄實寬**
  （`W + 4 + max(_dw_ansi(chart))`）。疊上均線後圖例列可能比格線寬（長天期均線位數多），
  固定門檻會讓側欄溢出換行、整頁對齊全毀。面板寬度同步取「軸標籤+天數」與圖例列的較大者。
- **研究（回答「股市跟 BTC 的 MA 線是否不同」— 實測 Yahoo 10y 日線）**：
  **根/年台股 243、美股 251、幣 365** → **同一條 MA200 在股市涵蓋 9.6~9.9 個月、在幣市只有
  6.5 個月**；MA20 在股市 0.89 個月（台股正是「月線」）、在幣市只有 0.62 個月（不是月線）。
  台股慣例中期線其實是**季線 60 與年線 240**（243 根/年 → 240 才對應一年），200 是美股移植數字。
  → 台股組已改為 5/20/60/240，美股/幣維持 5/20/200。
  **同一個根因的潛在陷阱**：`watcher.py` 的 `win = df.tail(252)` 標成「52週高/低」，對股票
  正確（實測台股 54.0 週、美股 52.4 週）但對幣對只有 **35.9 週**（BTC 現行會顯示 97,861，
  真 52 週高是 126,198，差 29%，而這值直接餵給下面的「位置 %」）。目前不可達
  （`_build_monitor` 把所有幣對都送 `BitcoinMonitor`，`UniversalMonitor` 只收股票），
  **未修**，僅記錄於此——凡是拿固定根數當固定時長，對 24/7 市場一律會錯。
- **verify(calib)**: 重跑 `scripts/tw_volwindow_calib.py`（面板 4,466,012 列／2,079 檔／
  2016-01-04~2026-06-25，test swing high 37,908 含真頂 6,768）→ 逃頂 AUC 1日 **0.648**／
  3日 0.650／5日 **0.648**／10日 0.646／20日 0.638，抄底側全 ≤0.521，**與 v3.35 記載逐格相同**。
  另做**獨立對拍**（不使用產生 v3.36 修改的那套邏輯）：用校準面板資料直接比對 live
  `vol_pctile` vs 校準 `expanding_pctile`，18 檔最大差 **5.83e-04**，且每一檔的差都**恰等於
  1/(2n)**——即 midrank 與 `rank(method="max")` 的解析定義差，代表兩式在無 ties 下完全等價。
  → v3.36 的母體對齊確認落地，量能維門檻無需重訂。
- **test**: 新增 `tests/core/test_kline_ma.py` 11 項（右框線對齊／框內畫線／框外只給圖例＋
  箭頭／逐格對拍 K 棒不被蓋／歷史不足整條略過／`_dw_ansi` 不計色碼／圖例換行／終端過窄退回
  單欄／分市場天期／字元互異／台股四線仍對齊）＋ `test_watcher_stability.py` 6 項（籌碼失敗
  不拋出、保留舊 bundle、成功清旗標、背景上限與剔除本標的、節流窗、事件標記與 state 保留）。
  `pytest tests/ -q` → **401 passed, 2 deselected**。
- **verify**: 離線 render 端到端 —— 2330 台股側欄出現 `·MA5`／`-MA20`／`+MA60` 三條在框內、
  `=MA240 1,818 +31.7%↓` 框外只給圖例；模擬 TWSE 逾時後 `_fetch` 不拋、`_chip` 保留、
  說明欄出現「⚠ 本輪籌碼刷新失敗（TWSE 連線逾時），沿用上表日期資料」。

### v3.36 (2026-08-11)
量能分位母體對齊校準口徑 ＋ 幽靈零量列 ＋ 量比並列顯示。
- **fix(service)**: `fetch_ohlc` 預設 `rng` **2y → 10y**。量能見頂維的分位母體就是這段歷史
  （`vol_pctile` 拿最新值對整段排名），而校準它的 `tw_volwindow_calib` 用 **expanding 分位、
  面板自 2016-01-01 起**（`tw_variant_extract --min-date` 預設）→ live 只餵 2 年等於拿短記憶
  母體去套長記憶母體量出來的門檻（0.95/0.85/0.70）。使用者回報 6782 分位偏高，實查即此：
  同一筆近5日均量 648,800 股，**2 年母體 93.5 分位 vs 10 年母體 83.5 分位**、量能維
  **12/18 vs 6/18**（該股 2025 起量能結構性萎縮，分年日量中位數 2024 520,193 → 2025 213,181，
  2 年窗剛好只裝得下低量期）。價格類指標不受影響（MA/RSI/ATR 固定窗、52週高低取 `tail(252)`）。
  **不可改用 `rng="max"`**：Yahoo 靜默降頻（實測 2330 max 只回 320 根、中位間隔 31 天＝月線；
  6782 315 根＝週線），欄名照舊、量能分位會變成拿週/月量比日量。10y 實測全市場皆日線
  （2330/6509/2454/1101 各 2431 根、AAPL/NVDA 2512、BTC-USD 3653，中位間隔皆 1 天）。
- **fix(service)**: `fetch_ohlc` 把 Yahoo 的**幽靈零量列**（volume=0 但 OHLC 正常、當天實際有
  成交）轉 NaN。實測近 10 年 6782 1 筆（2026-07-10）／2454 4 筆／1101 7 筆／6509 9 筆，
  美股與幣對 0 筆（台股專屬）。轉 NaN 不刪列——價格那根是真的，MA/RSI/ATR 不該少一天；
  量能消費端皆 `mean()`（skipna）或 `dropna()`，NaN 不外溢。
- **fix(core)**: `vol_pctile` 的清洗抽出 `_vol_series` 單一出口，並修正順序為**先剔最後一根、
  再 dropna**（原為先 dropna 再剔）——上一項讓最後一根可能是 NaN，舊順序會在 `drop_last=True`
  時多砍一根已結算日。
- **feat(watcher)**: 量能改**分位＋量比兩行並列**。使用者拿「今日量 ÷ 近5日均量」
  （219,571 ÷ 648,800 = 0.34）去驗算分位並回報「應該是 33 分位」——兩者分母不同、不可互推
  （今日縮量與 5 日均量仍在歷史高檔可同時成立），而 v3.35 已修過一次標籤文字仍再被誤讀 →
  改成兩個問題各給各的數字。新增 `core.relative_high_tw.vol_snapshot`（純顯示不計分，與
  `vol_pctile` 共用 `_vol_series` 故畫面與計分不漂移），分位行改標**實際母體起日與筆數**
  （不再籠統寫「個股自身歷史」）。`ref_window=60` 是判讀慣例非校準值。
- **test**: 新增 4 項（10y 預設與 1d interval 鎖定／幽靈零量列轉 NaN 保留價格列／`_vol_series`
  順序含末根 NaN／量比與分位並存不可互推）。`pytest tests/ -q` → **384 passed, 2 deselected**
  （deselect 為既有 `yahoo` mark 預設不跑）。
- **verify**: 離線 render 實跑 6782 端到端 —— 現價 212.00、`最新日線 …（1455 根）`、
  `量能分位 近5日均量 648,800 股 → 83分位（母體＝2020-08-14 起每日的5日均量 1,432 筆）`、
  `量比 近5日均量 ÷ 近60日均量 2.06x｜今日 219,571 股 ＝ 近5日均量的 0.34x`，
  逃頂面板量能維 `6/18 量能 🟡 偏高 83分位`（改動前為 12/18 93 分位）。

### v3.35 (2026-08-10)
量能見頂維口徑修正：均量視窗校準 ＋ 盤中未結算日棒排除。
- **fix(watcher)**: 量能分位顯示行的說明「近期日均量比較」與實作不符（實際比的是**單日**量對
  歷史每日量的排名，不是跟均量比的量比倍數），照字面讀會誤解成 `vol/MA20`；已改為據實描述。
- **fix(core)**: `core/relative_high_tw.vol_pctile` 新增 `drop_last`、
  `compute_relative_high_tw` 新增 `forming_last`——live 盤中 Yahoo 日線最後一根是**今日進行式**
  （量只累積到當下），拿去跟歷史整日量比會系統性偏低。離線 render 實測：同一份資料盤中
  顯示 **0 分位**（假的「量能極冷」），排除後 40 分位。量能見頂／量價背離／法人均量三個吃
  「量」的維度改用已結算日；價格類維度仍用進行式那根（當下價語意本就該即時）。
  回測/校準腳本不傳新參數 → 預設關閉，**PiT 口徑與既有回測一致**。
- **fix(service)**: `is_daily_bar_forming` 新增 `is_crypto`（UTC 日界、不看交易時段）。原本對
  幣對套美股時段，每天有 17.5 小時把仍在累積的今日棒當成已結算，量能修正等於沒生效。
- **calib(core)**: 新增 `scripts/tw_volwindow_calib.py` — 量能維均量視窗掃描（2079 檔／446 萬列／
  swing-only OOS≥2024，方法沿用 `tw_variant_backtest`）：逃頂 AUC 1日 **0.648**（＝FINDINGS 記載
  的現役數字，交叉驗證口徑一致）／3日 0.650／5日 0.648／10日 0.646／20日 0.638，抄底側全
  ≤0.521 無雙向混淆。→ `VOL_WINDOW=5` 拍板：**與單日判別力等價但判讀更穩**（單日一根爆量即
  跳滿格、隔天掉光），不取名目最高的 3 日（+0.002 屬雜訊，挑峰值即過擬合）。
  分位改用 pandas 原生 `expanding().rank(method="max", pct=True)`（取代原版 `expanding.apply`
  的 Python callback），已對排序後前 3 檔逐列比對原版，max diff **0.00e+00**；面板常數
  （路徑/split/反向門檻/swing 窗）直接 import `tw_variant_backtest`，不複製字面值。
- **test**: 新增 6 項（均量視窗平滑單日爆量、drop_last 三情境、盤中不提前計分、幣對 24/7
  forming 兩例）；`pytest tests/core tests/test_ohlc_universal.py tests/test_watcher_stability.py
  tests/test_signal_parity.py -q` → **239 passed**。
- **verify**: `scripts/tw_position_calib.py` 以新舊定義各重跑一次（194 檔／75,352 樣本、同樣本）
  確認維度定義變更未翻轉既有結論：桶級 pos_mid vs fwd60_mean 等級相關 IS −0.29→−0.27、
  OOS +0.27→+0.30（差異雜訊級）→ 倉位建議的**「未擬合（專家設定）」標籤維持不變**。
- **refactor**: 上述改動的品質收尾（**零行為變更**，四角度審查後套用）——`_avg_vol` 自
  relative_high_tw/relative_low_tw 兩份逐字拷貝收斂進 `relative_universal.avg_vol`；
  `_score_volume_high` 移除從未使用的 `row` 參數；量能維 note 抽 `_VOL_NOTE` 單一來源、
  `VOL_WINDOW` 移到檔頭常數區；`is_daily_bar_forming` 幣對分支併回單一出口（`is_crypto`
  即「條件 (a) 恆真」）並註明 `is_tw`/`is_crypto` **互斥**；`compute_relative_high_tw`
  docstring 更正為**三個**吃量維度（原寫兩個，漏記 institution 的均量分母）。
  校準腳本 AUC 表重跑重現（1日 0.648／3日 0.650／5日 0.648／10日 0.646／20日 0.638），
  全套件 `pytest tests/ -q` → **379 passed, 2 failed**（既有紅燈：`test_market_data.py`
  兩支 yfinance 受公司 IP 429 限流，未 import 本次任何模組）。

### v3.34 (2026-07-07)
稽核批 4 收官（C-16/C-17/C-18/C-19）＋ S-1 生產環境修復。
- **fix(security)**: GitHub Actions workflow（`price_alert.yml`/`daily_line_notify.yml`）
  漏了把 Repository Secret `DEFENSE_CONFIG_JSON` 實際傳給 Python 腳本的 `env:` 宣告
  （Secret 設定本身不會自動變成 process 環境變數）——S-1 私有化落地後首次上線失敗的
  真因，補上 `env:` 宣告後兩支 workflow 皆 `workflow_dispatch` 重跑驗證成功。
- **fix(collector)**: `collector/btc_price_collector.py`（C-16）——增量起點
  `fetch_start_ms` 改回 `last_ts`（重抓最後一根），修復「每日 01:00 UTC 排程時點
  永久凍結成形中 K 線」的結構性 bug；一次性歷史回補腳本
  `tests/c16_frozen_kline_backfill.py` 掃出並修復 73 根凍結壞棒（2026-06 批出現
  volume 0.26→1821 的戲劇性修正，證實確為壞棒）。
- **fix(data)**: `service/historical_data_manager.py` 的 `_df_from_sqlite`（C-17）
  不再強制把所有欄名轉小寫，只正規化 index 欄（相容 yfinance `Date`/`date`）——修復
  資料欄（如 `fundingRate`）大小寫被強制改寫，導致快取一旦成功寫入、消費端全部讀不到，
  且第二輪增量 concat 產生大小寫分裂雙欄、`to_sql` 寫回觸發 SQLite
  `duplicate column name` 崩潰的三重病。`service/onchain.py:fetch_aux_history`
  補上 httpx/Bybit/OKX 補救路徑成功後主動回寫 SQLite 快取（ccxt 路徑目前所有環境皆
  卡死，快取表過去從未真正落地磁碟）。
- **fix(collector)**: Binance K 線抓取補齊 `< end_ms` 年界過濾（C-18，與 Kraken 分支
  對齊，避免年檔尾根跨入下一年重複）；Kraken 2013-2016 回補文件誠實化＋
  `--from-year` 預設改 2017（C-19，Kraken OHLC 端點實測只回最近約 720 根、無法深翻
  歷史，程式碼保留但不再預設觸發）。
- **test**: `tests/test_market_data.py` 新增 2 項回歸測試重現並驗證 C-17 病 2/病 3；
  全 repo 358 個非網路測試通過（`pytest tests/ -q -m "not network"`）。
- 詳見 `Github\_governance\AUDIT-data-internals-batch4.md` C-16/C-17/C-18/C-19。

### v3.33 (2026-07-06)
四季論 v2 十二象限二維狀態機（`season_v2_design.md`，衝刺清單 B1）——結構性根治
C-2（v1 在「時間入秋、市場未確認」誤出熊底預測）。**本次為背後開關落地，`config.
SEASON_ENGINE` 預設維持 "v1"，v1 行為零改動；v2 已完整可用但回放對照後不建議
現在採用。**
- **feat(core)**: `core/season_forecast.py` 新增 `_derive_market_axis`（市場軸
  M：bull/mid/bear，3 日防抖，dd/up 在門檻邊界抖動時不反覆翻轉）、
  `derive_effective_state`（十二象限查表：(時間軸T,市場軸M)→forecast_type/
  eff_season/conf_cap/note，模組層 assert 保證 12 格無遺漏）、`_resolve_ath_ref_v2`
  （廢除 v1 的 best_cycle_ath>current×1.05 全域魔數，改依 M 軸與 T-spring 左尾
  情境判斷）。新增 `forecast_type="observe"`（不出目標價，寧可不預測不出錯錨）。
- **feat(config)**: `SEASON_ENGINE: str = "v1"`（受保護設定，切換需回放對照後裁定）。
- **fix(consumers)**: 消費端盤點（憲法第14條）——`handler/tab_macro_compass.py`
  的 `_render_forecast_chart`、`scripts/daily_line_notify.py` 的 `get_decision_data`
  補 `forecast_type="observe"` 防護（target_* 為 None 時原本會 TypeError 崩潰）；
  `core/relative_high.py` 原生已安全（既有 `if fc.get(...)` truthy 檢查天然涵蓋）。
- **test**: `tests/core/test_season_v2.py` 24 項全綠（十二象限逐格、防抖 2 例、
  C-2 重現例：month 26 近 ATH 上漲中，v1 誤判 bear_bottom、v2 正確判 bull_peak/
  summer_ext 且 `ath_ref is None`）。
- **驗證(回放對照)**: `tests/season_v2_replay.py`（2018-04~2026-07，2,992 天，
  15 秒）——三條驗收準則僅 1 條乾淨通過（切換次數 27<78，防抖確實降低翻轉）；
  差異集中度與 2022 FTX 熊底一致性兩條未乾淨過，**發現 v2 十二象限表對「深熊
  嚴重度分級」有結構性缺口**（v1 三層 -10%/-20%/-30% 門檻 vs v2 二元 M 軸，
  972/1,379 差異天源於此，非設計文件命名的目標格）。刻意不回頭調參數讓準則
  「看起來過」——詳細分析與建議見 `season_v2_replay_findings.md`。
  全 repo 回歸 358 passed（唯一失敗仍為既有 yfinance 網路環境問題）。

### v3.32 (2026-07-06)
稽核批3/批4收尾（`20260704plan_watcher稽核.md`）：C1 拍板落地＋剩餘 W 項全清。
- **feat(watch)**: **C1** 撤下 `watcher.UniversalMonitor` 的美股/非台股逃頂/抄底通用軸面板
  （曾以 `relative_high_us`/`relative_low_us` 純 OHLCV 實作，2026-07-02 家用網路回測 50 檔
  三維全近雜訊 AUC~0.5，權重從未獲實證）——非台股標的統一走 stance-only 分支（同「台股籌碼
  未就緒」的既有 fallback），module docstring 描述的「非 BTC 標的看不到逃頂/抄底」重新對齊實作
  （W-8 文件漂移隨 C1 一併消除，不需額外改字）。
- **fix(watch)**: **W-4** 52 週高/低改用 `high`/`low` 欄（含盤中影線），原用 `close` 極值
  僅為「52 週收盤高/低」、口徑較窄，與一般理解不符。
- **refactor(core)**: **W-7** 抽新模組 `core/term_ui.py`，收納畫框/排版/面板組裝/K 線側欄/
  可中斷等待共 29 個 helper（`_bar/_dw/_row/_edge/_title/_panel/_panel_trend/_panel_stance/
  _wrap_display/_panel_block/_pair_lines/_print_with_kline/interruptible_wait` 等）——原本
  `watcher.py` 直接綁死 `BTC_WATCH` 內部私名，BTC_WATCH 任何整形都可能靜默破 watcher。
  `BTC_WATCH.py` 保留 `from core.term_ui import (...)` re-export shim（純位置移動、零邏輯改動，
  identity 驗證 `BTC_WATCH._bar is core.term_ui._bar` 等 29 項全 pass）；`watcher.py` 改直接吃
  `core.term_ui`（不再透過 BTC_WATCH 間接依賴，`_atr_risk_rows` 同步改直接吃 `core.risk`）。
  `core/relative_high_tw._vol_pctile` 升公開名 `vol_pctile`（舊名保留 alias）。
- **test(watch)**: **W-9** 新增 `classify_symbol` 參數化測試 14 例（2330/00878/6509/2330.TW/
  QQQ/BRK.B/BF.B/btcusdt 小寫/BTC/BTC-USD/XBTUSD/ETHUSDT/SOL-USD/ETHUSD，含空字串例外與
  crypto 欄位斷言）。
- **fix(service)**: **W-10** `classify_symbol` 美股 class share 代號（`BRK.B`/`BF.B`）現轉換
  `.`→`-` 給 Yahoo（`BRK-B`/`BF-B`），原樣傳入永遠 404「無資料」。
- **驗證**: `core/term_ui.py`＋`BTC_WATCH.py`＋`watcher.py`＋`core/relative_high_tw.py` 語法/
  import 全過；shim 29 個名稱 identity 檢查全 pass（比視覺對照更強——證明搬移後執行的是
  同一份程式碼物件，行為不可能改變）；全 repo 回歸 334 passed（新增 14 例，唯一失敗仍為既有
  `test_market_data` yfinance 網路環境問題，與本次改動無關）。

### v3.31 (2026-07-05)
K 線側欄擴及 watcher `UniversalMonitor`（台股/美股/非 BTC 幣對之外的通用分支）：v3.29 只有 BitcoinMonitor 有側欄，實跑 `python watcher.py` 進台股/美股才發現通用分支自己逐行 print、沒接側欄。
- **refactor(watch)**: 抽共用函式 `BTC_WATCH._print_with_kline(left, W, df, n_days, enabled=True)`（左欄整頁字串陣列＋日線 df → 右接全高 K 線側欄；終端機寬 < W+45、資料不足或 enabled=False 時退回原樣逐行印），BitcoinMonitor.render 尾端原內嵌拼接區塊改呼叫之，**單一來源**杜絕兩 Monitor 對齊邏輯漂移。
- **feat(watch)**: `watcher.UniversalMonitor.render()` 由逐行 print 改為收集 `left` 陣列後呼叫 `_print_with_kline`（近 30 日日線側欄，沿用 `BitcoinMonitor.KLINE_DAYS`）；import 改用 `_pair_lines`（回傳陣列版）。
- **cleanup**: `_print_pair` 在 watcher 改用 `_pair_lines` 後全 repo 無消費者 → 移除（對齊說明併入 `_pair_lines` docstring）。
- **驗證**: 實跑真實資料——QQQ（美股）42 列、2330（台股含籌碼）50 列、BTCUSDT（回歸）48 列，整幀可見寬度各自全等且側欄正常；`py_compile` ＋ `tests/test_wrap_display.py`／`test_atr_risk.py` 6 passed。

### v3.30 (2026-07-04)
watcher 波段執行可靠度批次：交易計畫檔＋警戒引擎＋觸發/執行日誌（提醒層三件套），加上深稽核修正批 1/2（穩定性＋效率）。watcher 定位明確化：**提醒層不是下單層**（TWSE 免費源延遲 ~20 分鐘，支援日級波段擇時、不支援當沖；停損實際保障靠券商條件單）。
- **feat(watch)**: E1 交易計畫面板——新增 `core/watch_plan.py`（TradePlan 驗證/R 計算/過期判定，mtime 快取盤中改檔下輪生效）；UniversalMonitor 新增「交易計畫」框（進場區/停損/目標距現價 %＋風報比 R）；`watch_plan.json` 入 .gitignore（公開 repo 不入庫個人部位計畫），附範本 `watch_plan.example.json`。
- **feat(watch)**: E2 警戒引擎——新增 `core/watch_alerts.py`（觸價：入進場區/破停損/達目標，各自獨立武裝＋遲滯防抖 0.5% 重武裝，pattern 沿用 scripts/price_alert.py；訊號變化：composite action_key 同 key 去重）；本地響鈴（winsound/終端 bell）＋畫面警戒橫幅；**背景多標的**：每輪順帶檢查 watch_plan 其餘標的觸價（≤8 檔），盯一檔不漏他檔。LINE 推播明確不做（v1）。
- **feat(watch)**: E3 觸發/執行日誌——事件自動落 `logs/watch_journal.jsonl`（含觸發當下 trend/逃頂/抄底/action_key 快照）；`interruptible_wait` 新增 `e` 鍵（'exec'）→ UniversalMonitor 記「已依計畫執行」後繼續監控不中斷（BitcoinMonitor 忽略）。「計畫→觸發→執行」三段留痕供週末對帳。
- **fix(watch)**: 稽核批1 穩定性（W-1/W-2/W-5）——代號打錯（`RuntimeError` 無資料=永久失敗）直接回代號選單，不再無限 10s 重試；暫時性失敗連續 3 次自動回上層，重試等待改 `interruptible_wait`（b/q 可用，原 `time.sleep` 期間按鍵失靈）；每小時日線刷新失敗且有 <1h 快取時退回舊快取＋畫面標註「沿用 X 分鐘前快取」（原整頁被錯誤訊息取代）、5 分鐘後再試；prompt Ctrl+C/EOF 乾淨結束。
- **perf(service)**: 稽核批2 效率（W-3/W-6）——`ohlc_universal` 新增 `_RESOLVED` resolved symbol 快取（上櫃股解析一次後直打 `.TWO`，實網驗證：第 1 次 [.TW,.TWO]→第 2 次 [.TWO]）；`_session` 改模組級 lazy 單例（60s 輪詢連線重用）。
- **測試**: 新增 5 檔 39 測試全綠（`test_watcher_stability` 9／`test_ohlc_universal_cache` 4／`tests/core/test_watch_plan` 13／`test_watch_alerts` 8／`test_watch_journal` 5，全 mock 不打網路）；全 repo 回歸 85＋158 passed（唯一失敗 `test_market_data` 為公司網路封鎖 yfinance 之既有環境問題，模組未觸碰）。實跑驗證：錯字代號/QQQ/6509 上櫃/觸價警戒/日誌落檔五情境。
- **稽核**: watcher.py 深稽核 10 發現（3中7低）與批 3/4 待辦見 `Obsidian\Github\Cow\20260704plan_watcher稽核.md`＋`20260704plan_watcher波段執行.md`；批3（C1 撤美股面板＋W-8/W-4）等 7/7 清潔批、批4（term_ui 抽離＋測試補強）排 M-5 同期。

### v3.29 (2026-07-04)
BTC_WATCH 儀表板右側新增全高 K 線側欄（近 30 日日線、綠漲紅跌），一眼對照評分與價格走勢。
- **feat(watch)**: `_kline_panel_lines`（K 線框線面板：每日 1 字元欄位、實體█/影線│、y 軸 4 刻度、x 軸起訖日期）＋ `_kline_column`／`_fmt_axis_price`（軸標籤依價格量級調小數位，非 BTC 小額幣種不會顯示成 0）。資料直接用既有 `_daily_cache` 切最後 `KLINE_DAYS=30` 筆，零額外網路請求。
- **feat(watch)**: ANSI 顏色（Windows 主控台以 ctypes 開 `ENABLE_VIRTUAL_TERMINAL_PROCESSING`，失敗靜默退化為無色）。色碼刻意不進 `_dw`/`_row` 版寬計算——在量好純文字寬度後才包住字元，避免 escape 字元撐壞框線對齊。
- **refactor(watch)**: `render()` 由逐行 print 改為先收集 `left` 陣列再與 K 線逐列拼接；左欄空白分隔列/尾列補滿至框線實寬（`_row`/`_edge` 為 W+2）再接側欄，否則該幾列 K 線會縮到最左。抽 `_pair_lines`（回傳陣列版），`_print_pair` 簽名不變、`watcher.py` 零改動。
- **兼容**: 終端機寬度 < W+45、日線不足 30 筆、或極簡模式時側欄自動消失，退回原單欄畫面；已實跑真實資料驗證整幀 48 列可見寬度一致，`tests/test_wrap_display.py`＋`test_atr_risk.py` 6 passed。

### v3.28 (2026-07-04)
修正防守通知文案錯置（治理稽核 C-1【高】）：舊文案寫死過時計畫，與實際防守表（哪一階關哪台機器人、對應強平價）不一致——經 vault 正本重新驗算後修正三階推移表全部數字。
- **feat(config)**: 新增 `DEFENSE_LADDER` 三階防守推移表（單一真實來源；數字正本＝vault「1b 1 BTC ROAD.md」，驗算＝「1b 馬丁格爾數學稽核」；**2026-07-06 起真實數字移至私有來源，見 config_private.py.example**）。含 2026-07-04 拍板的三規則：防守為**條件式**（每階執行前看 `final_low`/`ensemble_low`）、第 3 階（關馬2）僅當模型熊底超過門檻才執行、**馬丁止盈重啟即本表作廢**（新最後加倉價＝新起始價×0.659，整表重算）。
- **feat(alerts)**: `ALERT_PRICE_LOW` 對齊馬1最後加倉價（警報即行動訊號，急跌時第 1 階須觸價即做）。
- **refactor(notify)**: `notify_defense_line` 文案改由純函數 `build_defense_message` 從 `DEFENSE_LADDER` 動態組裝，依現價標各階 🔴已觸發/⚪未觸發，並帶條件式與重啟作廢提醒；數字不再寫死於通知層。
- **test**: 新增 `tests/test_defense_ladder.py` 5 項守門（逆合約公式逐階自洽 <0.5%、門檻＝第 1 階、階梯單調、文案完整性＋舊錯誤數字不得復發、標記跟價），**5 passed**；dry-run 文案與 vault 防守表逐格吻合。

### v3.27 (2026-07-03)
台股逃頂/抄底雷達依 2026-07-02 全市場 swing 回測結果（`scripts/tw_universal_backtest.py`，2080 檔 out-of-sample≥2024）重配已校準權重，並移除回測證明為雜訊/反指標的維度。**美股權重（50/30/20）刻意不動——回測三維全近雜訊，維持專家值。**
- **feat(core)**: 逃頂 `relative_high_tw.py`（v0.4→v0.5）：量價背離 swing 逃頂 AUC 0.566（>0.55）轉正式權重 5→8、移出 `UNFITTED_DIMS`；結構轉折 AUC 0.483（雜訊/微反）移除不計分（純函數仍在 `relative_universal` 供美股框架用）。核心六維內部分級不動，`UNFITTED_DIMS_HIGH_TW=()`。
- **feat(core)**: 抄底 `relative_low_tw.py`（v0.3→v0.4）三項處置：大戶吸籌（TDCC）AUC 0.422（方向反、比亂猜差）整維移除（同 Hash Ribbons 邏輯，不留反指標計分，刪 `_score_tdcc_low`）；量價背離/結構轉折抄底 AUC 0.500/0.516（雜訊）移除。釋出的 15 分用 `rescale_dim` 重配給最強兩維：槓桿清洗 30→40、技術回穩 25→30（不動 `_score_*` 內部分級）。四維重回總分 100，`WEAK_DIMS_LOW_TW=(institution,valuation)`、`UNFITTED_DIMS_LOW_TW=()`。
- **feat(watch)**: `watcher.py` 兩個 `_panel` 的 dims tuple 同步（逃頂去 structure、抄底只剩 leverage/technical/institution/valuation）；台股 note 改 v0.5 誠實化、美股 note 改「已回測（50 檔）三維全近雜訊、專家權重僅參考未獲實證」。
- **test**: `tests/core/test_relative_tw.py` 三案更新（抄底 leverage 40/technical 10/移除 tdcc 斷言、`test_weights_sum` 改逃頂 108・抄底 100、疊加 clamp 測 vol_price max 8/移除 structure）。`pytest tests/core/ tests/test_momentum.py` **129 passed**。
- **refactor(simplify)**: 補修兩處漏改的函式 docstring（`compute_relative_high_tw` 八維→七維、`compute_relative_low_tw` 七維→四維）；**本次不含任何評分權重數字變更以外的行為改動**。

### v3.26 (2026-07-02)
watcher 面板誠實化：移除已回測無效的 Hash Ribbons 參考訊號、過去報酬列拿掉誤導性燈號，並統一台股/美股逃頂抄底面板為「名稱 燈號 描述」讓燈號對齊生效。**本次不含任何評分權重變更。**
- **refactor(radar)**: 移除 Hash Ribbons 參考訊號（`tests/relative_ref_signals_backtest.py` 2026-07 回測投降強度 AUC=0.359、方向反/無效，且顯示「🟡 礦工投降中→打底醞釀」本身即那個被證明方向相反的訊號，無中性事實價值、易誤讀成偏多）：刪除 `core/relative_low.py` 的 `_hash_ribbon_read`／`reference_low_signals`、`compute_relative_low` 的 `hashrate_hist` 參數與 `reference_signals` 輸出鍵；`BTC_WATCH.py` 刪 `_ref_rows`／import／`ext["hashrate_hist"]`／`render` 的 `ref_low` 參數與插入。**礦工電費硬地板路徑（`fetch_hashrate_history_ths`→`compute_all_bottom_estimates`）保留不動。** MVRV-Z 仍為已驗證正式計分（見 v3.24），不受影響。**勿再加回 Hash Ribbons。**
- **feat(watch)**: `core/momentum.momentum_ref_rows` 標籤從「〔動能·參考·已回測無效〕…→🔴空頭動能」改為純事實「過去報酬  3M .. 6M .. 12M ..」，拿掉燈號與「多/空頭動能」判讀——TSM 當訊號在 BTC 上已回測否決（`tests/momentum_backtest.py`），掛燈號會被誤讀成看空交易訊號；過去報酬本身是中性事實，排版比照 quote 區其他讀數列（值起於第 16 欄對齊）。
- **feat(watch)**: 台股/美股/通用逃頂抄底面板全 label 加名稱前綴（背離／RSI／PE／PB／量能／融資／法人／散戶／大戶／量價／結構，含「無資料」分支），與加密面板一致，讓 `_split_name_light` 燈號對齊生效——涉及 `core/relative_universal.py`、`core/relative_high_tw.py`、`core/relative_low_tw.py`，**僅動 label 字串、所有評分權重與門檻不變**。
- **feat(scripts)**: 新增離線校準腳本（非 pytest）`scripts/tw_universal_backtest.py`（台股通用維 swing AUC，已實跑驗證）、`scripts/us_universal_backtest.py`（美股三維校準，需家用網路跑 Yahoo）。
- **test**: `tests/core/test_radar_reference.py` 刪 3 個 Hash Ribbons 測試 + 清 import；`tests/core/test_relative_universal.py` 兩處精確比對字串更新（「量價 ⚪ 資料不足」「結構 ⚪ 資料不足」）。`pytest tests/core/ tests/test_momentum.py` **129 passed**。

### v3.25 (2026-07-02)
台股/美股 watcher 儀表板新增 3 種相對高低點判斷方式（量價背離、即時成交量+週轉率、結構高低點），並新建純 OHLCV 通用軸供美股逃頂/抄底補齊。
- **feat(core)**: 新增 `core/relative_universal.py`（通用逃頂/抄底子訊號單一真實來源，純 OHLCV 零網路）：`score_volume_price_top/bottom`（量增價縮＝出貨／量縮價增＝賣壓竭盡）+ `score_structure_top/bottom`（複用新公開函數 `core/divergence.detect_swing_structure` 判斷 HH_HL/LH_LL/mixed 波段結構）+ `rescale_dim`（子維分數按比例縮放疊加進其他框架）+ `high_meta_ladder`/`low_meta_ladder`（5 級門檻階梯共用）。全數規則式、尚未回測校準，比照台股既有 `WEAK_DIMS_*_TW` 方法論先以疊加/低權上線。
- **feat(core)**: 台股 `relative_high_tw.py`（v0.3→v0.4）／`relative_low_tw.py`（v0.2→v0.3）疊加 `vol_price`/`structure` 兩維，**刻意不動既有六/五維的已回測校準權重**（理論總分 108/110，`compute_relative_*_tw` 內部 clamp 100）；抄底側原本完全沒有量能維度，這維補上此缺口。
- **feat(core)**: 新建 `core/relative_high_us.py`／`relative_low_us.py`（v0.1，美股個股槓桿/法人/IV 無免費源，改用純 OHLCV 三維：技術背離 50 + 量價背離 30 + 結構轉折 20）；`watcher.py` 美股分支從此有逃頂/抄底面板（原本僅趨勢軸）。技術維度複用 `relative_high_tw._score_technical_high`／`relative_low_tw._score_technical_low` 並以 `rescale_dim` 換算到宣告 max（見下方 fix）。
- **feat(service)**: `service/ohlc_universal.fetch_live_quote` 新增回傳 `volume`（Yahoo v8 chart `meta.regularMarketVolume`，同一次請求內零額外網路成本）；新增 `service/tw_chip.get_shares_outstanding`（TWSE OpenAPI `t187ap03_L`，上市查無 fallback TPEx `mopsfin_t187ap03_O`，日快取 TTL 86400s）供台股週轉率＝即時成交量÷已發行股數計算。`watcher.py` 新增即時成交量／週轉率／量能分位顯示列。
- **fix(core)**: `relative_high_us.py`／`relative_low_us.py` 的 `technical` 訊號原本直接塞進 `signals` 未經 `rescale_dim` 換算——`_score_technical_high/low` 固定回傳 `max=30/25`，但 `WEIGHTS_HIGH_US/LOW_US` 宣告 `technical=50`，導致實際可得分上限被鎖在 80/75 而非宣稱的 100（simplify 階段程式碼審查發現，非 mock 測試漏抓）。已補 `rescale_dim` 修正，與 `vol_price`/`structure` 處理方式一致。
- **refactor(simplify)**: `core/relative_universal.py` 的 `score_structure_top/bottom` 合併為共用核心 `_score_structure(kind=...)`（比照 `core/divergence._detect(kind=...)` 手法，消除鏡像複製）；`_nan()` helper 去重複（`relative_high_tw.py`/`relative_low_tw.py` 改 import `relative_universal._nan`，移除各自的重複定義與多餘 `import math`）；TW/US 四個 `*_meta()` 函式的 5 級門檻/顏色階梯本就刻意一致，抽出 `high_meta_ladder`/`low_meta_ladder` 共用（僅最高分那句操作建議客製）；`watcher.py` 抽出 `_composite_panel()` 消除 TW/US 分支完全重複的三軸 composite 操作面板組裝邏輯。
- **test**: 新增 `tests/core/test_relative_universal.py`、`tests/core/test_relative_us.py`、`tests/test_tw_chip_shares.py`（後者全 mock，`get_shares_outstanding` 真實網路呼叫本次未驗證，見下）；`tests/core/test_divergence.py` 加 `detect_swing_structure` 測試。全套 **233 passed / 2 failed**（2 failed 為 `tests/test_market_data.py` yfinance 網路限流，非本次改動）。
- ⚠️ **NOT VERIFIED**：`service/tw_chip.get_shares_outstanding` 僅 mock 測試過，公司網路環境本次未對此函式本體做真實網路呼叫驗證（曾用另一支探索腳本驗證過 TWSE OpenAPI 端點本身可行，但非這裡最終落地的程式碼路徑）。正式環境首次對台股標的執行 `watcher.py` 時建議觀察週轉率數字是否合理。

### v3.24 (2026-07-01)
社群量化方法對標的程式優化（研究 → 實作，含使用者核准的受保護參數校準）。雷達側新增的鏈上參考指標**刻意不計入已校準加權總分**，啟用前須先過 backtest AUC 驗證。
- **fix(walkforward)**: `strategy/walkforward_backtest.py` Sharpe/MDD 改用含空手期的全期市值曲線 `_build_daily_equity`（對齊 swing.py：空手記現金、持倉記 position×close），取代舊「只用持倉期報酬」算法（系統性偏樂觀：低估波動、Sharpe 偏高、MDD 偏小）；舊 `all_rets` 累積移除。`annual_days` 維持 365（刻意值，有契約測試）。
- **fix(walkforward)**: 進階模式 ATR 停損/目標改**盤中 high/low 觸發**並以停損/目標價結算（跳空用開盤、同日雙觸保守採停損），取代原以收盤價判定觸發；其餘多層出場（Climax/Chandelier/Time/EMA）維持收盤結算。
- **feat(core)**: `core/bottom_floors.py` 新增 Puell Multiple 底錨 `_puell_bottom`（日礦工發行美元值 = `miner_cost.btc_per_day(date)×close`、解 puell=`PUELL_BOTTOM` 對應價，**零新資料源**，與電費硬地板互證）；`config.py` 加 `PUELL_BOTTOM=0.5` 與 reliability 64。Mayer 底 label 正名「2年線底」（SMA730×0.6）。
- **feat(core)**: 新增 `core/backtest_robustness.py`（純函數、不依賴 scipy）——Deflated Sharpe Ratio（依嘗試參數組數膨脹 Sharpe，量化人肉 grid search 過擬合）+ Monte Carlo 逐筆交易 bootstrap（ROI/MDD 分位分布與獲利機率）；常態 CDF/PPF 自實作（math.erf + Acklam 近似）。
- **feat(core)**: 逃頂/抄底雷達新增 `reference_top_signals`/`reference_low_signals`（MVRV-Z、Hash Ribbons 判讀），由 `compute_relative_high/low` 以 `reference_signals` 回傳。**刻意不計入加權總分**（避免動已校準權重，啟用須先過 backtest）；新增 `mvrv_z`/`hashrate_hist` 皆 keyword-only 有預設、向後相容（BTC_WATCH path import 的 `compute_relative_*_score` 簽名未動）。`core/divergence.py` `_detect`/combo 回傳新增 `confirm_lag=order`（標註背離結構性確認延遲）。
- **feat(core)**: `core/indicators.calculate_technical_indicators` 新增 `backtest_mode` 參數，回測時週線 RSI `shift(1)` 防 look-ahead（即時 dashboard 預設 False、行為不變）。
- **refactor(simplify)**: `core/backtest_robustness.deflated_sharpe_ratio` 移除 `probabilistic_sharpe_ratio` 三次重複呼叫（改用已算 skew/kurt/sr_pp 組共用分母內聯算 psr/dsr）；`reference_top_signals` 改用既有 `_nan()` helper；`_build_daily_equity` 持倉期逐日迴圈改向量化切片賦值。
- **test**: 新增 `tests/core/test_backtest_robustness.py`（7 passed）、`tests/core/test_radar_reference.py`；`tests/core/test_bottom_floors.py` 敏感度測試 skew 目標改最低錨 cvdd（新增 puell 錨使 base ensemble 巧合等於舊目標 realized）。全套 **177 passed / 2 failed**（2 failed 為 `tests/test_market_data.py` yfinance 環境性 Yahoo 阻擋，非本次改動）。
- **feat(radar,受保護)**: `core/relative_high._score_derivatives` 新增 OI×Funding 假頂折減——funding 過熱(年化≥30%→f_s≥14)但 OI 分位低(<70：去槓桿/未confirm) 時折減 funding 貢獻×0.75（**從不灌分、OI 無資料不折減**）。⚠️ **NOT VERIFIED**：交互優於相加的 AUC 待家用/雲端回測 `relative_high_backtest`（公司網路擋 Yahoo/Binance）。
- **feat(miner,受保護)**: `config.MINER_ELECTRICITY_RATE` 0.055→0.05（對齊 Cambridge CBECI）；`bottom_floors_backtest` section_a 三輪底/電費仍 >1（2.18/1.21/1.17x，硬地板更穩）。eff_jth anchors 缺實際硬體籃資料**不動**、all-in 1.6 保留；礦工電費硬地板 ~$67.8k→~$61.6k、底/all-in 0.67×→~0.73×。
- **feat(forecast,受保護)**: `core/season_forecast` bottom_mult band 改非對稱（`_BOTTOM_TREND_BAND_DEEP=0.25`／`_SHALLOW=0.15`）——2026-02 ETF 放大波動部分反證「底部漸淺」單調假設，深方向加下尾防護；點估與淺方向不變（idx3 deep 0.225→0.199）。
- **feat(watch)**: `BTC_WATCH.BitcoinMonitor` 顯示 MVRV-Z / Hash Ribbons 參考訊號（`_gather_externals` 抓 mvrv_z＋hashrate_hist、`_ref_rows` 渲染，**未計入加權**），`python watcher.py` 選 BTCUSDT 可見。
- **test**: `tests/core/test_radar_reference.py` 加 OI×Funding synergy 測試；全套 **178 passed / 2 failed**（yfinance 網路）。

### v3.23 (2026-07-01)
- **test(radar)**: 完成 macro dovish/hawkish flags 的 FRED 回測（原 `PENDING_FIT_SUBDIMS_LOW`，公司網路 FRED 被擋無法做、待家用網路）。新增 `tests/relative_low_macro_backtest.py`：用 FRED CPIAUCSL/PCEPI/PAYEMS/UNRATE 建 **point-in-time**（每月觀測掛 observation_date+發布延遲為 available_date、評估日只取已公布者 → 無前視）dovish/hawkish flag 序列，對 swing 轉折±18% 樣本測單維 AUC。**結論非對稱**：逃頂 hawkish（通膨升溫+就業強勁）全期 AUC **0.607**／費率era **0.660**（頂部觸發率 67%＞非頂 47%）→ 頂部與升息環境同步、方向明確有效；抄底 dovish（通膨降溫+就業轉弱）全期 AUC **0.448**（方向反，底部觸發率 53%＜非底 74%）／費率era 0.562（弱），增量在實際 macro 權重(λ≈0.07)下 Δ≈+0.02 可忽略 → **底部領先 macro 改善、dovish 是落後確認非領先訊號**，不給實證權重、維持低權規則式。`core/relative_low.py` `PENDING_FIT_SUBDIMS_LOW={}` → 新增 `WEAK_SUBDIMS_LOW`（記錄回測弱維結論）；`core/relative_high.py` 註記 hawkish 已驗；note 字串、`tests/relative_low_backtest.py::macro_note`、`CLAUDE.md` 同步。再添一筆頂底非對稱證據（頂靠升息環境、底靠估值/槓桿清洗）。
### v3.22 (2026-06-26)
- **fix(tw)**: `service/tw_chip.get_tdcc` TDCC 多週 walk-back。原只試 `latest_tdcc_friday()` 單一週五，遇 TDCC 尚未公布（頁面「查無」）即回 None。抽出 `_fetch_tdcc_week(symbol, date_str)`（單週抓取＋快取），`get_tdcc` 新增 `max_back_weeks=4` 自最近週五往前逐週試到抓到已公布資料為止（鏡像 tw_stock_climber preflight）；傳明確 `date_str` 時只查該週。全 repo 僅 `get_chip_bundle` 一處呼叫 `get_tdcc(symbol)`，靠預設 walk-back，簽名相容。
- **fix(tw)**: `service/tw_chip.get_chip_bundle` 探測改「三檔齊備」。原 as_of 探測只要 BWIBBU(估值)檔非空即採用，但估值/融資/法人三日檔公布時間不同步（實測 20260626 BWIBBU/T86 已出但 MI_MARGN 未出 → as_of 鎖在當日 → 融資整片 None）。改為 BWIBBU＋MI_MARGN＋T86 三檔皆非空才採用該 as_of，否則往前一天；探測即預熱 `_fetch_market_file` 快取、採用日不重抓。實證 6782/8 與 2330 as_of 退至 20260625、籌碼四維（融資/法人/估值/大戶）皆齊。
- **fix(watch)**: `BTC_WATCH._dw` 顯示寬度修正 ⚠ 對齊。新增 `_NARROW_SYMBOLS={0x26A0}`，⚠（U+26A0）在終端機文字呈現（無 FE0F）渲染為寬度 1，故 `_dw` 對其回 1，修正含 ⚠ 說明行右框線跑掉；⚪🔴🟡 等其餘 emoji 維持寬度 2。
- **refactor(simplify)**: `get_chip_bundle` 三檔探測由三個複製貼上的 `_fetch_market_file` 賦值收斂為 `_probes` 清單 + `all(...)`，移除三個單次變數、消重複；`all()` 短路在非命中日少打 TWSE，回傳結果不變。
- **test**: `tests/core/test_relative_tw.py` 10 passed；`_dw('⚠')/('⚪')/('⚠ 台')` = 1/2/4。

### v3.21 (2026-06-24)
- **fix(forecast)**: `core/season_forecast.py` 升 v1.6——牛市側新增 `_current_cycle_known_peak_mult(cycle_idx)`，當前週期 ATH 已印出時以「已知 peak_mult」重錨等比遞減外推（保留 p25/p75 band 比例），杜絕第 4 輪外推 8.74x vs 實際已知 1.70x 的 5 倍高估（ETF/機構化使漲幅塌縮）。用已發生的事實校正、不新增可調參數；未來尚無 ATH 的週期維持外插不變、牛市再創新高仍由 `current_price > ath_target_med` 分支續推上方空間。**熊底側小樣本邏輯（bottom_mult 線性外插＋固定 band，n=3）刻意不動。**
- **fix(watch)**: `BTC_WATCH.py._refresh_daily` 比照 dashboard/LINE，lazy import `fetch_hashrate_history_ths` 供最新算力給 `compute_all_bottom_estimates`（取不到算力→best-effort 退回 None、行為同舊版），使主防線 `final_low` 含礦工電費硬地板、三介面（dashboard/LINE/watcher）一致不漂移。
- **fix(collector)**: `collector/btc_price_collector.py` 將 repo-root `sys.path.insert` 移到 `from core.http_client import` 之前，讓直接 `python collector/btc_price_collector.py` 執行（僅 script 目錄進 sys.path、repo root 不在）也能 import `core/*`。
- **fix(notify)**: `scripts/daily_line_notify.py.maybe_send_weekly_summary` 加 `tw_now.hour < 17` 時段早退——既有 cron 閘門只擋排程的非傍晚 run（擋不住 `CRON_SCHEDULE` 空的本地/手動執行），補時段閘門避免週日早上本地跑就誤發週報。
- **test**: 全套 pytest 165 passed / 2 failed（2 failed 為 `tests/test_market_data.py` yfinance SSL/429 環境性 Yahoo 阻擋，非本次改動）。

### v3.20 (2026-06-23)
- **feat(tw)**: 上櫃估值補齊。`service/tw_chip._fetch_market_file` 加 `base` 參數（預設 _TWSE、cache key 改 (base, endpoint, date) 避上市/上櫃同端點撞檔）；`get_valuation` 上市 BWIBBU 查無 → fallback `_get_valuation_tpex`（TPEx peQryDate，欄序 PE=2/殖利率=5/PB=6、日期 yyyy/mm/dd、無收盤價 close=None）。`service/ohlc_universal.fetch_ohlc` 台股 `.TW` 查無自動改試 `.TWO`（上櫃 Yahoo 後綴，classify 無法離線分上市/上櫃）；上市股查到即 break、全失敗 `raise ... from last_err` 保留原因。效果：上櫃股（6488 環球晶、8069 元太）OHLC + 估值可載入，逃頂/抄底估值維度不再灰燈（6488 估值 30/30 PE69/PB5.7）。
- **feat(tw)**: 上櫃融資/法人 TPEx 接入（上櫃籌碼四維補齊）。`get_margin`／`get_institutional` 比照估值加 TPEx fallback：上市 TWSE（MI_MARGN／T86）查無 → `_get_margin_tpex` 打 TPEx `www/zh-tw/margin/balance`（欄序 2前資/6資餘額/10前券/14券餘額，單位張同 TWSE）、`_get_institutional_tpex` 打 TPEx `www/zh-tw/insti/dailyTrade`(type=Daily，欄序 4外資/13投信/22自營合計/23三大法人合計，與 TWSE T86 的 4/10/11/18 不同故兩函式分開，評分用 total_net)。抽 `_margin_dict` 共用 TWSE/TPEx 融資餘額→dict 邏輯、抽 `_tpex_date` 共用三個 TPEx fallback 的 yyyy/mm/dd 日期轉換。效果：上櫃股（6488/8069）籌碼**四維**（融資/法人/估值/大戶）全部可用、逃頂/抄底不再因上櫃灰燈（6488 抄底 15→38：融資10+法人13+大戶15），上市路徑不變；唯 TDCC 仍 2.7 年薄維持低權。
- **chore(tw)**: TDCC 維度 delta 重測（負面結果，不改評分）。新增 `scripts/tw_tdcc_retest.py`（複用 `tw_dim_backtest.auc`）測「大戶 major_pct 週變化 delta／連增週數」是否優於靜態 level。結論：swing out-of-sample AUC — 抄底 level 0.423/delta 0.488/連增 0.501、逃頂 0.539/0.513/0.511，**delta/連增未優於 level、全雜訊或弱** → 「大戶連增更準」假設被資料否決，TDCC 維持低權、不動 `core/relative_*_tw.py`。

### v3.19 (2026-06-23)
- **feat(tw)**: 台股逃頂/抄底維度 v0.1 → **v0.2 回測校準**。新增離線校準三腳本 `scripts/tw_calib_extract.py`（S1 抽 panel）/`tw_dim_backtest.py`（S2 ±18% 二分單維 AUC）/`tw_swing_backtest.py`（S2b swing-only 在轉折點重測，更貼近實戰）。依 swing AUC 重配重：逃頂 技術30/估值30/槓桿15/法人10/TDCC15（估值 15→30、法人 25→10）；抄底 槓桿30/技術25/法人20/TDCC15/估值10（槓桿 20→30、估值 25→10）。**關鍵發現：台股底部與加密非對稱——加密底部靠長週期估值便宜，台股頂部靠估值貴(swing AUC PE 0.627/PB 0.640，絕對值大勝個股分位 0.452)、底部靠融資斷頭清洗(AUC 0.564)；台股「便宜≠反彈」是價值陷阱(估值抄底 AUC 0.45)故大降權。** `UNFITTED_DIMS_*_TW` → `WEAK_DIMS_*_TW`（標 AUC<0.55 弱維、給低權僅參考）。`core/relative_high_tw.py`／`relative_low_tw.py` v0.2 配重與文件、`watcher.py` 面板維度依新權重排序＋composite 不再傳估值當 cycle_score（改 low_score≥60 驅動）＋note 改 v0.2 校準說明。`tests/core/test_relative_tw.py` 更新斷言＋加 test_weights_sum_to_100（10 passed）。
- **fix(tw)**: `service/tw_chip.get_chip_bundle` 加 **EOD 日期 walk-back**。TWSE 日檔盤後 EOD 公布，呼叫端傳「今日」但今日未收/連假（如端午）會整片 None；改用單一探針（BWIBBU 市場檔）往前找「最近已公布交易日」（最多 lookback=7 天，跳過週末/未公布日），三日檔對齊同一 `as_of` 並回傳該欄、減少多源×多日撞 TWSE 限流。watcher note 顯示「籌碼資料截至 {as_of}」。

### v3.18 (2026-06-21)
- **feat(watch)**: 台股版逃頂/抄底維度 v0.1 —— `watcher.py` 台股分支由「僅通用軸」升級為完整雙向雷達，把加密專屬維度（funding/OI/鏈上）替換為台股對應。新增 `service/tw_chip.py`（`get_chip_bundle` 取 TWSE 融資融券 MI_MARGN／三大法人 T86／本益比PB BWIBBU 市場全量單日檔每小時快取 + TDCC 集保大戶分布 GET→POST CSRF 爬法，每源 best-effort）、`core/relative_high_tw.py`／`relative_low_tw.py`（各五維純函數，技術維度複用 core/divergence、法人以近20日均量正規化）。台股 render 顯示逃頂/抄底面板（複用 `BTC_WATCH._panel`）＋三軸融合 banner（cycle 用台股估值深跌子分 max25 同尺度）；美股維持純通用軸（個股槓桿/法人/IV 無免費源）。⚠️ v0.1〔絕對值起步・未擬合〕：PE/PB 用絕對值非 5 年分位、籌碼閾值為專家起點（鏡像 tw_stock_climber 但不 import），待累積台股歷史回測校準。`tests/core/test_relative_tw.py`（9 passed）。
- **refactor(signal)**: 整併重複 composite — 刪除 `core/composite_signal.py`，統一到既有 `core/action_ensemble.py`（dashboard tab_macro_compass／LINE／BTC_WATCH／watcher 唯一來源）。`compute_composite_action` 加選填 `cycle_score`：cycle≥22（跌破2年均×0.8 且 跌破200週均）視同明確低估，修正 2026-06 $59k 情境（即時 low 因 OI/ETF/SOPR 缺項僅 40，但 cycle 25 → 觀望等右側而非防守輕倉）；不傳 cycle 行為與舊版完全相同（向後相容）。`compute_trend_stance`（股票趨勢×短線）併入同檔。`tests/core/test_action_ensemble.py` 補 cycle 深跌矩陣＋trend_stance 五態（27 測試綠）。
- **feat(line)**: 三軸合成「行動翻轉」LINE 警報（`daily_line_notify.maybe_send_action_alert`）：action_key 與上次不同才推一則 Flex，首次只記錄、同行動不重推（去重狀態存共用 `escape_alert_state.json`），如 5/24 趨勢翻空當天收到「順勢持有 → 防守輕倉」。Flex 建構移入 `service/notification/builders.build_action_alert_flex`（Flex 單一來源）。
- **fix(watch)**: 台股/美股盤中即時價 — `service/ohlc_universal.fetch_live_quote`（Yahoo v8 meta.regularMarketPrice，每 60s 抓單一 symbol，與每小時日線+指標分離）。`UniversalMonitor` 現價行盤中顯「🟢 盤中即時」每分鐘跳動、盤後顯「⚪ 已收盤」並含日漲跌%；表頭刷新標示改「現價 60s｜日線每小時」（修正原「刷新週期 60 秒」與實際日線每小時不符）。`_session()` 抽為 fetch_ohlc/fetch_live_quote 共用、`live_quote_freshness` 時效解讀同源。

### v3.17 (2026-06-18)
- **feat(watch)**: 新增「通用標的監控」—— `watcher.py` 入口輸入代號後自動判市場路由：BTC→完整 BitcoinMonitor、其他幣對→參數化 BitcoinMonitor(is_btc=False, top_cap=68/low_cap=72) 跑逃頂/抄底但停用 BTC 專屬維度、美股/台股→`UniversalMonitor`（僅通用軸：趨勢方向±100＋技術＋短線動能）。新增 `service/ohlc_universal.py`（classify_symbol 判市場 + fetch_ohlc 直連 Yahoo v8 chart，避 yfinance 公司 IP 429）與 PoC `scripts/universal_watch_poc.py`。`BTC_WATCH.BitcoinMonitor` 參數化（symbol/coin_symbol/is_btc/top_cap/low_cap/title/oi_unit 全部預設 BTC 向後相容）。
- **refactor(simplify)**: PoC 移除自帶的 `_short_momentum`/`_bar_signed` 改 import BTC_WATCH 單一來源（消兩邊漂移、刪未用 `math`）；`UniversalMonitor` 日線改每小時快取（比照 BitcoinMonitor，避 60s 迴圈重抓 2y OHLC＋重算指標）；`watcher.main` 收斂重複的 `KIND_LABEL.get`。
- **feat(watch)**: 新增 `core/composite_signal.py`（三軸融合操作訊號，純函數零網路）：`compute_composite_signal`（逃頂×抄底×趨勢→5 態 stance，切點全沿用各軸既有等級不新增門檻擬合）＋ `compute_trend_stance`（股票精簡版：趨勢×短線動能）。`BitcoinMonitor.render` 頂部加「操作訊號（三軸融合）」banner（三軸皆有才顯示）、`UniversalMonitor.render` 加「操作訊號（趨勢×短線）」banner。儀表板內按鍵導覽：`interruptible_wait` 偵測 b 回上層／q 結束（`BitcoinMonitor(nav=...)`，nav=False 純 sleep 向後相容）；`watcher.main` 改 while 迴圈。新增離線回測 `scripts/backtest_composite.py`（2 年 composite 前瞻報酬）、`scripts/backtest_radar_at_date.py`（指定日期回算逃頂/抄底）。
- **refactor(simplify)**: 抽 `BTC_WATCH._panel_stance` 收斂 BitcoinMonitor/UniversalMonitor 重複的「stance→banner」格式化（gate 各自保留）；`composite_signal` 補 `TREND_STRONG_BULL` 常數取代裸字面；`backtest_radar_at_date` F&G 改 `fetch_fng_map` 在 main 抓一次傳入（消多日期重複下載）。

### v3.16 (2026-06-17)
- **feat(radar)**: 資費門檻以幣安資費史回歸重校（取代鎖在罕見極值的舊階梯）。新增 `tests/funding_threshold_calib.py`（離線手動跑，非 pytest）：以幣安資費史(2020-12+, ~2000日)回歸，各年化資費桶 → 其後 60 日最大回撤/反彈 + 頂/底單維 AUC + Youden 門檻。關鍵發現——後 60 日回撤在年化 ≥30% 由 ~-10% 翻倍至 ~-18%（轉折）、≥50% 飽和、≥70% 未更深；年化 ≥90% 僅 35 日(1.76%)全在 2021 狂熱且不更準。負費率判別力在「淺負」(Youden 最佳 ≤-3%)；≤-15/-20/-30% 僅 8/4/3 日(危機)、召回崩到 3%。
- **feat(core)**: `core/relative_high._score_derivatives` 逃頂正費率階梯重校為 `≥50→20 | ≥40→17 | ≥30→14 | ≥20→6 | ≥12→2`（滿分線 90%→50%、過熱起點 50%→30%）；常數 `FUNDING_ANN_YELLOW` 50→30、`FUNDING_ANN_RED` 90→50。`core/relative_low._score_derivatives_low` 抄底負費率階梯重校為 `≤-20→10 | ≤-10→8 | ≤-5→6 | ≤-2→3 | <0→1`（判別帶下移至淺負）；常數 `FUNDING_ANN_LOW_YELLOW` -15→-5、`FUNDING_ANN_LOW_RED` -30→-20。三端（dashboard / LINE 推播 / BTC_WATCH）path import 同源自動同步。
- **refactor(test)**: `tests/relative_high_backtest.py::funding_score` 階梯與正本 `_score_derivatives` 對齊（消除常數語意翻轉後遺留的兩處死碼），維持「與 core 同邏輯」承諾、杜絕兩邊閾值漂移。
- **test**: 全套 pytest 142 passed（2 yfinance 為環境性 Yahoo 阻擋，非本次改動）。

### v3.15 (2026-06-11)
- **feat(dashboard)**: Tab 1 資訊架構收合 —— 波段雷達逃頂/抄底兩區改 `st.tabs` 分頁（趨勢橫幅與三軸合成橫幅在分頁外恆顯）；D2 底部支撐「各算法明細表」收進 `st.expander`（總結兩卡維持可見）。
- **feat(dashboard)**: 核心區塊（趨勢/逃頂/抄底/四季雷達/底部資料）計算失敗時由 `st.caption` 升級 `st.warning`，統一走 `_warn_unavailable` helper（保留例外型別＋訊息）；次要備註維持 caption。
- **refactor(dashboard)**: `tab_macro_compass.render` 簽名 14 → 10 參數 —— 5 個速覽解析值（funding_rate/tvl/fng×3，來自 `service/overview.resolve_overview_metrics`）合併為 1 個 `ov`（OverviewMetrics），render 開頭 unpack 回既有變數名；`app.py` 呼叫端同步並移除 4 個死變數。
- **feat(ui)**: `handler/layout.py` CUSTOM_CSS 加 `@media (max-width: 880px)` —— 5-6 欄區塊允許換行（min-width 150px）＋ metric 字級縮小，改善行動裝置可讀性（視覺效果待手機實測）。
- **feat(notify)**: 週日 LINE 週報 —— `maybe_send_weekly_summary` 於台灣週日 ≥17 時場次（18:27）加推一則文字週報（週價格區間/漲跌 + 逃頂/抄底分數週高低 + 趨勢 + 行動），state `last_weekly_date` 每週去重、資料不足自動跳過；`get_decision_data` 增算近 7 日 week_high/week_low/week_change_pct；`attach_score_deltas` score_history 保留 3 → 8 天（Δ 用昨日、週報用整週；artifact retention 2 天但每日 3 次 run 重新上傳，鏈不會斷）。
- **test**: `tests/test_alert_logic.py` 新增 3 個週報測試（非週日/週日早上不發、週日傍晚發＋內容與去重斷言、資料不足跳過），11 passed。

### v3.14 (2026-06-10)
- **feat(core)**: 新增 `core/radar_replay.py`（三雷達歷史每日分數回放：escape/low/trend score series，DIV_WINDOW 視窗切片避免 O(n²)；`threshold_forward_stats` 門檻向上跨越事件 → 其後 60 日報酬分布，±18% 命中定義與權重擬合一致 + cooldown 防重複計數）；`service/realtime.py` 新增 `fetch_fng_history()`（F&G 全史，收斂原本散落兩個回測腳本的 ad hoc 抓取）。
- **feat(dashboard)**: 回測 Tab 新增第 6 子分頁「📡 波段雷達回放」（`handler/components/backtest_radar.py`：選雷達+年數按鈕觸發、session 快取、價格疊分數雙列圖、門檻統計表、趨勢多空佔比）。
- **feat(core)**: 新增 `core/action_ensemble.py`（三軸合成行動建議單一真實來源：趨勢方向 × 逃頂 × 抄底 決策矩陣 → 11 種行動 + 建議倉位區間【未擬合】，邊界與各雷達 meta/警報門檻對齊）；dashboard 波段雷達加三軸合成行動橫幅（三個 `_render_*` 改回傳計算結果）、LINE Flex 波段雷達 box 加「🎯 今日行動」行（無資料自動隱藏）。
- **refactor(config)**: 底部模型 magic numbers 升 `config.py` 新區段（`BOTTOM_RELIABILITY`/`MINER_BOTTOM_MULT`/`MAYER_BOTTOM_RATIO`/`AHR999_DCA_CEIL`/`MINER_ELECTRICITY_RATE`/`MINER_ALLIN_FACTOR`/`MINER_EFF_ANCHORS`）；`core/bottom_floors.py`、`core/miner_cost.py` 改 import 並保留既有內部別名 → 下游（BTC_WATCH/推播）零改動。四季論各輪 mult 為歷史實測值，刻意留在 `core/season_forecast`。
- **feat(etf)**: Farside ETF 資料防護 —— collector 每日快照末強制刷新 `db/etf_flow.json`；`get_etf_flow_summary` 新增 `stale_days`，>4 天時每日 Flex 顯示「⚠️ ETF 流量資料為 N 天前」（週末 1-3 天空窗不警示）。
- **fix(core)**: `core/bear_bottom.py` 全部 SMA（111/350/365/730/1400）與月線 RSI 套 `core/indicators._ta_series`，修資料不足時 pandas-ta 回 `None` 導致 `.reindex` AttributeError 崩潰（A1 同型 bug）。
- **test**: 新增 `tests/core/test_radar_replay.py`（4 個）、`tests/core/test_action_ensemble.py`（14 個）；`test_bottom_floors.py` 加權重敏感度與 config 單一來源測試（10 passed）；`test_flex_size.py` 加 ETF 過舊與今日行動行測試（5 passed）。

### v3.13 (2026-06-10)
- **feat(alerts)**: 防守警報門檻 $58,000 → **$54,000**（`config.ALERT_PRICE_LOW`，對齊 BTC_WATCH 防線 fallback）。
- **refactor(alerts)**: 門檻命名去硬編碼 —— `notify_58k_defense` 改名 `notify_defense_line`，推播標題動態帶入 `ALERT_PRICE_LOW`；`scripts/price_alert.py` state 鍵改 `last_defense_date` / `armed_defense`（舊 58k 鍵作廢，缺鍵視為已武裝屬預期）。下次調門檻只需改 config 一行。

### v3.12 (2026-06-10)
- **fix(core)**: `core/indicators.py` 新增 `_ta_series()` helper —— pandas-ta 0.4.x 在資料長度不足（如 <200 根算 SMA200）時 `ta.sma/ema/rsi/atr` 回傳 `None`，導致下游 `.diff(20)` / `.reindex` 崩潰，統一轉為 NaN Series；`tests/core/test_indicators.py` 修正斷言 typo（SMA_20 → SMA_200）並加強短資料斷言。
- **feat(actions)**: `daily_line_notify.yml` / `price_alert.yml` 各加 `if: failure()` 的 LINE curl 告警 step，排程失敗不再靜默；`service/market_snapshot.py` 新增 `get_snapshot_staleness_days()`，每日 Flex 在本機 OI 快照 >2 天未更新時顯示健康警告。
- **feat(alerts)**: 逃頂警報分級（60 預警 / 75 警報 / 85 危急，`config.ESCAPE_ALERT_TIERS`）—— header 標題/底色依分級切換、顯示「較上次警報 +N 分」；`maybe_send_escape_alert` 重寫為狀態機：同日去重保留 + 跨日需 +5 分或升級才再推 + 低於門檻解除武裝；每日 Flex 波段雷達加逃頂/抄底分數 vs 前一推播日 Δ（`attach_score_deltas`，score_history 留近 3 日，與警報共用 `escape_alert_state.json` artifact）。
- **feat(alerts)**: `scripts/price_alert.py` $58k 防守警報加 armed 遲滯 —— 跌破推一次即解除武裝，回升至門檻+$500（`ALERT_PRICE_REARM_GAP`）才重新武裝，防門檻附近震盪隔日反覆推播。
- **feat(notify)**: `builders.py` 加 Flex payload 大小防線（軟上限 40KB，LINE 硬上限 50KB）—— 超限先移除新聞區塊並 log。
- **refactor(BTC_WATCH)**: `BTC_WATCH.py` 硬編碼 Cow 路徑改由 `__file__` 推導（換機/搬資料夾不需改碼）。
- **test**: 新增 `tests/test_alert_logic.py`（警報分級/去重/遲滯/Δ 狀態機，monkeypatch 攔截 LINE 發送，8 個）與 `tests/test_flex_size.py`（大小防線/過期警告，3 個）。

### v3.11 (2026-06-10)
- **feat(core)**: 新增 `core/trend_direction.py`（波段雷達第三軸「趨勢方向」單一真實來源，鏡像 `relative_low.py` 結構但分數**有號**）。四維評分：均線結構 ±40（close/SMA50/SMA200 排列）/ MACD ±30（零軸×金叉死叉）/ 斜率 ±15（SMA200 標準化斜率+SMA50 近20日）/ ADX ±15（強度×前三維方向）→ 淨分 [-100,+100]；ADX<20 時方向三維打 0.6 折（盤整防假突破內生到分數）。與逃頂/抄底正交：「貴不貴」之外補「風往哪吹」，可同時「強多頭+逃頂高」或「空頭+抄底高」（勿純憑估值接刀）。
- **feat(dashboard)**: `handler/tab_macro_compass.py` 波段雷達頂部新增 `_render_trend_banner`（Plotly gauge ±100 五色帶 + 四維 metric + 操作意涵）。
- **feat(notify)**: `scripts/daily_line_notify.py` `_compute_radars` 增算 trend 五欄位；`service/notification/builders.py` 新增 `_build_trend_strip`（等級+有號分數+置中方向條，左空右多）嵌入波段雷達 box 頂部，無 `trend_signals` 時自動省略；`_dominant_dim` 泛化為取 |score|/max（逃頂/抄底分數皆 ≥0 行為不變），三雷達共用主導維度邏輯。
- **feat(BTC_WATCH)**: `BTC_WATCH.py` **正本自 Crypto repo 移入本 repo 根目錄**維護（Crypto 那份已刪除）；新增 `_bar_signed`（±100 置中條）與 `_panel_trend`（有號分數面板），主迴圈接 `compute_trend_score`，趨勢面板顯示於逃頂/抄底之上。
- **test**: 新增 `tests/core/test_trend_direction.py`（8 個確定性離線測試：權重總和 100/強多 ≥50/強空 ≤-50/盤整帶/弱趨勢折扣/clamp/缺料 graceful/介面 shape）。

### v3.10 (2026-06-09)
- **feat(core)**: 新增 `core/relative_low.py`（相對底部抄底雷達，鏡像 `relative_high.py`）。六維抄底評分(0-100)：長週期深跌 25 / 合約超冷 20 / 技術回穩 20 / 情緒恐慌 15 / 鏈上 10 / 總經 10，`compute_relative_low_score`/`relative_low_meta`/`compute_relative_low` 供 dashboard 與 Crypto/BTC_WATCH.py path import。`UNFITTED_DIMS_LOW=("onchain","macro")`、負費率閾值標未擬合。
- **feat(core)**: `core/divergence.py` 補 `detect_bottom_divergence_combo`（RSI+MACD 底背離，對稱 `detect_top_divergence_combo`），供 relative_low 技術維度。
- **test**: 新增 `tests/relative_low_backtest.py`（抄底權重敏感度分析，鏡像逃頂版）。實證：**長週期深跌 AUC 0.662 最強**（底部靠估值便宜、頂部靠槓桿過熱，兩側天生非對稱）；grid search 過擬合（36 樣本 test AUC 0.438）→ 採專家配重。負費率 AUC 0.533 最弱但 OI 清洗子項不可回測仍保留。
- **note(Crypto)**: 配套改寫 `Crypto/BTC_WATCH.py` —— OI 改 `openInterestHist` 5m×13(1h滾動)+1d×30(分位) 取代失效的相鄰 60s 差值、日線 limit→1500（200週可算）、防線改動態 `bottom_floors.final_low`（fallback 54000）、儀表板化（cls 清屏+emoji+逃頂五維/抄底六維）。可得天花板：逃頂 65、抄底 75（已接 alternative.me F&G；BTC.D/ETF/SOPR/總經無源灰燈）。

### v3.9 (2026-06-08)
- **feat(notify)**: 逃頂警報 Flex 化。`service/notification/builders.py` 新增 `build_escape_alert_flex()`，將逃頂評分 ≥ 門檻時的獨立警報由純文字改為完整 Flex bubble（紅色 header「🚨 BTC 逃頂警報」+ 與每日 Flex 同一個 `_build_escape_box` 逃頂雷達 box + 操作建議 box），缺 `escape_signals` 時回 `None`；`scripts/daily_line_notify.py` 的 `maybe_send_escape_alert` 改送此 Flex 並保留每日去重（`escape_alert_state.json`）。
- **refactor(notify)**: 抽出共用 `_build_advice_box(label, text, color)` helper，每日 Flex「策略建議」與逃頂警報「操作建議」共用同一黃底建議 box，消除複製貼上。

### v3.8 (2026-06-08)
- **feat(core)**: 新增「相對高點（逃頂雷達）」Phase 0+1 後端基礎建設（純函數/資料層，尚未接 UI）。`core/divergence.py` 價格 vs RSI/MACD 頂/底背離偵測（嚴格局部極值 + regular divergence 正規定義，純 pandas/numpy）；`core/relative_high.py` 單一真實來源——Layer A 五維逃頂評分(合約過熱 30/技術衰竭 25/鏈上派發 20/情緒過熱 15/總經逆風 10) + Layer B 長週期大頂（複用 `bear_bottom` bull_total + 四季論秋季）+ 高點價位錨（Pi Cycle 頂/Mayer 頂/冪律上界/四季論牛頂）；常數 `WEIGHTS`/`FUNDING_ANN_RED`/`UNFITTED_DIMS` 為跨 repo 單一來源（供 BTC_WATCH path import），全程零 Streamlit 依賴、零網路請求（外部資料由呼叫端注入）。
- **feat(service)**: `service/market_snapshot.py` 每日落地 OI（U本位+幣本位加總）/BTC.D/資金費率快照至 `db/market_snapshot.json`，自建合約/情緒歷史供 OI 分位與 BTC.D 趨勢計算（Binance 端點僅留 30 天、CoinGecko 無免費歷史）；`service/etf_flow.py` 以 Farside `read_html` 抓美國現貨 BTC ETF 真實日淨流量，抓得到更新 `db/etf_flow.json`、403 時回退快取（沿用「雲端讀 repo 內 db」pattern）。
- **feat(service)**: `service/macro_data.py` 補 `fetch_us_pce_yoy`/`fetch_nfp`/`fetch_unrate`（FRED PCEPI/PAYEMS/UNRATE）與 `fetch_btc_dominance`（CoinGecko /global），皆含靜態備援；`service/bottom_metrics.py` `_ENDPOINTS` 加 SOPR 端點（逃頂鏈上錨）。
- **fix(macro)**: `_fred_fetch` 修既有 bug——FRED 已將 CSV 首欄表頭由 `DATE` 改名為 `observation_date`，舊版寫死 `parse_dates=["DATE"]` 導致 CPI/M2/USDJPY 解析失敗靜默走靜態備援；改為「取第一欄當日期欄」+ 格式檢核，timeout 15→30s。
- **test**: 新增 `tests/core/test_divergence.py`（4 passed）、`tests/core/test_relative_high.py`（8 passed）共 12 個確定性離線測試；`tests/relative_high_backtest.py` 逃頂權重敏感度分析（分層 train/test，Mann-Whitney U AUC，僅擬合資費/技術/F&G 三維，OI/ETF/總經維持專家權重）。

### v3.7 (2026-06-05)
- **chore(deps)**: `requirements.txt` / `pyproject.toml` 全面鎖版本並對齊（單一真相為 requirements.txt）。關鍵約束 `numpy>=1.26,<2`——pandas-ta 0.3.x 仍 `from numpy import NaN`，numpy 2.x 會在 import 階段崩潰（本地測不出、雲端重建才爆）；`streamlit==1.37.1` 鎖雲端實跑版本避免行為漂移；其餘套件補 `>=` 下界。`pyproject.toml` 補齊 pandas-ta/yfinance/httpx/line-bot-sdk/urllib3、version 升 3.5.0、新增 `[tool.pytest.ini_options] testpaths=["tests"]`（只收集正規單元測試，排除 `scripts/test_*.py` 手動除錯工具）。
- **refactor(season)**: `core/season_forecast.py` 新增 `_utcnow_naive()` helper 取代 5 處 Python 3.12 已棄用的 `datetime.utcnow()`；`project_bear_bottom()` 新增 `market_state` 可選參數，讓 `forecast_price` 熊市分支複用已算好的 market_state，省一次 `rolling(200)`。`core/bottom_floors.py`、`handler/tab_macro_compass.py` 同步將 `utcnow()` 改 `datetime.now(timezone.utc).replace(tzinfo=None)`。
- **refactor(service)**: `service/bottom_metrics.py` 移除唯一繞過統一封裝的 `requests.get` 與自寫 429 重試迴圈，改用 `core.http_client.safe_get`（統一 UA／重試）；`utcfromtimestamp` → `fromtimestamp(tz=utc)`。
- **chore(logging)**: service 層 7 檔（bottom_metrics/notification.core/onchain/realtime/macro_data/market_data/historical_data_manager）77 處 `print` 改 `logging`，各檔加 `logger = logging.getLogger(__name__)`；僅保留 historical_data_manager 的 3 個 `__main__` banner print。
- **fix(scripts/test)**: `scripts/test_flex_message.py` 補上未定義的 `_REPO_ROOT`（既有 NameError，曾使 pytest collection 中斷）；`tests/core/test_season_forecast.py` 過時的 tuple 斷言改寫為現行 dict API。

### v3.6 (2026-06-05)
- **feat(core)**: 新增 `core/bottom_floors.py` 作為最低價評估「單一真實來源」`compute_all_bottom_estimates`，整合四季論趨勢底 + 4 個 floor（200週均線/冪律/礦工電費/礦工 all-in）+ 鏈上錨（Realized/Balanced/CVDD）+ 技術錨（Mayer 底/AHR999）；`final_low = max(四季論趨勢底, 礦工電費硬地板)`、`ensemble = 可靠度加權中位數`。
- **feat(core)**: `bottom_floors.py` ensemble 由「等權強錨中位數」升級為「可靠度加權中位數」——新增 `_RELIABILITY` 各算法可靠度權重表（realized 82 ~ miner_allin 50）與 `_weighted_median()`，每個 estimate 帶 `reliability` 欄、排除 all-in 警示線，使綜合估計落進高可靠度叢集。
- **feat(notify/dashboard)**: 配色統一——四季論趨勢底改紅、鏈上/技術錨改黃（floor 藍/warning 橙不變）；LINE 推播精簡為代表性 6 項（最高估計 + 3 硬地板 + 最低估計 + 四季論趨勢底，去重），完整 10 項移至 dashboard D2.5（新增「可靠度」欄，綠≥75/黃≥62/橙<62）。
- **feat(core)**: 新增 `core/miner_cost.py` 礦工成本純數學模型（btc_per_day 依減半切換、eff_jth 分段插值、電費盈虧/all-in），供回測與即時評估共用。
- **feat(season)**: `core/season_forecast.py` 升 v1.4——熊底 `bottom_mult` 改「週期趨勢外插」(`extrapolate_bottom_mult`) 取代 median/p25（三輪 13.1%→15.7%→22.5% 遞增、底部漸淺，留一法誤差 -19% 優於 median -30%）；抽 `project_bear_bottom()` 為 forecast_price 熊市分支與 bottom_floors 共用底部來源，杜絕兩邊漂移。
- **feat(service)**: 新增 `service/bottom_metrics.py` 鏈上底部錨指標（bitcoin-data.com）+ blockchain.info 歷史算力；429 長退避 + 12h json 快取（`db/bottom_metrics_cache.json` / `db/hashrate_history.json`，皆為執行快取不入版控）。
- **refactor(notify)**: `scripts/daily_line_notify.py` 改用 `compute_all_bottom_estimates` 為單一來源、回填舊 floor 欄位（向後相容），移除已不再使用的 `fetch_floor_indicators()` / `_miner_cost_from_ths()`。
- **feat(notify)**: `service/notification/builders.py` 新增 `_build_bottom_eval_box` 合併「最低價綜合評估」單一 block；無 `bottom_eval` 時自動 fallback 舊兩 box（保留 `_build_forecast_box`/`_build_floor_support_box`）。
- **feat(dashboard)**: `handler/tab_macro_compass.py` Tab 1 新增 D2.5「底部支撐綜合評估」區塊，與每日 LINE 推播同源。
- **feat(news)**: `service/news.py` 新增 `_is_btc_crypto` 嚴格過濾——只保留比特幣/加密大盤新聞，提到任何山寨幣（含 Bitcoin Cash/BCH）即剔除。
- **test**: 新增 `tests/core/test_bottom_floors.py`（8 passed，離線注入，含 `_weighted_median` 與可靠度加權 ensemble）與 `tests/bottom_floors_backtest.py` 回測驗證。
- **refactor(dashboard)**: `handler/tab_macro_compass.py` Tab 1 精簡 D 區段——移除四季論預測卡片（最深/熊市最低/最淺目標 3 欄）、預測信心分數 bar 與「📖 預測邏輯說明」expander（資訊已與 D2 底部支撐綜合評估重疊）；季節徽章/時間軸保留，原 D2.5 改名為 D2。
- **fix(market_data)**: `service/market_data.py` `fetch_market_data()` 回傳前新增壞時間戳安全網——濾掉早於創世日（2009-01-03）的列並回寫乾淨 CSV，自我修復縫合備援偶發的單位解析錯誤時間戳（落到 ~1969/epoch0、會把圖表 X 軸從 1969 拉到今天、擠爆熊市區塊），保護所有消費端。

### v3.5 (2026-06-03)
- **feat(news)**: Dashboard 速覽下方新增「📰 加密貨幣熱門新聞」區塊：`service/news.py` 多來源聚合去重（CryptoCompare News + Cointelegraph/CoinDesk/Decrypt RSS），CoinGecko `/search/trending` 24h 熱搜取代被 IP 封鎖的 Reddit。
- **feat(news_i18n)**: `service/news_i18n.py` + `core/gemini_client.py` 以 Gemini 2.5-flash（關閉 thinking budget）批次翻譯標題、產生中文小結與情緒判定；`db/news_i18n.json` 持久化快取（翻過不重翻）+ `@st.cache_data(ttl=14400)` 4h + `NEWS_I18N_ENABLED` 總開關三層省 token（估約 US$0.3/月）。
- **feat(app)**: 新聞區塊含情緒燈號（多空中性彙總）、分類 filter（BTC/ETH/DeFi/法規）、社群熱搜；情緒彙總抽 `summarize_sentiment` 供 UI 與推播共用。
- **feat(notify)**: 每日 LINE 推播 Flex 新增「📰 加密新聞輿情」區塊（情緒燈號 + 8 則中文標題）；排程調早為台灣 **08:23 / 13:39 / 18:27**（沿用畸零分鐘避開整點壅塞）。
- **refactor(overview)**: 速覽降級邏輯抽 `service/overview.py::resolve_overview_metrics`，主流程與 fragment 共用；新增 funding/tvl `is_real` 旗標，資料暫缺時顯示「—」不再給假數字。AHR999 標註冪律 (Santostasi) 來源。
- **test**: 新增 `tests/test_news.py`（9 passed，全 monkeypatch 不打真 API）。

### v3.4 (2026-05-04)
- **fix(notify)**: `scripts/daily_line_notify.py` 修復礦工電費指標靜默消失問題：廢棄的 `blockchain.info/q/hashrate`（404）改用 `api.blockchain.info/stats` 的 `hash_rate` 欄位，並新增 `mempool.space/api/v1/mining/hashrate/1d` 為備援來源（H/s → TH/s 換算）。
- **fix(security)**: 同檔全面將硬編碼 `verify=False` 改為 `verify=SSL_VERIFY`，涵蓋 blockchain.info、mempool.space、Coinbase 即時價格、LINE 推播共 4 處。
- **refactor(notify)**: 抽取 `_miner_cost_from_ths()` 為模組層級函式，消除兩處重複的算力→電費換算內聯邏輯；刪除 `# [修改區塊]` 等說明性冗長注解。
- **feat(actions)**: `.github/workflows/daily_line_notify.yml` 新增第三個排程時段 UTC 13:27（台灣時間 21:27），改為三時段推播。

### v3.3 (2026-03-20)
- **fix(security)**: `scripts/daily_line_notify.py` 移除 `CURL_CA_BUNDLE` / `REQUESTS_CA_BUNDLE` 強制清空（在 GitHub Actions 雲端環境中會完全停用 SSL 驗證），改為從 `config.SSL_VERIFY` 統一讀取，與其他所有模組行為一致。
- **fix(security)**: `strategy/notifier.py` LINE 推播由硬編碼 `verify=False` 改為受 `config.SSL_VERIFY` 控制；僅本地端開發才靜默 urllib3 警告；同步修正 timeout 日誌顯示 5s 實際 8s 的錯誤。
- **fix(quality)**: `strategy/swing.py` 移除純計算模組中無意義的全域 `urllib3.disable_warnings`（此模組無任何 HTTP 請求）。
- **fix(quality)**: `data_manager.py` 新增 `_VALID_TABLES` 白名單驗證防止 SQL table name injection；修正 Python 3.12+ 棄用的 `datetime.utcfromtimestamp()` 改用 `datetime.fromtimestamp(tz=utc)`。
- **fix(quality)**: `app.py` 移除 `__import__('pandas')` 反模式，改用頂層 `import pandas as pd`。
- **perf**: `app.py` 主流程抓取 `fetch_realtime_data()` 後存入 `st.session_state` 快取（TTL 30s），fragment 首次觸發時重用，避免頁面初次載入時的重複 API 請求。
- **perf**: `strategy/dual_invest.py` 合併 `_fetch_aave_usdt_rate()` 與 `_fetch_makerdao_dsr()` 兩次獨立 DeFiLlama pools 請求為單次 `_fetch_defi_risk_free_rate()`，減少重複下載同一份大型 JSON。
- **fix(reliability)**: `service/local_db_reader.py` SQLite 連線改用 `with` context manager，確保例外發生時連線仍會正確關閉。
- **fix(reliability)**: `service/onchain.py` 精確化 `RuntimeError` 捕捉範圍，僅攔截 event loop 衝突錯誤，其他 RuntimeError 正常向上傳遞。
- **fix(infra)**: `requirements.txt` 移除重複的 `pandas_ta` / `pandas-ta` 條目；為所有套件加入最低版本限制，確保部署一致性。
- **fix(infra)**: `tests/test_market_data.py` 移除引用不存在函式（`_normalize_yf_columns`、`_download_yf`）的失效測試；新增白名單拒絕非法表格的安全驗證測試。
- **fix(infra)**: `service/realtime.py` `defi_yield` 加入 `defi_yield_is_mock=True` 旗標，UI 層可正確標示為模擬值而非真實 API 數據。
- **refactor**: `config.py` 移除未被任何模組引用的死代碼常數 `ENTRY_DIST_MAX_PCT`；`.env.example` 補充 `IS_STREAMLIT_CLOUD` 設定說明。

### v3.2 (2026-03-10)
- **refactor(walkforward)**: `/simplify` 審查修復：新增 `entry_dist_max_pct < entry_dist_min_pct` 參數驗證（原本靜默產生零交易）；`exit_mode == "simple"` 字串比對由迴圈內移至迴圈前布林旗標 `use_simple_mode`；移除 `len(trades) >= 0` 恆真殘留條件；`_exit_mode_keys` 單次賦值取代 `st.radio` 內兩次 `list(keys())`。

### v3.1 (2026-03-10)
- **fix(walkforward)**: 簡化模式出場邏輯全面對齊 swing.py — 改以向量化 `exit_signal_shifted`（昨日收盤 < 防守線）觸發，今日開盤執行（移除 `pending_exit_simple` 狀態機），消除訊號差一天的問題；修復後兩者交易次數完全一致（37次），ROI 差距從 >1600% 縮至 ~42%（交易次數相同，剩餘差距為進場開盤價的複利效應）。
- **fix(walkforward)**: 移除簡化模式的 `min_hold_days` 持倉下限限制，與 swing.py 行為對齊（次日即可出場）。
- **fix(walkforward)**: 進場執行價由「訊號當日收盤」改為「次日開盤」（`open_vals[i]`），與 swing.py 防先視偏誤設計一致。

### v3.0 (2026-03-10)
- **fix(walkforward)**: 修正 Walk-Forward 進場條件 `dist_pct <= 1.5%` 硬編碼上限造成極少進場（ROI -22% vs swing +1654%）的根本原因；改為可選參數 `entry_dist_max_pct`（預設 `None` = 無上限，與 swing.py 行為一致），UI 新增「EMA20 最大乖離 (%)」滑桿，設為 0 = 不限。
- **fix(walkforward)**: 修正 `bull_trend` 使用 `close_shifted`（前一日收盤）後再統一 shift(1) 造成雙重移位（訊號實際看到 2 天前的資料）；改為所有條件統一使用當日值，最後一次性 shift(1)，與 swing.py 邏輯對齊。
- **fix(walkforward)**: 簡化模式（`exit_mode="simple"`）掃描頻率固定為 1（每日），不再受 `scan_freq` 預設值 5 影響；進階模式才允許 UI 滑桿調整掃描頻率，避免漏掉進場訊號。
- **feat(tab_backtest)**: Walk-Forward 子分頁新增「EMA20 最大乖離 (%) ── 0 = 不限」滑桿（0.0–20.0%），允許用戶自訂甜蜜點上限；簡化模式下掃描頻率固定顯示提示，進階模式才顯示頻率滑桿。
- **test**: 新增 `scripts/test_compare_backtest.py` 驗證腳本，對相同參數同時執行 swing.py 與 Walk-Forward，確認修復後兩者結果量級一致（+1014% vs +769%，差距從 >1600% 縮至 ~245%，剩餘差距為進場執行價 close/open 與 min_hold_days 設計差異）。

### v2.9 (2026-03-10)
- **feat(backtest)**: 新增 Walk-Forward 無先視回測器（`strategy/walkforward_backtest.py`），改編自 tw_stock_climber v4.8 設計：逐日推進迴圈，每日只能看到該日及以前的資料，消除先視誤差。
- **feat(backtest)**: 實作六層出場機制優先級：①Climax Exit（正乖離>30% 或爆量+長上影線）②ATR 停損③ATR 目標④Chandelier Exit（追蹤止利）⑤Time Stop（≥15日 且 報酬<5%）⑥EMA 停損，提供更精細的風險控制。
- **feat(tab_backtest)**: 新增第 5 個子分頁「🚀 Walk-Forward 無先視回測」，支援進場參數調整（EMA 乖離、RSI、ADX）、出場參數自訂（ATR 倍數、防守線選擇）、掃描頻率設定，展示買賣點分析圖表、交易明細、CSV 下載。
- **feat(tab_backtest)**: Walk-Forward 新增 `exit_mode` 參數：**簡化模式**（只用防守線 EMA 跌破）與**進階模式**（全六層機制），用戶可依需求選擇，簡化模式適合長期持倉且獲利較佳。
- **refactor(backtest)**: 移除 `WalkForwardBacktester.max_drawdown()` 重複定義，改為複用 `swing.py::calculate_max_drawdown()`，減少代碼維護負擔。
- **refactor(config)**: 新增 `WALK_FORWARD_EXIT_MODES` 集中管理出場模式設定，解決 stringly-typed code 問題；添加出場模式驗證防止無效參數。
- **fix(backtest)**: 修正廢棄的 Pandas 語法 `.fillna(method='ffill')` → `.ffill()`（pandas 2.0+ 相容性）。
- **fix(backtest)**: 修正 Walk-Forward 多層出場機制的縮排錯誤，確保 Climax Exit 等條件正確嵌套於 `else` 子句中。

### v2.8 (2026-03-05)
- **fix(realtime)**: 資金費率備援鏈由單源 Binance 擴充為三層（Binance fapi → Bybit → OKX），`funding_rate_source` 不再顯示 `None`；修正 `dict.get(key, default)` 對值為 `None` 的 key 不回傳預設值的問題（改用 `or` 語法）。
- **fix(tab_swing)**: 新增 `_ma_label()` 將欄位名稱（`EMA_20`）轉為可讀格式（`EMA 20`），避免與 `SMA 20` 混淆；選擇 EMA 20 作為防守線時，圖表不再重複繪製，進場線標籤合併為「EMA 20 (進場 ＆ 防守線)」。
- **fix(tab_macro_compass/chart)**: 多維度長週期主圖第 3 行資金費率，`reindex(method='nearest')` 導致 2021 年前所有日期填充為第一筆定值；修正為對早於 `fund_hist.index[0]` 的日期填 `NaN`，圖表不再顯示錯誤的橫向常數線。
- **feat(tab_macro_compass/B+C1)**: B 段（Level 1/2/3）與 C1 八大指標卡片全面加入「來源：」標籤；Level 1 標示本地計算，Level 2 各指標標示計算公式/DeFiLlama/即時交易所來源，Level 3 宏觀移除「⚠️ FRED 連線失敗 / 靜態備援值」警示文字，改以 `st.caption` 乾淨顯示數據來源。
- **style(layout)**: 新增 `.metric-source` CSS class 供各 Tab 統一顯示小字來源標籤。

### v2.7 (2026-03-05)
- **fix(realtime)**: 即時價格加入 Kraken 現貨 Ticker 與本地 15m DB 雙層備援，企業防火牆封鎖 Binance 時自動切換，不再 fallback 至歷史日線收盤（靜態值）。
- **feat(app)**: 今日大盤速覽 6 大 Metric 各加「來源：XXX」小字標示（Binance / Kraken / 本地DB / 歷史收盤 / DeFiLlama / Alternative.me / Antigravity Proxy / 歷史計算）。
- **refactor(realtime)**: 新增 `price_source`、`funding_rate_source`、`tvl_source` 欄位，來源追蹤從 service 層傳遞，app.py 不再內嵌 `None` 判斷邏輯（修正 leaky abstraction）。
- **refactor(local_db_reader)**: `get_latest_local_price()` 移除多餘的 `os.path.exists()` 檢查（`get_available_years()` 已確認檔案存在，屬 TOCTOU 反模式），改用 try/except；`get_latest_local_price` import 移至 `realtime.py` 頂層。

### v2.6 (2026-03-05)
- **fix(app)**: `@st.fragment` 參數改為純量 float（5 個：`prev_close`, `fallback_price`, `rsi14`, `sma50`, `ahr999`），避免序列化大型 DataFrame 導致 fragment 靜默失效、今日大盤速覽 BTC 現價停止自動更新的問題。
- **fix(tab_dual_invest)**: 行權梯形圖「現價」基準線改用即時 `current_price`（原為歷史日線收盤 `curr_row['close']`）；快取鍵新增 `price // 1000` bucket，價格移動 \$1,000 才重建圖表。
- **fix(tab_swing)**: Kelly 計算機「預計進場價格」預設值改用即時 `current_price`（原為歷史 `curr['close']`）。
- **refactor(app)**: 以 `math.isnan()` 取代 `ahr999 == ahr999` NaN 判斷（語意更明確）；pandas Series 欄位存取改為 `curr['col'] if 'col' in curr.index else default`，防止指標計算局部失敗時 `KeyError`；`current_price` 加入 `float()` 確保型別一致。

### v2.5 (2026-03-05)
- **fix(app)**: 移除 `streamlit-autorefresh` 第三方套件（在 Streamlit Cloud 新版本上不穩定），改用 Streamlit 內建 `@st.fragment(run_every=60)` 將今日大盤速覽包成 fragment，每 60 秒獨立重跑並重取即時數據，不觸發全頁重載，效率與穩定性皆提升。
- **chore(deps)**: `requirements.txt` 移除 `streamlit-autorefresh`。

### v2.4 (2026-03-05)
- **fix(backtest)**: `run_swing_strategy_backtest` 加入 `shift(1)` 防先視偏誤（Look-Ahead Bias）：訊號在第 N 根收盤確認，改於第 N+1 根**開盤價**執行，而非錯誤地使用訊號當根收盤。
- **fix(backtest)**: Sharpe Ratio 改由**日線市值曲線**（equity_daily）計算年化值，取代原本在逐筆交易報酬上乘 √252 的錯誤公式。
- **feat(swing)**: 新增 `run_multitf_backtest()` 多週期回測引擎：日線宏觀過濾（SMA200/金叉）shift(1) 確認後，才允許在 15m 上進場；15m 訊號同樣 shift(1) 執行，並支援固定停損。
- **feat(tab_backtest)**: 新增「📈 多週期回測 (Multi-TF)」子分頁，含日線過濾開關、15m EMA 週期、RSI 閾值、停損百分比等參數，買賣點疊加在日線圖上呈現，停損出場另以橘色 ✗ 標記。
- **perf(tab_backtest)**: 參數最佳化 Grid Search 改用 `ThreadPoolExecutor(max_workers=4)` 並行執行，速度提升 ~3-4x。
- **fix(timezone)**: `service/market_data.py` 與 `service/local_db_reader.py` 全面改用 `timezone.utc`，修正在 UTC+8 環境下 `datetime.strptime().timestamp()` 偏移 8 小時的 bug（影響 DB 查詢邊界與 Binance/Kraken API 起始時間）。

### v2.3 (2026-03-04)
- **fix(ui)**: 修正 Tab 1 名稱「長週期**週期**羅盤」→「長週期羅盤」（移除重複的「週期」字）。
- **feat(bear_bottom)**: 新增 `calculate_market_cycle_score_breakdown()`，返回 `(score, bear_total, bull_total, indicator_rows)`；重構 `calculate_market_cycle_score()` 呼叫 breakdown 函數，消除邏輯重複。
- **feat(tab_macro_compass)**: 油錶圖下方新增「📐 多空評分計算公式」展開面板，逐指標顯示當前值、熊底分、牛頂分、淨貢獻與合計，方便驗證分數合理性（分數長時間不變屬正常現象，非 bug）。
- **fix(market_data)**: T 日數據縫合成功後即時將結果寫回 `BTC_HISTORY.csv`，避免下次 `fetch_market_data()` 仍重複抓取相同缺口。
- **feat(app)**: 引入 `streamlit-autorefresh`，每 60 秒自動重整頁面（後於 v2.5 改用內建 fragment 替代）。

### v2.2 (2026-02-26)
- **feat(swing)**: Tab 2 波段狙擊 UI 全面升級，新增 2x3 條件監控儀表板、動態「策略建議」區塊與外框卡片設計，並加入動態防守線（SMA_50, EMA_20, SMA_200）自訂功能。
- **perf(strategy)**: 波段策略回測引擎 `strategy/swing.py` 放寬進場乖離限制（改抓突破與趨勢確認），並重構底層邏輯支援動態出場均線。
- **feat(realtime)**: 移除 `ccxt` 依賴，全面改用直接 `requests` 呼叫 Binance REST API，並加入 `User-Agent` 偽裝與 SSL 動態驗證，徹底解決企業網路阻擋導致資金費率與未平倉量（OI）抓取失敗/顯示假數據的問題。
- **perf(market_data)**: 為 `yfinance` 建立自訂 Session 與 Header 偽裝，降低在 Streamlit Cloud 遭 Yahoo 阻擋的機率。

### v2.1 (2026-02-26)
- **feat(scripts)**: 新增 `scripts/daily_line_notify.py` 與 `scripts/test_flex_message.py`，實作高質感 LINE Flex Message 決策視覺化面板。
- **feat(github)**: 新增 `.github/workflows/daily_line_notify.yml` 排程，支援台灣時間 09:23 與 15:39 每日雙時段自動推播。
- **feat(market_data)**: 推播腳本內建 Kraken API 穿甲彈備援機制，並支援動態收盤價覆寫以確保指標精準度。

### v2.0 (2026-02-25)
- **perf(service)**: `@st.cache_data(ttl=86400)` SQLite 快取，與 T 日數據縫合技術消除均線斷層。
- **feat(app)**: 新增「今日大盤速覽 (Global Overview Panel)」，包含 6 大全域指標 Metric。
- **feat(handler)**: 合併原 Tab 1 與 Tab 5 為全新「🧭 長週期週期羅盤」，並精簡側邊欄，將策略參數移至各 Tab 內嵌。
- **feat(backtest)**: Tab 4 新增「🔬 最佳參數搜尋 (Grid Search)」，支援最高勝率/ROI 優化目標。

### v1.8 (2026-02-25)
- **feat(core)**: 實作四季理論目標價預測引擎，結合減半週期、倍數遞減模型與冪律走廊。

### v1.7 (2026-02-24)
- **feat(collector)**: 建立本地端 BTC 15m K 線收集器與多年度 SQLite 分割架構，實作第零層數據備援。

### v1.6 (2026-02-24)
- **feat(market_data)**: 新增 CryptoCompare 為第四層歷史數據備援。
- **feat(swing)**: Antigravity 策略升級至 v4，加入 MACD 與 ADX 過濾盤整假信號。

### v1.5 (2026-02-23)
- **perf**: 實作全面 SSL 繞過、非同步 API 請求、SQLite WAL 模式、向量化回測等多項效能優化。

---

**最後更新：2026-12-31（v3.99；版本紀錄以外的段落已對照程式，文中引用的回測數字未重跑）**
