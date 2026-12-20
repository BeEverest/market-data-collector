#!/usr/bin/env python3
"""2026-12-20 线上数据库增量变更（结构）：新增融资回报人工导入明细表。

线上基线（2026-12-19 部署的库）尚无 ``financing_return_observation`` 表；本次改造
新增「数据采集 → 数据预览 → 融资回报」与看板 5 图，依赖该表（以及 3 个索引）。
本脚本与 ``market_data/storage/core.py::_init_schema_impl`` 的定义保持一致：

  - 表不存在（线上主路径）：单事务执行 ``financing_return_incremental.sql``，
    建表 + 唯一索引 ``uq_financing_natural`` + ``idx_financing_year_cat`` / ``idx_financing_name``；
  - 表已存在且 13 列完全一致（新版本启动过自动建表）：只补齐缺失索引（幂等 ensure/noop）；
  - 表已存在但列结构不符：拒绝执行，不自动删改任何已有表数据；
  - 只做结构增量，不写业务数据：融资数据仍走「数据采集 → 采集控制台 → 融资回报导入」
    上传 ``融资回报.xlsx`` 模板（导入器增量 upsert，合计行跳过）。

全部逻辑仅使用 Python 标准库（线上系统 ``python3`` 无需 pandas/akshare），
可在宿主机直接运行，也可 ``docker exec`` 进容器运行。

用法：
    python3 scripts/ops/migrate_online_20261220.py                  # dry-run（默认）
    python3 scripts/ops/migrate_online_20261220.py --apply --backup
    python3 scripts/ops/migrate_online_20261220.py --verify         # 只读验收，退出码即结论
    python3 scripts/ops/migrate_online_20261220.py --print-sql      # 打印将执行的 SQL

容器内：
    docker exec market-data-collector python scripts/ops/migrate_online_20261220.py --dry-run
    docker exec market-data-collector python scripts/ops/migrate_online_20261220.py --apply --backup
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
ROOT = _HERE.parents[1]
DEFAULT_DB = ROOT / "database" / "market_data.db"
SCHEMA_SQL_PATH = _HERE / "financing_return_incremental.sql"

TABLE = "financing_return_observation"
REQUIRED_TABLES = ("meta", "macro_observation")

# PRAGMA table_info 快照：(name, type, notnull, dflt_value, pk)
EXPECTED_COLUMNS: tuple[tuple[str, str, int, str | None, int], ...] = (
    ("biz_key", "TEXT", 0, None, 1),
    ("year_label", "TEXT", 1, None, 0),
    ("year", "INTEGER", 1, None, 0),
    ("is_preliminary", "INTEGER", 1, "0", 0),
    ("indicator_category", "TEXT", 1, None, 0),
    ("indicator_name", "TEXT", 1, None, 0),
    ("value", "REAL", 0, None, 0),
    ("unit", "TEXT", 0, None, 0),
    ("caliber_note", "TEXT", 0, None, 0),
    ("sort_order", "INTEGER", 1, "0", 0),
    ("source_file", "TEXT", 0, None, 0),
    ("run_id", "TEXT", 0, None, 0),
    ("updated_at", "TEXT", 0, None, 0),
)
COLUMN_NAMES = tuple(c[0] for c in EXPECTED_COLUMNS)

# 索引名 -> (unique, 列顺序)
EXPECTED_INDEXES: dict[str, tuple[int, tuple[str, ...]]] = {
    "uq_financing_natural": (1, ("year_label", "indicator_category", "indicator_name")),
    "idx_financing_year_cat": (0, ("year", "indicator_category")),
    "idx_financing_name": (0, ("indicator_name",)),
}

logger = logging.getLogger("migrate_online_20261220")


class MigrationError(RuntimeError):
    """目标库不符合预期，或变更前后校验失败。"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="2026-12-20 线上数据库增量变更（新增融资回报明细表与索引）")
    p.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 主库路径")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="真正执行变更（默认 dry-run）")
    mode.add_argument("--dry-run", action="store_true", help="只检查并打印计划，不改库（默认）")
    mode.add_argument("--verify", action="store_true", help="只读验收，不修改任何数据")
    mode.add_argument("--print-sql", action="store_true", help="打印将执行的 SQL 后退出")
    p.add_argument("--backup", action="store_true", help="apply 前用 SQLite backup API 备份")
    p.add_argument("--backup-dir", default=None, help="备份目录，默认与库文件同目录")
    return p.parse_args(argv)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _sql_text() -> str:
    if not SCHEMA_SQL_PATH.is_file():
        raise MigrationError(f"增量 SQL 缺失：{SCHEMA_SQL_PATH}")
    sql = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
    if "BEGIN IMMEDIATE;" not in sql or not sql.rstrip().endswith("COMMIT;"):
        raise MigrationError(f"增量 SQL 不是单事务文件：{SCHEMA_SQL_PATH}")
    for name in ("CREATE TABLE IF NOT EXISTS " + TABLE, *EXPECTED_INDEXES):
        if name not in sql:
            raise MigrationError(f"增量 SQL 缺少对象定义：{name}")
    return sql


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection) -> list[dict[str, object]]:
    return [
        {
            "name": str(r["name"]),
            "type": str(r["type"] or "").upper(),
            "notnull": int(r["notnull"] or 0),
            "default": None if r["dflt_value"] is None else str(r["dflt_value"]),
            "pk": int(r["pk"] or 0),
        }
        for r in conn.execute(f"PRAGMA table_info({TABLE})")
    ]


