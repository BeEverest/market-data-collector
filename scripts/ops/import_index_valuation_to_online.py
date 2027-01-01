#!/usr/bin/env python3
"""把本地 SQLite 的指数 PE/PB（risk_premium）与 ROE 原始数据导入线上服务。

- 指数 PE/PB：读本地 ``trade_risk_premium_raw`` 中 12 个 PE + 12 个 PB 序列（含万得全A），
  按序列分组逐组 POST ``/api/import/risk_premium``（幂等 upsert + 重算该序列 6 窗口百分位）；
- 指数 ROE：读本地 ``trade_index_roe_raw``（11 指数，不含万得全A），分批 POST ``/api/import/index_roe``；
- 导入后经 ``/api/trade/raw?table=...`` 拉回线上数据，与本地逐行比对（值/收盘/ROE）。

用法：
    python3 scripts/ops/import_index_valuation_to_online.py --check-only
    python3 scripts/ops/import_index_valuation_to_online.py --username lili --password '***'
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
sys.path.insert(0, str(ROOT))

from market_data.premium_series import INDEX_PB_SERIES, INDEX_PE_SERIES  # noqa: E402

DEFAULT_BASE = "http://159.75.112.59:8000"
DEFAULT_DB = ROOT / "database" / "market_data.db"
DEFAULT_SERIES = tuple(s["code"] for s in INDEX_PE_SERIES) + tuple(
    s["code"] for s in INDEX_PB_SERIES)
ROE_CHUNK = 4000
TOL = 1e-6


def _num_close(a, b) -> bool:
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    return abs(float(a) - float(b)) <= TOL


def load_risk_premium(db_path: Path, series: list[str]) -> dict[str, list[dict]]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    marks = ",".join("?" for _ in series)
    cur = conn.execute(
        f"SELECT trade_date, series_code, risk_premium, close, source, collected_at "
        f"FROM trade_risk_premium_raw WHERE series_code IN ({marks}) "
        f"ORDER BY series_code, trade_date", tuple(series))
    grouped: dict[str, list[dict]] = {}
    for r in cur:
        item = {
            "trade_date": str(r["trade_date"])[:10],
            "series_code": str(r["series_code"]),
            "risk_premium": r["risk_premium"],
            "close": r["close"],
            "source": r["source"] or "",
            "collected_at": r["collected_at"] or "",
        }
        if item["trade_date"] and item["series_code"] in series:
            grouped.setdefault(item["series_code"], []).append(item)
    conn.close()
    return grouped


def load_index_roe(db_path: Path) -> list[dict]:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.execute(
        "SELECT trade_date, index_code, index_name, roe_ttm, source, collected_at "
        "FROM trade_index_roe_raw ORDER BY index_code, trade_date")
    rows = []
    for r in cur:
        rows.append({
            "trade_date": str(r["trade_date"])[:10],
            "index_code": str(r["index_code"]),
            "index_name": r["index_name"] or "",
            "roe_ttm": r["roe_ttm"],
            "source": r["source"] or "",
            "collected_at": r["collected_at"] or "",
        })
    conn.close()
    return rows


def _session(base: str, username: str, password: str) -> requests.Session:
    session = requests.Session()
    session.trust_env = False
    resp = session.post(base.rstrip("/") + "/api/auth/login",
                        json={"username": username, "password": password}, timeout=20)
    resp.raise_for_status()
    return session


def fetch_raw(session: requests.Session, base: str, table: str, limit: int) -> list[dict]:
    resp = session.get(base.rstrip("/") + "/api/trade/raw",
                       params={"table": table, "limit": limit}, timeout=300)
    resp.raise_for_status()
    data = resp.json()
    return list(data.get("rows") or [])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--base", default=DEFAULT_BASE)
    parser.add_argument("--db", type=Path, default=DEFAULT_DB)
    parser.add_argument("--username", default=os.environ.get("MDC_USERNAME", ""))
    parser.add_argument("--password", default=os.environ.get("MDC_PASSWORD", ""))
    parser.add_argument("--series", default="",
                        help="逗号分隔索引/估值序列代码；默认 12 个指数 PE + 12 个指数 PB")
    parser.add_argument("--with-roe", action="store_true", default=True,
                        help="同时导入 trade_index_roe_raw（默认开启）")
    parser.add_argument("--no-roe", dest="with_roe", action="store_false")
    parser.add_argument("--run-id", default="")
    parser.add_argument("--check-only", action="store_true", help="只读比对，不写入线上")
    args = parser.parse_args()

    if args.series.strip():
        series = [c.strip() for c in args.series.split(",") if c.strip()]
    else:
        series = list(DEFAULT_SERIES)

    if not args.db.is_file():
        raise SystemExit(f"本地库不存在：{args.db}")
    grouped = load_risk_premium(args.db, series)
    roe_rows = load_index_roe(args.db) if args.with_roe else []
    total_rp = sum(len(v) for v in grouped.values())
    print(f"本地 risk_premium：{len(series)} 序列 / {total_rp} 行；ROE：{len(roe_rows)} 行")

    session = _session(args.base, args.username, args.password)

    if not args.check_only:
        upserted = skipped = pct_rows = 0
        for code in series:
            rows = grouped.get(code) or []
            if not rows:
                print(f"  [跳过] {code}: 本地无数据")
                continue
            payload = {"rows": rows, "source": rows[0].get("source") or "本地数据导入",
                       "recompute": True}
            if args.run_id:
                payload["run_id"] = f"{args.run_id}_{code}"
            resp = session.post(args.base.rstrip("/") + "/api/import/risk_premium",
                                json=payload, timeout=300)
            if resp.status_code != 200:
                print(f"  [失败] {code}: HTTP {resp.status_code} {resp.text[:200]}")
                return 1
            body = resp.json()
            upserted += int(body.get("upserted") or 0)
            skipped += int(body.get("skipped") or 0)
            pct_rows += int(body.get("percentile_rows") or 0)
            print(f"  {code}: upsert {body.get('upserted')}，跳过 {body.get('skipped')}，"
                  f"百分位 {body.get('percentile_rows')}")
        print(f"risk_premium 导入完成：upsert {upserted}，跳过 {skipped}，百分位 {pct_rows}")

        if roe_rows:
            roe_upserted = roe_skipped = 0
            for begin in range(0, len(roe_rows), ROE_CHUNK):
                batch = roe_rows[begin:begin + ROE_CHUNK]
                payload = {"rows": batch, "source": batch[0].get("source") or "本地数据导入"}
                if args.run_id:
                    payload["run_id"] = f"{args.run_id}_roe"
                resp = session.post(args.base.rstrip("/") + "/api/import/index_roe",
                                    json=payload, timeout=300)
                if resp.status_code != 200:
                    print(f"ROE 导入失败 HTTP {resp.status_code}: {resp.text[:300]}")
                    return 1
                body = resp.json()
                roe_upserted += int(body.get("upserted") or 0)
                roe_skipped += int(body.get("skipped") or 0)
            print(f"index_roe 导入完成：upsert {roe_upserted}，跳过 {roe_skipped}")

    # ---------- 线上核验 ----------
    online_rp = fetch_raw(session, args.base, "risk_premium", 300000)
    online_map: dict[str, dict[str, dict]] = {}
    for r in online_rp:
        code = str(r.get("series_code") or "")
        if code not in grouped:
            continue
        day = str(r.get("trade_date") or "")[:10]
        online_map.setdefault(code, {})[day] = r
    mismatches: list[str] = []
    missing = 0
    for code, rows in grouped.items():
        by_day = online_map.get(code) or {}
        for row in rows:
            got = by_day.get(row["trade_date"])
            if got is None:
                missing += 1
                if len(mismatches) < 20:
                    mismatches.append(f"{code} {row['trade_date']} 线上缺失")
                continue
            if not _num_close(row.get("risk_premium"), got.get("risk_premium")):
                if len(mismatches) < 20:
                    mismatches.append(
                        f"{code} {row['trade_date']} risk_premium 本地={row.get('risk_premium')} "
                        f"线上={got.get('risk_premium')}")
            elif not _num_close(row.get("close"), got.get("close")):
                if len(mismatches) < 20:
                    mismatches.append(
                        f"{code} {row['trade_date']} close 本地={row.get('close')} 线上={got.get('close')}")
    print(f"线上核验 risk_premium：比对 {total_rp} 行，线上缺失 {missing} 行，"
          f"值不一致 {len(mismatches)} 处（最多展示 20）")
    for line in mismatches[:20]:
        print("  -", line)

    roe_missing = 0
    roe_mismatch = 0
    if roe_rows:
        online_roe = fetch_raw(session, args.base, "index_roe", 100000)
        online_roe_map = {(str(r.get("index_code")), str(r.get("trade_date"))[:10]): r
                          for r in online_roe}
        for row in roe_rows:
            got = online_roe_map.get((row["index_code"], row["trade_date"]))
            if got is None:
                roe_missing += 1
            elif not _num_close(row.get("roe_ttm"), got.get("roe_ttm")):
                roe_mismatch += 1
        print(f"线上核验 index_roe：比对 {len(roe_rows)} 行，线上缺失 {roe_missing} 行，"
              f"值不一致 {roe_mismatch} 行")

    if missing or mismatches or roe_missing or roe_mismatch:
        return 2
    print("通过：线上已包含本地全部 PE/PB/ROE 数据且逐行一致")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
