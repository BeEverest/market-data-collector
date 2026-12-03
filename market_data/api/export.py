"""导出与文件下载接口。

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
    BASE_DIR, app
)
from .runtime import (  # noqa: F401
    _attach_etf_tags, _cfg
)
from .dataio import (  # noqa: F401
    _export_names, _require_db
)

@router.get("/api/files")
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

@router.get("/api/download")
def api_download(name: str):
    out_dir = (BASE_DIR / _cfg().get("output", {}).get("dir", "output")).resolve()
    target = (out_dir / name).resolve()
    if not str(target).startswith(str(out_dir)) or not target.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    return FileResponse(target, filename=target.name)

@router.post("/api/export/macro")
def api_export_macro():
    config = _cfg()
    db_path = _require_db(config)
    _, df = storage.read_macro(db_path)
    files = export_macro(df, BASE_DIR, config)
    storage.log_export(db_path, "macro", files[-1], {"rows": len(df)})
    return {"files": _export_names(files, config)}

@router.post("/api/export/etf")
def api_export_etf():
    config = _cfg()
    db_path = _require_db(config)
    _, df = storage.read_etf_with_changes(db_path)
    df = _attach_etf_tags(df)
    files = export_etf(df, BASE_DIR, config)
    storage.log_export(db_path, "etf", files[-1], {"rows": len(df)})
    return {"files": _export_names(files, config)}

@router.get("/api/export/etfcalc")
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

@router.post("/api/export/index")
def api_export_index():
    config = _cfg()
    db_path = _require_db(config)
    _, df = storage.read_index(db_path)
    files = export_index(df, BASE_DIR, config)
    storage.log_export(db_path, "index", files[-1], {"rows": len(df)})
    return {"files": _export_names(files, config)}

@router.post("/api/export/monitor")
def api_export_monitor():
    config = _cfg()
    db_path = _require_db(config)
    history = storage.read_interface_runs(db_path)
    files = export_monitor(history, BASE_DIR, config)
    storage.log_export(db_path, "monitor", files[-1], {"rows": len(history)})
    return {"files": _export_names(files, config)}

@router.post("/api/export/api-timing")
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

@router.post("/api/export/full")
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
