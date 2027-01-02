"""数据看板数据装配（纯函数，不依赖 Web 框架）。

宏观 10 张图（最终顺序）：
  1 GDP（万亿元）+ GDP同比
  2 进口额、出口额 + 进出口同比（双轴）
  3 固定资产投资额：固定资产投资额累计增长（%，单轴自适应 + 0 警戒线）
  4 生产及消费：社零/CPI/PPI同比 + CPI-PPI剪刀差（柱）
  5 社融及人民币贷款：社融存量同比 + 人民币贷款当月新增同比（余额同比）+ 人民币贷款当月新增（双轴，左轴自适应）
  6 货币增速：M1/M2同比（左轴自适应）+ M1-M2剪刀差（次轴柱，按正负红/绿）
  7 人民币存款：当月新增（柱）+ 同比（右轴自适应）
  8 居民存款：同比多增（柱）+ 居民存款余额（右轴自适应）
  9 黄金当月新增/吨（柱按正负红/绿）
  10 A股总市值/M2：M2、A股总市值（万亿）+ A股总市值/M2（%）+ 上证指数（三轴）
  11 巴菲特指标：A股总市值/GDP_TTM(%) + 80% 分界线 + 100% 警戒线 + 分档色带（自适应非0起点+留白）
  12 中美实际利率：中国/美国实际利率(%) + 0 分界线（自适应非0起点+留白）

ETF 图：按标签（汇金/黄金/宽基）汇总当日较上一交易日的流通份额变化与申赎净流入，
并含黄金累计图、科创50 宽基排名与合计图（详见 build_etf_charts 文档）。

所有函数均返回前端可直接消费的 dict/list；数值为 float，日期为 YYYY-MM 或 YYYY-MM-DD。
"""
from __future__ import annotations

from typing import Any

import calendar
import math
from bisect import bisect_left, bisect_right
from datetime import date, timedelta

import pandas as pd

from .derived import _shift_month, daily_mc_monthly
from ..premium_series import (
    DEFAULT_SERIES_CODE,
    INDEX_ROE_BY_CODE,
    INDEX_ROE_SERIES,
    PERCENTILE_WINDOWS,
    RISK_PREMIUM_BY_CODE,
    RISK_PREMIUM_SERIES,
    compute_premium_percentile_rows,
    shift_months,
)

ETF_DASHBOARD_TAGS = ["汇金", "黄金", "宽基"]

# 按天明细 / 四窗口资金流卡片支持的维度：前端 dim 参数 → ETF 标签名。
# 三个维度共用同一套字段与聚合口径（份额变化、净流入=份额变化×净值），仅标的集合不同。
ETF_DAILY_DIM_TAGS = {"huijin": "汇金", "gold": "黄金", "broad": "宽基"}

# 宽基六大子维度短码：与 BROAD_INDEX_SPECS 的 slug 一致，供 dim=broad-<slug> 按需取数。
ETF_BROAD_SUBDIMS = ("hs300", "kc50", "cyb", "sz50", "a500", "a1000")

# 宽基「指数类型」条件筛选可选标签（与 ETF 标签一致；顺序与前端下拉一致）。
# 仅 dim=broad 的 ETF 计算（数据处理页）生效，空串/None 表示全部宽基。
ETF_BROAD_INDEX_TYPES = ("上证50", "沪深300", "中证500", "中证1000", "科创50", "创业板")

# 宽基维度：六大宽基标签 → (图表ID短码, 对应指数代码)。
# 每类生成一组同构图：Top5 ETF 份额/申赎净流入排名 + 合计流通份额/申赎净流入
# （上格固定叠加该宽基指数自身日线；库中暂无该指数数据时退化为普通双轴图）。
# 注：000852 官方名称为「中证1000」，ETF 标签已与其统一为「中证1000」。
# 宽基图排列顺序：沪深300 → 科创50 → 创业板 → 上证50 → 中证500 → 中证1000
BROAD_INDEX_SPECS = [
    ("沪深300", "hs300", "000300"),
    ("科创50", "kc50", "000688"),
    ("创业板", "cyb", "399006"),
    ("上证50", "sz50", "000016"),
    ("中证500", "a500", "000905"),  # slug 沿用 a500，保持 etf_a500_* 图表 ID 不变
    ("中证1000", "a1000", "000852"),
]
# 宽基「指数类型」标签 → 文件名安全短码（HTTP 头不能直接放中文文件名）
ETF_BROAD_INDEX_SLUGS = {tag: slug for tag, slug, _code in BROAD_INDEX_SPECS}

# 估值页 42 张图：权益溢价 7 张（HS300/万得全A × 风险溢价率/股息溢价率；中证红利 ×
# 风险溢价率/股息率/股息溢价率）+ 指数 PE 12 张 + 指数 PB 12 张 + 指数 ROE 11 张
# （万得全A 不采 ROE）。PE/PB 来自 trade_risk_premium_raw（risk_premium 存倍数），
# ROE 来自 trade_index_roe_raw（roe_ttm）。
# 每图显示指标曲线、历史均值、10/20/50/80/90 分位参考线与对应指数收盘（右轴黄线）；
# 均值与分位按所选时间区间内全部有效交易日样本计算（线性插值），切换区间即重算。
# unit：指标单位（权益溢价为 %，指数 PE/PB 为 倍，ROE 为 %）；
# dim：估值看板 Tab 分组（wind_a / hs300 / csi_dividend / sh / tech / mid / overseas）。
VALUATION_STAT_CHARTS: tuple[tuple[str, str, str], ...] = (
    # (图表 id, 序列代码, 指标量名)
    ("val_hs300_fed", "hs300_fed", "风险溢价率"),
    ("val_hs300_dividend", "hs300_dividend", "股息溢价率"),
    ("val_wind_fed", "wind_a_fed", "风险溢价率"),
    ("val_wind_dividend", "wind_a_dividend", "股息溢价率"),
    ("val_csi_dividend_fed", "csi_dividend_fed", "风险溢价率"),
    ("val_csi_dividend_yield", "csi_dividend_yield", "股息率"),
    ("val_csi_dividend", "csi_dividend", "股息溢价率"),
    # ---- 指数 PE（12 张：v3.2 的 10 张 + 2027-01 补 pe_sh 上证指数 / pe_wind_a 万得全A）----
    ("val_pe_kc50", "pe_kc50", "PE"),
    ("val_pe_cyb", "pe_cyb", "PE"),
    ("val_pe_kczz", "pe_kczz", "PE"),
    ("val_pe_csi500", "pe_csi500", "PE"),
    ("val_pe_csi1000", "pe_csi1000", "PE"),
    ("val_pe_csi2000", "pe_csi2000", "PE"),
    ("val_pe_ndx", "pe_ndx", "PE"),
    ("val_pe_spx", "pe_spx", "PE"),
    ("val_pe_hs300", "pe_hs300", "PE"),
    ("val_pe_zzhl", "pe_zzhl", "PE"),
    ("val_pe_sh", "pe_sh", "PE"),
    ("val_pe_wind_a", "pe_wind_a", "PE"),
    # ---- 指数 PB（12 张，与 PE 同一指数清单）----
    ("val_pb_kc50", "pb_kc50", "PB"),
    ("val_pb_cyb", "pb_cyb", "PB"),
    ("val_pb_kczz", "pb_kczz", "PB"),
    ("val_pb_csi500", "pb_csi500", "PB"),
    ("val_pb_csi1000", "pb_csi1000", "PB"),
    ("val_pb_csi2000", "pb_csi2000", "PB"),
    ("val_pb_ndx", "pb_ndx", "PB"),
    ("val_pb_spx", "pb_spx", "PB"),
    ("val_pb_hs300", "pb_hs300", "PB"),
    ("val_pb_zzhl", "pb_zzhl", "PB"),
    ("val_pb_sh", "pb_sh", "PB"),
    ("val_pb_wind_a", "pb_wind_a", "PB"),
    # ---- 指数 ROE_TTM（11 张，万得全A 不采 ROE）----
    ("val_roe_sh", "roe_sh", "ROE"),
    ("val_roe_hs300", "roe_hs300", "ROE"),
    ("val_roe_kc50", "roe_kc50", "ROE"),
    ("val_roe_cyb", "roe_cyb", "ROE"),
    ("val_roe_zzhl", "roe_zzhl", "ROE"),
    ("val_roe_zz500", "roe_zz500", "ROE"),
    ("val_roe_kczz", "roe_kczz", "ROE"),
    ("val_roe_zz1000", "roe_zz1000", "ROE"),
    ("val_roe_zz2000", "roe_zz2000", "ROE"),
    ("val_roe_ndx", "roe_ndx", "ROE"),
    ("val_roe_spx", "roe_spx", "ROE"),
)


# 估值导航顶部指数 Tab（与前端 VAL_DIMS 一致）：
# overview（估值总览）置顶为默认 Tab，其余 dim 按指数分组返回图表
VALUATION_DIM_KEYS: tuple[str, ...] = (
    "overview", "wind_a", "sh", "hs300", "csi_dividend", "tech", "mid", "overseas")
# 估值总览：12 指数清单（与 PE/PB 图表同一批指数；顺序与页面表格一致）
VALUATION_OVERVIEW_INDEXES: tuple[tuple[str, str, str, str], ...] = (
    ("万得全A", "全市场", "pe_wind_a", "pb_wind_a"),
    ("上证指数", "宽基", "pe_sh", "pb_sh"),
    ("沪深300", "宽基", "pe_hs300", "pb_hs300"),
    ("中证红利", "红利", "pe_zzhl", "pb_zzhl"),
    ("科创50", "科技", "pe_kc50", "pb_kc50"),
    ("科创综指", "科技", "pe_kczz", "pb_kczz"),
    ("创业板指", "科技", "pe_cyb", "pb_cyb"),
    ("中证500", "中小盘", "pe_csi500", "pb_csi500"),
    ("中证1000", "中小盘", "pe_csi1000", "pb_csi1000"),
    ("中证2000", "中小盘", "pe_csi2000", "pb_csi2000"),
    ("纳斯达克100", "海外", "pe_ndx", "pb_ndx"),
    ("标普500", "海外", "pe_spx", "pb_spx"),
)
# 额外并入估值总览表格的风险溢价/股息类指标：
# 中证红利 3 项（风险溢价率 / 股息率 / 股息溢价率）、沪深300 2 项（风险溢价率 / 股息溢价率，不含股息率）
VALUATION_OVERVIEW_EXTRAS: dict[str, tuple[dict[str, Any], ...]] = {
    "沪深300": (
        {"label": "风险溢价率", "code": "hs300_fed", "highlight": True},
        {"label": "股息溢价率", "code": "hs300_dividend"},
    ),
    "中证红利": (
        {"label": "风险溢价率", "code": "csi_dividend_fed"},
        {"label": "股息率", "code": "csi_dividend_yield"},
        {"label": "股息溢价率", "code": "csi_dividend", "highlight": True},
    ),
}
# 区别显示：上证指数 PE / 科创50 PE / 创业板指 PE
VALUATION_OVERVIEW_FOCUS: frozenset[tuple[str, str]] = frozenset({
    ("上证指数", "PE"), ("科创50", "PE"), ("创业板指", "PE"),
})
# 近 N 年窗口列：pct/n 字段及「窗口样本不足」判定阈值（与表格 * 标注一致）
OVERVIEW_WINDOW_THRESHOLDS: dict[str, int] = {"3y": 700, "5y": 1180, "10y": 2400}
_VALUATION_DIM_BY_INDEX: dict[str, str] = {
    "上证指数": "sh",
    "沪深300": "hs300",
    "万得全A": "wind_a",
    "中证红利": "csi_dividend",
}


def _valuation_series_meta(series_code: str) -> dict[str, str]:
    """估值图序列元数据：溢价/指数 PE/PB 取 RISK_PREMIUM_SERIES，ROE 取 INDEX_ROE_SERIES。

    权益溢价序列无 dim 字段时按指数名归入 Tab；ROE 序列不在溢价表，内码以 ``roe_`` 前缀区分。
    """
    if series_code.startswith("roe_"):
        roe = INDEX_ROE_BY_CODE.get(series_code[4:], {})
        if roe:
            return {"index_name": roe["name"], "unit": "%", "dim": roe["dim"]}
    meta = RISK_PREMIUM_BY_CODE.get(series_code, {})
    if not meta.get("dim") and meta.get("index_name"):
        dim = _VALUATION_DIM_BY_INDEX.get(str(meta["index_name"]), "")
        if dim:
            meta = {**meta, "dim": dim}
    return meta


def _valuation_specs() -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for idx, (chart_id, series_code, metric_label) in enumerate(VALUATION_STAT_CHARTS, start=1):
        meta = _valuation_series_meta(series_code)
        index_name = meta.get("index_name", "沪深300")
        unit = meta.get("unit", "%")
        dim = meta.get("dim", "") or _VALUATION_DIM_BY_INDEX.get(index_name, "")
        note = (f"{metric_label}按所选时间区间内有效交易日样本计算历史均值与 20/50/80 分位参考线；"
                f"右轴叠加{index_name}收盘点位（黄线），可与{metric_label}走势对照")
        specs.append({
            "id": chart_id,
            "title": f"图{idx}：{index_name}{metric_label}",
            "note": note,
            "layout": "valuation_stats",
            "metric_label": metric_label,
            "metric_unit": unit,
            "index_name": index_name,
            "dim": dim,
            "y_axes": [
                {"name": f"{metric_label} ({unit})", "position": "left"},
                {"name": f"{index_name} (点)", "position": "right"},
            ],
        })
    return specs


VALUATION_CHART_SPECS: list[dict[str, Any]] = _valuation_specs()

# 美国宏观图：东财 RPT_ECONOMICVALUE_USA，独立于中国宏观 10 图，避免混入不同量纲数据。
US_MACRO_CHART_SPECS: list[dict[str, Any]] = [
    {
        "id": "us_gdp", "title": "图1：美国GDP季调环比",
        "note": "东方财富美国经济数据：美国:GDP:2017价:季调:环比，单位 %，季度频率（季末月展示）",
        "y_axes": [{"name": "季调环比 (%)", "position": "left"}],
    },
    {
        "id": "us_prices", "title": "图2：美国CPI、核心CPI与核心PPI同比",
        "note": "东方财富美国经济数据：CPI 非季调当月同比 / 核心CPI 季调当月同比 / 核心PPI 同比，单位 %",
        "y_axes": [{"name": "同比 (%)", "position": "left"}],
        # 美联储 2% 目标上方的 3% 参考线：前端在首条序列上画水平 markLine
        "mark_lines": [{"y": 3, "label": "3% 分界线", "color": "#e0a100",
                        "text_color": "#a87900"}],
    },
    {
        "id": "us_employment", "title": "图3：美国新增非农就业人数与失业率",
        "note": "东方财富美国经济数据：新增非农就业人数（千人，季调）与失业率（%，季调），双轴",
        "y_axes": [
            {"name": "新增非农就业人数 (千人)", "position": "left"},
            {"name": "失业率 (%)", "position": "right"},
        ],
    },
    {
        "id": "us_rates", "title": "图4：联邦基金目标利率上下限",
        "note": "东方财富美国经济数据：联邦基金利率目标上限 / 下限，单位 %；上下限构成目标区间",
        "y_axes": [{"name": "利率 (%)", "position": "left"}],
    },
]

