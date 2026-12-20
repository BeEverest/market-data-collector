"""融资回报：人工导入、5 表透视（回购与用途合并）、年份筛选/分页与增删改接口测试。"""
from __future__ import annotations

import io

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data import app as asgi_app
from market_data.api import runtime, state
from market_data.transfer.financing_importer import (
    INDICATOR_ORDER,
    SHEET_NAME,
    TEMPLATE_COLUMNS,
)

INDICATOR_META = {
    "IPO家数": ("IPO", "家"), "IPO募资": ("IPO", "亿元"),
    "定增家次": ("定增", "家次"), "定增募资": ("定增", "亿元"),
    "定增占股权融资": ("定增", "%"),
    "分红公司数": ("分红", "家"), "分红总额": ("分红", "亿元"),
    "分红覆盖率": ("分红", "%"),
    "回购公司数": ("回购及用途", "家"), "回购金额": ("回购及用途", "亿元"),
    "回购覆盖率": ("回购及用途", "%"),
    "股权激励等": ("回购及用途", "亿元"), "股权激励占比": ("回购及用途", "%"),
    "注销式": ("回购及用途", "亿元"), "注销占比": ("回购及用途", "%"),
    "A股公司总数": ("分红", "家"),
    "减持规模": ("减持", "亿元"), "减持占股权融资": ("减持", "%"),
}

YEAR_VALUES = {
    "2016": {
        "IPO家数": 226, "IPO募资": 1000.0,
        "定增家次": 780, "定增募资": 4000.0, "定增占股权融资": 80.0,
        "分红公司数": 1916, "分红总额": 6000.0, "分红覆盖率": 63.3,
        "回购公司数": 11, "回购金额": 50.0, "回购覆盖率": 0.4,
        "股权激励等": 49.0, "股权激励占比": 98.0,
        "注销式": 1.0, "注销占比": 2.0, "A股公司总数": 3029,
        "减持规模": 2748.35, "减持占股权融资": 16.87,
    },
    "2025": {
        "IPO家数": 116, "IPO募资": 1317.7,
        "定增家次": 155, "定增募资": 8244.6, "定增占股权融资": 86.2,
        "分红公司数": 3544, "分红总额": 25186.99, "分红覆盖率": 64.6,
        "回购公司数": 1495, "回购金额": 1428.1, "回购覆盖率": 27.3,
        "股权激励等": 856.9, "股权激励占比": 60.0,
        "注销式": 571.2, "注销占比": 40.0, "A股公司总数": 5484,
        "减持规模": 4000.0, "减持占股权融资": 41.83,
    },
    "2026*": {
        "IPO家数": 142, "IPO募资": 2116.43,
        "定增家次": 206, "定增募资": 5503.1, "定增占股权融资": 72.2,
        "分红公司数": 3472, "分红总额": 24855.03, "分红覆盖率": 62.0,
        "回购公司数": 1486, "回购金额": 1828.05, "回购覆盖率": 26.5,
        "股权激励等": 1005.4, "股权激励占比": 55.0,
        "注销式": 822.6, "注销占比": 45.0, "A股公司总数": 5600,
        "减持规模": 4894.47, "减持占股权融资": "—",
    },
}


def _xlsx(rows: list[list[object]]) -> bytes:
    frame = pd.DataFrame(rows, columns=TEMPLATE_COLUMNS)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        frame.to_excel(writer, index=False, sheet_name=SHEET_NAME)
    return buf.getvalue()


def _xlsx_for(*year_names: str, total_row: bool = False) -> bytes:
    rows: list[list[object]] = []
    for year in year_names:
        vals = YEAR_VALUES[year]
        for name in INDICATOR_ORDER:
            cat, unit = INDICATOR_META[name]
            rows.append([year, cat, name, vals[name], unit, None])
    if total_row:
        rows.append(["10年合计(16-25)", "IPO", "IPO家数", 2883, "家", "仅含2016-2025"])
    return _xlsx(rows)


@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    monkeypatch.setattr(runtime, "get_fund_name_map", lambda: {})
    with TestClient(asgi_app) as c:
        yield c


