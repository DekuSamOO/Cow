# -*- coding: utf-8 -*-
"""防守數字的代號：公開的狀態檔（Actions artifact）要記「這個價格通知過了」，但不可寫出價格。

價格只有幾萬種可能，一般雜湊一試就破，所以用 LINE 金鑰做 HMAC。同一把金鑰、同一個價格 → 同一個代號；
換金鑰 → 代號對不起來，頂多多推一次。
"""
import hashlib
import hmac
import os
import secrets

# 兩把金鑰都沒有時用一次性隨機值：寧可下次對不起來多推一次，也不存猜得出來的代號
_EPHEMERAL = secrets.token_hex(32)


def secret_id(value) -> str:
    key = os.getenv("DEFENSE_LINE_CHANNEL_ACCESS_TOKEN") or os.getenv("LINE_CHANNEL_ACCESS_TOKEN") or _EPHEMERAL
    return hmac.new(key.encode(), f"{float(value):.2f}".encode(), hashlib.sha256).hexdigest()[:16]