MACRO_CHART_SPECS: list[dict[str, Any]] = [
    {
        "id": "gdp_trade", "title": "图1：GDP",
        "note": "GDP 为季度累计绝对值（万亿元，左轴柱）、GDP同比为官方季度同比（%，右轴非0起点自适应并留白）",
        "y_axes": [
            {"name": "GDP (万亿元)", "position": "left"},
            {"name": "GDP同比 (%)", "position": "right"},
        ],
        # 仅右侧 GDP 同比轴自适应并从非 0 开始，最小值下方预留留白；左轴柱保持 0 基线
        "adaptive_axis": [1],
    },
    {
        "id": "import_export", "title": "图2：进出口",
        "note": "进口额/出口额为海关月度金额（亿美元，左轴柱）；进出口同比为官方累计口径同比（%，右轴线）",
        "y_axes": [
            {"name": "金额 (亿美元)", "position": "left"},
            {"name": "进出口同比 (%)", "position": "right"},
        ],
    },
    {
        "id": "fai_investment", "title": "图3：固定资产投资额",
        "note": "国家统计局月度数据：固定资产投资额累计增长（不含农户，%）；纵轴非 0 起点自适应，最小值与横轴留白；0 轴处画 0 警戒线；1-2 月合并发布，缺 1 月",
        "y_axes": [{"name": "累计增长 (%)", "position": "left"}],
        # 单轴非 0 起点自适应，最小值下方预留 12% 区间高度
        "adaptive_axis": True,
        # 累计增长正负分界：0 轴红色虚线警戒线
        "mark_lines": [{"y": 0, "label": "0 警戒线", "color": "#e5484d",
                        "text_color": "#f87171"}],
    },
    {
        "id": "price", "title": "图4：生产及消费",
        "note": "社零/CPI/PPI 为同比（%，线）；CPI-PPI剪刀差 = CPI同比 − PPI同比（百分点，柱按正负红/绿）",
        "y_axes": [{"name": "% / 百分点", "position": "left"}],
    },
    {
        "id": "credit", "title": "图5：社融及人民币贷款",
        "note": "左轴为社融存量官方同比(%)与人民币贷款余额同比(%)，右轴为贷款余额差分(亿元)；左轴非0起点自适应，最小值与横轴留白",
        "y_axes": [
            {"name": "同比 (%)", "position": "left"},
            {"name": "当月新增 (亿元)", "position": "right"},
        ],
        # 仅左轴（社融存量同比）自适应并从非 0 开始，右轴贷款增量柱保持 0 起点
        "adaptive_axis": [0],
    },
    {
        "id": "money_gap", "title": "图6：货币增速",
        "note": "M1/M2 为同比增速（%，左轴线）；剪刀差 = M1同比 − M2同比（百分点，右轴柱按正负红/绿）；左轴非0起点自适应并留白；"
                "M1 口径 2025-01 切换（break_flag：跨断点同比不可直接横比）",
        "break_flag": {"series": "M1", "date": "2025-01", "label": "M1 口径切换（2025-01 起）"},
        "y_axes": [
            {"name": "同比 (%)", "position": "left"},
            {"name": "剪刀差 (百分点)", "position": "right"},
        ],
        # 仅主坐标轴（M1/M2 同比）自适应并从非 0 开始，次轴剪刀差柱按 0 基线
        "adaptive_axis": [0],
    },
    {
        "id": "loan_new_chart", "title": "图7：人民币存款",
        "note": "柱=人民币存款余额当月差分(亿元)，正值为当月新增、负值为当月回落；线=人民币存款当月新增同比(余额同比%，右轴非0起点自适应并留白)",
        "y_axes": [
            {"name": "当月新增 (亿元)", "position": "left"},
            {"name": "同比 (%)", "position": "right"},
        ],
        # 仅右侧同比轴自适应并从非 0 开始，左轴当月新增柱按 0 基线
        "adaptive_axis": [1],
    },
    {
        "id": "hh_deposit", "title": "图8：居民存款",
        "note": "柱=本月居民存款新增 − 去年同月新增（亿元，左轴）；线=居民储蓄存款余额÷10000（万亿元，右轴非0起点自适应并留白）",
        "y_axes": [
            {"name": "同比多增 (亿元)", "position": "left"},
            {"name": "居民存款余额 (万亿元)", "position": "right"},
        ],
        # 仅右侧余额轴自适应并从非 0 开始，左轴同比多增柱按 0 基线
        "adaptive_axis": [1],
    },
    {
        "id": "gold", "title": "图9：黄金当月新增/吨",
        "note": "央行黄金储备(万盎司)月度差分换算为吨",
        "y_axes": [{"name": "吨", "position": "left"}],
    },
    {
        "id": "m2_market", "title": "图10：A股总市值/M2",
        "note": "左轴万亿元；右轴一为市值/M2(%)；右轴二为上证指数月末收盘(点)",
        "y_axes": [
            {"name": "万亿元", "position": "left"},
            {"name": "A股总市值/M2 (%)", "position": "right", "offset": 0},
            {"name": "上证指数 (点)", "position": "right", "offset": 52},
        ],
        # 各轴均非 0 起点自适应，最小值与横轴之间留白（图9）
        "adaptive_axis": True,
    },
    {
        "id": "buffett", "title": "图11：巴菲特指标",
        "note": "按交易日逐日计算：当日 A股总市值（trade_a_share_mc_raw）÷ 最近一期 GDP_TTM ×100%"
                "（GDP 取截至当月最近可得 TTM，非插值；日频自 2021-12 起，与所选日期区间联动）；"
                "80% 分界线下方为合理区间（绿带，<80%），80%~100% 为偏高区间（橙带），"
                "100% 警戒线上方提示高估（红带，>100%）；"
                "Y 轴自适应非 0 起点、最小值与横轴留白，且自动覆盖 80% / 100% 参考线；"
                "来源 derived_indicator（D 组辅助宏观，仅展示解释、不参与四票）",
        "y_axes": [{"name": "A股总市值/GDP_TTM (%)", "position": "left"}],
        "mark_lines": [
            {"y": 80, "label": "80% 分界线", "color": "#ea8c28",
             "text_color": "#c2620a"},
            {"y": 100, "label": "100% 警戒线", "color": "#e5484d",
             "text_color": "#c5282d"},
        ],
        "mark_areas": [
            {"axis": 0, "y0": None, "y1": 80, "label": "合理区间（<80%）",
             "color": "rgba(22,163,74,0.10)", "text_color": "#15803d",
             "position": "insideBottomLeft"},
            {"axis": 0, "y0": 80, "y1": 100, "label": "偏高区间（80%~100%）",
             "color": "rgba(234,140,40,0.09)", "text_color": "#c2620a",
             "position": "insideBottomLeft"},
            {"axis": 0, "y0": 100, "y1": None, "label": "高估区间（>100%）",
             "color": "rgba(229,72,77,0.09)", "text_color": "#c5282d",
             "position": "insideTopLeft"},
        ],
        # 非 0 起点自适应，最小值与横轴之间留白
        "adaptive_axis": True,
    },
    {
        "id": "trade_real_rate", "title": "图12：中美实际利率",
        "note": "按交易日逐日计算：中国实际利率 = 当日中债10年收益率 − 最近一期 CPI同比；"
                "美国实际利率 = 当日美债10年收益率 − 最近一期 US_CPI同比（CPI 按月取最近一期，非插值）；"
                "日频序列，与上方中国宏观共用所选时间区间；0 分界线为实际利率正负参考线（区间跨 0 时展示）；"
                "Y 轴自适应非 0 起点、最小值与横轴留白；"
                "来源 derived_indicator（D 组辅助宏观，仅展示解释、不参与四票）",
        "y_axes": [{"name": "实际利率 (%)", "position": "left"}],
        "mark_lines": [{"y": 0, "label": "0 分界线", "color": "#e5484d",
                        "text_color": "#f87171"}],
        # 非 0 起点自适应，最小值与横轴之间留白；全负区间自动抬上限至 0 保证 0 线可见
        "adaptive_axis": True,
    },
    {
        "id": "finished_inventory", "title": "图13：产成品存货同比",
        "note": "国家统计局月度「工业企业主要经济指标」→ 产成品存货增减(%)（即同比）；"
                "Y 轴自适应非 0 起点并留白；数值可为负（去库存）",
        "y_axes": [{"name": "产成品存货同比 (%)", "position": "left"}],
        "adaptive_axis": True,
    },
    {
        "id": "industrial_value", "title": "图14：规上工业增加值",
        "note": "国家统计局月度「规上工业增加值增长速度」：同比增长与累计增长（%，均为实质增速）；"
                "两线共用左轴，Y 轴自适应非 0 起点并留白；1 月不单独发布，缺月不补值",
        "y_axes": [{"name": "规上工业增加值增速 (%)", "position": "left"}],
        "adaptive_axis": True,
    },
    {
        "id": "pmi", "title": "图15：PMI",
        "note": "综合PMI产出指数、制造业PMI、非制造业PMI（非制造业取「非制造业商务活动指数」），单位：指数；"
                "50 荣枯线为红色虚线（>50 扩张 / <50 收缩）；综合PMI产出指数自 2017-01 起，更早该线留空；"
                "三条线共用左轴，Y 轴自适应非 0 起点并留白",
        "y_axes": [{"name": "PMI 指数", "position": "left"}],
        "mark_lines": [{"y": 50, "label": "50 荣枯线", "color": "#e5484d",
                        "text_color": "#f87171"}],
        "adaptive_axis": True,
    },
    {
        "id": "pmi_scissors", "title": "图16：PMI剪刀差",
        "note": "左轴（指数）：制造业新订单指数、制造业产成品库存指数，50 荣枯线（紫）；"
                "右轴（百分点）：PMI剪刀差 = 制造业新订单指数 − 制造业产成品库存指数（派生 PMI_SCISSORS），"
                "柱按正负着色（红=正 / 绿=负），0 分界线；左轴自适应非 0 起点并留白，右轴柱按 0 基线；"
                "正值为订单扩张快于库存累积（需求偏强），负值为订单走弱或库存被动累积",
        "y_axes": [
            {"name": "PMI 分项指数", "position": "left"},
            {"name": "剪刀差 (百分点)", "position": "right"},
        ],
        "mark_lines": [
            {"y": 50, "label": "50 荣枯线", "color": "#8056d8",
             "text_color": "#6d43c4", "axis": 0},
            {"y": 0, "label": "0 分界线", "color": "#e5484d",
             "text_color": "#f87171", "axis": 1},
        ],
        "adaptive_axis": [0],
    },
    {
        "id": "capacity_utilization", "title": "图17：工业产能利用率累计值",
        "note": "国家统计局季度数据「工业 > 工业产能利用率 > 按三大门类分工业产能利用率」→ "
                "工业产能利用率_累计值（%），按季末月（03 / 06 / 09 / 12）落库与展示，带圆点标记；"
                "Y 轴自适应非 0 起点并留白；官方新站该表自 2021Q1 起（2021 前不补录）",
        "y_axes": [{"name": "产能利用率 (%)", "position": "left"}],
        "adaptive_axis": True,
    },
]

# 公募基金行业维度（顶部「基金行业」Tab）：从中国宏观迁出，独立成 2 图。
# 数据来自 AMAC 月度统计（findFundIndData 汇总 + findAssetStatics 分类），2018 年起。
FUND_CHART_SPECS: list[dict[str, Any]] = [
    {
        "id": "amac_fund_scale", "title": "图1：公募基金行业规模（AMAC）",
        "note": "中国证券投资基金业协会月度统计：全部公募基金净值与份额共用左轴(万亿) / 基金数量走右轴(千只)；数据自 2018 年起，缺月留空不插值",
        "y_axes": [
            {"name": "净值/份额 (万亿)", "position": "left"},
            {"name": "数量 (千只)", "position": "right"},
        ],
        # 各轴均非 0 起点自适应，最小值与横轴之间留白（图1）
        "adaptive_axis": True,
    },
    {
        "id": "amac_fund_class", "title": "图2：公募基金分类净值规模/份额（AMAC）",
        "note": "按基金类型拆分：实线=净值(万亿元, 左轴)、虚线=份额(万亿份, 右轴)；股票 / 混合 / 债券 / 货币 / QDII / FOF / 其他，顶部可多选筛选，默认股票+债券；缺月留空不插值",
        "y_axes": [
            {"name": "净值 (万亿元)", "position": "left"},
            {"name": "份额 (万亿份)", "position": "right"},
        ],
        # 各轴均非 0 起点自适应，最小值与横轴之间留白（图2）
        "adaptive_axis": True,
    },
]


def _clean_number(value) -> float | None:
    try:
        if value is None or (isinstance(value, float) and math.isnan(value)):
            return None
        out = float(value)
    except (TypeError, ValueError):
        return None
    return None if math.isnan(out) or math.isinf(out) else round(out, 4)


def _net_inflow_sum(group) -> float | None:
    """汇总真实净流入（份额变化×净值）；无该列时回退到规模变化以兼容旧数据。"""
    if "净流入(亿元)" in group.columns:
        series = group["净流入(亿元)"].dropna()
        return _clean_number(series.sum()) if not series.empty else None
    if "规模变化(亿元)" in group.columns:
        return _clean_number(group["规模变化(亿元)"].sum())
    return None


def _net_col(df: pd.DataFrame) -> str | None:
    """净流入口径列：优先真实净流入，缺失时回退规模变化（兼容旧数据）。"""
    if "净流入(亿元)" in df.columns:
        return "净流入(亿元)"
    if "规模变化(亿元)" in df.columns:
        return "规模变化(亿元)"
    return None


def _net_sum_by(df: pd.DataFrame, key_col: str) -> pd.Series | None:
    """按 key_col 一次性汇总净流入，返回 Series（全空组为 NaN）。

    等价于对每个分组调用 _net_inflow_sum，但把 N 次 pandas 子集/求和压缩成一次
    groupby。build_etf_charts 原先按「交易日 × 标签」逐个分组求和，单次看板
    要执行两千多次 _net_inflow_sum，是大范围看板 5~8 秒的主因。
    """
    col = _net_col(df)
    if col is None or key_col not in df.columns:
        return None
    return df.groupby(key_col)[col].sum(min_count=1)


def _pairs(df: pd.DataFrame, date_col: str, value_col: str,
           code: str | None = None, code_col: str | None = None,
           transform=None) -> list[list]:
    """从 DataFrame 抽取 [[日期, 数值], ...]，按日期升序，跳过空值。"""
    if df is None or df.empty or date_col not in df.columns or value_col not in df.columns:
        return []
    sub = df
    if code is not None and code_col and code_col in df.columns:
        sub = sub[sub[code_col] == code]
    if sub.empty:
        return []
    out: dict[str, float] = {}
    for day, value in zip(sub[date_col], sub[value_col]):
        # 宏观为 YYYY-MM（7 位），日频为 YYYY-MM-DD（10 位），统一保留原精度
        key = str(day)[:10]
        num = _clean_number(value)
        if num is None:
            continue
        out[key] = transform(num) if transform else num
    return [[k, out[k]] for k in sorted(out)]


def _derived_pairs(df: pd.DataFrame, code: str) -> list[list]:
    return _pairs(df, "date", "value", code=code, code_col="code")


def _macro_value(df: pd.DataFrame, code: str, transform=None) -> list[list]:
    return _pairs(df, "日期", "数值", code=code, code_col="指标代码", transform=transform)


def _macro_delta(df: pd.DataFrame, code: str) -> list[list]:
    """原始余额月度差分：正数=当月新增，负数=当月回落。图7人民币存款当月新增使用。"""
    pairs = _macro_value(df, code)
    out: list[list] = []
    prev_date = prev_value = None
    for day, value in pairs:
        if prev_date is not None and prev_value is not None:
            out.append([day, _clean_number(value - prev_value)])
        prev_date, prev_value = day, value
    return out


def _macro_yoy(df: pd.DataFrame, code: str) -> list[list]:
    return _pairs(df, "日期", "同比(%)", code=code, code_col="指标代码")


def _macro_yoy_from_value(df: pd.DataFrame, code: str) -> list[list]:
    """从原始余额序列按「去年同月」计算同比(%)。

    用于数据源同比字段缺失或被长周期重建覆盖的指标（如 RMB_LOAN 的余额同比）；
    口径与图7「人民币存款当月新增同比」一致：余额同比%，与社融存量同比共左轴。
    """
    by_month = {d[:7]: v for d, v in _macro_value(df, code)}
    out: list[list] = []
    for month in sorted(by_month):
        year, mon = int(month[:4]), int(month[5:7])
        prev = f"{year - 1:04d}-{mon:02d}"
        if prev in by_month and by_month[prev]:
            out.append([month, _clean_number((by_month[month] / by_month[prev] - 1) * 100)])
    return out


def _index_monthly(df: pd.DataFrame, code: str = "000001") -> list[list]:
    """指数日频 -> 月末收盘；取每月最后一个交易日的收盘价。"""
    pairs = _pairs(df, "交易日期", "收盘价", code=code, code_col="指数代码")
    if not pairs:
        return []
    monthly = {d[:7]: v for d, v in pairs}
    return [[m, monthly[m]] for m in sorted(monthly)]


def _index_daily_window(index_df, low: str, high: str, code: str = "000001",
                       cache: dict | None = None) -> list[list]:
    """指数日频收盘 [[YYYY-MM-DD, 点位], ...]，按 ETF 图展示窗口截取。

    low/high 来自 _etf_window：精确模式为 YYYY-MM-DD，月份模式 low 为 YYYY-MM、high 为空。
    code 为指数代码（000001/000016/000300/000510/000852/000688/399006 等）或
    990001 COMEX黄金（外盘期货 GC，价格在 index_observation 中与指数同表存储），
    无该标的时返回空列表。
    """
    if index_df is None or getattr(index_df, "empty", True):
        return []
    key = str(code).strip().zfill(6)
    pairs_cache = cache.get("pairs") if isinstance(cache, dict) else None
    if pairs_cache is None and isinstance(cache, dict):
        pairs_cache = cache.setdefault("pairs", {})
    pairs = pairs_cache.get(key) if pairs_cache is not None else None
    if pairs is None:
        pairs = _pairs(index_df, "交易日期", "收盘价", code=key, code_col="指数代码")
        if pairs_cache is not None:
            pairs_cache[key] = pairs
    if not pairs:
        return []
    out = []
    for d, v in pairs:
        if low and len(low) == 10:
            if d < low:
                continue
        elif low and d[:7] < low:
            continue
        if high and d > high:
            continue
        out.append([d, v])
    return out


def _date_window(df, months: int, start: str | None, end: str | None,
                 date_col: str = "交易日期"):
    """按精确日期区间(start/end)或近 N 个月截取时间序列数据（ETF/交易共用）。

    - start/end 为 YYYY-MM-DD，任一给出则按精确区间过滤，优先于 months。
    - 否则按近 months 个自然月滚动截取：以数据最大交易日为终点，往前回推
      months 个自然月（含端点，如 2026-12-21 的近 1 年从 2025-12-21 起；0=全部）。
    - date_col 指定日期列名：ETF 为「交易日期」，交易宽表为 trade_date。

    返回 (过滤后df, 范围描述, low, high)：low/high 为起始边界，精确模式为
    YYYY-MM-DD、月份模式 low 为滚动起始日 YYYY-MM-DD、high 为空。
    供细分图每日明细与叠加指数沿用同口径。
    """
    start = str(start).strip()[:10] if start else ""
    end = str(end).strip()[:10] if end else ""
    default_scope = "全部" if not months else "近 %d 个月" % months
    if df is None or getattr(df, "empty", True):
        return df, default_scope, start, end
    if date_col not in df.columns:
        return df, default_scope, start, end
    if start or end:
        dates = df[date_col].astype(str).str[:10]
        mask = pd.Series(True, index=df.index)
        if start:
            mask &= dates >= start
        if end:
            mask &= dates <= end
        return df[mask], f"{start or '最早'} ~ {end or '最新'}", start, end
    cutoff = ""
    if months:
        valid = sorted(d for d in df[date_col].astype(str).str[:10] if d >= "2000-01-01")
        if valid:
            cutoff = shift_months(valid[-1], -int(months))
    if cutoff:
        df = df[df[date_col].astype(str).str[:10] >= cutoff]
    return df, default_scope, cutoff, ""


def _etf_window(df, months: int, start: str | None, end: str | None):
    """ETF 日期窗口：复用通用 _date_window，日期列为「交易日期」。"""
    return _date_window(df, months, start, end, "交易日期")


def _cutoff_date(series_list: list[list[list]], months: int | None) -> str:
    """根据所有序列的最大月份，回推 months 个月得到起始月；months<=0 表示全部。"""
    if not months or months <= 0:
        return ""
    last = ""
    for series in series_list:
        if series:
            last = max(last, series[-1][0][:7])
    if not last:
        return ""
    return _shift_month(last, -(int(months) - 1))


def _slice(series: list[list], cutoff: str) -> list[list]:
    if not cutoff:
        return series
    return [[d, v] for d, v in series if d[:7] >= cutoff]


def _slice_range(series: list[list], start: str | None, end: str | None) -> list[list]:
    """按 YYYY-MM / YYYY-MM-DD 起止月份截取月度序列（含边界）。"""
    low = str(start)[:7] if start else ""
    high = str(end)[:7] if end else ""
    return [[d, v] for d, v in series
            if (not low or str(d)[:7] >= low) and (not high or str(d)[:7] <= high)]


def _chart(spec: dict, series: list[dict]) -> dict:
    return {
        "id": spec["id"],
        "title": spec["title"],
        "note": spec["note"],
        "y_axes": spec["y_axes"],
        "series": [s for s in series if s["data"]],
        **({"mark_lines": spec["mark_lines"]} if spec.get("mark_lines") else {}),
        **({"mark_areas": spec["mark_areas"]} if spec.get("mark_areas") else {}),
        **({"layout": spec["layout"]} if spec.get("layout") else {}),
        # wide：单图也占满整行，与同组上下分图的视觉宽度对齐（见前端 dashCardHtml）
        **({"wide": True} if spec.get("wide") else {}),
        # tall / zoom：日频长窗口单图抬高图区并给横轴缩放条
        **({"tall": True} if spec.get("tall") else {}),
        **({"zoom": True} if spec.get("zoom") else {}),
        # adaptive_axis：纵轴 scale 自适应且最小值下方留白（True 全部轴；[i,...] 仅指定轴）
        **({"adaptive_axis": spec["adaptive_axis"]} if spec.get("adaptive_axis") else {}),
        **({"break_flag": spec["break_flag"]} if spec.get("break_flag") else {}),
    }


