#!/usr/bin/env python3
"""2026-12-23 线上数据库增量变更（结构校验 + 固定资产投资额数据回补）。

对齐 ``bd984eb``（新增国家统计局「固定资产投资额累计增长 (%)」指标 FAI_CUM_YOY
与中国宏观图3 fai_investment + 0 警戒线）：

  **结构结论：无 DDL 变更**——``macro_observation`` 为通用长表，新增指标仅写入新
  ``code`` 的行，不新增表、列或索引。本脚本只读校验该表 11 列与 3 个索引与
  ``market_data/storage/core.py::_init_schema_impl`` 一致；若不符则拒绝执行、不自动
  删改任何已有结构。

  数据增量：执行 ``scripts/ops/fai_cum_yoy_incremental.sql``（纯字面量、无需联网）：
     1. DELETE 仅针对 ``code='FAI_CUM_YOY'``；
     2. 分批多值 ``INSERT ... ON CONFLICT(biz_key) DO UPDATE``（幂等，318 行）；
     3. ``meta.data_version +1``（看板快照与派生缓存失效）。
  非 FAI 宏观数据、监控/流水表一律不动。

全部逻辑仅依赖 Python 标准库，线上宿主机 ``python3``（无需 pandas/akshare）可直接运行。

用法：
    python3 scripts/ops/migrate_online_20261223.py                  # dry-run（默认）
    python3 scripts/ops/migrate_online_20261223.py --apply --backup
    python3 scripts/ops/migrate_online_20261223.py --verify         # 只读验收
    python3 scripts/ops/migrate_online_20261223.py --print-sql      # 打印 SQL

容器内：
    docker exec market-data-collector python scripts/ops/migrate_online_20261223.py --dry-run
"""
from __future__ import annotations

import argparse
import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

_HERE = Path(__file__).resolve().parent
ROOT = _HERE.parents[1]
DEFAULT_DB = ROOT / "database" / "market_data.db"
SQL_PATH = _HERE / "fai_cum_yoy_incremental.sql"

REQUIRED_TABLES = ("meta", "macro_observation")
CODE = "FAI_CUM_YOY"
EXPECTED_ROWS = 318
EXPECTED_MIN_DATE = "1998-02"
EXPECTED_MAX_DATE = "2026-11"
EXPECTED_LATEST_VALUE = -8.9

# 与 market_data/storage/core.py 的 macro_observation 11 列定义一致
EXPECTED_COLUMNS: tuple[tuple[str, str, int, str | None, int], ...] = (
    ("biz_key", "TEXT", 0, None, 1),
    ("code", "TEXT", 1, None, 0),
    ("name", "TEXT", 1, None, 0),
    ("date", "TEXT", 1, None, 0),
    ("value", "REAL", 0, None, 0),
    ("unit", "TEXT", 0, None, 0),
    ("yoy_pct", "REAL", 0, None, 0),
    ("mom_pct", "REAL", 0, None, 0),
    ("source", "TEXT", 0, None, 0),
    ("collected_at", "TEXT", 0, None, 0),
    ("run_id", "TEXT", 0, None, 0),
)
EXPECTED_INDEXES: dict[str, tuple[int, tuple[str, ...], str]] = {
    "idx_macro_code_date": (0, ("code", "date"), ""),
    "idx_macro_date_code": (0, ("date", "code"), ""),
    "idx_macro_run": (0, ("run_id",), "run_id IS NOT NULL"),
}

logger = logging.getLogger("migrate_online_20261223")


