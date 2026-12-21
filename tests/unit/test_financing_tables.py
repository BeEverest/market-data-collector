"""融资回报 5 表透视（回购与用途合并）、计算列与增删改存储的单元测试。"""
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
    "reduction_amount": 4000.0,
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
    storage.update_financing_year(db, "2025", 2025, 0, _entries("buyback_detail", FULL_2025_USAGE))


def test_specs_order_labels_and_calc_definition():
    metas = fin.table_metas()
    assert [m["label"] for m in metas] == [
        "市场总量", "定增明细", "分红明细", "回购及用途", "减持明细"]
    assert [m["id"] for m in metas] == [
        "market_total", "placement_detail", "dividend_detail",
        "buyback_detail", "reduction_detail"]
    for m in metas:
        assert not m["label"].isdigit()
        assert "市场总量_" not in m["label"]

    mt = fin.public_columns("market_total")
    labels = [c["label"] for c in mt]
    assert labels[-3:] == ["融资规模(亿)", "回报规模(亿)", "净流入(亿)"]
    assert labels[:11] == [
        "IPO家数", "IPO募资(亿)", "定增家次", "定增募资(亿)", "定增占股权融资%",
        "分红公司数", "分红总额(亿)", "分红覆盖率%",
        "回购公司数", "回购金额(亿)", "回购覆盖率%"]
    assert labels[11] == "大股东减持(亿)"
    calc_cols = {c["key"]: c for c in mt if c["kind"] == "calc"}
    assert set(calc_cols) == {"financing_scale", "return_scale", "net_inflow"}
    assert all(c["editable"] is False for c in calc_cols.values())
    assert "IPO募资 + 定增募资" in calc_cols["financing_scale"]["formula"]
    assert "分红总额 + 注销式回购" in calc_cols["return_scale"]["formula"]
    assert "分红总额 + 注销式回购 -" in calc_cols["net_inflow"]["formula"]
    assert "大股东减持规模" in calc_cols["net_inflow"]["formula"]
    assert "股权激励等回购" in calc_cols["net_inflow"]["formula"]
    net_spec = next(c for c in fin.TABLES[0]["columns"] if c["key"] == "net_inflow")
    assert net_spec["parts"][-1] == (-1, "回购及用途", "股权激励等")

    scale_keys = {
        "market_total": {"ipo_amount", "placement_amount", "dividend_total",
                         "buyback_amount", "reduction_amount"},
        "placement_detail": {"placement_amount", "ipo_amount"},
        "dividend_detail": {"dividend_total"},
        "buyback_detail": {"buyback_amount"},
        "reduction_detail": {"reduction_amount"},
    }
    for tid, expected in scale_keys.items():
        cols = fin.public_columns(tid)
        assert {c["key"] for c in cols if c.get("scale")} == expected
    bb_cols = fin.public_columns("buyback_detail")
    assert [c["label"] for c in bb_cols] == [
        "回购公司数", "回购金额(亿)", "A股公司总数", "回购覆盖率%",
        "股权激励等(亿)", "股权激励占比%", "注销式(亿)", "注销占比%"]
    assert [c["key"] for c in bb_cols if c.get("accent")] == ["cancelled_pct"]
    red = {c["key"]: c for c in fin.public_columns("reduction_detail")}
    assert [c["label"] for c in fin.public_columns("reduction_detail")] == [
        "大股东减持规模(亿)", "同比%", "减持占股权融资%", "口径备注"]
    assert red["yoy_pct"]["kind"] == "calc" and red["yoy_pct"]["editable"] is False
    assert red["yoy_pct"]["unit"] == "%" and "上年度减持规模" in red["yoy_pct"]["formula"]
    assert red["caliber_note"]["kind"] == "note" and red["caliber_note"]["editable"] is False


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
            "reduction_amount": 4894.47,
        }) + _entries("dividend_detail", {"a_share_total": 5600})
        + _entries("buyback_detail", {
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
    assert row_2026["values"]["net_inflow"] == 12158.23  # 25677.63 - (7619.53 + 4894.47 + 1005.4)
    row_2025 = mt["rows"][2]
    assert row_2025["preliminary"] is False
    assert row_2025["values"]["financing_scale"] == 9562.3
    assert row_2025["values"]["return_scale"] == pytest.approx(25758.19)
    assert row_2025["values"]["net_inflow"] == pytest.approx(11338.99)  # 25758.19 - (9562.3 + 4000 + 856.9)

    row_2027 = mt["rows"][0]
    assert row_2027["preliminary"] is False
    assert row_2027["values"]["placement_count"] == 10
    assert row_2027["values"]["placement_amount"] == 100.5
    assert row_2027["values"]["ipo_amount"] == 50
    assert row_2027["values"]["financing_scale"] == 150.5
    assert row_2027["values"]["ipo_count"] is None
    assert row_2027["values"]["return_scale"] is None
    assert row_2027["values"]["net_inflow"] == -150.5  # 仅有 IPO 50 + 定增 100.5，无股权激励回购
    # 定增明细与市场总量共享同名列
    assert tables["placement_detail"]["rows"][0]["values"]["placement_count"] == 10
    # 回购及用途表 2027 无任何数据 → 不显示全空行（年份筛选仍包含 2027）
    assert [r["year"] for r in tables["buyback_detail"]["rows"]] == ["2026*", "2025"]
    assert [r["year"] for r in tables["dividend_detail"]["rows"]] == ["2026*", "2025"]
    assert "2027" in built["years"]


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
    # 市场总量 11 项 + 大股东减持 1 项 + A股公司总数 1 项 + 回购及用途 5 项，
    # 其中回购金额/回购合计同键去重 => 17
    assert len(records) == 17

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

    # 编辑时补建原本不存在的指标（回购及用途 2025 已有全部；用 2026* 补建 分红总额）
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
            "reduction_amount": 4894.47,
        }) + _entries("buyback_detail", {
            "equity_incentive_amount": 1005.4, "equity_incentive_pct": 55,
            "cancelled_amount": 822.6, "cancelled_pct": 45, "buyback_amount": 1828.05,
        }) + _entries("reduction_detail", {
            "reduction_amount": 4894.47, "reduction_share": 72.2,
        }),
    )
    charts = fin.build_financing_charts(storage.read_financing_records(db))
    assert [c["id"] for c in charts] == [
        "fin_scale_return", "fin_scale", "fin_counts", "fin_coverage", "fin_buyback_usage"]
    assert [c["title"] for c in charts] == [
        "图1：融资、回报与股东减持",
        "图2：融资规模",
        "图3：融资回报公司家数",
        "图4：回报规模",
        "图5：回购用途",
    ]
    assert all(c["adaptive_axis"] is True and c["annual_axis"] is True for c in charts)

    by_id = {c["id"]: c for c in charts}
    c1 = {s["name"]: s for s in by_id["fin_scale_return"]["series"]}
    assert list(c1) == ["融资规模", "回报规模", "股东减持规模"]
    assert c1["融资规模"]["data"][0] == ["2025", 9562.3]
    assert c1["融资规模"]["data"][-1] == ["2026*", 7619.53]
    assert c1["回报规模"]["data"][-1] == ["2026*", 25677.63]
    assert c1["股东减持规模"]["data"] == [["2025", 4000.0], ["2026*", 4894.47]]
    assert all(s["type"] == "bar" for s in by_id["fin_scale_return"]["series"])

    c2 = by_id["fin_scale"]
    assert [s["name"] for s in c2["series"]] == [
        "IPO募资", "定增募资", "股东减持规模", "定增占股权融资%", "减持占股权融资%"]
    assert [s["y_axis_index"] for s in c2["series"]] == [0, 0, 0, 1, 1]
    assert [s["type"] for s in c2["series"]] == ["bar", "bar", "bar", "line", "line"]
    assert c2["series"][0]["data"][-1] == ["2026*", 2116.43]
    assert c2["series"][2]["data"][-1] == ["2026*", 4894.47]
    assert c2["series"][3]["data"][-1] == ["2026*", 72.2]
    assert c2["series"][4]["data"][-1] == ["2026*", 72.2]  # 取自减持明细，非市场总量
    assert [a["name"] for a in c2["y_axes"]] == ["规模 (亿元)", "占比 (%)"]

    c3 = by_id["fin_counts"]
    assert [s["name"] for s in c3["series"]] == [
        "IPO家数", "定增家次", "分红公司数", "回购公司数"]
    assert c3["series"][0]["data"] == [["2025", 116], ["2026*", 142]]

    c4 = by_id["fin_coverage"]
    assert [s["name"] for s in c4["series"]] == ["分红规模", "回购规模", "分红覆盖率%", "回购覆盖率%"]
    assert [s["y_axis_index"] for s in c4["series"]] == [0, 0, 1, 1]
    assert [s["type"] for s in c4["series"]] == ["bar", "bar", "line", "line"]
    assert c4["series"][0]["data"][-1] == ["2026*", 24855.03]
    assert c4["series"][1]["data"][-1] == ["2026*", 1828.05]
    assert c4["series"][2]["data"] == [["2025", 64.6], ["2026*", 62]]
    assert c4["series"][3]["data"][-1] == ["2026*", 26.5]

    c5 = by_id["fin_buyback_usage"]
    assert [s["name"] for s in c5["series"]] == ["股权激励占比%", "注销占比%"]
    assert c5["series"][0]["data"][-1] == ["2026*", 55]
    assert c5["series"][1]["data"][-1] == ["2026*", 45]

    empty = fin.build_financing_charts([])
    assert len(empty) == 5
    assert all(c["series"] == [] and c["adaptive_axis"] is True
               and c["annual_axis"] is True for c in empty)


