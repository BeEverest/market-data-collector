"""交易原始表与交易汇总理层读写。

原为根目录 ``storage.py`` 的一部分，按职责拆分后归入本模块；
调用方统一 ``from market_data.storage import ...``。
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

from .core import _bumps_version, _clean, connect, init_schema, trade_biz_key, trade_raw_biz_key, trade_snapshot_biz_key
from ..premium_series import DEFAULT_SERIES_CODE, RISK_PREMIUM_BY_CODE

# 股指期货原始表对外的标准 18 列。线上旧表增量补列后仍保留旧 TinySoft 列，
# 读取时只取这 18 列，避免旧列泄露到预览/看板/接口（旧值不可靠）。
INDEX_FUTURES_RAW_COLUMNS = (
    "biz_key", "trade_date", "variety", "variety_name", "spot_code", "contract",
    "long_oi", "long_oi_chg", "short_oi", "short_oi_chg", "net_position",
    "futures_settle", "spot_close", "spot_change", "basis",
    "source", "collected_at", "run_id",
)

@_bumps_version
def upsert_trade_exchange(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入交易所每日概况原始表（保留接口原单位：沪亿元/深元）。

    逐列非空覆盖：新值非 NULL 才覆盖，新值为 NULL 时保留库内已有值，
    避免某一市场接口临时失败（如深交所网络不可达）时半行结果把已有原值擦成 NULL。
    """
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
                sse_amount=COALESCE(excluded.sse_amount, trade_exchange_raw.sse_amount),
                sse_volume=COALESCE(excluded.sse_volume, trade_exchange_raw.sse_volume),
                sse_float_mv=COALESCE(excluded.sse_float_mv, trade_exchange_raw.sse_float_mv),
                sse_total_mv=COALESCE(excluded.sse_total_mv, trade_exchange_raw.sse_total_mv),
                szse_amount=COALESCE(excluded.szse_amount, trade_exchange_raw.szse_amount),
                szse_float_mv=COALESCE(excluded.szse_float_mv, trade_exchange_raw.szse_float_mv),
                szse_total_mv=COALESCE(excluded.szse_total_mv, trade_exchange_raw.szse_total_mv),
                source=excluded.source,
                collected_at=excluded.collected_at, run_id=excluded.run_id""",
            records,
        )
    return len(records)

@_bumps_version
def upsert_trade_a_share_mc(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入 A股总市值（沪深）日频原始表（沪亿元/深元原值，a_share_mc 亿元；业务键 AMC_{YYYYMMDD}）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        records.append((
            trade_raw_biz_key("AMC", date), date,
            _clean(r.get("sse_total_mv")), _clean(r.get("szse_total_mv")),
            _clean(r.get("a_share_mc")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_a_share_mc_raw(
                biz_key, trade_date, sse_total_mv, szse_total_mv, a_share_mc,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                sse_total_mv=excluded.sse_total_mv,
                szse_total_mv=excluded.szse_total_mv,
                a_share_mc=excluded.a_share_mc,
                source=excluded.source,
                collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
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
def upsert_trade_index_roe(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入指数 ROE_TTM 日频原始表（业务键 IROE_{index_code}_{YYYYMMDD}）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        icode = str(r.get("index_code", "") or "").strip()
        if not date or not icode:
            continue
        records.append((
            f"IROE_{icode}_{date.replace('-', '')}", date, icode,
            str(r.get("index_name", "") or ""), _clean(r.get("roe_ttm")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_index_roe_raw(
                biz_key, trade_date, index_code, index_name, roe_ttm,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                index_name=excluded.index_name, roe_ttm=excluded.roe_ttm,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)

HIGH_LOW_RAW_COLUMNS = (
    "biz_key", "trade_date", "new_high_cnt", "new_low_cnt",
    "new_high60_cnt", "new_low60_cnt", "new_high120_cnt", "new_low120_cnt",
    "source", "collected_at", "run_id",
)


@_bumps_version
def upsert_trade_high_low(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入 20/60/120 日新高/新低家数原始表（业务键 HL_{YYYYMMDD}）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        records.append((
            trade_raw_biz_key("HL", date), date,
            _clean(r.get("new_high_cnt")), _clean(r.get("new_low_cnt")),
            _clean(r.get("new_high60_cnt")), _clean(r.get("new_low60_cnt")),
            _clean(r.get("new_high120_cnt")), _clean(r.get("new_low120_cnt")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_high_low_raw(
                biz_key, trade_date, new_high_cnt, new_low_cnt,
                new_high60_cnt, new_low60_cnt, new_high120_cnt, new_low120_cnt,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                new_high_cnt=excluded.new_high_cnt, new_low_cnt=excluded.new_low_cnt,
                new_high60_cnt=excluded.new_high60_cnt, new_low60_cnt=excluded.new_low60_cnt,
                new_high120_cnt=excluded.new_high120_cnt, new_low120_cnt=excluded.new_low120_cnt,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)

MA_STATS_RAW_COLUMNS = (
    "biz_key", "trade_date", "ma5_above_pct", "ma20_above_pct", "ma60_above_pct",
    "ma5_above_cnt", "ma20_above_cnt", "ma60_above_cnt",
    "active_stock_cnt", "constituent_stock_cnt",
    "source", "collected_at", "run_id",
)


@_bumps_version
def upsert_trade_ma_statistics(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入 5/20/60 日均线上方占比原始表（业务键 MA_{YYYYMMDD}）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        def _int_col(name: str):
            raw = _clean(r.get(name))
            return int(raw) if raw is not None else None

        records.append((
            trade_raw_biz_key("MA", date), date,
            _clean(r.get("ma5_above_pct")), _clean(r.get("ma20_above_pct")),
            _clean(r.get("ma60_above_pct")),
            _int_col("ma5_above_cnt"), _int_col("ma20_above_cnt"),
            _int_col("ma60_above_cnt"),
            _int_col("active_stock_cnt"), _int_col("constituent_stock_cnt"),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_ma_stats_raw(
                biz_key, trade_date, ma5_above_pct, ma20_above_pct, ma60_above_pct,
                ma5_above_cnt, ma20_above_cnt, ma60_above_cnt,
                active_stock_cnt, constituent_stock_cnt,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                ma5_above_pct=excluded.ma5_above_pct,
                ma20_above_pct=excluded.ma20_above_pct,
                ma60_above_pct=excluded.ma60_above_pct,
                ma5_above_cnt=excluded.ma5_above_cnt,
                ma20_above_cnt=excluded.ma20_above_cnt,
                ma60_above_cnt=excluded.ma60_above_cnt,
                active_stock_cnt=excluded.active_stock_cnt,
                constituent_stock_cnt=excluded.constituent_stock_cnt,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)

FEAR_GREED_RAW_COLUMNS = (
    "biz_key", "trade_date", "fear_greed", "source", "collected_at", "run_id",
)


@_bumps_version
def upsert_trade_fear_greed(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入恐贪指数原始表（业务键 FG_{YYYYMMDD}）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        records.append((
            trade_raw_biz_key("FG", date), date, _clean(r.get("fear_greed")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_fear_greed_raw(
                biz_key, trade_date, fear_greed, source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                fear_greed=excluded.fear_greed, source=excluded.source,
                collected_at=excluded.collected_at, run_id=excluded.run_id""",
            records,
        )
    return len(records)