def build_macro_charts(derived_df: pd.DataFrame, macro_df: pd.DataFrame,
                       index_df: pd.DataFrame, months: int | None = 60,
                       start: str | None = None, end: str | None = None,
                       daily_mc_df: pd.DataFrame | None = None) -> list[dict]:
    """装配宏观 17 张图（图11 巴菲特指标、图12 中美实际利率、图13–图17 景气与库存；公募基金已迁至「基金行业」维度）；months 控制展示最近 N 个月（None/0 为全部）。

    start/end 为 YYYY-MM-DD（或 YYYY-MM）绝对日期区间，与 ETF/交易看板口径一致；
    任一给出即优先于 months，避免"近3年/自定义"仍被默认近一年数据限制。
    """
    specs = {s["id"]: s for s in MACRO_CHART_SPECS}
    # A股总市值已改为日交易采集：日频月末值优先，历史月份回退 macro_observation 月度观测
    mc_bal_map: dict[str, float] = {
        str(d): float(v) for d, v in _macro_value(
            macro_df, "A_SHARE_MC", lambda v: v / 10000)}
    for d, v in daily_mc_monthly(daily_mc_df).items():
        mc_bal_map[str(d)] = float(v) / 10000
    mc_bal: list[list] = [[d, mc_bal_map[d]] for d in sorted(mc_bal_map)]
    raw = {
        "gdp": _macro_value(macro_df, "CN_GDP", lambda v: v / 10000),
        "gdp_yoy": _macro_yoy(macro_df, "CN_GDP"),
        "fai": _macro_value(macro_df, "FAI_CUM_YOY"),
        "trade_yoy": _derived_pairs(derived_df, "TRADE_YOY"),
        "import": _macro_value(macro_df, "IMPORT"),
        "export": _macro_value(macro_df, "EXPORT"),
        "retail": _derived_pairs(derived_df, "RETAIL_SALES_YOY"),
        "cpi": _derived_pairs(derived_df, "CPI_YOY"),
        "ppi": _derived_pairs(derived_df, "PPI_YOY"),
        "cpi_ppi": _derived_pairs(derived_df, "CPI_PPI_GAP"),
        "sfr": _derived_pairs(derived_df, "SFR_STOCK_YOY"),
        "loan_new": _derived_pairs(derived_df, "RMB_LOAN_NEW"),
        "loan_yoy": _macro_yoy_from_value(macro_df, "RMB_LOAN"),
        "m1": _derived_pairs(derived_df, "M1_YOY"),
        "m2": _derived_pairs(derived_df, "M2_YOY"),
        "m1_m2": _derived_pairs(derived_df, "M1_M2_GAP"),
        "m2_bal": _macro_value(macro_df, "M2", lambda v: v / 10000),
        "mc_bal": mc_bal,
        "mc_m2": _derived_pairs(derived_df, "A_SHARE_MC_M2"),
        "sh_index": _index_monthly(index_df, "000001"),
        "hh_new_yoy": _derived_pairs(derived_df, "HH_DEPOSIT_NEW_YOY"),
        "hh_bal": _macro_value(macro_df, "HH_DEPOSIT", lambda v: v / 10000),
        "gold_new": _derived_pairs(derived_df, "GOLD_NEW_TON"),
        "deposit_new": _macro_delta(macro_df, "RMB_DEPOSIT"),
        "deposit_yoy": _macro_yoy(macro_df, "RMB_DEPOSIT"),
        "buffett": _derived_pairs(derived_df, "BUFFETT_RATIO"),
        "real_rate": _derived_pairs(derived_df, "REAL_RATE"),
        "real_rate_us": _derived_pairs(derived_df, "REAL_RATE_US"),
        "finished_inv": _macro_value(macro_df, "FINISHED_INV_YOY"),
        "ia_yoy": _macro_value(macro_df, "IA_YOY"),
        "ia_cum": _macro_value(macro_df, "IA_CUM_YOY"),
        "pmi_comp": _macro_value(macro_df, "PMI_COMPOSITE"),
        "pmi_mfg": _macro_value(macro_df, "PMI_MFG"),
        "pmi_non": _macro_value(macro_df, "PMI_NONMFG"),
        "pmi_new_orders": _macro_value(macro_df, "PMI_NEW_ORDERS"),
        "pmi_inventory": _macro_value(macro_df, "PMI_INVENTORY"),
        "pmi_scissors": _derived_pairs(derived_df, "PMI_SCISSORS"),
        "capacity_util": _macro_value(macro_df, "CAPACITY_UTIL_CUM"),
    }
    # A股总市值已改为日交易采集：日频月末值优先，历史月份回退 macro_observation 月度观测
    use_range = bool(start or end)
    cutoff = "" if use_range else _cutoff_date(list(raw.values()), months)

    def s(name, key, axis=0, chart_type="line", sign_color=False, color=None,
          markers=False):
        data = _slice_range(raw[key], start, end) if use_range else _slice(raw[key], cutoff)
        return {
            "name": name, "data": data,
            "y_axis_index": axis, "type": chart_type,
            **({"color_by_sign": True} if sign_color else {}),
            **({"color": color} if color else {}),
            **({"markers": True} if markers else {}),
        }

    grouped = {
        "gdp_trade": [s("GDP", "gdp", 0, "bar"), s("GDP同比", "gdp_yoy", 1)],
        "fai_investment": [s("固定资产投资额累计增长", "fai", 0)],
        "price": [s("社零同比", "retail"), s("CPI同比", "cpi"), s("PPI同比", "ppi"),
                  s("CPI-PPI剪刀差", "cpi_ppi", 0, "bar", sign_color=True)],
        "credit": [s("社融存量同比", "sfr"), s("人民币贷款当月新增同比", "loan_yoy"),
                   s("人民币贷款当月新增", "loan_new", 1, "bar", sign_color=True)],
        "money_gap": [s("M1同比增速", "m1"), s("M2同比增速", "m2"),
                      s("M1-M2剪刀差", "m1_m2", 1, "bar", sign_color=True)],
        "m2_market": [s("M2", "m2_bal"), s("A股总市值", "mc_bal"),
                      s("A股总市值/M2", "mc_m2", 1), s("上证指数", "sh_index", 2)],
        "hh_deposit": [s("居民存款同比多增", "hh_new_yoy", 0, "bar", sign_color=True),
                       s("居民存款余额", "hh_bal", 1)],
        "gold": [s("黄金当月新增", "gold_new", 0, "bar", sign_color=True)],
        "loan_new_chart": [s("人民币存款当月新增", "deposit_new", 0, "bar", sign_color=True),
                           s("人民币存款当月新增同比", "deposit_yoy", 1)],
        "import_export": [s("进口额", "import", 0, "bar"),
                          s("出口额", "export", 0, "bar"),
                          s("进出口同比", "trade_yoy", 1)],
        "buffett": [s("巴菲特指标", "buffett", 0)],
        "trade_real_rate": [s("中国实际利率", "real_rate", 0, color="#2563eb"),
                            s("美国实际利率", "real_rate_us", 0, color="#ea8c28")],
        "finished_inventory": [s("产成品存货同比", "finished_inv", 0, color="#2563eb")],
        "industrial_value": [
            s("规上工业增加值同比增长", "ia_yoy", 0, color="#2563eb"),
            s("规上工业增加值累计增长", "ia_cum", 0, color="#ea8c28"),
        ],
        "pmi": [
            s("综合PMI产出指数", "pmi_comp", 0, color="#8056d8"),
            s("制造业PMI", "pmi_mfg", 0, color="#2563eb"),
            s("非制造业PMI", "pmi_non", 0, color="#ea8c28"),
        ],
        "pmi_scissors": [
            s("制造业新订单指数", "pmi_new_orders", 0, color="#2563eb"),
            s("制造业产成品库存指数", "pmi_inventory", 0, color="#ea8c28"),
            s("PMI剪刀差（新订单 − 产成品库存）", "pmi_scissors", 1, "bar",
              sign_color=True),
        ],
        "capacity_utilization": [
            s("工业产能利用率累计值", "capacity_util", 0, color="#16a36a", markers=True)],
    }
    return [_chart(specs[spec_id], grouped[spec_id])
            for spec_id in [x["id"] for x in MACRO_CHART_SPECS]]


def build_fund_charts(macro_df: pd.DataFrame, months: int | None = 60,
                      start: str | None = None, end: str | None = None) -> list[dict]:
    """装配基金行业 2 图：总量规模 + 分类净值/份额双轴（AMAC 月度）。

    months 控制展示最近 N 个月（None/0 为全部）；start/end 为绝对月份区间，
    口径与宏观/ETF/交易一致。净值亿元→万亿元、份额亿份→万亿份、数量只→千只。
    图2 每类基金产出「净值」(左轴,实线) 与「份额」(右轴,虚线) 两条序列，
    并带 fund_type / value_kind 字段供前端多选筛选。
    """
    specs = {s["id"]: s for s in FUND_CHART_SPECS}
    # 总量 + 分类净值（亿元→万亿元）、分类份额（亿份→万亿份）、数量（只→千只）
    raw = {
        "amac_nav": _macro_value(macro_df, "AMAC_NAV_TOTAL", lambda v: v / 10000),
        "amac_share": _macro_value(macro_df, "AMAC_SHARE_TOTAL", lambda v: v / 10000),
        "amac_num": _macro_value(macro_df, "AMAC_NUM_TOTAL", lambda v: v / 1000),
    }
    # (基金类型中文名, 净值代码, 份额代码)
    class_defs = [
        ("股票基金", "AMAC_NAV_STOCK", "AMAC_SHARE_STOCK"),
        ("混合基金", "AMAC_NAV_MIXED", "AMAC_SHARE_MIXED"),
        ("债券基金", "AMAC_NAV_BOND", "AMAC_SHARE_BOND"),
        ("货币市场基金", "AMAC_NAV_MONEY", "AMAC_SHARE_MONEY"),
        ("QDII基金", "AMAC_NAV_QDII", "AMAC_SHARE_QDII"),
        ("FOF基金", "AMAC_NAV_FOF", "AMAC_SHARE_FOF"),
        ("其他基金", "AMAC_NAV_OTHER", "AMAC_SHARE_OTHER"),
    ]
    for _cn, nav_code, share_code in class_defs:
        raw["nav_" + nav_code] = _macro_value(macro_df, nav_code, lambda v: v / 10000)
        raw["share_" + share_code] = _macro_value(macro_df, share_code, lambda v: v / 10000)
    use_range = bool(start or end)
    cutoff = "" if use_range else _cutoff_date(list(raw.values()), months)

    def s(name, key, axis=0, **extra):
        data = _slice_range(raw[key], start, end) if use_range else _slice(raw[key], cutoff)
        return {"name": name, "data": data, "y_axis_index": axis, "type": "line", **extra}

    class_series = []
    for cn, nav_code, share_code in class_defs:
        class_series.append(s(cn, "nav_" + nav_code, 0,
                              fund_type=cn, value_kind="净值", dash=False))
        class_series.append(s(cn + "份额", "share_" + share_code, 1,
                              fund_type=cn, value_kind="份额", dash=True))
    grouped = {
        "amac_fund_scale": [s("公募基金净值", "amac_nav", 0),
                            s("公募基金份额", "amac_share", 0),
                            s("公募基金数量", "amac_num", 1)],
        "amac_fund_class": class_series,
    }
    return [_chart(specs[spec_id], grouped[spec_id])
            for spec_id in [x["id"] for x in FUND_CHART_SPECS]]


def build_us_macro_charts(macro_df: pd.DataFrame, months: int | None = 60,
                          start: str | None = None, end: str | None = None) -> list[dict]:
    """装配美国宏观 4 图；数据来自东财 RPT_ECONOMICVALUE_USA，口径与中国宏观视图分离。

    `macro_observation` 里美国指标直接存东财比率/水平值（同比、环比、失业率、非农
    新增、利率上下限），不再由指数水平二次计算同比。
    months 控制展示最近 N 个月（None/0 为全部）；start/end 为绝对日期区间，
    任一给出即优先于 months，与中国宏观/ETF/交易看板的日期口径保持一致。
    """
    raw = {
        "us_gdp": _macro_value(macro_df, "US_GDP"),
        "us_cpi": _macro_value(macro_df, "US_CPI"),
        "us_core_cpi": _macro_value(macro_df, "US_CORE_CPI"),
        "us_core_ppi": _macro_value(macro_df, "US_CORE_PPI_YOY"),
        "us_nonfarm": _macro_value(macro_df, "US_NONFARM"),
        "us_unemployment": _macro_value(macro_df, "US_UNEMPLOYMENT_RATE"),
        "us_rate_upper": _macro_value(macro_df, "US_RATE_UPPER"),
        "us_rate_lower": _macro_value(macro_df, "US_RATE_LOWER"),
    }
    use_range = bool(start or end)
    cutoff = "" if use_range else _cutoff_date(list(raw.values()), months)

    def s(name, key, axis=0, chart_type="line"):
        data = _slice_range(raw[key], start, end) if use_range else _slice(raw[key], cutoff)
        return {"name": name, "data": data, "y_axis_index": axis, "type": chart_type}

    grouped = {
        "us_gdp": [s("美国GDP季调环比", "us_gdp", 0, "bar")],
        "us_prices": [s("美国CPI同比", "us_cpi"), s("美国核心CPI同比", "us_core_cpi"),
                      s("美国核心PPI同比", "us_core_ppi")],
        "us_employment": [s("美国新增非农就业人数", "us_nonfarm", 0),
                          s("美国失业率", "us_unemployment", 1)],
        "us_rates": [s("联邦基金目标利率上限", "us_rate_upper"),
                     s("联邦基金目标利率下限", "us_rate_lower")],
    }
    specs = {spec["id"]: spec for spec in US_MACRO_CHART_SPECS}
    return [_chart(specs[spec_id], grouped[spec_id])
            for spec_id in [x["id"] for x in US_MACRO_CHART_SPECS]]


