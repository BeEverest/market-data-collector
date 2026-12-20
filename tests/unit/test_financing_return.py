"""融资回报人工导入：模板解析、校验与增量 upsert 单元测试。"""
from __future__ import annotations

import io

import pandas as pd
import pytest

import market_data.storage as storage
from market_data.transfer.financing_importer import (
    SHEET_NAME,
    TEMPLATE_COLUMNS,
    import_financing_return,
    parse_financing_return,
)


def _xlsx(rows: list[list[object]], *, sheet: str = SHEET_NAME,
          columns: list[str] | None = None) -> bytes:
    frame = pd.DataFrame(rows, columns=columns or TEMPLATE_COLUMNS)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        frame.to_excel(writer, index=False, sheet_name=sheet)
    return buf.getvalue()


def test_parse_skips_total_rows_and_keeps_preliminary(tmp_path):
    data = _xlsx([
        [2016, "IPO", "IPO家数", 226, "家", ""],
        ["2026*", "IPO", "IPO家数", 142, "家", "2026约5600为估算"],
        ["10年合计(16-25)", "IPO", "IPO家数", 2883, "家", "仅含2016-2025"],
    ])
    records, skipped = parse_financing_return(io.BytesIO(data))
    assert skipped == 1
    assert len(records) == 2
    first, second = records
    assert first["year_label"] == "2016" and first["year"] == 2016
    assert first["is_preliminary"] == 0 and first["caliber_note"] is None
    assert first["value"] == 226.0 and first["sort_order"] == 1
    assert second["year_label"] == "2026*" and second["year"] == 2026
    assert second["is_preliminary"] == 1
    assert second["caliber_note"] == "2026约5600为估算"


def test_parse_rejects_bad_headers_and_bad_rows():
    with pytest.raises(ValueError, match="表头缺少列"):
        parse_financing_return(io.BytesIO(_xlsx(
            [[2016, "IPO", "IPO家数", 226, "家"]],
            columns=TEMPLATE_COLUMNS[:5],
        )))

    bad = _xlsx([
        [2016, "未知分类", "IPO家数", 226, "家", ""],
        [2016, "IPO", "不存在指标", 1, "家", ""],
        [2016, "IPO", "IPO募资", "abc", "亿元", ""],
        [2016, "IPO", "定增占股权融资", 120, "%", ""],
        ["16年", "IPO", "IPO家数", 1, "家", ""],
        [2016, "回购用途", "注销式", 1, "亿元", ""],
    ])
    with pytest.raises(ValueError) as exc:
        parse_financing_return(io.BytesIO(bad))
    msg = str(exc.value)
    assert "第2行" in msg and "指标分类" in msg
    assert "指标名称" in msg and "数值" in msg and "0–100" in msg and "年份" in msg

    dup = _xlsx([
        [2016, "IPO", "IPO家数", 226, "家", ""],
        [2016, "IPO", "IPO家数", 227, "家", ""],
    ])
    with pytest.raises(ValueError, match="重复"):
        parse_financing_return(io.BytesIO(dup))

    only_total = _xlsx([["10年合计(16-25)", "IPO", "IPO家数", 2883, "家", ""]])
    with pytest.raises(ValueError, match="未解析到有效数据行"):
        parse_financing_return(io.BytesIO(only_total))


def test_import_incremental_keeps_existing_rows(tmp_path):
    db = tmp_path / "financing.db"
    storage.init_schema(db)
    first = _xlsx([
        [2025, "IPO", "IPO家数", 100, "家", ""],
        [2025, "IPO", "IPO募资", 1000, "亿元", "old"],
        ["10年合计(16-25)", "IPO", "IPO家数", 100, "家", "合计"],
    ])
    res = import_financing_return(first, db, source_name="full.xlsx")
    assert res["inserted"] == 2 and res["updated"] == 0
    assert res["skipped_total"] == 1 and res["total_rows"] == 2

    # 增量文件：只覆盖 2025 IPO家数、新增 2027 IPO家数；2025 IPO募资 必须保留原值
    second = _xlsx([
        [2025, "IPO", "IPO家数", 101, "家", "覆盖后"],
        [2027, "IPO", "IPO家数", 5, "家", "新增"],
    ])
    res2 = import_financing_return(second, db, source_name="patch.xlsx")
    assert res2["inserted"] == 1 and res2["updated"] == 1
    rows = storage.read_financing_return(db)
    assert len(rows) == 3
    assert set(rows["年份"]) == {"2025", "2027"}
    by_name = {(r["年份"], r["指标名称"]): r for r in rows.to_dict("records")}
    assert by_name[("2025", "IPO家数")]["数值"] == 101.0
    assert by_name[("2025", "IPO家数")]["口径备注"] == "覆盖后"
    assert by_name[("2025", "IPO募资")]["数值"] == 1000.0
    assert by_name[("2025", "IPO募资")]["口径备注"] == "old"


def test_import_failure_is_atomic(tmp_path):
    db = tmp_path / "financing.db"
    storage.init_schema(db)
    good = _xlsx([[2025, "IPO", "IPO家数", 100, "家", ""]])
    import_financing_return(good, db, source_name="ok.xlsx")
    bad = _xlsx([
        [2026, "IPO", "IPO家数", 120, "家", ""],
        [2026, "IPO", "IPO募资", "bad", "亿元", ""],
    ])
    with pytest.raises(ValueError):
        import_financing_return(bad, db, source_name="bad.xlsx")
    rows = storage.read_financing_return(db)
    assert len(rows) == 1 and rows.iloc[0]["年份"] == "2025"


def test_read_filters_order_and_options(tmp_path):
    db = tmp_path / "financing.db"
    storage.init_schema(db)
    data = _xlsx([
        [2025, "IPO", "IPO家数", 100, "家", ""],
        ["2026*", "回购及用途", "注销式", 800, "亿元", "2024新国九条后"],
        [2025, "定增", "定增家次", 200, "家次", "定增备注"],
    ])
    import_financing_return(data, db, source_name="t.xlsx")
    years, cats = storage.financing_return_filter_options(db)
    assert years == ["2025", "2026*"]
    assert cats == ["IPO", "定增", "回购及用途"]

    desc = storage.read_financing_return(db, order="desc")
    assert desc.iloc[0]["年份"] == "2026*"
    assert len(storage.read_financing_return(db, year_label="2025")) == 2
    assert len(storage.read_financing_return(db, category="回购及用途")) == 1
    hit = storage.read_financing_return(db, keyword="国九条")
    assert len(hit) == 1 and hit.iloc[0]["指标名称"] == "注销式"
    assert list(storage.read_financing_return(db).columns) == TEMPLATE_COLUMNS


def test_parse_rejects_legacy_split_buyback_categories():
    """旧模板分类 回购/回购用途 已统一为 回购及用途，旧分类不再接受。"""
    for cat in ("回购", "回购用途"):
        legacy = _xlsx([[2016, cat, "回购金额", 50, "亿元", ""]])
        with pytest.raises(ValueError, match="指标分类"):
            parse_financing_return(io.BytesIO(legacy))
