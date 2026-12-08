"""
ETF 日频份额与规模采集（口径：每个交易日）。

数据源：
  沪市份额 - 上海证券交易所 query.sse.com.cn/commonQuery.do（按交易日查询）
  深市份额 - 深圳证券交易所 fund.szse.cn/api/report/ShowReport（按日期区间查询）
  单位净值 - 天天基金 api.fund.eastmoney.com/f10/lsjz
  规模计算 - 规模(亿元) = 份额(亿份) × 单位净值(元/份)

输出字段：基金代码 / 基金简称 / 交易市场 / 交易日期 / 份额(亿份) / 单位净值(元) /
          规模(亿元) / 数据源 / 采集时间

运维监控：每个接口调用经 monitor 记录，包含运行日期、失败原因、重试次数、耗时。
        collect_etf 支持 sse_dates / szse_range / nav_codes 部分重跑。
"""
from __future__ import annotations

from collections.abc import Collection
from typing import Any

import io
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime

import pandas as pd
import requests

from market_data.monitoring import describe_failure, describe_http_failure
from market_data.storage import ETF_FALLBACK_SOURCE
from ._shared import report
from . import rate_limit
from .rate_limit import wait as throttle_wait, wait_szse as szse_throttle_wait
from .trade_calendar import resolve_default_end

logger = logging.getLogger(__name__)


def _response_snippet(exc: Exception, limit: int = 200) -> str:
    """从请求异常的 response 中提取可读响应片段，用于失败原因补充消息。"""
    resp = getattr(exc, "response", None)
    if resp is None:
        return ""
    try:
        text = " ".join(str(getattr(resp, "text", "") or "").split())
    except Exception:  # noqa: BLE001 - 仅提取诊断用响应片段，属性取值异常就降级为空串
        return ""
    return text[:limit]

SSE_URL = "https://query.sse.com.cn/commonQuery.do"
SZSE_URL = "https://fund.szse.cn/api/report/ShowReport"
NAV_URL = "https://api.fund.eastmoney.com/f10/lsjz"

_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
       "(KHTML, like Gecko) Chrome/120.0 Safari/537.36")
SSE_HEADERS = {"Referer": "https://www.sse.com.cn/", "User-Agent": _UA}
SZSE_HEADERS = {
    "Referer": "https://fund.szse.cn/marketdata/fundslist/index.html",
    "User-Agent": _UA,
    "Connection": "close",  # 避免复用被服务端提前关闭的 keep-alive 连接
}
NAV_HEADERS = {"Referer": "https://fundf10.eastmoney.com/", "User-Agent": _UA}

OUTPUT_COLUMNS = [
    "基金代码", "基金简称", "交易市场", "交易日期",
    "份额(亿份)", "单位净值(元)", "规模(亿元)", "数据源", "采集时间",
]
_SHARE_COLUMNS = ["基金代码", "基金简称", "份额(亿份)", "交易日期", "交易市场"]
_NAV_COLUMNS = ["基金代码", "交易日期", "单位净值(元)"]

_name_map_cache: dict[str, str] | None = None


def _empty_shares() -> pd.DataFrame:
    return pd.DataFrame(columns=_SHARE_COLUMNS)


def _empty_nav() -> pd.DataFrame:
    return pd.DataFrame(columns=_NAV_COLUMNS)


def _fallback_szse_shares(
    fallback_frame: pd.DataFrame | None,
    start: str,
    end: str,
    target_codes: list[str] | None,
) -> pd.DataFrame:
    """把已落库的深市份额整理成可展示的兜底行；只加来源标记，不伪装成新采集。"""
    if fallback_frame is None or fallback_frame.empty:
        return _empty_shares()
    required = {"基金代码", "交易日期", "份额(亿份)"}
    if not required.issubset(fallback_frame.columns):
        return _empty_shares()

    out = fallback_frame.copy()
    out["基金代码"] = (
        out["基金代码"].astype(str).str.strip().str.replace(r"\D", "", regex=True).str.zfill(6)
    )
    out["交易日期"] = pd.to_datetime(out["交易日期"], errors="coerce").dt.strftime("%Y-%m-%d")
    out["份额(亿份)"] = pd.to_numeric(out["份额(亿份)"], errors="coerce")
    out["基金简称"] = out.get("基金简称", "").astype(str) if "基金简称" in out.columns else ""
    out["交易市场"] = "SZ"
    out = out[_SHARE_COLUMNS].dropna(subset=["交易日期", "份额(亿份)"])
    if target_codes:
        targets = {str(c).strip().zfill(6) for c in target_codes}
        out = out[out["基金代码"].isin(targets)]
    if start:
        out = out[out["交易日期"] >= start]
    if end:
        out = out[out["交易日期"] <= end]
    if out.empty:
        return _empty_shares()
    out["数据源"] = ETF_FALLBACK_SOURCE
    return out[_SHARE_COLUMNS + ["数据源"]].reset_index(drop=True)


