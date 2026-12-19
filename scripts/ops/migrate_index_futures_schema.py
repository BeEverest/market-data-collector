#!/usr/bin/env python3
"""数据库结构变更脚本（线上增量）：新增股指期货原始表 trade_index_futures_raw。

线上背景：2026-12-18 18:33 起最近一天的功能均未上线，线上库基线无
``trade_index_futures_raw`` 表；因此线上增量变更只有新增对象（幂等、可重复执行）。

执行动作（与 ``market_data.storage.core._init_schema_impl`` 保持一致）：
  1. 线上基线（表不存在，主路径）：按标准 18 列 ``CREATE TABLE IF NOT EXISTS``，
     并建索引 ``idx_tif_date`` 与触发器 ``trg_tif_new_row``（触发器写入已有
     ``new_row_log`` 表；不修改任何已有表、不删数据）。
  2. 已存在旧 TinySoft 口径表（或列不是标准 18 列，如部分新列/残留旧列）：重建为
     标准 18 列——**只保留新口径列、删除全部旧 TinySoft 列**；旧行按标准列拷贝
     保留（缺失新列先为 NULL，回补时按 ``biz_key`` 幂等 upsert 覆盖），
     ``new_row_log`` 旧流水不清理，整体单事务执行。
  3. 已是标准 18 列：仅补齐缺失索引/触发器（幂等 noop/ensure）。

说明：
  - 默认仅演练（等价 ``--dry-run``），加 ``--apply`` 才真正执行；需要时用 ``--backup``
    在变更前生成一致性备份（SQLite backup API，默认与库同目录，``<库>.bak-YYYYmmdd-HHMMSS``）。
  - 结构无法识别（缺主键/基础列）时拒绝执行。
  - 纯 SQL 版见同目录 ``migrate_index_futures_schema.sql``（面向线上无表基线的新增）。

用法：
    python3 scripts/ops/migrate_index_futures_schema.py --dry-run
    python3 scripts/ops/migrate_index_futures_schema.py --apply
    python3 scripts/ops/migrate_index_futures_schema.py --apply --backup
    python3 scripts/ops/migrate_index_futures_schema.py --apply --db /path/market_data.db
    python3 scripts/ops/migrate_index_futures_schema.py --print-sql

容器内：
    docker exec market-data-collector python scripts/ops/migrate_index_futures_schema.py --dry-run
    docker exec market-data-collector python scripts/ops/migrate_index_futures_schema.py --apply

执行后（新表为空或旧行新列为 NULL）回补新口径历史数据：
    python scripts/backfill/backfill_index_futures.py --start 2024-01-01
"""

from __future__ import annotations

import argparse
import json
import logging
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "database" / "market_data.db"

logger = logging.getLogger("migrate_index_futures_schema")

TABLE = "trade_index_futures_raw"
TEMP_TABLE = f"{TABLE}__v2"
CONTRACT_TABLE = "trade_index_futures_contract_raw"

STD_COLUMNS: list[tuple[str, str]] = [
    ("biz_key", "TEXT PRIMARY KEY"),
    ("trade_date", "TEXT NOT NULL"),
    ("variety", "TEXT NOT NULL"),
    ("variety_name", "TEXT"),
    ("spot_code", "TEXT"),
    ("contract", "TEXT"),
    ("long_oi", "INTEGER"),
    ("long_oi_chg", "INTEGER"),
    ("short_oi", "INTEGER"),
    ("short_oi_chg", "INTEGER"),
    ("net_position", "INTEGER"),
    ("futures_settle", "REAL"),
    ("spot_close", "REAL"),
    ("spot_change", "REAL"),
    ("basis", "REAL"),
    ("source", "TEXT"),
    ("collected_at", "TEXT"),
    ("run_id", "TEXT"),
]
NEW_COLUMN_NAMES = [name for name, _ in STD_COLUMNS]
BASE_COLUMNS = ("biz_key", "trade_date", "variety")

