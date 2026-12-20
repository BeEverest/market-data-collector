"""融资回报明细（人工导入）的读写。

表 ``financing_return_observation`` 以工作簿 ``00_数据导入模板`` 为唯一事实源：
一行 = 一个「年份 × 指标分类 × 指标名称」的年度指标值。``01``–``05`` 宽表是
同一份数据的透视，不重复入库。

年份保留模板原文（如 ``2026*``），并派生可排序的 ``year`` 与 ``is_preliminary``；
合计行（如 ``10年合计(16-25)``）由导入器跳过，不写入本表。
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd

from .core import _bumps_version, connect, init_schema

FINANCING_TABLE = "financing_return_observation"

# 看板/预览统一展示的模板六列（顺序即表格列顺序）
FINANCING_DISPLAY_COLUMNS = ["年份", "指标分类", "指标名称", "数值", "单位", "口径备注"]

# 指标分类固定展示顺序（与模板 yearly block 一致）
_CATEGORY_ORDER = ("IPO", "定增", "分红", "回购及用途", "减持")


def financing_biz_key(year_label: str, indicator_category: str, indicator_name: str) -> str:
    """融资回报业务键：年份原文 | 指标分类 | 指标名称。"""
    return f"{year_label}|{indicator_category}|{indicator_name}"


@_bumps_version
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


# ---------------------------------------------------------------------------
# 页面 5 表透视图与增删改（底层仍写 financing_return_observation）
# ---------------------------------------------------------------------------
def read_financing_records(path: str | Path) -> list[dict[str, Any]]:
    """读取融资回报全部明细记录（供 processors.financing 透视为 5 张表）。"""
    init_schema(path)
    with connect(path) as conn:
        rows = conn.execute(
            f"SELECT year_label, year, is_preliminary, indicator_category, "
            f"indicator_name, value, unit, caliber_note, sort_order, "
            f"source_file, run_id, updated_at FROM {FINANCING_TABLE} "
            "ORDER BY year ASC, is_preliminary ASC, sort_order ASC, indicator_name ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def _financing_now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _manual_run_id() -> str:
    return datetime.now().strftime("manual_%Y%m%d_%H%M%S")


@_bumps_version
def add_financing_year(path: str | Path, year_label: str, year: int,
                       is_preliminary: int, entries: list[dict[str, Any]], *,
                       source_file: str = "页面手工维护",
                       run_id: str = "") -> dict[str, int]:
    """新增一个年度行：写入非空条目；年份已存在则拒绝（整批回滚）。"""
    init_schema(path)
    stamp = _financing_now()
    rid = run_id or _manual_run_id()
    # 同一明细键（分类 + 指标）只保留最后一条，避免多条入口组合时唯一约束报错
    uniq: dict[tuple[str, str], dict[str, Any]] = {}
    for e in entries:
        if e.get("value") is None:
            continue
        uniq[(str(e["category"]), str(e["indicator_name"]))] = e
    rows = list(uniq.values())
    if not rows:
        raise ValueError("至少填写一个指标数值")
    with connect(path) as conn:
        exists = conn.execute(
            f"SELECT 1 FROM {FINANCING_TABLE} WHERE year_label = ? LIMIT 1",
            (year_label,),
        ).fetchone()
        if exists:
            raise ValueError(f"年度 {year_label} 已存在，请直接编辑该行")
        params = []
        for e in rows:
            cat = str(e["category"])
            name = str(e["indicator_name"])
            params.append((
                financing_biz_key(year_label, cat, name),
                year_label,
                int(year),
                int(is_preliminary),
                cat,
                name,
                float(e["value"]),
                e.get("unit"),
                None,
                int(e.get("sort_order") or 0),
                source_file,
                rid,
                stamp,
            ))
        conn.executemany(
            f"""
            INSERT INTO {FINANCING_TABLE} (
                biz_key, year_label, year, is_preliminary,
                indicator_category, indicator_name, value, unit, caliber_note,
                sort_order, source_file, run_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            params,
        )
    return {"inserted": len(rows)}


