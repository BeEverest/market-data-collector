"""市场宽度与出清度看板接口（/api/dashboard/breadth）测试。"""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data.api import runtime, state
from market_data import app as asgi_app

DATES = ["2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23", "2026-10-26"]


@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    storage.upsert_index(db_path, pd.DataFrame([
        {"指数代码": "000001", "指数名称": "上证指数", "交易日期": d,
         "开盘价": 3300, "最高价": 3340, "最低价": 3290,
         "收盘价": 3300.0 + i * 5, "成交量": 1, "涨跌幅(%)": 0.1,
         "数据源": "test", "采集时间": "test"}
        for i, d in enumerate(DATES)
    ]), "test")
    storage.upsert_trade_high_low(db_path, pd.DataFrame([
        {"trade_date": d, "new_high_cnt": 100 + i, "new_high60_cnt": 50 + i,
         "new_high120_cnt": 20 + i, "new_low_cnt": 500 + i,
         "new_low60_cnt": 200 + i, "new_low120_cnt": 100 + i,
         "source": "test", "collected_at": "test"}
        for i, d in enumerate(DATES)
    ]), "test")
    storage.upsert_trade_ma_statistics(db_path, pd.DataFrame([
        {"trade_date": d, "ma5_above_pct": 40.0 + i, "ma20_above_pct": 35.0 + i,
         "ma60_above_pct": 30.0 + i, "ma5_above_cnt": 2000 + i,
         "ma20_above_cnt": 1800 + i, "ma60_above_cnt": 1500 + i,
         "active_stock_cnt": 5000, "constituent_stock_cnt": 5000,
         "source": "test", "collected_at": "test"}
        for i, d in enumerate(DATES)
    ]), "test")
    storage.upsert_trade_hs300_drawdown(db_path, pd.DataFrame([
        {"trade_date": d, "dd50_ratio": 10.0 + i, "dd50_count": 30 + i,
         "valid_count": 298, "hs300_close": 3800.0 + i,
         "source": "test", "collected_at": "test"}
        for i, d in enumerate(DATES)
    ]), "test")
    storage.upsert_trade_fear_greed(db_path, pd.DataFrame([
        {"trade_date": d, "fear_greed": 35.78 - i * 2.0,
         "source": "韭圈儿·恐贪指数(fear-greed)", "collected_at": "2026-10-27 17:00:00"}
        for i, d in enumerate(DATES)
    ]), "test")
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    monkeypatch.setattr(runtime, "get_fund_name_map", lambda: {})
    with TestClient(asgi_app) as c:
        yield c


def test_breadth_group_contract_and_charts(client):
    runtime._invalidate_dash_cache()
    res = client.get("/api/dashboard/breadth?months=36")
    assert res.status_code == 200
    data = res.json()
    assert data["group"] == "breadth"
    assert isinstance(data["cached"], bool) and data["data_version"]
    charts = data["charts"]
    assert [c["id"] for c in charts] == [
        "breadth_high", "breadth_low", "breadth_ma_pct", "breadth_ma_cnt", "breadth_hs300_dd50"]
    high = charts[0]
    assert high["layout"] == "breadth_split" and high["pct_lines"] is True
    assert [s["name"] for s in high["series"]] == ["20日新高", "60日新高", "120日新高"]
    assert [p[0] for p in high["index_data"]] == DATES
    assert charts[3]["bar"] is True
    assert charts[4]["mark_lines"][0]["y"] == 20
    # 图1 上图叠加恐贪指数：右轴 0–100、青色线、五档情绪定义
    fg = high["fear_greed"]
    assert fg["name"] == "恐贪指数" and fg["color"] == "#22d3ee"
    assert fg["min"] == 0 and fg["max"] == 100
    assert [p[0] for p in fg["data"]] == DATES
    assert fg["data"][0] == [DATES[0], 35.78]
    assert [m["label"] for m in fg["moods"]] == [
        "极度恐惧", "恐惧", "中立", "贪婪", "极度贪婪"]
    assert all("fear_greed" not in c for c in charts[1:])
    # 图5 三列（ratio + 2 个辅助列）同源
    dd_series = {s["key"]: s for s in charts[4]["series"]}
    assert {"ratio", "dd50_count", "valid_count"} <= set(dd_series)
    assert dd_series["ratio"]["data"][-1] == [DATES[-1], 14.0]


