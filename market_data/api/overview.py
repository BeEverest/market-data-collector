"""总览与数仓接口。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations

import json
import threading

from fastapi import APIRouter

# 业务层依赖（单向，不反向引用上层）
import market_data.storage as storage
from ..processors.dashboard import build_overview_flow_windows, build_overview_margin_windows
from ..processors.overview import build_overview_market_watch, build_overview_summary

router = APIRouter()

from . import runtime, dataio  # 模块级引用：调用时才取属性，测试打桩才能穿透
from .state import logger  # 导入期使用（装饰器等），必须直接绑定



# 总览窗口净流入卡片专用聚合缓存：一次读全量 ETF，只回两个窗口的汇总。
_OVERVIEW_FLOW_CACHE: dict = {"key": None, "data": None}

_OVERVIEW_FLOW_LOCK = threading.Lock()

# 总览「股指期货净持仓 + 主要指数估值」缓存：按数据版本缓存，与资金流卡片互不影响。
_OVERVIEW_MARKET_CACHE: dict = {"key": None, "data": None}

_OVERVIEW_MARKET_LOCK = threading.Lock()

@router.get("/api/overview/summary")
def api_overview_summary(days: int = 14):
    """总览一屏数据：资产细分、当日采集完成度、每日采集情况、最近任务运行。"""
    cfg = runtime._cfg()
    db_path = runtime._db_path(cfg)
    recent = runtime.TASK_CENTER.list_tasks(limit=8) if db_path else []
    return build_overview_summary(db_path, cfg, days=days, recent_tasks=recent)

def _overview_flow_payload(db) -> dict:
    """按数据版本缓存总览卡片数据，避免每次切页都重算三份全量逐日明细。"""
    cfg = runtime._cfg()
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
        dims = build_overview_flow_windows(etf_df, tags, include_daily=True)
        # 两融与成交：与申赎卡片共用 data_version 缓存键，一次请求带出，避免前端二次拉取。
        margin = build_overview_margin_windows(storage.read_trade(db), include_daily=True)
        payload = {
            "dims": dims,
            "margin": margin,
            "latest": next((v.get("latest") for v in dims.values() if v.get("latest")), ""),
        }
        _OVERVIEW_FLOW_CACHE.update({"key": key, "data": payload})
        return payload

@router.get("/api/overview/flow-windows")
def api_overview_flow_windows():
    """总览「近一周每日申赎净流入 / 每日市场成交与两融净增」聚合（小响应、服务端缓存）。"""
    db = dataio._require_db(runtime._cfg())
    return _overview_flow_payload(db)


def _overview_market_watch_payload(db) -> dict:
    """近一周股指期货净持仓 / 基差 + 主要指数估值 + 10 年期中美国债收益率；按数据版本缓存，独立于资金流卡片。"""
    key = (str(db), storage.data_version(db))
    with _OVERVIEW_MARKET_LOCK:
        cached = _OVERVIEW_MARKET_CACHE
        if cached["key"] == key and cached["data"] is not None:
            return cached["data"]
        contracts = storage.read_trade_index_futures_contracts(db)
        if contracts is None or contracts.empty:
            # 兼容未落全合约表的历史库：退回主力连续表（同字段结构）
            contracts = storage.read_trade_raw(db, "index_futures")
        payload = build_overview_market_watch(
            contracts,
            storage.read_trade_raw(db, "risk_premium"),
            storage.read_trade_premium_percentile(db),
            storage.read_trade_raw(db, "bond_yield"),
            storage.read_trade_raw(db, "index_roe"),
        )
        _OVERVIEW_MARKET_CACHE.update({"key": key, "data": payload})
        return payload


@router.get("/api/overview/market-watch")
def api_overview_market_watch():
    """总览「近一周·股指期货净持仓走势 / 主要指数估值 / 10 年期中美国债收益率」聚合（小响应、服务端缓存）。"""
    db = dataio._require_db(runtime._cfg())
    return _overview_market_watch_payload(db)

@router.get("/api/dw/status")
def api_dw_status():
    """数据仓库分层状态：DWS 宽表行数/覆盖区间、数据版本、看板快照版本。"""
    from market_data.processors import dw as dw_etl

    db = dataio._require_db(runtime._cfg())
    return dw_etl.dws_status(db)

@router.post("/api/dw/rebuild")
def api_dw_rebuild():
    """强制重建 DWS（口径调整或排障时使用）。

    `refresh_dws` 会 bump `data_version`，进程内看板快照据此自动重建，
    因此这里只额外调一次 `_invalidate_dash_cache()` 让当前进程立刻看到新数据。
    """
    from market_data.processors import dw as dw_etl

    db = dataio._require_db(runtime._cfg())
    result = dw_etl.rebuild_all(db)
    runtime._invalidate_dash_cache()
    logger.warning("手动重建数仓分层：DWS %s 行（data_version 已变，看板快照将自动重建）",
                   result["dws"]["rows"])
    return result
