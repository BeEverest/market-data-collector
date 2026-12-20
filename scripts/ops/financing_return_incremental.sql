-- 2026-12-20 线上数据库结构增量：新增融资回报人工导入明细表与索引
-- 对齐 market_data/storage/core.py `_init_schema_impl()` 的定义，纯 SQLite DDL、幂等、单事务。
-- 仅建表与索引，不写入业务数据；融资回报数据仍由「数据采集 → 采集控制台 → 融资回报导入」上传模板导入。
-- 用法：sqlite3 database/market_data.db < scripts/ops/financing_return_incremental.sql
BEGIN IMMEDIATE;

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

COMMIT;
