"""融资回报：将 ``00_数据导入模板`` 长表透视成 5 张展示表 + 计算列。

唯一事实源是 ``financing_return_observation``（年份 × 指标分类 × 指标名称）。
本模块只做纯计算与校验，不读写数据库：

- ``TABLES``：五张表的列定义与 Excel 表头顺序（回购明细与回购用途合并为「回购及用途」表）。
  页签命名去掉序号与 ``市场总量_`` 前缀；
- 计算列（只读派生）：
    - 融资规模 = IPO募资 + 定增募资
    - 回报规模 = 分红总额 + 注销式回购
    - 净流入 = 分红总额 + 注销式回购 - (IPO募资 + 定增募资 + 大股东减持规模 + 股权激励等回购)
- ``market_total`` 的列定义含上述三个计算列，其它表保持 Excel 列不变；
- 校验增删改入参：只允许编辑 base 列，百分比限制 0–100。
"""
from __future__ import annotations

import math
import re
from typing import Any

_YEAR_RE = re.compile(r"^(\d{4})(\*?)$")

# 模板 16 项指标的年度内固定顺序（与 financing_importer.INDICATOR_ORDER 一致）
INDICATOR_SORT_ORDER = {
    "IPO家数": 1,
    "IPO募资": 2,
    "定增家次": 3,
    "定增募资": 4,
    "定增占股权融资": 5,
    "分红公司数": 6,
    "分红总额": 7,
    "分红覆盖率": 8,
    "回购公司数": 9,
    "回购金额": 10,
    "回购覆盖率": 11,
    "股权激励等": 12,
    "股权激励占比": 13,
    "注销式": 14,
    "注销占比": 15,
    "A股公司总数": 16,
    "减持规模": 17,
    "减持占股权融资": 18,
}


def _base(key: str, label: str, category: str, indicator: str, unit: str,
          *, scale: bool = False, accent: bool = False) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "kind": "base",
        "category": category,
        "indicator": indicator,
        "unit": unit,
        "scale": scale,
        "accent": accent,
        "editable": True,
        "sort_order": INDICATOR_SORT_ORDER[indicator],
    }


def _calc(key: str, label: str, parts: tuple[tuple[str, str], ...],
          formula: str) -> dict[str, Any]:
    return {
        "key": key,
        "label": label,
        "kind": "calc",
        "parts": parts,
        "formula": formula,
        "tooltip": formula,
        "unit": "亿元",
        "scale": False,
        "editable": False,
        "sort_order": 0,
    }


def _calc_net(key: str, label: str, formula: str) -> dict[str, Any]:
    """净流入计算列：分红总额 + 注销式回购 - (IPO募资 + 定增募资 + 大股东减持 + 股权激励等回购)。"""
    return {
        "key": key,
        "label": label,
        "kind": "calc",
        "parts": (
            (1, "分红", "分红总额"),
            (1, "回购及用途", "注销式"),
            (-1, "IPO", "IPO募资"),
            (-1, "定增", "定增募资"),
            (-1, "减持", "减持规模"),
            (-1, "回购及用途", "股权激励等"),
        ),
        "formula": formula,
        "tooltip": formula,
        "unit": "亿元",
        "scale": False,
        "editable": False,
        "sort_order": 0,
    }


def _calc_yoy(key: str, label: str, category: str, indicator: str,
              formula: str) -> dict[str, Any]:
    """同比% 计算列：按相邻年度同指标自动计算（初步值/半年度不计算）。"""
    return {
        "key": key,
        "label": label,
        "kind": "calc",
        "yoy": (category, indicator),
        "formula": formula,
        "tooltip": formula,
        "unit": "%",
        "scale": False,
        "editable": False,
        "sort_order": 0,
    }


def _note(key: str, label: str, category: str, indicator: str) -> dict[str, Any]:
    """口径备注只读文本列：取该指标记录的 caliber_note。"""
    return {
        "key": key,
        "label": label,
        "kind": "note",
        "note": (category, indicator),
        "unit": "",
        "scale": False,
        "editable": False,
        "sort_order": 0,
    }


