"""按日期范围从零补齐全A个股快照原始表（MCP 批量 / 东财历史行情）。

与 backfill_trade_snapshot.py 的区别：后者只能修正「已有快照行」的日期
（目标日无行会直接报错）；本脚本用于目标日期完全没有快照行时，按明确日期
从历史行情接口「构建」快照行，再幂等 upsert，不删除任何已有数据。

股票代码清单取自 trade_snapshot_raw 中已出现过的全部 code（全 A 口径），
北交所旧代码（43/83/87/88 开头）按 920 迁移规则映射。

用法：
  python scripts/backfill/backfill_snapshot_daily.py --start 2026-11-26 --end 2026-12-02
  python scripts/backfill/backfill_snapshot_daily.py --date 2026-12-02 --limit 5 --no-recompute
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime, timedelta
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts" / "backfill"))

import market_data.storage as storage
from backfill_trade_snapshot import (  # noqa: E402
    HISTORY_WORKERS_DEFAULT, HISTORY_WORKERS_MAX, SOURCE_HIST, SOURCE_MCP,
    fetch_history, history_workers, mcp_call, parse_snapshot_response, to_mcp_code,
)
from market_data.processors.trade import recompute_trade

logger = logging.getLogger("backfill_snapshot_daily")


def _workdays(start: str, end: str) -> list[str]:
    """日期范围内的工作日（周一~周五），格式 YYYY-MM-DD。"""
    d0, d1 = date.fromisoformat(start), date.fromisoformat(end)
    out, d = [], d0
    while d <= d1:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="按日期范围从零补齐全A个股快照")
    parser.add_argument("--db", default=str(ROOT / "database" / "market_data.db"))
    parser.add_argument("--config", default=str(ROOT / "config.json"))
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--start", help="起始日期 YYYY-MM-DD")
    group.add_argument("--date", help="单日 YYYY-MM-DD（等价于 --start=--end）")
    parser.add_argument("--end", help="结束日期 YYYY-MM-DD（与 --start 搭配）")
    parser.add_argument("--source", choices=("mcp", "history"), default="mcp")
    parser.add_argument("--batch-size", type=int, default=400)
    parser.add_argument("--workers", type=int, default=HISTORY_WORKERS_DEFAULT,
                        help=f"history 模式并发数（默认 {HISTORY_WORKERS_DEFAULT}，上限 {HISTORY_WORKERS_MAX}；源站按 IP 限流）")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 只代码，用于小样本验证")
    parser.add_argument("--skip-existing", action="store_true",
                        help="已有快照行的日期跳过（默认覆盖式补齐缺失代码）")
    parser.add_argument("--no-recompute", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")

    if args.date:
        start = end = args.date
    else:
        start, end = args.start, args.end or args.start
    if end < start:
        raise SystemExit("--end 不能早于 --start")

    with storage.connect(args.db) as conn:
        codes = [str(r[0]) for r in conn.execute(
            "SELECT DISTINCT code FROM trade_snapshot_raw ORDER BY code")]
        have_rows = {str(r[0]) for r in conn.execute(
            "SELECT DISTINCT trade_date FROM trade_snapshot_raw")}
    if not codes:
        raise SystemExit("trade_snapshot_raw 无历史代码，无法确定全 A 清单")
    if args.limit:
        codes = codes[:args.limit]

    # db_code -> mcp_code（北交所旧代码映射为 920 段）
    code_map: dict[str, list[str]] = {}
    for db_code in codes:
        code_map.setdefault(to_mcp_code(db_code), []).append(db_code)
    mcp_codes = list(code_map)
    logger.info("代码清单 %d 只（MCP 代码 %d 个），日期 %s ~ %s",
                len(codes), len(mcp_codes), start, end)

    dates = [d for d in _workdays(start, end)
             if not (args.skip_existing and d in have_rows)]
    if not dates:
        logger.info("所选日期均已有快照行且指定了 --skip-existing，无需补数")
        return 0

    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    source = SOURCE_MCP if args.source == "mcp" else SOURCE_HIST
    report = {"start": start, "end": end, "source": args.source,
              "target_codes": len(codes), "dates": {}}

    for day in dates:
        values: dict[str, dict] = {}
        def _fetch_remaining_by_history(remaining: list[str]) -> None:
            """东财历史行情逐股补齐（不消耗 MCP 积分），供 MCP 降级或 --source history 使用。"""
            if not remaining:
                return
            workers = history_workers(args.workers)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {pool.submit(fetch_history, code, day): code
                           for code in remaining}
                for future in as_completed(futures):
                    code = futures[future]
                    try:
                        value = future.result()
                    except Exception as exc:  # noqa: BLE001 - 单股失败计入缺失
                        logger.debug("历史行情异常 %s %s: %s", day, code, exc)
                        value = None
                    if value:
                        values[code] = value

        if args.source == "mcp":
            batch_size = max(1, min(500, args.batch_size))
            total_batches = (len(mcp_codes) + batch_size - 1) // batch_size
            degraded = False
            for i in range(0, len(mcp_codes), batch_size):
                batch = mcp_codes[i:i + batch_size]
                query = (f"{'、'.join(batch)}在{day}的收盘价、涨跌幅、成交量、成交额，"
                         "按股票和日期列出")
                try:
                    data = mcp_call(query, tool="mx_ashare_finance_data", timeout=180)
                    got = parse_snapshot_response(data, {c: [{"code": c}] for c in batch})
                    values.update(got)
                except Exception as exc:  # noqa: BLE001 - 积分耗尽/网络异常时降级，不丢已取数据
                    logger.warning("[%s] MCP 批量 %d/%d 失败，降级东财历史接口补齐剩余代码：%s",
                                   day, i // batch_size + 1, total_batches, exc)
                    degraded = True
                    break
                logger.info("[%s] MCP 批量 %d/%d 返回 %d 只有效行情", day,
                            i // batch_size + 1, total_batches, len(values))
            if degraded:
                _fetch_remaining_by_history([c for c in mcp_codes if c not in values])
                logger.info("[%s] 降级补齐完成，共 %d 只有效行情", day, len(values))
        else:
            _fetch_remaining_by_history(mcp_codes)

        output_rows = []
        missing = []
        for mcp_code, db_codes in code_map.items():
            value = values.get(mcp_code)
            if not value:
                missing.extend(db_codes)
                continue
            for db_code in db_codes:
                output_rows.append({
                    "trade_date": day,
                    "code": db_code,
                    "name": str(value.get("name") or ""),
                    "pct_change": value.get("pct_change"),
                    "volume": value.get("volume"),
                    "amount": value.get("amount"),
                    "last_price": value.get("last_price"),
                    "source": source,
                    "collected_at": now,
                })
        if not output_rows:
            logger.warning("[%s] 无任何有效行情，跳过落库", day)
            report["dates"][day] = {"written": 0, "missing": len(missing)}
            continue
        run_id = f"backfill_snapshot_daily_{day.replace('-','')}_{datetime.now():%H%M%S}"
        written = storage.upsert_trade_snapshot(args.db, pd.DataFrame(output_rows), run_id)
        report["dates"][day] = {"written": written, "missing": len(missing),
                                "target": len(codes)}
        logger.info("[%s] 写入 %d 行，缺失 %d 只", day, written, len(missing))

    if not args.no_recompute:
        with open(args.config, encoding="utf-8") as f:
            config = json.load(f)
        report["recomputed_days"] = recompute_trade(args.db, config=config, full=True)

    out = ROOT / "data" / "trade_snapshot_daily_report.json"
    out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
