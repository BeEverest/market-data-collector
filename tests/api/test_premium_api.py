"""权益溢价与中证红利 7 序列：派生、百分位重算、接口预览与估值看板联动。"""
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
        "csi_dividend_fed": ([3.0, 4.0, 5.0, 6.0, 7.0], 5500.0),
        "csi_dividend_yield": ([2.0, 3.0, 4.0, 5.0, 6.0], 5500.0),
        # 派生存量：股息率 − 当日 cn_10y(1.0) = [1,2,3,4,5]
        "csi_dividend": ([1.0, 2.0, 3.0, 4.0, 5.0], 5500.0),
    }
    rows = []
    for code, (vals, close) in values.items():
        source = ("韭圈儿·指数估值(风险溢价/股息率)"
                  if code.startswith("csi_") else "韭圈儿·股债性价比(FED/股息溢价)")
        if code == "csi_dividend":
            source = "派生：中证红利股息率 − 中债10年期国债收益率"
        for day, v in zip(DATES, vals):
            rows.append({
                "trade_date": day, "series_code": code,
                "risk_premium": v, "ratio": 3.0, "close": close,
                "avg": 5.0, "upper1std": 6.0, "lower1std": 4.0,
                "upper2std": 7.0, "lower2std": 3.0,
                "source": source,
                "collected_at": "2026-11-23 08:00:00",
            })
    storage.upsert_trade_risk_premium(db_path, pd.DataFrame(rows), "seed")
    bond_rows = [{"trade_date": day, "cn_10y": 1.0, "source": "测试",
                  "collected_at": "2026-11-23 08:00:00"} for day in DATES]
    storage.upsert_trade_bond_yield(db_path, pd.DataFrame(bond_rows), "seed")


class TestValuationWindowStats:
    """估值接口：默认近3年；快捷窗口/自定义区间命中快照切片后 stats 必须随区间重算。"""

    OLD_DATE = "2024-01-15"

    def _seed_with_old(self, db_path):
        _seed_premium(db_path)
        rows = [{
            "trade_date": self.OLD_DATE, "series_code": code,
            "risk_premium": old_v, "ratio": 3.0, "close": close,
            "avg": 5.0, "upper1std": 6.0, "lower1std": 4.0,
            "upper2std": 7.0, "lower2std": 3.0,
            "source": "测试", "collected_at": "2024-01-16 08:00:00",
        } for code, old_v, close in (
            ("hs300_fed", 2.0, 3900.0), ("wind_a_fed", 1.0, 5000.0),
            ("hs300_dividend", 0.5, 3900.0), ("wind_a_dividend", 0.2, 5000.0),
        )]
        storage.upsert_trade_risk_premium(db_path, pd.DataFrame(rows), "seed")

    def _build_book(self, db_path):
        """同步构建测试库的快照册，避免模块导入期预热线程（读生产配置）干扰。"""
        from market_data.api import dashboard as dash_api, runtime
        cfg = runtime._cfg()
        dash_api._BOOK.invalidate()
        dash_api._BOOK._build_now(lambda: dash_api._build_book(db_path, cfg))
        key12 = dash_api.dash_snapshot.snapshot_key("valuation", "", "", "", 12)
        assert dash_api._BOOK.get(key12) is not None

    def test_default_3y_and_windows_recompute_stats(self, client, db_path):
        self._seed_with_old(db_path)
        # 同步构建全量快照（含各展示窗口预切片副本），随后窗口请求命中快照
        self._build_book(db_path)

        # 默认 = 近3年（36 个月）：包含 2024-01-15 与 2026-11 共 6 个交易日
        default = client.get("/api/dashboard/valuation")
        assert default.status_code == 200
        assert default.headers.get("x-dash-cache") == "snapshot"
        d = default.json()
        assert d["params"]["months"] == 36
        st = d["charts"][0]["stats"]
        assert st["n"] == 6 and st["date"] == "2026-11-22" and st["value"] == 8.0
        # 样本 [2,4,5,6,7,8]：均值 32/6；p10/p90 = 3.0/7.5；
        # 最新值 8 为最大 → (5+0.5×1)/6×100 = 91.67
        assert st["mean"] == pytest.approx(5.3333)
        assert st["p10"] == pytest.approx(3.0)
        assert st["p90"] == pytest.approx(7.5)
        assert st["cur_pct"] == pytest.approx(91.67)
        # 曲线点也包含早期样本
        assert [p[0] for p in d["charts"][0]["series"][0]["data"]][0] == self.OLD_DATE

        # 近1年（12 个月，命中预生成窗口副本）：仅 2026-11 的 5 天，stats 随切片重算
        near = client.get("/api/dashboard/valuation?months=12")
        assert near.headers.get("x-dash-cache") == "snapshot"
        st12 = near.json()["charts"][0]["stats"]
        assert st12["n"] == 5
        assert st12["mean"] == pytest.approx(6.0)
        assert st12["cur_pct"] == pytest.approx(90.0)
        assert [p[0] for p in near.json()["charts"][0]["series"][0]["data"]][0] == "2026-11-18"

        # 自定义区间（走切片回退）：3 天 [6,7,8] → 均值 7、10/20/50/80/90 分位
        # 6.2/6.4/7/7.6/7.8、当前百分位 83.33%
        custom = client.get(
            "/api/dashboard/valuation?months=12&start=2026-11-20&end=2026-11-22").json()
        stc = custom["charts"][0]["stats"]
        assert stc["n"] == 3 and stc["date"] == "2026-11-22"
        assert stc["mean"] == pytest.approx(7.0)
        assert stc["p10"] == pytest.approx(6.2)
        assert stc["p20"] == pytest.approx(6.4)
        assert stc["p50"] == pytest.approx(7.0)
        assert stc["p80"] == pytest.approx(7.6)
        assert stc["p90"] == pytest.approx(7.8)
        assert stc["cur_pct"] == pytest.approx(83.33)
        # 四张图统计同步按区间重算（图2 最新 5 在 [3,4,5] 中最大：p10/p90=3.2/4.8）
        st2 = custom["charts"][1]["stats"]
        assert st2["n"] == 3 and st2["mean"] == pytest.approx(4.0)
        assert st2["p10"] == pytest.approx(3.2)
        assert st2["p90"] == pytest.approx(4.8)
        assert st2["cur_pct"] == pytest.approx(83.33)


