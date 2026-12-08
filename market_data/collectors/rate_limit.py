"""外部接口请求节流器（并发安全版）。

背景：交易所与数据接口（尤其深交所 fund.szse.cn、天天基金净值）对短时间内
密集请求会直接断开连接（RemoteDisconnected）甚至封 IP，表现为采集失败。
改造前是「相邻请求至少间隔 N 秒」的串行节流：34 只 ETF 净值 × (1.2s + 抖动)
≈ 50s，采集总时长被锁死在外部接口的串行节奏上。

现在改成**令牌桶 + 并发上限 + 自适应降速**三件套：

1. 令牌桶：整体速率仍受控（每秒 1/min_interval 个请求），但允许 `concurrency`
   个请求同时在飞——HTTP 往返的等待时间被利用起来，而请求节律对源站依旧平稳；
2. 并发上限：`concurrency` 个信号量，避免瞬间打出几十个连接被判定为爬虫；
3. 自适应降速：连续 3 次失败立即进入冷却期并把间隔翻倍（上限 5s/次），
   连续成功 20 次后再逐步恢复。这是「防封号」的核心：宁可慢一点，
   也不能把源站惹毛。

线程安全：令牌桶与失败计数都在锁内，但等待睡眠在锁外——否则并发线程会
互相把对方的等待时间串起来，退化成串行。
"""
from __future__ import annotations

import contextlib
import random
import threading
import time


class RateLimiter:
    """令牌桶 + 并发上限 + 失败自适应降速。"""

    # 连续失败触发冷却的次数
    FAIL_THRESHOLD = 3
    # 冷却时长（秒）：期间所有请求先等冷却结束
    COOL_SEC = 60.0
    # 降速上限：单次间隔不超过 5 秒（再慢就不如改用备用源）
    MAX_INTERVAL = 5.0
    # 连续成功多少次后尝试恢复一档速度
    RECOVER_STREAK = 20

    def __init__(self, min_interval: float = 0.0, jitter: float = 0.0,
                 concurrency: int = 1):
        self._base_interval = max(0.0, float(min_interval))
        self.min_interval = self._base_interval
        self.jitter = max(0.0, float(jitter))
        self.concurrency = max(1, int(concurrency))
        self._capacity = float(self.concurrency)
        self._tokens = self._capacity
        self._updated = time.monotonic()
        self._lock = threading.Lock()
        self._sem = threading.BoundedSemaphore(self.concurrency)
        self._cool_until = 0.0
        self._fails = 0
        self._ok_streak = 0

    # ---- 配置 ----
    def configure(self, min_interval: float | None = None,
                  jitter: float | None = None,
                  concurrency: int | None = None) -> None:
        with self._lock:
            if min_interval is not None:
                self._base_interval = max(0.0, float(min_interval))
                self.min_interval = self._base_interval
            if jitter is not None:
                self.jitter = max(0.0, float(jitter))
            if concurrency is not None:
                new = max(1, int(concurrency))
                if new != self.concurrency:
                    self.concurrency = new
                    self._capacity = float(new)
                    self._tokens = min(self._tokens, self._capacity)
                    self._sem = threading.BoundedSemaphore(new)

    @property
    def stats(self) -> dict:
        with self._lock:
            return {"min_interval": round(self.min_interval, 3),
                    "base_interval": round(self._base_interval, 3),
                    "jitter": self.jitter, "concurrency": self.concurrency,
                    "fails": self._fails,
                    "cool_remaining": max(0.0, round(self._cool_until - time.monotonic(), 1))}

    # ---- 并发槽位 ----
    @contextlib.contextmanager
    def slot(self):
        """占用一个「在飞请求」名额；与 wait() 配合使用，缺一不可。"""
        self._sem.acquire()
        try:
            yield
        finally:
            self._sem.release()

    # ---- 令牌 ----
    def wait(self) -> None:
        """请求前调用：先等冷却结束，再取一个令牌。"""
        now = time.monotonic()
        if now < self._cool_until:
            time.sleep(min(self._cool_until - now, 10.0))
        if self.min_interval <= 0 and self.jitter <= 0:
            return
        while True:
            with self._lock:
                interval = self.min_interval
                if interval <= 0:
                    break
                now = time.monotonic()
                rate = 1.0 / interval
                self._tokens = min(self._capacity,
                                   self._tokens + (now - self._updated) * rate)
                self._updated = now
                if self._tokens >= 1.0:
                    self._tokens -= 1.0
                    break
                wait_for = (1.0 - self._tokens) / rate
            time.sleep(min(max(wait_for, 0.01), 1.0))
        if self.jitter > 0:
            time.sleep(random.uniform(0, self.jitter))

    # ---- 反馈 ----
    def report(self, ok: bool) -> None:
        """上报一次请求结果：连续失败触发冷却 + 降速，连续成功缓慢恢复。"""
        with self._lock:
            if ok:
                self._fails = 0
                self._ok_streak += 1
                if self._ok_streak >= self.RECOVER_STREAK and self.min_interval > self._base_interval:
                    self.min_interval = max(self._base_interval, self.min_interval / 2)
                    self._ok_streak = 0
                return
            self._fails += 1
            self._ok_streak = 0
            if self._fails >= self.FAIL_THRESHOLD:
                self._cool_until = time.monotonic() + self.COOL_SEC
                self.min_interval = min(max(self.min_interval * 2, 0.5), self.MAX_INTERVAL)
                self._fails = 0
                # 令牌清零：否则冷却结束瞬间会一次性放出 concurrency 个请求
                self._tokens = 0.0
                self._updated = time.monotonic()

    def reset(self) -> None:
        with self._lock:
            self._tokens = self._capacity
            self._updated = time.monotonic()
            self._cool_until = 0.0
            self._fails = 0
            self._ok_streak = 0
            self.min_interval = self._base_interval


# 进程内默认节流器；默认不节流，由采集入口按配置开启。
_default = RateLimiter()

# 深交所专用：fund.szse.cn 对连续请求极敏感，独立更慢的节律。
_szse = RateLimiter()

# 天天基金净值专用：单只一次分页请求，源站容忍度高于交易所但也不能放任；
# 与通用节流分离是为了让 34 只净值可以并发跑，而不被「通用 1.2s」串行拖住。
_nav = RateLimiter()


def get_limiter() -> RateLimiter:
    return _default


def get_szse_limiter() -> RateLimiter:
    return _szse


def get_nav_limiter() -> RateLimiter:
    return _nav


def configure(min_interval: float | None = None, jitter: float | None = None,
              concurrency: int | None = None) -> None:
    _default.configure(min_interval, jitter, concurrency)


def configure_szse(min_interval: float | None = None, jitter: float | None = None,
                   concurrency: int | None = None) -> None:
    _szse.configure(min_interval, jitter, concurrency)


def configure_nav(min_interval: float | None = None, jitter: float | None = None,
                  concurrency: int | None = None) -> None:
    _nav.configure(min_interval, jitter, concurrency)


def wait() -> None:
    _default.wait()


def wait_szse() -> None:
    _szse.wait()


def wait_nav() -> None:
    _nav.wait()
