-- 2026-12-19 数据库可执行变更脚本：trade_index_futures_raw 重建为「中金所持仓+基差」口径
--
-- 适用对象：旧 TinySoft 基差口径库
--   执行前确认：PRAGMA table_info(trade_index_futures_raw); 结果中没有 long_oi 列。
-- 注意：
--   1. 本脚本会 DROP 旧表并清理旧口径数据，执行前请先备份数据库文件；
--   2. 已是新 18 列结构的库不要执行本脚本（会丢失新数据），
--      请改用自动判定的 migrate_index_futures_schema.py（默认 dry-run）；
--   3. 执行后新表为空，需回补历史数据：
--      python scripts/backfill/backfill_index_futures.py --start 2024-01-01
--
-- 用法：sqlite3 database/market_data.db < scripts/ops/migrate_index_futures_schema.sql

BEGIN IMMEDIATE;

DROP TRIGGER IF EXISTS trg_tif_new_row;
DROP TABLE IF EXISTS trade_index_futures_raw;

CREATE TABLE IF NOT EXISTS new_row_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    run_date TEXT,
    category TEXT NOT NULL,
    code TEXT NOT NULL,
    collected_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_newlog_date ON new_row_log(run_date, category);

DELETE FROM new_row_log WHERE category='交易' AND code='index_futures';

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

CREATE TRIGGER IF NOT EXISTS trg_tif_new_row AFTER INSERT ON trade_index_futures_raw BEGIN
    INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
    VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'index_futures', NEW.collected_at);
END;

COMMIT;
