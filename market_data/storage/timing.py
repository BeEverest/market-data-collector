"""接口监控与运行统计读写：接口调用记录、耗时、采集统计、状态汇总。

原为根目录 ``storage.py`` 的一部分，按职责拆分后归入本模块；
调用方统一 ``from market_data.storage import ...``。
"""
from __future__ import annotations

from typing import Any

from datetime import date, datetime, timedelta
from pathlib import Path
from uuid import uuid4

import pandas as pd

from .core import RUN_FIELDS, collection_stat_biz_key, connect, init_schema, run_biz_key

def append_interface_runs(path: str | Path, records: list[dict]) -> int:
    if not records:
        return 0
    init_schema(path)
    seq_map: dict[tuple[str, str, str], int] = {}
    rows = []
    for rec in records:
        run_id = str(rec.get("run_id", ""))
        interface_key = str(rec.get("interface_key", ""))
        run_time = str(rec.get("run_time", ""))
        seq_key = (run_id, interface_key, run_time)
        seq = seq_map.get(seq_key, 0) + 1
        seq_map[seq_key] = seq
        attempts = rec.get("attempts", 0)
        row_count = rec.get("rows", 0)
        duration = rec.get("duration_sec", 0)
        attempts = 0 if pd.isna(attempts) else int(attempts)
        row_count = 0 if pd.isna(row_count) else int(row_count)
        duration = 0.0 if pd.isna(duration) else float(duration)
        rows.append((
            rec.get("biz_key") or run_biz_key(run_id, interface_key, run_time, seq),
            run_id, str(rec.get("run_type", "")), str(rec.get("run_date", "")),
            run_time, str(rec.get("category", "")), interface_key,
            str(rec.get("interface_name", "")), str(rec.get("params", "") or "{}"),
            str(rec.get("status", "")), attempts, row_count,
            str(rec.get("error", "") or ""), duration,
        ))
    with connect(path) as conn:
        conn.executemany(
            """
            INSERT INTO interface_run(
                biz_key, run_id, run_type, run_date, run_time, category,
                interface_key, interface_name, params, status, attempts, rows,
                error, duration_sec
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                status=excluded.status, attempts=excluded.attempts, rows=excluded.rows,
                error=excluded.error, duration_sec=excluded.duration_sec
            """,
            rows,
        )
    return len(rows)

def append_api_timing(path: str | Path, records: list[dict]) -> int:
    """写入看板接口耗时记录（一条请求一条）。失败不影响主请求，由调用方兜底。

    保留最近 N 条，避免高频只读请求无限膨胀；清理只删本表，绝不触碰采集原数据。
    """
    if not records:
        return 0
    init_schema(path)
    rows = []
    for rec in records:
        req_time = str(rec.get("req_time", ""))
        biz_key = str(rec.get("biz_key") or uuid4().hex)
        # 两次 rec.get 之间 mypy 无法收窄 Optional，先取到局部变量
        _build, _bytes = rec.get("build_ms"), rec.get("resp_bytes")
        rows.append((
            biz_key, req_time,
            str(rec.get("req_date") or req_time[:10]),
            str(rec.get("path", "")), str(rec.get("method", "GET")),
            int(rec.get("status_code", 200)), int(rec.get("duration_ms", 0)),
            str(rec.get("cache_status", "miss")),
            None if _build is None else int(_build),
            None if _bytes is None else int(_bytes),
            str(rec.get("params", "") or "{}"),
        ))
    with connect(path) as conn:
        conn.executemany(
            """
            INSERT INTO api_timing(
                biz_key, req_time, req_date, path, method, status_code,
                duration_ms, cache_status, build_ms, resp_bytes, params
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO NOTHING
            """,
            rows,
        )
        conn.execute(
            """
            DELETE FROM api_timing WHERE biz_key IN (
                SELECT biz_key FROM api_timing ORDER BY req_time DESC, rowid DESC
                LIMIT -1 OFFSET ?
            )
            """,
            (API_TIMING_KEEP,),
        )
    return len(rows)

def read_api_timing(
    path: str | Path,
    *,
    start: str | None = None,
    end: str | None = None,
    cache_status: str | None = None,
    keyword: str | None = None,
    limit: int = 5000,
) -> "pd.DataFrame":
    """读取看板接口耗时明细，按时间倒序。start/end 为 YYYY-MM-DD 闭区间。"""
    init_schema(path)
    clauses: list[str] = []
    args: list[object] = []
    if start:
        clauses.append("req_date >= ?")
        args.append(str(start))
    if end:
        clauses.append("req_date <= ?")
        args.append(str(end))
    if cache_status:
        clauses.append("cache_status = ?")
        args.append(str(cache_status))
    if keyword:
        clauses.append("(path LIKE ? OR params LIKE ?)")
        kw = f"%{keyword}%"
        args.extend([kw, kw])
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    sql = (
        "SELECT biz_key, req_time, req_date, path, method, status_code, "
        "duration_ms, cache_status, build_ms, resp_bytes, params "
        f"FROM api_timing{where} ORDER BY req_time DESC, rowid DESC LIMIT ?"
    )
    args.append(max(1, min(int(limit), 20000)))
    with connect(path) as conn:
        return pd.read_sql_query(sql, conn, params=args)

