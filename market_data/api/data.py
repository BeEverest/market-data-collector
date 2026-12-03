"""采集数据查询与派生 / 交易计算接口。

由根目录 web_app.py 的对应部分演进而来。路由通过 ``router`` 挂到主应用；
``web_app`` 门面保留同名符号，测试与外部引用不受影响。
"""
from __future__ import annotations

import itertools
import json
import logging
import mimetypes
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

# 业务层依赖（单向，不反向引用上层）
import storage
import dash_cache
import security as security_lib
from auth import *  # noqa: F401,F403  账号库：会话解析等
import auth
from task_center import (
    CATEGORY_COLLECT, CATEGORY_PROCESS, TaskCancelled, TaskCenter, TaskSpec,
)
from ..processors import trade as trade_calc
from exporter import export_etf, export_full, export_index, export_macro, export_monitor
from monitor import Monitor, format_failure_detail
from ..collectors.macro import catalog as macro_catalog
from ..collectors.etf import get_fund_name_map
from ..collectors.index import catalog as index_catalog
from ..collectors.trade_calendar import last_completed_trade_day, last_completed_trade_day_n
from ..processors.derived import compute_derived
from ..processors.dashboard import (
    BOND_TERMS, DEFAULT_BOND_TERMS, ETF_DAILY_DIM_TAGS,
    build_bond_charts, build_etf_charts, build_etf_daily_detail,
    build_fund_charts, build_macro_charts, build_overview_flow_windows,
    build_trade_charts, build_us_macro_charts, build_valuation_charts,
)
from ..processors.overview import build_overview_summary
from ..processors.etf_change import compute_etf_changes

router = APIRouter()

