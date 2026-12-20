"""融资回报数据预览与人工导入接口测试。"""
from __future__ import annotations

import io

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data import app as asgi_app
from market_data.api import runtime, state
from market_data.transfer.financing_importer import SHEET_NAME, TEMPLATE_COLUMNS


def _xlsx(rows: list[list[object]]) -> bytes:
    frame = pd.DataFrame(rows, columns=TEMPLATE_COLUMNS)
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as writer:
        frame.to_excel(writer, index=False, sheet_name=SHEET_NAME)
    return buf.getvalue()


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


def test_financing_import_and_preview_roundtrip(client):
    content = _xlsx([
        [2016, "IPO", "IPO家数", 226, "家", None],
        [2016, "IPO", "IPO募资", 1493.8, "亿元", None],
        ["2026*", "回购用途", "注销占比", 45, "%", "2024新国九条后升至约38%-40%"],
        ["10年合计(16-25)", "IPO", "IPO家数", 2883, "家", "仅含2016-2025"],
    ])
    res = _upload(client, content)
    assert res.status_code == 200
    data = res.json()
    assert data["ok"] is True
    assert data["inserted"] == 3 and data["updated"] == 0
    assert data["total_rows"] == 3 and data["skipped_total"] == 1

    # 明细预览：默认模板顺序（年份升序 + 年度内指标顺序）
    preview = client.get("/api/data/financing").json()
    assert preview["total"] == 3 and preview["pages"] == 1
    assert preview["years"] == ["2016", "2026*"]
    assert preview["categories"] == ["IPO", "回购用途"]
    assert preview["rows"][0] == {
        "年份": "2016", "指标分类": "IPO", "指标名称": "IPO家数",
        "数值": 226, "单位": "家", "口径备注": None,
    }
    assert preview["rows"][-1]["年份"] == "2026*"

    # 筛选：年份 / 分类 / 关键词 / 年份倒序
    assert client.get("/api/data/financing", params={"year": "2026*"}).json()["total"] == 1
    assert client.get("/api/data/financing", params={"category": "IPO"}).json()["total"] == 2
    kw = client.get("/api/data/financing", params={"keyword": "国九条"}).json()
    assert kw["total"] == 1 and kw["rows"][0]["指标名称"] == "注销占比"
    desc = client.get("/api/data/financing", params={"order": "desc"}).json()
    assert desc["rows"][0]["年份"] == "2026*"

    # 分页
    paged = client.get("/api/data/financing", params={"page": 2, "page_size": 2}).json()
    assert paged["total"] == 3 and paged["pages"] == 2 and len(paged["rows"]) == 1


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
    after = client.get("/api/data/financing").json()
    assert after["total"] == 3
    by_key = {(r["年份"], r["指标名称"]): r for r in after["rows"]}
    assert by_key[("2025", "IPO募资")]["数值"] == 1000  # 文件里没有的旧行保留
    assert by_key[("2025", "IPO家数")]["数值"] == 101   # 同键覆盖
    assert by_key[("2027", "IPO家数")]["数值"] == 5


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
