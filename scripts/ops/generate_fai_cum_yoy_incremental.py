#!/usr/bin/env python3
"""从已回补的本地库导出「固定资产投资额累计增长」离线增量 SQL（线上部署用）。

背景：本轮新增国家统计局「固定资产投资额累计增长 (%)」指标（FAI_CUM_YOY），
图3 依赖该指标的历史数据。线上服务器不保证能直连统计局接口，故把本地已按精确采集
写入并校验过的 318 行全历史导出为**纯 SQL 字面量**，线上 ``sqlite3 <文件>`` 直接执行
即可复现、可比对。

**结构结论：无 DDL 变更**。``macro_observation`` 为通用长表，新增指标只是写入新
``code`` 的行，不新增表/列/索引；本脚本仅导出数据增量（幂等 DELETE + 分批 upsert，
推进 ``meta.data_version`` 让看板快照与派生缓存失效）。

产物 ``scripts/ops/fai_cum_yoy_incremental.sql`` 自带 ``BEGIN IMMEDIATE`` 单事务：
  1. DELETE 仅针对 ``code='FAI_CUM_YOY'``；
  2. 分批多值 ``INSERT ... ON CONFLICT(biz_key) DO UPDATE``（幂等）；
  3. ``meta.data_version +1``。
其他宏观数据、``interface_run``、``new_row_log`` 等一律不动。

用法：
    python3 scripts/ops/generate_fai_cum_yoy_incremental.py
    python3 scripts/ops/generate_fai_cum_yoy_incremental.py --check   # 只校验现有产物是否最新
    python3 scripts/ops/generate_fai_cum_yoy_incremental.py --db /path/market_data.db --out /tmp/x.sql
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "database" / "market_data.db"
DEFAULT_OUT = Path(__file__).resolve().parent / "fai_cum_yoy_incremental.sql"

CODE = "FAI_CUM_YOY"
NAME = "固定资产投资额累计增长"
SOURCE = "国家统计局（akshare 封装）"
EXPECTED_ROWS = 318
BATCH = 200
MACRO_COLUMNS = (
    "biz_key", "code", "name", "date", "value", "unit",
    "yoy_pct", "mom_pct", "source", "collected_at", "run_id",
)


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
        return [
            tuple(r[c] for c in MACRO_COLUMNS)
            for r in conn.execute(
                f"SELECT {','.join(MACRO_COLUMNS)} FROM macro_observation "
                "WHERE code=? ORDER BY date",
                (CODE,),
            )
        ]
    finally:
        conn.close()


def build_sql(rows: list[tuple]) -> str:
    if len(rows) != EXPECTED_ROWS:
        raise SystemExit(f"源库 {CODE} 行数 {len(rows)} != 预期 {EXPECTED_ROWS}，拒绝生成")
    bad = [r for r in rows if r[1] != CODE or r[2] != NAME
           or r[5] != "%" or r[8] != SOURCE or r[3] is None or r[4] is None]
    if bad:
        raise SystemExit(f"源库 {CODE} 存在异常行（名称/单位/来源/日期/数值不符），拒绝生成：{len(bad)}")
    dates = [str(r[3]) for r in rows]
    if dates != sorted(dates) or len(set(dates)) != len(dates):
        raise SystemExit("源库日期未严格递增/存在重复，拒绝生成")

    lines = [
        "-- 2026-12-23 线上增量变更（数据）：国家统计局「固定资产投资额累计增长 (%)」全历史。",
        "-- 由 scripts/ops/generate_fai_cum_yoy_incremental.py 从已回补本地库导出；纯字面量、无需联网。",
        f"-- 共 {len(rows)} 行 / 1 个指标 {CODE}；区间 {dates[0]} ~ {dates[-1]}；来源：{SOURCE}。",
        "--",
        "-- 适用范围：线上代码已含 nbs_fai_cum_yoy 接口与图3 fai_investment，仅缺该指标历史数据。",
        "-- 结构结论：无 DDL 变更（macro_observation 为通用长表，不新增表/列/索引）。",
        "-- 幂等：可重复执行（DELETE + ON CONFLICT upsert），事务内任一步失败整体回滚。",
        "-- 执行后 meta.data_version +1，看板快照与派生缓存自动失效。",
        "--",
        "-- 用法：sqlite3 database/market_data.db < scripts/ops/fai_cum_yoy_incremental.sql",
        "--   或：python3 scripts/ops/migrate_online_20261223.py --apply（含结构校验与前后校验）",
        "",
        "BEGIN IMMEDIATE;",
        "",
        f"DELETE FROM macro_observation WHERE code = '{CODE}';",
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
    ]
    return "\n".join(lines) + "\n"


def main() -> None:
    p = argparse.ArgumentParser(description="导出固定资产投资额累计增长离线增量 SQL")
    p.add_argument("--db", default=str(DEFAULT_DB), help="源 SQLite 主库路径")
    p.add_argument("--out", default=str(DEFAULT_OUT), help="输出 SQL 路径")
    p.add_argument("--check", action="store_true", help="只校验现有产物是否最新，不写文件")
    args = p.parse_args()

    expected = build_sql(_rows(Path(args.db)))
    out = Path(args.out)
    if args.check:
        actual = out.read_text(encoding="utf-8") if out.is_file() else ""
        if actual != expected:
            raise SystemExit(f"产物不是最新或不存在：{out}（重新运行本脚本生成）")
        print(f"OK: {out} 与源库一致（{len(_rows(Path(args.db)))} 行）")
        return
    out.write_text(expected, encoding="utf-8")
    print(f"已生成 {out}（{len(_rows(Path(args.db)))} 行）")


if __name__ == "__main__":
    main()
