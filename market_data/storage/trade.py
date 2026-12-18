"""交易原始表与交易汇总理层读写。

原为根目录 ``storage.py`` 的一部分，按职责拆分后归入本模块；
调用方统一 ``from market_data.storage import ...``。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .core import _bumps_version, _clean, connect, init_schema, trade_biz_key, trade_raw_biz_key, trade_snapshot_biz_key

@_bumps_version
def upsert_trade_exchange(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入交易所每日概况原始表（保留接口原单位：沪亿元/深元）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        records.append((
            trade_raw_biz_key("EX", date), date,
            _clean(r.get("sse_amount")), _clean(r.get("sse_volume")),
            _clean(r.get("sse_float_mv")), _clean(r.get("sse_total_mv")),
            _clean(r.get("szse_amount")), _clean(r.get("szse_float_mv")),
            _clean(r.get("szse_total_mv")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_exchange_raw(
                biz_key, trade_date, sse_amount, sse_volume, sse_float_mv, sse_total_mv,
                szse_amount, szse_float_mv, szse_total_mv, source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                sse_amount=excluded.sse_amount, sse_volume=excluded.sse_volume,
                sse_float_mv=excluded.sse_float_mv, sse_total_mv=excluded.sse_total_mv,
                szse_amount=excluded.szse_amount, szse_float_mv=excluded.szse_float_mv,
                szse_total_mv=excluded.szse_total_mv, source=excluded.source,
                collected_at=excluded.collected_at, run_id=excluded.run_id""",
            records,
        )
    return len(records)