class MigrationError(RuntimeError):
    """目标库不符合预期，或变更前后校验失败（不自动删改已有结构/数据）。"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="2026-12-23 线上数据库增量变更（无 DDL；固定资产投资额数据回补）")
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


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone() is not None


def _columns(conn: sqlite3.Connection, table: str) -> list[tuple[Any, ...]]:
    return [
        (str(r["name"]), str(r["type"] or "").upper(), int(r["notnull"] or 0),
         None if r["dflt_value"] is None else str(r["dflt_value"]), int(r["pk"] or 0))
        for r in conn.execute(f"PRAGMA table_info({table})")
    ]


def _sql_text(conn: sqlite3.Connection, name: str) -> str:
    row = conn.execute(
        "SELECT sql FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone()
    return str(row["sql"] or "") if row else ""


def _index_ok(conn: sqlite3.Connection, name: str,
              unique: int, cols: tuple[str, ...], where: str) -> bool:
    rows = conn.execute("PRAGMA index_list(macro_observation)").fetchall()
    found = next((r for r in rows if str(r["name"]) == name), None)
    if found is None or bool(found["unique"]) != bool(unique):
        return False
    got = tuple(str(r["name"]) for r in conn.execute(f'PRAGMA index_info("{name}")'))
    if got != cols:
        return False
    sql = _sql_text(conn, name)
    if where and where.lower() not in sql.lower():
        return False
    return True


def _precheck(conn: sqlite3.Connection) -> None:
    lack = [t for t in REQUIRED_TABLES if not _table_exists(conn, t)]
    if lack:
        raise MigrationError(f"目标库缺少基础表，不像是线上生产库：{lack}")
    cols = _columns(conn, "macro_observation")
    if tuple(cols) != EXPECTED_COLUMNS:
        raise MigrationError(
            f"macro_observation 列结构与 core.py 不符（当前 {len(cols)} 列，期望 "
            f"{len(EXPECTED_COLUMNS)} 列），本轮无 DDL 变更，拒绝自动改动，请人工核对")


def snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    row = conn.execute(
        "SELECT COUNT(*) AS n, SUM(CASE WHEN code=? THEN 1 ELSE 0 END) AS fai "
        "FROM macro_observation", (CODE,)
    ).fetchone()
    total = int(row["n"] or 0)
    fai = int(row["fai"] or 0)
    dv = conn.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()
    try:
        dv_int = int(dv["value"]) if dv else 0
    except (TypeError, ValueError):
        dv_int = 0
    span = conn.execute(
        "SELECT MIN(date) AS dmin, MAX(date) AS dmax FROM macro_observation WHERE code=?",
        (CODE,)
    ).fetchone()
    latest = conn.execute(
        "SELECT value FROM macro_observation WHERE code=? AND date=?", (CODE, EXPECTED_MAX_DATE)
    ).fetchone()
    return {
        "macro_total": total,
        "macro_other": total - fai,
        "fai_rows": fai,
        "fai_min_date": str(span["dmin"] or ""),
        "fai_max_date": str(span["dmax"] or ""),
        "fai_latest_value": float(latest["value"]) if latest and latest["value"] is not None else None,
        "data_version": dv_int,
    }


def checks(conn: sqlite3.Connection, before: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    cols = _columns(conn, "macro_observation")
    add("ddl_noop_macro_columns", tuple(cols) == EXPECTED_COLUMNS,
        f"macro_observation {len(cols)} 列与 core.py 一致（无 DDL 变更）")
    bad_idx = [n for n, (u, cs, w) in EXPECTED_INDEXES.items()
               if not _index_ok(conn, n, u, cs, w)]
    add("ddl_noop_macro_indexes", not bad_idx,
        "3 个索引齐全" if not bad_idx else f"缺失/不符：{bad_idx}")

    snap = snapshot(conn)
    add("fai_rows", snap["fai_rows"] == EXPECTED_ROWS,
        f"{CODE} {snap['fai_rows']} 行（期望 {EXPECTED_ROWS}）")
    add("fai_range", snap["fai_min_date"] == EXPECTED_MIN_DATE
        and snap["fai_max_date"] == EXPECTED_MAX_DATE,
        f"{snap['fai_min_date']} ~ {snap['fai_max_date']}")
    add("fai_latest_value", snap["fai_latest_value"] == EXPECTED_LATEST_VALUE,
        f"{EXPECTED_MAX_DATE} 值 {snap['fai_latest_value']}（期望 {EXPECTED_LATEST_VALUE}）")

    if before is not None:
        add("other_macro_unchanged", snap["macro_other"] == before["macro_other"],
            f"非 {CODE} 宏观行数 {before['macro_other']} -> {snap['macro_other']}")
        add("data_version_bumped", snap["data_version"] > before["data_version"],
            f"data_version {before['data_version']} -> {snap['data_version']}")
    return out


def _backup(db_path: Path, backup_dir: str | None) -> str:
    dest_dir = Path(backup_dir) if backup_dir else db_path.parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (
        f"market_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}_pre_online_20261223.db")
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dest))
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(dest)


def _sql_body() -> str:
    if not SQL_PATH.is_file():
        raise MigrationError(f"缺少离线增量 SQL：{SQL_PATH}（先运行 generate_fai_cum_yoy_incremental.py）")
    return SQL_PATH.read_text(encoding="utf-8")


def run(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    db = Path(args.db)
    if not db.is_file():
        logger.error("数据库文件不存在：%s", db)
        return 1
    try:
        conn = _connect(db)
        try:
            _precheck(conn)
            before = snapshot(conn)
            mode = ("verify" if args.verify else "print-sql" if args.print_sql
                    else "apply" if args.apply else "dry-run")
            report: dict[str, Any] = {"db": str(db), "mode": mode, "before": before}
            if args.print_sql:
                print(_sql_body(), end="")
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
                conn.executescript(_sql_body())
                after = snapshot(conn)
                report["after"] = after
                report["checks"] = checks(conn, before=before)
                report["ok"] = all(c["ok"] for c in report["checks"])
                if not report["ok"]:
                    logger.error("变更后校验未通过：%s",
                                 [c for c in report["checks"] if not c["ok"]])
            else:
                report["after"] = None
                report["ok"] = None
                report["plan"] = (
                    f"结构校验（无 DDL，macro_observation 11 列/3 索引）+ 执行 "
                    f"{SQL_PATH.name}（写入 {CODE} {EXPECTED_ROWS} 行、data_version +1）"
                )
                logger.info("dry-run 完成；加 --apply 才会写库")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] is not False else 1
        finally:
            conn.close()
    except (MigrationError, sqlite3.Error, OSError) as exc:
        logger.error("线上增量变更失败：%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
