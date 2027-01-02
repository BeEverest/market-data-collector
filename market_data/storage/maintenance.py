"""数据清理与运维：清理预览 / 执行、监控清理、清空入口（采集原数据永不清理）。

原为根目录 ``storage.py`` 的一部分，按职责拆分后归入本模块；
调用方统一 ``from market_data.storage import ...``。
"""
from __future__ import annotations

from pathlib import Path

from .core import ETF_VERSION_KEY, _bump_key, _bumps_version, connect, init_schema, logger

CLEAN_TARGETS = {
    "macro": {"table": "macro_observation", "date_col": "date", "date_len": 7, "zfill": 0},
    "etf": {"table": "etf_observation", "date_col": "trade_date", "date_len": 10, "zfill": 6},
    "index": {"table": "index_observation", "date_col": "trade_date", "date_len": 10, "zfill": 6},
}

# 系统硬规则：采集原数据是权威资产，不得进入任何自动/批量清理范围。
# 交易 12 张 *_raw 表尤其不可删除；观测表只能在用户显式确认后按口径清理。

IMMUTABLE_RAW_TABLES = (
    "trade_exchange_raw", "trade_a_share_mc_raw", "trade_margin_raw", "trade_snapshot_raw",
    "trade_breadth_raw", "trade_congestion_raw", "trade_risk_premium_raw",
    "trade_bond_yield_raw", "trade_index_futures_raw",
    "trade_index_futures_contract_raw",
    "trade_index_roe_raw", "trade_high_low_raw", "trade_ma_stats_raw",
    "trade_hs300_dd_raw",
    "trade_fear_greed_raw",
)

COLLECTED_DATA_TABLES = IMMUTABLE_RAW_TABLES + tuple(
    spec["table"] for spec in CLEAN_TARGETS.values()
)

def _clean_scope(category: str, code: str | None, start: str | None,
                 end: str | None) -> tuple[str, str, list]:
    if category not in CLEAN_TARGETS:
        raise ValueError(f"category 应为 {', '.join(CLEAN_TARGETS)}")
    spec = CLEAN_TARGETS[category]
    if spec["table"] in IMMUTABLE_RAW_TABLES:
        raise ValueError(f"系统规则禁止清理采集原数据表：{spec['table']}")
    clauses: list[str] = []
    args: list = []
    if code:
        c = str(code).strip()
        if spec["zfill"]:
            c = c.zfill(int(str(spec["zfill"])))
        clauses.append("code=?")
        args.append(c)
    if start:
        clauses.append(f"{spec['date_col']}>=?")
        args.append(str(start)[:int(str(spec["date_len"]))])
    if end:
        clauses.append(f"{spec['date_col']}<=?")
        args.append(str(end)[:int(str(spec["date_len"]))])
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return str(spec["table"]), where, args

def preview_clean(path: str | Path, category: str, code: str | None = None,
                  start: str | None = None, end: str | None = None) -> dict:
    """预览按类别/代码/时间范围将删除的行数，不修改任何数据。"""
    init_schema(path)
    table, where, args = _clean_scope(category, code, start, end)
    with connect(path) as conn:
        matched = conn.execute(
            f"SELECT COUNT(*) AS n FROM {table}{where}", args
        ).fetchone()["n"]
        total = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
        sample = conn.execute(
            f"SELECT code, {CLEAN_TARGETS[category]['date_col']} AS d "
            f"FROM {table}{where} ORDER BY d DESC LIMIT 3", args
        ).fetchall()
    return {
        "category": category,
        "code": str(code).strip() if code else "",
        "start": str(start) if start else "",
        "end": str(end) if end else "",
        "matched": int(matched),
        "total": int(total),
        "sample": [{"code": r["code"], "date": r["d"]} for r in sample],
    }

@_bumps_version
def clean_data(path: str | Path, category: str, code: str | None = None,
               start: str | None = None, end: str | None = None) -> dict:
    """按类别/代码/时间范围删除观测数据，返回删除行数与剩余行数。"""
    init_schema(path)
    table, where, args = _clean_scope(category, code, start, end)
    with connect(path) as conn:
        before = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
        cur = conn.execute(f"DELETE FROM {table}{where}", args)
        deleted = cur.rowcount
        after = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
    result = {
        "category": category,
        "code": str(code).strip() if code else "",
        "start": str(start) if start else "",
        "end": str(end) if end else "",
        "deleted": int(deleted),
        "before": int(before),
        "after": int(after),
    }
    logger.warning("按口径清理数据：%s", result)
    if category == "etf" and result["deleted"]:
        # ETF 行被删除后 DWS 环比宽表会多出已不存在的代码，必须标记重建
        try:
            with connect(path) as conn:
                _bump_key(conn, ETF_VERSION_KEY)
        except Exception as exc:  # noqa: BLE001
            logger.debug("清理后推进 ETF 数据版本失败：%s", exc)
    return result