TABLES: tuple[dict[str, Any], ...] = (
    {
        "id": "market_total",
        "label": "市场总量",
        "title": "A股IPO·定增·分红·回购 近10年合并主表（含2026年截至目前）",
        "columns": (
            _base("ipo_count", "IPO家数", "IPO", "IPO家数", "家"),
            _base("ipo_amount", "IPO募资(亿)", "IPO", "IPO募资", "亿元", scale=True),
            _base("placement_count", "定增家次", "定增", "定增家次", "家次"),
            _base("placement_amount", "定增募资(亿)", "定增", "定增募资", "亿元", scale=True),
            _base("placement_share", "定增占股权融资%", "定增", "定增占股权融资", "%"),
            _base("dividend_count", "分红公司数", "分红", "分红公司数", "家"),
            _base("dividend_total", "分红总额(亿)", "分红", "分红总额", "亿元", scale=True),
            _base("dividend_coverage", "分红覆盖率%", "分红", "分红覆盖率", "%"),
            _base("buyback_count", "回购公司数", "回购及用途", "回购公司数", "家"),
            _base("buyback_amount", "回购金额(亿)", "回购及用途", "回购金额", "亿元", scale=True),
            _base("buyback_coverage", "回购覆盖率%", "回购及用途", "回购覆盖率", "%"),
            _base("reduction_amount", "大股东减持(亿)", "减持", "减持规模", "亿元", scale=True),
            _calc("financing_scale", "融资规模(亿)",
                  (("IPO", "IPO募资"), ("定增", "定增募资")),
                  "融资规模 = IPO募资 + 定增募资（自动计算，不可直接编辑）"),
            _calc("return_scale", "回报规模(亿)",
                  (("分红", "分红总额"), ("回购及用途", "注销式")),
                  "回报规模 = 分红总额 + 注销式回购（自动计算，不可直接编辑）"),
            _calc_net("net_inflow", "净流入(亿)",
                      "净流入 = 分红总额 + 注销式回购 - (IPO募资 + 定增募资 + 大股东减持规模 + 股权激励等回购)"
                      "（自动计算，不可直接编辑；正值红色、负值绿色）"),
        ),
    },
    {
        "id": "placement_detail",
        "label": "定增明细",
        "title": "定增数量与规模明细",
        "columns": (
            _base("placement_count", "定增家次", "定增", "定增家次", "家次"),
            _base("placement_amount", "定增募资(亿)", "定增", "定增募资", "亿元", scale=True),
            _base("ipo_amount", "IPO募资(亿)", "IPO", "IPO募资", "亿元", scale=True),
            _base("placement_share", "定增占股权融资%", "定增", "定增占股权融资", "%"),
        ),
    },
    {
        "id": "dividend_detail",
        "label": "分红明细",
        "title": "现金分红数量与规模明细",
        "columns": (
            _base("dividend_count", "分红公司数", "分红", "分红公司数", "家"),
            _base("dividend_total", "分红总额(亿)", "分红", "分红总额", "亿元", scale=True),
            _base("a_share_total", "A股公司总数", "分红", "A股公司总数", "家"),
            _base("dividend_coverage", "分红覆盖率%", "分红", "分红覆盖率", "%"),
        ),
    },
    {
        "id": "buyback_detail",
        "label": "回购及用途",
        "title": "股份回购及用途明细（数量、规模与用途拆分）",
        "columns": (
            _base("buyback_count", "回购公司数", "回购及用途", "回购公司数", "家"),
            _base("buyback_amount", "回购金额(亿)", "回购及用途", "回购金额", "亿元", scale=True),
            _base("a_share_total", "A股公司总数", "分红", "A股公司总数", "家"),
            _base("buyback_coverage", "回购覆盖率%", "回购及用途", "回购覆盖率", "%"),
            _base("equity_incentive_amount", "股权激励等(亿)",
                  "回购及用途", "股权激励等", "亿元"),
            _base("equity_incentive_pct", "股权激励占比%", "回购及用途", "股权激励占比", "%"),
            _base("cancelled_amount", "注销式(亿)", "回购及用途", "注销式", "亿元"),
            _base("cancelled_pct", "注销占比%", "回购及用途", "注销占比", "%",
                  accent=True),
        ),
    },
    {
        "id": "reduction_detail",
        "label": "减持明细",
        "title": "大股东减持规模明细（重要股东减持金额，单位：亿元）",
        "columns": (
            _base("reduction_amount", "大股东减持规模(亿)", "减持", "减持规模", "亿元",
                  scale=True),
            _calc_yoy("yoy_pct", "同比%", "减持", "减持规模",
                      "同比% = (本年度减持规模 - 上年度减持规模) / 上年度减持规模 × 100"
                      "（初步值/半年度与无上年数据不计算）"),
            _base("reduction_share", "减持占股权融资%", "减持", "减持占股权融资", "%"),
            _note("caliber_note", "口径备注", "减持", "减持规模"),
        ),
    },
)

