"""存储层基础：连接、建表、元数据与版本号、业务主键、ADS 快照。

原为根目录 ``storage.py`` 的一部分，按职责拆分后归入本模块；
调用方统一 ``from market_data.storage import ...``。
"""
from __future__ import annotations

import functools
import logging
import sqlite3
import sys
import threading
from pathlib import Path

import pandas as pd

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1"

DEFAULT_DB_PATH = "database/market_data.db"

MACRO_COLUMNS = [
    "指标代码", "指标名称", "日期", "数值", "单位",
    "同比(%)", "环比(%)", "数据源", "采集时间",
]

ETF_COLUMNS = [
    "基金代码", "基金简称", "交易市场", "交易日期",
    "份额(亿份)", "单位净值(元)", "规模(亿元)", "数据源", "采集时间",
]
# 深交所接口断连时用于展示的兜底行标记：已存在业务键必须 DO NOTHING，
# 禁止把兜底行当作新采集写回覆盖原数据，也不计入采集量统计。

ETF_FALLBACK_MARK = "沿用已落库"

ETF_FALLBACK_SOURCE = "深交所接口失败-沿用已落库（不计新增）"

INDEX_COLUMNS = [
    "指数代码", "指数名称", "交易日期",
    "开盘价", "最高价", "最低价", "收盘价", "成交量", "涨跌幅(%)",
    "数据源", "采集时间",
]

RUN_FIELDS = [
    "run_id", "run_type", "run_date", "run_time",
    "category", "interface_key", "interface_name",
    "params", "status", "attempts", "rows", "error", "duration_sec", "biz_key",
]

# 股指期货原始表标准结构（18 列，只保留新口径列）。历史旧 TinySoft 口径表
# （26 列）启动时重建为以下 18 列：删除全部旧 TinySoft 列，旧行仅保留标准列值
# （缺失新列留 NULL，回补时按 biz_key 幂等 upsert 覆盖），不清理 new_row_log 旧流水。
INDEX_FUTURES_COLUMNS = [
    ("biz_key", "TEXT PRIMARY KEY"),
    ("trade_date", "TEXT NOT NULL"),
    ("variety", "TEXT NOT NULL"),
    ("variety_name", "TEXT"),
    ("spot_code", "TEXT"),
    ("contract", "TEXT"),
    ("long_oi", "INTEGER"),
    ("long_oi_chg", "INTEGER"),
    ("short_oi", "INTEGER"),
    ("short_oi_chg", "INTEGER"),
    ("net_position", "INTEGER"),
    ("futures_settle", "REAL"),
    ("spot_close", "REAL"),
    ("spot_change", "REAL"),
    ("basis", "REAL"),
    ("source", "TEXT"),
    ("collected_at", "TEXT"),
    ("run_id", "TEXT"),
]
INDEX_FUTURES_COLUMN_NAMES = [name for name, _ in INDEX_FUTURES_COLUMNS]


def _migrate_index_futures_table(conn: sqlite3.Connection) -> None:
    """旧 TinySoft 表重建为标准 18 列：删除旧列、保留旧行、不清理 new_row_log。"""
    cols = [str(r["name"]) for r in conn.execute(
        "PRAGMA table_info(trade_index_futures_raw)")]
    if not cols or cols == INDEX_FUTURES_COLUMN_NAMES:
        return
    if not {"biz_key", "trade_date", "variety"}.issubset(cols):
        logger.warning("trade_index_futures_raw 结构异常（缺基础列），跳过重建：%s", cols)
        return
    legacy = [c for c in cols if c not in INDEX_FUTURES_COLUMN_NAMES]
    copy_cols = [c for c in INDEX_FUTURES_COLUMN_NAMES if c in cols]
    logger.warning("trade_index_futures_raw 重建为标准 18 列（删除旧列 %s，保留旧行 %d 列）",
                   ", ".join(legacy) or "无", len(copy_cols))
    temp = "trade_index_futures_raw__v2"
    col_ddl = ",\n                ".join(f"{name} {dtype}" for name, dtype in INDEX_FUTURES_COLUMNS)
    conn.execute(f"DROP TABLE IF EXISTS {temp}")
    conn.execute(f"CREATE TABLE {temp} (\n                {col_ddl}\n            )")
    names_sql = ", ".join(f'"{c}"' for c in copy_cols)
    conn.execute(f"INSERT INTO {temp} ({names_sql}) SELECT {names_sql} "
                 "FROM trade_index_futures_raw")
    conn.execute("DROP TABLE trade_index_futures_raw")
    conn.execute(f"ALTER TABLE {temp} RENAME TO trade_index_futures_raw")

def db_path(config: dict, base_dir: Path) -> Path:
    raw = config.get("storage", {}).get("db_path", DEFAULT_DB_PATH)
    path = Path(raw)
    return path if path.is_absolute() else Path(base_dir) / path

def connect(path: str | Path) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), timeout=30, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA synchronous=NORMAL")
    conn.execute("PRAGMA busy_timeout=30000")
    return conn

