#!/usr/bin/env python3
"""从已迁移的本地库导出「美国宏观东财口径」离线增量 SQL（线上部署用）。

背景：线上库仍是旧 FRED 口径（7 个 US_* 代码），且线上服务器不保证能直连东财
数据中心（限流 / 出口策略）。所以口径切换不走线上实时抓取，而是把本地已按
``scripts/backfill/backfill_macro_usa_em.py`` 迁移并校验过的 8 个指标全历史
导出为**纯 SQL 字面量**，线上 ``sqlite3 <文件>`` 直接执行即可，结果可复现、可比对。

产物 ``scripts/ops/macro_usa_em_incremental.sql`` 自带 ``BEGIN IMMEDIATE`` 单事务：
  1. DELETE 仅针对 9 个美国口径代码（7 个旧 FRED + 8 个新东财的并集）；
  2. 分批多值 INSERT ... ON CONFLICT(biz_key) DO UPDATE（幂等）；
  3. meta.data_version +1（让看板快照 / 缓存失效）。
其他宏观数据、``interface_run``、``new_row_log`` 等一律不动。

用法：
    python3 scripts/ops/generate_macro_usa_em_incremental.py
    python3 scripts/ops/generate_macro_usa_em_incremental.py --check   # 只校验现有产物是否最新
    python3 scripts/ops/generate_macro_usa_em_incremental.py --db /path/market_data.db --out /tmp/x.sql
"""
from __future__ import annotations

import argparse
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_HERE = Path(__file__).resolve().parent
if str(_HERE) not in sys.path:
    sys.path.insert(0, str(_HERE))

from usa_macro_meta import US_EM_CODES, US_EM_SOURCE, US_LEGACY_CODES  # noqa: E402

BATCH = 200
MACRO_COLUMNS = (
    "biz_key", "code", "name", "date", "value", "unit",
    "yoy_pct", "mom_pct", "source", "collected_at", "run_id",
)
ALL_US_CODES = tuple(dict.fromkeys((*US_LEGACY_CODES, *US_EM_CODES)))


def _lit(value: object) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, (int, float)):
        return repr(value)
    return "'" + str(value).replace("'", "''") + "'"


def _rows(db: Path) -> list[tuple]:
    if not db.is_file():
        raise SystemExit(f"数据库不存在：{db}")
    conn = sqlite3.connect(str(db))
    conn.row_factory = sqlite3.Row
    try:
        placeholders = ",".join("?" * len(ALL_US_CODES))
        return [
            tuple(r[c] for c in MACRO_COLUMNS)
            for r in conn.execute(
                f"SELECT {','.join(MACRO_COLUMNS)} FROM macro_observation "
                f"WHERE code IN ({placeholders}) ORDER BY code, date",
                ALL_US_CODES,
            )
        ]
    finally:
        conn.close()


def build_sql(rows: list[tuple]) -> str:
    codes_by_row = {str(r[1]) for r in rows}
    missing = [c for c in US_EM_CODES if c not in codes_by_row]
    if missing:
        raise SystemExit(f"源库缺少新口径指标，拒绝生成：{missing}")
    bad_source = [str(r[1]) for r in rows if r[8] != US_EM_SOURCE]
    if bad_source:
        raise SystemExit(f"源库存在非东财口径美国数据，拒绝生成：{sorted(set(bad_source))}")

    by_code: dict[str, dict] = {}
    for r in rows:
        info = by_code.setdefault(str(r[1]), {"rows": 0, "min": str(r[3]), "max": str(r[3])})
        info["rows"] += 1
        info["min"] = min(info["min"], str(r[3]))
        info["max"] = max(info["max"], str(r[3]))

    lines = [
        "-- 2026-12-19 线上增量变更（数据）：美国宏观口径切换为东方财富 RPT_ECONOMICVALUE_USA。",
        "-- 由 scripts/ops/generate_macro_usa_em_incremental.py 从已迁移库导出；纯字面量、无需联网。",
        f"-- 共 {len(rows)} 行 / {len(US_EM_CODES)} 个指标；源口径：{US_EM_SOURCE}。",
    ]
    for code in US_EM_CODES:
        info = by_code[code]
        lines.append(f"--   {code}: {info['rows']} 行 {info['min']} ~ {info['max']}")
    lines += [
        "--",
        "-- 适用范围：线上库仍为旧 FRED 口径（7 个 US_* 代码），且无 em_usa_* 采集接口。",
        "-- 只删除下列美国口径代码的历史行；其他宏观数据与监控/流水表不动。",
        "-- 幂等：可重复执行（DELETE + ON CONFLICT upsert），事务内任一步失败整体回滚。",
        "-- 执行后 meta.data_version +1，看板快照与派生缓存自动失效。",
        "--",
        "-- 用法：sqlite3 database/market_data.db < scripts/ops/macro_usa_em_incremental.sql",
        "--   或：python3 scripts/ops/migrate_online_20261219.py --apply（含结构增量与前后校验）",
        "",
        "BEGIN IMMEDIATE;",
        "",
        "DELETE FROM macro_observation WHERE code IN (",
        "    " + ", ".join(_lit(c) for c in ALL_US_CODES),
        ");",
        "",
    ]
    cols = ",".join(MACRO_COLUMNS)
    update = ",".join(f"{c}=excluded.{c}" for c in MACRO_COLUMNS if c != "biz_key")
    for start in range(0, len(rows), BATCH):
        chunk = rows[start:start + BATCH]
        lines.append(f"INSERT INTO macro_observation({cols}) VALUES")
        for idx, r in enumerate(chunk):
            tail = "," if idx < len(chunk) - 1 else ""
            lines.append("    (" + ",".join(_lit(v) for v in r) + ")" + tail)
        lines.append(f"ON CONFLICT(biz_key) DO UPDATE SET {update};")
        lines.append("")
    lines += [
        "INSERT INTO meta(key, value) VALUES('data_version', '0')",
        "    ON CONFLICT(key) DO NOTHING;",
        "UPDATE meta SET value = CAST(COALESCE(value,'0') AS INTEGER) + 1",
        "    WHERE key='data_version';",
        "",
        "COMMIT;",
        "",
    ]
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="导出美国宏观东财口径离线增量 SQL")
    p.add_argument("--db", default=str(ROOT / "database" / "market_data.db"))
    p.add_argument("--out", default=str(Path(__file__).with_name("macro_usa_em_incremental.sql")))
    p.add_argument("--check", action="store_true", help="只对比现有产物是否与源库一致")
    args = p.parse_args(argv)
    rows = _rows(Path(args.db))
    sql = build_sql(rows)
    out = Path(args.out)
    if args.check:
        current = out.read_text(encoding="utf-8") if out.is_file() else ""
        if current != sql:
            print(f"产物不是最新：{out}（源库 {len(rows)} 行）")
            return 1
        print(f"产物已是最新：{out}（{len(rows)} 行 / {len(US_EM_CODES)} 指标）")
        return 0
    out.write_text(sql, encoding="utf-8")
    print(f"已生成 {out}：{len(rows)} 行 / {len(US_EM_CODES)} 指标 / {out.stat().st_size} 字节")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