TABLE_BY_ID: dict[str, dict[str, Any]] = {t["id"]: t for t in TABLES}

# ---- 数据看板 · 融资回报 5 图 ----
# 数据源同 financing_return_observation：按年度展示，纵轴自适应并给最小值下方留白。
FINANCING_CHART_SPECS: list[dict[str, Any]] = [
    {
        "id": "fin_scale_return",
        "title": "图1：融资、回报与股东减持",
        "note": "融资规模 = IPO募资 + 定增募资；回报规模 = 分红总额 + 注销式回购；股东减持规模 = 大股东减持金额（毛额）；股东减持口径：重要股东（持股5%以上股东、控股股东及一致行动人、董监高及其亲属）减持股份参考市值合计（毛额，未扣除增持），2016—2023 Wind、2024—2025 Choice/Wind、2026H1 上证报/Wind；单位亿元；纵轴自适应，最小值与横轴之间留白",
        "y_axes": [{"name": "规模 (亿元)", "position": "left"}],
        "adaptive_axis": True,
    },
    {
        "id": "fin_scale",
        "title": "图2：融资规模",
        "note": "柱：IPO募资 / 定增募资 / 股东减持规模（亿元，左轴）；线：定增占股权融资% / 减持占股权融资%（%，右轴）；股东减持口径：重要股东（持股5%以上股东、控股股东及一致行动人、董监高及其亲属）减持股份参考市值合计（毛额，未扣除增持）；纵轴自适应，最小值与横轴之间留白",
        "y_axes": [
            {"name": "规模 (亿元)", "position": "left"},
            {"name": "占比 (%)", "position": "right"},
        ],
        "adaptive_axis": True,
    },
    {
        "id": "fin_counts",
        "title": "图3：融资回报公司家数",
        "note": "IPO家数 / 定增家次 / 分红公司数 / 回购公司数；纵轴自适应，最小值与横轴之间留白",
        "y_axes": [{"name": "家数", "position": "left"}],
        "adaptive_axis": True,
    },
    {
        "id": "fin_coverage",
        "title": "图4：回报规模",
        "note": "柱：分红规模 / 回购规模（亿元，左轴）；线：分红覆盖率% / 回购覆盖率%（%，右轴）；纵轴自适应，最小值与横轴之间留白",
        "y_axes": [
            {"name": "规模 (亿元)", "position": "left"},
            {"name": "覆盖率 (%)", "position": "right"},
        ],
        "adaptive_axis": True,
    },
    {
        "id": "fin_buyback_usage",
        "title": "图5：回购用途",
        "note": "回购及用途拆分：股权激励占比% / 注销占比%；纵轴自适应，最小值与横轴之间留白",
        "y_axes": [{"name": "占比 (%)", "position": "left"}],
        "adaptive_axis": True,
    },
]


def table_metas() -> list[dict[str, str]]:
    """页签元数据（顺序即页签顺序）。"""
    return [{"id": str(t["id"]), "label": str(t["label"]), "title": str(t["title"])}
            for t in TABLES]


def year_sort_key(label: str) -> tuple[int, int]:
    """年份排序键：2026* 视作 2026 初步值，排在 2026 之后 / 2025 之前。"""
    m = _YEAR_RE.match(str(label or "").strip())
    if not m:
        return (0, 0)
    return (int(m.group(1)), 1 if m.group(2) else 0)