def build_etf_charts(etf_df: pd.DataFrame, tag_map: dict | None,
                     months: int = 12, start: str | None = None,
                     end: str | None = None, index_df: pd.DataFrame | None = None,
                     index_code: str = "000001", period: str = "day",
                     name_map: dict | None = None,
                     dim: str | None = None,
                     presliced: tuple | None = None,
                     index_cache: dict | None = None) -> list[dict]:
    """按标签汇总 ETF 较上一交易日的份额变化/申赎净流入；months 控制展示最近 N 个月（0 为全部）。

    与宏观图保持一致的「近一年/近6个月/近3年/近5年/全部」口径。变化值已在
    read_etf_with_changes 中基于全量历史算好，这里只按日期截取展示窗口。
    start/end 为 YYYY-MM-DD 精确日期区间，优先于 months（任一给出即生效）。
    index_df 为指数日频数据，index_code 指定汇金/宽基主图叠加的指数代码（默认上证指数 000001）；
    科创50 合计图固定叠加科创50指数 000688。有该指数数据时前端渲染为上下双图联动。
    period 为时间维度（day/week/month）：传入的 etf_df 需已按该维度聚合，日期列「交易日期」
    为周期起始日；本函数只负责标注口径，不再重复做周期换算。
    name_map 为可选的「代码 → 完整中文名」映射，用于排名图 X 轴与 rank_meta 展示，
    避免原始表里的场内简称（如 50ETF / HS300ETF）显示不全；不回写原数据。

    维度口径：
    - 汇金：主图（可叠指数）+ 各 ETF 净流入细分；不再提供每日变化累计图。
    - 黄金：主图 + 累计份额变化 / 累计申赎净流入 / 总份额整行图。
    - 宽基：主图（可叠指数）+ 每日总份额 / 累计申赎净流入整行图 + 六大宽基指数各一组
      同构图（Top5 排名 + 合计流通份额 / 申赎净流入，叠自身指数），每组两图由前端并作一排。
    dim 为可选维度过滤（huijin/gold/broad）：按维度拆分接口时在构建前跳过其它 tag，
    同时省掉 groupby 计算与传输体积；None/未知值保持全量兼容。
    presliced 为快照册按窗口预切片后的 (df, scope, low, high)，传入时不再重复
    对全量表做日期截取，避免 8 个维度 × 5 个窗口反复扫描同一张大表。
    """
    tag_map = tag_map or {}
    months = max(0, int(months or 0))
    period = str(period or "day").strip().lower()
    if period not in ("day", "week", "month"):
        period = "day"
    period_label = {"day": "交易日", "week": "周", "month": "月"}[period]
    dim_raw = str(dim or "").strip().lower()
    only_tag = ETF_DAILY_DIM_TAGS.get(dim_raw)
    # 宽基子维度 dim=broad-hs300/kc50/...：只回该子类的 stock + top5 两张图。
    # 宽基总维度 dim=broad 只回主图与累计图。这样单次响应从 14 图 / 135KB 降到 2 图。
    broad_only = None
    if dim_raw.startswith("broad-"):
        sub = dim_raw.split("-", 1)[1]
        if sub in ETF_BROAD_SUBDIMS:
            only_tag, broad_only = "宽基", sub
    if presliced is not None:
        etf_df, scope, low, high = presliced
    else:
        etf_df, scope, low, high = _etf_window(etf_df, months, start, end)
    charts: list[dict] = []

    def _index_name(code: str) -> str:
        """代码 → 指数名称；快照册构建时同一份全量指数表会被反复复用，缓存到 index_cache。"""
        names_map = index_cache.get("names") if isinstance(index_cache, dict) else None
        if names_map is None:
            names_map = {}
            if index_df is not None and not index_df.empty and "指数名称" in index_df.columns:
                codes_s = index_df["指数代码"].astype(str).str.zfill(6)
                for c, n in zip(codes_s, index_df["指数名称"].astype(str)):
                    names_map.setdefault(c, n)
            if isinstance(index_cache, dict):
                index_cache["names"] = names_map
        return names_map.get(str(code).strip().zfill(6), "")

    def _overlay_item(code: str, unit: str) -> dict | None:
        """构造单条叠加线（无数据返回 None）。

        unit 为该曲线量纲后缀：A 股指数为「点」，COMEX 黄金为「美元/盎司」，
        美元指数为「点」；都在 index_observation 同表存储，但绝不能都按「点」展示。
        """
        idx_data = _index_daily_window(index_df, low, high, code=code, cache=index_cache)
        if not idx_data:
            return None
        idx_name = _index_name(code) or "指数"
        return {"code": str(code).strip().zfill(6), "label": idx_name,
                "name": f"{idx_name} ({unit})", "unit": unit, "data": idx_data}

    def attach_overlays(chart: dict, items: list[tuple[str, str]]) -> list[str]:
        """给图表上格叠加多条日线（前端渲染为上下双图联动，多条线同图共用上格）。

        每项为 (code, unit)；全部无数据时保持原样返回 []。第一条同时写入
        index_code/index_name/index_data 兼容单叠加的旧字段，完整多条放在
        overlays（前端优先读它，旧数据/旧前端仍可退化为单条）。
        """
        ovs = [it for it in (_overlay_item(code, unit) for code, unit in items) if it]
        if not ovs:
            return []
        chart["layout"] = "etf_overlay"
        first = ovs[0]
        chart["index_code"] = first["code"]
        chart["index_name"] = first["name"]
        chart["index_data"] = first["data"]
        chart["overlays"] = [
            {"code": it["code"], "name": it["name"], "unit": it["unit"], "data": it["data"]}
            for it in ovs
        ]
        chart["note"] += "；上方叠加" + "、".join(it["label"] for it in ovs) + "日线"
        return [it["label"] for it in ovs]

    def attach_overlay(chart: dict, code: str, unit: str = "点") -> str | None:
        """给图表叠加单条日线（上格）：单叠加的薄封装，返回曲线名或 None。"""
        names = attach_overlays(chart, [(code, unit)])
        return names[0] if names else None
    for tag in ETF_DASHBOARD_TAGS:
        if only_tag and tag != only_tag:
            continue
        codes = {str(c).zfill(6) for c, tags in tag_map.items()
                 if tag in (tags or [])}
        sub = pd.DataFrame()
        required = {"基金代码", "交易日期", "份额变化(亿份)", "规模变化(亿元)"}
        if etf_df is not None and not etf_df.empty and codes and required.issubset(etf_df.columns):
            sub = etf_df[etf_df["基金代码"].isin(codes)]

        # 按交易日汇总的时间序列（汇金原图 / 黄金图共用）
        if not sub.empty:
            agg = (sub.groupby("交易日期")[["份额变化(亿份)", "规模变化(亿元)"]]
                   .sum().sort_index())
        else:
            agg = pd.DataFrame(columns=["份额变化(亿份)", "规模变化(亿元)"])
        share_data = [[str(d), _clean_number(v)] for d, v in agg["份额变化(亿份)"].items()]
        share_data = [[d, v] for d, v in share_data if v is not None]
        # 资金流统一用申赎净流入（份额变化×当日净值，剔除市值波动）。
        # 按交易日一次性向量化汇总，等价于逐日调用 _net_inflow_sum，但只做一次 groupby。
        flow_data: list[list] = []
        if "交易日期" in sub.columns:
            net_series = _net_sum_by(sub, "交易日期")
            if net_series is not None:
                for d, v in net_series.items():
                    num = _clean_number(v)
                    if num is not None:
                        flow_data.append([str(d)[:10], num])
        charts.append({
            "id": f"etf_{'huijin' if tag == '汇金' else 'gold' if tag == '黄金' else 'broad'}",
            "dim": "huijin" if tag == "汇金" else "gold" if tag == "黄金" else "broad",
            # 黄金维度的份额变化/申赎净流入图整行展示；汇金/宽基保持原布局
            "wide": tag == "黄金",
            "title": f"{tag}维度 · 流通份额变化 / 申赎净流入",
            "note": f"按标签「{tag}」汇总 {len(codes)} 只 ETF 较上一交易日的份额变化与申赎净流入；{scope}",
            "etf_count": len(codes),
            "codes": sorted(codes),
            # 左轴份额变化、右轴申赎净流入量纲不同，但同为「正流入/负流出」，
            # 两轴必须共享同一 0 点像素高度，否则一张图出现两条 0 线、正负无法目测对比。
            "zero_align": True,
            "y_axes": [
                {"name": "份额变化 (亿份)", "position": "left"},
                {"name": "申赎净流入 (亿元)", "position": "right"},
            ],
            "series": [
                {"name": f"{tag}·流通份额变化", "data": share_data,
                 "y_axis_index": 0, "type": "bar"},
                {"name": f"{tag}·申赎净流入", "data": flow_data,
                 "y_axis_index": 1, "type": "bar"},
            ],
        })

        if tag == "黄金":
            # 黄金主图叠加 COMEX 黄金（990001，外盘期货 GC，美元/盎司）+ 美元指数
            # （990002，东财全球指数 UDI，点）：金价与美元指数通常反向，同图看更直观。
            # 固定用这两个代码，不能沿用用户为汇金/宽基配置的 overlay_index（A 股指数）。
            attach_overlays(charts[-1], [("990001", "美元/盎司"), ("990002", "点")])

        if tag == "汇金":
            # 汇金原图叠加所选指数日线：与 ETF 同窗口截取；前端渲染为上下双图联动。
            attach_overlay(charts[-1], index_code)
            # 汇金细分：按每只 ETF 累加所选区间内的真实净流入（份额变化×当日净值）降序。
            # 变化基准来自全量历史（见 read_etf_with_changes），这里只按窗口截取再累加。
            # 兼容旧数据：无「净流入(亿元)」列时回退到规模变化。
            rank: dict[str, dict] = {}
            if not sub.empty:
                # 一次 groupby 算出每只 ETF 的净流入/规模变化/份额变化，替代逐代码 pandas 子集。
                net_s = _net_sum_by(sub, "基金代码")
                cap_s = sub.groupby("基金代码")["规模变化(亿元)"].sum(min_count=1)
                share_s = sub.groupby("基金代码")["份额变化(亿份)"].sum(min_count=1)
                name_s = (sub.groupby("基金代码")["基金简称"].first()
                          if "基金简称" in sub.columns else None)
                for code in net_s.index if net_s is not None else cap_s.index:
                    raw_name = str(name_s.get(code)) if name_s is not None else str(code)
                    rank[str(code).zfill(6)] = {
                        "name": _etf_display_name(str(code).zfill(6), {"基金简称": raw_name}, name_map),
                        "net": _clean_number(net_s.get(code)) if net_s is not None else None,
                        "cap": _clean_number(cap_s.get(code)),
                        "share": _clean_number(share_s.get(code)),
                    }
            ordered = sorted(rank.items(), key=lambda kv: (kv[1]["net"] is None, -(kv[1]["net"] or 0)))
            rank_data = [[v["name"], v["net"]] for _, v in ordered if v["net"] is not None]
            # 与 rank_data 顺序一致的代码/简称，供前端点击柱子定位到具体 ETF 拉每日明细
            rank_meta = [{"code": code, "name": v["name"]} for code, v in ordered
                         if v["net"] is not None]
            total_cap_change = _clean_number(sum(v["net"] for v in rank.values() if v["net"] is not None))
            total_share_change = _clean_number(sum(v["share"] for v in rank.values() if v["share"] is not None))
            charts.append({
                "id": "etf_huijin_detail",
                "dim": "huijin",
                "title": "汇金维度 · 各 ETF 净流入细分（申赎资金）",
                "note": f"净流入=份额变化×当日净值，剔除价格涨跌的市值波动（份额折算日不计）；"
                        f"按净流入降序，{scope} · 点击柱子查看每日明细",
                "layout": "etf_rank",
                "group": "huijin_detail",  # 前端紧贴在汇金原图下方，不另起一行
                "etf_count": len(codes),
                "codes": sorted(codes),
                "rank_meta": rank_meta,     # 与 series data 同序：{code,name}
                "detail_start": low,        # 与图表同口径的起始日期（精确模式 YYYY-MM-DD / 月份模式 YYYY-MM）
                "detail_end": high,         # 精确模式结束日期（YYYY-MM-DD），空=不限
                "range_label": scope,
                "total_cap_change": total_cap_change,   # 实为合计净流入（申赎资金）
                "total_share_change": total_share_change,
                "y_axes": [{"name": "净流入 (亿元)", "position": "left"}],
                "series": [
                    {"name": "净流入(申赎资金·亿元)", "data": rank_data,
                     "y_axis_index": 0, "type": "bar"},
                ],
            })

        if tag == "黄金":
            # 黄金维度整行图：累计份额变化 / 累计申赎净流入 / 总份额。
            # 前两条从区间起始日逐日累加「较上一交易日」变化，末值为区间净变化；
            # 总份额为逐交易日存量，来自 ETF 日频「份额(亿份)」合计。
            cum_share, acc = [], 0.0
            for d, v in share_data:
                acc += float(v or 0.0)
                cum_share.append([d, round(acc, 4)])
            cum_flow, acc = [], 0.0
            for d, v in flow_data:
                acc += float(v or 0.0)
                cum_flow.append([d, round(acc, 4)])
            total_share: dict[str, float] = {}
            if not sub.empty and {"交易日期", "份额(亿份)"}.issubset(sub.columns):
                # 一次 groupby 替代逐日 pd.to_numeric(...).sum()（逐日子集是主要 CPU 开销）
                share_sums = (pd.to_numeric(sub["份额(亿份)"], errors="coerce")
                              .groupby(sub["交易日期"]).sum(min_count=1))
                for d, v in share_sums.items():
                    num = _clean_number(v)
                    if num is not None:
                        total_share[str(d)[:10]] = num
            charts.append({
                "id": "etf_gold_cumulative",
                "dim": "gold",
                "wide": True,
                "title": "黄金维度 · 区间累计份额变化及资金流入",
                "note": f"累计变化从所选区间起始日逐日累加（末值为区间净变化），总份额为逐交易日存量（柱状）；{scope}",
                "etf_count": len(codes),
                "codes": sorted(codes),
                "y_axes": [
                    {"name": "累计份额变化 (亿份)", "position": "left"},
                    {"name": "累计申赎净流入 (亿元)", "position": "right"},
                    {"name": "总份额 (亿份)", "position": "right", "offset": 52},
                ],
                "series": [
                    {"name": "累计流通份额变化", "data": cum_share,
                     "y_axis_index": 0, "type": "line"},
                    {"name": "累计申赎净流入", "data": cum_flow,
                     "y_axis_index": 1, "type": "line"},
                    {"name": "总份额", "data": [[d, v] for d, v in sorted(total_share.items())],
                     "y_axis_index": 2, "type": "bar"},
                ],
            })

        if tag == "宽基":
            # 宽基主图叠加所选指数日线（与汇金同口径，默认上证指数），上下双图联动。
            attach_overlay(charts[-1], index_code)
            # 宽基汇总维度新增整行图：每日总份额（逐交易日存量）+ 累计申赎净流入。
            # 累计从所选区间起始日逐日累加 flow_data，末值为区间净流入；口径与黄金累计图一致。
            broad_total_share: dict[str, float] = {}
            if not sub.empty and {"交易日期", "份额(亿份)"}.issubset(sub.columns):
                share_sums = (pd.to_numeric(sub["份额(亿份)"], errors="coerce")
                              .groupby(sub["交易日期"]).sum(min_count=1))
                for d, v in share_sums.items():
                    num = _clean_number(v)
                    if num is not None:
                        broad_total_share[str(d)[:10]] = num
            broad_cum_flow, broad_acc = [], 0.0
            for d, v in flow_data:
                broad_acc += v
                broad_cum_flow.append([d, round(broad_acc, 4)])
            charts.append({
                "id": "etf_broad_cumulative",
                "dim": "broad",
                "wide": True,
                "title": "宽基维度 · 每日总份额/累计申赎净流入",
                "note": f"每日总份额为宽基标签全部 ETF 逐交易日存量；累计申赎净流入从所选区间起始日"
                        f"逐日累加（末值为区间净流入）；{scope}",
                "etf_count": len(codes),
                "codes": sorted(codes),
                # 左轴是存量（恒正）、右轴是累计净流入（可正可负），两轴各自自适应时
                # 0 点一个贴底一个居中/贴顶，同一张图出现两条 0 线；打标强制共用 0 点。
                "zero_align": True,
                "y_axes": [
                    {"name": "每日总份额 (亿份)", "position": "left"},
                    {"name": "累计申赎净流入 (亿元)", "position": "right"},
                ],
                "series": [
                    {"name": "每日总份额",
                     "data": [[d, v] for d, v in sorted(broad_total_share.items())],
                     "y_axis_index": 0, "type": "bar"},
                    {"name": "累计申赎净流入", "data": broad_cum_flow,
                     "y_axis_index": 1, "type": "line"},
                ],
            })
            # 六大宽基指数各生成一组同构图（与科创50口径一致）：
            #   Top5 ETF 份额变化/申赎净流入排名 + 合计流通份额/申赎净流入（叠自身指数）。
            # 同组两图使用同一 pair 键，由前端并作一排；科创50 图表 ID 保持不变。
            for idx_tag, slug, idx_code in BROAD_INDEX_SPECS:
                if broad_only and slug != broad_only:
                    continue  # 子维度只构建被选中的那一个宽基
                if not broad_only and dim_raw == "broad":
                    continue  # 宽基总维度不构建六个子类，改由 broad-<slug> 按需取
                codes_k = {str(c).zfill(6) for c, tags in tag_map.items()
                           if idx_tag in (tags or [])}
                kc_sub = pd.DataFrame()
                if (etf_df is not None and not etf_df.empty and codes_k
                        and required.issubset(etf_df.columns)):
                    kc_sub = etf_df[etf_df["基金代码"].isin(codes_k)]

                # 图：各宽基 ETF 区间净流入排名（Top5），含份额变化与申赎净流入
                kc_rank: dict[str, dict] = {}
                if not kc_sub.empty:
                    kc_net = _net_sum_by(kc_sub, "基金代码")
                    kc_share = kc_sub.groupby("基金代码")["份额变化(亿份)"].sum(min_count=1)
                    kc_name = (kc_sub.groupby("基金代码")["基金简称"].first()
                               if "基金简称" in kc_sub.columns else None)
                    for code in kc_net.index if kc_net is not None else kc_share.index:
                        raw_name = str(kc_name.get(code)) if kc_name is not None else str(code)
                        kc_rank[str(code).zfill(6)] = {
                            "name": _etf_display_name(str(code).zfill(6), {"基金简称": raw_name}, name_map),
                            "net": _clean_number(kc_net.get(code)) if kc_net is not None else None,
                            "share": _clean_number(kc_share.get(code)),
                        }
                ordered = sorted(kc_rank.items(),
                                 key=lambda kv: (kv[1]["net"] is None, -(kv[1]["net"] or 0)))
                top5 = ordered[:5]
                share_rank = [[v["name"], v["share"]] for _, v in top5 if v["share"] is not None]
                net_rank = [[v["name"], v["net"]] for _, v in top5 if v["net"] is not None]
                rank_meta = [{"code": code, "name": v["name"]} for code, v in top5]
                # 先构造柱状排名图，稍后在合计图之后 append，使其并排显示在右侧
                top5_chart = {
                    "id": f"etf_{slug}_top5",
                    "dim": "broad",
                    "pair": slug,  # 与本宽基合计图并作一排
                    "title": f"宽基 · Top5 {idx_tag} ETF 份额变化 / 申赎净流入",
                    "note": f"按「{idx_tag}」标签取数，按区间申赎净流入降序取前 5 只；"
                            f"份额变化=较上一交易日环比累加，净流入=份额变化×当日净值；{scope}",
                    "layout": "etf_rank",
                    "etf_count": len(codes_k),
                    "codes": sorted(codes_k),
                    "rank_meta": rank_meta,
                    "detail_start": low, "detail_end": high,
                    "range_label": scope,
                    "y_axes": [{"name": "份额变化 (亿份)", "position": "left"},
                               {"name": "申赎净流入 (亿元)", "position": "right"}],
                    "series": [
                        {"name": "份额变化(亿份)", "data": share_rank,
                         "y_axis_index": 0, "type": "bar"},
                        {"name": "申赎净流入(亿元)", "data": net_rank,
                         "y_axis_index": 1, "type": "bar"},
                    ],
                }

                # 图：该宽基 ETF 合计流通份额存量 / 申赎净流入（按交易日），双轴；
                # 上格叠加该宽基指数日线（固定 idx_code，不随用户选择的叠加指数变化）。
                stock_share: dict[str, float] = {}
                stock_flow: dict[str, float] = {}
                if not kc_sub.empty and {"交易日期", "份额(亿份)"}.issubset(kc_sub.columns):
                    # 原先每个交易日都做一次 to_numeric 子集求和 + _net_inflow_sum，
                    # 六大宽基 × 数千交易日会累积成看板最热的一段，这里各做一次 groupby。
                    share_sums = (pd.to_numeric(kc_sub["份额(亿份)"], errors="coerce")
                                  .groupby(kc_sub["交易日期"]).sum(min_count=1))
                    for d, v in share_sums.items():
                        num = _clean_number(v)
                        if num is not None:
                            stock_share[str(d)[:10]] = num
                    net_series = _net_sum_by(kc_sub, "交易日期")
                    if net_series is not None:
                        for d, v in net_series.items():
                            num = _clean_number(v)
                            if num is not None:
                                stock_flow[str(d)[:10]] = num
                stock_chart = {
                    "id": f"etf_{slug}_stock",
                    "dim": "broad",
                    "pair": slug,  # 与 Top5 图并作一排
                    "title": f"宽基 · {idx_tag} ETF 合计流通份额 / 申赎净流入",
                    "note": f"按「{idx_tag}」标签全部 ETF 逐交易日合计：流通份额存量(亿份) 与"
                            f"申赎净流入(亿元)；{scope}",
                    "etf_count": len(codes_k),
                    "codes": sorted(codes_k),
                    # 份额与指数同属点位/存量量纲：前端把「合计流通份额」叠到上格与指数分列左右轴，
                    # 下格只画净流入单轴。两格各自自适应，不必为「0 线重合」在份额轴下方留负半区，
                    # 否则份额曲线会被压成一条平线。
                    "share_on_index": True,
                    "y_axes": [{"name": "流通份额 (亿份)", "position": "left"},
                               {"name": "申赎净流入 (亿元)", "position": "right"}],
                    "series": [
                        {"name": "合计流通份额(亿份)",
                         "data": [[d, v] for d, v in sorted(stock_share.items())],
                         "y_axis_index": 0, "type": "line"},
                        {"name": "合计申赎净流入(亿元)",
                         "data": [[d, v] for d, v in sorted(stock_flow.items())],
                         "y_axis_index": 1, "type": "line"},
                    ],
                }
                attach_overlay(stock_chart, idx_code)
                # 并排顺序：合计图在左、Top5 柱状排名图在右
                charts.append(stock_chart)
                charts.append(top5_chart)

    # 宽基子维度：丢弃宽基总主图与总累计图，只留该子类的 stock + top5；
    # 宽基总维度：只留主图与累计图，六大子类改由 broad-<slug> 按需取，避免一次传 14 图。
    if broad_only:
        keep = {f"etf_{broad_only}_stock", f"etf_{broad_only}_top5"}
        charts = [c for c in charts if c.get("id") in keep]
    elif dim_raw == "broad":
        keep = {"etf_broad", "etf_broad_cumulative"}
        charts = [c for c in charts if c.get("id") in keep]

    # 时间维度标注：日频为默认，不额外打扰；周/月在每张图的注释里点明口径，
    # 前端按 chart.period 展示当前选择，避免误把周/月累计读成逐日值。
    for chart in charts:
        chart["period"] = period
        if period != "day":
            chart["note"] = (chart.get("note", "") +
                             f"；时间维度=按{period_label}汇总（变化值为{period_label}内各交易日环比之和）")
    return charts


def _etf_display_name(code, row, name_map) -> str:
    """明细展示名称：优先用完整中文名映射，缺失时回退到场内简称、代码。"""
    c = str(code).zfill(6)
    if name_map:
        full = str(name_map.get(c, "") or "").strip()
        if full:
            return full
    return str(row.get("基金简称") or c)


def build_etf_daily_detail(etf_df, tag_map, months: int = 12, date: str | None = None,
                           start: str | None = None, end: str | None = None,
                           view: str = "change", dim: str = "huijin",
                           page: int = 1, page_size: int = 0,
                           name_map: dict | None = None,
                           index_type: str | None = None) -> dict:
    """汇金 / 宽基维度按天明细。

    dim='huijin'（默认，兼容原口径）取「汇金」标签；dim='broad' 取「宽基」标签；
    dim='gold' 取「黄金」标签。三者共用同一套字段与口径，仅标签集合不同。
    view='change'（默认，兼容原口径）：份额变化/申赎净流入明细。
      - date 为空：按交易日倒序返回每日汇总与区间合计。
      - date 给定：该交易日各 ETF 的份额变化/申赎净流入，按净流入降序。
    view='total'（总份额口径）：每日份额存量、总规模及累计资金流。
      - date 为空：按交易日倒序返回份额/规模合计、较上日变化、累计份额变化、
        累计申赎净流入、累计规模变化、ETF 只数。累计值从窗口起始交易日逐日累加。
      - date 给定：该交易日各 ETF 的份额/规模/占比/较上日变化/申赎净流入，
        按份额降序，支持 page/page_size 服务端分页。
    口径与 build_etf_charts 一致：变化基准来自全量历史，此处仅按窗口截取。
    start/end 为 YYYY-MM-DD 精确日期区间，优先于 months（任一给出即生效）。
    name_map 为可选的「代码 → 完整中文名」映射，用于明细行展示，缺失时回退到场内简称。
    index_type 为宽基「指数类型」条件筛选（上证50/沪深300/中证500/中证1000/科创50/创业板）：
      仅 dim='broad' 生效，按 ETF 标签二次过滤后重新汇总（合计、明细、累计均基于筛选集合）；
      空串/None/非法值表示「全部」宽基。
    """
    tag_map = tag_map or {}
    months = max(0, int(months or 0))
    dim = str(dim or "").strip().lower()
    if dim not in ETF_DAILY_DIM_TAGS:
        dim = "huijin"
    tag_name = ETF_DAILY_DIM_TAGS[dim]
    index_type = str(index_type or "").strip()
    if dim != "broad" or index_type not in ETF_BROAD_INDEX_TYPES:
        index_type = ""
    codes = {str(c).zfill(6) for c, tags in tag_map.items()
             if tag_name in (tags or [])
             and (not index_type or index_type in (tags or []))}
    etf_df, scope, low, high = _etf_window(etf_df, months, start, end)

    if etf_df is None or etf_df.empty or not codes:
        if date:
            return {"date": str(date)[:10], "rows": [], "range": scope,
                    "dim": dim, "index_type": index_type}
        if view == "total":
            return {"rows": [], "total": {"shares": 0.0, "cap": None, "days": 0,
                                          "cum_share": 0.0, "cum_net": 0.0,
                                          "cum_cap": 0.0}, "range": scope, "dim": dim,
                    "index_type": index_type}
        return {"rows": [], "total": {"share": 0.0, "cap": 0.0,
                                       "net": 0.0, "days": 0}, "range": scope,
                "dim": dim, "index_type": index_type}

    sub = etf_df[etf_df["基金代码"].astype(str).str.zfill(6).isin(codes)].copy()

    # ---- 总份额口径：份额存量取 shares，变化取全量历史已算好的「份额变化(亿份)」列 ----
    # 注意：不能用窗口内 shift 求上一日——窗口首日没有前一日，会把存量误当成变化量。
    # read_etf_with_changes 返回的「份额变化(亿份)」基于全量历史计算，窗口截断不影响其正确性。
    if view == "total":
        if date:
            target = str(date)[:10]
            day = sub[sub["交易日期"].astype(str).str[:10] == target].copy()
            total_shares = _clean_number(day["份额(亿份)"].sum()) or 0.0
            total_cap = (_clean_number(day["规模(亿元)"].sum())
                         if "规模(亿元)" in day.columns else None)
            total_net = _net_inflow_sum(day)
            rows: list[dict[str, Any]] = []
            for _, r in day.iterrows():
                shares = _clean_number(r.get("份额(亿份)"))
                if shares is None:
                    continue
                rows.append({
                    "code": str(r["基金代码"]).zfill(6),
                    "name": _etf_display_name(r["基金代码"], r, name_map),
                    "shares": shares,
                    "cap": _clean_number(r.get("规模(亿元)")),
                    "pct": (shares / total_shares * 100) if total_shares else 0.0,
                    "change": _clean_number(r.get("份额变化(亿份)")),
                    "net": _clean_number(r.get("净流入(亿元)")),
                })
            rows.sort(key=lambda x: -x["shares"])
            total_rows = len(rows)
            size = max(0, int(page_size or 0))
            cur = max(1, int(page or 1))
            pages = max(1, math.ceil(total_rows / size)) if size else 1
            if size:
                cur = min(cur, pages)
                rows = rows[(cur - 1) * size: cur * size]
            return {"date": target, "rows": rows, "range": scope, "dim": dim,
                    "index_type": index_type,
                    "total_shares": total_shares, "total_cap": total_cap,
                    "total_net": total_net,
                    "page": cur, "page_size": size, "pages": pages,
                    "total": total_rows}
        # 每日汇总（窗口内）
        rows = []
        for d, grp in sub.groupby("交易日期", sort=False):
            ds = str(d)[:10]
            shares = _clean_number(grp["份额(亿份)"].sum()) or 0.0
            cap = (_clean_number(grp["规模(亿元)"].sum())
                   if "规模(亿元)" in grp.columns else None)
            rows.append({
                "date": ds,
                "shares": shares,
                "cap": cap,
                "change": _clean_number(grp["份额变化(亿份)"].sum()),
                "net": _net_inflow_sum(grp),
                "cap_change": (_clean_number(grp["规模变化(亿元)"].sum())
                               if "规模变化(亿元)" in grp.columns else None),
                "count": int(grp["基金代码"].nunique()),
            })
        # 累计从窗口起始交易日逐日累加；末值即区间净变化 / 净流入 / 规模变化
        asc = sorted(rows, key=lambda x: x["date"])
        cum_share = cum_net = cum_cap = 0.0
        for r in asc:
            cum_share += r["change"] or 0.0
            cum_net += r["net"] or 0.0
            cum_cap += r["cap_change"] or 0.0
            r["cum_share"] = round(cum_share, 4)
            r["cum_net"] = round(cum_net, 4)
            r["cum_cap"] = round(cum_cap, 4)
        rows = list(reversed(asc))
        latest = rows[0]["shares"] if rows else 0.0
        latest_cap = rows[0]["cap"] if rows else None
        return {
            "rows": rows,
            "total": {"shares": latest, "cap": latest_cap, "days": len(rows),
                      "cum_share": round(cum_share, 4),
                      "cum_net": round(cum_net, 4),
                      "cum_cap": round(cum_cap, 4)},
            "range": scope,
            "dim": dim,
            "index_type": index_type,
        }

    if date:
        target = str(date)[:10]
        day = sub[sub["交易日期"].astype(str).str[:10] == target]
        rows = []
        for _, r in day.iterrows():
            cap = _clean_number(r.get("规模变化(亿元)"))
            share = _clean_number(r.get("份额变化(亿份)"))
            net = _clean_number(r.get("净流入(亿元)"))
            if cap is None and share is None and net is None:
                continue
            rows.append({
                "code": str(r["基金代码"]).zfill(6),
                "name": _etf_display_name(r["基金代码"], r, name_map),
                "share": share or 0.0,
                "cap": cap or 0.0,
                "net": net,
                "share_rate": _clean_number(r.get("份额变化率(%)")),
                "cap_rate": _clean_number(r.get("规模变化率(%)")),
            })
        # 有净流入列时按申赎资金降序；旧数据无该列时回退到规模变化降序
        rows.sort(key=lambda x: -(x["net"] if x["net"] is not None else x["cap"]))
        return {"date": target, "rows": rows, "range": scope, "dim": dim,
                "index_type": index_type}

    rows = []
    for d, grp in sub.groupby("交易日期", sort=False):
        share = _clean_number(grp["份额变化(亿份)"].sum()) or 0.0
        cap = _clean_number(grp["规模变化(亿元)"].sum()) or 0.0
        net = _net_inflow_sum(grp)
        rows.append({
            "date": str(d)[:10],
            "share": share,
            "cap": cap,
            "net": net,
            "count": int(grp["基金代码"].nunique()),
        })
    rows.sort(key=lambda x: x["date"], reverse=True)
    return {
        "rows": rows,
        "total": {
            "share": float(sum(r["share"] for r in rows)),
            "cap": float(sum(r["cap"] for r in rows)),
            "net": float(sum(r["net"] or 0 for r in rows)),
            "days": len(rows),
        },
        "range": scope,
        "dim": dim,
        "index_type": index_type,
    }


