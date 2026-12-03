"""全局共享状态：配置缓存句柄、日志缓冲、看板常量、安全守卫。最底层，只依赖标准库与配置路径。

由根目录 web_app.py 的对应部分演进而来。路由通过 ``router`` 挂到主应用；
``web_app`` 门面保留同名符号，测试与外部引用不受影响。
"""
from __future__ import annotations

import importlib
import sys

import itertools
import json
import logging
import mimetypes
import os
import shutil
import tempfile
import threading
import time
import uuid
from collections import deque
from datetime import datetime, timedelta
from pathlib import Path

import pandas as pd
from fastapi import APIRouter, FastAPI, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.concurrency import run_in_threadpool

# 业务层依赖（单向，不反向引用上层）
import storage
import dash_cache
import security as security_lib
from auth import *  # noqa: F401,F403  账号库：会话解析等
import auth
from task_center import (
    CATEGORY_COLLECT, CATEGORY_PROCESS, TaskCancelled, TaskCenter, TaskSpec,
)
from ..processors import trade as trade_calc
from exporter import export_etf, export_full, export_index, export_macro, export_monitor
from monitor import Monitor, format_failure_detail
from ..collectors.macro import catalog as macro_catalog
from ..collectors.etf import get_fund_name_map
from ..collectors.index import catalog as index_catalog
from ..collectors.trade_calendar import last_completed_trade_day, last_completed_trade_day_n
from ..processors.derived import compute_derived
from ..processors.dashboard import (
    BOND_TERMS, DEFAULT_BOND_TERMS, ETF_DAILY_DIM_TAGS,
    build_bond_charts, build_etf_charts, build_etf_daily_detail,
    build_fund_charts, build_macro_charts, build_overview_flow_windows,
    build_trade_charts, build_us_macro_charts, build_valuation_charts,
)
from ..processors.overview import build_overview_summary
from ..processors.etf_change import compute_etf_changes

router = APIRouter()

# 仓库根目录：本模块位于 market_data/api/ 下，需向上三级定位到项目根，
# 保证 static/、config.json、output/ 等路径与拆分前（web_app.py 同级）完全一致。
BASE_DIR = Path(__file__).resolve().parents[2]


# 可配置的 ETF 分组标签（前端多选枚举，按此顺序归一展示）。
# 「宽基」为看板维度标签，需在标的配置中显式可选：六大宽基指数下全部标的统一打此标签。
ETF_TAG_OPTIONS = ["汇金", "上证50", "沪深300", "中证A500", "中证1000", "科创50", "创业板", "黄金", "宽基"]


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
    "close_price": "收盘价",
    "top5_amount_yi": "前5%成交额(万亿)",
    "total_amount_yi": "全A成交额(万亿)",
    "concentration5": "成交集中度前5%(%)",
    "risk_premium": "沪深300风险溢价率(%)",
    "ratio": "股债比",
    "close": "沪深300收盘",
    "ma70": "70日均线",
    "avg": "滚动均值",
    "upper1std": "+1σ",
    "lower1std": "-1σ",
    "upper2std": "+2σ",
    "lower2std": "-2σ",
    "cn_1y": "中国国债收益率1年(%)",
    "cn_5y": "中国国债收益率5年(%)",
    "cn_10y": "中国国债收益率10年(%)",
    "cn_30y": "中国国债收益率30年(%)",
    "us_1y": "美国国债收益率1年(%)",
    "us_5y": "美国国债收益率5年(%)",
    "us_10y": "美国国债收益率10年(%)",
    "us_30y": "美国国债收益率30年(%)",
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
    "financing_balance": 1e4, "securities_balance": 1e4,
    "financing_buy": 1e4, "securities_sell": 1e4, "collateral_value": 1e4,
    "top5_amount_yi": 1e4, "total_amount_yi": 1e4,
    # 元
    "szse_amount": 1e12, "szse_float_mv": 1e12, "szse_total_mv": 1e12,
    "amount": 1e6,  # 全A个股快照成交额：元 → 百万（单只个股量级用百万更直观）
}


