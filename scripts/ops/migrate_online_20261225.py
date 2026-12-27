#!/usr/bin/env python3
"""2026-12-25 线上数据库增量变更（DDL：3 张日频原始表 + 1 个观测列 + 历史月行清理）。

对齐 ``market_data/storage/core.py::_init_schema_impl``（v3.4 ~ v3.8 合并上线）：

  **结构变更（主交付物）**
    1. 新建 ``trade_a_share_mc_raw``（A股总市值沪深日频，8 列）与索引 ``idx_tamc_date``；
    2. 新建 ``trade_index_roe_raw``（六指数 ROE_TTM 日频，8 列）与索引 ``idx_tiroe_date``；
    3. 新建 ``trade_high_low_raw``（20/60/120 日新高/新低家数日频，11 列）与索引 ``idx_thl_date``；
    4. ``trade_observation`` 补列 ``turnover_rate REAL``（自由流通换手率）以及
       ``cn_2y REAL`` / ``us_2y REAL``（2026-12-26 国债 2 年期新增，旧库 ALTER 追加在末尾）。

  **数据侧清理（仅限本次口径升级，不触碰业务原始数据）**
    5. ``derived_indicator`` 中 D 组辅助宏观已由月度升级为日频：删除
       ``code IN ('BUFFETT_RATIO','REAL_RATE','REAL_RATE_US')`` 且 ``length(date)=7`` 的旧月行；
    6. ``meta.data_version + 1``，让进程内看板缓存与派生缓存失效（仅真正迁移时推进一次）。

不发生任何 DROP：既有 32 张表、其余列/索引/行一律不动；新表初始为空，部署后由日交易采集
（``a_share_mc`` / ``index_roe`` / ``high_low``）或本地 ``backfill_a_share_mc.py`` 填充。
全部逻辑仅依赖 Python 标准库，宿主机系统 ``python3``（无需 pandas / akshare）可直接运行。

用法：
    python3 scripts/ops/migrate_online_20261225.py                  # dry-run（默认）
    python3 scripts/ops/migrate_online_20261225.py --apply --backup
    python3 scripts/ops/migrate_online_20261225.py --verify         # 只读验收，退出码即结论
    python3 scripts/ops/migrate_online_20261225.py --print-sql      # 打印本次将执行的 SQL

容器内：
    docker exec market-data-collector python scripts/ops/migrate_online_20261225.py --dry-run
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

OBS_TABLE = "trade_observation"
REQUIRED_TABLES = ("meta", "trade_observation", "trade_exchange_raw", "derived_indicator")

# trade_observation 基线 28 列（2026-12-23 线上库）：(type, notnull, default, pk)
OBS_BASE_COLUMNS: dict[str, tuple[str, int, str | None, int]] = {
    "biz_key": ("TEXT", 0, None, 1),
    "trade_date": ("TEXT", 1, None, 0),
    "total_amount": ("REAL", 0, None, 0),
    "concentration5": ("REAL", 0, None, 0),
    "risk_premium": ("REAL", 0, None, 0),
    "margin_ratio": ("REAL", 0, None, 0),
    "margin_financing_ratio": ("REAL", 0, None, 0),
    "margin_balance": ("REAL", 0, None, 0),
    "financing_balance": ("REAL", 0, None, 0),
    "securities_balance": ("REAL", 0, None, 0),
    "financing_to_float_mv": ("REAL", 0, None, 0),
    "financing_buy_pct": ("REAL", 0, None, 0),
    "debt_investors": ("REAL", 0, None, 0),
    "active_investors": ("REAL", 0, None, 0),
    "cn_1y": ("REAL", 0, None, 0),
    "cn_5y": ("REAL", 0, None, 0),
    "cn_10y": ("REAL", 0, None, 0),
    "cn_30y": ("REAL", 0, None, 0),
    "us_1y": ("REAL", 0, None, 0),
    "us_5y": ("REAL", 0, None, 0),
    "us_10y": ("REAL", 0, None, 0),
    "us_30y": ("REAL", 0, None, 0),
    "up_count": ("INTEGER", 0, None, 0),
    "down_count": ("INTEGER", 0, None, 0),
    "flat_count": ("INTEGER", 0, None, 0),
    "source_set": ("TEXT", 0, None, 0),
    "computed_at": ("TEXT", 0, None, 0),
    "run_id": ("TEXT", 0, None, 0),
}
OBS_NEW_COLUMNS: dict[str, tuple[str, int, str | None, int]] = {
    "turnover_rate": ("REAL", 0, None, 0),
    # 2026-12-26 后续增量新增的国债 2 年期列：一并补上，保证迁移产物与最新 init_schema 一致
    "cn_2y": ("REAL", 0, None, 0),
    "us_2y": ("REAL", 0, None, 0),
}
OBS_EXPECTED_COLUMNS = {**OBS_BASE_COLUMNS, **OBS_NEW_COLUMNS}

# 新表按 core DDL 精确列序（(name, type, notnull, default, pk)）
NEW_TABLES: dict[str, tuple[tuple[str, str, int, str | None, int], ...]] = {
    "trade_a_share_mc_raw": (
        ("biz_key", "TEXT", 0, None, 1),
        ("trade_date", "TEXT", 1, None, 0),
        ("sse_total_mv", "REAL", 0, None, 0),
        ("szse_total_mv", "REAL", 0, None, 0),
        ("a_share_mc", "REAL", 0, None, 0),
        ("source", "TEXT", 0, None, 0),
        ("collected_at", "TEXT", 0, None, 0),
        ("run_id", "TEXT", 0, None, 0),
    ),
    "trade_index_roe_raw": (
        ("biz_key", "TEXT", 0, None, 1),
        ("trade_date", "TEXT", 1, None, 0),
        ("index_code", "TEXT", 1, None, 0),
        ("index_name", "TEXT", 0, None, 0),
        ("roe_ttm", "REAL", 0, None, 0),
        ("source", "TEXT", 0, None, 0),
        ("collected_at", "TEXT", 0, None, 0),
        ("run_id", "TEXT", 0, None, 0),
    ),
    "trade_high_low_raw": (
        ("biz_key", "TEXT", 0, None, 1),
        ("trade_date", "TEXT", 1, None, 0),
        ("new_high_cnt", "INTEGER", 0, None, 0),
        ("new_low_cnt", "INTEGER", 0, None, 0),
        ("new_high60_cnt", "INTEGER", 0, None, 0),
        ("new_low60_cnt", "INTEGER", 0, None, 0),
        ("new_high120_cnt", "INTEGER", 0, None, 0),
        ("new_low120_cnt", "INTEGER", 0, None, 0),
        ("source", "TEXT", 0, None, 0),
        ("collected_at", "TEXT", 0, None, 0),
        ("run_id", "TEXT", 0, None, 0),
    ),
}

# 新表索引：表 -> {索引名: (unique, 列顺序)}
TABLE_INDEXES: dict[str, dict[str, tuple[int, tuple[str, ...]]]] = {
    "trade_a_share_mc_raw": {"idx_tamc_date": (0, ("trade_date",))},
    "trade_index_roe_raw": {"idx_tiroe_date": (0, ("trade_date",))},
    "trade_high_low_raw": {"idx_thl_date": (0, ("trade_date",))},
}

CREATE_TABLE_SQL: dict[str, str] = {
    "trade_a_share_mc_raw": """
