"""交易日历工具：解析"最近一个交易日"采集锚点。

背景：定时调度常在凌晨运行，此时"今天"的交易所份额/净值数据尚未披露
（交易所 T 日份额于 T+1 早间才最终更新），若采集区间结束日取"今天"，
上交所按日查询会返回空数据并记为失败。因此默认区间锚定到
**最近一个已结束的交易日**（严格早于今天的最近交易日，T-1）。

数据源与 ETF 交易日历一致：akshare 新浪交易日历（新名 calendar_trade_date_hist_sina，
        旧名 tool_trade_date_hist_sina，由 collectors/ak_compat 做版本兼容）。
失败时回退到"昨天"（自然日），保证采集流程不中断。

性能约定：`/api/status` 每 5 秒轮询一次并取「最近交易日」，而新浪日历接口需
0.3~1.5s。因此日历结果落盘到 data/trade_calendar.json，进程内缓存 10 分钟；
缓存过期后先用磁盘值立即返回，网络刷新交给后台线程，保证接口不阻塞。
"""
from __future__ import annotations

from typing import Any

import json
import logging
import threading
import time
from datetime import date, datetime, timedelta
from pathlib import Path

logger = logging.getLogger(__name__)

# 交易日历一年才变一次，但每次调用都要联网拉全量。
# 三级缓存：进程内存(10min) -> 磁盘文件(跨重启) -> 网络(仅首次/跨年)。
_CAL_CACHE: dict[str, Any] = {"at": 0.0, "day": "", "dates": []}
_CAL_TTL_SEC = 600.0
_CAL_FILE = Path(__file__).resolve().parents[2] / "data" / "trade_calendar.json"

_refresh_lock = threading.Lock()
_fetch_lock = threading.Lock()
_refreshing = {"on": False}


def _load_file() -> list[str]:
    """读取磁盘缓存的交易日列表；缺失或损坏返回空列表。"""
    try:
        raw = json.loads(_CAL_FILE.read_text(encoding="utf-8"))
        dates = raw.get("dates") if isinstance(raw, dict) else raw
        if isinstance(dates, list) and dates:
            return sorted(str(d) for d in dates)
    except FileNotFoundError:
        pass
    except Exception as exc:  # noqa: BLE001 - 缓存损坏不应影响主流程
        logger.warning("交易日历缓存读取失败：%s", exc)
    return []


def _save_file(dates: list[str]) -> None:
    try:
        _CAL_FILE.parent.mkdir(parents=True, exist_ok=True)
        tmp = _CAL_FILE.with_suffix(".json.tmp")
        tmp.write_text(
            json.dumps({"updated": datetime.now().isoformat(timespec="seconds"), "dates": dates},
                       ensure_ascii=False),
            encoding="utf-8",
        )
        tmp.replace(_CAL_FILE)
    except Exception as exc:  # noqa: BLE001 - 只读挂载等场景忽略即可
        logger.warning("交易日历缓存写入失败：%s", exc)


def _fetch_remote() -> list[str]:
    """联网拉取全量交易日历；失败抛异常。"""
    from market_data.collectors.ak_compat import trade_calendar
    import pandas as pd

    cal = trade_calendar()
    dates = pd.to_datetime(cal["trade_date"], errors="coerce").dt.strftime("%Y-%m-%d")
    return sorted(d for d in dates.tolist() if isinstance(d, str))


def _refresh_in_background() -> None:
    """后台刷新磁盘与内存缓存，避免接口等待网络。"""
    with _refresh_lock:
        if _refreshing["on"]:
            return
        _refreshing["on"] = True

    def _run() -> None:
        try:
            dates = _fetch_remote()
            if dates:
                _save_file(dates)
                _CAL_CACHE.update({"at": time.time(), "day": date.today().isoformat(),
                                   "dates": dates})
        except Exception as exc:  # noqa: BLE001 - 后台刷新失败保留旧值
            logger.warning("交易日历后台刷新失败，继续使用缓存：%s", exc)
        finally:
            with _refresh_lock:
                _refreshing["on"] = False

    threading.Thread(target=_run, name="trade-calendar-refresh", daemon=True).start()