def get_fund_name_map() -> dict[str, str]:
    """代码 -> 完整简称，优先使用交易所简称，此处仅作补全。

    只在成功拿到数据时写缓存：历史上失败也会缓存空字典，导致后续所有调用都返回
    空、名称永久缺失且无法自愈。
    """
    global _name_map_cache
    if _name_map_cache is not None:
        return _name_map_cache
    mapping: dict[str, str] = {}
    try:
        from market_data.collectors.ak_compat import resolve as _resolve_ak
        df = _resolve_ak("fund_etf_fund_daily_em")()
        # 新版接口（fund_etf_spot_em）列名为「代码 / 名称」，旧版为「基金代码 / 基金简称」
        if {"代码", "名称"}.issubset(df.columns):
            df = df.rename(columns={"代码": "基金代码", "名称": "基金简称"})
        if {"基金代码", "基金简称"}.issubset(df.columns):
            mapping = dict(
                zip(df["基金代码"].astype(str).str.zfill(6), df["基金简称"].astype(str))
            )
    except Exception as exc:  # noqa: BLE001 - 名称映射是展示增强，取不到时调用方按代码兜底
        logger.debug("ETF 名称映射获取失败（不影响主流程）：%s", exc)
    if mapping:
        _name_map_cache = mapping
    return mapping


_listing_date_cache: dict[str, str] = {}


def get_listing_dates(
    codes: list[str],
    *,
    monitor=None,
    retries: int = 2,
    timeout: float = 12.0,
    known: dict[str, str] | None = None,
) -> dict[str, str]:
    """解析 ETF 上市/成立日期（YYYY-MM-DD）。

    数据源：天天基金基金档案页（fundf10.eastmoney.com/jbgk_<code>.html）的「成立日期」。
    ETF 的交易所上市日通常紧随成立日，成立之前必然无有效份额/净值，故以成立日作为
    采集下界基准，保守且可靠。解析结果带模块级缓存，避免重复请求。

    known：调用方传入的持久化缓存（config/SQLite 的 listing_dates）。这些日期已确认
    可靠，直接作为命中，启动时不再联网重复请求档案页——从根源避免天天基金限流。
    仅对 known 与模块缓存中都没有的代码才联网解析。
    返回 {6位基金代码: 日期}，解析失败的基金不纳入（采集时不过滤）。
    """
    import re

    todo = [str(c).strip().zfill(6) for c in codes if str(c).strip()]
    # 先并入调用方持久化缓存，确保已有日期不重复联网
    if known:
        for c, d in known.items():
            cc = str(c).strip().zfill(6)
            if cc in todo and str(d).strip():
                _listing_date_cache.setdefault(cc, str(d).strip())
    result = {c: _listing_date_cache[c] for c in todo if c in _listing_date_cache}
    missing = [c for c in todo if c not in result]
    if not missing:
        logger.info("  ├ 上市日期解析：共 %d 只，全部命中持久化/内存缓存，无需联网", len(todo))
        return result

    h = {
        "User-Agent": _UA,
        "Referer": "https://fundf10.eastmoney.com/",
    }
    pattern = re.compile(r"成立日期[：:]\s*<span>(\d{4}-\d{2}-\d{2})</span>")
    started = time.time()
    logger.info("  ├ 上市日期解析：共 %d 只，缓存命中 %d 只，需联网 %d 只",
                len(todo), len(result), len(missing))
    for idx, code in enumerate(missing, start=1):
        rec_ok = False
        for attempt in range(1, retries + 1):
            try:
                throttle_wait()
                resp = requests.get(
                    f"https://fundf10.eastmoney.com/jbgk_{code}.html",
                    headers=h, timeout=timeout,
                )
                resp.encoding = "utf-8"
                text = re.sub(r"\s+", " ", resp.text)
                m = pattern.search(text)
                if m:
                    _listing_date_cache[code] = m.group(1)
                    result[code] = m.group(1)
                    rec_ok = True
                    break
            except Exception as exc:  # noqa: BLE001 - 上市日期是可选元数据，单只失败跳过，不影响份额主流程
                if attempt == retries:
                    logger.debug("基金 %s 上市日期解析失败：%s", code, exc)
            time.sleep(0.2)
        if not rec_ok:
            report(monitor, category="ETF", key=f"etf.listing_date.{code}",
                   name=f"基金上市日期({code})", status="failed",
                   params={"code": code}, started=started, attempts=retries,
                   error="档案页未解析到成立日期")
        else:
            report(monitor, category="ETF", key=f"etf.listing_date.{code}",
                   name=f"基金上市日期({code})", status="success",
                   params={"code": code, "listing_date": result[code]},
                   started=started, attempts=attempt, rows=1)
        logger.info("  │ 上市日期 %d/%d：%s -> %s", idx, len(missing), code,
                    result.get(code, "未解析到（按默认区间采集）"))
    logger.info("  └ 上市日期解析完成：成功 %d / 联网 %d 只",
                sum(1 for c in missing if c in result), len(missing))
    return result


