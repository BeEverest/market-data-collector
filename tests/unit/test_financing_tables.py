"""融资回报 5 表透视、计算列与增删改存储的单元测试。"""
from __future__ import annotations

from pathlib import Path

import pytest

from market_data import storage
from market_data.processors import financing as fin

FULL_2025 = {
    "ipo_count": 116, "ipo_amount": 1317.7,
    "placement_count": 155, "placement_amount": 8244.6, "placement_share": 86.2,
    "dividend_count": 3544, "dividend_total": 25186.99, "dividend_coverage": 64.6,
    "buyback_count": 1495, "buyback_amount": 1428.1, "buyback_coverage": 27.3,
}
FULL_2025_USAGE = {
    "equity_incentive_amount": 856.9, "equity_incentive_pct": 60,
    "cancelled_amount": 571.2, "cancelled_pct": 40,
    "buyback_amount": 1428.1,
}


def _entries(table_id: str, values: dict[str, object], *, require_any: bool = True) -> list[dict[str, object]]:
    return fin.validate_row_values(table_id, values, require_any=require_any)


def _seed_2025(db: Path) -> None:
    storage.add_financing_year(
        db, "2025", 2025, 0,
        _entries("market_total", FULL_2025) + _entries(
            "dividend_detail", {"a_share_total": 5484}),
    )
    storage.update_financing_year(db, "2025", 2025, 0, _entries("buyback_usage", FULL_2025_USAGE))


def test_specs_order_labels_and_calc_definition():
    metas = fin.table_metas()
    assert [m["label"] for m in metas] == [
        "市场总量", "定增明细", "分红明细", "回购明细", "回购用途拆分"]
    assert [m["id"] for m in metas] == [
        "market_total", "placement_detail", "dividend_detail",
        "buyback_detail", "buyback_usage"]
    for m in metas:
        assert not m["label"].isdigit()
        assert "市场总量_" not in m["label"]

    mt = fin.public_columns("market_total")
    labels = [c["label"] for c in mt]
    assert labels[-2:] == ["融资规模(亿)", "回报规模(亿)"]
    assert labels[:11] == [
        "IPO家数", "IPO募资(亿)", "定增家次", "定增募资(亿)", "定增占股权融资%",
        "分红公司数", "分红总额(亿)", "分红覆盖率%",
        "回购公司数", "回购金额(亿)", "回购覆盖率%"]
    calc_cols = {c["key"]: c for c in mt if c["kind"] == "calc"}
    assert set(calc_cols) == {"financing_scale", "return_scale"}
    assert all(c["editable"] is False for c in calc_cols.values())
    assert "IPO募资 + 定增募资" in calc_cols["financing_scale"]["formula"]
    assert "分红总额 + 注销式回购" in calc_cols["return_scale"]["formula"]

    scale_keys = {
        "market_total": {"ipo_amount", "placement_amount", "dividend_total", "buyback_amount"},
        "placement_detail": {"placement_amount", "ipo_amount"},
        "dividend_detail": {"dividend_total"},
        "buyback_detail": {"buyback_amount"},
        "buyback_usage": {"buyback_amount"},
    }
    for tid, expected in scale_keys.items():
        cols = fin.public_columns(tid)
        assert {c["key"] for c in cols if c.get("scale")} == expected
    usage_labels = [c["label"] for c in fin.public_columns("buyback_usage")]
    assert usage_labels == ["股权激励等(亿)", "占比%", "注销式(亿)", "注销占比%", "回购合计(亿)"]


def test_year_sort_key_orders_preliminary_after_final():
    assert fin.year_sort_key("2026*") > fin.year_sort_key("2026") > fin.year_sort_key("2025")
    assert fin.year_sort_key("非法") == (0, 0)


