"""数据看板分组接口：按展示内容拆分的只读接口与单飞缓存。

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
    CRT_DIM_OPTIONS, DASH_GROUPS_NO_PERSIST, DASH_GROUP_REV, app, logger
)
from .runtime import (  # noqa: F401
    BUILD_SLOT_WAIT_SEC, BUILD_WAIT_SEC, _BUILD_SLOTS, _DASH_RESP_CACHE, _build_lock_for, _bump_build_counter, _cfg, _db_path, _db_write_gen, _fund_name_map
)
from .dataio import (  # noqa: F401
    _require_db
)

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

def _dash_group_etf_flow(loader, p, db, cfg):
    """ETF 资金流四窗口卡片：后端按维度聚合，前端不再下载全量逐日明细。

    只返回每个维度的窗口汇总（半年/月/周/日各一条），响应约 2KB；替代原先
    `etf-daily?months=0&view=total` 每次 435KB×维度的传输与解析。
    """
    dim = p.get("dim") or "all"
    dims = ETF_DAILY_DIM_TAGS if dim == "all" else {dim: ETF_DAILY_DIM_TAGS[dim]}
    # 窗口语义是「最近 N 个自然月（含本月）」，而半年卡片要从最新日回推 6 个自然月、
    # 会横跨 7 个自然月，所以读取窗口必须比 months 多一个，否则半年窗口起点被截断。
    months = max(7, int(p.get("months") or 0) + 1)
    _, etf_df = storage.read_etf_with_changes(
        db, limit=None, window_months=months)
    tags = loader.etf_config().get("tags", {})
    return {
        "dims": build_overview_flow_windows(
            etf_df, tags, dims=dims,
            windows=("day", "week", "month", "half_year")),
    }

def _dash_group_etf_daily(loader, p, db, cfg):
    """维度按日汇总（view=change 份额变化口径 / view=total 存量与累计口径）。

    不带 date：返回每日汇总行 + 区间合计。走分组缓存与单飞后，同一参数的并发
    请求只真正构建一次——原先这个接口没有缓存，24 个并发各算一遍，单请求退化到分钟级。
    """
    months = p["months"]
    win = months if (not p.get("start") and not p.get("end")) else None
    _, etf_df = storage.read_etf_with_changes(db, limit=None, window_months=win)
    return build_etf_daily_detail(
        etf_df, loader.etf_config().get("tags", {}), months, None,
        p.get("start"), p.get("end"), view=p.get("view", "change"),
        dim=p.get("dim", "huijin"))

def _dash_group_etf_daily_day(loader, p, db, cfg):
    """单日各 ETF 明细（date 必填，支持 page/page_size 服务端分页）。

    与按日汇总分开后，展开某一天只取那一天的数据，不再随汇总一起传全量。
    """
    months = p["months"]
    win = months if (not p.get("start") and not p.get("end")) else None
    _, etf_df = storage.read_etf_with_changes(db, limit=None, window_months=win)
    return build_etf_daily_detail(
        etf_df, loader.etf_config().get("tags", {}), months, p.get("date"),
        p.get("start"), p.get("end"), view=p.get("view", "change"),
        dim=p.get("dim", "huijin"),
        page=p.get("page", 1), page_size=p.get("page_size", 0),
        name_map=loader.name_map())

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
    "etf_flow": _dash_group_etf_flow,
    "etf_daily": _dash_group_etf_daily,
    "etf_daily_day": _dash_group_etf_daily_day,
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
        if p["dim"] not in CRT_DIM_OPTIONS:
            raise HTTPException(status_code=400,
                                detail="dim 仅支持 " + " / ".join(CRT_DIM_OPTIONS))
    if "overlay_index" in p:
        p["overlay_index"] = str(p["overlay_index"] or "000001").strip().zfill(6)
    if "view" in p:
        p["view"] = str(p["view"] or "change").strip().lower()
        if p["view"] not in ("change", "total"):
            raise HTTPException(status_code=400, detail="view 仅支持 change / total")
    if "date" in p:
        raw = str(p["date"] or "").strip()[:10]
        p["date"] = raw or None
    if "page" in p:
        p["page"] = max(1, int(p["page"] or 1))
    if "page_size" in p:
        p["page_size"] = max(0, min(int(p["page_size"] or 0), 1000))
    return p

def _dash_group_key(group: str, params: dict, gen: int = 0) -> tuple:
    """分组缓存键：分组 + **写库代次** + 规范化参数。

    代次必须进键。否则「保存 ETF 标签/代码」这类只改库、不改查询参数的操作，
    会让同样参数的请求继续命中旧快照（表现为标签改了但看板不更新），
    只能靠 TTL(120s) 或显式 ``_invalidate_dash_cache`` 兜底；
    CLI 采集、导入、并发线程写库都走不到显式失效，实测会长期返回旧数据。
    代次由 storage 的 ``@_bumps_version`` 统一推进（见 ``_note_db_write``），
    读路径只做一次内存比对，无 IO 成本。
    """
    return (group, gen) + tuple(sorted((str(k), str(v)) for k, v in params.items()))

def _dash_group_response(group: str, params: dict, request, response):
    cfg = _cfg()
    db = _require_db(cfg)
    params = _normalize_dash_group_params(group, params)
    key = _dash_group_key(group, params, _db_write_gen(db))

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
    persist = group not in DASH_GROUPS_NO_PERSIST
    ads_key = (f"rg{DASH_GROUP_REV}|{group}|{version}|"
               + "|".join(f"{k}={v}" for k, v in sorted(params.items())))
    if persist:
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

    if persist:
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
@router.get("/api/dashboard/meta")
def api_dash_meta(response: Response = None, request: Request = None):
    return _dash_group_response("meta", {}, request, response)

@router.get("/api/dashboard/macro")
def api_dash_macro(months: int = 12, start: str | None = None, end: str | None = None,
                   response: Response = None, request: Request = None):
    return _dash_group_response("macro", {"months": months, "start": start, "end": end},
                                request, response)

@router.get("/api/dashboard/macro-us")
def api_dash_macro_us(months: int = 12, start: str | None = None, end: str | None = None,
                      response: Response = None, request: Request = None):
    return _dash_group_response("macro_us", {"months": months, "start": start, "end": end},
                                request, response)

@router.get("/api/dashboard/fund")
def api_dash_fund(months: int = 12, start: str | None = None, end: str | None = None,
                  response: Response = None, request: Request = None):
    return _dash_group_response("fund", {"months": months, "start": start, "end": end},
                                request, response)

@router.get("/api/dashboard/etf")
def api_dash_etf(months: int = 12, start: str | None = None, end: str | None = None,
                 period: str = "day", overlay_index: str = "000001", dim: str = "all",
                 response: Response = None, request: Request = None):
    return _dash_group_response("etf", {
        "months": months, "start": start, "end": end,
        "period": period, "overlay_index": overlay_index, "dim": dim,
    }, request, response)

@router.get("/api/dashboard/etf-flow")
def api_dash_etf_flow(dim: str = "all", months: int = 6,
                      response: Response = None, request: Request = None):
    """ETF 四窗口资金流卡片：只回窗口汇总，不再让前端拉全量逐日明细。"""
    return _dash_group_response("etf_flow", {"dim": dim, "months": months},
                                request, response)

@router.get("/api/dashboard/trade")
def api_dash_trade(months: int = 12, days: int | None = None,
                   start: str | None = None, end: str | None = None,
                   response: Response = None, request: Request = None):
    return _dash_group_response("trade", {
        "months": months, "days": days, "start": start, "end": end,
    }, request, response)

@router.get("/api/dashboard/bond")
def api_dash_bond(months: int = 12, start: str | None = None, end: str | None = None,
                  response: Response = None, request: Request = None):
    return _dash_group_response("bond", {"months": months, "start": start, "end": end},
                                request, response)

@router.get("/api/dashboard/valuation")
def api_dash_valuation(months: int = 12, start: str | None = None, end: str | None = None,
                       response: Response = None, request: Request = None):
    return _dash_group_response("valuation", {"months": months, "start": start, "end": end},
                                request, response)

@router.get("/api/dashboard/etf-daily")
def api_dashboard_etf_daily(months: int = 12, date: str | None = None,
                            start: str | None = None, end: str | None = None,
                            view: str = "change", dim: str = "huijin",
                            page: int = 1, page_size: int = 0,
                            response: Response = None, request: Request = None):
    """维度按日汇总：不带 date 返回每日汇总+区间合计；带 date 转发到单日明细分组。

    dim=huijin（默认）/gold/broad；view=change 为份额变化/净流入口径，total 为存量与累计。
    start/end 为 YYYY-MM-DD 精确区间，优先于 months。
    汇总与明细共用分组缓存与单飞：同参数并发只算一次，解决原先「无缓存 + 高并发」导致
    单请求退化到分钟级的问题。
    """
    base = {"months": months, "start": start, "end": end, "view": view, "dim": dim}
    day = str(date or "").strip()[:10]
    if day:
        base.update({"date": day, "page": page, "page_size": page_size})
        return _dash_group_response("etf_daily_day", base, request, response)
    return _dash_group_response("etf_daily", base, request, response)

@router.get("/api/dashboard/etf-daily/day")
def api_dashboard_etf_daily_day(date: str, months: int = 12,
                                start: str | None = None, end: str | None = None,
                                view: str = "change", dim: str = "huijin",
                                page: int = 1, page_size: int = 0,
                                response: Response = None, request: Request = None):
    """单日各 ETF 明细（按净流入/份额降序，支持服务端分页）。

    独立入口便于前端展开某一天时只取那一天，不必与汇总一起传输。
    """
    return _dash_group_response("etf_daily_day", {
        "months": months, "start": start, "end": end, "view": view, "dim": dim,
        "date": date, "page": page, "page_size": page_size,
    }, request, response)
