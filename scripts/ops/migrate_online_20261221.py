#!/usr/bin/env python3
"""2026-12-21 线上数据库增量变更：权益溢价单序列 → 4 序列长表 + 百分位派生表。

对齐 ``market_data/storage/core.py::_init_schema_impl`` / ``_migrate_risk_premium_series``：

  1. ``trade_risk_premium_raw`` 补 ``series_code`` / ``series_name`` 两列（已存在则跳过）；
  2. 旧单序列行（``biz_key LIKE 'RP_%'`` 或 ``series_code`` 为空）：回填
     ``series_code='hs300_fed'``、默认名称「沪深300风险溢价率(FED差值)」，
     ``biz_key`` 重写为 ``EP_hs300_fed_YYYYMMDD``；
  3. 补原始表索引 ``idx_trisk_series_date`` 与唯一索引 ``uq_trisk_series_date(series_code, trade_date)``；
  4. 新建派生表 ``trade_risk_premium_percentile``（一行 = 交易日 × 序列，6 窗口百分位 + 样本数）
     与唯一索引 ``uq_tpct_series_date``、普通索引 ``idx_tpct_date``。

只改权益溢价两张表：不触碰其它表数据、不推进 ``meta.data_version``、不删任何行；
旧行只改 ``biz_key / series_code / series_name`` 三个字段，数值列原样保留。
全部逻辑仅依赖 Python 标准库，宿主机系统 ``python3``（无需 pandas / akshare）可直接运行。

用法：
    python3 scripts/ops/migrate_online_20261221.py                  # dry-run（默认）
    python3 scripts/ops/migrate_online_20261221.py --apply --backup
    python3 scripts/ops/migrate_online_20261221.py --verify         # 只读验收，退出码即结论
    python3 scripts/ops/migrate_online_20261221.py --print-sql      # 打印 SQL 供 DBA 审核

容器内：
    docker exec market-data-collector python scripts/ops/migrate_online_20261221.py --dry-run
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

RAW_TABLE = "trade_risk_premium_raw"
PCT_TABLE = "trade_risk_premium_percentile"
REQUIRED_TABLES = ("meta", "trade_observation", RAW_TABLE)

DEFAULT_SERIES_CODE = "hs300_fed"
DEFAULT_SERIES_NAME = "沪深300风险溢价率(FED差值)"
ALLOWED_SERIES = (
    "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend",
    "csi_dividend_fed", "csi_dividend_yield", "csi_dividend",
)
TEMP_KEY_PREFIX = "__MIG20261221_TMP__"

# PRAGMA table_info 期望：(type, notnull, dflt_value, pk)。原始表列顺序在旧库补列后不同，
# 因此按列名集合比较（旧库 ALTER ADD COLUMN 会追加在末尾），不要求物理顺序一致。
RAW_COLUMNS: dict[str, tuple[str, int, str | None, int]] = {
    "biz_key": ("TEXT", 0, None, 1),
    "trade_date": ("TEXT", 1, None, 0),
    "series_code": ("TEXT", 0, None, 0),
    "series_name": ("TEXT", 0, None, 0),
    "risk_premium": ("REAL", 0, None, 0),
    "ratio": ("REAL", 0, None, 0),
    "close": ("REAL", 0, None, 0),
    "ma70": ("REAL", 0, None, 0),
    "avg": ("REAL", 0, None, 0),
    "upper1std": ("REAL", 0, None, 0),
    "lower1std": ("REAL", 0, None, 0),
    "upper2std": ("REAL", 0, None, 0),
    "lower2std": ("REAL", 0, None, 0),
    "source": ("TEXT", 0, None, 0),
    "collected_at": ("TEXT", 0, None, 0),
    "run_id": ("TEXT", 0, None, 0),
}
RAW_NEW_COLUMNS = ("series_code", "series_name")

# 新表按 core DDL 精确列序（(name, type, notnull, default, pk)）
PCT_EXPECTED_COLUMNS: tuple[tuple[str, str, int, str | None, int], ...] = (
    ("biz_key", "TEXT", 0, None, 1),
    ("trade_date", "TEXT", 1, None, 0),
    ("series_code", "TEXT", 1, None, 0),
    ("series_name", "TEXT", 0, None, 0),
    ("value", "REAL", 0, None, 0),
    ("pct_6m", "REAL", 0, None, 0),
    ("pct_1y", "REAL", 0, None, 0),
    ("pct_3y", "REAL", 0, None, 0),
    ("pct_5y", "REAL", 0, None, 0),
    ("pct_10y", "REAL", 0, None, 0),
    ("pct_all", "REAL", 0, None, 0),
    ("n_6m", "INTEGER", 0, None, 0),
    ("n_1y", "INTEGER", 0, None, 0),
    ("n_3y", "INTEGER", 0, None, 0),
    ("n_5y", "INTEGER", 0, None, 0),
    ("n_10y", "INTEGER", 0, None, 0),
    ("n_all", "INTEGER", 0, None, 0),
    ("computed_at", "TEXT", 0, None, 0),
    ("run_id", "TEXT", 0, None, 0),
)
PCT_COLUMN_NAMES = tuple(c[0] for c in PCT_EXPECTED_COLUMNS)

# 索引名 -> (unique, 列顺序)
RAW_INDEXES: dict[str, tuple[int, tuple[str, ...]]] = {
    "idx_trisk_series_date": (0, ("series_code", "trade_date")),
    "uq_trisk_series_date": (1, ("series_code", "trade_date")),
}
PCT_INDEXES: dict[str, tuple[int, tuple[str, ...]]] = {
    "uq_tpct_series_date": (1, ("series_code", "trade_date")),
    "idx_tpct_date": (0, ("trade_date",)),
}

CREATE_PCT_TABLE_SQL = f"""
CREATE TABLE IF NOT EXISTS {PCT_TABLE} (
    biz_key TEXT PRIMARY KEY,
    trade_date TEXT NOT NULL,
    series_code TEXT NOT NULL,
    series_name TEXT,
    value REAL,
    pct_6m REAL,
    pct_1y REAL,
    pct_3y REAL,
    pct_5y REAL,
    pct_10y REAL,
    pct_all REAL,
    n_6m INTEGER,
    n_1y INTEGER,
    n_3y INTEGER,
    n_5y INTEGER,
    n_10y INTEGER,
    n_all INTEGER,
    computed_at TEXT,
    run_id TEXT
)
"""

INDEX_SQL: tuple[str, ...] = (
    f"CREATE INDEX IF NOT EXISTS idx_trisk_series_date "
    f"ON {RAW_TABLE}(series_code, trade_date)",
    f"CREATE UNIQUE INDEX IF NOT EXISTS uq_trisk_series_date "
    f"ON {RAW_TABLE}(series_code, trade_date)",
    f"CREATE UNIQUE INDEX IF NOT EXISTS uq_tpct_series_date "
    f"ON {PCT_TABLE}(series_code, trade_date)",
    f"CREATE INDEX IF NOT EXISTS idx_tpct_date ON {PCT_TABLE}(trade_date DESC)",
)

logger = logging.getLogger("migrate_online_20261221")


class MigrationError(RuntimeError):
    """目标库不符合预期，或变更前后校验失败（不自动删改已有结构/数据）。"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="2026-12-21 线上数据库增量变更（权益溢价多序列 + 百分位派生表）")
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
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)
    ).fetchone()
    return row is not None