# 资金流卡片的窗口定义：key → (月份回推, 天回推)。0/0 表示「最近一个交易日」。
# 顺序与前端 ETF_FLOW_WINDOWS 一致：由近及远。
FLOW_WINDOW_SPECS = {
    "day": (0, 0),
    "week": (0, 6),
    "month": (1, 0),
    "half_year": (6, 0),
}
FLOW_WINDOWS_DEFAULT = ("day", "week")


def _shift_ymd(ymd: str, months: int = 0, days: int = 0) -> str:
    """日期加减，自然月回推（月末 clamp），与前端 shiftYmd 口径完全一致。"""
    try:
        dt = date.fromisoformat(str(ymd)[:10])
    except ValueError:
        return str(ymd)[:10]
    if days:
        dt = dt + timedelta(days=days)
    if months:
        # 先归到 1 号再改月份，避免 1/31 回推到 3/3；再按目标月天数 clamp
        day = dt.day
        year = dt.year + (dt.month - 1 + months) // 12
        month = (dt.month - 1 + months) % 12 + 1
        last = calendar.monthrange(year, month)[1]
        dt = date(year, month, min(day, last))
    return dt.isoformat()


def _flow_daily(dates: list[str], net_series, change_series,
                low: str, high: str) -> list[dict]:
    """窗口内逐交易日净流入 / 份额变化（总览「近一周每日申赎净流入」图用）。"""
    rows: list[dict] = []
    for d in dates:
        if not (low <= d <= high):
            continue
        rows.append({
            "date": d,
            "net": _clean_number(net_series.get(d)) if net_series is not None else None,
            "change": _clean_number(change_series.get(d)) if change_series is not None else None,
        })
    return rows


def build_overview_flow_windows(etf_df, tag_map: dict | None,
                                dims: dict[str, str] | None = None,
                                windows: tuple[str, ...] | list[str] | None = None,
                                include_daily: bool = False) -> dict:
    """资金流聚合：一次读全量 ETF，按维度聚合若干窗口的份额变化与净流入。

    总览页只用「近一周」窗口（卡片合并为「近一周每日申赎净流入」图），
    ETF 看板四张卡片仍用半年/月/周/日四窗，两者口径必须一致，因此共用本函数、
    由 windows 决定窗口集合。include_daily=True 时额外返回近一周逐日明细
    （窗口内 5 个交易日，响应仍为几 KB），供总览柱状图使用。

    与前端 buildEtfFlowWindows 口径一致：自然日历回推且含端点；份额折算日
    （net 为空）跳过净流入求和但仍计交易日。
    """
    dims = dims or ETF_DAILY_DIM_TAGS
    tag_map = tag_map or {}
    keys = tuple(windows or FLOW_WINDOWS_DEFAULT)
    keys = tuple(k for k in keys if k in FLOW_WINDOW_SPECS) or FLOW_WINDOWS_DEFAULT

    def empty_dim() -> dict:
        item: dict = {"windows": [], "latest": ""}
        if include_daily:
            item["daily"] = []
        return item

    empty = {dim: empty_dim() for dim in dims}
    if etf_df is None or etf_df.empty:
        return empty

    df = etf_df.copy()
    df["基金代码"] = df["基金代码"].astype(str).str.zfill(6)
    df["交易日期"] = df["交易日期"].astype(str).str[:10]
    change_col = "份额变化(亿份)" if "份额变化(亿份)" in df.columns else None
    net_col = _net_col(df)

    out: dict[str, dict] = {}
    for dim, tag_name in dims.items():
        codes = {str(c).zfill(6) for c, tags in tag_map.items()
                 if tag_name in (tags or [])}
        sub = df[df["基金代码"].isin(codes)] if codes else df.iloc[0:0]
        if sub.empty:
            out[dim] = empty_dim()
            continue

        grouped = sub.groupby("交易日期", sort=True)
        change_series = grouped[change_col].sum(min_count=1) if change_col else None
        net_series = grouped[net_col].sum(min_count=1) if net_col else None
        if change_series is not None:
            index = change_series.index
        elif net_series is not None:
            index = net_series.index
        else:  # groupby 之后两者不可能同时为空，保险起见按空处理
            out[dim] = empty_dim()
            continue
        dates = sorted(str(d)[:10] for d in index)
        if not dates:
            out[dim] = empty_dim()
            continue
        latest = dates[-1]

        def summarize(key: str, low: str, high: str) -> dict:
            selected = [d for d in dates if low <= d <= high]
            changes = ([_clean_number(change_series.get(d)) for d in selected]
                       if change_series is not None else [])
            nets = ([_clean_number(net_series.get(d)) for d in selected]
                    if net_series is not None else [])
            valid_net = [v for v in nets if v is not None]
            return {
                "key": key,
                "from": selected[0] if selected else low,
                "to": high,
                "change": round(sum(v for v in changes if v is not None), 4),
                "net": round(sum(valid_net), 4) if valid_net else 0.0,
                "days": len(selected),
                "netDays": len(valid_net),
                "first": selected[0] if selected else "",
                "last": selected[-1] if selected else "",
            }

        cards = []
        for key in keys:
            months, days = FLOW_WINDOW_SPECS[key]
            if not months and not days:
                cards.append(summarize(key, latest, latest))
                continue
            low = _shift_ymd(latest, months=-months, days=-days)
            cards.append(summarize(key, low, latest))

        item = {"windows": cards, "latest": latest}
        if include_daily:
            week_months, week_days = FLOW_WINDOW_SPECS["week"]
            low = _shift_ymd(latest, months=-week_months, days=-week_days)
            item["daily"] = _flow_daily(dates, net_series, change_series, low, latest)
        out[dim] = item
    return out


def build_overview_margin_windows(trade_df, include_daily: bool = False) -> dict:
    """总览「每日市场成交与两融净增」：窗口汇总 + 近一周逐日成交/两融净增。

    两融口径与日交易看板图3「当日新增两融余额」一致：margin_balance（亿元）
    按相邻两个「有值披露日」相减（两融 T+1 披露、节假日整行 NaN，不能直接 diff）。
    旧 windows（day=最新披露日，week=以最新披露日为终点的 6 个自然日）保留兼容；
    include_daily=True 时额外返回以「最新交易日」为终点的近一周逐日明细：
      daily = [{date, amount, margin_chg, margin_balance}]（成交额与两融净增单位均为亿元）
      summary = {from, to, days, amount_avg, amount_ma20, margin_net,
                 margin_days, latest_margin_date}
    其中 amount_ma20 为截至最新交易日最近 20 个有效交易日成交额均值。
    """
    empty: dict = {"windows": [], "latest": ""}
    if include_daily:
        empty["daily"] = []
        empty["summary"] = {
            "from": "", "to": "", "days": 0, "amount_avg": 0.0,
            "amount_ma20": 0.0, "margin_net": 0.0, "margin_days": 0,
            "latest_margin_date": "",
        }
    if trade_df is None or trade_df.empty:
        return empty

    df = trade_df.copy()
    df["trade_date"] = df["trade_date"].astype(str).str[:10]
    df = df.sort_values("trade_date").reset_index(drop=True)
    has_amount = "total_amount" in df.columns
    amounts = (pd.to_numeric(df["total_amount"], errors="coerce")
               if has_amount else pd.Series([float("nan")] * len(df)))

    valid_dates: list[str] = []
    chg_by_date: dict[str, float] = {}
    if "margin_balance" in df.columns:
        mb = pd.to_numeric(df["margin_balance"], errors="coerce")
        valid_mask = mb.notna()
        if valid_mask.any():
            sub = df.loc[valid_mask, ["trade_date"]].copy()
            sub["balance"] = mb[valid_mask].to_numpy(dtype="float64")
            sub = sub.sort_values("trade_date").reset_index(drop=True)
            # 相邻有值披露日求差：首个披露日无前值，增量为 0。
            sub["chg"] = sub["balance"].diff().fillna(0.0)
            valid_dates = sub["trade_date"].tolist()
            chg_by_date = {d: float(c) for d, c in zip(valid_dates, sub["chg"])}

    if not valid_dates and not include_daily:
        return empty

    out: dict = {"windows": [], "latest": valid_dates[-1] if valid_dates else ""}
    if valid_dates:
        latest = valid_dates[-1]

        def summarize(key: str, low: str, high: str) -> dict:
            idx = [i for i, d in enumerate(valid_dates) if low <= d <= high]
            total = float(sum(chg_by_date[valid_dates[i]] for i in idx))
            return {
                "key": key,
                "from": valid_dates[idx[0]] if idx else low,
                "to": high,
                "net": round(total, 4),
                "days": len(idx),
                "last": valid_dates[idx[-1]] if idx else "",
            }

        cards = []
        for key in ("day", "week"):
            months, days = FLOW_WINDOW_SPECS[key]
            if not months and not days:
                cards.append(summarize(key, latest, latest))
            else:
                cards.append(summarize(key, _shift_ymd(latest, months=-months, days=-days), latest))
        out["windows"] = cards

    if include_daily:
        trade_dates = df["trade_date"].tolist()
        latest_trade = trade_dates[-1] if trade_dates else ""
        week_months, week_days = FLOW_WINDOW_SPECS["week"]
        low = (_shift_ymd(latest_trade, months=-week_months, days=-week_days)
               if latest_trade else "")
        daily: list[dict] = []
        win_amounts: list[float] = []
        win_chgs: list[float] = []
        if latest_trade:
            for idx, row in df.iterrows():
                d = row["trade_date"]
                if not (low <= d <= latest_trade):
                    continue
                amt = _clean_number(amounts.iloc[idx]) if has_amount else None
                chg = _clean_number(chg_by_date.get(d)) if d in chg_by_date else None
                bal = (_clean_number(row.get("margin_balance"))
                       if "margin_balance" in df.columns else None)
                daily.append({"date": d, "amount": amt,
                              "margin_chg": chg, "margin_balance": bal})
                if amt is not None:
                    win_amounts.append(amt)
                if chg is not None:
                    win_chgs.append(chg)
        amt_valid = amounts.dropna()
        ma20 = float(amt_valid.tail(20).mean()) if len(amt_valid) else 0.0
        out["daily"] = daily
        out["summary"] = {
            "from": daily[0]["date"] if daily else low,
            "to": latest_trade,
            "days": len(daily),
            "amount_avg": round(sum(win_amounts) / len(win_amounts), 4) if win_amounts else 0.0,
            "amount_ma20": round(ma20, 4),
            "margin_net": round(float(sum(win_chgs)), 4),
            "margin_days": len(win_chgs),
            "latest_margin_date": valid_dates[-1] if valid_dates else "",
        }
    return out


# ---------------- 交易看板（3 图；风险溢价率已迁至「估值」维度、国债收益率已迁至「债券」维度） ----------------
# 融资买入占比区间分位统计的分段断点日期（沿用原配置 2023-08-28）
MARGIN_BREAK_DATES = ["2023-08-28"]

TRADE_CHART_SPECS: list[dict[str, Any]] = [
    {
        "id": "trade_market", "title": "图1：市场成交与集中度",
        "note": "上下两图联动滚动：上图 全A成交额(万亿元, 两位小数)/成交集中度前5%(%，右轴非 0 起点自适应且最小值下方留白)，金线为成交额20日均线(滚动基准)；下图 涨跌家数(家)",
        "layout": "trade_market_split",
        "y_axes": [
            {"name": "成交额 (万亿元)", "position": "left"},
            {"name": "集中度 (%)", "position": "right", "offset": 0},
            {"name": "涨跌家数 (家)", "position": "left"},
        ],
    },
    {
        "id": "trade_margin", "title": "图2：两融核心指标",
        "note": "上下两图联动（共享交易日轴）：上图 两融余额(亿元，左轴自适应)/参与交易投资者数(万名)；下图 平均维持担保比例(左轴, 含240%警戒线)/融资买入额占比(右轴)(%)，下图两轴按当前区间自适应、不从 0 起",
        "layout": "trade_margin_split",
        "y_axes": [
            {"name": "亿元 / 万名", "position": "left"},
            {"name": "比例 (%)", "position": "right", "offset": 0},
            {"name": "两融余额 (亿元)", "position": "right", "offset": 52},
        ],
        "mark_lines": [
            {"y": 240, "label": "240% 警戒线", "color": "#e5484d", "text_color": "#c5282d",
             "series": "平均维持担保比例"},
        ],
    },
    {
        "id": "trade_margin_flow", "title": "图3：两融资金流",
        "note": "柱 当日新增两融余额（较上一披露日的增量，左轴，红增绿减）；"
                "线 融资买入额（当日融资买入成交金额，右轴）。两者量级差约 10 倍，故分轴："
                "柱看杠杆资金净增/净减，线看买入强度；柱高长期低于线属正常，差额大致是融资偿还额。",
        "wide": True,
        # 日频一年约 300 个点，全塞进 290px 里横轴标签必然糊成一片：
        # 开缩放条（与图2 同款）并抬高图区，默认展示近 250 个交易日。
        "tall": True,
        "zoom": True,
        "y_axes": [
            {"name": "当日新增 (亿元)", "position": "left"},
            {"name": "融资买入额 (亿元)", "position": "right", "offset": 0},
        ],
    },
    {
        "id": "trade_margin_aux", "title": "图4：融资保证金比例与融资余额占流通市值比",
        "note": "独立单图双轴（左轴从 0 起，右轴按可见区间自适应、不从 0 起）：左轴 融资保证金比例(%)（政策阶梯常量，"
                "2026-11-30 起 80%、当前 80%）；右轴 融资余额占流通市值比(%)（融资余额 ÷ 沪深流通市值 ×100%）；"
                "横轴支持滚轮缩放与底部滑块滚动",
        "wide": True,
        "tall": True,
        "zoom": True,
        "y_axes": [
            {"name": "融资保证金比例 (%)", "position": "left"},
            {"name": "融资余额占流通市值比 (%)", "position": "right"},
        ],
    },
    {
        "id": "trade_turnover", "title": "图5：自由流通换手率",
        "note": "自由流通换手率（%，成交额 ÷ (沪流通市值 + 深流通市值/1e8)，自适应不从 0 起，主轴）；"
                "10 / 50 / 90 分位值由所选时间区间内全部有效换手率样本计算（线性插值），"
                "画为与主轴同轴同量纲（%）的三条水平参考线 + 10~90 分位带；"
                "当前值及其在所选区间样本中的百分位（中位秩）显示在标题栏；切换区间即重算",
        "wide": True,
        "tall": True,
        "zoom": True,
        "adaptive_axis": [0],
        "y_axes": [
            {"name": "自由流通换手率 (%)", "position": "left"},
        ],
    },
    {
        "id": "trade_financing_pct", "title": "图6：融资买入占比",
        "note": "融资买入额占比（%，自适应不从 0 起，主轴）；"
                "10 / 50 / 90 分位值由所选时间区间与 2023-08-28 保证金政策断点后的交集样本计算（线性插值、不跨断点），"
                "画为与主轴同轴同量纲（%）的三条水平参考线 + 10~90 分位带；"
                "当前值及其在断点后样本中的百分位（中位秩）显示在标题栏；切换区间即重算",
        "wide": True,
        "tall": True,
        "zoom": True,
        "adaptive_axis": [0],
        "y_axes": [
            {"name": "融资买入额占比 (%)", "position": "left"},
        ],
    },
]


# 债券看板（4 图）：中国 / 美国国债收益率曲线各一张图（各自独立 Y 轴 %），
# 中美国债利差（美 − 中）一张，美国国债 10Y−2Y 期限利差一张。
# 期限由前端多选控制显示；Y 轴刻度步长按所选期限数值自适应、不从 0 起（前端渲染）。
BOND_CHART_SPECS: list[dict[str, Any]] = [
    {
        "id": "trade_bond_cn", "title": "中国国债收益率曲线",
        "note": "中国国债 1/2/5/10/30 年，单位 %；顶部「期限」可多选，默认展示 1 年与 10 年；"
                "Y 轴刻度步长随所选期限数值自适应，范围自适应（不从 0 起）；"
                "中国 2 年期由东财中美国债收益率接口提供（中债曲线无 2 年列）",
        "layout": "trade_bond_yield",
        "y_axes": [
            {"name": "中国国债 (%)", "position": "left"},
        ],
    },
    {
        "id": "trade_bond_us", "title": "美国国债收益率曲线",
        "note": "美国国债 1/2/5/10/30 年，单位 %；顶部「期限」可多选，默认展示 1 年与 10 年；"
                "Y 轴刻度步长随所选期限数值自适应，范围自适应（不从 0 起）；"
                "美国 1 年期自 2023-01 起有值，更早区间该线自然留空",
        "layout": "trade_bond_yield",
        "y_axes": [
            {"name": "美国国债 (%)", "position": "left"},
        ],
    },
    {
        "id": "trade_bond_spread", "title": "中美国债利差（美 − 中）",
        "note": "同期限利差 = 美国国债收益率 − 中国国债收益率（%）；顶部「期限」多选与中国 / 美国图共用："
                "任一国家勾选该期限即展示对应利差（默认 1 年 / 10 年，可选 2 年），任一边缺值该日留空、不插值；"
                "Y 轴自适应（不从 0 起）；区间出现负值（倒挂）时画 0 分界虚线；"
                "最高 / 最低点随对应利差线标注",
        "layout": "trade_bond_yield",
        "y_axes": [
            {"name": "中美利差 (%)", "position": "left"},
        ],
    },
    {
        "id": "trade_bond_us_spread", "title": "图4：美国国债 10Y−2Y 利差",
        "note": "美债期限利差 = 10 年期美债收益率 − 2 年期美债收益率（%，us_10y − us_2y）；"
                "任一边缺值该日留空、不插值；固定展示，不随顶部「期限」多选隐藏；"
                "Y 轴自适应非 0 起点并留白；区间出现负值（倒挂）时画 0 分界虚线并显示倒挂浅红区域",
        "layout": "trade_bond_yield",
        "y_axes": [
            {"name": "美债10Y−2Y利差 (%)", "position": "left"},
        ],
    },
]

# 债券图可选期限：code → (序列名, 原始列, 所属图序号：0=中国图 / 1=美国图)
BOND_TERMS = [
    ("cn_1y", "中国国债1年", "cn_1y", 0),
    ("cn_2y", "中国国债2年", "cn_2y", 0),
    ("cn_5y", "中国国债5年", "cn_5y", 0),
    ("cn_10y", "中国国债10年", "cn_10y", 0),
    ("cn_30y", "中国国债30年", "cn_30y", 0),
    ("us_1y", "美国国债1年", "us_1y", 1),
    ("us_2y", "美国国债2年", "us_2y", 1),
    ("us_5y", "美国国债5年", "us_5y", 1),
    ("us_10y", "美国国债10年", "us_10y", 1),
    ("us_30y", "美国国债30年", "us_30y", 1),
]
DEFAULT_BOND_TERMS = ("cn_1y", "cn_10y", "us_1y", "us_10y")
# 利差图（第三张）：同期限利差 = 美债收益率 − 中债收益率（%）。
# (term, 序列名, 中债列, 美债列)；配色沿用同一期限固定色（1年蓝 / 2年紫红 / 5年绿 / 10年橙 / 30年紫）。
BOND_SPREAD_TERMS = (
    ("1y", "中美利差1年", "cn_1y", "us_1y"),
    ("2y", "中美利差2年", "cn_2y", "us_2y"),
    ("5y", "中美利差5年", "cn_5y", "us_5y"),
    ("10y", "中美利差10年", "cn_10y", "us_10y"),
    ("30y", "中美利差30年", "cn_30y", "us_30y"),
)
BOND_SPREAD_COLORS = {
    "1y": "#2563eb", "2y": "#c026d3", "5y": "#16a36a",
    "10y": "#ea8c28", "30y": "#8056d8",
}

