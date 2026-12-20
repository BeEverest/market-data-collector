"""融资回报明细（人工导入）的读写。

表 ``financing_return_observation`` 以工作簿 ``00_数据导入模板`` 为唯一事实源：
一行 = 一个「年份 × 指标分类 × 指标名称」的年度指标值。``01``–``05`` 宽表是
同一份数据的透视，不重复入库。

年份保留模板原文（如 ``2026*``），并派生可排序的 ``year`` 与 ``is_preliminary``；
合计行（如 ``10年合计(16-25)``）由导入器跳过，不写入本表。
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import pandas as pd

from .core import connect, init_schema

FINANCING_TABLE = "financing_return_observation"

# 看板/预览统一展示的模板六列（顺序即表格列顺序）
FINANCING_DISPLAY_COLUMNS = ["年份", "指标分类", "指标名称", "数值", "单位", "口径备注"]

# 指标分类固定展示顺序（与模板 yearly block 一致）
_CATEGORY_ORDER = ("IPO", "定增", "分红", "回购", "回购用途")


def financing_biz_key(year_label: str, indicator_category: str, indicator_name: str) -> str:
    """融资回报业务键：年份原文 | 指标分类 | 指标名称。"""
    return f"{year_label}|{indicator_category}|{indicator_name}"


def upsert_financing_return(path: str | Path, records: list[dict[str, Any]],
                            source_file: str = "", run_id: str = "") -> dict[str, int]:
    """增量 upsert 融资回报明细：同键覆盖，文件里没有的旧行保留。

    ``records`` 由 ``transfer.financing_importer`` 校验后产出，字段与表列一一对应。
    返回 ``{inserted, updated, total}``；整批写入在一个事务内，失败自动回滚。
    """
    init_schema(path)
    rows: list[tuple[Any, ...]] = []
    for rec in records:
        biz_key = str(rec.get("biz_key") or financing_biz_key(
            str(rec["year_label"]), str(rec["indicator_category"]), str(rec["indicator_name"])))
        rows.append((
            biz_key,
            str(rec["year_label"]),
            int(rec["year"]),
            int(rec.get("is_preliminary") or 0),
            str(rec["indicator_category"]),
            str(rec["indicator_name"]),
            rec.get("value"),
            rec.get("unit"),
            rec.get("caliber_note"),
            int(rec.get("sort_order") or 0),
            source_file or rec.get("source_file") or "",
            run_id or rec.get("run_id") or "",
            str(rec.get("updated_at") or ""),
        ))
    if not rows:
        return {"inserted": 0, "updated": 0, "total": 0}
    with connect(path) as conn:
        existing = {
            str(r[0]) for r in conn.execute(
                f"SELECT biz_key FROM {FINANCING_TABLE}")
        }
        conn.executemany(
            f"""
            INSERT INTO {FINANCING_TABLE} (
                biz_key, year_label, year, is_preliminary,
                indicator_category, indicator_name, value, unit, caliber_note,
                sort_order, source_file, run_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(biz_key) DO UPDATE SET
                year_label = excluded.year_label,
                year = excluded.year,
                is_preliminary = excluded.is_preliminary,
                indicator_category = excluded.indicator_category,
                indicator_name = excluded.indicator_name,
                value = excluded.value,
                unit = excluded.unit,
                caliber_note = excluded.caliber_note,
                sort_order = excluded.sort_order,
                source_file = excluded.source_file,
                run_id = excluded.run_id,
                updated_at = excluded.updated_at
            """,
            rows,
        )
    inserted = sum(1 for r in rows if r[0] not in existing)
    return {"inserted": inserted, "updated": len(rows) - inserted, "total": len(rows)}


def read_financing_return(path: str | Path, year_label: str | None = None,
                          category: str | None = None, keyword: str | None = None,
                          order: str = "asc") -> pd.DataFrame:
    """按模板六列读取融资回报明细，支持年份/分类/关键词筛选与年份排序。"""
    init_schema(path)
    where: list[str] = []
    args: list[Any] = []
    if year_label:
        where.append("year_label = ?")
        args.append(str(year_label))
    if category:
        where.append("indicator_category = ?")
        args.append(str(category))
    if keyword:
        like = f"%{str(keyword).strip()}%"
        where.append("(indicator_name LIKE ? OR IFNULL(caliber_note, '') LIKE ?)")
        args.extend([like, like])
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    year_dir = "ASC" if str(order).lower() != "desc" else "DESC"
    sql = (
        "SELECT year_label AS 年份, indicator_category AS 指标分类, "
        "indicator_name AS 指标名称, value AS 数值, unit AS 单位, "
        "caliber_note AS 口径备注 "
        f"FROM {FINANCING_TABLE}{where_sql} "
        f"ORDER BY year {year_dir}, is_preliminary ASC, sort_order ASC, indicator_name ASC"
    )
    with connect(path) as conn:
        rows = conn.execute(sql, args).fetchall()
    return pd.DataFrame([dict(r) for r in rows], columns=FINANCING_DISPLAY_COLUMNS)


def financing_return_filter_options(path: str | Path) -> tuple[list[str], list[str]]:
    """返回 ``(年份列表, 指标分类列表)``，供数据预览筛选下拉使用。"""
    init_schema(path)
    with connect(path) as conn:
        year_rows = conn.execute(
            f"SELECT DISTINCT year_label, year, is_preliminary FROM {FINANCING_TABLE} "
            "ORDER BY year ASC, is_preliminary ASC"
        ).fetchall()
        cat_rows = conn.execute(
            f"SELECT DISTINCT indicator_category FROM {FINANCING_TABLE}"
        ).fetchall()
    years = [str(r[0]) for r in year_rows]
    present = {str(r[0]) for r in cat_rows}
    categories = [c for c in _CATEGORY_ORDER if c in present]
    categories.extend(sorted(c for c in present if c not in categories))
    return years, categories
