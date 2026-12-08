"""
A 股主要指数日频采集（口径：每个交易日）。

标的：上证指数 / 上证50 / 沪深300 / 中证A500 / 中证500 / 中证1000 / 科创50 / 创业板指
      + COMEX黄金（990001，新浪外盘期货 GC，单位美元/盎司，按「指数」分类采集并入库）
      其中 000852 官方名称为「中证1000」，与看板 ETF 标签「中证1000」一致；
      中证500 为 Web 新增指数预设项，纳入目录后可直接保存配置并按需采集。
数据源：A 股指数走 akshare index_zh_daily_sina（旧名 stock_zh_index_daily 由
        collectors/ak_compat 做版本兼容）；COMEX 黄金走 futures_foreign_hist_sina。
涨跌幅：由相邻交易日收盘价计算（首日为空）。

输出字段：指数代码 / 指数名称 / 交易日期 / 开盘价 / 最高价 / 最低价 /
          收盘价 / 成交量 / 涨跌幅(%) / 数据源 / 采集时间

采集范围：默认最近一个已结束交易日（可由 start_date / end_date 覆盖；lookback_days 为旧版自然日回退，仅兼容用）。
运维监控：每个指数接口一次调用，记录到 Monitor（状态/失败原因/重试次数/耗时）。
"""
from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta

import pandas as pd

from ._shared import fetch_with_retry, report
from .ak_compat import (
    futures_foreign_daily,
    futures_foreign_daily_name,
    index_daily,
    index_daily_name,
)
from .trade_calendar import last_completed_trade_day

from market_data.monitoring import describe_failure

logger = logging.getLogger(__name__)

SOURCE = "新浪财经（akshare 封装）"

# 指数目录：代码 -> (名称, akshare symbol)
INDEX_CATALOG: dict[str, dict] = {
    "000001": {"name": "上证指数", "symbol": "sh000001"},
    "000016": {"name": "上证50", "symbol": "sh000016"},
    "000300": {"name": "沪深300", "symbol": "sh000300"},
    "000510": {"name": "中证A500", "symbol": "sh000510"},
    "000905": {"name": "中证500", "symbol": "sh000905"},
    "000852": {"name": "中证1000", "symbol": "sh000852"},
    "000688": {"name": "科创50", "symbol": "sh000688"},
    "399006": {"name": "创业板指", "symbol": "sz399006"},
    # 外盘商品：沿用 6 位数字代码，兼容配置校验/存储 biz_key/看板代码过滤的 zfill(6) 约定。
    # 真实合约代码 GC 放在 symbol，接口与单位单独声明，目录里仍归属「指数」分类。
    "990001": {
        "name": "COMEX黄金",
        "symbol": "GC",
        "unit": "美元/盎司",
        "source": "新浪财经外盘期货（akshare 封装）",
        "iface": "futures_foreign_hist_sina",
        "iface_key": "futures.GC",
    },
}

OUTPUT_COLUMNS = [
    "指数代码", "指数名称", "交易日期",
    "开盘价", "最高价", "最低价", "收盘价", "成交量", "涨跌幅(%)",
    "数据源", "采集时间",
]

DEFAULT_LOOKBACK_DAYS = 365


def catalog() -> list[dict]:
    """返回指数目录（含代码/名称/数据源），供 Web 精确采集下拉。"""
    return [
        {"code": code, "name": meta["name"],
         "iface": meta.get("iface_key", f"index.{meta['symbol']}"),
         "unit": meta.get("unit", "点"), "granularity": "交易日",
         "source": meta.get("source", SOURCE)}
        for code, meta in INDEX_CATALOG.items()
    ]


def _default_range(lookback_days: int = DEFAULT_LOOKBACK_DAYS) -> tuple[str, str]:
    today = date.today()
    start = today - timedelta(days=lookback_days)
    return start.isoformat(), today.isoformat()


def _fetch_index(symbol: str, *, retries: int = 1, retry_interval: float = 0.0,
                 iface: str = "index_zh_daily_sina") -> pd.DataFrame:
    """调用 akshare 获取单个标的的全历史日线（不做范围过滤）。

    iface 由目录项声明：A 股指数走 index_zh_daily_sina，COMEX 黄金走
    futures_foreign_hist_sina；两者返回列一致（date/open/high/low/close/volume）。
    """
    fetch = (futures_foreign_daily if iface == "futures_foreign_hist_sina"
             else index_daily)
    return fetch_with_retry(lambda: fetch(symbol),
                            retries=retries, retry_interval=retry_interval)