# 股指期货看板（日交易顶部「股指期货」Tab）：IF/IH/IC/IM 四品种各一张上下双图。
# 上图：多单量/空单量（手）左轴 + 净仓位（手）右轴；
# 下图：期指结算价/基准指数（点）左轴 + 基差（点）右轴。持仓为前20会员合计、主力合约（东财主力连续规则）。
FUTURES_CHART_VARIETIES = (
    ("IF", "沪深300股指期货", "000300"),
    ("IH", "上证50股指期货", "000016"),
    ("IC", "中证500股指期货", "000905"),
    ("IM", "中证1000股指期货", "000852"),
)
FUTURES_CHART_SPECS: list[dict[str, Any]] = [
    {
        "id": f"futures_{code}",
        "title": f"图{i}：{code} {name}",
        "note": (f"上下双图联动（{code}，基准指数 {spot}）：上图 多单量/空单量(手)（左轴）/ 净仓位(手)（右轴），"
                 "下图 期指结算价与基准指数(点)（左轴）/ 基差(点, 基准指数−期指结算价，正=贴水)（右轴）；"
                 "持仓为前20名会员合计、主力合约（东财主力连续规则，收盘后判定次日切换）；横轴支持滚轮缩放与底部滑块滚动"),
        "layout": "trade_futures_split",
        "wide": True,
        "tall": True,
        "y_axes": [
            {"name": "多 / 空单量 (手)", "position": "left"},
            {"name": "净仓位 (手)", "position": "right"},
            {"name": "期指结算价 / 基准指数 (点)", "position": "left"},
            {"name": "基差 (点)", "position": "right"},
        ],
        "mark_lines": [
            {"y": 0, "label": "0 分界线", "color": "#e0a100", "text_color": "#a87900"},
        ],
    }
    for i, (code, name, spot) in enumerate(FUTURES_CHART_VARIETIES, start=1)
]


def _row_int(value) -> int | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return int(out) if out == out else None


def _linear_quantile(sorted_vals: list[float], q: float) -> float | None:
    """线性插值分位（与 numpy.percentile 默认 linear 一致）。"""
    if not sorted_vals:
        return None
    pos = (len(sorted_vals) - 1) * q
    base = math.floor(pos)
    rest = pos - base
    nxt = sorted_vals[min(base + 1, len(sorted_vals) - 1)]
    return round(sorted_vals[base] + rest * (nxt - sorted_vals[base]), 4)


def _empty_index_return() -> dict[str, Any]:
    """估值图指数区间统计的空值结构（无指数序列或有效点不足 2 个时返回）。"""
    return {
        "pct": None, "start": "", "end": "", "start_close": None, "end_close": None,
        "max_drawdown": {"pct": None, "peak_date": "", "peak": None,
                         "trough_date": "", "trough": None},
        "max_gain": {"pct": None, "trough_date": "", "trough": None,
                     "peak_date": "", "peak": None},
        "high": {"date": "", "value": None},
        "low": {"date": "", "value": None},
    }


def _index_range_return(idx_data: list[Any] | None) -> dict[str, Any]:
    """按所选区间内的指数收盘序列计算区间涨幅、最大回撤、最大涨幅与最高/最低点。

    - 区间涨幅 = 最后有效收盘 / 首个有效收盘 − 1；
    - 最大回撤 = 从左至右扫描，某峰值到其后谷值的最大跌幅（负数，如 -29.66）；
    - 最大涨幅 = 从左至右扫描，某谷值到其后峰值的最大涨幅（正数，如 92.83）；
    - 最高/最低点取区间内指数收盘的首次极值点。
    有效点不足 2 个或期初收盘为 0 时返回空结构，前端统一显示「—」。
    """
    out = _empty_index_return()
    valid: list[tuple[str, float]] = []
    for point in idx_data or []:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            continue
        day = str(point[0])[:10]
        val = _clean_number(point[1])
        if day and val is not None:
            valid.append((day, val))
    if len(valid) < 2:
        return out
    start, end = valid[0], valid[-1]
    if start[1] == 0:
        return out
    out["start"], out["end"] = start[0], end[0]
    out["start_close"] = round(start[1], 4)
    out["end_close"] = round(end[1], 4)
    out["pct"] = round((end[1] / start[1] - 1) * 100, 2)

    peak = start
    trough = start
    mdd_pct = 0.0
    mdd_peak, mdd_trough = start, start
    mg_pct = 0.0
    mg_trough, mg_peak = start, start
    high, low = start, start
    for day, val in valid:
        if val > peak[1]:
            peak = (day, val)
        dd = (val - peak[1]) / peak[1] * 100
        if dd < mdd_pct:
            mdd_pct, mdd_peak, mdd_trough = dd, peak, (day, val)
        if val < trough[1]:
            trough = (day, val)
        gain = (val - trough[1]) / trough[1] * 100
        if gain > mg_pct:
            mg_pct, mg_trough, mg_peak = gain, trough, (day, val)
        if val > high[1]:
            high = (day, val)
        if val < low[1]:
            low = (day, val)
    out["max_drawdown"] = {
        "pct": round(mdd_pct, 2), "peak_date": mdd_peak[0],
        "peak": round(mdd_peak[1], 4), "trough_date": mdd_trough[0],
        "trough": round(mdd_trough[1], 4),
    }
    out["max_gain"] = {
        "pct": round(mg_pct, 2), "trough_date": mg_trough[0],
        "trough": round(mg_trough[1], 4), "peak_date": mg_peak[0],
        "peak": round(mg_peak[1], 4),
    }
    out["high"] = {"date": high[0], "value": round(high[1], 4)}
    out["low"] = {"date": low[0], "value": round(low[1], 4)}
    return out


def _window_stats(values: list[float], latest_date: str,
                  latest_val: float | None) -> dict[str, Any]:
    """所选时间区间内的均值 / 10-20-50-80-90 分位 / 当前百分位（中位秩口径）。"""
    vals = sorted(v for v in values if v is not None)
    n = len(vals)
    stats: dict[str, Any] = {
        "date": latest_date, "n": n, "value": _clean_number(latest_val),
        "mean": None, "p10": None, "p20": None, "p50": None, "p80": None,
        "p90": None, "cur_pct": None,
        "index_return": _empty_index_return(),
    }
    if not n:
        return stats
    stats["mean"] = round(sum(vals) / n, 4)
    stats["p10"] = _linear_quantile(vals, 0.1)
    stats["p20"] = _linear_quantile(vals, 0.2)
    stats["p50"] = _linear_quantile(vals, 0.5)
    stats["p80"] = _linear_quantile(vals, 0.8)
    stats["p90"] = _linear_quantile(vals, 0.9)
    if latest_val is not None:
        lt = bisect_left(vals, latest_val)
        eq = bisect_right(vals, latest_val) - lt
        stats["cur_pct"] = round((lt + 0.5 * eq) / n * 100, 2)
    return stats


def _valuation_chart(spec: dict[str, Any], series: list[dict],
                     stats: dict[str, Any]) -> dict:
    chart = _chart(spec, series)
    chart["metric_label"] = spec.get("metric_label", "")
    chart["metric_unit"] = spec.get("metric_unit", "%")
    chart["index_name"] = spec.get("index_name", "")
    chart["dim"] = spec.get("dim", "")
    chart["stats"] = stats
    return chart


def valuation_stats_from_series(series: list[dict] | None) -> dict[str, Any]:
    """从估值图的指标序列（y_axis_index == 0）重算区间统计。

    快照册按全量历史构建，展示窗口/自定义区间只在 `dash_snapshot.slice_payload`
    里裁曲线点；若不同步重算，KPI（均值 / 20-50-80 分位 / 当前百分位 / 样本数）
    会一直停在全历史值。这里与 `build_valuation_charts` 共用 `_window_stats` 口径：
    样本 = 序列中有效点，最新值取最后一个有效点，分位线性插值、当前百分位中位秩。
    """
    metric = None
    index = None
    for s in series or []:
        if not isinstance(s, dict):
            continue
        if (s.get("y_axis_index") or 0) == 0 and metric is None:
            metric = s
        elif (s.get("y_axis_index") or 0) == 1 and index is None:
            index = s
    idx_data = (index.get("data") or []) if index else []
    if metric is None:
        stats = _window_stats([], "", None)
        stats["index_return"] = _index_range_return(idx_data)
        return stats
    valid: list[tuple[str, float]] = []
    for point in metric.get("data") or []:
        if not isinstance(point, (list, tuple)) or len(point) < 2:
            continue
        val = _clean_number(point[1])
        if val is None:
            continue
        valid.append((str(point[0])[:10], val))
    if not valid:
        stats = _window_stats([], "", None)
        stats["index_return"] = _index_range_return(idx_data)
        return stats
    latest_date, latest_val = valid[-1]
    stats = _window_stats([v for _, v in valid], latest_date, latest_val)
    stats["index_return"] = _index_range_return(idx_data)
    return stats


def valuation_payload_for_dim(payload: dict[str, Any], dim: str) -> dict[str, Any]:
    """只保留指定估值 Tab 的图；dim 为空表示全部图（兼容旧调用）。

    dim='all' 的图（全市场估值）在每个 Tab 都常驻展示。
    """
    key = str(dim or "").strip()
    if not key:
        return payload
    out = dict(payload)
    out["charts"] = [c for c in payload.get("charts") or []
                     if isinstance(c, dict) and c.get("dim") in (key, "all")]
    if key != "overview":
        out.pop("overview", None)
    out["dim"] = key
    return out


def build_valuation_overview(pct_df: pd.DataFrame | None) -> dict[str, Any]:
    """估值总览：各序列在 trade_risk_premium_percentile 最新一行的
    当前值 + 近3年/近5年/近10年百分位（固定滚动窗口，不随顶部日期区间变化）。

    返回 12 个指数分组，每指数先 PE / PB，再按 VALUATION_OVERVIEW_EXTRAS 追加
    风险溢价率/股息率/股息溢价率（仅中证红利、沪深300；沪深300 不含股息率），共 29 行。
    """
    latest: dict[str, dict[str, Any]] = {}
    if (pct_df is not None and not getattr(pct_df, "empty", True)
            and {"series_code", "trade_date"}.issubset(pct_df.columns)):
        df = pct_df.copy()
        df["trade_date"] = df["trade_date"].astype(str).str[:10]
        df["series_code"] = df["series_code"].astype(str)
        df = df.sort_values(["series_code", "trade_date"])
        for code, grp in df.groupby("series_code", sort=False):
            last = grp.iloc[-1]
            latest[str(code)] = last.to_dict()

    def _num(rec: dict[str, Any] | None, key: str) -> float | None:
        if not rec:
            return None
        val = _clean_number(rec.get(key))
        return round(val, 4) if val is not None else None

    def _int(rec: dict[str, Any] | None, key: str) -> int | None:
        if not rec:
            return None
        val = _clean_number(rec.get(key))
        return int(val) if val is not None else None

    def _row(metric: str, code: str, *, kind: str, index_name: str,
             unit: str, invert: bool, highlight: bool = False) -> dict[str, Any]:
        rec = latest.get(code)
        return {
            "metric": metric,
            "kind": kind,
            "code": code,
            "unit": unit,
            "value": _num(rec, "value"),
            "date": str(rec.get("trade_date") or "")[:10] if rec else "",
            "pct_3y": _num(rec, "pct_3y"),
            "pct_5y": _num(rec, "pct_5y"),
            "pct_10y": _num(rec, "pct_10y"),
            "n_3y": _int(rec, "n_3y"),
            "n_5y": _int(rec, "n_5y"),
            "n_10y": _int(rec, "n_10y"),
            "highlight": bool(highlight),
            "focus": (index_name, metric) in VALUATION_OVERVIEW_FOCUS,
            "invert": bool(invert),
        }

    indexes: list[dict[str, Any]] = []
    pe_pb_dates: list[str] = []
    premium_dates: list[str] = []
    for name, group, pe_code, pb_code in VALUATION_OVERVIEW_INDEXES:
        rows: list[dict[str, Any]] = [
            _row("PE", pe_code, kind="pe", index_name=name, unit="倍", invert=False),
            _row("PB", pb_code, kind="pb", index_name=name, unit="倍", invert=False),
        ]
        for extra in VALUATION_OVERVIEW_EXTRAS.get(name, ()):
            rows.append(_row(
                str(extra["label"]), str(extra["code"]), kind="premium",
                index_name=name, unit="%", invert=True,
                highlight=bool(extra.get("highlight")),
            ))
        for row in rows:
            if row["date"]:
                (premium_dates if row["kind"] == "premium" else pe_pb_dates).append(row["date"])
        indexes.append({"name": name, "group": group, "rows": rows})

    return {
        "indexes": indexes,
        "updated": {
            "pe_pb": max(pe_pb_dates) if pe_pb_dates else "",
            "premium": max(premium_dates) if premium_dates else "",
        },
        "windows": {"3y": "近3年", "5y": "近5年", "10y": "近10年"},
        "thresholds": dict(OVERVIEW_WINDOW_THRESHOLDS),
    }


def build_valuation_charts(rp_df: pd.DataFrame, pct_df: pd.DataFrame | None = None,
                           months: int = 12, start: str | None = None,
                           end: str | None = None,
                           roe_df: pd.DataFrame | None = None) -> dict:
    """估值页：42 静态图指标（权益溢价 7 + 指数 PE 12 + 指数 PB 12 + 指数 ROE 11）各一张图 + 摘要。

    注：RISK_PREMIUM_SERIES 已扩至 35 序列（指数 PE 12 + 指数 PB 12 + 权益溢价 11）；
    ROE 来自 trade_index_roe_raw（11 指数，万得全A 不采），按 ``roe_<code>`` 序列代码并入图表。

    rp_df 来自 trade_risk_premium_raw（长表，含权益溢价/指数 PE/指数 PB 序列），含
    trade_date / series_code / risk_premium / avg / upper1std / lower1std /
    upper2std / lower2std / ratio / close。
    pct_df 来自 trade_risk_premium_percentile（自行计算的 6 窗口百分位）；
    未传或为空时按 rp_df 现场同口径计算（纯函数兜底，供摘要使用）。
    roe_df 来自 trade_index_roe_raw（trade_date / index_code / roe_ttm），仅用于 ROE 图。

    - 42 张图依次为：原有 7 张（沪深300/万得全A 风险溢价率与股息溢价率、中证红利风险溢价率/
      股息率/股息溢价率）+ 12 张指数 PE + 12 张指数 PB + 11 张指数 ROE；
    - 每图返回指标曲线 + 对应指数收盘（右轴，前端画黄线；ROE 图按同指数收盘对齐），以及 stats
      （date / n / value / mean / p10 / p20 / p50 / p80 / p90 / cur_pct / index_return）；
      index_return 含区间涨幅、最大回撤、最大涨幅、最高/最低点位；
    - 均值与 10/20/50/80/90 分位、当前百分位均按所选时间区间内有效样本计算
      （分位线性插值；当前百分位为中位秩），切换区间即重算；
    - 原 4 张多窗口百分位图已移除。
    """
    specs = {s["id"]: s for s in VALUATION_CHART_SPECS}
    empty_charts = [
        _valuation_chart(specs[s["id"]], [], _window_stats([], "", None))
        for s in VALUATION_CHART_SPECS
    ]
    empty = {"charts": empty_charts, "summary": {}, "total_days": 0}

    if rp_df is None or rp_df.empty or "risk_premium" not in rp_df.columns:
        return empty

    raw = rp_df.copy()
    raw["trade_date"] = raw["trade_date"].astype(str).str[:10]
    if "series_code" not in raw.columns:
        raw["series_code"] = DEFAULT_SERIES_CODE
    raw["series_code"] = (raw["series_code"].fillna(DEFAULT_SERIES_CODE)
                          .astype(str).replace("", DEFAULT_SERIES_CODE))
    if "series_name" not in raw.columns:
        raw["series_name"] = ""
    raw = raw[raw["risk_premium"].notna()].copy()
    if raw.empty:
        return empty
    raw = raw.sort_values(["series_code", "trade_date"])
    raw = raw.drop_duplicates(["series_code", "trade_date"], keep="last").reset_index(drop=True)

    # 百分位派生表：供 summary.percentile / premiums 使用（旧摘要字段保留兼容）
    if pct_df is not None and not pct_df.empty and "series_code" in pct_df.columns:
        pct = pct_df.copy()
        pct["trade_date"] = pct["trade_date"].astype(str).str[:10]
        pct["series_code"] = pct["series_code"].astype(str)
    else:
        pct = pd.DataFrame(compute_premium_percentile_rows(raw.to_dict("records")))
    if "trade_date" in pct.columns and not pct.empty:
        pct = pct.sort_values(["series_code", "trade_date"])
        pct = pct.drop_duplicates(["series_code", "trade_date"], keep="last").reset_index(drop=True)

    # ---------------- 15 指标图：指标 + 指数收盘 + 区间统计 ----------------
    charts: list[dict[str, Any]] = []
    # ROE 长表（trade_index_roe_raw）→ {内码: [(trade_date, roe_ttm), ...]}
    roe_points: dict[str, dict[str, float]] = {}
    if (roe_df is not None and not getattr(roe_df, "empty", True)
            and {"trade_date", "index_code", "roe_ttm"}.issubset(roe_df.columns)):
        for rec in roe_df.to_dict("records"):
            day = str(rec.get("trade_date") or "")[:10]
            code = str(rec.get("index_code") or "")
            val = _clean_number(rec.get("roe_ttm"))
            if len(day) != 10 or not code or val is None:
                continue
            roe_points.setdefault(code, {})[day] = val
    roe_map: dict[str, list[tuple[str, float]]] = {
        c: sorted(m.items()) for c, m in roe_points.items()
    }
    # 各指数收盘（按交易日）→ 供 ROE 图右轴复用同指数 PE/PB 序列的 close
    close_by_index: dict[str, dict[str, float]] = {}
    if "close" in raw.columns:
        for rec in raw[["trade_date", "series_code", "close"]].to_dict("records"):
            close = _clean_number(rec.get("close"))
            if close is None:
                continue
            nm = RISK_PREMIUM_BY_CODE.get(str(rec.get("series_code") or ""), {}).get("index_name")
            if nm:
                close_by_index.setdefault(str(nm), {})[str(rec.get("trade_date"))[:10]] = close

    for chart_id, series_code, metric_label in VALUATION_STAT_CHARTS:
        spec = specs[chart_id]
        meta = _valuation_series_meta(series_code)
        index_name = meta.get("index_name", "沪深300")
        if series_code.startswith("roe_"):
            pairs = roe_map.get(series_code[4:]) or []
            if not pairs:
                charts.append(_valuation_chart(spec, [], _window_stats([], "", None)))
                continue
            sub = pd.DataFrame(pairs, columns=["trade_date", "risk_premium"])
            view_sub, _, _, _ = _date_window(sub, months, start, end, "trade_date")
            dates = [str(d)[:10] for d in view_sub["trade_date"]]
            rp_vals = [_clean_number(v) for v in view_sub["risk_premium"]]
            cmap = close_by_index.get(index_name, {})
            close_vals = [cmap.get(d) for d in dates]
        else:
            sub = raw[raw["series_code"] == series_code].sort_values("trade_date")
            if sub.empty:
                charts.append(_valuation_chart(spec, [], _window_stats([], "", None)))
                continue
            view_sub, _, _, _ = _date_window(sub, months, start, end, "trade_date")
            dates = [str(d)[:10] for d in view_sub["trade_date"]]
            rp_vals = [_clean_number(v) for v in view_sub["risk_premium"]]
            close_vals = ([_clean_number(v) for v in view_sub["close"]]
                          if "close" in view_sub.columns else [None] * len(view_sub))
        last_idx = next((i for i in range(len(rp_vals) - 1, -1, -1)
                         if rp_vals[i] is not None), None)
        latest_date = dates[last_idx] if last_idx is not None else (dates[-1] if dates else "")
        latest_val = rp_vals[last_idx] if last_idx is not None else None
        stats = _window_stats([v for v in rp_vals if v is not None], latest_date, latest_val)
        series = [{
            "name": metric_label,
            "data": [[d, v] for d, v in zip(dates, rp_vals) if v is not None],
            "y_axis_index": 0, "type": "line",
        }]
        idx_data = [[d, v] for d, v in zip(dates, close_vals) if v is not None]
        stats["index_return"] = _index_range_return(idx_data)
        if idx_data:
            series.append({"name": index_name, "data": idx_data, "y_axis_index": 1, "type": "line"})
        charts.append(_valuation_chart(spec, series, stats))

    # ---------------- 摘要：最新 hs300_fed（顶部旧摘要字段保留兼容） ----------------
    hs = raw[raw["series_code"] == DEFAULT_SERIES_CODE].sort_values("trade_date").reset_index(drop=True)
    if hs.empty:
        return {"charts": charts, "summary": {}, "total_days": 0}
    rp = pd.to_numeric(hs["risk_premium"], errors="coerce")
    hs = hs[rp.notna()].reset_index(drop=True)

    def col(df_src: pd.DataFrame, name: str) -> list[float | None]:
        if name not in df_src.columns:
            return [None] * len(df_src)
        return [_clean_number(v) for v in df_src[name]]

    total = len(hs)
    date_list = [str(d) for d in hs["trade_date"]]
    rp_list = [_clean_number(v) for v in pd.to_numeric(hs["risk_premium"], errors="coerce")]
    avg_list = col(hs, "avg")
    up1_list = col(hs, "upper1std")
    low1_list = col(hs, "lower1std")
    up2_list = col(hs, "upper2std")
    low2_list = col(hs, "lower2std")

    pct_hs = pct[pct["series_code"] == DEFAULT_SERIES_CODE] if not pct.empty else pct
    pct_all_latest = None
    if pct_hs is not None and not pct_hs.empty:
        last_hs_pct = pct_hs.sort_values("trade_date").iloc[-1]
        pct_all_latest = _clean_number(last_hs_pct.get("pct_all"))
    latest: dict[str, Any] = {
        "date": date_list[-1],
        "risk_premium": rp_list[-1],
        "percentile": pct_all_latest,
        "avg": avg_list[-1], "upper1std": up1_list[-1], "lower1std": low1_list[-1],
        "upper2std": up2_list[-1], "lower2std": low2_list[-1],
        "ratio": _clean_number(hs["ratio"].iloc[-1]) if "ratio" in hs.columns else None,
        "close": _clean_number(hs["close"].iloc[-1]) if "close" in hs.columns else None,
        "total_days": total,
    }

    premiums: list[dict[str, Any]] = []
    if not pct.empty:
        for meta in RISK_PREMIUM_SERIES:
            code = meta["code"]
            sub = pct[pct["series_code"] == code]
            if sub.empty:
                continue
            last = sub.sort_values("trade_date").iloc[-1]
            premiums.append({
                "series_code": code,
                "series_name": meta["short"],
                "unit": meta.get("unit", "%"),
                "date": str(last.get("trade_date"))[:10],
                "value": _clean_number(last.get("value")),
                "windows": {k: _clean_number(last.get(f"pct_{k}"))
                            for k, _, _, _ in PERCENTILE_WINDOWS},
                "samples": {k: _row_int(last.get(f"n_{k}"))
                            for k, _, _, _ in PERCENTILE_WINDOWS},
            })
    latest["premiums"] = premiums

    return {"charts": charts, "summary": latest, "total_days": total}


