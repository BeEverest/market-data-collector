#!/usr/bin/env python3
"""2026-12-19 线上数据库增量变更（统一入口）：结构 + 美国宏观口径数据。

线上基线：最近一天（2026-12-18 18:33 起）的代码从未部署，库里既没有股指期货两张
原始表，也仍是 FRED 口径的 7 个美国宏观代码。本脚本按「先改库、再上线」的运维顺序，
把两段幂等增量串成一条命令，并在前后做校验：

  阶段 1 结构增量：复用 ``migrate_index_futures_schema.py`` 的自动判定
      （create / rebuild / ensure / noop），建两张标准 18 列表、3 个索引、1 个触发器；
  阶段 2 数据增量：执行离线 SQL ``macro_usa_em_incremental.sql``
      （9 个美国口径代码 DELETE + 东财 8 指标 1507 行 ON CONFLICT upsert + data_version +1）；
  阶段 3 校验：非美国宏观行数不变、旧口径归零、8 指标覆盖 2008 起、结构对象齐全、
      data_version 已推进。

数据增量是**离线字面量 SQL**（由已迁移的本地库导出），线上无需访问东财接口，不受
出口限流影响；结构与数据各自单事务，任一步失败不产生半写入状态，可重复执行。

用法：
    python3 scripts/ops/migrate_online_20261219.py                 # dry-run（默认）
    python3 scripts/ops/migrate_online_20261219.py --apply --backup
    python3 scripts/ops/migrate_online_20261219.py --verify        # 只读验收，退出码即结论
    python3 scripts/ops/migrate_online_20261219.py --apply --only schema
    python3 scripts/ops/migrate_online_20261219.py --apply --only data
    python3 scripts/ops/migrate_online_20261219.py --print-sql     # 打印将执行的两段 SQL

容器内：
    docker exec market-data-collector python scripts/ops/migrate_online_20261219.py --dry-run
    docker exec market-data-collector python scripts/ops/migrate_online_20261219.py --apply --backup
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

_HERE = Path(__file__).resolve().parent
ROOT = _HERE.parents[1]
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import migrate_index_futures_schema as mig  # noqa: E402
from market_data.collectors.macro_usa_em import US_EM_CODES, US_LEGACY_CODES  # noqa: E402

DEFAULT_DB = ROOT / "database" / "market_data.db"
DATA_SQL = _HERE / "macro_usa_em_incremental.sql"
SCHEMA_SQL = _HERE / "migrate_index_futures_schema.sql"
ALL_US_CODES = tuple(dict.fromkeys((*US_LEGACY_CODES, *US_EM_CODES)))
EXPECTED_OBJECTS = {
    "table": ("trade_index_futures_raw", "trade_index_futures_contract_raw"),
    "index": ("idx_tif_date", "idx_tifc_contract_date", "idx_tifc_date"),
    "trigger": ("trg_tif_new_row",),
}

logger = logging.getLogger("migrate_online_20261219")


class MigrationError(RuntimeError):
    """增量变更的前置条件或变更后校验不满足。"""


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="2026-12-19 线上数据库增量变更（结构 + 美国宏观口径）")
    p.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 主库路径")
    mode = p.add_mutually_exclusive_group()
    mode.add_argument("--apply", action="store_true", help="真正执行变更（默认 dry-run）")
    mode.add_argument("--dry-run", action="store_true", help="只检查并打印计划，不改库（默认）")
    mode.add_argument("--verify", action="store_true", help="只读验收，不修改任何数据")
    mode.add_argument("--print-sql", action="store_true", help="打印两段将执行的 SQL 后退出")
    p.add_argument("--only", choices=("all", "schema", "data"), default="all",
                   help="只执行某一段增量（默认 all）")
    p.add_argument("--backup", action="store_true", help="变更前用 SQLite backup API 备份")
    p.add_argument("--backup-dir", default=None, help="备份目录，默认与库文件同目录")
    return p.parse_args(argv)


def _connect(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(path), timeout=30, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=30000")
    return conn


def _sql_text() -> str:
    if not DATA_SQL.is_file():
        raise MigrationError(f"离线数据增量 SQL 缺失：{DATA_SQL}")
    sql = DATA_SQL.read_text(encoding="utf-8")
    if "BEGIN IMMEDIATE;" not in sql or not sql.rstrip().endswith("COMMIT;"):
        raise MigrationError(f"离线数据增量 SQL 不是单事务文件：{DATA_SQL}")
    return sql


def _expected_rows(sql: str) -> int:
    m = re.search(r"^-- 共 (\d+) 行", sql, re.M)
    if not m:
        raise MigrationError("离线数据增量 SQL 缺少行数标注，无法校验覆盖")
    return int(m.group(1))


def snapshot(conn: sqlite3.Connection) -> dict:
    """只读取变更前后需要对比的全部状态。"""
    placeholders = ",".join("?" * len(ALL_US_CODES))
    total = int(conn.execute("SELECT COUNT(*) AS n FROM macro_observation").fetchone()["n"])
    us_by_code = {
        str(r["code"]): {"rows": int(r["n"]), "min": r["mn"], "max": r["mx"],
                         "sources": r["sources"]}
        for r in conn.execute(
            f"SELECT code, COUNT(*) AS n, MIN(date) AS mn, MAX(date) AS mx, "
            f"GROUP_CONCAT(DISTINCT source) AS sources FROM macro_observation "
            f"WHERE code IN ({placeholders}) GROUP BY code",
            ALL_US_CODES,
        )
    }
    us_rows = sum(info["rows"] for info in us_by_code.values())
    legacy = int(conn.execute(
        f"SELECT COUNT(*) AS n FROM macro_observation "
        f"WHERE code IN ({placeholders}) AND source NOT LIKE '%东方财富%'",
        ALL_US_CODES,
    ).fetchone()["n"])
    row = conn.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()
    objects = {
        kind: sorted(str(r["name"]) for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type=?", (kind,)) if r["name"] in names)
        for kind, names in EXPECTED_OBJECTS.items()
    }
    cols = [str(r["name"]) for r in conn.execute("PRAGMA table_info(trade_index_futures_raw)")]
    return {
        "total_macro_rows": total,
        "us_rows": us_rows,
        "other_macro_rows": total - us_rows,
        "us_by_code": us_by_code,
        "non_em_rows": legacy,
        "data_version": int(row["value"]) if row else 0,
        "schema_objects": objects,
        "index_futures_columns": cols,
    }


def checks(conn: sqlite3.Connection, *, expected_rows: int,
           other_macro_rows: int | None = None) -> list[dict]:
    """验收项；other_macro_rows 给出时额外校验非美国宏观数据未被触碰。"""
    snap = snapshot(conn)
    out: list[dict] = []

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    missing = {kind: sorted(set(names) - set(snap["schema_objects"][kind]))
               for kind, names in EXPECTED_OBJECTS.items()}
    missing = {k: v for k, v in missing.items() if v}
    add("schema_objects", not missing,
        "两张表/3 索引/1 触发器齐全" if not missing else f"缺少对象：{missing}")
    cols = snap["index_futures_columns"]
    add("index_futures_columns", cols == mig.NEW_COLUMN_NAMES,
        f"主力表 {len(cols)} 列" + ("" if cols == mig.NEW_COLUMN_NAMES else "，非标准 18 列"))
    codes = set(snap["us_by_code"])
    add("us_codes", codes == set(US_EM_CODES),
        f"{len(codes)} 个东财口径指标" if codes == set(US_EM_CODES)
        else f"口径代码不符：多 {sorted(codes - set(US_EM_CODES))} / 缺 {sorted(set(US_EM_CODES) - codes)}")
    add("us_rows", snap["us_rows"] == expected_rows,
        f"美国口径 {snap['us_rows']} 行（预期 {expected_rows}）")
    add("us_source", snap["non_em_rows"] == 0,
        f"非东财口径残留 {snap['non_em_rows']} 行")
    bad = [f"{c}:{info['rows']}行/{info['min']}"
           for c, info in snap["us_by_code"].items()
           if info["rows"] < 50 or info["min"] > "2008-03"]
    add("us_coverage", not bad, "8 指标均覆盖 2008 起" if not bad else f"覆盖不足：{bad}")
    add("data_version", snap["data_version"] > 0,
        f"data_version={snap['data_version']}")
    if other_macro_rows is not None:
        add("other_macro_unchanged", snap["other_macro_rows"] == other_macro_rows,
            f"非美国宏观 {other_macro_rows} -> {snap['other_macro_rows']} 行")
    return out


def _backup(db_path: Path, backup_dir: str | None) -> str:
    dest_dir = Path(backup_dir) if backup_dir else db_path.parent
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"market_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}_pre_online_20261219.db"
    src = sqlite3.connect(str(db_path))
    dst = sqlite3.connect(str(dest))
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(dest)


def _precheck(conn: sqlite3.Connection) -> None:
    names = {str(r["name"]) for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table'")}
    required = {"macro_observation", "meta", "new_row_log"}
    lack = sorted(required - names)
    if lack:
        raise MigrationError(f"目标库缺少基础表，不像是线上生产库：{lack}")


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
        expected_rows = _expected_rows(sql)
        conn = _connect(db)
        try:
            _precheck(conn)
            before = snapshot(conn)
            report: dict = {
                "db": str(db),
                "mode": "verify" if args.verify else ("print-sql" if args.print_sql
                                                     else "apply" if args.apply else "dry-run"),
                "only": args.only,
                "data_sql": str(DATA_SQL),
                "data_sql_sha256": hashlib.sha256(sql.encode("utf-8")).hexdigest(),
                "expected_us_rows": expected_rows,
                "before": before,
            }
            if args.print_sql:
                schema_sql = SCHEMA_SQL.read_text(encoding="utf-8") if SCHEMA_SQL.is_file() else ""
                print("=== 阶段 1 结构增量（DDL，幂等）===\n" + schema_sql)
                print("=== 阶段 2 数据增量（离线 SQL，单事务）===\n" + sql)
                return 0
            if args.verify:
                report["checks"] = checks(conn, expected_rows=expected_rows)
                report["ok"] = all(c["ok"] for c in report["checks"])
                print(json.dumps(report, ensure_ascii=False, indent=2))
                return 0 if report["ok"] else 1

            # 阶段 1：结构增量（自动判定 create / rebuild / ensure / noop）
            if args.only in ("all", "schema"):
                schema = mig.migrate(db, apply=args.apply, backup=False, backup_dir=None)
                report["schema"] = schema
            # 阶段 2：数据增量（离线字面量，单事务；DDL 已先行完成）
            report["data"] = {
                "file": str(DATA_SQL),
                "planned_rows": expected_rows,
                "execute": args.apply and args.only in ("all", "data"),
            }
            if args.apply:
                if args.backup:
                    report["backup"] = _backup(db, args.backup_dir)
                    logger.info("已备份：%s", report["backup"])
                if args.only in ("all", "data"):
                    conn.executescript(sql)
                    logger.info("数据增量执行完成（%d 行东财口径）", expected_rows)
                report["after"] = snapshot(conn)
                report["checks"] = checks(
                    conn, expected_rows=expected_rows,
                    other_macro_rows=before["other_macro_rows"] if args.only in ("all", "data") else None,
                )
                # 分段执行时只校验该段负责的对象，不要求另一段也已完成
                schema_checks = {"schema_objects", "index_futures_columns"}
                if args.only == "schema":
                    report["checks"] = [c for c in report["checks"]
                                        if c["name"] in schema_checks]
                elif args.only == "data":
                    report["checks"] = [c for c in report["checks"]
                                        if c["name"] not in schema_checks]
                report["ok"] = all(c["ok"] for c in report["checks"])
                if not report["ok"]:
                    logger.error("变更后校验未通过：%s",
                                 [c for c in report["checks"] if not c["ok"]])
            else:
                report["ok"] = None
                logger.info("dry-run 完成；加 --apply 才会写库")
            print(json.dumps(report, ensure_ascii=False, indent=2))
            return 0 if report["ok"] is not False else 1
        finally:
            conn.close()
    except (MigrationError, mig.MigrationError, sqlite3.Error, OSError) as exc:
        logger.error("线上增量变更失败：%s", exc)
        return 1


if __name__ == "__main__":
    raise SystemExit(run())
