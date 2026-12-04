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

from .core import _bumps_version, _notify_db_write, connect, init_schema, touch_data_version

logger = logging.getLogger(__name__)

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
    # 同一个窗口也决定「失败后多久允许重试」的上限——超出窗口即今日不再重试。
    "catch_up_minutes": 30,
    # 重试间隔分钟数：仅当「窗口内上一次编排已结束且未成功」时才允许再次触发，
    # 用于外部数据源临时故障后的自动重试；编排正在运行时不排队（见 Scheduler._loop）。
    #
    # 0 = 每天只触发一次（失败也不重试，最省接口配额，默认）。
    # 该值必须显著小于 catch_up_minutes，否则窗口内来不及重试：
    # 默认补跑窗口 30 分钟时，>=30 的取值与 0 等价。
    # 历史默认曾是 30，与窗口等宽，等于每天最多跑一次，已下调为 0。
    "repeat_minutes": 0,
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


# ---------- 旧版默认值迁移（单字段、原子） ------------------------------------
# 历史实现是「读整份配置 → 改一个字段 → 整体回写」。这只是读路径上的顺带迁移，
# 却会与真正的写入方（保存标签/代码）形成「读-改-写」竞态：
#   线程 A 读出不含 tags 的旧快照 → 线程 B 写入带 tags 的新配置 → A 把旧快照整体回写，
#   B 刚写的 tags 被静默覆盖（表现为「标签保存了但看板/接口读不到」，且只在有并发请求时出现）。
# 因此这里改成读取后**只 UPDATE 单个字段**，不触碰其余键，从根上消除覆盖。

def _migrate_one_field(path: str | Path, table: str, field: str,
                       legacy_values: set, default_value) -> bool:
    """把配置表里的某个旧版遗留默认值就地改成新默认；返回是否发生迁移。

    实现要点：**全程在 SQL 层做字段级替换**（``json_set``），既不读整份 JSON、
    也不回写整份 JSON，因此与并发写入（保存标签/代码）在数据库层面天然互斥。
    早先的「SELECT 整份 → 改一个键 → INSERT OR REPLACE 整份」即便只改一个字段，
    仍是用「读到的旧快照」覆盖整行，并发下会静默抹掉别人刚写的 tags/names。
    ``WHERE`` 里的 ``json_extract`` 条件保证只命中真正的旧版遗留值，
    用户显式配置（如 5、10）一律不动；行不存在时 ``rowcount=0``，不建行、不写库。
    """
    init_schema(path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    legacy = sorted({int(v) for v in legacy_values})
    marks = ",".join("?" * len(legacy))
    sql = (
        f"UPDATE {table} "  # 表名为本模块内部常量，不接受外部输入
        "SET value = json_set(value, ?, ?), updated_at = ? "
        "WHERE key='main' AND json_valid(value) "
        f"AND json_extract(value, ?) IN ({marks})"
    )
    params = [f"$.{field}", default_value, now, f"$.{field}", *legacy]
    with connect(path) as conn:
        changed = conn.execute(sql, params).rowcount > 0
    if changed:
        # 与 save_*_config 保持一致：配置变了就推进数据版本 + 写库代次
        try:
            touch_data_version(path)
        except Exception as exc:  # noqa: BLE001 - 版本推进失败不影响迁移结果
            logger.debug("迁移后推进数据版本失败（不影响迁移）：%s", exc)
        _notify_db_write(path)
    return changed

def migrate_etf_legacy_days(path: str | Path) -> bool:
    """ETF：把旧版 ``default_trade_days`` 的 20/365 归一到 1（SQL 层原子迁移）。"""
    return _migrate_one_field(
        path, "etf_config", "default_trade_days", {20, 365},
        DEFAULT_ETF_CONFIG["default_trade_days"],
    )

def migrate_index_legacy_days(path: str | Path) -> bool:
    """指数：把旧版 ``lookback_days`` 的 20/365 归一到 1（SQL 层原子迁移）。"""
    return _migrate_one_field(
        path, "index_config", "lookback_days", {20, 365},
        DEFAULT_INDEX_CONFIG["lookback_days"],
    )
