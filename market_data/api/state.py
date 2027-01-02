"""全局共享状态：配置缓存句柄、日志缓冲、看板常量、安全守卫。最底层，只依赖标准库与配置路径。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations

import itertools
import logging
import threading
from collections import deque
from pathlib import Path

from fastapi import APIRouter, FastAPI

# 业务层依赖（单向，不反向引用上层）
import market_data.security.guard as security_lib
from market_data.task_center import CATEGORY_COLLECT, CATEGORY_PROCESS

router = APIRouter()

# 仓库根目录：本模块位于 market_data/api/ 下，需向上三级定位到项目根，
# 保证 static/、config.json、database/、data/ 等路径始终指向项目根下的真实目录。
BASE_DIR = Path(__file__).resolve().parents[2]


# 可配置的 ETF 分组标签（前端多选枚举，按此顺序归一展示）。
# 「宽基」为看板维度标签，需在标的配置中显式可选：六大宽基指数下全部标的统一打此标签。
ETF_TAG_OPTIONS = ["汇金", "上证50", "沪深300", "中证500", "中证1000", "科创50", "创业板", "黄金", "宽基"]


# 采集数据·日交易 Tab：原始表中文字段名（不在此表的字段原样透传；run_id 显式剔除）。
# 排序在映射前的英文 trade_date 上完成，此处仅用于预览表头展示。
TRADE_RAW_COLUMNS_CN = {
    "biz_key": "业务键",
    "trade_date": "交易日期",
    "sse_amount": "沪市成交额(万亿)",
    "sse_volume": "沪市成交量(手)",
    "sse_float_mv": "沪市流通市值(万亿)",
    "sse_total_mv": "沪市总市值(万亿)",
    "szse_amount": "深市成交额(万亿)",
    "szse_float_mv": "深市流通市值(万亿)",
    "szse_total_mv": "深市总市值(万亿)",
    "a_share_mc": "A股总市值(万亿)",
    "financing_balance": "融资余额(万亿)",
    "securities_balance": "融券余额(万亿)",
    "financing_buy": "融资买入额(万亿)",
    "securities_sell": "融券卖出额(万亿)",
    "margin_ratio": "平均维持担保比例(%)",
    "debt_investors": "有负债投资者数(万名)",
    "collateral_value": "担保物总价值(万亿)",
    "active_investors": "参与交易投资者数(万名)",
    "individual_investors": "个人投资者数(人)",
    "institutional_investors": "机构投资者数(人)",
    "broker_count": "证券公司数(家)",
    "branch_count": "营业部数(家)",
    "code": "代码",
    "name": "名称",
    "pct_change": "涨跌幅(%)",
    "volume": "成交量(手)",
    "amount": "成交额(百万)",
    "last_price": "最新价",
    "up_count": "上涨家数",
    "down_count": "下跌家数",
    "flat_count": "平盘家数",
    "index_code": "指数代码",
    "index_name": "指数名称",
    "roe_ttm": "ROE_TTM(%)",
    "new_high_cnt": "20日新高家数",
    "new_low_cnt": "20日新低家数",
    "new_high60_cnt": "60日新高家数",
    "new_low60_cnt": "60日新低家数",
    "new_high120_cnt": "120日新高家数",
    "new_low120_cnt": "120日新低家数",
    "ma5_above_pct": "5日均线上方占比(%)",
    "ma20_above_pct": "20日均线上方占比(%)",
    "ma60_above_pct": "60日均线上方占比(%)",
    "ma5_above_cnt": "5日均线上方家数(家)",
    "ma20_above_cnt": "20日均线上方家数(家)",
    "ma60_above_cnt": "60日均线上方家数(家)",
    "active_stock_cnt": "当日参与统计股票数(只)",
    "constituent_stock_cnt": "自算成分股总数(只)",
    "dd50_ratio": "回撤超50%占比(%)",
    "dd50_count": "回撤超50%只数(家)",
    "valid_count": "有效样本数(只)",
    "hs300_close": "沪深300收盘(点)",
    "fear_greed": "恐贪指数",
    "close_price": "收盘价",
    "top5_amount_yi": "前5%成交额(万亿)",
    "total_amount_yi": "全A成交额(万亿)",
    "concentration5": "成交集中度前5%(%)",
    "series_code": "序列代码",
    "series_name": "序列名称",
    "risk_premium": "溢价率(%)",
    "ratio": "股债比",
    "close": "对应指数收盘",
    "ma70": "70日均线",
    "avg": "滚动均值",
    "upper1std": "+1σ",
    "lower1std": "-1σ",
    "upper2std": "+2σ",
    "lower2std": "-2σ",
    "cn_1y": "中国国债收益率1年(%)",
    "cn_2y": "中国国债收益率2年(%)",
    "cn_5y": "中国国债收益率5年(%)",
    "cn_10y": "中国国债收益率10年(%)",
    "cn_30y": "中国国债收益率30年(%)",
    "us_1y": "美国国债收益率1年(%)",
    "us_2y": "美国国债收益率2年(%)",
    "us_5y": "美国国债收益率5年(%)",
    "us_10y": "美国国债收益率10年(%)",
    "us_30y": "美国国债收益率30年(%)",
    "variety": "品种",
    "variety_name": "品种名称",
    "spot_code": "基准指数代码",
    "contract": "主力合约",
    "long_oi": "多单量(手)",
    "long_oi_chg": "多单增减(手)",
    "short_oi": "空单量(手)",
    "short_oi_chg": "空单增减(手)",
    "net_position": "净仓位(手)",
    "futures_settle": "期指结算价(点)",
    "spot_close": "基准指数(点)",
    "spot_change": "指数涨跌(点)",
    "basis": "基差(点)",
    "source": "数据来源",
    "collected_at": "采集时间",
}


# 日交易预览金额字段换算除数（原值单位 → 目标单位）：
#   亿元 → 万亿：除以 1e4；元 → 万亿：除以 1e12；
#   全A个股快照成交额 amount：元 → 百万，除以 1e6（单只个股量级用百万更直观）。
# 仅金额类字段换算；成交量(手)、投资者/家数、比例(%)、价格等保持原样。
TRADE_RAW_AMOUNT_DIVISOR = {
    # 亿元
    "sse_amount": 1e4, "sse_float_mv": 1e4, "sse_total_mv": 1e4,
    "a_share_mc": 1e4,
    "financing_balance": 1e4, "securities_balance": 1e4,
    "financing_buy": 1e4, "securities_sell": 1e4, "collateral_value": 1e4,
    "top5_amount_yi": 1e4, "total_amount_yi": 1e4,
    # 元
    "szse_amount": 1e12, "szse_float_mv": 1e12, "szse_total_mv": 1e12,
    "amount": 1e6,  # 全A个股快照成交额：元 → 百万（单只个股量级用百万更直观）
}


# 日交易原始表清单：预览/原始审计/读取接口共用；精确采集与编排采集不使用 a_share_mc
#（A股总市值由交易计算从交易所概况生成，已取消独立采集入口）。
TRADE_RAW_TABLES = ("exchange", "a_share_mc", "margin", "snapshot", "breadth",
                    "congestion", "risk_premium", "bond_yield", "index_futures",
                    "index_roe", "high_low", "ma_stats", "hs300_dd", "fear_greed")


# 日交易预览投资者数量字段换算除数（原值单位 人 → 目标单位 万名）。
# 仅影响展示，原始表与计算宽表仍按「人」存储，不回写。
TRADE_RAW_COUNT_DIVISOR = {"debt_investors": 1e4, "active_investors": 1e4}

# 两融账户表的列名按东方财富「融资融券账户统计」口径逐列对齐（列名 + 单位）。
# 库内金额本来就是亿元，此前错标成「万亿」还额外除了 1e4，导致 22074.79 亿元
# 显示成 2.21；这里直接以亿元原值展示，与源页面数值一致、可逐列核对。
# 投资者数量区分万人与机构家数，避免 849 万个人投资者被读成 849 人。
TRADE_MARGIN_COLUMNS_CN = {
    "trade_date": "日期",
    "financing_balance": "融资余额(亿)",
    "securities_balance": "融券余额(亿)",
    "financing_buy": "融资买入额(亿)",
    "securities_sell": "融券卖出额(亿)",
    "broker_count": "证券公司数量(家)",
    "branch_count": "营业部数量(家)",
    "individual_investors": "个人投资者数量(万名)",
    "institutional_investors": "机构投资者数量(家)",
    "active_investors": "参与交易的投资者数量(万名)",
    "debt_investors": "有融资融券负债的投资者数量(万名)",
    "collateral_value": "担保物总价值(亿)",
    "margin_ratio": "平均维持担保比例",
}

# 两融表里需要保留两位小数的字段（金额/比例/万人），家数为整数原样展示。
TRADE_MARGIN_ROUND2 = (
    "financing_balance", "securities_balance", "financing_buy", "securities_sell",
    "collateral_value", "margin_ratio", "individual_investors",
    "institutional_investors", "active_investors", "debt_investors",
)

app = FastAPI(title="投研大盘数据采集系统", version="1.0")



# ---------------- 全局状态 ----------------
logger = logging.getLogger("market_data.web")
# 与拆分前一致：全局只配置一次根 logger 格式，子 logger 向 root 传播即可。
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                    datefmt="%H:%M:%S")

MAIN_BASE = BASE_DIR  # 采集编排侧沿用的同一根目录（历史名，供监控/采集接口复用）
CONFIG_PATH = BASE_DIR / "config.json"


# ---- 配置内存缓存 -----------------------------------------------------------
# `load_config` 每次都要 open 文件 + json.load，且内部还会 init_schema、
# 读写 ETF/指数配置（多次 SQLite 往返），实测单次 1.08ms。它被几乎每个接口调用，
# 2 核机器上这直接吃掉了大半可用 TPS。
# 以 mtime + size 作为失效依据：配置只在保存时被改写，mtime 必然变化，
# 因此不会有「改了不生效」的问题（测试替换 config 文件同样会改变 mtime）。
_CFG_CACHE: dict[str, object] = {"mtime": None, "size": None, "data": None}

_CFG_LOCK = threading.RLock()


# 全局实时日志：内存环形缓冲 + 文件持久化，供「实时监控」常驻轮询。
# 与 per-job 日志（JobLogHandler，任务结束即固定）互补：跨任务保留最近 10000 行，
# 落盘文件超过 15M 时滚动清理，只留最近 10000 行（仍超限则继续剔除最旧行）。
LIVE_LOG_LIMIT = 10000

LIVE_LOG_MAX_BYTES = 15 * 1024 * 1024

LIVE_LOG_FILE = BASE_DIR / "data" / "live_monitor.log"

_live_logs: deque[dict] = deque(maxlen=LIVE_LOG_LIMIT)

_live_seq = itertools.count(1)

_live_lock = threading.RLock()

_live_loaded = False

_live_file_lines = 0



# 全局安全门面：限流 / 登录防爆破 / 请求校验 / 安全响应头 / 审计。
# 配置从 config.json 的 security 段读取，热更新（改配置后下一次请求即生效）。
_SEC_GUARD = security_lib.SecurityGuard(None)

_SEC_CFG_STAMP: dict[str, object] = {"stamp": None}



# 看板分组接口：按展示内容拆分的只读接口集合。
DASH_GROUP_NAMES = ("meta", "macro", "macro_us", "fund", "etf", "etf_flow",
                    "etf_daily", "etf_daily_day",
                    "trade", "glance", "futures", "breadth", "bond",
                    "valuation", "financing")

# ETF 宽基六大子维度：与 processors.dashboard.ETF_BROAD_SUBDIMS 对齐，
# dim=broad 只回主图+累计图，子维度按需单独取这 2 图。
ETF_BROAD_SUBDIMS = ("hs300", "kc50", "cyb", "sz50", "a500", "a1000")

CRT_DIM_OPTIONS = ("all", "huijin", "gold", "broad") + tuple(
    f"broad-{s}" for s in ETF_BROAD_SUBDIMS)

# 看板快照的「结构版本」已随 ADS 落盘快照一起下线：
# 现在由进程内 SnapshotBook 按 `data_version` 整本替换（market_data/dash_snapshot.py），
# 每次进程启动都会用当前源码重新构建，不存在「代码换了但旧快照还在」的问题，
# 因此不再需要 DASH_GROUP_REV 这类源码指纹。


# 看板接口耗时统计：全部分组接口 + ETF 日明细 + 总览窗口聚合，统一走 api_timing 表。
DASH_TIMING_PATHS = ("/api/dashboard/etf-daily", "/api/dashboard/etf-daily/day",
                     "/api/overview/flow-windows", "/api/overview/market-watch") + tuple(
    f"/api/dashboard/{name}" for name in DASH_GROUP_NAMES)

_CATALOG_CACHE: dict = {"at": 0.0, "data": None}

_CATALOG_TTL_SEC = 120.0



# 监控报表分片别名：前端按视图只取需要的分片，避免首屏拉近 1MB
_MONITOR_SECTIONS = {
    "overview": "运行总览", "failures": "失败明细", "health": "接口健康度",
    "detail": "调用明细", "stats": "采集量统计",
}



# ---------------- 任务编排 ----------------
# 「编排」= 把一次调度拆成有顺序、有失败策略的步骤（stage），由一个编排任务串行执行。
# 与「批任务」的区别：批任务是固定的三段处理，编排可以选步骤、改顺序、定失败策略，
# 且每步的状态单独落库（task_run.steps），在任务详情里能看出卡在哪一步。
FLOW_STAGES: dict[str, dict] = {
    "collect": {
        "name": "数据采集", "category": CATEGORY_COLLECT,
        "desc": "按采集范围抓取宏观 / ETF / 指数与交易原始数据（full/trade 含交易），按业务键幂等写库",
    },
    "derived": {
        "name": "宏观指标重算", "category": CATEGORY_PROCESS,
        "desc": "由原始宏观观测推导宏观指标（依赖采集结果）",
    },
    "trade": {
        "name": "交易指标重算", "category": CATEGORY_PROCESS,
        "desc": "由交易原始数据计算 11 项衍生指标",
    },
    "dw": {
        "name": "数仓分层重建", "category": CATEGORY_PROCESS,
        "desc": "刷新 DWS 明细汇总层与 ADS 看板快照",
    },
}


# 编排模板：顺序即执行顺序
PIPELINE_PRESETS: dict[str, list[str]] = {
    "collect_process": ["collect", "derived", "trade", "dw"],
    "collect_only": ["collect"],
    "process_only": ["derived", "trade", "dw"],
    "custom": [],
}

PIPELINE_LABELS = {
    "collect_process": "采集 + 处理（推荐）",
    "collect_only": "仅采集",
    "process_only": "仅数据处理",
    "custom": "自定义编排",
}

ON_ERROR_VALUES = ("stop", "continue")

# 采集范围（任务调度 run_type）：只约束宏观/ETF/指数三类采集；
# 交易采集在编排里由独立步骤 collect_trade 承担，是否执行由范围决定：
# full/trade 采交易，macro/etf/index 不采交易。
RUN_TYPES = ("full", "macro", "etf", "index", "trade")


