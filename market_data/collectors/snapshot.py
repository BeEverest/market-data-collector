"""全A个股快照采集（唯一入口，历史补数与实时快照统一）。

对外只暴露 ``collect_snapshot()`` 一个通用接口：按 ``end_date`` 自动选择模式，
调用方不需要知道内部走的是历史行情还是实时接口。

- 明确的历史交易日（end_date < 今天）：新浪历史行情主源 + 东财兜底，逐股补数，
  残缺闸门拦截（默认 4800 行，低于阈值整日丢弃，不污染集中度/涨跌家数）；
- 当日/默认区间：实时 ``stock_zh_a_spot``，仅在收盘后落库，盘中/周末跳过，
  禁止把无日期时间戳的实时值错标到上一交易日。

两种模式均只保留正常交易个股：剔除停牌（成交量缺失或 <= 0）与退市
（名称含「退市」或以「退」结尾，如退市锦港/萃华退）；历史补数代码池也会先剔除
已退市代码，避免沿用旧快照里的退市/长停代码污染全 A 快照与下游宽度指标。

数据源优先级（2026-12-04 调整）：
- 主源：新浪历史行情 ``stock_zh_a_daily``（akshare），不依赖东财域名。东财
  ``push2his.eastmoney.com`` 曾整域断连导致补数仅成功 18/5000+，污染集中度；
  新浪历史接口实测覆盖沪深主板/创业板/科创板/北交所920段，单股带成交额。
- 兜底：东财历史 K 线 ``push2his``，仅当新浪失败时尝试。
- 历史补数默认 4 并发（上限 8）：新浪官方提示「多次获取容易封禁 IP」，并发越高越容易
  被限流到不足 4800 行，整日被残缺闸门丢弃。

北交所旧代码（43/83/87/88 开头）按 920 迁移规则映射。代码清单来自
``trade_snapshot_raw`` 已有 code（全 A 口径），不消耗 MCP 积分。

历史沿革：本模块合并了原 ``snapshot_history.collect_snapshot_history`` 与
``trade._collect_snapshot`` 两套实现；统一监控上报、日志前缀与来源标记。
"""
from __future__ import annotations

import logging
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta

import pandas as pd
import requests

import market_data.storage as storage

from . import ak_compat
from ._shared import fetch_with_retry, report

logger = logging.getLogger(__name__)

KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"

SOURCE_SNAPSHOT = "新浪财经全A快照（akshare stock_zh_a_spot）"
SOURCE_HIST = "新浪历史行情·A股快照补数(北交所旧代码迁移)"
SOURCE_HIST_EM = "东方财富历史行情API·A股快照补数(北交所旧代码迁移)"

# 残缺闸门：正常交易日全A快照 4900~5900 行；低于此阈值视为源被限流/断连，
# 残缺快照会污染集中度与涨跌家数，宁可不落库也不能用少量个股覆盖原始值。
MIN_SNAPSHOT_ROWS = 4800
_LOCAL = threading.local()

# 历史补数并发上限。新浪 stock_zh_a_hist_sina 官方说明「多次获取容易封禁 IP」，
# 旧默认 12 并发逐股拉 5000+ 只容易触发限流，整日过不了 4800 行闸门被判残缺。
# 默认收到 4（与天天基金净值一致），即便调用方显式传值也压到 8 以内。
HISTORY_WORKERS_DEFAULT = 4
HISTORY_WORKERS_MAX = 8

# 退市股名称：退市整理期前缀「退市XX」或简称末尾「XX退」（A 股退市整理常见简写）
_DELISTED_NAME_RE = re.compile(r"退市|退$")


def is_delisted_name(name: object) -> bool:
    """名称是否带退市标记（含「退市」或以「退」结尾）。"""
    text = str(name or "").strip()
    return bool(text) and bool(_DELISTED_NAME_RE.search(text))


def is_active_snapshot_value(value: object) -> bool:
    """个股当日行情是否有效：成交量存在且 > 0 才视为正常交易，停牌/无行情剔除。"""
    if not isinstance(value, dict):
        return False
    try:
        volume = float(value.get("volume"))  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return False
    return not pd.isna(volume) and volume > 0