def delete_api_timing(path: str | Path, biz_keys: list[str]) -> int:
    """按 biz_key 批量删除看板接口耗时记录，返回实际删除条数。

    只删本表的监控记录，绝不触碰采集原数据；biz_key 是主键，不会误删同秒请求。
    分批执行避免超长 IN 列表触发 SQLite 参数上限。
    """
    keys = [str(k).strip() for k in (biz_keys or []) if str(k or "").strip()]
    if not keys:
        return 0
    init_schema(path)
    with connect(path) as conn:
        before = conn.total_changes
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            ph = ",".join("?" for _ in chunk)
            conn.execute(f"DELETE FROM api_timing WHERE biz_key IN ({ph})", chunk)
        return conn.total_changes - before

def delete_api_timing_before(path: str | Path, keep_days: int = 7) -> dict:
    """保留最近 N 个自然日的耗时记录，删除更早的；返回清理结果。

    刻意**以数据最新日为锚点，而不是自然今天**：服务停机较久时若按今天算，
    历史记录会被一次性清空。锚点同时不超过今天，避免未来脏数据误删。
    keep_days 至少为 1，因此无论何时执行都至少保留最新一天的记录。
    """
    try:
        days = int(keep_days)
    except (ValueError, TypeError):
        raise ValueError("keep_days 应为 1~3650 的整数")
    if not 1 <= days <= 3650:
        raise ValueError("keep_days 应为 1~3650 的整数")
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute("SELECT MAX(req_date) AS d FROM api_timing").fetchone()
        latest = str(row["d"] or "")[:10] if row else ""
        if not latest:
            return {"deleted": 0, "latest": "", "cutoff": "", "keep_days": days}
        anchor = min(latest, date.today().isoformat())
        try:
            cutoff = (date.fromisoformat(anchor) - timedelta(days=days - 1)).isoformat()
        except ValueError:
            return {"deleted": 0, "latest": latest, "cutoff": "", "keep_days": days}
        cur = conn.execute("DELETE FROM api_timing WHERE req_date < ?", (cutoff,))
        return {"deleted": cur.rowcount, "latest": latest,
                "cutoff": cutoff, "keep_days": days}

API_TIMING_KEEP = 20000

def api_timing_stats(
    path: str | Path,
    *,
    start: str | None = None,
    end: str | None = None,
) -> dict:
    """看板接口耗时汇总：调用数/成功率/缓存分布/分位数，按路径分组。

    分位数用 pandas quantile 在明细上计算，避免 SQLite 版本差异。
    """
    df = read_api_timing(path, start=start, end=end, limit=20000)
    empty = {
        "total": 0, "success": 0, "failed": 0, "success_rate": 0.0,
        "avg_ms": 0.0, "p50_ms": 0.0, "p90_ms": 0.0, "p95_ms": 0.0,
        "p99_ms": 0.0, "max_ms": 0.0, "min_ms": 0.0,
        "memory_hits": 0, "ads_hits": 0, "misses": 0, "cache_hit_rate": 0.0,
        "by_path": [], "daily": [],
    }
    if df.empty:
        return empty

    dur = df["duration_ms"].astype(float)
    ok = int((df["status_code"] < 400).sum())
    total = int(len(df))
    cache_counts = df["cache_status"].value_counts().to_dict()
    mem = int(cache_counts.get("memory", 0))
    ads = int(cache_counts.get("ads", 0))
    miss = int(cache_counts.get("miss", 0))

    def q(p: float) -> float:
        return round(float(dur.quantile(p)), 1)

    by_path: list[dict[str, Any]] = []
    for p, g in df.groupby("path", sort=False):
        gd = g["duration_ms"].astype(float)
        by_path.append({
            "path": str(p), "calls": int(len(g)),
            "avg_ms": round(float(gd.mean()), 1),
            "p95_ms": round(float(gd.quantile(0.95)), 1),
            "max_ms": round(float(gd.max()), 1),
        })
    by_path.sort(key=lambda x: x["calls"], reverse=True)

    daily = []
    for day, g in df.groupby("req_date", sort=True):
        gd = g["duration_ms"].astype(float)
        daily.append({
            "date": str(day), "calls": int(len(g)),
            "avg_ms": round(float(gd.mean()), 1),
            "p95_ms": round(float(gd.quantile(0.95)), 1),
        })

    return {
        "total": total, "success": ok, "failed": total - ok,
        "success_rate": round(ok / total * 100, 1),
        "avg_ms": round(float(dur.mean()), 1),
        "p50_ms": q(0.50), "p90_ms": q(0.90), "p95_ms": q(0.95),
        "p99_ms": q(0.99),
        "max_ms": round(float(dur.max()), 1),
        "min_ms": round(float(dur.min()), 1),
        "memory_hits": mem, "ads_hits": ads, "misses": miss,
        "cache_hit_rate": round((mem + ads) / total * 100, 1),
        "by_path": by_path, "daily": daily[-30:],
    }