CREATE TABLE IF NOT EXISTS trade_a_share_mc_raw (
    biz_key TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    sse_total_mv REAL,
    szse_total_mv REAL,
    a_share_mc REAL,
    source TEXT,
    collected_at TEXT,
    run_id TEXT
)""",
    "trade_index_roe_raw": """
CREATE TABLE IF NOT EXISTS trade_index_roe_raw (
    biz_key TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    index_code TEXT NOT NULL,
    index_name TEXT,
    roe_ttm REAL,
    source TEXT,
    collected_at TEXT,
    run_id TEXT
)""",
    "trade_high_low_raw": """
CREATE TABLE IF NOT EXISTS trade_high_low_raw (
    biz_key TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    new_high_cnt INTEGER,
    new_low_cnt INTEGER,
    new_high60_cnt INTEGER,
    new_low60_cnt INTEGER,
    new_high120_cnt INTEGER,
    new_low120_cnt INTEGER,
    source TEXT,
    collected_at TEXT,
    run_id TEXT
)""",
}

CREATE_INDEX_SQL: dict[str, str] = {
    "idx_tamc_date": "CREATE INDEX IF NOT EXISTS idx_tamc_date ON trade_a_share_mc_raw(trade_date DESC)",
    "idx_tiroe_date": "CREATE INDEX IF NOT EXISTS idx_tiroe_date ON trade_index_roe_raw(trade_date DESC)",
    "idx_thl_date": "CREATE INDEX IF NOT EXISTS idx_thl_date ON trade_high_low_raw(trade_date DESC)",
}

# D 组辅助宏观升级为按交易日逐日计算，旧月度行需清掉，避免同一 code 月/日混排
DERIVED_DAILY_CODES: tuple[str, ...] = ("BUFFETT_RATIO", "REAL_RATE", "REAL_RATE_US")

logger = logging.getLogger("migrate_online_20261225")


class MigrationError(RuntimeError):
    """目标库不符合预期，或变更前后校验失败（不自动删改已有结构/数据）。"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="2026-12-25 线上数据库增量变更（新增 3 张日频原始表 + turnover_rate / cn_2y / us_2y 列）")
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