def _columns(conn: sqlite3.Connection, table: str) -> list[dict[str, Any]]:
    return [
        {
            "name": str(r["name"]),
            "type": str(r["type"] or "").upper(),
            "notnull": int(r["notnull"] or 0),
            "default": None if r["dflt_value"] is None else str(r["dflt_value"]),
            "pk": int(r["pk"] or 0),
        }
        for r in conn.execute(f"PRAGMA table_info({table})")
    ]


def _columns_signature(cols: list[dict[str, Any]]) -> tuple[tuple[Any, ...], ...]:
    return tuple(
        (c["name"], c["type"], c["notnull"], c["default"], c["pk"]) for c in cols
    )


def _index_snapshot(conn: sqlite3.Connection, table: str,
                    expected: dict[str, tuple[int, tuple[str, ...]]]) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    for row in conn.execute(f"PRAGMA index_list({table})"):
        name = str(row["name"])
        if name not in expected:
            continue
        cols = [str(r["name"]) for r in conn.execute(f'PRAGMA index_info("{name}")')]
        out[name] = {"unique": bool(row["unique"]), "columns": cols}
    return out


def _precheck(conn: sqlite3.Connection) -> None:
    lack = [t for t in REQUIRED_TABLES if not _table_exists(conn, t)]
    if lack:
        raise MigrationError(f"目标库缺少基础表，不像是线上生产库：{lack}")


