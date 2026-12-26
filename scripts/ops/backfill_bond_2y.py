"""回填中美 2 年期国债收益率到 ``trade_bond_yield_raw`` 与 ``trade_observation``（2006 起）。

国债收益率新增 2 年期（``cn_2y`` / ``us_2y``）：中债曲线 ``bond_china_yield`` 无 2 年列，
两列统一由东方财富 ``bond_zh_us_yield_em``（中美两国国债收益率，含 2 年期）提供。
本脚本按现有交易日一次性回填 2 年期，不改动既有 1/5/10/30 年列、不新增交易日、不删除行；
默认只回填 2006-01-01 及以后（与现有债券表起点一致，不向前扩展历史）。

幂等：按 ``trade_date`` 逐列更新，值相同不写；仅当有实际变更时推进 ``meta.data_version``（看板缓存失效）。
用法::

    python3 scripts/ops/backfill_bond_2y.py --db database/market_data.db [--start 2006-01-01] [--end ...] [--dry-run]
"""
from __future__ import annotations

import argparse
import math
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

DEFAULT_DB = ROOT / "database" / "market_data.db"
DEFAULT_START = "2006-01-01"
SOURCE_COL_CN = "中国国债收益率2年"
SOURCE_COL_US = "美国国债收益率2年"


def _num(value) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(out) or math.isinf(out):
        return None
    return round(out, 4)


def fetch_two_year_values(start: str = DEFAULT_START,
                          end: str | None = None) -> dict[str, tuple[float | None, float | None]]:
    """抓取东财中美 2 年期国债收益率 → {YYYY-MM-DD: (cn_2y, us_2y)}（缺值留 None）。"""
    import akshare as ak

    df = ak.bond_zh_us_yield_em(start_date="19900101")
    out: dict[str, tuple[float | None, float | None]] = {}
    if df is None or getattr(df, "empty", True):
        return out
    for _, r in df.iterrows():
        day = str(r.get("日期"))[:10]
        if len(day) != 10 or day < start or (end and day > end):
            continue
        cn = _num(r.get(SOURCE_COL_CN))
        us = _num(r.get(SOURCE_COL_US))
        if cn is None and us is None:
            continue
        out[day] = (cn, us)
    return out


def _set_col(conn, table: str, col: str, day: str, value: float | None) -> int:
    """仅当新值非空且与库内不同才更新该列；返回被更新的行数。"""
    if value is None:
        return 0
    cur = conn.execute(
        f"UPDATE {table} SET {col}=? "
        f"WHERE trade_date=? AND ({col} IS NULL OR {col}<>?)",
        (value, day, value),
    )
    return int(cur.rowcount or 0)


def backfill(db_path: str | Path, values: dict[str, tuple[float | None, float | None]],
             end: str | None = None) -> dict:
    """把 {trade_date: (cn_2y, us_2y)} 幂等写入两表（仅已存在日期、仅 2 年两列）。"""
    from market_data.storage import bump_data_version, connect, init_schema

    init_schema(db_path)
    stats: dict[str, Any] = {
        "raw_matched": 0, "raw_updated": 0,
        "obs_matched": 0, "obs_updated": 0,
        "raw_missing": 0, "version": None,
    }
    with connect(db_path) as conn:
        raw_dates = {str(r[0])[:10] for r in conn.execute(
            "SELECT trade_date FROM trade_bond_yield_raw")}
        obs_dates = {str(r[0])[:10] for r in conn.execute(
            "SELECT trade_date FROM trade_observation")}
        changed = 0
        for day in sorted(values):
            if end and day > end:
                continue
            cn, us = values[day]
            if day in raw_dates:
                stats["raw_matched"] += 1
                n = _set_col(conn, "trade_bond_yield_raw", "cn_2y", day, cn)
                n += _set_col(conn, "trade_bond_yield_raw", "us_2y", day, us)
                stats["raw_updated"] += 1 if n else 0
                changed += n
            if day in obs_dates:
                stats["obs_matched"] += 1
                n = _set_col(conn, "trade_observation", "cn_2y", day, cn)
                n += _set_col(conn, "trade_observation", "us_2y", day, us)
                stats["obs_updated"] += 1 if n else 0
                changed += n
        stats["raw_missing"] = len([d for d in values if d not in raw_dates])
        if changed:
            stats["version"] = bump_data_version(conn)
    return stats


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    ap.add_argument("--start", default=DEFAULT_START, help="回填起始日（默认 2006-01-01）")
    ap.add_argument("--end", default=None, help="回填结束日（可选）")
    ap.add_argument("--dry-run", action="store_true", help="只抓取统计，不写库")
    args = ap.parse_args(argv)

    vals = fetch_two_year_values(args.start, args.end)
    print(f"东财 2 年期国债收益率：{len(vals)} 个交易日（{args.start} 起"
          f"{' 至 ' + args.end if args.end else ''}）")
    if args.dry_run:
        sample = [(d, vals[d]) for d in sorted(vals)[-3:]]
        print("dry-run 样本（最后 3 日）：", sample)
        return 0
    stats = backfill(args.db, vals, args.end)
    print("回填完成：", stats)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