def filter_active_snapshot(df: pd.DataFrame | None) -> pd.DataFrame:
    """过滤快照 DataFrame：只保留有成交（volume>0）且非退市名称的个股。"""
    if df is None or df.empty:
        return pd.DataFrame() if df is None else df
    work = df.copy()
    if "volume" in work.columns:
        volume = pd.to_numeric(work["volume"], errors="coerce")
    else:
        volume = pd.Series(float("nan"), index=work.index)
    keep = volume.notna() & (volume > 0)
    if "name" in work.columns:
        keep &= ~work["name"].map(is_delisted_name).astype(bool)
    return work.loc[keep].reset_index(drop=True)


def _history_workers(value: int | None) -> int:
    """把历史补数并发收敛到安全区间；None/0 走默认值。"""
    try:
        workers = int(value or 0)
    except (TypeError, ValueError):
        workers = 0
    return max(1, min(HISTORY_WORKERS_MAX, workers or HISTORY_WORKERS_DEFAULT))


# ---------------------------------------------------------------------------
# 通用工具（代码迁移 / 行情解析）
# ---------------------------------------------------------------------------

def to_mcp_code(db_code: str) -> str:
    """trade_snapshot_raw 的 code → 东财代码（北交所旧代码迁移到 920 段）。"""
    value = str(db_code or "").strip()
    if value[:2].lower() in ("sh", "sz", "bj"):
        market = value[:2].upper()
        number = value[2:]
    else:
        number = value
        market = "SH" if number.startswith(("5", "6", "9")) else "SZ"
    if market == "BJ" and not number.startswith("920"):
        number = "920" + number[-3:]
    return f"{number}.{market}"


def to_sina_code(mcp_code: str) -> str:
    """东财 MCP 代码（600000.SH / 000001.SZ / 920047.BJ）→ 新浪符号（sh600000）。"""
    number, _, market = str(mcp_code or "").partition(".")
    return f"{market.lower()}{number}"


def parse_sina_daily(df, trade_date: str) -> dict | None:
    """从新浪 stock_zh_a_daily 的 DataFrame 提取目标交易日快照行。

    DataFrame 含 date/open/high/low/close/volume/amount/...；新浪不直接给
    涨跌幅，用目标日与前一交易日收盘价计算。量纲：新浪 volume 为股、amount
    为元，与现有口径一致（东财 K 线 volume 为手，已 ×100 转股）。
    """
    if df is None or getattr(df, "empty", True):
        return None
    work = df.copy()
    work["date"] = work["date"].astype(str).str.slice(0, 10)
    target = work[work["date"] == trade_date]
    if target.empty:
        return None
    row = target.iloc[-1]
    try:
        close = float(row["close"])
        volume = float(row["volume"])
        amount = float(row["amount"])
    except (TypeError, ValueError, KeyError):
        return None
    pct = 0.0
    # 取目标日之前的最后一个收盘价算涨跌幅；新股首日无前收则置 0。
    prev = work[work["date"] < trade_date]
    if not prev.empty:
        try:
            prev_close = float(prev.iloc[-1]["close"])
            if prev_close:
                pct = round((close / prev_close - 1) * 100, 2)
        except (TypeError, ValueError, KeyError, ZeroDivisionError):
            pass
    return {
        "last_price": close,
        "volume": int(round(volume)),
        "amount": amount,
        "pct_change": pct,
    }


def parse_kline_row(line: str, trade_date: str) -> dict | None:
    """解析东财历史 K 线；成交量原始单位为手，落库统一换算为股。"""
    parts = str(line).split(",")
    if len(parts) < 9 or parts[0] != trade_date:
        return None
    try:
        return {
            "last_price": float(parts[2]),
            "volume": int(round(float(parts[5]) * 100)),
            "amount": float(parts[6]),
            "pct_change": float(parts[8]),
        }
    except (TypeError, ValueError):
        return None


