"""日交易看板「市场速览」接口（/api/dashboard/glance）测试。"""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data.api import runtime, state
from market_data import app as asgi_app

DATES = ["2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23", "2026-10-26"]
FUT_DATES = DATES[-3:]


def _seed_trade(db_path):
    rows = []
    for i, d in enumerate(DATES):
        rows.append({
            "trade_date": d,
            "total_amount": 10000.0 - i * 100,     # 亿元口径 → 1.00 → 0.96 万亿元
            "concentration5": 42.0 + i,
            "margin_balance": 18000.0 - i * 50,
            "margin_ratio": 245.0,
            "margin_financing_ratio": 80.0,
            "financing_to_float_mv": 2.5,
            "financing_buy_pct": 9.0,
            "turnover_rate": 1.3,
            "debt_investors": 450000,
            "active_investors": 540000,
            "up_count": 2000 + i,
            "down_count": 3000 - i,
            "source_set": "test", "computed_at": "test",
        })
    storage.upsert_trade(db_path, pd.DataFrame(rows), "test")


def _seed_breadth(db_path):
    storage.upsert_trade_high_low(db_path, pd.DataFrame([
        {"trade_date": d, "new_high_cnt": 100 + i, "new_high60_cnt": 50 + i,
         "new_high120_cnt": 20 + i, "new_low_cnt": 900 - i * 10,
         "new_low60_cnt": 300 - i * 5, "new_low120_cnt": 150 - i * 2,
         "source": "test", "collected_at": "test"}
        for i, d in enumerate(DATES)
    ]), "test")
    storage.upsert_trade_ma_statistics(db_path, pd.DataFrame([
        {"trade_date": d, "ma5_above_pct": 40.0 + i, "ma20_above_pct": 35.0 + i,
         "ma60_above_pct": 30.0 + i, "ma5_above_cnt": 2000 + i,
         "ma20_above_cnt": 1800 + i, "ma60_above_cnt": 1500 + i,
         "active_stock_cnt": 5200, "constituent_stock_cnt": 5200,
         "source": "test", "collected_at": "test"}
        for i, d in enumerate(DATES)
    ]), "test")
    storage.upsert_trade_hs300_drawdown(db_path, pd.DataFrame([
        {"trade_date": d, "dd50_ratio": 21.0 + i * 2, "dd50_count": 60 + i * 3,
         "valid_count": 298, "hs300_close": 3800.0 + i * 5,
         "source": "test", "collected_at": "test"}
        for i, d in enumerate(DATES)
    ]), "test")
    storage.upsert_trade_fear_greed(db_path, pd.DataFrame([
        {"trade_date": d, "fear_greed": 30.0 + i * 5.0,
         "source": "test", "collected_at": "test"}
        for i, d in enumerate(DATES)
    ]), "test")


def _seed_index(db_path):
    rows = []
    for i, d in enumerate(DATES):
        rows.append({
            "指数代码": "000001", "指数名称": "上证指数", "交易日期": d,
            "开盘价": 3300, "最高价": 3340, "最低价": 3290,
            "收盘价": 3300.0 + i * 5, "成交量": 1, "涨跌幅(%)": 0.1,
            "数据源": "test", "采集时间": "test",
        })
    for i, d in enumerate(DATES):
        rows.append({
            "指数代码": "990001", "指数名称": "COMEX黄金", "交易日期": d,
            "开盘价": 500, "最高价": 520, "最低价": 490,
            "收盘价": 500.0 + i * 10, "成交量": 1, "涨跌幅(%)": 0.5,
            "数据源": "test", "采集时间": "test",
        })
    storage.upsert_index(db_path, pd.DataFrame(rows), "test")


def _seed_premium(db_path):
    specs = {
        "pe_sh": 3000.0, "pe_hs300": 3800.0, "pe_kc50": 1000.0,
        "pe_cyb": 2000.0, "pe_zzhl": 5000.0, "pe_ndx": 20000.0,
    }
    rows = []
    for code, base in specs.items():
        for i, d in enumerate(DATES):
            rows.append({
                "trade_date": d, "series_code": code,
                "risk_premium": None, "close": base + i * 10,
                "series_name": code, "source": "test", "collected_at": "test",
            })
    storage.upsert_trade_risk_premium(db_path, pd.DataFrame(rows), "test")


def _seed_futures(db_path):
    rows = []
    for k, (code, name, spot) in enumerate((
        ("IF", "沪深300股指期货", "000300"), ("IH", "上证50股指期货", "000016"),
        ("IC", "中证500股指期货", "000905"), ("IM", "中证1000股指期货", "000852"),
    )):
        for j, d in enumerate(FUT_DATES):
            long_oi = 30000 + k * 1000
            short_oi = long_oi + 2000 + j * 100
            settle = 4000.0 + k * 300 + j * 5
            spot_close = settle + 30.0
            rows.append({
                "trade_date": d, "variety": code, "variety_name": name,
                "spot_code": spot, "contract": f"{code}2612",
                "long_oi": long_oi, "short_oi": short_oi,
                "net_position": long_oi - short_oi,
                "futures_settle": settle, "spot_close": spot_close,
                "basis": spot_close - settle,
                "source": "test", "collected_at": "test",
            })
    df = pd.DataFrame(rows)
    storage.upsert_trade_index_futures(db_path, df, "test")
    storage.upsert_trade_index_futures_contracts(db_path, df, "test")