def range_window_stats(dates: list[str], values: list, *,
                       breaks: list[str] | None = None) -> dict[str, Any]:
    """展示层「所选时间区间」分位统计（图5 换手率 / 图6 融资买入占比）。

    - 样本 = 所选时间区间内全部有效交易日样本（不再逐日滚动）：选近3年即用近3年、
      选近5年即用近5年、自定义区间即用该区间；切换区间即重算。
    - 10 / 50 / 90 分位值：线性插值（与估值页 `_linear_quantile` / numpy.percentile 一致）；
    - 当前值 = 所选区间最后一个有效值；当前百分位 = 中位秩
      (低于数 + 0.5×等于数) ÷ 样本数 ×100（0–100），与估值页口径一致。
    - breaks 给出时（图6）：分位样本只取所选区间与断点后的交集（不跨 2023-08-28 断点）；
      若所选区间全在断点前则样本为空，分位返回 None，前端显示「—」。
    """
    valid: list[tuple[str, float]] = []
    for d, v in zip(dates, values):
        try:
            f = float(v)
        except (TypeError, ValueError):
            continue
        if f != f:  # NaN
            continue
        valid.append((str(d)[:10], f))
    if not valid:
        return _window_stats([], "", None)
    latest_date, latest_val = valid[-1]
    brk = sorted({str(b)[:10] for b in (breaks or []) if str(b)[:10]})
    if brk:
        seg = next((b for b in reversed(brk) if b <= latest_date), "")
        # 断点后分段：只取所选区间与断点后的交集；全在断点前则无有效样本
        sample = [v for d, v in valid if d >= seg] if seg else []
    else:
        sample = [v for _, v in valid]
    return _window_stats(sample, latest_date, latest_val)


BREADTH_COLORS = ("#5b9bff", "#f5b85c", "#35c98b")
BREADTH_FG_COLOR = "#22d3ee"
# 恐贪指数情绪五档（官方阈值与配色）：0–10 极度恐惧 / 10–30 恐惧 / 30–70 中立 /
# 70–90 贪婪 / 90–100 极度贪婪；数值越低越恐惧、越高越贪婪，50 为多空中立。
FEAR_GREED_MOODS: tuple[dict[str, Any], ...] = (
    {"lo": 0, "hi": 10, "label": "极度恐惧", "color": "#00b070", "band": "rgba(0,176,112,.08)"},
    {"lo": 10, "hi": 30, "label": "恐惧", "color": "#5fb87a", "band": "rgba(95,184,122,.07)"},
    {"lo": 30, "hi": 70, "label": "中立", "color": "#f4c430", "band": "rgba(244,196,48,.05)"},
    {"lo": 70, "hi": 90, "label": "贪婪", "color": "#f97316", "band": "rgba(249,115,22,.07)"},
    {"lo": 90, "hi": 100, "label": "极度贪婪", "color": "#ef4444", "band": "rgba(239,68,68,.09)"},
)


def fear_greed_mood(value) -> dict | None:
    """按官方五档阈值把恐贪指数映射为情绪档位（展示派生，不落库）。"""
    num = _clean_number(value)
    if num is None:
        return None
    for mood in FEAR_GREED_MOODS:
        if mood["lo"] <= num < mood["hi"]:
            return mood
    return FEAR_GREED_MOODS[-1] if num >= 100 else FEAR_GREED_MOODS[0]
BREADTH_INDEX_COLOR = "#ffe066"
BREADTH_THRESHOLD_COLOR = "#ff9f43"


def _breadth_pairs(df, value_col: str, *, as_int: bool = False) -> list[list]:
    """从交易原始表抽 [[日期, 数值], ...]（按日期升序、跳过空值）。"""
    if df is None or getattr(df, "empty", True):
        return []
    if "trade_date" not in getattr(df, "columns", []) or value_col not in df.columns:
        return []
    out: list[list] = []
    for day, value in zip(df["trade_date"], df[value_col]):
        num = _clean_number(value)
        if num is None:
            continue
        val = int(num) if as_int and float(num).is_integer() else num
        out.append([str(day)[:10], val])
    out.sort(key=lambda x: x[0])
    return out


def _breadth_idx_pairs(dates: list[str], close_map: dict[str, float]) -> list[list]:
    """按指标日期对齐指数收盘价，仅保留有值的日期。"""
    out: list[list] = []
    for day in dates:
        val = close_map.get(day)
        if val is None:
            continue
        out.append([day, val])
    return out


def _breadth_series(name: str, short: str, key: str, color: str,
                    data: list[list], **extra) -> dict:
    return {"name": name, "short": short, "key": key, "color": color,
            "data": data, **extra}


def _breadth_chart(cid: str, title: str, *, series: list[dict],
                   index_name: str, index_data: list[list],
                   unit: str = "家", dp: int = 0, pct_lines: bool = False,
                   bar: bool = False, mark_lines: list[dict] | None = None,
                   aux: list[dict] | None = None) -> dict:
    """装配「市场宽度与出清度」单张图（上：指数叠加 / 下：指标）。"""
    chart: dict = {
        "id": cid,
        "title": title,
        "layout": "breadth_split",
        "wide": True,
        "tall": True,
        "unit": unit,
        "dp": dp,
        "pct_lines": bool(pct_lines),
        "bar": bool(bar),
        "index_name": index_name,
        "index_unit": "点",
        "index_data": index_data,
        "series": list(series) + list(aux or []),
    }
    if mark_lines:
        chart["mark_lines"] = mark_lines
    return chart


def build_breadth_charts(high_low_df: pd.DataFrame | None = None,
                         ma_stats_df: pd.DataFrame | None = None,
                         hs300_dd_df: pd.DataFrame | None = None,
                         index_df: pd.DataFrame | None = None,
                         fear_greed_df: pd.DataFrame | None = None,
                         months: int = 12, start: str | None = None,
                         end: str | None = None) -> list[dict]:
    """日交易看板「市场宽度与出清度」5 图：

    - 图1/图2：20/60/120 日新高/新低家数（叠加 上证指数，含区间 90/50 分位线标记位）
    - 图3：5/20/60 日均线上方占比（叠加 上证指数，50% 分界虚线）
    - 图4：5/20/60 日均线上方家数（柱状，叠加 上证指数）
    - 图5：沪深300 回撤超50%占比（叠加 沪深300 收盘，20% 阈值虚线）

    图内只负责按日期窗口裁剪并提供序列；分位统计由前端按所选日期区间实时计算，
    自定义区间走 snapshot 切片后仍能基于切片数据正确重算。
    """
    hl, _, _, _ = _date_window(high_low_df, months, start, end, "trade_date")
    ma, _, _, _ = _date_window(ma_stats_df, months, start, end, "trade_date")
    dd, _, _, _ = _date_window(hs300_dd_df, months, start, end, "trade_date")
    fg, _, _, _ = _date_window(fear_greed_df, months, start, end, "trade_date")

    # 上证指数（000001）收盘价映射：指数表用中文列名（指数代码 / 交易日期 / 收盘价）
    idx_close: dict[str, float] = {}
    if (index_df is not None and not getattr(index_df, "empty", True)
            and {"指数代码", "交易日期", "收盘价"}.issubset(index_df.columns)):
        sub = index_df[index_df["指数代码"].astype(str).str.zfill(6) == "000001"]
        for day, value in zip(sub["交易日期"], sub["收盘价"]):
            num = _clean_number(value)
            if num is not None:
                idx_close[str(day)[:10]] = num

    def _align_index(series: list[dict]) -> list[list]:
        dates: list[str] = []
        seen: set[str] = set()
        for s in series:
            for day, _v in s.get("data") or []:
                if day not in seen:
                    seen.add(day)
                    dates.append(day)
        dates.sort()
        return _breadth_idx_pairs(dates, idx_close)

    # 图1 上证指数：直接从指数日线（index_observation 000001）取所选窗口内全部交易日收盘价，
    # 不再只对齐新高/恐贪日期，避免指数因其它序列缺日或滞后被截断。
    idx_daily_df = pd.DataFrame(
        {"trade_date": list(idx_close.keys()), "close": list(idx_close.values())})
    idx_win, _, _, _ = _date_window(idx_daily_df, months, start, end, "trade_date")
    idx_daily_pairs = _breadth_pairs(idx_win, "close")

    # ---- 图1：20/60/120日新高 ----
    high_series = [
        _breadth_series("20日新高", "20日", "nh20", BREADTH_COLORS[0],
                        _breadth_pairs(hl, "new_high_cnt", as_int=True)),
        _breadth_series("60日新高", "60日", "nh60", BREADTH_COLORS[1],
                        _breadth_pairs(hl, "new_high60_cnt", as_int=True)),
        _breadth_series("120日新高", "120日", "nh120", BREADTH_COLORS[2],
                        _breadth_pairs(hl, "new_high120_cnt", as_int=True)),
    ]
    high_chart = _breadth_chart(
        "breadth_high", "图1：20/60/120日新高及恐贪指数",
        series=high_series, index_name="上证指数", index_data=idx_daily_pairs,
        unit="家", dp=0, pct_lines=True,
    )
    # 图1 上图叠加恐贪指数（右轴 0–100，固定从 0 开始）：与上证指数同图；
    # 数据按交易日升序，缺值不插值；前端按日期并集与新高/指数对齐。
    high_chart["fear_greed"] = {
        "name": "恐贪指数",
        "color": BREADTH_FG_COLOR,
        "unit": "分",
        "min": 0,
        "max": 100,
        "data": _breadth_pairs(fg, "fear_greed"),
        "moods": [dict(m) for m in FEAR_GREED_MOODS],
    }

    # ---- 图2：20/60/120日新低 ----
    low_series = [
        _breadth_series("20日新低", "20日", "nl20", BREADTH_COLORS[0],
                        _breadth_pairs(hl, "new_low_cnt", as_int=True)),
        _breadth_series("60日新低", "60日", "nl60", BREADTH_COLORS[1],
                        _breadth_pairs(hl, "new_low60_cnt", as_int=True)),
        _breadth_series("120日新低", "120日", "nl120", BREADTH_COLORS[2],
                        _breadth_pairs(hl, "new_low120_cnt", as_int=True)),
    ]
    low_chart = _breadth_chart(
        "breadth_low", "图2：20/60/120日新低",
        series=low_series, index_name="上证指数", index_data=_align_index(low_series),
        unit="家", dp=0, pct_lines=True,
    )

    # ---- 图3：5/20/60日均线以上比例 ----
    pct_series = [
        _breadth_series("5日均线上方占比", "5日", "p5", BREADTH_COLORS[0],
                        _breadth_pairs(ma, "ma5_above_pct")),
        _breadth_series("20日均线上方占比", "20日", "p20", BREADTH_COLORS[1],
                        _breadth_pairs(ma, "ma20_above_pct")),
        _breadth_series("60日均线上方占比", "60日", "p60", BREADTH_COLORS[2],
                        _breadth_pairs(ma, "ma60_above_pct")),
    ]
    pct_chart = _breadth_chart(
        "breadth_ma_pct", "图3：5/20/60日均线以上比例",
        series=pct_series, index_name="上证指数", index_data=_align_index(pct_series),
        unit="%", dp=1,
        mark_lines=[{"y": 50, "label": "50% 分界线", "color": BREADTH_COLORS[1]}],
    )

    # ---- 图4：5/20/60日均线以上家数（柱状） ----
    cnt_series = [
        _breadth_series("5日均线上方家数", "5日", "c5", BREADTH_COLORS[0],
                        _breadth_pairs(ma, "ma5_above_cnt", as_int=True)),
        _breadth_series("20日均线上方家数", "20日", "c20", BREADTH_COLORS[1],
                        _breadth_pairs(ma, "ma20_above_cnt", as_int=True)),
        _breadth_series("60日均线上方家数", "60日", "c60", BREADTH_COLORS[2],
                        _breadth_pairs(ma, "ma60_above_cnt", as_int=True)),
    ]
    cnt_chart = _breadth_chart(
        "breadth_ma_cnt", "图4：5/20/60日均线以上数量",
        series=cnt_series, index_name="上证指数", index_data=_align_index(cnt_series),
        unit="家", dp=0, bar=True,
    )

    # ---- 图5：沪深300回撤超50%占比 ----
    ratio_pairs = _breadth_pairs(dd, "dd50_ratio")
    dd_dates = [p[0] for p in ratio_pairs]
    hs300_close_map: dict[str, float] = {}
    if dd is not None and not getattr(dd, "empty", True) and "hs300_close" in dd.columns:
        for day, value in zip(dd["trade_date"], dd["hs300_close"]):
            num = _clean_number(value)
            if num is not None:
                hs300_close_map[str(day)[:10]] = num
    ratio_series = [
        _breadth_series("回撤超50%占比", "占比", "ratio", "#ff5b52", ratio_pairs, area=True),
    ]
    dd_aux = [
        {"name": "回撤超50%只数", "key": "dd50_count", "aux": True, "tp": 2,
         "data": _breadth_pairs(dd, "dd50_count", as_int=True)},
        {"name": "有效样本数", "key": "valid_count", "aux": True, "tp": 2,
         "data": _breadth_pairs(dd, "valid_count", as_int=True)},
    ]
    # 若 ratio 缺行但 aux 有数据，用 aux 日期同样可兜底（正常三列同源同日期）
    dd_chart = _breadth_chart(
        "breadth_hs300_dd50", "图5：沪深300回撤超50%占比",
        series=ratio_series, index_name="沪深300",
        index_data=_breadth_idx_pairs(dd_dates, hs300_close_map),
        unit="%", dp=2, aux=dd_aux,
        mark_lines=[{"y": 20, "label": "20% 阈值线", "color": BREADTH_THRESHOLD_COLOR}],
    )

    return [high_chart, low_chart, pct_chart, cnt_chart, dd_chart]