def validate_year_label(year: Any) -> str:
    """校验并规范化年份标签（4 位年份，可带 *）。"""
    text = str(year if year is not None else "").strip()
    if not _YEAR_RE.match(text):
        raise ValueError("年份格式应为 4 位年份（可带 *，如 2027 或 2027*）")
    return text


def parse_year_label(year_label: str) -> tuple[int, int]:
    """返回 ``(year, is_preliminary)``；调用前应已通过 ``validate_year_label``。"""
    text = validate_year_label(year_label)
    m = _YEAR_RE.match(text)
    assert m is not None
    return int(m.group(1)), (1 if m.group(2) else 0)


def _public_column(col: dict[str, Any]) -> dict[str, Any]:
    out = {k: v for k, v in col.items() if k not in ("parts", "sort_order", "yoy", "note")}
    if col["kind"] == "calc":
        out["formula"] = col["formula"]
        out["tooltip"] = col["tooltip"]
    return out


def public_columns(table_id: str) -> list[dict[str, Any]]:
    spec = TABLE_BY_ID.get(table_id)
    if not spec:
        raise ValueError("未知的表格")
    return [_public_column(c) for c in spec["columns"]]


def table_delete_targets(table_id: str) -> tuple[tuple[str, str], ...] | None:
    """删除某张表年度行时应移除的底层 ``(指标分类, 指标名称)`` 集合。

    - 明细表（定增 / 分红 / 回购及用途 / 减持）：仅返回本表展示的 base 列对应指标，
      删除只影响本 tab，不波及其它 tab 的数据；``None`` 不存在；
    - ``market_total`` 市场总量为全部指标汇总主表（且含跨分类计算列）：返回 ``None``，
      表示删除该年度全部指标（整年移除）。
    """
    spec = TABLE_BY_ID.get(table_id)
    if not spec:
        raise ValueError("未知的表格")
    if table_id == "market_total":
        return None
    pairs: list[tuple[str, str]] = []
    for col in spec["columns"]:
        if col.get("kind") != "base":
            continue
        pair = (str(col["category"]), str(col["indicator"]))
        if pair not in pairs:
            pairs.append(pair)
    return tuple(pairs)


