"""融资回报人工导入器：解析模板 ``00_数据导入模板`` 并增量写入明细表。

规则（与用户确认）：
- 只读工作簿的 ``00_数据导入模板`` 工作表，表头固定 6 列：
  ``年份 | 指标分类 | 指标名称 | 数值 | 单位 | 口径备注``；
- 合计行（年份含「合计」，如 ``10年合计(16-25)``）跳过、不入库；
- 年份允许 4 位年份，可带 ``*`` 标记初步值（``2026*`` 原样保留）；
- 同键 ``(年份, 指标分类, 指标名称)`` 覆盖更新，文件里没有的旧行保留（增量导入）；
- 任一数据行校验失败则整批拒绝，不写入任何数据。
"""
from __future__ import annotations

import io
import math
import re
from datetime import datetime
from pathlib import Path
from typing import Any, BinaryIO

import pandas as pd

from market_data import storage

SHEET_NAME = "00_数据导入模板"
TEMPLATE_COLUMNS = ["年份", "指标分类", "指标名称", "数值", "单位", "口径备注"]
ALLOWED_CATEGORIES = ("IPO", "定增", "分红", "回购", "回购用途", "减持")
ALLOWED_UNITS = ("家", "家次", "亿元", "%")
# 模板中 18 个指标的年度内固定顺序（决定 sort_order）
INDICATOR_ORDER = [
    "IPO家数", "IPO募资",
    "定增家次", "定增募资", "定增占股权融资",
    "分红公司数", "分红总额", "分红覆盖率",
    "回购公司数", "回购金额", "回购覆盖率",
    "股权激励等", "股权激励占比", "注销式", "注销占比",
    "A股公司总数",
    "减持规模", "减持占股权融资",
]
# 模板中约定俗成的「空值」记号（如 2026* 减持占股权融资填「—」，表示口径不可比）
DASH_VALUES = ("—", "–", "-", "--", "−", "－")
ALLOWED_INDICATORS = tuple(INDICATOR_ORDER)
_YEAR_RE = re.compile(r"^(\d{4})(\*?)$")


def _cell_text(value: Any) -> str:
    """Excel 单元格转干净文本（整数值的 float 不带 .0；空值/NaN → 空串）。"""
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int,)):
        return str(value)
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return ""
        return str(int(value)) if value.is_integer() else str(value).strip()
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        pass
    return str(value).strip()