def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    """为旧库补列；表名/列名均为本模块内部常量，不接受外部输入。"""
    cols = {str(r["name"]) for r in conn.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


# schema 幂等缓存：路径 -> 初始化时的 inode。见 init_schema 说明。

_schema_guard = threading.Lock()
_schema_ready: dict[str, int] = {}

def _inode_of(path: Path) -> int:
    try:
        return path.stat().st_ino
    except OSError:
        return 0

def init_schema(path: str | Path) -> None:
    """建表 / 补列 / 写系统元信息（幂等）。

    该函数位于 status_counts 等读取热路径上，而 executescript 需要写锁：
    并发请求会互相排队（busy_timeout 30s），是页面刷新卡顿的主因。
    这里按「路径 + inode」做进程内幂等——同一库文件只真正执行一次；
    文件被删除重建（inode 变化）时自动重新初始化，兼容测试中的临时库。
    """
    target = Path(path)
    key = str(target.resolve())
    inode = _inode_of(target)
    if inode and _schema_ready.get(key) == inode:
        return
    with _schema_guard:
        inode = _inode_of(target) or inode
        if inode and _schema_ready.get(key) == inode:
            return
        _init_schema_impl(path)
        _schema_ready[key] = _inode_of(target) or inode

def _migrate_financing_categories(conn: sqlite3.Connection) -> int:
    """融资回报旧分类归一：`回购`、`回购用途` → `回购及用途`（同步重写 biz_key，幂等）。"""
    rows = conn.execute(
        "SELECT COUNT(*) FROM financing_return_observation "
        "WHERE indicator_category IN ('回购', '回购用途')"
    ).fetchone()
    count = int(rows[0]) if rows else 0
    if not count:
        return 0
    conn.execute(
        "UPDATE financing_return_observation "
        "SET biz_key = year_label || '|回购及用途|' || indicator_name, "
        "indicator_category = '回购及用途' "
        "WHERE indicator_category IN ('回购', '回购用途')"
    )
    logger.info("融资回报指标分类归一：%d 行 回购/回购用途 → 回购及用途", count)
    return count


def _migrate_risk_premium_series(conn: sqlite3.Connection) -> int:
    """权益溢价原始表多序列化迁移（幂等，无 DDL 重建）：

    - 补 `series_code` / `series_name` 列；
    - 旧行（`RP_YYYYMMDD`）回填为 `hs300_fed` 并重写 biz_key 为 `EP_hs300_fed_YYYYMMDD`；
    - 补 `(series_code, trade_date)` 唯一索引。
    """
    _ensure_column(conn, "trade_risk_premium_raw", "series_code", "TEXT")
    _ensure_column(conn, "trade_risk_premium_raw", "series_name", "TEXT")
    default_name = "沪深300风险溢价率(FED差值)"
    rows = conn.execute(
        "SELECT biz_key, trade_date, series_code, series_name FROM trade_risk_premium_raw "
        "WHERE series_code IS NULL OR series_code='' OR series_code='hs300_fed' "
        "OR biz_key LIKE 'RP_%'"
    ).fetchall()
    changed = 0
    for row in rows:
        day = str(row["trade_date"] or "")[:10]
        if not day:
            continue
        code = str(row["series_code"] or "hs300_fed")
        name = str(row["series_name"] or (default_name if code == "hs300_fed" else code))
        new_key = f"EP_{code}_{day.replace('-', '')}"
        if row["biz_key"] == new_key and row["series_code"] == code and row["series_name"] == name:
            continue
        conn.execute(
            "UPDATE trade_risk_premium_raw SET biz_key=?, series_code=?, series_name=? "
            "WHERE biz_key=?", (new_key, code, name, row["biz_key"]),
        )
        changed += 1
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_trisk_series_date "
        "ON trade_risk_premium_raw(series_code, trade_date)"
    )
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_trisk_series_date "
        "ON trade_risk_premium_raw(series_code, trade_date)"
    )
    if changed:
        logger.info("权益溢价原始表多序列迁移：%d 行回填/重写业务键", changed)
    return changed


