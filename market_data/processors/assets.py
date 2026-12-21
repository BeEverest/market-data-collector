"""数据资产：表清单、采集指标、数据质量。

三个视图共用一套口径，避免页面之间各算各的：

- **表**：结构来自 ``sqlite_master`` / ``PRAGMA``，体积来自 ``dbstat``，
  行数与日期范围现场 ``COUNT`` / ``MIN`` / ``MAX``。释义来自 ``schema_catalog``，
  与 ``docs/数据字典.md`` 同源。
- **采集指标**：宏观采集值与宏观指标（派生计算）按 ``code`` 聚合出「覆盖期数与最新期」；
  ETF / 指数看标的数与交易日覆盖；交易源按表聚合；接口维度取 ``interface_run``
  近 30 天的成功率与耗时。
- **数据质量**：五维打分（新鲜度 / 完整性 / 连续性 / 一致性 / 采集健康）。
  基准日取「最近已结束的交易日」，来自磁盘上的交易日历，**不联网**——
  质量接口不能因为拉日历把响应拖到十几秒。

性能：28 张表各一次 ``COUNT(*)`` 加一次 ``dbstat`` 全表扫描，约 80~150 ms；
结果按 60 秒 TTL 缓存，页面来回切换不重复扫库。
"""
from __future__ import annotations

import json
import threading
import time
from contextlib import closing
from datetime import date, datetime
from pathlib import Path

import market_data.storage as storage

from ..schema_catalog import (
    COMMON_COLUMNS,
    CONSISTENCY_CHECKS,
    DATE_COLUMNS,
    GROUP_KIND,
    GROUPS,
    INDEXES,
    QUALITY_CHECKS,
    TABLES,
    TRADE_SOURCE_NAMES,
    TRADE_SOURCE_TABLES,
)

ROOT = Path(__file__).resolve().parents[2]
CAL_FILE = ROOT / "data" / "trade_calendar.json"

_TTL_SEC = 60.0
_CACHE: dict[str, tuple[float, dict]] = {}
_CACHE_LOCK = threading.Lock()

# 收盘前的当日数据视为未到：15:30 之前把基准日退到上一个交易日
_MARKET_CLOSE = 15 * 60 + 30

# 新鲜度容差（按交易日计）：两融 T+1 披露，其余当日应有
_FRESH_TOL = {"daily": 0, "daily_t1": 1, "monthly": 2}


# ---------------------------------------------------------------- 公共件
def _cached(key: str, builder):
    now = time.time()
    with _CACHE_LOCK:
        hit = _CACHE.get(key)
        if hit and now - hit[0] < _TTL_SEC:
            return hit[1]
    value = builder()
    with _CACHE_LOCK:
        _CACHE[key] = (now, value)
    return value


def clear_cache() -> None:
    """数据变更或手动刷新时丢弃缓存（接口层可调用）。"""
    with _CACHE_LOCK:
        _CACHE.clear()


def _trading_dates() -> list[str]:
    """读磁盘交易日历，不联网。缺文件或损坏时返回空列表，调用方退回自然日。"""
    try:
        raw = json.loads(CAL_FILE.read_text(encoding="utf-8"))
        dates = raw.get("dates") if isinstance(raw, dict) else raw
        return [str(d) for d in (dates or []) if d]
    except (OSError, ValueError, TypeError):
        return []


def _last_completed_trade_day(dates: list[str], now: datetime | None = None) -> str:
    """最近一个「已收盘」的交易日；今天尚未收盘则退一个交易日。"""
    now = now or datetime.now()
    today = now.date().isoformat()
    past = [d for d in dates if d <= today]
    if not past:
        return ""
    last = past[-1]
    if last == today and now.hour * 60 + now.minute < _MARKET_CLOSE:
        return past[-2] if len(past) > 1 else ""
    return last


def _table_names(conn) -> list[str]:
    return [str(r[0]) for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]


def _index_names(conn, table: str) -> list[str]:
    """显式索引名；不含 SQLite 为主键/UNIQUE 自动建的 sqlite_autoindex_*。"""
    return [str(r[1]) for r in conn.execute(f'PRAGMA index_list("{table}")')
            if not str(r[1]).startswith("sqlite_autoindex_")]


