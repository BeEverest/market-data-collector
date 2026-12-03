"""账号与登录接口。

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
from ..security import guard as security_lib  # 安全领域包（与本模块同名，用别名区分）
from auth import *  # noqa: F401,F403  账号库：会话解析等
from ..security import accounts as auth  # 账号/会话（原根目录 auth.py）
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
    _cfg, _db_path
)
from .security import (  # noqa: F401
    _auth_enabled, _identity_bypass, _sec
)



# ---------------- 权限管理 API ----------------
def _auth_db():
    return _db_path(_cfg())

@router.post("/api/auth/login")
def api_auth_login(body: dict, request: Request = None):
    db = _auth_db()
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    guard = _sec()
    headers = {k.lower(): v for k, v in (request.headers.items() if request else [])}
    ip = guard.ip_of(headers, request.client.host if (request and request.client) else None)
    username = str(body.get("username") or "").strip()
    guard_key = security_lib.LoginGuard.key(ip, username)

    # 防爆破：先看是否已锁定，锁定期间直接拒绝（不查库，避免拖慢）
    if guard.enabled:
        left = guard.login_guard.is_locked(guard_key)
        if left > 0:
            guard.audit.add("login_locked", ip, "/api/auth/login", f"{username} 剩余 {left}s")
            raise HTTPException(
                status_code=429,
                detail=f"尝试次数过多，请 {left} 秒后再试",
                headers={"Retry-After": str(left)},
            )

    auth.ensure_default_admin(db)
    auth.purge_expired(db)
    user = auth.authenticate(db, username, str(body.get("password") or ""))
    if not user:
        if guard.enabled:
            locked, info = guard.login_guard.record_failure(guard_key)
            guard.audit.add("login_failed", ip, "/api/auth/login",
                            f"{username} " + (f"已锁定 {info}s" if locked else f"剩余 {info} 次"))
            if locked:
                raise HTTPException(
                    status_code=429,
                    detail=f"失败次数过多，已锁定 {info} 秒",
                    headers={"Retry-After": str(info)},
                )
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    # 登录成功：清零该组合的失败计数
    if guard.enabled:
        guard.login_guard.reset(guard_key)
    token = auth.create_session(db, user["id"])
    resp = JSONResponse({"user": auth.identity(user), "token": token})
    resp.set_cookie("mdp_session", token, max_age=auth.SESSION_HOURS * 3600,
                    httponly=True, samesite="lax")
    return resp

@router.post("/api/auth/logout")
def api_auth_logout(request: Request):
    token = request.cookies.get("mdp_session", "")
    db = _auth_db()
    if db:
        auth.delete_session(db, token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("mdp_session")
    return resp

@router.get("/api/auth/me")
def api_auth_me(request: Request):
    if not _auth_enabled():
        return _identity_bypass()
    token = request.cookies.get("mdp_session", "")
    if not token:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
    db = _auth_db()
    user = auth.resolve_session(db, token) if db else None
    return auth.identity(user)

@router.get("/api/users")
def api_users_list():
    db = _auth_db()
    auth.ensure_default_admin(db)
    return {"users": auth.list_users(db)}

@router.post("/api/users")
def api_users_create(body: dict):
    db = _auth_db()
    try:
        user = auth.create_user(
            db, body.get("username"), body.get("password"), body.get("role"),
            body.get("display_name", ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return user

@router.put("/api/users/{user_id}")
def api_users_update(user_id: int, body: dict):
    db = _auth_db()
    try:
        user = auth.update_user(
            db, user_id, role=body.get("role"), display_name=body.get("display_name"),
            disabled=body.get("disabled"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user

@router.post("/api/users/{user_id}/reset-password")
def api_users_reset_password(user_id: int, body: dict):
    db = _auth_db()
    try:
        user = auth.reset_password(db, user_id, body.get("password"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user

@router.delete("/api/users/{user_id}")
def api_users_delete(user_id: int):
    db = _auth_db()
    try:
        ok = auth.delete_user(db, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="用户不存在")
    return {"ok": True, "id": user_id}
