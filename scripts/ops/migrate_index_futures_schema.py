#!/usr/bin/env python3
"""数据库结构变更脚本（在线增量）：股指期货原始表补齐中金所持仓+基差新列。

线上只做增量变更（与 ``market_data.storage.core._init_schema_impl`` 保持一致）：
  1. ``trade_index_futures_raw`` 不存在：按新 18 列结构建表、索引 ``idx_tif_date``
     与触发器 ``trg_tif_new_row``。
  2. 旧 TinySoft 口径表（或部分新列缺失）：只 ``ALTER TABLE ADD COLUMN`` 补齐缺失的新列
     （contract / long_oi / ... / spot_change 等，全部可空），**保留旧列与旧数据**；
     不 DROP 表、不删除旧行、不清理 ``new_row_log``。随后 ``CREATE IF NOT EXISTS`` 补索引/
     触发器/``new_row_log``。
  3. 已是新口径（18 列齐全，允许并存旧 TinySoft 列）：仅补齐缺失索引/触发器（幂等）。

说明：
  - 旧口径未回补行在新列上为 NULL；回补时按 ``biz_key`` 幂等 upsert 覆盖为新口径，
    旧 TinySoft 列保留原值不再使用（读取接口只取标准 18 列）。
  - 整个变更在单个事务内执行，失败回滚；结构无法识别（缺主键/基础列）时拒绝执行。
  - 默认仅演练（等价 ``--dry-run``），加 ``--apply`` 才真正执行；需要时用 ``--backup``
    在补列前生成一致性备份（SQLite backup API，默认与库同目录，``<库>.bak-YYYYmmdd-HHMMSS``）。

用法：
    python3 scripts/ops/migrate_index_futures_schema.py --dry-run
    python3 scripts/ops/migrate_index_futures_schema.py --apply
    python3 scripts/ops/migrate_index_futures_schema.py --apply --backup
    python3 scripts/ops/migrate_index_futures_schema.py --apply --db /path/market_data.db
    python3 scripts/ops/migrate_index_futures_schema.py --print-sql

容器内：
    docker exec market-data-collector python scripts/ops/migrate_index_futures_schema.py --dry-run
    docker exec market-data-collector python scripts/ops/migrate_index_futures_schema.py --apply

执行后（旧表首次补列）回补新口径历史数据：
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

NEW_COLUMNS: list[tuple[str, str]] = [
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
NEW_COLUMN_NAMES = [name for name, _ in NEW_COLUMNS]
BASE_COLUMNS = ("biz_key", "trade_date", "variety")

# 增量补列定义（不含主键 biz_key；ALTER ADD COLUMN 不允许加 PRIMARY KEY）
INCREMENTAL_COLUMNS: list[tuple[str, str]] = [
    (name, dtype.split()[0]) for name, dtype in NEW_COLUMNS if name != "biz_key"
]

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

TABLE_SQL = """CREATE TABLE IF NOT EXISTS trade_index_futures_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                variety TEXT NOT NULL,
                variety_name TEXT,
                spot_code TEXT,
                contract TEXT,
                long_oi INTEGER,
                long_oi_chg INTEGER,
                short_oi INTEGER,
                short_oi_chg INTEGER,
                net_position INTEGER,
                futures_settle REAL,
                spot_close REAL,
                spot_change REAL,
                basis REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            )"""

INDEX_SQL = """CREATE INDEX IF NOT EXISTS idx_tif_date
    ON trade_index_futures_raw(trade_date DESC, variety)"""

TRIGGER_SQL = """CREATE TRIGGER IF NOT EXISTS trg_tif_new_row
    AFTER INSERT ON trade_index_futures_raw BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'index_futures', NEW.collected_at);
            END"""


class MigrationError(RuntimeError):
    """库结构不符合预期或迁移前后校验失败。"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="股指期货原始表结构增量变更（补齐中金所持仓+基差新列，保留旧列与旧数据）")
    parser.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 主库路径")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true",
                      help="只检查并打印变更计划，不修改数据库")
    mode.add_argument("--apply", action="store_true",
                      help="真正执行变更（默认未指定 --apply 时等同 --dry-run）")
    parser.add_argument("--print-sql", action="store_true",
                        help="只打印本次将要执行的 SQL 后退出（不修改数据库）")
    parser.add_argument("--backup", action="store_true",
                        help="增量补列前生成一致性备份（默认不备份）")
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
      fresh   - 表不存在，直接新建
      legacy  - 旧 TinySoft 口径表或缺少部分新列，就地在原表上增量补列
      current - 新口径 18 列齐全（可并存旧列），仅校验/补齐索引与触发器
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
    if all(name in cols for name in NEW_COLUMN_NAMES):
        return "current", cols
    return "legacy", cols


