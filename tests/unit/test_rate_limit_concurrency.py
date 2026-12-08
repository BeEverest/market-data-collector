"""节流器并发化（方案 D）的行为约束。

改造前是「相邻请求至少间隔 N 秒」的串行锁：34 只 ETF 净值 × 1.2s ≈ 50s。
改造后要求同时满足三件事，缺一不可：
1. 速率仍受控（不能让源站看到突发流量）；
2. 允许并发（否则净值采集无法提速）；
3. 连续失败自动降速并冷却（防封号），恢复后再逐步提速。
"""
from __future__ import annotations

import threading
import time

from market_data.collectors.rate_limit import RateLimiter


def test_single_thread_pacing_keeps_interval():
    """单线程下仍按最小间隔派发，不能被令牌桶放大成突发。"""
    lim = RateLimiter(min_interval=0.05, jitter=0.0, concurrency=1)
    started = time.monotonic()
    for _ in range(5):
        lim.wait()
    elapsed = time.monotonic() - started
    # 5 次请求，首令牌立即可用，其余 4 次各等 50ms
    assert 0.15 <= elapsed <= 0.45


def test_concurrency_lets_requests_overlap():
    """并发槽位应让 N 个请求同时进行，总耗时接近单次而不是 N 倍。

    这是本方案的核心收益：34 只净值从 50s 降到 5s 量级。
    """
    lim = RateLimiter(min_interval=0.01, jitter=0.0, concurrency=4)
    results: list[float] = []
    lock = threading.Lock()

    def worker():
        with lim.slot():
            lim.wait()
            started = time.monotonic()
            time.sleep(0.15)  # 模拟一次 HTTP 往返
            with lock:
                results.append(time.monotonic() - started)

    threads = [threading.Thread(target=worker) for _ in range(4)]
    started = time.monotonic()
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    total = time.monotonic() - started
    assert len(results) == 4
    # 4 个 150ms 的请求若串行需 600ms，并发后应显著更快
    assert total < 0.45, f"并发未生效：{total:.2f}s"


def test_consecutive_failures_slow_down_and_cool():
    """连续 3 次失败：间隔翻倍 + 进入冷却，冷却期内 wait() 会等待。"""
    lim = RateLimiter(min_interval=0.05, jitter=0.0, concurrency=2)
    for _ in range(3):
        lim.report(False)
    st = lim.stats
    assert st["min_interval"] > 0.05, "失败后应变慢"
    assert st["cool_remaining"] > 0, "失败后应进入冷却期"


def test_success_streak_recovers_speed():
    """连续成功达到阈值后，间隔逐步恢复，避免一次故障永久降速。"""
    lim = RateLimiter(min_interval=0.05, jitter=0.0, concurrency=1)
    for _ in range(3):
        lim.report(False)
    slowed = lim.stats["min_interval"]
    lim._cool_until = 0.0  # 跳过冷却，只验证恢复逻辑
    for _ in range(lim.RECOVER_STREAK):
        lim.report(True)
    assert lim.stats["min_interval"] < slowed


def test_configure_switches_concurrency_at_runtime():
    """配置变更应即时生效（Web 端保存配置后无需重启）。"""
    lim = RateLimiter(min_interval=0.3, jitter=0.1, concurrency=1)
    lim.configure(min_interval=0.2, jitter=0.0, concurrency=6)
    st = lim.stats
    assert st["concurrency"] == 6
    assert abs(st["min_interval"] - 0.2) < 1e-6
    assert lim.jitter == 0.0
