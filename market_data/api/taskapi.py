"""任务中心接口。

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
    app
)
from .runtime import (  # noqa: F401
    TASK_CENTER
)
from .tasks import (  # noqa: F401
    _build_task_runner, _submit_runner
)

@router.get("/api/jobs/{job_id}")
def api_job(job_id: str):
    """兼容旧前端的任务查询：返回 status / logs / result，数据来自 task_run 表。"""
    task = TASK_CENTER.get(job_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {
        "id": task["id"], "kind": task["kind"], "status": task["status"],
        "start": task["start_at"], "end": task["end_at"],
        "logs": task.get("logs") or [], "result": task.get("result"),
        "error": task.get("error"),
    }

@router.get("/api/jobs")
def api_jobs():
    tasks = TASK_CENTER.list(limit=20)
    return {"jobs": [{
        "id": t["id"], "kind": t["kind"], "status": t["status"],
        "start": t["start_at"], "end": t["end_at"],
    } for t in tasks]}

@router.get("/api/tasks")
def api_tasks(category: str | None = None, status: str | None = None,
              page: int = 1, page_size: int = 20, limit: int | None = None):
    """任务分页列表，按入队时间倒序。

    `page/page_size` 为标准分页；`limit` 保留给旧调用（等价于单页取 N 条，不分页）。
    """
    if limit is not None:
        page_size = max(1, min(int(limit or 50), 200))
        page = 1
    result = TASK_CENTER.page(category=category, status=status,
                              page=page, page_size=page_size)
    result.update({"counts": TASK_CENTER.counts(), "running": TASK_CENTER.is_busy()})
    return result

@router.get("/api/tasks/{task_id}")
def api_task(task_id: str):
    task = TASK_CENTER.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task

@router.post("/api/tasks")
def api_task_create(payload: dict | None = None):
    """按类型创建并执行任务：{kind, params}。供任务中心「立即执行」使用。"""
    payload = payload or {}
    kind = str(payload.get("kind") or "").strip()
    if not kind:
        raise HTTPException(status_code=400, detail="缺少任务类型 kind")
    try:
        runner, name, params = _build_task_runner(kind, payload.get("params") or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    task_id = _submit_runner(kind, runner, name=name, params=params, trigger="manual")
    return {"task_id": task_id, "id": task_id}

@router.post("/api/tasks/{task_id}/cancel")
def api_task_cancel(task_id: str):
    try:
        return TASK_CENTER.cancel(task_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="任务不存在")

@router.post("/api/tasks/{task_id}/retry")
def api_task_retry(task_id: str):
    """用原任务的类型与参数再跑一次。"""
    task = TASK_CENTER.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    try:
        runner, name, params = _build_task_runner(task["kind"], task.get("params") or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    new_id = _submit_runner(task["kind"], runner, name=name, params=params, trigger="retry")
    return {"task_id": new_id, "id": new_id, "source_task": task_id}

@router.post("/api/tasks/{task_id}/delete")
def api_task_delete(task_id: str):
    """删除任务执行留痕；运行/排队中的任务要先取消，避免删记录但任务仍在跑。"""
    try:
        result = TASK_CENTER.delete(task_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason") or "任务无法删除")
    return result
