#!/usr/bin/env python3
"""从运行中的 SQLite 导出完整表结构与元数据，生成数据字典。

产物：
  docs/数据字典.md        人读：分组导航 + 逐表字段表 + 索引 + 触发器
  docs/schema_snapshot.json  机读：结构快照，可用于版本间 diff

设计：
- 只读打开（mode=ro），不写任何业务表；
- 结构与统计全部现取（pragma / dbstat / count），不硬编码行数与体积；
- 表用途、字段释义、索引用途维护在下方 NOTES/INDEXES 里，改 schema 时只补这里；
- 依赖标准库，裸机与容器内都能跑：python3 scripts/ops/dump_schema.py

用法：
  python3 scripts/ops/dump_schema.py                    # 默认读 database/market_data.db
  python3 scripts/ops/dump_schema.py --db /path/x.db --out docs/数据字典.md
  python3 scripts/ops/dump_schema.py --json-only        # 只出快照
"""

from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_DB = ROOT / "database" / "market_data.db"
DEFAULT_MD = ROOT / "docs" / "数据字典.md"
DEFAULT_JSON = ROOT / "docs" / "schema_snapshot.json"

# 日期列探测顺序：第一个命中的列作为该表的数据覆盖区间
DATE_COLUMNS = ("trade_date", "date", "run_date", "req_date", "period_start",
                "queued_at", "export_ts", "created_at", "updated_at", "built_at")

# ---------------------------------------------------------------- 分组
GROUPS: list[tuple[str, str, list[str]]] = [
    ("采集观测层（ODS）", "按业务代码 + 日期落库的原始观测值，唯一来源是外部接口；不做二次计算。", [
        "macro_observation", "etf_observation", "index_observation",
    ]),
    ("交易数据层", "交易所口径的日频交易指标，与采集观测层同为一手数据；trade_observation 是按交易日汇合的宽表。", [
        "trade_exchange_raw", "trade_margin_raw", "trade_snapshot_raw",
        "trade_breadth_raw", "trade_congestion_raw", "trade_risk_premium_raw",
        "trade_bond_yield_raw", "trade_observation",
    ]),
    ("派生指标层", "由 API 或宏观原始值按公式计算出的一手指标，与采集值分表存放，互不覆盖。", [
        "derived_indicator",
    ]),
    ("数仓汇总层（DWS）", "ETL 阶段用窗口函数算好的宽表；看板只按窗口取数，不再把全表读进 pandas 逐行 shift。", [
        "dws_etf_code_daily", "dws_etf_period",
    ]),
    ("应用层（ADS）", "看板结果快照缓存，按参数签名 + 数据版本失效。", [
        "ads_dashboard_snapshot",
    ]),
    ("运维与监控", "采集留痕、接口耗时、任务执行、导出记录、新增行流水。属于可清理的运行数据。", [
        "interface_run", "collection_stat", "new_row_log", "api_timing",
        "task_run", "export_log",
    ]),
    ("配置与调度", "键值配置与定时任务清单，是运行行为的真相源；不随代码发布覆盖。", [
        "meta", "scheduler_config", "scheduled_task", "etf_config", "index_config",
    ]),
    ("权限与会话", "账号与登录令牌，与业务数据同库；密码只存 PBKDF2 派生值。", [
        "app_user", "app_session",
    ]),
]

