"""中证红利权益溢价序列历史回补：采集 csi_dividend_fed / csi_dividend_yield，
派生 csi_dividend 并重算 6 窗口百分位（7 序列）。

- 复用交易采集实现 ``collectors.trade._collect_risk_premium``；
- 仅落库 csi_dividend_fed / csi_dividend_yield 两采集序列，不覆盖已有 4 序列；
- 默认随后调用 ``recompute_trade_premium_percentiles(full=True)``：派生中证红利股息
  溢价率（股息率 − 当日 cn_10y）写入现有原始表，并按 7 序列全量重建百分位表；
- 幂等可重复执行；不清理任何原始观测数据。

用法（容器内）：
    docker compose exec market-data python scripts/backfill/backfill_premium_csi.py
    python3.11 scripts/backfill/backfill_premium_csi.py --db database/market_data.db
    python3.11 scripts/backfill/backfill_premium_csi.py --start 2016-12-21 --no-recompute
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
from market_data.premium_series import (
    CSI_DIVIDEND_FED_CODE,
    CSI_DIVIDEND_PREMIUM_CODE,
    CSI_DIVIDEND_YIELD_CODE,
)
from market_data.processors.trade import recompute_trade_premium_percentiles

TARGET_CODES = (CSI_DIVIDEND_FED_CODE, CSI_DIVIDEND_YIELD_CODE)


class _NullMonitor:
    run_id = "backfill_premium_csi"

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
    ap = argparse.ArgumentParser(description="回补中证红利风险溢价率/股息率并派生股息溢价率、重算百分位")
    ap.add_argument("--db", default=None, help="SQLite 路径，默认取 config.json")
    ap.add_argument("--start", default="2016-12-21", help="开始交易日 YYYY-MM-DD")
    ap.add_argument("--end", default=None,
                    help="结束交易日 YYYY-MM-DD，默认最近一个已结束交易日（避免盘中未收盘值）")
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--no-recompute", action="store_true", help="只落原始采集序列，不派生/不重算百分位")
    args = ap.parse_args(argv)

    db_path = args.db or _default_db(ROOT)
    storage.init_schema(db_path)
    end = args.end or last_completed_trade_day()
    run_id = "backfill_premium_csi_" + datetime.now().strftime("%Y%m%d%H%M%S")
    df = trade_collector._collect_risk_premium(  # noqa: SLF001 - 回填复用采集实现
        args.start, end, monitor=_NullMonitor(),
        collected_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        retries=args.retries, retry_interval=2.0,
    )
    if df is None or df.empty:
        print("中证红利权益溢价采集返回空，未写入任何数据")
        return 1
    target = df[df["series_code"].isin(TARGET_CODES)].copy()
    if target.empty:
        print("采集结果中没有中证红利目标序列")
        return 1
    written = storage.upsert_trade_risk_premium(db_path, target, run_id)
    print(f"中证红利采集序列写入 {written} 行（{', '.join(TARGET_CODES)}），run_id={run_id}")

    if not args.no_recompute:
        pct_n = recompute_trade_premium_percentiles(db_path, run_id="", full=True)
        print(f"已派生 {CSI_DIVIDEND_PREMIUM_CODE} 并全量重算 7 序列百分位：{pct_n} 行")

    conn = storage.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT series_code, COUNT(*) AS n, MIN(trade_date) AS lo, MAX(trade_date) AS hi "
            "FROM trade_risk_premium_raw WHERE series_code IN (?,?,?) GROUP BY series_code "
            "ORDER BY series_code",
            (*TARGET_CODES, CSI_DIVIDEND_PREMIUM_CODE),
        ).fetchall()
        for r in rows:
            print(f"  {r['series_code']}: {r['n']} 行（{r['lo']} ~ {r['hi']}）")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