def _columns(conn: sqlite3.Connection, table: str) -> list[tuple[str, str, int, str | None, int]]:
    return [
        (str(r["name"]), str(r["type"] or "").upper(), int(r["notnull"] or 0),
         None if r["dflt_value"] is None else str(r["dflt_value"]), int(r["pk"] or 0))
        for r in conn.execute(f"PRAGMA table_info({table})")
    ]


def _column_map(conn: sqlite3.Connection, table: str) -> dict[str, tuple[str, int, str | None, int]]:
    return {name: (typ, notnull, default, pk)
            for name, typ, notnull, default, pk in _columns(conn, table)}


def _index_ok(conn: sqlite3.Connection, table: str, name: str,
              unique: int, cols: tuple[str, ...]) -> tuple[bool, str]:
    row = conn.execute(
        "SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=?", (name,)
    ).fetchone()
    if row is not None and str(row["tbl_name"]) != table:
        raise MigrationError(f"索引名冲突：{name} 已存在于表 {row['tbl_name']}（期望在 {table}）")
    rows = conn.execute(f"PRAGMA index_list({table})").fetchall()
    found = next((r for r in rows if str(r["name"]) == name), None)
    if found is None:
        return False, "缺失"
    got = tuple(str(r["name"]) for r in conn.execute(f'PRAGMA index_info("{name}")'))
    if bool(found["unique"]) != bool(unique) or got != cols:
        return False, f"定义不符（当前 unique={bool(found['unique'])} {list(got)}）"
    return True, "ok"


def _validate_obs_existing(conn: sqlite3.Connection) -> list[str]:
    """校验 trade_observation 既有列，返回缺失的新增列（turnover_rate / cn_2y / us_2y）。"""
    existing = _column_map(conn, OBS_TABLE)
    for name, actual in existing.items():
        expected = OBS_EXPECTED_COLUMNS.get(name)
        if expected is None:
            raise MigrationError(f"{OBS_TABLE} 存在未知列 {name}，拒绝自动改动")
        if actual != expected:
            raise MigrationError(
                f"{OBS_TABLE}.{name} 定义不符（当前 {actual}，期望 {expected}）")
    missing_base = [c for c in OBS_BASE_COLUMNS if c not in existing]
    if missing_base:
        raise MigrationError(
            f"{OBS_TABLE} 缺少基线列 {missing_base}，不像是 2026-12-23 线上库，拒绝执行")
    return [c for c in OBS_NEW_COLUMNS if c not in existing]


def _validate_new_tables_existing(conn: sqlite3.Connection) -> None:
    for table, expected in NEW_TABLES.items():
        if not _table_exists(conn, table):
            continue
        cols = tuple(_columns(conn, table))
        if cols != expected:
            raise MigrationError(
                f"表 {table} 已存在但列结构不符（当前 {len(cols)} 列，期望 {len(expected)} 列），"
                "拒绝自动改动，请人工核对")


def _precheck(conn: sqlite3.Connection) -> None:
    lack = [t for t in REQUIRED_TABLES if not _table_exists(conn, t)]
    if lack:
        raise MigrationError(f"目标库缺少基础表，不像是线上生产库：{lack}")


def _monthly_legacy_rows(conn: sqlite3.Connection) -> int:
    marks = ",".join("?" for _ in DERIVED_DAILY_CODES)
    row = conn.execute(
        f"SELECT COUNT(*) AS n FROM derived_indicator "
        f"WHERE length(date)=7 AND code IN ({marks})",
        DERIVED_DAILY_CODES,
    ).fetchone()
    return int(row["n"] or 0)


