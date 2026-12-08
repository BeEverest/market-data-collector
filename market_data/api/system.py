"""系统接口：首页、健康检查、状态、实时日志、安全状态、全局异常处理、静态资源。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations

import mimetypes
import re
import threading
from datetime import datetime

from fastapi import APIRouter, FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

# 业务层依赖（单向，不反向引用上层）
import market_data.storage as storage
from market_data.monitoring import Monitor
from ..collectors.trade_calendar import last_completed_trade_day

router = APIRouter()

from . import dashboard as dash_api  # 只用于暴露快照状态，无反向依赖
from . import dataio, runtime, security, state  # 模块级引用：调用时才取属性，测试打桩才能穿透
from .state import app, logger  # 导入期使用（装饰器等），必须直接绑定



# ---------------- API ----------------
_ASSET_REF = re.compile(r'(/static/[^"?]+\.(?:js|css))"')


@router.get("/", response_class=HTMLResponse)
def index():
    """首页：为静态资源注入 mtime 版本号，避免浏览器缓存旧版 CSS/JS 导致改动不生效。

    前端拆分为多个 js 文件（static/js/*.js），此处按 index.html 中实际出现的
    ``/static/...`` 引用逐个计算 mtime 指纹，新增/改名脚本无需再改本函数。
    """
    html_path = state.BASE_DIR / "static" / "index.html"
    html = html_path.read_text(encoding="utf-8")

    def _stamp(match: "re.Match[str]") -> str:
        ref = match.group(1)                     # 如 /static/js/01-core.js
        asset_path = state.BASE_DIR / ref.lstrip("/")
        try:
            version = int(asset_path.stat().st_mtime)
        except OSError:
            version = 0
        return f'{ref}?v={version}"'

    html = _ASSET_REF.sub(_stamp, html)
    # 前端据此决定是否启用角色过滤；测试关闭权限时保持历史全模块可见。
    flag = "true" if security._auth_enabled() else "false"
    html = html.replace("</head>", f"<script>window.__AUTH_ENABLED__={flag};</script></head>")
    return HTMLResponse(html, headers={"Cache-Control": "no-store"})

@router.get("/api/health")
def api_health():
    return {"status": "ok", "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}

def _default_admin_password_in_use() -> bool:
    """管理员是否仍在用历史默认密码 admin123（安全基线告警）。"""
    try:
        from ..security import accounts
        db = runtime._db_path(runtime._cfg())
        return db is not None and accounts.has_default_password(db)
    except Exception:  # noqa: BLE001 - 只读探测，失败不阻断安全状态接口
        return False


@router.get("/api/security/status")
def api_security_status():
    """安全防护运行状态：限流配置、审计事件统计、看板缓存与实算闸门状态。

    只读、无敏感信息，运维用。鉴权沿用全局规则（管理员/运维可访问）。
    """
    guard = security._sec()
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
        "default_admin_password": _default_admin_password_in_use(),
        "audit_counts": guard.audit.counts(),
        "audit_recent": guard.audit.recent(limit=50),
        # 看板快照状态：版本 / 条目数 / 上次构建耗时 / 失败次数（旧「缓存命中率 + 闸门」
        # 指标随单飞锁一起下线，运维要看的是「快照是否就绪、构建是否变慢」）
        "dashboard_snapshot": _dash_book_stats(),
        "timing_queue": {
            "pending": len(runtime._TIMING_QUEUE),
            "lost": runtime._TIMING_LOST,
        },
    }

@router.get("/api/live-logs")
def api_live_logs(after: int = 0):
    """实时监控日志：返回序号大于 after 的全局日志（含定时调度），跨任务保留最近 10000 行。"""
    with state._live_lock:
        runtime._load_live_logs()
        logs = [dict(e) for e in state._live_logs if e["seq"] > after]
        latest = state._live_logs[-1]["seq"] if state._live_logs else 0
        total = len(state._live_logs)
    return {"logs": logs, "latest": latest, "total": total, "limit": state.LIVE_LOG_LIMIT}

@router.get("/api/status")
def api_status():
    cfg = runtime._cfg()
    db_path = runtime._db_path(cfg)
    last_run: dict = {}
    last_counts: dict = {}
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
        history = Monitor.load(runtime._history_path(cfg))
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
        macro, etf, index = dataio._read_csv("macro"), dataio._read_csv("etf"), dataio._read_csv("index")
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
        "scheduler": runtime._scheduler_cfg_view(),
        "running": runtime.TASK_CENTER.is_busy(),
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
        guard = security._sec()
        ip = guard.ip_of({k.lower(): v for k, v in request.headers.items()},
                         request.client.host if request.client else None)
        guard.audit.add("server_error", ip, request.url.path, type(exc).__name__)
    except Exception:  # noqa: BLE001
        pass
    resp = JSONResponse({"detail": "服务器内部错误，请稍后重试"}, status_code=500)
    try:
        security._apply_sec_headers(resp, security._sec())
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


class _HeadAsGetMiddleware:
    """HEAD 请求按 GET 处理并丢弃响应体，保持响应头（含 Content-Length）一致。

    FastAPI 默认只为 GET 注册路由，HEAD 会返回 405，导致部分可用性探针误判；
    这里在 ASGI 层统一改写方法，避免给每个路由单独补 ``@router.head``。
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http" or scope.get("method") != "HEAD":
            return await self.app(scope, receive, send)

        head_scope = dict(scope)
        head_scope["method"] = "GET"

        async def _send(message):
            if message["type"] == "http.response.body":
                # 只清空 body，保留 more_body 原值：上游可能是多段流式响应，
                # 全部改成 False 会让后续分段变成「已完成后再发 body」而报错。
                message = {**message, "body": b""}
            await send(message)

        await self.app(head_scope, receive, _send)


def install(app: FastAPI) -> None:
    """把非路由类扩展挂到主应用：异常兜底、中间件、静态资源。

    这些扩展没有路由路径，无法通过 ``include_router`` 挂载，只能在应用实例上注册；
    由 ``market_data/asgi.py`` 的 ``create_app()`` 在挂完路由后调用（注册顺序有意义：
    异常兜底 → 鉴权中间件 → 静态资源 → 压缩）。
    """
    from starlette.middleware.gzip import GZipMiddleware

    from .security import AuthGuardMiddleware  # 运行期导入：security 层在 system 之上被装配

    app.add_exception_handler(Exception, _unhandled_exc_handler)
    app.add_middleware(AuthGuardMiddleware)  # 鉴权 + 安全响应头 + 看板耗时

    # HEAD → GET（丢弃 body）：最外层，先于鉴权/压缩，探针可拿到 200 与响应头
    app.add_middleware(_HeadAsGetMiddleware)

    # 字体 MIME 类型：Python 默认未注册 woff/woff2，会退化为 octet-stream。
    mimetypes.add_type("font/woff2", ".woff2")
    mimetypes.add_type("font/woff", ".woff")

    app.mount("/static", _NoCacheStaticFiles(directory=state.BASE_DIR / "static"), name="static")

    # 传输层压缩：CSS/JS/JSON 实测可压掉 68%~86%。
    # compresslevel 用 6 而非默认 9：9 级压缩同步阻塞事件循环，6 级体积几乎相同但快得多。
    app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)

    # 装配即预热看板快照：直接起后台线程，不阻塞启动与健康检查。
    # 构建期间首个请求走「同步兜底」（一次构建，之后全部命中），不会返回空看板。
    # create_app() 幂等，因此这里只会执行一次。
    _warm_dashboard_snapshot()

def _dash_book_stats() -> dict:
    """包一层：dashboard 模块导入失败也不能让 /api/security/status 整个 500。"""
    try:
        return dash_api.book_stats()
    except Exception as exc:  # noqa: BLE001
        return {"error": str(exc)}

def _warm_dashboard_snapshot() -> None:
    """后台预热：让重启后的第一个访客不必等全量构建。"""
    def _work() -> None:
        try:
            cfg = runtime._cfg()
            db = runtime._db_path(cfg)
            if db is None:
                return
            dash_api._ensure_book(db, cfg)
            logger.debug("看板快照预热完成：%s", dash_api.book_stats())
        except Exception as exc:  # noqa: BLE001 - 预热失败只影响首个请求的耗时
            logger.warning("看板快照预热失败：%s", exc)

    threading.Thread(target=_work, name="dash-warmup", daemon=True).start()
