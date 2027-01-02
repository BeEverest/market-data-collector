"""权益溢价与指数 PE/PB（35 序列）+ ROE：派生、百分位重算、接口预览与估值看板联动。"""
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

    def test_dim_meta_validation_and_custom_slice(self, client, db_path):
        """估值接口按 Tab(dim) 只返回当前图 + meta 实际/可用范围 + 非法入参 400。"""
        self._seed_with_old(db_path)
        self._build_book(db_path)

        # 近1年 + 万得全A Tab：4 张图（2 权益溢价 + 全A PE + 全A PB），附带 meta
        near = client.get("/api/dashboard/valuation",
                          params={"months": 12, "dim": "wind_a"})
        assert near.status_code == 200
        assert near.headers.get("x-dash-cache") == "snapshot"
        d = near.json()
        assert [c["id"] for c in d["charts"]] == [
            "val_wind_fed", "val_wind_dividend", "val_pe_wind_a", "val_pb_wind_a"]
        assert d["meta"]["dim"] == "wind_a"
        assert d["meta"]["actual"] == {
            "start": "2026-11-18", "end": "2026-11-22", "days": 5}
        assert d["meta"]["available"] == {
            "start": "2024-01-15", "end": "2026-11-22", "days": 6}

        # 科技 Tab：9 张图（3 PE + 3 PB + 3 ROE；即使序列未入库也保留空图骨架）
        tech = client.get("/api/dashboard/valuation",
                          params={"months": 12, "dim": "tech"}).json()
        assert [c["id"] for c in tech["charts"]] == [
            "val_pe_kc50", "val_pe_cyb", "val_pe_kczz",
            "val_pb_kc50", "val_pb_cyb", "val_pb_kczz",
            "val_roe_kc50", "val_roe_cyb", "val_roe_kczz"]

        # 自定义区间 + dim：从该 Tab 的全量快照切片，stats 与 meta.actual 同步重算
        custom = client.get("/api/dashboard/valuation", params={
            "months": 12, "dim": "wind_a",
            "start": "2026-11-20", "end": "2026-11-21",
        }).json()
        assert [c["id"] for c in custom["charts"]] == [
            "val_wind_fed", "val_wind_dividend", "val_pe_wind_a", "val_pb_wind_a"]
        st = custom["charts"][0]["stats"]
        assert st["n"] == 2 and st["mean"] == pytest.approx(4.5)
        assert custom["meta"]["actual"] == {
            "start": "2026-11-20", "end": "2026-11-21", "days": 2}
        assert custom["meta"]["requested"]["start"] == "2026-11-20"
        # 同一自定义区间再次请求命中切片缓存（仍返回完整切片结果）
        again = client.get("/api/dashboard/valuation", params={
            "months": 12, "dim": "wind_a",
            "start": "2026-11-20", "end": "2026-11-21",
        }).json()
        assert again["charts"] == custom["charts"]
        assert again["meta"]["actual"] == custom["meta"]["actual"]

        # 合法但无数据的区间：200 + 空序列 + meta.actual.days=0
        empty = client.get("/api/dashboard/valuation", params={
            "months": 12, "dim": "wind_a",
            "start": "2026-11-01", "end": "2026-11-02",
        }).json()
        assert all(len(s["data"]) == 0 for c in empty["charts"] for s in c["series"])
        assert all(c["stats"]["n"] == 0 for c in empty["charts"])
        assert empty["meta"]["actual"]["days"] == 0

        # 非法入参统一 400：未知 Tab / 缺一端 / 格式错 / 起止颠倒
        for params in (
            {"dim": "bad"},
            {"start": "2026-11-20"},
            {"start": "2026-13-01", "end": "2026-11-21"},
            {"start": "2026/11/20", "end": "2026-11-21"},
            {"start": "2026-11-22", "end": "2026-11-20"},
        ):
            res = client.get("/api/dashboard/valuation", params=params)
            assert res.status_code == 400, params


    def test_valuation_overview_dim_returns_latest_percentiles_table(self, client, db_path):
        """dim=overview：返回 12 指数 29 行 PE/PB + 额外 5 行（最新一行 + 3/5/10年百分位），charts 为空。"""
        from market_data.premium_series import compute_premium_percentile_rows

        self._seed_with_old(db_path)
        raw = storage.read_trade_raw(db_path, "risk_premium")
        pct = pd.DataFrame(compute_premium_percentile_rows(raw.to_dict("records")))
        storage.replace_trade_risk_premium_percentile(db_path, pct, "seed")
        self._build_book(db_path)

        res = client.get("/api/dashboard/valuation", params={
            "months": 36, "dim": "overview"})
        assert res.status_code == 200
        assert res.headers.get("x-dash-cache") == "snapshot"
        body = res.json()
        assert body["params"]["dim"] == "overview"
        assert body["charts"] == []
        ov = body["overview"]
        assert [ix["name"] for ix in ov["indexes"]] == [
            "万得全A", "上证指数", "沪深300", "中证红利", "科创50", "科创综指",
            "创业板指", "中证500", "中证1000", "中证2000", "纳斯达克100", "标普500"]
        rows = [(ix["name"], r["metric"], r) for ix in ov["indexes"] for r in ix["rows"]]
        assert len(rows) == 29
        # 沪深300：不含股息率；中证红利：含股息率
        hs = next(ix for ix in ov["indexes"] if ix["name"] == "沪深300")
        csi = next(ix for ix in ov["indexes"] if ix["name"] == "中证红利")
        assert [r["metric"] for r in hs["rows"]] == [
            "PE", "PB", "风险溢价率", "股息溢价率"]
        assert [r["metric"] for r in csi["rows"]] == [
            "PE", "PB", "风险溢价率", "股息率", "股息溢价率"]
        # 额外指标有值且为反向（越高越便宜），日期取各自最新交易日
        hs_fed = next(r for name, metric, r in rows
                      if name == "沪深300" and metric == "风险溢价率")
        assert hs_fed["value"] == pytest.approx(8.0)
        assert hs_fed["date"] == "2026-11-22" and hs_fed["invert"] is True
        assert hs_fed["highlight"] is True
        csi_yield = next(r for name, metric, r in rows
                         if name == "中证红利" and metric == "股息率")
        assert csi_yield["value"] == pytest.approx(6.0)
        assert csi_yield["pct_3y"] is not None and csi_yield["n_3y"] == 5
        # 突出/区别显示标记
        assert [(n, m) for n, m, r in rows if r["highlight"]] == [
            ("沪深300", "风险溢价率"), ("中证红利", "股息溢价率")]
        assert [(n, m) for n, m, r in rows if r["focus"]] == [
            ("上证指数", "PE"), ("科创50", "PE"), ("创业板指", "PE")]
        # 未入库的 PE/PB 序列保留占位行（value 为空），不丢指数
        sh_pe = next(r for name, metric, r in rows if name == "上证指数" and metric == "PE")
        assert sh_pe["value"] is None and sh_pe["date"] == ""
        assert ov["updated"]["premium"] == "2026-11-22"

        # 自定义区间不影响总览数据（固定窗口）：overview 原样保留
        custom = client.get("/api/dashboard/valuation", params={
            "months": 36, "dim": "overview",
            "start": "2026-11-20", "end": "2026-11-21"}).json()
        assert custom["overview"] == ov


