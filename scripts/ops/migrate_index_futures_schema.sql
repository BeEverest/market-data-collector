-- 2026-12-19 数据库可执行变更脚本（在线增量）：
--   trade_index_futures_raw 补齐「中金所持仓+基差」新列
--
-- 原则：只 ALTER TABLE ADD COLUMN 补齐 9 个缺失新列 + CREATE IF NOT EXISTS 索引/触发器，
--       保留旧 TinySoft 列与全部旧行，不 DROP 表、不删数据、不清理 new_row_log。
--       旧口径行新列为 NULL，回补时按 biz_key 幂等 upsert 覆盖为新口径。
--
-- 适用对象：旧 TinySoft 口径表首次执行
--   （若列已存在，ALTER 会报错并由 .bail on 中止、事务不提交；
--     已部分补列或已是新结构请用自动判定的 migrate_index_futures_schema.py）。
-- 执行前请备份数据库文件；执行后回补历史数据：
--   python scripts/backfill/backfill_index_futures.py --start 2024-01-01
--
-- 用法：sqlite3 database/market_data.db < scripts/ops/migrate_index_futures_schema.sql

.bail on

BEGIN IMMEDIATE;

ALTER TABLE trade_index_futures_raw ADD COLUMN contract TEXT;
ALTER TABLE trade_index_futures_raw ADD COLUMN long_oi INTEGER;
ALTER TABLE trade_index_futures_raw ADD COLUMN long_oi_chg INTEGER;
ALTER TABLE trade_index_futures_raw ADD COLUMN short_oi INTEGER;
ALTER TABLE trade_index_futures_raw ADD COLUMN short_oi_chg INTEGER;
ALTER TABLE trade_index_futures_raw ADD COLUMN net_position INTEGER;
ALTER TABLE trade_index_futures_raw ADD COLUMN futures_settle REAL;
ALTER TABLE trade_index_futures_raw ADD COLUMN spot_close REAL;
ALTER TABLE trade_index_futures_raw ADD COLUMN spot_change REAL;

CREATE TABLE IF NOT EXISTS new_row_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    run_date TEXT,
    category TEXT NOT NULL,
    code TEXT NOT NULL,
    collected_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_newlog_date ON new_row_log(run_date, category);

CREATE INDEX IF NOT EXISTS idx_tif_date ON trade_index_futures_raw(trade_date DESC, variety);

CREATE TRIGGER IF NOT EXISTS trg_tif_new_row AFTER INSERT ON trade_index_futures_raw BEGIN
    INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
    VALUES (NEW.run_id, COALESCE(NULLIF(substr(NEW.collected_at,1,10),''), date('now')), '交易', 'index_futures', NEW.collected_at);
END;

COMMIT;
