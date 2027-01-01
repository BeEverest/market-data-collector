"""
宏观数据采集：央行 / 统计局 / 交易所 / 东财美国经济数据，月度与季度混合频率。

指标组：
  货币与信贷：M0 / M1 / M2、居民储蓄存款、人民币存款、人民币贷款、社会融资规模存量
  外贸：出口额、进口额、进出口总额
  消费与物价：社会消费品零售总额、CPI、PPI
  景气与市场：制造业PMI、非制造业PMI、央行黄金储备（A股总市值已改为日交易采集 a_share_mc）
  增长与投资：中国GDP、固定资产投资额累计增长、美国GDP、美国CPI/核心CPI/核心PPI同比、
    新增非农就业、失业率、联邦基金目标利率上下限

美国指标统一来自东方财富数据中心 `RPT_ECONOMICVALUE_USA`（与 akshare 同源），
由 `macro_usa_em` 按指标 ID 抓取全历史并按月份归一。

统一输出：指标代码 / 指标名称 / 日期 / 数值 / 单位 / 同比(%) / 环比(%) / 数据源 / 采集时间

运维监控：每个宏观接口调用经 _fetch 记录到 Monitor（成功/失败/失败原因/耗时/行数），
支持 only 参数只采集指定接口，用于失败接口重跑。
"""
from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from datetime import datetime

import pandas as pd

from . import ak_compat
from .macro_usa_em import (
    US_EM_REPORT,
    US_EM_SERIES,
    US_EM_SOURCE,
    US_EM_SOURCE_SHORT,
    US_EM_URL,
    fetch_us_indicator,
)
from market_data.monitoring import describe_failure, describe_http_failure

logger = logging.getLogger(__name__)

OUTPUT_COLUMNS = [
    "指标代码", "指标名称", "日期", "数值", "单位",
    "同比(%)", "环比(%)", "数据源", "采集时间",
]

PBC = "中国人民银行（akshare 封装）"
NBS = "国家统计局（akshare 封装）"
EXCHANGE = "交易所/第三方（akshare 封装）"

# 社融存量改由央行《社会融资规模存量统计表》官方接口提供，不再走锚点+增量插值
SFR_STOCK_IFACE = "sfr_stock_official"
SFR_STOCK_SOURCE = "中国人民银行（调查统计司·社会融资规模存量统计表）"

# 公募基金行业数据：中国证券投资基金业协会（AMAC）官方统计
AMAC_FUND_IFACE = "amac_public_fund"
AMAC_FUND_SOURCE = "中国证券投资基金业协会（AMAC·公募基金行业数据）"

# 固定资产投资额累计增长：国家统计局全国数据通用接口（新站 monthly），取「固定资产投资概况」目录
NBS_FAI_IFACE = "nbs_fai_cum_yoy"
NBS_FAI_PATH = "固定资产投资 (不含农户)>固定资产投资概况"
NBS_FAI_NAME = "固定资产投资额累计增长"

# 景气与库存（国家统计局通用接口，月度）：
#   产成品存货同比 / 规上工业增加值（同比+累计）/ 综合PMI产出指数 / 制造业PMI 新订单+产成品库存；
#   工业产能利用率累计值走季度数据（官方新站自 2021Q1 起）。
NBS_FINISHED_INV_IFACE = "nbs_finished_inventory"
NBS_IND_VA_IFACE = "nbs_industrial_value_added"
NBS_PMI_COMP_IFACE = "nbs_pmi_composite"
NBS_PMI_MFG_IFACE = "nbs_pmi_manufacturing"
NBS_CAPACITY_IFACE = "nbs_capacity_utilization"
# (接口名, kind, path, period, 是否季度, ((系列代码, 统计局宽表行名), ...))
NBS_PROSPERITY_SPECS: tuple[tuple[str, str, str, str, bool, tuple[tuple[str, str], ...]], ...] = (
    (NBS_FINISHED_INV_IFACE, "月度数据", "工业>工业企业主要经济指标", "2001-", False,
     (("FINISHED_INV_YOY", "产成品存货增减(%)"),)),
    (NBS_IND_VA_IFACE, "月度数据", "工业>规上工业增加值增长速度", "2000-", False,
     (("IA_YOY", "规上工业增加值_同比增长(%)"), ("IA_CUM_YOY", "规上工业增加值累计增长(%)"))),
    (NBS_PMI_COMP_IFACE, "月度数据", "采购经理指数>综合PMI产出指数", "2015-", False,
     (("PMI_COMPOSITE", "综合PMI产出指数(%)"),)),
    (NBS_PMI_MFG_IFACE, "月度数据", "采购经理指数>制造业采购经理指数", "2005-", False,
     (("PMI_NEW_ORDERS", "新订单指数(%)"), ("PMI_INVENTORY", "产成品库存指数(%)"))),
    (NBS_CAPACITY_IFACE, "季度数据", "工业>工业产能利用率>按三大门类分工业产能利用率",
     "2021-", True, (("CAPACITY_UTIL_CUM", "工业产能利用率_累计值(%)"),)),
)

# 接口键 -> 中文名称，用于监控报告
IFACE_NAMES = {
    "macro_china_money_supply": "货币供应量 M0/M1/M2",
    "macro_rmb_deposit": "人民币存款（含居民储蓄）",
    "macro_rmb_loan": "人民币贷款余额",
    "macro_china_shrzgm": "社会融资规模增量（旧插值口径，已停用）",
    SFR_STOCK_IFACE: "社会融资规模存量（央行官方统计表）",
    AMAC_FUND_IFACE: "公募基金行业数据（AMAC）",
    "macro_china_hgjck": "海关进出口",
    "macro_china_consumer_goods_retail": "社会消费品零售总额",
    "macro_china_cpi": "CPI 居民消费价格指数",
    "macro_china_ppi": "PPI 工业生产者出厂价格指数",
    "macro_china_pmi": "PMI 采购经理指数",
    "macro_china_foreign_exchange_gold": "央行黄金储备",
    "macro_china_gdp": "中国GDP（季度绝对值）",
    NBS_FAI_IFACE: "国家统计局：固定资产投资额累计增长",
    NBS_FINISHED_INV_IFACE: "国家统计局：产成品存货同比",
    NBS_IND_VA_IFACE: "国家统计局：规上工业增加值增长速度",
    NBS_PMI_COMP_IFACE: "国家统计局：综合PMI产出指数",
    NBS_PMI_MFG_IFACE: "国家统计局：制造业PMI新订单/产成品库存",
    NBS_CAPACITY_IFACE: "国家统计局：工业产能利用率累计值",
    "em_usa_gdp": "美国GDP季调环比(东财)",
    "em_usa_cpi_yoy": "美国CPI同比(东财)",
    "em_usa_core_cpi_yoy": "美国核心CPI同比(东财)",
    "em_usa_core_ppi_yoy": "美国核心PPI同比(东财)",
    "em_usa_nonfarm": "美国新增非农就业人数(东财)",
    "em_usa_rate_upper": "美国联邦基金目标利率上限(东财)",
    "em_usa_rate_lower": "美国联邦基金目标利率下限(东财)",
    "em_usa_unemployment_rate": "美国失业率(东财)",
}