def _columns_signature(cols: list[dict[str, object]]) -> tuple[tuple[object, ...], ...]:
    return tuple(
        (c["name"], c["type"], c["notnull"], c["default"], c["pk"]) for c in cols
    )


def _index_snapshot(conn: sqlite3.Connection) -> dict[str, dict[str, Any]]:
    """仅返回 TABLE 上、名字命中 EXPECTED_INDEXES 的索引实际定义。"""
    out: dict[str, dict[str, Any]] = {}
    for row in conn.execute(f"PRAGMA index_list({TABLE})"):
        name = str(row["name"])
        if name not in EXPECTED_INDEXES:
            continue
        cols = tuple(str(r["name"]) for r in conn.execute(f'PRAGMA index_info("{name}")'))
        out[name] = {"unique": bool(row["unique"]), "columns": list(cols)}
    return out


def _index_conflicts(conn: sqlite3.Connection) -> list[str]:
    """索引名全局唯一：检测同名索引是否挂在别的表上（会导致 CREATE IF NOT EXISTS 跳过）。"""
    conflicts: list[str] = []
    for name in EXPECTED_INDEXES:
        row = conn.execute(
            "SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=?", (name,)
        ).fetchone()
        if row is not None and str(row["tbl_name"]) != TABLE:
            conflicts.append(f"{name} 已存在于表 {row['tbl_name']}")
    return conflicts


def detect_state(conn: sqlite3.Connection) -> tuple[str, list[str]]:
    """返回 ``(state, missing_indexes)``。

    state：
      create  - 表不存在，执行完整 DDL；
      ensure  - 表结构一致但缺少索引，仅补索引；
      noop    - 表与索引均已就绪；
    表存在但列结构不一致时直接抛 ``MigrationError``，不自动删改表结构。
    """
    if not _table_exists(conn, TABLE):
        return "create", list(EXPECTED_INDEXES)
    conflicts = _index_conflicts(conn)
    if conflicts:
        raise MigrationError("索引名冲突，拒绝执行：" + "；".join(conflicts))
    cols = _columns(conn)
    if _columns_signature(cols) != EXPECTED_COLUMNS:
        raise MigrationError(
            f"表 {TABLE} 已存在但列结构不符（当前 {len(cols)} 列，期望 {len(EXPECTED_COLUMNS)} 列），"
            "拒绝自动改动，请人工核对")
    actual_indexes = _index_snapshot(conn)
    missing: list[str] = []
    for name, (unique, expected_cols) in EXPECTED_INDEXES.items():
        got = actual_indexes.get(name)
        if got is None:
            missing.append(name)
            continue
        if bool(got["unique"]) != bool(unique) or tuple(got["columns"]) != expected_cols:
            raise MigrationError(
                f"索引 {name} 定义不符（当前 unique={got['unique']} columns={got['columns']}，"
                f"期望 unique={bool(unique)} columns={list(expected_cols)}）")
    return ("ensure" if missing else "noop"), missing


def snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    exists = _table_exists(conn, TABLE)
    row_count = (
        int(conn.execute(f"SELECT COUNT(*) AS n FROM {TABLE}").fetchone()["n"])
        if exists else None
    )
    dv_row = conn.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()
    try:
        data_version = int(dv_row["value"]) if dv_row else 0
    except (TypeError, ValueError):
        data_version = 0
    return {
        "table_exists": exists,
        "columns": [c["name"] for c in _columns(conn)] if exists else [],
        "indexes": _index_snapshot(conn) if exists else {},
        "row_count": row_count,
        "data_version": data_version,
    }


