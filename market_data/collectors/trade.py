"""交易原始数据层采集（口径：每个交易日）。

职责：只调用接口并把原始数据**原样**落库，不换算单位、不计算任何指标。
计算逻辑统一放在数据处理模块的 processors/trade.py（从原始表派生 11 项指标）。

数据源（三级优先级：交易所 → akshare → 其他渠道）：
  - 交易所每日概况：上交所 commonQuery 每日股票情况 JSON + 深交所 ShowReport 证券类别 xlsx
    官方直连解析（避开 akshare 硬编码行序与 NaN .replace 缺陷；一级源，沪亿元/亿股，深元）
  - 两融账户：akshare stock_margin_account_info（二级源，13 列原样，T-1 更新）
  - 全A个股快照：akshare stock_zh_a_spot（二级源兜底，逐股量/额，仅当日快照不可回溯）
    成交集中度与涨跌家数无直采接口，由计算层从该快照派生。
  - 股债性价比：韭圈儿/投研工作台 api/equity-bond（三级源，沪深300 FED 风险溢价日频直采）
  - 中美国债收益率：中债曲线 + 东财中美国债 + 新浪美国 1 年，按交易日合并
  - 股指期货持仓与基差：中金所会员持仓排名（前20名会员合计，rank=999）+ 中金所期指
    日行情结算价 + 新浪基准指数收盘（akshare 封装）；IF/IH/IC/IM 四品种主力合约
    （东方财富主力连续切换规则，收盘后判定次日生效），落库多单量/增减、空单量/增减、
    净仓位、期指结算价、基准指数、指数涨跌、基差

范围：默认最近一个已结束交易日；可用 start_date/end_date 覆盖。
快照接口只返回当日数据，指定历史区间时只对当日快照落库（历史靠逐日采集积累）。
运维监控：每个接口一次调用，记录到 Monitor（状态/失败原因/重试次数/耗时）。
"""
from __future__ import annotations

import importlib
import io
import logging
import math
import sys
import threading
import time
import warnings
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date as _date, datetime, timedelta
from pathlib import Path

import pandas as pd
import requests

import market_data.storage as storage
from . import ak_compat
from ._shared import fetch_with_retry, report
from .snapshot import SOURCE_SNAPSHOT, collect_snapshot, sina_snapshot_trade_date
from .trade_calendar import last_completed_trade_day, trade_dates_between
from market_data.monitoring import describe_failure
from market_data.premium_series import (
    COLLECTED_RISK_PREMIUM_SERIES,
    INDEX_ROE_SERIES,
    RISK_PREMIUM_BY_CODE,
)

_BACKFILL_DIR = Path(__file__).resolve().parents[2] / "scripts" / "backfill"


def _backfill_module(name: str):
    """导入 scripts/backfill 下的补数模块。

    涨跌家数、成交集中度的接口解析逻辑与补数脚本共用同一套实现，
    避免两处各写一份解析导致口径漂移。脚本目录不在包内，需显式入 path。
    """
    if str(_BACKFILL_DIR) not in sys.path:
        sys.path.insert(0, str(_BACKFILL_DIR))
    return importlib.import_module(name)

logger = logging.getLogger(__name__)

SOURCE_EXCHANGE = "上交所/深交所每日概况（官方直连 JSON/XLSX）"
SOURCE_EXCHANGE_AK = "上交所/深交所每日概况（akshare 封装）"
# 交易所官方接口失败冷却：主/备源均失败后进入冷却，不再请求该市场（避免持续撞封禁）。
# 上交所（sse）须在「运维监控 · 任务中心」手动恢复；深交所（szse）到参考时间自动恢复
# 后续请求资格，但不自动重跑/补采冷却期间被跳过的日期。
EXCHANGE_FAIL_COOLDOWN_SECONDS = 6 * 3600
EXCHANGE_COOLDOWN_META_KEYS = {
    "sse": "trade.exchange_cooldown.sse",
    "szse": "trade.exchange_cooldown.szse",
}
EXCHANGE_COOLDOWN_LABELS = {"sse": "上交所", "szse": "深交所"}
EXCHANGE_COOLDOWN_AUTO_RECOVER = {"sse": False, "szse": True}
SOURCE_MARGIN = "中国证券金融两融账户（akshare stock_margin_account_info）"
SOURCE_BREADTH_SINA = "新浪财经全A快照（MCP失败降级派生）"
SOURCE_RISK_PREMIUM = "韭圈儿·股债性价比(FED/股息溢价)"
SOURCE_INDEX_VALUATION = "韭圈儿·指数估值(PE/风险溢价/股息率)"
SOURCE_BOND_YIELD = "中债国债收益率曲线 + 中美国债收益率（akshare）"
FUNDDB_EQUITY_BOND_API = "https://ai2.jiucaishuo.com/api/equity-bond"
FUNDDB_INDEX_VALUATION_API = "https://ai2.jiucaishuo.com/api/index-valuation/history"
FUNDDB_FEAR_GREED_API = "https://ai2.jiucaishuo.com/api/fear-greed"
# 恐贪指数（日频，0~100，韭圈儿 fear-greed history）；只采恐贪指数本身，不采构成因子
SOURCE_FEAR_GREED = "韭圈儿·恐贪指数(fear-greed)"

RAW_KEYS = ("exchange", "margin", "snapshot")
SOURCES_KEYS = RAW_KEYS + ("breadth", "congestion", "risk_premium",
                           "bond_yield", "index_futures", "index_roe", "high_low",
                           "ma_stats", "hs300_dd", "fear_greed")

# 指数 ROE_TTM 日频（韭圈儿 index-valuation metric=roe，接口本身为日频序列）
SOURCE_INDEX_ROE = "韭圈儿·指数估值(metric=roe)"
# 11 指数（不含万得全A，用户确认全A ROE 不采集）；元数据见 premium_series.INDEX_ROE_SERIES。
INDEX_ROE_SPECS: tuple[tuple[str, str, str], ...] = tuple(
    (s["code"], s["symbol"], s["name"]) for s in INDEX_ROE_SERIES
)
SOURCE_HIGH_LOW = "乐咕乐股·新高新低统计(stock_a_high_low_statistics)"
# 采集口径按时间分界：早于自算窗口的交易日走乐咕接口（近15日只回收盘价、缺高低点字段）；
# 近 30 个自然日内走全A快照样本 + 腾讯前复权日K自算：
# 收盘价 ≥ 前 N-1 个交易日收盘最高 = N日新高，≤ 前 N-1 日最低 = N日新低（N=20/60/120）。
SOURCE_HIGH_LOW_SELF = "全A快照自算·20/60/120日新高新低（腾讯前复权日K）"
# 自算窗口：最新已结束交易日往前 30 个自然日（含当天）。窗口内只走自算，更早只走乐咕。
HIGH_LOW_SELF_WINDOW_DAYS = 30
# 20/60/120 日三组高低家数字段（库表列名与顺序一致）
HIGH_LOW_COUNT_COLUMNS = (
    "new_high_cnt", "new_low_cnt",
    "new_high60_cnt", "new_low60_cnt",
    "new_high120_cnt", "new_low120_cnt",
)
HIGH_LOW_WINDOWS = (
    (20, "new_high_cnt", "new_low_cnt"),
    (60, "new_high60_cnt", "new_low60_cnt"),
    (120, "new_high120_cnt", "new_low120_cnt"),
)
# 腾讯行情多域名轮询：单域名高并发（16 并发约 5000 次）会触发 WAF 501，
# 轮询两个主域名 + 低并发 + 单批失败闸门，避免全量补数被单个站点限流拖死。
HIGH_LOW_TX_KLINE_URLS = (
    "https://ifzq.gtimg.cn/appstock/app/fqkline/get",
    "https://proxy.finance.qq.com/ifzqgtimg/appstock/app/newfqkline/get",
    "https://web.ifzq.gtimg.cn/appstock/app/fqkline/get",
)
HIGH_LOW_MIN_SNAPSHOT_ROWS = 4800
HIGH_LOW_MIN_KLINE_CODES = 4800
HIGH_LOW_MIN_ACTIVE = 4000
HIGH_LOW_SELF_WORKERS = 12
HIGH_LOW_FETCH_BATCH = 200
# 120 日窗口需要前 119 个交易日收盘，回看自然日需覆盖 ~145+ 交易日（约 210 天）
HIGH_LOW_LOOKBACK_DAYS = 210

# 5/20/60日均线统计（全部A股收盘价高于均线的股票占比，0~100%，保留一位小数）。
# 与新高新低共用 30 自然日分界与全A快照+腾讯前复权日K自算通道。
SOURCE_MA_STATS = "乐咕乐股·5/20/60日均线统计(get-ma-statistics)"
SOURCE_MA_STATS_SELF = "全A快照自算·5/20/60日均线上方占比（腾讯前复权日K）"
MA_STATS_PAGE_URL = "https://www.legulegu.com/stockdata/ma-statistics"
MA_STATS_API_URL = "https://www.legulegu.com/api/stockdata/member-ship/get-ma-statistics"
MA_STATS_COLUMNS = ("ma5_above_pct", "ma20_above_pct", "ma60_above_pct")
MA_STATS_WINDOWS = ((5, "ma5_above_pct"), (20, "ma20_above_pct"), (60, "ma60_above_pct"))
MA_STATS_LEGU_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 沪深300回撤超50%占比（日频）：沪深300成分股中当日后复权收盘较最近250个交易日
# 最高收盘回撤超过50%的只数 ÷ 有效样本（停牌与上市不满250交易日剔除）。
# 乐咕非VIP遮罩最近100个交易日占比，该部分用当前沪深300成分 + 腾讯前复权日K自算补齐。
SOURCE_HS300_DD = "乐咕乐股·沪深300回撤超50%占比(get-drawdown-breadth)"
SOURCE_HS300_DD_SELF = "沪深300成分自算·回撤超50%占比（腾讯前复权日K）"
HS300_DD_PAGE_URL = "https://www.legulegu.com/stockdata/hs300-drawdown-breadth"
HS300_DD_API_URL = "https://www.legulegu.com/api/stockdata/drawdown-breadth"
HS300_DD_CONS_URL = ("https://oss-ch.csindex.com.cn/static/html/csindex/public/"
                     "uploads/file/autofile/cons/000300cons.xls")
HS300_DD_COLUMNS = ("dd50_ratio", "dd50_count", "valid_count", "hs300_close")
HS300_DD_LOOKBACK_DAYS = 250          # 回撤基准窗口（交易日）
HS300_DD_THRESHOLD = 50.0             # 回撤阈值（%）
HS300_DD_KLINE_LOOKBACK_DAYS = 420    # 腾讯日K回看自然日（覆盖 >=250 交易日）
HS300_DD_LEGU_UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 国债收益率期限（年）→ 落库列前缀。中美各 5 个期限（1/2/5/10/30），共 10 列。
# 中债曲线接口 bond_china_yield 无 2 年列（仅 3月/6月/1/3/5/7/10/30 年），
# 中国 2 年期与美国 2 年期统一由 bond_zh_us_yield_em（东财）提供。
BOND_YIELD_TERMS = (1, 2, 5, 10, 30)
CN_BOND_CHINA_TERMS = (1, 5, 10, 30)

# 中债曲线接口（ak.bond_china_yield）单次查询跨度超过约 1 年即静默返回 0 行（不抛异常），
# 长区间直接调用会把「上游拒绝」误判成「无数据」，进而覆盖掉历史中国国债列；
# 因此长区间按 ≤360 天分段请求后合并去重。
BOND_CHINA_MAX_SPAN_DAYS = 360

# 股指期货持仓与基差（中金所官方数据，经 akshare 封装）：
# (品种, 品种名称, 基准指数代码)。每交易日取「主力合约」的前20名会员持仓汇总行
# （rank=999）与同合约结算价，再关联对应基准指数收盘与涨跌。主力合约按东方财富
# 主力连续切换规则确定：每日收盘后判断、下一交易日生效——当日成交量与持仓量
# 同为最大的合约成为新主力；当前主力失去成交量/持仓量双最大时，中金所品种让位给
# 当日成交量最大合约；其余情况维持原主力不变。
SOURCE_INDEX_FUTURES = "中金所会员持仓排名/期指日行情 + 新浪指数（akshare）"
INDEX_FUTURES_SPECS: tuple[tuple[str, str, str], ...] = (
    ("IF", "沪深300股指期货", "000300"),
    ("IH", "上证50股指期货", "000016"),
    ("IC", "中证500股指期货", "000905"),
    ("IM", "中证1000股指期货", "000852"),
)
INDEX_FUTURES_INDEX_SYMBOLS: dict[str, str] = {
    "000300": "sh000300",
    "000016": "sh000016",
    "000905": "sh000905",
    "000852": "sh000852",
}


def catalog() -> list[dict]:
    """交易类别可采集的原始数据源清单，供 Web 精确采集下拉/预览。"""
    return [
        {"code": "exchange", "name": "交易所每日概况", "iface": "sse_deal_daily+szse_summary",
         "unit": "亿元/元", "granularity": "交易日", "source": SOURCE_EXCHANGE,
         "fields": "成交额/成交量/流通市值/总市值（沪深股票行）"},
        {"code": "index_roe", "name": "指数ROE_TTM", "iface": "index-valuation(metric=roe)",
         "unit": "%", "granularity": "交易日", "source": SOURCE_INDEX_ROE,
         "fields": "上证/沪深300/科创50/创业板指/中证红利/中证500/科创综指/中证1000/中证2000/纳斯达克100/标普500 十一指数 ROE_TTM(%)，按交易日落日频序列（万得全A 不采 ROE）"},
        {"code": "high_low", "name": "20/60/120日新高新低", "iface": "stock_a_high_low_statistics",
         "unit": "家", "granularity": "交易日",
         "source": f"{SOURCE_HIGH_LOW} / 缺失日：{SOURCE_HIGH_LOW_SELF}",
         "fields": "沪深全A 20/60/120日新高与新低家数（new_high_cnt/new_low_cnt、new_high60_cnt/new_low60_cnt、new_high120_cnt/new_low120_cnt）；按交易日一行；早于近30自然日走乐咕，近30自然日用全A快照样本+腾讯前复权日K自算，已采集且字段完整的乐咕历史行保留"},
        {"code": "ma_stats", "name": "5/20/60日均线统计", "iface": "get-ma-statistics",
         "unit": "%", "granularity": "交易日",
         "source": f"{SOURCE_MA_STATS} / 缺失日：{SOURCE_MA_STATS_SELF}",
         "fields": "全部A股收盘价高于5/20/60日均线的股票数量占比（0~100%，保留一位小数；ma5_above_pct/ma20_above_pct/ma60_above_pct）；按交易日一行；剔除停牌股；早于近30自然日走乐咕，近30自然日用全A快照样本+腾讯前复权日K自算（记录高于5/20/60日均线的股票家数 ma5_above_cnt/ma20_above_cnt/ma60_above_cnt、当日参与统计股票数 active_stock_cnt（三窗口统一分母）与自算有效成分股总数 constituent_stock_cnt，乐咕历史行留空），已采集且字段完整的乐咕历史行保留"},
        {"code": "hs300_dd", "name": "沪深300回撤超50%占比", "iface": "get-drawdown-breadth",
         "unit": "%", "granularity": "交易日",
         "source": f"{SOURCE_HS300_DD} / 遮罩日：{SOURCE_HS300_DD_SELF}",
         "fields": "沪深300成分股中当日后复权收盘较最近250个交易日最高收盘回撤超过50%的只数占比（dd50_ratio，0~100%，两位小数），并记超50%只数 dd50_count、有效样本数 valid_count 与沪深300指数收盘 hs300_close；剔除停牌与上市不满250交易日；乐咕非VIP遮罩最近100个交易日占比，该部分用当前沪深300成分+腾讯前复权日K自算补齐，已采集且字段完整的乐咕历史行保留"},
        {"code": "fear_greed", "name": "恐贪指数", "iface": "funddb api/fear-greed",
         "unit": "分", "granularity": "交易日", "source": SOURCE_FEAR_GREED,
         "fields": "恐贪指数（fear_greed，0~100，日频）：数值越低越恐惧、越高越贪婪，50 为多空中立；"
                   "仅采集韭圈儿 fear-greed history 的 value，不采 5 个构成因子、不采上证指数收盘；"
                   "首次采集自动回填 2020-08-03 起全部历史"},
        {"code": "margin", "name": "两融账户", "iface": "stock_margin_account_info",
         "unit": "亿元/人", "granularity": "交易日", "source": SOURCE_MARGIN,
         "fields": "13 列：融资/融券余额、维持担保比例、有负债投资者数等"},
        {"code": "snapshot", "name": "全A个股快照", "iface": "stock_zh_a_spot",
         "unit": "元", "granularity": "交易日", "source": SOURCE_SNAPSHOT,
         "fields": "逐股涨跌幅/成交量/成交额（派生集中度与涨跌家数）；仅正常交易个股，剔除停牌（成交量缺失或<=0）与退市（名称含退市/以退结尾）"},
        {"code": "breadth", "name": "市场宽度（涨跌家数）", "iface": "mx_comprehensive_finance_data",
         "unit": "家", "granularity": "交易日", "source": "东方财富MCP·全A涨跌家数",
         "fields": "上涨/下跌/平盘家数（支持精确采集与历史补数）"},
        {"code": "congestion", "name": "成交集中度（前5%）", "iface": "legulegu api/stockdata/ashares-congestion",
         "unit": "%", "granularity": "交易日", "source": "乐咕乐股·大盘拥挤度",
         "fields": "前5%成交额/全部A股成交额/集中度（支持精确采集与历史补数）"},
        {"code": "risk_premium", "name": "权益溢价与指数估值（35 指标）",
         "iface": "funddb api/equity-bond + api/index-valuation/history",
         "unit": "% / 倍", "granularity": "交易日",
         "source": SOURCE_RISK_PREMIUM + " / " + SOURCE_INDEX_VALUATION,
         "fields": "权益溢价 11 项（6 采集 + 5 派生）：沪深300/万得全A 风险溢价率与股息溢价率（equity-bond）；"
                   "中证红利风险溢价率(metric=premium_diff)/股息率(metric=xilv)（index-valuation）；"
                   "中证红利股息溢价率由数据处理阶段派生（股息率−10年期国债收益率）；"
                   "决策派生 ERP 4 项（sh_fed / kc50_fed / cyb_fed / csi500_fed = 1/PE_TTM − cn_10y，PE>0 才生成）；"
                   "指数 PE 12 项（metric=pe，code=标的指数代码）：科创50/创业板指/上证指数/科创综指/中证500/"
                   "中证1000/中证2000/纳斯达克100/标普500/沪深300/中证红利/万得全A，risk_premium 存 PE 倍数、close 存指数收盘；"
                   "指数 PB 12 项（metric=pb，与 PE 同一指数清单）：risk_premium 存 PB 倍数、close 存指数收盘；"
                   "支持按任意指标单独采集（精确采集 series_codes）"},
        {"code": "bond_yield", "name": "国债收益率（中美各 1/2/5/10/30 年）", "iface": "bond_china_yield+bond_zh_us_yield_em+bond_gb_us_sina",
         "unit": "%", "granularity": "交易日", "source": SOURCE_BOND_YIELD,
         "fields": "中国1/5/10/30年期（中债国债收益率曲线）、中国2年期与美国2/5/10/30年期（bond_zh_us_yield_em）、美国1年期（新浪，2023-01 起）"},
        {"code": "index_futures", "name": "股指期货持仓与基差（IF/IH/IC/IM）",
         "iface": "futures_rank_table_cffex+futures_daily_cffex+index_zh_daily_sina",
         "unit": "手/点", "granularity": "交易日", "source": SOURCE_INDEX_FUTURES,
         "fields": "IF沪深300/IH上证50/IC中证500/IM中证1000 四品种主力合约（前20名会员合计，东财主力连续规则）：多单量/多单增减、空单量/空单增减、净仓位（多−空）、期指结算价、基准指数、指数涨跌、基差（基准指数−期指结算价）；同批全合约每日汇总写入 trade_index_futures_contract_raw（不单独计源）"},
    ]


# A股总市值日频支持最早起点（2010-01-01 起，覆盖沪深官方双接口可得日度总市值）
A_SHARE_MC_EARLIEST = "2010-01-01"
# 上交所新接口 commonQuery「每日股票情况」可查最早交易日：>= 该日用新接口，之前用老接口 prodType=gp，
# 两者互为回退；实测老接口 productType=12（股票合计）自 2005 年前起即有数据，2010 年完整覆盖。
SSE_NEW_DAILY_START = "2021-12-27"
# 精确采集单次最多处理的交易日数（5000 覆盖 2010 至今全部约 3870 个交易日），超出明确报错拒绝
MAX_TRADE_PRECISION_DAYS = 5000

