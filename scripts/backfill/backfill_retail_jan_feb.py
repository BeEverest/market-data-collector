"""社零 1-2 月缺失/错值修复回补：重采 RETAIL_SALES 并仅覆盖每年 1、2 月。

背景：统计局自 2012 年起仅合并发布 1-2 月累计，历史采集缺 1 月、2 月值曾按跨年累计
相减写错；新代码 ``macro_long_history.build_retail_jan_feb`` 已按自然日比例拆分
1-2 月累计并补同比。本脚本用于线上一次性回补：

- 只 upsert ``RETAIL_SALES`` 且日期 >= 2012-01 的 1 月 / 2 月行，不改动其它月份
  （保留其官方季调环比与数据源标注）；
- 随后仅重算派生指标 ``RETAIL_SALES_YOY`` 并按业务键 upsert（不删其它派生行）；
- 幂等可重复执行；不清理任何原始观测数据。

用法（容器内）：
    docker compose exec market-data python scripts/backfill/backfill_retail_jan_feb.py
    python3.11 scripts/backfill/backfill_retail_jan_feb.py --db database/market_data.db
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
from market_data.collectors.macro import collect_macro
from market_data.collectors.macro_long_history import RETAIL_IFACE
from market_data.processors.derived import compute_derived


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
    ap = argparse.ArgumentParser(description="回补社零 RETAIL_SALES 每年 1-2 月当月值并重算同比")
    ap.add_argument("--db", default=None, help="SQLite 路径，默认取 config.json")
    ap.add_argument("--no-derived", action="store_true", help="只回补原始观测，不重算派生指标")
    ap.add_argument("--no-sa-mom", action="store_true",
                    help="跳过抓取统计局官方季调环比（默认自动抓取并覆盖 1/2 月官方季调环比）")
    args = ap.parse_args(argv)

    db_path = args.db or _default_db(ROOT)
    storage.init_schema(db_path)

    df = collect_macro(
        only={RETAIL_IFACE}, codes={"RETAIL_SALES"},
        sa_mom_map={} if args.no_sa_mom else None,
        retries=2, retry_interval=1.0,
    )
    if df is None or df.empty:
        print("采集 RETAIL_SALES 返回空，未写入任何数据")
        return 1
    dates = df["日期"].astype(str).str[:7]
    target = df[(dates >= "2012-01") & dates.str[5:7].isin(["01", "02"])].copy()
    if target.empty:
        print("采集结果中没有 2012 年及以后的 1/2 月记录")
        return 1
    run_id = "backfill_retail_jan_feb_" + datetime.now().strftime("%Y%m%d%H%M%S")
    written = storage.upsert_macro(db_path, target, run_id)
    jan_n = int((target["日期"].astype(str).str[5:7] == "01").sum())
    print(f"社零 1/2 月写入 {written} 行（其中 1 月 {jan_n} 行），run_id={run_id}")

    if not args.no_derived:
        _, macro_df = storage.read_macro(db_path, limit=None)
        derived = compute_derived(macro_df, only_code="RETAIL_SALES_YOY")
        n = storage.upsert_derived(db_path, derived)
        print(f"重算 RETAIL_SALES_YOY 写入 {n} 行")

    # 汇总校验
    conn = storage.connect(db_path)
    try:
        row = conn.execute(
            "SELECT COUNT(DISTINCT substr(date,1,4)) AS years, "
            "SUM(CASE WHEN substr(date,6,2)='01' THEN 1 ELSE 0 END) AS jan FROM ("
            " SELECT date FROM macro_observation WHERE code='RETAIL_SALES'"
            " AND date>='2012-01' AND substr(date,6,2) IN ('01','02'))"
        ).fetchone()
        print(f"校验：2012 年起含 1/2 月记录的年份 {row['years']} 个，1 月记录 {row['jan']} 条")
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