def _missing_columns(cols: list[str]) -> list[tuple[str, str]]:
    present = set(cols)
    return [(name, dtype) for name, dtype in INCREMENTAL_COLUMNS if name not in present]


def _build_plan(conn: sqlite3.Connection, state: str, cols: list[str]) -> list[str]:
    """按当前状态返回按顺序执行的 SQL 列表（全部为增量/幂等 DDL）。"""
    if state == "legacy":
        alters = [f"ALTER TABLE {TABLE} ADD COLUMN {name} {dtype}"
                  for name, dtype in _missing_columns(cols)]
        return [
            *alters,
            NEW_ROW_LOG_DDL,
            NEW_ROW_LOG_INDEX_DDL,
            INDEX_SQL,
            TRIGGER_SQL,
        ]
    if state == "fresh":
        return [
            NEW_ROW_LOG_DDL,
            NEW_ROW_LOG_INDEX_DDL,
            TABLE_SQL,
            INDEX_SQL,
            TRIGGER_SQL,
        ]
    if state == "current":
        return [
            NEW_ROW_LOG_DDL,
            NEW_ROW_LOG_INDEX_DDL,
            INDEX_SQL,
            TRIGGER_SQL,
        ]
    raise MigrationError(
        f"{TABLE} 缺少基础列 {sorted(set(BASE_COLUMNS) - set(cols))}，无法识别为可迁移结构：{cols}"
    )


def _objects_complete(conn: sqlite3.Connection) -> bool:
    return (
        _object_exists(conn, "index", "idx_tif_date")
        and _object_exists(conn, "trigger", "trg_tif_new_row")
        and _table_columns(conn, "new_row_log") != []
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
    if missing:
        raise MigrationError(f"变更后仍缺少新列：{missing}")
    if not _object_exists(conn, "index", "idx_tif_date"):
        raise MigrationError("变更后缺少索引 idx_tif_date")
    if not _object_exists(conn, "trigger", "trg_tif_new_row"):
        raise MigrationError("变更后缺少触发器 trg_tif_new_row")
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
        "kept_legacy_columns": [],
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
            report["kept_legacy_columns"] = [
                c for c in before_cols if c not in NEW_COLUMN_NAMES]
        if state == "legacy":
            report["added_columns"] = [name for name, _ in _missing_columns(before_cols)]

        if state == "current" and _objects_complete(conn):
            report["action"] = "noop"
            report["after_rows"] = report["before_rows"]
            return report

        action = {"legacy": "add_columns", "fresh": "create", "current": "ensure"}[state]
        report["action"] = action
        statements = _build_plan(conn, state, before_cols)

        if print_sql:
            report["sql"] = statements
            return report

        if not apply:
            return report

        if action == "add_columns" and backup:
            backup_path = _backup_path(db_path, backup_dir)
            _backup_db(db_path, backup_path)
            report["backup"] = str(backup_path)
            logger.info("已备份旧库：%s", backup_path)

        conn.execute("BEGIN IMMEDIATE")
        try:
            for sql in statements:
                conn.execute(sql)
            verified = _verify(conn)
            if (action == "add_columns"
                    and verified["rows"] != report["before_rows"]):
                raise MigrationError(
                    f"增量补列前后行数不一致：{report['before_rows']} -> {verified['rows']}")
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
        logger.info("dry-run：计划执行 %s（增量补列 %s），添加 --apply 才会真正修改数据库",
                    report["action"], report["added_columns"] or "无")
    if not apply and report["action"] == "noop":
        logger.info("结构已是新口径且索引/触发器齐全，无需变更")
    if apply:
        logger.info("变更完成（action=%s）：表内 %s 行%s",
                    report["action"], report["after_rows"],
                    "，请执行回补：python scripts/backfill/backfill_index_futures.py "
                    "--start 2024-01-01"
                    if report["action"] in ("create", "add_columns") else "")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