def test_build_tables_sorts_desc_calculates_and_union_years(tmp_path):
    db = tmp_path / "fin.db"
    _seed_2025(db)
    storage.add_financing_year(
        db, "2026*", 2026, 1,
        _entries("market_total", {
            "ipo_count": 142, "ipo_amount": 2116.43,
            "placement_count": 206, "placement_amount": 5503.1, "placement_share": 72.2,
            "dividend_count": 3472, "dividend_total": 24855.03, "dividend_coverage": 62,
            "buyback_count": 1486, "buyback_amount": 1828.05, "buyback_coverage": 26.5,
        }) + _entries("dividend_detail", {"a_share_total": 5600})
        + _entries("buyback_usage", {
            "equity_incentive_amount": 1005.4, "equity_incentive_pct": 55,
            "cancelled_amount": 822.6, "cancelled_pct": 45, "buyback_amount": 1828.05,
        }),
    )
    # 仅从定增明细新增 2027：其它表也出现 2027 行但对应列为空，融资规模仍可算
    storage.add_financing_year(
        db, "2027", 2027, 0,
        _entries("placement_detail", {
            "placement_count": 10, "placement_amount": 100.5,
            "ipo_amount": 50, "placement_share": 80,
        }),
    )

    built = fin.build_financing_tables(storage.read_financing_records(db))
    assert built["years"] == ["2025", "2026*", "2027"]  # 下拉选项升序
    tables = {t["id"]: t for t in built["tables"]}
    mt = tables["market_total"]
    assert [r["year"] for r in mt["rows"]] == ["2027", "2026*", "2025"]
    assert [r["year"] for r in tables["placement_detail"]["rows"]] == ["2027", "2026*", "2025"]

    row_2026 = mt["rows"][1]
    assert row_2026["preliminary"] is True
    assert row_2026["values"]["financing_scale"] == 7619.53
    assert row_2026["values"]["return_scale"] == 25677.63
    row_2025 = mt["rows"][2]
    assert row_2025["preliminary"] is False
    assert row_2025["values"]["financing_scale"] == 9562.3
    assert row_2025["values"]["return_scale"] == pytest.approx(25758.19)

    row_2027 = mt["rows"][0]
    assert row_2027["preliminary"] is False
    assert row_2027["values"]["placement_count"] == 10
    assert row_2027["values"]["placement_amount"] == 100.5
    assert row_2027["values"]["ipo_amount"] == 50
    assert row_2027["values"]["financing_scale"] == 150.5
    assert row_2027["values"]["ipo_count"] is None
    assert row_2027["values"]["return_scale"] is None
    # 定增明细与市场总量共享同名列
    assert tables["placement_detail"]["rows"][0]["values"]["placement_count"] == 10
    # 回购用途拆分表：2027 行存在但全空
    usage_2027 = tables["buyback_usage"]["rows"][0]
    assert usage_2027["year"] == "2027"
    assert all(v is None for v in usage_2027["values"].values())


def test_validate_year_and_values_rejections():
    with pytest.raises(ValueError, match="4 位年份"):
        fin.validate_year_label("10年合计(16-25)")
    with pytest.raises(ValueError, match="4 位年份"):
        fin.validate_year_label("2027Q1")
    assert fin.parse_year_label("2026*") == (2026, 1)
    assert fin.parse_year_label("2027") == (2027, 0)

    with pytest.raises(ValueError, match="未知的表格"):
        fin.validate_row_values("nope", {"a": 1})
    with pytest.raises(ValueError, match="必须是对象"):
        fin.validate_row_values("market_total", [])
    with pytest.raises(ValueError, match="未提供"):
        fin.validate_row_values("market_total", {})
    with pytest.raises(ValueError, match="不支持编辑的列"):
        fin.validate_row_values("market_total", {"financing_scale": 100})
    with pytest.raises(ValueError, match="不支持编辑的列"):
        fin.validate_row_values("market_total", {"unknown": 1})
    with pytest.raises(ValueError, match="必须是数字"):
        fin.validate_row_values("market_total", {"ipo_count": "abc"})
    with pytest.raises(ValueError, match="必须是数字"):
        fin.validate_row_values("market_total", {"ipo_count": True})
    with pytest.raises(ValueError, match="0–100"):
        fin.validate_row_values("market_total", {"placement_share": 100.1})
    with pytest.raises(ValueError, match="至少填写一个指标数值"):
        fin.validate_row_values("market_total", {"ipo_count": None}, require_any=True)

    entries = fin.validate_row_values("market_total", {"ipo_count": None, "placement_share": "90.8"})
    by_key = {e["key"]: e for e in entries}
    assert by_key["ipo_count"]["value"] is None
    assert by_key["placement_share"]["value"] == 90.8
    assert by_key["placement_share"]["unit"] == "%"
    assert by_key["placement_share"]["category"] == "定增"
    assert by_key["placement_share"]["sort_order"] == 5