def _column_value(cells: dict[str, Any], col: dict[str, Any]) -> float | None:
    if col["kind"] == "calc":
        total = 0.0
        has = False
        for part in col["parts"]:
            if len(part) == 3:
                sign, category, indicator = part
            else:
                sign, (category, indicator) = 1, part
            raw = cells.get(f"{category}|{indicator}")
            if raw is None or raw == "":
                continue
            try:
                n = float(raw)
            except (TypeError, ValueError):
                continue
            if not math.isfinite(n):
                continue
            total += sign * n
            has = True
        return round(total, 2) if has else None
    raw = cells.get(f"{col['category']}|{col['indicator']}")
    if raw is None or raw == "":
        return None
    try:
        n = float(raw)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def build_financing_tables(records: list[dict[str, Any]]) -> dict[str, Any]:
    """把明细记录透视为 5 张表（年份倒序，含计算列）。

    ``records`` 需含 ``year_label`` / ``indicator_category`` / ``indicator_name`` /
    ``value`` / ``is_preliminary`` / ``caliber_note`` 等字段（由 storage.read_financing_records 返回）。
    返回值：``{"tables": [{id,label,title,columns,rows}], "years": [...升序中文字符串...]}``。
    各表仅返回本表有数据的年度行（某年只在其他表有值时，本表不显示全空行）；
    ``years`` 为全部年度并集，供年份筛选下拉使用。
    """
    cells_by_year: dict[str, dict[str, Any]] = {}
    notes_by_year: dict[str, dict[str, str]] = {}
    year_nums: dict[str, int] = {}
    prelim: dict[str, bool] = {}
    for rec in records:
        year_label = str(rec.get("year_label") or "").strip()
        if not year_label:
            continue
        category = str(rec.get("indicator_category") or "").strip()
        indicator = str(rec.get("indicator_name") or "").strip()
        cell_key = f"{category}|{indicator}"
        cells_by_year.setdefault(year_label, {})[cell_key] = rec.get("value")
        note = str(rec.get("caliber_note") or "").strip()
        if note:
            notes_by_year.setdefault(year_label, {})[cell_key] = note
        if rec.get("year") is not None:
            try:
                year_nums[year_label] = int(rec["year"])
            except (TypeError, ValueError):
                pass
        if bool(rec.get("is_preliminary")):
            prelim[year_label] = True
        else:
            prelim.setdefault(year_label, False)
    years_desc = sorted(cells_by_year, key=year_sort_key, reverse=True)
    years_asc = sorted(cells_by_year, key=year_sort_key)

    def _yoy_value(year_label: str, category: str, indicator: str) -> float | None:
        """同比%：与上一年度同指标比较；初步值/半年度或无上年数据返回 None。"""
        if prelim.get(year_label) or "*" in year_label:
            return None
        cur_year = year_nums.get(year_label)
        if cur_year is None:
            m = _YEAR_RE.match(year_label)
            if not m:
                return None
            cur_year = int(m.group(1))
        prev_label = next((lab for lab, y in year_nums.items()
                           if y == cur_year - 1 and not prelim.get(lab)
                           and "*" not in lab), None)
        if prev_label is None:
            return None
        cur = _fin_num(cells_by_year.get(year_label, {}).get(f"{category}|{indicator}"))
        prev = _fin_num(cells_by_year.get(prev_label, {}).get(f"{category}|{indicator}"))
        if cur is None or prev is None or prev == 0:
            return None
        return round((cur - prev) / abs(prev) * 100.0, 1)

    tables_out: list[dict[str, Any]] = []
    for spec in TABLES:
        spec_columns: tuple[dict[str, Any], ...] = spec["columns"]
        columns = [_public_column(c) for c in spec_columns]
        rows = []
        for year_label in years_desc:
            cells = cells_by_year.get(year_label, {})
            values: dict[str, Any] = {}
            for col in spec_columns:
                key = str(col["key"])
                if col.get("yoy"):
                    category, indicator = col["yoy"]
                    values[key] = _yoy_value(year_label, str(category), str(indicator))
                elif col.get("note"):
                    category, indicator = col["note"]
                    values[key] = notes_by_year.get(year_label, {}).get(
                        f"{category}|{indicator}") or None
                else:
                    values[key] = _column_value(cells, col)
            # 本表该年度没有任何数据（如该表指标被删而其它表仍有数据）→ 不显示全空行
            if all(v is None for v in values.values()):
                continue
            rows.append({
                "year": year_label,
                "year_num": year_nums.get(year_label),
                "preliminary": bool(prelim.get(year_label) or "*" in year_label),
                "values": values,
            })
        tables_out.append({
            "id": str(spec["id"]),
            "label": str(spec["label"]),
            "title": str(spec["title"]),
            "columns": columns,
            "rows": rows,
        })
    return {"tables": tables_out, "years": years_asc}