# ---------------------------------------------------------------- 表释义
TABLES: dict[str, dict] = {
    "macro_observation": {
        "purpose": "宏观月度观测值（CPI、M2、社融、A 股总市值等），一行一个「指标 × 统计期」。",
        "note": "`date` 为统计期（`YYYY-MM`），不是采集日期；`biz_key` 由 `code|date` 派生，重复采集走 upsert 覆盖。",
        "columns": {
            "code": "指标代码，如 `A_SHARE_MC`、`CPI`",
            "name": "指标名称",
            "date": "统计期 `YYYY-MM`",
            "value": "指标值，单位见 `unit` 列",
            "unit": "值的单位，如 `亿元`、`%`",
            "yoy_pct": "同比 %，数据源直接给出",
            "mom_pct": "环比 %",
        },
    },
    "etf_observation": {
        "purpose": "ETF 日频份额、净值与规模，一行一个「基金 × 交易日」。",
        "note": "份额折算日会出现环比断点，净流入等派生量在 DWS 层已按折算日置空处理。",
        "columns": {
            "code": "基金代码（6 位）",
            "name": "基金简称，采集缺失时由 `meta.etf_name_map` 兜底",
            "market": "市场，`SH` / `SZ`",
            "trade_date": "交易日 `YYYY-MM-DD`",
            "shares": "基金份额（亿份）",
            "nav": "单位净值（元）",
            "market_cap": "基金规模（亿元）",
        },
    },
    "index_observation": {
        "purpose": "指数日频行情，一行一个「指数 × 交易日」。",
        "columns": {
            "code": "指数代码，如 `000300`、`000905`",
            "name": "指数名称",
            "trade_date": "交易日 `YYYY-MM-DD`",
            "open": "开盘点位",
            "high": "最高点位",
            "low": "最低点位",
            "close": "收盘点位",
            "volume": "成交量（源接口口径）",
            "pct_change": "涨跌幅 %",
        },
    },
    "trade_exchange_raw": {
        "purpose": "交易所成交与市值：沪深两市成交额、流通市值、总市值。",
        "columns": {
            "trade_date": "交易日",
            "sse_amount": "沪市成交额（亿元）",
            "sse_volume": "沪市成交量（亿股）",
            "sse_float_mv": "沪市流通市值（亿元）",
            "sse_total_mv": "沪市总市值（亿元）",
            "szse_amount": "深市成交额（亿元）",
            "szse_float_mv": "深市流通市值（亿元）",
            "szse_total_mv": "深市总市值（亿元）",
        },
    },
    "trade_margin_raw": {
        "purpose": "两融数据：融资余额、融券余额、担保比例、投资者与营业部数量。",
        "note": "交易所 T+1 披露，采集窗口固定为 `t1`，因此比其它交易表晚一个交易日。",
        "columns": {
            "trade_date": "交易日",
            "financing_balance": "融资余额（亿元）",
            "securities_balance": "融券余额（亿元）",
            "financing_buy": "融资买入额（亿元）",
            "securities_sell": "融券卖出额（亿元）",
            "margin_ratio": "两融担保比例 %",
            "debt_investors": "有融资融券负债的投资者数",
            "collateral_value": "担保物价值（亿元）",
            "active_investors": "参与交易的投资者数",
            "individual_investors": "个人投资者数",
            "institutional_investors": "机构投资者数",
            "broker_count": "证券公司数",
            "branch_count": "营业部数",
        },
    },
    "trade_snapshot_raw": {
        "purpose": "个股当日快照：涨跌幅、成交额、最新价。用于当日市场结构分析。",
        "note": "历史深度有限（仅近期交易日），由 18:00 的独立定时任务以 `today` 窗口采集。",
        "columns": {
            "trade_date": "交易日",
            "code": "股票代码",
            "name": "股票名称",
            "pct_change": "涨跌幅 %",
            "volume": "成交量（手）",
            "amount": "成交额（元）",
            "last_price": "最新价（元）",
        },
    },
    "trade_breadth_raw": {
        "purpose": "涨跌家数：上涨、下跌、平盘数量，刻画市场广度。",
        "columns": {
            "trade_date": "交易日",
            "up_count": "上涨家数",
            "down_count": "下跌家数",
            "flat_count": "平盘家数",
        },
    },
    "trade_congestion_raw": {
        "purpose": "成交集中度：前 5 名成交额占比，反映资金拥挤程度。",
        "columns": {
            "trade_date": "交易日",
            "close_price": "指数收盘点位",
            "top5_amount_yi": "前 5 名成交额合计（亿元）",
            "total_amount_yi": "全市场成交额（亿元）",
            "concentration5": "前 5 名成交额占比 %",
        },
    },
    "trade_risk_premium_raw": {
        "purpose": "沪深 300 风险溢价（FED 模型口径）：风险溢价、比值与均值 ±1/2 倍标准差通道。",
        "note": "数据源已算好指标，本项目原样落库、不二次计算。",
        "columns": {
            "trade_date": "交易日",
            "risk_premium": "风险溢价率 %（1/PE − 10 年期国债）",
            "ratio": "风险溢价 / 均值 的比值",
            "close": "沪深 300 收盘",
            "ma70": "70 日均线",
            "avg": "风险溢价历史均值",
            "upper1std": "+1 倍标准差上轨",
            "lower1std": "−1 倍标准差下轨",
            "upper2std": "+2 倍标准差上轨",
            "lower2std": "−2 倍标准差下轨",
        },
    },
    "trade_bond_yield_raw": {
        "purpose": "中美国债收益率：两国各 1/5/10/30 年期。",
        "note": "三个数据源按交易日合并为一行，缺失期限留 NULL，不做跨日插值或回填。",
        "columns": {
            "trade_date": "交易日",
            "cn_1y": "中国 1 年期 %",
            "cn_5y": "中国 5 年期 %",
            "cn_10y": "中国 10 年期 %",
            "cn_30y": "中国 30 年期 %",
            "us_1y": "美国 1 年期 %",
            "us_5y": "美国 5 年期 %",
            "us_10y": "美国 10 年期 %",
            "us_30y": "美国 30 年期 %",
        },
    },
    "trade_observation": {
        "purpose": "交易宽表：按交易日一行，把成交额、集中度、风险溢价、两融、国债收益率、涨跌家数汇合到一起。",
        "note": ("看板与导出读这张表，而不是逐张原表 join。`source_set` 记录本行由哪些来源汇合而成；"
                 "部分字段是比率派生（如 `financing_to_float_mv`），口径见 `processors/`。"),
        "columns": {
            "trade_date": "交易日",
            "total_amount": "全市场成交额（亿元）",
            "concentration5": "前 5 名成交占比 %",
            "risk_premium": "沪深 300 风险溢价 %",
            "margin_ratio": "两融担保比例 %",
            "margin_financing_ratio": "融资余额 / 流通市值 %",
            "margin_balance": "两融余额合计（亿元）",
            "financing_balance": "融资余额（亿元）",
            "securities_balance": "融券余额（亿元）",
            "financing_to_float_mv": "融资余额 / 流通市值 %",
            "financing_buy_pct": "融资买入额 / 成交额 %",
            "debt_investors": "有负债的投资者数",
            "active_investors": "参与交易的投资者数",
            "cn_1y": "中国 1 年期国债 %",
            "cn_5y": "中国 5 年期国债 %",
            "cn_10y": "中国 10 年期国债 %",
            "cn_30y": "中国 30 年期国债 %",
            "us_1y": "美国 1 年期国债 %",
            "us_5y": "美国 5 年期国债 %",
            "us_10y": "美国 10 年期国债 %",
            "us_30y": "美国 30 年期国债 %",
            "up_count": "上涨家数",
            "down_count": "下跌家数",
            "flat_count": "平盘家数",
            "source_set": "本行汇合来源集合（逗号分隔）",
            "computed_at": "汇合计算时间",
        },
    },
    "derived_indicator": {
        "purpose": "派生指标：由宏观或交易原始值按公式算出（如 PMI 分项差、剪刀差），一行一个「指标 × 统计期」。",
        "note": "与 `macro_observation` 分开存放，采集值不会被派生结果覆盖；`formula` 保留可追溯的计算式。",
        "columns": {
            "code": "指标代码",
            "name": "指标名称",
            "date": "统计期 `YYYY-MM`",
            "value": "计算值",
            "unit": "单位",
            "formula": "计算公式说明",
            "grp": "分组，用于看板分组展示",
            "computed_at": "计算时间",
        },
    },
    "dws_etf_code_daily": {
        "purpose": "ETF 日频宽表：把「较上一交易日的份额/规模变化、变化率、申赎净流入」在 ETL 阶段算好。",
        "note": ("口径与 `processors/etf_change.py` 一致，由 `processors/dw.py` 用 SQL 窗口函数生成。"
                 "`net_inflow` 在份额折算日为空，SUM 会自动跳过，不会被算成真实申赎。"),
        "columns": {
            "code": "基金代码",
            "trade_date": "交易日",
            "name": "基金简称",
            "market": "市场",
            "shares": "份额（亿份）",
            "nav": "单位净值（元）",
            "market_cap": "规模（亿元）",
            "prev_shares": "上一交易日份额",
            "prev_nav": "上一交易日净值",
            "prev_market_cap": "上一交易日规模",
            "shares_chg": "份额变化（亿份）",
            "shares_chg_pct": "份额变化率 %",
            "market_cap_chg": "规模变化（亿元）",
            "market_cap_chg_pct": "规模变化率 %",
            "net_inflow": "净流入（亿元），折算日为空",
        },
    },
    "dws_etf_period": {
        "purpose": "ETF 周/月聚合：`period_type ∈ {week, month}`，日粒度直接复用 `dws_etf_code_daily`，不冗余复制。",
        "note": ("`period_start` 周取周一、月取月初，便于与日表共用日期窗口过滤。变化类字段是该周期内各交易日环比之和"
                 "（可 telescoping 成期末−期初）；存量类字段取周期最后一个交易日。"),
        "columns": {
            "code": "基金代码",
            "period_type": "粒度：`week` / `month`",
            "period_start": "周期起始日（周一或月初）",
            "name": "基金简称",
            "market": "市场",
            "shares": "周期末份额（亿份）",
            "nav": "周期末净值（元）",
            "market_cap": "周期末规模（亿元）",
            "shares_chg": "周期内份额变化合计（亿份）",
            "shares_chg_pct": "周期内份额变化率 %",
            "market_cap_chg": "周期内规模变化合计（亿元）",
            "market_cap_chg_pct": "周期内规模变化率 %",
            "net_inflow": "周期内净流入合计（亿元）",
            "trading_days": "周期内交易日数",
        },
    },
    "ads_dashboard_snapshot": {
        "purpose": "看板结果快照：按「参数签名 + 数据版本」缓存整份图表 payload，避免每次请求重算。",
        "note": "数据变更后 `meta.data_version` 自增，旧快照自然失效；进程重启也不丢，可随时整表清空重建。",
        "columns": {
            "cache_key": "缓存键：接口路径 + 参数签名 + 数据版本",
            "data_version": "生成时的 `meta.data_version`",
            "payload": "整份响应 JSON（已压缩前的原文）",
            "payload_bytes": "payload 字节数",
            "build_ms": "构建耗时（毫秒）",
            "built_at": "构建时间",
        },
    },
    "interface_run": {
        "purpose": "接口调用留痕：每次外部接口请求一行，是采集监控面板的数据源。",
        "note": "按 `run_id` 批次组织；看板请求耗时另存 `api_timing`，不混进来，免得污染运行总览与失败明细。",
        "columns": {
            "run_id": "采集批次 ID",
            "run_type": "批次类型：`full` / `partial`",
            "run_date": "批次日期",
            "run_time": "调用时间",
            "category": "分类：宏观 / ETF / 指数 / 交易",
            "interface_key": "接口标识",
            "interface_name": "接口名称",
            "params": "请求参数 JSON",
            "status": "结果：成功 / 失败 / 跳过",
            "attempts": "尝试次数（含重试）",
            "rows": "返回行数",
            "error": "失败原因",
            "duration_sec": "耗时（秒）",
        },
    },
    "collection_stat": {
        "purpose": "入库统计：每个批次、每个标的实际写入的行数。",
        "note": "统计的是接口返回并落库的行数；真实新增行走 `new_row_log`（仅 AFTER INSERT）。",
        "columns": {
            "run_id": "采集批次 ID",
            "run_type": "批次类型",
            "run_date": "批次日期",
            "category": "分类",
            "code": "标的/指标代码",
            "name": "名称",
            "rows": "写入行数",
        },
    },
    "new_row_log": {
        "purpose": "真实新增行流水：用于统计「当日净新增」，区别于接口返回行数累计。",
        "note": "只由 9 个 `trg_*_new_row` 触发器的 AFTER INSERT 分支写入，幂等 upsert 的 UPDATE 分支不计入。",
        "columns": {
            "run_id": "采集批次 ID",
            "run_date": "业务日期",
            "category": "分类：宏观 / ETF / 指数 / 交易",
            "code": "标的代码；交易类为子口径名（`exchange`/`margin`/`snapshot` 等）",
        },
    },
    "api_timing": {
        "purpose": "看板接口耗时：每次 `/api/dashboard*` 只读请求一行。",
        "note": "`cache_status` 区分 memory（进程内存）/ ads（快照）/ miss（实算）/ error；默认只保留 3 天，由 03:30 定时任务清理。",
        "columns": {
            "req_time": "请求时间 `YYYY-MM-DD HH:MM:SS`",
            "req_date": "请求日期，便于按日筛选",
            "path": "接口路径",
            "method": "HTTP 方法",
            "status_code": "响应状态码",
            "duration_ms": "端到端耗时（毫秒，含缓存判定）",
            "cache_status": "`memory` / `ads` / `miss` / `error`",
            "build_ms": "实算时 payload 构建耗时",
            "resp_bytes": "响应体字节数",
            "params": "查询参数 JSON（截断）",
        },
    },
    "task_run": {
        "purpose": "任务中心执行记录：每次采集任务或数据处理任务一行。",
        "note": "原先进程内存 dict 里的任务状态落库后可按状态/类别查询、失败可重试；`steps` 存编排任务的分步状态。",
        "columns": {
            "id": "任务 ID",
            "kind": "任务类型：`collect_full` / `collect_partial` / `import_etf` / `derived_recompute` …",
            "category": "`collect`（采集）/ `process`（数据处理）",
            "name": "任务名称",
            "trigger_type": "触发方式：`manual` / `schedule` / `retry` / `api`",
            "params": "任务参数 JSON",
            "status": "`queued` / `running` / `success` / `failed` / `cancelled`",
            "queued_at": "入队时间",
            "start_at": "开始时间",
            "end_at": "结束时间",
            "duration_ms": "耗时（毫秒）",
            "result": "执行结果摘要",
            "error": "失败原因",
            "logs": "日志 JSON 数组（最近 N 条）",
            "steps": "编排任务分步状态 JSON 数组",
        },
    },
    "export_log": {
        "purpose": "数据导出留痕：按需导出 CSV/Excel/ZIP 的每次记录。",
        "columns": {
            "id": "自增主键",
            "export_ts": "导出时间",
            "scope": "导出范围",
            "file_path": "产物路径",
            "row_counts": "各表行数 JSON",
        },
    },
    "meta": {
        "purpose": "键值元数据：schema 版本、数据版本水位、ETF 名称兜底映射。",
        "note": ("`data_version` 是缓存失效的唯一水位（写入后自增）；`etf_data_version` 单独跟踪 ETF 口径变化；"
                 "`etf_name_map` 是接口缺名称时的兜底字典。"),
        "columns": {
            "key": "键",
            "value": "值（字符串；JSON 类字段自行解析）",
        },
    },
    "scheduler_config": {
        "purpose": "主调度配置：跑整条采集流水线的时刻与开关，唯一真相源。",
        "note": ("`key='main'`，`value` 为 JSON，含 `enabled` / `time`(HH:MM) / `run_type` / `catch_up_minutes`。"
                 "调度进程每 15 秒轮询，迟到超过补跑窗口即放弃当日。"),
        "columns": {
            "key": "固定为 `main`",
            "value": "配置 JSON",
            "updated_at": "更新时间",
        },
    },
    "scheduled_task": {
        "purpose": "可管理的独立定时任务清单，每条按时单独触发一个任务中心任务（如仅两融采集）。",
        "note": "与主调度并存：主调度跑整条流水线，这里管单点任务。",
        "columns": {
            "id": "任务 ID",
            "name": "任务名称",
            "kind": "任务类型，对应任务中心的 kind",
            "params": "任务参数 JSON（如 `{\"sources\":[\"margin\"],\"window\":\"t1\"}`）",
            "enabled": "是否启用（1/0）",
            "time": "每日触发时刻 `HH:MM`",
            "catch_up_minutes": "补跑窗口（分钟），超出则当日放弃",
            "repeat_minutes": "重复间隔（分钟），0 表示每天一次",
            "created_at": "创建时间",
            "updated_at": "更新时间",
        },
    },
    "etf_config": {
        "purpose": "ETF 采集配置：跟踪的基金代码清单、上市日期等。",
        "note": "`key='main'` 的 `value` 是 JSON，含 `codes` 列表；改配置不需要改代码。",
        "columns": {
            "key": "配置键，如 `main`",
            "value": "配置值（JSON 或标量字符串）",
            "updated_at": "更新时间",
        },
    },
    "index_config": {
        "purpose": "指数采集配置：跟踪的指数代码清单。",
        "note": "结构与 `etf_config` 相同；当前为空，采集走代码内默认列表。",
        "columns": {
            "key": "配置键",
            "value": "配置值",
            "updated_at": "更新时间",
        },
    },
    "app_user": {
        "purpose": "登录账号。",
        "note": "密码只存 PBKDF2-SHA256 派生值，绝不存明文；`preview` 免登录模式不建账号。",
        "columns": {
            "id": "自增主键",
            "username": "用户名（唯一）",
            "display_name": "显示名",
            "password_hash": "PBKDF2-SHA256 派生值",
            "role": "角色：`admin` / `normal` / `ops`",
            "disabled": "是否停用（1/0）",
            "created_at": "创建时间",
            "updated_at": "更新时间",
        },
    },
    "app_session": {
        "purpose": "登录会话令牌。",
        "note": "令牌 24 小时过期；退出登录即删除对应行。",
        "columns": {
            "token": "会话令牌（主键）",
            "user_id": "关联 `app_user.id`",
            "created_at": "签发时间",
            "expires_at": "过期时间",
        },
    },
}

