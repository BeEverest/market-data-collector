"""运维监控接口：报告、接口耗时、失败任务、监控数据清理。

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
    _MONITOR_SECTIONS, app, logger, MAIN_BASE
)
from .runtime import (  # noqa: F401
    _cfg, _db_path, _history_path
)
from .dataio import (  # noqa: F401
    _frame_to_records, _paged
)

@router.get("/api/monitor/report")
def api_monitor_report(section: str | None = None):
    """监控报表：section 为空时返回全部分片；传 overview/failures/... 时只算所需分片。"""
    only = None
    if section:
        wanted = {s.strip() for s in section.split(",") if s.strip()}
        only = {_MONITOR_SECTIONS.get(s, s) for s in wanted}
    cfg = _cfg()
    db_path = _db_path(cfg)
    monitor = Monitor(MAIN_BASE, history_path=_history_path(cfg), db_path=db_path)
    stats_df = (storage.read_collection_stats(db_path)
                if db_path and (only is None or "采集量统计" in only) else pd.DataFrame())
    report = monitor.build_report(stats_df=stats_df, sections=only)
    return {sheet: _frame_to_records(df) for sheet, df in report.items()}

@router.get("/api/monitor/api-timing")
def api_monitor_api_timing(start: str | None = None, end: str | None = None,
                           cache_status: str | None = None, keyword: str | None = None,
                           page: int = 1, page_size: int = 25):
    """看板接口耗时监控：汇总统计 + 明细分页，与采集监控分开。

    start/end 为 YYYY-MM-DD 闭区间；cache_status 取 memory/ads/miss/error/direct。
    """
    db = _db_path(_cfg())
    if not db:
        return {"summary": {}, "rows": [], "total": 0, "pages": 1,
                "page": 1, "page_size": page_size, "hint": "未启用 SQLite 存储"}
    summary = storage.api_timing_stats(db, start=start, end=end)
    df = storage.read_api_timing(db, start=start, end=end,
                                 cache_status=cache_status, keyword=keyword, limit=20000)
    paged = _paged(df, page, page_size)
    return {"summary": summary, **paged}

@router.delete("/api/monitor/api-timing")
def api_delete_monitor_api_timing(payload: dict):
    """批量删除勾选的耗时记录；biz_key 来自明细行，只删监控表不动采集数据。"""
    raw = payload.get("biz_keys") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="biz_keys 必须是字符串数组")
    keys = [str(k).strip() for k in raw if str(k or "").strip()]
    if not keys:
        raise HTTPException(status_code=400, detail="请至少选择一条记录")
    if len(keys) > 5000:
        raise HTTPException(status_code=400, detail="单次最多删除 5000 条记录")
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=400, detail="未启用 SQLite 存储")
    return {"deleted": storage.delete_api_timing(db, keys), "requested": len(keys)}

@router.get("/api/monitor/failed")
def api_monitor_failed():
    cfg = _cfg()
    monitor = Monitor(MAIN_BASE, history_path=_history_path(cfg), db_path=_db_path(cfg))
    return {"tasks": monitor.failed_tasks()}

@router.post("/api/monitor/clean/preview")
def api_monitor_clean_preview(payload: dict | None = None):
    """预览按口径将删除的接口监控记录数（只读）。"""
    payload = payload or {}
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=400, detail="未配置 SQLite 主存储，无法清理")
    return storage.preview_monitor_clean(
        db,
        start=(str(payload.get("start") or "").strip() or None),
        end=(str(payload.get("end") or "").strip() or None),
        status=(str(payload.get("status") or "").strip() or None),
        run_type=(str(payload.get("run_type") or "").strip() or None),
        category=(str(payload.get("category") or "").strip() or None),
        keyword=(str(payload.get("keyword") or "").strip() or None),
    )

@router.post("/api/monitor/clean")
def api_monitor_clean(payload: dict | None = None):
    """执行接口监控清理：必须 confirm=true；仅删 interface_run。"""
    payload = payload or {}
    if payload.get("confirm") is not True:
        raise HTTPException(status_code=400, detail="缺少 confirm=true，拒绝清理")
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=400, detail="未配置 SQLite 主存储，无法清理")
    result = storage.clean_monitor_data(
        db,
        start=(str(payload.get("start") or "").strip() or None),
        end=(str(payload.get("end") or "").strip() or None),
        status=(str(payload.get("status") or "").strip() or None),
        run_type=(str(payload.get("run_type") or "").strip() or None),
        category=(str(payload.get("category") or "").strip() or None),
        keyword=(str(payload.get("keyword") or "").strip() or None),
    )
    logger.warning("Web 触发接口监控清理：%s", result)
    return result