def checks(conn: sqlite3.Connection, *, row_count_before: int | None = None) -> list[dict]:
    """结构验收项；row_count_before 给出时额外校验结构变更未改动已有数据行数。"""
    snap = snapshot(conn)
    out: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    add("schema_table", bool(snap["table_exists"]),
        f"表 {TABLE} 已存在" if snap["table_exists"] else f"缺少表 {TABLE}")
    cols = _columns(conn) if snap["table_exists"] else []
    add("schema_columns", _columns_signature(cols) == EXPECTED_COLUMNS,
        f"{len(cols)} 列（期望 {len(EXPECTED_COLUMNS)} 列且类型/约束一致）"
        if cols else "无列信息")

    actual_indexes = snap["indexes"] if isinstance(snap["indexes"], dict) else {}
    bad: list[str] = []
    for name, (unique, expected_cols) in EXPECTED_INDEXES.items():
        got = actual_indexes.get(name)
        if got is None:
            bad.append(f"缺 {name}")
        elif bool(got["unique"]) != bool(unique) or tuple(got["columns"]) != expected_cols:
            bad.append(f"{name} 定义不符")
    add("schema_indexes", not bad,
        "1 唯一 + 2 普通索引齐全" if not bad else "；".join(bad))

    if row_count_before is not None:
        add("rows_unchanged", snap["row_count"] == row_count_before,
            f"结构变更不写数据：{row_count_before} -> {snap['row_count']} 行")
    return out


def _precheck(conn: sqlite3.Connection) -> None:
    lack = [t for t in REQUIRED_TABLES if not _table_exists(conn, t)]
    if lack:
        raise MigrationError(f"目标库缺少基础表，不像是线上生产库：{lack}")


def _backup(db_path: Path, backup_dir: str | None) -> str:
    dest_dir = Path(backup_dir) if backup_dir else db_path.parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = (dest_dir /
            f"market_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}_pre_online_20261220.db")
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dest))
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(dest)


def _apply_sql(conn: sqlite3.Connection, sql: str) -> None:
    try:
        conn.executescript(sql)
    except sqlite3.Error:
        try:
            conn.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise


def run(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    db = Path(args.db)
    if not db.is_file():
        logger.error("数据库文件不存在：%s", db)
        return 1
    try:
        sql = _sql_text()
        conn = _connect(db)
        try:
            _precheck(conn)
            state, missing = detect_state(conn)
            before = snapshot(conn)
            mode = ("verify" if args.verify else "print-sql" if args.print_sql
                    else "apply" if args.apply else "dry-run")
            report: dict = {
                "db": str(db),
                "mode": mode,
                "sql_file": str(SCHEMA_SQL_PATH),
                "sql_sha256": hashlib.sha256(sql.encode("utf-8")).hexdigest(),
                "action": state,
                "missing_indexes": missing,
                "before": before,
            }
            if args.print_sql:
                print(sql, end="")
                return 0
            if args.verify:
                report["checks"] = checks(conn)
                report["ok"] = all(c["ok"] for c in report["checks"])
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0 if report["ok"] else 1

            if args.apply:
                if args.backup:
                    report["backup"] = _backup(db, args.backup_dir)
                    logger.info("已备份：%s", report["backup"])
                if state != "noop":
                    _apply_sql(conn, sql)
                    logger.info("结构增量执行完成（action=%s）", state)
                report["after"] = snapshot(conn)
                report["checks"] = checks(conn, row_count_before=before["row_count"])
                report["ok"] = all(c["ok"] for c in report["checks"])
                if not report["ok"]:
                    logger.error("变更后校验未通过：%s",
                                 [c for c in report["checks"] if not c["ok"]])
            else:
                report["after"] = None
                report["ok"] = None
                report["plan"] = (
                    "将执行 financing_return_incremental.sql（建表 + 3 索引）"
                    if state in ("create", "ensure") else "结构已齐备，无需变更")
                logger.info("dry-run 完成（action=%s）；加 --apply 才会写库", state)
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] is not False else 1
        finally:
            conn.close()
    except (MigrationError, sqlite3.Error, OSError) as exc:
        logger.error("线上增量变更失败：%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