def _fetch_sina(mcp_code: str, trade_date: str,
                start_date: str | None = None) -> dict | None:
    """主源：新浪历史行情 stock_zh_a_daily。取目标日前一交易日算涨跌幅。"""
    try:
        symbol = to_sina_code(mcp_code)
        if start_date:
            beg = start_date
        else:
            # 往前多取 7 天：parse_sina_daily 自动取目标日前最后一个收盘价算涨跌幅，
            # 兼容节假日/停牌，无需精确推算前一交易日。
            beg = (date.fromisoformat(trade_date) - timedelta(days=7)).isoformat()
        # 1.20.46 起 stock_zh_a_daily 改名为 stock_zh_a_hist_sina，兼容层新名优先；
        # 旧版 akshare 仍解析到旧名，参数与返回列不变。
        df = ak_compat.resolve("stock_zh_a_daily")(
            symbol=symbol, start_date=beg.replace("-", ""),
            end_date=trade_date.replace("-", ""), adjust="")
        return parse_sina_daily(df, trade_date)
    except Exception:  # noqa: BLE001 - 新浪失败落到东财兜底
        return None


def fetch_history(mcp_code: str, trade_date: str, retries: int = 3,
                  start_date: str | None = None) -> dict | None:
    """按明确日期获取单股日线：新浪主源，失败回落东财历史 K 线。

    参数保持向后兼容（tests monkeypatch 用 code/day/retries 三参签名）。
    """
    # 主源：新浪。取前一交易日做涨跌幅基准，多取一段不影响目标行。
    value = _fetch_sina(mcp_code, trade_date, start_date=start_date)
    if value is not None:
        value["_source"] = SOURCE_HIST
        return value

    # 兜底：东财历史 K 线（push2his 断连时这里会快速失败）
    symbol = mcp_code.split(".")[0]
    market = "1" if symbol.startswith("6") else "0"
    params = {
        "fields1": "f1,f2,f3,f4,f5,f6",
        "fields2": "f51,f52,f53,f54,f55,f56,f57,f58,f59,f60,f61,f116",
        "ut": "7eea3edcaed734bea9cbfc24409ed989",
        "klt": "101", "fqt": "0", "secid": f"{market}.{symbol}",
        "beg": trade_date.replace("-", ""), "end": trade_date.replace("-", ""),
    }
    session = getattr(_LOCAL, "session", None)
    if session is None:
        session = requests.Session()
        _LOCAL.session = session
    for _ in range(retries):
        try:
            resp = session.get(KLINE_URL, params=params, timeout=15)
            resp.raise_for_status()
            payload = resp.json()
            for line in ((payload.get("data") or {}).get("klines") or []):
                value = parse_kline_row(line, trade_date)
                if value:
                    value["_source"] = SOURCE_HIST_EM
                    return value
            return None
        except Exception:  # noqa: BLE001 - 单股失败计入缺失
            time.sleep(0.3)
    return None


def _workdays(start: str, end: str) -> list[str]:
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    out, d = [], d0
    while d <= d1:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


# ---------------------------------------------------------------------------
# 模式一：明确历史交易日（逐股补数）
# ---------------------------------------------------------------------------

