-- 2026-12-19 线上增量变更 SQL：新增股指期货原始表（IF/IH/IC/IM）
--
-- 适用范围：最近一天（2026-12-18 18:33 起）的功能未部署过线上，线上库基线没有
--           trade_index_futures_raw 表；本脚本只做新增（可重复执行，幂等）：
--           1. CREATE TABLE IF NOT EXISTS trade_index_futures_raw（标准 18 列）
--           2. CREATE INDEX IF NOT EXISTS idx_tif_date
--           3. CREATE TRIGGER IF NOT EXISTS trg_tif_new_row（向已有 new_row_log 写新增流水）
--           不修改任何已有表、不删数据、不清理 new_row_log。
--
-- 注意：若目标库存在旧 TinySoft 口径的 26 列 trade_index_futures_raw（历史试验库），
--       本脚本的 CREATE IF NOT EXISTS 不会补列；请改用自动判定的 Python 脚本：
--       python3 scripts/ops/migrate_index_futures_schema.py --dry-run / --apply
--
-- 执行前请备份数据库文件；执行后回补历史数据：
--   python scripts/backfill/backfill_index_futures.py --start 2024-01-01
--
-- 用法：sqlite3 database/market_data.db < scripts/ops/migrate_index_futures_schema.sql

BEGIN IMMEDIATE;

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

CREATE INDEX IF NOT EXISTS idx_tif_date
    ON trade_index_futures_raw(trade_date DESC, variety);

CREATE TRIGGER IF NOT EXISTS trg_tif_new_row AFTER INSERT ON trade_index_futures_raw BEGIN
    INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
    VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'index_futures', NEW.collected_at);
END;

-- 股指期货全合约每日汇总表（看板「当前主力单合约」完整历史）：一行一个「合约 × 交易日」，
-- biz_key = {合约}_{YYYYMMDD}；不挂 new_row_log 触发器，不计入当日净新增。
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

COMMIT;