# 未在表级 columns 里列出的通用字段
COMMON_COLUMNS = {
    "biz_key": "业务唯一键，由写入方按业务字段派生，用于幂等 upsert",
    "source": "数据源标识",
    "collected_at": "采集时间 `YYYY-MM-DD HH:MM:SS`",
    "run_id": "采集批次 ID，串联 `interface_run` / `collection_stat` / `new_row_log`",
    "id": "自增主键",
    "key": "配置键",
    "value": "配置值",
    "updated_at": "更新时间",
    "created_at": "创建时间",
}

INDEXES = {
    "idx_macro_code_date": "按代码取时间序列（代码 + 日期倒序）",
    "idx_macro_date_code": "日期优先：时间窗筛选、月度分组、去重日期",
    "idx_macro_run": "派生指标按批次反查本次写入范围",
    "idx_etf_code_date": "按代码取时间序列",
    "idx_etf_date_code": "日期优先：列表默认按时间窗过滤",
    "idx_index_code_date": "按代码取时间序列",
    "idx_index_date_code": "日期优先：看板叠加指数与列表时间窗",
    "idx_run_date_time": "按日筛选后按时间倒序（已覆盖原单列 `run_date` 索引）",
    "idx_run_interface": "按接口看历史成功率与耗时",
    "idx_run_status": "按状态筛失败批次",
    "idx_cstat_run": "按批次 + 分类汇总写入行数",
    "idx_cstat_date": "按日期倒序看最近批次",
    "idx_derived_date": "按日期取一组指标",
    "idx_derived_code": "按指标取时间序列",
    "idx_derived_date_grp": "按月取数后按分组排序，避免临时 B 树",
    "idx_tex_date": "按交易日倒序取最近若干天",
    "idx_tmargin_date": "按交易日倒序取最近若干天",
    "idx_tsnap_code_date": "按代码取快照时间序列",
    "idx_tsnap_date_code": "按日取全市场快照后按代码排序（已覆盖原单列 `trade_date` 索引）",
    "idx_tbreadth_date": "按交易日倒序",
    "idx_tcongestion_date": "按交易日倒序",
    "idx_trisk_date": "按交易日倒序",
    "idx_tbond_date": "按交易日倒序",
    "idx_tobs_date": "按交易日倒序（看板与导出主查询）",
    "idx_newlog_date": "按日期 + 分类统计当日净新增",
    "idx_dws_etf_date": "按交易日取全市场横截面",
    "idx_dws_etf_date_code": "按交易日 + 代码定位单只",
    "idx_dws_etf_period": "按粒度 + 周期起点取聚合结果",
    "idx_ads_built": "按构建时间倒序清理旧快照",
    "idx_api_timing_time": "按时间倒序看最近请求",
    "idx_api_timing_date": "按日期清理（保留 N 天）",
    "idx_api_timing_cache": "按缓存命中状态统计",
    "idx_task_queued": "按入队时间倒序",
    "idx_task_status": "按状态 + 时间筛任务列表",
    "idx_task_category": "按类别 + 时间筛任务列表",
    "idx_app_session_user": "按用户查会话（改密/停用时踢下线）",
}