def _collect_history(start_date: str, end_date: str, *, db_path: str | None,
                     workers: int, retries: int, collected_at: str,
                     min_rows: int | None) -> tuple[pd.DataFrame, dict]:
    """按明确历史日期构建全A快照；返回 (DataFrame, 监控元信息)。"""
    min_rows = MIN_SNAPSHOT_ROWS if min_rows is None else min_rows
    meta = {
        "status": "success", "attempts": 0, "error": "",
        "params": {"mode": "history", "start": start_date, "end": end_date},
    }
    if not db_path:
        logger.warning("[交易·快照] 历史补数需要 SQLite 代码清单，当前无 db_path")
        meta.update(status="failed", error="历史补数缺少 db_path，无法确定全 A 清单")
        return pd.DataFrame(), meta
    with storage.connect(db_path) as conn:
        codes = [str(r[0]) for r in conn.execute(
            "SELECT DISTINCT code FROM trade_snapshot_raw ORDER BY code")]
        # 每个代码取最新一条非空名称，用于识别退市股（旧名称可能还是正常简称）
        name_map = {str(r["code"]): str(r["name"] or "") for r in conn.execute(
            "SELECT code, name FROM ("
            " SELECT code, name, ROW_NUMBER() OVER ("
            "  PARTITION BY code ORDER BY trade_date DESC) AS rn"
            " FROM trade_snapshot_raw WHERE name IS NOT NULL AND name!=''"
            ") WHERE rn=1")}
    if not codes:
        logger.warning("[交易·快照] trade_snapshot_raw 无历史代码，无法确定全 A 清单")
        meta.update(status="failed", error="trade_snapshot_raw 无历史代码，无法确定全 A 清单")
        return pd.DataFrame(), meta

    delisted = {code for code, name in name_map.items() if is_delisted_name(name)}
    if delisted:
        logger.info("[交易·快照] 历史补数股票池剔除退市代码 %d 只（如 %s）",
                    len(delisted), ", ".join(sorted(delisted)[:5]))
    codes = [code for code in codes if code not in delisted]
    if not codes:
        logger.warning("[交易·快照] 剔除退市代码后无可用股票代码，无法确定全 A 清单")
        meta.update(status="failed", error="剔除退市代码后无可用股票代码，无法确定全 A 清单")
        return pd.DataFrame(), meta

    code_map: dict[str, list[str]] = {}
    for db_code in codes:
        code_map.setdefault(to_mcp_code(db_code), []).append(db_code)
    mcp_codes = list(code_map)
    workers = _history_workers(workers)

    rows = []
    days = _workdays(start_date, end_date)
    logger.info("[交易·快照] 历史补数启动：区间 %s~%s（%d 个交易日），代码清单 %d 只，"
                "并发 %d，闸门 %d，主源=新浪 stock_zh_a_daily",
                start_date, end_date, len(days), len(codes), workers, min_rows)
    for day in days:
        day_started = time.time()
        logger.info("[交易·快照] 历史日 %s 开始逐股补数（%d 只）", day, len(mcp_codes))
        values: dict[str, dict] = {}
        done = 0
        # 进度日志步长：每 500 只打一次，避免 5000+ 只全程静默又不过度刷屏。
        progress_step = 500
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(fetch_history, code, day, retries): code
                       for code in mcp_codes}
            for future in as_completed(futures):
                code = futures[future]
                done += 1
                try:
                    value = future.result()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("历史行情异常 %s %s: %s", day, code, exc)
                    value = None
                if value:
                    values[code] = value
                if done % progress_step == 0 or done == len(mcp_codes):
                    elapsed = time.time() - day_started
                    rate = done / elapsed if elapsed > 0 else 0
                    logger.info("[交易·快照] 历史日 %s 进度 %d/%d（%.0f%%）：成功 %d，"
                                "耗时 %.1fs（%.1f 只/秒）",
                                day, done, len(mcp_codes),
                                done * 100.0 / len(mcp_codes) if mcp_codes else 0,
                                len(values), elapsed, rate)
        # 残缺闸门：当日成功数不足阈值时整日作废，禁止少量个股污染下游指标。
        # 用成功股票数判断（code_map 可能含旧代码别名，rows 数 ≥ values 数）。
        if len(values) < min_rows:
            logger.warning(
                "[交易·快照] 历史日 %s 仅获取 %d/%d 只（<%d，耗时 %.1fs），判定源残缺，"
                "整日丢弃不落库；请检查新浪 stock_zh_a_daily / 东财 push2his 连通性",
                day, len(values), len(codes), min_rows, time.time() - day_started)
            continue
        # 过滤停牌/无成交（成交量缺失或 <= 0）：停牌股不进入全A快照样本
        active_values = {code: value for code, value in values.items()
                         if is_active_snapshot_value(value)}
        dropped = len(values) - len(active_values)
        if not active_values:
            logger.warning("[交易·快照] 历史日 %s 行情均无成交（%d 只停牌/无行情），整日不落库",
                           day, len(values))
            continue
        day_rows = []
        for mcp_code, db_codes in code_map.items():
            value = active_values.get(mcp_code)
            if not value:
                continue
            for db_code in db_codes:
                day_rows.append({
                    "trade_date": day,
                    "code": db_code,
                    "name": name_map.get(db_code, ""),
                    "pct_change": value.get("pct_change"),
                    "volume": value.get("volume"),
                    "amount": value.get("amount"),
                    "last_price": value.get("last_price"),
                    "source": value.get("_source", SOURCE_HIST),
                    "collected_at": collected_at,
                })
        rows.extend(day_rows)
        source_dist: dict[str, int] = {}
        for value in active_values.values():
            src = value.get("_source", SOURCE_HIST)
            source_dist[src] = source_dist.get(src, 0) + 1
        logger.info("[交易·快照] 历史日 %s 完成：成功 %d/%d 只（剔除停牌/无成交 %d 只），"
                    "落库 %d 行，耗时 %.1fs，来源分布 %s",
                    day, len(active_values), len(codes), dropped, len(day_rows),
                    time.time() - day_started, source_dist)
    logger.info("[交易·快照] 历史补数结束：%d 个交易日共 %d 行（%s ~ %s）",
                len(days), len(rows), start_date, end_date)
    out = pd.DataFrame(rows)
    meta.update(status="success" if not out.empty else "failed",
                error="" if not out.empty else "历史补数残缺闸门拦截或源不可用，本日快照未落库",
                params={"mode": "history", "start": start_date, "end": end_date,
                        "skipped": out.empty})
    return out, meta