def _fin_num(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return n if math.isfinite(n) else None


def _chart_series(name: str, key: str, rows: list[dict[str, Any]], axis: int = 0,
                  chart_type: str = "line") -> dict[str, Any]:
    return {
        "name": name,
        "type": chart_type,
        "y_axis_index": axis,
        "data": [[str(r["year"]), _fin_num((r.get("values") or {}).get(key))]
                 for r in rows],
    }


def build_financing_charts(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """把融资回报明细装配为看板 5 图（年度升序；空数据仍返回 5 张空图）。"""
    built = build_financing_tables(records)
    by_id = {t["id"]: t for t in built["tables"]}
    # 各表年份并集一致；按年份升序绘制，含初步值年份（如 2026*）原样作为横轴标签
    mt_rows = sorted(by_id["market_total"]["rows"], key=lambda r: year_sort_key(str(r["year"])))
    red_rows = sorted(by_id["reduction_detail"]["rows"], key=lambda r: year_sort_key(str(r["year"])))
    usage_rows = sorted(by_id["buyback_detail"]["rows"], key=lambda r: year_sort_key(str(r["year"])))

    def make_chart(spec_id: str, series: list[dict[str, Any]]) -> dict[str, Any]:
        spec = next(x for x in FINANCING_CHART_SPECS if x["id"] == spec_id)
        chart = {
            "id": spec["id"],
            "title": spec["title"],
            "note": spec["note"],
            "y_axes": spec["y_axes"],
            "series": [s for s in series if s["data"]],
            "adaptive_axis": True,
            "annual_axis": True,
        }
        return chart

    return [
        make_chart("fin_scale_return", [
            _chart_series("融资规模", "financing_scale", mt_rows, 0, "bar"),
            _chart_series("回报规模", "return_scale", mt_rows, 0, "bar"),
            _chart_series("股东减持规模", "reduction_amount", mt_rows, 0, "bar"),
        ]),
        make_chart("fin_scale", [
            _chart_series("IPO募资", "ipo_amount", mt_rows, 0, "bar"),
            _chart_series("定增募资", "placement_amount", mt_rows, 0, "bar"),
            _chart_series("股东减持规模", "reduction_amount", red_rows, 0, "bar"),
            _chart_series("定增占股权融资%", "placement_share", mt_rows, 1, "line"),
            _chart_series("减持占股权融资%", "reduction_share", red_rows, 1, "line"),
        ]),
        make_chart("fin_counts", [
            _chart_series("IPO家数", "ipo_count", mt_rows),
            _chart_series("定增家次", "placement_count", mt_rows),
            _chart_series("分红公司数", "dividend_count", mt_rows),
            _chart_series("回购公司数", "buyback_count", mt_rows),
        ]),
        make_chart("fin_coverage", [
            _chart_series("分红规模", "dividend_total", mt_rows, 0, "bar"),
            _chart_series("回购规模", "buyback_amount", mt_rows, 0, "bar"),
            _chart_series("分红覆盖率%", "dividend_coverage", mt_rows, 1, "line"),
            _chart_series("回购覆盖率%", "buyback_coverage", mt_rows, 1, "line"),
        ]),
        make_chart("fin_buyback_usage", [
            _chart_series("股权激励占比%", "equity_incentive_pct", usage_rows),
            _chart_series("注销占比%", "cancelled_pct", usage_rows),
        ]),
    ]


def validate_row_values(table_id: str, values: Any, *,
                        require_any: bool = False) -> list[dict[str, Any]]:
    """校验新增/编辑行的 ``values``，返回待写入的条目列表。

    仅接受该表的 base 列（计算列只读、未知列拒绝）；数值可为空（None/空串）。
    """
    spec = TABLE_BY_ID.get(table_id)
    if not spec:
        raise ValueError("未知的表格")
    if not isinstance(values, dict):
        raise ValueError("values 必须是对象")
    if not values:
        raise ValueError("未提供要更新的指标")
    spec_columns: tuple[dict[str, Any], ...] = spec["columns"]
    base_cols = {str(c["key"]): c for c in spec_columns if c["kind"] == "base"}
    unknown = [str(k) for k in values if k not in base_cols]
    if unknown:
        raise ValueError(f"不支持编辑的列：{'、'.join(unknown)}")
    entries: list[dict[str, Any]] = []
    has_value = False
    for key, raw in values.items():
        col = base_cols[str(key)]
        label = str(col["label"])
        value: float | None
        if raw is None or (isinstance(raw, str) and raw.strip() == ""):
            value = None
        else:
            if isinstance(raw, bool):
                raise ValueError(f"「{label}」必须是数字")
            try:
                value = float(raw)
            except (TypeError, ValueError):
                raise ValueError(f"「{label}」必须是数字") from None
            if not math.isfinite(value):
                raise ValueError(f"「{label}」必须是有限数字")
            if col.get("unit") == "%" and not (0 <= value <= 100):
                raise ValueError(f"「{label}」百分比应在 0–100 之间")
            has_value = True
        entries.append({
            "key": str(key),
            "category": str(col["category"]),
            "indicator_name": str(col["indicator"]),
            "value": value,
            "unit": str(col["unit"]),
            "sort_order": int(col["sort_order"]),
        })
    if require_any and not has_value:
        raise ValueError("至少填写一个指标数值")
    return entries
