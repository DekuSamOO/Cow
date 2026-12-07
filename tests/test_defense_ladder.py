# -*- coding: utf-8 -*-
"""
tests/test_defense_ladder.py — 1 BTC ROAD 防守推移表守門（2026-07-04 C-1 修正案）

守三件事：
  1. 表內強平價與逆合約公式自洽（1/Liq' = 1/Liq + ΔM/Position_USD；
     常數正本 = vault「1b 馬丁格爾數學稽核.md」實測反推值）
  2. 警報門檻 >= 第 1 階觸發價（2026-08-21 改判，見該測試 docstring）；階梯單調遞減
  3. 推播文案由 DEFENSE_LADDER 動態組裝：含全部觸發價/強平價/條件式提醒，
     且已觸發階標 🔴、未觸發標 ⚪（防止舊版「寫死過時計畫數字」問題復發）
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import pytest

from config import ALERT_PRICE_LOW, DEFENSE_LADDER
from service.notification.facade import build_defense_message

# S-1（2026-07-06）：驗算常數（現況強平價／Position_USD 反推值）改由私有來源載入，
# 公開 repo 讀不到 config_private 時本測試優雅 skip（不影響其他測試套件）。
# 正本：vault「1b 馬丁格爾數學稽核.md」的實測反推常數。
try:
    from config_private import LIQ_BASE as _LIQ_BASE, POSITION_USD as _POSITION_USD
    _HAS_PRIVATE = True
except ImportError:
    _LIQ_BASE = _POSITION_USD = None
    _HAS_PRIVATE = False
try:
    from config_private import LADDER_TARGET_BASE as _TARGET_BASE
except ImportError:
    _TARGET_BASE = {}


def test_ladder_liq_prices_match_formula():
    """逐階重算強平價，與表值誤差須 < 0.5%（表值來自 vault，捨入差可容忍）。

    2026-12-04 語義改版：liq_after＝「只做這一階、被補那台注資後的強平價」，不再逐階累加
    （使用者預定計畫的兩階補的是不同台網格，累加到同一台沒有意義）。
    被補的不是 LIQ_BASE 那台時，由 config_private.LADDER_TARGET_BASE 給該台的強平基準與部位美元。

    三種狀態分開處理（2026-08-24 修：舊版把後兩者混為一談，
    訊息寫「config_private.py 缺失」但其實檔案在，只是無部位）：
      (a) config_private 不存在（公開 repo／Actions）→ skip
      (b) 存在但 LIQ_BASE is None ＝ **無槓桿部位** → 改驗「無部位」的不變量
      (c) 存在且有部位 → 原本的逆合約公式自洽驗算
    """
    if not _HAS_PRIVATE:
        pytest.skip("config_private.py 不存在（公開 repo／Actions 環境屬正常），跳過驗算")
    if _LIQ_BASE is None:
        # 2026-08-24：網格 No.6 止盈平倉後無槓桿部位，強平價不存在。
        # 約定以 liq_after = 0.0 表示「無部位」；若有非 0 值，代表設定又描述了
        # 一個不存在的部位——那正是本次改版要根除的錯誤，必須擋下。
        assert _POSITION_USD is None, \
            'LIQ_BASE 為 None（無部位）時 POSITION_USD 也須為 None，否則兩者不一致'
        bad = [(i, row[3]) for i, row in enumerate(DEFENSE_LADDER, 1) if row[3] != 0.0]
        assert not bad, (
            f'無槓桿部位（LIQ_BASE=None）時階梯的 liq_after 必須全為 0.0，'
            f'但第 {[i for i, _ in bad]} 階仍有非 0 值——設定正在描述不存在的部位')
        return
    for i, (trig, action, add_btc, liq_after, note) in enumerate(DEFENSE_LADDER, 1):
        base_liq, pos_usd = _TARGET_BASE.get(i, (_LIQ_BASE, _POSITION_USD))
        computed = 1.0 / (1.0 / base_liq + add_btc / pos_usd)
        err = abs(computed - liq_after) / liq_after
        # 2026-12-04 容忍度 0.5% → 0.05%：表值本是同式四捨五入；0.5% 抓不到「多算一格」(0.28%) 這類錯
        assert err < 0.0005, (
            f'第{i}階強平價不自洽：表值 {liq_after:,.0f} vs 公式 {computed:,.0f}（誤差 {err:.2%}）')


def test_alert_threshold_leads_stage1_trigger():
    """警報門檻須不低於第 1 階觸發價（2026-08-21 判準修訂）。

    C4 舊判準是嚴格相等（「警報即行動訊號」）——當時第 1 階正好是關馬丁1，
    兩者天然同值。2026-08-21 兩台馬丁在高位連續止盈重啟，兩階最後加倉價上移後
    雙雙落到台股階觸發價**之下**，第 1 階因此換成台股；警報價經使用者複審維持
    原值不跟降，語義改為「高於全部三階、留足台股 T+2 的獨立預警價」
    （vault「1a 1 BTC ROAD」「二、防守機制」〈2026-08-21 重算後的三點結論〉No.3）。

    （數字一律不寫進本檔——CLAUDE.md 陷阱 No.21：公開版控只寫顯假值。
    真值在 config_private.py／DEFENSE_CONFIG_JSON secret／vault 同一節。）

    故判準由 == 放寬為 >=；真正要守的不變量是「警報必須先於任何行動響起」。
    """
    assert ALERT_PRICE_LOW >= DEFENSE_LADDER[0][0], (
        f'警報門檻 {ALERT_PRICE_LOW} 不得低於第 1 階觸發價 {DEFENSE_LADDER[0][0]}'
        f'——低於即「該動手時才響」，台股 T+2 必然來不及')
    assert all(ALERT_PRICE_LOW >= trig for trig, *_ in DEFENSE_LADDER), (
        '警報須高於全部階梯觸發價，否則存在「行動已觸價但警報未響」的階')


def test_liq_base_below_ladder_and_alert():
    """要防守的那台強平價必須低於第 1 階觸發價、且警報至少高它 20%（2026-11-20，余力 D 紅隊 D4 No.7）。

    舊測試只驗「每階強平 < 該階觸發價」「警報 ≥ 各階觸發價」，沒驗 LIQ_BASE 本身：
    新批次若強平高過階梯，等於還沒響就爆。SOP 的「設在最高那台強平價之上」原本只靠人工。
    20% 取自 2026-11-13 拍板時的實際餘裕（警報高 No.7 強平 21.2%）。
    """
    if _LIQ_BASE is None:
        pytest.skip("無槓桿部位（LIQ_BASE=None）或公開環境讀不到 config_private")
    assert _LIQ_BASE < DEFENSE_LADDER[0][0] <= ALERT_PRICE_LOW, (
        '強平價須低於第 1 階觸發價、第 1 階不得高於警報價')
    assert ALERT_PRICE_LOW >= _LIQ_BASE * 1.2, (
        '警報價距要防守那台的強平價不足 20%——開新批次後若強平更高，要改 LIQ_BASE 與階梯')


def test_ladder_monotonic():
    """觸發價遞減、每階強平 < 觸發價；注資必須讓被補那台的強平下降。

    2026-12-04：liq_after 改為各階分開算（可能是不同台），「強平價須遞減」已無意義而拿掉，
    改驗每階 liq_after < 被補那台的基準強平（finance-calc-reviewer 建議）。
    """
    trigs = [s[0] for s in DEFENSE_LADDER]
    assert trigs == sorted(trigs, reverse=True), '觸發價須嚴格遞減'
    for i, (trig, _, _, liq, _) in enumerate(DEFENSE_LADDER, 1):
        assert liq < trig, f'第{i}階強平價須低於其觸發價'
        if _LIQ_BASE is not None:
            base_liq = _TARGET_BASE.get(i, (_LIQ_BASE, _POSITION_USD))[0]
            assert liq < base_liq, f'第{i}階注資後強平須低於被補那台現在的強平'


def test_message_contains_all_stages_and_conditions():
    msg = build_defense_message(53_000.0, now_str='TEST')
    for trig, action, add_btc, liq_after, _ in DEFENSE_LADDER:
        assert f'${trig:,.0f}' in msg, f'文案缺觸發價 {trig}'
        assert f'${liq_after:,.0f}' in msg, f'文案缺強平價 {liq_after}'
    assert 'final_low' in msg, '文案缺條件式提醒（執行前看模型熊底）'
    assert '重算' in msg, '文案缺「馬丁重啟即作廢」提醒'
    # 舊版錯誤數字不得復發（$37,000 單獨出現＝關兩台馬丁的錯置敘述）
    assert '關閉 2 台' not in msg and '$47,000' not in msg


def test_message_stage_marks_follow_price():
    # 測試價由 DEFENSE_LADDER 動態推導（不寫死絕對數字，S-1 覆蓋層後測試不再洩漏真實門檻）
    # 2026-11-20：不再寫死 3 階——馬丁平倉投入後續批次時要拿掉該階（SOP 步驟 6），
    # 階梯可能只剩 1~2 階；最後只剩台股一階也要能過。
    trigs = [s[0] for s in DEFENSE_LADDER]
    n = len(trigs)
    assert n >= 1, '防守階梯至少要有一階'

    def _marks(price):
        msg = build_defense_message(price, now_str='TEST')
        return [next(l for l in msg.splitlines() if f'第{i}階' in l)[0] for i in range(1, n + 1)]

    assert _marks(trigs[0] + 1) == ['⚪'] * n                     # 高於全部：都未觸發
    # 2026-12-07：允許「同觸發價多階」（同一筆台股錢分補兩台）——同價的前 k 階一起觸發
    k = sum(1 for t in trigs if t == trigs[0])
    if k < n:
        mid_price = (trigs[0] + trigs[k]) / 2   # 介於第 1 價位與下一個較低價位之間
        assert _marks(mid_price) == ['🔴'] * k + ['⚪'] * (n - k)
    assert _marks(trigs[-1] - 1) == ['🔴'] * n                    # 低於全部：都已觸發


# ── 靜態重算警語（2026-09-07：P4 馬丁重啟偵測整組移除後改為固定一行）──────

def test_message_keeps_static_recalc_warning():
    """偵測器沒了，但『執行前必對帳重算』這句提醒不可以跟著消失。"""
    msg = build_defense_message(53_000.0, now_str='TEST')
    assert '馬丁若已止盈重啟' in msg and '執行前必對帳重算' in msg


if __name__ == '__main__':
    test_ladder_liq_prices_match_formula()
    test_alert_threshold_leads_stage1_trigger()   # 2026-08-24 修：舊名已於 2026-08-21 改名，此處未同步
    test_ladder_monotonic()
    test_message_contains_all_stages_and_conditions()
    test_message_stage_marks_follow_price()
    test_message_keeps_static_recalc_warning()
    print('防守推移表守門測試通過。')
    print('\n──── 推播文案 dry-run（現價 53,000）────')
    print(build_defense_message(53_000.0))
