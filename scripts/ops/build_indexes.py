#!/usr/bin/env python3
"""为数据库补齐查询索引并更新统计信息。

索引定义集中在 `storage.init_schema()`，本脚本只是把它在现有库上执行一遍，
再跑 `ANALYZE` 让查询规划器拿到真实的选择性统计，最后输出索引清单与体积。

用法：
    python3.11 scripts/ops/build_indexes.py                     # 用 config.json 里的库
    python3.11 scripts/ops/build_indexes.py --db data/market_data.db
    python3.11 scripts/ops/build_indexes.py --explain           # 附带关键查询执行计划

设计说明：
- 全部 `CREATE INDEX IF NOT EXISTS`，可重复执行，不会改动任何业务数据。
- 采用日期优先 `(date, code)` 与代码优先 `(code, date)` 双索引：
  业务既有「按代码取单标的全部历史」，也有「按时间窗取全市场」，单一顺序无法兼顾。
- WAL 模式下建索引会写日志，容器运行时执行也没问题；数据量大时建议在采集空档执行。
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import storage  # noqa: E402

# 供 --explain 使用的典型查询，覆盖列表分页、时间窗计数、监控筛选三条主路径
EXPLAIN_QUERIES = {
    "ETF 时间窗+分页": (
        "SELECT code, trade_date, shares FROM etf_observation "
        "WHERE trade_date>=? AND trade_date<=? "
        "ORDER BY code ASC, trade_date DESC LIMIT 50 OFFSET 0",
        ("2026-01-01", "2026-12-31"),
    ),
    "ETF 时间窗计数": (
        "SELECT COUNT(*) FROM etf_observation WHERE trade_date>=?",
        ("2026-01-01",),
    ),
    "指数 时间窗+分页": (
        "SELECT code, trade_date, close FROM index_observation "
        "WHERE trade_date>=? ORDER BY code ASC, trade_date DESC LIMIT 50",
        ("2026-01-01",),
    ),
    "指数 去重交易日": (
        "SELECT DISTINCT trade_date FROM index_observation ORDER BY trade_date",
        (),
    ),
    "宏观 按run_id反查": (
        "SELECT DISTINCT code, substr(date,1,7) FROM macro_observation WHERE run_id=?",
        ("demo",),
    ),
    "监控 按日+时间排序": (
        "SELECT * FROM interface_run WHERE run_date=? ORDER BY run_time DESC",
        ("2026-11-27",),
    ),
    "快照 按日取全市场": (
        "SELECT code, name, pct_change FROM trade_snapshot_raw "
        "WHERE trade_date=? ORDER BY code",
        ("2026-11-27",),
    ),
}


# 已被复合索引完全覆盖的旧单列索引：首列相同即可覆盖等值/范围查找，留着只会拖慢写入
REDUNDANT_INDEXES = ("idx_run_date", "idx_tsnap_date")


def _default_db() -> str:
    """与业务一致：复用 storage.db_path，避免这里再猜一遍路径规则。"""
    import json

    cfg_path = ROOT / "config.json"
    cfg = {}
    if cfg_path.exists():
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    return str(storage.db_path(cfg, ROOT))


def _index_report(conn: sqlite3.Connection) -> list[tuple[str, str, str]]:
    """返回 (表名, 索引名, 列清单)。"""
    out = []
    for tbl, name in conn.execute(
        "SELECT tbl_name, name FROM sqlite_master WHERE type='index' "
        "AND name NOT LIKE 'sqlite_%' ORDER BY tbl_name, name"
    ).fetchall():
        cols = [r[2] for r in conn.execute(f'PRAGMA index_info("{name}")')]
        out.append((tbl, name, ", ".join(c for c in cols if c)))
    return out


def _dbstat(conn: sqlite3.Connection) -> dict[str, int]:
    """按对象统计占用页数；dbstat 虚拟表不可用时返回空字典。"""
    try:
        rows = conn.execute(
            "SELECT name, SUM(pgsize) FROM dbstat GROUP BY name"
        ).fetchall()
    except sqlite3.OperationalError:
        return {}
    return {str(r[0]): int(r[1]) for r in rows}


def main() -> int:
    ap = argparse.ArgumentParser(description="补齐数据库索引并更新统计信息")
    ap.add_argument("--db", default=None, help="数据库路径，默认读 config.json")
    ap.add_argument("--explain", action="store_true", help="输出关键查询的执行计划")
    ap.add_argument("--skip-analyze", action="store_true", help="跳过 ANALYZE")
    args = ap.parse_args()

    db = args.db or _default_db()
    if not Path(db).exists():
        print(f"数据库不存在：{db}")
        return 1

    print(f"目标库：{db}")
    before = Path(db).stat().st_size
    t0 = time.time()

    storage.init_schema(db)  # 幂等：补齐 storage.py 中定义的全部索引

    with storage.connect(db) as conn:
        conn.execute("PRAGMA busy_timeout=60000")
        for name in REDUNDANT_INDEXES:
            if conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='index' AND name=?", (name,)
            ).fetchone():
                conn.execute(f'DROP INDEX "{name}"')
                print(f"已移除被复合索引覆盖的冗余索引：{name}")
        if not args.skip_analyze:
            conn.execute("ANALYZE")
        exists = conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE name='dbstat'"
        ).fetchone()[0]
        if not exists:
            try:
                conn.execute("CREATE VIRTUAL TABLE temp.dbstat USING dbstat")
            except sqlite3.OperationalError:
                pass
        stats = _dbstat(conn)
        indexes = _index_report(conn)

    elapsed = time.time() - t0
    print(f"完成，用时 {elapsed:.1f}s\n")

    print(f"=== 索引清单（共 {len(indexes)} 个）===")
    width = max((len(n) for _, n, _ in indexes), default=10)
    for tbl, name, cols in indexes:
        print(f"  {tbl:<26} {name:<{width}}  ({cols})")

    if stats:
        idx_bytes = sum(v for k, v in stats.items() if k in {n for _, n, _ in indexes})
        print(f"\n=== 体积 ===")
        print(f"  数据库文件：{Path(db).stat().st_size / 1048576:.1f} MB")
        print(f"  索引合计：  {idx_bytes / 1048576:.1f} MB")

    if args.explain:
        print("\n=== 关键查询执行计划 ===")
        with storage.connect(db) as conn:
            for label, (sql, params) in EXPLAIN_QUERIES.items():
                print(f"\n[{label}]")
                for row in conn.execute("EXPLAIN QUERY PLAN " + sql, params):
                    print("   ", row[-1])

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