def test_breadth_chart1_index_from_index_daily_extra_dates(client, db_path):
    """图1 上证指数直接取指数日线（000001）：指数多出的交易日也进入图1 指数序列。"""
    import market_data.storage as storage
    storage.upsert_index(db_path, pd.DataFrame([
        {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-10-19",
         "开盘价": 3290, "最高价": 3300, "最低价": 3280, "收盘价": 3295.0,
         "成交量": 1, "涨跌幅(%)": 0.1, "数据源": "test", "采集时间": "test"},
    ]), "test")
    runtime._invalidate_dash_cache()
    res = client.get("/api/dashboard/breadth?months=36")
    assert res.status_code == 200
    high = res.json()["charts"][0]
    assert [p[0] for p in high["index_data"]][:2] == ["2026-10-19", DATES[0]]
    assert high["index_data"][0] == ["2026-10-19", 3295.0]
    # 图2 仍按新低指标日期对齐
    low = res.json()["charts"][1]
    assert [p[0] for p in low["index_data"]] == DATES


def test_breadth_custom_range_slices_fear_greed(client):
    runtime._invalidate_dash_cache()
    res = client.get("/api/dashboard/breadth?start=2026-10-21&end=2026-10-23")
    assert res.status_code == 200
    fg = res.json()["charts"][0]["fear_greed"]
    assert [p[0] for p in fg["data"]] == ["2026-10-21", "2026-10-22", "2026-10-23"]
    assert fg["data"][0][1] == 33.78


def test_trade_preview_fear_greed_with_mood_column(client):
    runtime._invalidate_dash_cache()
    res = client.get("/api/data/trade?code=fear_greed&order=asc")
    assert res.status_code == 200
    body = res.json()
    assert body["total"] == len(DATES)
    cols = [c for c in body["rows"][0].keys() if c != "业务键"]
    assert cols == ["交易日期", "恐贪指数", "情绪档位", "数据来源", "采集时间"]
    first = body["rows"][0]
    assert first["恐贪指数"] == 35.78 and first["情绪档位"] == "中立"
    # 情绪档位随数值映射：第 5 天 27.78 → 恐惧
    last = body["rows"][-1]
    assert last["恐贪指数"] == 27.78 and last["情绪档位"] == "恐惧"


def test_breadth_custom_range_slices_series_and_index(client):
    runtime._invalidate_dash_cache()
    res = client.get("/api/dashboard/breadth?start=2026-10-21&end=2026-10-23")
    assert res.status_code == 200
    charts = res.json()["charts"]
    for c in charts:
        vis = [s for s in c["series"] if not s.get("aux")]
        assert [p[0] for p in vis[0]["data"]] == ["2026-10-21", "2026-10-22", "2026-10-23"], c["id"]
        assert [p[0] for p in c["index_data"]] == ["2026-10-21", "2026-10-22", "2026-10-23"]


def test_breadth_window_months_filters(client):
    runtime._invalidate_dash_cache()
    # 默认窗口（近3年）包含全部样本
    data = client.get("/api/dashboard/breadth?months=36&start=2023-12-29&end=2026-12-29").json()
    first = [s for s in data["charts"][0]["series"] if not s.get("aux")][0]
    assert first["data"][0][0] == DATES[0]
    # 自定义短区间只保留最后两天
    data2 = client.get("/api/dashboard/breadth?start=2026-10-23&end=2026-10-26").json()
    first2 = [s for s in data2["charts"][0]["series"] if not s.get("aux")][0]
    assert [p[0] for p in first2["data"]] == ["2026-10-23", "2026-10-26"]