# 上交所老接口 trdVol 单位为万股，新接口 TRADE_VOL / 表内口径为亿股：入库前统一除以 1e4
SSE_OLD_VOL_WAN_PER_YI = 10000.0

SSE_DAILY_URL = "https://query.sse.com.cn/commonQuery.do"
SSE_OLD_DAILY_URL = "https://query.sse.com.cn/marketdata/tradedata/queryTradingByProdTypeData.do"
SZSE_SUMMARY_URL = "https://www.szse.cn/api/report/ShowReport"


def _num_clean(v) -> float:
    """解析带千分位逗号或 '-' 的数值；空值/NaN 返回 nan（不抛 AttributeError）。"""
    if v is None or pd.isna(v):
        return float("nan")
    if isinstance(v, str):
        s = v.replace(",", "").replace("%", "").strip()
        if s in ("", "-", "--", "None", "nan"):
            return float("nan")
        return float(s)
    return float(v)


def _fetch_sse_new_raw(ymd: str, *, timeout: float = 15.0) -> dict | None:
    """上交所新接口 commonQuery「每日股票情况」JSON（PRODUCT_CODE=17 股票合计，缺失时 01+02+03）。"""
    import requests
    day = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
    r = requests.get(SSE_DAILY_URL, params={
        "sqlId": "COMMON_SSE_SJ_GPSJ_CJGK_MRGK_C",
        "PRODUCT_CODE": "01,02,03,11,17", "type": "inParams", "SEARCH_DATE": day,
    }, headers={"Referer": "https://www.sse.com.cn/", "User-Agent": "Mozilla/5.0"},
        timeout=timeout)
    r.raise_for_status()
    payload = r.json()
    rows = payload.get("result") or []
    if not isinstance(rows, list) or not rows:
        return None

    def pick(code: str) -> dict:
        for x in rows:
            if str(x.get("PRODUCT_CODE")) == code:
                return x
        return {}

    total = pick("17")
    parts = [pick(c) for c in ("01", "02", "03")]

    def agg(field: str) -> float:
        if total:
            v = _num_clean(total.get(field))
            if pd.notna(v):
                return v
        vals = [v for v in (_num_clean(p.get(field)) for p in parts) if pd.notna(v)]
        return float(sum(vals)) if vals else float("nan")

    out = {
        "sse_amount": agg("TRADE_AMT"),
        "sse_volume": agg("TRADE_VOL"),
        "sse_float_mv": agg("NEGO_VALUE"),
        "sse_total_mv": agg("TOTAL_VALUE"),
    }
    if pd.isna(out["sse_total_mv"]):
        return None
    return out


def _fetch_sse_old_raw(ymd: str, *, timeout: float = 15.0) -> dict | None:
    """上交所老接口 queryTradingByProdTypeData（prodType=gp），productType='12' 为股票合计。

    - 覆盖 2010 年及更早至 2021-12-24 的日度总市值；新接口查不到的 2021-12-24 等日期也可由它补齐；
    - productType='12' 缺失时回退 1（主板A）+2（B股）+37（科创板）求和；
    - 非交易日官方返回空 marketValue（searchDate 不回串），返回 None；
    - 市值/成交金额单位均为亿元；trdVol 原单位为万股，统一换算为亿股（与新接口/表口径一致）。
    """
    import requests
    day = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
    r = requests.get(SSE_OLD_DAILY_URL, params={
        "jsonCallBack": "", "searchDate": day, "prodType": "gp",
    }, headers={"Referer": "https://www.sse.com.cn/", "User-Agent": "Mozilla/5.0"},
        timeout=timeout)
    r.raise_for_status()
    rows = r.json().get("result") or []
    if not isinstance(rows, list) or not rows:
        return None

    def by_type(t: str) -> dict:
        for x in rows:
            if str(x.get("productType")) == t:
                return x
        return {}

    p12 = by_type("12")
    sd = str(p12.get("searchDate") or "").replace("-", "")[:8]
    if sd and sd != str(ymd):
        return None
    mv12 = _num_clean(p12.get("marketValue"))
    if pd.notna(mv12):
        return {
            "sse_amount": _num_clean(p12.get("trdAmt")),
            "sse_volume": _num_clean(p12.get("trdVol")) / SSE_OLD_VOL_WAN_PER_YI,
            "sse_float_mv": _num_clean(p12.get("negotiableValue")),
            "sse_total_mv": mv12,
        }
    parts = [by_type(c) for c in ("1", "2", "37")]

    def sumf(field: str) -> float:
        vals = [v for v in (_num_clean(p.get(field)) for p in parts) if pd.notna(v)]
        return float(sum(vals)) if vals else float("nan")

    out = {
        "sse_amount": sumf("trdAmt"),
        "sse_volume": sumf("trdVol") / SSE_OLD_VOL_WAN_PER_YI,
        "sse_float_mv": sumf("negotiableValue"),
        "sse_total_mv": sumf("marketValue"),
    }
    if pd.isna(out["sse_total_mv"]):
        return None
    return out


def _fetch_sse_daily_raw(ymd: str, *, timeout: float = 15.0) -> dict | None:
    """按日期路由上交所新/老官方日度接口并互为回退，保证 2010-01-01 起连续覆盖。

    - >= 2021-12-27 优先新接口 commonQuery，失败/空回退老接口；
    - < 2021-12-27 优先老接口 prodType=gp（productType=12），空回退新接口；
    - 两路均无有效行返回 None（非交易日或官方未发布，不算接口失败）；
    - 两路均抛网络/解析异常时才向上抛错，由调用方按失败处理。
    """
    fns = ((_fetch_sse_old_raw, _fetch_sse_new_raw) if str(ymd) < "20211227"
           else (_fetch_sse_new_raw, _fetch_sse_old_raw))
    first_err = None
    for fn in fns:
        try:
            got = fn(ymd, timeout=timeout)
            if got is not None:
                return got
        except Exception as exc:  # noqa: BLE001
            if first_err is None:
                first_err = exc
    if first_err is not None:
        raise first_err
    return None


def _fetch_szse_summary_raw(ymd: str, *, timeout: float = 20.0) -> dict | None:
    """直连深交所「证券类别统计」xlsx（带 Referer），按证券类别=「股票」行取值。

    - 修复 akshare 对 xlsx 空单元格（float NaN）直接调 `.replace` 导致的 AttributeError；
    - 非 xlsx（维护页/异常页）或无股票行时返回 None，不伪造接口异常；
    - 市值/成交额保持接口原值单位：元。
    """
    import requests
    day = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:]}"
    r = requests.get(SZSE_SUMMARY_URL, params={
        "SHOWTYPE": "xlsx", "CATALOGID": "1803_sczm", "TABKEY": "tab1",
        "txtQueryDate": day, "random": "0.39339437497296137",
    }, headers={"Referer": "https://www.szse.cn/market/overview/index.html",
                "User-Agent": "Mozilla/5.0"}, timeout=timeout)
    r.raise_for_status()
    if r.content[:2] != b"PK":
        return None
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        df = pd.read_excel(io.BytesIO(r.content), engine="openpyxl")
    if df.empty or "证券类别" not in df.columns:
        return None
    mv_col = next((c for c in df.columns if str(c).startswith("总市值")), None)
    amt_col = next((c for c in df.columns if str(c).startswith("成交金额")), None)
    flt_col = next((c for c in df.columns if str(c).startswith("流通市值")), None)
    if not mv_col:
        return None
    matched = df[df["证券类别"].astype(str).str.strip() == "股票"]
    if matched.empty:
        return None
    row = matched.iloc[0]
    mv_yuan = _num_clean(row.get(mv_col))
    if pd.isna(mv_yuan):
        return None
    return {
        "szse_amount": _num_clean(row.get(amt_col)) if amt_col else float("nan"),
        "szse_float_mv": _num_clean(row.get(flt_col)) if flt_col else float("nan"),
        "szse_total_mv": mv_yuan,
    }


def _fetch_sse_daily_ak(ymd: str) -> dict | None:
    """备用源：akshare 封装的「上交所每日股票情况」长表（单日 URL 与官方新接口同源）。

    仅官方直连失败或无数据时调用；按「单日情况」列取股票合计行，单位与官方接口一致
    （成交金额/流通/市价总值=亿元，成交量=亿股）。结构异常/空表返回 None。
    """
    fn = ak_compat.resolve("stock_sse_deal_daily")
    df = fn(date=str(ymd))
    if df is None or df.empty or "单日情况" not in df.columns or "股票" not in df.columns:
        return None
    by_item = df.assign(_item=df["单日情况"].astype(str).str.strip()).set_index("_item")

    def val(item: str) -> float:
        if item not in by_item.index:
            return float("nan")
        return _num_clean(by_item.loc[item, "股票"])

    out = {
        "sse_amount": val("成交金额"),
        "sse_volume": val("成交量"),
        "sse_float_mv": val("流通市值"),
        "sse_total_mv": val("市价总值"),
    }
    if pd.isna(out["sse_total_mv"]):
        return None
    return out


def _fetch_szse_summary_ak(ymd: str) -> dict | None:
    """备用源：akshare 封装的深交所「证券类别统计」xlsx（按证券类别=股票取值，单位元）。

    akshare 内部使用 http://www.szse.cn（与官方直连 HTTPS 同域）；仅主源失败时调用，
    返回字段与 `_fetch_szse_summary_raw` 完全一致，空表/无股票行返回 None。
    """
    fn = ak_compat.resolve("stock_szse_summary")
    df = fn(date=str(ymd))
    if df is None or df.empty or "证券类别" not in df.columns:
        return None
    matched = df[df["证券类别"].astype(str).str.strip() == "股票"]
    if matched.empty:
        return None
    row = matched.iloc[0]
    mv_yuan = _num_clean(row.get("总市值"))
    if pd.isna(mv_yuan):
        return None
    return {
        "szse_amount": _num_clean(row.get("成交金额")),
        "szse_float_mv": _num_clean(row.get("流通市值")),
        "szse_total_mv": mv_yuan,
    }


def _exchange_cooldown_until(db_path, market: str) -> int:
    """读取某市场交易所接口的失败冷却时间戳（秒）；原样返回 meta 值，不做到期判断。"""
    if not db_path:
        return 0
    key = EXCHANGE_COOLDOWN_META_KEYS.get(market)
    if not key:
        return 0
    try:
        raw = storage.get_meta(db_path, key, "")
        return int(float(raw)) if str(raw).strip() else 0
    except Exception:  # noqa: BLE001 - 冷却元数据读取失败不得阻断采集
        return 0


def _exchange_cooldown_active_until(db_path, market: str, *, now: float | None = None) -> int:
    """返回该市场当前生效的冷却截止时间戳；0=未冷却。

    - 上交所：必须手动恢复，只要 meta 有时间戳（>0）就仍生效；
    - 深交所：到参考时间自动失效（``until <= now`` 返回 0），仅恢复后续采集的请求资格，
      不会触发任何任务续跑或历史日期补采。
    """
    until = _exchange_cooldown_until(db_path, market)
    if until <= 0:
        return 0
    if EXCHANGE_COOLDOWN_AUTO_RECOVER.get(market, False):
        current = time.time() if now is None else now
        if until <= current:
            return 0
    return until


def _mark_exchange_cooldown(db_path, market: str, *, seconds: int | None = None) -> int:
    """写入失败冷却标记（存 meta，容器重启后仍生效）；返回参考时间戳。

    上交所须调用 reset_exchange_cooldown 手动恢复；深交所到该时间戳自动恢复后续请求资格
    （不自动重跑任务）。seconds 默认 6 小时。
    """
    wait = EXCHANGE_FAIL_COOLDOWN_SECONDS if seconds is None else int(seconds)
    until = int(time.time() + max(0, wait))
    key = EXCHANGE_COOLDOWN_META_KEYS.get(market)
    if db_path and key:
        try:
            storage.set_meta(db_path, key, str(until))
        except Exception:  # noqa: BLE001 - 写入失败仅影响持久化，内存冷却仍继续生效
            logger.debug("[交易·交易所] 写入 %s 失败冷却元数据失败", market, exc_info=True)
    return until


def exchange_cooldown_status(db_path) -> list[dict]:
    """各市场交易所采集失败冷却状态（active 按当前时间判定，深交所到期自动失效）。"""
    out: list[dict] = []
    now = time.time()
    for market in ("sse", "szse"):
        raw_until = _exchange_cooldown_until(db_path, market)
        active_until = _exchange_cooldown_active_until(db_path, market, now=now)
        auto = bool(EXCHANGE_COOLDOWN_AUTO_RECOVER.get(market, False))
        active = active_until > 0
        out.append({
            "market": market,
            "name": EXCHANGE_COOLDOWN_LABELS.get(market, market),
            "active": active,
            "expired": bool(auto and raw_until > 0 and not active),
            "until": raw_until or None,
            "until_text": datetime.fromtimestamp(raw_until).strftime("%m-%d %H:%M") if raw_until else "",
            "auto_recovery": auto,
            "manual_recovery": not auto,
        })
    return out


def reset_exchange_cooldown(db_path, market: str | None = None) -> list[str]:
    """手动恢复交易所采集：清除指定市场（None/"all"=全部）的冷却标记，返回实际清除的市场列表。

    深交所也支持人工提前恢复；清除后下一次采集才会重新请求该市场，不触发自动续跑任务。
    """
    targets = ("sse", "szse") if market in (None, "", "all") else (str(market),)
    cleared: list[str] = []
    for m in targets:
        key = EXCHANGE_COOLDOWN_META_KEYS.get(m)
        if not db_path or not key:
            continue
        if _exchange_cooldown_until(db_path, m) > 0:
            storage.set_meta(db_path, key, "")
            cleared.append(m)
    return cleared


def _fetch_exchange_with_fallback(ymd: str, primary, backup, *, retries: int,
                                  retry_interval: float):
    """官方直连主源优先，失败（异常）或空结果时自动回退 akshare 封装备用源。

    返回 (data, err, attempts, used_backup)。主源成功不打备用源；
    主源异常且备用源也异常时，错误信息合并两者便于监控定位；主源返回空时保持空语义。
    """
    data, err, used = _call_with_exception_retry(
        lambda: primary(ymd), retries=retries, retry_interval=retry_interval)
    if data is not None:
        return data, None, used, False
    # 备用源只尝试 1 次（akshare 内部请求自带超时；主源已重试过，避免长区间失败耗时翻倍）
    bdata, berr, bused = _call_with_exception_retry(
        lambda: backup(ymd), retries=1, retry_interval=retry_interval)
    total_used = used + bused
    if bdata is not None:
        return bdata, None, total_used, True
    if err is not None:
        if berr is not None:
            merged = RuntimeError(
                f"官方直连失败：{type(err).__name__}: {err}；"
                f"备用 akshare 封装失败：{type(berr).__name__}: {berr}")
            return None, merged, total_used, False
        return None, err, total_used, False
    # 主源正常返回空（非交易日/官方无数据）时，备用源的异常不升级为失败
    return None, None, total_used, False


def _call_with_exception_retry(fn, *, retries: int, retry_interval: float):
    """只对异常重试（空结果 None 属正常无数据，不做无意义重试）。返回 (value, err, attempts)。"""
    last_exc = None
    attempts = max(1, int(retries))
    used = 0
    for i in range(attempts):
        used = i + 1
        try:
            return fn(), None, used
        except Exception as exc:  # noqa: BLE001
            last_exc = exc
            if i + 1 < attempts and retry_interval:
                time.sleep(min(float(retry_interval), 2.0))
    return None, last_exc, used