def collect_index(
    codes: list[str] | None = None,
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    lookback_days: int = DEFAULT_LOOKBACK_DAYS,
    monitor=None,
    retries: int = 1,
    retry_interval: float = 0.0,
) -> pd.DataFrame:
    """采集主要指数日频数据，返回统一 schema 的 DataFrame。

    codes       : 指数代码列表（6 位）；留空采集全部目录标的
    start/end   : YYYY-MM-DD；两者留空时默认采集最近一个已结束交易日
                  （凌晨运行时"今天"行情未生成，锚定 T-1 交易日）
    """
    targets = [str(c).strip().zfill(6) for c in (codes or list(INDEX_CATALOG)) if str(c).strip()]
    targets = [c for c in dict.fromkeys(targets) if c in INDEX_CATALOG]
    if not targets:
        logger.warning("指数代码为空或均不在目录中，未采集")
        return pd.DataFrame(columns=OUTPUT_COLUMNS)

    if not start_date and not end_date:
        # 默认：最近一个已结束交易日（单日）；显式 start/end 仍最高优先
        day = last_completed_trade_day()
        start_date = end_date = day
        logger.info("指数采集默认区间：%s（最近已结束交易日）", day)
    elif not start_date or not end_date:
        # 单边指定时用默认范围补齐另一侧（保留旧行为，按 lookback_days 自然日）
        d_start, d_end = _default_range(lookback_days)
        start_date = start_date or d_start
        end_date = end_date or d_end
    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    frames: list[pd.DataFrame] = []
    for code in targets:
        meta = INDEX_CATALOG[code]
        symbol = meta["symbol"]
        iface = meta.get("iface", "index_zh_daily_sina")
        source = meta.get("source", SOURCE)
        interface_name = (futures_foreign_daily_name() if iface == "futures_foreign_hist_sina"
                          else index_daily_name())
        key = meta.get("iface_key", f"index.{symbol}")
        started = time.time()
        attempts = 0
        try:
            raw = _fetch_index(symbol, retries=retries, retry_interval=retry_interval,
                               iface=iface)
            attempts = max(1, retries)
            if raw.empty:
                raise ValueError("接口返回空数据（无有效记录）")
            df = raw.copy()
            df["date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
            df = df.dropna(subset=["date"])
            df = df.sort_values("date").reset_index(drop=True)
            # 涨跌幅依赖「相邻交易日收盘价」，必须对完整历史先算、再裁剪目标区间。
            # 定时调度按最近一个交易日采集（start=end）时，若先裁剪只剩 1 行，
            # pct_change() 没有前一日基准会返回 NaN，导致当日涨跌幅缺失。
            close_all = pd.to_numeric(df["close"], errors="coerce")
            df["涨跌幅(%)"] = (close_all.pct_change() * 100).round(4)
            df = df[(df["date"] >= start_date) & (df["date"] <= end_date)]
            if df.empty:
                raise ValueError(f"区间 {start_date}~{end_date} 内无交易日数据")
            out = pd.DataFrame({
                "指数代码": code,
                "指数名称": meta["name"],
                "交易日期": df["date"].values,
                "开盘价": pd.to_numeric(df["open"], errors="coerce").values,
                "最高价": pd.to_numeric(df["high"], errors="coerce").values,
                "最低价": pd.to_numeric(df["low"], errors="coerce").values,
                "收盘价": pd.to_numeric(df["close"], errors="coerce").values,
                "成交量": pd.to_numeric(df["volume"], errors="coerce").values,
                "涨跌幅(%)": df["涨跌幅(%)"].values,
            })
            out["数据源"] = source
            out["采集时间"] = collected_at
            out = out[OUTPUT_COLUMNS]
            frames.append(out)
            report(monitor, category="指数", key=key, name=meta["name"], status="success",
                   params={"code": code, "symbol": symbol, "start": start_date,
                           "end": end_date, "interface": interface_name,
                           "source": source, "lookback_days": lookback_days,
                           "受影响标的": f"{meta['name']}({code})"},
                   started=started, attempts=attempts, rows=len(out))
            logger.info("指数 %s %s 采集完成：%d 行（%s ~ %s）",
                        code, meta["name"], len(out), start_date, end_date)
        except Exception as exc:  # noqa: BLE001 - 单指数失败要落 failed 记录，其余指数继续采集
            reason = describe_failure(
                exc, extra=f"受影响标的={meta['name']}({code}) | "
                           f"接口={interface_name} | symbol={symbol} | 区间={start_date}~{end_date}"
            )
            report(monitor, category="指数", key=key, name=meta["name"], status="failed",
                   params={"code": code, "symbol": symbol, "start": start_date,
                           "end": end_date, "interface": interface_name,
                           "source": source, "lookback_days": lookback_days,
                           "受影响标的": f"{meta['name']}({code})"},
                   started=started, attempts=max(1, attempts or 1),
                   rows=0, error=reason)
            logger.error("指数 %s %s 采集失败：%s", code, meta["name"], reason)

    if not frames:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)
    return pd.concat(frames, ignore_index=True)