def test_reduction_detail_yoy_share_note_and_empty_year(tmp_path):
    """减持明细：同比%按相邻年计算（初步/半年不计算）、减持占股权融资可编辑、口径备注只读。"""
    records: list[dict[str, object]] = []
    for year_label, year, prelim, amount, share, note in (
        ("2023", 2023, 0, 3996.8, 46.22, None),
        ("2024", 2024, 0, 1701.0, 70.76, "Choice口径，1668家"),
        ("2025", 2025, 0, 4000.0, 41.83, "约4000亿（Choice/Wind）"),
        ("2026*", 2026, 1, 4894.47, None, "2026H1全渠道（上证报），全年未结束"),
    ):
        records += [
            {"year_label": year_label, "year": year, "is_preliminary": prelim,
             "indicator_category": "减持", "indicator_name": "减持规模", "value": amount,
             "unit": "亿元", "caliber_note": note, "sort_order": 17},
            {"year_label": year_label, "year": year, "is_preliminary": prelim,
             "indicator_category": "减持", "indicator_name": "减持占股权融资", "value": share,
             "unit": "%", "caliber_note": None, "sort_order": 18},
        ]
    tables = fin.build_financing_tables(records)
    red = {t["id"]: t for t in tables["tables"]}["reduction_detail"]
    rows = {r["year"]: r["values"] for r in red["rows"]}
    assert red["rows"][0]["year"] == "2026*"
    assert rows["2026*"]["yoy_pct"] is None            # 初步值/半年度不计算
    assert rows["2026*"]["reduction_share"] is None     # 模板「—」入库为空
    assert rows["2026*"]["caliber_note"] == "2026H1全渠道（上证报），全年未结束"
    assert rows["2025"]["yoy_pct"] == 135.2
    assert rows["2024"]["yoy_pct"] == -57.4
    assert rows["2024"]["caliber_note"] == "Choice口径，1668家"
    assert rows["2023"]["yoy_pct"] is None             # 缺 2022 上年数据
    assert rows["2023"]["caliber_note"] is None

    # 减持指标可编辑；计算列/备注列不接受写入
    entries = fin.validate_row_values("reduction_detail", {"reduction_amount": 4100, "reduction_share": 42.5})
    assert {e["indicator_name"] for e in entries} == {"减持规模", "减持占股权融资"}
    with pytest.raises(ValueError, match="不支持编辑的列"):
        fin.validate_row_values("reduction_detail", {"yoy_pct": 10})
    with pytest.raises(ValueError, match="不支持编辑的列"):
        fin.validate_row_values("reduction_detail", {"caliber_note": "x"})


