"""权益溢价 4 序列：百分位重算、接口预览与估值看板联动。"""
from __future__ import annotations

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data import app as asgi_app
from market_data.api import runtime, state

DATES = ["2026-11-18", "2026-11-19", "2026-11-20", "2026-11-21", "2026-11-22"]


@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    storage.save_etf_config(db_path, config["etf"])
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    monkeypatch.setattr(runtime, "get_fund_name_map", lambda: {})
    with TestClient(asgi_app) as c:
        yield c


def _seed_premium(db_path) -> None:
    values = {
        "hs300_fed": ([4.0, 5.0, 6.0, 7.0, 8.0], 3900.0),
        "wind_a_fed": ([2.0, 3.0, 4.0, 5.0, 6.0], 5000.0),
        "hs300_dividend": ([1.0, 2.0, 3.0, 4.0, 5.0], 3900.0),
        "wind_a_dividend": ([0.5, 1.5, 2.5, 3.5, 4.5], 5000.0),
    }
    rows = []
    for code, (vals, close) in values.items():
        for day, v in zip(DATES, vals):
            rows.append({
                "trade_date": day, "series_code": code,
                "risk_premium": v, "ratio": 3.0, "close": close,
                "avg": 5.0, "upper1std": 6.0, "lower1std": 4.0,
                "upper2std": 7.0, "lower2std": 3.0,
                "source": "韭圈儿·股债性价比(FED/股息溢价)",
                "collected_at": "2026-11-23 08:00:00",
            })
    storage.upsert_trade_risk_premium(db_path, pd.DataFrame(rows), "seed")