def parse_financing_return(source: Any, *, source_name: str = "") -> tuple[list[dict[str, Any]], int]:
    """解析融资回报模板，返回 ``(待写入记录列表, 跳过的合计行数)``。

    校验失败抛 ``ValueError``（消息包含具体行号/原因），调用方据此整批拒绝。
    """
    try:
        frame = pd.read_excel(source, sheet_name=SHEET_NAME, dtype=object)
    except Exception as exc:  # noqa: BLE001 - pandas 对坏文件/缺 sheet 抛多种异常，统一转可读错误
        label = f"「{source_name}」" if source_name else ""
        raise ValueError(f"读取{label}工作表「{SHEET_NAME}」失败：{exc}") from exc
    frame.columns = [str(c).strip() for c in frame.columns]
    missing = [c for c in TEMPLATE_COLUMNS if c not in frame.columns]
    if missing:
        raise ValueError(
            f"模板表头缺少列：{'、'.join(missing)}；需包含：{' / '.join(TEMPLATE_COLUMNS)}"
        )

    records: list[dict[str, Any]] = []
    seen: dict[str, int] = {}
    errors: list[str] = []
    skipped_total = 0
    for idx, row in frame.iterrows():
        rowno = idx + 2  # 第 1 行是表头
        year_raw = _cell_text(row["年份"])
        category = _cell_text(row["指标分类"])
        name = _cell_text(row["指标名称"])
        raw_value = _cell_text(row["数值"])
        unit = _cell_text(row["单位"])
        note = _cell_text(row["口径备注"])
        if not any((year_raw, category, name, raw_value, unit, note)):
            continue  # 尾部空行忽略
        if "合计" in year_raw:
            skipped_total += 1  # 合计行不导入
            continue
        row_errors: list[str] = []
        m = _YEAR_RE.match(year_raw)
        if not m:
            row_errors.append(f"年份「{year_raw}」格式应为 4 位年份（可带 *）")
            year: int | None = None
            is_preliminary = 0
        else:
            year = int(m.group(1))
            is_preliminary = 1 if m.group(2) else 0
        if category.upper() == "IPO":
            category = "IPO"
        if category not in ALLOWED_CATEGORIES:
            row_errors.append(
                f"指标分类「{category}」不在 {'/'.join(ALLOWED_CATEGORIES)} 中")
        if name not in ALLOWED_INDICATORS:
            row_errors.append(f"指标名称「{name}」不在模板 {len(INDICATOR_ORDER)} 项指标中")
        if unit not in ALLOWED_UNITS:
            row_errors.append(f"单位「{unit}」不在 {'/'.join(ALLOWED_UNITS)} 中")
        value: float | None = None
        if raw_value in DASH_VALUES:
            value = None  # 「—」按空值入库（如初步值年度口径不可比）
        elif not raw_value:
            row_errors.append("数值不能为空")
        else:
            cleaned = raw_value.replace(",", "")
            if cleaned.endswith("%") and unit == "%":
                cleaned = cleaned[:-1]
            try:
                value = float(cleaned)
            except ValueError:
                row_errors.append(f"数值「{raw_value}」不是数字")
            else:
                if not math.isfinite(value):
                    row_errors.append(f"数值「{raw_value}」不是有效数字")
                elif unit == "%" and not (0 <= value <= 100):
                    row_errors.append(f"百分比「{raw_value}」应在 0–100 之间")

        if row_errors:
            errors.extend(f"第{rowno}行：{msg}" for msg in row_errors)
            continue
        assert year is not None
        biz_key = storage.financing_biz_key(year_raw, category, name)
        if biz_key in seen:
            errors.append(f"第{rowno}行：与第{seen[biz_key]}行重复（年份/指标分类/指标名称相同）")
            continue
        seen[biz_key] = rowno
        records.append({
            "biz_key": biz_key,
            "year_label": year_raw,
            "year": year,
            "is_preliminary": is_preliminary,
            "indicator_category": category,
            "indicator_name": name,
            "value": value,
            "unit": unit,
            "caliber_note": note or None,
            "sort_order": INDICATOR_ORDER.index(name) + 1,
        })

    if errors:
        shown = "；".join(errors[:5])
        more = f"（共 {len(errors)} 处错误，已显示前 5 处）" if len(errors) > 5 else ""
        raise ValueError(f"数据校验失败：{shown}{more}")
    if not records:
        raise ValueError("未解析到有效数据行（合计行不导入，请确认模板内容）")
    return records, skipped_total


def import_financing_return(data: bytes | bytearray | str | Path | BinaryIO,
                            db_path: str | Path, *, source_name: str = "") -> dict[str, Any]:
    """解析并增量写入融资回报明细；返回导入摘要。"""
    if isinstance(data, (bytes, bytearray)):
        source: Any = io.BytesIO(bytes(data))
        shown = source_name or "上传文件"
    elif isinstance(data, (str, Path)):
        source = Path(data)
        shown = source_name or Path(data).name
    else:
        source = data
        shown = source_name or "上传文件"
    records, skipped_total = parse_financing_return(source, source_name=shown)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S_import")
    for rec in records:
        rec["source_file"] = shown
        rec["run_id"] = run_id
        rec["updated_at"] = stamp
    result = storage.upsert_financing_return(
        db_path, records, source_file=shown, run_id=run_id)
    return {
        "ok": True,
        "file": shown,
        "total_rows": len(records),
        "inserted": result["inserted"],
        "updated": result["updated"],
        "skipped_total": skipped_total,
        "run_id": run_id,
        "updated_at": stamp,
        "errors": [],
    }