# ---------- 接口监控记录清理（仅 interface_run） ----------

def _monitor_scope(start: str | None, end: str | None, status: str | None,
                   run_type: str | None, category: str | None,
                   keyword: str | None) -> tuple[str, list]:
    clauses: list[str] = []
    args: list = []
    if start:
        clauses.append("run_date>=?")
        args.append(str(start)[:10])
    if end:
        clauses.append("run_date<=?")
        args.append(str(end)[:10])
    if status:
        clauses.append("status=?")
        args.append(str(status).strip())
    if run_type:
        clauses.append("run_type=?")
        args.append(str(run_type).strip())
    if category:
        clauses.append("category=?")
        args.append(str(category).strip())
    if keyword:
        kw = str(keyword).strip()
        if kw:
            clauses.append(
                "(interface_key LIKE ? OR interface_name LIKE ? OR error LIKE ?)"
            )
            args.extend([f"%{kw}%"] * 3)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return where, args

def preview_monitor_clean(path: str | Path, start: str | None = None,
                          end: str | None = None, status: str | None = None,
                          run_type: str | None = None, category: str | None = None,
                          keyword: str | None = None) -> dict:
    """预览将删除的接口监控记录数，不修改数据。"""
    init_schema(path)
    where, args = _monitor_scope(start, end, status, run_type, category, keyword)
    with connect(path) as conn:
        matched = conn.execute(
            f"SELECT COUNT(*) AS n FROM interface_run{where}", args
        ).fetchone()["n"]
        total = conn.execute("SELECT COUNT(*) AS n FROM interface_run").fetchone()["n"]
        sample = conn.execute(
            "SELECT interface_name, run_date, status FROM interface_run"
            f"{where} ORDER BY run_time DESC LIMIT 3", args
        ).fetchall()
    return {
        "matched": int(matched), "total": int(total),
        "sample": [{"name": r["interface_name"], "date": r["run_date"],
                    "status": r["status"]} for r in sample],
    }

def clean_monitor_data(path: str | Path, start: str | None = None,
                       end: str | None = None, status: str | None = None,
                       run_type: str | None = None, category: str | None = None,
                       keyword: str | None = None) -> dict:
    """按口径删除接口监控记录，返回删除与剩余行数；不影响业务数据表。"""
    init_schema(path)
    where, args = _monitor_scope(start, end, status, run_type, category, keyword)
    with connect(path) as conn:
        before = conn.execute("SELECT COUNT(*) AS n FROM interface_run").fetchone()["n"]
        cur = conn.execute(f"DELETE FROM interface_run{where}", args)
        deleted = cur.rowcount
        after = conn.execute("SELECT COUNT(*) AS n FROM interface_run").fetchone()["n"]
    result = {"deleted": int(deleted), "before": int(before), "after": int(after)}
    logger.warning("按口径清理接口监控记录：%s", result)
    return result


# ---------- 可清理数据（按需调用，服务启动不会触发） ----------
# 采集原数据（观测表 + 交易 *_raw 表）永不进入 clear_all；
# 观测表的按口径删除只走 clean_data()，且必须由用户在危险操作中显式确认。

CLEAR_TABLES = [
    "interface_run", "etf_config", "index_config", "scheduler_config", "scheduled_task",
    "meta", "export_log", "collection_stat", "new_row_log",
]

def clear_all(path: str | Path) -> dict[str, int]:
    """清空可清理数据，仅保留表结构；采集原数据永不删除。

    清空范围仅限监控、配置、元信息、导出记录与采集统计。
    `macro_observation` / `etf_observation` / `index_observation` 与 6 张交易
    `*_raw` 表属于采集原数据，任何自动或批量清理都不得触碰。
    config.json 作为配置镜像/回滚基线不在此清除（其 etf/index 段仍作为默认配置来源）。
    """
    conflict = set(CLEAR_TABLES) & set(COLLECTED_DATA_TABLES)
    if conflict:
        raise RuntimeError(f"系统规则冲突：采集原数据不得进入清理范围：{sorted(conflict)}")

    init_schema(path)
    removed: dict[str, int] = {}
    with connect(path) as conn:
        for table in CLEAR_TABLES:
            n = conn.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
            conn.execute(f"DELETE FROM {table}")
            removed[table] = int(n)
        # 自增计数归零（export_log.id），使库完全回到初始状态
        conn.execute(
            "DELETE FROM sqlite_sequence WHERE name IN ('export_log')"
        )
    logger.info("已清空 SQLite 可清理数据（采集原数据已保护）：%s", removed)
    return removed
