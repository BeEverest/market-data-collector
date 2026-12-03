"""SQLite 主存储层：业务数据、接口监控、ETF 配置与元数据。

设计约定：
- 宏观业务主键：{指标代码}_{YYYYMM}，例如 M2_202610
- ETF 业务主键：{6位基金代码}_{YYYYMMDD}，例如 510050_20261020
- 监控业务主键：{run_id}_{接口键}_{运行时间}_{序号}
- 正常写入使用 ON CONFLICT(biz_key) DO UPDATE，保证重跑/精确采集不产生重复行；
  深交所失败兜底行例外，仅对已存在业务键 DO NOTHING，禁止覆盖或凭空新增采集原数据。
"""
from __future__ import annotations

import json
import logging
import sqlite3
import functools
import threading
from datetime import datetime
from pathlib import Path
from uuid import uuid4

import pandas as pd

logger = logging.getLogger(__name__)

SCHEMA_VERSION = "1"
DEFAULT_DB_PATH = "output/market_data.db"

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


def _init_schema_impl(path: str | Path) -> None:
    with connect(path) as conn:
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

            -- 沪深300风险溢价率：韭圈儿/投研工作台 FED 差值口径，数据源已计算好指标。
            -- 采集层原样落库，不在本项目二次计算。
            CREATE TABLE IF NOT EXISTS trade_risk_premium_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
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

            -- 国债收益率：中/美各 1、5、10、30 年期，采集层原样落库，不在本项目二次计算。
            -- 三个数据源按交易日合并为一行，缺的期限列留 NULL（不做跨日插值/回填）。
            CREATE TABLE IF NOT EXISTS trade_bond_yield_raw (
                biz_key TEXT PRIMARY KEY,
                trade_date TEXT NOT NULL,
                cn_1y REAL,
                cn_5y REAL,
                cn_10y REAL,
                cn_30y REAL,
                us_1y REAL,
                us_5y REAL,
                us_10y REAL,
                us_30y REAL,
                source TEXT,
                collected_at TEXT,
                run_id TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_tbond_date ON trade_bond_yield_raw(trade_date DESC);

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
                debt_investors REAL,
                active_investors REAL,
                cn_1y REAL, cn_5y REAL, cn_10y REAL, cn_30y REAL,
                us_1y REAL, us_5y REAL, us_10y REAL, us_30y REAL,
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
        # 旧库在线升级：只补列，不重建/不清理任何采集原数据。
        _ensure_column(conn, "trade_observation", "risk_premium", "REAL")
        _ensure_column(conn, "trade_observation", "active_investors", "REAL")
        for _col in ("cn_1y", "cn_5y", "cn_10y", "cn_30y",
                     "us_1y", "us_5y", "us_10y", "us_30y"):
            _ensure_column(conn, "trade_observation", _col, "REAL")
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
    """
    @functools.wraps(fn)
    def wrapper(path, *args, **kwargs):
        result = fn(path, *args, **kwargs)
        try:
            touch_data_version(path)
        except Exception as exc:  # noqa: BLE001 - 版本计数失败不该阻断写入
            logger.debug("数据版本推进失败（不影响写入）：%s", exc)
        return result
    return wrapper


# ---------- ADS 结果快照 ----------
ADS_SNAPSHOT_MAX = 12


def read_dashboard_snapshot(path: str | Path, cache_key: str,
                            version: int) -> dict | None:
    """取与当前数据版本匹配的看板快照；版本不一致视为未命中。"""
    with connect(path) as conn:
        row = conn.execute(
            "SELECT payload, data_version, built_at FROM ads_dashboard_snapshot "
            "WHERE cache_key=?",
            (cache_key,),
        ).fetchone()
    if not row or int(row["data_version"]) != int(version):
        return None
    try:
        return json.loads(row["payload"])
    except (TypeError, ValueError):
        return None


def write_dashboard_snapshot(path: str | Path, cache_key: str, version: int,
                             payload: dict, build_ms: int | None = None) -> None:
    """写入看板快照，并按 built_at 保留最近 N 份，避免无限膨胀。"""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO ads_dashboard_snapshot"
            "(cache_key, data_version, payload, payload_bytes, build_ms, built_at) "
            "VALUES(?,?,?,?,?,?) "
            "ON CONFLICT(cache_key) DO UPDATE SET "
            "data_version=excluded.data_version, payload=excluded.payload, "
            "payload_bytes=excluded.payload_bytes, build_ms=excluded.build_ms, "
            "built_at=excluded.built_at",
            (cache_key, int(version), body, len(body.encode("utf-8")),
             int(build_ms or 0), datetime.now().strftime("%Y-%m-%d %H:%M:%S")),
        )
        # 旧数据版本的快照永远不可能再命中，直接清掉，避免占空间
        conn.execute(
            "DELETE FROM ads_dashboard_snapshot WHERE data_version <> ?",
            (int(version),),
        )
        conn.execute(
            "DELETE FROM ads_dashboard_snapshot WHERE cache_key NOT IN ("
            "  SELECT cache_key FROM ads_dashboard_snapshot "
            "  ORDER BY built_at DESC, rowid DESC LIMIT ?)",
            (ADS_SNAPSHOT_MAX,),
        )


def clear_dashboard_snapshots(path: str | Path) -> int:
    """清空看板快照（口径变更或排障时使用）。"""
    with connect(path) as conn:
        cur = conn.execute("DELETE FROM ads_dashboard_snapshot")
        return int(cur.rowcount or 0)


# ---------- 业务主键 ----------
def macro_biz_key(code: str, date: str) -> str:
    return f"{code}_{str(date)[:7].replace('-', '')}"


def derived_biz_key(code: str, date: str) -> str:
    return f"derived_{code}_{str(date)[:7].replace('-', '')}"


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
        date = str(r.get("date", ""))[:7]
        if not code or not date:
            continue
        records.append((
            derived_biz_key(code, date), code, str(r.get("name", "") or ""), date,
            _clean(r.get("value")), str(r.get("unit", "") or ""),
            str(r.get("formula", "") or ""), str(r.get("grp", "") or ""),
            str(r.get("source", "") or ""), str(r.get("computed_at", "") or ""),
        ))
    with connect(path) as conn:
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
    where = " WHERE date=?" if month else ""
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
            "SELECT DISTINCT date FROM derived_indicator ORDER BY date DESC"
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


def read_trade_raw(path: str | Path, table: str, start: str | None = None,
                   end: str | None = None) -> pd.DataFrame:
    """读取交易原始表（含 risk_premium / bond_yield），可按日期范围过滤。"""
    init_schema(path)
    allowed = {"exchange": "trade_exchange_raw", "margin": "trade_margin_raw",
               "snapshot": "trade_snapshot_raw", "breadth": "trade_breadth_raw",
               "congestion": "trade_congestion_raw", "risk_premium": "trade_risk_premium_raw",
               "bond_yield": "trade_bond_yield_raw"}
    if table not in allowed:
        return pd.DataFrame()
    sql = f"SELECT * FROM {allowed[table]}"
    args: list = []
    where = []
    if start:
        where.append("trade_date>=?"); args.append(str(start)[:10])
    if end:
        where.append("trade_date<=?"); args.append(str(end)[:10])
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
               "bond_yield": "trade_bond_yield_raw"}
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
        where.append("trade_date>=?"); args.append(str(start)[:10])
    if end:
        where.append("trade_date<=?"); args.append(str(end)[:10])
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY trade_date"
    with connect(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return pd.DataFrame([dict(r) for r in rows])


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
        rows.append((
            biz_key, req_time,
            str(rec.get("req_date") or req_time[:10]),
            str(rec.get("path", "")), str(rec.get("method", "GET")),
            int(rec.get("status_code", 200)), int(rec.get("duration_ms", 0)),
            str(rec.get("cache_status", "miss")),
            None if rec.get("build_ms") is None else int(rec.get("build_ms")),
            None if rec.get("resp_bytes") is None else int(rec.get("resp_bytes")),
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

    by_path = []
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
    for date, g in df.groupby("req_date", sort=True):
        gd = g["duration_ms"].astype(float)
        daily.append({
            "date": str(date), "calls": int(len(g)),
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
def read_macro(path: str | Path, code: str | None = None,
               start: str | None = None, end: str | None = None,
               limit: int | None = None, offset: int = 0,
               date_order: str = "desc") -> tuple[int, pd.DataFrame]:
    init_schema(path)
    clauses, args = [], []
    if code:
        clauses.append("code=?")
        args.append(str(code).strip())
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


def read_etf(path: str | Path, code: str | None = None,
             start: str | None = None, end: str | None = None,
             limit: int | None = None, offset: int = 0,
             date_order: str = "desc") -> tuple[int, pd.DataFrame]:
    init_schema(path)
    clauses, args = [], []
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

    window_months：仅看最近 N 个月（基于库中最大交易日回推），0/None 表示全部。
    与看板 `_etf_window` 的月份口径一致，用于减少传输与聚合量。
    """
    from processors.etf_change import ETF_CHANGE_COLUMNS, compute_etf_changes

    init_schema(path)
    cols = ETF_COLUMNS + ETF_CHANGE_COLUMNS

    clauses, args = [], []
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
                    cutoff = _month_back(str(last)[:7], -(months - 1))
                    # 与 pandas 侧 `trade_date[:7] >= cutoff` 等价
                    clauses.append("trade_date>=?")
                    args.append(f"{cutoff}-01")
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
            qargs = list(args)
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
        cutoff = _month_back(str(df["交易日期"].max())[:7], -(months - 1))
        df = df[df["交易日期"].astype(str).str[:7] >= cutoff]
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
    from processors.etf_change import ETF_CHANGE_COLUMNS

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

    window_months 基于库中最大「周期起始日」回推，与日表口径一致。
    """
    from processors.etf_change import ETF_CHANGE_COLUMNS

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
            cutoff = _month_back(str(df["交易日期"].max())[:7], -(months - 1))
            df = df[df["交易日期"].astype(str).str[:7] >= cutoff]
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
                cutoff = _month_back(str(last)[:7], -(months - 1))
                clauses.append("period_start>=?")
                args.append(f"{cutoff}-01")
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
        qargs = list(args)
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            qargs += [int(limit), int(offset)]
        df = pd.read_sql_query(sql, conn, params=qargs)
    if "净流入(亿元)" in df.columns and not df.empty:
        df["净流入(亿元)"] = df["净流入(亿元)"].astype("float64").round(4)
    return total, df[cols]


def read_index(path: str | Path, code: str | None = None,
               start: str | None = None, end: str | None = None,
               limit: int | None = None, offset: int = 0,
               date_order: str = "desc", window_months: int | None = None,
               ) -> tuple[int, pd.DataFrame]:
    init_schema(path)
    clauses, args = [], []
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
            clauses.append("trade_date>=?")
            args.append(f"{_month_back(str(last)[:7], -(months - 1))}-01")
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
        for tname, tkey in [("exchange", "trade_exchange_raw"), ("margin", "trade_margin_raw"),
                            ("snapshot", "trade_snapshot_raw"), ("breadth", "trade_breadth_raw"),
                            ("congestion", "trade_congestion_raw"),
                            ("risk_premium", "trade_risk_premium_raw"),
                            ("bond_yield", "trade_bond_yield_raw")]:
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
DEFAULT_ETF_CONFIG = {
    "codes": [], "names": {}, "listing_dates": {}, "start_date": "",
    "end_date": "", "default_trade_days": 1,
}


def get_etf_config(path: str | Path, default: dict | None = None) -> dict:
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute("SELECT value FROM etf_config WHERE key='main'").fetchone()
    if not row:
        return json.loads(json.dumps(default or DEFAULT_ETF_CONFIG))
    try:
        stored = json.loads(row["value"])
    except json.JSONDecodeError:
        stored = {}
    result = json.loads(json.dumps(default or DEFAULT_ETF_CONFIG))
    result.update(stored)
    return result


@_bumps_version
def save_etf_config(path: str | Path, cfg: dict) -> dict:
    init_schema(path)
    value = json.dumps(cfg, ensure_ascii=False)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO etf_config(key, value, updated_at) VALUES('main', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (value, now),
        )
    return cfg


# ---------- 指数配置 ----------
DEFAULT_INDEX_CONFIG = {
    "codes": [], "start_date": "", "end_date": "", "lookback_days": 1,
}


def get_index_config(path: str | Path, default: dict | None = None) -> dict:
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute("SELECT value FROM index_config WHERE key='main'").fetchone()
    if not row:
        return json.loads(json.dumps(default or DEFAULT_INDEX_CONFIG))
    try:
        stored = json.loads(row["value"])
    except json.JSONDecodeError:
        stored = {}
    result = json.loads(json.dumps(default or DEFAULT_INDEX_CONFIG))
    result.update(stored)
    return result


@_bumps_version
def save_index_config(path: str | Path, cfg: dict) -> dict:
    init_schema(path)
    value = json.dumps(cfg, ensure_ascii=False)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO index_config(key, value, updated_at) VALUES('main', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (value, now),
        )
    return cfg


# ---------- 定时调度配置 ----------
# 调度配置的唯一真相源：SQLite scheduler_config；config.json 仅作首次种子/回滚基线。
DEFAULT_SCHEDULER_CONFIG = {
    "enabled": False,
    "time": "08:30",
    "run_type": "full",
    # 编排模板（preset）：
    #   collect_process 采集 + 派生 + 交易 + 数仓（默认）
    #   collect_only    只采集
    #   process_only    只做数据处理三层
    #   custom          使用下面的 flow 自定义步骤与顺序
    "pipeline": "collect_process",
    # 自定义编排步骤（仅 pipeline=custom 时生效），每步：
    #   {"stage": "collect|derived|trade|dw", "on_error": "stop|continue"}
    "flow": [],
    # 漏触发补跑窗口：服务在触发时刻没运行（重启/停机），启动后若距目标时刻
    # 不超过该分钟数则仍补跑一次；超过则放弃本轮，避免下午突然跑一次早盘任务。
    "catch_up_minutes": 30,
    # 触发后冷却分钟数：窗口内距上次触发达到该分钟数可再次触发（一天内可多次）；
    # 0 时退回「每天仅触发一次」语义。
    "repeat_minutes": 30,
    "macro_lookback_months": 2,
}


def get_scheduler_config(path: str | Path, default: dict | None = None) -> dict:
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute("SELECT value FROM scheduler_config WHERE key='main'").fetchone()
    base = json.loads(json.dumps(default or DEFAULT_SCHEDULER_CONFIG))
    if not row:
        return base
    try:
        stored = json.loads(row["value"])
    except json.JSONDecodeError:
        stored = {}
    base.update(stored)
    return base


def save_scheduler_config(path: str | Path, cfg: dict) -> dict:
    init_schema(path)
    value = json.dumps(cfg, ensure_ascii=False)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO scheduler_config(key, value, updated_at) VALUES('main', ?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at",
            (value, now),
        )
    return cfg


# ---------- 可管理的定时任务清单 ----------
# 定时任务的真相源：SQLite scheduled_task，每条记录独立启停/改时刻/改参数。
# 种子任务：两融账户采集。两融是 T-1 且上游发布偏晚（实测 12-02 数据到次日
# 中午才放出），因此独立于主调度的 09:25，排到中午之后；默认采集窗口取 T-2，
# 避开"当天刚过零点就想要 T-1 数据"的空窗期，补跑窗口覆盖到下午。
DEFAULT_SCHEDULED_TASKS: list[dict] = [
    {
        "id": "margin_daily",
        "name": "两融账户采集",
        "kind": "collect_trade",
        "params": {"sources": ["margin"], "window": "t2"},
        # 存量库已写入过旧口径的 {sources:[margin]}，启动时只在这一种值时升级，
        # 用户手动改过的参数（含自定义窗口）不会被覆盖。
        "migrate_from": {"sources": ["margin"]},
        "enabled": 1,
        "time": "12:00",
        "catch_up_minutes": 180,
        "repeat_minutes": 30,
    },
]
_SCHEDULED_FIELDS = ("name", "kind", "params", "enabled", "time",
                     "catch_up_minutes", "repeat_minutes")


def _scheduled_row(row) -> dict:
    task = {
        "id": row["id"], "name": row["name"], "kind": row["kind"],
        "params": json.loads(row["params"] or "{}"),
        "enabled": bool(row["enabled"]), "time": row["time"],
        "catch_up_minutes": int(row["catch_up_minutes"] or 0),
        "repeat_minutes": int(row["repeat_minutes"] or 0),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }
    return task


def seed_scheduled_tasks(path: str | Path, seeds: list[dict] | None = None) -> int:
    """首次初始化种子定时任务；已存在的 id 不覆盖，避免用户改过的配置被重置。"""
    init_schema(path)
    seeds = seeds if seeds is not None else DEFAULT_SCHEDULED_TASKS
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    added = 0
    with connect(path) as conn:
        for item in seeds:
            task_id = str(item.get("id") or "").strip()
            if not task_id:
                continue
            row = conn.execute(
                "SELECT params FROM scheduled_task WHERE id=?", (task_id,)).fetchone()
            if row:
                # 种子口径升级：仅当现存参数与 migrate_from 完全一致时补齐新默认值，
                # 用户改过的配置保持原样。
                old = item.get("migrate_from")
                if old is not None:
                    try:
                        current = json.loads(row["params"] or "{}")
                    except (ValueError, TypeError):
                        current = None
                    if current == old:
                        conn.execute(
                            "UPDATE scheduled_task SET params=?, updated_at=? WHERE id=?",
                            (json.dumps(item.get("params") or {}, ensure_ascii=False), now, task_id),
                        )
                continue
            params = item.get("params") or {}
            conn.execute(
                "INSERT INTO scheduled_task(id, name, kind, params, enabled, time, "
                "catch_up_minutes, repeat_minutes, created_at, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (task_id, str(item.get("name") or task_id),
                 str(item.get("kind") or "collect_trade"),
                 json.dumps(params, ensure_ascii=False),
                 1 if item.get("enabled") else 0,
                 str(item.get("time") or "09:00"),
                 int(item.get("catch_up_minutes") or 0),
                 int(item.get("repeat_minutes") or 0), now, now),
            )
            added += 1
    return added


def list_scheduled_tasks(path: str | Path) -> list[dict]:
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            "SELECT * FROM scheduled_task ORDER BY time, id").fetchall()
    return [_scheduled_row(r) for r in rows]


def get_scheduled_task(path: str | Path, task_id: str) -> dict | None:
    init_schema(path)
    with connect(path) as conn:
        row = conn.execute(
            "SELECT * FROM scheduled_task WHERE id=?", (task_id,)).fetchone()
    return _scheduled_row(row) if row else None


def create_scheduled_task(path: str | Path, data: dict) -> dict:
    init_schema(path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    task_id = str(data.get("id") or uuid4().hex[:12]).strip()
    params = data.get("params") or {}
    with connect(path) as conn:
        if conn.execute("SELECT 1 FROM scheduled_task WHERE id=?", (task_id,)).fetchone():
            raise ValueError(f"任务 ID 已存在：{task_id}")
        conn.execute(
            "INSERT INTO scheduled_task(id, name, kind, params, enabled, time, "
            "catch_up_minutes, repeat_minutes, created_at, updated_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?)",
            (task_id, str(data.get("name") or task_id), str(data.get("kind") or "collect_trade"),
             json.dumps(params, ensure_ascii=False), 1 if data.get("enabled") else 0,
             str(data.get("time") or "09:00"), int(data.get("catch_up_minutes") or 0),
             int(data.get("repeat_minutes") or 0), now, now),
        )
    return get_scheduled_task(path, task_id)


def update_scheduled_task(path: str | Path, task_id: str, patch: dict) -> dict | None:
    init_schema(path)
    current = get_scheduled_task(path, task_id)
    if current is None:
        return None
    merged = dict(current)
    for key in _SCHEDULED_FIELDS:
        if key in patch:
            merged[key] = patch[key]
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with connect(path) as conn:
        conn.execute(
            "UPDATE scheduled_task SET name=?, kind=?, params=?, enabled=?, time=?, "
            "catch_up_minutes=?, repeat_minutes=?, updated_at=? WHERE id=?",
            (str(merged["name"]), str(merged["kind"]),
             json.dumps(merged["params"] or {}, ensure_ascii=False),
             1 if merged["enabled"] else 0, str(merged["time"]),
             int(merged["catch_up_minutes"] or 0), int(merged["repeat_minutes"] or 0),
             now, task_id),
        )
    return get_scheduled_task(path, task_id)


def delete_scheduled_task(path: str | Path, task_id: str) -> bool:
    init_schema(path)
    with connect(path) as conn:
        cur = conn.execute("DELETE FROM scheduled_task WHERE id=?", (task_id,))
    return bool(cur.rowcount)


def log_export(path: str | Path, scope: str, file_path: str, row_counts: dict) -> None:
    init_schema(path)
    with connect(path) as conn:
        conn.execute(
            "INSERT INTO export_log(export_ts, scope, file_path, row_counts) VALUES(?,?,?,?)",
            (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), scope, file_path,
             json.dumps(row_counts, ensure_ascii=False)),
        )


# ---------- 按口径/时间范围清理业务数据 ----------
# 仅覆盖三类观测表，不触碰配置、监控、meta 与导出记录。
CLEAN_TARGETS = {
    "macro": {"table": "macro_observation", "date_col": "date", "date_len": 7, "zfill": 0},
    "etf": {"table": "etf_observation", "date_col": "trade_date", "date_len": 10, "zfill": 6},
    "index": {"table": "index_observation", "date_col": "trade_date", "date_len": 10, "zfill": 6},
}

# 系统硬规则：采集原数据是权威资产，不得进入任何自动/批量清理范围。
# 交易 7 张 *_raw 表尤其不可删除；观测表只能在用户显式确认后按口径清理。
IMMUTABLE_RAW_TABLES = (
    "trade_exchange_raw", "trade_margin_raw", "trade_snapshot_raw",
    "trade_breadth_raw", "trade_congestion_raw", "trade_risk_premium_raw",
    "trade_bond_yield_raw",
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
            c = c.zfill(spec["zfill"])
        clauses.append("code=?")
        args.append(c)
    if start:
        clauses.append(f"{spec['date_col']}>=?")
        args.append(str(start)[:spec["date_len"]])
    if end:
        clauses.append(f"{spec['date_col']}<=?")
        args.append(str(end)[:spec["date_len"]])
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    return spec["table"], where, args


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