class TestPremiumPercentileApi:
    def test_recompute_then_preview_latest_and_dashboard(self, client, db_path):
        _seed_premium(db_path)
        # 未重算前百分位表为空
        before = client.get("/api/data/premium-percentile").json()
        assert before["total"] == 0 and before["rows"] == []
        assert len(before["series"]) == 4

        # 全量重算同时生成权益溢价百分位
        recalc = client.post("/api/trade/recompute", json={"full": True})
        assert recalc.status_code == 200 and recalc.json()["ok"] is True

        # 百分位预览：一行 = 交易日 × 指标，日期倒序，4×5=20 行
        data = client.get("/api/data/premium-percentile").json()
        assert data["total"] == 20
        assert data["columns"] == ["交易日期", "指标", "当日溢价率(%)",
                                   "近半年", "近1年", "近3年", "近5年", "近10年", "全部"]
        assert [w["label"] for w in data["windows"]] == [
            "近半年", "近1年", "近3年", "近5年", "近10年", "全部"]
        first = data["rows"][0]
        assert first["trade_date"] == "2026-11-22"
        assert first["series_code"] == "hs300_fed"
        assert first["series_name"] == "沪深300风险溢价"
        assert first["value"] == pytest.approx(8.0)
        assert first["pct_all"] == pytest.approx(90.0)
        assert first["n_all"] == 5 and first["n_10y"] == 5
        assert {r["series_code"] for r in data["rows"]} == {
            "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend"}

        # 指标筛选 + 日期区间 + 分页 + 升序
        filtered = client.get(
            "/api/data/premium-percentile?series=wind_a_fed&start=2026-11-20&end=2026-11-22"
        ).json()
        assert filtered["total"] == 3
        assert all(r["series_code"] == "wind_a_fed" for r in filtered["rows"])
        assert [r["trade_date"] for r in filtered["rows"]] == [
            "2026-11-22", "2026-11-21", "2026-11-20"]
        page2 = client.get(
            "/api/data/premium-percentile?page=2&page_size=4&order=asc").json()
        assert page2["total"] == 20 and page2["pages"] == 5
        assert [r["trade_date"] for r in page2["rows"]][0] == "2026-11-19"
        assert client.get("/api/data/premium-percentile?series=bad").status_code == 400

        # 数据预览·日交易：risk_premium 长表透视为 4 指标宽表
        wide = client.get("/api/data/trade?code=risk_premium").json()
        assert wide["total"] == 5
        row = wide["rows"][0]
        assert row["交易日期"] == "2026-11-22"
        assert row["万得全A风险溢价(%)"] == pytest.approx(6.0)
        assert row["万得全A股息溢价(%)"] == pytest.approx(4.5)
        assert row["沪深300风险溢价(%)"] == pytest.approx(8.0)
        assert row["沪深300股息溢价(%)"] == pytest.approx(5.0)
        assert row["万得全A收盘"] == pytest.approx(5000.0)
        assert row["沪深300收盘"] == pytest.approx(3900.0)
        assert "韭圈儿" in row["数据来源"]
        assert row["采集时间"] == "2026-11-23 08:00:00"
        # 数据预览 tab 也能读到百分位（与独立接口同口径）
        via_trade = client.get("/api/data/trade?code=premium_percentile").json()
        assert via_trade["total"] == 20

        # 原始长表仍保留全部字段供审计
        raw = client.get("/api/trade/raw?table=risk_premium").json()
        assert raw["total"] == 20
        assert {r["series_code"] for r in raw["rows"]} == {
            "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend"}

        # 交易计算页最新值接口：带最新交易日百分位矩阵
        latest = client.get("/api/trade/latest").json()
        pct = latest["percentiles"]
        assert pct["date"] == "2026-11-22"
        assert len(pct["rows"]) == 4
        assert [r["series_code"] for r in pct["rows"]] == [
            "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend"]
        assert pct["rows"][0]["pct_6m"] == pytest.approx(90.0)
        assert pct["rows"][0]["n_6m"] == 5

        # 估值看板：5 图（1 通道 + 4 指标 × 6 窗口百分位），摘要带 4 指标矩阵
        dash = client.get("/api/dashboard/valuation").json()
        assert [c["id"] for c in dash["charts"]] == [
            "val_fed_band", "val_fed_percentile", "val_wind_fed_percentile",
            "val_hs300_dividend_percentile", "val_wind_dividend_percentile"]
        prem = dash["summary"]["premiums"]
        assert len(prem) == 4
        assert prem[0]["series_code"] == "hs300_fed"
        assert prem[0]["windows"]["all"] == 90.0
        assert prem[0]["samples"]["all"] == 5
        assert [s["name"] for s in dash["charts"][1]["series"]] == [
            "近半年", "近1年", "近3年", "近5年", "近10年", "全部", "沪深300"]

    def test_single_day_recompute_keeps_other_percentile_rows(self, client, db_path):
        _seed_premium(db_path)
        client.post("/api/trade/recompute", json={"full": True})
        # 修改某日原始值后只重算该交易日：其余日期百分位保留
        with storage.connect(db_path) as conn:
            conn.execute(
                "UPDATE trade_risk_premium_raw SET risk_premium=99.0 "
                "WHERE series_code='hs300_fed' AND trade_date='2026-11-22'")
        res = client.post("/api/trade/recompute", json={"trade_date": "2026-11-22"})
        assert res.status_code == 200
        data = client.get(
            "/api/data/premium-percentile?series=hs300_fed").json()
        assert data["total"] == 5
        last = data["rows"][0]
        assert last["value"] == pytest.approx(99.0)
        rows = storage.read_trade_premium_percentile(db_path, series_code="hs300_fed")
        assert len(rows) == 5

    def test_trade_observation_uses_hs300_fed_only(self, client, db_path):
        """4 序列长表不能把其它序列混进交易宽表 risk_premium 列。"""
        _seed_premium(db_path)
        client.post("/api/trade/recompute", json={"full": True})
        df = storage.read_trade(db_path)
        row = df[df["trade_date"] == "2026-11-22"].iloc[0]
        assert row["risk_premium"] == pytest.approx(8.0)