def _collect_exchange(start_date: str, end_date: str, *, retries: int,
                      retry_interval: float, monitor, collected_at: str,
                      db_path=None) -> pd.DataFrame:
    """逐交易日采集沪深交易所概况原始字段（官方直连双接口，4 并发抓取 + 主线程顺序写监控）。

    - 按交易日历过滤周末/节假日，不再对节假日发起无效请求；
    - 日频支持起点 A_SHARE_MC_EARLIEST（2010-01-01）：上交所 >=2021-12-27 走新接口 commonQuery、
      之前走老接口 prodType=gp（productType=12 股票合计），两路互为回退；
    - 网络抓取在 4 线程池并发执行（含失败重试），监控 report 与行组装在主线程按日期升序执行，
      保证监控记录与落库结果顺序确定、线程安全；
    - 不静默截取区间尾部，超长区间由 API/调用方校验拒绝；
    - db_path：给出时先读库内已有深交所原值（三列齐全），当天已有完整值时不再请求深交所
      （深交所网络不可达/维护时既不误报失败，也避免半行覆盖已有深交所数据），并把已有值合入结果；
      上交所侧始终按官方接口重取；
    - 官方直连失败（含网络不可达）时自动回退备用源「上交所/深交所每日概况（akshare 封装）
      （stock_sse_deal_daily / stock_szse_summary）」；使用备用源的记录 source 标注为备用源；
    - 某市场主/备源均失败后进入失败冷却（存 meta 键 trade.exchange_cooldown.<market>）：
      冷却期间该市场直接跳过请求、不记接口失败，避免被封禁/不可达时反复撞击。
      上交所冷却持续到人工在运维监控-任务中心「手动恢复」；深交所到参考时间自动失效，
      仅恢复后续采集任务的请求资格，不自动重跑/补采本批或历史被跳过的日期。
    """
    from concurrent.futures import ThreadPoolExecutor

    tag = "交易·交易所"
    day_list = trade_dates_between(start_date, end_date)
    if not day_list:
        logger.info("[%s] 区间 %s~%s 内无交易日，本次不请求外部接口", tag, start_date, end_date)
        return pd.DataFrame()
    pre_days = [d for d in day_list if d < A_SHARE_MC_EARLIEST]
    eff_days = [d for d in day_list if d >= A_SHARE_MC_EARLIEST]
    if len(eff_days) > MAX_TRADE_PRECISION_DAYS:
        raise ValueError(
            f"交易所概况单次最多采集 {MAX_TRADE_PRECISION_DAYS} 个交易日，"
            f"当前有效交易日 {len(eff_days)} 个（{eff_days[0]}~{eff_days[-1]}），请分段选择区间")
    if pre_days:
        logger.warning(
            "[%s] 区间 %s~%s 中 %d 个交易日早于日频支持起点（%s），跳过该段请求"
            "（不计接口失败；更早历史不在日交易采集范围）",
            tag, pre_days[0], pre_days[-1], len(pre_days), A_SHARE_MC_EARLIEST)
    if not eff_days:
        return pd.DataFrame()
    logger.info("[%s] 本次实际采集交易日 %s ~ %s，共 %d 天（4 线程并发请求）",
                tag, eff_days[0], eff_days[-1], len(eff_days))

    max_attempts = max(1, min(int(retries), 2))
    retry_sleep = min(float(retry_interval or 0), 1.0)

    # 已有深交所完整原值的交易日：跳过深交所请求，复用库内值（三列均非空才算完整）
    existing_szse: dict[str, dict] = {}
    if db_path:
        try:
            ex_old = storage.read_trade_raw(db_path, "exchange", start=eff_days[0], end=eff_days[-1])
        except Exception:  # noqa: BLE001 - 读取失败退化为全量请求，不影响采集
            ex_old = None
        if ex_old is not None and not ex_old.empty:
            for _, r in ex_old.iterrows():
                d = str(r.get("trade_date", ""))[:10]
                vals = {k: pd.to_numeric(r.get(k), errors="coerce")
                        for k in ("szse_amount", "szse_float_mv", "szse_total_mv")}
                if d and all(pd.notna(v) for v in vals.values()):
                    existing_szse[d] = {k: float(v) for k, v in vals.items()}

    # 批次开始时把各市场“当前生效”的冷却截止时间载入内存（避免逐日读 meta）；
    # 深交所到期自动失效（仅本次及后续采集可重新请求深交所，不自动续跑历史跳过日期），
    # 批次内失败立即刷新本批后续日期的冷却。
    cooldown_until: dict[str, int] = {}
    now_ts = time.time()
    for m in ("sse", "szse"):
        label = EXCHANGE_COOLDOWN_LABELS.get(m, m)
        raw_until = _exchange_cooldown_until(db_path, m)
        until = _exchange_cooldown_active_until(db_path, m, now=now_ts)
        if (EXCHANGE_COOLDOWN_AUTO_RECOVER.get(m, False)
                and raw_until > 0 and until == 0):
            key = EXCHANGE_COOLDOWN_META_KEYS.get(m)
            if db_path and key:
                try:
                    storage.set_meta(db_path, key, "")
                except Exception:  # noqa: BLE001 - 清理失败不影响本次按已到期放行
                    logger.debug("[交易·交易所] 清理 %s 到期冷却元数据失败", m, exc_info=True)
            logger.info(
                "[%s] %s失败冷却已于参考时间 %s 到期，自动恢复后续请求"
                "（不自动重跑此前因冷却跳过的日期）",
                tag, label, datetime.fromtimestamp(raw_until).strftime("%m-%d %H:%M"))
        cooldown_until[m] = until
    for m, label in (("sse", "上交所"), ("szse", "深交所")):
        until = int(cooldown_until.get(m, 0) or 0)
        if until > 0:
            if EXCHANGE_COOLDOWN_AUTO_RECOVER.get(m, False):
                logger.warning(
                    "[%s] %s处于失败冷却期（参考时间 %s，到期自动恢复后续请求；"
                    "不自动重跑本批跳过日期），本批跳过该市场请求",
                    tag, label, datetime.fromtimestamp(until).strftime("%m-%d %H:%M"))
            else:
                logger.warning(
                    "[%s] %s处于失败冷却期（需在运维监控-任务中心手动恢复，参考时间 %s），本批跳过该市场请求",
                    tag, label, datetime.fromtimestamp(until).strftime("%m-%d %H:%M"))

    def fetch_pair(day: str):
        ymd = day.replace("-", "")
        ts0 = time.time()
        sse_skip = bool(cooldown_until.get("sse", 0))
        if sse_skip:
            data, err, used, sse_fb = None, None, 0, False
        else:
            data, err, used, sse_fb = _fetch_exchange_with_fallback(
                ymd, _fetch_sse_daily_raw, _fetch_sse_daily_ak,
                retries=max_attempts, retry_interval=retry_sleep)
            if err is not None:
                cooldown_until["sse"] = _mark_exchange_cooldown(db_path, "sse")
        cached = existing_szse.get(day)
        if cached is not None:
            return (day, ymd, ts0, data, err, used, sse_fb, sse_skip,
                    0.0, cached, None, 0, False, False, True)
        zse_skip = bool(cooldown_until.get("szse", 0))
        if zse_skip:
            tz0 = time.time()
            zdata, zerr, zused, zse_fb = None, None, 0, False
        else:
            tz0 = time.time()
            zdata, zerr, zused, zse_fb = _fetch_exchange_with_fallback(
                ymd, _fetch_szse_summary_raw, _fetch_szse_summary_ak,
                retries=max_attempts, retry_interval=retry_sleep)
            if zerr is not None:
                cooldown_until["szse"] = _mark_exchange_cooldown(db_path, "szse")
        return (day, ymd, ts0, data, err, used, sse_fb, sse_skip,
                tz0, zdata, zerr, zused, zse_fb, zse_skip, False)

    frames = []
    empty_sse: list[str] = []
    empty_szse: list[str] = []
    sse_fail = szse_fail = szse_cached = sse_fb_n = szse_fb_n = sse_skip_n = szse_skip_n = 0
    sse_cd_logged = szse_cd_logged = False
    total = len(eff_days)
    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="sse-szse-mc") as pool:
        for idx, (day, ymd, ts0, data, err, used, sse_fb, sse_skip,
                  tz0, zdata, zerr, zused, zse_fb, zse_skip, zcached) in enumerate(
                pool.map(fetch_pair, eff_days), start=1):
            row = {"trade_date": day, "source": SOURCE_EXCHANGE, "collected_at": collected_at}
            if sse_skip:
                sse_skip_n += 1
            if zse_skip:
                szse_skip_n += 1
            if sse_fb:
                sse_fb_n += 1
                row["source"] = SOURCE_EXCHANGE_AK
            if sse_skip:
                pass
            elif err is not None:
                sse_fail += 1
                reason = describe_failure(err, extra=f"接口=sse_deal_daily | date={ymd}")
                report(monitor, category="交易", key="trade.sse_deal_daily",
                       name="上交所每日概况",
                       status="failed", params={"date": ymd}, started=ts0,
                       attempts=used, rows=0, error=reason)
                logger.warning("[%s·上交所] %s 失败：%s", tag, day, reason)
                if not sse_cd_logged and db_path:
                    logger.warning(
                        "[%s·上交所] 已进入失败冷却：后续采集跳过上交所请求"
                        "（需在运维监控-任务中心手动恢复），避免持续撞封禁", tag)
                    sse_cd_logged = True
            elif data is None:
                empty_sse.append(day)
            else:
                row.update(data)
                if sse_fb:
                    logger.warning("[%s·上交所] %s 官方直连失败，已用备用源（akshare 封装）成功",
                                   tag, day)
                report(monitor, category="交易", key="trade.sse_deal_daily",
                       name="上交所每日概况",
                       status="success",
                       params=({"date": ymd, "fallback": "akshare"} if sse_fb else {"date": ymd}),
                       started=ts0, attempts=used, rows=1)

            if zcached:
                szse_cached += 1
                row.update(zdata or {})
            elif zse_skip:
                pass
            elif zerr is not None:
                szse_fail += 1
                reason = describe_failure(zerr, extra=f"接口=szse_summary | date={ymd}")
                report(monitor, category="交易", key="trade.szse_summary",
                       name="深交所证券类别统计",
                       status="failed", params={"date": ymd}, started=tz0,
                       attempts=zused, rows=0, error=reason)
                logger.warning("[%s·深交所] %s 失败：%s", tag, day, reason)
                if not szse_cd_logged and db_path:
                    logger.warning(
                        "[%s·深交所] 已进入失败冷却：后续采集跳过深交所请求"
                        "（%s 到期自动恢复后续请求，不自动重跑本批跳过日期），避免持续撞封禁",
                        tag,
                        datetime.fromtimestamp(
                            int(cooldown_until.get("szse", 0) or time.time()
                                + EXCHANGE_FAIL_COOLDOWN_SECONDS)
                        ).strftime("%m-%d %H:%M"))
                    szse_cd_logged = True
            elif zdata is None:
                empty_szse.append(day)
            else:
                row.update(zdata)
                if zse_fb:
                    szse_fb_n += 1
                    row["source"] = SOURCE_EXCHANGE_AK
                    logger.warning("[%s·深交所] %s 官方直连失败，已用备用源（akshare 封装）成功",
                                   tag, day)
                report(monitor, category="交易", key="trade.szse_summary",
                       name="深交所证券类别统计",
                       status="success",
                       params=({"date": ymd, "fallback": "akshare"} if zse_fb else {"date": ymd}),
                       started=tz0, attempts=zused, rows=1)

            if pd.notna(row.get("sse_amount")) or pd.notna(row.get("szse_amount")):
                frames.append(row)
            if total >= 250 and (idx % 250 == 0 or idx == total):
                logger.info("[%s] 采集进度 %d/%d 天（当前 %s，已收集有效 %d 天）",
                            tag, idx, total, day, len(frames))
    logger.info("[%s] 本批抓取结束：交易日 %d 天，有效汇总行 %d 天，接口异常 沪%d / 深%d 次%s%s%s",
                tag, total, len(frames), sse_fail, szse_fail,
                f"（深交所 {szse_cached} 天复用库内已有原值）" if szse_cached else "",
                f"（备用 akshare 源成功 沪{sse_fb_n}/深{szse_fb_n} 次）"
                if (sse_fb_n or szse_fb_n) else "",
                f"（失败冷却跳过 沪{sse_skip_n}/深{szse_skip_n} 天）"
                if (sse_skip_n or szse_skip_n) else "")
    if empty_sse or empty_szse:
        logger.warning(
            "[%s] 官方返回无有效行的交易日：沪 %d 天%s、深 %d 天%s（不记接口失败，不写脏行）",
            tag, len(empty_sse), f"（如 {', '.join(empty_sse[:5])}）" if empty_sse else "",
            len(empty_szse), f"（如 {', '.join(empty_szse[:5])}）" if empty_szse else "")
    if not frames:
        return pd.DataFrame()
    return pd.DataFrame(frames)


def _collect_margin(start_date: str, end_date: str, *, retries: int,
                    retry_interval: float, monitor, collected_at: str) -> pd.DataFrame:
    """采集两融账户 13 列原始数据（T-1，长历史接口）。"""
    import akshare as ak

    started = time.time()
    raw = fetch_with_retry(ak.stock_margin_account_info,
                           retries=retries, retry_interval=retry_interval)
    if raw.empty:
        reason = "两融账户接口返回空数据"
        report(monitor, category="交易", key="trade.margin_account", name="两融账户信息",
               status="failed", params={"start": start_date, "end": end_date},
               started=started, attempts=retries, rows=0, error=reason)
        logger.warning("[交易·两融] %s", reason)
        return pd.DataFrame()
    raw = raw.copy()
    raw["日期"] = pd.to_datetime(raw["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
    raw = raw.dropna(subset=["日期"])
    raw = raw[(raw["日期"] >= start_date) & (raw["日期"] <= end_date)]
    if raw.empty:
        report(monitor, category="交易", key="trade.margin_account", name="两融账户信息",
               status="success", params={"start": start_date, "end": end_date},
               started=started, attempts=retries, rows=0)
        return pd.DataFrame()
    rename = {
        "日期": "trade_date", "融资余额": "financing_balance", "融券余额": "securities_balance",
        "融资买入额": "financing_buy", "融券卖出额": "securities_sell",
        "平均维持担保比例": "margin_ratio", "有融资融券负债的投资者数量": "debt_investors",
        "担保物总价值": "collateral_value", "参与交易的投资者数量": "active_investors",
        "个人投资者数量": "individual_investors", "机构投资者数量": "institutional_investors",
        "证券公司数量": "broker_count", "营业部数量": "branch_count",
    }
    out = raw.rename(columns=rename)
    out = out[[c for c in rename.values() if c in out.columns]].copy()
    out["source"] = SOURCE_MARGIN
    out["collected_at"] = collected_at
    report(monitor, category="交易", key="trade.margin_account", name="两融账户信息",
           status="success", params={"start": start_date, "end": end_date,
                                     "interface": "stock_margin_account_info"},
           started=started, attempts=retries, rows=len(out))
    logger.info("[交易·两融] 采集 %d 行（%s ~ %s）", len(out), start_date, end_date)
    return out


def _breadth_from_snapshot(start_date: str, end_date: str, *, db_path,
                           collected_at: str) -> pd.DataFrame:
    """MCP 失败时从快照派生涨跌家数：优先已落库快照，其次实时新浪（仅当日）。"""
    have = set()
    if db_path:
        existing = storage.read_trade_raw(db_path, "breadth", start=start_date, end=end_date)
        if not existing.empty:
            have = {str(d)[:10] for d in existing["trade_date"]}
    requested = {d.strftime("%Y-%m-%d") for d in pd.date_range(start_date, end_date)
                 if d.weekday() < 5}
    missing_days = sorted(requested - have)
    if not missing_days:
        return pd.DataFrame()

    rows = []
    if db_path:
        snap = storage.read_trade_raw(db_path, "snapshot", start=start_date, end=end_date)
        if not snap.empty:
            for day, group in snap.groupby("trade_date"):
                day = str(day)[:10]
                if day in have:  # 已有原数据不覆盖
                    continue
                pct = pd.to_numeric(group.get("pct_change"), errors="coerce")
                rows.append({
                    "trade_date": day,
                    "up_count": int((pct > 0).sum()),
                    "down_count": int((pct < 0).sum()),
                    "flat_count": int((pct == 0).sum() + pct.isna().sum()),
                    "source": SOURCE_BREADTH_SINA,
                    "collected_at": collected_at,
                })
    if rows:
        return pd.DataFrame(rows)

    # 已落库快照无覆盖时才走实时新浪；快照只有当日，不能补历史
    snap = ak_compat.resolve("stock_zh_a_spot")()
    day = sina_snapshot_trade_date()
    if not (start_date <= day <= end_date):
        raise RuntimeError(
            f"新浪快照仅覆盖 {day}，不在请求区间 {start_date}~{end_date}；历史日期禁止跨日降级"
        )
    if day in have:
        return pd.DataFrame()
    pct = pd.to_numeric(snap.get("涨跌幅"), errors="coerce")
    return pd.DataFrame([{
        "trade_date": day,
        "up_count": int((pct > 0).sum()),
        "down_count": int((pct < 0).sum()),
        "flat_count": int((pct == 0).sum() + pct.isna().sum()),
        "source": SOURCE_BREADTH_SINA,
        "collected_at": collected_at,
    }])


def _breadth_all_present(db_path, start_date: str, end_date: str) -> bool:
    """请求区间内的工作日涨跌家数是否均已落库，避免已有时误报失败。"""
    if not db_path:
        return False
    requested = {d.strftime("%Y-%m-%d") for d in pd.date_range(start_date, end_date)
                 if d.weekday() < 5}
    if not requested:
        return False
    existing = storage.read_trade_raw(db_path, "breadth", start=start_date, end=end_date)
    have = {str(d)[:10] for d in existing["trade_date"]} if not existing.empty else set()
    return requested <= have


def _collect_breadth(start_date: str, end_date: str, *, monitor,
                     collected_at: str, db_path=None) -> pd.DataFrame:
    """按明确区间采集涨跌家数（东财 MCP），失败降级新浪快照并留痕。"""
    started = time.time()
    try:
        _breadth = _backfill_module("backfill_trade_breadth")
        SOURCE, parse_breadth = _breadth.SOURCE, _breadth.parse_breadth
        mcp_call = _backfill_module("backfill_trade_eastmoney").mcp_call

        query = (f"东方财富全A(沪深京)(800004.EI)指数在{start_date}至{end_date}每个交易日的"
                 "上涨家数、下跌家数、平盘家数，请完整列出所有交易日")
        got = parse_breadth(mcp_call(query, tool="mx_comprehensive_finance_data"))
        rows = [{
            "trade_date": day, "up_count": rec.get("up_count"),
            "down_count": rec.get("down_count"), "flat_count": rec.get("flat_count"),
            "source": SOURCE, "collected_at": collected_at,
        } for day, rec in sorted(got.items()) if start_date <= day <= end_date]
        df = pd.DataFrame(rows)
        report(monitor, category="交易", key="trade.market_breadth", name="涨跌家数",
               status="success", params={"start": start_date, "end": end_date},
               started=started, attempts=1, rows=len(df))
        return df
    except Exception as exc:  # noqa: BLE001 - 外部数据不可用时降级新浪
        fallback_error = ""
        try:
            df = _breadth_from_snapshot(start_date, end_date, db_path=db_path,
                                        collected_at=collected_at)
            if not df.empty:
                report(monitor, category="交易", key="trade.market_breadth", name="涨跌家数(新浪降级)",
                       status="success",
                       params={"start": start_date, "end": end_date,
                               "degraded_from": "mx_comprehensive_finance_data"},
                       started=started, attempts=1, rows=len(df),
                       error=describe_failure(exc))
                logger.warning("[交易·涨跌家数] MCP 失败，已降级新浪快照派生 %d 日：%s",
                               len(df), exc)
                return df
            if _breadth_all_present(db_path, start_date, end_date):
                report(monitor, category="交易", key="trade.market_breadth", name="涨跌家数(已存在跳过)",
                       status="success",
                       params={"start": start_date, "end": end_date,
                               "skipped_existing": True},
                       started=started, attempts=1, rows=0,
                       error=describe_failure(exc))
                logger.info("[交易·涨跌家数] MCP 失败，但请求区间原始数据已存在，跳过降级：%s", exc)
                return df
        except Exception as fb_exc:  # noqa: BLE001
            fallback_error = f"；新浪降级失败：{describe_failure(fb_exc)}"
        reason = describe_failure(exc) + fallback_error
        report(monitor, category="交易", key="trade.market_breadth", name="涨跌家数",
               status="failed", params={"start": start_date, "end": end_date},
               started=started, attempts=1, rows=0, error=reason)
        logger.warning("[交易·涨跌家数] 采集失败：%s", reason)
        return pd.DataFrame()


def _collect_congestion(start_date: str, end_date: str, *, monitor,
                        collected_at: str) -> pd.DataFrame:
    """按明确区间采集成交集中度（乐咕同源接口 + 最新表）。"""
    started = time.time()
    try:
        _congestion = _backfill_module("backfill_trade_congestion")
        fetch_api_items = _congestion.fetch_api_items
        parse_api_items = _congestion.parse_api_items
        parse_latest_table = _congestion.parse_latest_table

        items, html = fetch_api_items()
        values: dict[str, dict] = {}
        values.update(parse_api_items(items, start_date, end_date))
        values.update(parse_latest_table(html, start_date, end_date))
        rows = []
        for day in sorted(values):
            row = dict(values[day])
            row["collected_at"] = collected_at
            rows.append(row)
        df = pd.DataFrame(rows)
        report(monitor, category="交易", key="trade.congestion", name="成交集中度",
               status="success", params={"start": start_date, "end": end_date},
               started=started, attempts=1, rows=len(df))
        return df
    except Exception as exc:  # noqa: BLE001 - 外部数据不可用时只记失败
        report(monitor, category="交易", key="trade.congestion", name="成交集中度",
               status="failed", params={"start": start_date, "end": end_date},
               started=started, attempts=1, rows=0, error=describe_failure(exc))
        logger.warning("[交易·成交集中度] 采集失败：%s", exc)
        return pd.DataFrame()


def _premium_request_years(start_date: str) -> str:
    """近一年区间用 years=1 减少流量；跨年/历史回补用 years=-1 取全历史。"""
    try:
        start = datetime.strptime(str(start_date)[:10], "%Y-%m-%d").date()
    except ValueError:
        return "-1"
    return "1" if (_date.today() - start).days <= 330 else "-1"


def _collect_risk_premium(start_date: str, end_date: str, *, monitor,
                          collected_at: str, retries: int = 3,
                          retry_interval: float = 2.0,
                          series_codes: list[str] | None = None) -> pd.DataFrame:
    """直接采集权益溢价与指数 PE 采集序列（韭圈儿/投研工作台），可按 series_codes 单独采集。

    30 个采集序列分属两个接口（series_codes 省略/为空 = 全部采集）：
      - equity-bond（4 序列）：`tab/code` 区分
        hs300_fed(tab=fed, code=000300.SH) / wind_a_fed(tab=fed, code=881001.WI)
        hs300_dividend(tab=dividend, code=000300.SH) / wind_a_dividend(tab=dividend, code=881001.WI)
      - index-valuation/history（中证红利 2 序列 + 指数 PE 12 序列 + 指数 PB 12 序列）：`code/metric` 区分
        csi_dividend_fed(metric=premium_diff) / csi_dividend_yield(metric=xilv)，code=000922.CSI；
        指数 PE 12 序列 metric=pe（科创50/创业板指/上证指数/科创综指/中证500/中证1000/中证2000/
        纳斯达克100/标普500/沪深300/中证红利/万得全A）；指数 PB 12 序列 metric=pb（同一指数清单），years2=10。
    派生序列（csi_dividend 与 sh_fed / kc50_fed / cyb_fed / csi500_fed）不在采集层生成，由数据处理阶段按股息率/PE 与当日 cn_10y 计算并写入现有原始长表。
    每序列独立重试与监控（`trade.risk_premium.{series_code}`），单个序列失败不影响其余
    序列落库；只采集所选序列，完成度按本次所选采集序列判定（见 pipeline `all_required`）。
    """
    wanted = None
    if series_codes:
        wanted = {str(c).strip() for c in series_codes if str(c).strip()}
        unknown = wanted - set(RISK_PREMIUM_BY_CODE)
        if unknown:
            raise ValueError(f"未知权益溢价/指数PE序列：{', '.join(sorted(unknown))}")
    import requests

    base_headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Referer": "https://www.funddb.cn/indicators?tab=gap",
    }
    years = _premium_request_years(start_date)
    frames: list[pd.DataFrame] = []
    failures: list[str] = []

    for spec in COLLECTED_RISK_PREMIUM_SERIES:
        if wanted is not None and spec["code"] not in wanted:
            continue
        code, name = spec["code"], spec["name"]
        api = spec.get("api", "equity-bond")
        started = time.time()
        if api == "index-valuation":
            url = FUNDDB_INDEX_VALUATION_API
            params = {"code": spec["index"], "metric": spec["metric"], "years2": "10"}
            req_headers = {**base_headers,
                           "Referer": f"https://www.funddb.cn/index/{spec['index']}"}
            source_name = SOURCE_INDEX_VALUATION
            report_params = {"start": start_date, "end": end_date,
                             "code": spec["index"], "metric": spec["metric"],
                             "years2": "10", "series_code": code}
            api_label = "指数估值接口"
        else:
            url = FUNDDB_EQUITY_BOND_API
            params = {
                "tab": spec["tab"], "code": spec["index"], "mode": "diff",
                "years": years, "years2": "5",
            }
            req_headers = base_headers
            source_name = SOURCE_RISK_PREMIUM
            report_params = {"start": start_date, "end": end_date,
                             "tab": spec["tab"], "code": spec["index"],
                             "mode": "diff", "series_code": code}
            api_label = "股债性价比接口"

        def fetch() -> pd.DataFrame:
            resp = requests.get(url, params=params, headers=req_headers, timeout=60)
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("series"), list):
                raise RuntimeError(f"{api_label}返回异常：{str(payload)[:200]}")
            if not payload["series"]:
                raise RuntimeError(f"{api_label}返回空序列")
            return pd.DataFrame(payload["series"])

        try:
            source_df = fetch_with_retry(fetch, retries=retries,
                                          retry_interval=retry_interval)
            if source_df.empty:
                raise RuntimeError(f"{api_label}未返回可用数据")
            rows = []
            for _, item in source_df.iterrows():
                day = str(item.get("date", ""))[:10]
                if not day or not (start_date <= day <= end_date):
                    continue
                rows.append({
                    "trade_date": day,
                    "series_code": code,
                    "series_name": name,
                    "risk_premium": item.get("value"),
                    "ratio": item.get("ratio"),
                    "close": item.get("close"),
                    "ma70": item.get("ma70"),
                    "avg": item.get("avg", item.get("roll_avg")),
                    "upper1std": item.get("upper1std"),
                    "lower1std": item.get("lower1std"),
                    "upper2std": item.get("upper2std"),
                    "lower2std": item.get("lower2std"),
                    "source": source_name,
                    "collected_at": collected_at,
                })
            df = pd.DataFrame(rows)
            report(monitor, category="交易", key=f"trade.risk_premium.{code}", name=name,
                   status="success", params=report_params,
                   started=started, attempts=1, rows=len(df))
            if not df.empty:
                frames.append(df)
        except Exception as exc:  # noqa: BLE001 - 单序列失败隔离，不阻断其余序列
            reason = describe_failure(exc)
            failures.append(f"{code}: {reason}")
            report(monitor, category="交易", key=f"trade.risk_premium.{code}", name=name,
                   status="failed", params=report_params,
                   started=started, attempts=retries, rows=0, error=reason)
            logger.warning("[交易·权益溢价] %s 采集失败：%s", name, reason)

    if not frames:
        if failures:
            logger.warning("[交易·权益溢价] 本次所选序列全部失败：%s", "；".join(failures))
        return pd.DataFrame()
    return pd.concat(frames, ignore_index=True, sort=False)


