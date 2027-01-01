# -*- coding: utf-8 -*-
"""scripts/price_alert_ci.py — 價格警報在 GitHub Actions 上的外殼：公開紀錄只留與防守無關的內容。

repo 是 public：執行紀錄與 artifact 任何人可看。只要看得出「哪一場觸發」，對照當時行情就推得出防守價範圍，
所以觸發與否、事件時間、階梯到價都不可公開；步驟耗時也是公開的（首響要多抓一分半的資料），所以每場補到一樣長。

  run    跑 price_alert.py，全部輸出收進 alert_private.log；公開紀錄只印 price_alert 指定可公開的行（現價）；補到 SLOT_SEC 才結束
  seal   把狀態檔與 alert_private.log 加密成 .enc（先補成固定長度，檔案大小也看不出有沒有事件）
  open   把上一場的 alert_state.json.enc 解回 alert_state.json；解不開（換過金鑰）回傳 3，沒有金鑰或 openssl 回傳 1
  show   在自己的電腦看最近一場的內容：python scripts/price_alert_ci.py show（要 gh 已登入、.env 的 LINE 金鑰與雲端相同）

加密用 openssl（Actions 主機與 Git for Windows 都內建），金鑰＝防守專用的 LINE 金鑰，沒設就用日常那把（同 core/secret_id.py），不加 Python 依賴。
"""
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY_ENV = "LINE_CHANNEL_ACCESS_TOKEN"
DEFENSE_KEY_ENV = "DEFENSE_LINE_CHANNEL_ACCESS_TOKEN"
STATE, LOG, PUBLIC = "alert_state.json", "alert_private.log", "alert_public.log"
STATE_SIZE, LOG_SIZE = 4096, 65536
KEY_CHANGED = 3
SLOT_SEC = 240      # 要大於 price_alert.FUSE2_TIMEOUT_SEC 加上推播時間；超過就補到下一個整數倍


def _path(name):
    return os.path.join(ROOT, name)


def _read(name):
    try:
        with open(_path(name), "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _write(name, data):
    with open(_path(name), "wb") as f:
        f.write(data)


def _remove(*names):
    for n in names:
        if os.path.exists(_path(n)):
            os.remove(_path(n))


def _openssl():
    exe = shutil.which("openssl")
    if not exe and shutil.which("git"):          # Windows 的 PowerShell 找不到 Git 內附的 openssl
        exe = os.path.join(os.path.dirname(os.path.dirname(shutil.which("git"))), "mingw64", "bin", "openssl.exe")
    return exe


def _key_env():
    """用哪把金鑰：順序要和 core/secret_id.py 一樣，否則只設防守通道時狀態檔加密不了。"""
    return DEFENSE_KEY_ENV if os.getenv(DEFENSE_KEY_ENV) else KEY_ENV


def _can_crypt():
    exe = _openssl()
    return bool(os.getenv(_key_env()) and exe and os.path.exists(exe))


def crypt(data: bytes, decrypt: bool = False):
    """openssl AES-256-CBC。沒有金鑰、沒有 openssl、金鑰不對都回 None。"""
    if not _can_crypt():
        return None
    r = subprocess.run([_openssl(), "enc", "-d" if decrypt else "-e", "-aes-256-cbc", "-salt", "-pbkdf2", "-iter", "200000",
                        "-pass", "env:" + _key_env()], input=data, capture_output=True)
    return r.stdout if r.returncode == 0 else None


def _parse_state(blob):
    try:
        state = json.loads(blob)
        return state if isinstance(state, dict) else None
    except (TypeError, ValueError):
        return None


def run() -> int:
    start = time.monotonic()
    _remove(LOG, PUBLIC)
    with open(_path(LOG), "wb") as f:
        rc = subprocess.run([sys.executable, os.path.join(ROOT, "scripts", "price_alert.py")], cwd=ROOT,
                            stdout=f, stderr=subprocess.STDOUT).returncode
    time.sleep(-(time.monotonic() - start) % SLOT_SEC)      # 推播在上面已經送完，這裡只是補時間
    print((_read(PUBLIC) or b"").decode("utf-8", "replace"), end="")
    print("本場檢查結束" + ("（腳本異常，細節在加密紀錄）" if rc else "") + "。觸發與否不印在公開紀錄；要看用 price_alert_ci.py show")
    return rc


def seal() -> int:
    state, log = _read(STATE), _read(LOG)
    if state is None:
        print("沒有狀態檔，不上傳")
        return 0
    size = STATE_SIZE * -(-len(state) // STATE_SIZE)
    for name, data in ((STATE, state.ljust(size, b" ")), (LOG, (log or b"")[-LOG_SIZE:].ljust(LOG_SIZE, b"\0"))):
        enc = crypt(data)
        if enc is None:
            _remove(STATE + ".enc", LOG + ".enc")      # 寧可不上傳並判失敗，也不可上傳沒加密的
            print("::error title=price_alert::狀態檔加密失敗，本場不上傳")
            return 1
        _write(name + ".enc", enc)
    return 0


def open_state() -> int:
    blob = _read(STATE + ".enc")
    _remove(LOG + ".enc")                             # 上一場的紀錄，不可混進這一場
    if blob is None:
        return 0                                      # 2026-12-27 前的狀態檔沒有加密，直接用
    _remove(STATE, STATE + ".enc")
    if not _can_crypt():                              # 不是換金鑰：當還原失敗，不可從空狀態蓋掉好的那份
        print("沒有 LINE 金鑰或 openssl，狀態檔無法解密")
        return 1
    plain = crypt(blob, decrypt=True)
    if _parse_state(plain) is None:                   # 金鑰不對時 openssl 偶爾也會「成功」，所以要驗內容
        print("狀態檔解不開（LINE 金鑰換過？），本場從空狀態開始")
        return KEY_CHANGED
    _write(STATE, plain)
    return 0


def show() -> int:
    from dotenv import load_dotenv
    load_dotenv()
    gh = lambda *a: subprocess.run(["gh", "api", *a], cwd=ROOT, capture_output=True, check=True).stdout      # noqa: E731
    art = gh("repos/{owner}/{repo}/actions/artifacts?name=alert-state&per_page=30", "--jq",
             "[.artifacts[]|select(.expired==false)]|sort_by(.created_at)|last|\"\\(.id) \\(.created_at)\"").decode().split()
    z = zipfile.ZipFile(io.BytesIO(gh("repos/{owner}/{repo}/actions/artifacts/%s/zip" % art[0])))
    print("最近一場：%s（UTC）" % art[1])
    for name in z.namelist():
        data = z.read(name)
        plain = crypt(data, decrypt=True) if name.endswith(".enc") else data
        if plain is None:
            print("%s 解不開：.env 的 %s 與雲端不同，或找不到 openssl" % (name, _key_env()))
            return 1
        print("── %s\n%s" % (name.replace(".enc", ""), plain.rstrip(b"\0 ").decode("utf-8", "replace")))
    return 0


if __name__ == "__main__":
    for s in (sys.stdout, sys.stderr):
        s.reconfigure(encoding="utf-8", errors="replace")
    sys.exit({"run": run, "seal": seal, "open": open_state, "show": show}[sys.argv[1]]())
