"""采集数据查询与派生 / 交易计算接口。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, HTTPException
from fastapi.responses import Response

# 业务层依赖（单向，不反向引用上层）
import market_data.storage as storage
from ..processors import financing as financing_calc
from ..processors import trade as trade_calc
from ..processors.dashboard import fear_greed_mood
from ..processors.etf_change import compute_etf_changes
from ..premium_series import (
    DEFAULT_SERIES_CODE,
    INDEX_PB_SERIES,
    INDEX_PE_SERIES,
    INDEX_ROE_SERIES,
    PERCENTILE_WINDOWS,
    RISK_PREMIUM_BY_CODE,
    RISK_PREMIUM_SERIES,
)

router = APIRouter()

from . import dataio, runtime, state, tasks  # 模块级引用：调用时才取属性，测试打桩才能穿透

@router.get("/api/data/macro")
def api_data_macro(code: str | None = None, start: str | None = None,
                   end: str | None = None, page: int = 1, page_size: int = 25,
                   order: str = "desc"):
    # 宏观数据按月存储，兼容前端传入的 YYYY-MM-DD
    start = start[:7] if start else None
    end = end[:7] if end else None
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    date_order = "asc" if str(order).lower() == "asc" else "desc"
    # 前端「公募基金行业」聚合选项：按下拉特殊 token 走 AMAC_ 代码前缀查询。
    code_prefix = "AMAC_" if str(code or "").strip() == "AMAC_FUND_GROUP" else None
    if code_prefix:
        code = None
    db_path = runtime._db_path(runtime._cfg())
    if db_path:
        total, df = storage.read_macro(db_path, code, start, end, limit=page_size,
                                       offset=0, date_order=date_order,
                                       code_prefix=code_prefix)
        pages = max(1, (total + page_size - 1) // page_size)
        if page > pages:
            page = pages
        _, df = storage.read_macro(
            db_path, code, start, end, limit=page_size,
            offset=(page - 1) * page_size, date_order=date_order,
            code_prefix=code_prefix)
        return {
            "total": total, "pages": pages, "page": page, "page_size": page_size,
            "rows": dataio._frame_to_records(df, page_size),
        }
    df = dataio._read_csv("macro")
    if code_prefix and not df.empty:
        df = df[df["指标代码"].astype(str).str.startswith("AMAC_")]
    elif code and not df.empty:
        df = df[df["指标代码"] == code]
    if start and not df.empty:
        df = df[df["日期"] >= start]
    if end and not df.empty:
        df = df[df["日期"] <= end]
    if not df.empty and "日期" in df.columns:
        df = df.sort_values("日期", ascending=(date_order == "asc"))
    return dataio._paged(df, page, page_size)

@router.get("/api/data/etf")
def api_data_etf(code: str | None = None, start: str | None = None,
                 end: str | None = None, page: int = 1, page_size: int = 25,
                 order: str = "desc"):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    date_order = "asc" if str(order).lower() == "asc" else "desc"
    db_path = runtime._db_path(runtime._cfg())
    if db_path:
        total, _ = storage.read_etf_with_changes(db_path, code, start, end, limit=1)
        pages = max(1, (total + page_size - 1) // page_size)
        if page > pages:
            page = pages
        _, df = storage.read_etf_with_changes(
            db_path, code, start, end, limit=page_size,
            offset=(page - 1) * page_size, date_order=date_order)
        df = runtime._attach_etf_tags(df)
        df = runtime._fill_etf_display_names(df)
        return {
            "total": total, "pages": pages, "page": page, "page_size": page_size,
            "rows": dataio._frame_to_records(df, page_size),
        }
    df = compute_etf_changes(dataio._read_csv("etf"))
    if code and not df.empty:
        df = df[df["基金代码"] == code]
    if start and not df.empty:
        df = df[df["交易日期"] >= start]
    if end and not df.empty:
        df = df[df["交易日期"] <= end]
    if not df.empty and "交易日期" in df.columns:
        df = df.sort_values("交易日期", ascending=(date_order == "asc"))
    return dataio._paged(runtime._fill_etf_display_names(runtime._attach_etf_tags(df)), page, page_size)

@router.get("/api/data/index")
def api_data_index(code: str | None = None, start: str | None = None,
                   end: str | None = None, page: int = 1, page_size: int = 25,
                   order: str = "desc"):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    date_order = "asc" if str(order).lower() == "asc" else "desc"
    db_path = runtime._db_path(runtime._cfg())
    if db_path:
        total, _ = storage.read_index(db_path, code, start, end, limit=1)
        pages = max(1, (total + page_size - 1) // page_size)
        if page > pages:
            page = pages
        _, df = storage.read_index(
            db_path, code, start, end, limit=page_size,
            offset=(page - 1) * page_size, date_order=date_order)
        return {
            "total": total, "pages": pages, "page": page, "page_size": page_size,
            "rows": dataio._frame_to_records(df, page_size),
        }
    df = dataio._read_csv("index")
    if code and not df.empty:
        df = df[df["指数代码"] == code]
    if start and not df.empty:
        df = df[df["交易日期"] >= start]
    if end and not df.empty:
        df = df[df["交易日期"] <= end]
    if not df.empty and "交易日期" in df.columns:
        df = df.sort_values("交易日期", ascending=(date_order == "asc"))
    return dataio._paged(df, page, page_size)

# 权益溢价宽表预览列（7 个指标 + 3 个指数收盘，按日一行；原始长表仍可通过 /api/trade/raw 审计）
PREMIUM_WIDE_SERIES = (
    ("wind_a_fed", "万得全A风险溢价(%)"),
    ("wind_a_dividend", "万得全A股息溢价(%)"),
    ("hs300_fed", "沪深300风险溢价(%)"),
    ("hs300_dividend", "沪深300股息溢价(%)"),
    ("csi_dividend_fed", "中证红利风险溢价(%)"),
    ("csi_dividend_yield", "中证红利股息率(%)"),
    ("csi_dividend", "中证红利股息溢价(%)"),
)
PREMIUM_WIDE_COLUMNS = (
    ["交易日期"] + [label for _, label in PREMIUM_WIDE_SERIES]
    + ["万得全A收盘", "沪深300收盘", "中证红利收盘", "数据来源", "采集时间"]
)
# 数据预览 · 日交易「估值（指数PE）」宽表：一行 = 交易日，12 列 PE（倍）+ 来源/时间。
# 底层与权益溢价共用 trade_risk_premium_raw 长表（series_code 为 12 个 pe_*，含万得全A），无新增表/列。
INDEX_PE_WIDE_SERIES = tuple(
    (s["code"], f"{s['short']}({s.get('unit', '倍')})") for s in INDEX_PE_SERIES
)
INDEX_PE_WIDE_COLUMNS = (
    ["交易日期"] + [label for _, label in INDEX_PE_WIDE_SERIES]
    + ["数据来源", "采集时间"]
)
# 数据预览 · 日交易「估值（指数PB）」宽表：一行 = 交易日，12 列 PB（倍）+ 来源/时间。
INDEX_PB_WIDE_SERIES = tuple(
    (s["code"], f"{s['short']}({s.get('unit', '倍')})") for s in INDEX_PB_SERIES
)
INDEX_PB_WIDE_COLUMNS = (
    ["交易日期"] + [label for _, label in INDEX_PB_WIDE_SERIES]
    + ["数据来源", "采集时间"]
)
# 数据预览 · 日交易「估值（指数ROE）」宽表：一行 = 交易日，11 列 ROE_TTM(%) + 来源/时间。
# 底层读 trade_index_roe_raw 长表（index_code 为内码，roe_ttm 为 %），与 PE/PB 宽表同构。
INDEX_ROE_WIDE_SERIES = tuple(
    (s["code"], f"{s['name']}ROE(%)") for s in INDEX_ROE_SERIES
)
INDEX_ROE_WIDE_COLUMNS = (
    ["交易日期"] + [label for _, label in INDEX_ROE_WIDE_SERIES]
    + ["数据来源", "采集时间"]
)
PREMIUM_PCT_COLUMNS = (
    ["交易日期", "指标", "当日值"]
    + [label for _, label, _, _ in PERCENTILE_WINDOWS]
)
PREMIUM_PCT_WINDOWS = [
    {"key": key, "label": label, "pct_col": f"pct_{key}", "n_col": f"n_{key}"}
    for key, label, _, _ in PERCENTILE_WINDOWS
]


def _num_or_none(value):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if out != out else out  # NaN → None


def _risk_premium_wide_preview(df: pd.DataFrame, start: str | None, end: str | None,
                               page: int, page_size: int, date_order: str) -> dict:
    """权益溢价原始长表按交易日透视为宽表（7 指标 + 3 收盘），供数据预览。"""
    empty = {"total": 0, "pages": 1, "page": page, "page_size": page_size,
             "columns": list(PREMIUM_WIDE_COLUMNS), "rows": []}
    if df is None or df.empty or "trade_date" not in df.columns:
        return empty
    work = df.copy()
    work["trade_date"] = work["trade_date"].astype(str).str[:10]
    if start:
        work = work[work["trade_date"] >= str(start)[:10]]
    if end:
        work = work[work["trade_date"] <= str(end)[:10]]
    if work.empty:
        return empty
    by_day: dict[str, dict[str, dict]] = {}
    for rec in work.to_dict("records"):
        day = str(rec.get("trade_date") or "")[:10]
        code = str(rec.get("series_code") or DEFAULT_SERIES_CODE)
        if not day:
            continue
        slot = by_day.setdefault(day, {})
        prev = slot.get(code)
        # 同日同序列重复行：保留采集时间较新的一条
        if prev is None or str(rec.get("collected_at") or "") >= str(prev.get("collected_at") or ""):
            slot[code] = rec
    days = sorted(by_day, reverse=(date_order != "asc"))
    total = len(days)
    pages = max(1, (total + page_size - 1) // page_size)
    if page > pages:
        page = pages
    chunk = days[(page - 1) * page_size: page * page_size]
    rows = []
    for day in chunk:
        slot = by_day[day]
        item: dict[str, object] = {"交易日期": day}
        for code, label in PREMIUM_WIDE_SERIES:
            rec = slot.get(code)
            item[label] = None if rec is None else _num_or_none(rec.get("risk_premium"))
        wind_rec = slot.get("wind_a_fed") or slot.get("wind_a_dividend")
        hs_rec = slot.get("hs300_fed") or slot.get("hs300_dividend")
        csi_rec = (slot.get("csi_dividend_fed") or slot.get("csi_dividend_yield")
                   or slot.get("csi_dividend"))
        item["万得全A收盘"] = None if wind_rec is None else _num_or_none(wind_rec.get("close"))
        item["沪深300收盘"] = None if hs_rec is None else _num_or_none(hs_rec.get("close"))
        item["中证红利收盘"] = None if csi_rec is None else _num_or_none(csi_rec.get("close"))
        sources: list[str] = []
        collected: list[str] = []
        for rec in slot.values():
            src = str(rec.get("source") or "").strip()
            if src and src not in sources:
                sources.append(src)
            ts = str(rec.get("collected_at") or "").strip()
            if ts:
                collected.append(ts)
        item["数据来源"] = " / ".join(sources) if sources else "—"
        item["采集时间"] = max(collected) if collected else "—"
        rows.append(item)
    return {"total": total, "pages": pages, "page": page, "page_size": page_size,
            "columns": list(PREMIUM_WIDE_COLUMNS), "rows": rows}


def _index_valuation_wide_preview(df: pd.DataFrame, series_defs: tuple,
                                  columns: tuple, start: str | None, end: str | None,
                                  page: int, page_size: int, date_order: str,
                                  *, key_col: str = "series_code",
                                  value_col: str = "risk_premium") -> dict:
    """指数估值（PE / PB / ROE）长表按交易日透视为宽表，供数据预览估值页签。"""
    empty = {"total": 0, "pages": 1, "page": page, "page_size": page_size,
             "columns": list(columns), "rows": []}
    if df is None or df.empty or "trade_date" not in df.columns:
        return empty
    wanted = {code for code, _label in series_defs}
    work = df.copy()
    work["trade_date"] = work["trade_date"].astype(str).str[:10]
    if key_col in work.columns:
        work = work[work[key_col].astype(str).isin(wanted)]
    if start:
        work = work[work["trade_date"] >= str(start)[:10]]
    if end:
        work = work[work["trade_date"] <= str(end)[:10]]
    if work.empty:
        return empty
    by_day: dict[str, dict[str, dict]] = {}
    for rec in work.to_dict("records"):
        day = str(rec.get("trade_date") or "")[:10]
        code = str(rec.get(key_col) or "")
        if not day or code not in wanted:
            continue
        slot = by_day.setdefault(day, {})
        prev = slot.get(code)
        # 同日同序列重复行：保留采集时间较新的一条
        if prev is None or str(rec.get("collected_at") or "") >= str(prev.get("collected_at") or ""):
            slot[code] = rec
    if not by_day:
        return empty
    days = sorted(by_day, reverse=(date_order != "asc"))
    total = len(days)
    pages = max(1, (total + page_size - 1) // page_size)
    if page > pages:
        page = pages
    chunk = days[(page - 1) * page_size: page * page_size]
    rows = []
    for day in chunk:
        slot = by_day[day]
        item: dict[str, object] = {"交易日期": day}
        for code, label in series_defs:
            rec = slot.get(code)
            item[label] = None if rec is None else _num_or_none(rec.get(value_col))
        sources: list[str] = []
        collected: list[str] = []
        for rec in slot.values():
            src = str(rec.get("source") or "").strip()
            if src and src not in sources:
                sources.append(src)
            ts = str(rec.get("collected_at") or "").strip()
            if ts:
                collected.append(ts)
        item["数据来源"] = " / ".join(sources) if sources else "—"
        item["采集时间"] = max(collected) if collected else "—"
        rows.append(item)
    return {"total": total, "pages": pages, "page": page, "page_size": page_size,
            "columns": list(columns), "rows": rows}


def _index_pe_wide_preview(df: pd.DataFrame, start: str | None, end: str | None,
                           page: int, page_size: int, date_order: str) -> dict:
    """指数 PE 长表按交易日透视为宽表（12 个指数 PE，单位倍），供数据预览「估值」页签。"""
    return _index_valuation_wide_preview(
        df, INDEX_PE_WIDE_SERIES, INDEX_PE_WIDE_COLUMNS, start, end,
        page, page_size, date_order)


def _index_pb_wide_preview(df: pd.DataFrame, start: str | None, end: str | None,
                           page: int, page_size: int, date_order: str) -> dict:
    """指数 PB 长表按交易日透视为宽表（12 个指数 PB，单位倍），供数据预览「估值」页签。"""
    return _index_valuation_wide_preview(
        df, INDEX_PB_WIDE_SERIES, INDEX_PB_WIDE_COLUMNS, start, end,
        page, page_size, date_order)


def _index_roe_wide_preview(df: pd.DataFrame, start: str | None, end: str | None,
                            page: int, page_size: int, date_order: str) -> dict:
    """指数 ROE_TTM 长表按交易日透视为宽表（11 个指数 ROE，单位 %），供数据预览「估值」页签。"""
    return _index_valuation_wide_preview(
        df, INDEX_ROE_WIDE_SERIES, INDEX_ROE_WIDE_COLUMNS, start, end,
        page, page_size, date_order, key_col="index_code", value_col="roe_ttm")


def _premium_percentile_payload(db_path, series: str | None, start: str | None,
                                end: str | None, page: int, page_size: int,
                                date_order: str) -> dict:
    """权益溢价百分位派生表分页预览（一行 = 交易日 × 指标，含 6 个窗口与样本数）。"""
    series = (series or "").strip() or None
    if series and series not in RISK_PREMIUM_BY_CODE:
        raise HTTPException(status_code=400,
                            detail="series 应为 " + "/".join(s["code"] for s in RISK_PREMIUM_SERIES))
    empty = {"total": 0, "pages": 1, "page": page, "page_size": page_size,
             "columns": list(PREMIUM_PCT_COLUMNS), "windows": PREMIUM_PCT_WINDOWS,
             "series": [{"code": s["code"], "name": s["short"], "unit": s.get("unit", "%")}
                        for s in RISK_PREMIUM_SERIES],
             "rows": []}
    if not db_path:
        return empty
    df = storage.read_trade_premium_percentile(
        db_path, series_code=series, start=start, end=end)
    if df.empty:
        return empty
    df = df.copy()
    df["trade_date"] = df["trade_date"].astype(str).str[:10]
    order_map = {s["code"]: i for i, s in enumerate(RISK_PREMIUM_SERIES)}
    df["_ord"] = df["series_code"].map(order_map).fillna(99)
    df = df.sort_values(
        ["trade_date", "_ord"],
        ascending=[date_order == "asc", True],
    ).reset_index(drop=True)
    total = len(df)
    pages = max(1, (total + page_size - 1) // page_size)
    if page > pages:
        page = pages
    chunk = df.iloc[(page - 1) * page_size: page * page_size].copy()
    rows = []
    for rec in dataio._frame_to_records(chunk, page_size):
        code = str(rec.get("series_code") or "")
        meta = RISK_PREMIUM_BY_CODE.get(code, {})
        row = {
            "trade_date": rec.get("trade_date"),
            "series_code": code,
            "series_name": meta.get("short") or rec.get("series_name") or code,
            "value": _num_or_none(rec.get("value")),
            "unit": meta.get("unit", "%"),
        }
        for win in PREMIUM_PCT_WINDOWS:
            key = win["key"]
            row[f"pct_{key}"] = _num_or_none(rec.get(f"pct_{key}"))
            row[f"n_{key}"] = rec.get(f"n_{key}")
        row["computed_at"] = rec.get("computed_at")
        rows.append(row)
    return {"total": total, "pages": pages, "page": page, "page_size": page_size,
            "columns": list(PREMIUM_PCT_COLUMNS), "windows": PREMIUM_PCT_WINDOWS,
            "series": [{"code": s["code"], "name": s["short"], "unit": s.get("unit", "%")}
                       for s in RISK_PREMIUM_SERIES],
            "rows": rows}


@router.get("/api/data/premium-percentile")
def api_data_premium_percentile(series: str | None = None, start: str | None = None,
                                end: str | None = None, page: int = 1,
                                page_size: int = 25, order: str = "desc"):
    """采集数据·日交易「权益溢价百分位」页签：分页查看 20 指标 × 6 窗口百分位。"""
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    date_order = "asc" if str(order).lower() == "asc" else "desc"
    db_path = runtime._db_path(runtime._cfg())
    return _premium_percentile_payload(db_path, series, start, end,
                                       page, page_size, date_order)


@router.get("/api/data/trade")
def api_data_trade(code: str | None = None, start: str | None = None,
                   end: str | None = None, page: int = 1, page_size: int = 25,
                   order: str = "desc", variety: str | None = None,
                   series: str | None = None):
    """采集数据·日交易 Tab：分页预览交易原始表（code 选表）+ 权益溢价派生页签。

    默认金额换算为万亿、投资者数量换算为万名并保留两位小数；表头中文化，隐藏 run_id。
    两融账户表例外：按东财「融资融券账户统计」口径，金额原样以亿元展示
    （见 state.TRADE_MARGIN_COLUMNS_CN）。
    股指期货表 `index_futures` 支持 `variety` 按品种（IF/IH/IC/IM）筛选，缺省/空=全部。
    `risk_premium` 把多序列长表按日透视为权益溢价宽表（7 指标 + 3 收盘）；
    `index_pe` 把同一长表按日透视为指数 PE 宽表（12 个指数 PE，倍），供「估值」页签；
    `index_pb` 把同一长表按日透视为指数 PB 宽表（12 个指数 PB，倍），供「估值」页签；
    `index_roe` 把指数 ROE_TTM 长表按日透视为宽表（11 个指数 ROE，%），供「估值」页签；
    `fear_greed` 为恐贪指数（0~100，仅采恐贪指数本身），预览附加「情绪档位」展示派生列；
    `premium_percentile` 读派生表（与 `/api/data/premium-percentile` 同口径）。
    """
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    date_order = "asc" if str(order).lower() == "asc" else "desc"
    table = (code or "exchange").strip().lower()
    preview_tables = tuple(state.TRADE_RAW_TABLES) + ("premium_percentile", "index_pe", "index_pb")
    if table not in preview_tables:
        table = "exchange"
    db_path = runtime._db_path(runtime._cfg())
    if table == "premium_percentile":
        return _premium_percentile_payload(
            db_path, series or (variety or None), start, end, page, page_size, date_order)
    if not db_path:
        return {"total": 0, "pages": 1, "page": page, "page_size": page_size, "rows": []}
    if table == "index_pe":
        df = storage.read_trade_raw(db_path, "risk_premium")
        return _index_pe_wide_preview(df, start, end, page, page_size, date_order)
    if table == "index_pb":
        df = storage.read_trade_raw(db_path, "risk_premium")
        return _index_pb_wide_preview(df, start, end, page, page_size, date_order)
    if table == "index_roe":
        df = storage.read_trade_raw(db_path, "index_roe")
        return _index_roe_wide_preview(df, start, end, page, page_size, date_order)
    df = storage.read_trade_raw(db_path, table)
    if table == "risk_premium":
        return _risk_premium_wide_preview(df, start, end, page, page_size, date_order)
    if table == "index_futures" and str(variety or "").strip():
        # 品种下拉筛选：只对股指期货表生效；缺省/空值=全部，大小写不敏感
        wanted = str(variety).strip().upper()
        if "variety" in df.columns:
            df = df[df["variety"].astype(str).str.strip().str.upper() == wanted]
    if df.empty:
        return {"total": 0, "pages": 1, "page": page, "page_size": page_size, "rows": []}
    if start:
        df = df[df["trade_date"] >= str(start)[:10]]
    if end:
        df = df[df["trade_date"] <= str(end)[:10]]
    df = df.sort_values("trade_date", ascending=(date_order == "asc")).reset_index(drop=True)
    total = len(df)
    pages = max(1, (total + page_size - 1) // page_size)
    if page > pages:
        page = pages
    chunk = df.iloc[(page - 1) * page_size: page * page_size]
    # 两融账户表按东财口径：金额直接给亿元原值（库内本就是亿元），列顺序也按
    # 「融资融券账户统计」页面排一遍，12 个指标列连续、溯源列垫底；
    # 其余表沿用「金额换算万亿、投资者换算万名」的既有展示规则。
    is_margin = table == "margin"
    rows = []
    for record in dataio._frame_to_records(chunk, page_size):
        vals = {k: v for k, v in record.items() if k != "run_id"}  # 内部采集批次号不对外
        if is_margin:
            for k, v in vals.items():
                if not isinstance(v, (int, float)):
                    continue
                if k in state.TRADE_RAW_COUNT_DIVISOR:
                    v = v / state.TRADE_RAW_COUNT_DIVISOR[k]   # 人 → 万名
                if k in state.TRADE_MARGIN_ROUND2:
                    v = round(v, 2)
                vals[k] = v
            cols = list(state.TRADE_MARGIN_COLUMNS_CN) + [
                k for k in vals if k not in state.TRADE_MARGIN_COLUMNS_CN]
            item = {state.TRADE_MARGIN_COLUMNS_CN.get(k) or state.TRADE_RAW_COLUMNS_CN.get(k, k): vals[k]
                    for k in cols if k in vals}
        else:
            item = {}
            for k, v in vals.items():
                if k in state.TRADE_RAW_AMOUNT_DIVISOR and isinstance(v, (int, float)):
                    # 金额统一换算为万亿并保留两位小数；非金额字段原样
                    v = round(v / state.TRADE_RAW_AMOUNT_DIVISOR[k], 2)
                if k in state.TRADE_RAW_COUNT_DIVISOR and isinstance(v, (int, float)):
                    # 投资者数量按「人 → 万名」换算，仅影响预览展示
                    v = round(v / state.TRADE_RAW_COUNT_DIVISOR[k], 2)
                if (k in ("ma5_above_cnt", "ma20_above_cnt", "ma60_above_cnt",
                          "active_stock_cnt", "constituent_stock_cnt")
                        and isinstance(v, (int, float)) and not pd.isna(v)):
                    # 均线统计自算股票数量：库内与空值混排时会被读成 float，预览按整数展示
                    v = int(v)
                item[state.TRADE_RAW_COLUMNS_CN.get(k, k)] = v
            if table == "fear_greed":
                # 情绪档位为展示派生（不落库）：按官方五档阈值由恐贪指数映射，
                # 紧跟「恐贪指数」列展示，其余列顺序不变。
                ordered: dict = {}
                for k, v in item.items():
                    ordered[k] = v
                    if k == "恐贪指数":
                        mood = fear_greed_mood(v)
                        ordered["情绪档位"] = mood["label"] if mood else "—"
                item = ordered
        rows.append(item)
    return {
        "total": total, "pages": pages, "page": page, "page_size": page_size,
        "rows": rows,
    }

TRADE_MARKET_CAP_COLUMNS = ("交易日期", "沪市总市值(万亿)", "深市总市值(万亿)", "A股总市值(万亿)")


@router.get("/api/data/mktcap")
def api_data_mktcap(start: str | None = None, end: str | None = None,
                    page: int = 1, page_size: int = 25, order: str = "desc"):
    """数据处理·交易计算页「A股总市值（沪深）」按日期明细列表。

    数据来自交易计算由交易所概况生成的 trade_a_share_mc_raw 表；
    原始存储：沪市总市值(亿元)/深市总市值(元)/A股总市值(亿元)，此处统一换算万亿元并保留 2 位小数。
    """
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    date_order = "asc" if str(order).lower() == "asc" else "desc"
    db_path = runtime._db_path(runtime._cfg())
    if not db_path:
        return {"total": 0, "pages": 1, "page": page, "page_size": page_size,
                "columns": list(TRADE_MARKET_CAP_COLUMNS), "rows": []}
    df = storage.read_trade_raw(db_path, "a_share_mc")
    if not df.empty:
        df = df.copy()
        df["trade_date"] = df["trade_date"].astype(str).str[:10]
        if start:
            df = df[df["trade_date"] >= str(start)[:10]]
        if end:
            df = df[df["trade_date"] <= str(end)[:10]]
        df = df.sort_values("trade_date", ascending=(date_order == "asc")).reset_index(drop=True)
    total = len(df)
    pages = max(1, (total + page_size - 1) // page_size)
    page = min(page, pages)
    chunk = df.iloc[(page - 1) * page_size: page * page_size] if not df.empty else df
    rows = []
    for rec in dataio._frame_to_records(chunk, page_size):
        sse = rec.get("sse_total_mv")
        szse = rec.get("szse_total_mv")
        mc = rec.get("a_share_mc")
        if mc is None and sse is not None and szse is not None:
            mc = float(sse) + float(szse) / 1e8
        rows.append({
            "交易日期": rec.get("trade_date") or "",
            "沪市总市值(万亿)": None if sse is None else round(float(sse) / 1e4, 2),
            "深市总市值(万亿)": None if szse is None else round(float(szse) / 1e12, 2),
            "A股总市值(万亿)": None if mc is None else round(float(mc) / 1e4, 2),
        })
    return {"total": total, "pages": pages, "page": page, "page_size": page_size,
            "columns": list(TRADE_MARKET_CAP_COLUMNS), "rows": rows}


@router.get("/api/data/financing")
def api_data_financing(table: str = "market_total", start_year: str | None = None,
                       end_year: str | None = None, page: int = 1,
                       page_size: int = 25):
    """采集数据·融资回报 Tab：00_数据导入模板 透视出的 5 张表分页预览。

    页签固定顺序：市场总量 / 定增明细 / 分红明细 / 回购及用途 / 减持明细；
    年份倒序（最新在前），默认每页 25 行；``start_year`` / ``end_year`` 按年份原文筛选。
    """
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    table_id = table if table in financing_calc.TABLE_BY_ID else "market_total"
    db_path = runtime._db_path(runtime._cfg())
    if not db_path:
        spec = financing_calc.TABLE_BY_ID[table_id]
        return {
            "table": table_id, "tables": financing_calc.table_metas(),
            "title": spec["title"], "columns": financing_calc.public_columns(table_id),
            "rows": [], "total": 0, "pages": 1, "page": page, "page_size": page_size,
            "years": [], "start_year": "", "end_year": "",
        }
    records = storage.read_financing_records(db_path)
    built = financing_calc.build_financing_tables(records)
    years_asc: list[str] = built["years"]
    active = next(t for t in built["tables"] if t["id"] == table_id)
    start = ""
    end = ""
    try:
        if start_year and str(start_year).strip():
            start = financing_calc.validate_year_label(start_year)
        if end_year and str(end_year).strip():
            end = financing_calc.validate_year_label(end_year)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not start and years_asc:
        start = years_asc[0]
    if not end and years_asc:
        end = years_asc[-1]
    if start and end and financing_calc.year_sort_key(start) > financing_calc.year_sort_key(end):
        raise HTTPException(status_code=400, detail="起始年份不能晚于结束年份")
    rows = active["rows"]
    if start:
        lo = financing_calc.year_sort_key(start)
        rows = [r for r in rows if financing_calc.year_sort_key(str(r["year"])) >= lo]
    if end:
        hi = financing_calc.year_sort_key(end)
        rows = [r for r in rows if financing_calc.year_sort_key(str(r["year"])) <= hi]
    total = len(rows)
    pages = max(1, (total + page_size - 1) // page_size)
    if page > pages:
        page = pages
    chunk = rows[(page - 1) * page_size: page * page_size]
    return {
        "table": table_id, "tables": financing_calc.table_metas(),
        "title": active["title"], "columns": active["columns"], "rows": chunk,
        "total": total, "pages": pages, "page": page, "page_size": page_size,
        "years": years_asc, "start_year": start, "end_year": end,
    }


def _financing_table(value: object) -> str:
    table_id = str(value or "").strip()
    if table_id not in financing_calc.TABLE_BY_ID:
        raise ValueError("未知的表格")
    return table_id


@router.post("/api/data/financing/rows")
def api_financing_add_row(payload: dict):
    """融资回报：新增一个年度行（写入该表填写的指标，跨表共享同一份明细）。"""
    db_path = runtime._db_path(runtime._cfg())
    if not db_path:
        raise HTTPException(status_code=400, detail="当前为文件模式，融资回报维护需要启用 SQLite 存储")
    try:
        table_id = _financing_table(payload.get("table"))
        year_label = financing_calc.validate_year_label(payload.get("year"))
        entries = financing_calc.validate_row_values(
            table_id, payload.get("values"), require_any=True)
        year, preliminary = financing_calc.parse_year_label(year_label)
        result = storage.add_financing_year(
            db_path, year_label, year, preliminary, entries)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    runtime._invalidate_dash_cache()  # 融资回报看板读取同一张明细表
    return {"ok": True, "table": table_id, "year": year_label, **result}


@router.put("/api/data/financing/rows")
def api_financing_update_row(payload: dict):
    """融资回报：编辑某年度行的指标（同指标跨表同步；空值置空）。"""
    db_path = runtime._db_path(runtime._cfg())
    if not db_path:
        raise HTTPException(status_code=400, detail="当前为文件模式，融资回报维护需要启用 SQLite 存储")
    try:
        table_id = _financing_table(payload.get("table"))
        year_label = financing_calc.validate_year_label(payload.get("year"))
        entries = financing_calc.validate_row_values(
            table_id, payload.get("values"), require_any=False)
        year, preliminary = financing_calc.parse_year_label(year_label)
        result = storage.update_financing_year(
            db_path, year_label, year, preliminary, entries)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    runtime._invalidate_dash_cache()  # 融资回报看板读取同一张明细表
    return {"ok": True, "table": table_id, "year": year_label, **result}


@router.delete("/api/data/financing/rows")
def api_financing_delete_row(payload: dict):
    """融资回报：删除某年度在当前表的数据。

    明细表（定增 / 分红 / 回购及用途 / 减持）只删本表展示的指标，其它表数据不受影响；
    市场总量为全部指标汇总主表，删除即移除该年度全部指标（整年，5 张表同步消失）。
    """
    db_path = runtime._db_path(runtime._cfg())
    if not db_path:
        raise HTTPException(status_code=400, detail="当前为文件模式，融资回报维护需要启用 SQLite 存储")
    try:
        table_id = _financing_table(payload.get("table"))
        year_label = financing_calc.validate_year_label(payload.get("year"))
        targets = financing_calc.table_delete_targets(table_id)
        if targets is None:
            result = {"deleted": storage.delete_financing_year(db_path, year_label),
                      "remaining": 0}
        else:
            result = storage.delete_financing_year_entries(db_path, year_label, list(targets))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    runtime._invalidate_dash_cache()  # 融资回报看板读取同一张明细表
    return {"ok": True, "table": table_id, "year": year_label, **result}


def _prev_month() -> str:
    """服务器当前月的上一个月（YYYY-MM）。"""
    now = datetime.now()
    idx = now.year * 12 + now.month - 2  # 0 基月份序号再减 1
    return f"{idx // 12:04d}-{idx % 12 + 1:02d}"


def _default_derived_month(months: list[str]) -> str:
    """数据处理·宏观指标导航默认上一个月。

    上月无派生数据时回退到不晚于上月的最近有数据月份；仍无则取最新有数据月份，
    避免页面空白。显式传入 month 时不走该逻辑。
    """
    prev = _prev_month()
    if not months:
        return prev
    if prev in months:
        return prev
    older = [m for m in months if m <= prev]
    return max(older) if older else months[0]


def _us_macro_cards(db: str | Path, month: str) -> list[dict]:
    """当月美国宏观观测（东财口径），拼成与派生卡片同构的行供数据处理页展示。"""
    if not month:
        return []
    from ..collectors.macro import catalog as macro_catalog
    from ..collectors.macro_usa_em import US_EM_CODES

    _, df = storage.read_macro(db, start=month, end=month, limit=None)
    if df.empty:
        return []
    meta = {it["code"]: it for it in macro_catalog() if it["code"] in US_EM_CODES}
    cards: list[dict] = []
    for r in df.to_dict("records"):
        code = str(r.get("指标代码") or "").strip()
        if code not in US_EM_CODES:
            continue
        m = meta.get(code, {})
        gran = str(m.get("granularity") or "月度")
        unit = str(m.get("unit") or r.get("单位") or "")
        cards.append({
            "code": code,
            "name": str(m.get("name") or r.get("指标名称") or code),
            "date": str(r.get("日期") or month),
            "value": r.get("数值"),
            "unit": unit,
            "formula": f"东财 RPT_ECONOMICVALUE_USA 直接发布值（{gran}）",
            "grp": "美国宏观观测",
            "source": str(r.get("数据源") or m.get("source") or ""),
        })
    return cards


@router.get("/api/derived")
def api_derived(month: str | None = None):
    """数据处理模块：返回指定月份的宏观指标与可选月份列表。

    month 省略时默认取上一个月（含派生数据回退逻辑）；`us_rows` 为同月美国宏观观测，
    仅用于「宏观指标卡片」展示，不参与派生指标导出/重算。
    """
    db = dataio._require_db(runtime._cfg())
    months = storage.derived_months(db)
    target = month or _default_derived_month(months)
    rows = storage.read_derived(db, target) if target else pd.DataFrame()
    # 日频派生指标（如巴菲特指标/中美实际利率）在月内有多行：卡片视图取当月最新一日
    if not rows.empty:
        rows = rows.drop_duplicates(subset=["code"], keep="first").reset_index(drop=True)
    us_rows = _us_macro_cards(db, target)
    return {
        "month": target,
        "months": months,
        "rows": rows.to_dict("records"),
        "count": len(rows),
        "us_rows": us_rows,
        "us_count": len(us_rows),
    }

@router.post("/api/derived/recompute")
def api_derived_recompute(payload: dict | None = None):
    """手动兜底重算；主触发方式为定时调度，见 Scheduler/_do_collect。

    可选 body：{month: 'YYYY-MM', code: '指标代码'}。
    两者均省略时全量重算；指定其一/两者则仅重算目标子集（幂等覆盖，不误删其他数据）。
    """
    payload = payload or {}
    month = payload.get("month") or None
    code = payload.get("code") or None
    if month:
        try:
            datetime.strptime(str(month)[:7], "%Y-%m")
        except ValueError:
            raise HTTPException(status_code=400, detail="month 格式应为 YYYY-MM")
        month = str(month)[:7]
    if code:
        from market_data.processors.derived import INDICATORS
        code = str(code).strip()
        if code not in INDICATORS:
            raise HTTPException(status_code=400, detail=f"未知指标代码：{code}")
    trigger = "看板手动"
    scope = []
    if month:
        scope.append(month)
    if code:
        scope.append(code)
    if scope:
        trigger += "（" + "/".join(scope) + "）"

    # 全量重算可能跑很久，异步模式交给任务中心排队执行，避免 HTTP 超时
    if payload.get("async"):
        task_id = tasks._submit(
            "derived_recompute",
            lambda: tasks._recompute_derived(runtime._cfg(), trigger=trigger, month=month, code=code),
            name=f"宏观指标重算（{'/'.join(scope) if scope else '全部'}）",
            params={"month": month, "code": code},
            trigger="api",
        )
        return {"ok": True, "task_id": task_id, "async": True,
                "month": month, "code": code}

    n = tasks._recompute_derived(runtime._cfg(), trigger=trigger, month=month, code=code)
    runtime._invalidate_dash_cache()  # 宏观指标变化直接影响宏观图，看板缓存失效
    return {"ok": True, "rows": n, "month": month, "code": code}

@router.get("/api/derived/export")
def api_derived_export(month: str | None = None):
    db = dataio._require_db(runtime._cfg())
    target = month or _default_derived_month(storage.derived_months(db))
    df = storage.read_derived(db, target) if target else pd.DataFrame()
    if df.empty:
        text = "code,name,date,value,unit,formula,grp,source,computed_at\n"
    else:
        text = df.to_csv(index=False)
    return Response(
        content=text.encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="derived_{(target or "all").replace("-", "")}.csv"'},
    )

@router.get("/api/trade/raw")
def api_trade_raw(table: str = "exchange", start: str | None = None,
                  end: str | None = None, limit: int = 200):
    """采集系统·日交易预览 Tab：预览 9 张交易原始表的落库数据（含原始单位）。"""
    cfg = runtime._cfg()
    db = dataio._require_db(cfg)
    if table not in state.TRADE_RAW_TABLES:
        raise HTTPException(status_code=400,
                            detail="table 应为 " + "/".join(state.TRADE_RAW_TABLES))
    df = storage.read_trade_raw(db, table, start, end)
    total = len(df)
    return {"table": table, "total": total,
            "rows": dataio._frame_to_records(df.head(limit), limit=limit)}

@router.get("/api/trade/latest")
def api_trade_latest():
    """数据处理·交易 Tab：11 指标最新值 + 原始数据覆盖概况 + 指标定义。"""
    cfg = runtime._cfg()
    db = dataio._require_db(cfg)
    return trade_calc.latest_snapshot(db)

@router.get("/api/trade/data")
def api_trade_data(start: str | None = None, end: str | None = None,
                   page: int = 1, page_size: int = 200, all: bool = False):
    """交易计算宽表数据（供看板与导出），按交易日升序、分页返回。

    宽表单日约数百行，全量可达 5000+ 行 / 3MB：默认按页返回，避免一次拉全表。
    ``all=1`` 仅供导出/批处理显式取全量（上限 20000 行兜底）。
    """
    cfg = runtime._cfg()
    db = dataio._require_db(cfg)
    df = storage.read_trade(db, start, end)
    total = len(df)
    if all:
        rows = dataio._frame_to_records(df, limit=20000)
        return {"total": total, "page": 1, "page_size": total or 0,
                "pages": 1, "all": True, "rows": rows}
    page_size = max(1, min(int(page_size or 200), 1000))
    pages = max(1, (total + page_size - 1) // page_size)
    page = max(1, min(int(page or 1), pages))
    begin = (page - 1) * page_size
    window = df.iloc[begin:begin + page_size]
    return {"total": total, "page": page, "page_size": page_size,
            "pages": pages, "rows": dataio._frame_to_records(window, limit=page_size)}

@router.post("/api/trade/recompute")
def api_trade_recompute(payload: dict | None = None):
    """手动触发交易指标重算；body 可选 {trade_date:'YYYY-MM-DD', full:bool}。"""
    payload = payload or {}
    trade_date = (payload.get("trade_date") or "").strip() or None
    full = bool(payload.get("full", False))
    if trade_date:
        try:
            datetime.strptime(trade_date[:10], "%Y-%m-%d")
        except ValueError:
            raise HTTPException(status_code=400, detail="trade_date 格式应为 YYYY-MM-DD")
    if payload.get("async"):
        task_id = tasks._submit(
            "trade_recompute",
            lambda: tasks._recompute_trade(runtime._cfg(), trigger="看板手动",
                                     trade_date=trade_date, full=full),
            name=f"交易指标重算（{trade_date or ('全量' if full else '缺失日')}）",
            params={"trade_date": trade_date, "full": full},
            trigger="api",
        )
        return {"ok": True, "task_id": task_id, "async": True,
                "trade_date": trade_date, "full": full}

    n = tasks._recompute_trade(runtime._cfg(), trigger="看板手动", trade_date=trade_date, full=full)
    return {"ok": True, "rows": n, "trade_date": trade_date, "full": full}

@router.post("/api/collect/trade")
def api_collect_trade(payload: dict | None = None):
    """精确采集交易原始数据（Web 后台任务）。

    body 可选 {sources:[], series_codes:[], start, end}；series_codes 仅适用于
    「权益溢价与指数估值」（risk_premium）来源（35 项指标任意子集，省略/为空=全部采集序列）；
    未知来源（含仅用于预览展示的 index_pe / index_pb）直接 400，不回退为全部来源。
    """
    payload = payload or {}
    try:
        sources, series_codes = tasks.normalize_trade_collect_request(
            payload.get("sources"), payload.get("series_codes"))
        tasks.validate_trade_collect_window(
            sources, (payload.get("start") or "").strip() or None,
            (payload.get("end") or "").strip() or None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    start = (payload.get("start") or "").strip() or None
    end = (payload.get("end") or "").strip() or None
    job_id = tasks._submit(
        "collect_trade",
        lambda: tasks._do_collect_trade(sources, start, end, series_codes=series_codes),
        name=tasks.trade_job_name(sources, series_codes),
        params={"sources": sources or [], "start": start, "end": end,
                "series_codes": series_codes or []})
    return {"job_id": job_id}
