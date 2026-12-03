"""总览与数仓接口。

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
    app, logger
)
from .runtime import (  # noqa: F401
    TASK_CENTER, _cfg, _db_path, _invalidate_dash_cache
)
from .dataio import (  # noqa: F401
    _require_db
)



# 总览窗口净流入卡片专用聚合缓存：一次读全量 ETF，只回两个窗口的汇总。
_OVERVIEW_FLOW_CACHE: dict = {"key": None, "data": None}

_OVERVIEW_FLOW_LOCK = threading.Lock()

@router.get("/api/overview/summary")
def api_overview_summary(days: int = 14):
    """总览一屏数据：资产细分、当日采集完成度、每日采集情况、最近任务运行。"""
    cfg = _cfg()
    db_path = _db_path(cfg)
    recent = TASK_CENTER.list(limit=8) if db_path else []
    return build_overview_summary(db_path, cfg, days=days, recent_tasks=recent)

def _overview_flow_payload(db) -> dict:
    """按数据版本缓存总览卡片数据，避免每次切页都重算三份全量逐日明细。"""
    cfg = _cfg()
    etf_cfg = storage.get_etf_config(db, cfg.get("etf", {}))
    tags = etf_cfg.get("tags", {}) or {}
    key = (
        storage.data_version(db),
        storage.etf_data_version(db),
        json.dumps(tags, sort_keys=True, ensure_ascii=False, default=str),
    )
    with _OVERVIEW_FLOW_LOCK:
        cached = _OVERVIEW_FLOW_CACHE
        if cached["key"] == key and cached["data"] is not None:
            return cached["data"]
        _, etf_df = storage.read_etf_with_changes(db, limit=None, window_months=0)
        dims = build_overview_flow_windows(etf_df, tags)
        payload = {
            "dims": dims,
            "latest": next((v.get("latest") for v in dims.values() if v.get("latest")), ""),
        }
        _OVERVIEW_FLOW_CACHE.update({"key": key, "data": payload})
        return payload

@router.get("/api/overview/flow-windows")
def api_overview_flow_windows():
    """总览「最近一个交易日 / 近一周」三维度申赎净流入聚合（小响应、服务端缓存）。"""
    db = _require_db(_cfg())
    return _overview_flow_payload(db)

@router.get("/api/dw/status")
def api_dw_status():
    """数据仓库分层状态：DWS 宽表行数/覆盖区间、数据版本、ADS 快照数量。"""
    from processors import dw as dw_etl

    db = _require_db(_cfg())
    return dw_etl.dws_status(db)

@router.post("/api/dw/rebuild")
def api_dw_rebuild():
    """强制重建 DWS 并清空 ADS 快照（口径调整或排障时使用）。"""
    from processors import dw as dw_etl

    db = _require_db(_cfg())
    result = dw_etl.rebuild_all(db)
    _invalidate_dash_cache()
    logger.warning("手动重建数仓分层：DWS %s 行，清理快照 %s 份",
                   result["dws"]["rows"], result["ads_cleared"])
    return result