def _fetch_bond_china_yield(ak, start_date: str, end_date: str, *, retries: int,
                            retry_interval: float) -> tuple[pd.DataFrame, list[str]]:
    """分段调用 ak.bond_china_yield 并合并去重，返回 (DataFrame, 警告列表)。

    上游单次查询跨度超过约 1 年即静默返回 0 行且不报错；这里按
    BOND_CHINA_MAX_SPAN_DAYS 天分段调用，并把异常 / 长区间空返记入 warnings，
    供监控作为部分错误显式上报（不再出现 success + partial_errors=None）。
    """
    start_d = _date.fromisoformat(start_date)
    end_d = _date.fromisoformat(end_date)
    if start_d > end_d:
        return pd.DataFrame(), []
    frames: list[pd.DataFrame] = []
    warnings: list[str] = []
    cursor = start_d
    while cursor <= end_d:
        chunk_end = min(cursor + timedelta(days=BOND_CHINA_MAX_SPAN_DAYS - 1), end_d)
        s, e = cursor.strftime("%Y-%m-%d"), chunk_end.strftime("%Y-%m-%d")
        try:
            chunk = fetch_with_retry(
                lambda s=s, e=e: ak.bond_china_yield(
                    start_date=s.replace("-", ""), end_date=e.replace("-", "")),
                retries=retries, retry_interval=retry_interval)
            if chunk is not None and not chunk.empty:
                frames.append(chunk)
            elif (chunk_end - cursor).days >= 7:
                # 单日 / 几天（节假日）空返属正常；跨周的整段空返大概率是上游限制或故障
                warnings.append(f"中国国债收益率(bond_china_yield) {s}~{e} 返回空")
        except Exception as exc:  # noqa: BLE001 - 单段失败不阻断其它分段
            warnings.append(f"中国国债收益率(bond_china_yield) {s}~{e}：{describe_failure(exc)}")
            logger.warning("[交易·国债] 中国国债收益率分段 %s~%s 失败：%s", s, e, exc)
        cursor = chunk_end + timedelta(days=1)
    if not frames:
        return pd.DataFrame(), warnings
    out = pd.concat(frames, ignore_index=True, sort=False)
    if "日期" in out.columns:
        out["日期"] = out["日期"].astype(str)
        # 同一天会返回多条不同曲线（国债 / 国开债 / 地方债…），必须按「曲线 + 日期」去重，
        # 只按日期去重会把国债曲线挤掉
        keys = [c for c in ("曲线名称", "日期") if c in out.columns]
        out = out.drop_duplicates(subset=keys, keep="last")
    if len(warnings) > 6:
        warnings = warnings[:5] + [f"…另有 {len(warnings) - 5} 段中国国债分段异常"]
    return out, warnings


