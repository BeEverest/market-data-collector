"""股指期货持仓与基差历史回补：中金所会员持仓排名 + 期指结算价 + 新浪基准指数。

指标（IF/IH/IC/IM 四品种主力合约，前20名会员合计；主力按东财主力连续规则切换）：
多单量/多单增减、空单量/空单增减、净仓位、期指结算价、基准指数、指数涨跌、基差。
历史默认自 2024-01-01 起；逐交易日取数（每个交易日 1 次排名 + 1 次日行情，指数全历史
四品种各一次/批次），按批次落库：
  - trade_index_futures_raw（业务键 品种_日期，四品种主力合约各一行）；
  - trade_index_futures_contract_raw（业务键 合约_日期，全部挂牌合约每日一行，供看板
    「当前主力单合约」完整历史使用）。
已完整覆盖（同一交易日四品种主力齐全，且每个主力合约在合约表存在对应 合约_日期 行）
的日期自动跳过，可断点续跑；主力合约口径变更后可用 --force 强制重采全部日期。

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

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import market_data.storage as storage
from market_data.collectors import trade as trade_collector
from market_data.collectors import trade_calendar

logger = logging.getLogger("backfill_index_futures")
DEFAULT_START = "2024-01-01"
DEFAULT_CHUNK = 20


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="补股指期货持仓与基差（IF/IH/IC/IM）历史原始数据")
    parser.add_argument("--db", default=str(ROOT / "database" / "market_data.db"))
    parser.add_argument("--start", default=DEFAULT_START)
    parser.add_argument("--end", default=None, help="默认今天")
    parser.add_argument("--chunk", type=int, default=DEFAULT_CHUNK,
                        help="每批交易日数（每批拉一次指数历史并落库一次，便于断点续跑）")
    parser.add_argument("--force", action="store_true",
                        help="忽略库内已有数据，强制重采区间内全部交易日")
    return parser.parse_args(argv)


def _complete_dates(db_path: str, start: str, end: str) -> set[str]:
    """库内已有四品种齐全的交易日集合（用于断点续跑跳过）。"""
    try:
        df = storage.read_trade_raw(db_path, "index_futures", start=start, end=end)
    except Exception as exc:  # noqa: BLE001 - 读取失败时当作无历史，重新采集
        logger.warning("读取已有股指期货数据失败（按无历史处理）：%s", exc)
        return set()
    if (df is None or df.empty or "trade_date" not in df.columns
            or "variety" not in df.columns):
        return set()
    # 线上旧表增量补列后，未回补的旧口径行新列为 NULL：不能算已完整，必须重新采集。
    if "long_oi" not in df.columns or "contract" not in df.columns:
        return set()
    valid = df[df["long_oi"].notna() & df["contract"].notna()].copy()
    if valid.empty:
        return set()
    valid["trade_date"] = valid["trade_date"].astype(str).str[:10]
    valid["contract"] = valid["contract"].astype(str).str.strip().str.upper()
    counts = valid.groupby("trade_date")["variety"].nunique()
    complete = {str(d) for d, n in counts.items()
                if int(n) >= len(trade_collector.INDEX_FUTURES_SPECS)}
    if not complete:
        return set()

    # 全合约表必须覆盖每个主力合约当日行，否则该日视为未完成（重采补齐合约表）
    try:
        contracts = storage.read_trade_index_futures_contracts(db_path, start=start, end=end)
    except Exception as exc:  # noqa: BLE001 - 读取失败按未回补处理
        logger.warning("读取股指期货全合约表失败（按未回补处理）：%s", exc)
        return set()
    if (contracts is None or contracts.empty or "long_oi" not in contracts.columns
            or "contract" not in contracts.columns or "trade_date" not in contracts.columns):
        return set()
    cvalid = contracts[contracts["long_oi"].notna() & contracts["contract"].notna()].copy()
    if cvalid.empty:
        return set()
    pairs = {
        (str(d)[:10], str(c).strip().upper())
        for d, c in zip(cvalid["trade_date"].astype(str), cvalid["contract"].astype(str))
    }
    valid["pair_ok"] = [
        (str(d)[:10], str(c).strip().upper()) in pairs
        for d, c in zip(valid["trade_date"], valid["contract"])
    ]
    grouped = valid[valid["trade_date"].isin(complete)].groupby("trade_date")
    return {str(d) for d, grp in grouped if bool(grp["pair_ok"].all())}


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(name)s %(message)s")
    end = args.end or date.today().strftime("%Y-%m-%d")
    if not (len(args.start) == 10 and len(end) == 10 and args.start <= end):
        raise SystemExit(f"非法日期区间：{args.start} ~ {end}")

    dates = trade_calendar.trade_dates_between(args.start, end)
    if not dates:
        logger.warning("区间 %s ~ %s 无交易日，未采集", args.start, end)
    existing = set() if args.force else _complete_dates(args.db, args.start, end)
    pending = [d for d in dates if d not in existing]
    skipped = len(dates) - len(pending)
    logger.info("计划回补 %d 个交易日（%s ~ %s），已有完整数据跳过 %d 天，待采 %d 天",
                len(dates), args.start, end, skipped, len(pending))

    started = datetime.now().strftime("%Y%m%d%H%M%S")
    base_run_id = f"backfill_index_futures_{started}"
    chunk_size = max(1, int(args.chunk or DEFAULT_CHUNK))
    written_total = 0
    rows_total = 0
    contract_written_total = 0
    contract_rows_total = 0
    failed_days: list[str] = []
    per_variety: dict[str, dict] = {
        head: {"rows": 0, "start": None, "end": None}
        for head, _, _ in trade_collector.INDEX_FUTURES_SPECS
    }
    batches = 0

    for bidx, offset in enumerate(range(0, len(pending), chunk_size), start=1):
        batch = pending[offset:offset + chunk_size]
        b_start, b_end = batch[0], batch[-1]
        batches += 1
        try:
            raw = trade_collector.collect_trade(
                sources=["index_futures"], start_date=b_start, end_date=b_end,
                db_path=args.db)
            df = raw.get("index_futures")
        except Exception as exc:  # noqa: BLE001 - 单批异常记录后继续下一批
            logger.error("批次 %d（%s ~ %s）采集异常：%s", bidx, b_start, b_end, exc)
            failed_days.extend(batch)
            continue
        if df is None or df.empty:
            logger.warning("批次 %d（%s ~ %s）未取到数据", bidx, b_start, b_end)
            failed_days.extend(batch)
            continue

        run_id = f"{base_run_id}_{bidx:03d}"
        written = storage.upsert_trade_index_futures(args.db, df, run_id)
        written_total += written
        rows_total += len(df)

        contracts_df = getattr(df, "attrs", {}).get("contract_rows")
        if not isinstance(contracts_df, pd.DataFrame):
            contracts_df = pd.DataFrame()
        written_contracts = storage.upsert_trade_index_futures_contracts(
            args.db, contracts_df, run_id)
        contract_written_total += written_contracts
        contract_rows_total += len(contracts_df)

        days = df["trade_date"].astype(str).str[:10]
        varieties = df["variety"].astype(str).str.upper()
        covered = df.groupby(days)["variety"].nunique()
        missing = [d for d in batch if int(covered.get(d, 0)) < len(trade_collector.INDEX_FUTURES_SPECS)]
        failed_days.extend(missing)
        for head, _, _ in trade_collector.INDEX_FUTURES_SPECS:
            sub_days = days[varieties == head]
            if sub_days.empty:
                continue
            entry = per_variety[head]
            entry["rows"] += int(len(sub_days))
            mn, mx = str(sub_days.min()), str(sub_days.max())
            entry["start"] = mn if entry["start"] is None else min(entry["start"], mn)
            entry["end"] = mx if entry["end"] is None else max(entry["end"], mx)
        logger.info("批次 %d/%d 完成（%s ~ %s）：主力落库 %d 行 / 全合约落库 %d 行，缺失交易日 %d 个",
                    bidx, (len(pending) + chunk_size - 1) // chunk_size,
                    b_start, b_end, written, written_contracts, len(missing))

    report = {
        "written": written_total,
        "rows": rows_total,
        "written_contracts": contract_written_total,
        "contract_rows": contract_rows_total,
        "range": [args.start, end],
        "trading_days": len(dates),
        "skipped_days": skipped,
        "failed_days": failed_days,
        "batches": batches,
        "per_variety": per_variety,
        "run_id": base_run_id,
    }
    out_dir = ROOT / "data"
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        (out_dir / "index_futures_backfill_report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as exc:  # noqa: BLE001 - 报告写入失败不影响已落库数据与退出码
        logger.warning("回补报告写入失败（数据已落库）：%s", exc)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 1 if failed_days else 0


if __name__ == "__main__":
    raise SystemExit(main())