def test_storage_add_update_clear_and_delete(tmp_path):
    db = tmp_path / "fin.db"
    _seed_2025(db)
    # 重复年度拒绝，且不破坏已有行
    with pytest.raises(ValueError, match="已存在"):
        storage.add_financing_year(db, "2025", 2025, 0, _entries("market_total", {"ipo_count": 1}))
    records = storage.read_financing_records(db)
    # 市场总量 11 项 + A股公司总数 1 项 + 回购用途 5 项，其中回购金额/回购合计同键去重 => 16
    assert len(records) == 16

    # 同键指标更新（跨表引用的 IPO募资）
    res = storage.update_financing_year(
        db, "2025", 2025, 0,
        _entries("market_total", {"ipo_amount": 1400.0, "ipo_count": None}),
    )
    assert res == {"updated": 2, "inserted": 0}
    tables = {t["id"]: t for t in fin.build_financing_tables(
        storage.read_financing_records(db))["tables"]}
    row = tables["market_total"]["rows"][0]
    assert row["values"]["ipo_amount"] == 1400.0
    assert row["values"]["ipo_count"] is None
    assert row["values"]["financing_scale"] == round(1400.0 + 8244.6, 2)

    # 编辑时补建原本不存在的指标（回购用途拆分 2025 已有全部；用 2026* 补建 分红总额）
    storage.add_financing_year(
        db, "2026*", 2026, 1,
        _entries("placement_detail", {
            "placement_count": 206, "placement_amount": 5503.1,
            "ipo_amount": 2116.43, "placement_share": 72.2,
        }),
    )
    res2 = storage.update_financing_year(
        db, "2026*", 2026, 1,
        _entries("market_total", {"dividend_total": 100.0, "ipo_count": 142}),
    )
    assert res2 == {"updated": 0, "inserted": 2}
    tables = {t["id"]: t for t in fin.build_financing_tables(
        storage.read_financing_records(db))["tables"]}
    row_2026 = tables["market_total"]["rows"][0]
    assert row_2026["values"]["dividend_total"] == 100.0
    assert row_2026["values"]["return_scale"] == 100.0

    # 删除整年：跨表消失；再次删除报不存在
    deleted = storage.delete_financing_year(db, "2026*")
    assert deleted > 0
    years_after = fin.build_financing_tables(storage.read_financing_records(db))["years"]
    assert years_after == ["2025"]
    with pytest.raises(ValueError, match="不存在"):
        storage.delete_financing_year(db, "2026*")
    with pytest.raises(ValueError, match="不存在"):
        storage.update_financing_year(db, "2099", 2099, 0, _entries("market_total", {"ipo_count": 1}))


def test_build_financing_charts_five_charts_annual_series(tmp_path):
    """看板 5 图：年度升序、计算列/原始指标取数正确、全部启用自适应纵轴。"""
    db = tmp_path / "fin.db"
    _seed_2025(db)
    storage.add_financing_year(
        db, "2026*", 2026, 1,
        _entries("market_total", {
            "ipo_count": 142, "ipo_amount": 2116.43,
            "placement_count": 206, "placement_amount": 5503.1, "placement_share": 72.2,
            "dividend_count": 3472, "dividend_total": 24855.03, "dividend_coverage": 62,
            "buyback_count": 1486, "buyback_amount": 1828.05, "buyback_coverage": 26.5,
        }) + _entries("buyback_usage", {
            "equity_incentive_amount": 1005.4, "equity_incentive_pct": 55,
            "cancelled_amount": 822.6, "cancelled_pct": 45, "buyback_amount": 1828.05,
        }),
    )
    charts = fin.build_financing_charts(storage.read_financing_records(db))
    assert [c["id"] for c in charts] == [
        "fin_scale_return", "fin_scale", "fin_counts", "fin_coverage", "fin_buyback_usage"]
    assert [c["title"] for c in charts] == [
        "图1：融资与回报",
        "图2：IPO、定增、分红规模、回购规模与定增占股权融资%",
        "图3：IPO家数、定增家数、分红家数、回购家数",
        "图4：分红覆盖率、回购覆盖率",
        "图5：股权激励、注销占比",
    ]
    assert all(c["adaptive_axis"] is True for c in charts)

    by_id = {c["id"]: c for c in charts}
    c1 = {s["name"]: s for s in by_id["fin_scale_return"]["series"]}
    assert c1["融资规模"]["data"][0] == ["2025", 9562.3]
    assert c1["融资规模"]["data"][-1] == ["2026*", 7619.53]
    assert c1["回报规模"]["data"][-1] == ["2026*", 25677.63]

    c2 = by_id["fin_scale"]
    assert [s["name"] for s in c2["series"]] == [
        "IPO募资", "定增募资", "分红总额", "回购金额", "定增占股权融资%"]
    assert [s["y_axis_index"] for s in c2["series"]] == [0, 0, 0, 0, 1]
    assert [s["type"] for s in c2["series"]] == ["bar", "bar", "bar", "bar", "line"]
    assert c2["series"][0]["data"][-1] == ["2026*", 2116.43]
    assert c2["series"][4]["data"][-1] == ["2026*", 72.2]

    c3 = by_id["fin_counts"]
    assert [s["name"] for s in c3["series"]] == [
        "IPO家数", "定增家次", "分红公司数", "回购公司数"]
    assert c3["series"][0]["data"] == [["2025", 116], ["2026*", 142]]

    c4 = by_id["fin_coverage"]
    assert [s["name"] for s in c4["series"]] == ["分红覆盖率%", "回购覆盖率%"]
    assert c4["series"][0]["data"] == [["2025", 64.6], ["2026*", 62]]

    c5 = by_id["fin_buyback_usage"]
    assert [s["name"] for s in c5["series"]] == ["股权激励占比%", "注销占比%"]
    assert c5["series"][0]["data"][-1] == ["2026*", 55]
    assert c5["series"][1]["data"][-1] == ["2026*", 45]

    empty = fin.build_financing_charts([])
    assert len(empty) == 5
    assert all(c["series"] == [] and c["adaptive_axis"] is True for c in empty)