def _validate_raw_existing(conn: sqlite3.Connection) -> list[str]:
    """校验原始表既有列定义，返回缺失的新增列（series_code / series_name）。"""
    cols = _columns(conn, RAW_TABLE)
    existing: set[str] = set()
    for c in cols:
        name = c["name"]
        if name not in RAW_COLUMNS:
            raise MigrationError(f"{RAW_TABLE} 存在未知列 {name}，拒绝自动改动")
        actual = (c["type"], c["notnull"], c["default"], c["pk"])
        if actual != RAW_COLUMNS[name]:
            raise MigrationError(
                f"{RAW_TABLE}.{name} 定义不符（当前 {actual}，期望 {RAW_COLUMNS[name]}）")
        existing.add(name)
    return [c for c in RAW_NEW_COLUMNS if c not in existing]


def _validate_pct_existing(conn: sqlite3.Connection) -> None:
    if not _table_exists(conn, PCT_TABLE):
        return
    cols = _columns(conn, PCT_TABLE)
    if _columns_signature(cols) != PCT_EXPECTED_COLUMNS:
        raise MigrationError(
            f"表 {PCT_TABLE} 已存在但列结构不符（当前 {len(cols)} 列，"
            f"期望 {len(PCT_EXPECTED_COLUMNS)} 列），拒绝自动改动，请人工核对")


def _index_plan(conn: sqlite3.Connection) -> list[str]:
    """校验索引同名冲突/定义不符，返回缺失索引（按 RAW → PCT 顺序）。"""
    missing: list[str] = []
    for table, expected in ((RAW_TABLE, RAW_INDEXES), (PCT_TABLE, PCT_INDEXES)):
        for name in expected:
            row = conn.execute(
                "SELECT tbl_name FROM sqlite_master WHERE type='index' AND name=?", (name,)
            ).fetchone()
            if row is not None and str(row["tbl_name"]) != table:
                raise MigrationError(
                    f"索引名冲突：{name} 已存在于表 {row['tbl_name']}（期望在 {table}）")
        if not _table_exists(conn, table):
            for name in expected:
                if name not in missing:
                    missing.append(name)
            continue
        actual = _index_snapshot(conn, table, expected)
        for name, (unique, expected_cols) in expected.items():
            got = actual.get(name)
            if got is None:
                missing.append(name)
                continue
            if bool(got["unique"]) != bool(unique) or tuple(got["columns"]) != expected_cols:
                raise MigrationError(
                    f"索引 {name} 定义不符（当前 unique={got['unique']} {got['columns']}，"
                    f"期望 unique={bool(unique)} {list(expected_cols)}）")
    return missing


def _plan_row_updates(conn: sqlite3.Connection) -> list[dict[str, str]]:
    """计算需要回填/重写 biz_key 的行，并预检迁移后的主键与自然键冲突。

    判定与 core ``_migrate_risk_premium_series`` 一致：旧 ``RP_%``、``series_code``
    为空或 ``hs300_fed`` 的行参与归一；其余序列行原样保留（仅参与冲突检查）。
    """
    cols = {c["name"] for c in _columns(conn, RAW_TABLE)}
    has_code = "series_code" in cols
    has_name = "series_name" in cols
    fields = ["biz_key", "trade_date"]
    if has_code:
        fields.append("series_code")
    if has_name:
        fields.append("series_name")
    rows = conn.execute(
        f"SELECT {', '.join(fields)} FROM {RAW_TABLE}").fetchall()

    updates: list[dict[str, str]] = []
    final_keys: set[str] = set()
    final_natural: set[tuple[str, str]] = set()
    dup_keys: list[str] = []
    dup_natural: list[tuple[str, str]] = []

    for row in rows:
        old_key = str(row["biz_key"] or "")
        day = str(row["trade_date"] or "")[:10]
        raw_code = (str(row["series_code"])
                    if has_code and row["series_code"] is not None else None)
        raw_name = (str(row["series_name"])
                    if has_name and row["series_name"] is not None else None)
        candidate = (
            not has_code or not has_name
            or raw_code is None or raw_code == "" or raw_code == DEFAULT_SERIES_CODE
            or old_key.startswith("RP_")
        )
        if candidate:
            if not day:
                raise MigrationError(f"行 {old_key!r} 缺少 trade_date，拒绝迁移")
            code = raw_code if raw_code not in (None, "") else DEFAULT_SERIES_CODE
            name = raw_name if raw_name not in (None, "") else (
                DEFAULT_SERIES_NAME if code == DEFAULT_SERIES_CODE else code)
            new_key = f"EP_{code}_{day.replace('-', '')}"
            final_key, final_code = new_key, code
            needs_update = (
                not has_code or not has_name or raw_code != code
                or raw_name != name or old_key != new_key
            )
            if needs_update:
                updates.append({
                    "old_key": old_key, "new_key": new_key,
                    "series_code": code, "series_name": name,
                })
        else:
            final_key, final_code = old_key, str(raw_code or "")
        if final_key in final_keys:
            dup_keys.append(final_key)
        final_keys.add(final_key)
        nat = (final_code, day)
        if nat in final_natural:
            dup_natural.append(nat)
        final_natural.add(nat)

    if dup_keys:
        raise MigrationError(
            f"迁移后 biz_key 冲突（{len(dup_keys)} 处），拒绝执行：" + ", ".join(dup_keys[:5]))
    if dup_natural:
        sample = ", ".join(f"{c}@{d}" for c, d in dup_natural[:5])
        raise MigrationError(
            f"迁移后 (series_code, trade_date) 重复（{len(dup_natural)} 处），"
            f"无法建唯一索引，拒绝执行：{sample}")
    for u in updates:
        if u["old_key"].startswith(TEMP_KEY_PREFIX):
            raise MigrationError(f"存在保留前缀 biz_key：{u['old_key']}，拒绝执行")
    return updates