def append_collection_stats(
    path: str | Path,
    records: list[dict],
) -> int:
    """写入每次采集按类别/细分口径的入库行数（同 run_id+类别+代码覆盖）。

    records 每项：run_id / run_type / run_date / category / code / name / rows / collected_at。
    """
    if not records:
        return 0
    init_schema(path)
    rows = []
    for rec in records:
        run_id = str(rec.get("run_id", ""))
        category = str(rec.get("category", ""))
        code = str(rec.get("code", ""))
        rows.append((
            collection_stat_biz_key(run_id, category, code),
            run_id, str(rec.get("run_type", "")), str(rec.get("run_date", "")),
            category, code, str(rec.get("name", "") or ""),
            int(rec.get("rows", 0) or 0), str(rec.get("collected_at", "") or ""),
        ))
    with connect(path) as conn:
        conn.executemany(
            """
            INSERT INTO collection_stat(
                biz_key, run_id, run_type, run_date, category, code, name, rows, collected_at
            ) VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                name=excluded.name, rows=excluded.rows, collected_at=excluded.collected_at
            """,
            rows,
        )
    return len(rows)

def read_collection_stats(path: str | Path) -> pd.DataFrame:
    """读取全部采集量统计，按运行时间倒序。"""
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT run_id, run_type, run_date, category, code, name, rows, collected_at "
            "FROM collection_stat ORDER BY run_date DESC, run_id DESC, category, code"
        ).fetchall()
    return pd.DataFrame([dict(r) for r in rows])


# ---------- 读取 ----------

def read_interface_runs(path: str | Path) -> pd.DataFrame:
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            """SELECT run_id, run_type, run_date, run_time, category, interface_key,
                      interface_name, params, status, attempts, rows, error, duration_sec
               FROM interface_run ORDER BY run_time ASC"""
        ).fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=[c for c in RUN_FIELDS if c != "biz_key"])

def scheduled_run_history(path: str | Path, limit: int = 5) -> list[dict]:
    """最近 N 次定时调度运行（按 run_id 聚合），供任务调度页真实展示，杜绝硬编码。

    定时调度的交易采集以 run_type='scheduled' 落监控；按 run_id 聚合运行时间、
    接口调用数、失败数与耗时，返回给前端表格。
    """
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            """SELECT run_id, MAX(run_time) AS run_time, COUNT(*) AS calls,
                      SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,
                      SUM(COALESCE(duration_sec, 0)) AS duration
               FROM interface_run
               WHERE run_type='scheduled'
               GROUP BY run_id
               ORDER BY run_time DESC
               LIMIT ?""",
            (limit,),
        ).fetchall()
    result = []
    for r in rows:
        failed = int(r["failed"] or 0)
        result.append({
            "run_time": r["run_time"],
            "run_id": r["run_id"],
            "status": "failed" if failed else "success",
            "calls": int(r["calls"] or 0),
            "failed": failed,
            "duration_sec": round(float(r["duration"] or 0), 1),
        })
    return result

def macro_stats(path: str | Path) -> dict[str, dict]:
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT code, COUNT(*) AS n, MIN(date) AS first_date, MAX(date) AS last_date "
            "FROM macro_observation GROUP BY code"
        ).fetchall()
    return {r["code"]: {
        "rows": int(r["n"]), "first_date": r["first_date"], "last_date": r["last_date"]
    } for r in rows}

def etf_stats(path: str | Path) -> dict[str, dict]:
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT code, COUNT(*) AS n, MIN(trade_date) AS first_date, "
            "MAX(trade_date) AS last_date FROM etf_observation GROUP BY code"
        ).fetchall()
    return {r["code"]: {
        "rows": int(r["n"]), "first_date": r["first_date"], "last_date": r["last_date"]
    } for r in rows}

