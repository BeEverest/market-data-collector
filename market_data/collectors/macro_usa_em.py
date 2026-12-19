"""美国宏观数据采集：东方财富数据中心（与 akshare 同源 `RPT_ECONOMICVALUE_USA`）。

akshare 当前版本仅封装了少量美国接口，项目直接按 `INDICATOR_ID` 请求东财
`datacenter-web.eastmoney.com` 的美国经济数据报表，按指标落库 `macro_observation`：

- GDP：美国:GDP:2017价:季调:环比（季末月展示，如 2026第1季度→2026-03）
- CPI：美国:CPI:非季调:当月同比（%）
- 核心 CPI：美国:核心CPI:季调:当月同比（%）
- 核心 PPI：美国:核心PPI:非季调:同比（%）
- 新增非农就业人数：美国:新增非农就业人数:当月值:季调（千人）
- 联邦基金目标利率上限 / 下限（%）
- 失业率：美国:失业率:季调（%）

接口返回按 `REPORT_DATE` 倒序，包含尚未发布的占位行（`VALUE` 为空），解析时统一
过滤并映射为 `YYYY-MM`；每个指标对应一个逻辑接口（见 `US_EM_SERIES`），沿用
`collectors.macro._fetch` 的重试与监控记录。
"""
from __future__ import annotations

import re
from typing import Any

import pandas as pd
import requests

US_EM_URL = "https://datacenter-web.eastmoney.com/api/data/v1/get"
US_EM_REPORT = "RPT_ECONOMICVALUE_USA"
US_EM_SOURCE = "东方财富（美国经济数据）"
US_EM_SOURCE_SHORT = "东方财富"

# 逻辑接口名 -> (INDICATOR_ID, 指标代码, 指标名称, 单位, 频率)
US_EM_SERIES: dict[str, tuple[str, str, str, str, str]] = {
    "em_usa_gdp": ("EMG00159633", "US_GDP", "美国GDP季调环比", "%", "季度"),
    "em_usa_cpi_yoy": ("EMG00000733", "US_CPI", "美国CPI同比", "%", "月度"),
    "em_usa_core_cpi_yoy": ("EMG00000746", "US_CORE_CPI", "美国核心CPI同比", "%", "月度"),
    "em_usa_core_ppi_yoy": ("EMG00177799", "US_CORE_PPI_YOY", "美国核心PPI同比", "%", "月度"),
    "em_usa_nonfarm": ("EMG00152118", "US_NONFARM", "美国新增非农就业人数", "千人", "月度"),
    "em_usa_rate_upper": ("EMG00342250", "US_RATE_UPPER", "美国联邦基金目标利率上限", "%", "月度"),
    "em_usa_rate_lower": ("EMG00358536", "US_RATE_LOWER", "美国联邦基金目标利率下限", "%", "月度"),
    "em_usa_unemployment_rate": ("EMG00001039", "US_UNEMPLOYMENT_RATE", "美国失业率", "%", "月度"),
}

US_EM_CODES: tuple[str, ...] = tuple(meta[1] for meta in US_EM_SERIES.values())

# 旧 FRED 口径指标代码：历史替换时需清理（US_PPI 已被核心 PPI 同比替代）。
US_LEGACY_CODES: tuple[str, ...] = (
    "US_GDP", "US_CPI", "US_CORE_CPI", "US_PPI",
    "US_NONFARM", "US_RATE_UPPER", "US_RATE_LOWER",
)


def _em_float(value: Any) -> float | None:
    if value is None:
        return None
    s = str(value).strip().replace("%", "").replace(",", "")
    if s in ("", "-", "--", "nan", "None", "NaN"):
        return None
    try:
        return float(s)
    except (TypeError, ValueError):
        return None


def normalize_em_period(report_date: Any, report_date_ch: Any = "") -> str:
    """东财报告期转 `YYYY-MM`。

    优先取 `REPORT_DATE`（如 2026-11-01 / 2026-03-01 季度末月），缺省时兼容中文
    `2026年11月`（月度）与 `2026第1季度`（季度→季末月 03/06/09/12）。
    """
    raw = str(report_date or "").strip()
    m = re.match(r"^(\d{4})[-/.](\d{1,2})", raw)
    if m:
        month = int(m.group(2))
        if 1 <= month <= 12:
            return f"{m.group(1)}-{month:02d}"
    text = str(report_date_ch or "").strip()
    m = re.search(r"(\d{4})\D+第?\s*(\d)\s*季度", text)
    if m:
        quarter = int(m.group(2))
        if 1 <= quarter <= 4:
            return f"{m.group(1)}-{quarter * 3:02d}"
    m = re.search(r"(\d{4})\D+(\d{1,2})", text)
    if m:
        month = int(m.group(2))
        if 1 <= month <= 12:
            return f"{m.group(1)}-{month:02d}"
    m = re.match(r"^(\d{4})(\d{2})$", raw)
    if m and 1 <= int(m.group(2)) <= 12:
        return f"{m.group(1)}-{m.group(2)}"
    return ""


def parse_us_em_rows(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """把东财 `result.data` 归一为 `日期/数值`（过滤空值、按月去重、升序）。"""
    by_date: dict[str, float] = {}
    for row in rows or []:
        value = _em_float(row.get("VALUE"))
        if value is None:
            continue
        date = normalize_em_period(row.get("REPORT_DATE"), row.get("REPORT_DATE_CH"))
        if not date:
            continue
        by_date[date] = value
    if not by_date:
        return pd.DataFrame(columns=["日期", "数值"])
    df = pd.DataFrame({"日期": list(by_date.keys()), "数值": list(by_date.values())})
    return df.sort_values("日期").reset_index(drop=True)


def fetch_us_indicator(indicator_id: str, *, timeout: float = 20.0,
                       page_size: int = 500) -> pd.DataFrame:
    """抓取单个东财美国指标全历史（自动翻页），返回 `日期/数值`。"""
    all_rows: list[dict[str, Any]] = []
    page = 1
    pages = 1
    while page <= pages:
        params: dict[str, Any] = {
            "reportName": US_EM_REPORT,
            "columns": "ALL",
            "filter": f'(INDICATOR_ID="{indicator_id}")',
            "pageNumber": page,
            "pageSize": page_size,
            "sortColumns": "REPORT_DATE",
            "sortTypes": "-1",
            "source": "WEB",
            "client": "WEB",
        }
        resp = requests.get(US_EM_URL, params=params, timeout=timeout)
        resp.raise_for_status()
        payload = resp.json()
        if not payload.get("success"):
            raise RuntimeError(f"东财美国指标 {indicator_id} 返回失败：{payload.get('message')}")
        result = payload.get("result") or {}
        data = result.get("data") or []
        all_rows.extend(data)
        try:
            pages = max(1, int(result.get("pages") or 1))
        except (TypeError, ValueError):
            pages = 1
        if not data:
            break
        page += 1
    return parse_us_em_rows(all_rows)