class TestPremiumPercentileApi:
    def test_recompute_then_preview_latest_and_dashboard(self, client, db_path):
        _seed_premium(db_path)
        # 未重算前百分位表为空
        before = client.get("/api/data/premium-percentile").json()
        assert before["total"] == 0 and before["rows"] == []
        assert len(before["series"]) == 35
        assert before["series"][-1] == {"code": "pb_wind_a", "name": "万得全APB", "unit": "倍"}

        # 全量重算同时生成权益溢价百分位
        recalc = client.post("/api/trade/recompute", json={"full": True})
        assert recalc.status_code == 200 and recalc.json()["ok"] is True

        # 百分位预览：一行 = 交易日 × 指标，日期倒序，7×5=35 行
        data = client.get("/api/data/premium-percentile").json()
        assert data["total"] == 35
        assert data["columns"] == ["交易日期", "指标", "当日值",
                                   "近半年", "近1年", "近3年", "近5年", "近10年", "全部"]
        assert [w["label"] for w in data["windows"]] == [
            "近半年", "近1年", "近3年", "近5年", "近10年", "全部"]
        first = data["rows"][0]
        assert first["trade_date"] == "2026-11-22"
        assert first["series_code"] == "hs300_fed"
        assert first["series_name"] == "沪深300风险溢价"
        assert first["value"] == pytest.approx(8.0)
        assert first["unit"] == "%"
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
        assert row["采集时间"] and len(row["采集时间"]) == 19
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

        # 估值看板：42 图（权益溢价 7 + 指数 PE 12 + 指数 PB 12 + 指数 ROE 11），
        # 每图带区间均值/10-20-50-80-90 分位/当前百分位；
        # 未入库的 PE/PB/ROE 序列返回空图，摘要仍只含已有数据的 7 指标
        dash = client.get("/api/dashboard/valuation").json()
        assert len(dash["charts"]) == 42
        assert [c["id"] for c in dash["charts"]][:19] == [
            "val_hs300_fed", "val_hs300_dividend", "val_wind_fed", "val_wind_dividend",
            "val_csi_dividend_fed", "val_csi_dividend_yield", "val_csi_dividend",
            "val_pe_kc50", "val_pe_cyb", "val_pe_kczz",
            "val_pe_csi500", "val_pe_csi1000", "val_pe_csi2000",
            "val_pe_ndx", "val_pe_spx", "val_pe_hs300", "val_pe_zzhl",
            "val_pe_sh", "val_pe_wind_a"]
        assert [c["id"] for c in dash["charts"]][-11:] == [
            "val_roe_sh", "val_roe_hs300", "val_roe_kc50", "val_roe_cyb",
            "val_roe_zzhl", "val_roe_zz500", "val_roe_kczz", "val_roe_zz1000",
            "val_roe_zz2000", "val_roe_ndx", "val_roe_spx"]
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


