"""公募基金行业数据（AMAC）历史回填：逐月抓分类明细 + 最新汇总 → 落 macro_observation。

- 只做采集与 upsert（ON CONFLICT 覆盖同业务键），不清理任何既有观测数据。
- AMAC 接口约 2018 年起有分类月度数据，缺月直接跳过、绝不插值/伪造。
- 单月失败不影响其它月，结尾汇总失败月份，可重跑补齐（幂等）。
- 轻量限速，避免对协会站点造成压力。

用法：
    python3.11 scripts/backfill/backfill_amac_fund.py                    # 2018 至今年
    python3.11 scripts/backfill/backfill_amac_fund.py --start-year 2021
    python3.11 scripts/backfill/backfill_amac_fund.py --interval 0.6     # 自定义请求间隔秒
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import market_data.storage as storage
from market_data.collectors import macro as macro_collector
from market_data.collectors import macro_amac_fund as amac


def _default_db(root: Path) -> str:
    cfg_path = root / "config.json"
    if cfg_path.exists():
        with open(cfg_path, encoding="utf-8") as f:
            return json.load(f)["storage"]["db_path"]
    return str(root / "database" / "market_data.db")


def _to_frame(fund_map: dict[str, dict[str, float]], run_id: str) -> pd.DataFrame:
    """{代码: {YYYY-MM: 数值}} -> 统一宏观 schema DataFrame。"""
    fetch_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    catalog = {c["code"]: c for c in macro_collector.CATALOG}
    rows: list[dict] = []
    for code, by_month in sorted(fund_map.items()):
        meta = catalog.get(code)
        if not meta:
            continue
        for date, value in sorted(by_month.items()):
            if value is None:
                continue
            rows.append({
                "指标代码": code, "指标名称": meta["name"], "日期": date,
                "数值": float(value), "单位": meta["unit"],
                "同比(%)": None, "环比(%)": None,
                "数据源": macro_collector.AMAC_FUND_SOURCE, "采集时间": fetch_time,
            })
    return pd.DataFrame(rows, columns=macro_collector.OUTPUT_COLUMNS)


def main() -> int:
    ap = argparse.ArgumentParser(description="回填 AMAC 公募基金行业数据")
    ap.add_argument("--db", default=None, help="SQLite 路径，默认取 config.json")
    ap.add_argument("--start-year", type=int, default=2018)
    ap.add_argument("--end-year", type=int, default=datetime.now().year)
    ap.add_argument("--interval", type=float, default=0.5, help="每次请求后休眠秒数")
    ap.add_argument("--skip-summary", action="store_true", help="跳过最新汇总三项")
    args = ap.parse_args()

    db_path = args.db or _default_db(ROOT)
    storage.init_schema(db_path)

    fund_map: dict[str, dict[str, float]] = {}
    failed: list[str] = []

    # 最新汇总（基金数量/规模/管理人）
    if not args.skip_summary:
        try:
            summary, upd = amac.fetch_summary()
            for code, by_month in summary.items():
                fund_map.setdefault(code, {}).update(by_month)
            print(f"汇总：{len(summary)} 项（AMAC updateTime={upd}）")
        except Exception as exc:  # noqa: BLE001
            failed.append("summary")
            print(f"汇总抓取失败：{exc}")
        time.sleep(args.interval)

    # 分类月度明细：逐年逐月
    total_months = 0
    for year in range(args.start_year, args.end_year + 1):
        for month in range(1, 13):
            if (year, month) > (datetime.now().year, datetime.now().month):
                break
            ym = f"{year}-{month:02d}"
            try:
                part = amac.fetch_asset_statics(year, month)
            except Exception as exc:  # noqa: BLE001
                failed.append(ym)
                print(f"  {ym} 失败：{exc}")
                time.sleep(args.interval)
                continue
            if not part:
                print(f"  {ym} 无数据（接口未覆盖），跳过")
                time.sleep(args.interval)
                continue
            for code, by_month in part.items():
                fund_map.setdefault(code, {}).update(by_month)
            total_months += 1
            time.sleep(args.interval)
        print(f"  {year} 年完成，累计有数据月份 {total_months}")

    df = _to_frame(fund_map, "backfill_amac_fund")
    written = storage.upsert_macro(db_path, df, "backfill_amac_fund") if not df.empty else 0
    print(f"\n回填完成：{written} 行，覆盖 {total_months} 个月份，"
          f"{len(fund_map)} 个指标，失败 {len(failed)} 项")
    if failed:
        print("失败列表：" + ", ".join(failed))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
