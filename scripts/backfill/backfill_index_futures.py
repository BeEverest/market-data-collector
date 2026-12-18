"""股指期货基差历史回补：从长江金工「日度基差跟踪」补齐 2024-01-01 至今原始数据。

数据源仅提供「最近 N 条」、无日期参数：N 按起始日到今天换算（上限 2000，
约覆盖最近 7.5 年交易日），因此一次采集即可取回默认区间全部数据。
IF/IH/IC/IM 四品种逐个请求，单品种失败不影响其它品种；IM 仅含上市后交易日。
原值落库 trade_index_futures_raw（业务键 品种_日期 幂等 upsert）。

用法：
    python scripts/backfill/backfill_index_futures.py
    python scripts/backfill/backfill_index_futures.py --start 2024-01-01 --end 2026-12-18
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import market_data.storage as storage
from market_data.collectors import trade as trade_collector

logger = logging.getLogger("backfill_index_futures")
DEFAULT_START = "2024-01-01"


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="补股指期货基差（IF/IH/IC/IM）历史原始数据")
    parser.add_argument("--db", default=str(ROOT / "database" / "market_data.db"))
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--end", default=None, help="默认今天")
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    end = args.end or date.today().strftime("%Y-%m-%d")
    if not (len(args.start) == 10 and len(end) == 10 and args.start <= end):
        raise SystemExit(f"非法日期区间：{args.start} ~ {end}")

    try:
        raw = trade_collector.collect_trade(
            sources=["index_futures"], start_date=args.start, end_date=end,
        )
        df = raw.get("index_futures")
    except Exception as exc:  # noqa: BLE001 - 采集内部已按品种重试，这里仅兜底报错
        logger.error("股指期货基差回补失败：%s", exc)
        return 1

    if df is None or df.empty:
        logger.warning("区间 %s ~ %s 未取到股指期货基差数据", args.start, end)
    run_id = f"backfill_index_futures_{datetime.now().strftime('%Y%m%d%H%M%S')}"
    written = storage.upsert_trade_index_futures(args.db, df, run_id) if df is not None else 0

    per_variety: dict[str, dict] = {}
    if df is not None and not df.empty:
        for head, _, _ in trade_collector.INDEX_FUTURES_SPECS:
            sub = df[df["variety"] == head]
            per_variety[head] = {
                "rows": int(len(sub)),
                "start": str(sub["trade_date"].min()) if len(sub) else None,
                "end": str(sub["trade_date"].max()) if len(sub) else None,
            }
    report = {
        "written": written,
        "rows": int(len(df)) if df is not None else 0,
        "range": [args.start, end],
        "per_variety": per_variety,
        "run_id": run_id,
    }
    out_dir = ROOT / "data"
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "index_futures_backfill_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