def index_stats(path: str | Path) -> dict[str, dict]:
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT code, COUNT(*) AS n, MIN(trade_date) AS first_date, "
            "MAX(trade_date) AS last_date FROM index_observation GROUP BY code"
        ).fetchall()
    return {r["code"]: {
        "rows": int(r["n"]), "first_date": r["first_date"], "last_date": r["last_date"]
    } for r in rows}

def status_counts(path: str | Path) -> dict:
    init_schema(path)
    today = datetime.now().strftime("%Y-%m-%d")
    with connect(path) as conn:
        macro = conn.execute(
            "SELECT COUNT(*) AS rows, COUNT(DISTINCT code) AS codes FROM macro_observation"
        ).fetchone()
        etf = conn.execute(
            "SELECT COUNT(*) AS rows, COUNT(DISTINCT code) AS codes FROM etf_observation"
        ).fetchone()
        index = conn.execute(
            "SELECT COUNT(*) AS rows, COUNT(DISTINCT code) AS codes FROM index_observation"
        ).fetchone()
        trade = conn.execute(
            "SELECT COUNT(*) AS rows FROM trade_observation"
        ).fetchone()
        raw_rows = {}
        for tname, tkey in [("exchange", "trade_exchange_raw"),
                            ("a_share_mc", "trade_a_share_mc_raw"),
                            ("margin", "trade_margin_raw"),
                            ("snapshot", "trade_snapshot_raw"), ("breadth", "trade_breadth_raw"),
                            ("congestion", "trade_congestion_raw"),
                            ("risk_premium", "trade_risk_premium_raw"),
                            ("bond_yield", "trade_bond_yield_raw"),
                            ("index_futures", "trade_index_futures_raw")]:
            raw_rows[tname] = int(conn.execute(
                f"SELECT COUNT(*) AS n FROM {tkey}"
            ).fetchone()["n"])
        failed = conn.execute(
            "SELECT COUNT(*) AS n FROM interface_run WHERE status='failed'"
        ).fetchone()["n"]
        today_calls = conn.execute(
            "SELECT COUNT(*) AS n FROM interface_run WHERE run_date=?", (today,)
        ).fetchone()["n"]
        today_failed = conn.execute(
            "SELECT COUNT(*) AS n FROM interface_run WHERE run_date=? AND status='failed'",
            (today,),
        ).fetchone()["n"]
        # 当日净新增：new_row_log 仅记录真正 INSERT 的业务行；幂等 upsert 的 UPDATE 分支不计入。
        today_new: dict[str, int] = {}
        for row in conn.execute(
            "SELECT category, COUNT(*) AS n FROM new_row_log "
            "WHERE run_date=? GROUP BY category", (today,)
        ):
            today_new[row["category"]] = int(row["n"] or 0)
        # 当日接口写入行数累计（含重复采集/全历史接口返回），仅用于对账，不再作为「新增」展示。
        today_written: dict[str, int] = {}
        for row in conn.execute(
            "SELECT category, SUM(rows) AS rows FROM collection_stat "
            "WHERE run_date=? GROUP BY category", (today,)
        ):
            today_written[row["category"]] = int(row["rows"] or 0)
        last = conn.execute(
            "SELECT run_id, run_date, run_time, run_type FROM interface_run "
            "ORDER BY run_time DESC LIMIT 1"
        ).fetchone()
        last_run = dict(last) if last else {}
        # 最近一次运行的各项指标采集数量（按 run_id 从 collection_stat 汇总）。
        # 兼容：Choice 导入等 run 不写 collection_stat，此时 last_counts 为空。
        last_counts: dict[str, dict[str, int]] = {}
        if last_run.get("run_id"):
            for row in conn.execute(
                "SELECT category, COUNT(DISTINCT code) AS codes, "
                "SUM(rows) AS rows FROM collection_stat WHERE run_id=? "
                "GROUP BY category",
                (last_run["run_id"],),
            ):
                last_counts[row["category"]] = {
                    "codes": int(row["codes"]), "rows": int(row["rows"]),
                }
    return {
        "macro_rows": int(macro["rows"]), "macro_indicators": int(macro["codes"]),
        "etf_rows": int(etf["rows"]), "etf_codes": int(etf["codes"]),
        "index_rows": int(index["rows"]), "index_codes": int(index["codes"]),
        "trade_rows": int(trade["rows"]), "trade_raw_rows": raw_rows,
        "today_new": today_new, "today_written": today_written,
        "failed_total": int(failed), "today_calls": int(today_calls),
        "today_failed": int(today_failed),
        "last_run": last_run,
        "last_counts": last_counts,
    }


# ---------- ETF 配置 ----------
