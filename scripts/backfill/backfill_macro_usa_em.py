"""美国宏观历史数据切换为东财口径（RPT_ECONOMICVALUE_USA）的一次性回补。

背景：原美国宏观取自 FRED 指数/日频序列（US_GDP / US_CPI / US_CORE_CPI / US_PPI /
US_NONFARM / US_RATE_UPPER / US_RATE_LOWER），部分序列在 FRED 侧返回 403 且口径为
指数点位；现统一改为东方财富美国经济数据的直接发布值，并以 `US_CORE_PPI_YOY`
（核心 PPI 同比）替代 `US_PPI`，新增 `US_UNEMPLOYMENT_RATE`（美国失业率）。

动作（单事务）：
  1. 删除 `macro_observation` 里旧美国 7 个代码及新代码的所有历史行；
  2. 按东财 8 个 INDICATOR_ID 抓取全历史（2008 年起），过滤未发布空值行、
     归一为 `YYYY-MM`（GDP 季调环比映射到季末月），写回 `macro_observation`；
  3. 校验旧口径行数归零、非美国宏观数据行数不变、每个指标覆盖与最新有效月；
  4. 推进数据版本（看板快照/缓存失效）。

`interface_run` 等监控审计历史不动；派生指标不含美国口径，无需重算。
默认 dry-run 只报告不写库，须显式 `--apply` 才执行。

用法：
    python scripts/backfill/backfill_macro_usa_em.py
    python scripts/backfill/backfill_macro_usa_em.py --apply
    python scripts/backfill/backfill_macro_usa_em.py --apply --backup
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
sys.path.insert(0, str(ROOT))

import market_data.storage as storage
from market_data.collectors.macro_usa_em import (
    US_EM_CODES,
    US_EM_SERIES,
    US_EM_SOURCE,
    US_LEGACY_CODES,
    fetch_us_indicator,
)

logger = logging.getLogger("backfill_macro_usa_em")
ALL_US_CODES = tuple(dict.fromkeys((*US_LEGACY_CODES, *US_EM_CODES)))


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    p = argparse.ArgumentParser(description="美国宏观历史数据切换为东财口径")
    p.add_argument("--db", default=str(ROOT / "database" / "market_data.db"))
    p.add_argument("--apply", action="store_true", help="实际写库；默认 dry-run 只报告")
    p.add_argument("--backup", action="store_true", help="写库前用 SQLite backup API 备份")
    p.add_argument("--backup-dir", default=str(ROOT / "database" / "backup"))
    return p.parse_args(argv)


def _snapshot(db_path: str) -> dict:
    storage.init_schema(db_path)
    with storage.connect(db_path) as conn:
        total = conn.execute("SELECT COUNT(*) AS n FROM macro_observation").fetchone()["n"]
        us_total = conn.execute(
            f"SELECT COUNT(*) AS n FROM macro_observation WHERE code IN ({','.join('?' * len(ALL_US_CODES))})",
            ALL_US_CODES,
        ).fetchone()["n"]
        by_code = {
            str(r["code"]): {"rows": int(r["n"]), "min": r["mn"], "max": r["mx"],
                             "sources": r["sources"]}
            for r in conn.execute(
                f"SELECT code, COUNT(*) AS n, MIN(date) AS mn, MAX(date) AS mx, "
                f"GROUP_CONCAT(DISTINCT source) AS sources FROM macro_observation "
                f"WHERE code IN ({','.join('?' * len(ALL_US_CODES))}) GROUP BY code",
                ALL_US_CODES,
            )
        }
    return {"total_macro_rows": int(total), "us_rows": int(us_total), "by_code": by_code}


def _fetch_all() -> tuple[dict[str, list[dict]], dict[str, str]]:
    """抓取 8 个东财指标全历史，返回 {code: [行...]} 与 {code: 指标 ID}。"""
    out: dict[str, list[dict]] = {}
    ids: dict[str, str] = {}
    stamps = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    for fn_name, (iid, code, name, unit, _gran) in US_EM_SERIES.items():
        df = fetch_us_indicator(iid)
        if df.empty:
            raise RuntimeError(f"东财指标 {fn_name}（{iid}）未取到任何有效数据，终止回补")
        rows = [
            {
                "指标代码": code,
                "指标名称": name,
                "日期": str(r["日期"]),
                "数值": float(r["数值"]),
                "单位": unit,
                "同比(%)": None,
                "环比(%)": None,
                "数据源": US_EM_SOURCE,
                "采集时间": stamps,
            }
            for _, r in df.iterrows()
        ]
        out[code] = rows
        ids[code] = iid
        logger.info("抓取 %-28s %-22s %4d 行 %s ~ %s",
                    fn_name, code, len(rows), rows[0]["日期"], rows[-1]["日期"])
    return out, ids


def _records(all_rows: dict[str, list[dict]], run_id: str) -> list[tuple]:
    records = []
    for rows in all_rows.values():
        for r in rows:
            records.append((
                storage.macro_biz_key(r["指标代码"], r["日期"]), r["指标代码"],
                r["指标名称"], r["日期"], r["数值"], r["单位"],
                None, None, r["数据源"], r["采集时间"], run_id,
            ))
    return records


def _apply(db_path: str, records: list[tuple], run_id: str) -> dict:
    before = _snapshot(db_path)
    placeholders = ",".join("?" * len(ALL_US_CODES))
    with storage.connect(db_path) as conn:
        conn.execute(
            f"DELETE FROM macro_observation WHERE code IN ({placeholders})",
            ALL_US_CODES,
        )
        conn.executemany(
            """
            INSERT INTO macro_observation(
                biz_key, code, name, date, value, unit, yoy_pct, mom_pct,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                name=excluded.name, value=excluded.value, unit=excluded.unit,
                yoy_pct=excluded.yoy_pct, mom_pct=excluded.mom_pct,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id
            """,
            records,
        )
        leftover = conn.execute(
            f"SELECT COUNT(*) AS n FROM macro_observation "
            f"WHERE code IN ({placeholders}) AND source NOT LIKE '%东方财富%'",
            ALL_US_CODES,
        ).fetchone()["n"]
        if leftover:
            raise RuntimeError(f"事务校验失败：仍残留 {leftover} 行非东财口径美国数据")
    storage.touch_data_version(db_path)
    after = _snapshot(db_path)
    return {
        "run_id": run_id,
        "deleted_us_rows": before["us_rows"],
        "inserted_us_rows": len(records),
        "other_macro_rows_before": before["total_macro_rows"] - before["us_rows"],
        "other_macro_rows_after": after["total_macro_rows"] - after["us_rows"],
        "before": before["by_code"],
        "after": after["by_code"],
    }


def _backup(db_path: str, backup_dir: str) -> str:
    dest_dir = Path(backup_dir)
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"market_data_{datetime.now().strftime('%Y%m%d_%H%M%S')}_pre_us_em.db"
    src = sqlite3.connect(db_path)
    dst = sqlite3.connect(str(dest))
    try:
        with dst:
            src.backup(dst)
    finally:
        dst.close()
        src.close()
    return str(dest)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    before = _snapshot(args.db)
    logger.info("迁移前：宏观共 %d 行，美国口径 %d 行", before["total_macro_rows"], before["us_rows"])
    all_rows, ids = _fetch_all()
    plan = {
        "mode": "apply" if args.apply else "dry-run",
        "db": args.db,
        "codes": list(US_EM_CODES),
        "indicator_ids": ids,
        "legacy_codes_to_delete": list(US_LEGACY_CODES),
        "before": before,
        "planned_rows": {code: {"rows": len(rows), "first": rows[0]["日期"],
                                "last": rows[-1]["日期"], "last_value": rows[-1]["数值"]}
                         for code, rows in all_rows.items()},
    }
    if not args.apply:
        print(json.dumps(plan, ensure_ascii=False, indent=2))
        logger.info("dry-run 完成；加 --apply 才会写库")
        return 0

    if args.backup:
        plan["backup"] = _backup(args.db, args.backup_dir)
        logger.info("已备份到 %s", plan["backup"])
    run_id = f"backfill_us_em_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    plan["result"] = _apply(args.db, _records(all_rows, run_id), run_id)
    result = plan["result"]
    if result["other_macro_rows_before"] != result["other_macro_rows_after"]:
        raise RuntimeError("校验失败：非美国宏观数据行数发生变化")
    if len(result["after"]) != len(US_EM_CODES):
        raise RuntimeError("校验失败：新口径指标未全部写入")
    for code in US_EM_CODES:
        info = result["after"][code]
        if info["rows"] < 50 or info["min"] > "2008-03":
            raise RuntimeError(f"校验失败：{code} 历史覆盖不足 {info}")
    print(json.dumps(plan, ensure_ascii=False, indent=2))
    logger.info("迁移完成：删除 %d 行旧口径，写入 %d 行东财全历史",
                result["deleted_us_rows"], result["inserted_us_rows"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
