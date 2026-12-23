"""定时任务的存储与运行历史查询。

原为根目录 ``storage.py`` 的一部分，按职责拆分后归入本模块；
调用方统一 ``from market_data.storage import ...``。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from uuid import uuid4

from .core import connect, init_schema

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
        # 两融数据每天只更新一次（交易所 T+1 盘后发布），窗口内重复采集拿不到
        # 新值，只会重复消耗接口配额，因此默认不重试。
        "repeat_minutes": 0,
        # 存量库存的是旧默认 30，启动时只有仍是 30 的才降为 0，用户改过的不动。
        "repeat_minutes_migrate_from": 30,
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
    {
        "id": "index_futures_daily",
        "name": "股指期货持仓与基差采集",
        "kind": "collect_trade",
        # 中金所当日会员持仓排名与日行情于收盘后发布，独立于主调度，
        # 每日 17:00 用 window=today 采当天单日区间（不再随主调度按 T-1 采）。
        "params": {"sources": ["index_futures"], "window": "today"},
        "enabled": 1,
        "time": "17:00",
        "catch_up_minutes": 180,
        "repeat_minutes": 0,
    },
]

_SCHEDULED_FIELDS = ("name", "kind", "params", "enabled", "time",
                     "catch_up_minutes", "repeat_minutes")

def _scheduled_row(row) -> dict:
    task = {
        "id": row["id"], "name": row["name"], "kind": row["kind"],
        "params": json.loads(row["params"] or "{}"),
        "enabled": bool(row["enabled"]), "time": row["time"],
        "catch_up_minutes": int(row["catch_up_minutes"] or 0),
        "repeat_minutes": int(row["repeat_minutes"] or 0),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }
    return task

def seed_scheduled_tasks(path: str | Path, seeds: list[dict] | None = None) -> int:
    """首次初始化种子定时任务；已存在的 id 不覆盖，避免用户改过的配置被重置。"""
    init_schema(path)
    seeds = seeds if seeds is not None else DEFAULT_SCHEDULED_TASKS
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    added = 0
    with connect(path) as conn:
        for item in seeds:
            task_id = str(item.get("id") or "").strip()
            if not task_id:
                continue
            row = conn.execute(
                "SELECT params, repeat_minutes FROM scheduled_task WHERE id=?", (task_id,)).fetchone()
            if row:
                # 种子口径升级：仅当现存参数与 migrate_from 完全一致时补齐新默认值，
                # 用户改过的配置保持原样。
                old = item.get("migrate_from")
                if old is not None:
                    try:
                        current = json.loads(row["params"] or "{}")
                    except (ValueError, TypeError):
                        current = None
                    if current == old:
                        conn.execute(
                            "UPDATE scheduled_task SET params=?, updated_at=? WHERE id=?",
                            (json.dumps(item.get("params") or {}, ensure_ascii=False), now, task_id),
                        )
                # 重复间隔降级：历史上两融种子写的是 30 分钟（窗口内每 30 分钟重采一次），
                # 但两融数据每天只更新一次，重复采集纯属浪费接口配额。只在现存值仍是
                # 旧默认值时改成新默认值，用户显式改过的（≠旧值）一律不动。
                legacy_repeat = item.get("repeat_minutes_migrate_from")
                if legacy_repeat is not None and row["repeat_minutes"] == legacy_repeat:
                    conn.execute(
                        "UPDATE scheduled_task SET repeat_minutes=?, updated_at=? WHERE id=?",
                        (int(item.get("repeat_minutes") or 0), now, task_id),
                    )
                continue
            params = item.get("params") or {}
            conn.execute(
                "INSERT INTO scheduled_task(id, name, kind, params, enabled, time, "
                "catch_up_minutes, repeat_minutes, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (task_id, str(item.get("name") or task_id),
                 str(item.get("kind") or "collect_trade"),
                 json.dumps(params, ensure_ascii=False),
                 1 if item.get("enabled") else 0,
                 str(item.get("time") or "09:00"),
                 int(item.get("catch_up_minutes") or 0),
                 int(item.get("repeat_minutes") or 0), now, now),
            )
            added += 1
    return added

def list_scheduled_tasks(path: str | Path) -> list[dict]:
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT * FROM scheduled_task ORDER BY time, id").fetchall()
    return [_scheduled_row(r) for r in rows]

def get_scheduled_task(path: str | Path, task_id: str) -> dict | None:
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute(
            "SELECT * FROM scheduled_task WHERE id=?", (task_id,)).fetchone()
    return _scheduled_row(row) if row else None

def create_scheduled_task(path: str | Path, data: dict) -> dict:
    init_schema(path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    task_id = str(data.get("id") or uuid4().hex[:12]).strip()
    params = data.get("params") or {}
    with connect(path) as conn:
        if conn.execute("SELECT 1 FROM scheduled_task WHERE id=?", (task_id,)).fetchone():
            raise ValueError(f"任务 ID 已存在：{task_id}")
        conn.execute(
            "INSERT INTO scheduled_task(id, name, kind, params, enabled, time, "
            "catch_up_minutes, repeat_minutes, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (task_id, str(data.get("name") or task_id), str(data.get("kind") or "collect_trade"),
             json.dumps(params, ensure_ascii=False), 1 if data.get("enabled") else 0,
             str(data.get("time") or "09:00"), int(data.get("catch_up_minutes") or 0),
             int(data.get("repeat_minutes") or 0), now, now),
        )
    created = get_scheduled_task(path, task_id)
    assert created is not None  # 刚 INSERT 完成，必然查得到
    return created

def update_scheduled_task(path: str | Path, task_id: str, patch: dict) -> dict | None:
    init_schema(path)
    current = get_scheduled_task(path, task_id)
    if current is None:
        return None
    merged = dict(current)
    for key in _SCHEDULED_FIELDS:
        if key in patch:
            merged[key] = patch[key]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect(path) as conn:
        conn.execute(
            "UPDATE scheduled_task SET name=?, kind=?, params=?, enabled=?, time=?, "
            "catch_up_minutes=?, repeat_minutes=?, updated_at=? WHERE id=?",
            (str(merged["name"]), str(merged["kind"]),
             json.dumps(merged["params"] or {}, ensure_ascii=False),
             1 if merged["enabled"] else 0, str(merged["time"]),
             int(merged["catch_up_minutes"] or 0), int(merged["repeat_minutes"] or 0),
             now, task_id),
        )
    created = get_scheduled_task(path, task_id)
    assert created is not None  # 刚 INSERT 完成，必然查得到
    return created

def delete_scheduled_task(path: str | Path, task_id: str) -> bool:
    init_schema(path)
    with connect(path) as conn:
        cur = conn.execute("DELETE FROM scheduled_task WHERE id=?", (task_id,))
    return bool(cur.rowcount)

def log_export(path: str | Path, scope: str, file_path: str, row_counts: dict) -> None:
    init_schema(path)
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO export_log(export_ts, scope, file_path, row_counts) VALUES(?,?,?,?)",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), scope, file_path,
             json.dumps(row_counts, ensure_ascii=False)),
        )


# ---------- 按口径/时间范围清理业务数据 ----------
# 仅覆盖三类观测表，不触碰配置、监控、meta 与导出记录。
