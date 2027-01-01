"""指数 PE/PB 历史回补并重算所选序列百分位。

- 复用交易采集实现 ``collectors.trade._collect_risk_premium``；
- 默认回补 12 个指数 PE（metric=pe）+ 12 个指数 PB（metric=pb）共 24 序列：
  科创50 / 创业板指 / 上证指数 / 科创综指 / 中证500 / 中证1000 / 中证2000 /
  纳斯达克100 / 标普500 / 沪深300 / 中证红利 / 万得全A，源历史约 10 年（各指数可用起点不同）；
- ``--series`` 可指定任意序列（含原有权益溢价序列 / 派生 csi_dividend），
  仅采集所选采集序列；若选派生项则按区间本地重算派生行（不请求外部接口）；
- 落库后只重算所选序列的 6 窗口百分位（按 biz_key 幂等 upsert，不动其它序列）；
- 幂等可重复执行；不清理任何原始观测数据。

用法（容器内）：
    docker compose exec market-data python scripts/backfill/backfill_premium_pe.py
    python3.11 scripts/backfill/backfill_premium_pe.py --db database/market_data.db
    python3.11 scripts/backfill/backfill_premium_pe.py --series pe_kc50,pb_kc50 --no-recompute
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
    COLLECTED_RISK_PREMIUM_SERIES,
    CSI_DIVIDEND_PREMIUM_CODE,
    INDEX_PB_SERIES,
    INDEX_PE_SERIES,
    RISK_PREMIUM_BY_CODE,
    RISK_PREMIUM_SERIES,
)
from market_data.processors.trade import (
    derive_csi_dividend_premium,
    recompute_premium_percentiles_for_series,
)

DEFAULT_CODES = (tuple(s["code"] for s in INDEX_PE_SERIES)
                 + tuple(s["code"] for s in INDEX_PB_SERIES))
COLLECTED_CODES = {s["code"] for s in COLLECTED_RISK_PREMIUM_SERIES}


class _NullMonitor:
    run_id = "backfill_premium_pe"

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
    ap = argparse.ArgumentParser(description="回补指数 PE/PB（或指定权益溢价/指数估值指标）并重算百分位")
    ap.add_argument("--db", default=None, help="SQLite 路径，默认取 config.json")
    ap.add_argument("--start", default="2016-01-01", help="开始交易日 YYYY-MM-DD")
    ap.add_argument("--end", default=None,
                    help="结束交易日 YYYY-MM-DD，默认最近一个已结束交易日（避免盘中未收盘值）")
    ap.add_argument("--series", default=None,
                    help="逗号分隔指标代码，可选任意序列；默认 12 个指数 PE + 12 个指数 PB")
    ap.add_argument("--retries", type=int, default=3)
    ap.add_argument("--no-recompute", action="store_true",
                    help="只落采集序列，不派生 csi_dividend / 不重算百分位")
    args = ap.parse_args(argv)

    if args.series:
        selected = [c.strip() for c in args.series.split(",") if c.strip()]
        unknown = [c for c in selected if c not in RISK_PREMIUM_BY_CODE]
        if unknown:
            print("未知指标代码：" + ", ".join(unknown))
            print("可选：" + "/".join(s["code"] for s in RISK_PREMIUM_SERIES))
            return 2
        selected = list(dict.fromkeys(selected))
    else:
        selected = list(DEFAULT_CODES)

    collectable = [c for c in selected if c in COLLECTED_CODES]
    want_derived = CSI_DIVIDEND_PREMIUM_CODE in selected
    db_path = args.db or _default_db(ROOT)
    storage.init_schema(db_path)
    end = args.end or last_completed_trade_day()
    run_id = "backfill_premium_pe_" + datetime.now().strftime("%Y%m%d%H%M%S")

    if collectable:
        df = trade_collector._collect_risk_premium(  # noqa: SLF001 - 回填复用采集实现
            args.start, end, monitor=_NullMonitor(),
            collected_at=datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            retries=args.retries, retry_interval=2.0,
            series_codes=collectable,
        )
        if df is not None and not df.empty:
            target = df[df["series_code"].isin(collectable)].copy()
            written = storage.upsert_trade_risk_premium(db_path, target, run_id)
            print(f"采集序列写入 {written} 行（{', '.join(collectable)}），run_id={run_id}")
        else:
            print(f"采集返回空（{', '.join(collectable)}），未写入采集序列")

    if want_derived and not args.no_recompute:
        derived_n = derive_csi_dividend_premium(db_path, start=args.start, end=end, run_id=run_id)
        print(f"派生 {CSI_DIVIDEND_PREMIUM_CODE} 写入 {derived_n} 行（区间 {args.start}~{end}）")

    pct_n = 0
    if not args.no_recompute:
        pct_n = recompute_premium_percentiles_for_series(db_path, selected, run_id=run_id)
        print(f"已重算所选 {len(selected)} 项指标 6 窗口百分位：{pct_n} 行")

    conn = storage.connect(db_path)
    try:
        marks = ",".join("?" for _ in selected)
        rows = conn.execute(
            f"SELECT series_code, COUNT(*) AS n, MIN(trade_date) AS lo, MAX(trade_date) AS hi "
            f"FROM trade_risk_premium_raw WHERE series_code IN ({marks}) "
            f"GROUP BY series_code ORDER BY series_code",
            tuple(selected),
        ).fetchall()
        for r in rows:
            print(f"  {r['series_code']}: {r['n']} 行（{r['lo']} ~ {r['hi']}）")
        pct_rows = conn.execute(
            f"SELECT series_code, COUNT(*) AS n FROM trade_risk_premium_percentile "
            f"WHERE series_code IN ({marks}) GROUP BY series_code ORDER BY series_code",
            tuple(selected),
        ).fetchall()
        for r in pct_rows:
            print(f"  [百分位] {r['series_code']}: {r['n']} 行")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