def build_trade_charts(trade_df: pd.DataFrame, days: int | None = None,
                       months: int = 12, start: str | None = None,
                       end: str | None = None,
                       margin_break_dates: list[str] | None = None,
                       pct_range: int = 120) -> list[dict]:
    """装配交易 6 图，日期口径与 ETF 维度一致。

    - start/end（YYYY-MM-DD）任一给出即按精确区间过滤，优先于 months 与 days。
    - 否则按近 months 个月（基于最大交易日回推，0=全部）——与 ETF 完全同口径。
    - days 为旧参数「最近 N 个交易日」：仅显式传入（非 None）时按旧口径截取。
    - 图1–图6 共用同一时间区间（顶部所选日期区间：start/end 精确区间或近 months 个月），不再二次截断；
      pct_range 参数仅保留向后兼容、已不再生效。
    - 图5/图6 分位为展示层「所选区间全样本分位」：10/50/90 分位水平线 + 当前值百分位
      按所选时间区间内全部有效样本计算（融资按断点分段、不跨断点），切换区间即重算。
    """
    if trade_df is None or trade_df.empty:
        return [_chart(spec, []) for spec in TRADE_CHART_SPECS]

    df = trade_df.sort_values("trade_date").reset_index(drop=True)
    breaks = list(margin_break_dates) if margin_break_dates is not None else list(MARGIN_BREAK_DATES)
    # 全A成交额20日均线（MA20）：必须在截取展示窗口「之前」基于完整历史计算，
    # 否则窗口首日的均线只用到窗口内少量样本、明显失真。亿元口径，展示时同成交额 /1e4 转万亿元。
    # 历史早期成交额大量缺失（NaN 占位行，含假期），先丢掉空值、按「最近20个有效交易日」
    # 滚动取均值再映射回日期，避免 NaN 打断窗口导致基准线断断续续。
    if "total_amount" in df.columns:
        amt = pd.to_numeric(df["total_amount"], errors="coerce")
        valid = amt.dropna()
        ma_valid = valid.rolling(20, min_periods=20).mean()
        df["total_amount_ma20"] = amt.copy()
        df.loc[valid.index, "total_amount_ma20"] = ma_valid
    # 图3 两条派生序列，同样必须在截取窗口之前算（窗口首日要有前值才能求增量）。
    # ① 当日新增两融余额：两融数据 T+1 披露，节假日与未披露日整行为 NaN，
    #    所以增量必须按「相邻两个有值的披露日」相减，不能直接 diff（遇 NaN 会连锁失效）。
    if "margin_balance" in df.columns:
        mb = pd.to_numeric(df["margin_balance"], errors="coerce")
        mb_valid = mb.dropna()
        df["margin_balance_chg"] = mb.copy()
        df.loc[mb_valid.index, "margin_balance_chg"] = mb_valid.diff()
    # ② 融资买入额：宽表只落「融资买入额占全A成交额比」的百分比，绝对值没入库。
    #    按 pct × 全A成交额反推回亿元；pct 存 4 位小数，反推误差在 0.01 亿元量级
    #    （实测 16305.78 × 10.7367% = 1750.70 亿元，与原始 1750.707 吻合）。
    if "financing_buy_pct" in df.columns and "total_amount" in df.columns:
        fb_pct = pd.to_numeric(df["financing_buy_pct"], errors="coerce")
        total_amt = pd.to_numeric(df["total_amount"], errors="coerce")
        df["financing_buy"] = fb_pct * total_amt / 100
    if start or end:
        df, _, _, _ = _date_window(df, 0, start, end, "trade_date")
    elif days is not None:
        if days > 0 and len(df) > days:
            df = df.tail(days).reset_index(drop=True)
    else:
        df, _, _, _ = _date_window(df, months, None, None, "trade_date")

    # ---- 图5–图6 与图1–图4 共用同一时间区间（所选 start/end 精确区间或近 months 个月）----
    # 分位按「所选区间全部有效样本」一次性计算（不再逐日滚动）：
    # 10/50/90 分位值画为同轴同量纲（%）的水平参考线，当前值与当前百分位显示在标题栏。
    wdf = df.copy()
    w_dates = [str(d)[:10] for d in wdf["trade_date"]] if not wdf.empty else []
    turnover_stats = range_window_stats(
        w_dates, wdf["turnover_rate"].tolist() if "turnover_rate" in wdf.columns else [])
    financing_stats = range_window_stats(
        w_dates, wdf["financing_buy_pct"].tolist() if "financing_buy_pct" in wdf.columns else [],
        breaks=breaks)

    def _pct_extras(stats: dict) -> dict:
        """把区间分位统计转为 chart 的参考线 / 色带 / 标题栏 KPI 配置。"""
        p10, p50, p90 = stats.get("p10"), stats.get("p50"), stats.get("p90")
        lines: list[dict] = []
        for y, label, color, text_color in (
            (p90, "90 分位", "#e0484b", "#c5282d"),
            (p50, "50 分位", "#8056d8", "#6d43c4"),
            (p10, "10 分位", "#16a36a", "#0e7d4f"),
        ):
            if y is not None:
                lines.append({"y": y, "label": f"{label} {float(y):.2f}%",
                              "color": color, "text_color": text_color, "axis": 0})
        areas: list[dict] = []
        if p10 is not None and p90 is not None:
            areas.append({"axis": 0, "y0": p10, "y1": p90,
                          "color": "rgba(128,86,216,0.08)"})
        return {"mark_lines": lines, "mark_areas": areas,
                "stats": {"value": stats.get("value"), "cur_pct": stats.get("cur_pct"),
                          "p10": p10, "p50": p50, "p90": p90, "n": stats.get("n", 0)}}

    def pairs(col: str, transform=None) -> list[list]:
        # 向量化取数：原先逐行 iterrows 在 5 年窗口下要跑十几万次，是交易图的耗时主因。
        if col not in df.columns:
            return []
        values = pd.to_numeric(df[col], errors="coerce").to_numpy(dtype="float64", na_value=float("nan"))
        dates = df["trade_date"].astype(str).to_numpy()
        out = []
        for i, v in enumerate(values):
            if v != v:  # NaN
                continue
            num = float(v)  # 转回 Python float，保证 round 与原逐行实现逐位一致
            out.append([dates[i], round(transform(num), 2) if transform else num])
        return out

    def series(name: str, col: str, axis: int, chart_type: str = "line",
               transform=None, color_by_sign: bool = False,
               color: str | None = None, dash: bool = False):
        item = {"name": name, "data": pairs(col, transform),
                "y_axis_index": axis, "type": chart_type}
        # 增量类柱状图按正负着色（红增绿减），前端 renderChartNode 识别该标记
        if color_by_sign:
            item["color_by_sign"] = True
        # 指定序列色：不进调色板轮转，避免与其他语义色（如「跌」的绿）撞车
        if color:
            item["color"] = color
        # 虚线序列（分位参考线）：前端 lineStyle type=dashed
        if dash:
            item["dash"] = True
        return item

    def wpairs(col: str, transform=None) -> list[list]:
        if col not in wdf.columns:
            return []
        values = pd.to_numeric(wdf[col], errors="coerce").to_numpy(dtype="float64", na_value=float("nan"))
        dates = wdf["trade_date"].astype(str).to_numpy()
        out = []
        for i, v in enumerate(values):
            if v != v:
                continue
            num = float(v)
            out.append([dates[i], round(transform(num), 2) if transform else num])
        return out

    def wseries(name: str, col: str, axis: int, chart_type: str = "line",
                transform=None, color_by_sign: bool = False,
                color: str | None = None, dash: bool = False):
        item = {"name": name, "data": wpairs(col, transform),
                "y_axis_index": axis, "type": chart_type}
        if color_by_sign:
            item["color_by_sign"] = True
        if color:
            item["color"] = color
        if dash:
            item["dash"] = True
        return item

    grouped = {
        "trade_market": [
            # total_amount 存量为亿元；看板按万亿元展示并固定两位小数。
            series("全A成交额", "total_amount", 0, "bar", lambda v: v / 1e4),
            # MA20 基准线：与成交额同轴（万亿元），基于完整历史滚动、随展示窗口截取。
            series("成交额20日均线", "total_amount_ma20", 0, "line", lambda v: v / 1e4),
            series("成交集中度(前5%)", "concentration5", 1),
            series("上涨家数", "up_count", 2),
            series("下跌家数", "down_count", 2),
        ],
        "trade_margin": [
            # y_axis_index: 0=上图左轴(两融余额亿元), 2=上图右轴(参与交易投资者数万名),
            #              1=下图左轴(维持担保比例%), 3=下图右轴(融资买入额占比%)
            # 融资保证金比例、融资余额占流通市值比已拆至独立图4（trade_margin_aux）
            series("平均维持担保比例", "margin_ratio", 1),
            series("融资买入额占比", "financing_buy_pct", 3),
            series("两融余额", "margin_balance", 0),
            series("参与交易投资者数", "active_investors", 2, transform=lambda v: v / 1e4),
        ],
        "trade_margin_aux": [
            # 图4 独立双轴：左轴 融资保证金比例（政策阶梯常量，约 80~100%），
            # 右轴 融资余额占流通市值比（个位数 %）；前端左轴从 0 起（min=0、scale=false），
            # 右轴自适应非 0 起点（scale=true）。
            series("融资保证金比例", "margin_financing_ratio", 0),
            series("融资余额占流通市值比", "financing_to_float_mv", 1),
        ],
        "trade_margin_flow": [
            # 双轴：柱（当日净增，±数百亿）走左轴，线（融资买入额，数千亿）走右轴，
            # 否则同轴下柱子被压缩到只剩几个像素。折线固定蓝色，避免撞上「跌」的绿色。
            series("当日新增两融余额", "margin_balance_chg", 0, "bar", color_by_sign=True),
            series("融资买入额", "financing_buy", 1, "line", color="#2563eb"),
        ],
        "trade_turnover": [
            # 图5 单轴：自由流通换手率(%)，10/50/90 分位水平线由 mark_lines 驱动（同轴同量纲）
            wseries("自由流通换手率", "turnover_rate", 0, color="#2563eb"),
        ],
        "trade_financing_pct": [
            # 图6 单轴：融资买入额占比(%)，断点后 10/50/90 分位水平线由 mark_lines 驱动
            wseries("融资买入额占比", "financing_buy_pct", 0, color="#ea8c28"),
        ],
    }
    extras = {
        "trade_turnover": _pct_extras(turnover_stats),
        "trade_financing_pct": _pct_extras(financing_stats),
    }
    charts: list[dict] = []
    for spec in TRADE_CHART_SPECS:
        ch = _chart(spec, grouped[spec["id"]])
        if spec["id"] in extras:
            ch.update(extras[spec["id"]])
        charts.append(ch)
    return charts


def build_bond_charts(trade_df: pd.DataFrame, months: int = 12,
                      start: str | None = None, end: str | None = None) -> list[dict]:
    """装配债券看板：中国/美国国债收益率 + 中美国债利差（美 − 中）+ 美债 10Y−2Y 利差，共 4 图。
    中美实际利率已迁至「中国宏观」图12（与宏观共用日期区间，自适应非 0 起点）。

    数据与日交易共用 trade_observation 宽表，日期口径也一致：
    start/end 任一给出即按精确区间过滤，优先于 months；否则按近 months 个月
    （基于最大交易日回推，0=全部）。后端一次装配全部 10 条收益率序列（分属中美两图）
    与 5 条同期限利差序列（第三图，美债 − 中债，任一边缺值该日留空），
    以及美债 10Y−2Y 期限利差（第四图，us_10y − us_2y，任一边缺值该日留空）；
    每图各自 y_axis_index=0；前端「期限」多选只负责显示哪些（第四图固定展示），不做二次取数或插值。
    利差序列额外带 term / color / parts（中美：[日期, 美债, 中债]；美债 10Y−2Y：[日期, 10Y, 2Y]，
    供 tooltip 展示分项）。前端对债券图 Y 轴 scale 自适应且不从 0 起，刻度步长随可见区间自适应。
    """
    if trade_df is None or trade_df.empty:
        return [_chart(spec, []) for spec in BOND_CHART_SPECS]

    df = trade_df.sort_values("trade_date").reset_index(drop=True)
    if start or end:
        df, _, _, _ = _date_window(df, 0, start, end, "trade_date")
    else:
        df, _, _, _ = _date_window(df, months, None, None, "trade_date")

    dates = df["trade_date"].astype(str).to_numpy()
    numeric: dict[str, Any] = {}
    for col in df.columns:
        numeric[col] = pd.to_numeric(df[col], errors="coerce").to_numpy(
            dtype="float64", na_value=float("nan"))

    def series(name: str, col: str) -> dict:
        # 向量化取数：债券图 8 条序列逐行 iterrows 在长窗口下开销明显。
        values = numeric.get(col)
        if values is None:
            return {"name": name, "data": [], "y_axis_index": 0, "type": "line"}
        data = []
        for i, v in enumerate(values):
            if v != v:  # NaN，源缺该期限即留空，不用其它期限/相邻交易日填充
                continue
            data.append([dates[i], float(v)])
        return {"name": name, "data": data, "y_axis_index": 0, "type": "line"}

    def spread_series(term: str, name: str, cn_col: str, us_col: str) -> dict:
        cn = numeric.get(cn_col)
        us = numeric.get(us_col)
        meta = {"name": name, "term": term, "color": BOND_SPREAD_COLORS[term],
                "y_axis_index": 0, "type": "line"}
        if cn is None or us is None:
            return {**meta, "data": [], "parts": []}
        data: list[list[Any]] = []
        parts: list[list[Any]] = []
        for i in range(len(dates)):
            c, u = cn[i], us[i]
            if c != c or u != u:  # 任一边缺值：该日该期限留空，不插值
                continue
            data.append([dates[i], round(float(u) - float(c), 4)])
            parts.append([dates[i], round(float(u), 4), round(float(c), 4)])
        return {**meta, "data": data, "parts": parts}

    def us_spread_series() -> dict:
        """美债 10Y−2Y 期限利差 = us_10y − us_2y（任一边缺值留空，不插值）。"""
        u10 = numeric.get("us_10y")
        u2 = numeric.get("us_2y")
        meta = {"name": "美债 10Y−2Y 利差", "color": "#2563eb",
                "y_axis_index": 0, "type": "line"}
        if u10 is None or u2 is None:
            return {**meta, "data": [], "parts": []}
        data: list[list[Any]] = []
        parts: list[list[Any]] = []
        for i in range(len(dates)):
            a, b = u10[i], u2[i]
            if a != a or b != b:  # 任一期限缺值：该日留空，不插值
                continue
            data.append([dates[i], round(float(a) - float(b), 4)])
            parts.append([dates[i], round(float(a), 4), round(float(b), 4)])
        return {**meta, "data": data, "parts": parts}

    by_chart: list[list[dict]] = [[] for _ in BOND_CHART_SPECS]
    for _, name, col, chart_idx in BOND_TERMS:
        by_chart[chart_idx].append(series(name, col))
    by_chart[2] = [spread_series(term, name, cn_col, us_col)
                   for term, name, cn_col, us_col in BOND_SPREAD_TERMS]
    by_chart[3] = [us_spread_series()]
    return [_chart(spec, rows) for spec, rows in zip(BOND_CHART_SPECS, by_chart)]


def _futures_clean(df: pd.DataFrame | None) -> pd.DataFrame:
    """清洗股指期货原始表：过滤未回补旧行（long_oi 为空）与缺失合约的行，统一日期/代码格式。"""
    if df is None or not isinstance(df, pd.DataFrame) or df.empty:
        return pd.DataFrame()
    if "trade_date" not in df.columns or "variety" not in df.columns:
        return pd.DataFrame()
    data = df.copy()
    data["trade_date"] = data["trade_date"].astype(str).str[:10]
    data["variety"] = data["variety"].astype(str).str.strip().str.upper()
    if "long_oi" in data.columns:
        data = data[data["long_oi"].notna()].copy()
    if data.empty:
        return data
    if "contract" in data.columns:
        contract = data["contract"].astype(str).str.strip()
        contract = contract.where(~contract.isin(["None", "nan", "<NA>", ""]), "")
        data = data[contract != ""].copy()
        data["contract"] = contract[contract != ""].str.upper()
    else:
        data["contract"] = ""
    if data.empty:
        return data
    return data.sort_values(["trade_date", "variety", "contract"]).reset_index(drop=True)


def _futures_roll_info(sub: pd.DataFrame) -> tuple[list[dict], list[dict]]:
    """滚动主力序列 → 换月记录（date/from/to）与合约分段（contract/start/end）。"""
    rolls: list[dict] = []
    segments: list[dict] = []
    if sub is None or sub.empty:
        return rolls, segments
    prev_contract = ""
    seg_start = ""
    prev_date = ""
    for rec in sub.itertuples(index=False):
        day = str(getattr(rec, "trade_date"))
        contract = str(getattr(rec, "contract") or "")
        if not prev_contract:
            prev_contract, seg_start = contract, day
        elif contract != prev_contract:
            segments.append({"contract": prev_contract, "start": seg_start, "end": prev_date})
            rolls.append({"date": day, "from": prev_contract, "to": contract})
            prev_contract, seg_start = contract, day
        prev_date = day
    if prev_contract:
        segments.append({"contract": prev_contract, "start": seg_start, "end": prev_date})
    return rolls, segments


def build_index_futures_charts(df: pd.DataFrame, contracts_df: pd.DataFrame | None = None,
                               months: int = 12,
                               start: str | None = None,
                               end: str | None = None) -> list[dict]:
    """股指期货看板 8 图：4 品种 × 2 口径（current 当前主力单合约 / rolling 滚动主力）。

    - current（默认，id 仍为 futures_IF/IH/IC/IM）：每品种取最新主力表行的合约代码，
      从全合约表 trade_index_futures_contract_raw 取该合约自挂牌日起完整历史；单一合约
      没有换月，净持仓/基差连续。若全合约表未回补则用主力表中同一合约的行兜底（fallback=True），
      不混入旧主力合约数据。
    - rolling（id futures_IF_rolling 等）：沿用 trade_index_futures_raw 逐日主力拼接序列，
      附带 roll_dates / contract_segments 供前端标出换月日期与合约分段。

    每张图仍为上下双图：上图 多单量/空单量(左轴) + 净仓位(右轴)；下图 期指结算价/基准指数(左轴)
    + 基差(右轴)。两口径共用同一日期窗口：start/end 任一给出优先，否则按近 months 个月（0=全部）。
    """
    main = _futures_clean(df)
    contracts = _futures_clean(contracts_df)

    # 统一日期窗口：以两张表的日期并集最大日为基准，保证两口径切片范围一致
    date_values: list[str] = []
    if "trade_date" in main.columns:
        date_values.extend(list(main["trade_date"]))
    if "trade_date" in contracts.columns:
        date_values.extend(list(contracts["trade_date"]))
    ref_dates = pd.DataFrame({"trade_date": sorted(set(date_values))})
    if start or end:
        win_start = str(start)[:10] if start else ""
        win_end = str(end)[:10] if end else ""
        use_exact = True
    else:
        _, _, cutoff, _ = _date_window(ref_dates, months, None, None, "trade_date")
        win_start, win_end = (cutoff or ""), ""
        use_exact = False

    def _apply_window(frame: pd.DataFrame) -> pd.DataFrame:
        if frame.empty:
            return frame
        dates = frame["trade_date"].astype(str)
        if use_exact:
            mask = pd.Series(True, index=frame.index)
            if win_start:
                mask &= dates >= win_start
            if win_end:
                mask &= dates <= win_end
            return frame[mask]
        if win_start:
            return frame[dates.str[:10] >= win_start]
        return frame

    def _series(sub: pd.DataFrame, name: str, col: str, axis: int) -> dict:
        points: list[list] = []
        if col in sub.columns:
            values = pd.to_numeric(sub[col], errors="coerce").to_numpy(
                dtype="float64", na_value=float("nan"))
            dates = sub["trade_date"].astype(str).to_numpy()
            for i, v in enumerate(values):
                if v != v:  # NaN：缺值留空，不跨日插值
                    continue
                points.append([dates[i], float(v)])
        return {"name": name, "data": points, "y_axis_index": axis, "type": "line"}

    def _rows(sub: pd.DataFrame) -> list[dict]:
        return [
            _series(sub, "多单量", "long_oi", 0),
            _series(sub, "空单量", "short_oi", 0),
            _series(sub, "净仓位", "net_position", 1),
            _series(sub, "期指结算价", "futures_settle", 2),
            _series(sub, "基准指数", "spot_close", 2),
            _series(sub, "基差", "basis", 3),
        ]

    def _mode_spec(spec: dict, code: str, mode: str) -> dict:
        out = dict(spec)
        if mode == "current":
            out["note"] = (f"当前主力单合约口径（{code}）：取该品种最新主力合约自挂牌日起完整历史，"
                           "单一合约无换月跳变；上图 多单量/空单量(手)（左轴）/ 净仓位(手)（右轴），"
                           "下图 期指结算价与基准指数(点)（左轴）/ 基差(点, 基准指数−期指结算价)（右轴）；"
                           "持仓为前20名会员合计；横轴支持滚轮缩放与底部滑块滚动")
        else:
            out["note"] = (f"滚动主力口径（{code}）：按东财主力连续规则逐日切换主力合约拼接历史序列，"
                           "换月日以竖虚线标出（净持仓/基差跨合约存在跳变）；上图 多单量/空单量(手)（左轴）/ "
                           "净仓位(手)（右轴），下图 期指结算价与基准指数(点)（左轴）/ 基差(点)（右轴）；"
                           "持仓为前20名会员合计；横轴支持滚轮缩放与底部滑块滚动")
        return out

    # 各品种当前主力合约：取主力表（有效新口径行）最新交易日的合约
    latest_contract: dict[str, str] = {}
    if not main.empty:
        for code, grp in main.groupby("variety", sort=False):
            ordered = grp.sort_values("trade_date")
            latest_contract[str(code)] = str(ordered.iloc[-1]["contract"]).strip()

    specs = FUTURES_CHART_SPECS
    current_charts: list[dict] = []
    rolling_charts: list[dict] = []
    for spec, (code, _name, _spot) in zip(specs, FUTURES_CHART_VARIETIES):
        # ---------- 当前主力单合约 ----------
        contract = latest_contract.get(code)
        current_full = pd.DataFrame()
        fallback = False
        if contract:
            if not contracts.empty:
                current_full = contracts[(contracts["variety"] == code)
                                         & (contracts["contract"] == contract)]
            if current_full.empty and not main.empty:
                current_full = main[(main["variety"] == code)
                                    & (main["contract"] == contract)]
                fallback = not current_full.empty
        current_win = _apply_window(current_full)
        chart = _chart(_mode_spec(spec, code, "current"), _rows(current_win))
        if contract and not current_full.empty:
            first = str(current_full["trade_date"].iloc[0])
            last = str(current_full["trade_date"].iloc[-1])
            subtitle = f"{contract} · {first} ~ {last}"
        elif contract:
            subtitle = f"{contract} · 暂无数据"
        else:
            subtitle = "暂无当前主力数据"
        chart.update({
            "mode": "current",
            "variety": code,
            "contract": contract,
            "subtitle": subtitle,
            "fallback": fallback,
        })
        current_charts.append(chart)

        # ---------- 滚动主力 ----------
        rolling_full = main[main["variety"] == code] if not main.empty else pd.DataFrame()
        rolling_win = _apply_window(rolling_full)
        rolls, segments = _futures_roll_info(rolling_win)
        roll_spec = _mode_spec(spec, code, "rolling")
        roll_spec["id"] = f"{spec['id']}_rolling"
        roll_chart = _chart(roll_spec, _rows(rolling_win))
        if rolling_win.empty:
            roll_subtitle = "滚动主力 · 暂无数据"
            last_contract = latest_contract.get(code)
        else:
            roll_subtitle = f"滚动主力 · 换月 {len(rolls)} 次"
            last_contract = str(rolling_win.iloc[-1]["contract"])
        roll_chart.update({
            "mode": "rolling",
            "variety": code,
            "contract": last_contract,
            "subtitle": roll_subtitle,
            "roll_dates": rolls,
            "contract_segments": segments,
        })
        rolling_charts.append(roll_chart)
    return current_charts + rolling_charts
