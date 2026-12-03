"""配置读写：ETF 标的配置、指数标的配置、调度器配置。

本模块由仓库根目录的 storage.py 演进而来，按职责拆分；对外统一由
market_data.storage 包与根目录 storage 门面导出，调用方无需关心具体位置。
"""
from __future__ import annotations

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path

from .core import _bumps_version, connect, init_schema

DEFAULT_ETF_CONFIG = {
    "codes": [], "names": {}, "listing_dates": {}, "start_date": "",
    "end_date": "", "default_trade_days": 1,
}

def get_etf_config(path: str | Path, default: dict | None = None) -> dict:
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute("SELECT value FROM etf_config WHERE key='main'").fetchone()
    if not row:
        return json.loads(json.dumps(default or DEFAULT_ETF_CONFIG))
    try:
        stored = json.loads(row["value"])
    except json.JSONDecodeError:
        stored = {}
    result = json.loads(json.dumps(default or DEFAULT_ETF_CONFIG))
    result.update(stored)
    return result

@_bumps_version
def save_etf_config(path: str | Path, cfg: dict) -> dict:
    init_schema(path)
    value = json.dumps(cfg, ensure_ascii=False)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO etf_config(key, value, updated_at) VALUES('main', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (value, now),
        )
    return cfg


# ---------- 指数配置 ----------

DEFAULT_INDEX_CONFIG = {
    "codes": [], "start_date": "", "end_date": "", "lookback_days": 1,
}

def get_index_config(path: str | Path, default: dict | None = None) -> dict:
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute("SELECT value FROM index_config WHERE key='main'").fetchone()
    if not row:
        return json.loads(json.dumps(default or DEFAULT_INDEX_CONFIG))
    try:
        stored = json.loads(row["value"])
    except json.JSONDecodeError:
        stored = {}
    result = json.loads(json.dumps(default or DEFAULT_INDEX_CONFIG))
    result.update(stored)
    return result

@_bumps_version
def save_index_config(path: str | Path, cfg: dict) -> dict:
    init_schema(path)
    value = json.dumps(cfg, ensure_ascii=False)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO index_config(key, value, updated_at) VALUES('main', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (value, now),
        )
    return cfg


# ---------- 定时调度配置 ----------
# 调度配置的唯一真相源：SQLite scheduler_config；config.json 仅作首次种子/回滚基线。

DEFAULT_SCHEDULER_CONFIG = {
    "enabled": False,
    "time": "08:30",
    "run_type": "full",
    # 编排模板（preset）：
    #   collect_process 采集 + 派生 + 交易 + 数仓（默认）
    #   collect_only    只采集
    #   process_only    只做数据处理三层
    #   custom          使用下面的 flow 自定义步骤与顺序
    "pipeline": "collect_process",
    # 自定义编排步骤（仅 pipeline=custom 时生效），每步：
    #   {"stage": "collect|derived|trade|dw", "on_error": "stop|continue"}
    "flow": [],
    # 漏触发补跑窗口：服务在触发时刻没运行（重启/停机），启动后若距目标时刻
    # 不超过该分钟数则仍补跑一次；超过则放弃本轮，避免下午突然跑一次早盘任务。
    "catch_up_minutes": 30,
    # 触发后冷却分钟数：窗口内距上次触发达到该分钟数可再次触发（一天内可多次）；
    # 0 时退回「每天仅触发一次」语义。
    "repeat_minutes": 30,
    "macro_lookback_months": 2,
}

def get_scheduler_config(path: str | Path, default: dict | None = None) -> dict:
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute("SELECT value FROM scheduler_config WHERE key='main'").fetchone()
    base = json.loads(json.dumps(default or DEFAULT_SCHEDULER_CONFIG))
    if not row:
        return base
    try:
        stored = json.loads(row["value"])
    except json.JSONDecodeError:
        stored = {}
    base.update(stored)
    return base

def save_scheduler_config(path: str | Path, cfg: dict) -> dict:
    init_schema(path)
    value = json.dumps(cfg, ensure_ascii=False)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO scheduler_config(key, value, updated_at) VALUES('main', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (value, now),
        )
    return cfg


# ---------- 可管理的定时任务清单 ----------
# 定时任务的真相源：SQLite scheduled_task，每条记录独立启停/改时刻/改参数。
# 种子任务：两融账户采集。两融是 T-1 且上游发布偏晚（实测 12-02 数据到次日
# 中午才放出），因此独立于主调度的 09:25，排到中午之后；默认采集窗口取 T-2，
# 避开"当天刚过零点就想要 T-1 数据"的空窗期，补跑窗口覆盖到下午。
DEFAULT_SCHEDULED_TASKS: list[dict] = [
    {
        "id": "margin_daily",
        "name": "两融账户采集",
        "kind": "collect_trade",
        "params": {"sources": ["margin"], "window": "t2"},
        # 存量库已写入过旧口径的 {sources:[margin]}，启动时只在这一种值时升级，
        # 用户手动改过的参数（含自定义窗口）不会被覆盖。
        "migrate_from": {"sources": ["margin"]},
        "enabled": 1,
        "time": "12:00",
        "catch_up_minutes": 180,
        "repeat_minutes": 30,
    },
    {
        "id": "api_timing_cleanup",
        "name": "看板接口耗时清理",
        "kind": "api_timing_cleanup",
        # 按数据最新日回推，不会把全部历史一次清空；keep_days 可在任务调度页改。
        "params": {"keep_days": 3},
        "enabled": 1,
        "time": "03:30",
        "catch_up_minutes": 180,
        "repeat_minutes": 0,
    },
]
