"""权益溢价序列元数据 + 多窗口百分位计算（纯函数，零三方依赖）。

口径（与韭圈儿/股债性价比 + 指数估值同源页面 `funddb.cn`）：
  - `hs300_fed`           沪深300风险溢价率(FED差值)：1/沪深300 PE_TTM − 10年期国债收益率
  - `wind_a_fed`          万得全A风险溢价率(FED差值)：1/万得全A PE_TTM − 10年期国债收益率
  - `hs300_dividend`      沪深300股息溢价率：沪深300股息率 − 10年期国债收益率
  - `wind_a_dividend`     万得全A股息溢价率：万得全A股息率 − 10年期国债收益率
  - `csi_dividend_fed`    中证红利风险溢价率(FED差值)：指数估值接口 metric=premium_diff 直采
  - `csi_dividend_yield`  中证红利股息率：指数估值接口 metric=xilv 直采
  - `csi_dividend`        中证红利股息溢价率（派生）：中证红利股息率 − 当日 10 年期国债收益率

百分位完全在数据处理阶段自行计算，不采集源接口的 `latest.percentile`：
  - 固定 6 个窗口：近半年（回推 6 个自然月）、近1年、近3年、近5年、近10年、全部；
  - 每日只用截至当日的历史计算，不使用未来数据；
  - 公式：`(窗口内 value < 当日值 的天数 + 0.5 × value = 当日值 的天数) ÷ 窗口内有效样本天数 × 100`；
  - 窗口历史不足时按「已有样本」计算（不置空），样本天数记在 `n_*` 列；
  - 窗口起点 = 当日按自然月/年回推并含端点，窗口终点 = 当日（含）。
"""
from __future__ import annotations

import calendar
from bisect import bisect_left
from typing import Any

