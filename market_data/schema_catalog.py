"""表结构与元数据的释义词典（单一真相源）。

三处消费方必须共用这一份，否则释义会漂移：

- ``scripts/ops/dump_schema.py`` 生成 ``docs/数据字典.md``
- ``market_data/processors/assets.py`` 支撑「数据资产」模块的表/指标/质量三个视图
- 未来的导出、巡检脚本

这里只放**不随数据变化**的东西：分组、表用途、字段含义、索引用途。
行数、体积、数据范围一律现场从库里取，不要在常量里硬编码。

模块本身零依赖（不 import 任何三方库），因此备份脚本、裸机救援环境都能直接引用。
"""

from __future__ import annotations

# 日期列探测顺序：第一个命中的列作为该表的数据覆盖区间
DATE_COLUMNS = ("trade_date", "date", "run_date", "req_date", "period_start",
                "queued_at", "export_ts", "created_at", "updated_at", "built_at")

# ---------------------------------------------------------------- 分组
# key 供前端与接口使用（稳定标识），name/desc 面向人读。
GROUPS: list[dict] = [
    {
        "key": "ods",
        "name": "采集观测层（ODS）",
        "desc": "按业务代码 + 日期落库的原始观测值，唯一来源是外部接口；不做二次计算。",
        "tables": ["macro_observation", "etf_observation", "index_observation"],
    },
    {
        "key": "trade",
        "name": "交易数据层",
        "desc": "交易所口径的日频交易指标，与采集观测层同为一手数据；trade_observation 是按交易日汇合的宽表。",
        "tables": [
            "trade_exchange_raw", "trade_a_share_mc_raw", "trade_margin_raw", "trade_snapshot_raw",
            "trade_breadth_raw", "trade_congestion_raw", "trade_risk_premium_raw",
            "trade_risk_premium_percentile",
            "trade_bond_yield_raw", "trade_index_futures_raw",
            "trade_index_futures_contract_raw", "trade_index_roe_raw", "trade_high_low_raw",
            "trade_ma_stats_raw", "trade_hs300_dd_raw", "trade_fear_greed_raw",
            "trade_observation",
        ],
    },
    {
        "key": "manual",
        "name": "人工维护层",
        "desc": "通过 Excel 模板人工导入的业务数据，唯一来源是上传的模板文件；不参与自动采集与派生计算。",
        "tables": ["financing_return_observation"],
    },
    {
        "key": "derived",
        "name": "宏观指标层",
        "desc": "由宏观原始值按公式算出的宏观指标，与采集值分表存放，互不覆盖。",
        "tables": ["derived_indicator"],
    },
    {
        "key": "dws",
        "name": "数仓汇总层（DWS）",
        "desc": "ETL 阶段用窗口函数算好的宽表；看板只按窗口取数，不再把全表读进 pandas 逐行 shift。",
        "tables": ["dws_etf_code_daily", "dws_etf_period"],
    },
    {
        "key": "ads",
        "name": "应用层（ADS）",
        "desc": "看板结果快照缓存，按参数签名 + 数据版本失效。",
        "tables": ["ads_dashboard_snapshot"],
    },
    {
        "key": "ops",
        "name": "运维与监控",
        "desc": "采集留痕、接口耗时、任务执行、导出记录、新增行流水。属于可清理的运行数据。",
        "tables": [
            "interface_run", "collection_stat", "new_row_log", "api_timing",
            "task_run", "export_log",
        ],
    },
    {
        "key": "config",
        "name": "配置与调度",
        "desc": "键值配置与定时任务清单，是运行行为的真相源；不随代码发布覆盖。",
        "tables": ["meta", "scheduler_config", "scheduled_task", "etf_config", "index_config"],
    },
    {
        "key": "auth",
        "name": "权限与会话",
        "desc": "账号与登录令牌，与业务数据同库；密码只存 PBKDF2 派生值。",
        "tables": ["app_user", "app_session"],
    },
]