TRIGGERS_NOTE = ("AFTER INSERT 时向 `new_row_log` 写一条流水，记录真实新增。"
                 "幂等 upsert 命中已有行时走 UPDATE 分支，不触发，因此不会被算成新增。")


# ---------------------------------------------------------------- 提取
def _index_detail(conn: sqlite3.Connection, table: str) -> list[dict]:
    out = []
    for row in conn.execute(f'PRAGMA index_list("{table}")'):
        name, unique, origin = row[1], bool(row[2]), row[3]
        if name.startswith("sqlite_autoindex_"):
            # 主键 / UNIQUE 约束自动创建，已在字段表里体现，不单独列为索引
            continue
        cols = [r[2] for r in conn.execute(f'PRAGMA index_info("{name}")') if r[2] is not None]
        sql = conn.execute("SELECT sql FROM sqlite_master WHERE name = ?", (name,)).fetchone()
        where = ""
        if sql and sql[0] and " WHERE " in sql[0]:
            where = " ".join(sql[0].split(" WHERE ", 1)[1].split())
        out.append({
            "name": name,
            "unique": unique,
            "origin": origin,          # c=CREATE INDEX, u=UNIQUE 约束, pk=主键
            "columns": cols,
            "where": where,
        })
    return sorted(out, key=lambda x: (x["origin"] != "pk", x["name"]))


