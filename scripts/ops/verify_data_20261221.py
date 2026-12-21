#!/usr/bin/env python3
"""线上数据回补只读验收（纯标准库）：社零 1 月 + 中证红利 7 序列与百分位。

检查项：
  1. retail_jan_years     RETAIL_SALES 自 2012 年起每年均有 1 月记录（且 2 月存在）
  2. retail_yoy_jan      derived_indicator.RETAIL_SALES_YOY 自 2012 年起每年均有 1 月记录
  3. premium_raw_7series trade_risk_premium_raw 7 序列齐全且中证红利 3 序列 ≥2000 行
  4. premium_pct_7series trade_risk_premium_percentile 7 序列齐全且行数与原始序列一致
  5. latest_premium      打印最新交易日 7 序列数值便于核对

用法：
    python3 scripts/ops/verify_data_20261221.py --db database/market_data.db
    docker exec market-data-collector python scripts/ops/verify_data_20261221.py --db /app/database/market_data.db
"""
from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(__file__).resolve().parents[2] / "database" / "market_data.db"
CSI_CODES = ("csi_dividend_fed", "csi_dividend_yield", "csi_dividend")
ALL_SERIES = (
    "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend", *CSI_CODES,
)


def _conn(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    return conn


def collect(db: Path) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    out: list[dict[str, Any]] = []
    raw: dict[str, Any] = {}

    def add(name: str, ok: bool, detail: str) -> None:
        out.append({"name": name, "ok": bool(ok), "detail": detail})

    if not db.is_file():
        add("db_exists", False, f"数据库不存在：{db}")
        return out, raw
    conn = _conn(db)
    try:
        # 1) 社零 1 月 + 2 月
        rows = conn.execute(
            "SELECT substr(date,1,4) AS y, substr(date,6,2) AS m, value "
            "FROM macro_observation WHERE code='RETAIL_SALES' "
            "AND date>='2012-01' AND substr(date,6,2) IN ('01','02') ORDER BY date"
        ).fetchall()
        year_months: dict[str, set[str]] = {}
        bad_values = 0
        for r in rows:
            year_months.setdefault(str(r["y"]), set()).add(str(r["m"]))
            if r["value"] is None:
                bad_values += 1
        max_year = max((int(y) for y in year_months), default=0)
        missing = [str(y) for y in range(2012, max_year + 1)
                   if year_months.get(str(y), set()) != {"01", "02"}]
        add("retail_jan_years", bool(year_months) and not missing and bad_values == 0,
            f"2012~{max_year} 年 1/2 月记录缺失年份 {missing or '无'}，空值 {bad_values}")
        raw["retail_years"] = sorted(year_months)

        # 2) 社零同比派生指标 1 月
        jan_rows = conn.execute(
            "SELECT date FROM derived_indicator WHERE code='RETAIL_SALES_YOY' "
            "AND date>='2012-01' AND substr(date,6,2)='01' ORDER BY date"
        ).fetchall()
        jan_years = {str(r["date"])[:4] for r in jan_rows}
        missing_yoy = [str(y) for y in range(2012, max_year + 1) if str(y) not in jan_years]
        add("retail_yoy_jan", not missing_yoy,
            f"RETAIL_SALES_YOY 1 月年份 {len(jan_years)} 个，缺失 {missing_yoy or '无'}")

        # 3) 原始表 7 序列
        raw_counts = {
            str(r["series_code"]): (int(r["n"]), str(r["lo"]), str(r["hi"]))
            for r in conn.execute(
                "SELECT series_code, COUNT(*) AS n, MIN(trade_date) AS lo, "
                "MAX(trade_date) AS hi FROM trade_risk_premium_raw GROUP BY 1"
            )
        }
        missing_raw = [c for c in ALL_SERIES if c not in raw_counts or raw_counts[c][0] == 0]
        csi_ok = all(c in raw_counts and raw_counts[c][0] >= 2000 for c in CSI_CODES)
        add("premium_raw_7series", not missing_raw and csi_ok,
            "；".join(f"{c}={raw_counts.get(c, ('0', '-', '-'))[0]}" for c in ALL_SERIES))
        raw["raw_counts"] = {k: v[0] for k, v in raw_counts.items()}

        # 4) 百分位表 7 序列
        pct_counts = {
            str(r["series_code"]): int(r["n"])
            for r in conn.execute(
                "SELECT series_code, COUNT(*) AS n FROM trade_risk_premium_percentile GROUP BY 1"
            )
        }
        missing_pct = [c for c in ALL_SERIES if pct_counts.get(c, 0) == 0]
        mismatch = [c for c in ALL_SERIES
                    if pct_counts.get(c, 0) != (raw_counts.get(c, (0, "", ""))[0])]
        add("premium_pct_7series", not missing_pct and not mismatch,
            "；".join(f"{c}={pct_counts.get(c, 0)}" for c in ALL_SERIES)
            + (f"；与原始表行数不一致：{mismatch}" if mismatch else ""))
        raw["pct_counts"] = pct_counts

        # 5) 最新完整 7 序列交易日数值
        marks = ",".join("?" for _ in ALL_SERIES)
        day_row = conn.execute(
            f"SELECT trade_date FROM trade_risk_premium_raw WHERE series_code IN ({marks}) "
            "GROUP BY trade_date HAVING COUNT(DISTINCT series_code)=? "
            "ORDER BY trade_date DESC LIMIT 1",
            (*ALL_SERIES, len(ALL_SERIES)),
        ).fetchone()
        if day_row:
            day = str(day_row["trade_date"])
            values = {
                str(r["series_code"]): r["risk_premium"]
                for r in conn.execute(
                    f"SELECT series_code, risk_premium FROM trade_risk_premium_raw "
                    f"WHERE trade_date=? AND series_code IN ({marks})",
                    (day, *ALL_SERIES),
                )
            }
            add("latest_premium", True,
                f"{day}：" + "，".join(f"{c}={values.get(c)}" for c in ALL_SERIES))
            raw["latest_premium"] = {"date": day, **values}
        else:
            add("latest_premium", False, "无 7 序列共同交易日数据")
    finally:
        conn.close()
    return out, raw


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="线上数据回补只读验收（2026-12-21 二期）")
    p.add_argument("--db", default=str(DEFAULT_DB), help="SQLite 主库路径")
    p.add_argument("--json", action="store_true", help="只输出 JSON 报告")
    args = p.parse_args(argv)
    checks, raw = collect(Path(args.db))
    ok = all(c["ok"] for c in checks)
    report = {"db": args.db, "ok": ok, "checks": checks, "facts": raw}
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print(f"数据回补验收：{args.db}")
        for c in checks:
            print(f"  [{'PASS' if c['ok'] else 'FAIL'}] {c['name']}: {c['detail']}")
        print(f"结论：{'全部通过' if ok else '未通过 —— 请先执行回补脚本'}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
