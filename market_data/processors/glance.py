"""日交易看板「市场速览」：按观察市场交易变化的 5 个角度重组全部 15 张图的指标。

固定最新快照口径（不随顶部日期区间变化）：
- 最新值 / 较前日 / 较5日 / 较20日 = 最新有效值 − N 个交易日前有效值（各序列独立取数）；
- 近3年 / 近5年分位 = 最新值在截至最新数据的近 N 年样本（自然日回溯、含端点）中的
  中位秩百分位 ``(低于天数 + 0.5 × 等于天数) ÷ 样本天数 × 100``；
  窗口不足 700（3年）/ 1180（5年）天时按已有样本计算并标 ``*``（``short=True``）；
- 指数表现条：上证指数 / 沪深300 / 科创50 / 创业板指 / 中证红利 / 纳斯达克100 取
  ``trade_risk_premium_raw.close``（含中证红利、纳斯达克100 点位），美元指数 / COMEX黄金
  取 ``index_observation`` 日线；最新涨幅 = 最新收盘 ÷ 前一有效交易日 − 1，
  近一周 = 5 个交易日前，近一个月 = 20 个交易日前。

数据系列直接复用原 3 个 Tab 的 builder（``build_trade_charts`` /
``build_breadth_charts`` / ``build_index_futures_charts``，months=0 全量），
保证速览与对应原图逐点同源；本模块只做聚合、分位与文案，不改采集/存储/原图。
"""
from __future__ import annotations

from typing import Any

import pandas as pd

from ..premium_series import shift_months
from .dashboard import (
    FEAR_GREED_MOODS,
    build_breadth_charts,
    build_index_futures_charts,
    build_trade_charts,
    fear_greed_mood,
)

# ---------- 顶部指数表现条 ----------
# scope=premium → trade_risk_premium_raw.close（series_code）；scope=index → index_observation（code）
# highlight = 重点突出（金色高亮 + ★）；sep = 海外/商品组前的分隔线
GLANCE_INDEX_ROWS: tuple[dict[str, Any], ...] = (
    {"name": "上证指数", "scope": "premium", "code": "pe_sh", "color": "#ffe066",
     "unit": "点", "dp": 2, "sep": False, "highlight": False},
    {"name": "沪深300", "scope": "premium", "code": "pe_hs300", "color": "#5b9bff",
     "unit": "点", "dp": 2, "sep": False, "highlight": False},
    {"name": "科创50", "scope": "premium", "code": "pe_kc50", "color": "#c084fc",
     "unit": "点", "dp": 2, "sep": False, "highlight": True},
    {"name": "创业板指", "scope": "premium", "code": "pe_cyb", "color": "#22d3ee",
     "unit": "点", "dp": 2, "sep": False, "highlight": False},
    {"name": "中证红利", "scope": "premium", "code": "pe_zzhl", "color": "#ff9f43",
     "unit": "点", "dp": 2, "sep": False, "highlight": True},
    {"name": "纳斯达克100", "scope": "premium", "code": "pe_ndx", "color": "#7dd3fc",
     "unit": "点", "dp": 2, "sep": True, "highlight": False},
    {"name": "美元指数", "scope": "index", "code": "990002", "color": "#94a3b8",
     "unit": "点", "dp": 2, "sep": False, "highlight": False},
    {"name": "COMEX黄金", "scope": "index", "code": "990001", "color": "#f5b85c",
     "unit": "美元/盎司", "dp": 2, "sep": False, "highlight": False},
)

# 重点观察指标（金色高亮行 + ★）
GLANCE_FOCUS_NAMES: tuple[str, ...] = (
    "全A成交额", "成交集中度前5%", "两融余额", "平均维持担保比例",
    "20日新高", "20日新低", "20日均线上方占比", "沪深300回撤超50%占比",
)

# 近 N 年窗口样本不足阈值（自然日回溯下 3 年约 720、5 年约 1210 个交易日）
PCT_MIN_DAYS = {36: 700, 60: 1180}
PCT_WINDOW_LABEL = {36: "近3年", 60: "近5年"}

GLANCE_FUTURES = (("IF", "沪深300"), ("IH", "上证50"), ("IC", "中证500"), ("IM", "中证1000"))

# ---------- 基础工具 ----------
def _num(value) -> float | None:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return None
    return out if out == out else None


def _fmt(value: float | None, dp: int = 2) -> str:
    if value is None:
        return "—"
    return f"{value:,.{dp}f}"


def _signed(value: float | None, dp: int = 2, pp: bool = False) -> str:
    if value is None:
        return "—"
    eps = 0.5 * (10 ** (-dp)) if dp else 0.5
    suffix = " pp" if pp else ""
    if abs(value) < eps:
        return f"0.00{suffix}"
    sign = "+" if value > 0 else "−"
    return f"{sign}{abs(value):,.{dp}f}{suffix}"


def _chg_html(value: float | None, dp: int = 2, pp: bool = False) -> str:
    if value is None:
        return '<span class="gl-chg gl-flat">—</span>'
    eps = 0.5 * (10 ** (-dp)) if dp else 0.5
    suffix = " pp" if pp else ""
    if abs(value) < eps:
        return f'<span class="gl-chg gl-flat">0.00{suffix}</span>'
    up = value > 0
    cls = "gl-up" if up else "gl-down"
    arrow = "▲" if up else "▼"
    sign = "+" if up else "−"
    return f'<span class="gl-chg {cls}">{arrow} {sign}{abs(value):,.{dp}f}{suffix}</span>'


def _tag_html(text: str, kind: str = "info") -> str:
    return f'<span class="gl-tag gl-tag-{kind}">{text}</span>'


def _dim(text: str) -> str:
    return f'<span class="gl-dim">{text}</span>'


def _mood_badge(label: str, color: str) -> str:
    return (f'<span class="gl-mood" style="color:{color};background:{color}1f;'
            f'border:1px solid {color}66">{label}</span>')


def _pts(data) -> list[tuple[str, float]]:
    """把 [[日期, 值], ...] 归一为按日期升序的 (date, float) 列表，跳过空值。"""
    out: list[tuple[str, float]] = []
    for item in data or []:
        if not isinstance(item, (list, tuple)) or len(item) < 2:
            continue
        val = _num(item[1])
        if val is None:
            continue
        out.append((str(item[0])[:10], val))
    out.sort(key=lambda x: x[0])
    return out


def _series_map(charts: list[dict], chart_id: str) -> dict[str, list[tuple[str, float]]]:
    chart = next((c for c in charts or [] if c.get("id") == chart_id), None)
    if not chart:
        return {}
    return {str(s.get("name")): _pts(s.get("data")) for s in chart.get("series") or []}


def _last_date(pts: list[tuple[str, float]]) -> str:
    return pts[-1][0] if pts else ""


def _last_val(pts: list[tuple[str, float]]) -> float | None:
    return pts[-1][1] if pts else None


def _deltas(pts: list[tuple[str, float]]) -> tuple[float | None, ...]:
    """(较前日, 较5日, 较20日)：最新值 − N 个交易日前有效值。"""
    if not pts:
        return None, None, None
    vals = [v for _d, v in pts]
    cur = vals[-1]
    return (cur - vals[-2] if len(vals) > 1 else None,
            cur - vals[-6] if len(vals) > 5 else None,
            cur - vals[-21] if len(vals) > 20 else None)


def _pct_all(pts: list[tuple[str, float]]) -> float | None:
    if not pts:
        return None
    tmp = [v for _d, v in pts]
    cur = tmp[-1]
    lt = sum(1 for v in tmp if v < cur)
    eq = sum(1 for v in tmp if v == cur)
    return round((lt + 0.5 * eq) / len(tmp) * 100, 1)


def _window_pct(pts: list[tuple[str, float]], months: int) -> dict[str, Any] | None:
    """最新值在近 N 年（自然日回溯、含端点）样本中的中位秩百分位。"""
    if not pts:
        return None
    last = pts[-1][0]
    low = shift_months(last, -months)
    vals = [v for d, v in pts if low <= d <= last]
    if not vals:
        return None
    cur = vals[-1]
    lt = sum(1 for v in vals if v < cur)
    eq = sum(1 for v in vals if v == cur)
    pct = round((lt + 0.5 * eq) / len(vals) * 100, 1)
    return {
        "pct": pct,
        "n": len(vals),
        "start": low,
        "short": len(vals) < PCT_MIN_DAYS[months],
        "label": PCT_WINDOW_LABEL[months],
    }


