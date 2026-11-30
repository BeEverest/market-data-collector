"""小程序专用轻量接口的输出裁剪层。

设计原则：
- 只读裁剪，不重新计算任何指标：数据全部来自 api_dashboard() / api_status()，
  保证小程序与 Web 看板同口径、同数据源、同一份 ADS 快照。
- 首屏只传元数据（几 KB），单图按需拉取，避免把 305 KB 全量塞进 setData。
- 不在这里访问数据库，也不做缓存——复用 web_app 已有的 _DASH_CACHE / ADS 快照。
"""

from __future__ import annotations

import json

# 分组展示顺序与中文名，与 Web 看板 Tab 一致
GROUPS = [
    ("macro", "国内宏观"),
    ("etf", "ETF 维度"),
    ("trade", "日度交易"),
    ("valuation", "估值分析"),
    ("macro_us", "美国宏观"),
]

# 列表页每张图保留的元数据字段（不含 series / index_data）
_META_FIELDS = ("id", "title", "note", "dim", "wide", "layout", "period",
                "etf_count", "index_code", "index_name")

# 详情页单图保留的字段（去掉标题等已经在列表里有的，减小体积）
_CHART_FIELDS = ("id", "title", "note", "y_axes", "series", "layout",
                 "index_code", "index_name", "index_data", "period", "codes")


def _pick(obj: dict, fields) -> dict:
    return {k: obj[k] for k in fields if k in obj}


def summary(status: dict, dashboard: dict | None = None) -> dict:
    """首页：四类资产行数 + 最近交易日 + 数据生成时间（目标 < 2 KB）。"""
    out = {
        "etf_rows": int(status.get("etf_rows") or 0),
        "etf_codes": int(status.get("etf_codes") or 0),
        "index_rows": int(status.get("index_rows") or 0),
        "index_codes": int(status.get("index_codes") or 0),
        "macro_rows": int(status.get("macro_rows") or 0),
        "macro_indicators": int(status.get("macro_indicators") or 0),
        "trade_rows": int(status.get("trade_rows") or 0),
        "last_trade_date": status.get("last_trade_date") or "",
        "server_time": status.get("server_time") or "",
    }
    if dashboard:
        out["generated_at"] = dashboard.get("generated_at", "")
        out["etf_period"] = dashboard.get("etf_period", "day")
        out["months"] = dashboard.get("months", 12)
        val = dashboard.get("valuation") or {}
        out["valuation_date"] = (val.get("summary") or {}).get("date", "")
    return out


def meta(dashboard: dict) -> dict:
    """列表页：5 组 × 全部图表的元数据 + 缩略走势（目标 < 12 KB）。"""
    groups = []
    index = {}
    for key, name in GROUPS:
        charts = (dashboard.get(key) or {}).get("charts") or []
        items = []
        for chart in charts:
            item = _pick(chart, _META_FIELDS)
            # 缩略走势：每图等距取最多 34 点，列表页画迷你折线用
            primary = (chart.get("series") or [None])[0]
            data = (primary or {}).get("data") or []
            stride = max(1, len(data) // 34)
            item["spark"] = [{"d": p[0], "v": p[1]} for p in data[::stride][:34]
                             if isinstance(p, (list, tuple)) and len(p) >= 2]
            items.append(item)
            index[chart["id"]] = {"group": key, "group_name": name}
        groups.append({
            "key": key,
            "name": name,
            "count": len(items),
            "charts": items,
        })
    return {
        "generated_at": dashboard.get("generated_at", ""),
        "etf_period": dashboard.get("etf_period", "day"),
        "groups": groups,
        "index": index,
        "total": len(index),
    }


def chart(dashboard: dict, chart_id: str) -> dict | None:
    """详情页：单图完整序列。找不到返回 None，由路由转 404。"""
    for key, _ in GROUPS:
        for c in (dashboard.get(key) or {}).get("charts") or []:
            if c.get("id") == chart_id:
                out = _pick(c, _CHART_FIELDS)
                out["group"] = key
                out["generated_at"] = dashboard.get("generated_at", "")
                return out
    return None


def valuation(dashboard: dict) -> dict:
    """估值快照：只取 summary 与通道，不含 4601 天全历史序列。"""
    val = dashboard.get("valuation") or {}
    s = dict(val.get("summary") or {})
    s["generated_at"] = dashboard.get("generated_at", "")
    charts = []
    for c in val.get("charts") or []:
        # 均值通道图只传 200 个降采样点，避免小程序 canvas 掉帧
        item = _pick(c, ("id", "title", "note", "y_axes"))
        primary = (c.get("series") or [None])[0]
        data = (primary or {}).get("data") or []
        stride = max(1, len(data) // 200)
        item["series"] = [{"name": primary.get("name", "") if primary else "",
                           "data": [list(p) for p in data[::stride][:200]
                                    if isinstance(p, (list, tuple)) and len(p) >= 2]}]
        charts.append(item)
    return {"summary": s, "charts": charts, "total_days": val.get("total_days", 0)}


def compact_json(payload: dict) -> str:
    """统一序列化：中文不转义，去掉多余空格。"""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