def _seed_pe(db_path) -> None:
    """写入 10 个指数 PE 序列（5 个交易日），供估值看板 / 数据预览 / 百分位验证。"""
    pe_values = {
        "pe_kc50": ([40.0, 41.0, 42.0, 43.0, 44.0], 1300.0),
        "pe_cyb": ([30.0, 31.0, 32.0, 33.0, 34.0], 2200.0),
        "pe_kczz": ([50.0, 51.0, 52.0, 53.0, 54.0], 4500.0),
        "pe_csi500": ([20.0, 21.0, 22.0, 23.0, 24.0], 6000.0),
        "pe_csi1000": ([35.0, 36.0, 37.0, 38.0, 39.0], 6500.0),
        "pe_csi2000": ([100.0, 105.0, 110.0, 115.0, 120.0], 3000.0),
        "pe_ndx": ([25.0, 26.0, 27.0, 28.0, 29.0], 20000.0),
        "pe_spx": ([22.0, 23.0, 24.0, 25.0, 26.0], 6000.0),
        "pe_hs300": ([12.0, 12.2, 12.4, 12.6, 12.8], 3900.0),
        "pe_zzhl": ([7.0, 7.1, 7.2, 7.3, 7.4], 5500.0),
    }
    rows = []
    for code, (vals, close) in pe_values.items():
        for day, v in zip(DATES, vals):
            rows.append({
                "trade_date": day, "series_code": code,
                "risk_premium": v, "ratio": None, "close": close,
                "avg": None, "upper1std": None, "lower1std": None,
                "upper2std": None, "lower2std": None,
                "source": "韭圈儿·指数估值(PE/风险溢价/股息率)",
                "collected_at": "2026-11-23 08:00:00",
            })
    storage.upsert_trade_risk_premium(db_path, pd.DataFrame(rows), "seed")


