"""指数 ROE_TTM（11 指数）历史回补。

- 复用交易采集实现 ``collectors.trade._collect_index_roe``（韭圈儿 index-valuation metric=roe）；
- 默认回补 11 个指数（万得全A 不采 ROE）：上证指数 / 沪深300 / 科创50 / 创业板指 / 中证红利 /
  中证500 / 科创综指 / 中证1000 / 中证2000 / 纳斯达克100 / 标普500；
- 落 ``trade_index_roe_raw``（幂等 upsert，按 biz_key）；不重算百分位（ROE 不进溢价百分位表）；
- 幂等可重复执行；不清理任何原始观测数据。

用法：
    python3 scripts/backfill/backfill_index_roe.py
    python3 scripts/backfill/backfill_index_roe.py --db database/market_data.db
    python3 scripts/backfill/backfill_index_roe.py --start 2016-01-01 --end 2026-12-31
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import market_data.storage as storage
from market_data.collectors import trade as trade_collector
from market_data.collectors.trade_calendar import last_completed_trade_day


class _NullMonitor:
    run_id = "backfill_index_roe"

    @staticmethod
    def record(**_kw):
        return None


def _default_db(root: Path) -> str:
    cfg_path = root / "config.json"
    if cfg_path.exists():
        try:
            with open(cfg_path, encoding="utf-8") as f:
                return json.load(f)["storage"]["db_path"]
        except (OSError, KeyError, ValueError):
            pass
    return str(root / "database" / "market_data.db")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="回补 11 指数 ROE_TTM 历史")
    ap.add_argument("--db", default=None, help="SQLite 路径，默认取 config.json")
    ap.add_argument("--start", default="2016-01-01", help="开始交易日 YYYY-MM-DD")
    ap.add_argument("--end", default=None,
                    help="结束交易日 YYYY-MM-DD，默认最近一个已结束交易日")
    ap.add_argument("--retries", type=int, default=3)
    args = ap.parse_args(argv)

    db_path = args.db or _default_db(ROOT)
    storage.init_schema(db_path)
    end = args.end or last_completed_trade_day()
    run_id = "backfill_index_roe_" + datetime.now().strftime("%Y%m%d%H%M%S")

    df = trade_collector._collect_index_roe(  # noqa: SLF001 - 回填复用采集实现
        args.start, end, retries=args.retries, retry_interval=2.0,
        monitor=_NullMonitor(),
        collected_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
    )
    if df is not None and not df.empty:
        written = storage.upsert_trade_index_roe(db_path, df, run_id)
        print(f"ROE 写入 {written} 行（区间 {args.start}~{end}），run_id={run_id}")
    else:
        print(f"ROE 采集返回空（区间 {args.start}~{end}），未写入")
        return 1

    conn = storage.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT index_code, index_name, COUNT(*) AS n, MIN(trade_date) AS lo, "
            "MAX(trade_date) AS hi FROM trade_index_roe_raw GROUP BY index_code, index_name "
            "ORDER BY index_code"
        ).fetchall()
        for r in rows:
            print(f"  {r['index_code']:8s} {r['index_name'] or '':10s} {r['n']:5d} 行（{r['lo']} ~ {r['hi']}）")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