# 35 个序列 = 权益溢价 11 序列（6 采集 + 5 派生：csi_dividend + 4 条决策 ERP）
# + 指数 PE 12 序列（全部采集；在 11 指数基础上补 pe_wind_a 万得全A PE）
# + 指数 PB 12 序列（全部采集，metric=pb；与 PE 同一指数清单，risk_premium 存 PB 倍数）。
# code 为落库/接口稳定标识，name 为任务与监控名称，short 为展示简称，unit 为指标单位。
# origin=collect 为采集序列（30 个），origin=derived 为数据处理阶段派生序列（5 个）。
# api=equity-bond 走股债性价比接口（tab/code），api=index-valuation 走指数估值接口（code/metric）。
# 指数 PE 序列带 category=index_pe，指数 PB 序列带 category=index_pb，metric 分别为 pe / pb；
# 源历史约 10 年（各指数自其源可用起点起）。
RISK_PREMIUM_SERIES: tuple[dict[str, str], ...] = (
    {"code": "hs300_fed", "name": "沪深300风险溢价率(FED差值)", "short": "沪深300风险溢价",
     "tab": "fed", "index": "000300.SH", "index_name": "沪深300",
     "api": "equity-bond", "origin": "collect", "unit": "%", "category": "equity_premium"},
    {"code": "wind_a_fed", "name": "万得全A风险溢价率(FED差值)", "short": "万得全A风险溢价",
     "tab": "fed", "index": "881001.WI", "index_name": "万得全A",
     "api": "equity-bond", "origin": "collect", "unit": "%", "category": "equity_premium"},
    {"code": "hs300_dividend", "name": "沪深300股息溢价率", "short": "沪深300股息溢价",
     "tab": "dividend", "index": "000300.SH", "index_name": "沪深300",
     "api": "equity-bond", "origin": "collect", "unit": "%", "category": "equity_premium"},
    {"code": "wind_a_dividend", "name": "万得全A股息溢价率", "short": "万得全A股息溢价",
     "tab": "dividend", "index": "881001.WI", "index_name": "万得全A",
     "api": "equity-bond", "origin": "collect", "unit": "%", "category": "equity_premium"},
    {"code": "csi_dividend_fed", "name": "中证红利风险溢价率(FED差值)", "short": "中证红利风险溢价",
     "index": "000922.CSI", "index_name": "中证红利",
     "api": "index-valuation", "metric": "premium_diff", "origin": "collect",
     "unit": "%", "category": "equity_premium"},
    {"code": "csi_dividend_yield", "name": "中证红利股息率", "short": "中证红利股息率",
     "index": "000922.CSI", "index_name": "中证红利",
     "api": "index-valuation", "metric": "xilv", "origin": "collect",
     "unit": "%", "category": "equity_premium"},
    {"code": "csi_dividend", "name": "中证红利股息溢价率", "short": "中证红利股息溢价",
     "index": "000922.CSI", "index_name": "中证红利", "origin": "derived",
     "unit": "%", "category": "equity_premium"},
    # ---- 决策六指数新增派生 ERP（4 项）：1/PE_TTM − cn_10y，仅在 PE>0 时有效 ----
    {"code": "sh_fed", "name": "上证指数风险溢价率(FED差值)", "short": "上证指数风险溢价",
     "index": "000001.SH", "index_name": "上证指数", "origin": "derived",
     "unit": "%", "category": "equity_premium", "source_pe": "pe_sh"},
    {"code": "kc50_fed", "name": "科创50风险溢价率(FED差值)", "short": "科创50风险溢价",
     "index": "000688.SH", "index_name": "科创50", "origin": "derived",
     "unit": "%", "category": "equity_premium", "source_pe": "pe_kc50"},
    {"code": "cyb_fed", "name": "创业板指风险溢价率(FED差值)", "short": "创业板指风险溢价",
     "index": "399006.SZ", "index_name": "创业板指", "origin": "derived",
     "unit": "%", "category": "equity_premium", "source_pe": "pe_cyb"},
    {"code": "csi500_fed", "name": "中证500风险溢价率(FED差值)", "short": "中证500风险溢价",
     "index": "000905.SH", "index_name": "中证500", "origin": "derived",
     "unit": "%", "category": "equity_premium", "source_pe": "pe_csi500"},
    # ---- 指数 PE（11 项）：metric=pe，risk_premium 存 PE 倍数、close 存指数收盘 ----
    {"code": "pe_kc50", "name": "科创50PE", "short": "科创50PE",
     "index": "000688.SH", "index_name": "科创50", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "tech"},
    {"code": "pe_cyb", "name": "创业板指PE", "short": "创业板指PE",
     "index": "399006.SZ", "index_name": "创业板指", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "tech"},
    {"code": "pe_sh", "name": "上证指数PE", "short": "上证指数PE",
     "index": "000001.SH", "index_name": "上证指数", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "sh"},
    {"code": "pe_kczz", "name": "科创综指PE", "short": "科创综指PE",
     "index": "000680.SH", "index_name": "科创综指", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "tech"},
    {"code": "pe_csi500", "name": "中证500PE", "short": "中证500PE",
     "index": "000905.SH", "index_name": "中证500", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "mid"},
    {"code": "pe_csi1000", "name": "中证1000PE", "short": "中证1000PE",
     "index": "000852.SH", "index_name": "中证1000", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "mid"},
    {"code": "pe_csi2000", "name": "中证2000PE", "short": "中证2000PE",
     "index": "932000.CSI", "index_name": "中证2000", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "mid"},
    {"code": "pe_ndx", "name": "纳斯达克100PE", "short": "纳斯达克100PE",
     "index": "NDX.GI", "index_name": "纳斯达克100", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "overseas"},
    {"code": "pe_spx", "name": "标普500PE", "short": "标普500PE",
     "index": "SPX.GI", "index_name": "标普500", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "overseas"},
    # ---- v3.2 新增：沪深300 / 中证红利 PE（补齐六指数辅助 PE）----
    {"code": "pe_hs300", "name": "沪深300PE", "short": "沪深300PE",
     "index": "000300.SH", "index_name": "沪深300", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "hs300"},
    {"code": "pe_zzhl", "name": "中证红利PE", "short": "中证红利PE",
     "index": "000922.CSI", "index_name": "中证红利", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "csi_dividend"},
    # ---- 万得全A PE（补齐 12 指数 PE 清单；万得全A 无 ROE / PB 归属同口径）----
    {"code": "pe_wind_a", "name": "万得全APE", "short": "万得全APE",
     "index": "881001.WI", "index_name": "万得全A", "api": "index-valuation",
     "metric": "pe", "origin": "collect", "unit": "倍", "category": "index_pe", "dim": "wind_a"},
    # ---- 指数 PB（12 项，全部采集）：metric=pb，risk_premium 存 PB 倍数、close 存指数收盘 ----
    {"code": "pb_kc50", "name": "科创50PB", "short": "科创50PB",
     "index": "000688.SH", "index_name": "科创50", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "tech"},
    {"code": "pb_cyb", "name": "创业板指PB", "short": "创业板指PB",
     "index": "399006.SZ", "index_name": "创业板指", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "tech"},
    {"code": "pb_sh", "name": "上证指数PB", "short": "上证指数PB",
     "index": "000001.SH", "index_name": "上证指数", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "sh"},
    {"code": "pb_kczz", "name": "科创综指PB", "short": "科创综指PB",
     "index": "000680.SH", "index_name": "科创综指", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "tech"},
    {"code": "pb_csi500", "name": "中证500PB", "short": "中证500PB",
     "index": "000905.SH", "index_name": "中证500", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "mid"},
    {"code": "pb_csi1000", "name": "中证1000PB", "short": "中证1000PB",
     "index": "000852.SH", "index_name": "中证1000", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "mid"},
    {"code": "pb_csi2000", "name": "中证2000PB", "short": "中证2000PB",
     "index": "932000.CSI", "index_name": "中证2000", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "mid"},
    {"code": "pb_ndx", "name": "纳斯达克100PB", "short": "纳斯达克100PB",
     "index": "NDX.GI", "index_name": "纳斯达克100", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "overseas"},
    {"code": "pb_spx", "name": "标普500PB", "short": "标普500PB",
     "index": "SPX.GI", "index_name": "标普500", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "overseas"},
    {"code": "pb_hs300", "name": "沪深300PB", "short": "沪深300PB",
     "index": "000300.SH", "index_name": "沪深300", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "hs300"},
    {"code": "pb_zzhl", "name": "中证红利PB", "short": "中证红利PB",
     "index": "000922.CSI", "index_name": "中证红利", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "csi_dividend"},
    {"code": "pb_wind_a", "name": "万得全APB", "short": "万得全APB",
     "index": "881001.WI", "index_name": "万得全A", "api": "index-valuation",
     "metric": "pb", "origin": "collect", "unit": "倍", "category": "index_pb", "dim": "wind_a"},
)
RISK_PREMIUM_BY_CODE: dict[str, dict[str, str]] = {s["code"]: s for s in RISK_PREMIUM_SERIES}
COLLECTED_RISK_PREMIUM_SERIES: tuple[dict[str, str], ...] = tuple(
    s for s in RISK_PREMIUM_SERIES if s.get("origin", "collect") == "collect")