def _build_plan(conn: sqlite3.Connection) -> dict[str, Any]:
    _precheck(conn)
    missing_obs = _validate_obs_existing(conn)
    _validate_new_tables_existing(conn)
    missing_tables = [t for t in NEW_TABLES if not _table_exists(conn, t)]
    missing_indexes: list[str] = []
    for table, expected in TABLE_INDEXES.items():
        if not _table_exists(conn, table):
            missing_indexes.extend(expected)
            continue
        for name, (unique, cols) in expected.items():
            ok, _detail = _index_ok(conn, table, name, unique, cols)
            if not ok:
                missing_indexes.append(name)
    legacy = _monthly_legacy_rows(conn)
    action = "migrate" if (missing_obs or missing_tables or missing_indexes or legacy) else "noop"
    return {
        "action": action,
        "missing_obs_columns": missing_obs,
        "missing_tables": missing_tables,
        "missing_indexes": missing_indexes,
        "derived_monthly_legacy_rows": legacy,
    }


def snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    obs_exists = _table_exists(conn, OBS_TABLE)
    dv_row = conn.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()
    try:
        data_version = int(dv_row["value"]) if dv_row else 0
    except (TypeError, ValueError):
        data_version = 0
    return {
        "obs_rows": (int(conn.execute(f"SELECT COUNT(*) AS n FROM {OBS_TABLE}").fetchone()["n"])
                     if obs_exists else None),
        "obs_columns": [c[0] for c in _columns(conn, OBS_TABLE)] if obs_exists else [],
        "new_table_rows": {
            t: (int(conn.execute(f"SELECT COUNT(*) AS n FROM {t}").fetchone()["n"])
                if _table_exists(conn, t) else None)
            for t in NEW_TABLES
        },
        "derived_monthly_legacy_rows": _monthly_legacy_rows(conn),
        "data_version": data_version,
    }


def checks(conn: sqlite3.Connection, before: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    obs = _column_map(conn, OBS_TABLE) if _table_exists(conn, OBS_TABLE) else {}
    add("obs_columns", obs == OBS_EXPECTED_COLUMNS,
        f"{OBS_TABLE} {len(obs)} 列（期望 {len(OBS_EXPECTED_COLUMNS)} 列，含 turnover_rate / cn_2y / us_2y；"
        "列顺序不限）" if obs else "无列信息")

    for table, expected in NEW_TABLES.items():
        exists = _table_exists(conn, table)
        cols = tuple(_columns(conn, table)) if exists else ()
        add(f"{table}_schema", exists and cols == expected,
            f"{table} 存在 {len(cols)} 列，与 core DDL 一致" if exists and cols == expected
            else (f"缺少表 {table}" if not exists
                  else f"{table} 列结构不符（当前 {len(cols)} 列，期望 {len(expected)} 列）"))

    bad_idx: list[str] = []
    for table, idx_map in TABLE_INDEXES.items():
        if not _table_exists(conn, table):
            bad_idx.extend(f"缺表 {table}" for _ in idx_map)
            continue
        for name, (unique, idx_cols) in idx_map.items():
            try:
                ok, detail = _index_ok(conn, table, name, unique, idx_cols)
            except MigrationError as exc:
                ok, detail = False, str(exc)
            if not ok:
                bad_idx.append(f"{name} {detail}")
    add("new_indexes", not bad_idx,
        "idx_tamc_date / idx_tiroe_date / idx_thl_date 齐全" if not bad_idx else "；".join(bad_idx))

    legacy = _monthly_legacy_rows(conn)
    add("derived_daily_no_monthly_legacy", legacy == 0,
        f"D 组辅助宏观旧月度行 {legacy}（期望 0，日频行不受影响）")

    if before is not None:
        snap_row = snapshot(conn)
        add("obs_rows_unchanged", snap_row["obs_rows"] == before["obs_rows"],
            f"{OBS_TABLE} 行数 {before['obs_rows']} -> {snap_row['obs_rows']}")
        add("data_version_bumped", snap_row["data_version"] > before["data_version"],
            f"data_version {before['data_version']} -> {snap_row['data_version']}")
    return out


def _backup(db_path: Path, backup_dir: str | None) -> str:
    dest_dir = Path(backup_dir) if backup_dir else db_path.parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / (
        f"market_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}_pre_online_20261225.db")
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dest))
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(dest)