def _collect_bond_yield(start_date: str, end_date: str, *, monitor,
                        collected_at: str, retries: int = 3,
                        retry_interval: float = 2.0) -> pd.DataFrame:
    """采集中美国债收益率（中国/美国各 1、2、5、10、30 年期）。

    三个数据源职责分明，均只取源值、不做任何派生计算：
      - 中国 1/5/10/30 年：bond_china_yield「中债国债收益率曲线」
      - 中国 2 年 + 美国 2/5/10/30 年：bond_zh_us_yield_em（一次返回中美两国，历史可回溯到 1990 年代）
      - 美国 1 年：bond_gb_us_sina(美国1年期国债) 的 close（新浪仅 2023-01 起，更早留空）

    三个源按交易日合并为一行：任一源当日有值即落库，缺的期限列留 NaN，
    不做跨日插值、不回填，避免把非当日数据伪装成当日观测。
    """
    import akshare as ak

    started = time.time()
    frames: list[pd.DataFrame] = []
    errors: list[str] = []

    # ① 中国 1/5/10/30 年（国债收益率曲线，含 1 年期）：上游单次跨度有限，长区间分段采集
    try:
        cn, cn_warnings = _fetch_bond_china_yield(
            ak, start_date, end_date, retries=retries, retry_interval=retry_interval)
        errors.extend(cn_warnings)
        if not cn.empty and "曲线名称" in cn.columns:
            cn = cn[cn["曲线名称"].astype(str).str.contains("国债", na=False)].copy()
        if not cn.empty:
            cn["trade_date"] = pd.to_datetime(cn["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
            cn = cn.dropna(subset=["trade_date"])
            out = pd.DataFrame({"trade_date": cn["trade_date"]})
            for term in CN_BOND_CHINA_TERMS:
                col = f"{term}年"
                out[f"cn_{term}y"] = (pd.to_numeric(cn[col], errors="coerce")
                                      if col in cn.columns else pd.NA)
            frames.append(out)
        elif not cn_warnings:
            # 中国源空返必须显式记为部分错误，避免「success + partial_errors=None」掩盖缺数
            errors.append(f"中国国债收益率(bond_china_yield)：区间 {start_date}~{end_date} 返回空")
            logger.warning("[交易·国债] 中国国债收益率返回空（%s ~ %s）", start_date, end_date)
    except Exception as exc:  # noqa: BLE001 - 单源失败不影响其它期限
        errors.append(f"中国国债收益率(bond_china_yield)：{describe_failure(exc)}")
        logger.warning("[交易·国债] 中国国债收益率失败：%s", exc)

    # ② 美国 5/10/30 年（bond_zh_us_yield_em，历史长）
    try:
        us = fetch_with_retry(lambda: ak.bond_zh_us_yield_em(start_date="19900101"),
                              retries=retries, retry_interval=retry_interval)
        if not us.empty:
            us["trade_date"] = pd.to_datetime(us["日期"], errors="coerce").dt.strftime("%Y-%m-%d")
            us = us.dropna(subset=["trade_date"])
            us = us[(us["trade_date"] >= start_date) & (us["trade_date"] <= end_date)]
            out = pd.DataFrame({"trade_date": us["trade_date"]})
            for term in BOND_YIELD_TERMS:
                if term == 1:  # 该接口未提供 1 年期，由 ③ 补齐
                    continue
                col = f"美国国债收益率{term}年"
                out[f"us_{term}y"] = (pd.to_numeric(us[col], errors="coerce")
                                      if col in us.columns else pd.NA)
            # 中国 2 年期：中债曲线无 2 年列，由东财同一接口的「中国国债收益率2年」提供
            if 2 in BOND_YIELD_TERMS:
                cn2_col = "中国国债收益率2年"
                out["cn_2y"] = (pd.to_numeric(us[cn2_col], errors="coerce")
                                if cn2_col in us.columns else pd.NA)
            if "us_5y" in out.columns or "us_10y" in out.columns:
                frames.append(out)
    except Exception as exc:  # noqa: BLE001
        errors.append(f"美国国债收益率(bond_zh_us_yield_em)：{describe_failure(exc)}")
        logger.warning("[交易·国债] 美国国债收益率失败：%s", exc)

    # ③ 美国 1 年期（新浪，仅 2023-01 起）
    try:
        u1 = fetch_with_retry(lambda: ak.bond_gb_us_sina(symbol="美国1年期国债"),
                              retries=retries, retry_interval=retry_interval)
        if not u1.empty and "close" in u1.columns:
            u1 = u1.copy()
            u1["trade_date"] = pd.to_datetime(u1["date"], errors="coerce").dt.strftime("%Y-%m-%d")
            u1 = u1.dropna(subset=["trade_date"])
            u1 = u1[(u1["trade_date"] >= start_date) & (u1["trade_date"] <= end_date)]
            if not u1.empty:
                frames.append(pd.DataFrame({
                    "trade_date": u1["trade_date"],
                    "us_1y": pd.to_numeric(u1["close"], errors="coerce"),
                }))
    except Exception as exc:  # noqa: BLE001
        errors.append(f"美国1年期国债(bond_gb_us_sina)：{describe_failure(exc)}")
        logger.warning("[交易·国债] 美国1年期失败：%s", exc)

    if not frames:
        reason = "；".join(errors) or f"区间 {start_date}~{end_date} 无国债收益率数据"
        report(monitor, category="交易", key="trade.bond_yield", name="国债收益率(中/美 1·2·5·10·30年)",
               status="failed", params={"start": start_date, "end": end_date},
               started=started, attempts=retries, rows=0, error=reason)
        logger.warning("[交易·国债] 采集失败：%s", reason)
        return pd.DataFrame()

    merged = frames[0]
    for f in frames[1:]:
        merged = merged.merge(f, on="trade_date", how="outer")
    merged = merged[(merged["trade_date"] >= start_date)
                    & (merged["trade_date"] <= end_date)]
    # 某个源整段缺数时仍补齐对应列为 NaN，保持 10 列结构一致（缺值落库为 NULL）
    for term in BOND_YIELD_TERMS:
        for prefix in ("cn", "us"):
            col = f"{prefix}_{term}y"
            if col not in merged.columns:
                merged[col] = float("nan")
    merged = merged.sort_values("trade_date").reset_index(drop=True)
    merged["source"] = SOURCE_BOND_YIELD
    merged["collected_at"] = collected_at

    report(monitor, category="交易", key="trade.bond_yield", name="国债收益率(中/美 1·2·5·10·30年)",
           status="success", params={"start": start_date, "end": end_date,
                                     "partial_errors": errors or None},
           started=started, attempts=retries, rows=len(merged),
           error="；".join(errors))
    logger.info("[交易·国债] 采集 %d 行（%s ~ %s）%s", len(merged), start_date, end_date,
                f"，部分源失败：{errors}" if errors else "")
    return merged



def _futures_num(value):
    """源值转浮点：缺值/非数字返回 None（原值落库，不做单位换算）。"""
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    if num != num:  # NaN
        return None
    return num


def _futures_int(value):
    num = _futures_num(value)
    return int(num) if num is not None else None


def _futures_contract_key(symbol, variety) -> tuple[int, int] | None:
    """解析合约代码 `{品种}{YY}{MM}` → (YY, MM)；不匹配返回 None。"""
    text = str(symbol or "").strip().upper()
    head = str(variety or "").strip().upper()
    if not head or not text.startswith(head) or len(text) != len(head) + 4:
        return None
    tail = text[len(head):]
    if not tail.isdigit():
        return None
    month = int(tail[2:])
    if not 1 <= month <= 12:
        return None
    return int(tail[:2]), month


def _fetch_futures_rank(trade_date: str) -> pd.DataFrame:
    """中金所会员持仓排名（成交量/多单/空单三张榜，rank=999 为前20合计）。"""
    fn = ak_compat.resolve("futures_rank_table_cffex")
    df = fn(date=str(trade_date).replace("-", ""), symbols="IF,IH,IC,IM")
    return df if isinstance(df, pd.DataFrame) else pd.DataFrame()


def _fetch_futures_daily(trade_date: str) -> pd.DataFrame:
    """中金所全部合约日行情（含官方结算价 settle）。"""
    fn = ak_compat.resolve("futures_daily_cffex")
    df = fn(date=str(trade_date).replace("-", ""))
    return df if isinstance(df, pd.DataFrame) else pd.DataFrame()


def _fetch_futures_index(spot_code: str) -> pd.DataFrame:
    """新浪基准指数日线（与指数采集同一接口），返回 date/close 原始列。"""
    symbol = INDEX_FUTURES_INDEX_SYMBOLS.get(spot_code)
    if not symbol:
        return pd.DataFrame()
    return ak_compat.index_daily(symbol=symbol)


def _normalize_index_series(raw: pd.DataFrame) -> pd.DataFrame:
    """指数日线 → trade_date / close / spot_change（收盘 − 前一交易日收盘）。"""
    if raw is None or raw.empty or "date" not in raw.columns or "close" not in raw.columns:
        return pd.DataFrame(columns=["trade_date", "close", "spot_change"])
    df = raw[["date", "close"]].copy()
    df["trade_date"] = pd.to_datetime(df["date"], errors="coerce").dt.strftime("%Y-%m-%d")
    df["close"] = pd.to_numeric(df["close"], errors="coerce")
    df = df.dropna(subset=["trade_date", "close"]).sort_values("trade_date").reset_index(drop=True)
    df["spot_change"] = df["close"].diff()
    return df[["trade_date", "close", "spot_change"]]


def _load_index_series(*, retries: int = 3,
                       retry_interval: float = 2.0) -> tuple[dict[str, pd.DataFrame], dict[str, str]]:
    """一次拉取四品种基准指数全历史（并按日算好涨跌），失败记录原因供品种级报错。"""
    series: dict[str, pd.DataFrame] = {}
    errors: dict[str, str] = {}
    for _, _, spot_code in INDEX_FUTURES_SPECS:
        if spot_code in series or spot_code in errors:
            continue
        last_exc: Exception | None = None
        for attempt in range(1, max(1, int(retries or 1)) + 1):
            try:
                series[spot_code] = _normalize_index_series(_fetch_futures_index(spot_code))
                last_exc = None
                break
            except Exception as exc:  # noqa: BLE001 - 单指数失败只影响对应品种
                last_exc = exc
                if attempt < max(1, int(retries or 1)) and retry_interval:
                    time.sleep(retry_interval)
        if last_exc is not None:
            errors[spot_code] = describe_failure(last_exc)
    return series, errors


def _futures_contract_stats(daily_df: pd.DataFrame, variety: str) -> pd.DataFrame:
    """从日行情中提取某品种各合约的成交量/持仓量（按合约代码解析校验）。"""
    cols = ["symbol", "volume", "open_interest"]
    if daily_df is None or daily_df.empty or "symbol" not in daily_df.columns:
        return pd.DataFrame(columns=cols)
    symbols = daily_df["symbol"].astype(str).str.strip()
    valid = symbols.map(lambda sym: _futures_contract_key(sym, variety)).notna()
    if not valid.any():
        return pd.DataFrame(columns=cols)
    sub = daily_df.loc[valid, ["symbol"]].copy()
    sub["symbol"] = symbols[valid].to_numpy()
    sub["volume"] = (
        pd.to_numeric(daily_df.loc[valid, "volume"], errors="coerce").fillna(0)
        if "volume" in daily_df.columns
        else pd.Series(0.0, index=sub.index)
    )
    sub["open_interest"] = (
        pd.to_numeric(daily_df.loc[valid, "open_interest"], errors="coerce").fillna(0)
        if "open_interest" in daily_df.columns
        else pd.Series(0.0, index=sub.index)
    )
    return sub.reset_index(drop=True)


def _max_contract_symbol(stats: pd.DataFrame, primary: str, secondary: str) -> str:
    ordered = stats.sort_values([primary, secondary, "symbol"],
                                ascending=[False, False, True])
    return str(ordered.iloc[0]["symbol"])


def _advance_main_contract(current: str | None, daily_df: pd.DataFrame,
                           variety: str) -> str | None:
    """按东财主力连续规则（中金所）返回下一交易日生效的主力合约。

    - 收盘后判定、下一交易日切换；
    - 当日成交量与持仓量同为最大的合约 → 成为新主力；
    - 当前主力既非成交量最大也非持仓量最大 → 必须让位，中金所新主力取成交量最大合约；
    - 其余情况维持当前主力不变；无当前主力（区间首日）取成交量最大合约。
    """
    stats = _futures_contract_stats(daily_df, variety)
    if stats.empty:
        return current
    vol_best = _max_contract_symbol(stats, "volume", "open_interest")
    oi_best = _max_contract_symbol(stats, "open_interest", "volume")
    if current is None:
        return vol_best
    if vol_best == oi_best:
        return vol_best
    if current != vol_best and current != oi_best:
        return vol_best
    return current


def _rank_summary_for(rank_df: pd.DataFrame, contract: str) -> pd.Series | None:
    """从排名数据中取指定合约的 rank=999 前20会员汇总行。"""
    if rank_df is None or rank_df.empty:
        return None
    if "rank" not in rank_df.columns or "symbol" not in rank_df.columns:
        return None
    symbols = rank_df["symbol"].astype(str).str.strip()
    ranks = pd.to_numeric(rank_df["rank"], errors="coerce")
    hit = rank_df[(ranks == 999) & (symbols == str(contract or "").strip())]
    if hit.empty:
        return None
    return hit.iloc[0]


def _futures_metric_row(trade_date: str, variety: str, variety_name: str, spot_code: str,
                        contract: str, summary, settle: float, spot_close: float,
                        spot_change: float | None, collected_at: str) -> dict:
    """拼一行标准 18 列口径的持仓+基差记录（主力表与全合约表共用）。"""
    long_oi = _futures_int(summary.get("long_open_interest"))
    long_chg = _futures_int(summary.get("long_open_interest_chg"))
    short_oi = _futures_int(summary.get("short_open_interest"))
    short_chg = _futures_int(summary.get("short_open_interest_chg"))
    return {
        "trade_date": trade_date,
        "variety": variety,
        "variety_name": variety_name,
        "spot_code": spot_code,
        "contract": contract,
        "long_oi": long_oi,
        "long_oi_chg": long_chg,
        "short_oi": short_oi,
        "short_oi_chg": short_chg,
        "net_position": long_oi - short_oi,
        "futures_settle": settle,
        "spot_close": spot_close,
        "spot_change": round(spot_change, 4) if spot_change is not None else None,
        "basis": round(spot_close - settle, 4),
        "source": SOURCE_INDEX_FUTURES,
        "collected_at": collected_at,
    }


def _build_futures_day_rows(trade_date: str, rank_df: pd.DataFrame, daily_df: pd.DataFrame,
                            index_series: dict[str, pd.DataFrame], *,
                            collected_at: str,
                            index_errors: dict[str, str] | None = None,
                            main_contracts: dict[str, str | None] | None = None,
                            contract_rows_out: list[dict] | None = None,
                            contract_warnings_out: list[str] | None = None
                            ) -> tuple[list[dict], dict[str, str]]:
    """单交易日四品种：主力合约汇总持仓+结算价+基准指数→一行/品种，并产出全合约行。

    main_contracts 为当日生效的主力合约（由前一交易日收盘量仓按东财主力连续规则判定）；
    缺省时按当日成交量最大合约（区间首日/单日采集）初始化。
    返回 (主力 rows, errors)，errors 为品种 → 缺失原因；主力缺任一项不落该品种，避免半行数据。
    传入 ``contract_rows_out`` 时追加当日全部挂牌合约行（每合约一行，同一口径）；
    非主力合约缺汇总行/结算价则跳过并记入 ``contract_warnings_out``，不影响主力行成败。
    """
    rows: list[dict] = []
    errors: dict[str, str] = {}
    daily_by_symbol: dict[str, pd.Series] = {}
    if daily_df is not None and not daily_df.empty and "symbol" in daily_df.columns:
        for _, rec in daily_df.iterrows():
            daily_by_symbol[str(rec.get("symbol") or "").strip()] = rec
    summaries: dict[str, pd.Series] = {}
    if (rank_df is not None and not rank_df.empty
            and "rank" in rank_df.columns and "symbol" in rank_df.columns):
        ranks = pd.to_numeric(rank_df["rank"], errors="coerce")
        for _, rec in rank_df[ranks == 999].iterrows():
            sym = str(rec.get("symbol") or "").strip()
            if sym and sym not in summaries:
                summaries[sym] = rec

    def _warn(msg: str) -> None:
        logger.warning("[交易·股指期货] %s %s", trade_date, msg)
        if contract_warnings_out is not None:
            contract_warnings_out.append(f"{trade_date}: {msg}")

    for variety, variety_name, spot_code in INDEX_FUTURES_SPECS:
        idx_df = index_series.get(spot_code)
        spot_close: float | None = None
        spot_change: float | None = None
        index_reason: str | None = None
        if idx_df is None or idx_df.empty:
            detail = (index_errors or {}).get(spot_code)
            index_reason = f"未取到基准指数 {spot_code} 收盘" + (f"（{detail}）" if detail else "")
        else:
            hit = idx_df[idx_df["trade_date"] == trade_date]
            if hit.empty:
                index_reason = f"基准指数 {spot_code} 缺少 {trade_date} 收盘"
            else:
                spot_close = _futures_num(hit.iloc[-1].get("close"))
                if spot_close is None:
                    index_reason = f"基准指数 {spot_code} {trade_date} 收盘为空"
                else:
                    spot_change = _futures_num(hit.iloc[-1].get("spot_change"))
        if index_reason is not None:
            errors[variety] = index_reason

        # 全合约行：汇总行（rank=999）中属于该品种的每个合约，同合约日行情结算价
        if contract_rows_out is not None and spot_close is not None:
            matched = [sym for sym in summaries
                       if _futures_contract_key(sym, variety) is not None]
            for sym in sorted(matched):
                summary = summaries[sym]
                daily_row = daily_by_symbol.get(sym)
                if daily_row is None:
                    _warn(f"{sym} 期指日行情未找到该合约，跳过全合约行")
                    continue
                settle = _futures_num(daily_row.get("settle"))
                if settle is None:
                    _warn(f"{sym} 期指结算价缺失，跳过全合约行")
                    continue
                if any(_futures_int(summary.get(col)) is None for col in (
                        "long_open_interest", "long_open_interest_chg",
                        "short_open_interest", "short_open_interest_chg")):
                    _warn(f"{sym} 持仓汇总字段缺失，跳过全合约行")
                    continue
                contract_rows_out.append(_futures_metric_row(
                    trade_date, variety, variety_name, spot_code, sym, summary,
                    settle, spot_close, spot_change, collected_at))

        # 主力行：优先按主力状态取合约；无状态时取当日成交量最大合约
        contract = (main_contracts or {}).get(variety)
        if not contract:
            contract = _advance_main_contract(None, daily_df, variety)
        if not contract:
            errors[variety] = "未找到可用合约（日行情为空）"
            continue
        summary = summaries.get(str(contract).strip())
        if summary is None:
            errors[variety] = f"未找到主力合约 {contract} 的前20会员持仓汇总行（rank=999）"
            continue
        contract = str(summary.get("symbol") or contract).strip()
        if any(_futures_int(summary.get(col)) is None for col in (
                "long_open_interest", "long_open_interest_chg",
                "short_open_interest", "short_open_interest_chg")):
            errors[variety] = f"{contract} 持仓汇总字段缺失"
            continue
        daily_row = daily_by_symbol.get(contract)
        if daily_row is None:
            errors[variety] = f"期指日行情未找到合约 {contract}"
            continue
        settle = _futures_num(daily_row.get("settle"))
        if settle is None:
            errors[variety] = f"{contract} 期指结算价缺失"
            continue
        if spot_close is None:
            errors.setdefault(variety, f"基准指数 {spot_code} 缺少 {trade_date} 收盘")
            continue
        rows.append(_futures_metric_row(
            trade_date, variety, variety_name, spot_code, contract, summary,
            settle, spot_close, spot_change, collected_at))
    return rows, errors


def _retry_fetch(fn, *args, retries: int = 3, retry_interval: float = 2.0):
    """调用一次接口并重试；返回 (结果, 实际尝试次数, 最后一次异常)。"""
    attempts = max(1, int(retries or 1))
    last_exc: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            return fn(*args), attempt, None
        except Exception as exc:  # noqa: BLE001 - 由调用方汇总为监控失败
            last_exc = exc
            if attempt < attempts and retry_interval:
                time.sleep(retry_interval)
    return None, attempts, last_exc


def _load_prior_main_state(db_path, first_date: str, retries: int,
                           retry_interval: float) -> tuple[dict[str, str | None], int]:
    """读取上一交易日已落库的主力合约，并按上一交易日收盘量仓推进到 first_date。

    仅当库内该品种最近一行恰为 first_date 的前一交易日时使用；否则返回 None
    （区间首日按当日成交量最大初始化）。返回 (state, 额外接口尝试次数)。
    """
    state: dict[str, str | None] = {v: None for v, _, _ in INDEX_FUTURES_SPECS}
    if not db_path:
        return state, 0
    try:
        raw = storage.read_trade_raw(db_path, "index_futures")
    except Exception as read_exc:  # noqa: BLE001 - 无历史库/空库时按区间首日初始化
        logger.debug("读取股指期货历史主力状态失败：%s", read_exc)
        return state, 0
    if (raw is None or raw.empty or "contract" not in raw.columns
            or "trade_date" not in raw.columns or "variety" not in raw.columns):
        return state, 0
    raw = raw.copy()
    raw["trade_date"] = raw["trade_date"].astype(str).str[:10]
    # 旧口径行（增量补列后 contract 为 NULL）不参与主力状态推断，避免遮住更早的新口径行
    has_contract = raw["contract"].astype(str).str.strip().replace({"None": "", "nan": ""}) != ""
    prev = raw[(raw["trade_date"] < first_date) & has_contract]
    if prev.empty:
        return state, 0
    from . import trade_calendar
    extra_attempts = 0
    daily_cache: dict[str, pd.DataFrame | None] = {}
    for variety, _, _ in INDEX_FUTURES_SPECS:
        rows = prev[prev["variety"].astype(str).str.upper() == variety]
        if rows.empty:
            continue
        last = rows.sort_values("trade_date").iloc[-1]
        prev_date = str(last["trade_date"])
        prev_contract = str(last.get("contract") or "").strip()
        if not prev_contract:
            continue
        between = trade_calendar.trade_dates_between(prev_date, first_date)
        if len(between) != 2 or between[0] != prev_date or between[1] != first_date:
            continue  # 中间有缺口：不猜状态，首日按量最大初始化
        if prev_date not in daily_cache:
            daily, attempts, fetch_exc = _retry_fetch(
                _fetch_futures_daily, prev_date,
                retries=retries, retry_interval=retry_interval)
            extra_attempts = max(extra_attempts, attempts)
            daily_cache[prev_date] = None if fetch_exc is not None else daily
        prev_daily = daily_cache[prev_date]
        if prev_daily is None or prev_daily.empty:
            continue
        state[variety] = _advance_main_contract(prev_contract, prev_daily, variety)
    return state, extra_attempts


def _collect_index_futures(start_date: str, end_date: str, *, monitor,
                           collected_at: str, retries: int = 3,
                           retry_interval: float = 2.0,
                           trade_dates: list[str] | None = None,
                           db_path=None) -> pd.DataFrame:
    """采集 IF/IH/IC/IM 四品种股指期货持仓与基差（中金所官方数据，akshare）。

    每个交易日：中金所会员持仓排名（一次返回四品种，rank=999 为前20合计）+ 中金所
    期指日行情（取主力合约结算价）；基准指数收盘/涨跌由新浪指数接口按品种一次拉全历史。
    主力合约按东财主力连续规则确定（收盘后判定次日生效；有 db_path 时先读库内上一行
    主力合同并用上一交易日量仓推进）。单日/单品种失败只记 `trade.index_futures.{品种}`
    failed、不影响其它品种；区间内非交易日自动跳过（交易日历）；返回成功品种-日的行集合。
    """
    dates: list[str]
    if trade_dates is not None:
        dates = sorted({str(d)[:10] for d in trade_dates})
    else:
        from . import trade_calendar
        dates = trade_calendar.trade_dates_between(start_date, end_date)
    lo, hi = str(start_date)[:10], str(end_date)[:10]
    dates = [d for d in dates if lo <= d <= hi]

    rows_by_variety = {v: 0 for v, _, _ in INDEX_FUTURES_SPECS}
    errors_by_variety: dict[str, list[str]] = {v: [] for v, _, _ in INDEX_FUTURES_SPECS}
    started = time.time()

    if not dates:
        for variety, variety_name, _ in INDEX_FUTURES_SPECS:
            report(monitor, category="交易", key=f"trade.index_futures.{variety}",
                   name=f"股指期货持仓与基差·{variety_name}", status="success",
                   params={"start": start_date, "end": end_date, "dates": 0},
                   started=started, attempts=1, rows=0)
        return pd.DataFrame()

    main_state, state_attempts = _load_prior_main_state(
        db_path, dates[0], retries, retry_interval)
    index_series, index_errors = _load_index_series(
        retries=retries, retry_interval=retry_interval)

    frames: list[pd.DataFrame] = []
    contract_rows: list[dict] = []
    contract_warnings: list[str] = []
    total_attempts = max(1, state_attempts)
    for day in dates:
        rank_df, rank_attempts, rank_exc = _retry_fetch(
            _fetch_futures_rank, day, retries=retries, retry_interval=retry_interval)
        total_attempts = max(total_attempts, rank_attempts)
        daily_df = None
        daily_exc = None
        if rank_exc is None:
            daily_df, daily_attempts, daily_exc = _retry_fetch(
                _fetch_futures_daily, day, retries=retries, retry_interval=retry_interval)
            total_attempts = max(total_attempts, daily_attempts)
        if rank_exc is not None or daily_exc is not None:
            reason = f"{day} 接口失败：{describe_failure(rank_exc or daily_exc)}"
            for variety, _, _ in INDEX_FUTURES_SPECS:
                errors_by_variety[variety].append(reason)
            continue
        daily_frame = daily_df if daily_df is not None else pd.DataFrame()
        if rank_df is None or rank_df.empty:
            reason = f"{day} 会员持仓排名返回空数据"
            for variety, _, _ in INDEX_FUTURES_SPECS:
                errors_by_variety[variety].append(reason)
            # 排名缺失但日行情已取到时，主力状态仍按当日量仓推进，避免次日指向漂移
            if not daily_frame.empty:
                for variety, _, _ in INDEX_FUTURES_SPECS:
                    current = main_state.get(variety) or _advance_main_contract(
                        None, daily_frame, variety)
                    main_state[variety] = _advance_main_contract(
                        current, daily_frame, variety)
            continue

        day_rows, day_errors = _build_futures_day_rows(
            day, rank_df, daily_frame, index_series,
            collected_at=collected_at, index_errors=index_errors,
            main_contracts=main_state,
            contract_rows_out=contract_rows,
            contract_warnings_out=contract_warnings)
        for variety, reason in day_errors.items():
            errors_by_variety[variety].append(f"{day}: {reason}")
        if day_rows:
            frames.append(pd.DataFrame(day_rows))
            for rec in day_rows:
                rows_by_variety[rec["variety"]] += 1
        # 收盘后判定主力，次日生效；当日日行情缺失时不推进
        if not daily_frame.empty:
            for variety, _, _ in INDEX_FUTURES_SPECS:
                current = main_state.get(variety) or _advance_main_contract(
                    None, daily_frame, variety)
                main_state[variety] = _advance_main_contract(
                    current, daily_frame, variety)

    for variety, variety_name, _ in INDEX_FUTURES_SPECS:
        errs = errors_by_variety[variety]
        key = f"trade.index_futures.{variety}"
        name = f"股指期货持仓与基差·{variety_name}"
        params = {"start": start_date, "end": end_date, "days": len(dates)}
        if errs:
            summary = "；".join(errs[:3])
            if len(errs) > 3:
                summary += f"；等共 {len(errs)} 个交易日失败"
            report(monitor, category="交易", key=key, name=name, status="failed",
                   params=params, started=started, attempts=total_attempts,
                   rows=rows_by_variety[variety], error=summary)
            logger.warning("[交易·股指期货] %s 部分失败（%d 行）：%s",
                           variety, rows_by_variety[variety], summary[:300])
        else:
            report(monitor, category="交易", key=key, name=name, status="success",
                   params=params, started=started, attempts=total_attempts,
                   rows=rows_by_variety[variety])
            logger.info("[交易·股指期货] %s 采集 %d 行（%d 个交易日）",
                        variety, rows_by_variety[variety], len(dates))
    out = pd.concat(frames, ignore_index=True, sort=False) if frames else pd.DataFrame()
    # 全合约行作为旁路数据附带，不新增采集源/监控键；调用方落库到全合约表
    out.attrs["contract_rows"] = pd.DataFrame(contract_rows)
    out.attrs["contract_warnings"] = contract_warnings
    return out


def _default_range() -> tuple[str, str]:
    day = last_completed_trade_day()
    return day, day


def _fetch_index_roe_raw(index_symbol: str, *, retries: int = 2,
                         retry_interval: float = 2.0) -> list[dict]:
    """直连韭圈儿 index-valuation 接口（metric=roe）获取单指数日频 ROE_TTM 序列。"""
    import requests

    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Referer": f"https://www.funddb.cn/index/{index_symbol}",
    }

    def run():
        resp = requests.get(
            FUNDDB_INDEX_VALUATION_API,
            params={"code": index_symbol, "metric": "roe", "years2": "10"},
            headers=headers, timeout=60)
        resp.raise_for_status()
        payload = resp.json()
        if not isinstance(payload, dict) or not isinstance(payload.get("series"), list):
            raise RuntimeError(f"指数ROE接口返回异常：{str(payload)[:160]}")
        return pd.DataFrame(payload["series"])

    df = fetch_with_retry(run, retries=retries, retry_interval=retry_interval)
    return df.to_dict("records") if not df.empty else []


def parse_index_roe_series(records: list[dict], *, index_code: str, index_name: str,
                           start: str | None, end: str | None,
                           collected_at: str) -> pd.DataFrame:
    """纯函数：单指数 ROE 日频原始点 → trade_index_roe_raw 行（按区间过滤，不落空值）。"""
    rows: dict[str, dict] = {}
    for it in records or []:
        day = str(it.get("date") or "")[:10].replace("/", "-")
        if len(day) != 10 or (start and day < start) or (end and day > end):
            continue
        raw_val = it.get("value")
        if raw_val is None:
            continue
        try:
            val = float(raw_val)
        except (TypeError, ValueError):
            continue
        if pd.isna(val):
            continue
        rows[day] = {
            "trade_date": day, "index_code": index_code, "index_name": index_name,
            "roe_ttm": round(val, 4), "source": SOURCE_INDEX_ROE,
            "collected_at": collected_at,
        }
    return pd.DataFrame([rows[d] for d in sorted(rows)])


def _collect_index_roe(start_date: str, end_date: str, *, retries: int,
                       retry_interval: float, monitor, collected_at: str) -> pd.DataFrame:
    frames = []
    for code, symbol, name in INDEX_ROE_SPECS:
        started = time.time()
        key = f"trade.index_roe.{code}"
        mname = f"指数ROE_TTM · {name}"
        try:
            recs = _fetch_index_roe_raw(symbol, retries=retries, retry_interval=retry_interval)
            df = parse_index_roe_series(recs, index_code=code, index_name=name,
                                        start=start_date, end=end_date,
                                        collected_at=collected_at)
            if not df.empty:
                frames.append(df)
            report(monitor, category="交易", key=key, name=mname,
                   status="success" if not df.empty else "failed",
                   params={"index_code": code, "start": start_date, "end": end_date},
                   started=started, attempts=1, rows=len(df),
                   error="" if not df.empty else "所选区间内无 ROE 数据")
        except Exception as exc:  # noqa: BLE001 - 单指数失败不影响其他指数与其他源
            reason = describe_failure(exc, extra=f"接口=index-valuation(metric=roe) | code={symbol}")
            report(monitor, category="交易", key=key, name=mname,
                   status="failed", params={"index_code": code, "start": start_date, "end": end_date},
                   started=started, attempts=retries, rows=0, error=reason)
            logger.warning("[交易·指数ROE] %s %s 失败：%s", name, code, reason)
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame()


def high_low_self_cutoff(reference_date: str | None = None) -> str:
    """自算窗口起点（含）：最新已结束交易日往前 30 个自然日。

    目标交易日 >= 起点走全A快照+腾讯前复权日K自算；< 起点走乐咕接口。
    """
    base = (reference_date or last_completed_trade_day())[:10]
    return (_date.fromisoformat(base) - timedelta(days=HIGH_LOW_SELF_WINDOW_DAYS)).isoformat()


def _empty_high_low_df() -> pd.DataFrame:
    return pd.DataFrame(columns=["trade_date", *HIGH_LOW_COUNT_COLUMNS,
                                 "source", "collected_at"])


def parse_high_low_rows(df, start_date: str, end_date: str,
                        collected_at: str) -> pd.DataFrame:
    """纯函数：乐咕新高新低表 → trade_high_low_raw 行（20/60/120日新高与新低）。"""
    if df is None or getattr(df, "empty", True):
        return _empty_high_low_df()
    cols = list(df.columns)
    c_d = next((n for n in ("date", "日期") if n in cols), None)
    col_specs = []
    for window, high_col, low_col in HIGH_LOW_WINDOWS:
        c_h = next((n for n in (f"high{window}", f"{window}日新高") if n in cols), None)
        c_l = next((n for n in (f"low{window}", f"{window}日新低") if n in cols), None)
        if not c_d or not c_h or not c_l:
            raise ValueError(
                f"乐咕新高新低返回缺少日期/high{window}/low{window}列，实际列={cols}")
        col_specs.append((c_h, c_l, high_col, low_col))
    rows: dict[str, dict] = {}
    for _, r in df.iterrows():
        day = str(r.get(c_d) or "")[:10].replace("/", "-")
        if len(day) != 10 or day < start_date or day > end_date:
            continue
        values: dict[str, int] = {}
        valid = True
        for c_h, c_l, high_col, low_col in col_specs:
            try:
                hi, lo = float(r.get(c_h)), float(r.get(c_l))
            except (TypeError, ValueError):
                valid = False
                break
            if pd.isna(hi) or pd.isna(lo):
                valid = False
                break
            values[high_col] = int(hi)
            values[low_col] = int(lo)
        if not valid:
            continue
        rows[day] = {"trade_date": day, **values,
                     "source": SOURCE_HIGH_LOW, "collected_at": collected_at}
    return pd.DataFrame([rows[d] for d in sorted(rows)]) if rows else _empty_high_low_df()


_TX_LOCAL = threading.local()


def _tx_kline_session() -> requests.Session:
    """每线程复用一个直连 Session（绕过环境代理，降低 5000+ 请求建连开销）。"""
    sess = getattr(_TX_LOCAL, "session", None)
    if sess is None:
        sess = requests.Session()
        sess.trust_env = False
        sess.headers.update({"User-Agent": "Mozilla/5.0",
                             "Referer": "https://gu.qq.com/"})
        _TX_LOCAL.session = sess
    return sess


def parse_tx_kline_payload(payload, code: str) -> list[tuple[str, float, float]]:
    """解析腾讯 fqkline 响应 → [(date, close, volume)]（仅保留数值有效行）。"""
    data = payload.get("data") if isinstance(payload, dict) else None
    item = (data or {}).get(code) if isinstance(data, dict) else None
    if not isinstance(item, dict):
        return []
    raw_rows = item.get("qfqday") or item.get("day") or []
    out: list[tuple[str, float, float]] = []
    for row in raw_rows:
        if not isinstance(row, (list, tuple)) or len(row) < 6:
            continue
        try:
            day = str(row[0])[:10]
            close = float(row[2])
            volume = float(row[5])
        except (TypeError, ValueError, IndexError):
            continue
        if len(day) == 10 and close > 0:
            out.append((day, close, volume))
    return out


def _fetch_tx_kline(code: str, beg: str, end: str, retries: int = 3,
                    retry_interval: float = 0.5) -> list[tuple[str, float, float]]:
    """拉取单只股票腾讯前复权日K（沪深代码直接使用 sh600000/sz000001 形式）。

    多域名按代码分散轮询，当前域名返回 501/非 JSON/异常时立即切下一个域名重试。
    """
    span = max(1, (_date.fromisoformat(end) - _date.fromisoformat(beg)).days)
    count = min(1000, max(60, span + 20))
    params = {"param": f"{code},day,{beg},{end},{count},qfq"}
    urls = HIGH_LOW_TX_KLINE_URLS
    offset = sum(ord(ch) for ch in code) % len(urls)
    order = urls[offset:] + urls[:offset]
    for attempt in range(max(1, retries)):
        for url in order:
            try:
                resp = _tx_kline_session().get(url, params=params, timeout=10)
                if resp.status_code != 200:
                    continue
                payload = resp.json()
                rows = parse_tx_kline_payload(payload, code)
                if rows:
                    return rows
                if isinstance(payload, dict) and payload.get("code") == 0:
                    return []  # 正常响应但该股区间内无K线（新股/停牌）
            except Exception:  # noqa: BLE001 - 当前域名失败/非JSON，尝试下一个域名
                continue
        if attempt + 1 < max(1, retries):
            time.sleep(max(0.0, retry_interval) * (attempt + 1))
    return []


def compute_high_low_self(klines: dict[str, list[tuple[str, float, float]]],
                          target_dates: list[str], collected_at: str, *,
                          source: str = SOURCE_HIGH_LOW_SELF,
                          min_active: int = 1) -> pd.DataFrame:
    """纯函数：日K序列 → 沪深全A 20/60/120日新高/新低家数。

    口径（20日与乐咕已有数据校准误差 0~3 家）：
    - 当日有成交（volume > 0，剔除停牌/退市无行情）的股票才参与；
    - N 日窗口含当日：当日收盘价 >= 前 N-1 个交易日收盘价最大值 → N日新高；
      当日收盘价 <= 前 N-1 个交易日收盘价最小值 → N日新低（N=20/60/120）；
    - 前 N-1 日窗口按全市场交易日序列取，个股停牌日跳过，但至少要有 1 个历史收盘价。
    """
    if not klines or not target_dates:
        return _empty_high_low_df()
    series: dict[str, dict[str, float]] = {}
    date_active: Counter = Counter()
    for code, kline_rows in klines.items():
        prices: dict[str, float] = {}
        for row in kline_rows:
            try:
                day, close, volume = str(row[0])[:10], float(row[1]), float(row[2])
            except (TypeError, ValueError, IndexError):
                continue
            if len(day) == 10 and close > 0 and volume > 0:
                prices[day] = close
                date_active[day] += 1
        if prices:
            series[code] = prices
    if not series:
        return _empty_high_low_df()
    market_dates = sorted(date_active)
    pos = {d: i for i, d in enumerate(market_dates)}
    out_rows: list[dict] = []
    for day in sorted(set(str(d)[:10] for d in target_dates)):
        idx = pos.get(day)
        if idx is None or date_active[day] < max(1, min_active):
            continue
        prev_dates_by_window = [
            market_dates[max(0, idx - (window - 1)):idx]
            for window, _, _ in HIGH_LOW_WINDOWS
        ]
        if not prev_dates_by_window[0]:
            continue
        counts = {col: 0 for col in HIGH_LOW_COUNT_COLUMNS}
        for prices in series.values():
            current = prices.get(day)
            if current is None:
                continue
            for (window, high_col, low_col), prev_dates in zip(
                    HIGH_LOW_WINDOWS, prev_dates_by_window):
                prev = [prices[d] for d in prev_dates if d in prices]
                if not prev:
                    continue
                if current >= max(prev):
                    counts[high_col] += 1
                if current <= min(prev):
                    counts[low_col] += 1
        out_rows.append({"trade_date": day, **counts, "source": source,
                         "collected_at": collected_at})
    return pd.DataFrame(out_rows) if out_rows else _empty_high_low_df()

def _snapshot_high_low_universe(db_path, end_date: str) -> tuple[str, list[str], str]:
    """取 end_date 及之前最近一个完整全A快照的沪深代码清单，并返回最早完整快照日。

    12-03 等残缺快照（行数 < 4800）自动跳过；11-25 异常快照中混入的退市/长停代码
    无当日成交，后续会由腾讯日K的 volume > 0 过滤掉。
    """
    with storage.connect(db_path) as conn:
        latest = conn.execute(
            "SELECT trade_date, COUNT(*) FROM trade_snapshot_raw WHERE trade_date<=? "
            "GROUP BY trade_date HAVING COUNT(*)>=? ORDER BY trade_date DESC LIMIT 1",
            (end_date, HIGH_LOW_MIN_SNAPSHOT_ROWS)).fetchone()
        if latest is None:
            return "", [], ""
        snap_date = str(latest[0])[:10]
        earliest_row = conn.execute(
            "SELECT MIN(trade_date) FROM (SELECT trade_date FROM trade_snapshot_raw "
            "GROUP BY trade_date HAVING COUNT(*)>=?)",
            (HIGH_LOW_MIN_SNAPSHOT_ROWS,)).fetchone()
        earliest = str(earliest_row[0] or "")[:10] if earliest_row else ""
        codes = [str(r[0]) for r in conn.execute(
            "SELECT DISTINCT code FROM trade_snapshot_raw "
            "WHERE trade_date=? AND (code LIKE 'sh%' OR code LIKE 'sz%') ORDER BY code",
            (snap_date,))]
    return snap_date, codes, earliest


def _fetch_self_klines(target_dates: list[str], *, db_path, retries: int = 3,
                       tag: str = "交易·自算", cache: dict | None = None
                       ) -> tuple[dict[str, list[tuple[str, float, float]]], list[str], dict]:
    """全A快照代码池 + 腾讯前复权日K公共取数（新高新低/均线统计共用）。

    返回 ``(klines, effective_dates, info)``；失败/缺失原因写入 ``info["reason"]``。
    同一任务内传入同一个 ``cache`` 且取数区间一致时复用已拉取的日K，避免两个源
    分别请求 5000+ 只股票重复触发源端限流。
    """
    info: dict = {"mode": "self_calc", "snapshot_date": "", "universe": 0,
                  "fetched": 0, "rows": 0, "reason": ""}
    if not db_path:
        info["reason"] = "缺少 SQLite，无法读取全A快照代码清单"
        return {}, [], info
    dates = sorted({str(d)[:10] for d in target_dates if str(d).strip()})
    if not dates:
        return {}, [], info
    snap_date, codes, earliest = _snapshot_high_low_universe(db_path, max(dates))
    info.update(snapshot_date=snap_date, universe=len(codes))
    if not snap_date or not codes:
        info["reason"] = "全A快照无完整股票清单（可用快照需 >= 4800 行）"
        return {}, [], info
    effective = [d for d in dates if not earliest or d >= earliest]
    if not effective:
        info["reason"] = f"待补日期均早于全A快照覆盖起点（{earliest}），保留乐咕历史"
        return {}, [], info
    beg = (_date.fromisoformat(min(effective))
           - timedelta(days=HIGH_LOW_LOOKBACK_DAYS)).isoformat()
    end = max(effective)
    cache_key = (str(db_path), beg, end)
    if cache is not None and cache.get("key") == cache_key and cache.get("klines"):
        cached_info = dict(cache.get("info") or {})
        cached_info["rows"] = 0
        cached_effective = [d for d in dates
                            if not cache.get("earliest") or d >= cache["earliest"]]
        return cache["klines"], cached_effective, cached_info
    logger.info("[%s] 启动：待补 %d 日（%s ~ %s），快照日 %s，股票清单 %d 只，"
                "日K区间 %s ~ %s，并发 %d（腾讯前复权）",
                tag, len(effective), effective[0], effective[-1], snap_date, len(codes),
                beg, end, HIGH_LOW_SELF_WORKERS)
    fetch_interval = 0.5
    klines: dict[str, list[tuple[str, float, float]]] = {}
    started = time.time()
    done = 0
    aborted = ""
    workers = min(HIGH_LOW_SELF_WORKERS, max(1, len(codes)))
    # 探测：前 3 只全部拿不到数据时大概率三个备用域名都被 WAF 拦截，直接放弃不拖任务
    probe_pool = ThreadPoolExecutor(max_workers=min(3, workers))
    try:
        probes = list(probe_pool.map(
            lambda c: _fetch_tx_kline(c, beg, end, min(2, retries), fetch_interval),
            codes[:3]))
    finally:
        probe_pool.shutdown(wait=True)
    if not any(probes):
        info["reason"] = "腾讯前复权日K备用域名均不可用（返回异常/无数据），放弃本次自算"
        logger.warning("[%s] %s", tag, info["reason"])
        return {}, [], info
    with ThreadPoolExecutor(max_workers=workers) as pool:
        for b0 in range(0, len(codes), HIGH_LOW_FETCH_BATCH):
            batch = codes[b0:b0 + HIGH_LOW_FETCH_BATCH]
            futures = {pool.submit(_fetch_tx_kline, code, beg, end, retries,
                                   fetch_interval): code for code in batch}
            batch_ok = 0
            for future in as_completed(futures):
                code = futures[future]
                done += 1
                try:
                    rows = future.result()
                except Exception:  # noqa: BLE001
                    rows = []
                if rows:
                    klines[code] = rows
                    batch_ok += 1
                if done % 1000 == 0 or done == len(codes):
                    logger.info("[%s] 日K进度 %d/%d：有数据 %d 只，耗时 %.1fs",
                                tag, done, len(codes), len(klines), time.time() - started)
            # 单批 200 只命中率不足 10% 视为被源端限流/断连，提前中止避免空转
            if batch_ok < max(1, len(batch) // 10):
                aborted = (f"日K批次命中率过低（{batch_ok}/{len(batch)}），源端疑似限流，"
                           f"已提前中止（累计成功 {len(klines)}/{len(codes)}）")
                logger.warning("[%s] %s", tag, aborted)
                break
    info["fetched"] = len(klines)
    if len(klines) < HIGH_LOW_MIN_KLINE_CODES:
        info["reason"] = (f"腾讯前复权日K覆盖不足：成功 {len(klines)}/{len(codes)} 只"
                          f"（低于完整度闸门 {HIGH_LOW_MIN_KLINE_CODES}）"
                          + (f"；{aborted}" if aborted else ""))
        logger.warning("[%s] %s，放弃本次自算", tag, info["reason"])
        return {}, [], info
    if cache is not None:
        cache.update(key=cache_key, klines=klines, effective=effective,
                     earliest=earliest, info=dict(info))
    return klines, effective, info


def _self_calc_high_low(target_dates: list[str], *, db_path, collected_at: str,
                        retries: int = 3, cache: dict | None = None
                        ) -> tuple[pd.DataFrame, dict]:
    """全A快照样本 + 腾讯前复权日K自算指定交易日的 20/60/120日新高/新低家数。"""
    info: dict = {"mode": "self_calc", "snapshot_date": "", "universe": 0,
                  "fetched": 0, "rows": 0, "reason": ""}
    klines, effective, fetch_info = _fetch_self_klines(
        target_dates, db_path=db_path, retries=retries, tag="交易·新高新低·自算",
        cache=cache)
    info.update(fetch_info)
    info["rows"] = 0
    if not klines or not effective:
        return _empty_high_low_df(), info
    df = compute_high_low_self(klines, effective, collected_at,
                               min_active=HIGH_LOW_MIN_ACTIVE)
    info["rows"] = len(df)
    if df.empty:
        info["reason"] = "自算未产出目标交易日数据（日K中无对应交易日或成交样本不足）"
        logger.warning("[交易·新高新低·自算] %s", info["reason"])
    else:
        logger.info("[交易·新高新低·自算] 完成：产出 %d 日（%s ~ %s），日K成功 %d/%d 只",
                    len(df), str(df["trade_date"].min()), str(df["trade_date"].max()),
                    len(klines), int(info.get("universe") or 0))
    return df, info


def _legu_ma_stats_request() -> list[dict]:
    """乐咕 5/20/60 日均线统计接口（全部A股）：需页面会话 Cookie + 当天日期 MD5 token。"""
    import hashlib
    import re

    session = requests.Session()
    session.trust_env = False
    page = session.get(MA_STATS_PAGE_URL, headers={"User-Agent": MA_STATS_LEGU_UA},
                       timeout=30)
    page.raise_for_status()
    csrf = ""
    m = re.search(r'name=["\']_csrf["\'][^>]*content=["\']([^"\']+)', page.text)
    if m:
        csrf = m.group(1)
    headers = {
        "User-Agent": MA_STATS_LEGU_UA,
        "Referer": MA_STATS_PAGE_URL,
        "Accept": "application/json, text/plain, */*",
    }
    if csrf:
        headers["X-CSRF-TOKEN"] = csrf
    failed: list[str] = []
    # 乐咕 token 为当天日期 MD5；跨零点/服务器时差时尝试前后一天
    for offset in (0, -1, 1):
        day = (_date.today() + timedelta(days=offset)).isoformat()
        token = hashlib.md5(day.encode("utf-8")).hexdigest()
        resp = session.get(MA_STATS_API_URL,
                           params={"indexCode": "all", "token": token},
                           headers=headers, timeout=30)
        if resp.status_code == 401:
            failed.append(f"{day} token 401")
            continue
        resp.raise_for_status()
        payload = resp.json()
        items = payload.get("data") if isinstance(payload, dict) else payload
        if isinstance(items, list):
            return items
        failed.append(f"{day} 返回缺少 data 数组")
    raise RuntimeError("乐咕均线统计接口请求失败：" + "；".join(failed[-2:]))


def _fetch_legu_ma_stats(retries: int, retry_interval: float) -> list[dict]:
    """乐咕 5/20/60 日均线统计全历史序列（失败抛异常，由上层记录原因）。"""
    attempts = max(1, retries)
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            items = _legu_ma_stats_request()
            if items:
                return items
            last_exc = RuntimeError("乐咕均线统计接口返回空数据")
        except Exception as exc:  # noqa: BLE001 - 重试后抛给上层记录原因
            last_exc = exc
        if attempt + 1 < attempts and retry_interval:
            time.sleep(max(0.0, retry_interval))
    if last_exc is not None:
        raise last_exc
    return []


MA_STATS_WINDOW_ABOVE_COLUMNS = ("ma5_above_cnt", "ma20_above_cnt", "ma60_above_cnt")
MA_STATS_SELF_COUNT_COLUMNS = (*MA_STATS_WINDOW_ABOVE_COLUMNS,
                               "active_stock_cnt", "constituent_stock_cnt")


def _empty_ma_stats_df() -> pd.DataFrame:
    return pd.DataFrame(columns=["trade_date", *MA_STATS_COLUMNS,
                                 *MA_STATS_SELF_COUNT_COLUMNS,
                                 "source", "collected_at"])


def parse_ma_stats_rows(payload, start_date: str, end_date: str,
                        collected_at: str) -> pd.DataFrame:
    """纯函数：乐咕均线统计 JSON → trade_ma_statistics_raw 行（全部A股 5/20/60 日占比）。"""
    if isinstance(payload, dict):
        payload = payload.get("data")
    if not isinstance(payload, list) or not payload:
        return _empty_ma_stats_df()
    rows: dict[str, dict] = {}
    for item in payload:
        if not isinstance(item, dict):
            continue
        day = str(item.get("date") or "")[:10].replace("/", "-")
        if len(day) != 10 or day < start_date or day > end_date:
            continue
        values: dict[str, float] = {}
        valid = True
        for window, col in MA_STATS_WINDOWS:
            raw_v = item.get(f"value{window}")
            if raw_v is None or raw_v == "":
                valid = False
                break
            try:
                pct = float(raw_v)
            except (TypeError, ValueError):
                valid = False
                break
            if pd.isna(pct) or pct < 0 or pct > 100:
                valid = False
                break
            values[col] = round(pct, 1)
        if not valid:
            continue
        rows[day] = {"trade_date": day, **values,
                     "source": SOURCE_MA_STATS, "collected_at": collected_at}
    cols = list(_empty_ma_stats_df().columns)
    return pd.DataFrame([rows[d] for d in sorted(rows)], columns=cols) if rows else _empty_ma_stats_df()


def compute_ma_stats_self(klines: dict[str, list[tuple[str, float, float]]],
                          target_dates: list[str], collected_at: str, *,
                          source: str = SOURCE_MA_STATS_SELF,
                          min_active: int = 1) -> pd.DataFrame:
    """纯函数：日K序列 → 全部A股 5/20/60 日均线上方股票占比（0~100%，1 位小数）。

    口径（与乐咕 11-25~12-04 8 个交易日 24 个值校准）：
    - 当日有成交（volume > 0）的股票参与统计（剔除停牌/退市）；
    - 个股按自身最近 N 个有成交交易日收盘价均值计算均线（含当日，前复权）；
    - 当日收盘价严格高于 N 日均线计入分子；不足 N 日历史的股票不计入分子；
    - 分母为当日有成交的活跃股票总数；结果保留一位小数；
    - 同时记录高于各窗口均线的股票家数 ``ma5_above_cnt`` / ``ma20_above_cnt`` / ``ma60_above_cnt``
      （即各窗口占比的分子；当日有成交且自身具备 N 个交易日收盘并严格高于 N 日均线的股票数），以及
      ``active_stock_cnt``（当日有成交、参与统计的股票数，即三窗口统一分母）与
      ``constituent_stock_cnt``（自算有效成分股总数，即有至少一条有效日K、进入计算的股票数）。
    """
    if not klines or not target_dates:
        return _empty_ma_stats_df()
    series: dict[str, dict[str, float]] = {}
    date_active: Counter = Counter()
    for code, kline_rows in klines.items():
        prices: dict[str, float] = {}
        for row in kline_rows:
            try:
                day, close, volume = str(row[0])[:10], float(row[1]), float(row[2])
            except (TypeError, ValueError, IndexError):
                continue
            if len(day) == 10 and close > 0 and volume > 0:
                prices[day] = close
                date_active[day] += 1
        if prices:
            series[code] = prices
    if not series:
        return _empty_ma_stats_df()
    market_dates = sorted(date_active)
    pos = {d: i for i, d in enumerate(market_dates)}
    own: dict[str, tuple[list[str], dict[str, int]]] = {}
    for code, prices in series.items():
        ds = sorted(prices)
        own[code] = (ds, {d: i for i, d in enumerate(ds)})
    out_rows: list[dict] = []
    for day in sorted({str(d)[:10] for d in target_dates}):
        idx = pos.get(day)
        if idx is None or date_active[day] < max(1, min_active):
            continue
        active_codes = [code for code, prices in series.items() if day in prices]
        den = len(active_codes)
        if not den:
            continue
        values: dict[str, float] = {}
        window_counts: dict[str, int] = {}
        valid_day = True
        for window, col in MA_STATS_WINDOWS:
            eligible = 0
            num = 0
            for code in active_codes:
                ds, dpos = own[code]
                j = dpos.get(day)
                if j is None or j + 1 < window:
                    continue
                eligible += 1
                window_dates = ds[j - window + 1:j + 1]
                ma = sum(series[code][d] for d in window_dates) / window
                if series[code][day] > ma:
                    num += 1
            # 任一窗口全市场都没有足够历史（如市场最早交易日）则该日均线统计无意义，不产出
            if eligible == 0:
                valid_day = False
                break
            values[col] = round(num / den * 100, 1)
            window_counts[f"ma{window}_above_cnt"] = num
        if not valid_day:
            continue
        out_rows.append({
            "trade_date": day, **values, **window_counts,
            "active_stock_cnt": den,
            "constituent_stock_cnt": len(series),
            "source": source, "collected_at": collected_at,
        })
    return pd.DataFrame(out_rows) if out_rows else _empty_ma_stats_df()


def _self_calc_ma_stats(target_dates: list[str], *, db_path, collected_at: str,
                        retries: int = 3, cache: dict | None = None
                        ) -> tuple[pd.DataFrame, dict]:
    """全A快照样本 + 腾讯前复权日K自算指定交易日的 5/20/60 日均线上方占比。"""
    info: dict = {"mode": "self_calc", "snapshot_date": "", "universe": 0,
                  "fetched": 0, "rows": 0, "reason": ""}
    klines, effective, fetch_info = _fetch_self_klines(
        target_dates, db_path=db_path, retries=retries, tag="交易·均线统计·自算",
        cache=cache)
    info.update(fetch_info)
    info["rows"] = 0
    if not klines or not effective:
        return _empty_ma_stats_df(), info
    df = compute_ma_stats_self(klines, effective, collected_at,
                               min_active=HIGH_LOW_MIN_ACTIVE)
    info["rows"] = len(df)
    if df.empty:
        info["reason"] = "自算未产出目标交易日数据（日K中无对应交易日或成交样本不足）"
        logger.warning("[交易·均线统计·自算] %s", info["reason"])
    else:
        logger.info("[交易·均线统计·自算] 完成：产出 %d 日（%s ~ %s），日K成功 %d/%d 只",
                    len(df), str(df["trade_date"].min()), str(df["trade_date"].max()),
                    len(klines), int(info.get("universe") or 0))
    return df, info


def _fetch_legu_high_low(retries: int, retry_interval: float):
    """乐咕接口单次取全历史序列（akshare 封装），失败抛异常交给上层回退自算。"""
    import akshare as ak

    return fetch_with_retry(lambda: ak.stock_a_high_low_statistics(symbol="all"),
                            retries=retries, retry_interval=retry_interval)


def _collect_high_low(start_date: str, end_date: str, *, retries: int,
                      retry_interval: float, monitor, collected_at: str,
                      db_path=None, self_cache: dict | None = None) -> pd.DataFrame:
    """采集 20日新高/新低：早于自算窗口走乐咕，近 30 自然日走全A快照+腾讯日K自算。

    - 基准为最新已结束交易日，自算起点 = 基准往前 30 个自然日（含）；
    - 目标日 < 起点：只请求乐咕接口（解析 high20/low20），不再回退自算；
    - 目标日 >= 起点：只用全A快照样本 + 腾讯前复权日K自算；
    - 库内已采集的乐咕历史行保留，不被自算覆盖；
    - 乐咕与自算的失败/缺失原因均写入日志、监控 params/error 与任务结果（df.attrs）。
    """
    started = time.time()
    target_dates = trade_dates_between(start_date, end_date)
    cutoff = high_low_self_cutoff()
    legu_dates = [d for d in target_dates if d < cutoff]
    self_dates = [d for d in target_dates if d >= cutoff]

    existing_legu_dates: set[str] = set()
    if db_path:
        try:
            old = storage.read_trade_raw(db_path, "high_low", start_date, end_date)
            if not old.empty and "source" in old.columns:
                mask = old["source"].astype(str).str.contains("乐咕", na=False)
                # 旧库/旧采集的乐咕行若缺 60/120 日字段，不算完整覆盖，后续重新采集补全
                need = list(HIGH_LOW_COUNT_COLUMNS)
                if all(c in old.columns for c in need):
                    mask = mask & old[need].notna().all(axis=1)
                else:
                    mask = pd.Series(False, index=old.index)
                existing_legu_dates = set(
                    old.loc[mask, "trade_date"].astype(str).str[:10])
        except Exception as exc:  # noqa: BLE001 - 读取历史失败不影响本次采集
            logger.warning("[交易·新高新低] 读取已入库乐咕历史失败：%s", exc)
    logger.info("[交易·新高新低] 口径分界：自算起点 %s（最新交易日往前 %d 自然日），"
                "乐咕 %d 日 / 自算 %d 日", cutoff, HIGH_LOW_SELF_WINDOW_DAYS,
                len(legu_dates), len(self_dates))

    # ---- 乐咕段：仅早于自算窗口的交易日 ----
    legu_error = ""
    legu_missing: list[str] = []
    df_legu = _empty_high_low_df()
    if legu_dates:
        try:
            raw = _fetch_legu_high_low(retries, retry_interval)
            parsed = parse_high_low_rows(raw, start_date, end_date, collected_at)
            if not parsed.empty:
                df_legu = parsed[parsed["trade_date"].astype(str).isin(set(legu_dates))]
                df_legu = df_legu.reset_index(drop=True)
        except Exception as exc:  # noqa: BLE001 - 乐咕失败不终止，记录原因
            legu_error = describe_failure(exc, extra="接口=stock_a_high_low_statistics")
            logger.warning("[交易·新高新低] 乐咕采集失败：%s", legu_error)
        got_legu = set(df_legu["trade_date"].astype(str)) if not df_legu.empty else set()
        covered_legu = got_legu | existing_legu_dates
        legu_missing = [d for d in legu_dates if d not in covered_legu]
        if legu_missing:
            logger.warning("[交易·新高新低] 乐咕未覆盖 %d 个早于自算窗口的交易日"
                           "（%s~%s，库内亦无历史，不再回退自算）",
                           len(legu_missing), legu_missing[0], legu_missing[-1])
    else:
        logger.info("[交易·新高新低] 区间内无早于自算窗口的交易日，跳过乐咕接口")

    # ---- 自算段：近 30 自然日（库内已有乐咕历史行的日期保留） ----
    self_preserved = [d for d in self_dates if d in existing_legu_dates]
    self_targets = [d for d in self_dates if d not in existing_legu_dates]
    df_self = _empty_high_low_df()
    self_info: dict = {}
    self_error = ""
    self_missing: list[str] = []
    if self_targets:
        if db_path:
            try:
                df_self, self_info = _self_calc_high_low(
                    self_targets, db_path=db_path, collected_at=collected_at,
                    retries=retries, cache=self_cache)
            except Exception as exc:  # noqa: BLE001 - 自算异常记录原因
                self_error = describe_failure(exc, extra="全A快照+腾讯日K自算")
                logger.warning("[交易·新高新低] 自算异常：%s", self_error)
        else:
            self_error = "缺少 SQLite，无法读取全A快照代码清单进行自算"
            logger.warning("[交易·新高新低] %s", self_error)
        made = set(df_self["trade_date"].astype(str)) if not df_self.empty else set()
        self_missing = [d for d in self_targets if d not in made]
        if self_missing:
            reason = str(self_info.get("reason") or self_error or "自算未产出")
            if not self_error:
                self_error = reason
            logger.warning("[交易·新高新低] 自算缺失 %d 日（%s~%s），原因：%s",
                           len(self_missing), self_missing[0], self_missing[-1], reason)
    if self_preserved:
        logger.info("[交易·新高新低] 保留库内已采集乐咕历史 %d 日（不覆盖为自算）",
                    len(self_preserved))

    # ---- 合并与失败说明（两路原因都显式记录，不静默兜底） ----
    notes: list[str] = []
    if legu_error:
        notes.append(f"乐咕接口失败：{legu_error}")
    if legu_missing:
        notes.append(f"乐咕未覆盖 {len(legu_missing)} 个早于自算窗口的交易日"
                     f"（{legu_missing[0]}~{legu_missing[-1]}）")
    if self_error:
        notes.append(f"自算失败：{self_error}")
    elif self_missing:
        notes.append(f"自算未产出 {len(self_missing)} 日（{self_missing[0]}~{self_missing[-1]}）："
                     f"未知原因")
    note_text = "；".join(notes)

    frames = [f for f in (df_legu, df_self) if f is not None and not f.empty]
    if frames:
        df = (pd.concat(frames, ignore_index=True)
              .sort_values("trade_date")
              .drop_duplicates("trade_date", keep="first")
              .reset_index(drop=True))
    else:
        df = _empty_high_low_df()
    produced = set(df["trade_date"].astype(str)) if not df.empty else set()
    covered = produced | existing_legu_dates
    all_done = bool(target_dates) and all(d in covered for d in target_dates)
    status = "success" if all_done else "failed"
    error = ""
    if status == "failed":
        error = note_text or "所选区间内无 20/60/120日新高新低数据"
    elif note_text:
        error = f"采集说明：{note_text}"
    self_reason = self_error or (str(self_info.get("reason") or "") if self_missing else "")
    report(monitor, category="交易", key="trade.high_low",
           name="20/60/120日新高新低（乐咕/全A快照自算）",
           status=status, params={
               "start": start_date, "end": end_date, "self_cutoff": cutoff,
               "legu_days": len(legu_dates), "self_days": len(self_dates),
               "legu_rows": int(len(df_legu)),
               "self_calc_rows": int(len(df_self)),
               "legu_missing_count": len(legu_missing),
               "self_missing_count": len(self_missing),
               "preserved_legu_dates": len(existing_legu_dates),
               "legu_error": legu_error,
               "self_error": self_reason,
           },
           started=started, attempts=1 if not legu_error else retries,
           rows=len(df), error=error)
    df.attrs["notes"] = note_text
    df.attrs["legu_error"] = legu_error
    df.attrs["self_error"] = self_reason
    if status == "failed":
        logger.warning("[交易·新高新低] 采集失败：%s", error)
    else:
        suffix = f"；说明：{note_text}" if note_text else ""
        logger.info("[交易·新高新低] 完成：乐咕 %d 日 / 自算 %d 日（保留乐咕历史 %d 日）%s",
                    len(df_legu), len(df_self), len(existing_legu_dates), suffix)
    return df


def _collect_ma_stats(start_date: str, end_date: str, *, retries: int,
                      retry_interval: float, monitor, collected_at: str,
                      db_path=None, self_cache: dict | None = None) -> pd.DataFrame:
    """采集 5/20/60 日均线统计：早于自算窗口走乐咕，近 30 自然日走全A快照+腾讯日K自算。

    与新高新低共用同一时间分界与自算通道；仅全部A股（indexCode=all），
    占比为收盘价高于 5/20/60 日均线的股票数量占比（0~100%，保留一位小数）。
    """
    started = time.time()
    target_dates = trade_dates_between(start_date, end_date)
    cutoff = high_low_self_cutoff()
    legu_dates = [d for d in target_dates if d < cutoff]
    self_dates = [d for d in target_dates if d >= cutoff]

    existing_legu_dates: set[str] = set()
    if db_path:
        try:
            old = storage.read_trade_raw(db_path, "ma_stats", start_date, end_date)
            if not old.empty and "source" in old.columns:
                mask = old["source"].astype(str).str.contains("乐咕", na=False)
                need = list(MA_STATS_COLUMNS)
                if all(c in old.columns for c in need):
                    mask = mask & old[need].notna().all(axis=1)
                else:
                    mask = pd.Series(False, index=old.index)
                existing_legu_dates = set(
                    old.loc[mask, "trade_date"].astype(str).str[:10])
        except Exception as exc:  # noqa: BLE001 - 读取历史失败不影响本次采集
            logger.warning("[交易·均线统计] 读取已入库乐咕历史失败：%s", exc)
    logger.info("[交易·均线统计] 口径分界：自算起点 %s（最新交易日往前 %d 自然日），"
                "乐咕 %d 日 / 自算 %d 日", cutoff, HIGH_LOW_SELF_WINDOW_DAYS,
                len(legu_dates), len(self_dates))

    legu_error = ""
    legu_missing: list[str] = []
    df_legu = _empty_ma_stats_df()
    if legu_dates:
        try:
            raw = _fetch_legu_ma_stats(retries, retry_interval)
            parsed = parse_ma_stats_rows(raw, start_date, end_date, collected_at)
            if not parsed.empty:
                df_legu = parsed[parsed["trade_date"].astype(str).isin(set(legu_dates))]
                df_legu = df_legu.reset_index(drop=True)
        except Exception as exc:  # noqa: BLE001 - 乐咕失败不终止，记录原因
            legu_error = describe_failure(exc, extra="接口=get-ma-statistics")
            logger.warning("[交易·均线统计] 乐咕采集失败：%s", legu_error)
        got_legu = set(df_legu["trade_date"].astype(str)) if not df_legu.empty else set()
        covered_legu = got_legu | existing_legu_dates
        legu_missing = [d for d in legu_dates if d not in covered_legu]
        if legu_missing:
            logger.warning("[交易·均线统计] 乐咕未覆盖 %d 个早于自算窗口的交易日"
                           "（%s~%s，库内亦无历史，不再回退自算）",
                           len(legu_missing), legu_missing[0], legu_missing[-1])
    else:
        logger.info("[交易·均线统计] 区间内无早于自算窗口的交易日，跳过乐咕接口")

    self_preserved = [d for d in self_dates if d in existing_legu_dates]
    self_targets = [d for d in self_dates if d not in existing_legu_dates]
    df_self = _empty_ma_stats_df()
    self_info: dict = {}
    self_error = ""
    self_missing: list[str] = []
    if self_targets:
        if db_path:
            try:
                df_self, self_info = _self_calc_ma_stats(
                    self_targets, db_path=db_path, collected_at=collected_at,
                    retries=retries, cache=self_cache)
            except Exception as exc:  # noqa: BLE001 - 自算异常记录原因
                self_error = describe_failure(exc, extra="全A快照+腾讯日K自算")
                logger.warning("[交易·均线统计] 自算异常：%s", self_error)
        else:
            self_error = "缺少 SQLite，无法读取全A快照代码清单进行自算"
            logger.warning("[交易·均线统计] %s", self_error)
        made = set(df_self["trade_date"].astype(str)) if not df_self.empty else set()
        self_missing = [d for d in self_targets if d not in made]
        if self_missing:
            reason = str(self_info.get("reason") or self_error or "自算未产出")
            if not self_error:
                self_error = reason
            logger.warning("[交易·均线统计] 自算缺失 %d 日（%s~%s），原因：%s",
                           len(self_missing), self_missing[0], self_missing[-1], reason)
    if self_preserved:
        logger.info("[交易·均线统计] 保留库内已采集乐咕历史 %d 日（不覆盖为自算）",
                    len(self_preserved))

    notes: list[str] = []
    if legu_error:
        notes.append(f"乐咕接口失败：{legu_error}")
    if legu_missing:
        notes.append(f"乐咕未覆盖 {len(legu_missing)} 个早于自算窗口的交易日"
                     f"（{legu_missing[0]}~{legu_missing[-1]}）")
    if self_error:
        notes.append(f"自算失败：{self_error}")
    elif self_missing:
        notes.append(f"自算未产出 {len(self_missing)} 日（{self_missing[0]}~{self_missing[-1]}）："
                     f"未知原因")
    note_text = "；".join(notes)

    frames = [f for f in (df_legu, df_self) if f is not None and not f.empty]
    if frames:
        df = (pd.concat(frames, ignore_index=True)
              .sort_values("trade_date")
              .drop_duplicates("trade_date", keep="first")
              .reset_index(drop=True))
    else:
        df = _empty_ma_stats_df()
    produced = set(df["trade_date"].astype(str)) if not df.empty else set()
    covered = produced | existing_legu_dates
    all_done = bool(target_dates) and all(d in covered for d in target_dates)
    status = "success" if all_done else "failed"
    error = ""
    if status == "failed":
        error = note_text or "所选区间内无 5/20/60日均线统计数据"
    elif note_text:
        error = f"采集说明：{note_text}"
    self_reason = self_error or (str(self_info.get("reason") or "") if self_missing else "")
    report(monitor, category="交易", key="trade.ma_stats",
           name="5/20/60日均线统计（乐咕/全A快照自算）",
           status=status, params={
               "start": start_date, "end": end_date, "self_cutoff": cutoff,
               "legu_days": len(legu_dates), "self_days": len(self_dates),
               "legu_rows": int(len(df_legu)),
               "self_calc_rows": int(len(df_self)),
               "legu_missing_count": len(legu_missing),
               "self_missing_count": len(self_missing),
               "preserved_legu_dates": len(existing_legu_dates),
               "legu_error": legu_error,
               "self_error": self_reason,
           },
           started=started, attempts=1 if not legu_error else retries,
           rows=len(df), error=error)
    df.attrs["notes"] = note_text
    df.attrs["legu_error"] = legu_error
    df.attrs["self_error"] = self_reason
    if status == "failed":
        logger.warning("[交易·均线统计] 采集失败：%s", error)
    else:
        suffix = f"；说明：{note_text}" if note_text else ""
        logger.info("[交易·均线统计] 完成：乐咕 %d 日 / 自算 %d 日（保留乐咕历史 %d 日）%s",
                    len(df_legu), len(df_self), len(existing_legu_dates), suffix)
    return df


def _legu_hs300_dd_request() -> dict:
    """乐咕沪深300回撤超50%占比接口：需页面会话 Cookie + 当天日期 MD5 token。"""
    import hashlib
    import re

    session = requests.Session()
    session.trust_env = False
    page = session.get(HS300_DD_PAGE_URL, headers={"User-Agent": HS300_DD_LEGU_UA}, timeout=30)
    page.raise_for_status()
    csrf = ""
    m = re.search(r'name=["\']_csrf["\'][^>]*content=["\']([^"\']+)', page.text)
    if m:
        csrf = m.group(1)
    headers = {
        "User-Agent": HS300_DD_LEGU_UA,
        "Referer": HS300_DD_PAGE_URL,
        "Accept": "application/json, text/plain, */*",
    }
    if csrf:
        headers["X-CSRF-TOKEN"] = csrf
    failed: list[str] = []
    for offset in (0, -1, 1):
        day = (_date.today() + timedelta(days=offset)).isoformat()
        token = hashlib.md5(day.encode("utf-8")).hexdigest()
        resp = session.get(HS300_DD_API_URL,
                           params={"token": token, "index": "hs300"},
                           headers=headers, timeout=30)
        if resp.status_code == 401:
            failed.append(f"{day} token 401")
            continue
        resp.raise_for_status()
        payload = resp.json()
        if isinstance(payload, dict) and isinstance(payload.get("dates"), list):
            return payload
        failed.append(f"{day} 返回缺少 dates 数组")
    raise RuntimeError("乐咕沪深300回撤占比接口请求失败：" + "；".join(failed[-2:]))


def _fetch_legu_hs300_dd(retries: int, retry_interval: float) -> dict:
    """乐咕沪深300回撤超50%占比全历史（失败抛异常，由上层记录原因）。"""
    attempts = max(1, retries)
    last_exc: Exception | None = None
    for attempt in range(attempts):
        try:
            payload = _legu_hs300_dd_request()
            if payload.get("dates"):
                return payload
            last_exc = RuntimeError("乐咕沪深300回撤占比接口返回空数据")
        except Exception as exc:  # noqa: BLE001 - 重试后抛给上层记录原因
            last_exc = exc
        if attempt + 1 < attempts and retry_interval:
            time.sleep(max(0.0, retry_interval))
    if last_exc is not None:
        raise last_exc
    return {}


def _empty_hs300_dd_df() -> pd.DataFrame:
    return pd.DataFrame(columns=["trade_date", *HS300_DD_COLUMNS,
                                 "source", "collected_at"])


def parse_hs300_dd_rows(payload: dict, start_date: str, end_date: str,
                        collected_at: str) -> tuple[pd.DataFrame, dict[str, float]]:
    """纯函数：乐咕 drawdown-breadth JSON → (行, {date: 沪深300指数收盘})。

    仅 ratio / overCount / totalCount 三项齐全的日期产出占比行（遮罩段 ratio/计数为 None）。
    close 序列覆盖全部 dates（含遮罩段），供自算行补齐 hs300_close。
    """
    if not isinstance(payload, dict) or not isinstance(payload.get("dates"), list):
        return _empty_hs300_dd_df(), {}
    dates = payload["dates"]
    closes = payload.get("close") or []
    ratios = payload.get("ratio") or []
    overs = payload.get("overCount") or []
    totals = payload.get("totalCount") or []
    close_map = {str(d)[:10]: float(c) for d, c in zip(dates, closes)
                 if c is not None and c != "" and not pd.isna(float(c))}
    rows: dict[str, dict] = {}
    for i, raw_day in enumerate(dates):
        day = str(raw_day)[:10]
        if len(day) != 10 or day < start_date or day > end_date:
            continue
        if i >= len(ratios) or i >= len(overs) or i >= len(totals):
            continue
        rv, ov, tv = ratios[i], overs[i], totals[i]
        if rv is None or rv == "" or ov is None or ov == "" or tv is None or tv == "":
            continue
        try:
            ratio = float(rv)
            over = int(float(ov))
            total = int(float(tv))
        except (TypeError, ValueError):
            continue
        if pd.isna(ratio) or ratio < 0 or ratio > 100 or over < 0 or total <= 0 or over > total:
            continue
        rows[day] = {
            "trade_date": day,
            "dd50_ratio": round(ratio, 2),
            "dd50_count": over,
            "valid_count": total,
            "hs300_close": close_map.get(day),
            "source": SOURCE_HS300_DD,
            "collected_at": collected_at,
        }
    cols = list(_empty_hs300_dd_df().columns)
    return (pd.DataFrame([rows[d] for d in sorted(rows)], columns=cols) if rows
            else _empty_hs300_dd_df()), close_map


def _fetch_hs300_dd_constituents(retries: int = 3) -> list[str]:
    """中证官网沪深300最新成分股 → 腾讯格式代码清单（sh/sz 前缀）。"""
    import io
    import pandas as pd

    session = requests.Session()
    session.trust_env = False
    session.headers.update({"User-Agent": HS300_DD_LEGU_UA})
    for attempt in range(max(1, retries)):
        try:
            resp = session.get(HS300_DD_CONS_URL, timeout=30)
            resp.raise_for_status()
            df = pd.read_excel(io.BytesIO(resp.content))
            c_col = next((c for c in df.columns if "成份券代码" in str(c)), None)
            e_col = next((c for c in df.columns if "交易所Exchange" in str(c)), None)
            if c_col is None:
                raise ValueError("中证成分表缺少成份券代码列")
            codes = []
            for _, r in df.iterrows():
                num = str(r[c_col]).strip().split(".")[0].zfill(6)
                if not num.isdigit():
                    continue
                exch = str(r[e_col]) if e_col else ""
                pfx = "sh" if (num[0] == "6" or "上海" in exch) else "sz"
                codes.append(pfx + num)
            codes = sorted(set(codes))
            if len(codes) >= 250:
                return codes
            raise ValueError(f"中证沪深300成分股数量异常：{len(codes)}")
        except Exception as exc:  # noqa: BLE001 - 重试后抛给上层记录原因
            if attempt + 1 >= max(1, retries):
                raise RuntimeError(f"沪深300成分股清单获取失败：{exc}") from exc
            time.sleep(0.5 * (attempt + 1))
    return []


def compute_hs300_dd_self(klines: dict[str, list[tuple[str, float, float]]],
                          target_dates: list[str], collected_at: str,
                          close_map: dict[str, float] | None = None, *,
                          source: str = SOURCE_HS300_DD_SELF) -> pd.DataFrame:
    """纯函数：沪深300成分股腾讯前复权日K → 回撤超50%占比（0~100%，两位小数）。

    口径：个股按自身最近 250 个有成交交易日收盘价的最高值计算回撤
    ``(最高收盘 - 当日收盘) / 最高收盘 × 100``，严格超过 50% 计入分子；
    当日有成交且上市满 250 个有成交交易日的成分股计入有效样本（分母）；
    停牌与上市不满 250 交易日剔除；前复权与后复权在同股内为常数缩放、回撤比例一致。
    """
    if not klines or not target_dates:
        return _empty_hs300_dd_df()
    series: dict[str, dict[str, float]] = {}
    for code, kline_rows in klines.items():
        prices: dict[str, float] = {}
        for row in kline_rows:
            try:
                day, close, volume = str(row[0])[:10], float(row[1]), float(row[2])
            except (TypeError, ValueError, IndexError):
                continue
            if len(day) == 10 and close > 0 and volume > 0:
                prices[day] = close
        if prices:
            series[code] = prices
    if not series:
        return _empty_hs300_dd_df()
    own = {code: (sorted(prices), prices) for code, prices in series.items()}
    close_map = close_map or {}
    out_rows: list[dict] = []
    lookback = HS300_DD_LOOKBACK_DAYS
    for day in sorted({str(d)[:10] for d in target_dates}):
        over = 0
        valid = 0
        for code, (ds, prices) in own.items():
            if day not in prices:
                continue
            j = ds.index(day)
            if j + 1 < lookback:
                continue
            valid += 1
            window = ds[j - lookback + 1:j + 1]
            highest = max(prices[d] for d in window)
            if highest > 0 and (highest - prices[day]) / highest * 100 > HS300_DD_THRESHOLD:
                over += 1
        if valid == 0:
            continue
        out_rows.append({
            "trade_date": day,
            "dd50_ratio": round(over / valid * 100, 2),
            "dd50_count": over,
            "valid_count": valid,
            "hs300_close": close_map.get(day),
            "source": source,
            "collected_at": collected_at,
        })
    return pd.DataFrame(out_rows) if out_rows else _empty_hs300_dd_df()


def _self_calc_hs300_dd(target_dates: list[str], *, collected_at: str,
                        close_map: dict[str, float] | None,
                        retries: int = 3) -> tuple[pd.DataFrame, dict]:
    """沪深300成分 + 腾讯前复权日K自算最近遮罩日的回撤超50%占比。"""
    info: dict = {"mode": "self_calc", "universe": 0, "fetched": 0,
                  "rows": 0, "reason": ""}
    if not target_dates:
        return _empty_hs300_dd_df(), info
    try:
        codes = _fetch_hs300_dd_constituents(retries=retries)
    except Exception as exc:  # noqa: BLE001 - 成分股清单失败记录原因
        info["reason"] = str(exc)
        logger.warning("[交易·沪深300回撤占比·自算] %s", info["reason"])
        return _empty_hs300_dd_df(), info
    info["universe"] = len(codes)
    beg = (_date.fromisoformat(min(target_dates))
           - timedelta(days=HS300_DD_KLINE_LOOKBACK_DAYS)).isoformat()
    end = max(target_dates)
    logger.info("[交易·沪深300回撤占比·自算] 待补 %d 日（%s ~ %s），成分 %d 只，"
                "日K区间 %s ~ %s，并发 %d",
                len(target_dates), min(target_dates), max(target_dates), len(codes),
                beg, end, HIGH_LOW_SELF_WORKERS)
    klines: dict[str, list[tuple[str, float, float]]] = {}
    started = time.time()
    with ThreadPoolExecutor(max_workers=min(HIGH_LOW_SELF_WORKERS, max(1, len(codes)))) as pool:
        futs = {pool.submit(_fetch_tx_kline, code, beg, end, retries, 0.5): code
                for code in codes}
        for fut in as_completed(futs):
            try:
                rows = fut.result()
            except Exception:  # noqa: BLE001
                rows = []
            if rows:
                klines[futs[fut]] = rows
    info["fetched"] = len(klines)
    if len(klines) < 250:
        info["reason"] = (f"腾讯前复权日K覆盖不足：成功 {len(klines)}/{len(codes)} 只"
                          "（低于沪深300成分完整度闸门 250）")
        logger.warning("[交易·沪深300回撤占比·自算] %s", info["reason"])
        return _empty_hs300_dd_df(), info
    df = compute_hs300_dd_self(klines, target_dates, collected_at, close_map)
    info["rows"] = len(df)
    if df.empty:
        info["reason"] = "自算未产出目标交易日数据（日K中无对应交易日或有效样本不足）"
        logger.warning("[交易·沪深300回撤占比·自算] %s", info["reason"])
    else:
        logger.info("[交易·沪深300回撤占比·自算] 完成：产出 %d 日（%s ~ %s），"
                    "日K成功 %d/%d 只，耗时 %.1fs",
                    len(df), str(df["trade_date"].min()), str(df["trade_date"].max()),
                    len(klines), len(codes), time.time() - started)
    return df, info


def _collect_hs300_dd(start_date: str, end_date: str, *, retries: int,
                      retry_interval: float, monitor, collected_at: str,
                      db_path=None) -> pd.DataFrame:
    """采集沪深300回撤超50%占比：乐咕有效历史直接取，VIP遮罩日自算补齐。"""
    started = time.time()
    target_dates = trade_dates_between(start_date, end_date)
    legu_error = ""
    legu_missing: list[str] = []
    payload: dict = {}
    try:
        payload = _fetch_legu_hs300_dd(retries, retry_interval)
    except Exception as exc:  # noqa: BLE001 - 乐咕失败不终止，记录原因
        legu_error = describe_failure(exc, extra="接口=get-drawdown-breadth")
        logger.warning("[交易·沪深300回撤占比] 乐咕采集失败：%s", legu_error)
    df_legu, close_map = parse_hs300_dd_rows(payload, start_date, end_date, collected_at)
    # 乐咕最新有效日（VIP 遮罩起点前一天）：之后日期由自算补齐
    latest = str(payload.get("latestDate") or "")[:10]
    mask_from = str(payload.get("maskFromDate") or "")[:10]
    cutoff = mask_from or ((_date.fromisoformat(latest) + timedelta(days=1)).isoformat()
                           if latest else "9999-12-31")
    logger.info("[交易·沪深300回撤占比] 乐咕最新有效日 %s，自算起点 %s，目标 %d 日",
                latest or "未知", cutoff, len(target_dates))

    existing_legu_dates: set[str] = set()
    if db_path:
        try:
            old = storage.read_trade_raw(db_path, "hs300_dd", start_date, end_date)
            if not old.empty and "source" in old.columns:
                mask = old["source"].astype(str).str.contains("乐咕", na=False)
                need = list(HS300_DD_COLUMNS)
                if all(c in old.columns for c in need):
                    mask = mask & old[need].notna().all(axis=1)
                else:
                    mask = pd.Series(False, index=old.index)
                existing_legu_dates = set(
                    old.loc[mask, "trade_date"].astype(str).str[:10])
        except Exception as exc:  # noqa: BLE001 - 读取历史失败不影响本次采集
            logger.warning("[交易·沪深300回撤占比] 读取已入库乐咕历史失败：%s", exc)

    legu_dates = [d for d in target_dates if d < cutoff]
    self_dates = [d for d in target_dates if d >= cutoff]
    got_legu = set(df_legu["trade_date"].astype(str)) if not df_legu.empty else set()
    covered_legu = got_legu | existing_legu_dates
    legu_missing = [d for d in legu_dates if d not in covered_legu]
    if legu_missing:
        logger.warning("[交易·沪深300回撤占比] 乐咕未覆盖 %d 日（%s~%s）",
                       len(legu_missing), legu_missing[0], legu_missing[-1])

    self_preserved = [d for d in self_dates if d in existing_legu_dates]
    self_targets = [d for d in self_dates if d not in existing_legu_dates]
    df_self = _empty_hs300_dd_df()
    self_info: dict = {}
    self_error = ""
    self_missing: list[str] = []
    if self_targets:
        df_self, self_info = _self_calc_hs300_dd(
            self_targets, collected_at=collected_at, close_map=close_map, retries=retries)
        made = set(df_self["trade_date"].astype(str)) if not df_self.empty else set()
        self_missing = [d for d in self_targets if d not in made]
        reason = str(self_info.get("reason") or "")
        if self_missing:
            self_error = reason or "自算未产出"
            logger.warning("[交易·沪深300回撤占比] 自算缺失 %d 日（%s~%s），原因：%s",
                           len(self_missing), self_missing[0], self_missing[-1], self_error)
    if self_preserved:
        logger.info("[交易·沪深300回撤占比] 保留库内已采集乐咕历史 %d 日", len(self_preserved))

    notes: list[str] = []
    if legu_error:
        notes.append(f"乐咕接口失败：{legu_error}")
    if legu_missing:
        notes.append(f"乐咕未覆盖 {len(legu_missing)} 个交易日"
                     f"（{legu_missing[0]}~{legu_missing[-1]}）")
    if self_error:
        notes.append(f"自算失败：{self_error}")
    elif self_missing:
        notes.append(f"自算未产出 {len(self_missing)} 日：未知原因")
    note_text = "；".join(notes)

    frames = [f for f in (df_legu, df_self) if f is not None and not f.empty]
    df = (pd.concat(frames, ignore_index=True)
          .sort_values("trade_date")
          .drop_duplicates("trade_date", keep="first")
          .reset_index(drop=True)) if frames else _empty_hs300_dd_df()
    produced = set(df["trade_date"].astype(str)) if not df.empty else set()
    covered = produced | existing_legu_dates
    all_done = bool(target_dates) and all(d in covered for d in target_dates)
    status = "success" if all_done else "failed"
    error = ""
    if status == "failed":
        error = note_text or "所选区间内无沪深300回撤超50%占比数据"
    elif note_text:
        error = f"采集说明：{note_text}"
    self_reason = self_error or (str(self_info.get("reason") or "") if self_missing else "")
    report(monitor, category="交易", key="trade.hs300_dd",
           name="沪深300回撤超50%占比（乐咕/沪深300成分自算）",
           status=status, params={
               "start": start_date, "end": end_date, "self_cutoff": cutoff,
               "legu_latest": latest or None,
               "legu_days": len(legu_dates), "self_days": len(self_dates),
               "legu_rows": int(len(df_legu)), "self_calc_rows": int(len(df_self)),
               "legu_missing_count": len(legu_missing),
               "self_missing_count": len(self_missing),
               "preserved_legu_dates": len(existing_legu_dates),
               "legu_error": legu_error, "self_error": self_reason,
           },
           started=started, attempts=1 if not legu_error else retries,
           rows=len(df), error=error)
    df.attrs["notes"] = note_text
    df.attrs["legu_error"] = legu_error
    df.attrs["self_error"] = self_reason
    if status == "failed":
        logger.warning("[交易·沪深300回撤占比] 采集失败：%s", error)
    else:
        suffix = f"；说明：{note_text}" if note_text else ""
        logger.info("[交易·沪深300回撤占比] 完成：乐咕 %d 日 / 自算 %d 日（保留乐咕历史 %d 日）%s",
                    len(df_legu), len(df_self), len(existing_legu_dates), suffix)
    return df




FEAR_GREED_RAW_COLUMNS = ("trade_date", "fear_greed", "source", "collected_at")


def _empty_fear_greed_df() -> pd.DataFrame:
    return pd.DataFrame(columns=list(FEAR_GREED_RAW_COLUMNS))


def parse_fear_greed_rows(payload, start_date: str | None, end_date: str | None,
                          collected_at: str) -> pd.DataFrame:
    """纯函数：韭圈儿 fear-greed history → trade_fear_greed_raw 行（按交易日升序、去重、跳过非数值）。"""
    history = payload.get("history") if isinstance(payload, dict) else None
    if not isinstance(history, list) or not history:
        return _empty_fear_greed_df()
    rows: dict[str, dict] = {}
    sd = str(start_date)[:10] if start_date else ""
    ed = str(end_date)[:10] if end_date else ""
    for item in history:
        if not isinstance(item, dict):
            continue
        day = str(item.get("date") or "")[:10]
        if len(day) != 10:
            continue
        raw = item.get("value")
        try:
            val = float(raw)
        except (TypeError, ValueError):
            continue
        if not math.isfinite(val):
            continue
        if sd and day < sd:
            continue
        if ed and day > ed:
            continue
        rows[day] = {
            "trade_date": day,
            "fear_greed": round(val, 2),
            "source": SOURCE_FEAR_GREED,
            "collected_at": collected_at,
        }
    if not rows:
        return _empty_fear_greed_df()
    return pd.DataFrame([rows[d] for d in sorted(rows)], columns=list(FEAR_GREED_RAW_COLUMNS))


def _fetch_fear_greed(retries: int, retry_interval: float) -> dict:
    """调用韭圈儿恐贪指数接口，返回 JSON（含 history 全量日频序列）。"""
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                      "(KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Referer": "https://www.funddb.cn/indicators?tab=fg",
        "Accept": "application/json, text/plain, */*",
    }

    last_exc: Exception | None = None
    for attempt in range(1, max(1, retries) + 1):
        try:
            resp = requests.get(FUNDDB_FEAR_GREED_API, headers=headers, timeout=30)
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, dict) or not isinstance(payload.get("history"), list) \
                    or not payload["history"]:
                raise RuntimeError(f"恐贪指数接口返回异常：{str(payload)[:200]}")
            return payload
        except Exception as exc:  # noqa: BLE001 - 重试后抛出最后一次异常
            last_exc = exc
            if attempt < retries and retry_interval:
                time.sleep(retry_interval)
    raise last_exc if last_exc else RuntimeError("恐贪指数接口未返回数据")