def _all_index_names(conn, table: str) -> list[str]:
    return [str(r[1]) for r in conn.execute(f'PRAGMA index_list("{table}")')]


def _size_map(conn) -> dict[str, int]:
    try:
        return {str(r[0]): int(r[1] or 0) for r in conn.execute(
            "SELECT name, SUM(pgsize) FROM dbstat GROUP BY name")}
    except Exception:  # noqa: BLE001 - 未编译 dbstat 时退化，不阻断页面
        return {}


def _span(conn, table: str, columns: list[str]) -> dict | None:
    for cand in DATE_COLUMNS:
        if cand not in columns:
            continue
        try:
            mn, mx = conn.execute(f'SELECT MIN("{cand}"), MAX("{cand}") FROM "{table}"').fetchone()
        except Exception:  # noqa: BLE001
            return None
        if mn is not None:
            return {"column": cand, "oldest": str(mn), "latest": str(mx)}
    return None


def _group_of(table: str) -> tuple[str, str]:
    for g in GROUPS:
        if table in g["tables"]:
            return g["key"], g["name"]
    return "other", "未分类"


# ---------------------------------------------------------------- 表元数据
def _column_meta(conn, table: str) -> list[dict]:
    """字段清单：类型/非空/主键取自 PRAGMA，释义优先用本表词典，其次公共字段词典。

    词典只收录「值得解释」的字段，没有释义的列留空而不是瞎编——
    明细页会显示为「—」，提醒维护者去 ``schema_catalog`` 补。
    """
    own = (TABLES.get(table) or {}).get("columns") or {}
    out = []
    for r in conn.execute(f'PRAGMA table_info("{table}")'):
        name = str(r[1])
        out.append({
            "name": name,
            "type": str(r[2] or ""),
            "notnull": bool(r[3]),
            "pk": bool(r[5]),
            "comment": own.get(name) or COMMON_COLUMNS.get(name, ""),
        })
    return out


def _index_meta(conn, table: str) -> list[dict]:
    """显式索引及其列；`sqlite_autoindex_*` 是主键/UNIQUE 自动产物，不计入。"""
    out = []
    for r in conn.execute(f'PRAGMA index_list("{table}")'):
        name = str(r[1])
        if name.startswith("sqlite_autoindex_"):
            continue
        cols = [str(x[2]) for x in conn.execute(f'PRAGMA index_info("{name}")') if x[2]]
        out.append({
            "name": name,
            "unique": bool(r[2]),
            "columns": cols,
            "purpose": INDEXES.get(name, ""),
        })
    return out


def _trigger_meta(conn, table: str) -> list[dict]:
    return [{"name": str(r[0])} for r in conn.execute(
        "SELECT name FROM sqlite_master WHERE type='trigger' AND tbl_name=? ORDER BY name", (table,))]


# ---------------------------------------------------------------- 表清单
def build_assets_tables(db_path) -> dict:
    return _cached(f"tables:{db_path}", lambda: _build_tables(db_path))


