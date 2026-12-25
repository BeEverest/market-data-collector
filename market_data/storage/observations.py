"""观测数据读写：宏观 / 衍生指标 / ETF 日频 / 指数日线。

原为根目录 ``storage.py`` 的一部分，按职责拆分后归入本模块；
调用方统一 ``from market_data.storage import ...``。
"""
from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

from .core import ETF_COLUMNS, ETF_FALLBACK_MARK, ETF_VERSION_KEY, INDEX_COLUMNS, MACRO_COLUMNS, _bumps_etf_version, _bumps_version, _clean, _date_order_sql, connect, derived_biz_key, derived_date_norm, etf_biz_key, index_biz_key, init_schema, macro_biz_key
from ..premium_series import shift_months

@_bumps_version
def upsert_macro(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        code = str(r.get("指标代码", "")).strip()
        date = str(r.get("日期", ""))[:7]
        if not code or not date:
            continue
        records.append((
            macro_biz_key(code, date), code, str(r.get("指标名称", "")), date,
            _clean(r.get("数值")), str(r.get("单位", "") or ""),
            _clean(r.get("同比(%)")), _clean(r.get("环比(%)")),
            str(r.get("数据源", "") or ""), str(r.get("采集时间", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """
            INSERT INTO macro_observation(
                biz_key, code, name, date, value, unit, yoy_pct, mom_pct,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                name=excluded.name, value=excluded.value, unit=excluded.unit,
                yoy_pct=excluded.yoy_pct, mom_pct=excluded.mom_pct,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id
            """,
            records,
        )
    return len(records)

@_bumps_version
def upsert_derived(path: str | Path, df: pd.DataFrame) -> int:
    """幂等写入派生指标；df 需含 code/name/date/value/unit/formula/grp/source/computed_at。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        code = str(r.get("code", "")).strip()
        date = derived_date_norm(r.get("date", ""))
        if not code or not date:
            continue
        records.append((
            derived_biz_key(code, date), code, str(r.get("name", "") or ""), date,
            _clean(r.get("value")), str(r.get("unit", "") or ""),
            str(r.get("formula", "") or ""), str(r.get("grp", "") or ""),
            str(r.get("source", "") or ""), str(r.get("computed_at", "") or ""),
        ))
    daily_codes = sorted({r[1] for r in records if len(r[3]) == 10})
    with connect(path) as conn:
        if daily_codes:
            # 这些指标已升级为日频（YYYY-MM-DD）：清理旧版月度（YYYY-MM）行，避免月/日混排
            qmarks = ",".join("?" for _ in daily_codes)
            conn.execute(
                f"DELETE FROM derived_indicator WHERE length(date)=7 AND code IN ({qmarks})",
                daily_codes,
            )
        conn.executemany(
            """
            INSERT INTO derived_indicator(
                biz_key, code, name, date, value, unit, formula, grp, source, computed_at
            ) VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                name=excluded.name, value=excluded.value, unit=excluded.unit,
                formula=excluded.formula, grp=excluded.grp, source=excluded.source,
                computed_at=excluded.computed_at
            """,
            records,
        )
    return len(records)

@_bumps_version
def replace_derived(path: str | Path, df: pd.DataFrame) -> int:
    """全量替换派生指标表（用于规则变更后重算，清理不再产出的陈旧行）。"""
    init_schema(path)
    with connect(path) as conn:
        conn.execute("DELETE FROM derived_indicator")
    return upsert_derived(path, df)

def read_derived(path: str | Path, month: str | None = None) -> pd.DataFrame:
    """读取派生指标；month 为 YYYY-MM，留空返回全部。"""
    init_schema(path)
    where = " WHERE substr(date,1,7)=?" if month else ""
    args = [str(month)[:7]] if month else []
    with connect(path) as conn:
        rows = conn.execute(
            f"SELECT code, name, date, value, unit, formula, grp, source, computed_at "
            f"FROM derived_indicator{where} ORDER BY grp, code, date DESC",
            args,
        ).fetchall()
    return pd.DataFrame([dict(r) for r in rows])

def derived_months(path: str | Path) -> list[str]:
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT substr(date,1,7) AS date FROM derived_indicator ORDER BY date DESC"
        ).fetchall()
    return [r["date"] for r in rows]

@_bumps_version
@_bumps_etf_version
def upsert_etf(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    if df is None or df.empty:
        return 0
    init_schema(path)
    records: list[tuple] = []
    fallback_records: list[tuple] = []
    fallback_mask = (
        df["数据源"].astype(str).str.contains(ETF_FALLBACK_MARK, na=False)
        if "数据源" in df.columns else pd.Series(False, index=df.index)
    )
    for idx, (_, r) in enumerate(df.iterrows()):
        code = str(r.get("基金代码", "")).strip().zfill(6)
        date = str(r.get("交易日期", ""))[:10]
        if not code or not date:
            continue
        record = (
            etf_biz_key(code, date), code, str(r.get("基金简称", "") or ""),
            str(r.get("交易市场", "") or ""), date,
            _clean(r.get("份额(亿份)")), _clean(r.get("单位净值(元)")),
            _clean(r.get("规模(亿元)")), str(r.get("数据源", "") or ""),
            str(r.get("采集时间", "") or ""), run_id,
        )
        if bool(fallback_mask.iloc[idx]):
            fallback_records.append(record)
        else:
            records.append(record)
    with connect(path) as conn:
        if records:
            conn.executemany(
                """
                INSERT INTO etf_observation(
                    biz_key, code, name, market, trade_date, shares, nav, market_cap,
                    source, collected_at, run_id
                ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(biz_key) DO UPDATE SET
                    name=excluded.name, market=excluded.market,
                    shares=excluded.shares, nav=excluded.nav, market_cap=excluded.market_cap,
                    source=excluded.source, collected_at=excluded.collected_at,
                    run_id=excluded.run_id
                """,
                records,
            )
        if fallback_records:
            # 兜底行只用于本次展示/计算：先确认业务键已存在，再原样跳过。
            # 这样既不会更新原行，也不会凭空插入库里没有的历史日。
            keys = [rec[0] for rec in fallback_records]
            existing: set[str] = set()
            for offset in range(0, len(keys), 500):
                chunk = keys[offset:offset + 500]
                placeholders = ",".join("?" for _ in chunk)
                existing.update(
                    row["biz_key"] for row in conn.execute(
                        f"SELECT biz_key FROM etf_observation WHERE biz_key IN ({placeholders})",
                        chunk,
                    )
                )
            existing_records = [rec for rec in fallback_records if rec[0] in existing]
            if existing_records:
                conn.executemany(
                    """
                    INSERT INTO etf_observation(
                        biz_key, code, name, market, trade_date, shares, nav, market_cap,
                        source, collected_at, run_id
                    ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
                    ON CONFLICT(biz_key) DO NOTHING
                    """,
                    existing_records,
                )
    # 返回真实采集写入行数，兜底行不计入本次新增/采集量。
    return len(records)

def read_etf(path: str | Path, code: str | None = None,
             start: str | None = None, end: str | None = None,
             limit: int | None = None, offset: int = 0,
             date_order: str = "desc") -> tuple[int, pd.DataFrame]:
    init_schema(path)
    clauses: list[str] = []
    args: list[str | int] = []
    if code:
        clauses.append("code=?")
        args.append(str(code).strip().zfill(6))
    if start:
        clauses.append("trade_date>=?")
        args.append(str(start)[:10])
    if end:
        clauses.append("trade_date<=?")
        args.append(str(end)[:10])
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with connect(path) as conn:
        total = conn.execute(f"SELECT COUNT(*) AS n FROM etf_observation{where}", args).fetchone()["n"]
        sql = f"""
            SELECT code, name, market, trade_date, shares, nav, market_cap, source, collected_at
            FROM etf_observation{where}
            ORDER BY code ASC, trade_date {_date_order_sql(date_order)}
        """
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            args = args + [int(limit), int(offset)]
        df = pd.read_sql_query(sql, conn, params=args)
    if df.empty:
        return int(total), pd.DataFrame(columns=ETF_COLUMNS)
    df = df.rename(columns={
        "code": "基金代码", "name": "基金简称", "market": "交易市场",
        "trade_date": "交易日期", "shares": "份额(亿份)", "nav": "单位净值(元)",
        "market_cap": "规模(亿元)", "source": "数据源", "collected_at": "采集时间",
    })
    return int(total), df[ETF_COLUMNS]

@_bumps_version
def upsert_index(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        code = str(r.get("指数代码", "")).strip().zfill(6)
        date = str(r.get("交易日期", ""))[:10]
        if not code or not date:
            continue
        records.append((
            index_biz_key(code, date), code, str(r.get("指数名称", "") or ""), date,
            _clean(r.get("开盘价")), _clean(r.get("最高价")), _clean(r.get("最低价")),
            _clean(r.get("收盘价")), _clean(r.get("成交量")), _clean(r.get("涨跌幅(%)")),
            str(r.get("数据源", "") or ""), str(r.get("采集时间", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """
            INSERT INTO index_observation(
                biz_key, code, name, trade_date, open, high, low, close, volume,
                pct_change, source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                name=excluded.name, open=excluded.open, high=excluded.high,
                low=excluded.low, close=excluded.close, volume=excluded.volume,
                pct_change=excluded.pct_change, source=excluded.source,
                collected_at=excluded.collected_at, run_id=excluded.run_id
            """,
            records,
        )
    return len(records)


# ---------- 交易原始数据层（采集只落库，不计算） ----------

def read_index(path: str | Path, code: str | None = None,
               start: str | None = None, end: str | None = None,
               limit: int | None = None, offset: int = 0,
               date_order: str = "desc", window_months: int | None = None,
               ) -> tuple[int, pd.DataFrame]:
    init_schema(path)
    clauses: list[str] = []
    args: list[str | int] = []
    if code:
        clauses.append("code=?")
        args.append(str(code).strip().zfill(6))
    if start:
        clauses.append("trade_date>=?")
        args.append(str(start)[:10])
    if end:
        clauses.append("trade_date<=?")
        args.append(str(end)[:10])
    months = int(window_months or 0)
    if months > 0 and not start and not end:
        # 下推月份窗口：看板只需要展示区间的指数点位，不必把全部历史读进内存
        with connect(path) as conn:
            last = conn.execute(
                "SELECT MAX(trade_date) FROM index_observation"
            ).fetchone()[0]
        if last:
            # 日频指数按最新交易日滚动 N 个自然月（含端点），与看板 _date_window 同口径
            clauses.append("trade_date>=?")
            args.append(shift_months(str(last)[:10], -months))
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with connect(path) as conn:
        total = conn.execute(f"SELECT COUNT(*) AS n FROM index_observation{where}", args).fetchone()["n"]
        sql = f"""
            SELECT code, name, trade_date, open, high, low, close, volume, pct_change,
                   source, collected_at
            FROM index_observation{where}
            ORDER BY code ASC, trade_date {_date_order_sql(date_order)}
        """
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            args = args + [int(limit), int(offset)]
        df = pd.read_sql_query(sql, conn, params=args)
    if df.empty:
        return int(total), pd.DataFrame(columns=INDEX_COLUMNS)
    df = df.rename(columns={
        "code": "指数代码", "name": "指数名称", "trade_date": "交易日期",
        "open": "开盘价", "high": "最高价", "low": "最低价", "close": "收盘价",
        "volume": "成交量", "pct_change": "涨跌幅(%)",
        "source": "数据源", "collected_at": "采集时间",
    })
    return int(total), df[INDEX_COLUMNS]

def list_index_options(path: str | Path) -> list[dict]:
    """指数下拉选项：每个代码取出现次数最多的名称，避免为下拉而读全量日线。"""
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT code, name, COUNT(*) AS n FROM index_observation "
            "WHERE code IS NOT NULL GROUP BY code, name"
        ).fetchall()
    best: dict[str, tuple[int, str]] = {}
    for row in rows:
        code = str(row["code"]).strip().zfill(6)
        name = str(row["name"] or code)
        count = int(row["n"] or 0)
        if code not in best or count > best[code][0]:
            best[code] = (count, name)
    return [{"code": code, "name": name} for code, (_, name) in sorted(best.items())]

def _month_back(month: str, delta: int) -> str:
    """把 YYYY-MM 往前推 delta 个月，跨年自动进位（delta 为负表示往前）。"""
    year, mon = int(str(month)[:4]), int(str(month)[5:7])
    total = year * 12 + (mon - 1) + delta
    return f"{total // 12:04d}-{total % 12 + 1:02d}"

def _dws_etf_ready(conn: sqlite3.Connection) -> bool:
    """DWS ETF 宽表可用且与 ETF 数据版本一致（与交易/派生写入无关）。"""
    row = conn.execute(
        "SELECT (SELECT value FROM meta WHERE key=?) AS dv, "
        "       (SELECT value FROM meta WHERE key=?) AS wv",
        (ETF_VERSION_KEY, "dws_etf_version"),
    ).fetchone()
    if not row or row["wv"] is None:
        return False
    # 水位行缺失按 0 处理（与 data_version() 的默认值一致）
    dv = row["dv"] if row["dv"] is not None else "0"
    if str(dv) != str(row["wv"]):
        return False
    return conn.execute("SELECT 1 FROM dws_etf_code_daily LIMIT 1").fetchone() is not None

def read_etf_with_changes(
    path: str | Path,
    code: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    date_order: str = "desc",
    window_months: int | None = None,
) -> tuple[int, pd.DataFrame]:
    """读取 ETF 并追加较上一交易日的份额/规模变化指标。

    优先读 DWS 宽表 `dws_etf_code_daily`：环比已在 ETL 阶段算好，可直接把 code 与
    日期窗口下推到 SQL，不必把全表读进内存再 shift。DWS 缺失或落后于源数据时，
    回退到原来的 pandas 全量计算（结果一致，只是慢一些）。

    window_months：仅看最近 N 个自然月（基于库中最大交易日往前滚动，含端点），0/None 表示全部。
    与看板 `_etf_window` 的月份口径一致，用于减少传输与聚合量。
    """
    from market_data.processors.etf_change import ETF_CHANGE_COLUMNS, compute_etf_changes

    init_schema(path)
    cols = ETF_COLUMNS + ETF_CHANGE_COLUMNS

    clauses: list[str] = []
    args: list[str | int] = []
    if code:
        clauses.append("code=?")
        args.append(str(code).strip().zfill(6))
    if start:
        clauses.append("trade_date>=?")
        args.append(str(start)[:10])
    if end:
        clauses.append("trade_date<=?")
        args.append(str(end)[:10])
    months = int(window_months or 0)

    with connect(path) as conn:
        if _dws_etf_ready(conn):
            if months > 0 and not start and not end:
                last = conn.execute(
                    "SELECT MAX(trade_date) FROM dws_etf_code_daily"
                ).fetchone()[0]
                if last:
                    # 与 pandas 侧 `trade_date[:10] >= cutoff` 等价：按最新交易日滚动 N 个自然月
                    clauses.append("trade_date>=?")
                    args.append(shift_months(str(last)[:10], -months))
            where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            total = int(conn.execute(
                f"SELECT COUNT(*) FROM dws_etf_code_daily{where}", args
            ).fetchone()[0])
            order = "ASC" if str(date_order).lower() == "asc" else "DESC"
            sql = (
                "SELECT code AS 基金代码, name AS 基金简称, market AS 交易市场, "
                "       trade_date AS 交易日期, shares AS \"份额(亿份)\", "
                "       nav AS \"单位净值(元)\", market_cap AS \"规模(亿元)\", "
                "       source AS 数据源, collected_at AS 采集时间, "
                "       shares_chg AS \"份额变化(亿份)\", "
                "       shares_chg_pct AS \"份额变化率(%)\", "
                "       market_cap_chg AS \"规模变化(亿元)\", "
                "       market_cap_chg_pct AS \"规模变化率(%)\", "
                "       net_inflow AS \"净流入(亿元)\" "
                f"FROM dws_etf_code_daily{where} "
                f"ORDER BY code ASC, trade_date {order}"
            )
            qargs: list = list(args)
            if limit is not None:
                sql += " LIMIT ? OFFSET ?"
                qargs += [int(limit), int(offset)]
            df = pd.read_sql_query(sql, conn, params=qargs)
            # 净流入落库保留全精度，这里按原口径统一保留 4 位（银行家舍入，与 pandas 一致）
            if "净流入(亿元)" in df.columns and not df.empty:
                df["净流入(亿元)"] = df["净流入(亿元)"].astype("float64").round(4)
            return total, df[cols]

    # 回退：DWS 不可用时按原逻辑在 pandas 里计算（口径相同）
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT code, name, market, trade_date, shares, nav, market_cap, source, collected_at "
            "FROM etf_observation"
        ).fetchall()
    if not rows:
        return 0, pd.DataFrame(columns=cols)
    df = pd.DataFrame([dict(r) for r in rows]).rename(columns={
        "code": "基金代码", "name": "基金简称", "market": "交易市场",
        "trade_date": "交易日期", "shares": "份额(亿份)", "nav": "单位净值(元)",
        "market_cap": "规模(亿元)", "source": "数据源", "collected_at": "采集时间",
    })[ETF_COLUMNS]
    df = compute_etf_changes(df)
    if code:
        df = df[df["基金代码"] == str(code).strip().zfill(6)]
    if start:
        df = df[df["交易日期"] >= str(start)[:10]]
    if end:
        df = df[df["交易日期"] <= str(end)[:10]]
    if months > 0 and not start and not end and not df.empty:
        cutoff = shift_months(str(df["交易日期"].max())[:10], -months)
        df = df[df["交易日期"].astype(str).str[:10] >= cutoff]
    total = len(df)
    df = df.sort_values(
        ["基金代码", "交易日期"],
        ascending=[True, str(date_order).lower() == "asc"],
    ).reset_index(drop=True)
    if limit is not None:
        df = df.iloc[int(offset):int(offset) + int(limit)]
    return int(total), df[cols]


# ETF 看板时间维度：day 复用逐交易日宽表，week/month 读 dws_etf_period 聚合表

ETF_PERIOD_TYPES = ("day", "week", "month")

ETF_PERIOD_LABELS = {"day": "交易日", "week": "周", "month": "月"}

def _aggregate_etf_period_pandas(df: pd.DataFrame, period_type: str) -> pd.DataFrame:
    """把逐交易日变化宽表聚合为周/月粒度（DWS 未就绪时的回退路径）。

    口径与 processors/dw.py 的 SQL 一致：变化类求和（空值跳过）、存量类取期末。
    """
    from market_data.processors.etf_change import ETF_CHANGE_COLUMNS

    cols = ETF_COLUMNS + ETF_CHANGE_COLUMNS
    if df is None or df.empty:
        return pd.DataFrame(columns=cols)
    work = df.copy()
    dates = pd.to_datetime(work["交易日期"].astype(str).str[:10], errors="coerce")
    work = work[dates.notna()].copy()
    dates = dates[dates.notna()]
    if period_type == "month":
        work["_period"] = dates.dt.to_period("M").dt.start_time.dt.strftime("%Y-%m-%d")
    else:
        work["_period"] = (dates - pd.to_timedelta(dates.dt.weekday, unit="D")).dt.strftime("%Y-%m-%d")

    rows = []
    for (code, period), grp in work.groupby(["基金代码", "_period"], sort=True):
        grp = grp.sort_values("交易日期")
        last = grp.iloc[-1]
        first = grp.iloc[0]
        share_chg = grp["份额变化(亿份)"].sum(min_count=1)
        cap_chg = grp["规模变化(亿元)"].sum(min_count=1)
        flow_col = "净流入(亿元)" if "净流入(亿元)" in grp.columns else "规模变化(亿元)"
        net = grp[flow_col].sum(min_count=1)
        first_chg = first.get("份额变化(亿份)")
        first_cap_chg = first.get("规模变化(亿元)")
        share_base = (first.get("份额(亿份)") - first_chg) if pd.notna(first_chg) else None
        cap_base = (first.get("规模(亿元)") - first_cap_chg) if pd.notna(first_cap_chg) else None
        rows.append({
            "基金代码": code, "基金简称": last.get("基金简称"), "交易市场": last.get("交易市场"),
            "交易日期": period, "份额(亿份)": last.get("份额(亿份)"),
            "单位净值(元)": last.get("单位净值(元)"), "规模(亿元)": last.get("规模(亿元)"),
            "数据源": last.get("数据源"), "采集时间": last.get("采集时间"),
            "份额变化(亿份)": share_chg,
            "份额变化率(%)": ((last.get("份额(亿份)") - share_base) / share_base * 100
                              if share_base not in (None, 0) and pd.notna(share_base) else None),
            "规模变化(亿元)": cap_chg,
            "规模变化率(%)": ((last.get("规模(亿元)") - cap_base) / cap_base * 100
                              if cap_base not in (None, 0) and pd.notna(cap_base) else None),
            "净流入(亿元)": net,
        })
    if not rows:
        return pd.DataFrame(columns=cols)
    out = pd.DataFrame(rows)
    if "净流入(亿元)" in out.columns and not out.empty:
        out["净流入(亿元)"] = out["净流入(亿元)"].astype("float64").round(4)
    return out[cols]

def read_etf_period(
    path: str | Path,
    period_type: str = "day",
    code: str | None = None,
    start: str | None = None,
    end: str | None = None,
    limit: int | None = None,
    offset: int = 0,
    date_order: str = "desc",
    window_months: int | None = None,
) -> tuple[int, pd.DataFrame]:
    """按时间维度读取 ETF 变化宽表，返回与 read_etf_with_changes 同构的结果。

    - day：直接复用 dws_etf_code_daily（逐交易日，不冗余复制）。
    - week/month：读 dws_etf_period 聚合表；DWS 未构建时回退到 pandas 聚合，
      保证冷库/未重建时也能正常出图。

    window_months 基于库中最大「周期起始日」往前滚动 N 个自然月，与日表口径一致。
    """
    from market_data.processors.etf_change import ETF_CHANGE_COLUMNS

    period = str(period_type or "day").strip().lower()
    if period not in ETF_PERIOD_TYPES:
        period = "day"
    if period == "day":
        return read_etf_with_changes(
            path, code=code, start=start, end=end, limit=limit, offset=offset,
            date_order=date_order, window_months=window_months,
        )
    cols = ETF_COLUMNS + ETF_CHANGE_COLUMNS
    init_schema(path)
    with connect(path) as conn:
        ready = (_dws_etf_ready(conn) and conn.execute(
            "SELECT 1 FROM dws_etf_period LIMIT 1").fetchone() is not None)

    if not ready:
        _, full = read_etf_with_changes(path, code=code, limit=None)
        df = _aggregate_etf_period_pandas(full, period)
        if start:
            df = df[df["交易日期"] >= str(start)[:10]]
        if end:
            df = df[df["交易日期"] <= str(end)[:10]]
        months = int(window_months or 0)
        if months > 0 and not start and not end and not df.empty:
            cutoff = shift_months(str(df["交易日期"].max())[:10], -months)
            df = df[df["交易日期"].astype(str).str[:10] >= cutoff]
        total = len(df)
        df = df.sort_values(
            ["基金代码", "交易日期"],
            ascending=[True, str(date_order).lower() == "asc"],
        ).reset_index(drop=True)
        if limit is not None:
            df = df.iloc[int(offset):int(offset) + int(limit)]
        return int(total), df[cols]

    clauses, args = ["period_type=?"], [period]
    if code:
        clauses.append("code=?")
        args.append(str(code).strip().zfill(6))
    if start:
        clauses.append("period_start>=?")
        args.append(str(start)[:10])
    if end:
        clauses.append("period_start<=?")
        args.append(str(end)[:10])
    months = int(window_months or 0)
    with connect(path) as conn:
        if months > 0 and not start and not end:
            last = conn.execute(
                "SELECT MAX(period_start) FROM dws_etf_period WHERE period_type=?", (period,)
            ).fetchone()[0]
            if last:
                clauses.append("period_start>=?")
                args.append(shift_months(str(last)[:10], -months))
        where = " WHERE " + " AND ".join(clauses)
        total = int(conn.execute(
            f"SELECT COUNT(*) FROM dws_etf_period{where}", args).fetchone()[0])
        order = "ASC" if str(date_order).lower() == "asc" else "DESC"
        sql = (
            "SELECT code AS 基金代码, name AS 基金简称, market AS 交易市场, "
            "       period_start AS 交易日期, shares AS \"份额(亿份)\", "
            "       nav AS \"单位净值(元)\", market_cap AS \"规模(亿元)\", "
            "       'DWS' AS 数据源, period_start AS 采集时间, "
            "       shares_chg AS \"份额变化(亿份)\", "
            "       shares_chg_pct AS \"份额变化率(%)\", "
            "       market_cap_chg AS \"规模变化(亿元)\", "
            "       market_cap_chg_pct AS \"规模变化率(%)\", "
            "       net_inflow AS \"净流入(亿元)\" "
            f"FROM dws_etf_period{where} "
            f"ORDER BY code ASC, period_start {order}"
        )
        qargs: list = list(args)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            qargs += [int(limit), int(offset)]
        df = pd.read_sql_query(sql, conn, params=qargs)
    if "净流入(亿元)" in df.columns and not df.empty:
        df["净流入(亿元)"] = df["净流入(亿元)"].astype("float64").round(4)
    return total, df[cols]

def read_macro(path: str | Path, code: str | None = None,
               start: str | None = None, end: str | None = None,
               limit: int | None = None, offset: int = 0,
               date_order: str = "desc",
               code_prefix: str | None = None) -> tuple[int, pd.DataFrame]:
    """读取宏观观测；code_prefix 用于按代码前缀分组（如公募基金行业 AMAC_）。"""
    init_schema(path)
    clauses: list[str] = []
    args: list[str | int] = []
    if code:
        clauses.append("code=?")
        args.append(str(code).strip())
    elif code_prefix:
        # LIKE 通配符转义：前缀里若含 %/_ 按字面量匹配。
        prefix = str(code_prefix).strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        clauses.append("code LIKE ? ESCAPE '\\'")
        args.append(prefix + "%")
    if start:
        clauses.append("date>=?")
        args.append(str(start)[:7])
    if end:
        clauses.append("date<=?")
        args.append(str(end)[:7])
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    with connect(path) as conn:
        total = conn.execute(f"SELECT COUNT(*) AS n FROM macro_observation{where}", args).fetchone()["n"]
        sql = f"""
            SELECT code, name, date, value, unit, yoy_pct, mom_pct, source, collected_at
            FROM macro_observation{where}
            ORDER BY code ASC, date {_date_order_sql(date_order)}
        """
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            args = args + [int(limit), int(offset)]
        df = pd.read_sql_query(sql, conn, params=args)
    if df.empty:
        return int(total), pd.DataFrame(columns=MACRO_COLUMNS)
    df = df.rename(columns={
        "code": "指标代码", "name": "指标名称", "date": "日期", "value": "数值",
        "unit": "单位", "yoy_pct": "同比(%)", "mom_pct": "环比(%)",
        "source": "数据源", "collected_at": "采集时间",
    })
    return int(total), df[MACRO_COLUMNS]

def read_macro_changes_by_run(path: str | Path, run_id: str) -> tuple[set[str], set[str]]:
    """读取本次采集 run_id 写入的宏观观测，返回 (代码集合, 月份集合)。

    供派生指标增量重算识别"本次变更范围"：只重算依赖了这些代码、且落在这些
    月份（及其差分/同比偏移月）的派生行，避免每次定时调度都全量重算。
    run_id 为空时返回空集合，调用方据此回退全量。
    """
    init_schema(path)
    if not run_id:
        return set(), set()
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT DISTINCT code, substr(date, 1, 7) AS ym FROM macro_observation "
            "WHERE run_id=?",
            (str(run_id),),
        ).fetchall()
    codes = {str(r["code"]).strip() for r in rows if r["code"]}
    months = {str(r["ym"])[:7] for r in rows if r["ym"]}
    return codes, months
