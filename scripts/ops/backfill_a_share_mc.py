"""把已落库交易所每日概况中的沪深总市值回填到日频 A股总市值原始表。

A_SHARE_MC 由宏观月度采集改为日交易采集（trade_a_share_mc_raw）后，
用本脚本一次性把 trade_exchange_raw 历史中的沪市市价总值（亿元）与深市总市值（元）
按交易日回填，保证图10 A股总市值/M2、图11 巴菲特指标与派生指标历史不断档。

幂等：按业务键 AMC_{YYYYMMDD} upsert，不删除任何既有行。
"""
from __future__ import annotations

import argparse
import sqlite3
from pathlib import Path

DEFAULT_DB = Path(__file__).resolve().parents[2] / "database" / "market_data.db"


def backfill(db_path: Path) -> int:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        rows = conn.execute(
            """SELECT trade_date, sse_total_mv, szse_total_mv
               FROM trade_exchange_raw
               WHERE sse_total_mv IS NOT NULL AND szse_total_mv IS NOT NULL
               ORDER BY trade_date"""
        ).fetchall()
        records = []
        for r in rows:
            sse = r["sse_total_mv"]
            szse_yuan = r["szse_total_mv"]
            if sse is None or szse_yuan is None:
                continue
            szse_yi = None if szse_yuan is None else float(szse_yuan) / 1e8
            total = (float(sse) if sse is not None else 0.0) + (szse_yi or 0.0)
            records.append((
                "AMC_" + str(r["trade_date"]).replace("-", ""),
                r["trade_date"],
                None if sse is None else float(sse),
                None if szse_yuan is None else float(szse_yuan),
                round(total, 4),
                "上交所/深交所每日概况（akshare 封装）· 历史回填",
                "",
                "",
            ))
        if records:
            conn.executemany(
                """INSERT INTO trade_a_share_mc_raw(
                    biz_key, trade_date, sse_total_mv, szse_total_mv, a_share_mc,
                    source, collected_at, run_id
                ) VALUES(?,?,?,?,?,?,?,?)
                ON CONFLICT(biz_key) DO UPDATE SET
                    sse_total_mv=COALESCE(excluded.sse_total_mv, trade_a_share_mc_raw.sse_total_mv),
                    szse_total_mv=COALESCE(excluded.szse_total_mv, trade_a_share_mc_raw.szse_total_mv),
                    a_share_mc=excluded.a_share_mc""",
                records,
            )
            conn.commit()
        return len(records)
    finally:
        conn.close()


if __name__ == "__main__":
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
    from market_data.storage import init_schema

    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--db", type=Path, default=DEFAULT_DB)
    args = ap.parse_args()
    init_schema(args.db)
    n = backfill(args.db)
    print(f"已回填 trade_a_share_mc_raw：{n} 行")