def _build_plan(conn: sqlite3.Connection) -> tuple[dict[str, Any], list[dict[str, str]]]:
    _precheck(conn)
    missing_cols = _validate_raw_existing(conn)
    pct_exists = _table_exists(conn, PCT_TABLE)
    _validate_pct_existing(conn)
    missing_indexes = _index_plan(conn)
    updates = _plan_row_updates(conn)
    action = "migrate" if (missing_cols or not pct_exists or missing_indexes or updates) else "noop"
    plan: dict[str, Any] = {
        "action": action,
        "missing_raw_columns": missing_cols,
        "pending_row_updates": len(updates),
        "pct_table_exists": pct_exists,
        "missing_indexes": missing_indexes,
    }
    return plan, updates


def snapshot(conn: sqlite3.Connection) -> dict[str, Any]:
    raw_exists = _table_exists(conn, RAW_TABLE)
    raw_count = (
        int(conn.execute(f"SELECT COUNT(*) AS n FROM {RAW_TABLE}").fetchone()["n"])
        if raw_exists else None
    )
    raw_legacy = 0
    if raw_exists:
        raw_legacy = int(conn.execute(
            f"SELECT COUNT(*) AS n FROM {RAW_TABLE} WHERE biz_key LIKE 'RP_%'"
        ).fetchone()["n"])
    pct_exists = _table_exists(conn, PCT_TABLE)
    pct_count = (
        int(conn.execute(f"SELECT COUNT(*) AS n FROM {PCT_TABLE}").fetchone()["n"])
        if pct_exists else None
    )
    dv_row = conn.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()
    try:
        data_version = int(dv_row["value"]) if dv_row else 0
    except (TypeError, ValueError):
        data_version = 0
    return {
        "raw_exists": raw_exists,
        "raw_columns": [c["name"] for c in _columns(conn, RAW_TABLE)] if raw_exists else [],
        "raw_row_count": raw_count,
        "raw_legacy_rows": raw_legacy,
        "pct_exists": pct_exists,
        "pct_columns": [c["name"] for c in _columns(conn, PCT_TABLE)] if pct_exists else [],
        "pct_row_count": pct_count,
        "data_version": data_version,
    }


def _indexes_ok(conn: sqlite3.Connection, table: str,
                expected: dict[str, tuple[int, tuple[str, ...]]]) -> tuple[bool, list[str]]:
    if not _table_exists(conn, table):
        return False, [f"缺表 {table}"]
    actual = _index_snapshot(conn, table, expected)
    bad: list[str] = []
    for name, (unique, cols) in expected.items():
        got = actual.get(name)
        if got is None:
            bad.append(f"缺 {name}")
        elif bool(got["unique"]) != bool(unique) or tuple(got["columns"]) != cols:
            bad.append(f"{name} 定义不符")
    return not bad, bad


