#!/usr/bin/env python3
"""投研大盘数据采集系统 - Web 看板服务。

启动：
    python web_app.py                # 按 config.json 的 web.host/port 启动
    python web_app.py --port 9000    # 覆盖端口

浏览器访问 http://127.0.0.1:8000 。所有采集/重跑在后台线程执行，前端轮询任务状态。
业务数据、接口监控与 ETF 配置以 SQLite 为主存储；CSV/Excel 为按需导出快照。
"""
from __future__ import annotations

import argparse
import itertools
import json
import logging
import os
import shutil
import tempfile
import threading
import time
import uuid
import mimetypes
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
import uvicorn
from fastapi import FastAPI, HTTPException, Request, UploadFile, File
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.middleware.gzip import GZipMiddleware
from starlette.concurrency import run_in_threadpool

BASE_DIR = Path(__file__).resolve().parent
import sys
sys.path.insert(0, str(BASE_DIR))

from main import (
    BASE_DIR as MAIN_BASE, _collect, _finish, _merge_patch,
    collect_interface, load_config, collect_trade_raw, _finish_trade,
)
import storage
import dash_cache
import security
import auth
from task_center import (
    CATEGORY_COLLECT, CATEGORY_PROCESS, TaskCancelled, TaskCenter, TaskSpec,
)
from processors import trade as trade_calc
from exporter import export_etf, export_full, export_index, export_macro, export_monitor
from monitor import Monitor, format_failure_detail
from collectors.macro import catalog as macro_catalog
from collectors.etf import get_fund_name_map
from collectors.index import catalog as index_catalog
from collectors.trade_calendar import last_completed_trade_day, last_completed_trade_day_n
from processors.derived import compute_derived
from processors.dashboard import (
    BOND_TERMS, DEFAULT_BOND_TERMS, build_bond_charts, build_etf_charts,
    build_etf_daily_detail, build_fund_charts, build_macro_charts,
    build_overview_flow_windows, build_trade_charts, build_us_macro_charts,
    build_valuation_charts,
)
from processors.overview import build_overview_summary
from processors.etf_change import compute_etf_changes

# 可配置的 ETF 分组标签（前端多选枚举，按此顺序归一展示）。
# 「宽基」为看板维度标签，需在标的配置中显式可选：六大宽基指数下全部标的统一打此标签。
ETF_TAG_OPTIONS = ["汇金", "上证50", "沪深300", "中证A500", "中证1000", "科创50", "创业板", "黄金", "宽基"]

# 采集数据·日交易 Tab：原始表中文字段名（不在此表的字段原样透传；run_id 显式剔除）。
# 排序在映射前的英文 trade_date 上完成，此处仅用于预览表头展示。
TRADE_RAW_COLUMNS_CN = {
    "biz_key": "业务键",
    "trade_date": "交易日期",
    "sse_amount": "沪市成交额(万亿)",
    "sse_volume": "沪市成交量(手)",
    "sse_float_mv": "沪市流通市值(万亿)",
    "sse_total_mv": "沪市总市值(万亿)",
    "szse_amount": "深市成交额(万亿)",
    "szse_float_mv": "深市流通市值(万亿)",
    "szse_total_mv": "深市总市值(万亿)",
    "financing_balance": "融资余额(万亿)",
    "securities_balance": "融券余额(万亿)",
    "financing_buy": "融资买入额(万亿)",
    "securities_sell": "融券卖出额(万亿)",
    "margin_ratio": "平均维持担保比例(%)",
    "debt_investors": "有负债投资者数(万名)",
    "collateral_value": "担保物总价值(万亿)",
    "active_investors": "参与交易投资者数(万名)",
    "individual_investors": "个人投资者数(人)",
    "institutional_investors": "机构投资者数(人)",
    "broker_count": "证券公司数(家)",
    "branch_count": "营业部数(家)",
    "code": "代码",
    "name": "名称",
    "pct_change": "涨跌幅(%)",
    "volume": "成交量(手)",
    "amount": "成交额(百万)",
    "last_price": "最新价",
    "up_count": "上涨家数",
    "down_count": "下跌家数",
    "flat_count": "平盘家数",
    "close_price": "收盘价",
    "top5_amount_yi": "前5%成交额(万亿)",
    "total_amount_yi": "全A成交额(万亿)",
    "concentration5": "成交集中度前5%(%)",
    "risk_premium": "沪深300风险溢价率(%)",
    "ratio": "股债比",
    "close": "沪深300收盘",
    "ma70": "70日均线",
    "avg": "滚动均值",
    "upper1std": "+1σ",
    "lower1std": "-1σ",
    "upper2std": "+2σ",
    "lower2std": "-2σ",
    "cn_1y": "中国国债收益率1年(%)",
    "cn_5y": "中国国债收益率5年(%)",
    "cn_10y": "中国国债收益率10年(%)",
    "cn_30y": "中国国债收益率30年(%)",
    "us_1y": "美国国债收益率1年(%)",
    "us_5y": "美国国债收益率5年(%)",
    "us_10y": "美国国债收益率10年(%)",
    "us_30y": "美国国债收益率30年(%)",
    "source": "数据来源",
    "collected_at": "采集时间",
}

# 日交易预览金额字段换算除数（原值单位 → 目标单位）：
#   亿元 → 万亿：除以 1e4；元 → 万亿：除以 1e12；
#   全A个股快照成交额 amount：元 → 百万，除以 1e6（单只个股量级用百万更直观）。
# 仅金额类字段换算；成交量(手)、投资者/家数、比例(%)、价格等保持原样。
TRADE_RAW_AMOUNT_DIVISOR = {
    # 亿元
    "sse_amount": 1e4, "sse_float_mv": 1e4, "sse_total_mv": 1e4,
    "financing_balance": 1e4, "securities_balance": 1e4,
    "financing_buy": 1e4, "securities_sell": 1e4, "collateral_value": 1e4,
    "top5_amount_yi": 1e4, "total_amount_yi": 1e4,
    # 元
    "szse_amount": 1e12, "szse_float_mv": 1e12, "szse_total_mv": 1e12,
    "amount": 1e6,  # 全A个股快照成交额：元 → 百万（单只个股量级用百万更直观）
}

# 日交易原始表清单：预览、精确采集、编排采集共用同一份，新增数据源只改这里。
TRADE_RAW_TABLES = ("exchange", "margin", "snapshot", "breadth", "congestion",
                    "risk_premium", "bond_yield")

# 日交易预览投资者数量字段换算除数（原值单位 人 → 目标单位 万名）。
# 仅影响展示，原始表与计算宽表仍按「人」存储，不回写。
TRADE_RAW_COUNT_DIVISOR = {"debt_investors": 1e4, "active_investors": 1e4}

app = FastAPI(title="投研大盘数据采集系统", version="1.0")


def _auth_enabled() -> bool:
    """权限开关：默认开启；测试夹具可整体关闭以兼容历史用例。"""
    return bool(_cfg().get("auth", {}).get("enabled", True))


def _identity_bypass() -> dict:
    """权限关闭时前端按管理员展示，保持历史行为不变。"""
    return auth.identity({
        "id": 0, "username": "bypass", "display_name": "测试管理员",
        "role": "admin", "disabled": False,
    })


# 看板分组接口：按展示内容拆分的只读接口集合，与聚合接口并存。
DASH_GROUP_NAMES = ("meta", "macro", "macro_us", "fund", "etf",
                    "trade", "bond", "valuation")
# 分组接口的 ADS 快照结构版本；与聚合接口 DASH_PAYLOAD_REV 独立，避免互相失效。
DASH_GROUP_REV = 1

# 看板接口耗时统计：聚合接口 + 分组接口 + 两个子接口，统一走 api_timing 表。
DASH_TIMING_PATHS = ("/api/dashboard", "/api/dashboard/etf-daily",
                     "/api/overview/flow-windows") + tuple(
    f"/api/dashboard/{name}" for name in DASH_GROUP_NAMES)

# 看板快照（ads_dashboard_snapshot）的「图表结构版本」。
# 快照 key 里只有查询参数与 data_version；当改动只涉及图表字段/口径、底层数据没变时，
# data_version 不会自增，旧快照会被继续命中并返回缺字段的旧 payload。
# 凡是改动 build_*_charts 的返回结构（新增/删除字段、改轴、改图 id）都要 +1。
DASH_PAYLOAD_REV = 2



# ---- 看板耗时异步批量落库 ---------------------------------------------------
# 改造前：每个 /api/dashboard 请求同步做一次 INSERT + 一次「排序后 OFFSET 删除」，
# 两次写事务在高并发下互相争锁，TPS 越高越明显。
# 现在：请求只把记录丢进内存队列，后台单线程每 2 秒或攒满 200 条批量写一次。
# 队列满时丢弃并计数（监控数据可以丢，主请求不能慢）。
_TIMING_QUEUE: deque[dict] = deque(maxlen=5000)
_TIMING_LOCK = threading.Lock()
_TIMING_WORKER_LOCK = threading.Lock()  # 单独一把锁，避免与队列锁嵌套死锁
_TIMING_FLUSH_EVERY = 2.0     # 秒
_TIMING_FLUSH_BATCH = 200     # 条
_TIMING_LOST = 0
_TIMING_WORKER: threading.Thread | None = None


def _record_dash_timing_async(request: Request, response, started: float) -> None:
    """把耗时记录放进内存队列，立即返回（零 IO）。"""
    global _TIMING_LOST
    try:
        status = response.status_code
        cache = response.headers.get("x-dash-cache") or "direct"
        if status >= 400:
            cache = "error"
        body = getattr(response, "body", None)
        params: dict[str, str] = {}
        for key, value in request.query_params.items():
            params[key] = value
            if len(str(params)) > 480:
                break
        rec = {
            "req_time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "path": request.url.path,
            "method": request.method,
            "status_code": status,
            "duration_ms": int((time.perf_counter() - started) * 1000),
            "cache_status": cache,
            "build_ms": response.headers.get("x-dash-build-ms"),
            "resp_bytes": len(body) if body is not None else None,
            "params": json.dumps(params, ensure_ascii=False),
        }
        with _TIMING_LOCK:
            if len(_TIMING_QUEUE) >= _TIMING_QUEUE.maxlen:
                _TIMING_LOST += 1
                return
            _TIMING_QUEUE.append(rec)
        _ensure_timing_worker()
    except Exception as exc:  # noqa: BLE001
        logger.debug("看板耗时入队失败：%s", exc)


def _flush_timing_queue() -> int:
    """把队列里的记录批量写库，返回写入条数。"""
    with _TIMING_LOCK:
        if not _TIMING_QUEUE:
            return 0
        batch = list(_TIMING_QUEUE)
        _TIMING_QUEUE.clear()
    try:
        db = _db_path(_cfg())
        if not db:
            return 0
        rows = []
        for rec in batch:
            r = dict(rec)
            r["req_date"] = r["req_time"][:10]
            rows.append(r)
        storage.append_api_timing(db, rows)
        return len(rows)
    except Exception as exc:  # noqa: BLE001
        logger.debug("看板耗时批量落库失败（丢弃 %d 条）：%s", len(batch), exc)
        return 0


def _timing_worker_loop() -> None:
    while True:
        time.sleep(_TIMING_FLUSH_EVERY)
        _flush_timing_queue()


def _ensure_timing_worker() -> None:
    """懒启动后台落库线程（daemon，进程退出时未落库的少量记录可丢）。"""
    global _TIMING_WORKER
    if _TIMING_WORKER is not None and _TIMING_WORKER.is_alive():
        return
    with _TIMING_WORKER_LOCK:
        if _TIMING_WORKER is not None and _TIMING_WORKER.is_alive():
            return
        t = threading.Thread(target=_timing_worker_loop, name="dash-timing-flush",
                             daemon=True)
        t.start()
        _TIMING_WORKER = t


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


# 全局安全门面：限流 / 登录防爆破 / 请求校验 / 安全响应头 / 审计。
# 配置从 config.json 的 security 段读取，热更新（改配置后下一次请求即生效）。
_SEC_GUARD = security.SecurityGuard(None)
_SEC_CFG_STAMP: dict[str, object] = {"stamp": None}


def _sec() -> security.SecurityGuard:
    """取安全门面；配置变化时重建（mtime 感知，几乎零开销）。"""
    try:
        cfg = _cfg().get("security")
    except Exception:  # noqa: BLE001 - 配置读不出来时用默认值，不能挡住服务
        return _SEC_GUARD
    stamp = json.dumps(cfg, sort_keys=True, ensure_ascii=False) if cfg else ""
    if _SEC_CFG_STAMP["stamp"] != stamp:
        _SEC_GUARD.configure(cfg)
        _SEC_CFG_STAMP["stamp"] = stamp
    return _SEC_GUARD


def _apply_sec_headers(response, guard: security.SecurityGuard) -> None:
    """给响应补安全头。已存在的不覆盖（路由可自行定制）。"""
    try:
        for key, value in guard.security_headers().items():
            if key not in response.headers:
                response.headers[key] = value
    except Exception:  # noqa: BLE001
        pass


@app.middleware("http")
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
            verdict = security.check_request(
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


# ---------------- 全局状态 ----------------
logger = logging.getLogger("market_data.web")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                    datefmt="%H:%M:%S")

# 全局实时日志：内存环形缓冲 + 文件持久化，供「实时监控」常驻轮询。
# 与 per-job 日志（JobLogHandler，任务结束即固定）互补：跨任务保留最近 10000 行，
# 落盘文件超过 15M 时滚动清理，只留最近 10000 行（仍超限则继续剔除最旧行）。
LIVE_LOG_LIMIT = 10000
LIVE_LOG_MAX_BYTES = 15 * 1024 * 1024
LIVE_LOG_FILE = BASE_DIR / "output" / "live_monitor.log"
_live_logs: deque[dict] = deque(maxlen=LIVE_LOG_LIMIT)
_live_seq = itertools.count(1)
_live_lock = threading.RLock()
_live_loaded = False
_live_file_lines = 0


def _live_log_path() -> Path:
    p = Path(LIVE_LOG_FILE)
    p.parent.mkdir(parents=True, exist_ok=True)
    return p