@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    _seed_trade(db_path)
    _seed_breadth(db_path)
    _seed_index(db_path)
    _seed_premium(db_path)
    _seed_futures(db_path)
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    monkeypatch.setattr(runtime, "get_fund_name_map", lambda: {})
    with TestClient(asgi_app) as c:
        yield c


def test_glance_group_contract_and_snapshot(client):
    runtime._invalidate_dash_cache()
    res = client.get("/api/dashboard/glance")
    assert res.status_code == 200
    body = res.json()
    assert body["group"] == "glance"
    assert body["charts"] == []
    assert body["params"] == {}
    g = body["glance"]
    assert [c["title"] for c in g["cards"]] == [
        "量能", "杠杆资金", "市场宽度", "出清与情绪", "期指定价"]
    assert [s["no"] for s in g["sections"]] == ["①", "②", "③", "④"]
    assert [len(s["rows"]) for s in g["sections"]] == [5, 7, 14, 6]
    assert g["focus_names"] == [
        "全A成交额", "成交集中度前5%", "两融余额", "平均维持担保比例",
        "20日新高", "20日新低", "20日均线上方占比", "沪深300回撤超50%占比"]
    assert len(g["inventory"]) == 15
    assert [n["no"] for n in g["notes"]] == ["组织", "口径", "颜色", "实现"]
    assert g["updated"]["index"] == DATES[-1]
    assert g["updated"]["futures"] == FUT_DATES[-1]
    assert g["updated"]["fear_greed"] == DATES[-1]

    again = client.get("/api/dashboard/glance")
    assert again.json()["glance"] == g
    assert again.headers.get("x-dash-cache") == "snapshot"


def test_glance_index_strip_and_futures_values(client):
    runtime._invalidate_dash_cache()
    g = client.get("/api/dashboard/glance").json()["glance"]

    rows = g["index_strip"]["rows"]
    assert [r["name"] for r in rows] == [
        "上证指数", "沪深300", "科创50", "创业板指", "中证红利",
        "纳斯达克100", "美元指数", "COMEX黄金"]
    assert g["index_strip"]["highlight_names"] == ["科创50", "中证红利"]
    sh = rows[0]
    assert sh["date"] == DATES[-1] and sh["close"] == 3040.0
    # 3040 / 3030 − 1 = +0.33%
    assert sh["r1"] == 0.33
    gold = rows[-1]
    assert gold["unit"] == "美元/盎司" and gold["close"] == 540.0
    assert gold["r1"] == 1.89         # 540 / 530 − 1
    usd = rows[6]
    assert usd["close"] is None and usd["date"] == ""

    fut = g["futures"]
    assert [r["code"] for r in fut["rows"]] == ["IF", "IH", "IC", "IM"]
    first = fut["rows"][0]
    assert first["contract"] == "IF2612"
    assert first["settle"] == 4010.0
    assert first["basis"] == 30.0
    assert first["basis_rate"] == 0.74
    # 净仓位：long 30000 − short 32000（最后一日 j=2 → 2000+200）=-2200
    assert first["net"] == -2200
    assert first["net_d1"] == -100
    assert fut["read_html"].startswith("<b>读数：")
    assert "四品种" in fut["read_html"]


def test_glance_fixed_snapshot_ignores_date_params(client):
    """市场速览为固定最新快照：带 months / start / end 仍返回同一份快照。"""
    runtime._invalidate_dash_cache()
    base = client.get("/api/dashboard/glance").json()["glance"]
    res = client.get("/api/dashboard/glance", params={
        "months": 6, "start": DATES[0], "end": DATES[1]})
    assert res.status_code == 200
    assert res.json()["glance"] == base
    assert res.headers.get("x-dash-cache") == "snapshot"


def test_glance_cards_reflect_seeded_direction(client):
    runtime._invalidate_dash_cache()
    g = client.get("/api/dashboard/glance").json()["glance"]
    cards = {c["title"]: c for c in g["cards"]}
    # 成交额逐日递减（0.96 万亿元）且无 MA20（样本不足 20 日）→ 不判缩量/放量，标签回落「量能」
    assert cards["量能"]["tag"] == "量能"
    # 两融余额逐日回落（5 日），连续回落 4 日
    assert cards["杠杆资金"]["tag"] == "连续4日回落"
    assert cards["杠杆资金"]["main"] == "17,800.00"
    # 均线占比均低于 50%
    assert cards["市场宽度"]["tag"] == "均线下方"
    # 回撤占比 29% > 20% 且恐贪指数回升（30 → 50）
    assert cards["出清与情绪"]["tag"] == "出清高位 · 情绪回升"
    assert cards["出清与情绪"]["main"] == "29.00%"
    # 四品种净空且基差为正
    assert cards["期指定价"]["tag"] == "全面净空 · 贴水"
    assert cards["期指定价"]["main"] == "-8,800"
