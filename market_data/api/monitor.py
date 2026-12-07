"""运维监控接口：报告、接口耗时、失败任务、监控数据清理。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations


import pandas as pd
from fastapi import APIRouter, HTTPException

# 业务层依赖（单向，不反向引用上层）
import market_data.storage as storage
from market_data.monitoring import Monitor

router = APIRouter()

from . import runtime, dataio, state  # 模块级引用：调用时才取属性，测试打桩才能穿透
from .state import logger  # 导入期使用（装饰器等），必须直接绑定

@router.get("/api/monitor/report")
def api_monitor_report(section: str | None = None, all: bool = False):
    """监控报表：默认只返回「运行总览」（几 KB）；按 Tab 传 section 只算所需分片。

    section 取 overview/failures/health/detail/stats，可用逗号组合；
    ``all=1`` 或 ``section=all`` 返回全部分片（约 1.26MB，仅供导出）。
    """
    only = None
    if all or (section or "").strip().lower() == "all":
        only = None
    else:
        wanted = {s.strip() for s in (section or "overview").split(",") if s.strip()}
        only = {state._MONITOR_SECTIONS.get(s, s) for s in wanted}
    cfg = runtime._cfg()
    db_path = runtime._db_path(cfg)
    monitor = Monitor(state.MAIN_BASE, history_path=runtime._history_path(cfg), db_path=db_path)
    stats_df = (storage.read_collection_stats(db_path)
                if db_path and (only is None or "采集量统计" in only) else pd.DataFrame())
    report = monitor.build_report(stats_df=stats_df, sections=only)
    return {sheet: dataio._frame_to_records(df) for sheet, df in report.items()}

@router.get("/api/monitor/api-timing")
def api_monitor_api_timing(start: str | None = None, end: str | None = None,
                           cache_status: str | None = None, keyword: str | None = None,
                           page: int = 1, page_size: int = 25):
    """看板接口耗时监控：汇总统计 + 明细分页，与采集监控分开。

    start/end 为 YYYY-MM-DD 闭区间；cache_status 取 memory/ads/miss/error/direct。
    """
    db = runtime._db_path(runtime._cfg())
    if not db:
        return {"summary": {}, "rows": [], "total": 0, "pages": 1,
                "page": 1, "page_size": page_size, "hint": "未启用 SQLite 存储"}
    summary = storage.api_timing_stats(db, start=start, end=end)
    df = storage.read_api_timing(db, start=start, end=end,
                                 cache_status=cache_status, keyword=keyword, limit=20000)
    paged = dataio._paged(df, page, page_size)
    return {"summary": summary, **paged}

@router.delete("/api/monitor/api-timing")
def api_delete_monitor_api_timing(payload: dict):
    """批量删除勾选的耗时记录；biz_key 来自明细行，只删监控表不动采集数据。"""
    raw = payload.get("biz_keys") if isinstance(payload, dict) else None
    if not isinstance(raw, list):
        raise HTTPException(status_code=400, detail="biz_keys 必须是字符串数组")
    keys = [str(k).strip() for k in raw if str(k or "").strip()]
    if not keys:
        raise HTTPException(status_code=400, detail="请至少选择一条记录")
    if len(keys) > 5000:
        raise HTTPException(status_code=400, detail="单次最多删除 5000 条记录")
    db = runtime._db_path(runtime._cfg())
    if not db:
        raise HTTPException(status_code=400, detail="未启用 SQLite 存储")
    return {"deleted": storage.delete_api_timing(db, keys), "requested": len(keys)}

@router.get("/api/monitor/failed")
def api_monitor_failed():
    cfg = runtime._cfg()
    monitor = Monitor(state.MAIN_BASE, history_path=runtime._history_path(cfg), db_path=runtime._db_path(cfg))
    return {"tasks": monitor.failed_tasks()}

@router.post("/api/monitor/clean/preview")
def api_monitor_clean_preview(payload: dict | None = None):
    """预览按口径将删除的接口监控记录数（只读）。"""
    payload = payload or {}
    db = runtime._db_path(runtime._cfg())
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

@router.post("/api/monitor/clean")
def api_monitor_clean(payload: dict | None = None):
    """执行接口监控清理：必须 confirm=true；仅删 interface_run。"""
    payload = payload or {}
    if payload.get("confirm") is not True:
        raise HTTPException(status_code=400, detail="缺少 confirm=true，拒绝清理")
    db = runtime._db_path(runtime._cfg())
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
