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


def _tag(text: str) -> str:
    key = os.getenv("DEFENSE_LINE_CHANNEL_ACCESS_TOKEN") or os.getenv("LINE_CHANNEL_ACCESS_TOKEN") or _EPHEMERAL
    return hmac.new(key.encode(), text.encode(), hashlib.sha256).hexdigest()[:16]


def secret_id(value) -> str:
    return _tag(f"{float(value):.2f}")


# ── 封存名單：公開狀態檔記「哪幾台推過了」，外人看不出有沒有、有幾台、哪一天變的 ──
# 只存代號還不夠：名單哪天多一筆，對照那天的收盤價就推得出區間上限。
# 所以每場換一個隨機鹽重寫、並用亂數補到固定筆數，每場的內容都不同、長度都一樣。
_SEAL_SIZE = 16


def seal_names(names) -> dict:
    salt = secrets.token_hex(8)
    tags = [_tag(f"{salt}|{n}") for n in sorted(set(names))]
    tags += [secrets.token_hex(8) for _ in range(_SEAL_SIZE - len(tags))]
    return {"salt": salt, "tags": sorted(tags)}


def open_names(seal, candidates) -> list:
    """candidates 裡有哪些名字在封存名單內。換過金鑰就對不起來（頂多多推一次）。"""
    if not isinstance(seal, dict):
        return []
    tags = set(seal.get("tags") or ())
    return [n for n in candidates if _tag(f"{seal.get('salt')}|{n}") in tags]
