"""鉴权与安全中间件：登录校验、安全响应头、审计、看板耗时计时。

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
from starlette.middleware.base import BaseHTTPMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

# 业务层依赖（单向，不反向引用上层）
import storage
import dash_cache
from ..security import guard as security_lib  # 安全领域包（与本模块同名，必须用别名）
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

# 本模块既承载路由层鉴权中间件，也承担「安全库入口」的角色：
# 拆分前 `web_app.security` 指的就是安全库本身，测试与外部脚本会用它构造
# SecurityGuard，因此这里把安全库的全部符号再导出一次，保持同名可达。
for _k, _v in vars(security_lib).items():
    if not _k.startswith("--"):
        globals().setdefault(_k, _v)

from . import state  # 共享状态：安全门面可被测试替换

router = APIRouter()

from .state import (  # noqa: F401
    DASH_TIMING_PATHS, app, logger
)
from .runtime import (  # noqa: F401
    _cfg, _db_path, _record_dash_timing_async
)

def _auth_enabled() -> bool:
    """权限开关：默认开启；测试夹具可整体关闭以兼容历史用例。"""
    return bool(_cfg().get("auth", {}).get("enabled", True))

def _identity_bypass() -> dict:
    """权限关闭时前端按管理员展示，保持历史行为不变。"""
    return auth.identity({
        "id": 0, "username": "bypass", "display_name": "测试管理员",
        "role": "admin", "disabled": False,
    })

def _auth_check(request: Request):
    """统一鉴权：返回拒绝响应或 None（放行）。"""
    path = request.url.path
    if path == "/" or path.startswith("/static/"):
        return None
    if not _auth_enabled():
        request.state.identity = _identity_bypass()
        return None
    if path in ("/api/auth/login", "/api/auth/me", "/api/auth/logout", "/api/health"):
        return None

    token = request.cookies.get("mdp_session", "")
    if not token:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
    db = _db_path(_cfg())
    user = auth.resolve_session(db, token) if db else None
    identity = auth.identity(user)
    request.state.identity = identity
    if not auth.can_access(identity["role"], path, request.method):
        detail = "需要登录才能访问" if identity["role"] == "preview" else "权限不足"
        status = 401 if identity["role"] == "preview" else 403
        return JSONResponse({"detail": detail}, status_code=status)
    return None

def _sec() -> security_lib.SecurityGuard:
    """取安全门面；配置变化时重建（mtime 感知，几乎零开销）。"""
    try:
        cfg = _cfg().get("security")
    except Exception:  # noqa: BLE001 - 配置读不出来时用默认值，不能挡住服务
        return state._SEC_GUARD
    stamp = json.dumps(cfg, sort_keys=True, ensure_ascii=False) if cfg else ""
    if state._SEC_CFG_STAMP["stamp"] != stamp:
        state._SEC_GUARD.configure(cfg)
        state._SEC_CFG_STAMP["stamp"] = stamp
    return state._SEC_GUARD

def _apply_sec_headers(response, guard: security_lib.SecurityGuard) -> None:
    """给响应补安全头。已存在的不覆盖（路由可自行定制）。"""
    try:
        for key, value in guard.security_headers().items():
            if key not in response.headers:
                response.headers[key] = value
    except Exception:  # noqa: BLE001
        pass

async def _auth_guard(request: Request, call_next):
    """安全防护 + 统一鉴权 + 看板接口耗时统计。

    关键性能约束：`_auth_check` 内部要查 SQLite（同步 IO），**必须放到线程池**。
    改造前它在事件循环里直接调用，2 核下实测 TPS 恒为 16 且不随并发增长——
    所有请求都在事件循环里排队等这次同步查库。

    安全层顺序（快失败优先，尽量不付昂贵代价）：
      1) 请求尺寸/载荷/扫描器 UA 检查（纯字符串匹配，微秒级）
      2) 限流（内存令牌桶，微秒级）
      3) 鉴权（查库，线程池）
    """
    path = request.url.path
    timed = path in DASH_TIMING_PATHS
    started = time.perf_counter() if timed else 0.0
    guard = _sec()

    # ---- 1) 请求准入检查 ----
    if guard.enabled and path.startswith("/api/"):
        try:
            headers = {k.lower(): v for k, v in request.headers.items()}
            raw_cl = headers.get("content-length") or "0"
            clen = int(raw_cl) if raw_cl.isdigit() else 0
            limits = guard.cfg
            verdict = security_lib.check_request(
                path, str(request.url.query),
                headers.get("user-agent", ""), clen,
                int(limits.get("max_body_bytes", 1048576)),
                int(limits.get("max_query_len", 4096)),
                int(limits.get("max_url_len", 2048)),
            )
            if not verdict.ok:
                ip = guard.ip_of(headers, request.client.host if request.client else None)
                guard.audit.add("blocked_request", ip, path, verdict.reason)
                resp = JSONResponse({"detail": verdict.reason}, status_code=verdict.status)
                _apply_sec_headers(resp, guard)
                if timed:
                    _record_dash_timing_async(request, resp, started)
                return resp
        except Exception as exc:  # noqa: BLE001 - 校验自身故障不能挡住请求
            logger.debug("请求准入检查异常：%s", exc)

    # ---- 2) 限流 ----
    if guard.enabled and guard.limit_paths(path):
        try:
            headers = {k.lower(): v for k, v in request.headers.items()}
            ip = guard.ip_of(headers, request.client.host if request.client else None)
            allowed, retry = True, 0
            reason = ""
            if not guard.global_bucket.allow():
                allowed, retry, reason = False, guard.global_bucket.retry_after(), "全站请求过于频繁"
            else:
                ok, retry = guard.ip_buckets.allow(ip)
                if not ok:
                    allowed, reason = False, "请求过于频繁，请稍后重试"
                elif guard.is_heavy(path):
                    ok2, retry2 = guard.heavy_buckets.allow(ip)
                    if not ok2:
                        allowed, retry, reason = False, retry2, "重接口调用过于频繁"
            if not allowed:
                guard.audit.add("rate_limited", ip, path, reason)
                resp = JSONResponse(
                    {"detail": reason, "retry_after": retry},
                    status_code=429,
                    headers={"Retry-After": str(retry)},
                )
                _apply_sec_headers(resp, guard)
                if timed:
                    _record_dash_timing_async(request, resp, started)
                return resp
        except Exception as exc:  # noqa: BLE001
            logger.debug("限流检查异常：%s", exc)

    # ---- 3) 鉴权 ----
    if path == "/" or path.startswith("/static/"):
        response = await call_next(request)
    else:
        denied = await run_in_threadpool(_auth_check, request)
        response = denied if denied is not None else await call_next(request)
        # 鉴权失败计入审计（便于发现暴力破解与越权探测）
        if denied is not None and guard.cfg.get("audit", True):
            try:
                headers = {k.lower(): v for k, v in request.headers.items()}
                ip = guard.ip_of(headers, request.client.host if request.client else None)
                guard.audit.add("auth_denied", ip, path, str(getattr(denied, "status_code", "")))
            except Exception:  # noqa: BLE001
                pass

    if guard.enabled:
        _apply_sec_headers(response, guard)

    if timed:
        # 耗时落库改异步批量，不占用本次请求的等待时间
        _record_dash_timing_async(request, response, started)
    return response


class AuthGuardMiddleware(BaseHTTPMiddleware):
    """把 ``_auth_guard`` 包成 ASGI 中间件。

    拆分前用 ``@app.middleware("http")`` 注册；现在中间件归子包所有，
    由 ``system.install(app)`` 统一挂载，这里只做形态适配，逻辑一字未改。
    """

    async def dispatch(self, request: Request, call_next):
        return await _auth_guard(request, call_next)