class TestIndexPePreviewAndDashboard:
    def test_index_pe_wide_preview_and_risk_premium_isolation(self, client, db_path):
        _seed_premium(db_path)
        _seed_pe(db_path)
        pe = client.get("/api/data/trade?code=index_pe").json()
        assert pe["total"] == 5
        assert pe["columns"] == [
            "交易日期", "科创50PE(倍)", "创业板指PE(倍)", "上证指数PE(倍)",
            "科创综指PE(倍)", "中证500PE(倍)", "中证1000PE(倍)",
            "中证2000PE(倍)", "纳斯达克100PE(倍)", "标普500PE(倍)",
            "沪深300PE(倍)", "中证红利PE(倍)", "万得全APE(倍)",
            "数据来源", "采集时间"]
        row = pe["rows"][0]
        assert row["交易日期"] == "2026-11-22"
        assert row["科创50PE(倍)"] == pytest.approx(44.0)
        assert row["上证指数PE(倍)"] is None
        assert row["标普500PE(倍)"] == pytest.approx(26.0)
        assert "指数估值" in row["数据来源"]
        assert row["采集时间"].startswith("2026-")
        # 日期区间 / 分页
        sub = client.get("/api/data/trade?code=index_pe&start=2026-11-20&end=2026-11-22&order=asc").json()
        assert sub["total"] == 3
        assert [r["交易日期"] for r in sub["rows"]] == [
            "2026-11-20", "2026-11-21", "2026-11-22"]
        page2 = client.get("/api/data/trade?code=index_pe&page=2&page_size=2&order=asc").json()
        assert page2["total"] == 5 and page2["pages"] == 3
        assert [r["交易日期"] for r in page2["rows"]] == ["2026-11-20", "2026-11-21"]

        # 权益溢价宽表保持 7 指标 + 3 收盘，不混入 8 列 PE
        rp = client.get("/api/data/trade?code=risk_premium").json()
        assert len(rp["columns"]) == 13
        assert not any("PE" in c for c in rp["columns"])

    def test_percentile_includes_pe_with_unit_and_dashboard_charts(self, client, db_path):
        _seed_premium(db_path)
        _seed_pe(db_path)
        client.post("/api/trade/recompute", json={"full": True})
        data = client.get("/api/data/premium-percentile?page_size=100").json()
        # 原 15 指标 + 2 条新增 PE + 3 条由已入库 PE 派生的 ERP（pe_sh 未入库，sh_fed 不生成）= 20 × 5
        assert data["total"] == 100
        pe_rows = [r for r in data["rows"] if r["series_code"] == "pe_kc50"]
        assert len(pe_rows) == 5
        latest = next(r for r in pe_rows if r["trade_date"] == "2026-11-22")
        assert latest["value"] == pytest.approx(44.0)
        assert latest["unit"] == "倍"
        assert latest["pct_all"] == pytest.approx(90.0)
        old_row = next(r for r in data["rows"]
                       if r["series_code"] == "hs300_fed" and r["trade_date"] == "2026-11-22")
        assert old_row["unit"] == "%"

        dash = client.get("/api/dashboard/valuation?months=12").json()
        pe_chart = next(c for c in dash["charts"] if c["id"] == "val_pe_kc50")
        assert pe_chart["title"] == "图8：科创50PE"
        assert pe_chart["metric_label"] == "PE"
        assert pe_chart["metric_unit"] == "倍"
        assert pe_chart["index_name"] == "科创50"
        assert pe_chart["dim"] == "tech"
        assert [a["name"] for a in pe_chart["y_axes"]] == ["PE (倍)", "科创50 (点)"]
        assert [s["name"] for s in pe_chart["series"]] == ["PE", "科创50"]
        st = pe_chart["stats"]
        assert st["n"] == 5 and st["value"] == pytest.approx(44.0)
        assert st["mean"] == pytest.approx(42.0)
        assert st["cur_pct"] == pytest.approx(90.0)
        assert pe_chart["series"][1]["y_axis_index"] == 1
        assert len(dash["summary"]["premiums"]) == 20
        assert any(p["series_code"] == "pe_spx" and p["unit"] == "倍"
                   for p in dash["summary"]["premiums"])

        # 交易计算页最新值矩阵同时含全部序列与单位
        latest_snap = client.get("/api/trade/latest").json()["percentiles"]
        assert len(latest_snap["rows"]) == 20
        pe_snap = next(r for r in latest_snap["rows"] if r["series_code"] == "pe_kc50")
        assert pe_snap["unit"] == "倍"

    def test_precise_collect_series_codes_validation_and_task_result(self, client, db_path, monkeypatch):
        from market_data.api import tasks
        _seed_premium(db_path)
        _seed_pe(db_path)
        bad = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["risk_premium"],
            "series_codes": ["pe_bad"], "start": "2026-11-22", "end": "2026-11-22"})
        assert bad.status_code == 400
        not_rp = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["exchange"],
            "series_codes": ["pe_kc50"], "start": "2026-11-22", "end": "2026-11-22"})
        assert not_rp.status_code == 400
        bad_trade = client.post("/api/collect/trade", json={
            "sources": ["risk_premium"], "series_codes": ["nope"]})
        assert bad_trade.status_code == 400
        # 未知来源必须 400，不能过滤后变空而回退为全部来源
        bad_src = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["not_a_source"],
            "start": "2026-11-22", "end": "2026-11-22"})
        assert bad_src.status_code == 400
        bad_src2 = client.post("/api/collect/trade", json={
            "sources": ["not_a_source"]})
        assert bad_src2.status_code == 400
        # index_pe 仅为数据预览展示别名，不是独立采集来源：接口 400 拒绝，
        # 不回退为全部交易来源（防止误采权益溢价/交易所等其他指标）
        bad_alias = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["index_pe"],
            "start": "2026-11-22", "end": "2026-11-22"})
        assert bad_alias.status_code == 400
        assert "权益溢价与指数估值" in bad_alias.json()["detail"]
        assert "仅用于数据预览展示" in bad_alias.json()["detail"]
        bad_alias_trade = client.post("/api/collect/trade", json={
            "sources": ["index_pe"], "start": "2026-11-22", "end": "2026-11-22"})
        assert bad_alias_trade.status_code == 400
        mixed_alias = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["index_pe", "risk_premium"],
            "start": "2026-11-22", "end": "2026-11-22"})
        assert mixed_alias.status_code == 400
        with pytest.raises(ValueError, match="仅用于数据预览展示"):
            tasks.normalize_trade_collect_request(["index_pe"])

        pe_codes = ["pe_kc50", "pe_cyb", "pe_kczz", "pe_csi500",
                    "pe_csi1000", "pe_csi2000", "pe_ndx", "pe_spx",
                    "pe_hs300", "pe_zzhl"]
        src, series = tasks.normalize_trade_collect_request(
            ["risk_premium"], pe_codes)
        assert src == ["risk_premium"] and series == pe_codes

        # 捕获提交参数：不实际发网络请求
        captured = {}
        monkeypatch.setattr(tasks, "_submit", lambda kind, fn, **kw: captured.update(
            {"kind": kind, "name": kw.get("name"), "params": kw.get("params")}) or "job1")
        # 权益溢价与指数估值下只勾选 10 个指数 PE：只采这 10 项，不触发其他指标
        ok_pe = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["risk_premium"],
            "series_codes": pe_codes,
            "start": "2026-11-22", "end": "2026-11-22"})
        assert ok_pe.status_code == 200
        assert captured["kind"] == "collect_trade"
        assert "权益溢价与指数估值" in captured["name"] and "10 项" in captured["name"]
        assert captured["params"]["sources"] == ["risk_premium"]
        assert captured["params"]["series_codes"] == pe_codes
        ok_pe2 = client.post("/api/collect/trade", json={
            "sources": ["risk_premium"], "series_codes": pe_codes,
            "start": "2026-11-22", "end": "2026-11-22"})
        assert ok_pe2.status_code == 200
        assert captured["params"]["sources"] == ["risk_premium"]
        assert captured["params"]["series_codes"] == pe_codes

        ok = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["risk_premium"],
            "series_codes": ["pe_kc50", "csi_dividend"],
            "start": "2026-11-22", "end": "2026-11-22"})
        assert ok.status_code == 200 and ok.json()["job_id"] == "job1"
        assert captured["kind"] == "collect_trade"
        assert "2 项" in captured["name"]
        assert captured["params"]["sources"] == ["risk_premium"]
        assert captured["params"]["series_codes"] == ["pe_kc50", "csi_dividend"]

        # 任务执行体同样拒绝 index_pe，不再静默回退为全部来源
        raw_capture = {}
        monkeypatch.setattr(
            tasks._pipeline, "collect_trade_raw",
            lambda *a, **kw: raw_capture.update(kw) or {"risk_premium": pd.DataFrame()})
        monkeypatch.setattr(
            tasks._pipeline, "_finish_trade", lambda *a, **kw: {"risk_premium": 0})
        with pytest.raises(ValueError, match="仅用于数据预览展示"):
            tasks._do_collect_trade(sources=["index_pe"], start="2026-11-22",
                                    end="2026-11-22", trigger="测试")
        assert raw_capture == {}

        # 精确采集只选派生项 + 一个 PE：不请求接口（mock 返回空），本地派生 csi_dividend 并重算所选百分位
        monkeypatch.setattr(
            tasks._pipeline, "collect_trade_raw",
            lambda *a, **kw: {"risk_premium": pd.DataFrame()})
        monkeypatch.setattr(
            tasks._pipeline, "_finish_trade", lambda *a, **kw: {"risk_premium": 0})
        with storage.connect(db_path) as conn:
            conn.execute("DELETE FROM trade_risk_premium_raw WHERE series_code='csi_dividend'")
        out = tasks._do_collect_trade(
            sources=["risk_premium"], start="2026-11-22", end="2026-11-22",
            trigger="测试", series_codes=["pe_kc50", "csi_dividend"])
        assert "派生序列 1 行" in out and "百分位重算 6 行" in out
        raw = storage.read_trade_raw(db_path, "risk_premium")
        derived = raw[(raw["series_code"] == "csi_dividend")
                      & (raw["trade_date"] == "2026-11-22")]
        assert len(derived) == 1
        pct = storage.read_trade_premium_percentile(db_path)
        assert "pe_kc50" in set(pct["series_code"])
        assert "csi_dividend" in set(pct["series_code"])