def get_trade_dates(start: str, end: str | None = None, *, monitor=None) -> list[str]:
    """返回区间内交易日列表，格式 YYYY-MM-DD。"""
    from market_data.collectors.ak_compat import trade_calendar

    started = time.time()
    try:
        calendar = trade_calendar()
        dates = pd.to_datetime(calendar["trade_date"], errors="coerce").dt.strftime("%Y-%m-%d")
        mask = dates >= start
        if end:
            mask &= dates <= end
        result = dates[mask].tolist()
        report(monitor, category="ETF", key="etf.trade_calendar", name="交易日历（新浪）",
               status="success" if result else "failed",
               params={"start": start, "end": end or ""}, started=started,
               attempts=1, rows=len(result),
               error="" if result else "交易日区间内无交易日")
        return result
    except Exception as exc:  # noqa: BLE001 - 交易日历是公共依赖，失败需返回空列表并把原因写进监控
        report(monitor, category="ETF", key="etf.trade_calendar", name="交易日历（新浪）",
               status="failed", params={"start": start, "end": end or ""},
               started=started, attempts=1, error=describe_failure(exc))
        logger.error("交易日历获取失败：%s", exc)
        return []


def fetch_sse_shares(
    trade_date: str,
    retries: int = 3,
    retry_interval: float = 2.0,
    timeout: float = 15.0,
    session: requests.Session | None = None,
    *,
    monitor=None,
    target_codes: list[str] | None = None,
) -> pd.DataFrame:
    """获取上交所某一交易日全部 ETF 份额。原始 TOT_VOL 单位为万份，换算为亿份。

    target_codes 仅用于在失败时标注受影响标的，不影响请求与返回。
    """
    sess = session or requests.Session()
    targets_label = ", ".join(sorted(set(str(c).zfill(6) for c in (target_codes or [])))) or "未指定"
    params = {
        "isPagination": "true",
        "pageHelp.pageSize": "10000",
        "pageHelp.pageNo": "1",
        "pageHelp.beginPage": "1",
        "pageHelp.cacheSize": "1",
        "pageHelp.endPage": "1",
        "sqlId": "COMMON_SSE_ZQPZ_ETFZL_XXPL_ETFGM_SEARCH_L",
        "STAT_DATE": trade_date,
    }
    started = time.time()
    last_exc: Exception | None = None

    for attempt in range(1, retries + 1):
        try:
            throttle_wait()
            response = sess.get(SSE_URL, params=params, headers=SSE_HEADERS, timeout=timeout)
            response.raise_for_status()
            records = response.json().get("result") or []
            sse_params = {
                "trade_date": trade_date, "market": "SH", "url": SSE_URL,
                "sqlId": params["sqlId"], "pageSize": params["pageHelp.pageSize"],
                "受影响标的": targets_label,
            }
            if not records:
                snippet = " ".join(str(getattr(response, "text", "") or "").split())[:200]
                report(monitor, category="ETF", key="etf.sse_shares", name=f"上交所ETF日份额({trade_date})",
                       status="failed", params=sse_params, started=started,
                       attempts=attempt,
                       error=describe_failure(
                            None, empty=True,
                            extra=" | ".join(p for p in (
                                f"响应片段={snippet}" if snippet else "",
                                f"受影响标的={targets_label}",
                            ) if p),
                        ))
                return _empty_shares()
            df = pd.DataFrame(records)
            out = df[["SEC_CODE", "SEC_NAME", "TOT_VOL"]].copy()
            out.columns = ["基金代码", "基金简称", "份额(亿份)"]
            out["基金代码"] = out["基金代码"].astype(str).str.strip().str.zfill(6)
            out["份额(亿份)"] = pd.to_numeric(out["份额(亿份)"], errors="coerce") / 10000
            out["交易日期"] = trade_date
            out["交易市场"] = "SH"
            out = out[_SHARE_COLUMNS].dropna(subset=["份额(亿份)"])
            report(monitor, category="ETF", key="etf.sse_shares", name=f"上交所ETF日份额({trade_date})",
                   status="success", params=sse_params, started=started,
                   attempts=attempt, rows=len(out))
            return out
        except Exception as exc:  # noqa: BLE001 - 采集重试循环：捕获后按 attempt 重试，最终失败会 report 并抛出
            last_exc = exc
            if attempt < retries:
                # 指数退避 + 抖动，避免固定节律被反爬识别
                time.sleep(retry_interval * (2 ** (attempt - 1)))

    if last_exc is None:  # retries<=0 时循环未执行，补一个占位异常
        last_exc = RuntimeError("未发出请求（retries<=0）")

    report(monitor, category="ETF", key="etf.sse_shares", name=f"上交所ETF日份额({trade_date})",
           status="failed", params={
                                    "trade_date": trade_date, "market": "SH", "url": SSE_URL,
                                    "sqlId": params["sqlId"], "pageSize": params["pageHelp.pageSize"],
                                    "受影响标的": targets_label,
            }, started=started,
            attempts=retries,
            error=describe_http_failure(
                last_exc, url=SSE_URL,
                response_text=_response_snippet(last_exc),
                extra=f"受影响标的={targets_label}",
            ))
    logger.warning("上交所 %s 份额采集失败：%s", trade_date, last_exc)
    return _empty_shares()