def _quantile(sorted_vals: list[float], q: float) -> float | None:
    if not sorted_vals:
        return None
    pos = (len(sorted_vals) - 1) * q
    lo = int(pos)
    hi = min(len(sorted_vals) - 1, lo + 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (pos - lo)


def _quantile_window(pts: list[tuple[str, float]], months: int) -> tuple[float | None, ...]:
    if not pts:
        return None, None, None
    last = pts[-1][0]
    low = shift_months(last, -months)
    vals = sorted(v for d, v in pts if low <= d <= last)
    if not vals:
        return None, None, None
    return _quantile(vals, 0.1), _quantile(vals, 0.5), _quantile(vals, 0.9)


def _spark(pts: list[tuple[str, float]], take: int = 60) -> list[float]:
    return [round(v, 4) for _d, v in pts[-take:]]


def _below_streak(amt: list[tuple[str, float]], ma: list[tuple[str, float]]) -> int:
    """成交额连续低于 20 日均线的交易日数（按共同日期比较，缺均线即中断）。"""
    ma_map = dict(ma)
    n = 0
    for day, val in reversed(amt):
        base = ma_map.get(day)
        if base is not None and val < base:
            n += 1
        else:
            break
    return n


def _up_streak(pts: list[tuple[str, float]]) -> int:
    """连续上升天数（从最新往前数，严格递增）。"""
    n, prev = 0, _last_val(pts)
    if prev is None:
        return 0
    for _d, val in reversed(pts[:-1]):
        if val < prev:
            n += 1
            prev = val
        else:
            break
    return n


def _down_streak(pts: list[tuple[str, float]]) -> int:
    """连续回落天数（从最新往前数，严格递减）。"""
    n, prev = 0, _last_val(pts)
    if prev is None:
        return 0
    for _d, val in reversed(pts[:-1]):
        if val > prev:
            n += 1
            prev = val
        else:
            break
    return n


def _premium_close_series(risk_df: pd.DataFrame | None, code: str) -> list[tuple[str, float]]:
    if risk_df is None or getattr(risk_df, "empty", True):
        return []
    if "series_code" not in risk_df.columns or "close" not in risk_df.columns:
        return []
    sub = risk_df[risk_df["series_code"].astype(str) == code]
    out = []
    for day, close in zip(sub["trade_date"], sub["close"]):
        val = _num(close)
        if val is not None:
            out.append((str(day)[:10], val))
    out.sort(key=lambda x: x[0])
    return out


def _index_close_series(index_df: pd.DataFrame | None, code: str) -> list[tuple[str, float]]:
    if index_df is None or getattr(index_df, "empty", True):
        return []
    if not {"指数代码", "交易日期", "收盘价"}.issubset(index_df.columns):
        return []
    sub = index_df[index_df["指数代码"].astype(str).str.zfill(6) == code]
    out = []
    for day, close in zip(sub["交易日期"], sub["收盘价"]):
        val = _num(close)
        if val is not None:
            out.append((str(day)[:10], val))
    out.sort(key=lambda x: x[0])
    return out


def _ret(pts: list[tuple[str, float]], k: int):
    """最新收盘 ÷ k 个交易日前收盘 − 1（%）；返回 (涨幅, 前值日期, 前值)。"""
    if len(pts) <= k:
        return None, "", None
    last_d, last = pts[-1]
    prev_d, prev = pts[-1 - k]
    if prev <= 0:
        return None, prev_d, None
    return (last / prev - 1) * 100, prev_d, prev


# ---------- 顶部指数表现条 ----------
def _build_index_strip(risk_df, index_df) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for spec in GLANCE_INDEX_ROWS:
        pts = (_premium_close_series(risk_df, spec["code"]) if spec["scope"] == "premium"
               else _index_close_series(index_df, spec["code"]))
        row: dict[str, Any] = {
            "name": spec["name"],
            "code": spec["code"],
            "color": spec["color"],
            "unit": spec["unit"],
            "dp": spec["dp"],
            "sep": spec["sep"],
            "highlight": spec["highlight"],
            "close": None, "date": "", "r1": None, "r5": None, "r20": None,
            "t1": "", "t5": "", "t20": "",
        }
        if pts:
            last_d, last = pts[-1]
            r1, d1, p1 = _ret(pts, 1)
            r5, d5, p5 = _ret(pts, 5)
            r20, d20, p20 = _ret(pts, 20)
            row.update({
                "close": round(last, 4), "date": last_d,
                "r1": None if r1 is None else round(r1, 2),
                "r5": None if r5 is None else round(r5, 2),
                "r20": None if r20 is None else round(r20, 2),
            })
            if p1 is not None:
                row["t1"] = (f"最新涨幅：{last_d} 收盘 {last:,.2f} / "
                             f"{d1} 收盘 {p1:,.2f} − 1")
            if p5 is not None:
                row["t5"] = f"近一周：{last_d} / 5 个交易日前（{d5}）− 1"
            if p20 is not None:
                row["t20"] = f"近一个月：{last_d} / 20 个交易日前（{d20}）− 1"
        rows.append(row)

    a_share = [r for r in rows if not r["sep"]]
    overseas = [r for r in rows if r["name"] in ("美元指数", "COMEX黄金")]
    a_dates = sorted({r["date"] for r in a_share if r["date"]})
    o_dates = sorted({r["date"] for r in overseas if r["date"]})
    if a_dates and o_dates:
        date_txt = (f"上证 / 沪深300 / 科创50 / 创业板指 / 中证红利 / 纳斯达克100 截至 {a_dates[-1]} 收盘，"
                    f"美元指数 / COMEX黄金截至 {o_dates[-1]} 收盘")
    elif a_dates:
        date_txt = f"A 股与纳斯达克100 截至 {a_dates[-1]} 收盘，美元指数 / COMEX黄金暂无数据"
    else:
        date_txt = "暂无指数收盘数据"
    sub_html = (
        "A 股 5 指数 + 纳斯达克100 / 美元指数 / COMEX黄金 · "
        f"{date_txt}（指数条独立于下方交易类指标数据日）· "
        "最新涨幅 = 最新收盘 ÷ 前一有效交易日 − 1 · 近一周 = 近 5 个交易日 · 近一个月 = 近 20 个交易日"
    )
    return {
        "rows": rows,
        "sub_html": sub_html,
        "highlight_names": [r["name"] for r in rows if r["highlight"]],
        "dates": {"a_share": a_dates[-1] if a_dates else "",
                  "overseas": o_dates[-1] if o_dates else ""},
    }


# ---------- 行构造 ----------
def _row(label: str, unit: str, pts: list[tuple[str, float]], *, color: str,
         dp: int = 2, pp: bool = False, hl: bool = False, pct_na: bool = False,
         note_html: str = "") -> dict[str, Any]:
    d1, d5, d20 = _deltas(pts)
    return {
        "label": label,
        "unit": unit,
        "value": None if not pts else round(pts[-1][1], 4),
        "date": _last_date(pts),
        "dp": dp,
        "pp": bool(pp),
        "hl": bool(hl),
        "d1": None if d1 is None else round(d1, 4),
        "d5": None if d5 is None else round(d5, 4),
        "d20": None if d20 is None else round(d20, 4),
        "pct3": None if pct_na else _window_pct(pts, 36),
        "pct5": None if pct_na else _window_pct(pts, 60),
        "note_html": note_html,
        "spark": {"points": _spark(pts), "color": color},
    }


def _sec_table_rows(rows: list[tuple[str, str, list[tuple[str, float]], dict[str, Any]]],
                    color: str) -> list[dict[str, Any]]:
    return [_row(label, unit, pts, color=kw.pop("color", color), **kw)
            for label, unit, pts, kw in rows]


# ---------- 主构建 ----------
def build_trade_glance(trade_df: pd.DataFrame | None = None,
                       high_low_df: pd.DataFrame | None = None,
                       ma_stats_df: pd.DataFrame | None = None,
                       hs300_dd_df: pd.DataFrame | None = None,
                       index_df: pd.DataFrame | None = None,
                       fear_greed_df: pd.DataFrame | None = None,
                       futures_df: pd.DataFrame | None = None,
                       futures_contracts_df: pd.DataFrame | None = None,
                       risk_premium_df: pd.DataFrame | None = None) -> dict[str, Any]:
    """构建「市场速览」：指数表现条 + 5 张观察角度卡 + 5 组指标表 + 口径注释。"""
    trade_charts = build_trade_charts(trade_df, months=0) if trade_df is not None else []
    breadth_charts = build_breadth_charts(
        high_low_df, ma_stats_df, hs300_dd_df, index_df, fear_greed_df, months=0)
    fut_input = futures_df if futures_df is not None else pd.DataFrame()
    futures_charts = build_index_futures_charts(fut_input, futures_contracts_df, months=0)

    breadth_by_id = {c.get("id"): c for c in breadth_charts or []}
    tm = _series_map(trade_charts, "trade_market")
    tmg = _series_map(trade_charts, "trade_margin")
    tfl = _series_map(trade_charts, "trade_margin_flow")
    tax = _series_map(trade_charts, "trade_margin_aux")
    tto = _series_map(trade_charts, "trade_turnover")
    tfi = _series_map(trade_charts, "trade_financing_pct")

    amt = tm.get("全A成交额", [])
    ma = tm.get("成交额20日均线", [])
    conc = tm.get("成交集中度(前5%)", [])
    up = tm.get("上涨家数", [])
    down = tm.get("下跌家数", [])
    margin_bal = tmg.get("两融余额", [])
    investors = tmg.get("参与交易投资者数", [])
    collat = tmg.get("平均维持担保比例", [])
    mflow = tfl.get("当日新增两融余额", [])
    mbuy = tfl.get("融资买入额", [])
    mg_ratio = tax.get("融资保证金比例", [])
    m_to_mv = tax.get("融资余额占流通市值比", [])
    turn = tto.get("自由流通换手率", [])
    fin_pct = tfi.get("融资买入额占比", [])

    bh = _series_map(breadth_charts, "breadth_high")
    bl = _series_map(breadth_charts, "breadth_low")
    bp = _series_map(breadth_charts, "breadth_ma_pct")
    bc = _series_map(breadth_charts, "breadth_ma_cnt")
    bd = _series_map(breadth_charts, "breadth_hs300_dd50")

    nh20, nh60, nh120 = (bh.get("20日新高", []), bh.get("60日新高", []),
                         bh.get("120日新高", []))
    nl20, nl60, nl120 = (bl.get("20日新低", []), bl.get("60日新低", []),
                         bl.get("120日新低", []))
    p5, p20, p60 = (bp.get("5日均线上方占比", []), bp.get("20日均线上方占比", []),
                    bp.get("60日均线上方占比", []))
    c5, c20, c60 = (bc.get("5日均线上方家数", []), bc.get("20日均线上方家数", []),
                    bc.get("60日均线上方家数", []))
    dd50 = bd.get("回撤超50%占比", [])
    dd50_cnt = bd.get("回撤超50%只数", [])
    dd50_valid = bd.get("有效样本数", [])

    high_chart = breadth_by_id.get("breadth_high") or {}
    dd_chart = breadth_by_id.get("breadth_hs300_dd50") or {}
    idx_sh = _pts(high_chart.get("index_data"))
    idx_hs = _pts(dd_chart.get("index_data"))
    fg_pts = _pts((high_chart.get("fear_greed") or {}).get("data"))

    # ---- 派生读数 ----
    amt_last, ma_last = _last_val(amt), _last_val(ma)
    below_ma = ((amt_last - ma_last) / ma_last * 100.0
                if amt_last is not None and ma_last not in (None, 0) else None)
    amt_streak = _below_streak(amt, ma)
    margin_streak_dn = _down_streak(margin_bal)
    margin_streak_up = _up_streak(margin_bal)
    dd_streak = _up_streak(dd50)
    turn_q = _quantile_window(turn, 36)
    fin_q = _quantile_window(fin_pct, 36)

    fg_cur = _last_val(fg_pts)
    fg_prev = fg_pts[-2][1] if len(fg_pts) > 1 else None
    fg_d1, fg_d5, fg_d20 = _deltas(fg_pts)
    fg_mood = fear_greed_mood(fg_cur) if fg_cur is not None else None
    fg_prev_mood = fear_greed_mood(fg_prev) if fg_prev is not None else None

    up_last, down_last = _last_val(up), _last_val(down)
    up_down_ratio = (up_last / down_last) if up_last is not None and down_last else None
    down_share = (down_last / (up_last + down_last) * 100.0
                  if up_last is not None and down_last is not None and (up_last + down_last)
                  else None)
    nh20_last, nl20_last = _last_val(nh20), _last_val(nl20)
    nl_nh_ratio = (nl20_last / nh20_last) if nh20_last and nl20_last is not None else None
    p_vals = [(_last_val(p5), _last_val(p20), _last_val(p60))]
    p_known = [v for v in p_vals[0] if v is not None]
    ma_side = None
    if p_known:
        if all(v < 50 for v in p_known):
            ma_side = "below"
        elif all(v > 50 for v in p_known):
            ma_side = "above"
        else:
            ma_side = "mixed"
    collat_last = _last_val(collat)
    dd_last = _last_val(dd50)

    # ---- 期货 ----
    fut_rows_data: list[dict[str, Any]] = []
    net_sum_map: dict[str, float] = {}
    fut_latest_date = ""
    for code, idx_name in GLANCE_FUTURES:
        chart = next((c for c in futures_charts or []
                      if c.get("id") == f"futures_{code}"), None)
        if not chart:
            continue
        sers = {str(s.get("name")): _pts(s.get("data")) for s in chart.get("series") or []}
        net_pts = sers.get("净仓位", [])
        settle = _last_val(sers.get("期指结算价", []))
        spot = _last_val(sers.get("基准指数", []))
        basis = _last_val(sers.get("基差", []))
        du = _last_val(sers.get("多单量", []))
        ku = _last_val(sers.get("空单量", []))
        net = _last_val(net_pts)
        if net is None and settle is None and basis is None:
            continue
        nd1, nd5, nd20 = _deltas(net_pts)
        row_date = _last_date(net_pts)
        fut_latest_date = max(fut_latest_date, row_date)
        fut_rows_data.append({
            "code": code,
            "idx_name": idx_name,
            "contract": str(chart.get("contract") or ""),
            "date": row_date,
            "settle": None if settle is None else round(settle, 2),
            "spot": None if spot is None else round(spot, 2),
            "basis": None if basis is None else round(basis, 2),
            "basis_rate": (round(basis / spot * 100.0, 2)
                           if basis is not None and spot else None),
            "du": du, "ku": ku,
            "net": None if net is None else round(net, 2),
            "net_d1": None if nd1 is None else round(nd1, 2),
            "net_d5": None if nd5 is None else round(nd5, 2),
            "net_d20": None if nd20 is None else round(nd20, 2),
            "ratio": round(du / ku, 2) if du is not None and ku else None,
            "net_pct": _pct_all(net_pts),
            "spark": {"points": _spark(net_pts), "color": "#c084fc"},
        })
        if net is not None:
            for day, val in net_pts:
                net_sum_map[day] = net_sum_map.get(day, 0.0) + val

    net_sum_pts = sorted(net_sum_map.items())
    net_sum = _last_val(net_sum_pts)
    net_d1, net_d5, net_d20 = _deltas(net_sum_pts)
    basis_rates = [r["basis_rate"] for r in fut_rows_data if r["basis_rate"] is not None]
    ratio_vals = [r["ratio"] for r in fut_rows_data if r["ratio"] is not None]
    all_discount = bool(basis_rates) and all(b > 0 for b in basis_rates)
    all_premium = bool(basis_rates) and all(b < 0 for b in basis_rates)

    # __CONTINUE__

    def _ptxt(info: dict[str, Any] | None) -> str:
        return "—" if not info else f"{info['pct']:.1f}%"

    def _tone(info: dict[str, Any] | None) -> str:
        pct = info.get("pct") if info else None
        if pct is None:
            return "mid"
        return "lo" if pct <= 20 else ("hi" if pct >= 80 else "mid")

    def _pill(label: str, info: dict[str, Any] | None) -> dict[str, str]:
        return {"k": label, "v": _ptxt(info), "tone": _tone(info)}

    # ================= 顶部 5 张观察角度卡 =================
    cards: list[dict[str, Any]] = []

    # ① 量能
    if amt_last is not None and ma_last is not None:
        tag1, tag1_cls = ("缩量", "warn") if amt_last < ma_last else ("放量", "info")
    else:
        tag1, tag1_cls = ("量能", "info")
    amt_d1 = _deltas(amt)[0]
    turn_last = _last_val(turn)
    conc_last = _last_val(conc)
    conc_d1 = _deltas(conc)[0]
    card1_lines: list[str] = []
    if below_ma is not None:
        if below_ma < 0:
            lead = (f'连续 <b>{amt_streak}</b> 日低于 20 日均线' if amt_streak
                    else '低于 20 日均线')
            card1_lines.append(f'{lead}（低 <b>{abs(below_ma):.1f}%</b>）')
        else:
            card1_lines.append(f'高于 20 日均线 <b>{below_ma:.1f}%</b>')
    else:
        card1_lines.append(_dim("暂无 20 日均线数据"))
    if turn_last is not None:
        card1_lines.append(
            f'换手率 <b>{turn_last:.2f}%</b> · 3年 '
            f'<b style="color:#22d3ee">{_ptxt(_window_pct(turn, 36))}</b> / 5年 '
            f'<b style="color:#5b9bff">{_ptxt(_window_pct(turn, 60))}</b> 分位')
    else:
        card1_lines.append(_dim("换手率暂无数据"))
    if conc_last is not None:
        card1_lines.append(
            f'<span class="gl-hl-star">★</span>集中度前5% <b>{conc_last:.2f}%</b> · 3年 '
            f'<b>{_ptxt(_window_pct(conc, 36))}</b>/5年 '
            f'<b>{_ptxt(_window_pct(conc, 60))}</b> 分位')
    card1_details: list[dict[str, Any]] = []
    if below_ma is not None:
        ma_lbl = (f"连续 {amt_streak} 日低于" if below_ma < 0 and amt_streak
                  else "低于 20 日均线" if below_ma < 0
                  else "高于 20 日均线")
        ma_sub = (f"低 {abs(below_ma):.1f}%" if below_ma < 0 else f"高 {below_ma:.1f}%")
        card1_details.append({"label": "20日均线", "value": ma_lbl, "sub": ma_sub})
    else:
        card1_details.append({"label": "20日均线", "value": "—", "sub": "暂无数据"})
    card1_details.append({
        "label": "换手率", "value": "—" if turn_last is None else f"{turn_last:.2f}%",
        "pills": [_pill("3年", _window_pct(turn, 36)), _pill("5年", _window_pct(turn, 60))]
                 if turn_last is not None else [],
    })
    card1_details.append({
        "label": "集中度前5%", "value": "—" if conc_last is None else f"{conc_last:.2f}%",
        "pills": [_pill("3年", _window_pct(conc, 36)), _pill("5年", _window_pct(conc, 60))]
                 if conc_last is not None else [],
        "hl": True,
    })
    cards.append({
        "no": "①", "title": "量能", "tag": tag1, "tag_class": tag1_cls, "accent": "#5b9bff",
        "main": _fmt(amt_last, 2), "unit": "万亿元", "label": "全A成交额", "label_hl": True,
        "main_label": "全A成交额", "main_hl": True,
        "chg_label": "较前日", "chg_html": _chg_html(amt_d1, 2) + ' 万亿',
        "details": card1_details,
        "sub_html": _chg_html(amt_d1, 2) + ' <span class="gl-dim">万亿</span>',
        "lines_html": card1_lines,
        "spark": {"points": _spark(amt), "color": "#5b9bff"},
    })

    # ② 杠杆资金
    margin_last = _last_val(margin_bal)
    margin_d1, margin_d5, margin_d20 = _deltas(margin_bal)
    if margin_streak_dn > 0:
        tag2, tag2_cls = (f"连续{margin_streak_dn}日回落", "info")
    elif margin_streak_up > 0:
        tag2, tag2_cls = (f"连续{margin_streak_up}日回升", "info")
    else:
        tag2, tag2_cls = ("杠杆资金", "info")
    card2_lines: list[str] = []
    if margin_last is not None:
        segs: list[str] = []
        if margin_d1 is not None and len(margin_bal) > 1 and margin_bal[-2][1]:
            pct_d1 = margin_d1 / margin_bal[-2][1] * 100.0
            segs.append(f'较前日 <b>{pct_d1:+.2f}%</b>')
        if margin_d20 is not None:
            segs.append(f'近20日 <b>{_signed(margin_d20, 0)}</b> 亿')
        card2_lines.append(" · ".join(segs) if segs else _dim("暂无可比前值"))
    else:
        card2_lines.append(_dim("两融余额暂无数据"))
    if collat_last is not None:
        card2_lines.append(f'<span class="gl-hl-star">★</span>担保比例 '
                           f'<b>{collat_last:.2f}%</b> · 距 240% 线 '
                           f'<b>{collat_last - 240:.2f} pp</b>')
    else:
        card2_lines.append(_dim("平均维持担保比例暂无数据"))
    card2_details: list[dict[str, Any]] = []
    pct_d1_chg: float | None = None
    if margin_last is not None:
        if margin_d1 is not None and len(margin_bal) > 1 and margin_bal[-2][1]:
            pct_d1_chg = margin_d1 / margin_bal[-2][1] * 100.0
        card2_details.append({"label": "较前日", "value": "—" if pct_d1_chg is None else f"{pct_d1_chg:+.2f}%"})
        card2_details.append({"label": "近20日", "value": "—" if margin_d20 is None else f"{_signed(margin_d20, 0)} 亿"})
    else:
        card2_details.append({"label": "较前日", "value": "—"})
        card2_details.append({"label": "近20日", "value": "—"})
    card2_details.append({
        "label": "担保比例",
        "value": "—" if collat_last is None else f"{collat_last:.2f}%",
        "sub": "" if collat_last is None else f"距 240% 线 {collat_last - 240:.2f} pp",
        "hl": True,
    })
    cards.append({
        "no": "②", "title": "杠杆资金", "tag": tag2, "tag_class": tag2_cls, "accent": "#f5b85c",
        "main": _fmt(margin_last, 2), "unit": "亿元", "label": "两融余额", "label_hl": True,
        "main_label": "两融余额", "main_hl": True,
        "chg_label": "较前日", "chg_html": _chg_html(margin_d1, 2) + ' 亿',
        "details": card2_details,
        "sub_html": _chg_html(margin_d1, 2) + ' <span class="gl-dim">亿</span>',
        "lines_html": card2_lines,
        "spark": {"points": _spark(margin_bal), "color": "#f5b85c"},
    })

    # ③ 市场宽度
    if ma_side == "below":
        tag3, tag3_cls = ("均线下方", "warn")
    elif ma_side == "above":
        tag3, tag3_cls = ("均线上方", "info")
    elif ma_side == "mixed":
        tag3, tag3_cls = ("均线分化", "warn")
    else:
        tag3, tag3_cls = ("市场宽度", "info")
    card3_lines: list[str] = []
    if nl_nh_ratio is not None:
        card3_lines.append(
            f'<span class="gl-hl-star">★</span>20日新高 <b>{nh20_last:,.0f}</b> vs 新低 '
            f'<b>{nl20_last:,.0f}</b>（新低为新高 <b>{nl_nh_ratio:.1f}</b> 倍）')
    else:
        card3_lines.append(_dim("20日新高 / 新低 暂无数据"))
    if p_known:
        p_txt = " / ".join("—" if v is None else f"{v:.1f}%" for v in p_vals[0])
        suffix = {"below": "（均 &lt; 50%）", "above": "（均 &gt; 50%）",
                  "mixed": "（低于与高于 50% 并存）"}[ma_side or "mixed"]
        card3_lines.append(f'<span class="gl-hl-star">★</span>均线上方占比 <b>{p_txt}</b>{suffix}')
    else:
        card3_lines.append(_dim("均线上方占比暂无数据"))
    if up_last is not None and down_last is not None:
        label3 = f"上涨 {up_last:,.0f} / 下跌 {down_last:,.0f}"
    else:
        label3 = "涨跌家数"
    card3_sub = (f'下跌占比 <b>{down_share:.1f}%</b> <span class="gl-dim">· 下跌家数占涨跌合计</span>'
                 if down_share is not None else _dim("涨跌家数暂无数据"))
    card3_details: list[dict[str, Any]] = [{
        "label": "下跌占比",
        "value": "—" if down_share is None else f"{down_share:.1f}%",
        "sub": "下跌家数占涨跌合计",
    }]
    card3_details.append({
        "label": "20日新高 / 新低",
        "value": "—" if (nh20_last is None or nl20_last is None)
                 else f"{nh20_last:,.0f} / {nl20_last:,.0f}",
        "sub": "" if nl_nh_ratio is None else f"新低为新高 {nl_nh_ratio:.1f} 倍",
        "hl": True,
    })
    p_txt3 = " / ".join("—" if v is None else f"{v:.1f}%" for v in p_vals[0]) if p_known else "—"
    ma_sub3 = {"below": "均 < 50%", "above": "均 > 50%",
               "mixed": "低于与高于 50% 并存"}.get(ma_side or "mixed", "")
    card3_details.append({
        "label": "均线上方占比", "value": p_txt3,
        "sub": f"5/20/60日 · {ma_sub3}" if p_known else "",
        "hl": True,
    })
    card3_chg = (f"{up_last:,.0f} / {down_last:,.0f}"
                 if up_last is not None and down_last is not None else "—")
    cards.append({
        "no": "③", "title": "市场宽度", "tag": tag3, "tag_class": tag3_cls, "accent": "#35c98b",
        "main": _fmt(up_down_ratio, 2), "unit": "涨跌比", "label": label3, "label_hl": False,
        "main_label": "涨跌比", "main_hl": False,
        "chg_label": "涨跌家数", "chg_html": card3_chg,
        "details": card3_details,
        "sub_html": card3_sub, "lines_html": card3_lines,
        "spark": {"points": _spark(p20), "color": "#35c98b"},
    })

    # ④ 出清与情绪
    dd_d1, dd_d5, dd_d20 = _deltas(dd50)
    if dd_last is not None and dd_last > 20:
        if fg_d1 is not None and fg_d1 > 0:
            tag4, tag4_cls = ("出清高位 · 情绪回升", "danger")
        elif fg_d1 is not None and fg_d1 < 0:
            tag4, tag4_cls = ("出清高位 · 情绪走弱", "danger")
        else:
            tag4, tag4_cls = ("出清高位", "danger")
    elif dd_last is not None:
        tag4, tag4_cls = ("出清温和", "info")
    else:
        tag4, tag4_cls = ("出清与情绪", "info")
    card4_lines: list[str] = []
    if dd_last is not None:
        side_txt = "高于 20% 阈值线" if dd_last > 20 else "低于 20% 阈值线"
        extra = f"连续 {dd_streak} 日上升" if dd_streak > 0 else "未连续上升"
        cnt_txt = ""
        if _last_val(dd50_cnt) is not None and _last_val(dd50_valid) is not None:
            cnt_txt = f'（{_last_val(dd50_cnt):,.0f}/{_last_val(dd50_valid):,.0f} 只）'
        card4_lines.append(f'{side_txt} · {extra}{cnt_txt}')
        dd3_txt = _ptxt(_window_pct(dd50, 36))
        dd5_txt = _ptxt(_window_pct(dd50, 60))
        zone = ("区间高位" if (_window_pct(dd50, 36) or {}).get("pct", 0) >= 80
                else "区间低位" if (_window_pct(dd50, 36) or {}).get("pct", 100) <= 20
                else "区间中位")
        card4_lines.append(f'3 / 5年分位 <b style="color:#f5b85c">{dd3_txt} / {dd5_txt}</b>（{zone}）')
    else:
        card4_lines.append(_dim("回撤占比暂无数据"))
    if fg_cur is not None:
        prev_lab = fg_prev_mood["label"] if fg_prev_mood else "—"
        cur_lab = fg_mood["label"] if fg_mood else "—"
        card4_lines.append(
            f'恐贪指数 <b>{fg_cur:.2f}</b>（{prev_lab}→{cur_lab}）· 日 <b>{_signed(fg_d1, 2)}</b>')
    card4_details: list[dict[str, Any]] = []
    if dd_last is not None:
        side_lbl = "高于 · " if dd_last > 20 else "低于 · "
        extra_lbl = f"连续 {dd_streak} 日上升" if dd_streak > 0 else "未连续上升"
        cnt_sub = ""
        if _last_val(dd50_cnt) is not None and _last_val(dd50_valid) is not None:
            cnt_sub = f"{_last_val(dd50_cnt):,.0f}/{_last_val(dd50_valid):,.0f} 只"
        card4_details.append({"label": "20% 阈值线", "value": side_lbl + extra_lbl, "sub": cnt_sub})
        dd3_txt = _ptxt(_window_pct(dd50, 36))
        dd5_txt = _ptxt(_window_pct(dd50, 60))
        zone = ("区间高位" if (_window_pct(dd50, 36) or {}).get("pct", 0) >= 80
                else "区间低位" if (_window_pct(dd50, 36) or {}).get("pct", 100) <= 20
                else "区间中位")
        card4_details.append({"label": "3 / 5年分位", "value": f"{dd3_txt} / {dd5_txt}",
                              "sub": zone, "val_cls": "gold"})
    if fg_cur is not None:
        prev_lab = fg_prev_mood["label"] if fg_prev_mood else "—"
        cur_lab = fg_mood["label"] if fg_mood else "—"
        card4_details.append({
            "label": "恐贪指数", "value": f"{fg_cur:.2f}",
            "sub": f"{prev_lab}→{cur_lab} · 日 {_signed(fg_d1, 2)}",
        })
    cards.append({
        "no": "④", "title": "出清与情绪", "tag": tag4, "tag_class": tag4_cls, "accent": "#ff5b52",
        "main": "—" if dd_last is None else f"{dd_last:.2f}%", "unit": "",
        "label": "沪深300 回撤超50%占比", "label_hl": True,
        "main_label": "沪深300 回撤超50%占比", "main_hl": True,
        "chg_label": "较前日", "chg_html": _chg_html(dd_d1, 2, pp=True),
        "details": card4_details,
        "sub_html": _chg_html(dd_d1, 2, pp=True) + (
            f' <span class="gl-dim">· 连续 {dd_streak} 日上升</span>' if dd_streak > 0 else ""),
        "lines_html": card4_lines,
        "spark": {"points": _spark(dd50), "color": "#ff5b52"},
    })

    # ⑤ 期指定价
    if fut_rows_data and net_sum is not None:
        nets = [r["net"] for r in fut_rows_data if r["net"] is not None]
        if nets and all(v < 0 for v in nets):
            net_tag = "全面净空"
        elif nets and all(v > 0 for v in nets):
            net_tag = "全面净多"
        else:
            net_tag = "多空分化"
        basis_tag = "贴水" if all_discount else ("升水" if all_premium else "升贴水分化")
        tag5, tag5_cls = (f"{net_tag} · {basis_tag}", "info")
    else:
        tag5, tag5_cls = ("暂无数据", "info")
    card5_lines: list[str] = []
    if net_sum is not None:
        if net_sum < 0:
            line = f'净空合计 <b>{abs(net_sum):,.0f}</b> 手'
            if net_d20 is not None:
                line += (f' · 20日净空扩大 <b>{abs(net_d20):,.0f}</b> 手' if net_d20 < 0
                         else f' · 20日净空收窄 <b>{abs(net_d20):,.0f}</b> 手')
            card5_lines.append(line)
        elif net_sum > 0:
            line = f'净多合计 <b>{abs(net_sum):,.0f}</b> 手'
            if net_d20 is not None:
                line += f' · 20日变动 <b>{_signed(net_d20, 0)}</b> 手'
            card5_lines.append(line)
        else:
            card5_lines.append('四品种净仓位合计 <b>0</b> 手')
        if basis_rates:
            names = " / ".join(r["code"] for r in fut_rows_data if r["basis_rate"] is not None)
            tail = ("均贴水" if all_discount else ("均升水" if all_premium else "升贴水互现"))
            card5_lines.append(
                f'基差率 <b>{min(basis_rates):.2f}% ~ {max(basis_rates):.2f}%</b>'
                f'（{names} {tail}）')
    else:
        card5_lines.append(_dim("股指期货暂无数据"))
    card5_details: list[dict[str, Any]] = []
    if net_sum is not None:
        if net_sum < 0:
            d20_sub = ""
            if net_d20 is not None:
                d20_sub = (f"20日净空扩大 {abs(net_d20):,.0f} 手" if net_d20 < 0
                           else f"20日净空收窄 {abs(net_d20):,.0f} 手")
            card5_details.append({"label": "净空合计", "value": f"{abs(net_sum):,.0f} 手", "sub": d20_sub})
        elif net_sum > 0:
            d20_sub = "" if net_d20 is None else f"20日变动 {_signed(net_d20, 0)} 手"
            card5_details.append({"label": "净多合计", "value": f"{abs(net_sum):,.0f} 手", "sub": d20_sub})
        else:
            card5_details.append({"label": "净仓位合计", "value": "0 手"})
        if basis_rates:
            names = " / ".join(r["code"] for r in fut_rows_data if r["basis_rate"] is not None)
            tail = "均贴水" if all_discount else ("均升水" if all_premium else "升贴水互现")
            card5_details.append({
                "label": "基差率", "value": f"{min(basis_rates):.2f}% ~ {max(basis_rates):.2f}%",
                "sub": f"{names} {tail}",
            })
    cards.append({
        "no": "⑤", "title": "期指定价", "tag": tag5, "tag_class": tag5_cls, "accent": "#c084fc",
        "main": "—" if net_sum is None else f"{net_sum:,.0f}", "unit": "手",
        "label": "四品种净仓位合计", "label_hl": False,
        "main_label": "四品种净仓位合计", "main_hl": False,
        "chg_label": "较前日", "chg_html": _chg_html(net_d1, 0),
        "details": card5_details,
        "sub_html": (f'较前日 {_chg_html(net_d1, 0)} <span class="gl-dim">· 20日 '
                     f'{_chg_html(net_d20, 0)}</span>'),
        "lines_html": card5_lines,
        "spark": {"points": _spark(net_sum_pts), "color": "#c084fc"},
    })

    # ================= 4 组指标表 =================
    cols = ["13.5%", "9.5%", "7.5%", "7.5%", "7.5%", "14%", "14%", "10%", "16.5%"]

    # ① 量能
    if below_ma is None:
        amt_note = _dim("暂无 20 日均线")
    elif below_ma < 0:
        amt_note = _tag_html(f"低于20日均线 {abs(below_ma):.1f}%", "warn")
        if amt_streak:
            amt_note += " " + _dim(f"连续 {amt_streak} 日低于均线")
    else:
        amt_note = _tag_html(f"高于20日均线 {below_ma:.1f}%", "info")
    turn_note = (_dim(f"近3年 10/50/90 分位 {turn_q[0]:.2f} / {turn_q[1]:.2f} / {turn_q[2]:.2f}%")
                 if None not in turn_q else _dim("近3年分位暂无"))
    sec1_rows = _sec_table_rows([
        ("全A成交额", "万亿元", amt, {"dp": 2, "hl": True, "note_html": amt_note}),
        ("成交额20日均线", "万亿元", ma, {"dp": 2, "note_html": _dim("成交额滚动基准线")}),
        ("自由流通换手率", "%", turn, {"dp": 2, "note_html": turn_note}),
        ("成交集中度前5%", "%", conc, {"dp": 2, "hl": True,
                                     "note_html": _dim("前5%成交额占比")}),
        ("参与交易投资者数", "万名", investors, {"dp": 2,
                                           "note_html": _dim("两融口径参与交易投资者数")}),
    ], "#5b9bff")

    # ② 杠杆资金
    if margin_streak_dn > 0:
        margin_note = _tag_html(f"连续 {margin_streak_dn} 日回落", "info")
    elif margin_streak_up > 0:
        margin_note = _tag_html(f"连续 {margin_streak_up} 日回升", "info")
    else:
        margin_note = _dim("近两日持平")
    margin_note += " " + _dim("融资 + 融券余额")
    mflow_last = _last_val(mflow)
    flow_tag = ("（当前净流出）" if mflow_last is not None and mflow_last < 0
                else "（当前净流入）" if mflow_last is not None and mflow_last > 0 else "")
    fin_note = (_dim(f"断点后 10/50/90 分位 {fin_q[0]:.2f} / {fin_q[1]:.2f} / {fin_q[2]:.2f}%")
                if None not in fin_q else _dim("断点后分位暂无"))
    if collat_last is None:
        collat_note = _dim("—")
    elif collat_last >= 240:
        collat_note = _tag_html(f"高于 240% 警戒线 {collat_last - 240:.2f} pp", "good")
    else:
        collat_note = _tag_html(f"低于 240% 警戒线 {240 - collat_last:.2f} pp", "danger")
    mg_last = _last_val(mg_ratio)
    if mg_last is None:
        mg_note = _dim("政策阶梯常量，不展示分位")
    elif abs(mg_last - 80.0) < 1e-9:
        mg_note = _dim("2026-11-30 起 80%（政策阶梯常量，不展示分位）")
    else:
        mg_note = _dim(f"当前 {mg_last:g}%（政策阶梯常量，不展示分位）")
    sec2_rows = _sec_table_rows([
        ("两融余额", "亿元", margin_bal, {"dp": 2, "hl": True, "note_html": margin_note}),
        ("当日新增两融余额", "亿元", mflow, {"dp": 2,
                                       "note_html": _dim("柱：较上一披露日增量" + flow_tag)}),
        ("融资买入额", "亿元", mbuy, {"dp": 2, "note_html": _dim("线：当日融资买入成交额")}),
        ("融资买入额占比", "%", fin_pct, {"dp": 2, "note_html": fin_note}),
        ("平均维持担保比例", "%", collat, {"dp": 2, "hl": True, "note_html": collat_note}),
        ("融资余额占流通市值比", "%", m_to_mv, {"dp": 2,
                                          "note_html": _dim("融资余额 ÷ 沪深流通市值")}),
        ("融资保证金比例", "%", mg_ratio, {"dp": 2, "pct_na": True, "note_html": mg_note}),
    ], "#f5b85c")

    # ③ 市场宽度
    ratio_note = (f"涨跌比 {up_down_ratio:.2f}（上涨 ÷ 下跌）"
                  if up_down_ratio is not None else "涨跌比暂无")
    down_note = (f"下跌占比 {down_share:.1f}%" if down_share is not None else "下跌占比暂无")
    nh20_note = (f"20日新低为新高 {nl_nh_ratio:.1f} 倍"
                 if nl_nh_ratio is not None else "新高新低比暂无")
    nl20_note = (f"较20日新高多 {nl20_last - nh20_last:,.0f} 家"
                 if nl20_last is not None and nh20_last is not None and nl20_last >= nh20_last
                 else f"较20日新高少 {nh20_last - nl20_last:,.0f} 家"
                 if nl20_last is not None and nh20_last is not None else "—")

    def _ma_note(pts: list[tuple[str, float]]) -> str:
        val = _last_val(pts)
        if val is None:
            return _dim("—")
        return (_tag_html("高于 50% 分界线", "good") if val > 50
                else _tag_html("低于 50% 分界线", "warn") if val < 50
                else _tag_html("等于 50% 分界线", "info"))

    sec3_rows = _sec_table_rows([
        ("上涨家数", "家", up, {"dp": 0, "note_html": _dim(ratio_note)}),
        ("下跌家数", "家", down, {"dp": 0, "note_html": _dim(down_note)}),
        ("20日新高", "家", nh20, {"dp": 0, "hl": True, "note_html": _dim(nh20_note)}),
        ("60日新高", "家", nh60, {"dp": 0, "note_html": ""}),
        ("120日新高", "家", nh120, {"dp": 0, "note_html": ""}),
        ("20日新低", "家", nl20, {"dp": 0, "hl": True, "note_html": _dim(nl20_note)}),
        ("60日新低", "家", nl60, {"dp": 0, "note_html": ""}),
        ("120日新低", "家", nl120, {"dp": 0, "note_html": ""}),
        ("5日均线上方占比", "%", p5, {"dp": 1, "pp": True, "note_html": _ma_note(p5)}),
        ("20日均线上方占比", "%", p20, {"dp": 1, "pp": True, "hl": True,
                                    "note_html": _ma_note(p20)}),
        ("60日均线上方占比", "%", p60, {"dp": 1, "pp": True, "note_html": _ma_note(p60)}),
        ("5日均线上方家数", "家", c5, {"dp": 0, "note_html": _dim("对应原图4（柱状）")}),
        ("20日均线上方家数", "家", c20, {"dp": 0, "note_html": _dim("对应原图4（柱状）")}),
        ("60日均线上方家数", "家", c60, {"dp": 0, "note_html": _dim("对应原图4（柱状）")}),
    ], "#35c98b")

    # ④ 出清与情绪
    if dd_last is None:
        dd_note = _dim("—")
    else:
        dd_note = _tag_html("高于 20% 阈值线" if dd_last > 20 else "低于 20% 阈值线",
                            "danger" if dd_last > 20 else "info")
        segs = []
        if dd_streak > 0:
            segs.append(f"连续 {dd_streak} 日上升")
        if _last_val(dd50_cnt) is not None and _last_val(dd50_valid) is not None:
            segs.append(f"{_last_val(dd50_cnt):,.0f}/{_last_val(dd50_valid):,.0f} 只")
        if segs:
            dd_note += " " + _dim(" · ".join(segs))
    dd_cnt_note = (_dim(f"有效样本 {_last_val(dd50_valid):,.0f} 只")
                   if _last_val(dd50_valid) is not None else _dim("—"))
    if fg_cur is not None and fg_mood:
        fg_note = _mood_badge(fg_mood["label"], fg_mood["color"])
        if fg_prev is not None:
            prev_lab = fg_prev_mood["label"] if fg_prev_mood else "—"
            fg_note += " " + _dim(f"前值 {fg_prev:.2f}（{prev_lab}）")
    else:
        fg_note = _dim("—")
    sec4_rows = _sec_table_rows([
        ("沪深300回撤超50%占比", "%", dd50, {"dp": 2, "pp": True, "hl": True,
                                        "note_html": dd_note}),
        ("回撤超50%只数", "只", dd50_cnt, {"dp": 0, "note_html": dd_cnt_note}),
        ("有效样本数", "只", dd50_valid, {"dp": 0, "pct_na": True,
                                      "note_html": _dim("固定 300 只，剔除次新 / 停牌（样本数不展示分位）")}),
        ("恐贪指数", "分", fg_pts, {"dp": 2, "note_html": fg_note}),
        ("上证指数", "点", idx_sh, {"dp": 2, "note_html": _dim("图1 叠加指数（指数日线）")}),
        ("沪深300", "点", idx_hs, {"dp": 2, "note_html": _dim("图5 叠加指数")}),
    ], "#ff5b52")

    # __CONTINUE2__

    # ================= 各角度读数 =================
    def _f0(v: float | None) -> str:
        return "—" if v is None else f"{v:,.0f}"

    def _f1(v: float | None) -> str:
        return "—" if v is None else f"{v:.1f}"

    # ① 量能
    p1: list[str] = []
    if amt_last is not None:
        seg = f'全A成交额 <b>{amt_last:.2f} 万亿元</b>'
        if amt_d1 is not None:
            seg += f'，较前日 {_signed(amt_d1, 2)} 万亿'
        if below_ma is not None:
            if below_ma < 0:
                if amt_streak:
                    seg += (f'，已连续 <b>{amt_streak} 个交易日</b>低于 20 日均线'
                            f'（{ma_last:.2f} 万亿，低 <b>{abs(below_ma):.1f}%</b>）')
                else:
                    seg += (f'，低于 20 日均线（{ma_last:.2f} 万亿，'
                            f'低 <b>{abs(below_ma):.1f}%</b>）')
            else:
                seg += f'，高于 20 日均线（{ma_last:.2f} 万亿，高 <b>{below_ma:.1f}%</b>）'
        p1.append(seg)
    if turn_last is not None:
        seg = f'自由流通换手率 <b>{turn_last:.2f}%</b>'
        td1 = _deltas(turn)[0]
        if td1 is not None:
            seg += f'（较前日 {_signed(td1, 2)} pp）'
        seg += (f'，近3年分位 <b>{_ptxt(_window_pct(turn, 36))}</b>、'
                f'近5年 <b>{_ptxt(_window_pct(turn, 60))}</b>')
        p1.append(seg)
    if conc_last is not None:
        seg = f'成交集中度前5% 为 <b>{conc_last:.2f}%</b>（前5%成交额占比）'
        if conc_d1 is not None:
            seg += f'，前日 {_signed(conc_d1, 2)} pp'
        p1.append(seg)
    read1 = f'<b>读数：{tag1}。</b>' + '；'.join(p1) + ('。' if p1 else '')

    # ② 杠杆资金
    if margin_streak_dn > 0:
        lead2 = '杠杆资金连续回落'
    elif margin_streak_up > 0:
        lead2 = '杠杆资金连续回升'
    else:
        lead2 = '杠杆资金'
    mflow_last = _last_val(mflow)
    mbuy_last = _last_val(mbuy)
    fin_last = _last_val(fin_pct)
    mg_last = _last_val(mg_ratio)
    p2: list[str] = []
    if margin_last is not None:
        seg = f'两融余额 <b>{margin_last:,.2f} 亿元</b>'
        if margin_d1 is not None:
            seg += f'，较前日 <b>{_signed(margin_d1, 2)} 亿</b>'
        if margin_streak_dn > 0:
            seg += f'，已连续 <b>{margin_streak_dn} 个交易日</b>回落'
        elif margin_streak_up > 0:
            seg += f'，已连续 <b>{margin_streak_up} 个交易日</b>回升'
        if margin_d20 is not None:
            seg += f'（20 日 {_signed(margin_d20, 2)} 亿）'
        p2.append(seg)
    if mflow_last is not None:
        flow_txt = "净流出" if mflow_last < 0 else ("净流入" if mflow_last > 0 else "持平")
        p2.append(f'当日新增两融余额 <b>{_signed(mflow_last, 2)} 亿</b>（{flow_txt}）')
    if mbuy_last is not None:
        seg = f'融资买入额 <b>{mbuy_last:,.2f} 亿</b>'
        mbd1 = _deltas(mbuy)[0]
        if mbd1 is not None:
            seg += f'（较前日 {_signed(mbd1, 2)} 亿）'
        if fin_last is not None:
            seg += (f'，融资买入额占比 <b>{fin_last:.2f}%</b>'
                    f'（近3年分位 {_ptxt(_window_pct(fin_pct, 36))}、'
                    f'近5年 {_ptxt(_window_pct(fin_pct, 60))}）')
        p2.append(seg)
    elif fin_last is not None:
        p2.append(f'融资买入额占比 <b>{fin_last:.2f}%</b>'
                  f'（近3年分位 {_ptxt(_window_pct(fin_pct, 36))}、'
                  f'近5年 {_ptxt(_window_pct(fin_pct, 60))}）')
    if collat_last is not None:
        seg = f'平均维持担保比例 <b>{collat_last:.2f}%</b>'
        cd1 = _deltas(collat)[0]
        if cd1 is not None:
            seg += f'（较前日 {_signed(cd1, 2)} pp）'
        if collat_last >= 240:
            seg += f'，高于 240% 警戒线 <b>{collat_last - 240:.2f} pp</b>'
        else:
            seg += f'，低于 240% 警戒线 <b>{240 - collat_last:.2f} pp</b>'
        if mg_last is not None:
            seg += f'，融资保证金比例维持 <b>{mg_last:g}%</b>'
        p2.append(seg)
    read2 = f'<b>读数：{lead2}。</b>' + '；'.join(p2) + ('。' if p2 else '')

    # ③ 市场宽度
    lead3 = {"below": "宽度偏弱", "above": "宽度偏强", "mixed": "宽度分化"}.get(ma_side or "", "市场宽度")
    if nl_nh_ratio is not None:
        lead3 += ("，新低明显多于新高" if nl_nh_ratio > 1
                  else "，新高多于新低" if nl_nh_ratio < 1 else "，新高新低持平")
    p3: list[str] = []
    if up_last is not None and down_last is not None:
        seg = (f'上涨 <b>{up_last:,.0f} 家</b> / 下跌 <b>{down_last:,.0f} 家</b>'
               f'（涨跌比 <b>{_fmt(up_down_ratio, 2)}</b>，'
               f'下跌占比 <b>{_f1(down_share)}%</b>）')
        p3.append(seg)
    if nh20_last is not None or nl20_last is not None:
        seg = (f'20 日新高 <b>{_f0(nh20_last)} 家</b> vs 20 日新低 '
               f'<b>{_f0(nl20_last)} 家</b>')
        if nl_nh_ratio is not None:
            seg += f'（新低为新高 <b>{nl_nh_ratio:.1f} 倍</b>）'
        if nh60 and nh120 and nl60 and nl120:
            seg += (f'，60/120 日新高 {_f0(_last_val(nh60))}/{_f0(_last_val(nh120))} 家，'
                    f'新低 {_f0(_last_val(nl60))}/{_f0(_last_val(nl120))} 家')
        p3.append(seg)
    if p_known:
        seg = (f'5/20/60 日均线上方占比 <b>{_f1(_last_val(p5))}% / '
               f'{_f1(_last_val(p20))}% / {_f1(_last_val(p60))}%</b>')
        seg += {"below": '，均低于 50% 分界线', "above": '，均高于 50% 分界线',
                "mixed": '，低于与高于 50% 分界线并存'}[ma_side or "mixed"]
        if c5 and c20 and c60:
            seg += (f'，对应家数 {_f0(_last_val(c5))} / {_f0(_last_val(c20))} / '
                    f'{_f0(_last_val(c60))} 家')
        p3.append(seg)
    read3 = f'<b>读数：{lead3}。</b>' + '；'.join(p3) + ('。' if p3 else '')

    # ④ 出清与情绪
    dd_p3 = _window_pct(dd50, 36)
    dd_p5 = _window_pct(dd50, 60)
    if dd_last is None:
        lead4 = '出清与情绪暂无数据'
    elif dd_last > 20:
        if fg_d1 is not None and fg_d1 > 0:
            lead4 = '出清高位、情绪边际回升'
        elif fg_d1 is not None and fg_d1 < 0:
            lead4 = '出清高位、情绪走弱'
        else:
            lead4 = '出清高位'
    else:
        lead4 = '出清温和'
    p4: list[str] = []
    if dd_last is not None:
        seg = f'沪深300 回撤超50%占比 <b>{dd_last:.2f}%</b>'
        if _last_val(dd50_cnt) is not None and _last_val(dd50_valid) is not None:
            seg += f'（{_last_val(dd50_cnt):,.0f}/{_last_val(dd50_valid):,.0f} 只）'
        if dd_d1 is not None:
            seg += f'，较前日 <b>{_signed(dd_d1, 2, pp=True)}</b>'
        if dd_streak > 0:
            seg += f'，已连续 <b>{dd_streak} 个交易日</b>上升'
        seg += ('，高于 ' if dd_last > 20 else '，低于 ') + '<b>20% 阈值线</b>'
        seg += (f'，近3年 / 近5年分位 <b>{_ptxt(dd_p3)} / {_ptxt(dd_p5)}</b>'
                f'（{("区间高位" if (dd_p3 or {}).get("pct", 0) >= 80 else "区间低位" if (dd_p3 or {}).get("pct", 100) <= 20 else "区间中位")}）')
        p4.append(seg)
    if fg_cur is not None:
        cur_lab = fg_mood["label"] if fg_mood else "—"
        prev_lab = fg_prev_mood["label"] if fg_prev_mood else "—"
        seg = f'恐贪指数 <b>{fg_cur:.2f}</b>（{cur_lab}）'
        if fg_d1 is not None:
            seg += f'，较前日 <b>{_signed(fg_d1, 2)}</b>'
        if fg_prev is not None:
            if fg_prev_mood and fg_mood and fg_prev_mood["label"] != fg_mood["label"]:
                move = "回升至" if fg_mood["lo"] > fg_prev_mood["lo"] else "回落至"
                seg += f'，由前值 {fg_prev:.2f}（{prev_lab}）{move}{cur_lab}区间'
            else:
                seg += f'，前值 {fg_prev:.2f}（{prev_lab}）'
        if fg_d5 is not None or fg_d20 is not None:
            seg += f'，5 日 {_signed(fg_d5, 2)}、20 日 {_signed(fg_d20, 2)}'
        p4.append(seg)
    if idx_sh:
        sh_d1, _sh_d5, sh_d20 = _deltas(idx_sh)
        sh_last = _last_val(idx_sh)
        assert sh_last is not None
        seg = f'上证指数 <b>{sh_last:,.2f}</b>（{_last_date(idx_sh)}；日 {_signed(sh_d1, 2)}'
        if sh_d1 is not None and len(idx_sh) > 1 and idx_sh[-2][1]:
            seg += f' / {_signed(sh_d1 / idx_sh[-2][1] * 100, 2)}%'
        if sh_d20 is not None:
            seg += f'，20 日 {_signed(sh_d20, 2)}'
        seg += '）'
        p4.append(seg)
    if idx_hs:
        hs_d1, _hs_d5, _hs_d20 = _deltas(idx_hs)
        hs_last = _last_val(idx_hs)
        assert hs_last is not None
        seg = f'沪深300 <b>{hs_last:,.2f}</b>（{_last_date(idx_hs)}；日 {_signed(hs_d1, 2)}'
        if hs_d1 is not None and len(idx_hs) > 1 and idx_hs[-2][1]:
            seg += f' / {_signed(hs_d1 / idx_hs[-2][1] * 100, 2)}%'
        seg += '）'
        p4.append(seg)
    read4 = f'<b>读数：{lead4}。</b>' + '；'.join(p4) + ('。' if p4 else '')

    # ⑤ 期指定价
    if fut_rows_data and net_sum is not None:
        nets_all = [r["net"] for r in fut_rows_data if r["net"] is not None]
        if nets_all and all(v < 0 for v in nets_all) and all_discount:
            lead5 = '四品种全面净空、全部贴水'
        elif nets_all and all(v > 0 for v in nets_all) and all_premium:
            lead5 = '四品种全面净多、全部升水'
        else:
            lead5 = '期指持仓与基差分化'
        deep_code = (max(fut_rows_data,
                         key=lambda r: r["basis_rate"] if r["basis_rate"] is not None else -9e9)["code"]
                     if basis_rates else "")
        seg5 = [f'净仓位合计 <b>{net_sum:,.0f} 手</b>']
        if net_d1 is not None:
            if net_d1 < 0:
                seg5[0] += (f'（较前日净空扩大 <b>{abs(net_d1):,.0f} 手</b>，'
                            f'5 日 {_signed(net_d5, 0)} 手）')
            else:
                seg5[0] += (f'（较前日净多增加 <b>{net_d1:,.0f} 手</b>，'
                            f'5 日 {_signed(net_d5, 0)} 手）')
        if net_d20 is not None:
            seg5[0] += (f'，20 日 <b>{_signed(net_d20, 0)} 手</b>'
                        + ('（净空扩大）' if net_d20 < 0 else '（净多增加）'))
        if ratio_vals:
            seg5.append(f'多空比 {min(ratio_vals):.2f}–{max(ratio_vals):.2f}')
        if basis_rates:
            sign_word = ("基差全部为正（基准指数 − 期指结算价，正 = 贴水），"
                         if all_discount else
                         "基差全部为负（基准指数 − 期指结算价，负 = 升水），"
                         if all_premium else "基差正负互现（基准指数 − 期指结算价），")
            seg5.append(f'{sign_word}基差率 <b>{min(basis_rates):.2f}%–{max(basis_rates):.2f}%</b>'
                        + (f'（{deep_code} 贴水最深）' if all_discount and deep_code else ''))
        read5 = f'<b>读数：{lead5}。</b>' + '，'.join(seg5[:2]) + (
            '；' + seg5[0] if False else '')
        read5 = f'<b>读数：{lead5}。</b>' + '；'.join(seg5) + '。'
    else:
        read5 = '<b>读数：暂无股指期货持仓数据。</b>'

    # ================= 各角度脚注 =================
    foot1 = ''
    if None not in turn_q and turn_last is not None:
        foot1 += (f'换手率近3年 10/50/90 分位：{turn_q[0]:.2f}% / {turn_q[1]:.2f}% / '
                  f'{turn_q[2]:.2f}%（当前 {turn_last:.2f}%，分位 '
                  f'{_ptxt(_window_pct(turn, 36))}）；')
    foot1 += ('全A成交额 20 日均线为滚动基准线（原图1 金色线）；3 / 5 年分位均按截至最新数据日的'
              '自然日回溯窗口计算（3 年样本约 720 天、5 年约 1210 天），窗口样本不足按已有样本'
              '计算并标 *（悬停可见样本天数与起点）。')

    foot2 = ''
    if None not in fin_q and fin_last is not None:
        foot2 += (f'融资买入额占比断点（2023-08-28）后近3年 10/50/90 分位：'
                  f'{fin_q[0]:.2f}% / {fin_q[1]:.2f}% / {fin_q[2]:.2f}%'
                  f'（当前 {fin_last:.2f}%，分位 {_ptxt(_window_pct(fin_pct, 36))}）；')
    foot2 += (f'融资保证金比例 2026-11-30 起为 {mg_last:g}%' if mg_last is not None
              else '融资保证金比例为政策阶梯常量')
    foot2 += '（政策阶梯常量，不展示分位）；两融数据按各自最新有效交易日展示，数据日可能不同步。'

    nh_first = nl_first = ''
    if nh20:
        nh_first = f'自 {nh20[0][0]} 起（{len(nh20)} 天）'
    if p5:
        nl_first = f'自 {p5[0][0]} 起（{len(p5)} 天）'
    foot3 = ('20/60/120 日新高（新低）与原图1（图2）一致，区间 90/50 分位线与当前分位在原图查看；'
             '均线占比 = 均线上方家数 ÷ 全A家数，50% 为原图3 分界线。'
             + (f'新高/新低序列{nh_first}，' if nh_first else '')
             + (f'均线占比/家数{nl_first}：' if nl_first else '')
             + '窗口样本不足按已有样本计算并标 *（悬停可见样本天数与起点）。')

    mood_lines = " / ".join(
        f'<span style="color:{m["color"]}">{m["lo"]}–{m["hi"]} {m["label"]}</span>'
        for m in FEAR_GREED_MOODS)
    foot4 = (f'恐贪指数五档：{mood_lines}；回撤有效样本固定为 300 只沪深300 成分中剔除次新 / '
             '停牌后的可计算只数')
    if fg_pts:
        foot4 += f'；恐贪指数 {fg_pts[0][0]} 起（{len(fg_pts)} 条），3 / 5 年窗口按自然日回溯计算（不足标 *）。'
    else:
        foot4 += '。'

    if fut_rows_data and any(r["net"] is not None for r in fut_rows_data):
        pct_bits = " / ".join(
            f'{r["code"]} {_ptxt({"pct": r["net_pct"]} if r["net_pct"] is not None else None)}'
            for r in fut_rows_data)
        foot5 = ('基差 = 基准指数 − 期指结算价（正 = 期货贴水），基差率 = 基差 ÷ 基准指数；'
                 '多空比 = 多单量 ÷ 空单量；净仓位为负表示净空。'
                 f'四品种净仓位分位（按各主力合约上市以来样本）：{pct_bits}。'
                 '多单量 / 空单量与结算价、基准指数可在原「股指期货」Tab 查看（当前主力单合约 / 滚动主力可切）。')
    else:
        foot5 = '暂无股指期货持仓数据，相关读数与分位留空。'

    # __CONTINUE3__

    # ================= 组装 =================
    sections = [
        {"no": "①", "accent": "#5b9bff", "title": "量能：成交额、换手率与参与度",
         "main_title": "量能", "subtitle": "成交额、换手率与参与度",
         "sub": "观察成交是否放大、市场活跃度处于区间什么位置",
         "map": "对应原图：市场成交与两融 图1 / 图2（参与投资者数）/ 图5",
         "read_html": read1, "columns": cols, "rows": sec1_rows, "foot_html": foot1},
        {"no": "②", "accent": "#f5b85c", "title": "杠杆资金：余额、融资买入与担保",
         "main_title": "杠杆资金", "subtitle": "余额、融资买入与担保",
         "sub": "观察两融杠杆是在加还是在减、融资买入强度与风险缓冲",
         "map": "对应原图：市场成交与两融 图2 / 图3 / 图4 / 图6",
         "read_html": read2, "columns": cols, "rows": sec2_rows, "foot_html": foot2},
        {"no": "③", "accent": "#35c98b", "title": "市场宽度：涨跌、新高新低与均线位置",
         "main_title": "市场宽度", "subtitle": "涨跌、新高新低与均线位置",
         "sub": "观察上涨/下跌的扩散程度、创新高与新低的相对强弱、多少股票在均线上方",
         "map": ("对应原图：市场宽度与出清度 图1（新高）/ 图2（新低）/ 图3（均线比例）/ "
                 "图4（均线家数）· 市场成交与两融 图1（涨跌家数）"),
         "read_html": read3, "columns": cols, "rows": sec3_rows, "foot_html": foot3},
        {"no": "④", "accent": "#ff5b52", "title": "出清与情绪：回撤出清程度、恐贪指数与指数位置",
         "main_title": "出清与情绪", "subtitle": "回撤出清程度、恐贪指数与指数位置",
         "sub": "观察市场是否进入深度出清区间、情绪冷热及其边际变化",
         "map": ("对应原图：市场宽度与出清度 图5（回撤占比）/ 图1（恐贪指数、上证指数）"
                 "· 沪深300 叠加指数"),
         "read_html": read4, "columns": cols, "rows": sec4_rows, "foot_html": foot4},
    ]
    futures_section = {
        "no": "⑤", "accent": "#c084fc", "title": "期指定价：净仓位、基差与多空比",
        "main_title": "期指定价", "subtitle": "净仓位、基差与多空比",
        "sub": "观察衍生品端的多空持仓变化与期货贴水/升水幅度",
        "map": "对应原图：股指期货 图1–图4（IF / IH / IC / IM，当前主力单合约口径）",
        "read_html": read5, "rows": fut_rows_data, "foot_html": foot5,
        "columns": ["13%", "10%", "12%", "10%", "8.5%", "8.5%", "8.5%", "7.5%", "12%", "10%"],
    }

    index_strip = _build_index_strip(risk_premium_df, index_df)
    a_date = index_strip["dates"]["a_share"]
    o_date = index_strip["dates"]["overseas"]
    amt_date = _last_date(amt)
    margin_date = _last_date(margin_bal)
    breadth_date = _last_date(nh20) or _last_date(p20) or _last_date(dd50)
    fut_date = fut_latest_date
    fg_date = _last_date(fg_pts)
    sh_date = _last_date(idx_sh)
    hs_date = _last_date(idx_hs)

    def _d_or_dash(day: str) -> str:
        return day or "—"

    tb_txt = (f'成交 / 宽度 {amt_date}' if amt_date and amt_date == breadth_date
              else f'成交 {_d_or_dash(amt_date)}、宽度 {_d_or_dash(breadth_date)}')
    caliber_html = (
        "<b>固定最新快照</b>：上方指数条：上证 / 沪深300 / 科创50 / 创业板指 / 中证红利 / "
        f"纳斯达克100 取 <code>trade_risk_premium_raw.close</code>（{_d_or_dash(a_date)} 收盘；"
        "该表含中证红利与纳斯达克100 点位，上证 / 沪深300 与指数日线一致），"
        "美元指数（990002）/ COMEX黄金（990001）取 <code>index_observation</code> 指数日线"
        f"（{_d_or_dash(o_date)} 收盘），最新涨幅 = 最新收盘 ÷ 前一有效交易日 − 1、"
        "近一周 = 最新收盘 ÷ 5 个交易日前 − 1、近一个月 = 最新收盘 ÷ 20 个交易日前 − 1；"
        f"下方指标取各指标最新有效值（两融 {_d_or_dash(margin_date)}、{tb_txt}、"
        f"期指 {_d_or_dash(fut_date)}、恐贪 {_d_or_dash(fg_date)}），不随顶部日期区间变化；"
        f"④ 中叠加的上证指数 / 沪深300 取原图数据日（{_d_or_dash(sh_date)} / "
        f"{_d_or_dash(hs_date)}），与指数条 {_d_or_dash(a_date)} 收盘可能存在数据日差异；"
        "<b>较前日 / 较5日 / 较20日</b> = 最新值 − N 个交易日前有效值（各序列独立取数）；"
        "<b>近3年 / 近5年分位</b> = 最新值在截至最新日期的近 3 年 / 近 5 年样本"
        "（约 720 / 1210 个交易日，自然日回溯含端点）中的中位秩百分位 "
        "<code>(低于天数 + 0.5 × 等于天数) ÷ 样本天数 × 100</code>；"
        "窗口不足 700（3年）/ 1180（5年）天时按已有样本计算并标 "
        '<sup class="gl-short">*</sup>（悬停可看样本天数与起点）；'
        "股指期货按当前主力单合约，净仓位分位按合约上市以来样本。"
    )

    hl_names = "、".join(f"<b>{n}</b>" for n in GLANCE_FOCUS_NAMES)
    strip_hl = "、".join(index_strip["highlight_names"]) or "—"
    color_html = (
        "变化列按 A 股习惯 <b>红涨绿跌</b>（百分点变动标注 <code>pp</code>）；"
        '<b><span class="gl-hl-star">★</span> 金色高亮行 = 重点观察指标</b>'
        f"（{hl_names}）；指数表现卡片金色高亮行 = {strip_hl}；"
        "分位条颜色仅表示最新值在近 3 年区间中的位置（青 ≤20% / 蓝 20–80% / 金 ≥80%），"
        "<b>不代表好坏判断</b>；“读数”均为对当前数据的客观描述，不构成投资建议；"
        "恐贪五档、均线 50%、回撤 20%、担保 240% 阈值沿用原图。"
    )

    org_html = (
        '<b>按“观察市场交易变化”的角度重组，而非按原 Tab/图表顺序平铺</b>：'
        "① <b>量能</b>（成交额及其 20 日均线、换手率、成交集中度、参与交易投资者数）"
        "观察成交是否放大、活跃度处于区间什么位置；"
        "② <b>杠杆资金</b>（两融余额、当日新增、融资买入额及占比、维持担保比例、"
        "融资余额占流通市值比、保证金比例）观察杠杆是加是减、融资买入强度与风险缓冲；"
        "③ <b>市场宽度</b>（涨跌家数、20/60/120 日新高与新低、5/20/60 日均线上方占比与家数）"
        "观察涨跌扩散、新高新低强弱、均线位置；"
        "④ <b>出清与情绪</b>（沪深300 回撤超50%占比及只数、有效样本、恐贪指数、"
        "上证指数 / 沪深300）观察深度出清与情绪冷热边际变化；"
        "⑤ <b>期指定价</b>（IF/IH/IC/IM 净仓位、基差率、多空比）观察衍生品多空持仓与贴水变化。"
    )
    impl_html = (
        "仅新增只读汇总接口 <code>/api/dashboard/glance</code> 与前端「市场速览」Tab："
        "后端复用现有 3 个 builder 的序列（最新值 + 前 1/5/20 个交易日值 + 近3年/近5年分位）"
        "组装为 5 个观察角度，不改采集、存储与原图；「市场速览」置顶并设为默认 Tab，"
        "隐藏顶部日期区间工具栏；原 3 个 Tab 顺序与内容不变，完整图表仍在原 Tab 查看；"
        "速览为固定最新快照，不随日期区间变化。"
    )

    notes = [
        {"no": "组织", "html": org_html},
        {"no": "口径", "html": caliber_html},
        {"no": "颜色", "html": color_html},
        {"no": "实现", "html": impl_html},
    ]
    return {
        "index_strip": index_strip,
        "focus_names": list(GLANCE_FOCUS_NAMES),
        "cards": cards,
        "sections": sections,
        "futures": futures_section,
        "notes": notes,
        "updated": {
            "index": a_date, "trade": amt_date, "margin": margin_date,
            "breadth": breadth_date, "futures": fut_date, "fear_greed": fg_date,
        },
    }