def checks(conn: sqlite3.Connection, *, raw_row_count_before: int | None = None,
           pct_row_count_before: int | None = None) -> list[dict[str, Any]]:
    """结构与数据验收项；给出 before 行数时额外校验迁移未增删任何业务行。"""
    snap = snapshot(conn)
    out: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    raw_cols = _columns(conn, RAW_TABLE) if snap["raw_exists"] else []
    raw_map = {c["name"]: (c["type"], c["notnull"], c["default"], c["pk"]) for c in raw_cols}
    add("raw_columns", raw_map == RAW_COLUMNS,
        f"{len(raw_cols)} 列（期望 16 列：含 series_code / series_name 且类型约束一致）"
        if raw_cols else "无列信息")

    raw_col_set = set(snap["raw_columns"])
    bad_series = 0
    if snap["raw_exists"] and "series_code" in raw_col_set:
        marks = ",".join("?" for _ in ALLOWED_SERIES)
        row = conn.execute(
            f"SELECT COUNT(*) AS n FROM {RAW_TABLE} "
            f"WHERE series_code IS NULL OR TRIM(series_code)='' OR series_code NOT IN ({marks})",
            ALLOWED_SERIES,
        ).fetchone()
        bad_series = int(row["n"])
    elif snap["raw_exists"]:
        # 缺 series_code 列：尚未迁移，已有行全部视为未就绪
        bad_series = int(snap["raw_row_count"] or 0)
    add("raw_series_values", bad_series == 0,
        f"series_code 空值/非法行 {bad_series}（允许 {len(ALLOWED_SERIES)} 序列：{', '.join(ALLOWED_SERIES)}）")

    bad_keys = 0
    legacy = snap["raw_legacy_rows"] or 0
    if snap["raw_exists"] and {"biz_key", "series_code", "trade_date"}.issubset(raw_col_set):
        row = conn.execute(
            f"SELECT COUNT(*) AS n FROM {RAW_TABLE} "
            f"WHERE biz_key != 'EP_' || series_code || '_' || "
            f"replace(substr(trade_date, 1, 10), '-', '')"
        ).fetchone()
        bad_keys = int(row["n"])
    elif snap["raw_exists"]:
        bad_keys = int(snap["raw_row_count"] or 0)
    add("raw_biz_keys", bad_keys == 0 and legacy == 0,
        f"旧 RP_ 行 {legacy}、biz_key 与 EP_{{series}}_{{YYYYMMDD}} 不一致 {bad_keys}")

    ok_raw_idx, bad_raw_idx = _indexes_ok(conn, RAW_TABLE, RAW_INDEXES)
    add("raw_indexes", ok_raw_idx,
        "idxc/uq 索引齐全" if ok_raw_idx else "；".join(bad_raw_idx))

    add("pct_table", snap["pct_exists"],
        f"表 {PCT_TABLE} 已存在" if snap["pct_exists"] else f"缺少表 {PCT_TABLE}")
    pct_cols = _columns(conn, PCT_TABLE) if snap["pct_exists"] else []
    add("pct_columns", _columns_signature(pct_cols) == PCT_EXPECTED_COLUMNS,
        f"{len(pct_cols)} 列（期望 {len(PCT_EXPECTED_COLUMNS)} 列且类型/约束/顺序一致）"
        if pct_cols else "无列信息")
    ok_pct_idx, bad_pct_idx = _indexes_ok(conn, PCT_TABLE, PCT_INDEXES)
    add("pct_indexes", ok_pct_idx,
        "唯一 + 普通索引齐全" if ok_pct_idx else "；".join(bad_pct_idx))

    if raw_row_count_before is not None:
        add("rows_unchanged",
            snap["raw_row_count"] == raw_row_count_before
            and (pct_row_count_before is None or snap["pct_row_count"] == pct_row_count_before),
            f"原始表行数 {raw_row_count_before} -> {snap['raw_row_count']}；"
            f"百分位表 {pct_row_count_before} -> {snap['pct_row_count']}")
    return out