def _build_tables(db_path) -> dict:
    with closing(storage.connect(db_path)) as conn:
        names = _table_names(conn)
        sizes = _size_map(conn)
        triggers: dict[str, int] = {}
        for r in conn.execute("SELECT tbl_name, COUNT(*) FROM sqlite_master "
                              "WHERE type='trigger' GROUP BY tbl_name"):
            triggers[str(r[0])] = int(r[1])

        rows_out = []
        for t in names:
            cols = [str(r[1]) for r in conn.execute(f'PRAGMA table_info("{t}")')]
            idx_all = _all_index_names(conn, t)
            explicit_idx = [i for i in idx_all if not i.startswith("sqlite_autoindex_")]
            try:
                rows = int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
            except Exception:  # noqa: BLE001
                rows = 0
            size = sizes.get(t, 0) + sum(sizes.get(i, 0) for i in idx_all)
            gkey, gname = _group_of(t)
            meta = TABLES.get(t) or {}
            rows_out.append({
                "name": t,
                "group": gkey,
                "group_name": gname,
                "kind": GROUP_KIND.get(gkey, "business"),
                "rows": rows,
                "size_bytes": size,
                "column_count": len(cols),
                "index_count": len(explicit_idx),
                "trigger_count": triggers.get(t, 0),
                "span": _span(conn, t, cols),
                "purpose": meta.get("purpose", ""),
                # 明细弹窗用：字段/索引/触发器的完整元数据
                "note": meta.get("note", ""),
                "columns": _column_meta(conn, t),
                "indexes": _index_meta(conn, t),
                "triggers": _trigger_meta(conn, t),
            })

        page_size = int(conn.execute("PRAGMA page_size").fetchone()[0])
        page_count = int(conn.execute("PRAGMA page_count").fetchone()[0])
        freelist = int(conn.execute("PRAGMA freelist_count").fetchone()[0])
        journal = str(conn.execute("PRAGMA journal_mode").fetchone()[0])
        encoding = str(conn.execute("PRAGMA encoding").fetchone()[0])
        index_total = int(conn.execute(
            "SELECT COUNT(*) FROM sqlite_master WHERE type='index' AND sql IS NOT NULL").fetchone()[0])
        trigger_total = sum(triggers.values())

    total_rows = sum(t["rows"] for t in rows_out)
    total_bytes = sum(t["size_bytes"] for t in rows_out)

    groups_out = []
    for g in GROUPS:
        members = [t for t in rows_out if t["group"] == g["key"]]
        if not members:
            continue
        groups_out.append({
            "key": g["key"], "name": g["name"], "desc": g["desc"],
            "kind": GROUP_KIND.get(g["key"], "business"),
            "table_count": len(members),
            "row_count": sum(t["rows"] for t in members),
            "size_bytes": sum(t["size_bytes"] for t in members),
        })

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "database": {
            "file_bytes": Path(db_path).stat().st_size if Path(db_path).exists() else 0,
            "page_size": page_size,
            "page_count": page_count,
            "freelist_pages": freelist,
            "journal_mode": journal,
            "encoding": encoding,
        },
        "totals": {
            "table_count": len(rows_out),
            "row_count": total_rows,
            "size_bytes": total_bytes,
            "index_count": index_total,
            "trigger_count": trigger_total,
        },
        "groups": groups_out,
        "tables": rows_out,
    }


# ---------------------------------------------------------------- 采集指标
def build_assets_metrics(db_path, days: int = 30) -> dict:
    return _cached(f"metrics:{db_path}:{days}", lambda: _build_metrics(db_path, days))