def _calendar_dates() -> list[str]:
    """返回升序的 YYYY-MM-DD 交易日列表；失败返回空列表。

    命中顺序：内存缓存 -> 磁盘缓存（并后台刷新）-> 网络同步（仅首次或跨年）。
    """
    today = date.today().isoformat()
    cached = _CAL_CACHE.get("dates") or []
    if cached and _CAL_CACHE.get("day") == today and \
            time.time() - float(_CAL_CACHE.get("at") or 0) < _CAL_TTL_SEC:
        return list(cached)

    file_dates = _load_file()
    if file_dates and file_dates[-1] >= today:
        # 磁盘缓存已覆盖今天：立即可用，网络刷新转后台。
        # 跨年后文件末尾日期会小于今天，此判断天然失效，走一次同步拉取补齐。
        _CAL_CACHE.update({"at": time.time(), "day": today, "dates": file_dates})
        _refresh_in_background()
        return list(file_dates)

    try:
        # 串行化首次拉取：并发请求只需一个真正联网，其余等锁后直接命中缓存。
        with _fetch_lock:
            cached = _CAL_CACHE.get("dates") or []
            if cached and _CAL_CACHE.get("day") == today:
                return list(cached)
            dates = _fetch_remote()
    except Exception as exc:  # noqa: BLE001 - 交易日历不可用时降级
        logger.warning("交易日历获取失败，降级为自然日回退：%s", exc)
        return list(file_dates) or list(cached)
    if dates:
        _save_file(dates)
        _CAL_CACHE.update({"at": time.time(), "day": today, "dates": dates})
        return dates
    return list(file_dates) or list(cached)


def last_completed_trade_day(reference: date | None = None) -> str:
    """返回严格早于 reference（默认今天）的最近一个交易日 YYYY-MM-DD。

    - 优先取交易日历中 < 今天的最近交易日；
    - 交易日历不可用/无结果时，回退到昨天（自然日），跳过周末。
    """
    today = reference or date.today()
    cal = _calendar_dates()
    if cal:
        earlier = [d for d in cal if d < today.isoformat()]
        if earlier:
            return earlier[-1]
    # 降级：最近的工作日（严格早于 today）
    fallback = today - timedelta(days=1)
    while fallback.weekday() >= 5:  # 5=周六, 6=周日
        fallback -= timedelta(days=1)
    return fallback.isoformat()


def last_completed_trade_day_n(n: int = 1, reference: date | None = None) -> str:
    """返回严格早于 reference 的第 n 个已结束交易日（n=1 → T-1，n=2 → T-2）。

    与 last_completed_trade_day 共用同一份交易日历与周末回退降级策略，
    供定时任务的「采集窗口」把 tN 模式解析成具体单日。
    """
    n = max(1, int(n))
    today = reference or date.today()
    cal = _calendar_dates()
    if cal:
        earlier = sorted(d for d in cal if d < today.isoformat())
        if len(earlier) >= n:
            return earlier[-n]
    fallback = today - timedelta(days=1)
    seen = 0
    while True:
        if fallback.weekday() < 5:  # 跳过周末
            seen += 1
            if seen == n:
                return fallback.isoformat()
        fallback -= timedelta(days=1)


def resolve_default_end(end_date: str | None, reference: date | None = None) -> str:
    """解析采集结束日：显式 end_date 优先，否则取最近一个已结束交易日。"""
    return (end_date or "").strip() or last_completed_trade_day(reference)

def trade_dates_between(start_date: str, end_date: str) -> list[str]:
    """返回 [start_date, end_date] 区间内的交易日（YYYY-MM-DD 升序）。

    交易日历不可用时降级为工作日（周一至周五）；区间非法返回空列表。
    """
    lo, hi = str(start_date or "")[:10], str(end_date or "")[:10]
    if not lo or not hi or lo > hi:
        return []
    # 优先只用磁盘缓存（覆盖请求区间时）：避免为只读区间查询触发联网/后台 V8
    cached = _load_file()
    if cached and cached[0] <= lo and cached[-1] >= hi:
        return [d for d in cached if lo <= d <= hi]
    cal = _calendar_dates()
    if cal:
        dates = [d for d in cal if lo <= d <= hi]
        # 日历缓存可能尚未覆盖到未来年份：区间尾部晚于日历最后一天时补工作日
        if dates or hi <= cal[-1]:
            return dates
    from datetime import date as _date, timedelta

    try:
        cur = _date.fromisoformat(lo)
        end = _date.fromisoformat(hi)
    except ValueError:
        return []
    out: list[str] = []
    while cur <= end:
        if cur.weekday() < 5:
            out.append(cur.isoformat())
        cur += timedelta(days=1)
    return out
