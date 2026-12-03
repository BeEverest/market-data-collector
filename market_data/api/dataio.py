"""数据读取与公共件：SQLite 读取、分页、DataFrame 转记录、导出路径校验。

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
from .. import pipeline as _pipeline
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
    BASE_DIR, logger
)
from .runtime import (  # noqa: F401
    _cfg, _db_path
)



# ---------------- 数据读取 ----------------
def _read_csv(kind: str) -> pd.DataFrame:
    """兼容旧调用名：从 SQLite 主存储读取当前全量业务数据。"""
    config = _cfg()
    db_path = _db_path(config)
    if not db_path:
        path = _pipeline._latest_csv(kind, config)
        if not path:
            return pd.DataFrame()
        try:
            return pd.read_csv(path, dtype={"基金代码": str})
        except OSError as exc:
            logger.warning("读取 CSV 失败 %s: %s", path, exc)
            return pd.DataFrame()
    if kind == "macro":
        return storage.read_macro(db_path)[1]
    if kind == "etf":
        return storage.read_etf(db_path)[1]
    if kind == "index":
        return storage.read_index(db_path)[1]
    return pd.DataFrame()

def _code_stats(df: pd.DataFrame, code_col: str, date_col: str) -> dict:
    """按代码一次性聚合「行数 / 最早 / 最晚日期」。

    以前是每只代码都对全表做一次布尔筛选（63k 行 × 34 只），下拉框打开一次要
    多花近一秒；SQL 侧直接 GROUP BY（见 storage.code_date_stats）优先，本函数
    仅在没有 SQLite 主存储（文件模式）时兜底。
    """
    if df.empty or code_col not in df.columns or date_col not in df.columns:
        return {}
    tmp = pd.DataFrame({
        "code": df[code_col].astype(str).str.zfill(6),
        "date": df[date_col].astype(str),
    })
    agg = tmp.groupby("code")["date"].agg(["count", "min", "max"])
    return agg.to_dict("index")

def _data_coverage(kind: str, code_col: str, date_col: str) -> dict:
    """代码覆盖统计：SQLite 走 SQL 聚合，文件模式回退 pandas。"""
    cfg = _cfg()
    db_path = _db_path(cfg)
    if db_path:
        try:
            return storage.code_date_stats(db_path, kind)
        except Exception as exc:  # noqa: BLE001 - 统计失败不该让目录接口报错
            logger.debug("读取 %s 覆盖统计失败：%s", kind, exc)
    return _code_stats(_read_csv(kind), code_col, date_col)

def _frame_to_records(df: pd.DataFrame, limit: int = 5000) -> list[dict]:
    if df.empty:
        return []
    import numpy as np
    head = df.head(limit)
    records = []
    for row in head.itertuples(index=False, name=None):
        record = {}
        for col, val in zip(head.columns, row):
            if val is None:
                record[col] = None
            elif isinstance(val, (float, np.floating)) and not np.isfinite(val):
                record[col] = None  # NaN / ±Inf 非法 JSON
            elif isinstance(val, (np.integer,)):
                record[col] = int(val)
            elif isinstance(val, (np.bool_,)):
                record[col] = bool(val)
            else:
                record[col] = val
        records.append(record)
    return records

def _paged(df: pd.DataFrame, page: int, page_size: int) -> dict:
    """分页返回 DataFrame，附带 total/pages/page/page_size 元信息。"""
    total = len(df)
    page = max(1, page)
    page_size = min(max(1, page_size), 100)  # 单页上限 100 行
    pages = max(1, (total + page_size - 1) // page_size)
    if page > pages:
        page = pages
    chunk = df.iloc[(page - 1) * page_size: page * page_size]
    return {
        "total": total, "pages": pages, "page": page, "page_size": page_size,
        "rows": _frame_to_records(chunk, page_size),
    }

def _export_names(files: list[str], config: dict) -> list[str]:
    out_dir = (BASE_DIR / config.get("output", {}).get("dir", "output")).resolve()
    return [str(Path(f).resolve().relative_to(out_dir)) for f in files]

def _require_db(config: dict) -> Path:
    db_path = _db_path(config)
    if not db_path:
        raise HTTPException(status_code=400, detail="当前存储模式为 file，导出请先切换到 sqlite")
    return db_path