# 权威指标目录：供 Web 精确采集下拉与代码→接口推导使用。
# 一个接口可产出多个指标（如 money_supply -> M0/M1/M2），按 code 过滤输出行。
CATALOG: list[dict] = [
    {"code": "M2", "name": "广义货币(M2)", "iface": "macro_china_money_supply", "unit": "亿元", "granularity": "月度", "source": PBC},
    {"code": "M1", "name": "狭义货币(M1)", "iface": "macro_china_money_supply", "unit": "亿元", "granularity": "月度", "source": PBC},
    {"code": "M0", "name": "流通中货币(M0)", "iface": "macro_china_money_supply", "unit": "亿元", "granularity": "月度", "source": PBC},
    {"code": "HH_DEPOSIT", "name": "居民储蓄存款余额", "iface": "macro_rmb_deposit", "unit": "亿元", "granularity": "月度", "source": PBC},
    {"code": "RMB_DEPOSIT", "name": "人民币存款余额", "iface": "macro_rmb_deposit", "unit": "亿元", "granularity": "月度", "source": PBC},
    {"code": "RMB_LOAN", "name": "人民币贷款余额", "iface": "macro_rmb_loan", "unit": "亿元", "granularity": "月度", "source": PBC},
    {"code": "SFR_STOCK", "name": "社会融资规模存量", "iface": SFR_STOCK_IFACE, "unit": "亿元", "granularity": "月度", "source": SFR_STOCK_SOURCE},
    {"code": "EXPORT", "name": "出口额", "iface": "macro_china_hgjck", "unit": "亿美元", "granularity": "月度", "source": "海关总署（akshare 封装）"},
    {"code": "IMPORT", "name": "进口额", "iface": "macro_china_hgjck", "unit": "亿美元", "granularity": "月度", "source": "海关总署（akshare 封装）"},
    {"code": "TRADE_TOTAL", "name": "进出口总额", "iface": "macro_china_hgjck", "unit": "亿美元", "granularity": "月度", "source": "海关总署（akshare 封装）"},
    {"code": "RETAIL_SALES", "name": "社会消费品零售总额(当月)", "iface": "macro_china_consumer_goods_retail", "unit": "亿元", "granularity": "月度", "source": NBS},
    {"code": "CPI", "name": "居民消费价格指数CPI", "iface": "macro_china_cpi", "unit": "上年同月=100", "granularity": "月度", "source": NBS},
    {"code": "PPI", "name": "工业生产者出厂价格指数PPI", "iface": "macro_china_ppi", "unit": "上年同月=100", "granularity": "月度", "source": NBS},
    {"code": "PMI_MFG", "name": "制造业PMI", "iface": "macro_china_pmi", "unit": "指数", "granularity": "月度", "source": NBS},
    {"code": "PMI_NONMFG", "name": "非制造业PMI", "iface": "macro_china_pmi", "unit": "指数", "granularity": "月度", "source": NBS},
    {"code": "GOLD_RESERVE", "name": "央行黄金储备", "iface": "macro_china_foreign_exchange_gold", "unit": "万盎司", "granularity": "月度", "source": "国家外汇管理局（akshare 封装）"},
    {"code": "CN_GDP", "name": "中国GDP(季度绝对值)", "iface": "macro_china_gdp", "unit": "亿元", "granularity": "季度", "source": NBS},
    {"code": "FAI_CUM_YOY", "name": "固定资产投资额累计增长", "iface": NBS_FAI_IFACE, "unit": "%", "granularity": "月度", "source": NBS},
    {"code": "FINISHED_INV_YOY", "name": "产成品存货同比", "iface": NBS_FINISHED_INV_IFACE, "unit": "%", "granularity": "月度", "source": NBS},
    {"code": "IA_YOY", "name": "规上工业增加值同比增长", "iface": NBS_IND_VA_IFACE, "unit": "%", "granularity": "月度", "source": NBS},
    {"code": "IA_CUM_YOY", "name": "规上工业增加值累计增长", "iface": NBS_IND_VA_IFACE, "unit": "%", "granularity": "月度", "source": NBS},
    {"code": "PMI_COMPOSITE", "name": "综合PMI产出指数", "iface": NBS_PMI_COMP_IFACE, "unit": "指数", "granularity": "月度", "source": NBS},
    {"code": "PMI_NEW_ORDERS", "name": "制造业新订单指数", "iface": NBS_PMI_MFG_IFACE, "unit": "指数", "granularity": "月度", "source": NBS},
    {"code": "PMI_INVENTORY", "name": "制造业产成品库存指数", "iface": NBS_PMI_MFG_IFACE, "unit": "指数", "granularity": "月度", "source": NBS},
    {"code": "CAPACITY_UTIL_CUM", "name": "工业产能利用率累计值", "iface": NBS_CAPACITY_IFACE, "unit": "%", "granularity": "季度", "source": NBS},
    {"code": "US_GDP", "name": "美国GDP季调环比", "iface": "em_usa_gdp", "unit": "%", "granularity": "季度", "source": US_EM_SOURCE},
    {"code": "US_CPI", "name": "美国CPI同比", "iface": "em_usa_cpi_yoy", "unit": "%", "granularity": "月度", "source": US_EM_SOURCE},
    {"code": "US_CORE_CPI", "name": "美国核心CPI同比", "iface": "em_usa_core_cpi_yoy", "unit": "%", "granularity": "月度", "source": US_EM_SOURCE},
    {"code": "US_CORE_PPI_YOY", "name": "美国核心PPI同比", "iface": "em_usa_core_ppi_yoy", "unit": "%", "granularity": "月度", "source": US_EM_SOURCE},
    {"code": "US_NONFARM", "name": "美国新增非农就业人数", "iface": "em_usa_nonfarm", "unit": "千人", "granularity": "月度", "source": US_EM_SOURCE},
    {"code": "US_RATE_UPPER", "name": "美国联邦基金目标利率上限", "iface": "em_usa_rate_upper", "unit": "%", "granularity": "月度", "source": US_EM_SOURCE},
    {"code": "US_RATE_LOWER", "name": "美国联邦基金目标利率下限", "iface": "em_usa_rate_lower", "unit": "%", "granularity": "月度", "source": US_EM_SOURCE},
    {"code": "US_UNEMPLOYMENT_RATE", "name": "美国失业率", "iface": "em_usa_unemployment_rate", "unit": "%", "granularity": "月度", "source": US_EM_SOURCE},
    # ---- 公募基金行业数据（AMAC，月度）----
    {"code": "AMAC_FUND_NUM", "name": "公募基金数量", "iface": AMAC_FUND_IFACE, "unit": "只", "granularity": "月度", "source": AMAC_FUND_SOURCE},
    {"code": "AMAC_FUND_SCALE", "name": "公募基金规模", "iface": AMAC_FUND_IFACE, "unit": "万亿元", "granularity": "月度", "source": AMAC_FUND_SOURCE},
    {"code": "AMAC_MGR_NUM", "name": "公募基金管理人数量", "iface": AMAC_FUND_IFACE, "unit": "家", "granularity": "月度", "source": AMAC_FUND_SOURCE},
    *[
        {"code": f"{code_prefix}_{suffix}",
         "name": f"公募基金{label}{cn}",
         "iface": AMAC_FUND_IFACE, "unit": unit, "granularity": "月度", "source": AMAC_FUND_SOURCE}
        for code_prefix, label, unit in (
            ("AMAC_NAV", "净值", "亿元"), ("AMAC_SHARE", "份额", "亿份"), ("AMAC_NUM", "数量", "只"))
        for suffix, cn in (
            ("STOCK", "股票基金"), ("MIXED", "混合基金"), ("BOND", "债券基金"),
            ("MONEY", "货币市场基金"), ("QDII", "QDII基金"), ("FOF", "基金中基金"),
            ("OTHER", "其他基金"), ("TOTAL", "全部基金"))
    ],
]

