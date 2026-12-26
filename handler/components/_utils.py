"""共用工具：handler.components 內各 sub-tab 共享的小函數"""
import io
import pandas as pd
import streamlit as st


def df_to_csv_bytes(df: pd.DataFrame) -> bytes:
    """將 DataFrame 轉換為 UTF-8 BOM 編碼的 CSV bytes，供 st.download_button 使用"""
    buffer = io.StringIO()
    df.to_csv(buffer, index=True, encoding='utf-8-sig')
    return buffer.getvalue().encode('utf-8-sig')


def stop_if_no_indicators(btc: pd.DataFrame, effect: str = "本頁暫停顯示與判斷", extra: tuple = ()) -> bool:
    """技術指標整組算失敗時（app.py 只記警告、不中止）顯示提示並回 True，呼叫端直接 return。

    effect：提示裡寫的後果；extra：該頁另外需要的欄位。
    不逐欄補預設值：缺均線時若拿現價代替，總經頁會誤判成「深熊築底」。
    """
    missing = [c for c in ('SMA_200', 'SMA_50', 'EMA_20', 'RSI_14', 'ATR', *extra) if c not in btc.columns]
    if missing:
        st.warning(f"⚠️ 技術指標沒算出來（缺 {'、'.join(missing)}），{effect}。請稍後重新整理。")
    return bool(missing)