def _init_schema_impl(path: str | Path) -> None:
    with connect(path) as conn:
        # 2026-12-19：股指期货表只保留新口径标准 18 列；若历史旧 TinySoft 表存在，
        # 重建为 18 列（删除旧 TinySoft 列、保留旧行/标准列值、不清理 new_row_log）。
        _migrate_index_futures_table(conn)
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS macro_observation (
                biz_key TEXT PRIMARY KEY,
                code TEXT NOT NULL,
                name TEXT NOT NULL,
                date TEXT NOT NULL,
                value REAL,
                unit TEXT,
                yoy_pct REAL,
                mom_pct REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_macro_code_date
                ON macro_observation(code, date DESC);
            -- 日期优先：时间窗筛选/计数、月度分组、去重日期都只带日期条件
            CREATE INDEX IF NOT EXISTS idx_macro_date_code
                ON macro_observation(date, code);
            -- 派生指标增量重算按 run_id 反查本次写入范围
            CREATE INDEX IF NOT EXISTS idx_macro_run
                ON macro_observation(run_id) WHERE run_id IS NOT NULL;

            CREATE TABLE IF NOT EXISTS etf_observation (
                biz_key TEXT PRIMARY KEY,
                code TEXT NOT NULL,
                name TEXT,
                market TEXT,
                trade_date TEXT NOT NULL,
                shares REAL,
                nav REAL,
                market_cap REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_etf_code_date
                ON etf_observation(code, trade_date DESC);
            -- 日期优先：列表默认按时间窗过滤，idx_etf_code_date 无法用上 trade_date 条件
            CREATE INDEX IF NOT EXISTS idx_etf_date_code
                ON etf_observation(trade_date, code);

            CREATE TABLE IF NOT EXISTS index_observation (
                biz_key TEXT PRIMARY KEY,
                code TEXT NOT NULL,
                name TEXT,
                trade_date TEXT NOT NULL,
                open REAL,
                high REAL,
                low REAL,
                close REAL,
                volume REAL,
                pct_change REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_index_code_date
                ON index_observation(code, trade_date DESC);
            -- 日期优先：看板叠加指数与列表时间窗查询按 trade_date 过滤
            CREATE INDEX IF NOT EXISTS idx_index_date_code
                ON index_observation(trade_date, code);

            -- 融资回报（人工导入模板 `00_数据导入模板` 长表明细）：一行 = 年份 × 指标分类 × 指标名称。
            -- 合计行不入库；增量导入按 biz_key 覆盖同键行、保留文件里没有的旧行。
            CREATE TABLE IF NOT EXISTS financing_return_observation (
                biz_key TEXT PRIMARY KEY,
                year_label TEXT NOT NULL,
                year INTEGER NOT NULL,
                is_preliminary INTEGER NOT NULL DEFAULT 0,
                indicator_category TEXT NOT NULL,
                indicator_name TEXT NOT NULL,
                value REAL,
                unit TEXT,
                caliber_note TEXT,
                sort_order INTEGER NOT NULL DEFAULT 0,
                source_file TEXT,
                run_id TEXT,
                updated_at TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS uq_financing_natural
                ON financing_return_observation(year_label, indicator_category, indicator_name);
            CREATE INDEX IF NOT EXISTS idx_financing_year_cat
                ON financing_return_observation(year, indicator_category);
            CREATE INDEX IF NOT EXISTS idx_financing_name
                ON financing_return_observation(indicator_name);

            CREATE TABLE IF NOT EXISTS interface_run (
                biz_key TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                run_type TEXT,
                run_date TEXT,
                run_time TEXT,
                category TEXT,
                interface_key TEXT,
                interface_name TEXT,
                params TEXT,
                status TEXT,
                attempts INTEGER,
                rows INTEGER,
                error TEXT,
                duration_sec REAL
            );
            -- 按日筛选后按 run_time 倒序；已覆盖原 idx_run_date(run_date)，不再单独建单列索引
            CREATE INDEX IF NOT EXISTS idx_run_date_time
                ON interface_run(run_date DESC, run_time DESC);
            CREATE INDEX IF NOT EXISTS idx_run_interface ON interface_run(interface_key, run_time);
            CREATE INDEX IF NOT EXISTS idx_run_status ON interface_run(status);

            CREATE TABLE IF NOT EXISTS etf_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS index_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS scheduler_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            -- 可管理的定时任务清单：每条记录是一个独立的定时触发项。
            -- 与主调度（scheduler_config 的单一编排）并存：主调度跑整条流水线，
            -- 这里的每个任务按时单独触发一个任务中心任务（如仅两融采集）。
            CREATE TABLE IF NOT EXISTS scheduled_task (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                kind TEXT NOT NULL,
                params TEXT NOT NULL DEFAULT '{}',
                enabled INTEGER NOT NULL DEFAULT 1,
                time TEXT NOT NULL,
                catch_up_minutes INTEGER NOT NULL DEFAULT 30,
                repeat_minutes INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS export_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                export_ts TEXT NOT NULL,
                scope TEXT NOT NULL,
                file_path TEXT NOT NULL,
                row_counts TEXT
            );

            CREATE TABLE IF NOT EXISTS collection_stat (
                biz_key TEXT PRIMARY KEY,
                run_id TEXT NOT NULL,
                run_type TEXT,
                run_date TEXT,
                category TEXT NOT NULL,
                code TEXT NOT NULL,
                name TEXT,
                rows INTEGER NOT NULL DEFAULT 0,
                collected_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_cstat_run ON collection_stat(run_id, category);
            CREATE INDEX IF NOT EXISTS idx_cstat_date ON collection_stat(run_date DESC);

            CREATE TABLE IF NOT EXISTS derived_indicator (
                biz_key TEXT PRIMARY KEY,
                code TEXT NOT NULL,
                name TEXT NOT NULL,
                date TEXT NOT NULL,
                value REAL,
                unit TEXT,
                formula TEXT,
                grp TEXT,
                source TEXT,
                computed_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_derived_date ON derived_indicator(date DESC, code);
            CREATE INDEX IF NOT EXISTS idx_derived_code ON derived_indicator(code, date DESC);
            -- 按月取数后按分组排序，避免临时 B 树
            CREATE INDEX IF NOT EXISTS idx_derived_date_grp
                ON derived_indicator(date, grp, code);

            CREATE TABLE IF NOT EXISTS trade_exchange_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                sse_amount REAL,
                sse_volume REAL,
                sse_float_mv REAL,
                sse_total_mv REAL,
                szse_amount REAL,
                szse_float_mv REAL,
                szse_total_mv REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tex_date ON trade_exchange_raw(trade_date DESC);

            -- A股总市值（沪深）日频原始表：按交易日采集（沪市亿元原值 + 深市元原值；a_share_mc 合计亿元）
            CREATE TABLE IF NOT EXISTS trade_a_share_mc_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                sse_total_mv REAL,
                szse_total_mv REAL,
                a_share_mc REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tamc_date ON trade_a_share_mc_raw(trade_date DESC);

            -- 指数 ROE_TTM（日频）：韭圈儿 index-valuation metric=roe，按交易日落库
            CREATE TABLE IF NOT EXISTS trade_index_roe_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                index_code TEXT NOT NULL,
                index_name TEXT,
                roe_ttm REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tiroe_date ON trade_index_roe_raw(trade_date DESC);

            -- 20/60/120日新高/新低家数（日频）：乐咕乐股 stock_a_high_low_statistics
            CREATE TABLE IF NOT EXISTS trade_high_low_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                new_high_cnt INTEGER,
                new_low_cnt INTEGER,
                new_high60_cnt INTEGER,
                new_low60_cnt INTEGER,
                new_high120_cnt INTEGER,
                new_low120_cnt INTEGER,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_thl_date ON trade_high_low_raw(trade_date DESC);

            -- 5/20/60日均线上方占比（日频，全部A股）：乐咕乐股 get-ma-statistics
            CREATE TABLE IF NOT EXISTS trade_ma_stats_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                ma5_above_pct REAL,
                ma20_above_pct REAL,
                ma60_above_pct REAL,
                ma5_above_cnt INTEGER,
                ma20_above_cnt INTEGER,
                ma60_above_cnt INTEGER,
                active_stock_cnt INTEGER,
                constituent_stock_cnt INTEGER,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tma_date ON trade_ma_stats_raw(trade_date DESC);

            -- 沪深300回撤超50%占比（日频，沪深300成分）：乐咕 get-drawdown-breadth + 遮罩日自算
            CREATE TABLE IF NOT EXISTS trade_hs300_dd_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                dd50_ratio REAL,
                dd50_count INTEGER,
                valid_count INTEGER,
                hs300_close REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_thdd_date ON trade_hs300_dd_raw(trade_date DESC);

            -- 恐贪指数（日频，0~100）：韭圈儿 fear-greed history；只采恐贪指数本身
            CREATE TABLE IF NOT EXISTS trade_fear_greed_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                fear_greed REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tfg_date ON trade_fear_greed_raw(trade_date DESC);

            CREATE TABLE IF NOT EXISTS trade_margin_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                financing_balance REAL,
                securities_balance REAL,
                financing_buy REAL,
                securities_sell REAL,
                margin_ratio REAL,
                debt_investors INTEGER,
                collateral_value REAL,
                active_investors INTEGER,
                individual_investors INTEGER,
                institutional_investors INTEGER,
                broker_count INTEGER,
                branch_count INTEGER,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tmargin_date ON trade_margin_raw(trade_date DESC);

            CREATE TABLE IF NOT EXISTS trade_snapshot_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                code TEXT NOT NULL,
                name TEXT,
                pct_change REAL,
                volume REAL,
                amount REAL,
                last_price REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tsnap_code_date ON trade_snapshot_raw(code, trade_date DESC);
            -- 按日取全市场快照后按 code 排序；已覆盖原 idx_tsnap_date(trade_date)，不再单独建单列索引
            CREATE INDEX IF NOT EXISTS idx_tsnap_date_code
                ON trade_snapshot_raw(trade_date, code);

            CREATE TABLE IF NOT EXISTS trade_breadth_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                up_count INTEGER,
                down_count INTEGER,
                flat_count INTEGER,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tbreadth_date ON trade_breadth_raw(trade_date DESC);

            CREATE TABLE IF NOT EXISTS trade_congestion_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                close_price REAL,
                top5_amount_yi REAL,
                total_amount_yi REAL,
                concentration5 REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tcongestion_date ON trade_congestion_raw(trade_date DESC);

            -- 权益溢价与指数估值（35 序列）：权益溢价 11 序列（6 采集 + 5 派生）+ 指数 PE 12 序列（pe_*，metric=pe）
            -- + 指数 PB 12 序列（pb_*，metric=pb）；risk_premium 存倍数、close 存指数收盘。
            -- 一行 = 一个交易日 × 一个序列；数据源已算好指标，采集层原样落库。
            CREATE TABLE IF NOT EXISTS trade_risk_premium_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                series_code TEXT,
                series_name TEXT,
                risk_premium REAL,
                ratio REAL,
                close REAL,
                ma70 REAL,
                avg REAL,
                upper1std REAL,
                lower1std REAL,
                upper2std REAL,
                lower2std REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_trisk_date ON trade_risk_premium_raw(trade_date DESC);

            -- 权益溢价百分位（派生表，数据处理阶段自行计算，不采集源接口百分位）：
            -- 一行 = 交易日 × 序列；6 个窗口（近半年/近1年/近3年/近5年/近10年/全部）百分位 + 样本数。
            CREATE TABLE IF NOT EXISTS trade_risk_premium_percentile (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                series_code TEXT NOT NULL,
                series_name TEXT,
                value REAL,
                pct_6m REAL,
                pct_1y REAL,
                pct_3y REAL,
                pct_5y REAL,
                pct_10y REAL,
                pct_all REAL,
                n_6m INTEGER,
                n_1y INTEGER,
                n_3y INTEGER,
                n_5y INTEGER,
                n_10y INTEGER,
                n_all INTEGER,
                computed_at TEXT,
                run_id TEXT
            );
            CREATE UNIQUE INDEX IF NOT EXISTS uq_tpct_series_date
                ON trade_risk_premium_percentile(series_code, trade_date);
            CREATE INDEX IF NOT EXISTS idx_tpct_date ON trade_risk_premium_percentile(trade_date DESC);

            -- 国债收益率：中/美各 1、2、5、10、30 年期，采集层原样落库，不在本项目二次计算。
            -- 三个数据源按交易日合并为一行，缺的期限列留 NULL（不做跨日插值/回填）。
            CREATE TABLE IF NOT EXISTS trade_bond_yield_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                cn_1y REAL,
                cn_2y REAL,
                cn_5y REAL,
                cn_10y REAL,
                cn_30y REAL,
                us_1y REAL,
                us_2y REAL,
                us_5y REAL,
                us_10y REAL,
                us_30y REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tbond_date ON trade_bond_yield_raw(trade_date DESC);

            -- 股指期货持仓与基差（中金所官方数据，akshare 封装，IF/IH/IC/IM）：
            -- 一行一个「品种 × 交易日」，biz_key = {品种}_{YYYYMMDD}；取主力合约
            -- （东财主力连续规则：收盘后按成交量/持仓量判定，次日切换；中金所品种
            -- 以成交量最大为准）前20名会员合计持仓（rank=999）+ 官方结算价 +
            -- 基准指数收盘/涨跌。
            CREATE TABLE IF NOT EXISTS trade_index_futures_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                variety TEXT NOT NULL,
                variety_name TEXT,
                spot_code TEXT,
                contract TEXT,
                long_oi INTEGER,
                long_oi_chg INTEGER,
                short_oi INTEGER,
                short_oi_chg INTEGER,
                net_position INTEGER,
                futures_settle REAL,
                spot_close REAL,
                spot_change REAL,
                basis REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tif_date ON trade_index_futures_raw(trade_date DESC, variety);

            -- 股指期货全合约每日汇总：一行一个「合约 × 交易日」，biz_key = {合约}_{YYYYMMDD}。
            -- 供看板「当前主力单合约」完整历史使用（单一合约无换月跳变）；不挂 new_row_log 触发器，
            -- 不计入当日净新增。列口径与主力表标准 18 列一致。
            CREATE TABLE IF NOT EXISTS trade_index_futures_contract_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                variety TEXT NOT NULL,
                variety_name TEXT,
                spot_code TEXT,
                contract TEXT,
                long_oi INTEGER,
                long_oi_chg INTEGER,
                short_oi INTEGER,
                short_oi_chg INTEGER,
                net_position INTEGER,
                futures_settle REAL,
                spot_close REAL,
                spot_change REAL,
                basis REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tifc_contract_date
                ON trade_index_futures_contract_raw(contract, trade_date DESC);
            CREATE INDEX IF NOT EXISTS idx_tifc_date
                ON trade_index_futures_contract_raw(trade_date DESC, variety);

            CREATE TABLE IF NOT EXISTS trade_observation (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                total_amount REAL,
                concentration5 REAL,
                risk_premium REAL,
                margin_ratio REAL,
                margin_financing_ratio REAL,
                margin_balance REAL,
                financing_balance REAL,
                securities_balance REAL,
                financing_to_float_mv REAL,
                financing_buy_pct REAL,
                turnover_rate REAL,
                debt_investors REAL,
                active_investors REAL,
                cn_1y REAL, cn_2y REAL, cn_5y REAL, cn_10y REAL, cn_30y REAL,
                us_1y REAL, us_2y REAL, us_5y REAL, us_10y REAL, us_30y REAL,
                up_count INTEGER,
                down_count INTEGER,
                flat_count INTEGER,
                source_set TEXT,
                computed_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tobs_date ON trade_observation(trade_date DESC);

            -- 真实新增入库行流水：仅 AFTER INSERT 触发，幂等 upsert 的 UPDATE 分支不计入。
            -- 用于「当日净新增」统计，区别于 collection_stat 的接口返回行数累计。
            CREATE TABLE IF NOT EXISTS new_row_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                run_id TEXT,
                run_date TEXT,
                category TEXT NOT NULL,
                code TEXT NOT NULL,
                collected_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_newlog_date ON new_row_log(run_date, category);
            CREATE TRIGGER IF NOT EXISTS trg_macro_new_row AFTER INSERT ON macro_observation BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '宏观', NEW.code, NEW.collected_at);
            END;
            CREATE TRIGGER IF NOT EXISTS trg_etf_new_row AFTER INSERT ON etf_observation BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), 'ETF', NEW.code, NEW.collected_at);
            END;
            CREATE TRIGGER IF NOT EXISTS trg_index_new_row AFTER INSERT ON index_observation BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '指数', NEW.code, NEW.collected_at);
            END;
            CREATE TRIGGER IF NOT EXISTS trg_tex_new_row AFTER INSERT ON trade_exchange_raw BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'exchange', NEW.collected_at);
            END;
            CREATE TRIGGER IF NOT EXISTS trg_tmargin_new_row AFTER INSERT ON trade_margin_raw BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'margin', NEW.collected_at);
            END;
            CREATE TRIGGER IF NOT EXISTS trg_tsnap_new_row AFTER INSERT ON trade_snapshot_raw BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'snapshot', NEW.collected_at);
            END;
            CREATE TRIGGER IF NOT EXISTS trg_tbreadth_new_row AFTER INSERT ON trade_breadth_raw BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'breadth', NEW.collected_at);
            END;
            CREATE TRIGGER IF NOT EXISTS trg_tcongestion_new_row AFTER INSERT ON trade_congestion_raw BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'congestion', NEW.collected_at);
            END;
            CREATE TRIGGER IF NOT EXISTS trg_trisk_new_row AFTER INSERT ON trade_risk_premium_raw BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'risk_premium', NEW.collected_at);
            END;
            CREATE TRIGGER IF NOT EXISTS trg_tif_new_row AFTER INSERT ON trade_index_futures_raw BEGIN
                INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'index_futures', NEW.collected_at);
            END;

            -- ===== DWS 汇总层 =====
            -- ETF 日频宽表：把「较上一交易日的份额/规模变化、变化率、申赎净流入」在 ETL 阶段算好，
            -- 看板与列表只按窗口取数，不再把 6 万行全表读进 pandas 逐代码 shift。
            -- 口径与 processors/etf_change.py 完全一致，由 processors/dw.py 用 SQL 窗口函数生成。
            CREATE TABLE IF NOT EXISTS dws_etf_code_daily (
                code TEXT NOT NULL,
                trade_date TEXT NOT NULL,
                name TEXT,
                market TEXT,
                shares REAL,
                nav REAL,
                market_cap REAL,
                prev_shares REAL,
                prev_nav REAL,
                prev_market_cap REAL,
                shares_chg REAL,          -- 份额变化(亿份)
                shares_chg_pct REAL,      -- 份额变化率(%)
                market_cap_chg REAL,      -- 规模变化(亿元)
                market_cap_chg_pct REAL,  -- 规模变化率(%)
                net_inflow REAL,          -- 净流入(亿元)，份额折算日为空
                source TEXT,
                collected_at TEXT,
                PRIMARY KEY (code, trade_date)
            );
            CREATE INDEX IF NOT EXISTS idx_dws_etf_date ON dws_etf_code_daily(trade_date);
            CREATE INDEX IF NOT EXISTS idx_dws_etf_date_code ON dws_etf_code_daily(trade_date, code);

            -- ETF 时间维度汇总表：日/周/月三种粒度。
            -- 「日」直接复用 dws_etf_code_daily（已是逐交易日宽表，不再冗余复制）；
            -- 本表只存周、月两种聚合粒度，period_type ∈ {'week','month'}。
            -- period_start：周取所在周的周一，月取月初（YYYY-MM-DD），便于与日表用同一套日期窗口过滤。
            -- 变化类字段为该周期内各交易日环比之和（可直接 telescoping 成期末−期初存量）；
            -- 份额折算日净流入为空，SUM 自动跳过，不把它算成真实申赎。
            -- 存量类字段（shares/nav/market_cap）取该周期最后一个交易日。
            CREATE TABLE IF NOT EXISTS dws_etf_period (
                code TEXT NOT NULL,
                period_type TEXT NOT NULL,
                period_start TEXT NOT NULL,
                name TEXT,
                market TEXT,
                shares REAL,
                nav REAL,
                market_cap REAL,
                shares_chg REAL,
                shares_chg_pct REAL,
                market_cap_chg REAL,
                market_cap_chg_pct REAL,
                net_inflow REAL,
                trading_days INTEGER,
                PRIMARY KEY (code, period_type, period_start)
            );
            CREATE INDEX IF NOT EXISTS idx_dws_etf_period ON dws_etf_period(period_type, period_start);

            -- ===== ADS 应用层 =====
            -- 看板结果快照：按「参数签名 + 数据版本」缓存整份图表 payload。
            -- 数据变更后 data_version 自增，旧快照自然失效；重启进程也不丢。
            CREATE TABLE IF NOT EXISTS ads_dashboard_snapshot (
                cache_key TEXT PRIMARY KEY,
                data_version INTEGER NOT NULL,
                payload TEXT NOT NULL,
                payload_bytes INTEGER,
                build_ms INTEGER,
                built_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_ads_built ON ads_dashboard_snapshot(built_at DESC);

            -- 看板接口耗时统计：每次 /api/dashboard* 读请求一条，与采集监控(interface_run)分开。
            -- 采集监控按 run_id 批次组织，看板是高频只读请求，混入会污染运行总览/失败明细。
            -- cache_status: memory(进程内存命中) / ads(快照命中) / miss(实算) / error。
            CREATE TABLE IF NOT EXISTS api_timing (
                biz_key TEXT PRIMARY KEY,
                req_time TEXT NOT NULL,        -- YYYY-MM-DD HH:MM:SS
                req_date TEXT NOT NULL,        -- YYYY-MM-DD，便于按日筛选
                path TEXT NOT NULL,            -- /api/dashboard 或 /api/dashboard/etf-daily
                method TEXT NOT NULL DEFAULT 'GET',
                status_code INTEGER NOT NULL,
                duration_ms INTEGER NOT NULL,  -- 端到端耗时（含缓存判定）
                cache_status TEXT NOT NULL,    -- memory / ads / miss / error
                build_ms INTEGER,              -- 实算时的 payload 构建耗时
                resp_bytes INTEGER,            -- 响应体字节数
                params TEXT                    -- 查询参数 JSON（截断）
            );
            CREATE INDEX IF NOT EXISTS idx_api_timing_time ON api_timing(req_time DESC);
            CREATE INDEX IF NOT EXISTS idx_api_timing_date ON api_timing(req_date);
            CREATE INDEX IF NOT EXISTS idx_api_timing_cache ON api_timing(cache_status);

            -- ===== 任务中心 =====
            -- 每次「采集任务 / 数据处理任务」执行留痕。原先任务只活在内存 dict 里，
            -- 进程重启即丢失、也无法复盘；落库后可按状态/类别查询、失败可重试。
            CREATE TABLE IF NOT EXISTS task_run (
                id TEXT PRIMARY KEY,
                kind TEXT NOT NULL,          -- collect_full / collect_partial / import_etf / derived_recompute ...
                category TEXT NOT NULL,      -- collect（采集任务） / process（数据处理任务）
                name TEXT,
                trigger_type TEXT,           -- manual / schedule / retry / api
                params TEXT,                 -- JSON
                status TEXT NOT NULL,        -- queued / running / success / failed / cancelled
                queued_at TEXT,
                start_at TEXT,
                end_at TEXT,
                duration_ms INTEGER,
                result TEXT,
                error TEXT,
                logs TEXT,                   -- JSON 数组（最近 N 条）
                steps TEXT                   -- 编排任务的分步执行状态 JSON 数组
            );
            CREATE INDEX IF NOT EXISTS idx_task_queued ON task_run(queued_at DESC);
            CREATE INDEX IF NOT EXISTS idx_task_status ON task_run(status, queued_at DESC);
            CREATE INDEX IF NOT EXISTS idx_task_category ON task_run(category, queued_at DESC);

            -- ===== 权限管理 =====
            -- 用户账号与登录会话都落在同一 SQLite（配置的真相源），不另起文件。
            -- 密码只存 PBKDF2-SHA256 派生值，绝不存明文；会话令牌 24 小时过期。
            CREATE TABLE IF NOT EXISTS app_user (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                display_name TEXT NOT NULL,
                password_hash TEXT NOT NULL,
                role TEXT NOT NULL,      -- admin / normal / ops（preview 免登录，不建账号）
                disabled INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS app_session (
                token TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                expires_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_app_session_user ON app_session(user_id);
            """
        )
        # 2026-12-20：模板指标分类统一，旧库 `回购`/`回购用途` 行归一为 `回购及用途`（含 biz_key）
        _migrate_financing_categories(conn)
        # 2026-12-21：权益溢价单序列 → 多序列长表，旧行回填 hs300_fed 并重写 biz_key
        _migrate_risk_premium_series(conn)
        # 旧库在线升级：只补列，不重建/不清理任何采集原数据。
        _ensure_column(conn, "trade_observation", "risk_premium", "REAL")
        _ensure_column(conn, "trade_observation", "active_investors", "REAL")
        _ensure_column(conn, "trade_observation", "turnover_rate", "REAL")
        for _col in ("cn_1y", "cn_2y", "cn_5y", "cn_10y", "cn_30y",
                     "us_1y", "us_2y", "us_5y", "us_10y", "us_30y"):
            _ensure_column(conn, "trade_observation", _col, "REAL")
        # 2026-12-26：国债收益率新增 2 年期（中美各 1 列）
        for _col in ("cn_2y", "us_2y"):
            _ensure_column(conn, "trade_bond_yield_raw", _col, "REAL")
        # 2026-12-27：20日新高/新低扩展为 20/60/120 日；旧库只补列，数值由后续采集回填
        for _col in ("new_high60_cnt", "new_low60_cnt", "new_high120_cnt", "new_low120_cnt"):
            _ensure_column(conn, "trade_high_low_raw", _col, "INTEGER")
        # 2026-12-28：均线统计自算补充 5/20/60 日均线上方家数、当日参与统计股票数与自算有效成分股总数
        # （乐咕行留空）。早期表中三列为 ma5/20/60_stock_cnt（窗口统计股票数），统一改名为
        # ma5/20/60_above_cnt（高于均线家数）：旧列存在时重命名保留列位，再按新语义回填。
        _ma_cols = {str(r["name"]) for r in conn.execute("PRAGMA table_info(trade_ma_stats_raw)")}
        for _old, _new in (("ma5_stock_cnt", "ma5_above_cnt"),
                           ("ma20_stock_cnt", "ma20_above_cnt"),
                           ("ma60_stock_cnt", "ma60_above_cnt")):
            if _old in _ma_cols and _new not in _ma_cols:
                conn.execute(f"ALTER TABLE trade_ma_stats_raw RENAME COLUMN {_old} TO {_new}")
            _ensure_column(conn, "trade_ma_stats_raw", _new, "INTEGER")
            if _old in _ma_cols and _new in _ma_cols:
                conn.execute(f"ALTER TABLE trade_ma_stats_raw DROP COLUMN {_old}")
        for _col in ("active_stock_cnt", "constituent_stock_cnt"):
            _ensure_column(conn, "trade_ma_stats_raw", _col, "INTEGER")
        for _col in ("risk_premium", "ratio", "close", "ma70", "avg",
                     "upper1std", "lower1std", "upper2std", "lower2std"):
            _ensure_column(conn, "trade_risk_premium_raw", _col, "REAL")
        # 编排任务的分步状态；老库补一列即可，历史任务为空表示「非编排任务」
        _ensure_column(conn, "task_run", "steps", "TEXT")
        conn.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
            (SCHEMA_VERSION,),
        )
        # 数据版本水位：老库首次升级时补一行 0，避免「键不存在」被误判成 DWS 已失效/未失效
        for _key in (DATA_VERSION_KEY, ETF_VERSION_KEY):
            conn.execute(
                "INSERT OR IGNORE INTO meta(key, value) VALUES(?, '0')", (_key,)
            )

_CODE_DATE_TABLES = {
    "etf": ("etf_observation", "code", "trade_date"),
    "index": ("index_observation", "code", "trade_date"),
}

def code_date_stats(path: str | Path, kind: str) -> dict[str, dict]:
    """按代码聚合「行数 / 最早 / 最晚日期」，供下拉列表展示数据覆盖范围。

    用一条 SQL 扫完索引，避免为了几个统计值把 6 万行整表读进 pandas
    （实测 0.85s → 0.02s）。
    """
    if kind not in _CODE_DATE_TABLES:
        raise ValueError(f"不支持的统计类型：{kind}")
    table, code_col, date_col = _CODE_DATE_TABLES[kind]
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            f"SELECT {code_col} AS code, COUNT(*) AS n, "
            f"MIN({date_col}) AS mn, MAX({date_col}) AS mx "
            f"FROM {table} GROUP BY {code_col}"
        ).fetchall()
    return {
        str(r["code"]).zfill(6): {"count": int(r["n"]), "min": r["mn"], "max": r["mx"]}
        for r in rows
    }

def set_meta(path: str | Path, key: str, value: str) -> None:
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )

def get_meta(path: str | Path, key: str, default: str = "") -> str:
    with connect(path) as conn:
        row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


# ---------- 数据版本水位（ETL / ADS 失效依据） ----------
# 不用文件 mtime 或 WAL 大小做版本：WAL 在 checkpoint 后会被删除重建，mtime 反复变化，
# 会把「没有新数据」误判成「有新数据」。这里用 meta 表里的单调递增计数器，
# 任何写路径（采集 upsert / 清理 / 派生重算 / 导入）成功后 +1，作为全库唯一数据版本。

DATA_VERSION_KEY = "data_version"
# ETF 数据版本：只随 ETF 观测表变化而推进，供 DWS 环比宽表判断是否需要重建。
# 用全局 data_version 会让「只改了交易/派生数据」也触发 DWS 全量重建（约 0.8s），属无谓开销。

ETF_VERSION_KEY = "etf_data_version"

def _bump_key(conn: sqlite3.Connection, key: str) -> int:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES(?, '0') ON CONFLICT(key) DO NOTHING",
        (key,),
    )
    conn.execute(
        "UPDATE meta SET value = CAST(COALESCE(value,'0') AS INTEGER) + 1 WHERE key=?",
        (key,),
    )
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return int(row["value"]) if row else 0

def bump_data_version(conn: sqlite3.Connection) -> int:
    """在已有连接内把数据版本 +1，返回新版本；调用方负责事务提交。"""
    return _bump_key(conn, DATA_VERSION_KEY)

def touch_data_version(path: str | Path) -> int:
    """独立连接里推进数据版本（写操作完成后调用）。"""
    with connect(path) as conn:
        version = bump_data_version(conn)
    return version

def _bumps_etf_version(fn):
    """ETF 写入装饰器：推进全局数据版本 + ETF 数据版本。"""
    @functools.wraps(fn)
    def wrapper(path, *args, **kwargs):
        result = fn(path, *args, **kwargs)
        try:
            with connect(path) as conn:
                _bump_key(conn, ETF_VERSION_KEY)
        except Exception as exc:  # noqa: BLE001
            logger.debug("ETF 数据版本推进失败（不影响写入）：%s", exc)
        return result
    return wrapper

def etf_data_version(path: str | Path) -> int:
    """ETF 观测数据的版本（DWS 环比宽表的对齐依据）。"""
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute(
            "SELECT value FROM meta WHERE key=?", (ETF_VERSION_KEY,)
        ).fetchone()
    try:
        return int(row["value"]) if row else 0
    except (TypeError, ValueError):
        return 0

def data_version(path: str | Path) -> int:
    """当前数据版本；从未写入过数据时为 0。"""
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute(
            "SELECT value FROM meta WHERE key=?", (DATA_VERSION_KEY,)
        ).fetchone()
    try:
        return int(row["value"]) if row else 0
    except (TypeError, ValueError):
        return 0

def _bumps_version(fn):
    """写库函数装饰器：执行成功后推进数据版本，供 DWS/ADS 判断是否失效。

    版本推进失败不影响主流程（写数据本身已经成功），只记录 debug 日志。
    同时通过 web 层的 ``_note_db_write`` 推进「进程内写库代次」——响应缓存与配置
    缓存都用它换键，从而不必依赖调用方记得显式失效。用延迟导入避免 storage ← web 的环。
    """
    @functools.wraps(fn)
    def wrapper(path, *args, **kwargs):
        result = fn(path, *args, **kwargs)
        try:
            touch_data_version(path)
        except Exception as exc:  # noqa: BLE001 - 版本计数失败不该阻断写入
            logger.debug("数据版本推进失败（不影响写入）：%s", exc)
        _notify_db_write(path)
        return result
    return wrapper


def _notify_db_write(path) -> None:
    """通知 web 层「该库刚被写过」，供响应/配置缓存换键。

    用 ``sys.modules`` 查表而不是 ``import``：写库是采集热路径，每次 import 都要走
    一次查找与锁；CLI 环境下 web 层根本不存在，try-import 还会反复抛异常。
    查表零开销，且不会把「暂时没加载」错误地缓存成永久不可用。
    """
    mod = sys.modules.get("market_data.api.runtime")
    if mod is None:
        return
    hook = getattr(mod, "_note_db_write", None)
    if hook is None:
        return
    try:
        hook(path)
    except Exception as exc:  # noqa: BLE001 - 缓存换键失败只影响时效性，不影响写入
        logger.debug("通知写库代次失败（不影响写入）：%s", exc)


# ---------- ADS 结果快照 ----------
# 看板不再使用「按参数键落盘快照」：快照改为进程内按 data_version 整本替换
# （见 market_data/dash_snapshot.py），请求零 SQL。ads_dashboard_snapshot 表
# 仅作为历史数据保留在建表语句里，避免旧库升级时被 DROP 破坏，无任何读写路径。

# ---------- 业务主键 ----------

def macro_biz_key(code: str, date: str) -> str:
    return f"{code}_{str(date)[:7].replace('-', '')}"

def derived_date_norm(date: str) -> str:
    """派生日期归一化：日频保留 YYYY-MM-DD，月度保留 YYYY-MM。"""
    s = str(date or "").strip()
    return s[:10] if len(s) >= 10 else s[:7]


def derived_biz_key(code: str, date: str) -> str:
    return f"derived_{code}_{derived_date_norm(date).replace('-', '')}"

def _date_order_sql(order: str) -> str:
    """把外部传入的排序方向映射为安全的 SQL 关键字（默认降序）。"""
    return "ASC" if str(order).lower() == "asc" else "DESC"

def etf_biz_key(code: str, trade_date: str) -> str:
    return f"{str(code).zfill(6)}_{str(trade_date).replace('-', '')}"

def index_biz_key(code: str, trade_date: str) -> str:
    return f"{str(code).zfill(6)}_{str(trade_date).replace('-', '')}"

def trade_raw_biz_key(prefix: str, trade_date: str) -> str:
    """交易原始表主键：EX/MG/BR/CG_{YYYYMMDD}。"""
    return f"{prefix}_{str(trade_date).replace('-', '')}"

def trade_snapshot_biz_key(code: str, trade_date: str) -> str:
    """个股快照原始表主键：{6位代码}_{YYYYMMDD}。"""
    return f"{str(code).zfill(6)}_{str(trade_date).replace('-', '')}"

def trade_biz_key(trade_date: str) -> str:
    """交易计算宽表主键：{YYYYMMDD}（一交易日一行）。"""
    return str(trade_date).replace('-', '')

def run_biz_key(run_id: str, interface_key: str, run_time: str, seq: int) -> str:
    stamp = str(run_time).replace("-", "").replace(":", "").replace(" ", "_")
    return f"{run_id}_{interface_key}_{stamp}_{seq:03d}"

def collection_stat_biz_key(run_id: str, category: str, code: str) -> str:
    return f"{run_id}|{category}|{str(code).zfill(6) if category in ('ETF', '指数') else code}"

def _clean(value):
    if value is None:
        return None
    if isinstance(value, float) and pd.isna(value):
        return None
    if pd.isna(value):
        return None
    return value


# ---------- 写入 ----------