# 公募基金行业指标在 Web 配置页统一归入「公募基金行业」类别，不再显示为泛化的「月度」。
# 看板已有独立的「基金行业」Tab（AMAC 2 图），这里的 category 只用于目录/配置页归类展示。
AMAC_CATEGORY = "公募基金行业"
for _item in CATALOG:
    if _item["iface"] == AMAC_FUND_IFACE:
        _item["category"] = AMAC_CATEGORY

CODE_TO_IFACE: dict[str, str] = {item["code"]: item["iface"] for item in CATALOG}

# Web 预览/配置页把公募基金 27 项合并展示时使用的聚合标记；精确采集传入时需展开为真实指标代码。
AMAC_GROUP_CODE = "AMAC_FUND_GROUP"


def resolve_target_codes(codes) -> tuple[set[str] | None, set[str] | None]:
    """把精确采集传入的宏观指标代码归一为 (输出代码集合, 需调用接口集合)。

    - 未传代码 → (None, None)，采集全部宏观指标；
    - 传聚合标记 AMAC_FUND_GROUP → 展开为全部公募基金指标代码（只调 AMAC 接口）；
    - 含未知代码 → 抛出 ValueError，绝不回退为「采集全部接口」。
    """
    code_set = {str(c).strip() for c in (codes or []) if str(c).strip()}
    if not code_set:
        return None, None
    if AMAC_GROUP_CODE in code_set:
        code_set = (code_set - {AMAC_GROUP_CODE}) | {
            item["code"] for item in CATALOG if item["iface"] == AMAC_FUND_IFACE
        }
    unknown = sorted(c for c in code_set if c not in CODE_TO_IFACE)
    if unknown:
        raise ValueError(f"未知宏观指标代码：{'、'.join(unknown)}")
    return code_set, {CODE_TO_IFACE[c] for c in code_set}


def catalog() -> list[dict]:
    """返回宏观指标目录（含接口名，供监控展示）。"""
    return [dict(item) for item in CATALOG]


# 美国指标走东财 RPT_ECONOMICVALUE_USA：每个逻辑接口对应一个 INDICATOR_ID。
def _us_fetcher(indicator_id: str) -> Callable[[], pd.DataFrame]:
    def _call() -> pd.DataFrame:
        return fetch_us_indicator(indicator_id)

    return _call


CUSTOM_FETCHERS: dict[str, Callable[[], pd.DataFrame]] = {
    name: _us_fetcher(meta[0]) for name, meta in US_EM_SERIES.items()
}


def _normalize_month(value) -> str:
    """把 2026年10月份 / 2026-10 / 2026.10 / 201610 统一成 2026-10。"""
    s = "" if value is None else str(value).strip()
    m = re.search(r"(\d{4})\D+(\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    m = re.match(r"^(\d{4})[-./](\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    m = re.match(r"^(\d{4})(\d{2})$", s)
    if m:
        return f"{m.group(1)}-{m.group(2)}"
    return s


_CN_QUARTER = {"一": 1, "二": 2, "三": 3, "四": 4}


def _normalize_quarter(value) -> str:
    """把 2026年第1-3季度 / 2026年第1季度 / 2026年第三季度 映射为季末月 YYYY-MM。"""
    s = "" if value is None else str(value).strip()
    m = re.search(r"(\d{4})\s*年第\s*1-(\d)\s*季度", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)) * 3:02d}"
    m = re.search(r"(\d{4})\s*年第\s*([一二三四1-4])\s*季度", s)
    if m:
        q = _CN_QUARTER.get(m.group(2)) or int(m.group(2))
        return f"{m.group(1)}-{q * 3:02d}"
    return _normalize_month(s)