def _build_metrics(db_path, days: int) -> dict:
    trade_names = TRADE_SOURCE_NAMES
    with closing(storage.connect(db_path)) as conn:
        macro = [dict(r) for r in conn.execute("""
            SELECT code, name, unit,
                   COUNT(*) AS periods,
                   MIN(date) AS oldest, MAX(date) AS latest,
                   MAX(collected_at) AS updated
            FROM macro_observation GROUP BY code ORDER BY code""")]
        derived = [dict(r) for r in conn.execute("""
            SELECT code, name, unit, grp,
                   COUNT(*) AS periods,
                   MIN(date) AS oldest, MAX(date) AS latest,
                   MAX(computed_at) AS updated
            FROM derived_indicator GROUP BY code ORDER BY code""")]

        def _series(table: str, names_from_meta: bool) -> dict:
            codes = [dict(r) for r in conn.execute(f"""
                SELECT code, MAX(name) AS name, COUNT(*) AS rows,
                       COUNT(DISTINCT trade_date) AS days,
                       MIN(trade_date) AS oldest, MAX(trade_date) AS latest
                FROM "{table}" GROUP BY code ORDER BY code""")]
            latest = [c["latest"] for c in codes if c["latest"]]
            as_of = max(latest) if latest else ""
            stale = [c for c in codes if c["latest"] and c["latest"] < as_of]
            return {
                "code_count": len(codes),
                "day_count": int(conn.execute(
                    f'SELECT COUNT(DISTINCT trade_date) FROM "{table}"').fetchone()[0]),
                "row_count": int(conn.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0]),
                "oldest": str(conn.execute(f'SELECT MIN(trade_date) FROM "{table}"').fetchone()[0] or ""),
                "latest": as_of,
                "stale_count": len(stale),
                "stale_codes": [{"code": c["code"], "name": c["name"], "latest": c["latest"]} for c in stale[:10]],
                "items": codes if names_from_meta else [{"code": c["code"], "name": c["name"],
                                                        "rows": c["rows"], "latest": c["latest"]} for c in codes],
            }

        etf = _series("etf_observation", True)
        index = _series("index_observation", True)

        # 交易源清单来自 schema_catalog.TRADE_SOURCE_TABLES：显式声明、宽表在前。
        # 早先是从 QUALITY_CHECKS 里挑 trade_* 推导的，结果漏掉了个股快照——
        # 质检清单只收录有质量要求的表，两个清单的用途本来就不一样。
        trade_order = list(TRADE_SOURCE_TABLES)

        trade_tables = []
        for t in trade_order:
            try:
                rows, days_n, oldest, latest = conn.execute(f"""
                    SELECT COUNT(*), COUNT(DISTINCT trade_date), MIN(trade_date), MAX(trade_date)
                    FROM "{t}" """).fetchone()
            except Exception:  # noqa: BLE001
                continue
            code = t[len("trade_"):-len("_raw")] if t.startswith("trade_") and t.endswith("_raw") else "join"
            trade_tables.append({
                "code": code,
                "name": "交易宽表（汇合）" if code == "join" else trade_names.get(code, code),
                "table": t,
                "rows": int(rows or 0),
                "days": int(days_n or 0),
                "oldest": str(oldest or ""),
                "latest": str(latest or ""),
            })

        since = f"-{max(1, int(days))} day"
        interfaces = [dict(r) for r in conn.execute(f"""
            SELECT category, interface_key AS key, MAX(interface_name) AS name,
                   COUNT(*) AS calls,
                   SUM(CASE WHEN status='success' THEN 1 ELSE 0 END) AS success,
                   SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END) AS failed,
                   ROUND(AVG(duration_sec), 3) AS avg_sec,
                   MAX(run_time) AS last_run
            FROM interface_run
            WHERE run_date >= date('now', '{since}')
            GROUP BY category, interface_key
            ORDER BY category, interface_key""")]

    for it in interfaces:
        calls = int(it.get("calls") or 0)
        ok = int(it.get("success") or 0)
        it["calls"], it["success"], it["failed"] = calls, ok, int(it.get("failed") or 0)
        it["success_rate"] = round(ok * 100.0 / calls, 1) if calls else 0.0

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "window_days": days,
        "macro": {
            "count": len(macro),
            "periods": sum(int(m["periods"]) for m in macro),
            "latest": max((m["latest"] for m in macro if m["latest"]), default=""),
            "indicators": [{"code": m["code"], "name": m["name"], "unit": m["unit"],
                            "periods": int(m["periods"]), "oldest": m["oldest"],
                            "latest": m["latest"], "updated": m["updated"]} for m in macro],
        },
        "derived": {
            "count": len(derived),
            "periods": sum(int(d["periods"]) for d in derived),
            "indicators": [{"code": d["code"], "name": d["name"], "unit": d["unit"],
                            "grp": d["grp"], "periods": int(d["periods"]),
                            "oldest": d["oldest"], "latest": d["latest"]} for d in derived],
        },
        "etf": etf,
        "index": index,
        "trade": trade_tables,
        "interfaces": interfaces,
    }


# ---------------------------------------------------------------- 数据质量
def build_assets_quality(db_path, days: int = 7) -> dict:
    return _cached(f"quality:{db_path}:{days}", lambda: _build_quality(db_path, days))


def _clip(text, limit: int = 1000) -> str:
    """长错误串截断，避免质量接口把整段 HTML/堆栈塞进响应。"""
    s = str(text or "")
    return s if len(s) <= limit else s[:limit] + "…"


def _month_gap(expected: str, latest: str) -> int:
    try:
        ey, em = int(expected[:4]), int(expected[5:7])
        ly, lm = int(latest[:4]), int(latest[5:7])
    except (ValueError, TypeError):
        return 0
    return max(0, (ey - ly) * 12 + (em - lm))


