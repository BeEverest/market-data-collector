"""系统接口：首页、健康检查、状态、实时日志、安全状态、全局异常处理、静态资源。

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
    BASE_DIR, LIVE_LOG_LIMIT, _live_lock, _live_logs, app, logger
)
from .runtime import (  # noqa: F401
    BUILD_SLOT_WAIT_SEC, MAX_CONCURRENT_BUILD, TASK_CENTER, _BUILD_COUNTERS, _DASH_RESP_CACHE, _TIMING_LOST, _TIMING_QUEUE, _cfg, _db_path, _history_path, _load_live_logs, _scheduler_cfg_view
)
from .security import (  # noqa: F401
    _apply_sec_headers, _auth_enabled, _sec
)
from .dataio import (  # noqa: F401
    _read_csv
)



# ---------------- API ----------------
@router.get("/", response_class=HTMLResponse)
def index():
    """首页：为静态资源注入 mtime 版本号，避免浏览器缓存旧版 CSS/JS 导致改动不生效。"""
    html_path = BASE_DIR / "static" / "index.html"
    html = html_path.read_text(encoding="utf-8")
    for asset in ("style.css", "app.js", "echarts.min.js"):
        asset_path = BASE_DIR / "static" / asset
        try:
            version = int(asset_path.stat().st_mtime)
        except OSError:
            version = 0
        html = html.replace(f"/static/{asset}\"", f"/static/{asset}?v={version}\"")
    # 前端据此决定是否启用角色过滤；测试关闭权限时保持历史全模块可见。
    flag = "true" if _auth_enabled() else "false"
    html = html.replace("</head>", f"<script>window.__AUTH_ENABLED__={flag};</script></head>")
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})

@router.get("/api/health")
def api_health():
    return {"status": "ok", "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

@router.get("/api/security/status")
def api_security_status():
    """安全防护运行状态：限流配置、审计事件统计、看板缓存与实算闸门状态。

    只读、无敏感信息，运维用。鉴权沿用全局规则（管理员/运维可访问）。
    """
    guard = _sec()
    rl = guard.cfg.get("rate_limit", {})
    lg = guard.cfg.get("login_guard", {})
    return {
        "enabled": guard.enabled,
        "rate_limit": {
            "global_per_min": rl.get("global_per_min"),
            "ip_per_min": rl.get("ip_per_min"),
            "ip_burst": rl.get("ip_burst"),
            "heavy_per_min": rl.get("heavy_per_min"),
        },
        "login_guard": {
            "max_failures": lg.get("max_failures"),
            "lock_seconds": lg.get("lock_seconds"),
            "window_seconds": lg.get("window_seconds"),
        },
        "limits": {
            "max_body_bytes": guard.cfg.get("max_body_bytes"),
            "max_query_len": guard.cfg.get("max_query_len"),
            "max_url_len": guard.cfg.get("max_url_len"),
        },
        "trust_forwarded_for": guard.trust_forwarded,
        "audit_counts": guard.audit.counts(),
        "audit_recent": guard.audit.recent(limit=50),
        "dashboard_cache": _DASH_RESP_CACHE.stats(),
        "build_gate": {
            "max_concurrent": MAX_CONCURRENT_BUILD,
            "wait_seconds": BUILD_SLOT_WAIT_SEC,
            "shared_hits": _BUILD_COUNTERS.get("shared", 0),
            "shed_total": _BUILD_COUNTERS.get("shed", 0),
        },
        "timing_queue": {
            "pending": len(_TIMING_QUEUE),
            "lost": _TIMING_LOST,
        },
    }

@router.get("/api/live-logs")
def api_live_logs(after: int = 0):
    """实时监控日志：返回序号大于 after 的全局日志（含定时调度），跨任务保留最近 10000 行。"""
    with _live_lock:
        _load_live_logs()
        logs = [dict(e) for e in _live_logs if e["seq"] > after]
        latest = _live_logs[-1]["seq"] if _live_logs else 0
        total = len(_live_logs)
    return {"logs": logs, "latest": latest, "total": total, "limit": LIVE_LOG_LIMIT}

@router.get("/api/status")
def api_status():
    cfg = _cfg()
    db_path = _db_path(cfg)
    last_run = {}
    last_counts = {}
    failed_count = 0
    today_calls = 0
    today_failed = 0
    today_new = {}
    today_written = {}
    trade_rows = 0
    trade_raw_rows = {}
    if db_path:
        counts = storage.status_counts(db_path)
        last_run = counts.get("last_run") or {}
        last_counts = counts.get("last_counts") or {}
        failed_count = counts["failed_total"]
        today_calls = counts["today_calls"]
        today_failed = counts.get("today_failed", 0)
        macro_rows, macro_indicators = counts["macro_rows"], counts["macro_indicators"]
        etf_rows, etf_codes = counts["etf_rows"], counts["etf_codes"]
        index_rows, index_codes = counts["index_rows"], counts["index_codes"]
        today_new = counts.get("today_new", {})
        today_written = counts.get("today_written", {})
        trade_rows = counts.get("trade_rows", 0)
        trade_raw_rows = counts.get("trade_raw_rows", {})
    else:
        history = Monitor.load(_history_path(cfg))
        if not history.empty:
            last = history.sort_values("run_time").iloc[-1]
            last_run = {
                "id": last["run_id"], "date": last["run_date"], "time": last["run_time"],
                "type": last["run_type"],
            }
            failed_count = int((history["status"] == "failed").sum())
            today_str = datetime.now().strftime("%Y-%m-%d")
            today_calls = int((history["run_date"] == today_str).sum())
            today_failed = int(((history["run_date"] == today_str) &
                                (history["status"] == "failed")).sum())
        macro, etf, index = _read_csv("macro"), _read_csv("etf"), _read_csv("index")
        macro_rows = len(macro)
        macro_indicators = int(macro["指标代码"].nunique()) if not macro.empty else 0
        etf_rows = len(etf)
        etf_codes = int(etf["基金代码"].nunique()) if not etf.empty else 0
        index_rows = len(index)
        index_codes = int(index["指数代码"].nunique()) if not index.empty else 0
    return {
        "last_run": last_run,
        "last_counts": last_counts,
        "failed_total": failed_count,
        "today_calls": today_calls,
        "today_failed": today_failed,
        "macro_rows": macro_rows,
        "macro_indicators": macro_indicators,
        "etf_rows": etf_rows,
        "etf_codes": etf_codes,
        "index_rows": index_rows,
        "index_codes": index_codes,
        "trade_rows": trade_rows,
        "trade_raw_rows": trade_raw_rows,
        "today_new": today_new,
        "today_written": today_written,
        "scheduler": _scheduler_cfg_view(),
        "running": TASK_CENTER.is_busy(),
        "server_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        # 最近一个已结束交易日，供前端「精确采集 / 全量采集」日期默认取值
        "last_trade_date": last_completed_trade_day(),
    }



# ---------------- 全局异常兜底 ----------------
# 任何未捕获异常都不应该把堆栈泄露给客户端（信息泄露），也不该让连接裸断。
@app.exception_handler(Exception)
async def _unhandled_exc_handler(request: Request, exc: Exception):
    logger.exception("未处理异常 %s %s：%s", request.method, request.url.path, exc)
    try:
        guard = _sec()
        ip = guard.ip_of({k.lower(): v for k, v in request.headers.items()},
                         request.client.host if request.client else None)
        guard.audit.add("server_error", ip, request.url.path, type(exc).__name__)
    except Exception:  # noqa: BLE001
        pass
    resp = JSONResponse({"detail": "服务器内部错误，请稍后重试"}, status_code=500)
    try:
        _apply_sec_headers(resp, _sec())
    except Exception:  # noqa: BLE001
        pass
    return resp


# ---------------- 静态文件 ----------------
class _NoCacheStaticFiles(StaticFiles):
    """静态资源缓存策略：带 ?v=<mtime> 指纹的请求可长缓存，否则走协商缓存保证发版即时生效。"""

    async def get_response(self, path, scope):
        response = await super().get_response(path, scope)
        query = scope.get("query_string", b"").decode("latin-1")
        if "v=" in query:
            # 首页注入的版本号来自文件 mtime，内容一变 URL 必变，可放心永久缓存。
            response.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        else:
            response.headers["Cache-Control"] = "no-cache, must-revalidate"
        return response


def install(app: FastAPI) -> None:
    """把非路由类扩展挂到主应用：异常兜底、中间件、静态资源。

    这些扩展没有路由路径，无法通过 ``include_router`` 挂载，只能在应用实例上注册；
    由 ``web_app`` 门面在装配时调用，保持与拆分前完全一致的注册顺序。
    """
    from starlette.middleware.gzip import GZipMiddleware

    from .security import AuthGuardMiddleware  # 运行期导入：security 层在 system 之上被装配

    app.add_exception_handler(Exception, _unhandled_exc_handler)
    app.add_middleware(AuthGuardMiddleware)  # 鉴权 + 安全响应头 + 看板耗时

    # 字体 MIME 类型：Python 默认未注册 woff/woff2，会退化为 octet-stream。
    mimetypes.add_type("font/woff2", ".woff2")
    mimetypes.add_type("font/woff", ".woff")

    app.mount("/static", _NoCacheStaticFiles(directory=BASE_DIR / "static"), name="static")

    # 传输层压缩：CSS/JS/JSON 实测可压掉 68%~86%。
    # compresslevel 用 6 而非默认 9：9 级压缩同步阻塞事件循环，6 级体积几乎相同但快得多。
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)