def test_init_schema_normalizes_legacy_buyback_categories(tmp_path):
    """旧库 `回购`/`回购用途` 分类在启动初始化时归一为 `回购及用途`（含 biz_key 重写，幂等）。"""
    import market_data.storage.core as storage_core

    db = tmp_path / "legacy.db"
    storage.init_schema(db)
    with storage_core.connect(db) as conn:
        conn.execute(
            "INSERT INTO financing_return_observation "
            "(biz_key, year_label, year, is_preliminary, indicator_category, "
            "indicator_name, value, unit, sort_order) VALUES (?,?,?,?,?,?,?,?,?)",
            ("2025|回购|回购金额", "2025", 2025, 0, "回购", "回购金额", 100.0, "亿元", 10),
        )
        conn.execute(
            "INSERT INTO financing_return_observation "
            "(biz_key, year_label, year, is_preliminary, indicator_category, "
            "indicator_name, value, unit, sort_order) VALUES (?,?,?,?,?,?,?,?,?)",
            ("2025|回购用途|注销式", "2025", 2025, 0, "回购用途", "注销式", 30.0, "亿元", 14),
        )
    # 文件 inode 与缓存命中时仍可强制走初始化实现（模拟进程重启后的首次 init_schema）
    storage_core._init_schema_impl(db)
    records = storage.read_financing_records(db)
    assert len(records) == 2
    assert {r["indicator_category"] for r in records} == {"回购及用途"}
    with storage_core.connect(db) as conn:
        keys = {str(r[0]) for r in conn.execute(
            "SELECT biz_key FROM financing_return_observation")}
    assert keys == {"2025|回购及用途|回购金额", "2025|回购及用途|注销式"}
    years, cats = storage.financing_return_filter_options(db)
    assert years == ["2025"] and cats == ["回购及用途"]

    tables = {t["id"]: t for t in fin.build_financing_tables(records)["tables"]}
    row = tables["buyback_detail"]["rows"][0]["values"]
    assert row["buyback_amount"] == 100.0 and row["cancelled_amount"] == 30.0
    assert tables["market_total"]["rows"][0]["values"]["return_scale"] == 30.0

    # 幂等：再次执行迁移计数为 0
    with storage_core.connect(db) as conn:
        assert storage_core._migrate_financing_categories(conn) == 0
    assert len(storage.read_financing_records(db)) == 2