def _build_quality(db_path, days: int) -> dict:
    dates = _trading_dates()
    now = datetime.now()
    expected = _last_completed_trade_day(dates, now) or now.date().isoformat()
    pos = {d: i for i, d in enumerate(dates)}

    def trade_gap(latest: str) -> int:
        """落后几个交易日；日历缺失时退回自然日差。"""
        if not latest:
            return 999
        if dates and expected in pos and latest in pos:
            return max(0, pos[expected] - pos[latest])
        try:
            return max(0, (date.fromisoformat(expected) - date.fromisoformat(latest[:10])).days)
        except ValueError:
            return 0

    freshness, completeness, continuity, issues = [], [], [], []
    consistency, pipeline = [], {}

    with closing(storage.connect(db_path)) as conn:
        existing = set(_table_names(conn))

        for ck in QUALITY_CHECKS:
            t, col, label, freq = ck["table"], ck["date_col"], ck["label"], ck["freq"]
            if t not in existing:
                continue
            rows_n = int(conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0])
            if rows_n == 0:
                # 空表不参与新鲜度打分：没有基准可比，单独报「尚无数据」比算 999 天差距更清楚
                freshness.append({"table": t, "label": label, "latest": "", "expected": expected,
                                  "gap": None, "tol": 0, "unit": "个交易日", "score": 0.0,
                                  "status": "error", "empty": True})
                issues.append({"level": "error", "table": t, "kind": "empty",
                               "msg": f"{label} 尚无数据",
                               "detail": {"label": label, "expected": expected, "freq": freq}})
                continue
            latest = str(conn.execute(f'SELECT MAX("{col}") FROM "{t}"').fetchone()[0] or "")
            # 应收起点：后接进来的表在 QUALITY_CHECKS 里声明 since，
            # 完整性与连续性的窗口不早于它；没声明的表按窗口原样检查。
            t_start = str(ck.get("since") or "")
            tol = _FRESH_TOL.get(freq, 0)
            if freq == "monthly":
                gap = _month_gap(expected, latest)
                score = max(0.0, 100.0 - max(0, gap - tol) * 25)
                unit = "个月"
            else:
                gap = trade_gap(latest)
                score = max(0.0, 100.0 - max(0, gap - tol) * 25)
                unit = "个交易日"
            status = "ok" if gap <= tol else ("warn" if gap <= tol + 2 else "error")
            freshness.append({"table": t, "label": label, "latest": latest, "expected": expected,
                              "gap": gap, "tol": tol, "unit": unit, "score": round(score, 1),
                              "status": status})
            if status != "ok":
                issues.append({"level": "warn" if status == "warn" else "error", "table": t,
                               "kind": "freshness",
                               "msg": f"{label} 落后 {gap} {unit}（最新 {latest or '—'}）",
                               "detail": {"label": label, "latest": latest, "expected": expected,
                                          "gap": gap, "tol": tol, "unit": unit,
                                          "freq": freq, "score": round(score, 1)}})

            # 完整性：只查最近 60 个「A 股交易日」，避免两件事同时拉低分数：
            # ① 历史口径差异；② 美债在 A 股休市日仍有数据，汇合表里的非交易日行必然缺列。
            keys = ck.get("keys") or []
            if keys and freq != "monthly" and dates and expected in pos:
                # 窗口下界不早于该表自身最早日期：个股快照这类「后接进来的表」，
                # 入库前的空白不是缺口，按统一窗口算会把新表直接压成不及格。
                window = [d for d in dates[max(0, pos[expected] - 59):pos[expected] + 1]
                          if d >= t_start]
                marks = ",".join("?" * len(window))
                try:
                    total = int(conn.execute(
                        f'SELECT COUNT(*) FROM "{t}" WHERE "{col}" IN ({marks})', window).fetchone()[0])
                except Exception:  # noqa: BLE001
                    total = 0
                if total:
                    cols_detail, col_scores = [], []
                    for k in keys:
                        try:
                            nulls = int(conn.execute(
                                f'SELECT COUNT(*) FROM "{t}" WHERE "{col}" IN ({marks}) '
                                f'AND ("{k}" IS NULL OR "{k}" = \'\')', (*window,)).fetchone()[0])
                        except Exception:  # noqa: BLE001
                            continue
                        pct = round(nulls * 100.0 / total, 2)
                        cols_detail.append({"column": k, "null_pct": pct, "nulls": nulls})
                        col_scores.append(max(0.0, 100.0 - pct * 4))
                        if pct >= 5:
                            # 明细弹窗要指出具体是哪几天为空：窗口最多 60 个交易日，直接列全。
                            try:
                                bad_dates = [str(r[0]) for r in conn.execute(
                                    f'SELECT DISTINCT "{col}" FROM "{t}" WHERE "{col}" IN ({marks}) '
                                    f'AND ("{k}" IS NULL OR "{k}" = \'\') ORDER BY "{col}"',
                                    (*window,))]
                            except Exception:  # noqa: BLE001
                                bad_dates = []
                            issues.append({
                                "level": "warn" if pct < 20 else "error", "table": t,
                                "kind": "null_rate",
                                "msg": f"{label}.{k} 空值率 {pct}%（近 60 个交易日）",
                                "detail": {
                                    "label": label, "column": k, "null_pct": pct,
                                    "nulls": nulls, "total": total,
                                    "window_from": window[0], "window_to": window[-1],
                                    "window_days": len(window), "dates": bad_dates,
                                },
                            })
                    if col_scores:
                        sc = sum(col_scores) / len(col_scores)
                        completeness.append({"table": t, "label": label,
                                             "since": window[0], "until": window[-1],
                                             "rows": total, "columns": cols_detail,
                                             "score": round(sc, 1)})

            # 连续性：近 250 个交易日里的缺口（同样从该表自身最早日期起算）
            if freq != "monthly" and dates and expected in pos:
                window = [d for d in dates[max(0, pos[expected] - 249):pos[expected] + 1]
                          if d >= t_start]
                need = set(window)
                try:
                    have = {str(r[0]) for r in conn.execute(
                        f'SELECT DISTINCT "{col}" FROM "{t}" WHERE "{col}" >= ?', (window[0],))}
                except Exception:  # noqa: BLE001
                    have = set()
                missing = sorted(need - have)
                sc = 100.0 * (1 - len(missing) / len(need)) if need else 100.0
                continuity.append({"table": t, "label": label, "window_days": len(need),
                                   "actual_days": len(need & have),
                                   "missing_days": len(missing),
                                   "missing_sample": missing[-10:],
                                   "score": round(sc, 1)})
                if len(missing) > len(need) * 0.02:
                    issues.append({"level": "warn" if len(missing) <= len(need) * 0.1 else "error",
                                   "table": t, "kind": "continuity",
                                   "msg": f"{label} 近 {len(need)} 个交易日缺 {len(missing)} 天",
                                   "detail": {"label": label, "window_days": len(need),
                                              "actual_days": len(need & have),
                                              "missing_days": len(missing),
                                              "window_from": window[0] if window else "",
                                              "window_to": window[-1] if window else "",
                                              "missing_dates": missing[:250]}})

        # 一致性
        for chk in CONSISTENCY_CHECKS:
            left, right, mode = chk["left"], chk["right"], chk["mode"]
            if left not in existing or right not in existing:
                continue
            ok, detail = False, ""
            try:
                if mode == "row_count":
                    ln = int(conn.execute(f'SELECT COUNT(*) FROM "{left}"').fetchone()[0])
                    rn = int(conn.execute(f'SELECT COUNT(*) FROM "{right}"').fetchone()[0])
                    ok = ln == rn
                    detail = f"{left} {ln:,} 行 / {right} {rn:,} 行"
                elif mode == "date_cover":
                    lset = {str(r[0]) for r in conn.execute(f'SELECT DISTINCT trade_date FROM "{left}"')}
                    rset = {str(r[0]) for r in conn.execute(f'SELECT DISTINCT trade_date FROM "{right}"')}
                    missing = sorted(rset - lset)
                    ok = not missing
                    detail = f"{right} 的 {len(rset)} 个交易日中，{left} 缺 {len(missing)} 天"
                elif mode == "version_sync":
                    ver = conn.execute("SELECT value FROM meta WHERE key='data_version'").fetchone()
                    ver = int(ver[0]) if ver else 0
                    stale = int(conn.execute(
                        f'SELECT COUNT(*) FROM "{left}" WHERE data_version < ?', (ver,)).fetchone()[0])
                    total = int(conn.execute(f'SELECT COUNT(*) FROM "{left}"').fetchone()[0])
                    ok = stale == 0
                    detail = f"当前版本 {ver}，{total} 条快照中 {stale} 条落后"
            except Exception as exc:  # noqa: BLE001
                detail = f"对账失败：{exc}"
            consistency.append({"label": chk["label"], "left": left, "right": right,
                                "mode": mode, "ok": ok, "detail": detail})
            if not ok:
                issues.append({"level": "warn", "table": left, "kind": "consistency",
                               "msg": f"一致性：{chk['label']} 不通过 —— {detail}",
                               "detail": {"label": chk["label"], "left": left, "right": right,
                                          "mode": mode, "detail": detail}})

        # 非交易日行：美债等海外源在 A 股休市日仍有值，汇合表会多出这些日期。
        # 这是预期口径，不是脏数据，但必须在页面上讲清楚，否则用户看到空行会误判。
        calset = set(dates)
        calendar_notes = []
        if calset:
            for ck in QUALITY_CHECKS:
                if ck["freq"] == "monthly" or ck["table"] not in existing:
                    continue
                try:
                    vals = {str(r[0]) for r in conn.execute(
                        f'SELECT DISTINCT "{ck["date_col"]}" FROM "{ck["table"]}"') if r[0]}
                except Exception:  # noqa: BLE001
                    continue
                extra = sorted(v for v in vals if v not in calset)
                if extra:
                    calendar_notes.append({
                        "table": ck["table"], "label": ck["label"],
                        "non_trading_days": len(extra),
                        "sample": extra[-5:],
                        # 供问题明细弹窗展示最近具体日期；历史跨度大，只带回最近 60 天。
                        "dates": extra[-60:],
                        "expected": True,
                    })
            for n in calendar_notes:
                if n["table"] == "trade_observation":
                    issues.append({"level": "info", "table": n["table"], "kind": "non_trading",
                                   "msg": (f"{n['label']} 含 {n['non_trading_days']} 个非 A 股交易日，"
                                           "来自美债等海外源在 A 股休市日仍更新，属预期口径"),
                                   "detail": {"label": n["label"],
                                              "non_trading_days": n["non_trading_days"],
                                              "dates": n.get("dates") or n.get("sample") or []}})

        # 采集健康
        since_iso = f"date('now', '-{max(1, int(days))} day')"
        calls, ok_n, fail_n = conn.execute(f"""
            SELECT COUNT(*),
                   SUM(CASE WHEN status='success' THEN 1 ELSE 0 END),
                   SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END)
            FROM interface_run WHERE run_date >= {since_iso}""").fetchone()
        calls, ok_n, fail_n = int(calls or 0), int(ok_n or 0), int(fail_n or 0)
        t_total, t_fail = conn.execute(f"""
            SELECT COUNT(*), SUM(CASE WHEN status='failed' THEN 1 ELSE 0 END)
            FROM task_run WHERE queued_at >= {since_iso}""").fetchone()
        t_total, t_fail = int(t_total or 0), int(t_fail or 0)
        rate = round(ok_n * 100.0 / calls, 1) if calls else 100.0
        pipeline = {
            "window_days": int(days), "calls": calls, "success": ok_n, "failed": fail_n,
            "success_rate": rate, "task_total": t_total, "task_failed": t_fail,
            "score": round(rate, 1),
        }
        if calls and rate < 95:
            by_iface = [dict(r) for r in conn.execute(f"""
                SELECT category, interface_key AS key, MAX(interface_name) AS name,
                       COUNT(*) AS failed, MAX(run_time) AS last_run
                FROM interface_run
                WHERE run_date >= {since_iso} AND status = 'failed'
                GROUP BY category, interface_key
                ORDER BY failed DESC, key""")]
            fail_records = [dict(r) for r in conn.execute(f"""
                SELECT run_time, run_date, category, interface_key AS key,
                       interface_name AS name, error, duration_sec
                FROM interface_run
                WHERE run_date >= {since_iso} AND status = 'failed'
                ORDER BY run_time DESC, rowid DESC LIMIT 100""")]
            for r in fail_records:
                r["error"] = _clip(r.get("error"))
            top = "、".join(x.get("name") or x.get("key") or "" for x in by_iface[:2])
            suffix = f"，涉及 {top}{' 等' if len(by_iface) > 2 else ''}" if top else ""
            issues.append({
                "level": "warn" if rate >= 90 else "error", "table": "interface_run",
                "kind": "interface_fail",
                "msg": f"近 {days} 天接口成功率 {rate}%（{fail_n}/{calls} 失败）{suffix}",
                "detail": {"window_days": int(days), "calls": calls, "failed": fail_n,
                           "success_rate": rate, "by_interface": by_iface,
                           "records": fail_records, "records_total": fail_n},
            })
        if t_total and t_fail:
            # 任务失败必须能落到具体任务名：列表按名称汇总 + 明细带上 id/时间/错误/参数。
            task_rows = [dict(r) for r in conn.execute(f"""
                SELECT id, kind, category, name, trigger_type, params, queued_at,
                       start_at, end_at, error
                FROM task_run
                WHERE queued_at >= {since_iso} AND status = 'failed'
                ORDER BY queued_at DESC, rowid DESC LIMIT 200""")]
            for r in task_rows:
                if r.get("error"):
                    r["error"] = _clip(r.get("error"))
                raw_params = r.get("params")
                try:
                    r["params"] = json.loads(raw_params) if raw_params else None
                except (TypeError, ValueError):
                    r["params"] = _clip(raw_params, 400)
            name_counts = [dict(r) for r in conn.execute(f"""
                SELECT name, COUNT(*) AS count
                FROM task_run
                WHERE queued_at >= {since_iso} AND status = 'failed'
                GROUP BY name ORDER BY count DESC, name""")]
            names_txt = "、".join(f"{x['name'] or '未命名任务'}×{int(x['count'])}"
                                 for x in name_counts[:4])
            if len(name_counts) > 4:
                names_txt += f" 等 {len(name_counts)} 项"
            issues.append({
                "level": "warn", "table": "task_run", "kind": "task_fail",
                "msg": f"近 {days} 天任务失败 {t_fail}/{t_total}（{names_txt}）",
                "detail": {"window_days": int(days), "total": t_total, "failed": t_fail,
                           "task_name_counts": name_counts, "tasks": task_rows,
                           "tasks_total": t_fail},
            })

    def _avg(items):
        vals = [i["score"] for i in items]
        return round(sum(vals) / len(vals), 1) if vals else 100.0

    dims = [
        {"key": "freshness", "name": "新鲜度", "weight": 0.30, "score": _avg(freshness),
         "hint": "每类数据的最新日期与最近已收盘交易日的差距"},
        {"key": "completeness", "name": "完整性", "weight": 0.25, "score": _avg(completeness),
         "hint": "关键字段在近 60 个交易日的空值率"},
        {"key": "continuity", "name": "连续性", "weight": 0.20, "score": _avg(continuity),
         "hint": "近 250 个交易日中缺失的交易日"},
        {"key": "consistency", "name": "一致性", "weight": 0.15,
         "score": round(sum(100.0 if c["ok"] else 0.0 for c in consistency) / len(consistency), 1) if consistency else 100.0,
         "hint": "汇总表与源表的行数、日期、版本对账"},
        {"key": "pipeline", "name": "采集健康", "weight": 0.10,
         "score": pipeline.get("score", 100.0), "hint": f"近 {days} 天接口成功率与任务失败数"},
    ]
    total = round(sum(d["score"] * d["weight"] for d in dims), 1)
    grade = "A" if total >= 90 else "B" if total >= 80 else "C" if total >= 70 else "D" if total >= 60 else "E"

    order = {"error": 0, "warn": 1, "info": 2}
    issues.sort(key=lambda x: order.get(x["level"], 2))

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "as_of": expected,
        "calendar_ready": bool(dates),
        "score": total,
        "grade": grade,
        "dimensions": dims,
        "freshness": freshness,
        "completeness": completeness,
        "continuity": continuity,
        "consistency": consistency,
        "calendar_notes": calendar_notes,
        "pipeline": pipeline,
        "issues": issues,
    }