# 分层语义：前端「数据资产」用不同底色区分业务数据与运行数据
GROUP_KIND = {
    "ods": "business", "trade": "business", "manual": "business", "derived": "business",
    "dws": "business", "ads": "business",
    "ops": "runtime", "config": "runtime", "auth": "runtime",
}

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
        "purpose": "指数日频行情，一行一个「指数 × 交易日」；含 A 股指数、COMEX 黄金（990001，外盘期货 GC，价格单位美元/盎司）与美元指数（990002，东财全球指数 UDI，单位点），均按「指数」分类采集，与指数共用本表。",
        "columns": {
            "code": "指数代码，如 `000300`、`000905`；COMEX 黄金为 `990001`，美元指数为 `990002`",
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
    "financing_return_observation": {
        "purpose": "融资回报年度指标明细（人工导入模板 `00_数据导入模板` 长表，页面也可按年度维护），一行一个「年份 × 指标分类 × 指标名称」；数据源为人工上传的 Excel 模板与页面手工维护。",
        "note": "年份保留模板原文（如 `2026*` 为初步值），`year` / `is_preliminary` 为可排序派生列；合计行（如 `10年合计(16-25)`）不入库。增量导入按 `biz_key` 覆盖同键行、保留文件里没有的旧行；页面按 5 张表（市场总量 / 定增明细 / 分红明细 / 回购及用途 / 减持明细）透视展示，支持新增年度、编辑指标、按表范围删除年度行（明细表仅移除本表展示的指标、其它表不受影响，市场总量=整年全部指标；各表不显示本表无数据的全空年度行）；融资规模（IPO募资+定增募资）、回报规模（分红总额+注销式回购）、净流入（分红总额+注销式回购-(IPO募资+定增募资+大股东减持规模+股权激励等回购)，正红负绿）与减持明细的同比%由透视时自动计算，不落库；回购及用途表的注销占比%列单独强调；`减持占股权融资` 模板为「—」时按空值入库。",
        "columns": {
            "year_label": "模板「年份」原文：如 `2016`、`2026*`",
            "year": "可排序年份（整数）",
            "is_preliminary": "是否初步值：`1`=模板带 `*` 的年份（如 `2026*`），否则 `0`",
            "indicator_category": "指标分类：`IPO` / `定增` / `分红` / `回购及用途` / `减持`（旧 `回购`/`回购用途` 启动时自动归一为 `回购及用途`）",
            "indicator_name": "指标名称（模板 18 项指标之一）",
            "value": "指标数值；百分比按模板原值存 0–100（如 `90.8` 表示 90.8%）",
            "unit": "单位：`家` / `家次` / `亿元` / `%`",
            "caliber_note": "口径备注（模板列，可为空）",
            "sort_order": "模板年度内指标顺序（用于明细表默认排序）",
            "source_file": "导入来源文件名",
            "updated_at": "最近一次导入时间",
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
    "trade_a_share_mc_raw": {
        "purpose": "A股总市值（沪深，原始保护表）：按交易日采集，沪市市价总值（亿元）+ 深市总市值（元）换算合计 a_share_mc（亿元）；替代原宏观月度 A_SHARE_MC，月末值供 A股总市值/M2 与巴菲特指标派生。",
        "columns": {
            "trade_date": "交易日",
            "sse_total_mv": "沪市市价总值（亿元，接口原值）",
            "szse_total_mv": "深市总市值（元，接口原值）",
            "a_share_mc": "A股总市值(沪深)（亿元）= sse_total_mv + szse_total_mv/1e8",
            "source": "数据源",
            "collected_at": "采集时间",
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
        "purpose": "个股当日快照：涨跌幅、成交额、最新价。仅正常交易个股，用于当日市场结构分析。",
        "note": "历史深度有限（仅近期交易日），由 18:00 的独立定时任务以 `today` 窗口采集；采集时剔除停牌（成交量缺失或<=0）与退市（名称含退市/以退结尾）个股，历史补数代码池同步剔除退市代码。",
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
        "purpose": "权益溢价与指数估值（35 序列）：权益溢价 11 序列（万得全A / 沪深300 × 风险溢价(FED差值) / "
                   "股息溢价 + 中证红利 × 风险溢价率 / 股息率 / 股息溢价率 + 决策派生 sh_fed / kc50_fed / "
                   "cyb_fed / csi500_fed）+ 指数 PE 12 序列（科创50 / 创业板指 / 上证指数 / 科创综指 / 中证500 / "
                   "中证1000 / 中证2000 / 纳斯达克100 / 标普500 / 沪深300 / 中证红利 / 万得全A）+ "
                   "指数 PB 12 序列（与指数 PE 同一指数清单）；含指标值、股债比、指数收盘与滚动统计。一行 = 交易日 × 序列。",
        "note": "权益溢价 6 个采集序列：沪深300/万得全A 4 序列来自韭圈儿/投研工作台 equity-bond 接口"
                "（tab=fed 或 dividend，code=881001.WI 或 000300.SH）；中证红利风险溢价率/股息率 2 序列"
                "来自指数估值接口（code=000922.CSI，metric=premium_diff / xilv，源历史约 2016-12-21 起）；"
                "csi_dividend（中证红利股息溢价率）由数据处理阶段派生：当日股息率 − 当日 cn_10y，"
                "幂等写入本表（source 标注派生）。指数 PE 12 序列来自同一指数估值接口（metric=pe，"
                "code=标的指数代码，years2=10），指数 PB 12 序列来自同一接口（metric=pb，同一指数清单）；"
                "risk_premium 存 PE/PB 倍数（单位倍）、close 存对应指数收盘、ratio 留空。"
                "百分位不采集源接口 latest.percentile，由数据处理阶段自行计算 "
                "35 序列 × 6 窗口写入 trade_risk_premium_percentile。"
                "决策派生 ERP：1/PE_TTM − cn_10y（仅 PE_TTM>0 有效；负 PE 跳过不计入分位）。",
        "columns": {
            "trade_date": "交易日",
            "series_code": "序列代码：hs300_fed / wind_a_fed / hs300_dividend / wind_a_dividend / "
                           "csi_dividend_fed / csi_dividend_yield / csi_dividend（派生）/ "
                           "sh_fed / kc50_fed / cyb_fed / csi500_fed（决策派生 ERP）/ "
                           "pe_kc50 / pe_cyb / pe_sh / pe_kczz / pe_csi500 / pe_csi1000 / pe_csi2000 / pe_hs300 / pe_zzhl / "
                           "pe_ndx / pe_spx / pe_wind_a（指数 PE）/ "
                           "pb_kc50 / pb_cyb / pb_sh / pb_kczz / pb_csi500 / pb_csi1000 / pb_csi2000 / pb_hs300 / pb_zzhl / "
                           "pb_ndx / pb_spx / pb_wind_a（指数 PB）",
            "series_name": "序列名称",
            "risk_premium": "指标数值：权益溢价 11 序列为 %（前 4 序列为溢价率；csi_dividend_fed 为风险溢价率、"
                            "csi_dividend_yield 为股息率、csi_dividend 为派生股息溢价率、4 条 *_fed 为派生 FED ERP）；"
                            "指数 PE 12 序列为 PE(TTM) 倍数（倍）；指数 PB 12 序列为 PB 倍数（倍）",
            "ratio": "股债比（(1/PE 或股息率) ÷ 10 年期国债收益率；中证红利指数估值与指数 PE/PB 接口不返回）",
            "close": "对应指数收盘（万得全A / 沪深300 / 中证红利 / 12 个指数 PE/PB 标的）",
            "ma70": "70 日均线",
            "avg": "溢价率滚动均值（5 年）",
            "upper1std": "+1 倍标准差上轨",
            "lower1std": "−1 倍标准差下轨",
            "upper2std": "+2 倍标准差上轨",
            "lower2std": "−2 倍标准差下轨",
        },
    },
    "trade_risk_premium_percentile": {
        "purpose": "权益溢价与指数估值 百分位（派生表）：35 序列（权益溢价 11 + 指数 PE 12 + 指数 PB 12）× 6 窗口"
                   "（近半年 / 近1年 / 近3年 / 近5年 / 近10年 / 全部）逐日历史百分位与样本数，"
                   "由数据处理阶段自行计算。",
        "note": "百分位 =（窗口内低于当日值天数 + 0.5×等于当日值天数）÷ 窗口有效样本天数 ×100，"
                "只使用截至当日的历史（无未来数据）；近半年按自然月回推，窗口历史不足按已有样本计算；"
                "数据可全量重建，不随原始采集清理删除。",
        "columns": {
            "trade_date": "交易日",
            "series_code": "序列代码（同原始表）",
            "series_name": "序列名称",
            "value": "当日指标值（快照，便于核对；权益溢价序列为 %，指数 PE 序列为 倍）",
            "pct_6m": "近半年百分位（自然月回推 6 个月）",
            "pct_1y": "近1年百分位",
            "pct_3y": "近3年百分位",
            "pct_5y": "近5年百分位",
            "pct_10y": "近10年百分位",
            "pct_all": "全部历史百分位（自序列首日）",
            "n_6m": "近半年窗口有效样本天数",
            "n_1y": "近1年窗口有效样本天数",
            "n_3y": "近3年窗口有效样本天数",
            "n_5y": "近5年窗口有效样本天数",
            "n_10y": "近10年窗口有效样本天数",
            "n_all": "全部历史有效样本天数",
        },
    },
    "trade_index_roe_raw": {
        "purpose": "指数 ROE_TTM（日频，保护表）：韭圈儿指数估值 metric=roe，上证/沪深300/科创50/创业板指/中证红利/中证500/科创综指/中证1000/中证2000/纳斯达克100/标普500 十一指数按交易日落库（万得全A 不采 ROE）。",
        "note": "仅保留 ROE_TTM 指标，由日交易源 index_roe 采集，幂等 upsert，永不自动清理；"
                "数据预览「估值（指数ROE）」按交易日透视为 11 列宽表（一行一交易日），"
                "逐指数长表仍可由 /api/trade/raw?table=index_roe 读取。",
        "columns": {
            "trade_date": "交易日 `YYYY-MM-DD`",
            "index_code": "指数短码（sh/hs300/kc50/cyb/zzhl/zz500/kczz/zz1000/zz2000/ndx/spx）",
            "index_name": "指数中文名称",
            "roe_ttm": "ROE（TTM，%）",
            "source": "数据来源",
            "collected_at": "采集时间",
        },
    },
    "trade_high_low_raw": {
        "purpose": "20/60/120日新高/新低家数（日频，保护表）：乐咕乐股新高新低统计，按交易日一行。",
        "note": "保留 20/60/120 日新高与新低家数，由日交易源 high_low 采集（按时间分界：早于最新交易日往前30自然日走乐咕接口，近30自然日走全A快照样本+腾讯前复权日K自算；已采集且字段完整的乐咕历史行保留；乐咕与自算失败原因均写入任务结果、日志与监控），幂等 upsert，永不自动清理。",
        "columns": {
            "trade_date": "交易日 `YYYY-MM-DD`",
            "new_high_cnt": "20 日新高家数（家）",
            "new_low_cnt": "20 日新低家数（家）",
            "new_high60_cnt": "60 日新高家数（家）",
            "new_low60_cnt": "60 日新低家数（家）",
            "new_high120_cnt": "120 日新高家数（家）",
            "new_low120_cnt": "120 日新低家数（家）",
            "source": "数据来源",
            "collected_at": "采集时间",
        },
    },
    "trade_ma_stats_raw": {
        "purpose": "5/20/60日均线统计（日频，保护表）：全部A股收盘价高于5/20/60日均线的股票数量占比，按交易日一行。",
        "note": "保留全部A股 5/20/60 日均线上方占比（0~100%，保留一位小数），由日交易源 ma_stats 采集（按时间分界：早于最新交易日往前30自然日走乐咕 get-ma-statistics，近30自然日走全A快照样本+腾讯前复权日K自算；已采集且字段完整的乐咕历史行保留；乐咕与自算失败原因均写入任务结果、日志与监控），幂等 upsert，永不自动清理。自算行同时记录高于 5/20/60 日均线的股票家数（占比分子）、当日参与统计股票数（三窗口统一分母）与自算有效成分股总数；乐咕历史行（2022-11-14 ~ 2026-11-24）的这些数量列已用全A快照（2026-11-24 股票池+区间内退市代码）与腾讯前复权日K自算回溯补齐，占比仍保留乐咕原值。",
        "columns": {
            "trade_date": "交易日 `YYYY-MM-DD`",
            "ma5_above_pct": "收盘价高于5日均线股票占比（%，保留一位小数）",
            "ma20_above_pct": "收盘价高于20日均线股票占比（%，保留一位小数）",
            "ma60_above_pct": "收盘价高于60日均线股票占比（%，保留一位小数）",
            "ma5_above_cnt": "5日均线上方家数（当日有成交且收盘价严格高于5日均线的股票数，占比分子；仅自算行有值）",
            "ma20_above_cnt": "20日均线上方家数（当日有成交且收盘价严格高于20日均线的股票数，占比分子；仅自算行有值）",
            "ma60_above_cnt": "60日均线上方家数（当日有成交且收盘价严格高于60日均线的股票数，占比分子；仅自算行有值）",
            "active_stock_cnt": "当日参与统计股票数（当日有成交、计入占比分母的股票数；仅自算行有值）",
            "constituent_stock_cnt": "自算有效成分股总数（当日自算实际参与计算的股票数；仅自算行有值）",
            "source": "数据来源",
            "collected_at": "采集时间",
        },
    },
    "trade_fear_greed_raw": {
        "purpose": "恐贪指数（日频，0~100）：韭圈儿投研工作台 funddb.cn 恐贪指数；只采集恐贪指数本身。",
        "note": "来源 https://ai2.jiucaishuo.com/api/fear-greed 的 history（2020-08-03 起日频）。"
                "仅取 value 一列，不采集 5 个构成因子、不采集上证指数收盘字段；"
                "数值 0~100，越低越恐惧、越高越贪婪，50 为多空中立；"
                "情绪五档（0~10 极度恐惧 / 10~30 恐惧 / 30~70 中立 / 70~90 贪婪 / 90~100 极度贪婪）"
                "由展示层按阈值派生，不落库。首次采集库内为空时自动回填全部历史，之后按所选区间增量采集；"
                "幂等 upsert，永不自动清理。",
        "columns": {
            "trade_date": "交易日 `YYYY-MM-DD`",
            "fear_greed": "恐贪指数（0~100）",
            "source": "数据来源",
            "collected_at": "采集时间",
        },
    },
    "trade_hs300_dd_raw": {
        "purpose": "沪深300回撤超50%占比（日频，保护表）：沪深300成分股中当日后复权收盘较最近250个交易日最高收盘回撤超过50%的只数占比，并记沪深300指数收盘。",
        "note": "乐咕 get-drawdown-breadth 有效历史直接落库；非VIP遮罩的最近100个交易日占比用当前沪深300成分（中证官网 000300cons.xls）+腾讯前复权日K自算补齐（回撤比例在前/后复权下按常数缩放、等价；停牌与上市不满250交易日剔除；自算与乐咕存在当前成分近似 point-in-time 偏差）；已采集且字段完整的乐咕历史行保留；失败原因写入任务结果、日志与监控 trade.hs300_dd，幂等 upsert，永不自动清理。",
        "columns": {
            "trade_date": "交易日 `YYYY-MM-DD`",
            "dd50_ratio": "回撤超50%占比（0~100%，保留两位小数；分子 dd50_count ÷ 分母 valid_count × 100）",
            "dd50_count": "回撤超50%只数（家，占比分子）",
            "valid_count": "有效样本数（只，占比分母；剔除停牌与上市不满250交易日）",
            "hs300_close": "沪深300指数当日收盘（点）",
            "source": "数据来源",
            "collected_at": "采集时间",
        },
    },
    "trade_bond_yield_raw": {
        "purpose": "中美国债收益率：两国各 1/2/5/10/30 年期。",
        "note": "三个数据源按交易日合并为一行，缺失期限留 NULL，不做跨日插值或回填；"
                "中国 2 年期与美债 2 年期由东财接口（bond_zh_us_yield_em）提供（中债曲线无 2 年列）。",
        "columns": {
            "trade_date": "交易日",
            "cn_1y": "中国 1 年期 %",
            "cn_2y": "中国 2 年期 %",
            "cn_5y": "中国 5 年期 %",
            "cn_10y": "中国 10 年期 %",
            "cn_30y": "中国 30 年期 %",
            "us_1y": "美国 1 年期 %",
            "us_2y": "美国 2 年期 %",
            "us_5y": "美国 5 年期 %",
            "us_10y": "美国 10 年期 %",
            "us_30y": "美国 30 年期 %",
        },
    },
    "trade_index_futures_raw": {
        "purpose": "股指期货持仓与基差：中金所会员持仓排名（前20名会员合计，rank=999）"
                   "+ 中金所期指日行情结算价 + 新浪基准指数（akshare 封装），"
                   "IF 沪深300 / IH 上证50 / IC 中证500 / IM 中证1000 四品种，"
                   "一行一个「品种 × 交易日」（主力合约）。",
        "note": "持仓为前20名会员合计（非全市场总持仓），当日交割合约持仓归零体现为 0；"
                "净仓位 = 多单量 − 空单量（正净多/负净空），基差 = 基准指数收盘 − 期指结算价"
                "（正数=期货贴水），指数涨跌 = 当日收盘 − 前一交易日收盘；"
                "合约取主力合约：按东方财富主力连续切换规则（收盘后判断、次日生效；"
                "成交量与持仓量同为最大，或当前主力失去双量最大时，中金所品种切换到"
                "成交量最大合约），换月自动切换，不再固定取当月合约。",
        "columns": {
            "trade_date": "交易日 YYYY-MM-DD",
            "variety": "品种代码：IF / IH / IC / IM",
            "variety_name": "品种名称（如 沪深300股指期货）",
            "spot_code": "基准指数代码（000300 / 000016 / 000905 / 000852）",
            "contract": "主力合约代码（如 IF2612，按东财主力连续规则切换）",
            "long_oi": "多单量（手，前20会员合计）",
            "long_oi_chg": "多单增减（手）",
            "short_oi": "空单量（手，前20会员合计）",
            "short_oi_chg": "空单增减（手）",
            "net_position": "净仓位（手）= 多单量 − 空单量（正净多/负净空）",
            "futures_settle": "期指结算价（点，中金所主力合约 settle）",
            "spot_close": "基准指数收盘（点）",
            "spot_change": "指数涨跌（点）= 当日收盘 − 前一交易日收盘",
            "basis": "基差（点）= 基准指数收盘 − 期指结算价（正=期货贴水）",
        },
    },
    "trade_index_futures_contract_raw": {
        "purpose": "股指期货全合约每日汇总：中金所会员持仓排名（前20名会员合计，rank=999）"
                   "+ 中金所期指日行情结算价 + 新浪基准指数，"
                   "一行一个「合约 × 交易日」（biz_key = 合约_YYYYMMDD，如 IF2612_20260917）。",
        "note": "同一批次与主力表 trade_index_futures_raw 一并写入（不新增采集源/监控键）；"
                "列口径与主力表一致，但覆盖当日全部挂牌合约。看板「当前主力单合约」视图取当前主力合约"
                "在本表的完整生命周期历史（单一合约无换月跳变）；「滚动主力」视图仍读主力表。"
                "本表不挂 new_row_log 触发器，不计入当日净新增。",
        "columns": {
            "trade_date": "交易日 YYYY-MM-DD",
            "variety": "品种代码：IF / IH / IC / IM",
            "variety_name": "品种名称（如 沪深300股指期货）",
            "spot_code": "基准指数代码（000300 / 000016 / 000905 / 000852）",
            "contract": "合约代码（如 IF2612，全部挂牌合约）",
            "long_oi": "多单量（手，前20会员合计）",
            "long_oi_chg": "多单增减（手）",
            "short_oi": "空单量（手，前20会员合计）",
            "short_oi_chg": "空单增减（手）",
            "net_position": "净仓位（手）= 多单量 − 空单量（正净多/负净空）",
            "futures_settle": "期指结算价（点，中金所日行情 settle）",
            "spot_close": "基准指数收盘（点）",
            "spot_change": "指数涨跌（点）= 当日收盘 − 前一交易日收盘",
            "basis": "基差（点）= 基准指数收盘 − 期指结算价（正=期货贴水）",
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
            "turnover_rate": "自由流通换手率 % = 全A成交额 ÷（沪流通市值 + 深流通市值÷1e8）×100%",
            "debt_investors": "有负债的投资者数",
            "active_investors": "参与交易的投资者数",
            "cn_1y": "中国 1 年期国债 %",
            "cn_2y": "中国 2 年期国债 %",
            "cn_5y": "中国 5 年期国债 %",
            "cn_10y": "中国 10 年期国债 %",
            "cn_30y": "中国 30 年期国债 %",
            "us_1y": "美国 1 年期国债 %",
            "us_2y": "美国 2 年期国债 %",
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
        "purpose": "宏观指标（派生计算）：由宏观原始值（及国债收益率）按公式算出（如 PMI 分项差、剪刀差、巴菲特指标、中美实际利率），一行一个「指标 × 统计期」。",
        "note": "与 `macro_observation` 分开存放，采集值不会被派生结果覆盖；`formula` 保留可追溯的计算式；D 组辅助宏观（巴菲特指标 / 中国实际利率 / 美国实际利率）v3.5 起改为按交易日逐日计算（`date=YYYY-MM-DD`），GDP_TTM/CPI/美国CPI 取截至当月最近一期，仅展示解释不参与四票。",
        "columns": {
            "code": "指标代码",
            "name": "指标名称",
            "date": "统计期：月度指标 `YYYY-MM`；D 组辅助宏观日频为交易日 `YYYY-MM-DD`",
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
        "purpose": "【历史遗留】原「按参数签名 + 数据版本落盘缓存整份图表 payload」的表，已于 2026-12-08 下线。",
        "note": "看板快照改为进程内 SnapshotBook（按 data_version 整本替换，不落盘），本表已无任何读写路径；"
                "表结构保留仅为兼容旧库，可随时 DROP。",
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
    "idx_trisk_series_date": "按序列 + 交易日取时间序列",
    "uq_trisk_series_date": "序列 + 交易日唯一约束（一行一个交易日 × 一个序列）",
    "uq_tpct_series_date": "权益溢价百分位：序列 + 交易日唯一约束",
    "idx_tpct_date": "权益溢价百分位：按交易日倒序",
    "idx_tbond_date": "按交易日倒序",
    "idx_tif_date": "按交易日倒序 + 品种过滤（股指期货持仓与基差）",
    "idx_tifc_contract_date": "按合约取完整历史时间序列（当前主力单合约视图）",
    "idx_tifc_date": "按交易日倒序 + 品种过滤（全合约表）",
    "idx_tobs_date": "按交易日倒序（看板与导出主查询）",
    "uq_financing_natural": "年份原文 + 指标分类 + 指标名称 唯一约束（防止重复明细）",
    "idx_financing_year_cat": "按年份 + 指标分类筛选与排序",
    "idx_financing_name": "按指标名称/关键词筛选",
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

TRIGGER_NOTE = ("AFTER INSERT 时向 `new_row_log` 写一条流水，记录真实新增。"
                "幂等 upsert 命中已有行时走 UPDATE 分支，不触发，因此不会被算成新增。")

# 交易源 code → 中文名，与采集器 catalog 的 code 保持一致。
# 放这里而不是 import collectors：那个包会连带 requests / akshare，
# 让「数据资产」接口和单元测试都被三方依赖绑住。
TRADE_SOURCE_NAMES = {
    "exchange": "交易所成交",
    "margin": "两融数据",
    "snapshot": "个股快照",
    "breadth": "涨跌家数",
    "congestion": "成交集中度",
    "risk_premium": "权益溢价",
    "bond_yield": "国债收益率",
    "index_futures": "股指期货持仓与基差",
    "a_share_mc": "A股总市值",
    "index_roe": "指数ROE_TTM",
    "high_low": "20/60/120日新高新低",
    "ma_stats": "5/20/60日均线统计",
    "hs300_dd": "沪深300回撤超50%占比",
    "fear_greed": "恐贪指数",
}

# 采集指标「交易各源覆盖」的表清单与展示顺序：宽表在前，源表按业务顺序。
# 显式列出而不是从 QUALITY_CHECKS 推导——质检清单只收录有质量要求的表，
# 个股快照这种「历史短、18:00 单独采集」的表当初没进质检，
# 跟着推导就会漏统计（页面上写着 8 张，实际只出 7 行）。
TRADE_SOURCE_TABLES = [
    "trade_observation",
    "trade_exchange_raw",
    "trade_a_share_mc_raw",
    "trade_margin_raw",
    "trade_snapshot_raw",
    "trade_breadth_raw",
    "trade_congestion_raw",
    "trade_risk_premium_raw",
    "trade_bond_yield_raw",
    "trade_index_futures_raw",
    "trade_index_roe_raw",
    "trade_high_low_raw",
    "trade_ma_stats_raw",
    "trade_hs300_dd_raw",
    "trade_fear_greed_raw",
]

# ---------------------------------------------------------------- 质量检查口径
# 数据质量模块按这张表检查：每项声明「哪张表、哪个日期列、哪些关键列」，
# 新鲜度 / 完整性 / 连续性全部由它驱动，不在 processor 里散落硬编码。
QUALITY_CHECKS: list[dict] = [
    # 日频业务表：检查新鲜度 + 关键列空值率
    {"table": "etf_observation", "date_col": "trade_date", "label": "ETF 日频",
     "keys": ["shares", "nav", "market_cap"], "freq": "daily"},
    {"table": "index_observation", "date_col": "trade_date", "label": "指数日线",
     "keys": ["close"], "freq": "daily"},
    {"table": "trade_observation", "date_col": "trade_date", "label": "交易宽表",
     "keys": ["total_amount", "concentration5", "cn_10y", "risk_premium"], "freq": "daily"},
    {"table": "trade_bond_yield_raw", "date_col": "trade_date", "label": "国债收益率",
     "keys": ["cn_10y", "us_10y"], "freq": "daily"},
    # 股指期货持仓与基差：四品种每个交易日 4 行，历史自 2024-01-01 回补。
    {"table": "trade_index_futures_raw", "date_col": "trade_date", "label": "股指期货持仓与基差",
     "keys": ["long_oi", "short_oi", "net_position", "futures_settle", "basis"],
     "freq": "daily", "since": "2024-01-01"},
    {"table": "trade_margin_raw", "date_col": "trade_date", "label": "两融数据",
     "keys": ["financing_balance", "margin_ratio"], "freq": "daily_t1"},
    # 个股快照：18:00 独立任务按 today 窗口采集，历史深度有限。
    # `since` = 该表开始纳入采集的日期，完整性与连续性的窗口不早于它——
    # 用「表内最早数据日」代替不行：那样会把「首日漏采」也当成入库前空白放过去。
    {"table": "trade_snapshot_raw", "date_col": "trade_date", "label": "个股快照",
     "keys": ["amount", "pct_change"], "freq": "daily", "since": "2026-11-24"},
    {"table": "trade_exchange_raw", "date_col": "trade_date", "label": "交易所成交",
     "keys": ["sse_amount", "szse_amount"], "freq": "daily"},
    {"table": "trade_a_share_mc_raw", "date_col": "trade_date", "label": "A股总市值",
     "keys": ["a_share_mc"], "freq": "daily", "since": "2021-12-27"},
    {"table": "trade_breadth_raw", "date_col": "trade_date", "label": "涨跌家数",
     "keys": ["up_count", "down_count"], "freq": "daily"},
    {"table": "trade_congestion_raw", "date_col": "trade_date", "label": "成交集中度",
     "keys": ["concentration5"], "freq": "daily"},
    {"table": "trade_risk_premium_raw", "date_col": "trade_date", "label": "权益溢价",
     "keys": ["risk_premium"], "freq": "daily"},
    {"table": "trade_risk_premium_percentile", "date_col": "trade_date", "label": "权益溢价百分位",
     "keys": ["value", "pct_all"], "freq": "daily"},
    {"table": "dws_etf_code_daily", "date_col": "trade_date", "label": "ETF 宽表（DWS）",
     "keys": ["shares", "net_inflow"], "freq": "daily"},
    # 月频
    {"table": "macro_observation", "date_col": "date", "label": "宏观月度",
     "keys": ["value"], "freq": "monthly"},
    {"table": "derived_indicator", "date_col": "date", "label": "宏观指标（派生）",
     "keys": ["value"], "freq": "monthly"},
]

# 一致性对账：两侧行数、日期集合或版本水位应当吻合
CONSISTENCY_CHECKS: list[dict] = [
    {"left": "dws_etf_code_daily", "right": "etf_observation", "mode": "row_count",
     "label": "ETF 宽表与源表行数一致"},
    {"left": "trade_observation", "right": "trade_exchange_raw", "mode": "date_cover",
     "label": "交易宽表覆盖交易所全部交易日"},
]