@_bumps_version
def upsert_trade_margin(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入两融账户原始表（13 列原样，单位由计算层处理）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        records.append((
            trade_raw_biz_key("MG", date), date,
            _clean(r.get("financing_balance")), _clean(r.get("securities_balance")),
            _clean(r.get("financing_buy")), _clean(r.get("securities_sell")),
            _clean(r.get("margin_ratio")), _clean(r.get("debt_investors")),
            _clean(r.get("collateral_value")), _clean(r.get("active_investors")),
            _clean(r.get("individual_investors")), _clean(r.get("institutional_investors")),
            _clean(r.get("broker_count")), _clean(r.get("branch_count")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_margin_raw(
                biz_key, trade_date, financing_balance, securities_balance,
                financing_buy, securities_sell, margin_ratio, debt_investors,
                collateral_value, active_investors, individual_investors,
                institutional_investors, broker_count, branch_count,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                financing_balance=excluded.financing_balance,
                securities_balance=excluded.securities_balance,
                financing_buy=excluded.financing_buy,
                securities_sell=excluded.securities_sell,
                margin_ratio=excluded.margin_ratio,
                debt_investors=excluded.debt_investors,
                collateral_value=excluded.collateral_value,
                active_investors=excluded.active_investors,
                individual_investors=excluded.individual_investors,
                institutional_investors=excluded.institutional_investors,
                broker_count=excluded.broker_count, branch_count=excluded.branch_count,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)

@_bumps_version
def upsert_trade_snapshot(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入全A个股快照原始表（逐股一行）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        code = str(r.get("code", "")).strip().zfill(6)
        date = str(r.get("trade_date", ""))[:10]
        if not code or not date:
            continue
        records.append((
            trade_snapshot_biz_key(code, date), date, code,
            str(r.get("name", "") or ""),
            _clean(r.get("pct_change")), _clean(r.get("volume")),
            _clean(r.get("amount")), _clean(r.get("last_price")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_snapshot_raw(
                biz_key, trade_date, code, name, pct_change, volume, amount,
                last_price, source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                name=excluded.name, pct_change=excluded.pct_change,
                volume=excluded.volume, amount=excluded.amount,
                last_price=excluded.last_price, source=excluded.source,
                collected_at=excluded.collected_at, run_id=excluded.run_id""",
            records,
        )
    return len(records)

@_bumps_version
def upsert_trade_breadth(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入东方财富 MCP 市场宽度原始表（每日涨跌家数）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        records.append((
            trade_raw_biz_key("BR", date), date,
            _clean(r.get("up_count")), _clean(r.get("down_count")),
            _clean(r.get("flat_count")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_breadth_raw(
                biz_key, trade_date, up_count, down_count, flat_count,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                up_count=excluded.up_count, down_count=excluded.down_count,
                flat_count=excluded.flat_count, source=excluded.source,
                collected_at=excluded.collected_at, run_id=excluded.run_id""",
            records,
        )
    return len(records)

@_bumps_version
def upsert_trade_congestion(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入乐咕大盘拥挤度原始表（前5%个股成交额占比）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        records.append((
            trade_raw_biz_key("CG", date), date,
            _clean(r.get("close_price")), _clean(r.get("top5_amount_yi")),
            _clean(r.get("total_amount_yi")), _clean(r.get("concentration5")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_congestion_raw(
                biz_key, trade_date, close_price, top5_amount_yi, total_amount_yi,
                concentration5, source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                close_price=excluded.close_price,
                top5_amount_yi=excluded.top5_amount_yi,
                total_amount_yi=excluded.total_amount_yi,
                concentration5=excluded.concentration5,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)

@_bumps_version
def upsert_trade_risk_premium(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入沪深300风险溢价率原始表（韭圈儿 FED 差值，数据源直采值原样落库）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        records.append((
            trade_raw_biz_key("RP", date), date,
            _clean(r.get("risk_premium")), _clean(r.get("ratio")), _clean(r.get("close")),
            _clean(r.get("ma70")), _clean(r.get("avg")),
            _clean(r.get("upper1std")), _clean(r.get("lower1std")),
            _clean(r.get("upper2std")), _clean(r.get("lower2std")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_risk_premium_raw(
                biz_key, trade_date, risk_premium, ratio, close, ma70, avg,
                upper1std, lower1std, upper2std, lower2std,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                risk_premium=excluded.risk_premium, ratio=excluded.ratio,
                close=excluded.close, ma70=excluded.ma70, avg=excluded.avg,
                upper1std=excluded.upper1std, lower1std=excluded.lower1std,
                upper2std=excluded.upper2std, lower2std=excluded.lower2std,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)

def upsert_trade_bond_yield(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """写入国债收益率原始表（按交易日 upsert，缺列留 NULL）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    cols = ("cn_1y", "cn_5y", "cn_10y", "cn_30y", "us_1y", "us_5y", "us_10y", "us_30y")
    for _, r in df.iterrows():
        day = str(r.get("trade_date", ""))[:10]
        if not day:
            continue
        records.append((
            trade_raw_biz_key("BY", day), day,
            *[_clean(r.get(c)) for c in cols],
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    if not records:
        return 0
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_bond_yield_raw(
                biz_key, trade_date, cn_1y, cn_5y, cn_10y, cn_30y,
                us_1y, us_5y, us_10y, us_30y, source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                cn_1y=excluded.cn_1y, cn_5y=excluded.cn_5y,
                cn_10y=excluded.cn_10y, cn_30y=excluded.cn_30y,
                us_1y=excluded.us_1y, us_5y=excluded.us_5y,
                us_10y=excluded.us_10y, us_30y=excluded.us_30y,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)

@_bumps_version
def upsert_trade_index_futures(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入股指期货基差原始表（IF/IH/IC/IM，主键 `{品种}_{YYYYMMDD}`，原值落库）。

    次主力 8 列可空：源站并非每次/每品种都返回，缺列存 NULL；不做跨日插值/回填。
    """
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        day = str(r.get("trade_date", ""))[:10]
        variety = str(r.get("variety", "") or "").strip()
        if not day or not variety:
            continue

        def txt(col: str):
            val = _clean(r.get(col))
            return None if val is None else (str(val).strip() or None)

        records.append((
            trade_raw_biz_key(variety, day), day, variety,
            txt("variety_name"), txt("spot_code"),
            txt("main_contract"), _clean(r.get("futures_price")), _clean(r.get("spot_price")),
            _clean(r.get("basis")), txt("expiry_date"), _clean(r.get("days_to_expiry")),
            _clean(r.get("period_dividend")), _clean(r.get("adjusted_basis")),
            _clean(r.get("main_annual_basis_pct")), _clean(r.get("annual_basis_pct")),
            txt("next_main_contract"), _clean(r.get("next_main_price")),
            _clean(r.get("next_main_basis")), txt("next_main_expiry_date"),
            _clean(r.get("next_main_days_to_expiry")), _clean(r.get("next_main_period_dividend")),
            _clean(r.get("next_main_adjusted_basis")),
            _clean(r.get("next_main_annual_basis_pct")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    if not records:
        return 0
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_index_futures_raw(
                biz_key, trade_date, variety, variety_name, spot_code,
                main_contract, futures_price, spot_price, basis, expiry_date,
                days_to_expiry, period_dividend, adjusted_basis,
                main_annual_basis_pct, annual_basis_pct,
                next_main_contract, next_main_price, next_main_basis, next_main_expiry_date,
                next_main_days_to_expiry, next_main_period_dividend,
                next_main_adjusted_basis, next_main_annual_basis_pct,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                trade_date=excluded.trade_date, variety=excluded.variety,
                variety_name=excluded.variety_name, spot_code=excluded.spot_code,
                main_contract=excluded.main_contract, futures_price=excluded.futures_price,
                spot_price=excluded.spot_price, basis=excluded.basis,
                expiry_date=excluded.expiry_date, days_to_expiry=excluded.days_to_expiry,
                period_dividend=excluded.period_dividend, adjusted_basis=excluded.adjusted_basis,
                main_annual_basis_pct=excluded.main_annual_basis_pct,
                annual_basis_pct=excluded.annual_basis_pct,
                next_main_contract=excluded.next_main_contract,
                next_main_price=excluded.next_main_price, next_main_basis=excluded.next_main_basis,
                next_main_expiry_date=excluded.next_main_expiry_date,
                next_main_days_to_expiry=excluded.next_main_days_to_expiry,
                next_main_period_dividend=excluded.next_main_period_dividend,
                next_main_adjusted_basis=excluded.next_main_adjusted_basis,
                next_main_annual_basis_pct=excluded.next_main_annual_basis_pct,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)


def read_trade_raw(path: str | Path, table: str, start: str | None = None,
                   end: str | None = None) -> pd.DataFrame:
    """读取交易原始表（含 risk_premium / bond_yield / index_futures），可按日期范围过滤。"""
    init_schema(path)
    allowed = {"exchange": "trade_exchange_raw", "margin": "trade_margin_raw",
               "snapshot": "trade_snapshot_raw", "breadth": "trade_breadth_raw",
               "congestion": "trade_congestion_raw", "risk_premium": "trade_risk_premium_raw",
               "bond_yield": "trade_bond_yield_raw", "index_futures": "trade_index_futures_raw"}
    if table not in allowed:
        return pd.DataFrame()
    sql = f"SELECT * FROM {allowed[table]}"
    args: list = []
    where = []
    if start:
        where.append("trade_date>=?")
        args.append(str(start)[:10])
    if end:
        where.append("trade_date<=?")
        args.append(str(end)[:10])
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY trade_date DESC"
    with connect(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return pd.DataFrame([dict(r) for r in rows])

def trade_raw_dates(path: str | Path, table: str) -> list[str]:
    """返回某原始表已落库的交易日列表（升序）。"""
    init_schema(path)
    allowed = {"exchange": "trade_exchange_raw", "margin": "trade_margin_raw",
               "snapshot": "trade_snapshot_raw", "breadth": "trade_breadth_raw",
               "congestion": "trade_congestion_raw", "risk_premium": "trade_risk_premium_raw",
               "bond_yield": "trade_bond_yield_raw", "index_futures": "trade_index_futures_raw"}
    if table not in allowed:
        return []
    with connect(path) as conn:
        rows = conn.execute(
            f"SELECT DISTINCT trade_date FROM {allowed[table]} ORDER BY trade_date"
        ).fetchall()
    return [r["trade_date"] for r in rows]


# ---------- 交易计算宽表 ----------

@_bumps_version
def upsert_trade(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入交易计算宽表；df 每行为一交易日的 11 指标 + 涨跌家数。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        records.append((
            trade_biz_key(date), date,
            _clean(r.get("total_amount")), _clean(r.get("concentration5")),
            _clean(r.get("risk_premium")),
            _clean(r.get("margin_ratio")), _clean(r.get("margin_financing_ratio")),
            _clean(r.get("margin_balance")), _clean(r.get("financing_balance")),
            _clean(r.get("securities_balance")), _clean(r.get("financing_to_float_mv")),
            _clean(r.get("financing_buy_pct")), _clean(r.get("debt_investors")),
            _clean(r.get("active_investors")),
            _clean(r.get("cn_1y")), _clean(r.get("cn_5y")),
            _clean(r.get("cn_10y")), _clean(r.get("cn_30y")),
            _clean(r.get("us_1y")), _clean(r.get("us_5y")),
            _clean(r.get("us_10y")), _clean(r.get("us_30y")),
            _clean(r.get("up_count")), _clean(r.get("down_count")), _clean(r.get("flat_count")),
            str(r.get("source_set", "") or ""), str(r.get("computed_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_observation(
                biz_key, trade_date, total_amount, concentration5, risk_premium, margin_ratio,
                margin_financing_ratio, margin_balance, financing_balance,
                securities_balance, financing_to_float_mv, financing_buy_pct,
                debt_investors, active_investors,
                cn_1y, cn_5y, cn_10y, cn_30y, us_1y, us_5y, us_10y, us_30y,
                up_count, down_count, flat_count,
                source_set, computed_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                total_amount=excluded.total_amount, concentration5=excluded.concentration5,
                risk_premium=excluded.risk_premium,
                margin_ratio=excluded.margin_ratio,
                margin_financing_ratio=excluded.margin_financing_ratio,
                margin_balance=excluded.margin_balance,
                financing_balance=excluded.financing_balance,
                securities_balance=excluded.securities_balance,
                financing_to_float_mv=excluded.financing_to_float_mv,
                financing_buy_pct=excluded.financing_buy_pct,
                debt_investors=excluded.debt_investors,
                active_investors=excluded.active_investors,
                cn_1y=excluded.cn_1y, cn_5y=excluded.cn_5y,
                cn_10y=excluded.cn_10y, cn_30y=excluded.cn_30y,
                us_1y=excluded.us_1y, us_5y=excluded.us_5y,
                us_10y=excluded.us_10y, us_30y=excluded.us_30y,
                up_count=excluded.up_count, down_count=excluded.down_count,
                flat_count=excluded.flat_count, source_set=excluded.source_set,
                computed_at=excluded.computed_at, run_id=excluded.run_id""",
            records,
        )
    return len(records)

@_bumps_version
def replace_trade(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """全量替换交易计算宽表（手动全量重算时清理陈旧行）。"""
    init_schema(path)
    with connect(path) as conn:
        conn.execute("DELETE FROM trade_observation")
    return upsert_trade(path, df, run_id)

def read_trade(path: str | Path, start: str | None = None,
               end: str | None = None) -> pd.DataFrame:
    """读取交易计算宽表，按交易日升序，可按日期范围过滤。"""
    init_schema(path)
    sql = "SELECT * FROM trade_observation"
    args: list = []
    where = []
    if start:
        where.append("trade_date>=?")
        args.append(str(start)[:10])
    if end:
        where.append("trade_date<=?")
        args.append(str(end)[:10])
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY trade_date"
    with connect(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return pd.DataFrame([dict(r) for r in rows])
