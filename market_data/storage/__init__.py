"""SQLite 主存储层（按职责拆分后的聚合出口）。

调用方统一 ``from market_data.storage import xxx``。

| 模块 | 职责 |
| --- | --- |
| ``core`` | 连接 / 建表 / 元数据与版本号 / 业务主键 / ADS 快照 |
| ``observations`` | 宏观、衍生指标、ETF 日频、指数日线读写 |
| ``trade`` | 交易原始表与交易汇总理层读写 |
| ``financing`` | 融资回报人工导入明细细读写 |
| ``timing`` | 接口监控、耗时、采集统计、状态汇总 |
| ``config`` | ETF / 指数 / 调度器配置读写 |
| ``scheduled`` | 定时任务存储与运行历史 |
| ``maintenance`` | 数据清理与运维 |
"""
from __future__ import annotations

from .core import *  # noqa: F401,F403
from .observations import *  # noqa: F401,F403
from .trade import *  # noqa: F401,F403
from .financing import *  # noqa: F401,F403
from .timing import *  # noqa: F401,F403
from .config import *  # noqa: F401,F403
from .scheduled import *  # noqa: F401,F403
from .maintenance import *  # noqa: F401,F403
from .repairs import *  # noqa: F401,F403
from .repairs import apply_exchange_szse_repair  # noqa: F401

from . import core, observations, trade, financing, timing, config, scheduled, maintenance, repairs  # noqa: F401

from .core import (  # noqa: F401
    logger, SCHEMA_VERSION, DEFAULT_DB_PATH, MACRO_COLUMNS, ETF_COLUMNS, ETF_FALLBACK_MARK, ETF_FALLBACK_SOURCE, INDEX_COLUMNS, RUN_FIELDS, db_path, connect, _ensure_column, _schema_guard, _inode_of, init_schema, _init_schema_impl, _CODE_DATE_TABLES, code_date_stats, set_meta, get_meta, DATA_VERSION_KEY, ETF_VERSION_KEY, _bump_key, bump_data_version, touch_data_version, _bumps_etf_version, etf_data_version, data_version, _bumps_version,     macro_biz_key, derived_biz_key, _date_order_sql, etf_biz_key, index_biz_key, trade_raw_biz_key, trade_snapshot_biz_key, trade_biz_key, run_biz_key, collection_stat_biz_key, _clean, _schema_ready
)
from .observations import (  # noqa: F401
    upsert_macro, upsert_derived, replace_derived, read_derived, derived_months, upsert_etf, read_etf, upsert_index, read_index, list_index_options, _month_back, _dws_etf_ready, read_etf_with_changes, ETF_PERIOD_TYPES, ETF_PERIOD_LABELS, _aggregate_etf_period_pandas, read_etf_period, read_macro, read_macro_changes_by_run
)
from .financing import (  # noqa: F401
    FINANCING_TABLE, FINANCING_DISPLAY_COLUMNS, financing_biz_key,
    upsert_financing_return, read_financing_return, financing_return_filter_options,
    read_financing_records, add_financing_year, update_financing_year,
    delete_financing_year,
    delete_financing_year_entries,
)
from .trade import (  # noqa: F401
    upsert_trade_exchange, upsert_trade_a_share_mc, upsert_trade_margin, upsert_trade_snapshot, upsert_trade_breadth, upsert_trade_congestion, upsert_trade_risk_premium, upsert_trade_bond_yield, upsert_trade_index_futures, upsert_trade_index_futures_contracts, read_trade_index_futures_contracts, upsert_trade_index_roe, upsert_trade_high_low, upsert_trade_ma_statistics, upsert_trade_hs300_drawdown, upsert_trade_fear_greed, read_trade_raw, trade_raw_dates, upsert_trade_risk_premium_percentile, replace_trade_risk_premium_percentile, read_trade_premium_percentile, upsert_trade, replace_trade, read_trade
)
from .timing import (  # noqa: F401
    append_interface_runs, append_api_timing, read_api_timing, delete_api_timing, delete_api_timing_before, API_TIMING_KEEP, api_timing_stats, append_collection_stats, read_collection_stats, read_interface_runs, scheduled_run_history, macro_stats, etf_stats, index_stats, status_counts
)
from .config import (  # noqa: F401
    DEFAULT_ETF_CONFIG, get_etf_config, save_etf_config, DEFAULT_INDEX_CONFIG, get_index_config, save_index_config, DEFAULT_SCHEDULER_CONFIG, get_scheduler_config, save_scheduler_config, migrate_etf_legacy_days, migrate_index_legacy_days
)
from .scheduled import (  # noqa: F401
    _SCHEDULED_FIELDS, _scheduled_row, seed_scheduled_tasks, list_scheduled_tasks, get_scheduled_task, create_scheduled_task, update_scheduled_task, delete_scheduled_task, log_export, DEFAULT_SCHEDULED_TASKS
)
from .maintenance import (  # noqa: F401
    CLEAN_TARGETS, IMMUTABLE_RAW_TABLES, COLLECTED_DATA_TABLES, _clean_scope, preview_clean, clean_data, _monitor_scope, preview_monitor_clean, clean_monitor_data, CLEAR_TABLES, clear_all
)