def _backup(db_path: Path, backup_dir: str | None) -> str:
    dest_dir = Path(backup_dir) if backup_dir else db_path.parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = (dest_dir /
            f"market_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}_pre_online_20261221.db")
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
    for col in plan["missing_raw_columns"]:
        lines.append(f"ALTER TABLE {RAW_TABLE} ADD COLUMN {col} TEXT;")
    if plan["missing_raw_columns"]:
        lines.append("")
    lines.extend([
        "-- 旧单序列行回填 hs300_fed（仅改 biz_key / series_code / series_name，不动数值列）",
        f"UPDATE {RAW_TABLE} SET series_code='{DEFAULT_SERIES_CODE}', "
        f"series_name=COALESCE(NULLIF(series_name, ''), '{DEFAULT_SERIES_NAME}') "
        "WHERE series_code IS NULL OR series_code='';",
        f"UPDATE {RAW_TABLE} SET series_name = CASE "
        f"WHEN series_name IS NULL OR series_name='' THEN "
        f"CASE WHEN series_code='{DEFAULT_SERIES_CODE}' THEN '{DEFAULT_SERIES_NAME}' "
        "ELSE series_code END ELSE series_name END "
        "WHERE series_code IS NULL OR series_code='' OR series_code='hs300_fed' "
        "OR biz_key LIKE 'RP_%';",
        f"UPDATE {RAW_TABLE} SET biz_key = 'EP_' || series_code || '_' || "
        "replace(substr(trade_date, 1, 10), '-', '') "
        "WHERE series_code IS NULL OR series_code='' OR series_code='hs300_fed' "
        "OR biz_key LIKE 'RP_%';",
        "",
        "-- 索引",
        *[stmt + ";" for stmt in INDEX_SQL[:2]],
        "",
        "-- 权益溢价百分位派生表（数据处理阶段自算，初始为空）",
        CREATE_PCT_TABLE_SQL.strip() + ";",
        *[stmt + ";" for stmt in INDEX_SQL[2:]],
        "",
        "COMMIT;",
    ])
    return "\n".join(lines) + "\n"


def _apply(conn: sqlite3.Connection, plan: dict[str, Any],
           updates: list[dict[str, str]],
           raw_before: int, pct_before: int | None) -> None:
    try:
        conn.execute("BEGIN IMMEDIATE")
        for col in plan["missing_raw_columns"]:
            conn.execute(f"ALTER TABLE {RAW_TABLE} ADD COLUMN {col} TEXT")
        staged: list[tuple[str, str, str, str]] = []
        for i, u in enumerate(updates):
            old_key, new_key = u["old_key"], u["new_key"]
            if old_key != new_key:
                temp = f"{TEMP_KEY_PREFIX}{i}__{old_key}"
                conn.execute(f"UPDATE {RAW_TABLE} SET biz_key=? WHERE biz_key=?",
                             (temp, old_key))
                where = temp
            else:
                where = old_key
            staged.append((where, new_key, u["series_code"], u["series_name"]))
        for where, new_key, code, name in staged:
            conn.execute(
                f"UPDATE {RAW_TABLE} SET biz_key=?, series_code=?, series_name=? "
                "WHERE biz_key=?", (new_key, code, name, where))
        if not plan["pct_table_exists"]:
            conn.execute(CREATE_PCT_TABLE_SQL)
        for stmt in INDEX_SQL:
            conn.execute(stmt)
        pre = checks(conn, raw_row_count_before=raw_before,
                     pct_row_count_before=pct_before)
        failed = [c for c in pre if not c["ok"]]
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
            _precheck(conn)
            plan, updates = _build_plan(conn)
            before = snapshot(conn)
            mode = ("verify" if args.verify else "print-sql" if args.print_sql
                    else "apply" if args.apply else "dry-run")
            report: dict[str, Any] = {
                "db": str(db),
                "mode": mode,
                **plan,
                "before": before,
            }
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
                    _apply(conn, plan, updates, before["raw_row_count"] or 0,
                           before["pct_row_count"])
                    logger.info("增量执行完成（action=%s，rows=%d，indexes=%s）",
                                plan["action"], len(updates), plan["missing_indexes"])
                after = snapshot(conn)
                report["after"] = after
                report["checks"] = checks(
                    conn,
                    raw_row_count_before=before["raw_row_count"],
                    pct_row_count_before=before["pct_row_count"],
                )
                report["ok"] = all(c["ok"] for c in report["checks"])
                if not report["ok"]:
                    logger.error("变更后校验未通过：%s",
                                 [c for c in report["checks"] if not c["ok"]])
            else:
                report["after"] = None
                report["ok"] = None
                report["plan"] = (
                    f"将补原始表列 {plan['missing_raw_columns']}、回填/重写 {len(updates)} 行、"
                    f"补索引 {plan['missing_indexes']}、"
                    f"{'新建' if not plan['pct_table_exists'] else '校验'} {PCT_TABLE}"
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