# ---------------------------------------------------------------------------
# 模式二：当日实时快照
# ---------------------------------------------------------------------------

def _snapshot_market_closed(now: datetime | None = None) -> bool:
    """本地是否已过收盘且为工作日；盘中/周末不调用实时快照接口。"""
    now = now or datetime.now()
    if now.date().weekday() >= 5:
        return False
    return now.hour > 15 or (now.hour == 15 and now.minute >= 0)


def _snapshot_trade_date(df: pd.DataFrame, now: datetime | None = None) -> str:
    """快照所属交易日。

    新浪 ``stock_zh_a_spot`` 的时间戳多为纯时间（如 15:30:01），不含日期：
    - 含完整日期时优先采用；
    - 仅含时间时，必须确认本地已收盘（15:00 后）才标记为当天；
    - 盘中/凌晨取到的是实时或不稳定快照，禁止回退并错标到上一交易日。

    历史交易日由 ``collect_snapshot()`` 自动切换历史补数模式，不再错用实时接口。
    """
    now = now or datetime.now()
    if "时间戳" in df.columns:
        stamps = df["时间戳"].dropna().astype(str)
        if not stamps.empty:
            sample = stamps.iloc[0].strip()
            if len(sample) >= 10 and sample[4] in "-/" and sample[:4].isdigit():
                return sample[:10].replace("/", "-")
    if (now.hour > 15 or (now.hour == 15 and now.minute >= 0)) and now.date().weekday() < 5:
        return now.date().isoformat()
    return ""


def sina_snapshot_trade_date(now: datetime | None = None) -> str:
    """推断新浪快照对应的交易日：收盘后取当日（含当日），否则取最近已结束交易日。"""
    from .trade_calendar import last_completed_trade_day

    now = now or datetime.now()
    ref = now.date() + timedelta(days=1) if now.hour >= 15 else now.date()
    return last_completed_trade_day(ref)