__all__ = [
    "logger",
    "SCHEMA_VERSION",
    "DEFAULT_DB_PATH",
    "MACRO_COLUMNS",
    "ETF_COLUMNS",
    "ETF_FALLBACK_MARK",
    "ETF_FALLBACK_SOURCE",
    "INDEX_COLUMNS",
    "RUN_FIELDS",
    "db_path",
    "connect",
    "_ensure_column",
    "_schema_guard",
    "_inode_of",
    "init_schema",
    "_init_schema_impl",
    "_CODE_DATE_TABLES",
    "code_date_stats",
    "set_meta",
    "get_meta",
    "DATA_VERSION_KEY",
    "ETF_VERSION_KEY",
    "_bump_key",
    "bump_data_version",
    "touch_data_version",
    "_bumps_etf_version",
    "etf_data_version",
    "data_version",
    "_bumps_version",
    "macro_biz_key",
    "derived_biz_key",
    "_date_order_sql",
    "etf_biz_key",
    "index_biz_key",
    "trade_raw_biz_key",
    "trade_snapshot_biz_key",
    "trade_biz_key",
    "run_biz_key",
    "collection_stat_biz_key",
    "_clean",
    "_schema_ready",
    "upsert_macro",
    "upsert_derived",
    "replace_derived",
    "read_derived",
    "derived_months",
    "upsert_etf",
    "read_etf",
    "upsert_index",
    "read_index",
    "list_index_options",
    "_month_back",
    "_dws_etf_ready",
    "read_etf_with_changes",
    "ETF_PERIOD_TYPES",
    "ETF_PERIOD_LABELS",
    "_aggregate_etf_period_pandas",
    "read_etf_period",
    "read_macro",
    "read_macro_changes_by_run",
    "FINANCING_TABLE",
    "FINANCING_DISPLAY_COLUMNS",
    "financing_biz_key",
    "upsert_financing_return",
    "read_financing_return",
    "financing_return_filter_options",
    "read_financing_records",
    "add_financing_year",
    "update_financing_year",
    "delete_financing_year",
    "delete_financing_year_entries",
    "upsert_trade_exchange",
    "upsert_trade_a_share_mc",
    "upsert_trade_index_roe",
    "upsert_trade_high_low",
    "upsert_trade_ma_statistics",
    "upsert_trade_hs300_drawdown",
    "upsert_trade_fear_greed",
    "upsert_trade_margin",
    "upsert_trade_snapshot",
    "upsert_trade_breadth",
    "upsert_trade_congestion",
    "upsert_trade_risk_premium",
    "upsert_trade_risk_premium_percentile",
    "replace_trade_risk_premium_percentile",
    "read_trade_premium_percentile",
    "upsert_trade_bond_yield",
    "upsert_trade_index_futures",
    "upsert_trade_index_futures_contracts",
    "read_trade_index_futures_contracts",
    "read_trade_raw",
    "trade_raw_dates",
    "upsert_trade",
    "replace_trade",
    "read_trade",
    "append_interface_runs",
    "append_api_timing",
    "read_api_timing",
    "delete_api_timing",
    "delete_api_timing_before",
    "API_TIMING_KEEP",
    "api_timing_stats",
    "append_collection_stats",
    "read_collection_stats",
    "read_interface_runs",
    "scheduled_run_history",
    "macro_stats",
    "etf_stats",
    "index_stats",
    "status_counts",
    "DEFAULT_ETF_CONFIG",
    "get_etf_config",
    "save_etf_config",
    "migrate_etf_legacy_days",
    "migrate_index_legacy_days",
    "DEFAULT_INDEX_CONFIG",
    "get_index_config",
    "save_index_config",
    "DEFAULT_SCHEDULER_CONFIG",
    "get_scheduler_config",
    "save_scheduler_config",
    "_SCHEDULED_FIELDS",
    "_scheduled_row",
    "seed_scheduled_tasks",
    "list_scheduled_tasks",
    "get_scheduled_task",
    "create_scheduled_task",
    "update_scheduled_task",
    "delete_scheduled_task",
    "log_export",
    "DEFAULT_SCHEDULED_TASKS",
    "CLEAN_TARGETS",
    "IMMUTABLE_RAW_TABLES",
    "COLLECTED_DATA_TABLES",
    "_clean_scope",
    "preview_clean",
    "clean_data",
    "_monitor_scope",
    "preview_monitor_clean",
    "clean_monitor_data",
    "CLEAR_TABLES",
    "clear_all",
    "apply_exchange_szse_repair",
]