def _seed_pb_roe(db_path) -> None:
    """写入 2 个 PB 序列 + 1 个 ROE 指数（5 个交易日），供 PB/ROE 补齐验证。"""
    pb_values = {
        "pb_kc50": ([6.0, 6.1, 6.2, 6.3, 6.4], 1300.0),
        "pb_wind_a": ([1.5, 1.55, 1.6, 1.65, 1.7], 5000.0),
    }
    rows = []
    for code, (vals, close) in pb_values.items():
        for day, v in zip(DATES, vals):
            rows.append({
                "trade_date": day, "series_code": code,
                "risk_premium": v, "ratio": None, "close": close,
                "avg": None, "upper1std": None, "lower1std": None,
                "upper2std": None, "lower2std": None,
                "source": "韭圈儿·指数估值(pb)",
                "collected_at": "2026-11-23 08:00:00",
            })
    storage.upsert_trade_risk_premium(db_path, pd.DataFrame(rows), "seed_pb")
    roe_rows = [{
        "trade_date": day, "index_code": "kc50", "index_name": "科创50",
        "roe_ttm": 10.0 + i, "source": "韭圈儿·指数估值(metric=roe)",
        "collected_at": "2026-11-23 08:00:00",
    } for i, day in enumerate(DATES)]
    storage.upsert_trade_index_roe(db_path, pd.DataFrame(roe_rows), "seed_roe")


