"""
A 股主要指数日频采集（口径：每个交易日）。

标的：上证指数 / 上证50 / 沪深300 / 中证A500 / 中证500 / 中证1000 / 科创50 / 创业板指
      + COMEX黄金（990001，新浪外盘期货 GC，单位美元/盎司，按「指数」分类采集并入库）
      + 美元指数（990002，东财全球指数 UDI，单位点，黄金维度与 COMEX 黄金同图叠加）
      其中 000852 官方名称为「中证1000」，与看板 ETF 标签「中证1000」一致；
      中证500 为 Web 新增指数预设项，纳入目录后可直接保存配置并按需采集。
数据源：A 股指数走 akshare index_zh_daily_sina（旧名 stock_zh_index_daily 由
        collectors/ak_compat 做版本兼容）；COMEX 黄金走 futures_foreign_hist_sina；
        美元指数走 index_global_hist_em（东财全球指数，返回中文列，归一后入库）；
        东财 push2his 按 IP 限流时，美元指数自动回退到 ECB 每日参考汇率按 ICE
        公式合成日线（见 _fetch_dxy_ecb），避免黄金维度缺叠加。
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
import requests

from ._shared import fetch_with_retry, report
from .ak_compat import (
    futures_foreign_daily,
    futures_foreign_daily_name,
    index_daily,
    index_daily_name,
    index_global_daily,
    index_global_daily_name,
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
    # 美元指数（ICE DXY）：新浪外盘期货 DXF 的数据只到 2019 年已停更，
    # 改用东财全球指数历史接口（push2his，secid=100.UDI，akshare 封装），
    # 取数稳定且能拿到最新交易日；单位是「点」，在黄金主图上与 COMEX 黄金同图叠加。
    "990002": {
        "name": "美元指数",
        "symbol": "美元指数",
        "unit": "点",
        "source": "东方财富全球指数（akshare 封装）",
        "iface": "index_global_hist_em",
        "iface_key": "index.UDI",
    },
}

# 东财全球指数接口返回中文列名：归一成与新浪外盘/指数一致的英文列名。
# 该接口不返回成交量，统一补 0 保持 schema 完整。
_GLOBAL_COLUMN_MAP = {
    "日期": "date",
    "今开": "open",
    "最高": "high",
    "最低": "low",
    "最新价": "close",
}


def _normalize_global(raw: pd.DataFrame) -> pd.DataFrame:
    """东财全球指数日线 → 统一 date/open/high/low/close/volume 列。"""
    df = raw.rename(columns=_GLOBAL_COLUMN_MAP).copy()
    for col in ("open", "high", "low", "close"):
        if col in df.columns:
            df[col] = pd.to_numeric(df[col], errors="coerce")
        else:
            df[col] = None
    if "volume" not in df.columns or df["volume"].isna().all():
        df["volume"] = 0.0
    else:
        df["volume"] = pd.to_numeric(df["volume"], errors="coerce").fillna(0.0)
    return df


# ---- 美元指数备用源：ECB 每日参考汇率按 ICE 公式合成 DXY ----
# 背景：东财 push2his 的 kline 接口对机房 IP 按 IP 限流（akshare 抛
# Push2RateLimitError，且实时接口 /api/qt/stock/get 仍可用、历史 kline 被断），
# akshare 内其它接口（新浪环球指数 / 新浪外盘期货 DXF / 新浪美股）都没有美元指数。
# Frankfurter（api.frankfurter.dev）免费提供欧央行每日参考汇率（1999 起，无 key），
# 6 个货币对正是 ICE 美元指数篮子，按官方公式可算出与 DXY 同量纲的日线；
# ECB 为 CET 定盘价、ICE 为 24h 期货指数，点位可能有 ±0.3 误差，仅作兜底。
ECB_DXY_URL = "https://api.frankfurter.dev/v1/{start}..{end}"
ECB_DXY_SYMBOLS = "EUR,JPY,GBP,CAD,SEK,CHF"
ECB_DXY_SOURCE = "ECB 参考汇率合成 DXY（东方财富限流备用源）"
_DXY_CONST = 50.14348112


def _dxy_from_ecb_rates(rates: dict) -> float | None:
    """1 USD = x 外币的 ECB 参考汇率 → ICE 美元指数公式值。

    DXY = 50.14348112 × EURUSD^-0.576 × USDJPY^0.136 × GBPUSD^-0.119
          × USDCAD^0.091 × USDSEK^0.042 × USDCHF^0.036
    缺任一货币对或数值非法时返回 None（该日跳过，不污染序列）。
    """
    try:
        eur = float(rates["EUR"])
        gbp = float(rates["GBP"])
        jpy = float(rates["JPY"])
        cad = float(rates["CAD"])
        sek = float(rates["SEK"])
        chf = float(rates["CHF"])
        if eur <= 0 or gbp <= 0 or jpy <= 0 or cad <= 0 or sek <= 0 or chf <= 0:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    return (_DXY_CONST * (1.0 / eur) ** -0.576 * jpy ** 0.136
            * (1.0 / gbp) ** -0.119 * cad ** 0.091 * sek ** 0.042 * chf ** 0.036)


def _fetch_dxy_ecb(start: str = "1999-01-04", end: str | None = None,
                   *, timeout: float = 20.0) -> pd.DataFrame:
    """用 ECB 参考汇率合成美元指数日线（东财限流时的备用源）。

    一次请求可取整段区间；ECB 只有每日一个参考价，开/高/低/收同值、成交量补 0，
    返回值与新浪/东财日线列一致，供 collect_index 走同一套涨跌幅与裁剪流程。
    """
    end = end or date.today().isoformat()
    resp = requests.get(ECB_DXY_URL.format(start=start, end=end),
                        params={"base": "USD", "symbols": ECB_DXY_SYMBOLS}, timeout=timeout)
    resp.raise_for_status()
    rates = (resp.json() or {}).get("rates") or {}
    rows: list[dict] = []
    for day in sorted(rates):
        value = _dxy_from_ecb_rates(rates[day] or {})
        if value is None:
            continue
        v = round(value, 4)
        rows.append({"date": day, "open": v, "high": v, "low": v, "close": v, "volume": 0.0})
    return pd.DataFrame(rows, columns=["date", "open", "high", "low", "close", "volume"])


OUTPUT_COLUMNS = [
    "指数代码", "指数名称", "交易日期",
    "开盘价", "最高价", "最低价", "收盘价", "成交量", "涨跌幅(%)",
    "数据源", "采集时间",
]

DEFAULT_LOOKBACK_DAYS = 365


def infer_meta(code: str) -> dict | None:
    """目录外的 A 股指数：按代码前缀推断交易所与新浪 symbol。

    目录（INDEX_CATALOG）只预置常用标的，但配置页允许用户自由新增指数。
    新浪指数接口按 ``sh000905`` / ``sz399006`` 这类 symbol 取数，
    因此 000 开头归上交所、399 开头归深交所；其余代码（北证 8/4 开头、
    港股/美股、非 6 位数字）没有稳定的新浪指数 symbol，返回 None 表示不支持。
    """
    s = str(code).strip()
    if not s.isdigit() or len(s) != 6:
        return None
    if s.startswith("399"):
        prefix = "sz"
    elif s.startswith("000"):
        prefix = "sh"
    else:
        return None
    return {
        "name": s,
        "symbol": f"{prefix}{s}",
        "iface": "index_zh_daily_sina",
        "iface_key": f"index.{prefix}{s}",
        "source": SOURCE,
    }


def resolve_meta(code: str, name: str | None = None) -> dict | None:
    """把任意代码解析成采集元数据：目录优先，其次按前缀推断 A 股指数。

    返回 None 表示该代码没有可用的采集接口，调用方应据此报错（配置接口 400、
    采集直接跳过），避免把无法取数的代码写进配置后每次调度都白跑一遍。
    """
    s = str(code).strip()
    if s.isdigit() and len(s) < 6:
        s = s.zfill(6)
    meta = INDEX_CATALOG.get(s)
    if meta:
        return dict(meta)  # 复制，避免调用方改名污染全局目录
    inferred = infer_meta(s)
    if inferred is None:
        return None
    if name and str(name).strip():
        inferred["name"] = str(name).strip()
    return inferred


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
    futures_foreign_hist_sina，美元指数走 index_global_hist_em（东财）；
    三者归一后返回列一致（date/open/high/low/close/volume）。
    """
    if iface == "index_global_hist_em":
        try:
            # 东财 push2 按 IP 限流：等待期间重试会延长封禁，美元指数只调用一次，
            # 失败立即回退 ECB 参考汇率合成，避免连续重试加重限流。
            raw = fetch_with_retry(lambda: index_global_daily(symbol),
                                   retries=1, retry_interval=0.0)
            norm = _normalize_global(raw)
            if norm.empty:
                raise ValueError("东财全球指数返回空数据")
            return norm
        except Exception as exc:  # noqa: BLE001 - 东财 push2 按 IP 限流，美元指数回退 ECB 合成
            if symbol != "美元指数":
                raise
            logger.warning("东财美元指数接口不可用（%s），回退 ECB 参考汇率合成 DXY",
                           type(exc).__name__)
            try:
                fb = _fetch_dxy_ecb()
            except Exception as fb_exc:  # noqa: BLE001 - 备用源失败时保留东财原始失败原因
                logger.error("ECB 参考汇率备用源也不可用：%s", fb_exc)
                raise exc from fb_exc
            if fb.empty:
                logger.error("ECB 参考汇率备用源返回空数据")
                raise exc
            fb.attrs["source"] = ECB_DXY_SOURCE
            return fb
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
    names: dict[str, str] | None = None,
) -> pd.DataFrame:
    """采集主要指数日频数据，返回统一 schema 的 DataFrame。

    codes       : 指数代码列表（6 位）；留空采集全部目录标的
    start/end   : YYYY-MM-DD；两者留空时默认采集最近一个已结束交易日
                  （凌晨运行时"今天"行情未生成，锚定 T-1 交易日）
    names       : 目录外新增指数的自定义名称（配置里的 index.names），
                  如 399330 -> 深证100；目录内标的仍以目录名称为准
    """
    targets = [str(c).strip().zfill(6) for c in (codes or list(INDEX_CATALOG)) if str(c).strip()]
    # 目录内 + 目录外按前缀推断的 A 股指数都可采集；无法推断的代码跳过并告警，
    # 不再静默丢弃（配置页放行后会走到这里，用户能立刻从监控看到哪个代码不支持）。
    metas: dict[str, dict] = {}
    custom_names = {str(k).strip().zfill(6): str(v).strip()
                    for k, v in (names or {}).items() if str(v).strip()}
    for c in dict.fromkeys(targets):
        meta = resolve_meta(c, custom_names.get(c))
        if meta is None:
            logger.warning("指数代码 %s 无可用采集接口，已跳过", c)
            continue
        metas[c] = meta
    if not metas:
        logger.warning("指数代码为空或均不受支持，未采集")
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
    for code, meta in metas.items():
        symbol = meta["symbol"]
        iface = meta.get("iface", "index_zh_daily_sina")
        catalog_source = meta.get("source", SOURCE)
        source = catalog_source
        interface_name = (futures_foreign_daily_name() if iface == "futures_foreign_hist_sina"
                          else index_global_daily_name() if iface == "index_global_hist_em"
                          else index_daily_name())
        key = meta.get("iface_key", f"index.{symbol}")
        started = time.time()
        attempts = 0
        try:
            raw = _fetch_index(symbol, retries=retries, retry_interval=retry_interval,
                               iface=iface)
            attempts = max(1, retries)
            # 备用源的 _fetch_index 会在返回 frame 的 attrs 里标明真实来源（如 ECB 合成）；
            # 监控参数仍记录目录标准来源，保证重跑成功记录与失败记录参数一致可判定已解决。
            source = getattr(raw, "attrs", {}).get("source") or catalog_source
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
                           "source": catalog_source, "lookback_days": lookback_days,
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
                           "source": catalog_source, "lookback_days": lookback_days,
                           "受影响标的": f"{meta['name']}({code})"},
                   started=started, attempts=max(1, attempts or 1),
                   rows=0, error=reason)
            logger.error("指数 %s %s 采集失败：%s", code, meta["name"], reason)

    if not frames:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)
    return pd.concat(frames, ignore_index=True)
