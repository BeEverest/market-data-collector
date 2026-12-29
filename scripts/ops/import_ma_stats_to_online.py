#!/usr/bin/env python3
"""把本地 SQLite 的 5/20/60 日均线统计原始数据导入线上服务（经 Web 同源接口）。

线上 SSH 不可达，走普通用户登录后的 ``POST /api/import/ma_stats`` 幂等 upsert，
再通过 ``GET /api/trade/raw?table=ma_stats`` 逐行比对本地数据。

用法：
    python3 scripts/ops/import_ma_stats_to_online.py --check-only
    python3 scripts/ops/import_ma_stats_to_online.py --username lili --password '***'
    python3 scripts/ops/import_ma_stats_to_online.py --base http://127.0.0.1:8000 ...
凭据也可放环境变量 ``MDC_USERNAME`` / ``MDC_PASSWORD``。
"""
from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_BASE = "http://159.75.112.59:8000"
DEFAULT_DB = ROOT / "database" / "market_data.db"
PCT_COLS = ("ma5_above_pct", "ma20_above_pct", "ma60_above_pct")
COUNT_COLS = (
    "ma5_above_cnt", "ma20_above_cnt", "ma60_above_cnt",
    "active_stock_cnt", "constituent_stock_cnt",
)
ALL_COLS = PCT_COLS + COUNT_COLS
CHUNK = 200


def load_local(db_path: Path) -> list[dict]:
    if not db_path.is_file():
        raise SystemExit(f"本地库不存在：{db_path}")
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.execute(
        "SELECT trade_date, " + ", ".join(ALL_COLS) +
        ", source, collected_at FROM trade_ma_stats_raw ORDER BY trade_date"
    )
    rows = []
    for r in cur:
        d = dict(r)
        for col in COUNT_COLS:
            if d[col] is not None:
                d[col] = int(d[col])
        for col in PCT_COLS:
            if d[col] is not None:
                d[col] = round(float(d[col]), 1)
        rows.append(d)
    conn.close()
    return rows


def _session(base: str, username: str, password: str) -> requests.Session:
    session = requests.Session()
    session.trust_env = False  # 绕过本机代理
    resp = session.post(base.rstrip("/") + "/api/auth/login",
                        json={"username": username, "password": password}, timeout=20)
    resp.raise_for_status()
    return session


def fetch_online(session: requests.Session, base: str) -> list[dict]:
    resp = session.get(base.rstrip("/") + "/api/trade/raw",
                       params={"table": "ma_stats", "limit": 5000}, timeout=60)
    resp.raise_for_status()
    data = resp.json()
    return list(data.get("rows") or [])


def compare(local: list[dict], online: list[dict]) -> tuple[list[str], int, int]:
    """返回 (线上与本地不一致的日期, 线上总行数, 线上八项齐全行数)。"""
    online_by_date = {str(r.get("trade_date") or "")[:10]: r for r in online}
    mismatches: list[str] = []
    for row in local:
        date = row["trade_date"]
        remote = online_by_date.get(date)
        if remote is None:
            mismatches.append(f"{date} 线上缺失")
            continue
        diff = []
        for c in PCT_COLS:
            lv, rv = row[c], remote.get(c)
            if lv is None and rv is None:
                continue
            if lv is None or rv is None or abs(float(lv) - float(rv)) > 1e-6:
                diff.append(f"{c}: 本地={lv} 线上={rv}")
        for c in COUNT_COLS:
            lv, rv = row[c], remote.get(c)
            lv = None if lv is None else int(lv)
            rv = None if rv is None else int(rv)
            if lv != rv:
                diff.append(f"{c}: 本地={lv} 线上={rv}")
        if diff:
            mismatches.append(f"{date} " + "; ".join(diff))
    complete = sum(1 for r in online if all(r.get(c) is not None for c in ALL_COLS))
    return mismatches, len(online), complete


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--username", default=os.environ.get("MDC_USERNAME", ""))
    parser.add_argument("--password", default=os.environ.get("MDC_PASSWORD", ""))
    parser.add_argument("--run-id", default="")
    parser.add_argument("--check-only", action="store_true", help="只读比对，不写入线上")
    args = parser.parse_args()

    local = load_local(args.db)
    if not local:
        raise SystemExit("本地 trade_ma_stats_raw 无数据")
    print(f"本地 {len(local)} 行：{local[0]['trade_date']} ~ {local[-1]['trade_date']}")

    session = _session(args.base, args.username, args.password)

    if not args.check_only:
        total_upserted = 0
        for begin in range(0, len(local), CHUNK):
            batch = local[begin:begin + CHUNK]
            payload = {"rows": batch, "source": batch[0].get("source") or "本地数据导入"}
            if args.run_id:
                payload["run_id"] = args.run_id
            resp = session.post(args.base.rstrip("/") + "/api/import/ma_stats",
                                json=payload, timeout=120)
            if resp.status_code != 200:
                print(f"导入失败 HTTP {resp.status_code}: {resp.text[:500]}")
                return 1
            body = resp.json()
            total_upserted += int(body.get("upserted") or 0)
            print(f"  批次 {begin // CHUNK + 1}: upsert {body.get('upserted')}，"
                  f"跳过 {body.get('skipped')}，{body.get('first_date')} ~ {body.get('last_date')}")
            if body.get("invalid"):
                print("  跳过明细：", body["invalid"][:5])
        print(f"导入完成：共 upsert {total_upserted} 行")

    online = fetch_online(session, args.base)
    mismatches, total, complete = compare(local, online)
    print(f"线上核验：共 {total} 行，八项齐全 {complete} 行，不一致 {len(mismatches)} 行")
    for item in mismatches[:20]:
        print("  -", item)
    if total < len(local) or mismatches:
        return 2
    print("通过：线上已包含本地全部数据且三项占比、五项数量逐行一致")
    return 0


if __name__ == "__main__":
    sys.exit(main())