def _to_float(value):
    if value is None:
        return None
    s = str(value).strip().replace("%", "").replace(",", "")
    if s in ("", "-", "--", "nan", "None", "NaN"):
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def _parse_nbs_fai_cum_yoy(raw: pd.DataFrame) -> pd.DataFrame:
    """把统计局宽表（行=指标名，列=YYYY年M月）转成「月份/数值」长表。

    只取「固定资产投资额累计增长」这一行（同目录还有民间投资、三次产业等指标），
    列名归一成 YYYY-MM 并按月份升序去重；缺月（每年 1 月合并发布）不补值。
    """
    cols = ["月份", "数值"]
    if raw is None or getattr(raw, "empty", True):
        return pd.DataFrame(columns=cols)
    pos = None
    for i, label in enumerate(raw.index):
        norm = re.sub(r"\s+", "", str(label))
        if norm in (NBS_FAI_NAME, f"{NBS_FAI_NAME}(%)", f"{NBS_FAI_NAME}（%）"):
            pos = i
            break
    if pos is None:
        return pd.DataFrame(columns=cols)
    out: list[tuple[str, float]] = []
    for col, val in raw.iloc[pos].items():
        month = _normalize_month(col)
        if not re.match(r"^\d{4}-\d{2}$", month or ""):
            continue
        num = _to_float(val)
        if num is None:
            continue
        out.append((month, num))
    if not out:
        return pd.DataFrame(columns=cols)
    frame = pd.DataFrame(out, columns=cols)
    frame = frame.drop_duplicates("月份", keep="last").sort_values("月份")
    return frame.reset_index(drop=True)


def _fetch_nbs_fai_cum_yoy() -> pd.DataFrame:
    """抓取国家统计局「固定资产投资额累计增长 (%)」全历史（1998- 起）。"""
    import akshare as ak

    fn = getattr(ak, "macro_china_nbs_nation", None)
    if fn is None:
        raise RuntimeError("akshare 缺少 macro_china_nbs_nation 接口")
    raw = fn(kind="月度数据", path=NBS_FAI_PATH, period="1998-")
    return _parse_nbs_fai_cum_yoy(raw)


# 统计局固定资产投资走独立抓取函数（通用接口需传 kind/path/period，无参 _fetch 不能直调）
CUSTOM_FETCHERS[NBS_FAI_IFACE] = _fetch_nbs_fai_cum_yoy


def _parse_nbs_wide(raw: pd.DataFrame, rows: tuple[tuple[str, str], ...],
                    *, quarterly: bool = False) -> pd.DataFrame:
    """统计局宽表（行=指标名，列=YYYY年M月 / YYYY年第N季度）→ 长表「系列/月份/数值」。

    rows 给 (目标代码, 宽表行名)；行名按去空白后精确匹配，找不到的行跳过不报错。
    月度列归一成 YYYY-MM，季度列映射为季末月（YYYY-03/06/09/12）；缺值跳过。
    """
    cols = ["系列", "月份", "数值"]
    if raw is None or getattr(raw, "empty", True):
        return pd.DataFrame(columns=cols)
    index = {re.sub(r"\s+", "", str(lbl)): lbl for lbl in raw.index}
    out: list[tuple[str, str, float]] = []
    norm = _normalize_quarter if quarterly else _normalize_month
    for code, row_name in rows:
        lbl = index.get(re.sub(r"\s+", "", row_name))
        if lbl is None:
            continue
        for col, val in raw.loc[lbl].items():
            month = norm(col)
            if not re.match(r"^\d{4}-\d{2}$", month or ""):
                continue
            num = _to_float(val)
            if num is None:
                continue
            out.append((code, month, num))
    if not out:
        return pd.DataFrame(columns=cols)
    frame = pd.DataFrame(out, columns=cols)
    return (frame.drop_duplicates(["系列", "月份"], keep="last")
            .sort_values(["系列", "月份"]).reset_index(drop=True))


def _nbs_wide_fetcher(kind: str, path: str, period: str, rows: tuple[tuple[str, str], ...],
                      *, quarterly: bool = False) -> Callable[[], pd.DataFrame]:
    """构造一个国家统计局通用接口抓取函数（按宽表行名解析为长表）。"""
    def _call() -> pd.DataFrame:
        import akshare as ak

        fn = getattr(ak, "macro_china_nbs_nation", None)
        if fn is None:
            raise RuntimeError("akshare 缺少 macro_china_nbs_nation 接口")
        raw = fn(kind=kind, path=path, period=period)
        return _parse_nbs_wide(raw, rows, quarterly=quarterly)

    return _call


for _iface, _kind, _path, _period, _quarterly, _rows in NBS_PROSPERITY_SPECS:
    CUSTOM_FETCHERS[_iface] = _nbs_wide_fetcher(
        _kind, _path, _period, _rows, quarterly=_quarterly)


def _fetch(ak, fn_name: str, *, monitor=None, retries: int = 1,
           retry_interval: float = 0.0, only: set[str] | None = None,
           params: dict | None = None) -> pd.DataFrame:
    """调用一个宏观接口，记录每次调用状态并支持重试。

    only 非空时仅调用集合内的接口（用于失败接口重跑），其余返回空表且不记录。
    params 写入监控记录，标注本次调用的时间范围/指标代码。
    """
    if only is not None and fn_name not in only:
        return pd.DataFrame()

    # 完整调用参数：函数级时间范围 + 具体接口标识 + 数据源 + 东财报表/指标 ID
    call_params: dict = dict(params or {})
    call_params.setdefault("interface", fn_name)
    em_meta = US_EM_SERIES.get(fn_name)
    if em_meta:
        call_params.setdefault("source", US_EM_SOURCE_SHORT)
        call_params.setdefault("reportName", US_EM_REPORT)
        call_params.setdefault("indicator_id", em_meta[0])
        call_params.setdefault("url", US_EM_URL)
    else:
        call_params.setdefault("source", "akshare")
        # 仅在「实际调的接口名 ≠ 逻辑名」时标注（例如 akshare 改名），
        # 未改名时不重复记录，避免监控参数里出现与 interface 相同的冗余字段。
        actual_name = ak_compat.resolve_name(fn_name)
        if actual_name and actual_name != fn_name:
            call_params.setdefault("akshare_interface", actual_name)
    # 受影响标的：宏观接口对应指标名 + 东财指标 ID，便于失败明细定位
    target_label = IFACE_NAMES.get(fn_name, fn_name)
    indicator_id = call_params.get("indicator_id", "")
    call_params["受影响标的"] = (
        f"{target_label}({indicator_id})" if indicator_id else target_label
    )

    started = time.time()
    last_exc: Exception | None = None
    attempts = 0
    for attempt in range(1, retries + 1):
        attempts = attempt
        try:
            fetcher = CUSTOM_FETCHERS.get(fn_name)
            df = fetcher() if fetcher else ak_compat.resolve(fn_name, ak)()
            if df is not None and not df.empty:
                if monitor:
                    monitor.record(
                        category="宏观", interface_key=f"macro.{fn_name}",
                        interface_name=IFACE_NAMES.get(fn_name, fn_name),
                        status="success", attempts=attempt, rows=len(df),
                        params=call_params, duration_sec=time.time() - started,
                    )
                return df
            last_exc = None  # 空表属于无数据，非异常
            if attempt < retries:
                time.sleep(retry_interval)
        except Exception as exc:  # noqa: BLE001 - 采集重试循环：捕获后按 attempt 重试，最终失败走统一失败收口
            last_exc = exc
            if attempt < retries:
                time.sleep(retry_interval)

    if last_exc is not None:
        resp = getattr(last_exc, "response", None)
        snippet = ""
        if resp is not None:
            try:
                snippet = " ".join(str(getattr(resp, "text", "") or "").split())[:200]
            except Exception:  # noqa: BLE001 - 响应片段仅用于失败原因描述，取不到就留空
                snippet = ""
        reason = describe_http_failure(
            last_exc, url=US_EM_URL if em_meta else "", response_text=snippet,
            extra=f"受影响标的={call_params['受影响标的']}",
        )
    else:
        reason = describe_failure(
            None, empty=True, extra=f"受影响标的={call_params['受影响标的']}"
        )
    if monitor:
        monitor.record(
            category="宏观", interface_key=f"macro.{fn_name}",
            interface_name=IFACE_NAMES.get(fn_name, fn_name),
            status="failed", attempts=attempts, rows=0, error=reason,
            params=call_params, duration_sec=time.time() - started,
        )
    logger.error("宏观接口 %s 调用失败：%s", fn_name, reason)
    return pd.DataFrame()