DERIVED_RISK_PREMIUM_SERIES: tuple[dict[str, str], ...] = tuple(
    s for s in RISK_PREMIUM_SERIES if s.get("origin") == "derived")
# 指数 PE 子集（12 序列，含万得全A）：供数据预览「指数PE」宽表、看板与精确采集清单使用。
INDEX_PE_SERIES: tuple[dict[str, str], ...] = tuple(
    s for s in RISK_PREMIUM_SERIES if s.get("category") == "index_pe")
INDEX_PE_BY_CODE: dict[str, dict[str, str]] = {s["code"]: s for s in INDEX_PE_SERIES}
# 指数 PB 子集（12 序列，与 PE 同一指数清单）：metric=pb，risk_premium 存 PB 倍数。
INDEX_PB_SERIES: tuple[dict[str, str], ...] = tuple(
    s for s in RISK_PREMIUM_SERIES if s.get("category") == "index_pb")
INDEX_PB_BY_CODE: dict[str, dict[str, str]] = {s["code"]: s for s in INDEX_PB_SERIES}

# 指数 ROE_TTM 序列（11 指数，不含万得全A）：落 trade_index_roe_raw，独立于溢价表。
# code 为落库内码（trade_index_roe_raw.index_code），symbol 为韭圈儿指数估值代码，
# dim 与同指数 PE/PB 图表同 Tab（估值看板）。
INDEX_ROE_SERIES: tuple[dict[str, str], ...] = (
    {"code": "sh", "symbol": "000001.SH", "name": "上证指数", "dim": "sh"},
    {"code": "hs300", "symbol": "000300.SH", "name": "沪深300", "dim": "hs300"},
    {"code": "kc50", "symbol": "000688.SH", "name": "科创50", "dim": "tech"},
    {"code": "cyb", "symbol": "399006.SZ", "name": "创业板指", "dim": "tech"},
    {"code": "zzhl", "symbol": "000922.CSI", "name": "中证红利", "dim": "csi_dividend"},
    {"code": "zz500", "symbol": "000905.SH", "name": "中证500", "dim": "mid"},
    {"code": "kczz", "symbol": "000680.SH", "name": "科创综指", "dim": "tech"},
    {"code": "zz1000", "symbol": "000852.SH", "name": "中证1000", "dim": "mid"},
    {"code": "zz2000", "symbol": "932000.CSI", "name": "中证2000", "dim": "mid"},
    {"code": "ndx", "symbol": "NDX.GI", "name": "纳斯达克100", "dim": "overseas"},
    {"code": "spx", "symbol": "SPX.GI", "name": "标普500", "dim": "overseas"},
)
INDEX_ROE_BY_CODE: dict[str, dict[str, str]] = {s["code"]: s for s in INDEX_ROE_SERIES}
RISK_PREMIUM_CODES: tuple[str, ...] = tuple(s["code"] for s in RISK_PREMIUM_SERIES)
COLLECTED_RISK_PREMIUM_CODES: tuple[str, ...] = tuple(
    s["code"] for s in COLLECTED_RISK_PREMIUM_SERIES)