NEW_ROW_LOG_DDL = """CREATE TABLE IF NOT EXISTS new_row_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    run_date TEXT,
    category TEXT NOT NULL,
    code TEXT NOT NULL,
    collected_at TEXT
)"""

NEW_ROW_LOG_INDEX_DDL = """CREATE INDEX IF NOT EXISTS idx_newlog_date
    ON new_row_log(run_date, category)"""

INDEX_SQL = """CREATE INDEX IF NOT EXISTS idx_tif_date
    ON trade_index_futures_raw(trade_date DESC, variety)"""

TRIGGER_SQL = """CREATE TRIGGER IF NOT EXISTS trg_tif_new_row
    AFTER INSERT ON trade_index_futures_raw BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'index_futures', NEW.collected_at);
            END"""

# 股指期货全合约每日汇总表（供看板「当前主力单合约」完整历史）：纯新增对象，不挂流水触发器。
CONTRACT_INDEX_SQL = [
    """CREATE INDEX IF NOT EXISTS idx_tifc_contract_date
    ON trade_index_futures_contract_raw(contract, trade_date DESC)""",
    """CREATE INDEX IF NOT EXISTS idx_tifc_date
    ON trade_index_futures_contract_raw(trade_date DESC, variety)""",
]


def _create_table_sql(name: str) -> str:
    cols = ",\n    ".join(f"{col} {dtype}" for col, dtype in STD_COLUMNS)
    return f"CREATE TABLE {name} (\n    {cols}\n)"


TABLE_SQL = _create_table_sql(TABLE)
CONTRACT_TABLE_SQL = _create_table_sql(CONTRACT_TABLE).replace(
    "CREATE TABLE ", "CREATE TABLE IF NOT EXISTS ", 1)