def collect_macro(
    start_date: str | None = None,
    end_date: str | None = None,
    *,
    monitor=None,
    only: set[str] | None = None,
    codes: set[str] | None = None,
    retries: int = 1,
    retry_interval: float = 0.0,
    sa_mom_map: dict[str, float] | None = None,
    sa_mom_url: str = "",
    sfr_stock_map: dict[str, tuple[float, float]] | None = None,
    sfr_stock_url: str = "",
    amac_fund_map: dict[str, dict[str, float]] | None = None,
) -> pd.DataFrame:
    """采集月度宏观指标，返回统一 schema 的 DataFrame。

    only 为接口函数名集合时，仅采集这些接口（失败接口重跑用）。
    codes 为指标代码集合时，仅输出这些指标（精确采集用；仍按接口抓取再一次过滤）。
    start_date / end_date 支持 YYYY-MM 或 YYYY-MM-DD，内部统一按月比较（含端点）。

    sa_mom_map：社零「季调后环比」{YYYY-MM: %}；传入时直接用于覆盖，
        为 None 时自动抓取统计局最新一期（失败则降级保留接口原值）。
        传空 dict {} 可显式禁用覆盖（测试/离线用）。
    sfr_stock_map：社融存量 {YYYY-MM: (存量万亿, 官方增速%)}；传入时直接写入，
        为 None 时自动抓取央行官方存量统计表；抓取失败或传空 dict {} 时本次不产出该指标，
        不再回退到任何插值/估算口径。
    amac_fund_map：公募基金 {代码: {YYYY-MM: 数值}}；传入时直接写入，为 None 时自动抓取 AMAC
        官方汇总与分类月度数据；传空 dict {} 可显式禁用（测试/离线用）。
    """
    import akshare as ak

    start_date = _normalize_month(start_date) if start_date else None
    end_date = _normalize_month(end_date) if end_date else None
    fetch_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    rows: list[dict] = []
    call_params = {
        "start": start_date or "", "end": end_date or "",
        "codes": ",".join(sorted(codes)) if codes else "",
    }
    total_ifaces = len(only) if only is not None else len(IFACE_NAMES)
    fetch_count = 0

    def fetch(fn_name: str) -> pd.DataFrame:
        nonlocal fetch_count
        fetch_count += 1
        df = _fetch(ak, fn_name, monitor=monitor, retries=retries,
                    retry_interval=retry_interval, only=only, params=call_params)
        label = IFACE_NAMES.get(fn_name, fn_name)
        if only is not None and fn_name not in only:
            logger.info("  │ 接口 %d/%d %s：跳过（不在本次重跑范围）",
                        fetch_count, total_ifaces, label)
        elif df.empty:
            logger.warning("  │ 接口 %d/%d %s：无数据",
                           fetch_count, total_ifaces, label)
        else:
            logger.info("  │ 接口 %d/%d %s：返回 %d 行原始记录",
                        fetch_count, total_ifaces, label, len(df))
        return df

    def add(code, name, date, value, unit, yoy=None, mom=None, source=PBC):
        date = _normalize_month(date)
        if start_date and date < start_date:
            return
        if end_date and date > end_date:
            return
        if codes is not None and code not in codes:
            return
        num = _to_float(value)
        if num is None:  # 跳过数据源本身缺失的月份（如统计局1-2月社零合并统计）
            return
        rows.append({
            "指标代码": code,
            "指标名称": name,
            "日期": date,
            "数值": num,
            "单位": unit,
            "同比(%)": _to_float(yoy),
            "环比(%)": _to_float(mom),
            "数据源": source,
            "采集时间": fetch_time,
        })

    logger.info("  [宏观采集] 分步明细：区间 %s ~ %s，本次调用 %d 个接口",
                start_date or "起", end_date or "今", total_ifaces)
    logger.info("  ├ 央行：货币供应量 / 存款 / 贷款 / 社融")
    # ============ 央行：货币供应量 M0 / M1 / M2 ============
    ms = fetch("macro_china_money_supply")
    money_specs = [
        ("M2", "广义货币(M2)", "货币和准货币(M2)-数量(亿元)", "货币和准货币(M2)-同比增长", "货币和准货币(M2)-环比增长"),
        ("M1", "狭义货币(M1)", "货币(M1)-数量(亿元)", "货币(M1)-同比增长", "货币(M1)-环比增长"),
        ("M0", "流通中货币(M0)", "流通中的现金(M0)-数量(亿元)", "流通中的现金(M0)-同比增长", "流通中的现金(M0)-环比增长"),
    ]
    if not ms.empty:
        for code, name, val, yoy, mom in money_specs:
            if not {val, "月份"}.issubset(ms.columns):
                logger.warning("货币供应量接口缺少列，跳过 %s", code)
                continue
            for _, r in ms.iterrows():
                add(code, name, r["月份"], r[val], "亿元", r.get(yoy), r.get(mom), PBC)

    # ============ 央行：存贷款 ============
    dep = fetch("macro_rmb_deposit")
    if not dep.empty:
        for code, name, val, yoy, mom in [
            ("HH_DEPOSIT", "居民储蓄存款余额", "新增储蓄存款-数量", "新增储蓄存款-同比", "新增储蓄存款-环比"),
            ("RMB_DEPOSIT", "人民币存款余额", "新增存款-数量", "新增存款-同比", "新增存款-环比"),
        ]:
            if val not in dep.columns:
                continue
            for _, r in dep.iterrows():
                add(code, name, r["月份"], r[val], "亿元", r.get(yoy), r.get(mom), PBC)

    loan = fetch("macro_rmb_loan")
    if not loan.empty and "累计人民币贷款-总额" in loan.columns:
        for _, r in loan.iterrows():
            add("RMB_LOAN", "人民币贷款余额", r["月份"], r["累计人民币贷款-总额"], "亿元",
                r.get("累计人民币贷款-同比"), source=PBC)

    # ============ 央行：社会融资规模存量（仅央行官方统计表，无插值） ============
    if only is None or SFR_STOCK_IFACE in only or "macro_china_shrzgm" in only:
        started = time.time()
        sfr_url_used = sfr_stock_url or ""
        sfr_label = IFACE_NAMES[SFR_STOCK_IFACE]
        sfr_params = {
            **call_params,
            "interface": SFR_STOCK_IFACE,
            "source": "中国人民银行调查统计司",
            "url": sfr_url_used,
            "受影响标的": "社会融资规模存量（央行官方统计表）",
        }
        try:
            from market_data.collectors.macro_sfr_stock import fetch_sfr_stock

            if sfr_stock_map is None:
                sfr_official, sfr_url_used = fetch_sfr_stock(
                    url=sfr_stock_url or None,
                    start_month=start_date, end_month=end_date,
                )
                sfr_params["url"] = sfr_url_used or ""
                sfr_params["start_month"] = start_date or ""
                sfr_params["end_month"] = end_date or ""
            else:
                sfr_official = sfr_stock_map
                sfr_params["source"] = "调用方传入官方口径"

            before = len(rows)
            if sfr_official:
                for m, (stock_wan, growth) in sorted(sfr_official.items()):
                    add("SFR_STOCK", "社会融资规模存量", m,
                        round(stock_wan * 10000, 4), "亿元", yoy=growth,
                        source=SFR_STOCK_SOURCE)
                logger.info("  │ [社融存量] 央行官方口径写入 %d 个月，来源 %s",
                            len(rows) - before, sfr_url_used or "显式传入口径")
            else:
                logger.warning("  │ [社融存量] 无官方数据，本次不产出该指标（插值逻辑已删除）")

            if monitor:
                monitor.record(
                    category="宏观", interface_key=f"macro.{SFR_STOCK_IFACE}",
                    interface_name=sfr_label, status="success",
                    attempts=1, rows=len(rows) - before, params=sfr_params,
                    duration_sec=time.time() - started,
                )
        except Exception as exc:  # noqa: BLE001 - 社融官方表抓取失败时本次不产出该指标，其余宏观指标照常
            reason = describe_failure(exc, url=sfr_url_used,
                                      extra="受影响标的=社会融资规模存量（央行官方统计表）")
            logger.error("  │ [社融存量] 官方统计表抓取失败，本次不产出该指标：%s", reason)
            if monitor:
                monitor.record(
                    category="宏观", interface_key=f"macro.{SFR_STOCK_IFACE}",
                    interface_name=sfr_label, status="failed", error=reason,
                    params=sfr_params, duration_sec=time.time() - started,
                )

    # ============ 公募基金行业数据（AMAC 官方统计） ============
    if only is None or AMAC_FUND_IFACE in only:
        started = time.time()
        amac_label = IFACE_NAMES[AMAC_FUND_IFACE]
        amac_params: dict[str, object] = {
            **call_params, "interface": AMAC_FUND_IFACE,
            "source": "中国证券投资基金业协会",
            "受影响标的": "公募基金数量/规模/管理人、分类净值/份额/数量",
        }
        try:
            from market_data.collectors import macro_amac_fund as amac

            before = len(rows)
            if amac_fund_map is not None:
                fund_map = amac_fund_map  # 显式传入（测试/回填）
                amac_params["source"] = "调用方传入"
            else:
                # 汇总最新一期
                fund_map, upd = amac.fetch_summary()
                amac_params["summary_update"] = upd
                # 分类月度：按采集窗口逐月抓；无窗口默认最近 24 个月
                months: list[tuple[int, int]] = []
                if start_date or end_date:
                    lo = start_date or "2018-01"
                    hi = end_date or datetime.now().strftime("%Y-%m")
                    yy, mm = int(lo[:4]), int(lo[5:7])
                    eyy, emm = int(hi[:4]), int(hi[5:7])
                    while (yy, mm) <= (eyy, emm):
                        months.append((yy, mm))
                        mm += 1
                        if mm == 13:
                            yy, mm = yy + 1, 1
                else:
                    now = datetime.now()
                    yy, mm = now.year, now.month
                    for _ in range(24):
                        months.append((yy, mm))
                        mm -= 1
                        if mm == 0:
                            yy, mm = yy - 1, 12
                got = 0
                for yy, mm in sorted(months):
                    try:
                        part = amac.fetch_asset_statics(yy, mm)
                    except Exception as exc:  # noqa: BLE001 - 单月失败不影响其它月
                        logger.warning("  │ [公募基金] %d-%02d 抓取失败：%s", yy, mm, exc)
                        continue
                    for code, by_month in part.items():
                        target = fund_map.setdefault(code, {})
                        for d, v in by_month.items():
                            if start_date and d < start_date:
                                continue
                            if end_date and d > end_date:
                                continue
                            target[d] = v
                            got += 1
                amac_params["months_queried"] = len(months)
                amac_params["class_rows"] = got

            written = 0
            for code, by_month in sorted(fund_map.items()):
                meta = next((c for c in CATALOG if c["code"] == code), None)
                if not meta:
                    continue
                for d, v in sorted(by_month.items()):
                    before_rows = len(rows)
                    add(code, meta["name"], d, v, meta["unit"], source=AMAC_FUND_SOURCE)
                    written += len(rows) - before_rows
            logger.info("  │ [公募基金] AMAC 写入 %d 行（%d 个指标）", written,
                        len({c for c in fund_map if c in CODE_TO_IFACE}))

            if monitor:
                monitor.record(
                    category="宏观", interface_key=f"macro.{AMAC_FUND_IFACE}",
                    interface_name=amac_label, status="success",
                    attempts=1, rows=written, params=amac_params,
                    duration_sec=time.time() - started,
                )
        except Exception as exc:  # noqa: BLE001 - AMAC 抓取失败本次不产出该维度，不阻断整体宏观采集
            reason = describe_failure(
                exc, url="https://www.amac.org.cn/sjtj/datastatistics/fundindustrydata/",
                extra="受影响标的=公募基金行业数据（AMAC）")
            logger.error("  │ [公募基金] AMAC 数据抓取失败，本次不产出：%s", reason)
            if monitor:
                monitor.record(
                    category="宏观", interface_key=f"macro.{AMAC_FUND_IFACE}",
                    interface_name=amac_label, status="failed", error=reason,
                    params=amac_params, duration_sec=time.time() - started,
                )

    logger.info("  ├ 海关：进出口（出口 / 进口 / 进出口总额）")
    # ============ 海关：进出口 ============
    trade = fetch("macro_china_hgjck")
    if not trade.empty:
        need = {"月份", "当月出口额-金额", "当月进口额-金额"}
        if need.issubset(trade.columns):
            for _, r in trade.iterrows():
                exp = _to_float(r["当月出口额-金额"])
                imp = _to_float(r["当月进口额-金额"])
                if exp is None or imp is None:
                    continue
                add("EXPORT", "出口额", r["月份"], exp / 1e5, "亿美元",
                    r.get("当月出口额-同比增长"), r.get("当月出口额-环比增长"), "海关总署（akshare 封装）")
                add("IMPORT", "进口额", r["月份"], imp / 1e5, "亿美元",
                    r.get("当月进口额-同比增长"), r.get("当月进口额-环比增长"), "海关总署（akshare 封装）")
                add("TRADE_TOTAL", "进出口总额", r["月份"], (exp + imp) / 1e5, "亿美元",
                    source="海关总署（akshare 封装）")
                # 数据处理模块用「官方累计口径」计算进出口同比：累计出口+累计进口
                cum_exp = _to_float(r.get("累计出口额-金额"))
                cum_imp = _to_float(r.get("累计进口额-金额"))
                if cum_exp is not None and cum_imp is not None:
                    add("TRADE_CUM_TOTAL", "进出口累计总额（官方）", r["月份"],
                        (cum_exp + cum_imp) / 1e5, "亿美元",
                        source="海关总署（akshare 封装·官方累计额）")
        else:
            logger.warning("海关接口缺少列：%s", list(trade.columns))

    logger.info("  ├ 统计局：社会消费品零售 / CPI / PPI / PMI")
    # ============ 统计局：社会消费品零售总额 ============
    retail = fetch("macro_china_consumer_goods_retail")
    if not retail.empty and "当月" in retail.columns:
        for _, r in retail.iterrows():
            add("RETAIL_SALES", "社会消费品零售总额(当月)", r["月份"], r["当月"], "亿元",
                r.get("同比增长"), r.get("环比增长"), NBS)

    # ============ 统计局：CPI / PPI ============
    cpi = fetch("macro_china_cpi")
    if not cpi.empty and "全国-当月" in cpi.columns:
        for _, r in cpi.iterrows():
            add("CPI", "居民消费价格指数CPI", r["月份"], r["全国-当月"], "上年同月=100",
                r.get("全国-同比增长"), r.get("全国-环比增长"), NBS)

    ppi = fetch("macro_china_ppi")
    if not ppi.empty and "当月" in ppi.columns:
        for _, r in ppi.iterrows():
            add("PPI", "工业生产者出厂价格指数PPI", r["月份"], r["当月"], "上年同月=100",
                r.get("当月同比增长"), source=NBS)

    # ============ 统计局：PMI ============
    pmi = fetch("macro_china_pmi")
    if not pmi.empty:
        for code, name, val in [
            ("PMI_MFG", "制造业PMI", "制造业-指数"),
            ("PMI_NONMFG", "非制造业PMI", "非制造业-指数"),
        ]:
            if val not in pmi.columns:
                continue
            for _, r in pmi.iterrows():
                add(code, name, r["月份"], r[val], "指数", source=NBS)

    logger.info("  ├ 外汇局 / 统计局：黄金储备 / 中国GDP（A股总市值已改为日交易采集 a_share_mc）")

    # ============ 央行黄金储备 ============
    gold = fetch("macro_china_foreign_exchange_gold")
    if not gold.empty and "黄金储备" in gold.columns:
        for _, r in gold.iterrows():
            add("GOLD_RESERVE", "央行黄金储备", r["统计时间"], r["黄金储备"], "万盎司",
                source="国家外汇管理局（akshare 封装）")

    # ============ 中国 GDP（季度绝对值 + 同比增长） ============
    cn_gdp = fetch("macro_china_gdp")
    if not cn_gdp.empty and "国内生产总值-绝对值" in cn_gdp.columns:
        for _, r in cn_gdp.iterrows():
            add("CN_GDP", "中国GDP(季度绝对值)", _normalize_quarter(r["季度"]),
                r["国内生产总值-绝对值"], "亿元", r.get("国内生产总值-同比增长"), source=NBS)

    # ============ 固定资产投资额累计增长（国家统计局） ============
    fai = fetch(NBS_FAI_IFACE)
    if not fai.empty:
        for _, r in fai.iterrows():
            add("FAI_CUM_YOY", NBS_FAI_NAME, r["月份"], r["数值"], "%", source=NBS)

    # ============ 景气与库存（国家统计局）：产成品存货 / 规上工业增加值 / 综合PMI /
    #              制造业PMI 新订单与产成品库存 / 工业产能利用率累计值 ============
    prosperity_specs = {
        NBS_FINISHED_INV_IFACE: {("FINISHED_INV_YOY", "产成品存货同比", "%")},
        NBS_IND_VA_IFACE: {("IA_YOY", "规上工业增加值同比增长", "%"),
                           ("IA_CUM_YOY", "规上工业增加值累计增长", "%")},
        NBS_PMI_COMP_IFACE: {("PMI_COMPOSITE", "综合PMI产出指数", "指数")},
        NBS_PMI_MFG_IFACE: {("PMI_NEW_ORDERS", "制造业新订单指数", "指数"),
                            ("PMI_INVENTORY", "制造业产成品库存指数", "指数")},
        NBS_CAPACITY_IFACE: {("CAPACITY_UTIL_CUM", "工业产能利用率累计值", "%")},
    }
    logger.info("  ├ 统计局：产成品存货 / 规上工业增加值 / 综合PMI / 制造业PMI分项 / 产能利用率")
    for iface, _kind, _path, _period, _quarterly, _rows in NBS_PROSPERITY_SPECS:
        d = fetch(iface)
        if d.empty:
            continue
        meta = {code: (name, unit) for code, name, unit in prosperity_specs[iface]}
        for _, r in d.iterrows():
            code = str(r.get("系列", ""))
            if code not in meta:
                continue
            name, unit = meta[code]
            add(code, name, r["月份"], r["数值"], unit, source=NBS)

    logger.info("  ├ 美国宏观：东财 RPT_ECONOMICVALUE_USA")
    # ============ 美国 GDP / CPI / 核心CPI / 核心PPI / 非农 / 失业率 / 利率 ============
    # 东财返回值本身即为同比(%) / 环比 / 千人 / 利率(%)等口径，直接落库，不再做二次换算。
    for fn_name, (_iid, code, name, unit, _gran) in US_EM_SERIES.items():
        d = fetch(fn_name)
        if d.empty or not {"日期", "数值"}.issubset(d.columns):
            continue
        for _, r in d.iterrows():
            add(code, name, r["日期"], r["数值"], unit, source=US_EM_SOURCE)

    # ============ 长周期历史补全：存贷款余额 / 社零1-2月 ============
    # 仅当对应接口在采集范围内时补全；重建结果用同 biz_key 覆盖，与近期真实余额拼接。
    logger.info("  ├ 长周期历史补全：贷款余额 / 居民存款 / 社零1-2月")
    try:
        from market_data.collectors.macro_long_history import LONG_DEPOSIT_IFACE, LONG_LOAN_IFACE, RETAIL_IFACE, build_long_loan_balance, build_long_hh_deposit, build_retail_jan_feb
        def fetch_helper(fn_name: str) -> pd.DataFrame:
            """补全用的内部接口不受 only 限制（它们是补全逻辑的一部分，非独立重跑标的）。"""
            return _fetch(ak, fn_name, monitor=monitor, retries=retries,
                          retry_interval=retry_interval, only=None, params=call_params)

        def _clip_to_range(d: pd.DataFrame) -> pd.DataFrame:
            """长周期补全也遵守本次采集窗口；无窗口参数时保留全量。"""
            if d.empty or not (start_date or end_date):
                return d
            mask = pd.Series(True, index=d.index)
            if start_date:
                mask &= d["日期"] >= start_date
            if end_date:
                mask &= d["日期"] <= end_date
            return d[mask]

        extra: list[pd.DataFrame] = []
        if only is None or "macro_rmb_loan" in only or LONG_LOAN_IFACE in only:
            d = _clip_to_range(build_long_loan_balance(fetch_helper, fetch_time))
            if not d.empty:
                extra.append(d)
        if only is None or "macro_rmb_deposit" in only or LONG_DEPOSIT_IFACE in only:
            d = _clip_to_range(build_long_hh_deposit(fetch_helper, fetch_time))
            if not d.empty:
                extra.append(d)
        if only is None or RETAIL_IFACE in only:
            d = _clip_to_range(build_retail_jan_feb(fetch_helper, fetch_time))
            if not d.empty:
                extra.append(d)
        if extra:
            base = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)
            merged = pd.concat([base] + extra, ignore_index=True)
            # 长周期重建行覆盖同代码+日期的短周期行（以补全来源为准）
            merged = merged.drop_duplicates(subset=["指标代码", "日期"], keep="last")
            rows = merged[OUTPUT_COLUMNS].to_dict("records")
            logger.info("  └ 长周期补全完成：合并后 %d 行", len(rows))
    except Exception as exc:  # noqa: BLE001 - 长周期补全属增强逻辑，失败保留原始采集结果
        logger.warning("  └ 长周期历史补全失败，保留原始采集结果：%s", exc)

    df = pd.DataFrame(rows, columns=OUTPUT_COLUMNS)

    # ============ 社零环比口径校正：用统计局官方「季调后环比」覆盖未季调名义环比 ============
    # akshare 的「环比增长」是当月/上月-1（±10%季节性波动），与官方季调口径（±1%）完全不同。
    applied = 0
    # 社零季调环比只服务 RETAIL_SALES：精确采集其它指标（如公募基金）时不额外请求统计局。
    has_retail = not df.empty and "RETAIL_SALES" in set(df["指标代码"].astype(str))
    if has_retail and (sa_mom_map is None or sa_mom_map):
        try:
            if sa_mom_map is None:
                from market_data.collectors.macro_sa_mom import fetch_sa_mom
                sa_mom_map, sa_mom_url = fetch_sa_mom()
                logger.info("  ├ 社零季调环比：已获取统计局最新一期（%d 个月，%s）",
                            len(sa_mom_map), sa_mom_url or "官网")
            if sa_mom_map:
                from market_data.collectors.macro_sa_mom import apply_sa_mom
                df, applied = apply_sa_mom(df, sa_mom_map)
                logger.info("  └ 社零环比口径已校正：覆盖 %d 个月为官方季调值", applied)
        except Exception as exc:  # noqa: BLE001 - 抓取失败不能让整个宏观采集失败
            logger.warning("  └ 社零季调环比获取失败，保留接口原环比（未季调口径）：%s", exc)

    if not df.empty:
        df = df.sort_values(["指标代码", "日期"], ascending=[True, False]).reset_index(drop=True)
    logger.info("  └ [宏观采集] 合并完成：%d 行，%d 个指标（本次调用 %d 个接口，社零季调覆盖 %d 月）",
                len(df), df["指标代码"].nunique() if not df.empty else 0, fetch_count, applied)
    return df
