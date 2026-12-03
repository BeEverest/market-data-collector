"""配置管理接口：宏观 / 交易 / ETF / 指数配置、调度器配置、定时任务 CRUD。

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
    CONFIG_PATH, ETF_TAG_OPTIONS, PIPELINE_PRESETS, RUN_TYPES, app, logger
)
from .runtime import (  # noqa: F401
    _cfg, _db_path, _etf_config_view, _index_config_view, _invalidate_dash_cache, _save_config, _scheduler_cfg, _scheduler_cfg_view
)
from .tasks import (  # noqa: F401
    _build_task_runner, _normalize_flow, _scheduled_task_catalog, _submit_runner, _validate_scheduled_task
)

@router.get("/api/macro/config")
def api_macro_config_get():
    """返回当前宏观采集配置（月度区间）。"""
    macro = _cfg().get("macro", {})
    return {
        "start_date": macro.get("start_date", ""),
        "end_date": macro.get("end_date", ""),
    }

@router.post("/api/macro/config")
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

@router.get("/api/trade/config")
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

@router.post("/api/trade/config")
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

@router.get("/api/etf/config")
def api_etf_config_get():
    """返回当前 ETF 标的配置（代码、名称、上市日期、区间）。"""
    return _etf_config_view()

@router.post("/api/etf/config")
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

@router.get("/api/index/config")
def api_index_config_get():
    """返回当前指数标的配置（代码、名称、区间、回看天数）。"""
    return _index_config_view()

@router.post("/api/index/config")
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

@router.get("/api/schedule-windows")
def api_schedule_windows():
    return _schedule_windows()

@router.get("/api/scheduler")
def api_scheduler_get():
    return _scheduler_cfg_view()

@router.post("/api/scheduler")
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

@router.get("/api/scheduled-tasks")
def api_scheduled_tasks_list():
    """定时任务清单 + 可执行类型目录（创建/编辑表单的数据源）。"""
    return _scheduled_task_catalog()

@router.post("/api/scheduled-tasks")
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

@router.put("/api/scheduled-tasks/{task_id}")
def api_scheduled_tasks_update(task_id: str, payload: dict):
    if not payload:
        raise HTTPException(status_code=400, detail="无有效配置项")
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    task = storage.get_scheduled_task(db, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="定时任务不存在")
    try:
        # 部分更新可能不带 kind，从存量任务取类型才能按类型校验参数
        patch = _validate_scheduled_task(payload, partial=True, kind_hint=task["kind"])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    task = storage.update_scheduled_task(db, task_id, patch)
    return {"ok": True, "task": task}

@router.delete("/api/scheduled-tasks/{task_id}")
def api_scheduled_tasks_delete(task_id: str):
    db = _db_path(_cfg())
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    if not storage.delete_scheduled_task(db, task_id):
        raise HTTPException(status_code=404, detail="定时任务不存在")
    return {"ok": True, "id": task_id}

@router.post("/api/scheduled-tasks/{task_id}/run")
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
