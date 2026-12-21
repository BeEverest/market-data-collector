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

# 7 个序列：code 为落库/接口稳定标识，name 为任务与监控名称，short 为展示简称。
# origin=collect 为采集序列（6 个），origin=derived 为数据处理阶段派生序列（1 个）。
# api=equity-bond 走股债性价比接口（tab/code），api=index-valuation 走指数估值接口（code/metric）。
RISK_PREMIUM_SERIES: tuple[dict[str, str], ...] = (
    {"code": "hs300_fed", "name": "沪深300风险溢价率(FED差值)", "short": "沪深300风险溢价",
     "tab": "fed", "index": "000300.SH", "index_name": "沪深300",
     "api": "equity-bond", "origin": "collect"},
    {"code": "wind_a_fed", "name": "万得全A风险溢价率(FED差值)", "short": "万得全A风险溢价",
     "tab": "fed", "index": "881001.WI", "index_name": "万得全A",
     "api": "equity-bond", "origin": "collect"},
    {"code": "hs300_dividend", "name": "沪深300股息溢价率", "short": "沪深300股息溢价",
     "tab": "dividend", "index": "000300.SH", "index_name": "沪深300",
     "api": "equity-bond", "origin": "collect"},
    {"code": "wind_a_dividend", "name": "万得全A股息溢价率", "short": "万得全A股息溢价",
     "tab": "dividend", "index": "881001.WI", "index_name": "万得全A",
     "api": "equity-bond", "origin": "collect"},
    {"code": "csi_dividend_fed", "name": "中证红利风险溢价率(FED差值)", "short": "中证红利风险溢价",
     "index": "000922.CSI", "index_name": "中证红利",
     "api": "index-valuation", "metric": "premium_diff", "origin": "collect"},
    {"code": "csi_dividend_yield", "name": "中证红利股息率", "short": "中证红利股息率",
     "index": "000922.CSI", "index_name": "中证红利",
     "api": "index-valuation", "metric": "xilv", "origin": "collect"},
    {"code": "csi_dividend", "name": "中证红利股息溢价率", "short": "中证红利股息溢价",
     "index": "000922.CSI", "index_name": "中证红利", "origin": "derived"},
)
RISK_PREMIUM_BY_CODE: dict[str, dict[str, str]] = {s["code"]: s for s in RISK_PREMIUM_SERIES}
COLLECTED_RISK_PREMIUM_SERIES: tuple[dict[str, str], ...] = tuple(
    s for s in RISK_PREMIUM_SERIES if s.get("origin", "collect") == "collect")
DERIVED_RISK_PREMIUM_SERIES: tuple[dict[str, str], ...] = tuple(
    s for s in RISK_PREMIUM_SERIES if s.get("origin") == "derived")
DEFAULT_SERIES_CODE = "hs300_fed"
CSI_DIVIDEND_FED_CODE = "csi_dividend_fed"
CSI_DIVIDEND_YIELD_CODE = "csi_dividend_yield"
CSI_DIVIDEND_PREMIUM_CODE = "csi_dividend"
DERIVED_PREMIUM_SOURCE = "派生：中证红利股息率 − 中债10年期国债收益率"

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


def _percentile_for_window(dates: list[str], values: list[float],
                           kind: str, amount: int) -> tuple[list[float | None], list[int]]:
    """单序列单窗口：滑窗 + 树状数组（Fenwick）求每日中位秩百分位与样本数。"""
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

    lows: list[int] = []
    if kind == "all":
        lows = [0] * n
    else:
        for d in dates:
            lows.append(bisect_left(dates, _window_low(d, kind, amount)))

    pct: list[float | None] = [None] * n
    counts: list[int] = [0] * n
    left = 0
    for i in range(n):
        bit_add(rank_of[values[i]], 1)
        lo = lows[i]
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
            pct_map[key], cnt_map[key] = _percentile_for_window(dates, values, kind, amount)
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
