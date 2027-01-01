"""共用工具：handler.components 內各 sub-tab 共享的小函數"""
import io
import pandas as pd
import streamlit as st


def df_to_csv_bytes(df: pd.DataFrame) -> bytes:
    """將 DataFrame 轉換為 UTF-8 BOM 編碼的 CSV bytes，供 st.download_button 使用"""
    buffer = io.StringIO()
    df.to_csv(buffer, index=True, encoding='utf-8-sig')
    return buffer.getvalue().encode('utf-8-sig')


def show_open_trade_note(stats: dict) -> None:
    pnl = stats.get("open_pnl_pct")
    if pnl is not None:
        st.caption(f"勝率與平均損益含 1 筆期末還沒平倉的交易，以期末收盤扣出場成本計（{pnl:+.2f}%）；最終資產未扣這筆出場成本。")


def stop_if_no_indicators(btc: pd.DataFrame, effect: str = "本頁暫停顯示與判斷", extra: tuple = (),
                          nan_last: bool = False) -> bool:
    """技術指標整組算失敗時（app.py 只記警告、不中止）顯示提示並回 True，呼叫端直接 return。

    effect：提示裡寫的後果；extra：該頁另外需要的欄位；
    nan_last：True 時 extra 欄位最後一列是 NaN 也視為缺（預設不檢查，行為不變）。
    不逐欄補預設值：缺均線時若拿現價代替，總經頁會誤判成「深熊築底」。
    """
    missing = [c for c in ('SMA_200', 'SMA_50', 'EMA_20', 'RSI_14', 'ATR', *extra) if c not in btc.columns]
    if nan_last and not btc.empty:
        missing += [c for c in extra if c in btc.columns and pd.isna(btc[c].iloc[-1])]
    if missing:
        st.warning(f"⚠️ 技術指標沒算出來（缺 {'、'.join(missing)}），{effect}。請稍後重新整理。")
    return bool(missing)