DEFAULT_SERIES_CODE = "hs300_fed"
CSI_DIVIDEND_FED_CODE = "csi_dividend_fed"
CSI_DIVIDEND_YIELD_CODE = "csi_dividend_yield"
CSI_DIVIDEND_PREMIUM_CODE = "csi_dividend"
DERIVED_PREMIUM_SOURCE = "派生：中证红利股息率 − 中债10年期国债收益率"
DERIVED_ERP_SOURCE = "派生：1/PE_TTM − 中债10年期国债收益率"
# 新增派生 ERP 序列 → 源 PE 序列（仅 PE_TTM>0 时生成；负 PE 不计入分位）
DERIVED_ERP_PE_CODES: dict[str, str] = {
    meta["code"]: meta["source_pe"]
    for meta in RISK_PREMIUM_SERIES if meta.get("source_pe")
}
DERIVED_RISK_PREMIUM_CODES: tuple[str, ...] = tuple(
    s["code"] for s in DERIVED_RISK_PREMIUM_SERIES)

# 6 个窗口：(列后缀, 展示名, 回推方式, 数量)。all = 该序列首个交易日至今。
PERCENTILE_WINDOWS: tuple[tuple[str, str, str, int], ...] = (
    ("6m", "近半年", "months", 6),
    ("1y", "近1年", "years", 1),
    ("3y", "近3年", "years", 3),
    ("5y", "近5年", "years", 5),
    ("10y", "近10年", "years", 10),
    ("all", "全部", "all", 0),
)
PERCENTILE_WINDOW_LABELS: dict[str, str] = {k: label for k, label, _, _ in PERCENTILE_WINDOWS}
PERCENTILE_KEYS: tuple[str, ...] = tuple(k for k, _, _, _ in PERCENTILE_WINDOWS)


def shift_months(ymd: str, months: int) -> str:
    """日期按自然月平移（月末对齐：2026-08-31 减 6 月 → 2026-02-28）。"""
    y, m, d = int(ymd[:4]), int(ymd[5:7]), int(ymd[8:10])
    total = y * 12 + (m - 1) + months
    ny, nm0 = divmod(total, 12)
    nm = nm0 + 1
    nd = min(d, calendar.monthrange(ny, nm)[1])
    return f"{ny:04d}-{nm:02d}-{nd:02d}"


def _window_low(date: str, kind: str, amount: int) -> str:
    if kind == "months":
        return shift_months(date, -amount)
    if kind == "years":
        return shift_months(date, -amount * 12)
    return "0000-00-00"


def _series_groups(rows: list[dict]) -> dict[str, dict]:
    """按 series_code 分组并去重/排序；返回 {code: {dates, values, meta}}。"""
    grouped: dict[str, dict[str, dict]] = {}
    for r in rows:
        day = str(r.get("trade_date") or "")[:10]
        if not day:
            continue
        val = r.get("risk_premium", r.get("value"))
        try:
            if val is None:
                continue
            v = float(val)
        except (TypeError, ValueError):
            continue
        if v != v:  # NaN
            continue
        code = str(r.get("series_code") or DEFAULT_SERIES_CODE)
        # 同一 (code, date) 后写覆盖前写；日期最终统一升序
        grouped.setdefault(code, {})[day] = {
            "value": v,
            "series_name": str(r.get("series_name") or
                               RISK_PREMIUM_BY_CODE.get(code, {}).get("name") or code),
        }
    out: dict[str, dict] = {}
    for code, by_day in grouped.items():
        dates = sorted(by_day)
        meta_name = by_day[dates[-1]]["series_name"] if dates else code
        out[code] = {
            "dates": dates,
            "values": [by_day[d]["value"] for d in dates],
            "name": meta_name,
        }
    # 固定序列顺序：先元数据表里的 4 个，再未知序列（按 code）
    order = {s["code"]: i for i, s in enumerate(RISK_PREMIUM_SERIES)}
    return {c: out[c] for c in sorted(out, key=lambda c: (order.get(c, 99), c))}