class MigrationError(RuntimeError):
    """库结构不符合预期或迁移前后校验失败。"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="股指期货原始表结构变更（新增标准 18 列；旧 TinySoft 表重建并删除旧列）")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 主库路径")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                      help="只检查并打印变更计划，不修改数据库")
    mode.add_argument("--apply", action="store_true",
                      help="真正执行变更（默认未指定 --apply 时等同 --dry-run）")
    parser.add_argument("--print-sql", action="store_true",
                        help="只打印本次将要执行的 SQL 后退出（不修改数据库）")
    parser.add_argument("--backup", action="store_true",
                        help="重建/创建前生成一致性备份（默认不备份）")
    parser.add_argument("--backup-dir", default=None,
                        help="备份输出目录，默认与数据库文件同目录")
    return parser.parse_args(argv)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _table_columns(conn: sqlite3.Connection, table: str = TABLE) -> list[str]:
    return [str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})")]


def _object_exists(conn: sqlite3.Connection, kind: str, name: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type=? AND name=? AND tbl_name=?",
        (kind, name, TABLE),
    ).fetchone()
    return row is not None


def detect_state(conn: sqlite3.Connection) -> tuple[str, list[str]]:
    """返回 (state, before_columns)。

    state:
      fresh   - 表不存在，直接新建标准 18 列
      legacy  - 旧 TinySoft 表 / 非标准列（缺新列或残留旧列），重建为恰好 18 列
      current - 已是标准 18 列，仅校验/补齐索引与触发器
      unknown - 缺基础列，拒绝执行
    """
    table_exists = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (TABLE,)
    ).fetchone() is not None
    cols = _table_columns(conn) if table_exists else []
    if not table_exists:
        return "fresh", cols
    if not set(BASE_COLUMNS).issubset(cols):
        return "unknown", cols
    if cols == NEW_COLUMN_NAMES:
        return "current", cols
    return "legacy", cols


def _build_plan(conn: sqlite3.Connection, state: str, cols: list[str]) -> list[str]:
    """按当前状态返回按顺序执行的 SQL 列表。"""
    if state == "legacy":
        copy_cols = [c for c in NEW_COLUMN_NAMES if c in cols]
        names_sql = ", ".join(f'"{c}"' for c in copy_cols)
        return [
            f"DROP TABLE IF EXISTS {TEMP_TABLE}",
            _create_table_sql(TEMP_TABLE),
            f"INSERT INTO {TEMP_TABLE} ({names_sql}) "
            f"SELECT {names_sql} FROM {TABLE}",
            f"DROP TABLE {TABLE}",
            f"ALTER TABLE {TEMP_TABLE} RENAME TO {TABLE}",
            NEW_ROW_LOG_DDL,
            NEW_ROW_LOG_INDEX_DDL,
            INDEX_SQL,
            TRIGGER_SQL,
            CONTRACT_TABLE_SQL,
            *CONTRACT_INDEX_SQL,
        ]
    if state == "fresh":
        return [
            NEW_ROW_LOG_DDL,
            NEW_ROW_LOG_INDEX_DDL,
            TABLE_SQL,
            INDEX_SQL,
            TRIGGER_SQL,
            CONTRACT_TABLE_SQL,
            *CONTRACT_INDEX_SQL,
        ]
    if state == "current":
        return [
            NEW_ROW_LOG_DDL,
            NEW_ROW_LOG_INDEX_DDL,
            INDEX_SQL,
            TRIGGER_SQL,
            CONTRACT_TABLE_SQL,
            *CONTRACT_INDEX_SQL,
        ]
    raise MigrationError(
        f"{TABLE} 缺少基础列 {sorted(set(BASE_COLUMNS) - set(cols))}，无法识别为可迁移结构：{cols}"
    )


def _contract_objects_complete(conn: sqlite3.Connection) -> bool:
    return (
        _table_columns(conn, CONTRACT_TABLE) == NEW_COLUMN_NAMES
        and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=? AND tbl_name=?",
            ("idx_tifc_contract_date", CONTRACT_TABLE)).fetchone() is not None
        and conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='index' AND name=? AND tbl_name=?",
            ("idx_tifc_date", CONTRACT_TABLE)).fetchone() is not None
    )


def _objects_complete(conn: sqlite3.Connection) -> bool:
    return (
        _object_exists(conn, "index", "idx_tif_date")
        and _object_exists(conn, "trigger", "trg_tif_new_row")
        and _table_columns(conn, "new_row_log") != []
        and _contract_objects_complete(conn)
    )


def _backup_path(db_path: Path, backup_dir: Path | None) -> Path:
    target_dir = backup_dir if backup_dir is not None else db_path.parent
    target_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    path = target_dir / f"{db_path.name}.bak-{stamp}"
    serial = 1
    while path.exists():
        path = target_dir / f"{db_path.name}.bak-{stamp}-{serial}"
        serial += 1
    return path


def _backup_db(db_path: Path, backup_path: Path) -> None:
    """用 SQLite backup API 生成一致性备份（包含未 checkpoint 的 WAL 内容）。"""
    src = sqlite3.connect(str(db_path), timeout=30)
    dst = sqlite3.connect(str(backup_path), timeout=30)
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()


def _verify(conn: sqlite3.Connection) -> dict:
    cols = _table_columns(conn)
    missing = [name for name in NEW_COLUMN_NAMES if name not in cols]
    extra = [name for name in cols if name not in NEW_COLUMN_NAMES]
    if missing or extra:
        raise MigrationError(f"变更后列结构不是标准 18 列：缺少 {missing}，多余 {extra}")
    if len(cols) != len(NEW_COLUMN_NAMES):
        raise MigrationError(f"变更后列数不是 18：{cols}")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                    (TEMP_TABLE,)).fetchone():
        raise MigrationError(f"临时表 {TEMP_TABLE} 未清理")
    if not _object_exists(conn, "index", "idx_tif_date"):
        raise MigrationError("变更后缺少索引 idx_tif_date")
    if not _object_exists(conn, "trigger", "trg_tif_new_row"):
        raise MigrationError("变更后缺少触发器 trg_tif_new_row")
    if not _contract_objects_complete(conn):
        raise MigrationError(f"变更后全合约表 {CONTRACT_TABLE} 结构/索引不完整")
    rows = int(conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0])
    return {"columns": cols, "rows": rows}


def migrate(db_path: Path, *, apply: bool, backup: bool,
            backup_dir: Path | None, print_sql: bool = False) -> dict:
    if not db_path.is_file():
        raise MigrationError(f"数据库文件不存在：{db_path}")

    report: dict = {
        "db": str(db_path),
        "dry_run": not apply,
        "action": "noop",
        "added_columns": [],
        "removed_columns": [],
        "copy_columns": [],
        "backup": None,
        "before_columns": [],
        "before_rows": None,
        "after_rows": None,
    }

    conn = _connect(db_path)
    try:
        state, before_cols = detect_state(conn)
        report["before_columns"] = before_cols
        if state == "unknown":
            raise MigrationError(
                f"{TABLE} 列结构与预期不一致（缺少基础列 "
                f"{sorted(set(BASE_COLUMNS) - set(before_cols))}）：{before_cols}")
        if state != "fresh":
            report["before_rows"] = int(
                conn.execute(f"SELECT COUNT(*) FROM {TABLE}").fetchone()[0])
        if state == "legacy":
            report["added_columns"] = [
                name for name in NEW_COLUMN_NAMES if name not in before_cols]
            report["removed_columns"] = [
                name for name in before_cols if name not in NEW_COLUMN_NAMES]
            report["copy_columns"] = [
                name for name in NEW_COLUMN_NAMES if name in before_cols]

        if state == "current" and _objects_complete(conn):
            report["action"] = "noop"
            report["after_rows"] = report["before_rows"]
            return report

        action = {"legacy": "rebuild", "fresh": "create", "current": "ensure"}[state]
        report["action"] = action
        statements = _build_plan(conn, state, before_cols)

        if print_sql:
            report["sql"] = statements
            return report

        if not apply:
            return report

        if action in ("rebuild", "create") and backup:
            backup_path = _backup_path(db_path, backup_dir)
            _backup_db(db_path, backup_path)
            report["backup"] = str(backup_path)
            logger.info("已备份旧库：%s", backup_path)

        conn.execute("BEGIN IMMEDIATE")
        try:
            for sql in statements:
                conn.execute(sql)
            verified = _verify(conn)
            if (action != "create" and verified["rows"] != report["before_rows"]):
                raise MigrationError(
                    f"变更前后行数不一致：{report['before_rows']} -> {verified['rows']}")
            conn.execute("COMMIT")
        except Exception:  # noqa: BLE001 - 任意异常先回滚再原样抛出
            conn.execute("ROLLBACK")
            raise

        report["after_rows"] = verified["rows"]
        report["after_columns"] = verified["columns"]
        return report
    finally:
        conn.close()


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    apply = bool(args.apply) and not args.dry_run

    try:
        report = migrate(
            Path(args.db), apply=apply, backup=bool(args.backup),
            backup_dir=Path(args.backup_dir) if args.backup_dir else None,
            print_sql=args.print_sql,
        )
    except (MigrationError, sqlite3.Error, OSError) as exc:
        logger.error("数据库变更失败：%s", exc)
        return 1

    if args.print_sql:
        print("\n\n".join(f"{s};" for s in report.pop("sql", [])))
        return 0

    if not apply and report["action"] != "noop":
        logger.info("dry-run：计划执行 %s（补齐列 %s / 删除旧列 %s），添加 --apply 才会真正修改数据库",
                    report["action"], report["added_columns"] or "无",
                    report["removed_columns"] or "无")
    if not apply and report["action"] == "noop":
        logger.info("结构已是标准 18 列且索引/触发器齐全，无需变更")
    if apply:
        logger.info("变更完成（action=%s）：表内 %s 行%s",
                    report["action"], report["after_rows"],
                    "，请执行回补：python scripts/backfill/backfill_index_futures.py "
                    "--start 2024-01-01"
                    if report["action"] in ("create", "rebuild") else "")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