from .state import (  # noqa: F401
    TRADE_RAW_AMOUNT_DIVISOR, TRADE_RAW_COLUMNS_CN, TRADE_RAW_COUNT_DIVISOR, TRADE_RAW_TABLES, app
)
from .runtime import (  # noqa: F401
    _attach_etf_tags, _cfg, _db_path, _fill_etf_display_names, _invalidate_dash_cache
)
from .tasks import (  # noqa: F401
    _do_collect_trade, _recompute_derived, _recompute_trade, _submit
)
from .dataio import (  # noqa: F401
    _frame_to_records, _paged, _read_csv, _require_db
)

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
    db_path = _db_path(_cfg())
    if db_path:
        total, df = storage.read_macro(db_path, code, start, end, limit=page_size,
                                       offset=0, date_order=date_order)
        pages = max(1, (total + page_size - 1) // page_size)
        if page > pages:
            page = pages
        _, df = storage.read_macro(
            db_path, code, start, end, limit=page_size,
            offset=(page - 1) * page_size, date_order=date_order)
        return {
            "total": total, "pages": pages, "page": page, "page_size": page_size,
            "rows": _frame_to_records(df, page_size),
        }
    df = _read_csv("macro")
    if code and not df.empty:
        df = df[df["指标代码"] == code]
    if start and not df.empty:
        df = df[df["日期"] >= start]
    if end and not df.empty:
        df = df[df["日期"] <= end]
    if not df.empty and "日期" in df.columns:
        df = df.sort_values("日期", ascending=(date_order == "asc"))
    return _paged(df, page, page_size)

@router.get("/api/data/etf")
def api_data_etf(code: str | None = None, start: str | None = None,
                 end: str | None = None, page: int = 1, page_size: int = 25,
                 order: str = "desc"):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    date_order = "asc" if str(order).lower() == "asc" else "desc"
    db_path = _db_path(_cfg())
    if db_path:
        total, _ = storage.read_etf_with_changes(db_path, code, start, end, limit=1)
        pages = max(1, (total + page_size - 1) // page_size)
        if page > pages:
            page = pages
        _, df = storage.read_etf_with_changes(
            db_path, code, start, end, limit=page_size,
            offset=(page - 1) * page_size, date_order=date_order)
        df = _attach_etf_tags(df)
        df = _fill_etf_display_names(df)
        return {
            "total": total, "pages": pages, "page": page, "page_size": page_size,
            "rows": _frame_to_records(df, page_size),
        }
    df = compute_etf_changes(_read_csv("etf"))
    if code and not df.empty:
        df = df[df["基金代码"] == code]
    if start and not df.empty:
        df = df[df["交易日期"] >= start]
    if end and not df.empty:
        df = df[df["交易日期"] <= end]
    if not df.empty and "交易日期" in df.columns:
        df = df.sort_values("交易日期", ascending=(date_order == "asc"))
    return _paged(_fill_etf_display_names(_attach_etf_tags(df)), page, page_size)

@router.get("/api/data/index")
def api_data_index(code: str | None = None, start: str | None = None,
                   end: str | None = None, page: int = 1, page_size: int = 25,
                   order: str = "desc"):
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    date_order = "asc" if str(order).lower() == "asc" else "desc"
    db_path = _db_path(_cfg())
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
            "rows": _frame_to_records(df, page_size),
        }
    df = _read_csv("index")
    if code and not df.empty:
        df = df[df["指数代码"] == code]
    if start and not df.empty:
        df = df[df["交易日期"] >= start]
    if end and not df.empty:
        df = df[df["交易日期"] <= end]
    if not df.empty and "交易日期" in df.columns:
        df = df.sort_values("交易日期", ascending=(date_order == "asc"))
    return _paged(df, page, page_size)

@router.get("/api/data/trade")
def api_data_trade(code: str | None = None, start: str | None = None,
                   end: str | None = None, page: int = 1, page_size: int = 25,
                   order: str = "desc"):
    """采集数据·日交易 Tab：分页预览 6 张交易原始表（code 选表）。

    金额字段统一换算为万亿、保留两位小数；其它字段原样。表头中文化，隐藏 run_id。
    """
    page = max(1, page)
    page_size = min(max(1, page_size), 100)
    date_order = "asc" if str(order).lower() == "asc" else "desc"
    table = (code or "exchange").strip().lower()
    if table not in TRADE_RAW_TABLES:
        table = "exchange"
    db_path = _db_path(_cfg())
    if not db_path:
        return {"total": 0, "pages": 1, "page": page, "page_size": page_size, "rows": []}
    df = storage.read_trade_raw(db_path, table)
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
    rows = []
    for record in _frame_to_records(chunk, page_size):
        item = {}
        for k, v in record.items():
            if k == "run_id":  # 内部采集批次号，不对预览暴露
                continue
            if k in TRADE_RAW_AMOUNT_DIVISOR and isinstance(v, (int, float)):
                # 金额统一换算为万亿并保留两位小数；非金额字段原样
                v = round(v / TRADE_RAW_AMOUNT_DIVISOR[k], 2)
            if k in TRADE_RAW_COUNT_DIVISOR and isinstance(v, (int, float)):
                # 投资者数量按「人 → 万名」换算，仅影响预览展示
                v = round(v / TRADE_RAW_COUNT_DIVISOR[k], 2)
            item[TRADE_RAW_COLUMNS_CN.get(k, k)] = v
        rows.append(item)
    return {
        "total": total, "pages": pages, "page": page, "page_size": page_size,
        "rows": rows,
    }

@router.get("/api/derived")
def api_derived(month: str | None = None):
    """数据处理模块：返回指定月份的宏观指标与可选月份列表。"""
    db = _require_db(_cfg())
    months = storage.derived_months(db)
    target = month or (months[0] if months else "")
    if not target:
        _, macro_df = storage.read_macro(db, limit=None)
        if not macro_df.empty:
            target = str(macro_df["日期"].max())[:7]
    rows = storage.read_derived(db, target) if target else pd.DataFrame()
    return {
        "month": target,
        "months": months,
        "rows": rows.to_dict("records"),
        "count": len(rows),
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
        from processors.derived import INDICATORS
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
        task_id = _submit(
            "derived_recompute",
            lambda: _recompute_derived(_cfg(), trigger=trigger, month=month, code=code),
            name=f"宏观指标重算（{'/'.join(scope) if scope else '全部'}）",
            params={"month": month, "code": code},
            trigger="api",
        )
        return {"ok": True, "task_id": task_id, "async": True,
                "month": month, "code": code}

    n = _recompute_derived(_cfg(), trigger=trigger, month=month, code=code)
    _invalidate_dash_cache()  # 宏观指标变化直接影响宏观图，看板缓存失效
    return {"ok": True, "rows": n, "month": month, "code": code}

@router.get("/api/derived/export")
def api_derived_export(month: str | None = None):
    db = _require_db(_cfg())
    target = month or (storage.derived_months(db) or [""])[0]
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
    """采集系统·日交易预览 Tab：预览 7 张交易原始表的落库数据（含原始单位）。"""
    cfg = _cfg()
    db = _require_db(cfg)
    if table not in TRADE_RAW_TABLES:
        raise HTTPException(status_code=400,
                            detail="table 应为 " + "/".join(TRADE_RAW_TABLES))
    df = storage.read_trade_raw(db, table, start, end)
    total = len(df)
    return {"table": table, "total": total,
            "rows": _frame_to_records(df.head(limit), limit=limit)}

@router.get("/api/trade/latest")
def api_trade_latest():
    """数据处理·交易 Tab：11 指标最新值 + 原始数据覆盖概况 + 指标定义。"""
    cfg = _cfg()
    db = _require_db(cfg)
    return trade_calc.latest_snapshot(db)

@router.get("/api/trade/data")
def api_trade_data(start: str | None = None, end: str | None = None):
    """交易计算宽表数据（供看板与导出），按交易日升序。"""
    cfg = _cfg()
    db = _require_db(cfg)
    df = storage.read_trade(db, start, end)
    return {"total": len(df), "rows": _frame_to_records(df)}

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
        task_id = _submit(
            "trade_recompute",
            lambda: _recompute_trade(_cfg(), trigger="看板手动",
                                     trade_date=trade_date, full=full),
            name=f"交易指标重算（{trade_date or ('全量' if full else '缺失日')}）",
            params={"trade_date": trade_date, "full": full},
            trigger="api",
        )
        return {"ok": True, "task_id": task_id, "async": True,
                "trade_date": trade_date, "full": full}

    n = _recompute_trade(_cfg(), trigger="看板手动", trade_date=trade_date, full=full)
    return {"ok": True, "rows": n, "trade_date": trade_date, "full": full}

@router.post("/api/collect/trade")
def api_collect_trade(payload: dict | None = None):
    """精确采集交易原始数据（Web 后台任务）。body 可选 {sources:[], start, end}。"""
    payload = payload or {}
    sources = payload.get("sources") or None
    if isinstance(sources, str):
        sources = [s.strip() for s in sources.split(",") if s.strip()]
    if sources:
        sources = [s for s in sources if s in TRADE_RAW_TABLES]
    start = (payload.get("start") or "").strip() or None
    end = (payload.get("end") or "").strip() or None
    job_id = _submit("collect_trade", lambda: _do_collect_trade(sources, start, end),
                     name="交易数据采集", params={"sources": sources or [], "start": start, "end": end})
    return {"job_id": job_id}