def _collect_fear_greed(start_date: str, end_date: str, *, retries: int,
                        retry_interval: float, monitor, collected_at: str,
                        db_path=None) -> pd.DataFrame:
    """采集恐贪指数：首次（库内无数据）自动回填 2020-08-03 起全部历史，之后按区间增量。

    只采集韭圈儿 fear-greed history 的 value 一列，不采 5 个构成因子、不采上证指数收盘。
    """
    started = time.time()
    try:
        payload = _fetch_fear_greed(retries, retry_interval)
    except Exception as exc:  # noqa: BLE001 - 接口失败写监控并返回空表
        reason = describe_failure(exc, extra="接口=fear-greed")
        report(monitor, category="交易", key="trade.fear_greed", name="恐贪指数",
               status="failed",
               params={"start": start_date, "end": end_date},
               started=started, attempts=retries, rows=0, error=reason)
        logger.warning("[交易·恐贪指数] 采集失败：%s", reason)
        return _empty_fear_greed_df()

    backfill = False
    if db_path:
        try:
            existing = storage.read_trade_raw(db_path, "fear_greed")
            backfill = existing is None or existing.empty
        except Exception as exc:  # noqa: BLE001 - 读取失败不影响本次按区间采集
            logger.warning("[交易·恐贪指数] 读取已入库历史失败：%s", exc)
    if backfill:
        df = parse_fear_greed_rows(payload, None, None, collected_at)
        scope = "全量回填"
    else:
        df = parse_fear_greed_rows(payload, start_date, end_date, collected_at)
        scope = f"{start_date}~{end_date}"

    if df.empty:
        reason = f"所选区间内无恐贪指数数据（{scope}）"
        report(monitor, category="交易", key="trade.fear_greed", name="恐贪指数",
               status="failed",
               params={"start": start_date, "end": end_date, "backfill": backfill},
               started=started, attempts=1, rows=0, error=reason)
        logger.warning("[交易·恐贪指数] 采集为空：%s", reason)
    else:
        report(monitor, category="交易", key="trade.fear_greed", name="恐贪指数",
               status="success",
               params={"start": start_date, "end": end_date, "backfill": backfill},
               started=started, attempts=1, rows=len(df))
        logger.info("[交易·恐贪指数] 采集完成（%s）：%d 行，最新 %s = %.2f",
                    scope, len(df), str(df["trade_date"].iloc[-1]),
                    float(df["fear_greed"].iloc[-1]))
    return df


