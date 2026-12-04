"""采集器共用工具：接口重试与监控上报。

从 trade.py 提取，供 trade / snapshot 等采集器共用，避免多处重复实现。
"""
from __future__ import annotations

import time

import pandas as pd


def fetch_with_retry(fn, *, retries: int, retry_interval: float):
    """调用 fn 直到拿到非空 DataFrame 或用尽重试次数。"""
    last_exc = None
    for attempt in range(1, retries + 1):
        try:
            df = fn()
            if df is not None and not df.empty:
                return df.copy()
            last_exc = None
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
        if attempt < retries and retry_interval:
            time.sleep(retry_interval)
    if last_exc is not None:
        raise last_exc
    return pd.DataFrame()


def report(monitor, *, category: str, key: str, name: str, status: str, params: dict,
           started: float, attempts: int, rows: int = 0, error: str = "") -> None:
    """统一写监控记录；monitor 为 None 时静默跳过。category 由调用方按数据类型给出。"""
    if monitor is None:
        return
    monitor.record(
        category=category, interface_key=key, interface_name=name,
        status=status, params=params, attempts=attempts, rows=rows,
        error=error, duration_sec=time.time() - started,
    )
