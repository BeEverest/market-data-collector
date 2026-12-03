"""采集触发、目录、ETF 导入、精确采集、数据清理与重试接口。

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
    TRADE_RAW_TABLES, _CATALOG_CACHE, _CATALOG_TTL_SEC, app, logger, MAIN_BASE
)
from .runtime import (  # noqa: F401
    _cfg, _db_path, _etf_config_view, _history_path, _index_config_view, _invalidate_dash_cache
)
from .tasks import (  # noqa: F401
    _do_collect, _do_collect_interface, _do_collect_trade, _do_retry, _do_retry_task, _submit
)
from .dataio import (  # noqa: F401
    _data_coverage, _read_csv
)

@router.post("/api/collect")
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

@router.get("/api/catalog")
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

@router.post("/api/import/etf")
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

@router.post("/api/collect/interface")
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

@router.post("/api/clean/preview")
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

@router.post("/api/clean")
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

@router.post("/api/retry")
def api_retry():
    job_id = _submit("retry_failed", _do_retry, name="失败接口重跑", trigger="retry")
    return {"job_id": job_id}

@router.post("/api/retry/task")
def api_retry_task(payload: dict):
    """监控失败明细：按任务ID重跑单条失败任务。"""
    task_id = str(payload.get("task_id") or "").strip()
    if not task_id:
        raise HTTPException(status_code=400, detail="缺少 task_id")
    job_id = _submit("retry_failed", lambda: _do_retry_task(task_id),
                     name="失败任务重跑", params={"source_task": task_id}, trigger="retry")
    return {"job_id": job_id}