def collect_trade(codes: list[str] | None = None, start_date: str | None = None,
                  end_date: str | None = None, *, monitor=None, retries: int = 3,
                  retry_interval: float = 2.0, sources: list[str] | None = None,
                  db_path=None,
                  risk_premium_codes: list[str] | None = None) -> dict[str, pd.DataFrame]:
    """采集交易原始数据，返回 {exchange/margin/snapshot/breadth/congestion/risk_premium/bond_yield/index_futures: DataFrame}。

    codes    : 兼容接口，实际以 sources 选择原始数据源
    start/end: YYYY-MM-DD；留空时默认最近一个已结束交易日（单日）
    sources  : 要采集的原始源列表，留空采集全部默认源
    """
    requested = sources or codes
    selected = list(requested) if requested else list(SOURCES_KEYS)
    selected = [s for s in selected if s in SOURCES_KEYS]
    if not selected:
        if requested:
            logger.warning("交易采集：所选来源均不在可采集清单（%s），本次不采集", requested)
        else:
            selected = list(SOURCES_KEYS)

    if not start_date and not end_date:
        start_date, end_date = _default_range()
        logger.info("交易采集默认区间：%s（最近已结束交易日）", start_date)
    elif not start_date or not end_date:
        d_start, d_end = _default_range()
        start_date = start_date or d_start
        end_date = end_date or d_end
    collected_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    result: dict[str, pd.DataFrame] = {}
    # 同一任务内新高新低与均线统计共用一次腾讯前复权日K取数，避免重复请求 5000+ 只
    self_klines_cache: dict = {}
    if "exchange" in selected:
        result["exchange"] = _collect_exchange(
            start_date, end_date, retries=retries, retry_interval=retry_interval,
            monitor=monitor, collected_at=collected_at,
            db_path=db_path)
    if "margin" in selected:
        result["margin"] = _collect_margin(start_date, end_date, retries=retries,
                                           retry_interval=retry_interval, monitor=monitor,
                                           collected_at=collected_at)
    if "snapshot" in selected:
        result["snapshot"] = collect_snapshot(
            start_date, end_date, db_path=db_path, monitor=monitor,
            retries=retries, retry_interval=retry_interval, collected_at=collected_at)
    if "breadth" in selected:
        result["breadth"] = _collect_breadth(start_date, end_date, monitor=monitor,
                                             collected_at=collected_at, db_path=db_path)
    if "congestion" in selected:
        result["congestion"] = _collect_congestion(start_date, end_date, monitor=monitor,
                                                   collected_at=collected_at)
    if "risk_premium" in selected:
        result["risk_premium"] = _collect_risk_premium(
            start_date, end_date, monitor=monitor, collected_at=collected_at,
            retries=retries, retry_interval=retry_interval,
            series_codes=risk_premium_codes,
        )
    if "bond_yield" in selected:
        result["bond_yield"] = _collect_bond_yield(
            start_date, end_date, monitor=monitor, collected_at=collected_at,
            retries=retries, retry_interval=retry_interval,
        )
    if "index_futures" in selected:
        result["index_futures"] = _collect_index_futures(
            start_date, end_date, monitor=monitor, collected_at=collected_at,
            retries=retries, retry_interval=retry_interval, db_path=db_path,
        )
    if "index_roe" in selected:
        result["index_roe"] = _collect_index_roe(
            start_date, end_date, retries=retries, retry_interval=retry_interval,
            monitor=monitor, collected_at=collected_at)
    if "high_low" in selected:
        result["high_low"] = _collect_high_low(
            start_date, end_date, retries=retries, retry_interval=retry_interval,
            monitor=monitor, collected_at=collected_at, db_path=db_path,
            self_cache=self_klines_cache)
    if "ma_stats" in selected:
        result["ma_stats"] = _collect_ma_stats(
            start_date, end_date, retries=retries, retry_interval=retry_interval,
            monitor=monitor, collected_at=collected_at, db_path=db_path,
            self_cache=self_klines_cache)
    if "hs300_dd" in selected:
        result["hs300_dd"] = _collect_hs300_dd(
            start_date, end_date, retries=retries, retry_interval=retry_interval,
            monitor=monitor, collected_at=collected_at, db_path=db_path)
    if "fear_greed" in selected:
        result["fear_greed"] = _collect_fear_greed(
            start_date, end_date, retries=retries, retry_interval=retry_interval,
            monitor=monitor, collected_at=collected_at, db_path=db_path)
    return result