def fetch_szse_shares(
    start: str,
    end: str,
    retries: int = 3,
    retry_interval: float = 2.0,
    timeout: float = 20.0,
    session: requests.Session | None = None,
    *,
    monitor=None,
    target_codes: list[str] | None = None,
    fallback_frame: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """获取深交所日期区间内全部 ETF 每日份额（一次请求可返回多日）。

    target_codes 为本批次关注的标的，仅用于在失败时明确列出「受影响的标的」，
    便于监控看板定位问题范围；不参与请求参数，也不过滤返回结果。

    fallback_frame 为调用方传入的已落库份额。仅当接口重试全部失败时使用，且会
    标记「沿用已落库」；该标记保证入库时 DO NOTHING、不计新增、不覆盖原数据。
    """
    sess = session or requests.Session()
    targets_label = ", ".join(sorted(set(str(c).zfill(6) for c in (target_codes or [])))) or "未指定"
    params = {
        "CATALOGID": "scsj_fund_jjgm",
        "SHOWTYPE": "xlsx",
        "TABKEY": "tab1",
        "jjlb": "ETF",
        "txtStart": start,
        "txtEnd": end,
        "random": "0.123456789",
    }
    started = time.time()
    last_exc: Exception | None = None

    for attempt in range(1, retries + 1):
        try:
            # 深交所单独限速：不与上交所/净值请求共用短间隔，降低 RemoteDisconnected 概率。
            szse_throttle_wait()
            response = sess.get(SZSE_URL, params=params, headers=SZSE_HEADERS, timeout=timeout)
            response.raise_for_status()
            df = pd.read_excel(io.BytesIO(response.content), engine="openpyxl", dtype={"基金代码": str})
            out = df[["日期", "基金代码", "基金简称", "基金规模(份)"]].copy()
            out.columns = ["交易日期", "基金代码", "基金简称", "份额(份)"]
            # 深交所部分交易日（如 2026-11-20）导出的基金代码带尾随空格，
            # 需先 strip 再补零，否则后续按 target_codes 匹配会整批丢失。
            out["基金代码"] = out["基金代码"].astype(str).str.strip().str.zfill(6)
            out["交易日期"] = pd.to_datetime(out["交易日期"], errors="coerce").dt.strftime("%Y-%m-%d")
            out["份额(亿份)"] = pd.to_numeric(out["份额(份)"], errors="coerce") / 1e8
            out["交易市场"] = "SZ"
            out = out[_SHARE_COLUMNS].dropna(subset=["交易日期", "份额(亿份)"])
            szse_params = {
                "start": start, "end": end, "market": "SZ", "url": SZSE_URL,
                "catalog_id": params["CATALOGID"], "showtype": params["SHOWTYPE"],
                "jjlb": params["jjlb"], "受影响标的": targets_label,
            }
            if out.empty:
                resp_hint = f"响应=xlsx 空表（0 行有效记录，{len(response.content)} 字节）"
                report(monitor, category="ETF", key="etf.szse_shares", name=f"深交所ETF份额({start}~{end})",
                       status="failed", params=szse_params, started=started,
                       attempts=attempt, rows=0,
                       error=f"接口返回空数据（无有效记录） | 受影响标的={targets_label} | {resp_hint}")
            else:
                report(monitor, category="ETF", key="etf.szse_shares", name=f"深交所ETF份额({start}~{end})",
                       status="success", params=szse_params, started=started,
                       attempts=attempt, rows=len(out))
                logger.info("  └ 深交所份额返回：%d 行原始数据（区间 %s ~ %s，标的 %s）",
                            len(out), start, end, targets_label)
            return out
        except Exception as exc:  # noqa: BLE001 - 采集重试循环：捕获后按 attempt 重试，最终失败会 report 并抛出
            last_exc = exc
            if attempt < retries:
                time.sleep(retry_interval * (2 ** (attempt - 1)))

    if last_exc is None:  # retries<=0 时循环未执行，补一个占位异常
        last_exc = RuntimeError("未发出请求（retries<=0）")

    error_text = describe_http_failure(
        last_exc, url=SZSE_URL,
        response_text=_response_snippet(last_exc),
        extra=f"受影响标的={targets_label}",
    )
    fallback = _fallback_szse_shares(fallback_frame, start, end, target_codes)
    if not fallback.empty:
        error_text += f" | 已沿用已落库份额 {len(fallback)} 行（不写回、不计新增）"
        logger.warning(
            "深交所 %s ~ %s 份额采集失败（受影响标的：%s）：%s；已沿用已落库份额 %d 行",
            start, end, targets_label, last_exc, len(fallback),
        )
        report(monitor, category="ETF", key="etf.szse_shares", name=f"深交所ETF份额({start}~{end})",
               status="failed", params={
                                        "start": start, "end": end, "market": "SZ", "url": SZSE_URL,
                                        "catalog_id": params["CATALOGID"], "showtype": params["SHOWTYPE"],
                                        "jjlb": params["jjlb"], "受影响标的": targets_label,
                }, started=started, attempts=retries, rows=0, error=error_text)
        return fallback

    report(monitor, category="ETF", key="etf.szse_shares", name=f"深交所ETF份额({start}~{end})",
           status="failed", params={
                                    "start": start, "end": end, "market": "SZ", "url": SZSE_URL,
                                    "catalog_id": params["CATALOGID"], "showtype": params["SHOWTYPE"],
                                    "jjlb": params["jjlb"], "受影响标的": targets_label,
            }, started=started,
            attempts=retries,
            error=error_text)
    logger.warning("深交所 %s ~ %s 份额采集失败（受影响标的：%s）：%s",
                   start, end, targets_label, last_exc)
    return _empty_shares()


def fetch_nav(
    code: str,
    start: str,
    end: str,
    retries: int = 3,
    retry_interval: float = 2.0,
    timeout: float = 15.0,
    session: requests.Session | None = None,
    *,
    monitor=None,
    limiter: "rate_limit.RateLimiter | None" = None,
) -> pd.DataFrame:
    """获取单只基金在日期区间内的每日单位净值。

    `limiter` 为空时用全局通用节流（串行语义）；并发采集时传入 nav 专用节流器，
    由它同时承担「限速 + 并发上限 + 失败降速」，并在成功/失败后回报结果。
    """
    lim = limiter or rate_limit.get_limiter()
    use_global = limiter is None
    sess = session or requests.Session()
    # 查询参数是 str/int 混合包，且 pageIndex*pageSize 需要按数值算，故用 Any
    params: dict[str, Any] = {
        "fundCode": code,
        "pageIndex": 1,
        "pageSize": 100,
        "startDate": start,
        "endDate": end,
    }
    started = time.time()
    last_exc: Exception | None = None

    for attempt in range(1, retries + 1):
        try:
            records: list[dict] = []
            while True:
                lim.wait() if not use_global else throttle_wait()
                query = sess.get(NAV_URL, params=params, headers=NAV_HEADERS, timeout=timeout)
                query.raise_for_status()
                payload = query.json()
                page_rows = (payload.get("Data") or {}).get("LSJZList") or []
                records.extend(page_rows)
                total = int(payload.get("TotalCount") or 0)
                if not page_rows or params["pageIndex"] * params["pageSize"] >= total:
                    break
                params["pageIndex"] += 1

            nav_params = {
                "code": code, "start": start, "end": end, "url": NAV_URL,
                "source": "天天基金", "page_size": params["pageSize"],
                "受影响标的": str(code).zfill(6),
            }
            if not records:
                snippet = " ".join(str(getattr(query, "text", "") or "").split())[:200]
                report(monitor, category="ETF", key=f"etf.nav.{code}", name=f"天天基金日净值({code})",
                       status="failed", params=nav_params,
                       started=started, attempts=attempt,
                       error=describe_failure(
                            None, empty=True,
                            extra=" | ".join(p for p in (
                                f"响应片段={snippet}" if snippet else "",
                                f"受影响标的={str(code).zfill(6)}",
                            ) if p),
                        ))
                return _empty_nav()
            df = pd.DataFrame(records)[["FSRQ", "DWJZ"]].copy()
            df.columns = ["交易日期", "单位净值(元)"]
            df["基金代码"] = code
            df["单位净值(元)"] = pd.to_numeric(df["单位净值(元)"], errors="coerce")
            df = df[_NAV_COLUMNS].dropna(subset=["交易日期"])
            report(monitor, category="ETF", key=f"etf.nav.{code}", name=f"天天基金日净值({code})",
                   status="success", params=nav_params,
                   started=started, attempts=attempt, rows=len(df))
            if not use_global:
                lim.report(True)
            return df
        except Exception as exc:  # noqa: BLE001 - 采集重试循环：捕获后按 attempt 重试，最终失败会 report 并抛出
            last_exc = exc
            if not use_global:
                lim.report(False)
            if attempt < retries:
                time.sleep(retry_interval * (2 ** (attempt - 1)))

    if last_exc is None:  # retries<=0 时循环未执行，补一个占位异常
        last_exc = RuntimeError("未发出请求（retries<=0）")

    report(monitor, category="ETF", key=f"etf.nav.{code}", name=f"天天基金日净值({code})",
           status="failed", params={
                                    "code": code, "start": start, "end": end, "url": NAV_URL,
                                    "source": "天天基金", "page_size": params["pageSize"],
                                    "受影响标的": str(code).zfill(6),
            }, started=started, attempts=retries,
            error=describe_http_failure(
                last_exc, url=NAV_URL, response_text=_response_snippet(last_exc),
                extra=f"受影响标的={str(code).zfill(6)}",
            ))
    logger.warning("基金 %s 净值采集失败：%s", code, last_exc)
    return _empty_nav()


def collect_etf(
    codes: list[str],
    start_date: str | None = None,
    end_date: str | None = None,
    default_trade_days: int = 1,
    retries: int = 3,
    retry_interval: float = 2.0,
    timeout: float = 15.0,
    *,
    monitor=None,
    sse_dates: Collection[str] | None = None,
    szse_range: tuple[str, str] | None = None,
    nav_codes: list[str] | None = None,
    listing_dates: dict[str, str] | None = None,
    szse_fallback: pd.DataFrame | None = None,
    szse_retries: int | None = None,
    szse_retry_interval: float | None = None,
) -> pd.DataFrame:
    """按交易日采集指定 ETF 的份额、单位净值与规模。

    部分重跑参数（供失败接口重跑使用）：
      sse_dates  - 仅采集这些交易日的沪市份额（None=区间内全部交易日）
      szse_range - 深市份额采集区间 (start, end)（None=默认区间）
      nav_codes  - 仅采集这些基金的日净值（None=全部目标基金）
      listing_dates - {基金代码: 上市/成立日}；早于该日期的交易日记录会被忽略。
                      传入的 dict 会被原地补全解析结果，供调用方持久化。
      szse_fallback - 深交所接口失败时沿用的已落库份额；带「沿用已落库」标记，
                      入库时 DO NOTHING，不计新增、不覆盖原数据。
      szse_retries / szse_retry_interval - 深交所专用重试次数与退避基数；留空沿用全局值。
    """
    fetch_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    szse_retry_count = int(szse_retries if szse_retries is not None else retries)
    szse_retry_sec = float(szse_retry_interval if szse_retry_interval is not None else retry_interval)
    logger.info("  [ETF采集] 开始：%d 只标的（沪 %d / 深 %d）",
                len(codes),
                sum(1 for c in codes if str(c).strip().startswith(("5", "6"))),
                sum(1 for c in codes if str(c).strip().startswith(("1", "8"))))
    # 默认锚定到最近一个已结束交易日：凌晨运行时"今天"数据尚未披露，采当天必为空。
    # 调用方显式传入的 end_date 最高优先；配置文件中的持久化结束日不再传入采集器。
    end = resolve_default_end(end_date)
    logger.info("  ├ 采集区间结束日：%s%s", end,
                "（显式指定）" if (end_date or "").strip() else "（最近已结束交易日）")

    if start_date:
        start = start_date
    else:
        history = get_trade_dates("2000-01-01", end, monitor=monitor)
        start = history[-default_trade_days] if len(history) >= default_trade_days else (history[0] if history else end)

    target_codes = {str(code).strip().zfill(6) for code in codes if str(code).strip()}
    session = requests.Session()

    # 解析并补全上市/成立日期；调用方传入的 dict 会被原地更新，便于持久化到配置
    if listing_dates is None:
        listing_dates = {}
    resolved = get_listing_dates(sorted(target_codes), monitor=monitor, known=listing_dates)
    for code, date in resolved.items():
        listing_dates[code] = date
    if listing_dates:
        logger.info("  ├ 上市日期基准：%d 只已解析（含本次联网补全）", len(listing_dates))

    # 抓取下界裁剪到「目标基金中最早的上市日」，避免请求全部基金都未上市的交易日
    effective_start = start
    if listing_dates:
        earliest = min(listing_dates.values())
        if effective_start is None or earliest > effective_start:
            logger.info("  ├ 采集区间起点按上市日裁剪：%s -> %s", effective_start or "默认", earliest)
            effective_start = earliest

    # 裁剪后起点已晚于结束日：用户指定范围全部早于上市日，无需任何接口调用
    if effective_start and end and effective_start > end:
        logger.info("  └ 采集区间 %s ~ %s 全部早于基金上市日，跳过", start, end)
        return pd.DataFrame(columns=OUTPUT_COLUMNS)

    trade_dates = get_trade_dates(effective_start or "2000-01-01", end, monitor=monitor)
    logger.info("  ├ 交易日历：%s ~ %s，共 %d 个交易日（数据源：新浪）",
                effective_start or start, end, len(trade_dates))
    if not trade_dates:
        return pd.DataFrame(columns=OUTPUT_COLUMNS)

    # 沪市：逐交易日拉取份额（部分重跑时只取指定交易日）
    sse_target_dates = (
        [d for d in trade_dates if d in set(sse_dates)] if sse_dates is not None else trade_dates
    )
    # 按市场拆分目标标的，失败时用于明确列出「受影响的标的」
    sh_targets = [c for c in sorted(target_codes) if c.startswith(("5", "6"))]
    sz_targets = [c for c in sorted(target_codes) if c.startswith(("1", "8"))]

    sse_frames = []
    logger.info("  ├ 上交所份额：%d 个交易日 × %d 只沪市标的（逐日查询）",
                len(sse_target_dates), len(sh_targets))
    for index, trade_date in enumerate(sse_target_dates, start=1):
        frame = fetch_sse_shares(trade_date, retries, retry_interval, timeout, session,
                                 monitor=monitor, target_codes=sh_targets)
        if not frame.empty:
            sse_frames.append(frame)
        logger.info("  │ 上交所份额 %d/%d：%s -> %d 条有效记录",
                    index, len(sse_target_dates), trade_date, len(frame))
    logger.info("  └ 上交所份额完成：%d/%d 个交易日有数据",
                len(sse_frames), len(sse_target_dates))

    # 深市：一次拉取整个区间（部分重跑时用指定区间）
    sz_start, sz_end = szse_range if szse_range else (effective_start or start, end)
    logger.info("  ├ 深交所份额：一次区间查询 %s ~ %s，深市标的 %d 只（%s）",
                sz_start, sz_end, len(sz_targets), ", ".join(sz_targets) or "无")
    szse_frame = fetch_szse_shares(sz_start, sz_end, szse_retry_count, szse_retry_sec, timeout, session,
                                   monitor=monitor, target_codes=sz_targets,
                                   fallback_frame=szse_fallback)

    frames = sse_frames + ([szse_frame] if not szse_frame.empty else [])
    if not frames:
        logger.warning("未采集到任何 ETF 份额数据")
        return pd.DataFrame(columns=OUTPUT_COLUMNS)

    shares = pd.concat(frames, ignore_index=True)
    # 兜底统一代码格式：去除交易所导出数据偶带的空白/非数字字符后补零，
    # 避免任何来源的格式差异导致按 target_codes 匹配时整批丢失。
    shares["基金代码"] = (
        shares["基金代码"].astype(str).str.strip().str.replace(r"\D", "", regex=True).str.zfill(6)
    )
    shares = shares[shares["基金代码"].isin(target_codes)].drop_duplicates(
        subset=["基金代码", "交易日期"], keep="last"
    )
    if shares.empty:
        logger.warning("配置的 ETF 代码在区间内无份额数据，请检查代码是否正确")
        return pd.DataFrame(columns=OUTPUT_COLUMNS)

    name_map = get_fund_name_map()
    shares["基金简称"] = shares.apply(
        lambda row: name_map.get(row["基金代码"]) or row["基金简称"], axis=1
    )

    # 净值：按基金代码拉取区间日净值（部分重跑时只取指定基金）
    nav_target_codes = sorted(nav_codes) if nav_codes is not None else sorted(shares["基金代码"].unique())
    nav_limiter = rate_limit.get_nav_limiter()
    nav_workers = max(1, min(nav_limiter.concurrency, len(nav_target_codes) or 1))
    logger.info("  ├ 天天基金净值：%d 只，并发 %d，间隔 %.2fs（%s ~ %s）",
                len(nav_target_codes), nav_workers,
                nav_limiter.stats["min_interval"], start, end)

    def _fetch_one(code: str) -> tuple[str, pd.DataFrame, str]:
        """取一只基金的净值：占用一个并发槽位，限速与失败降速由 limiter 统一负责。

        注意不能传共享 session：requests.Session 非线程安全，并发共用会出现
        连接池错乱与偶发 SSL 错误，这里每只自建（同一只内部的多页仍复用）。
        """
        nav_start = start
        listing = listing_dates.get(code)
        if listing and start and listing > start:
            nav_start = listing  # 净值只从上市/成立日起取
        with nav_limiter.slot():
            frame = fetch_nav(code, nav_start, end, retries, retry_interval, timeout, None,
                              monitor=monitor, limiter=nav_limiter)
        return code, frame, nav_start

    frames_by_code: dict[str, pd.DataFrame] = {}
    if nav_workers == 1:
        for code in nav_target_codes:
            c, frame, _ = _fetch_one(code)
            frames_by_code[c] = frame
    else:
        with ThreadPoolExecutor(max_workers=nav_workers, thread_name_prefix="nav") as pool:
            for c, frame, _ in pool.map(_fetch_one, nav_target_codes):
                frames_by_code[c] = frame
    nav_frames = [frames_by_code[c] for c in nav_target_codes
                  if c in frames_by_code and not frames_by_code[c].empty]
    logger.info("  ├ 净值并发完成：%d/%d 只有数据", len(nav_frames), len(nav_target_codes))
    nav_all = pd.concat(nav_frames, ignore_index=True) if nav_frames else _empty_nav()
    logger.info("  └ 净值拉取完成：%d/%d 只有净值数据，合计 %d 条",
                len(nav_frames), len(nav_target_codes), len(nav_all))

    merged = shares.merge(nav_all, on=["基金代码", "交易日期"], how="left")

    # 忽略早于该基金上市/成立日的交易日记录（成立前无有效份额与净值）
    before = len(merged)
    if listing_dates:
        floor = merged["基金代码"].map(listing_dates)
        mask = floor.isna() | (merged["交易日期"] >= floor)
        ignored = int((~mask).sum())
        merged = merged[mask]
        if ignored:
            logger.info("已忽略早于上市日的记录 %d 行", ignored)
    merged["规模(亿元)"] = merged["份额(亿份)"] * merged["单位净值(元)"]
    if "数据源" in merged.columns:
        inherited = merged["数据源"].fillna("").astype(str)
        default_source = "份额：交易所（上交所/深交所）；净值：天天基金（东方财富）"
        merged["数据源"] = inherited.where(
            inherited.str.contains("沿用已落库", na=False), default_source
        )
    else:
        merged["数据源"] = "份额：交易所（上交所/深交所）；净值：天天基金（东方财富）"
    merged["采集时间"] = fetch_time

    result = merged[OUTPUT_COLUMNS].sort_values(
        ["基金代码", "交易日期"], ascending=[True, False]
    ).reset_index(drop=True)
    logger.info("  [ETF采集] 合并完成：份额×净值合并为 %d 行（过滤前 %d 行，"
                "忽略早于上市日 %d 行，净值缺失 %d 行）",
                len(result), before, before - len(merged),
                int(merged["单位净值(元)"].isna().sum()) if "单位净值(元)" in merged else 0)
    return result