def percentile_with_lows(dates: list[str], values: list[float],
                         lows: list[int]) -> tuple[list[float | None], list[int]]:
    """通用滑窗百分位：lows[i] 为第 i 日起始下标（含），树状数组求每日中位秩百分位。"""
    n = len(dates)
    if n == 0:
        return [], []
    unique = sorted(set(values))
    rank_of = {v: i + 1 for i, v in enumerate(unique)}  # 1-based 坐标
    size = len(unique)
    bit = [0] * (size + 1)

    def bit_add(i: int, delta: int) -> None:
        while i <= size:
            bit[i] += delta
            i += i & -i

    def bit_sum(i: int) -> int:
        s = 0
        while i > 0:
            s += bit[i]
            i -= i & -i
        return s

    pct: list[float | None] = [None] * n
    counts: list[int] = [0] * n
    left = 0
    for i in range(n):
        bit_add(rank_of[values[i]], 1)
        lo = max(0, min(int(lows[i]), i))
        while left < lo:
            bit_add(rank_of[values[left]], -1)
            left += 1
        total = i - left + 1
        counts[i] = total
        r = rank_of[values[i]]
        less = bit_sum(r - 1)
        le = bit_sum(r)
        equal = le - less
        pct[i] = round((less + 0.5 * equal) * 100.0 / total, 2)
    return pct, counts


def percentile_for_window(dates: list[str], values: list[float],
                          kind: str, amount: int) -> tuple[list[float | None], list[int]]:
    """单序列单窗口：按自然月/年回推窗口低点，调用通用滑窗百分位。"""
    n = len(dates)
    if n == 0:
        return [], []
    if kind == "all":
        lows = [0] * n
    else:
        lows = [bisect_left(dates, _window_low(d, kind, amount)) for d in dates]
    return percentile_with_lows(dates, values, lows)


# 兼容旧名（内部/历史调用）
_percentile_for_window = percentile_for_window


def _finite_float(value: Any) -> float | None:
    if value is None:
        return None
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out and out not in (float("inf"), float("-inf")) else None


def compute_csi_dividend_premium_rows(
    raw_rows: list[dict],
    bond_rows: list[dict],
    *,
    source: str = DERIVED_PREMIUM_SOURCE,
    collected_at: str = "",
    run_id: str = "",
) -> list[dict]:
    """派生中证红利股息溢价率：中证红利股息率 − 当日中债10年期国债收益率。

    输入为原始溢价长表行（含 csi_dividend_yield 的 risk_premium=股息率）和国债收益率行
    （trade_date / cn_10y）；同日两者都有有效值才生成，缺任一也不做跨日插值/回填。
    输出行与 `trade_risk_premium_raw` 字段对齐，供写入现有原始表后走同一套百分位与展示。
    """
    yields: dict[str, tuple[float, float | None]] = {}
    closes: dict[str, float | None] = {}
    for r in raw_rows or []:
        day = str(r.get("trade_date") or "")[:10]
        if not day:
            continue
        code = str(r.get("series_code") or DEFAULT_SERIES_CODE)
        close = _finite_float(r.get("close"))
        if code in (CSI_DIVIDEND_FED_CODE, CSI_DIVIDEND_YIELD_CODE) and close is not None:
            prev_close = closes.get(day)
            if prev_close is None:
                closes[day] = close
        if code != CSI_DIVIDEND_YIELD_CODE:
            continue
        val = _finite_float(r.get("risk_premium"))
        if val is None:
            continue
        yields[day] = (val, close)
    bonds: dict[str, float] = {}
    for r in bond_rows or []:
        day = str(r.get("trade_date") or "")[:10]
        if not day:
            continue
        y10 = _finite_float(r.get("cn_10y"))
        if y10 is not None:
            bonds[day] = y10

    name = RISK_PREMIUM_BY_CODE.get(CSI_DIVIDEND_PREMIUM_CODE, {}).get(
        "name", "中证红利股息溢价率")
    out: list[dict] = []
    for day in sorted(set(yields) & set(bonds)):
        y_div = yields[day][0]
        value = round(y_div - bonds[day], 4)
        close = yields[day][1]
        if close is None:
            close = closes.get(day)
        out.append({
            "biz_key": f"EP_{CSI_DIVIDEND_PREMIUM_CODE}_{day.replace('-', '')}",
            "trade_date": day,
            "series_code": CSI_DIVIDEND_PREMIUM_CODE,
            "series_name": name,
            "risk_premium": value,
            "ratio": None,
            "close": close,
            "ma70": None,
            "avg": None,
            "upper1std": None,
            "lower1std": None,
            "upper2std": None,
            "lower2std": None,
            "source": source,
            "collected_at": collected_at,
            "run_id": run_id,
        })
    return out