def _table_bytes(conn: sqlite3.Connection) -> dict[str, int]:
    try:
        return {r[0]: r[1] for r in conn.execute(
            "SELECT name, SUM(pgsize) FROM dbstat GROUP BY name")}
    except sqlite3.Error:
        return {}


def collect(db: Path) -> dict:
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        names = [r[0] for r in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        bytes_map = _table_bytes(conn)
        tables = {}
        for t in names:
            cols = [dict(r) for r in conn.execute(f'PRAGMA table_info("{t}")')]
            idxs = _index_detail(conn, t)
            # UNIQUE 约束（含 SQLite 自动建的 sqlite_autoindex_*）要看完整索引清单
            idx_all = list(conn.execute(f'PRAGMA index_list("{t}")'))
            uniq_cols = set()
            for r in idx_all:
                if r[2]:
                    for ir in conn.execute(f'PRAGMA index_info("{r[1]}")'):
                        if ir[2]:
                            uniq_cols.add(ir[2])
            rows = conn.execute(f'SELECT COUNT(*) FROM "{t}"').fetchone()[0]

            span = None
            colnames = [c["name"] for c in cols]
            for cand in DATE_COLUMNS:
                if cand in colnames:
                    mn, mx = conn.execute(f'SELECT MIN("{cand}"), MAX("{cand}") FROM "{t}"').fetchone()
                    if mn is not None:
                        span = {"column": cand, "min": mn, "max": mx}
                    break

            size = bytes_map.get(t, 0) + sum(bytes_map.get(r[1], 0) for r in idx_all)
            tables[t] = {
                "rows": rows,
                "size_bytes": size,
                "columns": cols,
                "indexes": idxs,
                "unique_columns": sorted(uniq_cols),
                "span": span,
            }

        triggers = [dict(r) for r in conn.execute(
            "SELECT name, tbl_name, sql FROM sqlite_master WHERE type='trigger' ORDER BY tbl_name")]
        meta = {}
        try:
            meta = {r[0]: r[1] for r in conn.execute("SELECT key, value FROM meta")}
        except sqlite3.Error:
            pass

        page = conn.execute("PRAGMA page_size").fetchone()[0]
        pages = conn.execute("PRAGMA page_count").fetchone()[0]
        freelist = conn.execute("PRAGMA freelist_count").fetchone()[0]
        journal = conn.execute("PRAGMA journal_mode").fetchone()[0]
        enc = conn.execute("PRAGMA encoding").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys").fetchone()[0]
    finally:
        conn.close()

    return {
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "database": str(db),
        "file_bytes": db.stat().st_size,
        "page_size": page,
        "page_count": pages,
        "freelist_pages": freelist,
        "journal_mode": journal,
        "encoding": enc,
        "foreign_keys_on": bool(fk),
        "schema_version": meta.get("schema_version"),
        "data_version": meta.get("data_version"),
        "meta": meta,
        "tables": tables,
        "triggers": triggers,
        "index_count": sum(len(v["indexes"]) for v in tables.values()),
    }


# ---------------------------------------------------------------- 渲染
def _fmt_bytes(n: int) -> str:
    if n >= 1048576:
        return f"{n / 1048576:.2f} MiB"
    if n >= 1024:
        return f"{n / 1024:.0f} KiB"
    return f"{n} B"


def _esc(s: str) -> str:
    return (s or "").replace("|", "\\|").replace("\n", " ")


def _type_cell(col: dict, table: dict) -> str:
    parts = [col["type"]] if col["type"] else []
    flags = []
    if col["pk"]:
        flags.append("PK")
    elif col["notnull"]:
        flags.append("NOT NULL")
    if col["dflt_value"] is not None:
        flags.append(f"DEFAULT {col['dflt_value']}")
    if not col["pk"] and col["name"] in table["unique_columns"]:
        flags.append("UNIQUE")
    return " / ".join(parts + flags) or "—"


def render_md(data: dict) -> str:
    tables = data["tables"]
    today = data["generated_at"]
    total_rows = sum(v["rows"] for v in tables.values())
    L: list[str] = []

    L.append("# 数据库表结构与元数据")
    L.append("")
    L.append(f"> 由 `scripts/ops/dump_schema.py` 从运行库直接提取，生成于 **{today}**。"
             "结构与统计每次现取，字段释义维护在脚本内；改表后重跑即可，不要手改本文件。")
    L.append("")
    L.append(f"库文件 `{Path(data['database']).name}`，{_fmt_bytes(data['file_bytes'])}，"
             f"{len(tables)} 张表 / {data['index_count']} 个索引 / {len(data['triggers'])} 个触发器，"
             f"共 **{total_rows:,} 行**。")
    L.append("")

    L.append("## 一、总览")
    L.append("")
    L.append("| 项 | 值 |")
    L.append("|---|---|")
    L.append(f"| 库文件 | `{Path(data['database']).name}`（{_fmt_bytes(data['file_bytes'])}） |")
    L.append(f"| 页 | {data['page_size']} B × {data['page_count']:,} 页，空闲 {data['freelist_pages']:,} 页 |")
    L.append(f"| 日志模式 | `{data['journal_mode']}` |")
    L.append(f"| 编码 | `{data['encoding']}` |")
    L.append(f"| 外键约束 | {'开启' if data['foreign_keys_on'] else '关闭（本库不使用外键）'} |")
    L.append(f"| schema_version | `{data['schema_version']}` |")
    L.append(f"| data_version | `{data['data_version']}`（缓存失效水位，写入即自增） |")
    L.append(f"| 表 / 索引 / 触发器 | {len(tables)} / {data['index_count']} / {len(data['triggers'])} |")
    L.append(f"| 总行数 | {total_rows:,} |")
    L.append("")

    L.append("### 分组")
    L.append("")
    L.append("| 分组 | 表 | 行数 | 体积 |")
    L.append("|---|---|---:|---:|")
    for gname, gdesc, glist in GROUPS:
        present = [t for t in glist if t in tables]
        if not present:
            continue
        r = sum(tables[t]["rows"] for t in present)
        b = sum(tables[t]["size_bytes"] for t in present)
        L.append(f"| {gname} | {len(present)} 张 | {r:,} | {_fmt_bytes(b)} |")
    L.append("")

    L.append("### 体积 Top 10")
    L.append("")
    L.append("| 表 | 行数 | 体积（含索引） |")
    L.append("|---|---:|---:|")
    for t, v in sorted(tables.items(), key=lambda kv: -kv[1]["size_bytes"])[:10]:
        L.append(f"| `{t}` | {v['rows']:,} | {_fmt_bytes(v['size_bytes'])} |")
    L.append("")

    L.append("### 数据覆盖区间")
    L.append("")
    L.append("| 表 | 日期列 | 最早 | 最晚 | 行数 |")
    L.append("|---|---|---|---|---:|")
    for gname, _d, glist in GROUPS:
        for t in glist:
            v = tables.get(t)
            if not v or not v["span"]:
                continue
            s = v["span"]
            L.append(f"| `{t}` | `{s['column']}` | {s['min']} | {s['max']} | {v['rows']:,} |")
    L.append("")

    L.append("## 二、公共字段约定")
    L.append("")
    L.append("多数采集表共享下面几个字段，逐表不再重复解释：")
    L.append("")
    L.append("| 字段 | 含义 |")
    L.append("|---|---|")
    for k, v in COMMON_COLUMNS.items():
        L.append(f"| `{k}` | {_esc(v)} |")
    L.append("")
    L.append("`biz_key` 不是业务主键的别名，而是**幂等写入用的哈希键**：由代码里的业务字段拼成，"
             "`INSERT ... ON CONFLICT(biz_key) DO UPDATE` 靠它判断「这行是否已存在」。因此它不参与业务查询，"
             "查询走 `code` / `trade_date` 等真实字段上的索引。")
    L.append("")
    L.append("**分层**：ODS（采集原样落库）→ 交易层汇合为 `trade_observation` → DWS（窗口函数算好的宽表）"
             "→ ADS（结果快照）。下游只读上游，采集层不回写汇总表。")
    L.append("")

    L.append("## 三、逐表结构")
    L.append("")
    for gname, gdesc, glist in GROUPS:
        present = [t for t in glist if t in tables]
        if not present:
            continue
        L.append(f"### {gname}")
        L.append("")
        L.append(f"*{gdesc}*")
        L.append("")
        for t in present:
            v = tables[t]
            info = TABLES.get(t, {})
            L.append(f"#### `{t}`")
            L.append("")
            if info.get("purpose"):
                L.append(info["purpose"])
                L.append("")
            pk = [c["name"] for c in v["columns"] if c["pk"]]
            span = v["span"]
            L.append("| 项 | 值 |")
            L.append("|---|---|")
            L.append(f"| 行数 | {v['rows']:,} |")
            L.append(f"| 体积 | {_fmt_bytes(v['size_bytes'])}（含索引） |")
            L.append(f"| 主键 | {', '.join(f'`{c}`' for c in pk) if pk else '—'} |")
            if span:
                L.append(f"| 数据范围 | {span['min']} → {span['max']}（`{span['column']}`） |")
            L.append("")
            if info.get("note"):
                L.append(f"> {info['note']}")
                L.append("")
            L.append("| 字段 | 类型 / 约束 | 说明 |")
            L.append("|---|---|---|")
            for c in v["columns"]:
                desc = info.get("columns", {}).get(c["name"]) or COMMON_COLUMNS.get(c["name"], "")
                L.append(f"| `{c['name']}` | {_type_cell(c, v)} | {_esc(desc)} |")
            L.append("")
            user_idx = [i for i in v["indexes"] if i["origin"] != "pk" and not i["unique"]]
            uniq_idx = [i for i in v["indexes"] if i["unique"] or i["origin"] == "u"]
            if user_idx or uniq_idx:
                L.append("索引：")
                L.append("")
                for i in v["indexes"]:
                    if i["origin"] == "pk":
                        continue
                    cols = ", ".join(f"`{c}`" for c in i["columns"])
                    if i["where"]:
                        kind = "部分索引"
                    elif i["unique"]:
                        kind = "唯一"
                    else:
                        kind = "普通"
                    where = f"，条件 `{_esc(i['where'])}`" if i["where"] else ""
                    note = INDEXES.get(i["name"], "")
                    L.append(f"- `{i['name']}`（{kind}）：{cols}{where}" + (f" —— {note}" if note else ""))
                L.append("")
            trig = [tr for tr in data["triggers"] if tr["tbl_name"] == t]
            if trig:
                L.append("触发器：" + "，".join(f"`{tr['name']}`" for tr in trig))
                L.append("")

    L.append("## 四、触发器")
    L.append("")
    L.append(f"{len(data['triggers'])} 个触发器全部是 AFTER INSERT 型，作用一致：把新增行记进 `new_row_log`。")
    L.append("")
    L.append(TRIGGERS_NOTE)
    L.append("")
    L.append("| 触发器 | 监听表 | 写入的分类 | code 取值 |")
    L.append("|---|---|---|---|")
    cat_map = {"trg_macro_new_row": "宏观", "trg_etf_new_row": "ETF", "trg_index_new_row": "指数",
               "trg_tex_new_row": "交易", "trg_tmargin_new_row": "交易", "trg_tsnap_new_row": "交易",
               "trg_tbreadth_new_row": "交易", "trg_tcongestion_new_row": "交易", "trg_trisk_new_row": "交易"}
    for tr in data["triggers"]:
        name = tr["name"]
        detail = ""
        sql = tr["sql"] or ""
        if "NEW.code" in sql:
            detail = "NEW.code（标的代码）"
        elif "'snapshot'" in sql:
            detail = "`snapshot`（固定字面量）"
        for lit in ("'exchange'", "'margin'", "'breadth'", "'congestion'", "'risk_premium'"):
            if lit in sql:
                detail = f"`{lit.strip(chr(39))}`（固定字面量）"
        L.append(f"| `{name}` | `{tr['tbl_name']}` | {cat_map.get(name, '—')} | {detail} |")
    L.append("")
    L.append("口径影响：`collection_stat.rows` 统计接口返回行数（含覆盖写），"
             "`new_row_log` 只记真实新增。看板「当日净新增」读后者，两者不一致是正常的。")
    L.append("")

    L.append("## 五、运维要点")
    L.append("")
    L.append("| 场景 | 做法 |")
    L.append("|---|---|")
    L.append("| 备份 | `scripts/ops/backup_snapshot.sh`，走 SQLite backup API，自动合并 WAL |")
    L.append("| 恢复 | 停容器 → 删 `-wal`/`-shm` → 覆盖 `.db` → 起容器（见 `backup/导入操作说明.md` 第八节） |")
    L.append("| 分发 | `--dist` 会剔除 `app_user` / `app_session` / `api_timing` / `new_row_log` 并 VACUUM |")
    L.append("| 体积治理 | `VACUUM` 回收空闲页；`api_timing` 只留 3 天；`new_row_log` 与 `interface_run` 可按月归档 |")
    L.append("| 缓存失效 | 改业务数据后 `meta.data_version` 自增，ADS 旧快照自然失效，无需手动清表 |")
    L.append("| 改表结构 | 只允许 `ALTER TABLE ADD COLUMN`（`core.py` 的 `_ensure_column`），不重建表、不删原数据 |")
    L.append("")
    L.append("> 本库不使用外键（`PRAGMA foreign_keys` 关闭），表间关系全靠约定：`app_session.user_id → app_user.id`、"
             "`interface_run.run_id → collection_stat.run_id`、`dws_etf_period.code → dws_etf_code_daily.code`。"
             "删除父行不会级联，清理时要自己保证一致性。")
    L.append("")

    return "\n".join(L)


def main() -> int:
    ap = argparse.ArgumentParser(description="导出 SQLite 表结构与元数据")
    ap.add_argument("--db", default=str(DEFAULT_DB), help="库路径")
    ap.add_argument("--out", default=str(DEFAULT_MD), help="Markdown 输出路径")
    ap.add_argument("--json", default=str(DEFAULT_JSON), help="JSON 快照输出路径")
    ap.add_argument("--json-only", action="store_true", help="只写 JSON 快照")
    ap.add_argument("--stdout", action="store_true", help="输出到标准输出，不写文件")
    args = ap.parse_args()

    db = Path(args.db)
    if not db.exists():
        print(f"库不存在：{db}", file=sys.stderr)
        return 3

    data = collect(db)
    if args.stdout:
        try:
            sys.stdout.write(render_md(data))
        except BrokenPipeError:      # `| head` 提前关闭管道属正常用法
            sys.stdout = open(os.devnull, "w")  # noqa: SIM115 - 进程即将退出
        return 0

    if not args.json_only:
        out = Path(args.out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(render_md(data), encoding="utf-8")
        print(f"已写 {out}（{len(data['tables'])} 表 / {data['index_count']} 索引）")

    if args.json:
        jp = Path(args.json)
        jp.parent.mkdir(parents=True, exist_ok=True)
        jp.write_text(json.dumps(data, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
        print(f"已写 {jp}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