class TestPremiumPercentileApi:
    def test_recompute_then_preview_latest_and_dashboard(self, client, db_path):
        _seed_premium(db_path)
        # 未重算前百分位表为空
        before = client.get("/api/data/premium-percentile").json()
        assert before["total"] == 0 and before["rows"] == []
        assert len(before["series"]) == 7

        # 全量重算同时生成权益溢价百分位
        recalc = client.post("/api/trade/recompute", json={"full": True})
        assert recalc.status_code == 200 and recalc.json()["ok"] is True

        # 百分位预览：一行 = 交易日 × 指标，日期倒序，7×5=35 行
        data = client.get("/api/data/premium-percentile").json()
        assert data["total"] == 35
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
            "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend",
            "csi_dividend_fed", "csi_dividend_yield", "csi_dividend"}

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
        assert page2["total"] == 35 and page2["pages"] == 9
        assert [r["trade_date"] for r in page2["rows"]][0] == "2026-11-18"
        assert client.get("/api/data/premium-percentile?series=bad").status_code == 400

        # 数据预览·日交易：risk_premium 长表透视为 7 指标宽表 + 3 收盘
        wide = client.get("/api/data/trade?code=risk_premium").json()
        assert wide["total"] == 5
        row = wide["rows"][0]
        assert row["交易日期"] == "2026-11-22"
        assert row["万得全A风险溢价(%)"] == pytest.approx(6.0)
        assert row["万得全A股息溢价(%)"] == pytest.approx(4.5)
        assert row["沪深300风险溢价(%)"] == pytest.approx(8.0)
        assert row["沪深300股息溢价(%)"] == pytest.approx(5.0)
        assert row["中证红利风险溢价(%)"] == pytest.approx(7.0)
        assert row["中证红利股息率(%)"] == pytest.approx(6.0)
        assert row["中证红利股息溢价(%)"] == pytest.approx(5.0)
        assert row["万得全A收盘"] == pytest.approx(5000.0)
        assert row["沪深300收盘"] == pytest.approx(3900.0)
        assert row["中证红利收盘"] == pytest.approx(5500.0)
        assert "韭圈儿" in row["数据来源"]
        # 重算后派生行会带计算时间，采集时间取当日各序列最新时间
        assert row["采集时间"] and row["采集时间"].startswith("2026-")
        # 数据预览 tab 也能读到百分位（与独立接口同口径）
        via_trade = client.get("/api/data/trade?code=premium_percentile").json()
        assert via_trade["total"] == 35

        # 原始长表仍保留全部字段供审计
        raw = client.get("/api/trade/raw?table=risk_premium").json()
        assert raw["total"] == 35
        assert {r["series_code"] for r in raw["rows"]} == {
            "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend",
            "csi_dividend_fed", "csi_dividend_yield", "csi_dividend"}

        # 交易计算页最新值接口：带最新交易日百分位矩阵
        latest = client.get("/api/trade/latest").json()
        pct = latest["percentiles"]
        assert pct["date"] == "2026-11-22"
        assert len(pct["rows"]) == 7
        assert [r["series_code"] for r in pct["rows"]] == [
            "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend",
            "csi_dividend_fed", "csi_dividend_yield", "csi_dividend"]
        assert pct["rows"][0]["pct_6m"] == pytest.approx(90.0)
        assert pct["rows"][0]["n_6m"] == 5

        # 估值看板：7 图，每图带区间均值/10-20-50-80-90 分位/当前百分位；摘要仍带 7 指标矩阵
        dash = client.get("/api/dashboard/valuation").json()
        assert [c["id"] for c in dash["charts"]] == [
            "val_hs300_fed", "val_hs300_dividend", "val_wind_fed", "val_wind_dividend",
            "val_csi_dividend_fed", "val_csi_dividend_yield", "val_csi_dividend"]
        prem = dash["summary"]["premiums"]
        assert len(prem) == 7
        assert prem[0]["series_code"] == "hs300_fed"
        assert prem[0]["windows"]["all"] == 90.0
        assert prem[0]["samples"]["all"] == 5
        first = dash["charts"][0]
        assert first["layout"] == "valuation_stats"
        assert [s["name"] for s in first["series"]] == ["风险溢价率", "沪深300"]
        st = first["stats"]
        assert st["mean"] == pytest.approx(6.0)
        assert st["p20"] == pytest.approx(4.8)
        assert st["p50"] == pytest.approx(6.0)
        assert st["p80"] == pytest.approx(7.2)
        assert st["cur_pct"] == pytest.approx(90.0)
        assert st["date"] == "2026-11-22"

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
        """多序列长表不能把其它序列混进交易宽表 risk_premium 列。"""
        _seed_premium(db_path)
        client.post("/api/trade/recompute", json={"full": True})
        df = storage.read_trade(db_path)
        row = df[df["trade_date"] == "2026-11-22"].iloc[0]
        assert row["risk_premium"] == pytest.approx(8.0)
