import requests
import time
import logging
import urllib3
from config import SSL_VERIFY
from typing import Dict, Any, Optional

logger = logging.getLogger(__name__)

if not SSL_VERIFY:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

DEFAULT_TIMEOUT = 10
DEFAULT_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36"

def safe_get(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    params: Optional[Dict[str, Any]] = None,
    timeout: int = DEFAULT_TIMEOUT,
    retries: int = 2,
    backoff_factor: float = 0.5,
    verify: Optional[bool] = None
) -> requests.Response:
    """
    統一的 GET 請求封裝，包含自動重試、超時控制與假裝 User-Agent。
    """
    _verify = verify if verify is not None else SSL_VERIFY
    _headers = headers or {}
    if "User-Agent" not in _headers:
        _headers["User-Agent"] = DEFAULT_USER_AGENT
    # 不請求 brotli：部分環境 urllib3 的 br streaming 解碼器有 bug
    # （"decoder process called with data when can_accept_more_data() is False"），
    # 會讓 DeFiLlama 等回 br 的端點整包失敗。限定 gzip/deflate 從源頭避開。
    if "Accept-Encoding" not in _headers:
        _headers["Accept-Encoding"] = "gzip, deflate"

    last_exception = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(
                url,
                headers=_headers,
                params=params,
                timeout=timeout,
                verify=_verify
            )
            resp.raise_for_status()
            return resp
        except requests.exceptions.RequestException as e:
            last_exception = e
            if attempt < retries:
                sleep_time = backoff_factor * (2 ** attempt)
                logger.warning(f"[http_client] Request to {url} failed: {e}. Retrying in {sleep_time}s...")
                time.sleep(sleep_time)
            else:
                logger.error(f"[http_client] Request to {url} failed after {retries} retries: {e}")
                
    if last_exception:
        raise last_exception
    raise RuntimeError("Unknown error")

def _post_retryable(exc: Exception, idempotent: bool, retry_statuses: tuple) -> bool:
    """這次 POST 失敗能不能安全重送（規則見 safe_post）。"""
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    if isinstance(exc, requests.exceptions.HTTPError):
        code = exc.response.status_code if exc.response is not None else None
        return code in retry_statuses or (idempotent and code is not None and code >= 500)
    return idempotent and isinstance(exc, (requests.exceptions.Timeout,
                                           requests.exceptions.ConnectionError))


def safe_post(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    json: Optional[Dict[str, Any]] = None,
    data: Optional[Any] = None,
    timeout: int = DEFAULT_TIMEOUT,
    retries: int = 2,
    backoff_factor: float = 0.5,
    verify: Optional[bool] = None,
    idempotent: bool = False,
    retry_statuses: tuple = (),
) -> requests.Response:
    """
    統一的 POST 請求封裝。

    重試規則（2026-12-26，舊版所有錯誤都重試，逾時會把同一則推播送兩三次）：
      idempotent=False（預設）：只重試「連線都沒建立」（ConnectTimeout）。讀取逾時、連線中斷、5xx
        都可能是對方已經收下、只是回應沒回來，重送就會重複。
      idempotent=True：呼叫端保證重送不會重複（例：LINE 帶 X-Line-Retry-Key、純查詢型 API）
        → 逾時、連線錯誤、5xx 都重試。
      4xx 一律不重試（重送結果不會變）；要例外就列在 retry_statuses（例：Gemini 的 429）。
    """
    _verify = verify if verify is not None else SSL_VERIFY
    _headers = headers or {}
    
    last_exception = None
    for attempt in range(retries + 1):
        try:
            resp = requests.post(
                url,
                headers=_headers,
                json=json,
                data=data,
                timeout=timeout,
                verify=_verify
            )
            resp.raise_for_status()
            return resp
        except requests.exceptions.RequestException as e:
            last_exception = e
            if attempt < retries and _post_retryable(e, idempotent, retry_statuses):
                sleep_time = backoff_factor * (2 ** attempt)
                logger.warning(f"[http_client] POST to {url} failed: {e}. Retrying in {sleep_time}s...")
                time.sleep(sleep_time)
            else:
                logger.error(f"[http_client] POST to {url} failed after {attempt} retries: {e}")
                break
                
    if last_exception:
        raise last_exception
    raise RuntimeError("Unknown error")