def compute_erp_derived_premium_rows(
    raw_rows: list[dict],
    bond_rows: list[dict],
    *,
    codes: list[str] | tuple[str, ...] | None = None,
    source: str = DERIVED_ERP_SOURCE,
    collected_at: str = "",
    run_id: str = "",
) -> list[dict]:
    """派生决策用 FED ERP：`1/PE_TTM − cn_10y`（仅 PE_TTM>0 有效）。

    输入 raw_rows 为 trade_risk_premium_raw 长表（含 pe_* 行，risk_premium 存 PE 倍数、
    close 存指数收盘），bond_rows 为 trade_bond_yield_raw（trade_date / cn_10y）。
    同日 PE>0 且 cn_10y 有效才生成；PE≤0 直接跳过（不计入分位，由决策层按
    negative_pe_policy 回退 PB/暂停）。输出行字段与 trade_risk_premium_raw 对齐，
    以 origin=derived 幂等写回本表，随后自动进入 6 窗口百分位。
    """
    wanted = tuple(codes) if codes else tuple(DERIVED_ERP_PE_CODES)
    pe_to_erp = {DERIVED_ERP_PE_CODES[c]: c for c in wanted if c in DERIVED_ERP_PE_CODES}
    pe_values: dict[str, dict[str, tuple[float, float | None]]] = {}
    for r in raw_rows or []:
        day = str(r.get("trade_date") or "")[:10]
        code = str(r.get("series_code") or "")
        if not day or code not in pe_to_erp:
            continue
        pe = _finite_float(r.get("risk_premium"))
        if pe is None or pe <= 0:
            continue
        close = _finite_float(r.get("close"))
        pe_values.setdefault(code, {})[day] = (pe, close)
    bonds: dict[str, float] = {}
    for r in bond_rows or []:
        day = str(r.get("trade_date") or "")[:10]
        if not day:
            continue
        y10 = _finite_float(r.get("cn_10y"))
        if y10 is not None:
            bonds[day] = y10

    out: list[dict] = []
    for pe_code, erp_code in pe_to_erp.items():
        meta = RISK_PREMIUM_BY_CODE.get(erp_code, {})
        name = meta.get("name") or erp_code
        by_day = pe_values.get(pe_code, {})
        for day in sorted(set(by_day) & set(bonds)):
            pe, close = by_day[day]
            value = round(100.0 / pe - bonds[day], 4)
            out.append({
                "biz_key": f"EP_{erp_code}_{day.replace('-', '')}",
                "trade_date": day,
                "series_code": erp_code,
                "series_name": name,
                "risk_premium": value,
                "ratio": None,
                "close": close,
                "ma70": None,
                "avg": None,
                "upper1std": None,
                "lower1std": None,
                "upper2std": None,
                "lower2std": None,
                "source": source,
                "collected_at": collected_at,
                "run_id": run_id,
            })
    return out


def compute_premium_percentile_rows(rows: list[dict]) -> list[dict]:
    """输入原始长表行（trade_date / risk_premium / series_code / series_name），
    输出每个「序列 × 交易日」一行、含 6 个窗口百分位与样本数的派生行。"""
    out: list[dict] = []
    for code, grp in _series_groups(rows).items():
        dates, values = grp["dates"], grp["values"]
        name = grp["name"]
        meta = RISK_PREMIUM_BY_CODE.get(code, {})
        display_name = meta.get("name") or name
        pct_map: dict[str, list[float | None]] = {}
        cnt_map: dict[str, list[int]] = {}
        for key, _label, kind, amount in PERCENTILE_WINDOWS:
            pct_map[key], cnt_map[key] = percentile_for_window(dates, values, kind, amount)
        for i, day in enumerate(dates):
            row: dict = {
                "biz_key": f"PCT_{code}_{day.replace('-', '')}",
                "trade_date": day,
                "series_code": code,
                "series_name": display_name,
                "value": round(values[i], 4),
            }
            for key in PERCENTILE_KEYS:
                row[f"pct_{key}"] = pct_map[key][i]
                row[f"n_{key}"] = cnt_map[key][i]
            out.append(row)
    return out