HS300_DD_RAW_COLUMNS = (
    "biz_key", "trade_date", "dd50_ratio", "dd50_count", "valid_count",
    "hs300_close", "source", "collected_at", "run_id",
)


@_bumps_version
def upsert_trade_hs300_drawdown(path: str | Path, df: pd.DataFrame,
                                run_id: str = "") -> int:
    """幂等写入沪深300回撤超50%占比原始表（业务键 HSDD_{YYYYMMDD}）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        def _int_col(name: str):
            raw = _clean(r.get(name))
            return int(raw) if raw is not None else None

        records.append((
            trade_raw_biz_key("HSDD", date), date,
            _clean(r.get("dd50_ratio")),
            _int_col("dd50_count"), _int_col("valid_count"),
            _clean(r.get("hs300_close")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_hs300_dd_raw(
                biz_key, trade_date, dd50_ratio, dd50_count, valid_count,
                hs300_close, source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                dd50_ratio=excluded.dd50_ratio,
                dd50_count=excluded.dd50_count,
                valid_count=excluded.valid_count,
                hs300_close=excluded.hs300_close,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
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
    """幂等写入权益溢价与指数估值 原始表（35 序列长表：一行 = 交易日 × 序列）。

    原有权益溢价 7 序列：前 4 个为 equity-bond 直采值，csi_dividend_fed /
    csi_dividend_yield 为指数估值接口直采值，csi_dividend 为数据处理阶段派生的
    中证红利股息溢价率；指数 PE 12 序列（pe_*，含万得全A）与指数 PB 12 序列（pb_*）
    均来自指数估值接口，risk_premium 存倍数、close 存指数收盘。
    兼容旧调用：缺 `series_code` 时按 `hs300_fed` 落库。
    """
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        date = str(r.get("trade_date", ""))[:10]
        if not date:
            continue
        code = str(r.get("series_code", "") or DEFAULT_SERIES_CODE).strip() or DEFAULT_SERIES_CODE
        meta = RISK_PREMIUM_BY_CODE.get(code, {})
        name = str(r.get("series_name", "") or meta.get("name") or code)
        records.append((
            trade_raw_biz_key(f"EP_{code}", date), date, code, name,
            _clean(r.get("risk_premium")), _clean(r.get("ratio")), _clean(r.get("close")),
            _clean(r.get("ma70")), _clean(r.get("avg")),
            _clean(r.get("upper1std")), _clean(r.get("lower1std")),
            _clean(r.get("upper2std")), _clean(r.get("lower2std")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_risk_premium_raw(
                biz_key, trade_date, series_code, series_name,
                risk_premium, ratio, close, ma70, avg,
                upper1std, lower1std, upper2std, lower2std,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                series_code=excluded.series_code, series_name=excluded.series_name,
                risk_premium=excluded.risk_premium, ratio=excluded.ratio,
                close=excluded.close, ma70=excluded.ma70, avg=excluded.avg,
                upper1std=excluded.upper1std, lower1std=excluded.lower1std,
                upper2std=excluded.upper2std, lower2std=excluded.lower2std,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)


PCT_COLUMNS = (
    "biz_key", "trade_date", "series_code", "series_name", "value",
    "pct_6m", "pct_1y", "pct_3y", "pct_5y", "pct_10y", "pct_all",
    "n_6m", "n_1y", "n_3y", "n_5y", "n_10y", "n_all",
    "computed_at", "run_id",
)


def _pct_records(df: pd.DataFrame, run_id: str) -> list[tuple]:
    records = []
    for _, r in df.iterrows():
        day = str(r.get("trade_date", ""))[:10]
        code = str(r.get("series_code", "") or "").strip()
        if not day or not code:
            continue
        meta = RISK_PREMIUM_BY_CODE.get(code, {})
        name = str(r.get("series_name", "") or meta.get("name") or code)
        ns = []
        for key in ("6m", "1y", "3y", "5y", "10y", "all"):
            raw = r.get(f"n_{key}")
            try:
                ns.append(None if raw is None or float(raw) != float(raw) else int(float(raw)))
            except (TypeError, ValueError):
                ns.append(None)
        records.append((
            f"PCT_{code}_{day.replace('-', '')}", day, code, name,
            _clean(r.get("value")),
            _clean(r.get("pct_6m")), _clean(r.get("pct_1y")), _clean(r.get("pct_3y")),
            _clean(r.get("pct_5y")), _clean(r.get("pct_10y")), _clean(r.get("pct_all")),
            *ns,
            str(r.get("computed_at", "") or ""), run_id or str(r.get("run_id", "") or ""),
        ))
    return records


@_bumps_version
def replace_trade_risk_premium_percentile(path: str | Path, df: pd.DataFrame,
                                          run_id: str = "") -> int:
    """全量重建权益溢价百分位派生表（整表替换，清理陈旧行）。"""
    init_schema(path)
    records = _pct_records(df, run_id) if df is not None and not df.empty else []
    with connect(path) as conn:
        conn.execute("DELETE FROM trade_risk_premium_percentile")
        if records:
            marks = ",".join("?" for _ in PCT_COLUMNS)
            conn.executemany(
                f"INSERT INTO trade_risk_premium_percentile({','.join(PCT_COLUMNS)}) "
                f"VALUES({marks})",
                records,
            )
    return len(records)


@_bumps_version
def upsert_trade_risk_premium_percentile(path: str | Path, df: pd.DataFrame,
                                         run_id: str = "") -> int:
    """增量写入权益溢价百分位派生表（按 biz_key 幂等 upsert）。"""
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = _pct_records(df, run_id)
    if not records:
        return 0
    marks = ",".join("?" for _ in PCT_COLUMNS)
    updates = ", ".join(f"{c}=excluded.{c}" for c in PCT_COLUMNS if c != "biz_key")
    with connect(path) as conn:
        conn.executemany(
            f"INSERT INTO trade_risk_premium_percentile({','.join(PCT_COLUMNS)}) "
            f"VALUES({marks}) ON CONFLICT(biz_key) DO UPDATE SET {updates}",
            records,
        )
    return len(records)


def read_trade_premium_percentile(path: str | Path, series_code: str | None = None,
                                  start: str | None = None, end: str | None = None,
                                  trade_date: str | None = None) -> pd.DataFrame:
    """读取权益溢价百分位派生表（可按序列 / 日期 / 单日过滤）。"""
    init_schema(path)
    sql = ("SELECT biz_key, trade_date, series_code, series_name, value, "
           "pct_6m, pct_1y, pct_3y, pct_5y, pct_10y, pct_all, "
           "n_6m, n_1y, n_3y, n_5y, n_10y, n_all, computed_at, run_id "
           "FROM trade_risk_premium_percentile")
    where, args = [], []
    if series_code:
        where.append("series_code=?")
        args.append(str(series_code))
    if trade_date:
        where.append("trade_date=?")
        args.append(str(trade_date)[:10])
    else:
        if start:
            where.append("trade_date>=?")
            args.append(str(start)[:10])
        if end:
            where.append("trade_date<=?")
            args.append(str(end)[:10])
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY trade_date DESC, series_code ASC"
    with connect(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return pd.DataFrame([dict(r) for r in rows])

@_bumps_version
def upsert_trade_bond_yield(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """写入国债收益率原始表（按交易日 upsert，缺列留 NULL）。

    更新时采用非空覆盖（COALESCE(excluded, 原值)）：单个数据源本次缺值 / 静默空返时
    只保留原值，不把该列历史值覆盖成 NULL（防止中债长区间空返清空中国国债列）。
    """
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    cols = ("cn_1y", "cn_2y", "cn_5y", "cn_10y", "cn_30y",
            "us_1y", "us_2y", "us_5y", "us_10y", "us_30y")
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
                biz_key, trade_date, cn_1y, cn_2y, cn_5y, cn_10y, cn_30y,
                us_1y, us_2y, us_5y, us_10y, us_30y, source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                cn_1y=COALESCE(excluded.cn_1y, cn_1y),
                cn_2y=COALESCE(excluded.cn_2y, cn_2y),
                cn_5y=COALESCE(excluded.cn_5y, cn_5y),
                cn_10y=COALESCE(excluded.cn_10y, cn_10y),
                cn_30y=COALESCE(excluded.cn_30y, cn_30y),
                us_1y=COALESCE(excluded.us_1y, us_1y),
                us_2y=COALESCE(excluded.us_2y, us_2y),
                us_5y=COALESCE(excluded.us_5y, us_5y),
                us_10y=COALESCE(excluded.us_10y, us_10y),
                us_30y=COALESCE(excluded.us_30y, us_30y),
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)

@_bumps_version
def upsert_trade_index_futures(path: str | Path, df: pd.DataFrame, run_id: str = "") -> int:
    """幂等写入股指期货持仓与基差原始表（IF/IH/IC/IM，主键 `{品种}_{YYYYMMDD}`）。

    指标：多单量/多单增减、空单量/空单增减、净仓位（多−空）、期指结算价、
    基准指数、指数涨跌、基差（基准指数−期指结算价）；缺值存 NULL，不做跨日回填。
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
            txt("variety_name"), txt("spot_code"), txt("contract"),
            _clean(r.get("long_oi")), _clean(r.get("long_oi_chg")),
            _clean(r.get("short_oi")), _clean(r.get("short_oi_chg")),
            _clean(r.get("net_position")), _clean(r.get("futures_settle")),
            _clean(r.get("spot_close")), _clean(r.get("spot_change")),
            _clean(r.get("basis")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    if not records:
        return 0
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_index_futures_raw(
                biz_key, trade_date, variety, variety_name, spot_code, contract,
                long_oi, long_oi_chg, short_oi, short_oi_chg, net_position,
                futures_settle, spot_close, spot_change, basis,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                trade_date=excluded.trade_date, variety=excluded.variety,
                variety_name=excluded.variety_name, spot_code=excluded.spot_code,
                contract=excluded.contract,
                long_oi=excluded.long_oi, long_oi_chg=excluded.long_oi_chg,
                short_oi=excluded.short_oi, short_oi_chg=excluded.short_oi_chg,
                net_position=excluded.net_position,
                futures_settle=excluded.futures_settle,
                spot_close=excluded.spot_close, spot_change=excluded.spot_change,
                basis=excluded.basis,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)


@_bumps_version
def upsert_trade_index_futures_contracts(path: str | Path, df: pd.DataFrame,
                                         run_id: str = "") -> int:
    """幂等写入股指期货全合约每日汇总表（主键 `{合约}_{YYYYMMDD}`）。

    一行 = 一个「合约 × 交易日」，列口径与主力表标准 18 列一致；全合约数据只供
    看板「当前主力单合约」完整历史使用，不挂 new_row_log 触发器、不改变主力表的
    完成度/监控口径。缺日期/品种/合约的行跳过；缺值存 NULL，不做跨日回填。
    """
    if df is None or df.empty:
        return 0
    init_schema(path)
    records = []
    for _, r in df.iterrows():
        day = str(r.get("trade_date", ""))[:10]
        variety = str(r.get("variety", "") or "").strip().upper()
        contract = str(r.get("contract", "") or "").strip().upper()
        if not day or not variety or not contract:
            continue

        def txt(col: str):
            val = _clean(r.get(col))
            return None if val is None else (str(val).strip() or None)

        records.append((
            trade_raw_biz_key(contract, day), day, variety,
            txt("variety_name"), txt("spot_code"), contract,
            _clean(r.get("long_oi")), _clean(r.get("long_oi_chg")),
            _clean(r.get("short_oi")), _clean(r.get("short_oi_chg")),
            _clean(r.get("net_position")), _clean(r.get("futures_settle")),
            _clean(r.get("spot_close")), _clean(r.get("spot_change")),
            _clean(r.get("basis")),
            str(r.get("source", "") or ""), str(r.get("collected_at", "") or ""), run_id,
        ))
    if not records:
        return 0
    with connect(path) as conn:
        conn.executemany(
            """INSERT INTO trade_index_futures_contract_raw(
                biz_key, trade_date, variety, variety_name, spot_code, contract,
                long_oi, long_oi_chg, short_oi, short_oi_chg, net_position,
                futures_settle, spot_close, spot_change, basis,
                source, collected_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(biz_key) DO UPDATE SET
                trade_date=excluded.trade_date, variety=excluded.variety,
                variety_name=excluded.variety_name, spot_code=excluded.spot_code,
                contract=excluded.contract,
                long_oi=excluded.long_oi, long_oi_chg=excluded.long_oi_chg,
                short_oi=excluded.short_oi, short_oi_chg=excluded.short_oi_chg,
                net_position=excluded.net_position,
                futures_settle=excluded.futures_settle,
                spot_close=excluded.spot_close, spot_change=excluded.spot_change,
                basis=excluded.basis,
                source=excluded.source, collected_at=excluded.collected_at,
                run_id=excluded.run_id""",
            records,
        )
    return len(records)


def read_trade_index_futures_contracts(path: str | Path, contract: str | None = None,
                                       start: str | None = None,
                                       end: str | None = None) -> pd.DataFrame:
    """读取股指期货全合约每日汇总表（标准 18 列，按交易日升序）。"""
    init_schema(path)
    select_cols = ", ".join(INDEX_FUTURES_RAW_COLUMNS)
    sql = f"SELECT {select_cols} FROM trade_index_futures_contract_raw"
    args: list = []
    where = []
    if contract:
        where.append("contract=?")
        args.append(str(contract).strip().upper())
    if start:
        where.append("trade_date>=?")
        args.append(str(start)[:10])
    if end:
        where.append("trade_date<=?")
        args.append(str(end)[:10])
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY trade_date ASC, variety ASC, contract ASC"
    with connect(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=list(INDEX_FUTURES_RAW_COLUMNS))


def read_trade_raw(path: str | Path, table: str, start: str | None = None,
                   end: str | None = None) -> pd.DataFrame:
    """读取交易原始表（含 risk_premium / bond_yield / index_futures），可按日期范围过滤。"""
    init_schema(path)
    allowed = {"exchange": "trade_exchange_raw", "a_share_mc": "trade_a_share_mc_raw",
               "margin": "trade_margin_raw",
               "snapshot": "trade_snapshot_raw", "breadth": "trade_breadth_raw",
               "congestion": "trade_congestion_raw", "risk_premium": "trade_risk_premium_raw",
               "bond_yield": "trade_bond_yield_raw", "index_futures": "trade_index_futures_raw",
               "index_roe": "trade_index_roe_raw", "high_low": "trade_high_low_raw",
               "ma_stats": "trade_ma_stats_raw", "hs300_dd": "trade_hs300_dd_raw",
               "fear_greed": "trade_fear_greed_raw"}
    if table not in allowed:
        return pd.DataFrame()
    if table == "index_futures":
        select_cols = ", ".join(INDEX_FUTURES_RAW_COLUMNS)
    elif table == "high_low":
        # 旧库 ALTER 补列后物理列序会把 60/120 日列排在末尾，这里显式按
        # 20→60→120 日 → 溯源列的顺序读取，供按天预览稳定展示。
        select_cols = ", ".join(HIGH_LOW_RAW_COLUMNS)
    elif table == "ma_stats":
        select_cols = ", ".join(MA_STATS_RAW_COLUMNS)
    elif table == "hs300_dd":
        select_cols = ", ".join(HS300_DD_RAW_COLUMNS)
    elif table == "fear_greed":
        select_cols = ", ".join(FEAR_GREED_RAW_COLUMNS)
    else:
        select_cols = "*"
    sql = f"SELECT {select_cols} FROM {allowed[table]}"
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
    if table == "risk_premium":
        sql += " ORDER BY trade_date DESC, series_code ASC"
    elif table == "index_roe":
        sql += " ORDER BY trade_date DESC, index_code ASC"
    else:
        sql += " ORDER BY trade_date DESC"
    with connect(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return pd.DataFrame([dict(r) for r in rows])

def trade_raw_dates(path: str | Path, table: str) -> list[str]:
    """返回某原始表已落库的交易日列表（升序）。"""
    init_schema(path)
    allowed = {"exchange": "trade_exchange_raw", "a_share_mc": "trade_a_share_mc_raw",
               "margin": "trade_margin_raw",
               "snapshot": "trade_snapshot_raw", "breadth": "trade_breadth_raw",
               "congestion": "trade_congestion_raw", "risk_premium": "trade_risk_premium_raw",
               "bond_yield": "trade_bond_yield_raw", "index_futures": "trade_index_futures_raw",
               "index_roe": "trade_index_roe_raw", "high_low": "trade_high_low_raw",
               "ma_stats": "trade_ma_stats_raw", "hs300_dd": "trade_hs300_dd_raw",
               "fear_greed": "trade_fear_greed_raw"}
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
            _clean(r.get("financing_buy_pct")), _clean(r.get("turnover_rate")),
            _clean(r.get("debt_investors")),
            _clean(r.get("active_investors")),
            _clean(r.get("cn_1y")), _clean(r.get("cn_2y")), _clean(r.get("cn_5y")),
            _clean(r.get("cn_10y")), _clean(r.get("cn_30y")),
            _clean(r.get("us_1y")), _clean(r.get("us_2y")), _clean(r.get("us_5y")),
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
                turnover_rate, debt_investors, active_investors,
                cn_1y, cn_2y, cn_5y, cn_10y, cn_30y,
                us_1y, us_2y, us_5y, us_10y, us_30y,
                up_count, down_count, flat_count,
                source_set, computed_at, run_id
            ) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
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
                turnover_rate=excluded.turnover_rate,
                debt_investors=excluded.debt_investors,
                active_investors=excluded.active_investors,
                cn_1y=excluded.cn_1y, cn_2y=excluded.cn_2y, cn_5y=excluded.cn_5y,
                cn_10y=excluded.cn_10y, cn_30y=excluded.cn_30y,
                us_1y=excluded.us_1y, us_2y=excluded.us_2y, us_5y=excluded.us_5y,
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
