"""历史交易日全A个股快照采集（新浪历史行情主源 + 东财兜底）。

背景：`stock_zh_a_spot()` 只返回当日实时快照，时间戳多为纯 HH:MM:SS，
盘中或指定历史日期时不能据此落库。本模块按用户明确指定的历史交易日，
逐股获取收盘价/成交量/成交额/涨跌幅，构建快照原始行。

数据源优先级（2026-12-04 调整）：
- 主源：新浪历史行情 `stock_zh_a_daily`（akshare），不依赖东财域名。东财
  `push2his.eastmoney.com` 曾整域断连导致补数仅成功 18/5000+，污染集中度；
  新浪历史接口实测覆盖沪深主板/创业板/科创板/北交所920段，单股带成交额，
  且并发 12 无限流。
- 兜底：东财历史 K 线 `push2his`（原逻辑），仅当新浪失败时尝试。

北交所旧代码（43/83/87/88 开头）按 920 迁移规则映射。不消耗 MCP 积分。

与 scripts/backfill/backfill_trade_snapshot.py 的分工：
- 本模块供「精确采集」在线调用，返回 DataFrame 交给统一的 _finish_trade 落库；
- tools 脚本用于离线批量修正/扩充，直接写库并触发派生表重算。

代码清单来自 trade_snapshot_raw 已有 code（全 A 口径）。
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta

import pandas as pd
import requests

import market_data.storage as storage

logger = logging.getLogger(__name__)

KLINE_URL = "https://push2his.eastmoney.com/api/qt/stock/kline/get"
SOURCE_HIST = "新浪历史行情·A股快照补数(北交所旧代码迁移)"
SOURCE_HIST_EM = "东方财富历史行情API·A股快照补数(北交所旧代码迁移)"
# 残缺闸门：正常交易日全A快照 4900~5900 行；低于此阈值视为源被限流/断连，
# 残缺快照会污染集中度与涨跌家数，宁可不落库也不能用少量个股覆盖原始值。
MIN_SNAPSHOT_ROWS = 4800
_LOCAL = threading.local()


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
        import akshare as ak

        symbol = to_sina_code(mcp_code)
        if start_date:
            beg = start_date
        else:
            # 往前多取 7 天：parse_sina_daily 自动取目标日前最后一个收盘价算涨跌幅，
            # 兼容节假日/停牌，无需精确推算前一交易日。
            beg = (date.fromisoformat(trade_date) - timedelta(days=7)).isoformat()
        df = ak.stock_zh_a_daily(symbol=symbol, start_date=beg.replace("-", ""),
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


def collect_snapshot_history(db_path: str, start_date: str, end_date: str, *,
                             workers: int = 12, retries: int = 3,
                             collected_at: str | None = None,
                             min_rows: int | None = None) -> pd.DataFrame:
    """按明确历史日期构建全A快照 DataFrame；无代码清单时返回空表。

    min_rows：当日残缺闸门，默认 MIN_SNAPSHOT_ROWS；测试可传小值。
    """
    min_rows = MIN_SNAPSHOT_ROWS if min_rows is None else min_rows
    if not db_path:
        logger.warning("[交易·快照] 历史补数需要 SQLite 代码清单，当前无 db_path")
        return pd.DataFrame()
    with storage.connect(db_path) as conn:
        codes = [str(r[0]) for r in conn.execute(
            "SELECT DISTINCT code FROM trade_snapshot_raw ORDER BY code")]
        name_map = {str(r["code"]): str(r["name"] or "") for r in conn.execute(
            "SELECT code, name FROM trade_snapshot_raw WHERE name IS NOT NULL AND name!='' "
            "GROUP BY code")}
    if not codes:
        logger.warning("[交易·快照] trade_snapshot_raw 无历史代码，无法确定全 A 清单")
        return pd.DataFrame()

    code_map: dict[str, list[str]] = {}
    for db_code in codes:
        code_map.setdefault(to_mcp_code(db_code), []).append(db_code)
    mcp_codes = list(code_map)
    collected_at = collected_at or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    workers = max(1, min(32, workers))

    rows = []
    for day in _workdays(start_date, end_date):
        values: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(fetch_history, code, day, retries): code
                       for code in mcp_codes}
            for future in as_completed(futures):
                code = futures[future]
                try:
                    value = future.result()
                except Exception as exc:  # noqa: BLE001
                    logger.debug("历史行情异常 %s %s: %s", day, code, exc)
                    value = None
                if value:
                    values[code] = value
        # 残缺闸门：当日成功数不足阈值时整日作废，禁止少量个股污染下游指标。
        # 用成功股票数判断（code_map 可能含旧代码别名，rows 数 ≥ values 数）。
        if len(values) < min_rows:
            logger.warning(
                "[交易·快照] 历史日 %s 仅获取 %d/%d 只（<%d），判定源残缺，整日丢弃不落库",
                day, len(values), len(codes), min_rows)
            continue
        day_rows = []
        for mcp_code, db_codes in code_map.items():
            value = values.get(mcp_code)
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
        logger.info("[交易·快照] 历史日 %s 获取 %d/%d 只（%d 行达标已采用）",
                    day, len(values), len(codes), len(day_rows))
    return pd.DataFrame(rows)