def _load_live_logs() -> None:
    """首次使用时从文件恢复最近日志并续接序号；调用方需持有 _live_lock。"""
    global _live_loaded, _live_seq, _live_file_lines
    if _live_loaded:
        return
    p = _live_log_path()
    entries: list[dict] = []
    if p.exists():
        try:
            with p.open("r", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        entries.append(json.loads(line))
        except Exception:
            entries = []
        _live_file_lines = len(entries)
        entries = entries[-LIVE_LOG_LIMIT:]
        _live_logs.extend(entries)
    max_seq = max((int(e.get("seq", 0) or 0) for e in entries), default=0)
    _live_seq = itertools.count(max_seq + 1)
    _live_loaded = True


def _rotate_live_log(p: Path) -> None:
    """超过 10000 行或 15M 后重写为最近 10000 行；若仍超限，继续从最旧行剔除。"""
    global _live_file_lines
    try:
        with p.open("r", encoding="utf-8", errors="replace") as fh:
            lines = [ln for ln in fh.read().splitlines() if ln.strip()][-LIVE_LOG_LIMIT:]
        sizes = [len(ln.encode("utf-8")) + 1 for ln in lines]
        total = sum(sizes)
        drop = 0
        while total > LIVE_LOG_MAX_BYTES and drop < len(lines):
            total -= sizes[drop]
            drop += 1
        lines = lines[drop:]
        tmp = p.with_name(p.name + ".tmp")
        tmp.write_text(("\n".join(lines) + "\n") if lines else "", encoding="utf-8")
        os.replace(tmp, p)
        _live_file_lines = len(lines)
    except Exception:
        pass  # 日志滚动失败不影响采集主流程


def _append_live_log(entry: dict) -> None:
    global _live_file_lines
    with _live_lock:
        _load_live_logs()
        _live_logs.append(entry)
        p = _live_log_path()
        try:
            with p.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
            _live_file_lines += 1
            if _live_file_lines > LIVE_LOG_LIMIT or p.stat().st_size > LIVE_LOG_MAX_BYTES:
                _rotate_live_log(p)
        except Exception:
            pass  # 日志落盘失败不影响采集主流程


class LiveLogHandler(logging.Handler):
    """常驻 root 的 handler：把任意 logger/线程的记录写入缓冲与文件。"""

    def emit(self, record: logging.LogRecord):
        try:
            msg = record.getMessage()
        except Exception:
            msg = str(record.msg)
        # 必须先加载文件恢复序号，再取 seq；否则首次写入会被随后的重置覆盖。
        with _live_lock:
            _load_live_logs()
            entry = {
                "seq": next(_live_seq),
                "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "level": record.levelname,
                "message": msg,
            }
            _append_live_log(entry)


# 挂载一次到 root：所有子 logger 默认向 root 传播，覆盖 JobLogHandler 捕获不到的调度器日志。
_root_logger = logging.getLogger()
if not any(isinstance(h, LiveLogHandler) for h in _root_logger.handlers):
    _root_logger.addHandler(LiveLogHandler())

CONFIG_PATH = BASE_DIR / "config.json"

# ---- 配置内存缓存 -----------------------------------------------------------
# `load_config` 每次都要 open 文件 + json.load，且内部还会 init_schema、
# 读写 ETF/指数配置（多次 SQLite 往返），实测单次 1.08ms。它被几乎每个接口调用，
# 2 核机器上这直接吃掉了大半可用 TPS。
# 以 mtime + size 作为失效依据：配置只在保存时被改写，mtime 必然变化，
# 因此不会有「改了不生效」的问题（测试替换 config 文件同样会改变 mtime）。
_CFG_CACHE: dict[str, object] = {"mtime": None, "size": None, "data": None}
_CFG_LOCK = threading.RLock()


def _cfg() -> dict:
    try:
        st = CONFIG_PATH.stat()
        stamp = (st.st_mtime_ns, st.st_size)
    except OSError:
        # 配置文件缺失或不可读：退回原始实现，让上层拿到一致的报错
        return load_config(str(CONFIG_PATH))

    cached = _CFG_CACHE
    if cached["data"] is not None and cached["mtime"] == stamp:
        return cached["data"]  # type: ignore[return-value]

    with _CFG_LOCK:
        # 双重检查：并发首次加载时只真正读一次
        if _CFG_CACHE["data"] is not None and _CFG_CACHE["mtime"] == stamp:
            return _CFG_CACHE["data"]  # type: ignore[return-value]
        data = load_config(str(CONFIG_PATH))
        _CFG_CACHE.update({"mtime": stamp, "size": st.st_size, "data": data})
        return data


def _cfg_invalidate() -> None:
    """主动丢弃配置缓存（配置写入后调用，避免依赖 mtime 精度）。"""
    with _CFG_LOCK:
        _CFG_CACHE.update({"mtime": None, "size": None, "data": None})


def _scheduler_cfg() -> dict:
    """调度配置唯一真相源：SQLite scheduler_config；config.json 仅作首次种子与镜像。

    SQLite 无记录时用 config.json 的 scheduler 段作为种子；用户在界面保存后写入 SQLite，
    调度器/接口/看板均从此处读取，做到"改了立即生效、重启不丢、前端不硬编码"。
    """
    cfg = _cfg()
    seed = cfg.get("scheduler", {}) or {}
    db_path = _db_path(cfg)
    if not db_path:
        return dict(seed)
    return storage.get_scheduler_config(db_path, seed)


def _scheduler_cfg_view() -> dict:
    """调度配置对外视图：配置值 + 有效编排步骤 + 下次运行 + 真实调度历史。"""
    cfg = _scheduler_cfg()
    db_path = _db_path(_cfg())
    history = storage.scheduled_run_history(db_path) if db_path else []
    flow = _resolve_flow(cfg)
    return {
        "enabled": bool(cfg.get("enabled")),
        "time": cfg.get("time", "08:30"),
        "run_type": cfg.get("run_type", "full"),
        "pipeline": cfg.get("pipeline", "collect_process"),
        "flow": flow,
        "flow_summary": " → ".join(
            FLOW_STAGES.get(s["stage"], {}).get("name", s["stage"]) for s in flow),
        "catch_up_minutes": int(cfg.get("catch_up_minutes", 30) or 0),
        "repeat_minutes": int(cfg.get("repeat_minutes", 30) or 0),
        "stages": [{"stage": k, "name": v["name"], "desc": v["desc"],
                    "category": v["category"]} for k, v in FLOW_STAGES.items()],
        "presets": [{"key": k, "label": PIPELINE_LABELS[k], "stages": v}
                    for k, v in PIPELINE_PRESETS.items()],
        "macro_lookback_months": int(cfg.get("macro_lookback_months", 2)),
        "next_run": scheduler.next_run(),
        "history": history,
    }


def _history_path(config: dict) -> Path:
    return BASE_DIR / config.get("monitor", {}).get(
        "history_file", "output/monitor/interface_runs.jsonl"
    )


def _db_path(config: dict) -> Path | None:
    if config.get("storage", {}).get("backend", "sqlite") != "sqlite":
        return None
    return storage.db_path(config, BASE_DIR)


def _save_config(cfg: dict) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")


_NAME_MAP_TTL = 600           # 内存缓存 10 分钟
_NAME_MAP_REFRESH_SEC = 6 * 3600   # 落库快照超过 6 小时则后台刷新
_NAME_MAP_RETRY_SEC = 300     # 刷新失败后 5 分钟内不再重试，防止并发请求把外网拉爆
_name_map_state: dict = {"at": 0.0, "map": None, "refreshing": False, "failed_at": 0.0}


def _fund_name_map() -> dict[str, str]:
    """ETF 代码 → 名称，落库快照优先，过期后台刷新，请求线程绝不联网。

    历史实现每刷新一次页面都现拉东方财富全量 ETF 列表（16 页，约 20 秒），
    直接把首屏拖死。名称是慢变属性，落库 + 后台刷新完全够用。
    """
    cfg = _cfg()
    db = _db_path(cfg)
    now = time.time()
    if _name_map_state["map"] is not None and now - _name_map_state["at"] < _NAME_MAP_TTL:
        return _name_map_state["map"]

    stored: dict[str, str] = {}
    stale = True
    if db:
        try:
            raw = storage.get_meta(db, "etf_name_map")
            if raw:
                loaded = json.loads(raw)
                if isinstance(loaded, dict):
                    stored = {str(k): str(v) for k, v in loaded.items()}
            updated = float(storage.get_meta(db, "etf_name_map_at", "0") or 0)
            stale = (now - updated) > _NAME_MAP_REFRESH_SEC
        except Exception as exc:  # noqa: BLE001 - 快照坏了就当没有，别影响页面
            logger.debug("读取 ETF 名称快照失败：%s", exc)
            stored, stale = {}, True

    _name_map_state["map"] = stored
    _name_map_state["at"] = now
    retry_ok = (now - float(_name_map_state.get("failed_at") or 0)) > _NAME_MAP_RETRY_SEC
    if stale and not _name_map_state["refreshing"] and retry_ok:
        # 必须在启动线程前置位：并发请求同时进入时，若等到线程体里才置位，
        # 会重复拉起十几个「16 页全量 ETF 列表」任务，把服务线程和外网都拖死。
        _name_map_state["refreshing"] = True
        _refresh_fund_name_map(db)
    return stored


def _refresh_fund_name_map(db) -> None:
    """后台线程刷新名称快照；失败不影响任何请求，下次访问再试。"""

    def _work():
        try:
            mapping = get_fund_name_map()
            if mapping:
                if db:
                    storage.set_meta(db, "etf_name_map",
                                     json.dumps(mapping, ensure_ascii=False))
                    storage.set_meta(db, "etf_name_map_at", str(time.time()))
                _name_map_state["map"] = mapping
                _name_map_state["at"] = time.time()
                _name_map_state["failed_at"] = 0.0
                logger.info("ETF 名称映射已刷新：%d 条", len(mapping))
        except Exception as exc:  # noqa: BLE001
            _name_map_state["failed_at"] = time.time()
            logger.debug("ETF 名称映射后台刷新失败：%s", exc)
        finally:
            _name_map_state["refreshing"] = False

    threading.Thread(target=_work, daemon=True, name="etf-name-map").start()


def _display_etf_name_full(code, name, full_map: dict | None = None) -> str:
    """展示用 ETF 名称：优先完整中文名，修复历史简称/截断名。

    数据源 etf_observation / config.names 历史上存过场内简称（50ETF、HS300ETF）
    与 7 字截断名（中证1000ETF华），看板/配置页直接展示会看不懂是哪个基金。
    etf_name_map 存有完整中文名且覆盖全部配置标的，展示层统一用它补全；
    仅在映射缺失或映射值更短时保留调用方传入的名称（兼容用户自定义长名）。
    """
    c = str(code).zfill(6)
    current = str(name or "").strip()
    full = str((full_map or {}).get(c, "") or "").strip()
    if full and len(full) >= len(current):
        return full
    return current or c


def _fill_etf_display_names(df):
    """给采集数据明细的 DataFrame 补上完整中文名（只改展示副本，不动原数据）。"""
    if df is None or df.empty or "基金简称" not in df.columns:
        return df
    full_map = _fund_name_map()
    if not full_map:
        return df
    out = df.copy()
    if "基金代码" in out.columns:
        codes = out["基金代码"].astype(str).str.zfill(6)
        names = out["基金简称"]
        out["基金简称"] = [
            _display_etf_name_full(code, name, full_map)
            for code, name in zip(codes, names)
        ]
    return out


def _etf_config_view() -> dict:
    cfg = _cfg()
    db_path = _db_path(cfg)
    etf = storage.get_etf_config(db_path, cfg.get("etf", {})) if db_path else cfg.get("etf", {})
    codes = [str(c).strip().zfill(6) for c in etf.get("codes", []) if str(c).strip()]
    dynamic_names = _fund_name_map()
    # 配置中持久化的名称优先，动态行情名称兜底（新增标的的名称由表单写入 SQLite）
    stored_names = {str(k).zfill(6): str(v) for k, v in (etf.get("names") or {}).items()}
    name_map = {**dynamic_names, **stored_names}
    listing = {str(k).zfill(6): v for k, v in (etf.get("listing_dates") or {}).items()}
    tag_map = {
        str(k).zfill(6): [t for t in (v if isinstance(v, list) else str(v).split(",")) if t]
        for k, v in (etf.get("tags") or {}).items()
    }
    items = [{
        "code": c,
        "name": _display_etf_name_full(c, name_map.get(c, ""), dynamic_names),
        "listing_date": listing.get(c, ""),
        "tags": tag_map.get(c, []),
    } for c in codes]
    return {
        "codes": codes,
        "items": items,
        "names": stored_names,
        "tags": tag_map,
        "tag_options": ETF_TAG_OPTIONS,
        "start_date": etf.get("start_date", ""),
        "end_date": etf.get("end_date", ""),
        "default_trade_days": etf.get("default_trade_days", storage.DEFAULT_ETF_CONFIG["default_trade_days"]),
    }


def _etf_tag_map() -> dict[str, str]:
    cfg = _cfg()
    db = _db_path(cfg)
    etf = storage.get_etf_config(db, cfg.get("etf", {})) if db else cfg.get("etf", {})
    out = {}
    for code, tags in (etf.get("tags") or {}).items():
        if isinstance(tags, list):
            out[str(code).zfill(6)] = "、".join(str(t) for t in tags if t)
        elif tags:
            out[str(code).zfill(6)] = str(tags)
    return out


def _attach_etf_tags(df: pd.DataFrame) -> pd.DataFrame:
    if df is None or df.empty or "基金代码" not in df.columns or "标签" in df.columns:
        return df
    out = df.copy()
    tag_map = _etf_tag_map()
    out.insert(2, "标签", out["基金代码"].astype(str).map(lambda c: tag_map.get(c, "")))
    return out


def _index_config_view() -> dict:
    cfg = _cfg()
    db_path = _db_path(cfg)
    idx = storage.get_index_config(db_path, cfg.get("index", {})) if db_path else cfg.get("index", {})
    codes = [str(c).strip().zfill(6) for c in idx.get("codes", []) if str(c).strip()]
    name_map = {it["code"]: it["name"] for it in index_catalog()}
    items = [{"code": c, "name": name_map.get(c, "")} for c in codes]
    return {
        "codes": codes,
        "items": items,
        "start_date": idx.get("start_date", ""),
        "end_date": idx.get("end_date", ""),
        "lookback_days": idx.get("lookback_days", storage.DEFAULT_INDEX_CONFIG["lookback_days"]),
    }


# ---------------- 任务中心（采集任务 / 数据处理任务） ----------------
# 统一入口：排队 → 串行执行 → 落库留痕。原先的内存 job 字典已由 task_run 表替代，
# /api/jobs 仍保留（前端实时日志轮询在用），只是数据来源换成了任务表。
TASK_CENTER = TaskCenter.instance(lambda: _db_path(_cfg()))


def _post_task_hooks() -> None:
    """任务结束后的统一收尾：看板缓存失效 + DWS 补齐水位（未变更时是空操作）。"""
    _invalidate_dash_cache()
    try:
        from processors import dw as dw_etl

        dw_path = _db_path(_cfg())
        if dw_path:
            dw_etl.refresh_dws(dw_path)
    except Exception as exc:  # noqa: BLE001 - ETL 失败不影响任务结果，读取侧会回退
        logger.warning("任务结束后刷新 DWS 失败：%s", exc)


def _submit(kind: str, func, *, name: str = "", params: dict | None = None,
            trigger: str = "manual") -> str:
    """提交一个任务并立即返回任务 ID（排队执行，不再因忙直接拒绝）。"""

    def runner(_handle):
        try:
            return func()
        finally:
            _post_task_hooks()

    spec = TaskSpec(kind=kind, params=dict(params or {}), trigger=trigger,
                    name=name, runner=runner)
    task_id = TASK_CENTER.submit(spec)
    logger.info("已提交任务 %s：%s（触发=%s）", task_id, spec.display_name, trigger)
    return task_id


def _submit_runner(kind: str, runner, *, name: str = "", params: dict | None = None,
                   trigger: str = "manual") -> str:
    """提交需要感知取消/进度的任务（runner 接收 TaskHandle）。"""

    def wrapped(handle):
        try:
            return runner(handle)
        finally:
            _post_task_hooks()

    spec = TaskSpec(kind=kind, params=dict(params or {}), trigger=trigger,
                    name=name, runner=wrapped)
    task_id = TASK_CENTER.submit(spec)
    logger.info("已提交任务 %s：%s（触发=%s）", task_id, spec.display_name, trigger)
    return task_id


def _recompute_derived(config: dict, trigger: str = "手动",
                       month: str | None = None, code: str | None = None,
                       run_id: str | None = None) -> int:
    """按现有宏观观测重算宏观指标并写入 SQLite。

    三种模式（优先级从高到低）：
      - run_id 给定（定时调度步骤 6/6）：增量模式。只读取本次采集写入的宏观
        变更范围，推导受影响的派生 (指标, 月份)，仅计算这些行并按 biz_key 幂等
        upsert，不删全表、不对全量历史重复计算。派生表为空（首次）时回退全量。
      - month/code 指定（手动兜底）：局部重算，仅计算目标子集按 biz_key 覆盖。
      - 两者皆空（手动全量）：全量重算并整表替换，清理陈旧口径行。
    """
    from processors.derived import incremental_targets

    db = _db_path(config)
    if not db:
        logger.warning("【数据处理】未配置 SQLite，跳过宏观指标重算")
        return 0

    # ---- 增量模式：定时调度随采集触发 ----
    if run_id:
        changed_codes, changed_months = storage.read_macro_changes_by_run(db, run_id)
        if not changed_codes or not changed_months:
            logger.info("【数据处理】%s派生增量重算：本次 run_id=%s 无宏观数据写入，跳过",
                        trigger, run_id)
            return 0
        target_codes, target_months = incremental_targets(changed_codes, changed_months)
        if not target_codes or not target_months:
            logger.info("【数据处理】%s派生增量重算：无受影响宏观指标，跳过", trigger)
            return 0
        # 派生表为空（如首次部署）时需全量建立基线，否则增量会留下历史空洞
        existing = storage.read_derived(db)
        if existing.empty:
            logger.info("【数据处理】%s派生表为空，增量重算回退为全量建立基线", trigger)
            _, macro_df = storage.read_macro(db, limit=None)
            result = compute_derived(macro_df)
            n = storage.replace_derived(db, result)
            logger.info("【数据处理】%s触发宏观指标全量重算（基线）：%d 行", trigger, n)
            return n
        _, macro_df = storage.read_macro(db, limit=None)
        result = compute_derived(macro_df, target_codes=target_codes,
                                 target_months=target_months)
        n = storage.upsert_derived(db, result)
        logger.info(
            "【数据处理】%s触发宏观指标【增量】重算：本次变更 %d 个原始指标/%d 个月份，"
            "映射为 %d 项宏观指标/%d 个目标月份，写入 %d 行（按业务键覆盖，未删全表）",
            trigger, len(changed_codes), len(changed_months),
            len(target_codes), len(target_months), n,
        )
        return n

    # ---- 手动模式：局部 / 全量（保持原逻辑）----
    _, macro_df = storage.read_macro(db, limit=None)
    partial = bool(month or code)
    result = compute_derived(macro_df, month=month, only_code=code)
    if partial:
        n = storage.upsert_derived(db, result)
        scope = f"月份={month or '全部'}/指标={code or '全部'}"
        logger.info("【数据处理】%s触发宏观指标局部重算（%s）：%d 行（按业务键覆盖）", trigger, scope, n)
    else:
        n = storage.replace_derived(db, result)
        logger.info("【数据处理】%s触发宏观指标重算：%d 行（全量替换，已清理陈旧口径行）", trigger, n)
    return n


def _recompute_trade(config: dict, trigger: str = "手动", run_id: str | None = None,
                     trade_date: str | None = None, full: bool = False) -> int:
    """从交易原始表重算 11 指标写入 trade_observation。

    - run_id 给定（定时调度）：增量重算本次写入的交易日
    - trade_date 指定（手动按日）：只重算该交易日（upsert 覆盖）
    - 全参省略：全量重算并替换整表
    """
    db = _db_path(config)
    if not db:
        logger.warning("【交易计算】未配置 SQLite，跳过")
        return 0
    if trade_date:
        from datetime import datetime as _dt
        ex = storage.read_trade_raw(db, "exchange", trade_date, trade_date)
        mg = storage.read_trade_raw(db, "margin", trade_date, trade_date)
        snap = storage.read_trade_raw(db, "snapshot", trade_date, trade_date)
        br = storage.read_trade_raw(db, "breadth", trade_date, trade_date)
        cg = storage.read_trade_raw(db, "congestion", trade_date, trade_date)
        rp = storage.read_trade_raw(db, "risk_premium", trade_date, trade_date)
        rec = trade_calc.compute_trade(
            ex.iloc[0].to_dict() if not ex.empty else None,
            mg.iloc[0].to_dict() if not mg.empty else None,
            snap, trade_calc._load_policy(config), trade_date,
            br.iloc[0].to_dict() if not br.empty else None,
            cg.iloc[0].to_dict() if not cg.empty else None,
            rp.iloc[0].to_dict() if not rp.empty else None,
        )
        rec["computed_at"] = _dt.now().strftime("%Y-%m-%d %H:%M:%S")
        n = storage.upsert_trade(db, pd.DataFrame([rec]), "")
        logger.info("【交易计算】%s按日重算 %s：%d 行", trigger, trade_date, n)
        return n
    n = trade_calc.recompute_trade(db, config=config, run_id=run_id, full=full)
    logger.info("【交易计算】%s重算完成：%d 个交易日", trigger, n)
    return n


def _do_collect(macro_only: bool = False, etf_only: bool = False,
                index_only: bool = False, start: str | None = None,
                end: str | None = None, trigger: str = "Web") -> str:
    config = _cfg()
    db_path = _db_path(config)
    monitor = Monitor(MAIN_BASE, run_type="full", history_path=_history_path(config),
                      db_path=db_path)
    tag = f"【{trigger}】"
    label = "仅宏观" if macro_only else ("仅 ETF" if etf_only else ("仅指数" if index_only else "全量"))
    if start or end:
        label += f"（{start or '起始默认'} ~ {end or '结束默认'}）"
    logger.info("%s步骤 3/5 开始采集：%s | 本次 run_id=%s | 存储=%s",
                tag, label, monitor.run_id, db_path or "文件模式（已弃用）")
    macro_df, etf_df, index_df = _collect(
        config, monitor, macro_only=macro_only, etf_only=etf_only, index_only=index_only,
        start_date=start, end_date=end,
        # 定时调度下宏观固定只更新当月一期；手动/接口采集保持原有区间语义
        macro_current_month=(trigger == "定时调度"),
    )
    # SQLite 按业务键 upsert；空 DataFrame 不会覆盖库中已有数据
    logger.info("%s步骤 4/5 写入存储：宏观 %d 行 / ETF %d 行 / 指数 %d 行（按业务键幂等 upsert）",
                tag, len(macro_df), len(etf_df), len(index_df))
    _finish(monitor, macro_df, etf_df, config, monitor.run_id, index_df)
    failed = sum(1 for r in monitor.records if r["status"] == "failed")
    if db_path:
        counts = storage.status_counts(db_path)
        summary = (f"SQLite 已更新：宏观 {counts['macro_rows']} 行 / ETF {counts['etf_rows']} 行 / "
                   f"指数 {counts['index_rows']} 行，接口失败 {failed} 次")
    else:
        summary = (f"宏观 {len(macro_df)} 行 / ETF {len(etf_df)} 行 / "
                   f"指数 {len(index_df)} 行，接口失败 {failed} 次")
    logger.info("%s步骤 5/5 采集完成：%s", tag, summary)
    if trigger == "定时调度":
        # 宏观指标随定时任务完成后重算；改为增量模式：只重算本次采集写入数据
        # 所影响的宏观指标与月份，不再每次都全量重算并替换整表。
        try:
            n = _recompute_derived(config, trigger="定时调度", run_id=monitor.run_id)
            logger.info("%s步骤 6/6 宏观指标定时增量重算完成：%d 行", tag, n)
        except Exception as exc:
            logger.warning("%s宏观指标定时增量重算失败：%s", tag, exc)
        # 交易原始数据随定时任务采集并重算（仅全量触发时；四类数据并行接入）
        if not (macro_only or etf_only or index_only):
            try:
                tmon = Monitor(MAIN_BASE, run_type="scheduled", history_path=_history_path(config),
                               db_path=db_path)
                traw = collect_trade_raw(config, tmon)
                _finish_trade(tmon, traw, config)
                tn = _recompute_trade(config, trigger="定时调度", run_id=tmon.run_id, full=True)
                logger.info("%s步骤 6/6 交易原始采集+计算完成：%d 个交易日", tag, tn)
            except Exception as exc:
                logger.warning("%s交易采集/计算失败：%s", tag, exc)
    return summary


def _do_collect_trade(sources: list[str] | None = None, start: str | None = None,
                      end: str | None = None, trigger: str = "Web",
                      run_type: str = "interface") -> str:
    """采集交易原始数据（只落库），供 Web 后台任务与定时编排调用。"""
    config = _cfg()
    db_path = _db_path(config)
    monitor = Monitor(MAIN_BASE, run_type=run_type, history_path=_history_path(config),
                      db_path=db_path)
    tag = f"【{trigger}】"
    logger.info("%s交易原始采集开始：源=%s | 区间=%s~%s", tag,
                sources or "全部", start or "默认", end or "默认")
    raw = collect_trade_raw(config, monitor, start_date=start, end_date=end, sources=sources)
    written = _finish_trade(monitor, raw, config)
    failed = sum(1 for r in monitor.records if r["status"] == "failed")
    summary = (f"交易原始落库：交易所 {written.get('exchange', 0)} / 两融 {written.get('margin', 0)} / "
               f"快照 {written.get('snapshot', 0)} / 涨跌家数 {written.get('breadth', 0)} / "
               f"成交集中度 {written.get('congestion', 0)} / 风险溢价 {written.get('risk_premium', 0)} 行，"
               f"接口失败 {failed} 次。请到数据处理·交易 Tab 计算。")
    logger.info("%s交易采集完成：%s", tag, summary)
    return summary


def _do_process_batch(handle=None) -> str:
    """数据处理批任务：宏观指标全量重算 → 交易指标全量重算 → 数仓分层重建。

    供定时调度 pipeline=process_only 使用，也可在任务中心手动执行，用于「数据修好但
    派生/汇总层没跟上」的兜底修复。全部按业务键幂等覆盖，不删除任何采集原数据。
    """
    if handle:
        handle.check()
    logger.info("【数据处理任务】步骤 1/3 开始：宏观指标全量重算")
    derived_rows = _recompute_derived(_cfg(), trigger="数据处理任务")
    logger.info("【数据处理任务】步骤 1/3 完成：宏观指标 %d 行", derived_rows)

    if handle:
        handle.check()
    logger.info("【数据处理任务】步骤 2/3 开始：交易指标全量重算")
    trade_rows = _recompute_trade(_cfg(), trigger="数据处理任务", full=True)
    logger.info("【数据处理任务】步骤 2/3 完成：交易指标 %d 行", trade_rows)

    from processors import dw as dw_etl

    if handle:
        handle.check()
    logger.info("【数据处理任务】步骤 3/3 开始：数仓分层重建")
    result = dw_etl.rebuild_all(_require_db(_cfg()))
    logger.info("【数据处理任务】步骤 3/3 完成：DWS %d 行，快照清理 %d 份",
                result["dws"]["rows"], result["ads_cleared"])
    return (f"宏观指标 {derived_rows} 行 / 交易指标 {trade_rows} 行 / "
            f"DWS {result['dws']['rows']} 行")


# ---------------- 任务编排 ----------------
# 「编排」= 把一次调度拆成有顺序、有失败策略的步骤（stage），由一个编排任务串行执行。
# 与「批任务」的区别：批任务是固定的三段处理，编排可以选步骤、改顺序、定失败策略，
# 且每步的状态单独落库（task_run.steps），在任务详情里能看出卡在哪一步。
FLOW_STAGES: dict[str, dict] = {
    "collect": {
        "name": "数据采集", "category": CATEGORY_COLLECT,
        "desc": "按采集范围抓取宏观 / ETF / 指数与交易原始数据（full/trade 含交易），按业务键幂等写库",
    },
    "derived": {
        "name": "宏观指标重算", "category": CATEGORY_PROCESS,
        "desc": "由原始宏观观测推导宏观指标（依赖采集结果）",
    },
    "trade": {
        "name": "交易指标重算", "category": CATEGORY_PROCESS,
        "desc": "由交易原始数据计算 11 项衍生指标",
    },
    "dw": {
        "name": "数仓分层重建", "category": CATEGORY_PROCESS,
        "desc": "刷新 DWS 明细汇总层与 ADS 看板快照",
    },
}

# 编排模板：顺序即执行顺序
PIPELINE_PRESETS: dict[str, list[str]] = {
    "collect_process": ["collect", "derived", "trade", "dw"],
    "collect_only": ["collect"],
    "process_only": ["derived", "trade", "dw"],
    "custom": [],
}
PIPELINE_LABELS = {
    "collect_process": "采集 + 处理（推荐）",
    "collect_only": "仅采集",
    "process_only": "仅数据处理",
    "custom": "自定义编排",
}
ON_ERROR_VALUES = ("stop", "continue")
# 采集范围（任务调度 run_type）：只约束宏观/ETF/指数三类采集；
# 交易采集在编排里由独立步骤 collect_trade 承担，是否执行由范围决定：
# full/trade 采交易，macro/etf/index 不采交易。
RUN_TYPES = ("full", "macro", "etf", "index", "trade")


def _normalize_flow(raw) -> list[dict]:
    """校验并归一化自定义编排步骤：去重、去非法、补默认失败策略。

    步骤重复没有意义（同一阶段跑两遍只会重复计算），这里按首次出现保留，
    顺序即用户配置的顺序。
    """
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError("flow 应为步骤数组")
    out, seen = [], set()
    for item in raw:
        if isinstance(item, str):
            stage, on_error, params = item, "stop", {}
        elif isinstance(item, dict):
            stage = str(item.get("stage") or "")
            on_error = str(item.get("on_error") or "stop")
            params = item.get("params") if isinstance(item.get("params"), dict) else {}
        else:
            raise ValueError("flow 的每个步骤应为 {stage, on_error} 或步骤名")
        if stage not in FLOW_STAGES:
            raise ValueError(f"未知编排步骤：{stage}（可选 {', '.join(FLOW_STAGES)}）")
        if on_error not in ON_ERROR_VALUES:
            raise ValueError(f"on_error 应为 stop / continue：{stage}")
        if stage in seen:
            continue
        seen.add(stage)
        out.append({"stage": stage, "on_error": on_error, "params": params})
    return out


def _resolve_flow(cfg: dict | None = None) -> list[dict]:
    """把配置解析成实际要执行的步骤列表；配置不可用时回退默认模板。"""
    cfg = cfg if cfg is not None else _scheduler_cfg()
    pipeline = cfg.get("pipeline") or "collect_process"
    if pipeline == "custom":
        try:
            steps = _normalize_flow(cfg.get("flow") or [])
        except ValueError:
            steps = []
    else:
        steps = [{"stage": s, "on_error": "stop", "params": {}}
                 for s in PIPELINE_PRESETS.get(pipeline, [])]
    if not steps:
        steps = [{"stage": s, "on_error": "stop", "params": {}}
                 for s in PIPELINE_PRESETS["collect_process"]]
    return steps


def _flow_runners() -> dict:
    """阶段名 -> 执行函数；params 为该步的参数，handle 用于取消检查与进度。"""

    def _collect_stage(params: dict, handle) -> str:
        # 数据采集一步涵盖宏观 / ETF / 指数 + 交易原始采集。
        # 采集范围：full=四类全采；trade=仅交易；macro/etf/index=只采对应一类、不采交易。
        # 手动编排任务（params 未带 run_type）按四类全采，保持合并前「collect + collect_trade」的等效行为。
        run_type = str(params.get("run_type") or _scheduler_cfg().get("run_type", "full"))
        scheduled = "run_type" in params
        parts = []
        if not (scheduled and run_type == "trade"):
            parts.append(_do_collect(
                macro_only=(run_type == "macro"), etf_only=(run_type == "etf"),
                index_only=(run_type == "index"), trigger="定时编排",
            ))
        else:
            parts.append("采集范围=仅交易，跳过宏观/ETF/指数")
        if not (scheduled and run_type in ("macro", "etf", "index")):
            parts.append(_do_collect_trade(
                sources=params.get("sources") or None, trigger="定时编排", run_type="scheduled"))
        else:
            parts.append(f"采集范围={run_type}，本次不采交易")
        return "；".join(parts)

    def _derived_stage(params: dict, handle) -> str:
        n = _recompute_derived(_cfg(), trigger="定时编排")
        return f"宏观指标 {n} 行"

    def _trade_stage(params: dict, handle) -> str:
        n = _recompute_trade(_cfg(), trigger="定时编排", full=True)
        return f"交易指标 {n} 行"

    def _dw_stage(params: dict, handle) -> str:
        from processors import dw as dw_etl

        result = dw_etl.rebuild_all(_require_db(_cfg()))
        return f"DWS {result['dws']['rows']} 行 / 清理快照 {result['ads_cleared']} 份"

    return {"collect": _collect_stage, "derived": _derived_stage,
            "trade": _trade_stage, "dw": _dw_stage}


def _do_orchestration(handle) -> str:
    """编排任务执行体：按顺序跑步骤，逐步落库状态，按 on_error 决定是否中断。"""
    run_type = handle.params.get("run_type")
    steps = [dict(s) for s in (handle.params.get("steps") or _resolve_flow())]
    if run_type:
        # 采集范围由任务级参数下发，单步显式配置优先
        for s in steps:
            s["params"] = {"run_type": run_type, **(s.get("params") or {})}
    runners = _flow_runners()
    state = [{
        "stage": s["stage"],
        "name": FLOW_STAGES.get(s["stage"], {}).get("name", s["stage"]),
        "on_error": s.get("on_error", "stop"),
        "status": "pending", "start_at": "", "end_at": "",
        "duration_ms": None, "result": "", "error": "",
    } for s in steps]
    handle.set_steps(state)

    total = len(steps)
    for idx, step in enumerate(steps):
        stage = step["stage"]
        runner = runners.get(stage)
        if runner is None:
            state[idx]["status"] = "skipped"
            state[idx]["error"] = "未知步骤，已跳过"
            handle.set_steps(state)
            continue
        handle.check()
        state[idx]["status"] = "running"
        state[idx]["start_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        handle.set_steps(state)
        started = time.perf_counter()
        logger.info("【任务编排】第 %d/%d 步「%s」开始", idx + 1, total, state[idx]["name"])
        try:
            text = runner(step.get("params") or {}, handle)
            state[idx]["status"] = "success"
            state[idx]["result"] = text or ""
            logger.info("【任务编排】第 %d/%d 步「%s」完成：%s",
                        idx + 1, total, state[idx]["name"], text)
        except TaskCancelled:
            state[idx]["status"] = "cancelled"
            state[idx]["end_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            handle.set_steps(state)
            raise
        except Exception as exc:  # noqa: BLE001 - 单步失败要留痕，再按策略决定是否继续
            state[idx]["status"] = "failed"
            state[idx]["error"] = f"{type(exc).__name__}: {exc}"
            logger.warning("【任务编排】第 %d/%d 步「%s」失败：%s",
                           idx + 1, total, state[idx]["name"], state[idx]["error"])
            state[idx]["end_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            state[idx]["duration_ms"] = int((time.perf_counter() - started) * 1000)
            if step.get("on_error", "stop") != "continue":
                for rest in state[idx + 1:]:
                    rest["status"] = "skipped"
                    rest["error"] = "前序步骤失败，已中止"
                handle.set_steps(state)
                raise
            handle.set_steps(state)
            continue
        state[idx]["end_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        state[idx]["duration_ms"] = int((time.perf_counter() - started) * 1000)
        handle.set_steps(state)

    done = sum(1 for s in state if s["status"] == "success")
    failed = [s["name"] for s in state if s["status"] == "failed"]
    summary = f"编排 {total} 步：成功 {done} 步"
    if failed:
        summary += f"，失败 {len(failed)} 步（{'、'.join(failed)}）"
    return summary


def _do_retry() -> str:
    from main import _retry_failed
    config = _cfg()
    logger.info("Web 触发失败接口重跑")
    code = _retry_failed(config, config.get("monitor", {}))
    return "重跑完成" if code == 0 else "重跑后仍有失败接口"


def _do_retry_task(task_id: str) -> str:
    """按任务ID重跑单条失败任务（来自监控失败明细）。"""
    from main import _retry_failed
    config = _cfg()
    db_path = _db_path(config)
    monitor = Monitor(MAIN_BASE, run_type="retry", history_path=_history_path(config),
                      db_path=db_path)
    history = Monitor.load(_history_path(config), db_path)
    task = monitor.find_failed_task(task_id, history)
    if not task:
        return f"未找到任务ID={task_id} 的失败记录，可能已被清理或已重跑成功"
    logger.info("Web 触发单条失败重跑：%s / %s（%s，%s）",
                task_id, task["interface_name"], task["failed_date"],
                format_failure_detail(task))
    code = _retry_failed(config, config.get("monitor", {}), tasks=[task])
    return "单条重跑完成" if code == 0 else "单条重跑后仍有失败接口"


def _do_collect_interface(category: str, codes: list[str],
                          start: str | None, end: str | None) -> str:
    config = _cfg()
    return collect_interface(config, category, codes, start, end)


# ---------------- 数据读取 ----------------
def _read_csv(kind: str) -> pd.DataFrame:
    """兼容旧调用名：从 SQLite 主存储读取当前全量业务数据。"""
    config = _cfg()
    db_path = _db_path(config)
    if not db_path:
        from main import _latest_csv
        path = _latest_csv(kind, config)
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


# ---------------- 定时调度 ----------------
class Scheduler:
    def __init__(self):
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._last_triggered: str | None = None
        self._last_triggered_at: datetime | None = None
        # 可管理定时任务各自的触发记忆：{任务名: 最近触发时刻}。
        # 与 DB 留痕双保险，防止同一分钟内轮询多次重复提交（DB 写失败时尤其重要）。
        self._task_last_at: dict[str, datetime] = {}

    @staticmethod
    def _cooldown_minutes(cfg: dict) -> int:
        """触发后冷却分钟数；0 表示保留旧的「每天仅一次」语义。"""
        try:
            return max(0, int(cfg.get("repeat_minutes", 30) or 0))
        except (ValueError, TypeError):
            return 30

    def _should_skip_by_cooldown(self, now: datetime, cfg: dict):
        """返回本轮是否因调度去重/冷却而跳过。

        repeat_minutes=0：保持每天仅一次，内存标记 + task_run 留痕双重判断。
        repeat_minutes>0：在补跑窗口内可重复触发，但两次至少间隔冷却分钟数；
        内存没有精确时刻时回退到 task_run 最近一次调度留痕，跨重启也不会立刻重复。
        """
        day = now.strftime("%Y-%m-%d")
        repeat_min = self._cooldown_minutes(cfg)

        last_at = self._last_triggered_at
        if last_at is not None and last_at.strftime("%Y-%m-%d") != day:
            last_at = None
        if last_at is None:
            stored = TASK_CENTER.last_scheduled_at(day)
            if stored:
                try:
                    last_at = datetime.strptime(stored, "%Y-%m-%d %H:%M:%S")
                except (ValueError, TypeError):
                    last_at = None

        if repeat_min == 0:
            blocked = self._last_triggered == day or TASK_CENTER.scheduled_today(day)
            return blocked, ("今日已触发过，跳过（每天仅一次）" if blocked else ""), ("already-once" if blocked else ""), last_at

        if last_at is None:
            return False, "", "", None
        elapsed = (now - last_at).total_seconds() / 60
        blocked = elapsed < repeat_min
        if not blocked:
            return False, "", "", last_at
        reason = f"距上次触发仅 {elapsed:.0f} 分钟 < 冷却 {repeat_min} 分钟，跳过"
        key = f"already:{repeat_min}:{last_at:%H:%M}"
        return True, reason, key, last_at

    def _tick_scheduled_tasks(self, now: datetime) -> None:
        """逐条检查可管理的定时任务，到点且过冷却后各自提交一个独立任务。

        与主调度互不干扰：主调度跑整条编排；这里每条记录按自己的时刻/类型/参数
        触发任务中心的一个任务。冷却按任务名独立判定（跨重启看 task_run 留痕）。
        """
        db = _db_path(_cfg())
        if not db:
            return
        try:
            tasks = storage.list_scheduled_tasks(db)
        except Exception as exc:  # noqa: BLE001 - 查询失败下一轮再试
            logger.warning("【定时调度】读取定时任务清单失败：%s", exc)
            return
        day = now.strftime("%Y-%m-%d")
        for task in tasks:
            if not task.get("enabled"):
                continue
            try:
                due_at = datetime.combine(
                    now.date(), datetime.strptime(task["time"], "%H:%M").time())
            except (ValueError, TypeError, KeyError):
                logger.warning("【定时调度】任务 %s 时刻非法，跳过：%s",
                               task.get("name"), task.get("time"))
                continue
            late_min = (now - due_at).total_seconds() / 60
            if late_min < 0:
                continue
            catch_up = int(task.get("catch_up_minutes") or 0)
            if late_min > catch_up:
                continue

            name = task["name"]
            repeat_min = int(task.get("repeat_minutes") or 0)
            # 内存记忆优先（同进程精确），跨进程重启回退到 task_run 留痕
            last_at = self._task_last_at.get(name)
            if last_at is not None and last_at.strftime("%Y-%m-%d") != day:
                last_at = None
            if last_at is None:
                stored = TASK_CENTER.last_scheduled_at(day, name=name)
                if stored:
                    try:
                        last_at = datetime.strptime(stored, "%Y-%m-%d %H:%M:%S")
                    except (ValueError, TypeError):
                        last_at = None
            if repeat_min == 0:
                if last_at is not None or TASK_CENTER.scheduled_today(day, name=name):
                    continue
            elif last_at is not None:
                elapsed = (now - last_at).total_seconds() / 60
                if elapsed < repeat_min:
                    continue

            kind = task["kind"]
            try:
                runner, _task_name, params = _build_task_runner(kind, task.get("params") or {})
            except ValueError as exc:
                logger.warning("【定时调度】任务 %s 类型不可执行：%s", name, exc)
                continue
            try:
                task_id = _submit_runner(
                    kind, runner, name=name, params=params, trigger="schedule")
                self._task_last_at[name] = now
                logger.info("【定时调度】任务 %s 已触发：task_id=%s，类型=%s，参数=%s%s",
                            name, task_id, kind, params,
                            f"（补跑：迟到 {late_min:.0f} 分钟）" if late_min >= 1 else "（准点）")
            except Exception as exc:  # noqa: BLE001 - 单条失败不影响其它任务
                logger.warning("【定时调度】任务 %s 提交失败：%s", name, exc)

    def start(self):
        if self._thread and self._thread.is_alive():
            return
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, daemon=True, name="scheduler")
        self._thread.start()
        logger.info("定时调度器已启动")

    def _loop(self):
        while not self._stop.wait(15):
            try:
                cfg = _scheduler_cfg()
                now = datetime.now()
                today = now.strftime("%Y-%m-%d")
                hhmm = now.strftime("%H:%M")
                target = cfg.get("time", "08:30")
                run_type = cfg.get("run_type", "full")
                catch_up = int(cfg.get("catch_up_minutes", 30) or 0)

                # 可管理的定时任务逐条独立判定，与主调度并行互不干扰
                self._tick_scheduled_tasks(now)

                if not cfg.get("enabled"):
                    # 仅在同一状态首次出现时说明一次，避免 15 秒轮询刷屏
                    if getattr(self, "_last_decision", None) != "disabled":
                        logger.info("【定时调度】检查 %s %s：调度未启用，跳过（可在看板开启）", today, hhmm)
                        self._last_decision = "disabled"
                    continue

                # 触发判定改为「到点 + 补跑窗口」：不再要求 HH:MM 精确相等，
                # 否则服务在目标分钟停机/重启就永久丢掉这一天的任务。
                try:
                    due_at = datetime.combine(
                        now.date(), datetime.strptime(target, "%H:%M").time())
                except ValueError:
                    logger.warning("【定时调度】触发时刻格式非法：%s（应为 HH:MM）", target)
                    continue
                late_min = (now - due_at).total_seconds() / 60
                if late_min < 0:
                    if getattr(self, "_last_decision", None) not in (None, "waiting"):
                        logger.info("【定时调度】检查 %s %s：未到触发时刻（配置 %s，下次 %s）",
                                    today, hhmm, target, self.next_run())
                        self._last_decision = "waiting"
                    continue
                if late_min > catch_up:
                    # 超过补跑窗口（例如下午才发现服务没起来）：本轮放弃，避免收盘后跑早盘任务
                    if getattr(self, "_last_decision", None) != f"late:{today}":
                        logger.info("【定时调度】检查 %s %s：已超过补跑窗口（配置 %s，"
                                    "迟到 %.0f 分钟 > %d 分钟），今日不再触发",
                                    today, hhmm, target, late_min, catch_up)
                        self._last_decision = f"late:{today}"
                    continue

                # 已进入触发窗口：按「触发后冷却 N 分钟」判定是否可再次触发。
                # repeat_minutes=0 保持旧的「每天仅一次」语义；>0 时冷却结束即可再触发，
                # 但两次之间至少间隔 repeat_minutes，避免 15 秒轮询在窗口内堆积任务。
                repeat_min = self._cooldown_minutes(cfg)
                blocked, reason, key, _ = self._should_skip_by_cooldown(now, cfg)
                if blocked:
                    if getattr(self, "_last_decision", None) != key:
                        logger.info("【定时调度】%s %s 在触发窗口内：%s", today, hhmm, reason)
                        self._last_decision = key
                    continue

                pipeline = cfg.get("pipeline", "collect_process")
                steps = _resolve_flow(cfg)
                busy = TASK_CENTER.is_busy()
                if busy and getattr(self, "_last_decision", None) != "queued":
                    logger.info("【定时调度】%s %s 到达触发窗口：已有任务运行中，"
                                "编排任务转入队列等待（不丢弃本轮）", today, hhmm)
                self._last_triggered = today
                self._last_triggered_at = now
                self._last_decision = "triggered"
                note = f"（补跑：迟到 {late_min:.0f} 分钟）" if late_min >= 1 else "（准点）"
                if repeat_min > 0:
                    note += f"，冷却 {repeat_min} 分钟后可再次触发"
                logger.info("【定时调度】触发：日期=%s 时刻=%s 范围=%s 编排=%s 共 %d 步%s",
                            today, hhmm, run_type, pipeline, len(steps), note)
                try:
                    task_id = _submit_runner(
                        "orchestration", _do_orchestration,
                        name=f"定时编排 · {PIPELINE_LABELS.get(pipeline, pipeline)}",
                        params={
                            "steps": steps,
                            "pipeline": pipeline,
                            "run_type": run_type,
                            "scheduled_for": f"{today} {target}",
                            "trigger": "schedule",
                        },
                        trigger="schedule",
                    )
                    logger.info("【定时调度】编排任务已提交：task_id=%s，按顺序执行 %s",
                                task_id, " → ".join(s["stage"] for s in steps))
                except HTTPException as exc:
                    logger.warning("【定时调度】任务提交被拒：%s", exc.detail)
            except Exception as exc:
                logger.warning("调度器异常：%s", exc)

    def next_run(self) -> str:
        cfg = _scheduler_cfg()
        if not cfg.get("enabled"):
            return "未启用"
        now = datetime.now()
        target = datetime.combine(now.date(), datetime.strptime(cfg.get("time", "08:30"), "%H:%M").time())
        if target <= now:
            target += timedelta(days=1)
        return target.strftime("%Y-%m-%d %H:%M")


scheduler = Scheduler()


# ---------------- 权限管理 API ----------------
def _auth_db():
    return _db_path(_cfg())


@app.post("/api/auth/login")
def api_auth_login(body: dict, request: Request = None):
    db = _auth_db()
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    guard = _sec()
    headers = {k.lower(): v for k, v in (request.headers.items() if request else [])}
    ip = guard.ip_of(headers, request.client.host if (request and request.client) else None)
    username = str(body.get("username") or "").strip()
    guard_key = security.LoginGuard.key(ip, username)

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


@app.post("/api/auth/logout")
def api_auth_logout(request: Request):
    token = request.cookies.get("mdp_session", "")
    db = _auth_db()
    if db:
        auth.delete_session(db, token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("mdp_session")
    return resp


@app.get("/api/auth/me")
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


@app.get("/api/users")
def api_users_list():
    db = _auth_db()
    auth.ensure_default_admin(db)
    return {"users": auth.list_users(db)}


@app.post("/api/users")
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


@app.put("/api/users/{user_id}")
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


@app.post("/api/users/{user_id}/reset-password")
def api_users_reset_password(user_id: int, body: dict):
    db = _auth_db()
    try:
        user = auth.reset_password(db, user_id, body.get("password"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user


@app.delete("/api/users/{user_id}")
def api_users_delete(user_id: int):
    db = _auth_db()
    try:
        ok = auth.delete_user(db, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="用户不存在")
    return {"ok": True, "id": user_id}


# ---------------- API ----------------
@app.get("/", response_class=HTMLResponse)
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


@app.get("/api/status")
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


@app.get("/api/overview/summary")
def api_overview_summary(days: int = 14):
    """总览一屏数据：资产细分、当日采集完成度、每日采集情况、最近任务运行。"""
    cfg = _cfg()
    db_path = _db_path(cfg)
    recent = TASK_CENTER.list(limit=8) if db_path else []
    return build_overview_summary(db_path, cfg, days=days, recent_tasks=recent)


# 总览窗口净流入卡片专用聚合缓存：一次读全量 ETF，只回两个窗口的汇总。
_OVERVIEW_FLOW_CACHE: dict = {"key": None, "data": None}
_OVERVIEW_FLOW_LOCK = threading.Lock()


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


@app.get("/api/overview/flow-windows")
def api_overview_flow_windows():
    """总览「最近一个交易日 / 近一周」三维度申赎净流入聚合（小响应、服务端缓存）。"""
    db = _require_db(_cfg())
    return _overview_flow_payload(db)


@app.get("/api/dw/status")
def api_dw_status():
    """数据仓库分层状态：DWS 宽表行数/覆盖区间、数据版本、ADS 快照数量。"""
    from processors import dw as dw_etl

    db = _require_db(_cfg())
    return dw_etl.dws_status(db)


@app.post("/api/dw/rebuild")
def api_dw_rebuild():
    """强制重建 DWS 并清空 ADS 快照（口径调整或排障时使用）。"""
    from processors import dw as dw_etl

    db = _require_db(_cfg())
    result = dw_etl.rebuild_all(db)
    _invalidate_dash_cache()
    logger.warning("手动重建数仓分层：DWS %s 行，清理快照 %s 份",
                   result["dws"]["rows"], result["ads_cleared"])
    return result


# 监控报表分片别名：前端按视图只取需要的分片，避免首屏拉近 1MB
_MONITOR_SECTIONS = {
    "overview": "运行总览", "failures": "失败明细", "health": "接口健康度",
    "detail": "调用明细", "stats": "采集量统计",
}


@app.get("/api/monitor/report")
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


@app.get("/api/monitor/api-timing")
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


@app.get("/api/monitor/failed")
def api_monitor_failed():
    cfg = _cfg()
    monitor = Monitor(MAIN_BASE, history_path=_history_path(cfg), db_path=_db_path(cfg))
    return {"tasks": monitor.failed_tasks()}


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


@app.get("/api/data/macro")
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


@app.get("/api/data/etf")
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


@app.get("/api/data/index")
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


@app.get("/api/data/trade")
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


@app.get("/api/derived")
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


@app.post("/api/derived/recompute")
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


@app.get("/api/derived/export")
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


@app.get("/api/trade/raw")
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


@app.get("/api/trade/latest")
def api_trade_latest():
    """数据处理·交易 Tab：11 指标最新值 + 原始数据覆盖概况 + 指标定义。"""
    cfg = _cfg()
    db = _require_db(cfg)
    return trade_calc.latest_snapshot(db)


@app.get("/api/trade/data")
def api_trade_data(start: str | None = None, end: str | None = None):
    """交易计算宽表数据（供看板与导出），按交易日升序。"""
    cfg = _cfg()
    db = _require_db(cfg)
    df = storage.read_trade(db, start, end)
    return {"total": len(df), "rows": _frame_to_records(df)}


@app.post("/api/trade/recompute")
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


@app.post("/api/collect/trade")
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


# ---- 看板响应缓存 -----------------------------------------------------------
# /api/dashboard 每次都要把 ETF(6 万+)/指数(3 万+)/宏观全量读进 pandas 再逐图聚合，
# 单次约 2 秒；切换 Tab、重复刷新会反复付这份成本，在 2 核机器上直接表现为「系统卡」。
# 按请求参数缓存结果，两个失效入口：
#   1) 采集/重跑/导入等写操作结束后主动失效（见 _invalidate_dash_cache），下次刷新立即读到新数据；
#   2) TTL 兜底，防止漏掉的写路径长期返回旧值。
# 不用数据库文件 mtime 做版本戳：WAL 在 checkpoint 后会被删除重建，mtime 反复变化，
# 会导致缓存几乎永不命中。
_DASH_CACHE_TTL = 120.0
# 预序列化 + 预压缩缓存：命中时零 json/gzip 计算，直接回字节（见 dash_cache.py）。
# 旧实现缓存的是 dict，命中时仍要 json.dumps(5.4ms) + gzip level6(12.9ms)，
# 2 核下这是主要成本；新缓存把这两步挪到实算时做一次。
_DASH_RESP_CACHE = dash_cache.DashboardCache(max_entries=64, ttl=_DASH_CACHE_TTL)


def _invalidate_dash_cache() -> None:
    """看板缓存统一失效入口：写操作结束后调用，保证下次刷新读到新数据。"""
    _DASH_RESP_CACHE.clear()


# ---- 实算合并（single-flight）----------------------------------------------
# 实测：实算一次 452ms；但 4~8 个请求同时打同一冷参数时，会各自完整重算一遍，
# GIL 争用让每个都退化成 3.6~7.6 秒，比串行还慢——这是「缓存被打穿」时服务雪崩的根因。
# 这里让同参数只算一次：算的线程负责 build，其余请求在条件变量上等待并复用结果。
_BUILD_LOCKS: dict[tuple, threading.Lock] = {}
_BUILD_LOCKS_GUARD = threading.Lock()
# 等同参数构建完成的最长等待：实算约 0.45s，超时说明构建方卡住，由等待方接管重算。
BUILD_WAIT_SEC = 30.0

# ---- 并发实算闸门 -----------------------------------------------------------
# 实算路径是 CPU 密集的（pandas 聚合），2 核机器上同时跑多个只会互相拖慢：
# 实测 8 个不同冷参数并发时，每个都要 17~18 秒（单发仅 1.3 秒），GIL 争用放大约 13 倍。
# 用信号量把「同时在算」的请求数限制住，超出的请求直接返回 503 + Retry-After，
# 让客户端退避，而不是把整台机器拖死。
MAX_CONCURRENT_BUILD = max(1, int(os.environ.get("MDC_MAX_BUILD", "2") or 2))
_BUILD_SLOTS = threading.BoundedSemaphore(MAX_CONCURRENT_BUILD)
# 等待闸门的超时：宁可快速失败也不让请求堆积
BUILD_SLOT_WAIT_SEC = float(os.environ.get("MDC_BUILD_WAIT", "20") or 20)

# 运行期计数：证明「并发合并」和「过载卸载」真的在生效，而不是只写在文档里
_BUILD_COUNTERS = {"shared": 0, "shed": 0}
_BUILD_COUNTERS_LOCK = threading.Lock()


def _bump_build_counter(name: str) -> None:
    with _BUILD_COUNTERS_LOCK:
        _BUILD_COUNTERS[name] = _BUILD_COUNTERS.get(name, 0) + 1


def _build_lock_for(key: tuple) -> threading.Lock:
    """取（或创建）某个缓存键的构建锁。key 数量有界（缓存上限 64），不会无限增长。"""
    with _BUILD_LOCKS_GUARD:
        lock = _BUILD_LOCKS.get(key)
        if lock is None:
            if len(_BUILD_LOCKS) > 256:  # 防御性清理：正常不会触发
                _BUILD_LOCKS.clear()
            lock = threading.Lock()
            _BUILD_LOCKS[key] = lock
        return lock


def _dash_respond(request: Request, response: Response, cached: dash_cache.CachedResponse,
                  cache_status: str):
    """把预序列化+预压缩的响应直接下发：304 命中则连字节都不发。"""
    now_str = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    if response is not None:
        response.headers["x-dash-cache"] = cache_status
        response.headers["ETag"] = cached.etag
        response.headers["x-dash-generated-at"] = now_str
    # 条件请求：内容未变直接 304，省掉一次 344KB 传输
    if dash_cache.etag_matches(request.headers.get("if-none-match"), cached.etag):
        return Response(status_code=304, headers={
            "ETag": cached.etag,
            "x-dash-cache": "not-modified",
            "x-dash-generated-at": now_str,
        })

    gzip_ok = dash_cache.accepts_gzip(request.headers.get("accept-encoding"))
    body = cached.body(gzip_ok)
    headers = {
        "x-dash-cache": cache_status,
        "x-dash-generated-at": now_str,
        "ETag": cached.etag,
        "Cache-Control": "private, max-age=30",
        "Vary": "Accept-Encoding",
    }
    if gzip_ok:
        headers["content-encoding"] = "gzip"
    return Response(content=body, media_type="application/json", headers=headers)


def _dashboard_index_options(index_df=None) -> list[dict]:
    """抽取叠加指数下拉项；已读 index_df 时直接复用，否则回退到全表代码清单。"""
    options: list[dict] = []
    if index_df is not None and not index_df.empty and "指数代码" in index_df.columns:
        for code, grp in index_df.groupby("指数代码", sort=False):
            code = str(code).strip().zfill(6)
            name = str(grp["指数名称"].iloc[0]) if "指数名称" in grp.columns else code
            options.append({"code": code, "name": name})
    if not options:
        options = storage.list_index_options(_db_path(_cfg()))
    order = {"000001": 0, "000016": 1, "000300": 2, "000510": 3,
             "000852": 4, "000688": 5, "399006": 6}
    options.sort(key=lambda x: (order.get(x["code"], 99), x["code"]))
    return options


@app.get("/api/dashboard")
def api_dashboard(months: int = 12, etf_months: int = 12, days: int | None = None,
                  macro_start: str | None = None, macro_end: str | None = None,
                  etf_start: str | None = None, etf_end: str | None = None,
                  overlay_index: str = "000001", trade_days: int | None = None,
                  trade_months: int = 12, trade_start: str | None = None,
                  trade_end: str | None = None,
                  val_months: int = 12, val_start: str | None = None,
                  val_end: str | None = None, etf_period: str = "day",
                  response: Response = None, request: Request = None):
    """数据看板：宏观/ETF/交易三组图，共用系统数据源。

    months/etf_months/trade_months 均为月份范围（0=全部），默认近一年；
    days 为兼容旧前端的别名（仅作用于 ETF）。
    macro_start/macro_end、etf_start/etf_end、trade_start/trade_end 为 YYYY-MM-DD 精确日期区间，
    分别优先于 months、etf_months、trade_months。宏观 / ETF / 交易 Tab 日期口径完全一致。
    overlay_index 为汇金图上方叠加的指数代码，默认上证指数 000001。
    etf_period 为 ETF 看板时间维度（day/week/month，默认 day）：周/月读 DWS 聚合表，
    看板汇金/宽基的份额变化与申赎净流入按所选粒度展示。
    """
    cfg = _cfg()
    db = _require_db(cfg)
    months = max(0, min(int(months or 0), 240))
    if days is not None:  # 兼容旧参数（原 days 表示交易日数，仅用于回退）
        etf_months = int(days)
    etf_months = max(0, min(int(etf_months or 0), 240))
    trade_months = max(0, min(int(trade_months or 0), 240))
    val_months = max(0, min(int(val_months or 0), 240))
    etf_period = str(etf_period or "day").strip().lower()
    if etf_period not in ("day", "week", "month"):
        etf_period = "day"

    # 缓存命中直接返回（参数一致且未过期时），省掉全量读表与逐图聚合
    # etf_period 必须进缓存键：日/周/月三档数据粒度不同，串缓存会看到错误曲线。
    cache_key = (months, etf_months, days, macro_start, macro_end, etf_start, etf_end,
                 overlay_index, trade_days, trade_months, trade_start, trade_end,
                 val_months, val_start, val_end, etf_period)
    hit = _DASH_RESP_CACHE.get(cache_key)
    if hit is not None:
        return _dash_respond(request, response, hit, "memory")

    # 实算合并（single-flight）：同参数并发时只让一个请求真正构建，
    # 其余请求等它算完直接复用结果。实算约 450ms，若不合并，N 个并发会重复算 N 次，
    # GIL 争用下每个都退化成数秒——这是缓存被打穿时服务雪崩的主因。
    build_lock = _build_lock_for(cache_key)
    if not build_lock.acquire(blocking=False):
        # 已有请求在算：等它完成（超时视为对方异常，自己接管）
        if build_lock.acquire(timeout=BUILD_WAIT_SEC):
            build_lock.release()
            hit = _DASH_RESP_CACHE.get(cache_key)
            if hit is not None:
                _bump_build_counter("shared")
                return _dash_respond(request, response, hit, "shared")
        build_lock.acquire()
    # 闸门：限制同时实算的数量，保护 2 核机器不被 CPU 密集任务拖死
    if not _BUILD_SLOTS.acquire(timeout=BUILD_SLOT_WAIT_SEC):
        build_lock.release()
        _bump_build_counter("shed")
        logger.warning("实算闸门已满（上限 %d），返回 503 让客户端退避", MAX_CONCURRENT_BUILD)
        return Response(
            content=json.dumps({"detail": "服务繁忙，请稍后重试"}, ensure_ascii=False).encode(),
            status_code=503,
            media_type="application/json",
            headers={"Retry-After": "3", "x-dash-cache": "shed"},
        )
    try:
        return _dash_build_and_respond(
            request, response, cfg, db, cache_key,
            months, etf_months, days, macro_start, macro_end,
            etf_start, etf_end, overlay_index, trade_days,
            trade_months, trade_start, trade_end,
            val_months, val_start, val_end, etf_period)
    finally:
        _BUILD_SLOTS.release()
        build_lock.release()


def _dash_build_and_respond(request, response, cfg, db, cache_key,
                            months, etf_months, days, macro_start, macro_end,
                            etf_start, etf_end, overlay_index, trade_days,
                            trade_months, trade_start, trade_end,
                            val_months, val_start, val_end, etf_period):
    """真正的实算路径：读全量数据 → 逐图聚合 → 写缓存 → 返回。"""
    # 拿到构建权后再查一次缓存：可能刚被别人构建好
    hit = _DASH_RESP_CACHE.get(cache_key)
    if hit is not None:
        return _dash_respond(request, response, hit, "memory")

    # ---- ADS 应用层：按「参数签名 + 数据版本」取成品结果 ----
    # 数据一变 data_version 就自增，旧快照自动失效；进程重启也不丢，冷启动无需重算。
    # 但 data_version 只反映底层数据，不反映图表结构本身：新增字段（如 zero_align）、
    # 改轴口径时数据可能没变，旧快照仍会命中并返回缺字段的旧 payload。
    # 因此 key 前缀带一个「图表结构版本」，结构性改动时手动 bump。
    version = storage.data_version(db)
    ads_key = f"r{DASH_PAYLOAD_REV}|" + "|".join(str(x) for x in cache_key)
    snapshot = storage.read_dashboard_snapshot(db, ads_key, version)
    if snapshot:
        payload = dict(snapshot)
        payload["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        payload["cached"] = True
        cached = _DASH_RESP_CACHE.put(cache_key, payload)
        return _dash_respond(request, response, cached, "ads")

    # ---- DWS 汇总层：确保 ETF 环比宽表与源数据同水位（未变更时直接跳过）----
    try:
        from processors import dw as dw_etl

        dw_etl.refresh_dws(db)
    except Exception as exc:  # noqa: BLE001 - DWS 不可用时读取会回退到 pandas 计算
        logger.warning("DWS 刷新失败，本次走 pandas 兜底：%s", exc)

    started = time.perf_counter()
    derived_df = storage.read_derived(db)
    _, macro_df = storage.read_macro(db, limit=None)
    # 指数与 ETF 都按展示窗口下推读取：宏观图5固定用上证指数，ETF 叠加指数由 overlay_index 指定。
    # 取两者窗口的较大值，任一侧为「全部」时整体读全量，避免截断另一侧。
    window_months = 0
    if months > 0 and etf_months > 0:
        window_months = max(months, etf_months)
    _, index_df = storage.read_index(db, limit=None, window_months=window_months)
    _, etf_df = storage.read_etf_period(db, etf_period, limit=None, window_months=etf_months)
    etf_cfg = storage.get_etf_config(db, cfg.get("etf", {}))
    overlay_index = str(overlay_index or "000001").strip().zfill(6)

    # 可用叠加指数：直接从已读取的指数窗口里取，避免为了下拉再扫一遍全表
    index_options = _dashboard_index_options(index_df)

    payload = {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "months": months,
        "macro_start": macro_start or "",
        "macro_end": macro_end or "",
        "etf_months": etf_months,
        "etf_period": etf_period,
        "etf_start": etf_start or "",
        "etf_end": etf_end or "",
        "trade_months": trade_months,
        "trade_start": trade_start or "",
        "trade_end": trade_end or "",
        "overlay_index": overlay_index,
        "index_options": index_options,
        "macro": {"charts": build_macro_charts(derived_df, macro_df, index_df, months,
                                               macro_start, macro_end)},
        "macro_us": {"charts": build_us_macro_charts(macro_df, months,
                                                     macro_start, macro_end)},
        # 基金行业维度：AMAC 公募基金总量 + 分类净值，日期口径与宏观一致。
        "fund": {"charts": build_fund_charts(macro_df, months, macro_start, macro_end)},
        "etf": {"charts": build_etf_charts(etf_df, etf_cfg.get("tags", {}), etf_months,
                                           etf_start, etf_end, index_df, overlay_index,
                                           period=etf_period, name_map=_fund_name_map())},
        "trade": {"charts": build_trade_charts(
            storage.read_trade(db), days=trade_days,
            months=trade_months, start=trade_start, end=trade_end)},
        # 债券维度：国债收益率曲线从日交易迁出，日期口径与日交易完全一致。
        # 后端一次返回全部 8 条序列与可选项，期限多选只影响前端显示。
        "bond": {
            "charts": build_bond_charts(
                storage.read_trade(db), months=trade_months,
                start=trade_start, end=trade_end),
            "terms": [{"code": code, "name": name, "axis": axis}
                      for code, name, _col, axis in BOND_TERMS],
            "default_terms": list(DEFAULT_BOND_TERMS),
        },
        "valuation": build_valuation_charts(
            storage.read_trade_raw(db, "risk_premium"), months=val_months,
            start=val_start, end=val_end),
    }


    # 回写 ADS：失败不影响本次返回，下次仍可重算
    try:
        storage.write_dashboard_snapshot(
            db, ads_key, version, payload,
            build_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("看板快照写入失败：%s", exc)

    build_ms = int((time.perf_counter() - started) * 1000)
    payload = dict(payload)
    payload["cached"] = False
    # 实算结果直接进响应缓存，下一次请求即可零成本命中
    cached = _DASH_RESP_CACHE.put(cache_key, payload)
    resp = _dash_respond(request, response, cached, "miss")
    resp.headers["x-dash-build-ms"] = str(build_ms)
    if response is not None:
        response.headers["x-dash-build-ms"] = str(build_ms)
    return resp


# ---- 按展示内容拆分的看板分组接口 -------------------------------------------
class DashDataLoader:
    """一次分组构建内的读表记忆：同一 data_version 下只读一次，避免 trade 被重复读取。"""

    def __init__(self, db, cfg, version: int):
        self.db, self.cfg, self.version = db, cfg, version
        self._cache: dict[tuple, object] = {}

    def _get(self, key: tuple, fn):
        if key not in self._cache:
            self._cache[key] = fn()
        return self._cache[key]

    def derived(self):
        return self._get(("derived",), lambda: storage.read_derived(self.db))

    def macro(self):
        return self._get(("macro",), lambda: storage.read_macro(self.db, limit=None)[1])

    def index(self, months: int):
        return self._get(("index", months), lambda: storage.read_index(
            self.db, limit=None, window_months=months)[1])

    def etf_config(self):
        return self._get(("etf_cfg",), lambda: storage.get_etf_config(
            self.db, self.cfg.get("etf", {})))

    def name_map(self):
        return self._get(("name_map",), lambda: _fund_name_map())

    def trade(self):
        return self._get(("trade",), lambda: storage.read_trade(self.db))

    def risk_premium(self):
        return self._get(("risk",), lambda: storage.read_trade_raw(self.db, "risk_premium"))

    def etf_period(self, period: str, months: int):
        return self._get(("etf", period, months), lambda: storage.read_etf_period(
            self.db, period, limit=None, window_months=months)[1])


def _dash_group_macro(loader, p, db, cfg):
    return {"charts": build_macro_charts(loader.derived(), loader.macro(),
                                         loader.index(p["months"]), p["months"],
                                         p.get("start"), p.get("end"))}


def _dash_group_macro_us(loader, p, db, cfg):
    return {"charts": build_us_macro_charts(loader.macro(), p["months"],
                                            p.get("start"), p.get("end"))}


def _dash_group_fund(loader, p, db, cfg):
    return {"charts": build_fund_charts(loader.macro(), p["months"],
                                        p.get("start"), p.get("end"))}


def _dash_group_etf(loader, p, db, cfg):
    months, period = p["months"], p["period"]
    index_df = loader.index(months)
    charts = build_etf_charts(
        loader.etf_period(period, months), loader.etf_config().get("tags", {}),
        months, p.get("start"), p.get("end"), index_df, p["overlay_index"],
        period=period, name_map=loader.name_map(),
        dim=None if p["dim"] == "all" else p["dim"],
    )
    return {"charts": charts, "index_options": _dashboard_index_options(index_df)}


def _dash_group_trade(loader, p, db, cfg):
    return {"charts": build_trade_charts(loader.trade(), days=p.get("days"),
                                         months=p["months"],
                                         start=p.get("start"), end=p.get("end"))}


def _dash_group_bond(loader, p, db, cfg):
    return {
        "charts": build_bond_charts(loader.trade(), months=p["months"],
                                    start=p.get("start"), end=p.get("end")),
        "terms": [{"code": code, "name": name, "axis": axis}
                  for code, name, _col, axis in BOND_TERMS],
        "default_terms": list(DEFAULT_BOND_TERMS),
    }


def _dash_group_valuation(loader, p, db, cfg):
    return build_valuation_charts(loader.risk_premium(), months=p["months"],
                                  start=p.get("start"), end=p.get("end"))


def _dash_group_meta(loader, p, db, cfg):
    return {
        "index_options": _dashboard_index_options(),
        "etf_periods": [{"value": k, "label": v} for k, v in
                        (("day", "日"), ("week", "周"), ("month", "月"))],
        "bond_terms": [{"code": code, "name": name, "axis": axis}
                       for code, name, _col, axis in BOND_TERMS],
        "bond_default_terms": list(DEFAULT_BOND_TERMS),
    }


DASH_GROUP_BUILDERS = {
    "meta": _dash_group_meta,
    "macro": _dash_group_macro,
    "macro_us": _dash_group_macro_us,
    "fund": _dash_group_fund,
    "etf": _dash_group_etf,
    "trade": _dash_group_trade,
    "bond": _dash_group_bond,
    "valuation": _dash_group_valuation,
}


def _normalize_dash_group_params(group: str, params: dict) -> dict:
    p = dict(params or {})
    for key in ("months", "trade_months", "val_months"):
        if key in p:
            p[key] = max(0, min(int(p[key] or 0), 240))
    if p.get("days") is not None:
        p["days"] = max(0, int(p["days"]))
    if "period" in p:
        p["period"] = str(p["period"] or "day").strip().lower()
        if p["period"] not in ("day", "week", "month"):
            p["period"] = "day"
    if "dim" in p:
        p["dim"] = str(p["dim"] or "all").strip().lower()
        if p["dim"] not in ("all", "huijin", "gold", "broad"):
            raise HTTPException(status_code=400, detail="dim 仅支持 all / huijin / gold / broad")
    if "overlay_index" in p:
        p["overlay_index"] = str(p["overlay_index"] or "000001").strip().zfill(6)
    return p


def _dash_group_key(group: str, params: dict) -> tuple:
    return (group,) + tuple(sorted((str(k), str(v)) for k, v in params.items()))


def _dash_group_response(group: str, params: dict, request, response):
    cfg = _cfg()
    db = _require_db(cfg)
    params = _normalize_dash_group_params(group, params)
    key = _dash_group_key(group, params)

    hit = _DASH_RESP_CACHE.get(key)
    if hit is not None:
        return _dash_respond(request, response, hit, "memory")

    build_lock = _build_lock_for(key)
    if not build_lock.acquire(blocking=False):
        if build_lock.acquire(timeout=BUILD_WAIT_SEC):
            build_lock.release()
            hit = _DASH_RESP_CACHE.get(key)
            if hit is not None:
                _bump_build_counter("shared")
                return _dash_respond(request, response, hit, "shared")
        build_lock.acquire()
    if not _BUILD_SLOTS.acquire(timeout=BUILD_SLOT_WAIT_SEC):
        build_lock.release()
        _bump_build_counter("shed")
        return Response(
            content=json.dumps({"detail": "服务繁忙，请稍后重试"}, ensure_ascii=False).encode(),
            status_code=503, media_type="application/json",
            headers={"Retry-After": "3", "x-dash-cache": "shed"},
        )
    try:
        return _dash_build_group(request, response, cfg, db, group, params, key)
    finally:
        _BUILD_SLOTS.release()
        build_lock.release()


def _dash_build_group(request, response, cfg, db, group, params, key):
    hit = _DASH_RESP_CACHE.get(key)
    if hit is not None:
        return _dash_respond(request, response, hit, "memory")

    version = storage.data_version(db)
    ads_key = (f"rg{DASH_GROUP_REV}|{group}|{version}|"
               + "|".join(f"{k}={v}" for k, v in sorted(params.items())))
    snapshot = storage.read_dashboard_snapshot(db, ads_key, version)
    if snapshot:
        payload = dict(snapshot)
        payload["generated_at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        payload["cached"] = True
        cached = _DASH_RESP_CACHE.put(key, payload)
        return _dash_respond(request, response, cached, "ads")

    try:
        from processors import dw as dw_etl
        dw_etl.refresh_dws(db)
    except Exception as exc:  # noqa: BLE001 - DWS 不可用时 read_etf_period 会回退 pandas
        logger.warning("DWS 刷新失败，%s 分组走 pandas 兜底：%s", group, exc)

    started = time.perf_counter()
    loader = DashDataLoader(db, cfg, version)
    payload = dict(DASH_GROUP_BUILDERS[group](loader, params, db, cfg))
    payload.update({
        "group": group,
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "data_version": version,
        "cached": False,
        "params": params,
    })

    try:
        storage.write_dashboard_snapshot(
            db, ads_key, version, payload,
            build_ms=int((time.perf_counter() - started) * 1000),
        )
    except Exception as exc:  # noqa: BLE001 - 快照失败不影响本次返回
        logger.warning("%s 分组看板快照写入失败：%s", group, exc)

    build_ms = int((time.perf_counter() - started) * 1000)
    payload["cached"] = False
    cached = _DASH_RESP_CACHE.put(key, payload)
    resp = _dash_respond(request, response, cached, "miss")
    resp.headers["x-dash-build-ms"] = str(build_ms)
    if response is not None:
        response.headers["x-dash-build-ms"] = str(build_ms)
    return resp


# 显式路由（不用动态 /{group}，避免与 /api/dashboard/etf-daily 冲突）
@app.get("/api/dashboard/meta")
def api_dash_meta(response: Response = None, request: Request = None):
    return _dash_group_response("meta", {}, request, response)


@app.get("/api/dashboard/macro")
def api_dash_macro(months: int = 12, start: str | None = None, end: str | None = None,
                   response: Response = None, request: Request = None):
    return _dash_group_response("macro", {"months": months, "start": start, "end": end},
                                request, response)


@app.get("/api/dashboard/macro-us")
def api_dash_macro_us(months: int = 12, start: str | None = None, end: str | None = None,
                      response: Response = None, request: Request = None):
    return _dash_group_response("macro_us", {"months": months, "start": start, "end": end},
                                request, response)


@app.get("/api/dashboard/fund")
def api_dash_fund(months: int = 12, start: str | None = None, end: str | None = None,
                  response: Response = None, request: Request = None):
    return _dash_group_response("fund", {"months": months, "start": start, "end": end},
                                request, response)


@app.get("/api/dashboard/etf")
def api_dash_etf(months: int = 12, start: str | None = None, end: str | None = None,
                 period: str = "day", overlay_index: str = "000001", dim: str = "all",
                 response: Response = None, request: Request = None):
    return _dash_group_response("etf", {
        "months": months, "start": start, "end": end,
        "period": period, "overlay_index": overlay_index, "dim": dim,
    }, request, response)


@app.get("/api/dashboard/trade")
def api_dash_trade(months: int = 12, days: int | None = None,
                   start: str | None = None, end: str | None = None,
                   response: Response = None, request: Request = None):
    return _dash_group_response("trade", {
        "months": months, "days": days, "start": start, "end": end,
    }, request, response)


@app.get("/api/dashboard/bond")
def api_dash_bond(months: int = 12, start: str | None = None, end: str | None = None,
                  response: Response = None, request: Request = None):
    return _dash_group_response("bond", {"months": months, "start": start, "end": end},
                                request, response)


@app.get("/api/dashboard/valuation")
def api_dash_valuation(months: int = 12, start: str | None = None, end: str | None = None,
                       response: Response = None, request: Request = None):
    return _dash_group_response("valuation", {"months": months, "start": start, "end": end},
                                request, response)


@app.get("/api/dashboard/etf-daily")
def api_dashboard_etf_daily(months: int = 12, date: str | None = None,
                            start: str | None = None, end: str | None = None,
                            view: str = "change", dim: str = "huijin",
                            page: int = 1, page_size: int = 0):
    """汇金 / 黄金 / 宽基维度按天明细：不带 date 返回每日汇总+合计；带 date 返回当日各 ETF 明细。
    dim=huijin（默认）/gold/broad；view=change 为份额变化/净流入口径，view=total 为存量与累计口径。
    start/end 为 YYYY-MM-DD 精确日期区间，优先于 months；指定 date 时 page/page_size 对明细分页。
    """
    cfg = _cfg()
    db = _require_db(cfg)
    months = max(0, min(int(months or 0), 240))
    # 指定具体日期时要能取到窗口外的历史，其余情况按月份下推窗口
    win = months if (not date and not start and not end) else None
    _, etf_df = storage.read_etf_with_changes(db, limit=None, window_months=win)
    etf_cfg = storage.get_etf_config(db, cfg.get("etf", {}))
    # 只有「当日各 ETF 明细」才需要完整中文名；按日汇总与四窗口卡片完全用不到，
    # 无谓调用会让每个汇总请求都去检查/触发 ETF 名称映射后台刷新。
    name_map = _fund_name_map() if date else None
    return build_etf_daily_detail(etf_df, etf_cfg.get("tags", {}), months, date,
                                  start, end, view=view, dim=dim,
                                  page=page, page_size=page_size,
                                  name_map=name_map)


@app.get("/api/files")
def api_files():
    out_dir = BASE_DIR / _cfg().get("output", {}).get("dir", "output")
    files = []
    for path in sorted(out_dir.rglob("*")):
        # 导出文件由「导出」功能自动生成与下载，不在「输出文件」Tab 展示
        if not path.is_file():
            continue
        rel = path.relative_to(out_dir)
        if rel.parts and rel.parts[0] == "exports":
            continue
        files.append({
            "name": str(rel),
            "size": round(path.stat().st_size / 1024, 1),
            "mtime": datetime.fromtimestamp(path.stat().st_mtime).strftime("%Y-%m-%d %H:%M"),
        })
    return {"files": files}


@app.get("/api/download")
def api_download(name: str):
    out_dir = (BASE_DIR / _cfg().get("output", {}).get("dir", "output")).resolve()
    target = (out_dir / name).resolve()
    if not str(target).startswith(str(out_dir)) or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target, filename=target.name)


def _export_names(files: list[str], config: dict) -> list[str]:
    out_dir = (BASE_DIR / config.get("output", {}).get("dir", "output")).resolve()
    return [str(Path(f).resolve().relative_to(out_dir)) for f in files]


def _require_db(config: dict) -> Path:
    db_path = _db_path(config)
    if not db_path:
        raise HTTPException(status_code=400, detail="当前存储模式为 file，导出请先切换到 sqlite")
    return db_path


@app.post("/api/export/macro")
def api_export_macro():
    config = _cfg()
    db_path = _require_db(config)
    _, df = storage.read_macro(db_path)
    files = export_macro(df, BASE_DIR, config)
    storage.log_export(db_path, "macro", files[-1], {"rows": len(df)})
    return {"files": _export_names(files, config)}


@app.post("/api/export/etf")
def api_export_etf():
    config = _cfg()
    db_path = _require_db(config)
    _, df = storage.read_etf_with_changes(db_path)
    df = _attach_etf_tags(df)
    files = export_etf(df, BASE_DIR, config)
    storage.log_export(db_path, "etf", files[-1], {"rows": len(df)})
    return {"files": _export_names(files, config)}


@app.get("/api/export/etfcalc")
def api_export_etfcalc(dim: str = "huijin", months: int = 12,
                       start: str | None = None, end: str | None = None):
    """数据处理·ETF 计算：按当前维度与所选时间区间导出汇总 CSV（浏览器直接下载）。"""
    config = _cfg()
    db_path = _require_db(config)
    months = max(0, min(int(months or 0), 240))
    # 显式日期区间优先：此时取下全量历史，由 build_etf_daily_detail 精确截取
    win = months if (not start and not end) else None
    _, etf_df = storage.read_etf_with_changes(db_path, limit=None, window_months=win)
    etf_cfg = storage.get_etf_config(db_path, config.get("etf", {}))
    res = build_etf_daily_detail(etf_df, etf_cfg.get("tags", {}), months,
                                 start=start, end=end, view="total", dim=dim)
    dim = res.get("dim") or ("broad" if str(dim).lower() == "broad" else "huijin")
    label = "宽基" if dim == "broad" else "汇金"
    cols = [
        ("交易日", "date"),
        (f"{label}总份额(亿份)", "shares"),
        (f"{label}总规模(亿元)", "cap"),
        ("份额变化(亿份)", "change"),
        ("申赎净流入(亿元)", "net"),
        ("累计份额变化(亿份)", "cum_share"),
        ("累计申赎净流入(亿元)", "cum_net"),
    ]
    if dim == "huijin":
        cols.append(("累计规模变化(亿元)", "cum_cap"))
    cols.append(("ETF数", "count"))
    rows = [{title: r.get(key) for title, key in cols} for r in res.get("rows", [])]
    df = pd.DataFrame(rows, columns=[title for title, _ in cols])
    scope = f"{start or 'all'}_{end or 'all'}" if (start or end) else f"months{months}"
    filename = f"etfcalc_{dim}_{scope}.csv"
    storage.log_export(db_path, "etfcalc", filename,
                       {"dim": dim, "start": start, "end": end,
                        "months": months, "rows": len(df)})
    return Response(
        content=df.to_csv(index=False).encode("utf-8-sig"),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@app.post("/api/export/index")
def api_export_index():
    config = _cfg()
    db_path = _require_db(config)
    _, df = storage.read_index(db_path)
    files = export_index(df, BASE_DIR, config)
    storage.log_export(db_path, "index", files[-1], {"rows": len(df)})
    return {"files": _export_names(files, config)}


@app.post("/api/export/monitor")
def api_export_monitor():
    config = _cfg()
    db_path = _require_db(config)
    history = storage.read_interface_runs(db_path)
    files = export_monitor(history, BASE_DIR, config)
    storage.log_export(db_path, "monitor", files[-1], {"rows": len(history)})
    return {"files": _export_names(files, config)}


@app.post("/api/export/api-timing")
def api_export_api_timing(start: str | None = None, end: str | None = None):
    """导出看板接口耗时明细（CSV），与采集监控导出分开。"""
    config = _cfg()
    db_path = _require_db(config)
    df = storage.read_api_timing(db_path, start=start, end=end, limit=20000)
    out_dir = (BASE_DIR / config.get("output", {}).get("dir", "output")).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = out_dir / f"看板接口耗时_{stamp}.csv"
    df.to_csv(path, index=False, encoding="utf-8-sig")
    storage.log_export(db_path, "api_timing", str(path), {"rows": len(df)})
    return {"files": [_export_names([str(path)], config)[0]]}


@app.post("/api/export/full")
def api_export_full():
    config = _cfg()
    db_path = _require_db(config)
    _, macro_df = storage.read_macro(db_path)
    _, etf_df = storage.read_etf_with_changes(db_path)
    etf_df = _attach_etf_tags(etf_df)
    history = storage.read_interface_runs(db_path)
    files = export_full(macro_df, etf_df, history, BASE_DIR, config)
    storage.log_export(db_path, "full", files[-1], {
        "macro": len(macro_df), "etf": len(etf_df), "monitor": len(history),
    })
    return {"files": _export_names(files, config)}


@app.get("/api/jobs/{job_id}")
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


@app.get("/api/jobs")
def api_jobs():
    tasks = TASK_CENTER.list(limit=20)
    return {"jobs": [{
        "id": t["id"], "kind": t["kind"], "status": t["status"],
        "start": t["start_at"], "end": t["end_at"],
    } for t in tasks]}


# ---------------- 任务中心 API ----------------
def _build_task_runner(kind: str, params: dict):
    """按任务类型重建可执行函数（任务中心「立即执行 / 重试」共用）。

    返回 (runner, 展示名, 归一化参数)；未知或不可重放的类型抛 ValueError。
    """
    params = dict(params or {})
    # 定时任务可能带采集窗口（window=t1/t2/custom），先解析成具体 start/end；
    # 任务中心「立即执行 / 重试」复用同一执行体，也自动支持窗口口径。
    if any(k in params for k in ("window", "start", "end")):
        params = _resolve_task_window(params)

    def _collect(handle=None):
        return _do_collect(
            bool(params.get("macro_only")), bool(params.get("etf_only")),
            bool(params.get("index_only")),
            (params.get("start") or None), (params.get("end") or None),
            trigger="任务中心",
        )

    def _collect_trade(handle=None):
        return _do_collect_trade(params.get("sources") or None,
                                 params.get("start") or None,
                                 params.get("end") or None, trigger="任务中心")

    def _collect_partial(handle=None):
        category = str(params.get("category") or "")
        codes = params.get("codes") or []
        if not category or not codes:
            raise ValueError("精确采集需要 category 与 codes")
        return _do_collect_interface(category, list(codes),
                                     params.get("start") or None,
                                     params.get("end") or None)

    def _derived(handle=None):
        n = _recompute_derived(_cfg(), trigger="任务中心",
                               month=params.get("month") or None,
                               code=params.get("code") or None)
        return f"重算 {n} 行"

    def _trade(handle=None):
        n = _recompute_trade(_cfg(), trigger="任务中心",
                             trade_date=params.get("trade_date") or None,
                             full=bool(params.get("full")))
        return f"重算 {n} 行"

    def _dw(handle=None):
        from processors import dw as dw_etl

        result = dw_etl.rebuild_all(_require_db(_cfg()))
        return f"DWS {result['dws']['rows']} 行，清理快照 {result['ads_cleared']} 份"

    def _orchestration(handle=None):
        # 编排必须拿到真实句柄（用于逐步骤落库状态与取消检查），参数里带着步骤定义
        if handle is None:
            raise ValueError("编排任务需要任务句柄")
        return _do_orchestration(handle)

    table = {
        "process_batch": (_do_process_batch, "数据处理批任务"),
        "collect_full": (_collect, "全量采集"),
        "collect_partial": (_collect_partial, "精确采集"),
        "collect_trade": (_collect_trade, "交易数据采集"),
        "derived_recompute": (_derived, "宏观指标重算"),
        "trade_recompute": (_trade, "交易指标重算"),
        "dw_rebuild": (_dw, "数仓分层重建"),
        "orchestration": (_orchestration, "任务编排"),
    }
    if kind not in table:
        raise ValueError(f"该任务类型不支持再次执行：{kind}")
    runner, name = table[kind]
    return runner, name, params


# ---------------- 可管理的定时任务 ----------------
# 每条定时任务复用任务中心的执行体（_build_task_runner），因此这里只登记
# 允许被定时触发的类型与默认参数，不重复实现采集逻辑。
SCHED_TASK_KINDS: dict[str, dict] = {
    "collect_trade": {
        "name": "交易数据采集", "category": "collect",
        "params_hint": "sources: 交易源代码数组，如 ['margin']；为空采全部；window: t1/t2/custom（t2=最近第2个交易日=T-2），custom 需配 start/end",
        "default_params": {"sources": []},
    },
    "collect_full": {
        "name": "全量采集", "category": "collect",
        "params_hint": "无需参数（macro_only/etf_only/index_only 可按需设 true）",
        "default_params": {},
    },
    "collect_partial": {
        "name": "精确采集", "category": "collect",
        "params_hint": "category: 类别；codes: 标的代码数组；start/end: 可选日期",
        "default_params": {"category": "", "codes": []},
    },
    "derived_recompute": {
        "name": "宏观指标重算", "category": "process", "params_hint": "无需参数",
        "default_params": {},
    },
    "trade_recompute": {
        "name": "交易指标重算", "category": "process",
        "params_hint": "full: true 全量；trade_date: 指定单日",
        "default_params": {"full": True},
    },
    "dw_rebuild": {
        "name": "数仓分层重建", "category": "process", "params_hint": "无需参数",
        "default_params": {},
    },
    "process_batch": {
        "name": "数据处理批任务", "category": "process", "params_hint": "无需参数",
        "default_params": {},
    },
}


def _resolve_task_window(params: dict) -> dict:
    """把定时任务的采集窗口配置解析成 start/end（显式日期始终最高优先）。

    window:
      - 缺省 / 'default'：沿用采集层默认（最近一个已结束交易日，即 T-1）；
      - 't1' / 't2' / 't3'…：解析为对应已结束交易日的单日区间，t2 = T-2；
      - 'custom'：使用 params 中显式填写的 start / end（YYYY-MM-DD）。
    """
    out = dict(params or {})
    mode = str(out.get("window") or "default").strip().lower()
    if mode in ("", "default", "auto"):
        out.pop("window", None)
        return out
    if mode == "custom":
        start = str(out.get("start") or "").strip()
        end = str(out.get("end") or "").strip()
        if not start or not end:
            raise ValueError("自定义采集窗口需要填写 start 与 end（YYYY-MM-DD）")
        out["start"], out["end"] = start, end
        out["window"] = mode
        return out
    if mode.startswith("t") and mode[1:].isdigit():
        day = last_completed_trade_day_n(int(mode[1:]))
        out["start"] = out["end"] = day
        out["window"] = mode
        return out
    raise ValueError(f"未知采集窗口：{mode}（可用 default / t1 / t2 / custom）")


def _window_desc(params: dict) -> str:
    """任务清单里展示的采集窗口口径（只做文案解析，不触发交易日历查询）。"""
    mode = str((params or {}).get("window") or "default").strip().lower()
    if mode == "custom":
        start = str((params or {}).get("start") or "—")
        end = str((params or {}).get("end") or "—")
        return f"自定义 {start} ~ {end}"
    if mode.startswith("t") and mode[1:].isdigit():
        return f"T-{mode[1:]} 交易日"
    return "默认 T-1"


def _validate_scheduled_task(payload: dict, *, partial: bool = False) -> dict:
    """校验定时任务字段，返回归一化后的可写字段；部分更新只含出现的字段。"""
    out: dict = {}
    if not partial or "name" in payload:
        name = str(payload.get("name") or "").strip()
        if not name:
            raise ValueError("任务名称不能为空")
        out["name"] = name
    if not partial or "kind" in payload:
        kind = str(payload.get("kind") or "").strip()
        if kind not in SCHED_TASK_KINDS:
            raise ValueError(f"任务类型应为 {' / '.join(SCHED_TASK_KINDS)}")
        out["kind"] = kind
    if not partial or "params" in payload:
        params = payload.get("params") or {}
        if not isinstance(params, dict):
            raise ValueError("params 应为对象")
        # 保存前预解析一次，非法窗口（如 t0 / custom 缺日期）在写入前就报错
        if "window" in params:
            _resolve_task_window(params)
        out["params"] = params
    if not partial or "time" in payload:
        tm = str(payload.get("time") or "").strip()
        try:
            datetime.strptime(tm, "%H:%M")
        except (ValueError, TypeError):
            raise ValueError("time 应为 HH:MM（24 小时制）")
        out["time"] = tm
    if not partial or "enabled" in payload:
        out["enabled"] = bool(payload.get("enabled", True))
    for field in ("catch_up_minutes", "repeat_minutes"):
        if not partial or field in payload:
            try:
                value = int(payload.get(field, 30 if field == "catch_up_minutes" else 0))
            except (ValueError, TypeError):
                raise ValueError(f"{field} 应为 0~720 的整数")
            if not 0 <= value <= 720:
                raise ValueError(f"{field} 应为 0~720 的整数")
            out[field] = value
    return out


def _scheduled_task_catalog() -> dict:
    db = _db_path(_cfg())
    tasks = storage.list_scheduled_tasks(db) if db else []
    now = datetime.now()
    view = []
    for t in tasks:
        try:
            due = datetime.combine(now.date(), datetime.strptime(t["time"], "%H:%M").time())
            next_run = due.strftime("%Y-%m-%d %H:%M") if due > now else (
                (due + timedelta(days=1)).strftime("%Y-%m-%d %H:%M"))
        except (ValueError, TypeError):
            next_run = "-"
        last = TASK_CENTER.last_scheduled_at(now.strftime("%Y-%m-%d"), name=t["name"])
        view.append({**t, "next_run": next_run, "last_trigger": last,
                     "window_desc": _window_desc(t.get("params")),
                     "kind_name": SCHED_TASK_KINDS.get(t["kind"], {}).get("name", t["kind"])})
    return {
        "tasks": view,
        "kinds": [{"key": k, **v} for k, v in SCHED_TASK_KINDS.items()],
    }


@app.get("/api/tasks")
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


@app.get("/api/tasks/{task_id}")
def api_task(task_id: str):
    task = TASK_CENTER.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task


@app.post("/api/tasks")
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


@app.post("/api/tasks/{task_id}/cancel")
def api_task_cancel(task_id: str):
    try:
        return TASK_CENTER.cancel(task_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="任务不存在")


@app.post("/api/tasks/{task_id}/retry")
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


@app.post("/api/tasks/{task_id}/delete")
def api_task_delete(task_id: str):
    """删除任务执行留痕；运行/排队中的任务要先取消，避免删记录但任务仍在跑。"""
    try:
        result = TASK_CENTER.delete(task_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason") or "任务无法删除")
    return result


@app.get("/api/live-logs")
def api_live_logs(after: int = 0):
    """实时监控日志：返回序号大于 after 的全局日志（含定时调度），跨任务保留最近 10000 行。"""
    with _live_lock:
        _load_live_logs()
        logs = [dict(e) for e in _live_logs if e["seq"] > after]
        latest = _live_logs[-1]["seq"] if _live_logs else 0
        total = len(_live_logs)
    return {"logs": logs, "latest": latest, "total": total, "limit": LIVE_LOG_LIMIT}


@app.post("/api/collect")
def api_collect(payload: dict | None = None):
    payload = payload or {}
    macro_only = bool(payload.get("macro_only", False))
    etf_only = bool(payload.get("etf_only", False))
    index_only = bool(payload.get("index_only", False))
    start = str(payload.get("start") or "").strip() or None
    end = str(payload.get("end") or "").strip() or None
    partial = macro_only or etf_only or index_only
    kind = "collect_partial" if partial else "collect_full"
    scope = ("宏观" if macro_only else ("ETF" if etf_only else ("指数" if index_only else "全部")))
    job_id = _submit(kind, lambda: _do_collect(macro_only, etf_only, index_only, start, end),
                     name=f"{'精确' if partial else '全量'}采集（{scope}）",
                     params={"macro_only": macro_only, "etf_only": etf_only,
                             "index_only": index_only, "start": start, "end": end})
    return {"job_id": job_id}


_CATALOG_CACHE: dict = {"at": 0.0, "data": None}
_CATALOG_TTL_SEC = 120.0


@app.get("/api/catalog")
def api_catalog():
    """目录接口：结果缓存 120s。原实现每次都要重读全量 CSV 再 groupby（约 0.6s），
    而目录是配置清单、变化极少，每次刷新都重算纯属浪费。"""
    now = time.time()
    data = _CATALOG_CACHE.get("data")
    if data is not None and now - float(_CATALOG_CACHE.get("at") or 0) < _CATALOG_TTL_SEC:
        return data
    data = _build_catalog()
    _CATALOG_CACHE.update({"at": now, "data": data})
    return data


def _build_catalog():
    """返回可精确采集的指标/基金清单，供前端下拉。"""
    cfg = _cfg()
    macro_items = macro_catalog()
    # 用最新数据补充每个指标的数据条数与日期范围，便于用户选择
    macro_df = _read_csv("macro")
    if not macro_df.empty:
        stats = macro_df.groupby("指标代码")["日期"].agg(["count", "min", "max"]).to_dict("index")
        for item in macro_items:
            s = stats.get(item["code"])
            if s:
                item["rows"] = int(s["count"])
                item["last_date"] = str(s["max"])
                item["first_date"] = str(s["min"])
    for item in macro_items:
        item.setdefault("rows", 0)
        item.setdefault("last_date", "")
        item.setdefault("first_date", "")

    etf_view = _etf_config_view()
    etf_codes = etf_view["codes"]
    name_map = {it["code"]: it["name"] for it in etf_view["items"]}
    listing = {it["code"]: it["listing_date"] for it in etf_view["items"]}
    etf_stats = _data_coverage("etf", "基金代码", "交易日期")
    etf_items = []
    for code in etf_codes:
        item = {
            "code": code, "name": name_map.get(code, ""), "iface": "etf.shares+nav",
            "unit": "亿份 / 亿元", "granularity": "交易日",
            "source": "上交所/深交所份额 + 天天基金净值",
            "listing_date": listing.get(code, ""),
        }
        s = etf_stats.get(code)
        if s:
            item["rows"] = int(s["count"])
            item["last_date"] = str(s["max"])
            item["first_date"] = str(s["min"])
        item.setdefault("rows", 0)
        item.setdefault("last_date", "")
        item.setdefault("first_date", "")
        etf_items.append(item)

    index_view = _index_config_view()
    index_stats = _data_coverage("index", "指数代码", "交易日期")
    index_items = []
    for it in index_view["items"]:
        code = it["code"]
        item = {
            "code": code, "name": it.get("name", ""), "iface": f"index.{code}",
            "unit": "点", "granularity": "交易日", "source": "新浪财经（akshare）",
        }
        s = index_stats.get(code)
        if s:
            item["rows"] = int(s["count"])
            item["last_date"] = str(s["max"])
            item["first_date"] = str(s["min"])
        item.setdefault("rows", 0)
        item.setdefault("last_date", "")
        item.setdefault("first_date", "")
        index_items.append(item)

    # 交易：三类原始数据源
    from collectors.trade import catalog as trade_source_catalog
    trade_items = []
    for it in trade_source_catalog():
        item = dict(it)
        item.setdefault("rows", 0)
        item.setdefault("last_date", "")
        item.setdefault("first_date", "")
        try:
            dates = storage.trade_raw_dates(_db_path(cfg), it["code"])
            if dates:
                item["rows"] = len(dates) if it["code"] != "snapshot" else "—"
                item["first_date"] = dates[0]
                item["last_date"] = dates[-1]
        except Exception:
            pass
        trade_items.append(item)

    return {
        "macro": macro_items,
        "etf": etf_items,
        "index": index_items,
        "trade": trade_items,
        "defaults": {
            "macro_start": cfg.get("macro", {}).get("start_date", ""),
            "etf_start": cfg.get("etf", {}).get("start_date", ""),
            "etf_end": cfg.get("etf", {}).get("end_date", ""),
            "index_start": cfg.get("index", {}).get("start_date", ""),
            "index_end": cfg.get("index", {}).get("end_date", ""),
            "index_lookback": cfg.get("index", {}).get("lookback_days", 1),
        },
        "keep_snapshots": cfg.get("output", {}).get("keep_snapshots", 3),
    }


@app.post("/api/import/etf")
async def api_import_etf(files: list[UploadFile] = File(...)):
    """导入 Choice「份额与规模_<代码>.xlsx」文件，作为 ETF 采集数据写入 SQLite。"""
    from importer import check_file_limit, code_from_filename, import_choice_file

    try:
        check_file_limit(files)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    cfg = _cfg()
    db_path = _db_path(cfg)
    if not db_path:
        raise HTTPException(status_code=400, detail="当前为文件模式，导入需要启用 SQLite 存储")
    # 文件导入仅允许已在 ETF 采样配置中的标的；文件名代码不在配置内时返回报错信息
    allowed_codes = set(_etf_config_view()["codes"])

    results: list[dict] = []
    errors: list[dict] = []
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S_import")
    # 导入计入接口监控：每个文件一条记录（成功/失败、行数、耗时、真实运行时刻）
    monitor = Monitor(MAIN_BASE, run_type="import",
                      history_path=_history_path(cfg), db_path=db_path)
    monitor.run_id = run_id  # 与 ETF 数据行 run_id 保持一致，便于追溯
    logger.info("ETF 文件导入开始：run_id=%s，共 %d 个文件", run_id, len(files))
    # 文件名是标的代码的来源（份额与规模_<代码>.xlsx），临时目录内必须保留原名
    tmp_dir = Path(tempfile.mkdtemp(prefix="etf_import_"))
    try:
        for upload in files:
            name = Path(upload.filename or "").name
            if not name.lower().endswith((".xlsx", ".xlsm")):
                msg = "仅支持 .xlsx/.xlsm 文件"
                logger.warning("ETF 文件导入跳过 [%s]：%s", name, msg)
                errors.append({"file": name, "error": msg})
                continue
            # 校验标的是否已在 ETF 采样配置中：仅文件名符合命名规则且代码在配置内才允许导入
            try:
                fcode = code_from_filename(name)
            except ValueError as exc:
                msg = str(exc)
                logger.warning("ETF 文件导入跳过 [%s]：%s", name, msg)
                errors.append({"file": name, "error": msg})
                continue
            if fcode not in allowed_codes:
                msg = f"标的 {fcode} 不在 ETF 采样配置中，请先在「ETF 标的配置」添加后再导入"
                logger.warning("ETF 文件导入拒绝 [%s]：%s", name, msg)
                errors.append({"file": name, "error": msg})
                continue
            target = tmp_dir / name
            try:
                with target.open("wb") as handle:
                    handle.write(await upload.read())
                summary = import_choice_file(target, db_path, run_id=run_id,
                                             display_name=name, monitor=monitor)
                results.append(summary)
                logger.info("ETF 文件导入成功 [%s]：标的 %s，%d 行（%s ~ %s）",
                            name, summary["code"], summary["rows"], summary["start"], summary["end"])
            except Exception as exc:
                logger.warning("ETF 文件导入失败 [%s]：%s", name, exc)
                errors.append({"file": name, "error": str(exc)})
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)
    # 前置校验失败（扩展名 / 文件名格式 / 标的未配置）也补一条监控记录，保证文件数统计完整
    precheck_errors = ("仅支持 .xlsx/.xlsm 文件", "文件名需符合", "不在 ETF 采样配置中")
    for err in errors:
        if any(mark in err["error"] for mark in precheck_errors) and not any(
            rec["interface_name"].endswith(f"({err['file']})") for rec in monitor.records
        ):
            monitor.record(
                category="ETF", interface_key="etf.import",
                interface_name=f"Choice份额规模导入({err['file']})",
                status="failed", attempts=1, rows=0, error=err["error"],
                params={"file": err["file"]}, duration_sec=0.0,
            )
    monitor.save()
    logger.info("ETF 文件导入结束：run_id=%s，成功 %d / 失败 %d / 共 %d 行",
                run_id, len(results), len(errors), sum(r["rows"] for r in results))

    return {
        "ok": not errors,
        "run_id": run_id,
        "imported": results,
        "errors": errors,
        "total_rows": sum(r["rows"] for r in results),
    }


@app.get("/api/macro/config")
def api_macro_config_get():
    """返回当前宏观采集配置（月度区间）。"""
    macro = _cfg().get("macro", {})
    return {
        "start_date": macro.get("start_date", ""),
        "end_date": macro.get("end_date", ""),
    }


@app.post("/api/macro/config")
def api_macro_config_set(payload: dict):
    """更新宏观采集默认区间；保留 YYYY-MM / YYYY-MM-DD 两种输入。"""
    cfg = _cfg()
    macro = cfg.setdefault("macro", {})
    updated = False
    for key in ("start_date", "end_date"):
        if key not in payload:
            continue
        val = str(payload[key] or "").strip()
        if val:
            try:
                datetime.strptime(val[:7], "%Y-%m")
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=f"{key} 格式应为 YYYY-MM 或 YYYY-MM-DD") from exc
        macro[key] = val
        updated = True
    if not updated:
        raise HTTPException(status_code=400, detail="无有效配置项")
    cfg["macro"] = macro
    _save_config(cfg)
    return {
        "ok": True,
        "config": {
            "start_date": macro.get("start_date", ""),
            "end_date": macro.get("end_date", ""),
        },
    }


@app.get("/api/trade/config")
def api_trade_config_get():
    """返回交易采集配置：参与采集的原始数据源 + 兼容日期字段 + 可选项清单。

    默认采集区间由 /api/schedule-windows 动态给出，不读取这里的兼容日期字段。
    """
    from collectors.trade import RAW_KEYS, catalog as trade_source_catalog
    cfg = _cfg()
    trade = cfg.get("trade", {})
    valid = {it["code"] for it in trade_source_catalog()}
    raw_sources = trade.get("sources")
    if raw_sources is None:  # 缺省回退到采集器默认源
        raw_sources = list(RAW_KEYS)
    sources = [str(s).strip() for s in raw_sources if str(s).strip()]
    sources = [s for s in sources if s in valid]
    return {
        "sources": sources,
        "start_date": trade.get("start_date", ""),
        "end_date": trade.get("end_date", ""),
        "catalog": trade_source_catalog(),
    }


@app.post("/api/trade/config")
def api_trade_config_set(payload: dict):
    """更新交易采集配置。sources 仅接受合法原始源代码；日期字段仅兼容保留，不影响默认窗口。"""
    from collectors.trade import catalog as trade_source_catalog
    cfg = _cfg()
    trade = cfg.setdefault("trade", {})
    valid = {it["code"] for it in trade_source_catalog()}
    updated = False
    if "sources" in payload:
        raw = payload["sources"]
        if isinstance(raw, str):
            raw = [s.strip() for s in raw.split(",") if s.strip()]
        if not isinstance(raw, list):
            raise HTTPException(status_code=400, detail="sources 必须为数组或逗号分隔字符串")
        bad = [str(s).strip() for s in raw if str(s).strip() not in valid]
        if bad:
            raise HTTPException(status_code=400, detail=f"未知交易源：{'、'.join(bad)}；可选 {'/'.join(sorted(valid))}")
        # 去重保序
        seen, sources = set(), []
        for s in raw:
            s = str(s).strip()
            if s in valid and s not in seen:
                seen.add(s); sources.append(s)
        trade["sources"] = sources
        updated = True
    for key in ("start_date", "end_date"):
        if key in payload:
            val = str(payload[key] or "").strip()
            if val:
                try:
                    datetime.strptime(val, "%Y-%m-%d")
                except ValueError as exc:
                    raise HTTPException(status_code=400, detail=f"{key} 格式应为 YYYY-MM-DD") from exc
            trade[key] = val
            updated = True
    if not updated:
        raise HTTPException(status_code=400, detail="无有效配置项")
    cfg["trade"] = trade
    _save_config(cfg)
    return {
        "ok": True,
        "config": {
            "sources": trade.get("sources", []),
            "start_date": trade.get("start_date", ""),
            "end_date": trade.get("end_date", ""),
        },
    }


@app.get("/api/etf/config")
def api_etf_config_get():
    """返回当前 ETF 标的配置（代码、名称、上市日期、区间）。"""
    return _etf_config_view()


@app.post("/api/etf/config")
def api_etf_config_set(payload: dict):
    """灵活配置 ETF：增删改代码清单、日期区间、默认交易日数；SQLite 为权威源。"""
    cfg = _cfg()
    db_path = _db_path(cfg)
    etf = storage.get_etf_config(db_path, cfg.get("etf", {})) if db_path else cfg.setdefault("etf", {})

    updated = False
    if "codes" in payload:
        raw = payload["codes"]
        if isinstance(raw, str):
            raw = [c.strip() for c in raw.split(",") if c.strip()]
        if not isinstance(raw, list):
            raise HTTPException(status_code=400, detail="codes 应为数组或逗号分隔字符串")
        codes: list[str] = []
        for c in raw:
            s = str(c).strip()
            if not s:
                continue
            if not s.isdigit() or len(s) > 6:
                raise HTTPException(status_code=400, detail=f"无效的基金代码：{c}")
            s = s.zfill(6)
            if s not in codes:
                codes.append(s)
        if len(codes) > 50:
            raise HTTPException(status_code=400, detail="ETF 标的数量上限 50 只")
        etf["codes"] = codes
        listing = etf.get("listing_dates") or {}
        etf["listing_dates"] = {k: v for k, v in listing.items() if k in codes}
        names = etf.get("names") or {}
        etf["names"] = {k: v for k, v in names.items() if k in codes}
        tags = etf.get("tags") or {}
        etf["tags"] = {k: v for k, v in tags.items() if k in codes}
        updated = True

    for key in ("start_date", "end_date"):
        if key in payload:
            val = str(payload[key] or "").strip()
            if val:
                try:
                    datetime.strptime(val, "%Y-%m-%d")
                except ValueError:
                    raise HTTPException(status_code=400, detail=f"{key} 格式应为 YYYY-MM-DD")
            etf[key] = val
            updated = True

    if "default_trade_days" in payload:
        try:
            n = int(payload["default_trade_days"])
            if not (1 <= n <= 500):
                raise ValueError
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="default_trade_days 应为 1~500 的整数")
        etf["default_trade_days"] = n
        updated = True

    if "tags" in payload:
        raw = payload["tags"]
        if isinstance(raw, list):
            raw = {
                str(item.get("code", "")).strip().zfill(6): item.get("tags", [])
                for item in raw if isinstance(item, dict)
            }
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="tags 应为 {代码: [标签]} 或 [{code, tags}]")
        allowed = set(ETF_TAG_OPTIONS)
        ordered_options = list(ETF_TAG_OPTIONS)
        cleaned: dict[str, list[str]] = {}
        for key, val in raw.items():
            code = str(key).strip().zfill(6)
            if code not in etf.get("codes", []):
                raise HTTPException(status_code=400, detail=f"标签对应的 ETF 未配置：{code}")
            tags = val if isinstance(val, list) else str(val).split(",")
            tags = [str(t).strip() for t in tags if str(t).strip()]
            bad = [t for t in tags if t not in allowed]
            if bad:
                raise HTTPException(
                    status_code=400,
                    detail=f"ETF {code} 标签无效：{'、'.join(bad)}；可选 {'/'.join(ETF_TAG_OPTIONS)}",
                )
            ordered = [t for t in ordered_options if t in tags]
            if ordered:
                cleaned[code] = ordered
        etf["tags"] = cleaned
        updated = True

    # 名称：{代码: 名称}，仅接受已配置标的；空值视为清除该项。
    if "names" in payload:
        raw = payload["names"]
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="names 应为 {代码: 名称}")
        names = dict(etf.get("names") or {})
        for key, val in raw.items():
            code = str(key).strip().zfill(6)
            if code not in etf.get("codes", []):
                raise HTTPException(status_code=400, detail=f"名称对应的 ETF 未配置：{code}")
            name = str(val or "").strip()
            if name:
                names[code] = name
            else:
                names.pop(code, None)
        etf["names"] = {k: v for k, v in names.items() if k in etf.get("codes", [])}
        updated = True

    # 上市日期：{代码: YYYY-MM-DD}，仅接受已配置标的；空值视为清除。
    if "listing_dates" in payload:
        raw = payload["listing_dates"]
        if not isinstance(raw, dict):
            raise HTTPException(status_code=400, detail="listing_dates 应为 {代码: YYYY-MM-DD}")
        listing = dict(etf.get("listing_dates") or {})
        for key, val in raw.items():
            code = str(key).strip().zfill(6)
            if code not in etf.get("codes", []):
                raise HTTPException(status_code=400, detail=f"上市日期对应的 ETF 未配置：{code}")
            date = str(val or "").strip()
            if date:
                try:
                    datetime.strptime(date, "%Y-%m-%d")
                except ValueError:
                    raise HTTPException(status_code=400, detail=f"{code} 上市日期格式应为 YYYY-MM-DD")
                listing[code] = date
            else:
                listing.pop(code, None)
        etf["listing_dates"] = {k: v for k, v in listing.items() if k in etf.get("codes", [])}
        updated = True

    if not updated:
        raise HTTPException(status_code=400, detail="无有效配置项")

    if db_path:
        storage.save_etf_config(db_path, etf)
        cfg["etf"] = etf
    _save_config(cfg)  # config.json 仅作镜像，便于回滚
    logger.info("ETF 配置已更新：%d 只标的", len(etf.get("codes", [])))
    _invalidate_dash_cache()  # ETF 代码/标签变化影响看板分组
    return {"ok": True, "config": _etf_config_view()}


@app.get("/api/index/config")
def api_index_config_get():
    """返回当前指数标的配置（代码、名称、区间、回看天数）。"""
    return _index_config_view()


@app.post("/api/index/config")
def api_index_config_set(payload: dict):
    """灵活配置指数标的：增删改代码清单、日期区间、回看天数；SQLite 为权威源。"""
    cfg = _cfg()
    db_path = _db_path(cfg)
    idx = storage.get_index_config(db_path, cfg.get("index", {})) if db_path else cfg.setdefault("index", {})

    known = {it["code"] for it in index_catalog()}
    updated = False
    if "codes" in payload:
        raw = payload["codes"]
        if isinstance(raw, str):
            raw = [c.strip() for c in raw.split(",") if c.strip()]
        if not isinstance(raw, list):
            raise HTTPException(status_code=400, detail="codes 应为数组或逗号分隔字符串")
        codes: list[str] = []
        for c in raw:
            s = str(c).strip()
            if not s.isdigit() or len(s) > 6:
                raise HTTPException(status_code=400, detail=f"无效的指数代码：{c}")
            s = s.zfill(6)
            if s not in known:
                raise HTTPException(status_code=400, detail=f"不支持的指数代码：{s}")
            if s not in codes:
                codes.append(s)
        if len(codes) > 20:
            raise HTTPException(status_code=400, detail="指数标的数量上限 20 个")
        idx["codes"] = codes
        updated = True

    for key in ("start_date", "end_date"):
        if key in payload:
            val = str(payload[key] or "").strip()
            if val:
                try:
                    datetime.strptime(val, "%Y-%m-%d")
                except ValueError:
                    raise HTTPException(status_code=400, detail=f"{key} 格式应为 YYYY-MM-DD")
            idx[key] = val
            updated = True

    if "lookback_days" in payload:
        try:
            n = int(payload["lookback_days"])
            if not (1 <= n <= 3650):
                raise ValueError
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="lookback_days 应为 1~3650 的整数")
        idx["lookback_days"] = n
        updated = True

    if not updated:
        raise HTTPException(status_code=400, detail="无有效配置项")

    if db_path:
        storage.save_index_config(db_path, idx)
        cfg["index"] = idx
    _save_config(cfg)  # config.json 仅作镜像，便于回滚
    logger.info("指数配置已更新：%d 个标的", len(idx.get("codes", [])))
    _invalidate_dash_cache()  # 指数清单变化影响叠加指数下拉与图线
    return {"ok": True, "config": _index_config_view()}


@app.post("/api/collect/interface")
def api_collect_interface(payload: dict):
    """按类别 + 指标/基金/指数代码 + 时间范围精确采集。"""
    category = payload.get("category")
    if category == "trade":
        sources = payload.get("codes") or payload.get("sources") or []
        if isinstance(sources, str):
            sources = [s.strip() for s in sources.split(",") if s.strip()]
        sources = [s for s in sources if s in TRADE_RAW_TABLES]
        start = (payload.get("start") or "").strip() or None
        end = (payload.get("end") or "").strip() or None
        job_id = _submit("collect_trade", lambda: _do_collect_trade(sources or None, start, end),
                         name="交易数据采集",
                         params={"sources": sources or [], "start": start, "end": end})
        return {"job_id": job_id}
    if category not in ("macro", "etf", "index"):
        raise HTTPException(status_code=400, detail="category 应为 macro、etf、index 或 trade")
    raw_codes = payload.get("codes") or []
    if isinstance(raw_codes, str):
        raw_codes = [c.strip() for c in raw_codes.split(",") if c.strip()]
    codes = [str(c).strip() for c in raw_codes if str(c).strip()]
    start = (payload.get("start") or "").strip() or None
    end = (payload.get("end") or "").strip() or None
    job_id = _submit("collect_partial", lambda: _do_collect_interface(category, codes, start, end),
                     name=f"精确采集（{category} · {len(codes)} 项）",
                     params={"category": category, "codes": codes, "start": start, "end": end})
    return {"job_id": job_id}


@app.post("/api/clean/preview")
def api_clean_preview(payload: dict | None = None):
    """预览按类别/细分口径/时间范围将删除的行数（只读，不修改数据）。"""
    payload = payload or {}
    category = payload.get("category")
    if category not in storage.CLEAN_TARGETS:
        raise HTTPException(status_code=400, detail="category 应为 macro、etf 或 index")
    code = str(payload.get("code") or "").strip() or None
    start = str(payload.get("start") or "").strip() or None
    end = str(payload.get("end") or "").strip() or None
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=400, detail="未配置 SQLite 主存储，无法清理")
    try:
        return storage.preview_clean(db, category, code, start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/clean")
def api_clean(payload: dict | None = None):
    """执行清理：必须显式 confirm=true；不触发采集，不影响配置与监控数据。"""
    payload = payload or {}
    if payload.get("confirm") is not True:
        raise HTTPException(status_code=400, detail="缺少 confirm=true，拒绝清理")
    category = payload.get("category")
    if category not in storage.CLEAN_TARGETS:
        raise HTTPException(status_code=400, detail="category 应为 macro、etf 或 index")
    code = str(payload.get("code") or "").strip() or None
    start = str(payload.get("start") or "").strip() or None
    end = str(payload.get("end") or "").strip() or None
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=400, detail="未配置 SQLite 主存储，无法清理")
    try:
        result = storage.clean_data(db, category, code, start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    logger.warning("Web 触发数据清理：%s", result)
    _invalidate_dash_cache()  # 清理改动了业务表，看板缓存失效
    return result


@app.post("/api/monitor/clean/preview")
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


@app.post("/api/monitor/clean")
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


@app.post("/api/retry")
def api_retry():
    job_id = _submit("retry_failed", _do_retry, name="失败接口重跑", trigger="retry")
    return {"job_id": job_id}


@app.post("/api/retry/task")
def api_retry_task(payload: dict):
    """监控失败明细：按任务ID重跑单条失败任务。"""
    task_id = str(payload.get("task_id") or "").strip()
    if not task_id:
        raise HTTPException(status_code=400, detail="缺少 task_id")
    job_id = _submit("retry_failed", lambda: _do_retry_task(task_id),
                     name="失败任务重跑", params={"source_task": task_id}, trigger="retry")
    return {"job_id": job_id}


def _schedule_windows() -> dict:
    """按真实配置计算定时调度各类别的采集时间窗口，供前端展示（杜绝硬编码）。

    与采集链路（main._collect / collect_etf / collect_index）使用同一配置源与交易日锚点：
    - 宏观：当前月往前 N 个月（N=scheduler.macro_lookback_months），含当月
    - ETF：最近 default_trade_days 个已结束交易日；不读取持久化 start_date/end_date
    - 指数：最近一个已结束交易日（start=end）
    - 交易：最近一个已结束交易日（start=end）
    """
    cfg = _cfg()
    sched = _scheduler_cfg()
    db_path = _db_path(cfg)

    # 宏观月份窗口
    lb = max(0, min(int(sched.get("macro_lookback_months", 2) or 0), 12))
    now = datetime.now()
    end_month = now.strftime("%Y-%m")
    total = now.year * 12 + (now.month - 1) - lb
    start_month = f"{total // 12:04d}-{total % 12 + 1:02d}"

    last_day = last_completed_trade_day()

    # ETF 窗口：不再读取持久化 start_date/end_date，统一按交易日锚点回推最近 N 个已结束交易日
    etf = storage.get_etf_config(db_path, cfg.get("etf", {})) if db_path else cfg.get("etf", {})
    etf_days = int(etf.get("default_trade_days", storage.DEFAULT_ETF_CONFIG["default_trade_days"]) or 1)
    etf_end = last_day
    # 交易日历可用时给出真实起止，否则以"最近 N 个交易日 + 结束日"描述
    try:
        import pandas as _pd
        from collectors.ak_compat import trade_calendar as _trade_calendar
        cal = _pd.to_datetime(_trade_calendar()["trade_date"], errors="coerce")
        days = sorted(d.strftime("%Y-%m-%d") for d in cal if _pd.notna(d) and d.strftime("%Y-%m-%d") <= etf_end)
        etf_start = days[-etf_days] if len(days) >= etf_days else (days[0] if days else etf_end)
    except Exception:
        etf_start = f"最近{etf_days}个交易日（起）"

    # 指数窗口：与 ETF / 交易一致，始终锚定最近一个已结束交易日；不读取持久化 start_date/end_date
    idx_start = idx_end = last_day

    return {
        "macro": {"start": start_month, "end": end_month, "months": lb + 1},
        "etf": {"start": etf_start, "end": etf_end, "days": etf_days},
        "index": {"start": idx_start, "end": idx_end},
        "trade": {"start": last_day, "end": last_day},
        "last_trade_date": last_day,
    }


@app.get("/api/schedule-windows")
def api_schedule_windows():
    return _schedule_windows()


@app.get("/api/scheduler")
def api_scheduler_get():
    return _scheduler_cfg_view()


@app.post("/api/scheduler")
def api_scheduler_set(payload: dict):
    allowed = {"enabled", "time", "run_type", "pipeline", "flow",
               "catch_up_minutes", "repeat_minutes", "macro_lookback_months"}
    if not any(k in payload for k in allowed):
        raise HTTPException(status_code=400, detail="无有效配置项")
    # 唯一真相源：SQLite scheduler_config。config.json 保留镜像用于回滚基线。
    sched = _scheduler_cfg()
    if "enabled" in payload:
        sched["enabled"] = bool(payload["enabled"])
    if "time" in payload:
        try:
            datetime.strptime(payload["time"], "%H:%M")
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="时间格式应为 HH:MM")
        sched["time"] = payload["time"]
    if "run_type" in payload:
        if payload["run_type"] not in RUN_TYPES:
            raise HTTPException(status_code=400, detail=f"run_type 应为 {'/'.join(RUN_TYPES)}")
        sched["run_type"] = payload["run_type"]
    if "pipeline" in payload:
        if payload["pipeline"] not in PIPELINE_PRESETS:
            raise HTTPException(
                status_code=400,
                detail=f"pipeline 应为 {' / '.join(PIPELINE_PRESETS)}")
        sched["pipeline"] = payload["pipeline"]
        if payload["pipeline"] != "custom":
            # 切回预设模板时清空自定义步骤，避免下次切到 custom 时残留旧配置
            sched["flow"] = []
    if "flow" in payload:
        try:
            steps = _normalize_flow(payload["flow"])
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        if not steps:
            raise HTTPException(status_code=400, detail="自定义编排至少需要 1 个步骤")
        sched["flow"] = steps
        sched["pipeline"] = "custom"
    if "catch_up_minutes" in payload:
        try:
            minutes = int(payload["catch_up_minutes"])
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="catch_up_minutes 应为 0~720 的整数")
        if not 0 <= minutes <= 720:
            raise HTTPException(status_code=400, detail="catch_up_minutes 应为 0~720 的整数")
        sched["catch_up_minutes"] = minutes
    if "repeat_minutes" in payload:
        try:
            repeat = int(payload["repeat_minutes"])
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="repeat_minutes 应为 0~720 的整数")
        if not 0 <= repeat <= 720:
            raise HTTPException(status_code=400, detail="repeat_minutes 应为 0~720 的整数（0=每天仅一次）")
        sched["repeat_minutes"] = repeat
    if "macro_lookback_months" in payload:
        try:
            lookback = int(payload["macro_lookback_months"])
        except (ValueError, TypeError):
            raise HTTPException(status_code=400, detail="macro_lookback_months 应为 0~12 的整数")
        if not 0 <= lookback <= 12:
            raise HTTPException(status_code=400, detail="macro_lookback_months 应为 0~12 的整数")
        sched["macro_lookback_months"] = lookback
    cfg = _cfg()
    db_path = _db_path(cfg)
    if db_path:
        storage.save_scheduler_config(db_path, sched)
    # 同步镜像回 config.json（仅回滚基线，运行时以 SQLite 为准）
    cfg["scheduler"] = sched
    CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "config": api_scheduler_get()}


@app.get("/api/scheduled-tasks")
def api_scheduled_tasks_list():
    """定时任务清单 + 可执行类型目录（创建/编辑表单的数据源）。"""
    return _scheduled_task_catalog()


@app.post("/api/scheduled-tasks")
def api_scheduled_tasks_create(payload: dict):
    try:
        data = _validate_scheduled_task(payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    try:
        task = storage.create_scheduled_task(db, data)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"ok": True, "task": task}


@app.put("/api/scheduled-tasks/{task_id}")
def api_scheduled_tasks_update(task_id: str, payload: dict):
    if not payload:
        raise HTTPException(status_code=400, detail="无有效配置项")
    try:
        patch = _validate_scheduled_task(payload, partial=True)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    task = storage.update_scheduled_task(db, task_id, patch)
    if task is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return {"ok": True, "task": task}


@app.delete("/api/scheduled-tasks/{task_id}")
def api_scheduled_tasks_delete(task_id: str):
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    if not storage.delete_scheduled_task(db, task_id):
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return {"ok": True, "id": task_id}


@app.post("/api/scheduled-tasks/{task_id}/run")
def api_scheduled_tasks_run(task_id: str):
    """手动触发一次定时任务（按该任务的类型/参数），不写调度冷却留痕。"""
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    task = storage.get_scheduled_task(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    try:
        runner, _name, params = _build_task_runner(task["kind"], task.get("params") or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    task_id_new = _submit_runner(task["kind"], runner, name=task["name"],
                                 params=params, trigger="manual")
    return {"ok": True, "task_id": task_id_new, "id": task_id_new}


@app.get("/api/health")
def api_health():
    return {"status": "ok", "time": datetime.now().strftime("%Y-%m-%d %H:%M:%S")}


@app.get("/api/security/status")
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


# 字体 MIME 类型：Python 默认未注册 woff/woff2，会退化为 octet-stream。
mimetypes.add_type("font/woff2", ".woff2")
mimetypes.add_type("font/woff", ".woff")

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


app.mount("/static", _NoCacheStaticFiles(directory=BASE_DIR / "static"), name="static")

# 传输层压缩：CSS/JS/JSON 实测可压掉 68%~86%，公网与移动网络下提速最明显。
# 注册在 mount 之后，使其成为最外层中间件，同时覆盖静态资源、鉴权 401 与接口响应。
# compresslevel 用 6 而非默认 9：看板大 JSON（2.7MB）实测 9 级要 722ms 且同步压缩会
# 阻塞事件循环（拖慢同时进行的其它请求），6 级仅 258ms 且体积几乎相同（715KB vs 713KB）。
app.add_middleware(GZipMiddleware, minimum_size=1024, compresslevel=6)


def main():
    parser = argparse.ArgumentParser(description="投研大盘数据采集系统 Web 看板")
    parser.add_argument("--host", default=None, help="监听地址（覆盖配置）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（覆盖配置）")
    args = parser.parse_args()
    cfg = _cfg().get("web", {})
    host = args.host or cfg.get("host", "0.0.0.0")
    env_port = os.environ.get("PORT")
    port = args.port or (int(env_port) if env_port else cfg.get("port", 8000))

    # 任务中心收尾：上次进程遗留的 queued/running 记录标记为中断，避免状态卡在「运行中」
    try:
        TASK_CENTER.recover_stale()
    except Exception as exc:  # noqa: BLE001
        logger.warning("任务收尾失败：%s", exc)

    # 权限初始化：库里无用户时建默认管理员 admin/admin123；顺带清理过期会话。
    # 只在确实缺失时写入，绝不覆盖已有账号与密码。
    try:
        auth_db = _db_path(_cfg())
        if auth_db and _auth_enabled():
            auth.ensure_default_admin(auth_db)
            auth.purge_expired(auth_db)
    except Exception as exc:  # noqa: BLE001
        logger.warning("权限初始化失败：%s", exc)

    # 服务启动 / 重启为纯只读动作：不清空数据，也不触发任何采集。
    # 数据仅在看板手动采集或定时调度到点时更新。
    # DWS 汇总层按水位懒加载：启动时仅在落后（如换版本/换库）时补建，正常重启直接跳过。
    try:
        from processors import dw as dw_etl

        dw_path = _db_path(_cfg())
        if dw_path:
            info = dw_etl.refresh_dws(dw_path)
            if info.get("rebuilt"):
                logger.info("启动时补建 DWS：%d 行，%d ms", info["rows"], info["ms"])
    except Exception as exc:  # noqa: BLE001 - 建不出来也不该阻断服务启动
        logger.warning("启动时检查 DWS 失败：%s", exc)

    # 预热：交易日历（/api/status 依赖）与 ETF 名称快照在后台线程里加载，
    # 首个页面请求不再为这两件事等上几百毫秒到十几秒。
    def _warm_up():
        try:
            last_completed_trade_day()
        except Exception as exc:  # noqa: BLE001
            logger.debug("交易日历预热失败：%s", exc)
        try:
            _fund_name_map()
        except Exception as exc:  # noqa: BLE001
            logger.debug("ETF 名称快照预热失败：%s", exc)

    threading.Thread(target=_warm_up, daemon=True, name="warm-up").start()

    # 定时任务种子：首次启动写入「两融账户采集」等默认任务；已改过的任务不覆盖。
    try:
        sched_db = _db_path(_cfg())
        if sched_db:
            added = storage.seed_scheduled_tasks(sched_db)
            if added:
                logger.info("定时任务种子写入：%d 条（可在任务调度页增删改）", added)
    except Exception as exc:  # noqa: BLE001 - 种子失败不该阻断服务
        logger.warning("定时任务种子写入失败：%s", exc)

    scheduler.start()
    logger.info("投研大盘数据采集系统启动：http://127.0.0.1:%d", port)
    uvicorn.run(app, host=host, port=port, log_level="warning")


if __name__ == "__main__":
    main()