class TestIndexPbRoeCoverage:
    def test_index_pb_wide_preview_and_full_a_pe(self, client, db_path):
        _seed_premium(db_path)
        _seed_pe(db_path)
        _seed_pb_roe(db_path)
        pb = client.get("/api/data/trade?code=index_pb").json()
        assert pb["total"] == 5
        assert pb["columns"] == [
            "交易日期", "科创50PB(倍)", "创业板指PB(倍)", "上证指数PB(倍)",
            "科创综指PB(倍)", "中证500PB(倍)", "中证1000PB(倍)",
            "中证2000PB(倍)", "纳斯达克100PB(倍)", "标普500PB(倍)",
            "沪深300PB(倍)", "中证红利PB(倍)", "万得全APB(倍)",
            "数据来源", "采集时间"]
        row = pb["rows"][0]
        assert row["交易日期"] == "2026-11-22"
        assert row["科创50PB(倍)"] == pytest.approx(6.4)
        assert row["万得全APB(倍)"] == pytest.approx(1.7)
        assert row["沪深300PB(倍)"] is None
        assert "指数估值" in row["数据来源"]
        # index_pb 不是独立采集来源，精确采集 400 拒绝
        bad = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["index_pb"],
            "start": "2026-11-22", "end": "2026-11-22"})
        assert bad.status_code == 400
        assert "仅用于数据预览展示" in bad.json()["detail"]

        # ROE 预览同样按交易日透视宽表（11 列，一行 = 交易日）
        roe = client.get("/api/data/trade?code=index_roe").json()
        assert roe["total"] == 5
        assert roe["columns"] == [
            "交易日期", "上证指数ROE(%)", "沪深300ROE(%)", "科创50ROE(%)",
            "创业板指ROE(%)", "中证红利ROE(%)", "中证500ROE(%)", "科创综指ROE(%)",
            "中证1000ROE(%)", "中证2000ROE(%)", "纳斯达克100ROE(%)", "标普500ROE(%)",
            "数据来源", "采集时间"]
        assert roe["rows"][0]["交易日期"] == "2026-11-22"
        assert roe["rows"][0]["科创50ROE(%)"] == pytest.approx(14.0)
        assert roe["rows"][0]["标普500ROE(%)"] is None
        assert "指数估值" in roe["rows"][0]["数据来源"]
        # 原始长表接口仍逐指数逐日返回
        raw = client.get("/api/trade/raw?table=index_roe").json()
        assert raw["total"] == 5
        assert raw["rows"][0]["index_code"] == "kc50"

    def test_pb_and_roe_dashboard_charts_and_overview_metrics(self, client, db_path):
        _seed_premium(db_path)
        _seed_pe(db_path)
        _seed_pb_roe(db_path)
        dash = client.get("/api/dashboard/valuation?dim=tech").json()
        pb_chart = next(c for c in dash["charts"] if c["id"] == "val_pb_kc50")
        assert pb_chart["metric_label"] == "PB"
        assert pb_chart["metric_unit"] == "倍"
        assert [s["name"] for s in pb_chart["series"]] == ["PB", "科创50"]
        assert pb_chart["stats"]["value"] == pytest.approx(6.4)
        roe_chart = next(c for c in dash["charts"] if c["id"] == "val_roe_kc50")
        assert roe_chart["metric_label"] == "ROE"
        assert roe_chart["metric_unit"] == "%"
        assert roe_chart["stats"]["value"] == pytest.approx(14.0)
        # ROE 图无独立 PB/PE 收盘序列，仍按同指数收盘叠加（来自 PE/PB close）
        assert any(s.get("y_axis_index") == 1 for s in roe_chart["series"])

        # 总览主要指数估值：12 行、每行带 PE/PB(/ROE) 多个指标与百分位
        val = client.get("/api/overview/market-watch").json()["valuation"]
        assert len(val["items"]) == 12
        kc50 = next(it for it in val["items"] if it["key"] == "kc50")
        metrics = {m["metric"]: m for m in kc50["metrics"]}
        assert set(metrics) == {"pe", "pb", "roe"}
        assert metrics["pe"]["value"] == pytest.approx(44.0)
        assert metrics["pb"]["value"] == pytest.approx(6.4)
        assert metrics["roe"]["value"] == pytest.approx(14.0)
        assert metrics["pb"]["pct_5y"] is None  # 未重算百分位
        all_a = next(it for it in val["items"] if it["key"] == "all_a")
        assert {m["metric"] for m in all_a["metrics"]} == {"risk_premium", "pe", "pb"}
