"""中国证券投资基金业协会（AMAC）公募基金行业数据采集。

数据源：https://www.amac.org.cn/sjtj/datastatistics/fundindustrydata/
两个官方 JSON 接口（页面 Vue 前端同源调用，无需登录）：
  - findFundIndData：最新汇总（基金数量 / 基金规模 / 基金管理人数量）
  - findAssetStatics?year=YYYY&month=MM：指定月分类明细
    （基金数量(只) / 基金份额(亿份) / 基金净值(亿元) × 股票/混合/债券/货币/QDII/FOF/其他/合计）

本模块只负责「抓 + 解析」，返回 {指标代码: {YYYY-MM: 数值}}，不写库、不算同比环比。
历史早期（约 2018 年前）接口无数据，缺月直接跳过，绝不插值/伪造。
"""
from __future__ import annotations

import logging
import time

import requests

logger = logging.getLogger(__name__)

BASE = "https://www.amac.org.cn"
SUMMARY_URL = BASE + "/portal/front/statics/fundIndData/findFundIndData"
ASSET_URL = BASE + "/portal/front/statics/fundIndData/findAssetStatics"
PAGE_REFERER = "https://www.amac.org.cn/sjtj/datastatistics/fundindustrydata/"
HEADERS = {
    "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                   "(KHTML, like Gecko) Chrome/120.0 Safari/537.36"),
    "Referer": PAGE_REFERER,
}

# 汇总三项：代码 -> (名称, 单位, JSON 字段)
SUMMARY_FIELDS = {
    "AMAC_FUND_NUM": ("公募基金数量", "只", "fundNum"),
    "AMAC_FUND_SCALE": ("公募基金规模", "万亿元", "fundScale"),
    "AMAC_MGR_NUM": ("公募基金管理人数量", "家", "fundManagePerson"),
}

# 分类明细：JSON 字段 -> (代码后缀, 中文名)
CLASS_FIELDS = {
    "gpFund": ("STOCK", "股票基金"),
    "fixedFund": ("MIXED", "混合基金"),
    "zqFund": ("BOND", "债券基金"),
    "moneyMarketFund": ("MONEY", "货币市场基金"),
    "qdiiFund": ("QDII", "QDII基金"),
    "fundInFund": ("FOF", "基金中基金"),
    "otherFund": ("OTHER", "其他基金"),
    "totalFund": ("TOTAL", "全部基金"),
}

# 三类统计 -> (代码前缀, 单位, 中文类别名)
STAT_KINDS = {
    "基金数量（只）": ("AMAC_NUM", "只", "数量"),
    "基金份额（亿份）": ("AMAC_SHARE", "亿份", "份额"),
    "基金净值（亿元）": ("AMAC_NAV", "亿元", "净值"),
}
# AMAC 历史数据用简写（份额(亿份)/净值(亿元)）、新旧括号全半角不一，统一归一化。
# key 均为「括号已转全角」后的形式（_normalize_kind 先做括号替换）。
_KIND_ALIASES = {
    "数量（只）": "基金数量（只）", "基金数量（只）": "基金数量（只）",
    "份额（亿份）": "基金份额（亿份）", "基金份额（亿份）": "基金份额（亿份）",
    "净值（亿元）": "基金净值（亿元）", "基金净值（亿元）": "基金净值（亿元）",
}


def _normalize_kind(value: str) -> str:
    s = str(value or "").strip().replace("(", "（").replace(")", "）")
    return _KIND_ALIASES.get(s, s)


def _get(url: str, params: dict | None = None, retries: int = 2,
         interval: float = 1.0) -> dict:
    """GET JSON，带 UA/Referer 与轻量重试；失败抛异常交给上层记监控。"""
    last: Exception | None = None
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, params=params, headers=HEADERS, timeout=20)
            resp.raise_for_status()
            payload = resp.json()
            data = payload.get("data") or {}
            inner = data.get("data") or {}
            if data.get("errcode") not in (0, None):
                raise ValueError(f"AMAC 返回 errcode={data.get('errcode')}: {data.get('msg')}")
            return inner
        except Exception as exc:  # noqa: BLE001
            last = exc
            if attempt < retries:
                time.sleep(interval)
    raise last  # type: ignore[misc]


def _to_float(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if num == num else None  # 排除 NaN


def _month_from_update(value: str) -> str:
    """updateTime=2026-12-02 -> 2026-12。"""
    s = str(value or "")[:7]
    return s if len(s) == 7 and s[4] == "-" else ""


def fetch_summary() -> tuple[dict[str, dict[str, float]], str]:
    """抓最新汇总，返回 ({代码: {YYYY-MM: 数值}}, updateTime)。"""
    data = _get(SUMMARY_URL)
    month = _month_from_update(str(data.get("updateTime") or ""))
    out: dict[str, dict[str, float]] = {}
    if not month:
        return out, str(data.get("updateTime") or "")
    for code, (_name, _unit, field) in SUMMARY_FIELDS.items():
        num = _to_float(data.get(field))
        if num is not None:
            out[code] = {month: num}
    return out, str(data.get("updateTime") or "")


def fetch_asset_statics(year: int, month: int) -> dict[str, dict[str, float]]:
    """抓指定年月的分类明细，返回 {代码: {YYYY-MM: 数值}}；无数据返回空 dict。"""
    data = _get(ASSET_URL, params={"year": str(year), "month": f"{int(month):02d}"})
    rows = data.get("assetStaticsVOS") or []
    if not rows:
        return {}
    ym = f"{int(year):04d}-{int(month):02d}"
    cur = str(data.get("curDate") or "")
    if len(cur) == 7:
        ym = cur  # 以接口回显的 curDate 为准
    out: dict[str, dict[str, float]] = {}
    for row in rows:
        kind = _normalize_kind(row.get("fundType"))
        prefix = STAT_KINDS.get(kind)
        if not prefix:
            continue
        code_prefix, _unit, _label = prefix
        for field, (suffix, _cn) in CLASS_FIELDS.items():
            num = _to_float(row.get(field))
            if num is None:
                continue
            out.setdefault(f"{code_prefix}_{suffix}", {})[ym] = num
    return out