def _upload(client, content: bytes, name: str = "融资回报.xlsx"):
    return client.post(
        "/api/import/financing",
        files={"file": (name, content,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )


def test_import_and_market_total_preview(client):
    res = _upload(client, _xlsx_for("2016", "2025", "2026*", total_row=True))
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["inserted"] == 54 and data["updated"] == 0 and data["total_rows"] == 54
    assert data["skipped_total"] == 1  # 合计行跳过

    preview = client.get("/api/data/financing").json()
    assert preview["table"] == "market_total"
    assert [t["label"] for t in preview["tables"]] == [
        "市场总量", "定增明细", "分红明细", "回购及用途", "减持明细"]
    assert preview["title"] == "A股IPO·定增·分红·回购 近10年合并主表（含2026年截至目前）"
    labels = [c["label"] for c in preview["columns"]]
    assert labels[-3:] == ["融资规模(亿)", "回报规模(亿)", "净流入(亿)"]
    assert labels[:11] == [
        "IPO家数", "IPO募资(亿)", "定增家次", "定增募资(亿)", "定增占股权融资%",
        "分红公司数", "分红总额(亿)", "分红覆盖率%",
        "回购公司数", "回购金额(亿)", "回购覆盖率%"]
    assert labels[11] == "大股东减持(亿)"
    cols = {c["key"]: c for c in preview["columns"]}
    assert cols["reduction_amount"]["scale"] is True and cols["reduction_amount"]["kind"] == "base"
    assert cols["ipo_amount"]["scale"] is True and cols["ipo_amount"]["kind"] == "base"
    assert cols["financing_scale"]["kind"] == "calc" and cols["financing_scale"]["editable"] is False
    assert cols["return_scale"]["kind"] == "calc" and cols["return_scale"]["editable"] is False
    assert cols["net_inflow"]["kind"] == "calc" and cols["net_inflow"]["editable"] is False
    assert "IPO募资 + 定增募资" in cols["financing_scale"]["formula"]
    assert "分红总额 + 注销式回购" in cols["return_scale"]["formula"]
    assert "分红总额 + 注销式回购 -" in cols["net_inflow"]["formula"]
    assert "大股东减持规模" in cols["net_inflow"]["formula"]
    assert "股权激励等回购" in cols["net_inflow"]["formula"]

    # 默认每页 25 行、年份倒序（最近在前），筛选选项升序
    assert preview["total"] == 3 and preview["pages"] == 1
    assert preview["page"] == 1 and preview["page_size"] == 25
    assert [r["year"] for r in preview["rows"]] == ["2026*", "2025", "2016"]
    assert preview["years"] == ["2016", "2025", "2026*"]
    assert preview["start_year"] == "2016" and preview["end_year"] == "2026*"

    rows = {r["year"]: r for r in preview["rows"]}
    assert rows["2026*"]["preliminary"] is True
    assert rows["2016"]["preliminary"] is False
    v2025 = rows["2025"]["values"]
    assert v2025["ipo_amount"] == 1317.7
    assert v2025["placement_amount"] == 8244.6
    assert v2025["financing_scale"] == 9562.3     # 1317.7 + 8244.6
    assert v2025["return_scale"] == pytest.approx(25758.19)  # 25186.99 + 571.2
    v2026 = rows["2026*"]["values"]
    assert v2026["financing_scale"] == 7619.53
    assert v2026["return_scale"] == 25677.63
    assert v2026["reduction_amount"] == 4894.47
    assert v2026["net_inflow"] == 12158.23  # 25677.63 - (7619.53 + 4894.47 + 1005.4)
    v2025 = rows["2025"]["values"]
    assert v2025["net_inflow"] == pytest.approx(11338.99)  # 25758.19 - (9562.3 + 4000 + 856.9)
    v2016 = rows["2016"]["values"]
    assert v2016["reduction_amount"] == 2748.35
    assert v2016["financing_scale"] == 5000.0
    assert v2016["return_scale"] == 6001.0
    assert v2016["net_inflow"] == -1796.35  # 6001 - (5000 + 2748.35 + 49)


def test_other_four_tables_match_excel_columns_and_values(client):
    assert _upload(client, _xlsx_for("2016", "2025", "2026*")).status_code == 200
    expected = {
        "placement_detail": (
            ["定增家次", "定增募资(亿)", "IPO募资(亿)", "定增占股权融资%"],
            "定增数量与规模明细", {1, 2}),
        "dividend_detail": (
            ["分红公司数", "分红总额(亿)", "A股公司总数", "分红覆盖率%"],
            "现金分红数量与规模明细", {1}),
        "buyback_detail": (
            ["回购公司数", "回购金额(亿)", "A股公司总数", "回购覆盖率%",
             "股权激励等(亿)", "股权激励占比%", "注销式(亿)", "注销占比%"],
            "股份回购及用途明细（数量、规模与用途拆分）", {1}),
        "reduction_detail": (
            ["大股东减持规模(亿)", "同比%", "减持占股权融资%", "口径备注"],
            "大股东减持规模明细（重要股东减持金额，单位：亿元）", {0}),
    }
    for table_id, (labels, title, scale_idx) in expected.items():
        data = client.get("/api/data/financing", params={"table": table_id}).json()
        assert data["table"] == table_id
        assert data["title"] == title
        assert [c["label"] for c in data["columns"]] == labels
        assert {i for i, c in enumerate(data["columns"]) if c["scale"]} == scale_idx
        if table_id == "buyback_detail":
            assert [c["key"] for c in data["columns"] if c.get("accent")] == ["cancelled_pct"]
        assert [r["year"] for r in data["rows"]] == ["2026*", "2025", "2016"]
        row_2025 = data["rows"][1]["values"]
        if table_id == "placement_detail":
            assert [row_2025[k] for k in ("placement_count", "placement_amount", "ipo_amount", "placement_share")] == [155, 8244.6, 1317.7, 86.2]
        elif table_id == "dividend_detail":
            assert [row_2025[k] for k in ("dividend_count", "dividend_total", "a_share_total", "dividend_coverage")] == [3544, 25186.99, 5484, 64.6]
        elif table_id == "buyback_detail":
            assert [row_2025[k] for k in (
                "buyback_count", "buyback_amount", "a_share_total", "buyback_coverage",
                "equity_incentive_amount", "equity_incentive_pct",
                "cancelled_amount", "cancelled_pct")] == [
                1495, 1428.1, 5484, 27.3, 856.9, 60, 571.2, 40]
        elif table_id == "reduction_detail":
            assert [row_2025[k] for k in ("reduction_amount", "yoy_pct", "reduction_share", "caliber_note")] == [4000, None, 41.83, None]
            row_2026 = data["rows"][0]["values"]
            assert row_2026["reduction_amount"] == 4894.47
            assert row_2026["yoy_pct"] is None            # 初步值不计算同比
            assert row_2026["reduction_share"] is None    # 模板「—」入库为空
        else:
            assert [row_2025[k] for k in ("equity_incentive_amount", "equity_incentive_pct", "cancelled_amount", "cancelled_pct", "buyback_amount")] == [856.9, 60, 571.2, 40, 1428.1]


def test_year_range_filter_and_pagination(client):
    assert _upload(client, _xlsx_for("2016", "2025", "2026*")).status_code == 200
    narrowed = client.get(
        "/api/data/financing",
        params={"start_year": "2025", "end_year": "2026*"},
    ).json()
    assert narrowed["total"] == 2
    assert [r["year"] for r in narrowed["rows"]] == ["2026*", "2025"]
    assert narrowed["start_year"] == "2025" and narrowed["end_year"] == "2026*"
    assert narrowed["years"] == ["2016", "2025", "2026*"]  # 筛选选项仍给全量

    # 单边区间
    only_new = client.get("/api/data/financing", params={"start_year": "2026*"}).json()
    assert [r["year"] for r in only_new["rows"]] == ["2026*"]
    # 非法/倒置区间
    bad_order = client.get(
        "/api/data/financing",
        params={"start_year": "2026*", "end_year": "2025"},
    )
    assert bad_order.status_code == 400
    assert "起始年份不能晚于结束年份" in bad_order.json()["detail"]
    bad_fmt = client.get("/api/data/financing", params={"start_year": "abc"})
    assert bad_fmt.status_code == 400 and "4 位年份" in bad_fmt.json()["detail"]

    # 分页：page_size=1 共 3 页，第 2 页=2025；page_size=2 第 2 页=2016
    p1 = client.get("/api/data/financing", params={"page": 2, "page_size": 1}).json()
    assert p1["total"] == 3 and p1["pages"] == 3 and p1["page"] == 2 and p1["page_size"] == 1
    assert [r["year"] for r in p1["rows"]] == ["2025"]
    p2 = client.get("/api/data/financing", params={"page": 2, "page_size": 2}).json()
    assert [r["year"] for r in p2["rows"]] == ["2016"]
    # 未知表格回退市场总量
    assert client.get("/api/data/financing", params={"table": "nope"}).json()["table"] == "market_total"


def test_financing_incremental_import_keeps_old_rows(client):
    first = _xlsx([
        [2025, "IPO", "IPO家数", 100, "家", None],
        [2025, "IPO", "IPO募资", 1000, "亿元", "old"],
    ])
    assert _upload(client, first).json()["inserted"] == 2

    second = _xlsx([
        [2025, "IPO", "IPO家数", 101, "家", "new"],
        [2027, "IPO", "IPO家数", 5, "家", None],
    ])
    res = _upload(client, second, "增量.xlsx").json()
    assert res["ok"] is True and res["inserted"] == 1 and res["updated"] == 1

    data = client.get("/api/data/financing").json()
    assert [r["year"] for r in data["rows"]] == ["2027", "2025"]
    v2025 = data["rows"][1]["values"]
    assert v2025["ipo_count"] == 101
    assert v2025["ipo_amount"] == 1000  # 文件里没有的旧行保留
    assert v2025["placement_count"] is None
    v2027 = data["rows"][0]["values"]
    assert v2027["ipo_count"] == 5 and v2027["ipo_amount"] is None


def test_financing_import_rejects_invalid_requests(client):
    bad_ext = _upload(client, b"not excel", "融资回报.csv")
    assert bad_ext.status_code == 400
    assert "仅支持 .xlsx/.xlsm 文件" in bad_ext.json()["detail"]

    empty = _upload(client, b"", "融资回报.xlsx")
    assert empty.status_code == 400 and "文件为空" in empty.json()["detail"]

    bad_data = _xlsx([[2025, "IPO", "IPO家数", "abc", "家", None]])
    bad = _upload(client, bad_data)
    assert bad.status_code == 400
    detail = bad.json()["detail"]
    assert "数据校验失败" in detail and "第2行" in detail

    # 失败不落库
    assert client.get("/api/data/financing").json()["total"] == 0


def _crud_payload(table: str, year: str, values: dict[str, object]) -> dict[str, object]:
    return {"table": table, "year": year, "values": values}


def test_crud_add_edit_delete_and_cross_table_sync(client):
    assert _upload(client, _xlsx_for("2025")).status_code == 200

    # 1) 从「定增明细」新增 2027 年度（仅填该表 4 项）
    res = client.post("/api/data/financing/rows", json=_crud_payload(
        "placement_detail", "2027",
        {"placement_count": 10, "placement_amount": 100.5,
         "ipo_amount": 50, "placement_share": 80},
    ))
    assert res.status_code == 200
    assert res.json()["ok"] is True and res.json()["inserted"] == 4

    mt = client.get("/api/data/financing").json()
    assert [r["year"] for r in mt["rows"]] == ["2027", "2025"]
    assert mt["years"] == ["2025", "2027"]
    row_2027 = mt["rows"][0]
    assert row_2027["preliminary"] is False
    v = row_2027["values"]
    assert v["placement_count"] == 10 and v["placement_amount"] == 100.5
    assert v["ipo_amount"] == 50 and v["placement_share"] == 80
    assert v["financing_scale"] == 150.5       # 50 + 100.5
    assert v["ipo_count"] is None and v["return_scale"] is None
    # 2027 尚未写入回购及用途指标 → 该表不显示 2027 空行（年份筛选仍包含 2027）
    usage = client.get("/api/data/financing", params={"table": "buyback_detail"}).json()
    assert [r["year"] for r in usage["rows"]] == ["2025"]
    assert mt["years"] == ["2025", "2027"]

    # 2) 编辑 2027（定增明细）：4 项均为已有指标 → 全部为 updated
    res = client.put("/api/data/financing/rows", json=_crud_payload(
        "placement_detail", "2027",
        {"placement_count": 11, "placement_amount": 120.5,
         "ipo_amount": 60, "placement_share": 70},
    ))
    assert res.status_code == 200
    assert res.json()["updated"] == 4 and res.json()["inserted"] == 0
    mt = client.get("/api/data/financing").json()
    v = mt["rows"][0]["values"]
    assert v["financing_scale"] == 180.5       # 60 + 120.5
    assert v["placement_count"] == 11

    # 3) 在「回购及用途」编辑 2027：补建 5 项新指标，市场总量回报规模同步
    res = client.put("/api/data/financing/rows", json=_crud_payload(
        "buyback_detail", "2027",
        {"equity_incentive_amount": 30, "equity_incentive_pct": 70,
         "cancelled_amount": 10, "cancelled_pct": 30, "buyback_amount": 40},
    ))
    assert res.status_code == 200
    assert res.json()["inserted"] == 5 and res.json()["updated"] == 0
    mt = client.get("/api/data/financing").json()
    v = mt["rows"][0]["values"]
    assert v["buyback_amount"] == 40
    assert v["return_scale"] == 10.0           # 分红总额缺省 + 注销式 10
    # 共享指标：回购金额在回购明细同为 40
    bb = client.get("/api/data/financing", params={"table": "buyback_detail"}).json()
    assert bb["rows"][0]["values"]["buyback_amount"] == 40

    # 4) 清空指标值（置空后显示 None，不删行）
    res = client.put("/api/data/financing/rows", json=_crud_payload(
        "placement_detail", "2027",
        {"placement_count": None, "placement_amount": 120.5,
         "ipo_amount": 60, "placement_share": 70},
    ))
    assert res.status_code == 200 and res.json()["updated"] == 4
    mt = client.get("/api/data/financing").json()
    assert mt["rows"][0]["values"]["placement_count"] is None
    assert mt["rows"][0]["values"]["financing_scale"] == 180.5

    # 5) 在市场总量删除整年：5 张表同步消失
    deleted = client.request(
        "DELETE", "/api/data/financing/rows",
        json={"table": "market_total", "year": "2027"})
    assert deleted.status_code == 200
    assert deleted.json()["ok"] is True and deleted.json()["deleted"] == 9  # 定增 4 + 回购及用途 5
    assert deleted.json()["table"] == "market_total" and deleted.json()["remaining"] == 0
    after = client.get("/api/data/financing").json()
    assert [r["year"] for r in after["rows"]] == ["2025"]
    assert after["years"] == ["2025"]
    assert client.get("/api/data/financing", params={"table": "buyback_detail"}).json()["rows"][0]["year"] == "2025"
    # 再次删除返回 400
    again = client.request(
        "DELETE", "/api/data/financing/rows", json={"table": "market_total", "year": "2027"})
    assert again.status_code == 400 and "不存在" in again.json()["detail"]
    # 未指定表格 → 400 未知的表格
    missing = client.request(
        "DELETE", "/api/data/financing/rows", json={"year": "2025"})
    assert missing.status_code == 400 and "未知的表格" in missing.json()["detail"]


def test_crud_delete_scoped_to_current_table(client):
    """在「分红明细」删除 2026*：只移除分红相关指标，IPO/定增/回购/减持数据保留。"""
    assert _upload(client, _xlsx_for("2025", "2026*")).status_code == 200

    res = client.request(
        "DELETE", "/api/data/financing/rows",
        json={"table": "dividend_detail", "year": "2026*"})
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True and data["table"] == "dividend_detail"
    assert data["deleted"] == 4  # 分红公司数/分红总额/A股公司总数/分红覆盖率
    assert data["remaining"] == 14  # 18 - 4

    # 分红明细 2026* 行消失（本表无数据不再显示空行）；市场总量 2026* 行仍在，分红列为空、IPO/定增正常
    div = client.get("/api/data/financing", params={"table": "dividend_detail"}).json()
    assert [r["year"] for r in div["rows"]] == ["2025"]
    mt = client.get("/api/data/financing").json()
    assert [r["year"] for r in mt["rows"]] == ["2026*", "2025"]
    row_2026 = next(r for r in mt["rows"] if r["year"] == "2026*")
    v = row_2026["values"]
    assert v["ipo_count"] == 142 and v["ipo_amount"] == 2116.43
    assert v["placement_amount"] == 5503.1 and v["placement_share"] == 72.2
    assert v["dividend_count"] is None and v["dividend_total"] is None
    assert v["dividend_coverage"] is None
    assert v["buyback_amount"] == 1828.05 and v["reduction_amount"] == 4894.47

    # 回购及用途、减持明细的 2026* 仍在
    bb = client.get("/api/data/financing", params={"table": "buyback_detail"}).json()
    assert [r["year"] for r in bb["rows"]] == ["2026*", "2025"]
    assert bb["rows"][0]["values"]["buyback_amount"] == 1828.05
    red = client.get("/api/data/financing", params={"table": "reduction_detail"}).json()
    assert red["rows"][0]["year"] == "2026*"

    # 在「减持明细」删除 2026*：只删减持 2 项，其它表（含回购）数据不受影响
    res2 = client.request(
        "DELETE", "/api/data/financing/rows",
        json={"table": "reduction_detail", "year": "2026*"})
    assert res2.status_code == 200 and res2.json()["deleted"] == 2
    red_after = client.get("/api/data/financing", params={"table": "reduction_detail"}).json()
    assert [r["year"] for r in red_after["rows"]] == ["2025"]
    mt_after = client.get("/api/data/financing").json()
    row_2026 = next(r for r in mt_after["rows"] if r["year"] == "2026*")
    assert row_2026["values"]["ipo_amount"] == 2116.43
    assert row_2026["values"]["reduction_amount"] is None

    # 重复删除本表已无数据的年度：400，不误删其它表
    again = client.request(
        "DELETE", "/api/data/financing/rows",
        json={"table": "dividend_detail", "year": "2026*"})
    assert again.status_code == 400 and "没有可删除的数据" in again.json()["detail"]
    mt_still = client.get("/api/data/financing").json()
    assert mt_still["rows"][0]["values"]["ipo_amount"] == 2116.43


def test_crud_validation_errors_leave_data_unchanged(client):
    assert _upload(client, _xlsx_for("2025")).status_code == 200
    cases = [
        ("POST", _crud_payload("market_total", "2025", {"ipo_count": 1}), "已存在"),
        ("POST", _crud_payload("market_total", "2027Q1", {"ipo_count": 1}), "4 位年份"),
        ("POST", _crud_payload("nope", "2027", {"ipo_count": 1}), "未知的表格"),
        ("POST", _crud_payload("market_total", "2027", {"financing_scale": 100}), "不支持编辑的列"),
        ("POST", _crud_payload("market_total", "2027", {"unknown_key": 1}), "不支持编辑的列"),
        ("POST", _crud_payload("market_total", "2027", {"ipo_count": "abc"}), "必须是数字"),
        ("POST", _crud_payload("market_total", "2027", {"placement_share": 100.5}), "0–100"),
        ("POST", _crud_payload("market_total", "2027", {"ipo_count": None}), "至少填写一个指标数值"),
        ("POST", {"table": "market_total", "year": "2027", "values": []}, "必须是对象"),
        ("PUT", _crud_payload("market_total", "2099", {"ipo_count": 1}), "不存在"),
        ("PUT", _crud_payload("nope", "2025", {"ipo_count": 1}), "未知的表格"),
        ("DELETE", {"table": "market_total", "year": "2099"}, "不存在"),
        ("DELETE", {"table": "nope", "year": "2025"}, "未知的表格"),
        ("DELETE", {"table": "market_total", "year": "bad"}, "4 位年份"),
        ("DELETE", {"year": "bad"}, "未知的表格"),
    ]
    for method, payload, msg in cases:
        if method == "POST":
            resp = client.post("/api/data/financing/rows", json=payload)
        elif method == "PUT":
            resp = client.put("/api/data/financing/rows", json=payload)
        else:
            resp = client.request("DELETE", "/api/data/financing/rows", json=payload)
        assert resp.status_code == 400, (method, payload, resp.text)
        assert msg in resp.json()["detail"], (method, payload, resp.json())
    # 所有失败均未写入/改动数据
    data = client.get("/api/data/financing").json()
    assert data["total"] == 1 and data["rows"][0]["year"] == "2025"
    assert data["rows"][0]["values"]["ipo_count"] == 116