@_bumps_version
def update_financing_year(path: str | Path, year_label: str, year: int,
                          is_preliminary: int, entries: list[dict[str, Any]], *,
                          source_file: str = "页面手工维护",
                          run_id: str = "") -> dict[str, int]:
    """编辑年度行：已有指标更新 value（空值置 NULL），缺失指标按非空值补建。"""
    init_schema(path)
    stamp = _financing_now()
    rid = run_id or _manual_run_id()
    updated = 0
    inserted = 0
    with connect(path) as conn:
        exists = conn.execute(
            f"SELECT 1 FROM {FINANCING_TABLE} WHERE year_label = ? LIMIT 1",
            (year_label,),
        ).fetchone()
        if not exists:
            raise ValueError(f"年度 {year_label} 不存在")
        for e in entries:
            cat = str(e["category"])
            name = str(e["indicator_name"])
            value = e.get("value")
            row = conn.execute(
                f"SELECT biz_key FROM {FINANCING_TABLE} "
                "WHERE year_label = ? AND indicator_category = ? AND indicator_name = ?",
                (year_label, cat, name),
            ).fetchone()
            if row:
                conn.execute(
                    f"UPDATE {FINANCING_TABLE} SET value = ?, updated_at = ? "
                    "WHERE biz_key = ?",
                    (None if value is None else float(value), stamp, str(row[0])),
                )
                updated += 1
            elif value is not None:
                conn.execute(
                    f"""
                    INSERT INTO {FINANCING_TABLE} (
                        biz_key, year_label, year, is_preliminary,
                        indicator_category, indicator_name, value, unit, caliber_note,
                        sort_order, source_file, run_id, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        financing_biz_key(year_label, cat, name),
                        year_label,
                        int(year),
                        int(is_preliminary),
                        cat,
                        name,
                        float(value),
                        e.get("unit"),
                        None,
                        int(e.get("sort_order") or 0),
                        source_file,
                        rid,
                        stamp,
                    ),
                )
                inserted += 1
    return {"updated": updated, "inserted": inserted}


@_bumps_version
def delete_financing_year_entries(path: str | Path, year_label: str,
                                  targets: list[tuple[str, str]]) -> dict[str, int]:
    """仅删除某年度指定 ``(指标分类, 指标名称)`` 的明细行（该表范围），返回 ``{deleted, remaining}``。

    ``remaining`` 为该年度删除后仍保留的明细行数（其它表的指标不受影响）；
    年度不存在或无匹配行时抛出 ``ValueError``（不改库）。
    """
    init_schema(path)
    uniq = list(dict.fromkeys((str(c), str(i)) for c, i in targets))
    if not uniq:
        raise ValueError("该表没有可删除的指标")
    with connect(path) as conn:
        exists = conn.execute(
            f"SELECT 1 FROM {FINANCING_TABLE} WHERE year_label = ? LIMIT 1",
            (year_label,),
        ).fetchone()
        if not exists:
            raise ValueError(f"年度 {year_label} 不存在")
        matched = 0
        for cat, name in uniq:
            row = conn.execute(
                f"SELECT COUNT(*) FROM {FINANCING_TABLE} WHERE year_label = ? "
                "AND indicator_category = ? AND indicator_name = ?",
                (year_label, cat, name),
            ).fetchone()
            matched += int(row[0]) if row else 0
        if not matched:
            raise ValueError(f"年度 {year_label} 在该表中没有可删除的数据")
        deleted = 0
        for cat, name in uniq:
            cur = conn.execute(
                f"DELETE FROM {FINANCING_TABLE} WHERE year_label = ? "
                "AND indicator_category = ? AND indicator_name = ?",
                (year_label, cat, name),
            )
            deleted += int(cur.rowcount or 0)
        remaining_row = conn.execute(
            f"SELECT COUNT(*) FROM {FINANCING_TABLE} WHERE year_label = ?",
            (year_label,),
        ).fetchone()
        remaining = int(remaining_row[0]) if remaining_row else 0
    return {"deleted": deleted, "remaining": remaining}


@_bumps_version
def delete_financing_year(path: str | Path, year_label: str) -> int:
    """删除整年度的全部指标行，返回删除行数；年度不存在则抛 ``ValueError``。"""
    init_schema(path)
    with connect(path) as conn:
        cur = conn.execute(
            f"DELETE FROM {FINANCING_TABLE} WHERE year_label = ?", (year_label,)
        )
        deleted = int(cur.rowcount or 0)
        if deleted == 0:
            raise ValueError(f"年度 {year_label} 不存在")
    return deleted