def test_table_delete_targets_and_scoped_entry_deletion(tmp_path):
    """删除范围：明细表仅删除本表展示的指标；市场总量整年移除全部指标。"""
    assert fin.table_delete_targets("market_total") is None
    div_targets = fin.table_delete_targets("dividend_detail")
    assert div_targets == (
        ("分红", "分红公司数"), ("分红", "分红总额"),
        ("分红", "A股公司总数"), ("分红", "分红覆盖率"))
    assert fin.table_delete_targets("buyback_detail") == (
        ("回购及用途", "回购公司数"), ("回购及用途", "回购金额"),
        ("分红", "A股公司总数"), ("回购及用途", "回购覆盖率"),
        ("回购及用途", "股权激励等"), ("回购及用途", "股权激励占比"),
        ("回购及用途", "注销式"), ("回购及用途", "注销占比"))
    assert fin.table_delete_targets("reduction_detail") == (
        ("减持", "减持规模"), ("减持", "减持占股权融资"))
    with pytest.raises(ValueError, match="未知的表格"):
        fin.table_delete_targets("nope")

    db = tmp_path / "fin.db"
    _seed_2025(db)
    # 仅删分红明细对应指标：2025 的 IPO/定增/回购/减持仍在
    res = storage.delete_financing_year_entries(db, "2025", list(div_targets))
    assert res["deleted"] == 4  # 分红公司数/分红总额/A股公司总数/分红覆盖率
    assert res["remaining"] == 13  # 17 - 4
    records = storage.read_financing_records(db)
    cats = {(r["indicator_category"], r["indicator_name"]) for r in records}
    assert ("分红", "分红总额") not in cats and ("分红", "分红公司数") not in cats
    assert ("IPO", "IPO募资") in cats and ("定增", "定增募资") in cats
    assert ("减持", "减持规模") in cats and ("回购及用途", "回购金额") in cats
    tables = {t["id"]: t for t in fin.build_financing_tables(records)["tables"]}
    assert tables["dividend_detail"]["rows"] == []  # 分红指标全删 → 本表不显示 2025 空行
    mt_row = tables["market_total"]["rows"][0]["values"]
    assert mt_row["ipo_amount"] == 1317.7 and mt_row["placement_amount"] == 8244.6
    assert mt_row["dividend_total"] is None and mt_row["buyback_amount"] == 1428.1

    # 无匹配行 / 年度不存在 → ValueError 且不改库
    with pytest.raises(ValueError, match="没有可删除的数据"):
        storage.delete_financing_year_entries(db, "2025", list(div_targets))
    with pytest.raises(ValueError, match="不存在"):
        storage.delete_financing_year_entries(db, "2099", [("分红", "分红总额")])
    before = len(storage.read_financing_records(db))
    with pytest.raises(ValueError, match="没有可删除的指标"):
        storage.delete_financing_year_entries(db, "2025", [])
    assert len(storage.read_financing_records(db)) == before
