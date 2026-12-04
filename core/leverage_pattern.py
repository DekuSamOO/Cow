"""槓桿結構顯示（watcher／BTC_WATCH 即時行情區）：OI 雙單位變化＋價格×OI×主動方型態標籤。

**純顯示、不計分、不是進出場訊號。** 型態門檻（價格 ±1%、OI ±1%、4 小時窗）是描述性判讀門檻，
沒有回測驗證，性質同 scripts/move_attribution.py 的歸因門檻（CONSTITUTION 第 8-12 條）。

為什麼要有：2026-12-03 BTC 9 小時跌約 14%，幣安 OI 以 BTC 計 +14.7%、以美元計只 +2.0%，
使用者看 App 的「OI 變多」誤讀成「多方在 50K 建倉」——實際主動方是賣方（追空）。
兩個坑一起解：①OI 美元口徑會被價格吃掉 → 兩個單位並列；②OI 增加＝多空各多一口 →
要看主動買/賣比才知道誰在主動。研究與禁區：vault `1b 永續合約五指標研究與策略點子`（W1、W2）。

刻意**不**放的東西（勿加回）：
- 全體帳戶多空比的方向解讀（「散戶多→偏空」）＝crypto_quant H005 的規則，F001 前進觀察期間
  不得動用、比較、衍生（至 30 筆或 2027-09-24）。
- 大戶部位多空比的順勢解讀＝crypto_quant H009 已否決（扣成本前沒有方向資訊）。
"""

WINDOW_H = 4          # 型態判讀窗（小時）
PRICE_FLAT_PCT = 1.0  # |價格變化| 小於此值視為持平（描述性門檻，未回測）
OI_FLAT_PCT = 1.0     # |OI（BTC 計）變化| 小於此值視為持平（描述性門檻，未回測）
UNIT_GAP_PT = 5.0     # 兩種單位的 24h 變化差距超過此百分點才加註「美元口徑被價格扭曲」


def pct_change(first, last):
    """(last / first − 1) × 100；資料不全或 first ≤ 0 回 None。"""
    if first is None or last is None or first <= 0:
        return None
    return (last / first - 1) * 100


def classify(price_chg, oi_chg, taker_ratio):
    """價格×OI（BTC 計）×主動買/賣比 → (型態名稱, 一句白話)。任一輸入為 None 回 None。

    主動買/賣比 > 1＝主動買多、< 1＝主動賣多；剛好 = 1 不判主動方，給中性的「跌中／漲中堆積」。
    """
    if price_chg is None or oi_chg is None or taker_ratio is None:
        return None
    up, down = price_chg >= PRICE_FLAT_PCT, price_chg <= -PRICE_FLAT_PCT
    oi_up, oi_down = oi_chg >= OI_FLAT_PCT, oi_chg <= -OI_FLAT_PCT
    buy, sell = taker_ratio > 1, taker_ratio < 1

    if down and oi_up:
        if sell:
            return ("追空堆積", "跌中新開部位、主動賣")
        if buy:
            return ("跌中接多堆積", "跌中新開部位、主動買")
        return ("跌中堆積", "跌中新開部位、買賣相當")
    if down and oi_down:
        return ("多單出清", "跌中部位減少（平倉／強平）")
    if up and oi_up:
        if buy:
            return ("追多堆積", "漲中新開部位、主動買")
        if sell:
            return ("漲中放空堆積", "漲中新開部位、主動賣")
        return ("漲中堆積", "漲中新開部位、買賣相當")
    if up and oi_down:
        return ("空單回補", "漲中部位減少（回補／軋空）")
    # 價格有動、OI 持平：2026-12-04 前會掉到「平靜」，畫面出現「平靜｜價 -2.4%」自相矛盾（closer 驗收抓到）
    if down:
        return ("價跌、槓桿持平", "價格下跌、OI 變化在門檻內")
    if up:
        return ("價漲、槓桿持平", "價格上漲、OI 變化在門檻內")
    if oi_up:
        return ("盤整堆積", "價格持平、槓桿增加")
    if oi_down:
        return ("盤整去槓桿", "價格持平、槓桿減少")
    return ("平靜", "價格與 OI 都持平")


def oi_24h_text(chg_btc, chg_usd):
    """W1：OI 24h 變化兩個單位並列；差距大時加註。缺值回 None（呼叫端不顯示）。"""
    if chg_btc is None or chg_usd is None:
        return None
    # 刻意短：這行是即時行情區最長的一行，再長會把整個面板撐寬（2026-12-04 實測多 2 格）
    s = f"24h 幣 {chg_btc:+.1f}% / USD {chg_usd:+.1f}%"
    if abs(chg_btc - chg_usd) > UNIT_GAP_PT:
        s += " ⚠USD失真"
    return s


def pattern_row(price_chg, oi_chg, taker_ratio):
    """W2：即時行情區一列。資料不全回 '✕ 擷取失敗'（不混為市場訊號）。"""
    head = f"  槓桿型態 {WINDOW_H}h   "
    got = classify(price_chg, oi_chg, taker_ratio)
    if got is None:
        return head + "✕ 擷取失敗"
    name, _ = got
    return (f"{head}{name}｜價 {price_chg:+.1f}%  OI {oi_chg:+.1f}%  主動買/賣 {taker_ratio:.2f}"
            f"｜描述性、未回測")