def _collect_realtime(start_date: str, end_date: str, *, retries: int,
                      retry_interval: float, collected_at: str,
                      now: datetime | None = None) -> tuple[pd.DataFrame, dict]:
    """当日实时快照：收盘保护 + 交易日锚定，返回 (DataFrame, 监控元信息)。"""
    meta = {"status": "success", "attempts": retries, "error": "",
            "params": {"mode": "realtime"}}
    if not _snapshot_market_closed(now):
        # 盘中/周末的实时快照不稳定且不含日期；直接跳过，避免无效请求和错标交易日。
        reason = "未收盘或周末，跳过实时快照；不回退错标到上一交易日"
        meta.update(attempts=0, params={"mode": "realtime", "skipped": True,
                                        "reason": reason})
        logger.info("[交易·快照] %s", reason)
        return pd.DataFrame(), meta

    raw = fetch_with_retry(ak_compat.resolve("stock_zh_a_spot"),
                           retries=retries, retry_interval=retry_interval)
    if raw.empty:
        reason = "全A快照接口返回空数据"
        meta.update(status="failed", error=reason)
        logger.warning("[交易·快照] %s", reason)
        return pd.DataFrame(), meta

    trade_date = _snapshot_trade_date(raw, now)
    if not trade_date:
        reason = "实时快照未收盘或时间戳无日期，禁止错标到上一交易日"
        meta.update(status="failed", error=reason)
        logger.warning("[交易·快照] %s", reason)
        return pd.DataFrame(), meta
    # 快照只在落库日有效：若指定区间不含该交易日，跳过（不可回溯历史）
    if not (start_date <= trade_date <= end_date):
        meta.update(params={"mode": "realtime", "snapshot_date": trade_date,
                            "in_range": False})
        logger.info("[交易·快照] 快照日 %s 不在区间 %s~%s，跳过",
                    trade_date, start_date, end_date)
        return pd.DataFrame(), meta

    rename = {"代码": "code", "名称": "name", "涨跌幅": "pct_change",
              "成交量": "volume", "成交额": "amount", "最新价": "last_price"}
    out = raw.rename(columns=rename)
    keep = [c for c in rename.values() if c in out.columns]
    out = out[keep].copy()
    out["code"] = out["code"].astype(str).str.zfill(6)
    for col in ("pct_change", "volume", "amount", "last_price"):
        if col in out.columns:
            out[col] = pd.to_numeric(out[col], errors="coerce")
    out["trade_date"] = trade_date
    out["source"] = SOURCE_SNAPSHOT
    out["collected_at"] = collected_at
    raw_rows = len(out)
    # 实时快照同样剔除停牌（成交量<=0/缺失）与退市股（名称含退市/退结尾）
    out = filter_active_snapshot(out)
    excluded = raw_rows - len(out)
    meta.update(params={"mode": "realtime", "snapshot_date": trade_date,
                        "interface": "stock_zh_a_spot",
                        "raw_rows": raw_rows, "excluded_rows": excluded})
    logger.info("[交易·快照] 采集 %d 行（交易日 %s，原始 %d 行，剔除停牌/退市 %d 行）",
                len(out), trade_date, raw_rows, excluded)
    return out, meta


# ---------------------------------------------------------------------------
# 唯一通用入口
# ---------------------------------------------------------------------------

def collect_snapshot(start_date: str, end_date: str, *, db_path: str | None = None,
                     monitor=None, retries: int = 3, retry_interval: float = 2.0,
                     workers: int = HISTORY_WORKERS_DEFAULT, min_rows: int | None = None,
                     collected_at: str | None = None,
                     now: datetime | None = None) -> pd.DataFrame:
    """全A个股快照唯一采集入口。

    按 ``end_date`` 与今天的关系自动选择模式，调用方无需维护多套调用：

    - ``end_date < 今天``：历史补数（新浪主源 / 东财兜底），需要 ``db_path`` 取代码清单；
    - 当日/未来：实时 ``stock_zh_a_spot``，收盘后才会落库。

    统一处理监控上报（键 ``trade.stock_snapshot``）、采集时间、来源标记与进度日志。
    """
    started = time.time()
    collected_at = collected_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    now = now or datetime.now()
    today = now.date().isoformat()

    if end_date and end_date < today:
        logger.info("[交易·快照] 进入历史补数模式：区间 %s ~ %s（盘前/历史日不调用实时接口）",
                    start_date, end_date)
        out, meta = _collect_history(start_date, end_date, db_path=db_path,
                                     workers=workers, retries=retries,
                                     collected_at=collected_at, min_rows=min_rows)
        logger.info("[交易·快照] 历史补数 %s：%d 行（%s ~ %s，耗时 %.1fs）",
                    "成功" if meta["status"] == "success" else "失败",
                    len(out), start_date, end_date, time.time() - started)
    else:
        out, meta = _collect_realtime(start_date, end_date, retries=retries,
                                      retry_interval=retry_interval,
                                      collected_at=collected_at, now=now)

    report(monitor, category="交易", key="trade.stock_snapshot", name="全A个股快照",
           status=meta["status"], params=meta["params"], started=started,
           attempts=meta["attempts"], rows=len(out), error=meta["error"])
    return out