def _planned_sql(plan: dict[str, Any]) -> str:
    lines = ["BEGIN IMMEDIATE;", ""]
    for table in plan["missing_tables"]:
        lines.append(CREATE_TABLE_SQL[table].strip() + ";")
        lines.append("")
    for col in plan["missing_obs_columns"]:
        typ = OBS_NEW_COLUMNS[col][0]
        lines.append(f"ALTER TABLE {OBS_TABLE} ADD COLUMN {col} {typ};")
    if plan["missing_obs_columns"]:
        lines.append("")
    if plan["missing_indexes"]:
        lines.append("-- 索引")
        for name in plan["missing_indexes"]:
            lines.append(CREATE_INDEX_SQL[name] + ";")
        lines.append("")
    if plan["derived_monthly_legacy_rows"]:
        marks = ",".join(f"'{c}'" for c in DERIVED_DAILY_CODES)
        lines.append("-- D 组辅助宏观旧月度行清理（已升级日频，避免月/日混排）")
        lines.append(
            f"DELETE FROM derived_indicator WHERE length(date)=7 AND code IN ({marks});")
        lines.append("")
    lines += [
        "-- 看板缓存/派生缓存失效",
        "INSERT INTO meta(key, value) VALUES('data_version', '0')",
        "    ON CONFLICT(key) DO NOTHING;",
        "UPDATE meta SET value = CAST(COALESCE(value,'0') AS INTEGER) + 1",
        "    WHERE key='data_version';",
        "",
        "COMMIT;",
    ]
    return "\n".join(lines) + "\n"


def _apply(conn: sqlite3.Connection, plan: dict[str, Any],
           before: dict[str, Any]) -> None:
    try:
        conn.execute("BEGIN IMMEDIATE")
        for table in plan["missing_tables"]:
            conn.execute(CREATE_TABLE_SQL[table])
        for col in plan["missing_obs_columns"]:
            typ = OBS_NEW_COLUMNS[col][0]
            conn.execute(f"ALTER TABLE {OBS_TABLE} ADD COLUMN {col} {typ}")
        for name in plan["missing_indexes"]:
            conn.execute(CREATE_INDEX_SQL[name])
        if plan["derived_monthly_legacy_rows"]:
            marks = ",".join("?" for _ in DERIVED_DAILY_CODES)
            conn.execute(
                f"DELETE FROM derived_indicator WHERE length(date)=7 AND code IN ({marks})",
                DERIVED_DAILY_CODES,
            )
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('data_version', '0') "
            "ON CONFLICT(key) DO NOTHING")
        conn.execute(
            "UPDATE meta SET value = CAST(COALESCE(value,'0') AS INTEGER) + 1 "
            "WHERE key='data_version'")
        failed = [c for c in checks(conn, before=before) if not c["ok"]]
        if failed:
            raise MigrationError(f"变更后校验未通过，已回滚：{failed}")
        conn.execute("COMMIT")
    except Exception:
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
        conn = _connect(db)
        try:
            plan = _build_plan(conn)
            before = snapshot(conn)
            mode = ("verify" if args.verify else "print-sql" if args.print_sql
                    else "apply" if args.apply else "dry-run")
            report: dict[str, Any] = {"db": str(db), "mode": mode, **plan, "before": before}
            if args.print_sql:
                print(_planned_sql(plan), end="")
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
                if plan["action"] != "noop":
                    _apply(conn, plan, before)
                    logger.info("增量执行完成（action=%s，新表=%s，补列=%s，索引=%s，清理月行=%d）",
                                plan["action"], plan["missing_tables"],
                                plan["missing_obs_columns"], plan["missing_indexes"],
                                plan["derived_monthly_legacy_rows"])
                after = snapshot(conn)
                report["after"] = after
                report["checks"] = (checks(conn, before=before) if plan["action"] != "noop"
                                    else checks(conn))
                report["ok"] = all(c["ok"] for c in report["checks"])
                if not report["ok"]:
                    logger.error("变更后校验未通过：%s",
                                 [c for c in report["checks"] if not c["ok"]])
            else:
                report["after"] = None
                report["ok"] = None
                report["plan"] = (
                    f"将新建表 {plan['missing_tables']}、补列 {plan['missing_obs_columns']}、"
                    f"补索引 {plan['missing_indexes']}、清理旧月行 "
                    f"{plan['derived_monthly_legacy_rows']} 行并 data_version +1"
                    if plan["action"] != "noop" else "结构/数据已齐备，无需变更")
                logger.info("dry-run 完成（action=%s）；加 --apply 才会写库", plan["action"])
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] is not False else 1
        finally:
            conn.close()
    except (MigrationError, sqlite3.Error, OSError) as exc:
        logger.error("线上增量变更失败：%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
