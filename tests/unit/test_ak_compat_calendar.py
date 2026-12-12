"""交易日历兼容层：按日缓存 + 线程安全。

背景：akshare 的日历接口内部用 py_mini_racer 初始化 V8，多线程同时进入会 SIGSEGV
（CI 上 webui 并发请求 /api/schedule-windows 时崩过）。这里锁住首次解析并缓存当天结果。
"""
from __future__ import annotations

import threading

from market_data.collectors import ak_compat


def test_trade_calendar_resolved_once_under_concurrency(monkeypatch):
    ak_compat._CAL_CACHE.update(day="", frame=None)
    calls: list[int] = []

    def fake_resolve(names, label):
        def fetch():
            calls.append(1)
            return {"trade_date": ["2026-12-10", "2026-12-11"]}
        return fetch

    monkeypatch.setattr(ak_compat, "_resolve", fake_resolve)
    got: list[dict] = []

    threads = [threading.Thread(target=lambda: got.append(ak_compat.trade_calendar()))
               for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert calls == [1], f"并发下解析了 {len(calls)} 次，应只解析一次"
    assert len(got) == 8
    assert all(g["trade_date"] == ["2026-12-10", "2026-12-11"] for g in got)
    # 再次调用直接命中缓存，不再解析
    ak_compat.trade_calendar()
    assert calls == [1]