# 日交易原始表清单：预览、精确采集、编排采集共用同一份，新增数据源只改这里。
TRADE_RAW_TABLES = ("exchange", "margin", "snapshot", "breadth", "congestion",
                    "risk_premium", "bond_yield")


# 日交易预览投资者数量字段换算除数（原值单位 人 → 目标单位 万名）。
# 仅影响展示，原始表与计算宽表仍按「人」存储，不回写。
TRADE_RAW_COUNT_DIVISOR = {"debt_investors": 1e4, "active_investors": 1e4}

app = FastAPI(title="投研大盘数据采集系统", version="1.0")



# ---------------- 全局状态 ----------------
logger = logging.getLogger("market_data.web")
# 与拆分前一致：全局只配置一次根 logger 格式，子 logger 向 root 传播即可。
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s",
                    datefmt="%H:%M:%S")

# 采集层（main.py）认定的项目根目录，与上面 BASE_DIR 同源，
# 供监控报告 / ETF 导入等复用采集层相对路径逻辑的代码使用。
from main import BASE_DIR as MAIN_BASE  # noqa: E402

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

LIVE_LOG_FILE = BASE_DIR / "output" / "live_monitor.log"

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
                    "trade", "bond", "valuation")

# ETF 宽基六大子维度：与 processors.dashboard.ETF_BROAD_SUBDIMS 对齐，
# dim=broad 只回主图+累计图，子维度按需单独取这 2 图。
ETF_BROAD_SUBDIMS = ("hs300", "kc50", "cyb", "sz50", "a500", "a1000")

CRT_DIM_OPTIONS = ("all", "huijin", "gold", "broad") + tuple(
    f"broad-{s}" for s in ETF_BROAD_SUBDIMS)

# 只做内存缓存、不写 ADS 快照的分组：单日明细按日期无限增殖，落盘会让快照表膨胀。
DASH_GROUPS_NO_PERSIST = ("etf_daily_day",)

# 分组接口的 ADS 快照结构版本；结构性改动时 +1。
DASH_GROUP_REV = 2


# 看板接口耗时统计：全部分组接口 + ETF 日明细 + 总览窗口聚合，统一走 api_timing 表。
DASH_TIMING_PATHS = ("/api/dashboard/etf-daily", "/api/dashboard/etf-daily/day",
                     "/api/overview/flow-windows") + tuple(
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


# ---------------------------------------------------------------------------
# 可重绑全局的广播机制
# ---------------------------------------------------------------------------
# 测试与外部脚本会通过 `monkeypatch.setattr(web_app, "CONFIG_PATH", tmp)` 之类替换
# 这些「路径类全局」。子包各模块在导入时 `from .state import CONFIG_PATH` 会拿到
# 当时的对象副本，直接改 state 不会同步到使用方。
# 这里让 state 模块在属性被重新赋值时，把新值广播给所有已导入该名字的模块，
# 保证整个进程里只有一份有效值，且无需改动任何测试代码。
_REBINDABLE = frozenset({
    "CONFIG_PATH", "BASE_DIR", "LIVE_LOG_FILE", "LIVE_LOG_MAX_BYTES", "LIVE_LOG_LIMIT",
    "_live_logs", "_live_file_lines", "_live_loaded", "_live_seq",
    "_CFG_CACHE", "_CFG_LOCK",
})


class _StateModule(type(importlib.import_module(__name__))):
    def __setattr__(cls, name, value):
        super().__setattr__(name, value)
        if name not in _REBINDABLE:
            return
        for mod in list(sys.modules.values()):
            modname = getattr(mod, "__name__", "") or ""
            if not (modname == "web_app" or modname.startswith("market_data")):
                continue
            if mod is cls:
                continue
            if name in getattr(mod, "__dict__", {}):
                try:
                    setattr(mod, name, value)
                except Exception:  # noqa: BLE001 - 广播失败不影响主流程
                    pass


sys.modules[__name__].__class__ = _StateModule
