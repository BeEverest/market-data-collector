"""数据看板：宏观 7 图 + ETF 标签变化 2 图的装配与接口测试。"""
from __future__ import annotations

import json

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data.api import runtime, state
from market_data.collectors.trade import catalog as trade_catalog
from market_data.processors.dashboard import build_etf_charts, build_etf_daily_detail, build_fund_charts, build_index_futures_charts, build_macro_charts, build_trade_charts, build_us_macro_charts, build_valuation_charts
from market_data.processors.overview import (
    OVERVIEW_VALUATION_DEFS,
    build_overview_market_watch,
    build_overview_summary,
)
from market_data import app as asgi_app


@pytest.fixture
def client(base, config, config_file, db_path, macro_df, etf_df, run_records, monkeypatch):
    """与 test_api.py 一致的隔离测试客户端。"""
    storage.init_schema(db_path)
    storage.upsert_macro(db_path, macro_df, "test_run")
    storage.upsert_etf(db_path, etf_df, "test_run")
    storage.append_interface_runs(db_path, run_records)
    storage.save_etf_config(db_path, config["etf"])
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    monkeypatch.setattr(runtime, "get_fund_name_map", lambda: {})
    with TestClient(asgi_app) as c:
        yield c


def _derived_rows(codes: list[str], dates: list[str], value: float = 1.0) -> pd.DataFrame:
    rows = []
    for date in dates:
        for code in codes:
            rows.append({
                "code": code, "name": code, "date": date, "value": value,
                "unit": "", "formula": "", "grp": "A", "source": "test",
                "computed_at": "2026-11-23 00:00:00",
            })
    return pd.DataFrame(rows)


def _macro_rows() -> pd.DataFrame:
    rows = []
    for i, date in enumerate(("2026-08", "2026-09", "2026-10")):
        rows.append({
            "指标代码": "CN_GDP", "指标名称": "GDP", "日期": date,
            "数值": 100.0, "单位": "亿元", "同比(%)": 4.5,
            "环比(%)": None, "数据源": "NBS", "采集时间": "test", "run_id": "test",
        })
        rows.append({
            "指标代码": "M2", "指标名称": "M2", "日期": date,
            "数值": 3_000_000.0, "单位": "亿元", "同比(%)": 7.0,
            "环比(%)": None, "数据源": "PBC", "采集时间": "test", "run_id": "test",
        })
        rows.append({
            "指标代码": "RMB_DEPOSIT", "指标名称": "人民币存款余额", "日期": date,
            "数值": 10_000.0 + (100.0 if i % 2 else 0.0), "单位": "亿元", "同比(%)": 7.5,
            "环比(%)": None, "数据源": "PBC", "采集时间": "test", "run_id": "test",
        })
        rows.append({
            "指标代码": "RMB_LOAN", "指标名称": "人民币贷款余额", "日期": date,
            "数值": 2_000_000.0 + i * 10_000.0, "单位": "亿元", "同比(%)": None,
            "环比(%)": None, "数据源": "PBC", "采集时间": "test", "run_id": "test",
        })
        # 去年同月余额，供 _macro_yoy_from_value 计算同比（3.0%~4.0% 区间）
        prev_date = f"2025-{date[5:7]}"
        rows.append({
            "指标代码": "RMB_LOAN", "指标名称": "人民币贷款余额", "日期": prev_date,
            "数值": 1_923_076.9 + i * 9_615.4, "单位": "亿元", "同比(%)": None,
            "环比(%)": None, "数据源": "PBC", "采集时间": "test", "run_id": "test",
        })
        rows.append({
            "指标代码": "EXPORT", "指标名称": "出口额", "日期": date,
            "数值": 3_000.0 + i, "单位": "亿美元", "同比(%)": 5.0,
            "环比(%)": None, "数据源": "海关总署", "采集时间": "test", "run_id": "test",
        })
        rows.append({
            "指标代码": "IMPORT", "指标名称": "进口额", "日期": date,
            "数值": 2_000.0 + i, "单位": "亿美元", "同比(%)": 2.0,
            "环比(%)": None, "数据源": "海关总署", "采集时间": "test", "run_id": "test",
        })
        rows.append({
            "指标代码": "HH_DEPOSIT", "指标名称": "居民储蓄存款余额", "日期": date,
            "数值": 1_500_000.0 + i * 10_000.0, "单位": "亿元", "同比(%)": None,
            "环比(%)": None, "数据源": "PBC", "采集时间": "test", "run_id": "test",
        })
        rows.append({
            "指标代码": "A_SHARE_MC", "指标名称": "A股总市值", "日期": date,
            "数值": 1_000_000.0, "单位": "亿元", "同比(%)": None,
            "环比(%)": None, "数据源": "test", "采集时间": "test", "run_id": "test",
        })
        rows.append({
            "指标代码": "FAI_CUM_YOY", "指标名称": "固定资产投资额累计增长", "日期": date,
            "数值": round(-1.0 - i * 10, 2), "单位": "%", "同比(%)": None,
            "环比(%)": None, "数据源": "国家统计局（akshare 封装）", "采集时间": "test",
            "run_id": "test",
        })
        # 景气与库存（图13–图17）
        for code, name, val, unit in (
            ("FINISHED_INV_YOY", "产成品存货同比", 8.0 + i * 0.5, "%"),
            ("IA_YOY", "规上工业增加值同比增长", 5.0 + i * 0.2, "%"),
            ("IA_CUM_YOY", "规上工业增加值累计增长", 5.5 + i * 0.1, "%"),
            ("PMI_COMPOSITE", "综合PMI产出指数", 50.0 + i * 0.3, "指数"),
            ("PMI_MFG", "制造业PMI", 49.5 + i * 0.2, "指数"),
            ("PMI_NONMFG", "非制造业PMI", 50.5 + i * 0.1, "指数"),
            ("PMI_NEW_ORDERS", "制造业新订单指数", 49.0 + i * 0.4, "指数"),
            ("PMI_INVENTORY", "制造业产成品库存指数", 48.5 + i * 0.1, "指数"),
            ("CAPACITY_UTIL_CUM", "工业产能利用率累计值", 74.0 + i * 0.5, "%"),
        ):
            rows.append({
                "指标代码": code, "指标名称": name, "日期": date,
                "数值": round(val, 2), "单位": unit, "同比(%)": None,
                "环比(%)": None, "数据源": "国家统计局（akshare 封装）", "采集时间": "test",
                "run_id": "test",
            })
    return pd.DataFrame(rows)


def _index_rows() -> pd.DataFrame:
    return pd.DataFrame([
        {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-10-30",
         "开盘价": 3400, "最高价": 3420, "最低价": 3390, "收盘价": 3410,
         "成交量": 1, "涨跌幅(%)": 0.1, "数据源": "test", "采集时间": "test", "run_id": "test"},
        {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-10-31",
         "开盘价": 3410, "最高价": 3540, "最低价": 3410, "收盘价": 3500,
         "成交量": 1, "涨跌幅(%)": 2.6, "数据源": "test", "采集时间": "test", "run_id": "test"},
    ])


class TestMacroDashboard:
    def setup_method(self):
        self.codes = [
            "TRADE_YOY", "RETAIL_SALES_YOY", "CPI_YOY", "PPI_YOY", "CPI_PPI_GAP",
            "SFR_STOCK_YOY", "RMB_LOAN_NEW", "M1_YOY", "M2_YOY", "M1_M2_GAP",
            "A_SHARE_MC_M2", "HH_DEPOSIT_NEW_YOY", "GOLD_NEW_TON", "BUFFETT_RATIO",
            "REAL_RATE", "REAL_RATE_US", "PMI_SCISSORS",
        ]
        self.dates = ["2026-08", "2026-09", "2026-10"]
        self.charts = build_macro_charts(
            _derived_rows(self.codes, self.dates), _macro_rows(), _index_rows(), months=3)

    def test_eleven_charts_in_order(self):
        assert len(self.charts) == 17
        assert [c["id"] for c in self.charts] == [
            "gdp_trade", "import_export", "fai_investment", "price", "credit",
            "money_gap", "loan_new_chart", "hh_deposit", "gold", "m2_market",
            "buffett", "trade_real_rate",
            "finished_inventory", "industrial_value", "pmi", "pmi_scissors",
            "capacity_utilization",
        ]
        assert [c["title"].split("：", 1)[0] for c in self.charts] == [
            f"图{i}" for i in range(1, 18)]
        assert self.charts[0]["title"] == "图1：GDP"
        assert self.charts[1]["title"] == "图2：进出口"
        assert self.charts[2]["title"] == "图3：固定资产投资额"
        assert self.charts[3]["title"] == "图4：生产及消费"
        assert self.charts[4]["title"] == "图5：社融及人民币贷款"
        assert self.charts[5]["title"] == "图6：货币增速"
        assert self.charts[6]["title"] == "图7：人民币存款"
        assert self.charts[7]["title"] == "图8：居民存款"
        assert self.charts[8]["title"] == "图9：黄金当月新增/吨"
        assert self.charts[9]["title"] == "图10：A股总市值/M2"
        assert self.charts[10]["title"] == "图11：巴菲特指标"
        assert self.charts[10]["adaptive_axis"] is True
        assert self.charts[10]["mark_lines"] == [
            {"y": 80, "label": "80% 分界线", "color": "#ea8c28", "text_color": "#c2620a"},
            {"y": 100, "label": "100% 警戒线", "color": "#e5484d", "text_color": "#c5282d"}]
        areas = self.charts[10].get("mark_areas") or []
        assert len(areas) == 3
        assert areas[0]["y1"] == 80 and areas[0]["y0"] is None
        assert "合理区间" in areas[0]["label"]
        assert (areas[1]["y0"], areas[1]["y1"]) == (80, 100)
        assert areas[2]["y0"] == 100 and areas[2]["y1"] is None
        assert self.charts[10]["series"][0]["name"] == "巴菲特指标"
        assert len(self.charts[10]["series"][0]["data"]) == 3
        # 图12：中美实际利率（从债券页迁至中国宏观），自适应非 0 起点留白 + 0 分界线
        rr = self.charts[11]
        assert rr["title"] == "图12：中美实际利率"
        assert rr["adaptive_axis"] is True
        assert rr["mark_lines"] == [
            {"y": 0, "label": "0 分界线", "color": "#e5484d", "text_color": "#f87171"}]
        assert [s["name"] for s in rr["series"]] == ["中国实际利率", "美国实际利率"]
        assert len(rr["series"][0]["data"]) == 3
        # 图13：产成品存货同比（月度单线，自适应非 0 起点）
        inv = self.charts[12]
        assert inv["title"] == "图13：产成品存货同比"
        assert inv["adaptive_axis"] is True
        assert [s["name"] for s in inv["series"]] == ["产成品存货同比"]
        assert inv["series"][0]["data"] == [["2026-08", 8.0], ["2026-09", 8.5], ["2026-10", 9.0]]
        # 图14：规上工业增加值（同比 + 累计增长，同左轴）
        ia = self.charts[13]
        assert ia["title"] == "图14：规上工业增加值"
        assert ia["adaptive_axis"] is True
        assert [s["name"] for s in ia["series"]] == ["规上工业增加值同比增长", "规上工业增加值累计增长"]
        assert ia["series"][0]["data"] == [["2026-08", 5.0], ["2026-09", 5.2], ["2026-10", 5.4]]
        assert ia["series"][1]["data"] == [["2026-08", 5.5], ["2026-09", 5.6], ["2026-10", 5.7]]
        # 图15：PMI（综合 / 制造业 / 非制造业 + 50 荣枯线）
        pmi = self.charts[14]
        assert pmi["title"] == "图15：PMI"
        assert pmi["adaptive_axis"] is True
        assert pmi["mark_lines"] == [{"y": 50, "label": "50 荣枯线", "color": "#e5484d",
                                      "text_color": "#f87171"}]
        assert [s["name"] for s in pmi["series"]] == ["综合PMI产出指数", "制造业PMI", "非制造业PMI"]
        assert pmi["y_axes"] == [{"name": "PMI 指数", "position": "left"}]
        # 图16：PMI剪刀差（双轴：左轴新订单/产成品库存 + 50 线，右轴剪刀差柱 + 0 线）
        sc = self.charts[15]
        assert sc["title"] == "图16：PMI剪刀差"
        assert sc["adaptive_axis"] == [0]
        assert sc["y_axes"] == [
            {"name": "PMI 分项指数", "position": "left"},
            {"name": "剪刀差 (百分点)", "position": "right"},
        ]
        assert [s["name"] for s in sc["series"]] == [
            "制造业新订单指数", "制造业产成品库存指数", "PMI剪刀差（新订单 − 产成品库存）"]
        assert [s["y_axis_index"] for s in sc["series"]] == [0, 0, 1]
        assert sc["series"][2]["type"] == "bar" and sc["series"][2]["color_by_sign"] is True
        assert [(ln["y"], ln["axis"]) for ln in sc["mark_lines"]] == [(50, 0), (0, 1)]
        assert sc["series"][0]["data"] == [["2026-08", 49.0], ["2026-09", 49.4], ["2026-10", 49.8]]
        assert sc["series"][2]["data"] == [["2026-08", 1.0], ["2026-09", 1.0], ["2026-10", 1.0]]
        # 图17：工业产能利用率累计值（季度、带圆点标记）
        cap = self.charts[16]
        assert cap["title"] == "图17：工业产能利用率累计值"
        assert cap["adaptive_axis"] is True
        assert [s["name"] for s in cap["series"]] == ["工业产能利用率累计值"]
        assert cap["series"][0].get("markers") is True
        assert cap["series"][0]["data"] == [["2026-08", 74.0], ["2026-09", 74.5], ["2026-10", 75.0]]
        # 图3：固定资产投资额，单轴单线 + 自适应轴 + 0 警戒线
        fai = self.charts[2]
        assert fai["y_axes"] == [{"name": "累计增长 (%)", "position": "left"}]
        assert fai["adaptive_axis"] is True
        assert fai["mark_lines"] == [{"y": 0, "label": "0 警戒线",
                                      "color": "#e5484d", "text_color": "#f87171"}]
        assert [s["name"] for s in fai["series"]] == ["固定资产投资额累计增长"]
        assert fai["series"][0]["type"] == "line"
        assert fai["series"][0]["y_axis_index"] == 0
        assert fai["series"][0]["data"] == [
            ["2026-08", -1.0], ["2026-09", -11.0], ["2026-10", -21.0]]
        # 图7：人民币存款当月新增（余额月度差分，柱）+ 人民币存款同比（右轴线）
        deposit = self.charts[6]
        assert deposit["series"][0]["name"] == "人民币存款当月新增"
        assert deposit["series"][0]["type"] == "bar"
        assert len(deposit["y_axes"]) == 2
        assert deposit["y_axes"][0]["name"] == "当月新增 (亿元)"
        assert deposit["y_axes"][1]["name"] == "同比 (%)"
        assert deposit["series"][1]["name"] == "人民币存款当月新增同比"
        assert deposit["series"][1]["type"] == "line" and deposit["series"][1]["y_axis_index"] == 1
        # 图7/图8 仅右轴（折线）自适应并从非 0 开始；左轴柱保持 0 基线
        assert deposit["adaptive_axis"] == [1]
        # 增量柱状图均带正负着色标记；图4 CPI-PPI 剪刀差、图6 M1-M2 剪刀差为柱状
        by_id = {c["id"]: c for c in self.charts}
        assert by_id["credit"]["series"][2]["color_by_sign"] is True
        assert by_id["hh_deposit"]["series"][0]["color_by_sign"] is True
        assert by_id["gold"]["series"][0]["color_by_sign"] is True
        assert deposit["series"][0]["color_by_sign"] is True
        assert by_id["price"]["series"][3]["name"] == "CPI-PPI剪刀差"
        assert by_id["price"]["series"][3]["type"] == "bar"
        assert by_id["price"]["series"][3]["color_by_sign"] is True
        assert by_id["money_gap"]["series"][2]["type"] == "bar"
        assert by_id["money_gap"]["series"][2]["y_axis_index"] == 1
        assert by_id["money_gap"]["series"][2]["color_by_sign"] is True
        # 仅新图与既有自适应图带 adaptive_axis
        adaptive_ids = {c["id"] for c in self.charts if c.get("adaptive_axis")}
        assert adaptive_ids == {
            "gdp_trade", "fai_investment", "credit", "money_gap",
            "loan_new_chart", "hh_deposit", "m2_market", "buffett", "trade_real_rate",
            "finished_inventory", "industrial_value", "pmi", "pmi_scissors",
            "capacity_utilization"}

    def test_deposit_monthly_delta(self):
        deposit = next(c for c in self.charts if c["id"] == "loan_new_chart")  # 图7
        assert deposit["series"][0]["data"] == [["2026-09", 100.0], ["2026-10", -100.0]]
        assert deposit["series"][1]["data"] == [
            ["2026-08", 7.5], ["2026-09", 7.5], ["2026-10", 7.5]]

    def test_chart_series_and_axes(self):
        by_id = {c["id"]: c for c in self.charts}
        # 图1：GDP（万亿元左轴柱）+ GDP同比（右轴线）
        gdp = by_id["gdp_trade"]
        assert len(gdp["y_axes"]) == 2
        assert gdp["y_axes"][0]["name"] == "GDP (万亿元)"
        assert gdp["y_axes"][1]["name"] == "GDP同比 (%)"
        assert [s["name"] for s in gdp["series"]] == ["GDP", "GDP同比"]
        assert gdp["series"][0]["type"] == "bar" and gdp["series"][0]["y_axis_index"] == 0
        assert gdp["series"][1]["type"] == "line" and gdp["series"][1]["y_axis_index"] == 1
        # 图1：仅右轴 GDP 同比自适应（非 0 起点、最小值留白），左轴柱保持 0 基线
        assert gdp["adaptive_axis"] == [1]
        assert gdp["series"][0]["data"][-1] == ["2026-10", 0.01]
        assert [s["name"] for s in by_id["price"]["series"]] == [
            "社零同比", "CPI同比", "PPI同比", "CPI-PPI剪刀差"]
        # 图5：社融及人民币贷款，社融同比 + 贷款当月新增同比（均左轴）+ 贷款当月新增柱（右轴）
        credit = by_id["credit"]
        assert len(credit["y_axes"]) == 2
        assert [x["name"] for x in credit["series"]] == [
            "社融存量同比", "人民币贷款当月新增同比", "人民币贷款当月新增"]
        assert credit["series"][1]["type"] == "line"
        assert credit["series"][1]["y_axis_index"] == 0
        assert [x[0] for x in credit["series"][1]["data"]] == ["2026-08", "2026-09", "2026-10"]
        assert credit["series"][2]["y_axis_index"] == 1
        assert credit["series"][2]["type"] == "bar"
        assert credit["adaptive_axis"] == [0]
        # 图6：M1/M2 左轴、M1-M2 剪刀差次轴柱；仅主坐标轴自适应
        money_gap = by_id["money_gap"]
        assert [s["name"] for s in money_gap["series"]] == [
            "M1同比增速", "M2同比增速", "M1-M2剪刀差"]
        assert len(money_gap["y_axes"]) == 2
        assert money_gap["y_axes"][0]["name"] == "同比 (%)"
        assert money_gap["y_axes"][1]["name"] == "剪刀差 (百分点)"
        assert money_gap["series"][0]["y_axis_index"] == 0
        assert money_gap["series"][1]["y_axis_index"] == 0
        assert money_gap["series"][2]["y_axis_index"] == 1
        assert money_gap["adaptive_axis"] == [0]
        # 图2：进口额、出口额（左轴柱）+ 进出口同比（右轴线）
        trade = by_id["import_export"]
        assert [s["name"] for s in trade["series"]] == ["进口额", "出口额", "进出口同比"]
        assert trade["series"][0]["type"] == "bar" and trade["series"][0]["y_axis_index"] == 0
        assert trade["series"][1]["type"] == "bar" and trade["series"][1]["y_axis_index"] == 0
        assert trade["series"][2]["type"] == "line" and trade["series"][2]["y_axis_index"] == 1
        assert trade["series"][0]["data"][-1] == ["2026-10", 2002.0]
        assert trade["series"][1]["data"][-1] == ["2026-10", 3002.0]
        m2_chart = by_id["m2_market"]
        assert len(m2_chart["y_axes"]) == 3
        assert [s["name"] for s in m2_chart["series"]] == [
            "M2", "A股总市值", "A股总市值/M2", "上证指数"]
        # 图10 三轴均非 0 起点自适应，最小值与横轴留白；图11/图12 亦全轴自适应留白
        assert m2_chart["adaptive_axis"] is True
        assert all(not c.get("adaptive_axis") for c in self.charts
                   if c["id"] not in {"gdp_trade", "fai_investment", "credit", "money_gap",
                                      "loan_new_chart", "hh_deposit", "m2_market",
                                      "buffett", "trade_real_rate",
                                      "finished_inventory", "industrial_value", "pmi",
                                      "pmi_scissors", "capacity_utilization"})
        # 图8：居民存款同比多增柱 + 居民存款余额万亿元右轴线；仅右轴自适应
        hh = by_id["hh_deposit"]
        assert [s["name"] for s in hh["series"]] == ["居民存款同比多增", "居民存款余额"]
        assert len(hh["y_axes"]) == 2
        assert hh["y_axes"][1]["name"] == "居民存款余额 (万亿元)"
        assert hh["series"][0]["type"] == "bar" and hh["series"][0]["y_axis_index"] == 0
        assert hh["series"][1]["type"] == "line" and hh["series"][1]["y_axis_index"] == 1
        assert hh["adaptive_axis"] == [1]
        assert hh["series"][1]["data"] == [
            ["2026-08", 150.0], ["2026-09", 151.0], ["2026-10", 152.0]]

    def test_m2_converted_and_index_month_end(self):
        m2_chart = next(c for c in self.charts if c["id"] == "m2_market")
        series = {s["name"]: s["data"] for s in m2_chart["series"]}
        assert series["M2"][-1] == ["2026-10", 300.0]
        assert series["A股总市值"][-1] == ["2026-10", 100.0]
        # 日频指数取月末最后一个交易日收盘
        assert series["上证指数"] == [["2026-10", 3500.0]]

    def test_months_cutoff(self):
        all_charts = build_macro_charts(
            _derived_rows(self.codes, ["2025-01", "2026-08", "2026-10"]),
            _macro_rows(), _index_rows(), months=3)
        s = next(c for c in all_charts if c["id"] == "gold")["series"][0]
        assert [d for d, _ in s["data"]] == ["2026-08", "2026-10"]
        full = build_macro_charts(
            _derived_rows(self.codes, ["2025-01", "2026-08", "2026-10"]),
            _macro_rows(), _index_rows(), months=0)
        s_full = next(c for c in full if c["id"] == "gold")["series"][0]
        assert [d for d, _ in s_full["data"]] == ["2025-01", "2026-08", "2026-10"]

    def test_absolute_date_range(self):
        charts = build_macro_charts(
            _derived_rows(self.codes, ["2025-01", "2026-08", "2026-10"]),
            _macro_rows(), _index_rows(), months=12,
            start="2026-09-01", end="2026-10-31")
        s = next(c for c in charts if c["id"] == "gold")["series"][0]
        assert [d for d, _ in s["data"]] == ["2026-10"]
        # 绝对区间优先于 months，且月份边界按 YYYY-MM 包含
        charts2 = build_macro_charts(
            _derived_rows(self.codes, ["2025-01", "2026-08", "2026-10"]),
            _macro_rows(), _index_rows(), months=1,
            start="2026-08-15", end="2026-10-01")
        s2 = next(c for c in charts2 if c["id"] == "gold")["series"][0]
        assert [d for d, _ in s2["data"]] == ["2026-08", "2026-10"]


class TestFundDashboard:
    """基金行业 2 图：AMAC 总量规模 + 分类净值/份额双轴，独立于中国宏观 8 图。"""

    @staticmethod
    def _rows():
        rows = _macro_rows().to_dict("records")
        # 总量：净值(亿元)/份额(亿份)/数量(只)；分类：各类型净值(亿元)+份额(亿份)
        vals = {
            "AMAC_NAV_TOTAL": 393204.86, "AMAC_SHARE_TOTAL": 339801.32, "AMAC_NUM_TOTAL": 14760.0,
            "AMAC_NAV_STOCK": 45301.61, "AMAC_NAV_MIXED": 31863.21, "AMAC_NAV_BOND": 126259.48,
            "AMAC_NAV_MONEY": 159113.22, "AMAC_NAV_QDII": 9536.59, "AMAC_NAV_FOF": 3071.39,
            "AMAC_NAV_OTHER": 18118.27,
            "AMAC_SHARE_STOCK": 34000.0, "AMAC_SHARE_MIXED": 25000.0, "AMAC_SHARE_BOND": 100000.0,
            "AMAC_SHARE_MONEY": 150000.0, "AMAC_SHARE_QDII": 8000.0, "AMAC_SHARE_FOF": 2500.0,
            "AMAC_SHARE_OTHER": 15000.0,
        }
        for code, val in vals.items():
            for date in ("2026-09", "2026-10"):
                rows.append({"指标代码": code, "指标名称": code, "日期": date,
                             "数值": val, "单位": "亿元", "同比(%)": None, "环比(%)": None,
                             "数据源": "AMAC", "采集时间": "test", "run_id": "test"})
        return pd.DataFrame(rows)

    def setup_method(self):
        self.charts = build_fund_charts(self._rows(), months=3)

    def test_two_charts_in_order(self):
        assert [c["id"] for c in self.charts] == ["amac_fund_scale", "amac_fund_class"]
        assert self.charts[0]["title"].startswith("图1")
        assert self.charts[1]["title"].startswith("图2")
        # 两张图均来自 AMAC，与宏观 gdp_trade 等无关；纵轴均非 0 起点自适应 + 最小值留白
        assert all(c["id"].startswith("amac") for c in self.charts)
        assert all(c["adaptive_axis"] is True for c in self.charts)
        assert all("annual_axis" not in c for c in self.charts)

    def test_scale_chart_axes_and_units(self):
        scale = self.charts[0]
        # 净值/份额共用左轴(万亿)，数量走右轴(千只)
        assert [a["name"] for a in scale["y_axes"]] == [
            "净值/份额 (万亿)", "数量 (千只)"]
        assert [s["name"] for s in scale["series"]] == [
            "公募基金净值", "公募基金份额", "公募基金数量"]
        assert [s["y_axis_index"] for s in scale["series"]] == [0, 0, 1]
        nav = scale["series"][0]["data"]
        assert round(nav[-1][1], 2) == round(393204.86 / 10000, 2)
        assert round(scale["series"][1]["data"][-1][1], 2) == round(339801.32 / 10000, 2)
        assert round(scale["series"][2]["data"][-1][1], 2) == 14.76

    def test_class_chart_series_and_units(self):
        cls = self.charts[1]
        assert [a["name"] for a in cls["y_axes"]] == ["净值 (万亿元)", "份额 (万亿份)"]
        # 7 类 × 净值(左轴,实线)+份额(右轴,虚线) = 14 条
        assert len(cls["series"]) == 14
        names = [s["name"] for s in cls["series"]]
        assert names[:4] == ["股票基金", "股票基金份额", "混合基金", "混合基金份额"]
        assert "债券基金" in names and "债券基金份额" in names
        # 字段齐全供前端多选筛选
        assert all(s.get("fund_type") and s.get("value_kind") for s in cls["series"])
        navs = [s for s in cls["series"] if s.get("value_kind") == "净值"]
        shares = [s for s in cls["series"] if s.get("value_kind") == "份额"]
        assert len(navs) == len(shares) == 7
        assert all(s["y_axis_index"] == 0 and s["dash"] is False for s in navs)
        assert all(s["y_axis_index"] == 1 and s["dash"] is True for s in shares)
        # 亿元/亿份 → 万亿，货币基金量级最大
        money_nav = next(s for s in navs if s["name"] == "货币市场基金")
        assert round(money_nav["data"][-1][1], 2) == round(159113.22 / 10000, 2)
        assert money_nav["data"][-1][1] > next(
            s for s in navs if s["name"] == "股票基金")["data"][-1][1]
        stock_share = next(s for s in shares if s["name"] == "股票基金份额")
        assert round(stock_share["data"][-1][1], 2) == round(34000.0 / 10000, 2)

    def test_no_data_returns_empty_charts(self):
        charts = build_fund_charts(pd.DataFrame(), months=3)
        assert [c["id"] for c in charts] == ["amac_fund_scale", "amac_fund_class"]
        assert all(c["series"] == [] for c in charts)
        assert all(c["adaptive_axis"] is True for c in charts)


class TestUsMacroDashboard:
    """美国宏观 4 图：数据来自东财 RPT_ECONOMICVALUE_USA 直接发布值。"""

    def test_us_charts_order_and_series(self):
        codes = ["US_GDP", "US_CPI", "US_CORE_CPI", "US_CORE_PPI_YOY", "US_NONFARM",
                 "US_UNEMPLOYMENT_RATE", "US_RATE_UPPER", "US_RATE_LOWER"]
        values = {"US_GDP": 2.0, "US_CPI": 3.7, "US_CORE_CPI": 2.9,
                  "US_CORE_PPI_YOY": 4.9, "US_NONFARM": -6.0,
                  "US_UNEMPLOYMENT_RATE": 4.0, "US_RATE_UPPER": 4.25,
                  "US_RATE_LOWER": 4.0}
        rows = []
        for date in ("2026-09", "2026-10", "2026-11"):
            for code in codes:
                rows.append({
                    "指标代码": code, "指标名称": code, "日期": date,
                    "数值": values[code], "单位": "%", "同比(%)": None, "环比(%)": None,
                    "数据源": "东方财富（美国经济数据）", "采集时间": "test", "run_id": "test",
                })
        charts = build_us_macro_charts(pd.DataFrame(rows), months=3)
        assert [c["id"] for c in charts] == [
            "us_gdp", "us_prices", "us_employment", "us_rates"]
        assert charts[0]["title"] == "图1：美国GDP季调环比"
        assert charts[1]["title"] == "图2：美国CPI、核心CPI与核心PPI同比"
        assert charts[2]["title"] == "图3：美国新增非农就业人数与失业率"
        assert charts[3]["title"] == "图4：联邦基金目标利率上下限"
        assert "FRED" not in str(charts)
        assert charts[1]["y_axes"][0]["name"] == "同比 (%)"
        # 图2 带 3% 分界线配置，其余美国图不配置参考线
        assert charts[1]["mark_lines"] == [{
            "y": 3, "label": "3% 分界线", "color": "#e0a100", "text_color": "#a87900"}]
        assert "mark_lines" not in charts[0]
        assert "mark_lines" not in charts[2]
        assert "mark_lines" not in charts[3]
        assert [s["name"] for s in charts[1]["series"]] == [
            "美国CPI同比", "美国核心CPI同比", "美国核心PPI同比"]
        assert [d for d, _ in charts[1]["series"][0]["data"]] == ["2026-09", "2026-10", "2026-11"]
        # 东财已给出同比率，直接落库展示，不再由指数水平二次计算
        assert [v for _, v in charts[1]["series"][0]["data"]] == [3.7, 3.7, 3.7]
        assert [v for _, v in charts[1]["series"][1]["data"]] == [2.9, 2.9, 2.9]
        assert [v for _, v in charts[1]["series"][2]["data"]] == [4.9, 4.9, 4.9]
        assert [s["name"] for s in charts[2]["series"]] == [
            "美国新增非农就业人数", "美国失业率"]
        assert charts[2]["series"][1]["y_axis_index"] == 1
        assert [v for _, v in charts[2]["series"][1]["data"]] == [4.0, 4.0, 4.0]
        assert [s["name"] for s in charts[3]["series"]] == [
            "联邦基金目标利率上限", "联邦基金目标利率下限"]

    def test_no_data_returns_four_empty_charts(self):
        charts = build_us_macro_charts(pd.DataFrame(), months=3)
        assert [c["id"] for c in charts] == [
            "us_gdp", "us_prices", "us_employment", "us_rates"]
        assert all(c["series"] == [] for c in charts)


class TestEtfDashboard:
    def test_aggregates_by_tag_and_months(self):
        df = pd.DataFrame([
            {"基金代码": "510050", "交易日期": "2026-10-15", "份额变化(亿份)": 9.0, "规模变化(亿元)": 10.0},
            {"基金代码": "510050", "交易日期": "2026-11-18", "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0},
            {"基金代码": "510300", "交易日期": "2026-11-18", "份额变化(亿份)": 3.0, "规模变化(亿元)": 4.0},
            {"基金代码": "510050", "交易日期": "2026-11-19", "份额变化(亿份)": 5.0, "规模变化(亿元)": 6.0},
            {"基金代码": "518880", "交易日期": "2026-11-19", "份额变化(亿份)": -0.5, "规模变化(亿元)": -1.5},
            {"基金代码": "510050", "交易日期": "2026-11-20", "份额变化(亿份)": 7.0, "规模变化(亿元)": 8.0},
        ])
        tag_map = {"510050": ["宽基", "汇金"], "510300": ["汇金"], "518880": ["黄金"]}
        # 汇金原图 + 汇金细分 + 黄金原图 + 黄金累计 + 宽基原图 + 宽基累计 + 六大宽基各 2 图 = 18
        # 近1月只保留 2026-11；510050 规模变化 = 2+6+8 = 16，510300 = 4，合计 20
        charts = build_etf_charts(df, tag_map, months=1)
        assert [c["id"] for c in charts] == [
            "etf_huijin", "etf_huijin_detail", "etf_gold", "etf_gold_cumulative",
            "etf_broad", "etf_broad_cumulative", "etf_hs300_stock", "etf_hs300_top5", "etf_kc50_stock",
            "etf_kc50_top5", "etf_cyb_stock", "etf_cyb_top5", "etf_sz50_stock",
            "etf_sz50_top5", "etf_a500_stock", "etf_a500_top5", "etf_a1000_stock",
            "etf_a1000_top5"]
        hj = charts[0]
        assert hj.get("layout") is None  # 汇金原图为默认时间序列
        assert hj["etf_count"] == 2
        assert hj["series"][0]["data"] == [
            ["2026-11-18", 4.0], ["2026-11-19", 5.0], ["2026-11-20", 7.0]]
        assert hj["series"][1]["data"] == [
            ["2026-11-18", 6.0], ["2026-11-19", 6.0], ["2026-11-20", 8.0]]
        detail = charts[1]
        assert detail["layout"] == "etf_rank"
        assert detail["group"] == "huijin_detail"
        assert detail["total_cap_change"] == 20.0
        assert detail["total_share_change"] == 16.0
        assert detail["series"][0]["data"] == [["510050", 16.0], ["510300", 4.0]]  # 降序
        # 点击柱子展开每日明细所需的元数据：代码/简称与柱子同序，起始日与图表同口径
        # （近1月 = 最新日 2026-11-20 往前滚动 1 个自然月 → 2026-10-20 起）
        assert detail["detail_start"] == "2026-10-20"
        assert detail["rank_meta"] == [
            {"code": "510050", "name": "510050"}, {"code": "510300", "name": "510300"}]
        gold = charts[2]
        assert gold["id"] == "etf_gold"
        assert gold["wide"] is True  # 黄金维度份额变化/申赎净流入图整行展示
        assert gold["series"][0]["data"] == [["2026-11-19", -0.5]]
        # 黄金累计图（索引3）：从区间起始日逐日累加，末值为区间净变化；整行展示
        cum = charts[3]
        assert cum["id"] == "etf_gold_cumulative"
        assert cum["wide"] is True and cum["dim"] == "gold"
        assert cum["series"][0]["data"] == [["2026-11-19", -0.5]]
        assert cum["series"][1]["data"] == [["2026-11-19", -1.5]]  # 回退规模变化
        assert cum["series"][2]["data"] == []  # 无「份额(亿份)」列

        full = build_etf_charts(df, tag_map, months=0)
        # 全量区间：510050 = 10+2+6+8 = 26；510300 = 4
        assert full[0]["series"][0]["data"][0] == ["2026-10-15", 9.0]
        assert full[1]["series"][0]["data"] == [["510050", 26.0], ["510300", 4.0]]
        assert full[1]["total_cap_change"] == 30.0
        assert full[1]["detail_start"] == ""  # 全部区间不设起始月

    def test_etf_rank_sort_with_negative_and_name(self):
        """净流入有正有负时按降序，X 轴标签优先用基金简称。"""
        df = pd.DataFrame([
            {"基金代码": "510050", "基金简称": "上证50ETF", "交易日期": "2026-11-19",
             "份额变化(亿份)": 1.0, "规模变化(亿元)": -3.0},
            {"基金代码": "510300", "基金简称": "沪深300ETF", "交易日期": "2026-11-19",
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 8.0},
            {"基金代码": "159915", "基金简称": "创业板ETF", "交易日期": "2026-11-19",
             "份额变化(亿份)": 0.5, "规模变化(亿元)": 5.0},
        ])
        tag_map = {c: ["汇金"] for c in ["510050", "510300", "159915"]}
        detail = build_etf_charts(df, tag_map, months=1)[1]  # 细分图在索引1
        data = detail["series"][0]["data"]
        assert data == [["沪深300ETF", 8.0], ["创业板ETF", 5.0], ["上证50ETF", -3.0]]
        assert detail["total_cap_change"] == 10.0  # 8+5-3
        assert [m["code"] for m in detail["rank_meta"]] == ["510300", "159915", "510050"]
        assert [m["name"] for m in detail["rank_meta"]] == [d[0] for d in data]

    def test_rank_names_use_full_name_map(self):
        """看板排名图 X 轴与 rank_meta 用完整中文名，原始简称不被直接展示。"""
        df = pd.DataFrame([
            {"基金代码": "510050", "基金简称": "50ETF", "交易日期": "2026-11-19",
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0},
            {"基金代码": "510300", "基金简称": "HS300ETF", "交易日期": "2026-11-19",
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 4.0},
            {"基金代码": "588000", "基金简称": "科创50", "交易日期": "2026-11-19",
             "份额变化(亿份)": 3.0, "规模变化(亿元)": 6.0},
        ])
        name_map = {
            "510050": "上证50ETF华夏",
            "510300": "沪深300ETF易方达",
            "588000": "科创50ETF华夏",
        }
        tag_map = {"510050": ["汇金"], "510300": ["汇金"], "588000": ["科创50", "宽基"]}
        charts = build_etf_charts(df, tag_map, months=1, name_map=name_map)
        detail = next(c for c in charts if c["id"] == "etf_huijin_detail")
        assert detail["series"][0]["data"] == [
            ["沪深300ETF易方达", 4.0], ["上证50ETF华夏", 2.0]]
        assert [m["name"] for m in detail["rank_meta"]] == [d[0] for d in detail["series"][0]["data"]]
        top5 = next(c for c in charts if c["id"] == "etf_kc50_top5")
        assert top5["series"][1]["data"] == [["科创50ETF华夏", 6.0]]
        assert top5["rank_meta"][0]["name"] == "科创50ETF华夏"

    def test_huijin_detail_prefers_net_inflow_column(self):
        """有「净流入(亿元)」列时细分图用申赎口径，不用规模变化。"""
        df = pd.DataFrame([
            {"基金代码": "510050", "基金简称": "上证50ETF", "交易日期": "2026-11-20",
             "份额变化(亿份)": 10.0, "规模变化(亿元)": 42.7, "净流入(亿元)": 35.7},
        ])
        tag_map = {"510050": ["汇金"]}
        detail = build_etf_charts(df, tag_map, months=1)[1]
        assert detail["total_cap_change"] == 35.7  # 净流入而非规模变化 42.7
        assert detail["series"][0]["data"] == [["上证50ETF", 35.7]]

    def test_etf_chart_flow_uses_net_inflow(self):
        """原图第二条线统一为申赎净流入：有净流入列用申赎口径，标题/Y轴同步改名；无该列回退规模变化。"""
        df = pd.DataFrame([
            {"基金代码": "510050", "基金简称": "上证50ETF", "交易日期": "2026-11-20",
             "份额变化(亿份)": 10.0, "规模变化(亿元)": 42.7, "净流入(亿元)": 35.7},
        ])
        chart = build_etf_charts(df, {"510050": ["汇金"]}, months=1)[0]
        assert "申赎净流入" in chart["title"]
        assert chart["y_axes"][1]["name"] == "申赎净流入 (亿元)"
        assert chart["series"][1]["name"] == "汇金·申赎净流入"
        assert chart["series"][1]["data"] == [["2026-11-20", 35.7]]  # 净流入 35.7，非规模变化 42.7

        # 折算日净流入为空：该日不出现在资金流序列
        df2 = pd.DataFrame([
            {"基金代码": "510050", "交易日期": "2026-11-20",
             "份额变化(亿份)": 10.0, "规模变化(亿元)": 42.7, "净流入(亿元)": None},
        ])
        chart2 = build_etf_charts(df2, {"510050": ["汇金"]}, months=1)[0]
        assert chart2["series"][1]["data"] == []

        # 旧数据无净流入列：回退规模变化以兼容
        df3 = pd.DataFrame([
            {"基金代码": "510050", "交易日期": "2026-11-20",
             "份额变化(亿份)": 10.0, "规模变化(亿元)": 42.7},
        ])
        chart3 = build_etf_charts(df3, {"510050": ["汇金"]}, months=1)[0]
        assert chart3["series"][1]["data"] == [["2026-11-20", 42.7]]

    def test_daily_detail_summary_and_day(self):
        """按天汇总含区间合计；展开某天返回当日各 ETF 明细并按规模变化降序。"""
        df = pd.DataFrame([
            {"基金代码": "510050", "基金简称": "上证50ETF", "交易日期": "2026-11-19",
             "份额变化(亿份)": 1.0, "份额变化率(%)": 5.0, "规模变化(亿元)": 2.0, "规模变化率(%)": 4.0},
            {"基金代码": "510300", "基金简称": "沪深300ETF", "交易日期": "2026-11-19",
             "份额变化(亿份)": 3.0, "份额变化率(%)": 6.0, "规模变化(亿元)": 6.0, "规模变化率(%)": 7.0},
            {"基金代码": "510050", "基金简称": "上证50ETF", "交易日期": "2026-11-20",
             "份额变化(亿份)": -1.0, "份额变化率(%)": -2.0, "规模变化(亿元)": -3.0, "规模变化率(%)": -1.0},
            {"基金代码": "510300", "基金简称": "沪深300ETF", "交易日期": "2026-11-20",
             "份额变化(亿份)": 2.0, "份额变化率(%)": 3.0, "规模变化(亿元)": 5.0, "规模变化率(%)": 2.0},
        ])
        tag_map = {"510050": ["汇金"], "510300": ["汇金"], "518880": ["黄金"]}
        summary = build_etf_daily_detail(df, tag_map, months=1)
        assert summary["range"] == "近 1 个月"
        # 测试数据无净流入列，回退到规模变化合计
        assert summary["total"] == {"share": 5.0, "cap": 10.0, "net": 10.0, "days": 2}
        assert [r["date"] for r in summary["rows"]] == ["2026-11-20", "2026-11-19"]
        assert summary["rows"][0] == {"date": "2026-11-20", "share": 1.0, "cap": 2.0,
                                       "net": 2.0, "count": 2}

        day = build_etf_daily_detail(df, tag_map, months=1, date="2026-11-19")
        assert day["date"] == "2026-11-19"
        assert [r["code"] for r in day["rows"]] == ["510300", "510050"]  # 规模变化降序
        assert day["rows"][0]["name"] == "沪深300ETF"
        assert day["rows"][0]["share_rate"] == 6.0

    def test_etf_custom_date_range_overrides_months(self):
        """start/end 精确日期优先于 months，图表与按天明细同口径。"""
        df = pd.DataFrame([
            {"基金代码": "510050", "基金简称": "上证50ETF", "交易日期": "2026-10-15",
             "份额变化(亿份)": 9.0, "规模变化(亿元)": 10.0},
            {"基金代码": "510050", "基金简称": "上证50ETF", "交易日期": "2026-11-10",
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 3.0},
            {"基金代码": "510050", "基金简称": "上证50ETF", "交易日期": "2026-11-18",
             "份额变化(亿份)": 4.0, "规模变化(亿元)": 5.0},
            {"基金代码": "510050", "基金简称": "上证50ETF", "交易日期": "2026-11-20",
             "份额变化(亿份)": 7.0, "规模变化(亿元)": 8.0},
        ])
        tag_map = {"510050": ["汇金"]}
        # 指定 11-10 ~ 11-18，即使 months=1 也应以精确区间为准
        charts = build_etf_charts(df, tag_map, months=1, start="2026-11-10", end="2026-11-18")
        hj = charts[0]
        assert hj["series"][0]["data"] == [["2026-11-10", 2.0], ["2026-11-18", 4.0]]
        assert "2026-11-10 ~ 2026-11-18" in hj["note"]
        detail = charts[1]
        assert detail["detail_start"] == "2026-11-10"
        assert detail["detail_end"] == "2026-11-18"
        assert detail["range_label"] == "2026-11-10 ~ 2026-11-18"
        # 细分排名按所选区间重算：11-10(3)+11-18(5)=8，不含区间外的 10-15(10) 与 11-20(8)
        assert detail["series"][0]["data"] == [["上证50ETF", 8.0]]

        # 单边：仅 start
        hj2 = build_etf_charts(df, tag_map, months=12, start="2026-11-18")[0]
        assert [d for d, _ in hj2["series"][0]["data"]] == ["2026-11-18", "2026-11-20"]
        assert hj2["series"][1]["data"]  # 资金流线非空
        # 仅 end
        hj3 = build_etf_charts(df, tag_map, months=12, end="2026-11-10")[0]
        assert [d for d, _ in hj3["series"][0]["data"]] == ["2026-10-15", "2026-11-10"]

        # 按天明细同样按精确区间过滤并反映范围
        daily = build_etf_daily_detail(df, tag_map, months=1, start="2026-11-10", end="2026-11-18")
        assert [r["date"] for r in daily["rows"]] == ["2026-11-18", "2026-11-10"]
        assert daily["range"] == "2026-11-10 ~ 2026-11-18"
        assert daily["total"]["share"] == 6.0  # 2 + 4

    def test_huijin_chart_overlays_index(self):
        """有指数数据时汇金原图叠加日线（上下双图），黄金图与细分图不叠加；窗口与 ETF 一致。"""
        df = pd.DataFrame([
            {"基金代码": "510050", "交易日期": "2026-10-30",
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0},
            {"基金代码": "510050", "交易日期": "2026-11-18",
             "份额变化(亿份)": 3.0, "规模变化(亿元)": 4.0},
            {"基金代码": "518880", "交易日期": "2026-11-18",
             "份额变化(亿份)": -0.5, "规模变化(亿元)": -1.5},
        ])
        tag_map = {"510050": ["汇金"], "518880": ["黄金"]}
        idx = pd.DataFrame([
            {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-10-30", "收盘价": 3410.0},
            {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-11-18", "收盘价": 3520.5},
            {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-11-20", "收盘价": 3600.0},
        ])
        # 精确区间：指数按同窗口截取
        charts = build_etf_charts(df, tag_map, months=12,
                                  start="2026-11-18", end="2026-11-19", index_df=idx)
        hj = charts[0]
        assert hj["layout"] == "etf_overlay"
        assert hj["index_name"] == "上证指数 (点)"
        assert hj["index_data"] == [["2026-11-18", 3520.5]]
        assert "上方叠加上证指数日线" in hj["note"]
        # 细分图、黄金图保持各自布局，不受叠加影响
        assert charts[1].get("layout") == "etf_rank"
        assert charts[2].get("layout") is None

        # 月份模式：low 为滚动起始日（最新数据日 2026-11-18 往前 1 个自然月 = 2026-10-18），
        # 指数按同一滚动起点截取，10-30 也在近1月区间内
        charts_m = build_etf_charts(df, tag_map, months=1, index_df=idx)
        assert [d for d, _ in charts_m[0]["index_data"]] == [
            "2026-10-30", "2026-11-18", "2026-11-20"]

        # 无指数数据：退化为普通单图（兼容既有行为）
        assert build_etf_charts(df, tag_map, months=1)[0].get("layout") is None

    def test_overlay_index_switchable(self):
        """叠加指数可切换：按 index_code 取对应日线与名称，无该指数数据则不叠加。"""
        df = pd.DataFrame([
            {"基金代码": "510050", "交易日期": "2026-11-20",
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0},
        ])
        idx = pd.DataFrame([
            {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-11-20", "收盘价": 3533.0},
            {"指数代码": "000300", "指数名称": "沪深300", "交易日期": "2026-11-20", "收盘价": 4100.0},
            {"指数代码": "399006", "指数名称": "创业板指", "交易日期": "2026-11-20", "收盘价": 2200.0},
        ])
        tag_map = {"510050": ["汇金"]}
        hj = build_etf_charts(df, tag_map, months=1, index_df=idx, index_code="000300")[0]
        assert hj["index_code"] == "000300"
        assert hj["index_name"] == "沪深300 (点)"
        assert hj["index_data"] == [["2026-11-20", 4100.0]]
        assert "上方叠加沪深300日线" in hj["note"]
        # 切换另一指数
        hj2 = build_etf_charts(df, tag_map, months=1, index_df=idx, index_code="399006")[0]
        assert hj2["index_name"] == "创业板指 (点)"
        assert hj2["index_data"] == [["2026-11-20", 2200.0]]
        # 不存在的指数：退化为普通单图
        hj3 = build_etf_charts(df, tag_map, months=1, index_df=idx, index_code="999999")[0]
        assert hj3.get("layout") is None

    def test_gold_chart_overlay_comex_gold(self):
        """黄金主图固定叠加 COMEX 黄金（990001），单位美元/盎司，上下双图。

        不能沿用用户为汇金/宽基选的 overlay_index（A 股指数）：黄金维度比较的是
        黄金 ETF 份额/申赎与金价，叠加 A 股指数量纲与业务口径都不对。
        """
        df = pd.DataFrame([
            {"基金代码": "518880", "基金简称": "黄金ETF", "交易日期": "2026-11-20",
             "份额(亿份)": 100.0, "规模(亿元)": 700.0,
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 14.0, "净流入(亿元)": 14.0},
        ])
        idx = pd.DataFrame([
            {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-11-20", "收盘价": 3520.0},
            {"指数代码": "990001", "指数名称": "COMEX黄金", "交易日期": "2026-11-20", "收盘价": 3806.4},
        ])
        tags = {"518880": ["黄金"]}
        gold = next(c for c in build_etf_charts(
            df, tags, months=1, start="2026-11-20", end="2026-11-20",
            index_df=idx, index_code="000300", dim="gold") if c["id"] == "etf_gold")
        assert gold["id"] == "etf_gold"
        assert gold["layout"] == "etf_overlay"   # 上格金价 / 下格份额与净流入
        assert gold["index_code"] == "990001"
        assert gold["index_name"] == "COMEX黄金 (美元/盎司)"
        assert gold["index_data"] == [["2026-11-20", 3806.4]]
        assert "上方叠加COMEX黄金日线" in gold["note"]
        assert [s["type"] for s in gold["series"]] == ["bar", "bar"]

        # 无 COMEX 数据时退化为普通单图，不误用 A 股指数顶替
        no_gold = next(c for c in build_etf_charts(
            df, tags, months=1, start="2026-11-20", end="2026-11-20",
            index_df=idx.iloc[:1], index_code="000001", dim="gold") if c["id"] == "etf_gold")
        assert no_gold.get("layout") is None

    def test_gold_chart_overlays_usd_index_with_comex(self):
        """黄金主图同时叠 COMEX 黄金 + 美元指数：同图两条线、各带量纲，
        缺美元指数（未采集）时退化为只叠 COMEX，兼容字段仍指向第一条。"""
        df = pd.DataFrame([
            {"基金代码": "518880", "基金简称": "黄金ETF", "交易日期": "2026-11-20",
             "份额(亿份)": 100.0, "规模(亿元)": 700.0,
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 14.0, "净流入(亿元)": 14.0},
        ])
        idx = pd.DataFrame([
            {"指数代码": "990001", "指数名称": "COMEX黄金", "交易日期": "2026-11-20", "收盘价": 3806.4},
            {"指数代码": "990002", "指数名称": "美元指数", "交易日期": "2026-11-20", "收盘价": 106.5},
        ])
        tags = {"518880": ["黄金"]}
        gold = next(c for c in build_etf_charts(
            df, tags, months=1, start="2026-11-20", end="2026-11-20",
            index_df=idx, dim="gold") if c["id"] == "etf_gold")
        assert gold["layout"] == "etf_overlay"
        assert [o["code"] for o in gold["overlays"]] == ["990001", "990002"]
        assert [o["name"] for o in gold["overlays"]] == ["COMEX黄金 (美元/盎司)", "美元指数 (点)"]
        assert gold["overlays"][1]["data"] == [["2026-11-20", 106.5]]
        # 单叠加兼容字段仍指向第一条，旧前端/旧缓存结构不破
        assert gold["index_code"] == "990001"
        assert gold["index_name"] == "COMEX黄金 (美元/盎司)"
        assert "上方叠加COMEX黄金、美元指数日线" in gold["note"]

        only = next(c for c in build_etf_charts(
            df, tags, months=1, start="2026-11-20", end="2026-11-20",
            index_df=idx.iloc[:1], dim="gold") if c["id"] == "etf_gold")
        assert [o["code"] for o in only["overlays"]] == ["990001"]
        assert only["index_code"] == "990001"

    def test_no_tags_returns_empty_series(self):
        df = pd.DataFrame([
            {"基金代码": "510050", "交易日期": "2026-11-20",
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0},
        ])
        charts = build_etf_charts(df, {}, months=12)
        assert [c["id"] for c in charts] == [
            "etf_huijin", "etf_huijin_detail", "etf_gold", "etf_gold_cumulative",
            "etf_broad", "etf_broad_cumulative", "etf_hs300_stock", "etf_hs300_top5", "etf_kc50_stock",
            "etf_kc50_top5", "etf_cyb_stock", "etf_cyb_top5", "etf_sz50_stock",
            "etf_sz50_top5", "etf_a500_stock", "etf_a500_top5", "etf_a1000_stock",
            "etf_a1000_top5"]
        assert all(c.get("etf_count", 0) == 0 for c in charts)
        assert all(not s["data"] for c in charts for s in c["series"])


class TestDashboardApi:
    def test_dashboard_endpoint(self, client, db_path, config):
        runtime._invalidate_dash_cache()
        storage.upsert_derived(db_path, _derived_rows(["GOLD_NEW_TON", "M2_YOY"], ["2026-10"]))
        storage.upsert_index(db_path, _index_rows(), "test")
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["黄金"]}
        storage.save_etf_config(db_path, etf_cfg)

        # 聚合接口已删除：各视图各取自己的分组接口
        meta = client.get("/api/dashboard/meta").json()
        macro = client.get("/api/dashboard/macro?months=12").json()
        fund = client.get("/api/dashboard/fund?months=12").json()
        us = client.get("/api/dashboard/macro-us?months=12").json()
        etf = client.get("/api/dashboard/etf?months=12&dim=all").json()

        assert macro["params"]["months"] == 12
        assert len(macro["charts"]) == 17
        assert "fai_investment" in [c["id"] for c in macro["charts"]]
        assert "trade_real_rate" in [c["id"] for c in macro["charts"]]
        assert {"finished_inventory", "industrial_value", "pmi", "pmi_scissors",
                "capacity_utilization"} <= {c["id"] for c in macro["charts"]}
        assert "amac_fund" not in [c["id"] for c in macro["charts"]]
        assert [c["id"] for c in fund["charts"]] == [
            "amac_fund_scale", "amac_fund_class"]
        assert [c["id"] for c in us["charts"]] == [
            "us_gdp", "us_prices", "us_employment", "us_rates"]
        charts = etf["charts"]
        assert [c["id"] for c in charts] == [
            "etf_huijin", "etf_huijin_detail", "etf_gold", "etf_gold_cumulative",
            "etf_broad", "etf_broad_cumulative", "etf_hs300_stock", "etf_hs300_top5",
            "etf_kc50_stock", "etf_kc50_top5", "etf_cyb_stock", "etf_cyb_top5",
            "etf_sz50_stock", "etf_sz50_top5", "etf_a500_stock", "etf_a500_top5",
            "etf_a1000_stock", "etf_a1000_top5"]
        assert charts[0]["etf_count"] == 1
        assert "generated_at" in etf and "data_version" in etf
        # 接口透传指数数据：汇金与宽基主图叠加所选指数日线（上下双图）
        hj = charts[0]
        assert hj["layout"] == "etf_overlay"
        assert [d for d, _ in hj["index_data"]] == ["2026-10-30", "2026-10-31"]
        assert charts[2].get("layout") is None  # 黄金图为普通时间序列
        assert charts[4]["layout"] == "etf_overlay"  # 宽基主图
        # 默认叠加指数为上证指数，并返回可用指数选项
        assert etf["params"]["overlay_index"] == "000001"
        assert {o["code"]: o["name"] for o in etf["index_options"]} == {"000001": "上证指数"}
        assert {o["code"]: o["name"] for o in meta["index_options"]} == {"000001": "上证指数"}

        # 切换叠加指数：接口按 overlay_index 取对应指数日线
        etf2 = client.get("/api/dashboard/etf?months=12&dim=all&overlay_index=000001").json()
        assert etf2["params"]["overlay_index"] == "000001"
        assert etf2["charts"][0]["index_code"] == "000001"

    def test_dashboard_endpoint_uses_full_etf_names(self, client, db_path, config, monkeypatch):
        """看板接口把完整中文名映射透传到 ETF 排名图，不再直接暴露场内简称。"""
        runtime._invalidate_dash_cache()
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"]}
        storage.save_etf_config(db_path, etf_cfg)
        monkeypatch.setattr(runtime, "_fund_name_map",
                            lambda: {"510050": "上证50ETF华夏"})
        data = client.get("/api/dashboard/etf?months=12&dim=huijin").json()
        detail = data["charts"][1]
        names = [name for name, _ in detail["series"][0]["data"]]
        assert "上证50ETF华夏" in names
        assert "50ETF" not in names
        assert any(m["name"] == "上证50ETF华夏" for m in detail["rank_meta"])
        runtime._invalidate_dash_cache()

    def test_dashboard_endpoint_macro_date_range(self, client, db_path):
        runtime._invalidate_dash_cache()
        storage.upsert_derived(db_path, _derived_rows(["GOLD_NEW_TON"], ["2026-08", "2026-10"]))
        data = client.get(
            "/api/dashboard/macro?months=1&start=2026-09-01&end=2026-10-31"
        ).json()
        assert data["params"]["start"] == "2026-09-01"
        assert data["params"]["end"] == "2026-10-31"
        gold = next(c for c in data["charts"] if c["id"] == "gold")
        assert [d for d, _ in gold["series"][0]["data"]] == ["2026-10"]

    def test_dashboard_endpoint_etf_date_range(self, client):
        runtime._invalidate_dash_cache()
        data = client.get(
            "/api/dashboard/etf?months=12&dim=all"
            "&start=2026-11-10&end=2026-11-20"
        ).json()
        assert data["params"]["start"] == "2026-11-10"
        assert data["params"]["end"] == "2026-11-20"
        ids = [c["id"] for c in data["charts"]]
        assert "etf_huijin" in ids and "etf_gold" in ids and "etf_gold_cumulative" in ids
        cum = next(c for c in data["charts"] if c["id"] == "etf_gold_cumulative")
        assert all("2026-11-10" <= d <= "2026-11-20"
                   for s in cum["series"] for d, _ in s["data"])

    def test_etf_range_recomputes_rank_and_cumulative(self, client, db_path, config):
        """日期区间变化必须联动 ETF 聚合图：细分 / Top5 排名按区间重算，
        累计曲线按区间起点重新累计；快照窗口（months）与全量快照也不能再用全区间合计。"""
        runtime._invalidate_dash_cache()
        storage.upsert_etf(db_path, pd.DataFrame([
            {"基金代码": "510050", "基金简称": "50ETF", "交易市场": "SH",
             "交易日期": "2024-12-30", "份额(亿份)": 80.0, "单位净值(元)": 3.0,
             "规模(亿元)": 240.0, "数据源": "test", "采集时间": "test"},
            {"基金代码": "510050", "基金简称": "50ETF", "交易市场": "SH",
             "交易日期": "2025-01-02", "份额(亿份)": 90.0, "单位净值(元)": 3.0,
             "规模(亿元)": 270.0, "数据源": "test", "采集时间": "test"},
            {"基金代码": "510050", "基金简称": "50ETF", "交易市场": "SH",
             "交易日期": "2026-11-18", "份额(亿份)": 100.0, "单位净值(元)": 3.0,
             "规模(亿元)": 300.0, "数据源": "test", "采集时间": "test"},
            {"基金代码": "510050", "基金简称": "50ETF", "交易市场": "SH",
             "交易日期": "2026-11-20", "份额(亿份)": 104.0, "单位净值(元)": 3.1,
             "规模(亿元)": 322.4, "数据源": "test", "采集时间": "test"},
            {"基金代码": "510300", "基金简称": "300ETF", "交易市场": "SH",
             "交易日期": "2026-11-18", "份额(亿份)": 50.0, "单位净值(元)": 4.0,
             "规模(亿元)": 200.0, "数据源": "test", "采集时间": "test"},
            {"基金代码": "510300", "基金简称": "300ETF", "交易市场": "SH",
             "交易日期": "2026-11-19", "份额(亿份)": 52.0, "单位净值(元)": 4.0,
             "规模(亿元)": 208.0, "数据源": "test", "采集时间": "test"},
            {"基金代码": "510300", "基金简称": "300ETF", "交易市场": "SH",
             "交易日期": "2026-11-20", "份额(亿份)": 54.0, "单位净值(元)": 4.0,
             "规模(亿元)": 216.0, "数据源": "test", "采集时间": "test"},
        ]), "test_range")
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金", "宽基", "沪深300"],
                           "510300": ["汇金", "宽基", "沪深300"]}
        storage.save_etf_config(db_path, etf_cfg)

        def fetch(query: str) -> dict:
            return client.get(f"/api/dashboard/etf?{query}").json()

        # 1) 预生成窗口快照（months=12）：近一年从 2025-11-20 起，应排除 2024/2025 早期行
        snap_huijin = fetch("months=12&dim=huijin")
        detail_snap = next(c for c in snap_huijin["charts"] if c["id"] == "etf_huijin_detail")
        # 510050 = 10-19(+27.84) + 10-20(+7) + 11-20(+12.4)；300ETF = 11-19(+8) + 11-20(+8)
        assert detail_snap["series"][0]["data"] == [["50ETF", 47.24], ["300ETF", 16.0]]

        # 2) 全量快照（months=0）：包含 2025-01-02 的 30 亿净流入，合计更大
        full_huijin = fetch("months=0&dim=huijin")
        detail_full = next(c for c in full_huijin["charts"] if c["id"] == "etf_huijin_detail")
        assert detail_full["series"][0]["data"][0] == ["50ETF", 77.24]

        # 3) 自定义区间 2026-11-19 ~ 2026-11-20：Rank 只统计区间内（510300 仅 11-19/20），
        #    黄金/宽基累计曲线从区间起点重新累计，不沿用全量快照的累计基数
        custom = fetch("months=12&dim=huijin&start=2026-11-19&end=2026-11-20")
        detail_custom = next(c for c in custom["charts"] if c["id"] == "etf_huijin_detail")
        assert detail_custom["series"][0]["data"] == [["300ETF", 16.0], ["50ETF", 12.4]]
        assert detail_custom["detail_start"] == "2026-11-19"
        assert detail_custom["detail_end"] == "2026-11-20"

        custom_broad = fetch("months=12&dim=broad&start=2026-11-19&end=2026-11-20")
        cum_broad = next(c for c in custom_broad["charts"] if c["id"] == "etf_broad_cumulative")
        assert [p[0] for p in cum_broad["series"][1]["data"]] == ["2026-11-19", "2026-11-20"]
        # 累计净流入首值 = 区间首日净流入（300ETF 8.0），次日 = 8.0 + (12.4 + 8.0)
        assert cum_broad["series"][1]["data"] == [
            ["2026-11-19", 8.0], ["2026-11-20", 28.4]]

        # 4) 自定义区间 Top5 同样按区间重算（宽基子维度）
        custom_hs = fetch("months=12&dim=broad-hs300&start=2026-11-20&end=2026-11-20")
        top5 = next(c for c in custom_hs["charts"] if c["id"] == "etf_hs300_top5")
        assert top5["series"][1]["data"] == [["50ETF", 12.4], ["300ETF", 8.0]]

        # 5) 宽基总累计图：每日总份额柱状、累计净流入折线
        broad = fetch("months=12&dim=broad")
        cum_snap = next(c for c in broad["charts"] if c["id"] == "etf_broad_cumulative")
        assert [s["type"] for s in cum_snap["series"]] == ["bar", "line"]

    def test_etf_daily_endpoint_date_range(self, client):
        data = client.get(
            "/api/dashboard/etf-daily?months=12"
            "&start=2026-11-10&end=2026-11-20"
        ).json()
        assert "rows" in data and "total" in data
        assert "2026-11-10" in data["range"]

    def test_etf_daily_endpoint(self, client, db_path, config):
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["黄金"]}
        storage.save_etf_config(db_path, etf_cfg)
        summary = client.get("/api/dashboard/etf-daily?months=12").json()
        assert "rows" in summary and "total" in summary
        assert summary["total"]["days"] >= 1
        target = summary["rows"][0]["date"]
        day = client.get(f"/api/dashboard/etf-daily?months=12&date={target}").json()
        assert day["date"] == target
        assert isinstance(day["rows"], list)
        if day["rows"]:
            assert "code" in day["rows"][0] and "cap" in day["rows"][0]

    def test_etf_daily_endpoint_uses_full_names(self, client, db_path, config, monkeypatch):
        """接口层把完整中文名映射透传给当日明细，展开行展示全称而非场内简称。"""
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["黄金"]}
        storage.save_etf_config(db_path, etf_cfg)
        monkeypatch.setattr(runtime, "_fund_name_map",
                            lambda: {"510050": "上证50ETF华夏", "159915": "创业板ETF易方达"})
        summary = client.get("/api/dashboard/etf-daily?months=12&view=total&dim=huijin").json()
        assert summary["rows"]
        target = summary["rows"][0]["date"]
        day = client.get(
            f"/api/dashboard/etf-daily?months=12&view=total&dim=huijin&date={target}").json()
        assert day["rows"]
        codes = {r["code"] for r in day["rows"]}
        if "510050" in codes:
            assert next(r["name"] for r in day["rows"] if r["code"] == "510050") == "上证50ETF华夏"

    def test_etf_daily_endpoint_broad_dim_and_pagination(self, client, db_path, config):
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["黄金", "宽基"]}
        storage.save_etf_config(db_path, etf_cfg)
        summary = client.get(
            "/api/dashboard/etf-daily?months=12&view=total&dim=broad").json()
        assert summary["dim"] == "broad"
        assert summary["total"]["days"] >= 1
        target = summary["rows"][0]["date"]
        page = client.get(
            f"/api/dashboard/etf-daily?months=12&view=total&dim=broad"
            f"&date={target}&page=1&page_size=1").json()
        assert page["dim"] == "broad" and page["page_size"] == 1
        assert len(page["rows"]) <= 1 and page["total"] >= 1

    def test_etf_daily_broad_index_type_filter(self, client, db_path, config):
        """宽基「指数类型」条件筛选：按 ETF 标签二次过滤后重算合计 / 明细 / 累计。"""
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {
            "510050": ["汇金", "宽基", "上证50"],
            "159915": ["黄金", "宽基", "创业板"],
        }
        storage.save_etf_config(db_path, etf_cfg)
        base = "/api/dashboard/etf-daily?months=12&view=total&dim=broad"

        # 1) 默认全部：两只宽基 ETF 合计（10-20 份额 100 + 50 = 150）
        all_broad = client.get(base).json()
        assert all_broad["index_type"] == ""
        latest = next(r for r in all_broad["rows"] if r["date"] == "2026-10-20")
        assert latest["shares"] == pytest.approx(150.0)
        assert latest["count"] == 2

        # 2) 上证50：只保留 510050（10-20 份额 100；较 10-19 的 98 增加 2，净流入 2×3.5=7）
        sz50 = client.get(base + "&index_type=上证50").json()
        assert sz50["index_type"] == "上证50"
        assert [r["date"] for r in sz50["rows"]] == ["2026-10-20", "2026-10-19"]
        day20 = sz50["rows"][0]
        assert day20["shares"] == pytest.approx(100.0)
        assert day20["change"] == pytest.approx(2.0)
        assert day20["net"] == pytest.approx(7.0)
        assert day20["count"] == 1
        assert sz50["total"]["shares"] == pytest.approx(100.0)
        assert sz50["total"]["cum_net"] == pytest.approx(7.0)

        # 3) 创业板：只保留 159915（仅 10-20 一天，份额 50）
        cyb = client.get(base + "&index_type=创业板").json()
        assert cyb["index_type"] == "创业板"
        assert [r["date"] for r in cyb["rows"]] == ["2026-10-20"]
        assert cyb["rows"][0]["shares"] == pytest.approx(50.0)
        assert cyb["rows"][0]["count"] == 1

        # 4) 无该类型 ETF：空结果但仍回显筛选口径
        empty = client.get(base + "&index_type=沪深300").json()
        assert empty["index_type"] == "沪深300" and empty["rows"] == []
        assert empty["total"]["days"] == 0

        # 5) 当日明细同步按筛选口径过滤
        detail = client.get(
            base + "&index_type=创业板&date=2026-10-20&page=1&page_size=10").json()
        assert [r["code"] for r in detail["rows"]] == ["159915"]

        # 6) 汇金维度不应用指数类型筛选（dim 非 broad 时忽略该参数）
        huijin = client.get(
            "/api/dashboard/etf-daily?months=12&view=total&dim=huijin"
            "&index_type=创业板").json()
        assert huijin["index_type"] == ""
        assert any(r["date"] == "2026-10-20" for r in huijin["rows"])

        # 7) 非法类型给出明确 400
        bad = client.get(base + "&index_type=不存在")
        assert bad.status_code == 400 and "index_type" in bad.text

        # 8) 导出同样支持筛选：表头前缀与文件名带指数类型，数据只含筛选集合
        exp = client.get(
            "/api/export/etfcalc?dim=broad&months=12&index_type=创业板"
            "&start=2026-10-19&end=2026-10-20")
        assert exp.status_code == 200
        assert "etfcalc_broad_cyb" in exp.headers["content-disposition"]
        lines = exp.content.decode("utf-8-sig").strip().splitlines()
        assert lines[0].startswith("交易日,创业板总份额(亿份),创业板总规模(亿元)")
        assert len(lines) == 2 and lines[1].startswith("2026-10-20,50")

    def test_etf_daily_huijin_summary_has_cum_cap(self, client, db_path, config):
        """汇金汇总表补齐累计规模变化：从窗口起始日逐日累加，首日等于当日变化。"""
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["黄金"]}
        storage.save_etf_config(db_path, etf_cfg)
        data = client.get(
            "/api/dashboard/etf-daily?months=12&view=total&dim=huijin").json()
        assert data["dim"] == "huijin" and data["rows"]
        assert all({"cum_share", "cum_net", "cum_cap"} <= set(r)
                   for r in data["rows"])
        assert "cum_cap" in data["total"]
        first_date = min(r["date"] for r in data["rows"])
        first = next(r for r in data["rows"] if r["date"] == first_date)
        assert first["cum_cap"] == first["cap_change"]

    def test_export_etfcalc_csv_by_dim_and_range(self, client, db_path, config):
        """ETF 计算导出按当前维度 + 所选日期区间下载，列与页面表格一致。"""
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["宽基"]}
        storage.save_etf_config(db_path, etf_cfg)
        url = ("/api/export/etfcalc?dim=huijin&months=12"
               "&start=2026-10-19&end=2026-10-20")
        r = client.get(url)
        assert r.status_code == 200
        assert "attachment;" in r.headers["content-disposition"]
        assert "etfcalc_huijin" in r.headers["content-disposition"]
        lines = r.content.decode("utf-8-sig").strip().splitlines()
        assert lines[0] == ("交易日,汇金总份额(亿份),汇金总规模(亿元),份额变化(亿份),"
                            "申赎净流入(亿元),累计份额变化(亿份),累计申赎净流入(亿元),"
                            "累计规模变化(亿元),ETF数")
        assert lines[1:] and all(
            ("2026-10-19" in ln or "2026-10-20" in ln) for ln in lines[1:])
        broad = client.get(
            "/api/export/etfcalc?dim=broad&months=12"
            "&start=2026-10-19&end=2026-10-20")
        assert broad.status_code == 200
        assert "累计规模变化(亿元)" not in broad.content.decode("utf-8-sig").splitlines()[0]
        assert "宽基总份额(亿份)" in broad.content.decode("utf-8-sig").splitlines()[0]


class TestTradeDashboardLayout:
    """交易看板：市场图 + 两融上下联动双 grid 图 + 两融资金流单图。"""

    def setup_method(self):
        dates = [f"2026-11-{d:02d}" for d in range(10, 20)]
        self.df = pd.DataFrame({
            "trade_date": dates,
            "total_amount": [1000 + i for i in range(len(dates))],
            "concentration5": [45 + i * 0.1 for i in range(len(dates))],
            "up_count": [2000 + i for i in range(len(dates))],
            "down_count": [1500 - i for i in range(len(dates))],
            "margin_balance": [18000 + i for i in range(len(dates))],
            "margin_ratio": [280 + i for i in range(len(dates))],
            "margin_financing_ratio": [80.0] * len(dates),
            "financing_to_float_mv": [2.3] * len(dates),
            "financing_buy_pct": [8.5] * len(dates),
            "debt_investors": [500000 + i for i in range(len(dates))],
            "active_investors": [540000 + i for i in range(len(dates))],
        })

    def test_three_charts_with_split_layout(self):
        charts = build_trade_charts(self.df, days=60)
        # 风险溢价率已迁至「估值」维度，国债收益率已迁至「债券」维度
        assert [c["id"] for c in charts] == [
            "trade_market", "trade_margin", "trade_margin_flow", "trade_margin_aux",
            "trade_turnover", "trade_financing_pct"]
        assert charts[0]["layout"] == "trade_market_split"
        assert charts[1]["layout"] == "trade_margin_split"
        # 图3/图4 是单图，靠 wide 与上面两张上下分图对齐成同宽
        assert "layout" not in charts[2] and "layout" not in charts[3]
        assert charts[2]["wide"] is True and charts[3]["wide"] is True
        # 图1成交额按万亿元、两位小数展示：1000 亿元 -> 0.1 万亿元。
        amount = charts[0]["series"][0]
        assert amount["data"][0] == ["2026-11-10", 0.1]
        assert charts[0]["y_axes"][0]["name"] == "成交额 (万亿元)"
        names = {s["name"] for s in charts[1]["series"]}
        assert {"两融余额", "参与交易投资者数", "平均维持担保比例", "融资买入额占比"} <= names
        assert "有负债投资者数" not in names
        # 融资保证金比例、融资余额占流通市值比已从图2移除，放到独立图4
        assert "融资保证金比例" not in names
        assert "融资余额占流通市值比" not in names
        assert charts[1]["y_axes"][0]["name"] == "亿元 / 万名"
        # 图2 带维持担保比例 240% 警戒线配置；图1/图3 不配置参考线
        assert charts[1]["mark_lines"] == [{
            "y": 240, "label": "240% 警戒线", "color": "#e5484d",
            "text_color": "#c5282d", "series": "平均维持担保比例"}]
        assert all("mark_lines" not in charts[i] for i in (0, 2, 3))
        investors = next(s for s in charts[1]["series"] if s["name"] == "参与交易投资者数")
        assert investors["data"][0] == ["2026-11-10", 54.0]
        # 图4：独立单图双轴，两指标分轴（左=融资保证金比例，右=融资余额占流通市值比）
        aux = charts[3]
        assert [a["name"] for a in aux["y_axes"]] == [
            "融资保证金比例 (%)", "融资余额占流通市值比 (%)"]
        assert [a["position"] for a in aux["y_axes"]] == ["left", "right"]
        aux_series = {s["name"]: s for s in aux["series"]}
        assert set(aux_series) == {"融资保证金比例", "融资余额占流通市值比"}
        assert aux_series["融资保证金比例"]["y_axis_index"] == 0
        assert aux_series["融资余额占流通市值比"]["y_axis_index"] == 1
        assert aux_series["融资保证金比例"]["data"][0] == ["2026-11-10", 80.0]
        assert aux_series["融资余额占流通市值比"]["data"][0] == ["2026-11-10", 2.3]
        assert aux["tall"] is True and aux["zoom"] is True

    def test_margin_flow_chart_derives_delta_and_buy_amount(self):
        """图3：当日新增按相邻披露日求差，融资买入额按占比×成交额反推回亿元。"""
        flow = build_trade_charts(self.df, days=60)[2]
        # 两者量级差约 10 倍，分左右轴：柱走左轴、线走右轴
        assert [a["name"] for a in flow["y_axes"]] == ["当日新增 (亿元)", "融资买入额 (亿元)"]
        assert flow["y_axes"][1]["position"] == "right"
        by = {s["name"]: s for s in flow["series"]}
        chg = by["当日新增两融余额"]
        assert chg["type"] == "bar" and chg["color_by_sign"] is True
        assert chg["y_axis_index"] == 0
        # 首日没有前值可比，不出点；其余每天 +1 亿元
        assert chg["data"][0] == ["2026-11-11", 1.0]
        assert len(chg["data"]) == len(self.df) - 1
        buy = by["融资买入额"]
        assert buy["type"] == "line" and buy["y_axis_index"] == 1
        assert buy["color"] == "#2563eb"   # 固定蓝色，避免撞上「跌」的绿
        # 1000 亿元 × 8.5% = 85 亿元
        assert buy["data"][0] == ["2026-11-10", 85.0]

    def test_margin_flow_skips_undisclosed_days(self):
        """两融 T+1 披露：中间某天整行为空时，增量按相邻有值日求差，不能连锁变空。"""
        df = self.df.copy()
        df.loc[df["trade_date"] == "2026-11-12", "margin_balance"] = None
        by = {s["name"]: s for s in build_trade_charts(df, days=60)[2]["series"]}
        chg = dict((d, v) for d, v in by["当日新增两融余额"]["data"])
        assert "2026-11-12" not in chg          # 当日无披露，不产点
        # 11-13 直接对上 11-11：18003 - 18001 = 2，跨过缺口而不是变成 NaN
        assert chg["2026-11-13"] == 2.0
        assert chg["2026-11-19"] == 1.0

    def test_margin_series_keep_axis_index_for_split(self):
        charts = build_trade_charts(self.df, days=60)
        margin = {s["name"]: s for s in charts[1]["series"]}
        assert margin["两融余额"]["y_axis_index"] == 0
        assert margin["参与交易投资者数"]["y_axis_index"] == 2
        assert margin["平均维持担保比例"]["y_axis_index"] == 1
        assert "融资保证金比例" not in margin

    def test_small_ratio_series_on_secondary_axis(self):
        """图2 融资买入额占比走下图右轴（y_axis_index=3）；融资余额占流通市值比改走图4右轴（=1）。"""
        charts = build_trade_charts(self.df, days=60)
        margin = {s["name"]: s for s in charts[1]["series"]}
        assert margin["融资买入额占比"]["y_axis_index"] == 3
        aux = {s["name"]: s for s in charts[3]["series"]}
        assert aux["融资余额占流通市值比"]["y_axis_index"] == 1

    def test_empty_df_still_returns_eight_charts(self):
        charts = build_trade_charts(pd.DataFrame(), days=60)
        assert len(charts) == 6
        assert charts[1]["layout"] == "trade_margin_split"
        assert charts[2]["wide"] is True and charts[3]["wide"] is True
        assert charts[0]["series"] == [] and charts[2]["series"] == []

    def _dates(self, charts):
        return sorted({p[0] for s in charts[0]["series"] for p in s["data"]})

    def test_months_window_like_etf(self):
        """与 ETF 同口径：months=1 只保留最大交易日所在月及前推 0 个月。"""
        charts = build_trade_charts(self.df, months=12)   # 全部在近 12 月内
        assert self._dates(charts) == sorted(self.df["trade_date"].tolist())

    def test_exact_date_range_overrides_months(self):
        charts = build_trade_charts(
            self.df, months=12, start="2026-11-14", end="2026-11-16")
        assert self._dates(charts) == ["2026-11-14", "2026-11-15", "2026-11-16"]

    def test_days_compat_still_works(self):
        """旧参数 days 显式传入仍按最近 N 个交易日截取。"""
        charts = build_trade_charts(self.df, days=3, months=12)
        assert self._dates(charts) == ["2026-11-17", "2026-11-18", "2026-11-19"]


class TestTradeAmountMa20:
    """图1 全A成交额20日均线：基于完整历史、按有效交易日滚动、随窗口截取。"""

    def _df(self, n=25, nan_idx=()):
        dates = [f"2026-11-{d:02d}" for d in range(1, n + 1)]
        amount = [1000 + i * 100 for i in range(n)]
        for i in nan_idx:
            amount[i] = None
        return pd.DataFrame({
            "trade_date": dates, "total_amount": amount,
            "concentration5": [45.0] * n, "up_count": [2000] * n, "down_count": [1500] * n,
            "margin_balance": [18000] * n, "margin_ratio": [280] * n,
            "margin_financing_ratio": [80.0] * n, "financing_to_float_mv": [2.3] * n,
            "financing_buy_pct": [8.5] * n, "debt_investors": [500000] * n,
            "active_investors": [540000] * n,
        })

    def test_ma20_series_on_amount_axis(self):
        charts = build_trade_charts(self._df(), days=0, months=12)
        market = charts[0]
        ma = [s for s in market["series"] if s["name"] == "成交额20日均线"]
        assert len(ma) == 1
        assert ma[0]["y_axis_index"] == 0  # 与成交额同轴（万亿元）
        assert ma[0]["type"] == "line"
        assert "20日均线" in market["note"]

    def test_ma20_uses_full_history_not_window(self):
        """窗口只截取显示点；MA20 仍基于窗口之前完整历史，窗口首日也有正确均线。"""
        df = self._df(n=30)
        full = build_trade_charts(df, days=0, months=12)[0]
        ma_full = {d: v for d, v in next(s for s in full["series"]
                     if s["name"] == "成交额20日均线")["data"]}
        # 取最后 5 个交易日作精确窗口
        win = build_trade_charts(df, start="2026-11-26", end="2026-11-30")[0]
        ma_win = next(s for s in win["series"] if s["name"] == "成交额20日均线")["data"]
        assert len(ma_win) == 5
        for d, v in ma_win:
            assert v == ma_full[d]  # 与全量结果完全一致，未按窗口重算

    def test_ma20_skips_nan_placeholders(self):
        """成交额为空的占位日（假期）不打断滚动窗口，按最近20个有效交易日均值。"""
        df = self._df(n=25, nan_idx=(5, 6))
        market = build_trade_charts(df, days=0, months=12)[0]
        ma = next(s for s in market["series"] if s["name"] == "成交额20日均线")["data"]
        valid = [v for v in df["total_amount"] if pd.notna(v)]
        assert ma[-1][1] == round(sum(valid[-20:]) / 20 / 1e4, 2)
        # 前 19 个有效交易日不满 20 样本 → 不出均线，_points 从首个满窗日开始
        assert len(ma) == 25 - 2 - 20 + 1

    def test_ma20_empty_when_under_20_days(self):
        """不足 20 个有效交易日时不出均线，且不影响其余序列。"""
        df = self._df(n=10)
        market = build_trade_charts(df, days=0, months=12)[0]
        assert [s["name"] for s in market["series"]] == ["全A成交额", "成交集中度(前5%)",
                                                          "上涨家数", "下跌家数"]


class TestValuationDashboard:
    """估值页：42 指标（权益溢价 7 + 指数 PE 12 + 指数 PB 12 + 指数 ROE 11）各一图 + 区间统计。"""

    SPEC_IDS = [
        "val_hs300_fed", "val_hs300_dividend", "val_wind_fed", "val_wind_dividend",
        "val_csi_dividend_fed", "val_csi_dividend_yield", "val_csi_dividend",
        "val_pe_kc50", "val_pe_cyb", "val_pe_kczz",
        "val_pe_csi500", "val_pe_csi1000", "val_pe_csi2000",
        "val_pe_ndx", "val_pe_spx", "val_pe_hs300", "val_pe_zzhl",
        "val_pe_sh", "val_pe_wind_a",
        "val_pb_kc50", "val_pb_cyb", "val_pb_kczz",
        "val_pb_csi500", "val_pb_csi1000", "val_pb_csi2000",
        "val_pb_ndx", "val_pb_spx", "val_pb_hs300", "val_pb_zzhl",
        "val_pb_sh", "val_pb_wind_a",
        "val_roe_sh", "val_roe_hs300", "val_roe_kc50", "val_roe_cyb",
        "val_roe_zzhl", "val_roe_zz500", "val_roe_kczz", "val_roe_zz1000",
        "val_roe_zz2000", "val_roe_ndx", "val_roe_spx",
    ]

    def setup_method(self):
        dates = ["2026-11-%02d" % d for d in range(18, 23)]
        rows = []
        series_values = {
            "hs300_fed": ([4.0, 5.0, 6.0, 7.0, 8.0], 3900.0),
            "wind_a_fed": ([2.0, 3.0, 4.0, 5.0, 6.0], 5000.0),
            "hs300_dividend": ([1.0, 2.0, 3.0, 4.0, 5.0], 3900.0),
            "wind_a_dividend": ([0.5, 1.5, 2.5, 3.5, 4.5], 5000.0),
            "csi_dividend_fed": ([3.0, 4.0, 5.0, 6.0, 7.0], 5500.0),
            "csi_dividend_yield": ([2.0, 3.0, 4.0, 5.0, 6.0], 5500.0),
            "csi_dividend": ([1.0, 2.0, 3.0, 4.0, 5.0], 5500.0),
        }
        for code, (rp, close) in series_values.items():
            for d, v in zip(dates, rp):
                rows.append({
                    "trade_date": d, "series_code": code,
                    "risk_premium": v, "avg": 5.0,
                    "upper1std": 6.0, "lower1std": 4.0,
                    "upper2std": 7.0, "lower2std": 3.0,
                    "ratio": 3.0, "close": close,
                })
        self.df = pd.DataFrame(rows)

    def test_four_metric_charts_with_window_stats(self):
        data = build_valuation_charts(self.df, months=12)
        charts = data["charts"]
        assert [c["id"] for c in charts] == self.SPEC_IDS
        expected = [
            # (title, metric_label, index_name, close, latest, mean, p10, p20, p50, p80, p90, cur_pct)
            ("图1：沪深300风险溢价率", "风险溢价率", "沪深300", 3900.0, 8.0, 6.0, 4.4, 4.8, 6.0, 7.2, 7.6, 90.0),
            ("图2：沪深300股息溢价率", "股息溢价率", "沪深300", 3900.0, 5.0, 3.0, 1.4, 1.8, 3.0, 4.2, 4.6, 90.0),
            ("图3：万得全A风险溢价率", "风险溢价率", "万得全A", 5000.0, 6.0, 4.0, 2.4, 2.8, 4.0, 5.2, 5.6, 90.0),
            ("图4：万得全A股息溢价率", "股息溢价率", "万得全A", 5000.0, 4.5, 2.5, 0.9, 1.3, 2.5, 3.7, 4.1, 90.0),
            ("图5：中证红利风险溢价率", "风险溢价率", "中证红利", 5500.0, 7.0, 5.0, 3.4, 3.8, 5.0, 6.2, 6.6, 90.0),
            ("图6：中证红利股息率", "股息率", "中证红利", 5500.0, 6.0, 4.0, 2.4, 2.8, 4.0, 5.2, 5.6, 90.0),
            ("图7：中证红利股息溢价率", "股息溢价率", "中证红利", 5500.0, 5.0, 3.0, 1.4, 1.8, 3.0, 4.2, 4.6, 90.0),
        ]
        for chart, exp in zip(charts, expected):
            title, label, idx_name, close, latest, mean, p10, p20, p50, p80, p90, cur = exp
            assert chart["title"] == title
            assert chart["layout"] == "valuation_stats"
            assert chart["metric_label"] == label
            assert chart["index_name"] == idx_name
            assert [a["name"] for a in chart["y_axes"]] == [f"{label} (%)", f"{idx_name} (点)"]
            assert [s["name"] for s in chart["series"]] == [label, idx_name]
            st = chart["stats"]
            assert st["date"] == "2026-11-22"
            assert st["n"] == 5
            assert st["value"] == pytest.approx(latest)
            assert st["mean"] == pytest.approx(mean)
            # 线性插值分位（numpy.percentile 默认）：10 / 20 / 50 / 80 / 90 分位
            assert st["p10"] == pytest.approx(p10)
            assert st["p20"] == pytest.approx(p20)
            assert st["p50"] == pytest.approx(p50)
            assert st["p80"] == pytest.approx(p80)
            assert st["p90"] == pytest.approx(p90)
            # 当前百分位（中位秩）：最新值为最大值 → (4 + 0.5×1) / 5 × 100
            assert st["cur_pct"] == pytest.approx(cur)
            idx_line = next(s for s in chart["series"] if s["name"] == idx_name)
            assert idx_line["y_axis_index"] == 1
            assert len(idx_line["data"]) == 5
            assert all(abs(v - close) < 1e-6 for _, v in idx_line["data"])
            metric_line = chart["series"][0]
            assert metric_line["y_axis_index"] == 0
            assert metric_line["data"][0][0] == "2026-11-18"
            assert metric_line["data"][-1][0] == "2026-11-22"

    def test_stats_recomputed_for_selected_window(self):
        full = build_valuation_charts(self.df, months=0)
        narrow = build_valuation_charts(self.df, start="2026-11-20", end="2026-11-22")
        st_full = full["charts"][0]["stats"]
        st_narrow = narrow["charts"][0]["stats"]
        assert st_full["n"] == 5 and st_full["mean"] == pytest.approx(6.0)
        # 所选区间 3 天 [6,7,8]：均值 7、10/20/50/80/90 分位 6.2/6.4/7/7.6/7.8、当前百分位 83.33
        assert st_narrow["n"] == 3
        assert st_narrow["date"] == "2026-11-22"
        assert st_narrow["value"] == pytest.approx(8.0)
        assert st_narrow["mean"] == pytest.approx(7.0)
        assert st_narrow["p10"] == pytest.approx(6.2)
        assert st_narrow["p20"] == pytest.approx(6.4)
        assert st_narrow["p50"] == pytest.approx(7.0)
        assert st_narrow["p80"] == pytest.approx(7.6)
        assert st_narrow["p90"] == pytest.approx(7.8)
        assert st_narrow["cur_pct"] == pytest.approx(83.33)
        line = narrow["charts"][0]["series"][0]
        assert [d for d, _ in line["data"]] == ["2026-11-20", "2026-11-21", "2026-11-22"]
        assert [d for d, _ in narrow["charts"][0]["series"][1]["data"]] == [
            "2026-11-20", "2026-11-21", "2026-11-22"]

    def test_months_window_rolls_from_latest_trade_date(self):
        """近 N 个月从最新交易日往前滚动（含端点），不再对齐到月初。"""
        dates = ["2025-12-19", "2025-12-22", "2026-12-21"]
        rows = []
        for code, close in (("hs300_fed", 3900.0), ("wind_a_fed", 5000.0),
                            ("hs300_dividend", 3900.0), ("wind_a_dividend", 5000.0),
                            ("csi_dividend_fed", 5500.0), ("csi_dividend_yield", 5500.0),
                            ("csi_dividend", 5500.0)):
            for i, d in enumerate(dates):
                rows.append({
                    "trade_date": d, "series_code": code, "risk_premium": 4.0 + i,
                    "avg": 5.0, "upper1std": 6.0, "lower1std": 4.0,
                    "upper2std": 7.0, "lower2std": 3.0, "ratio": 3.0, "close": close,
                })
        df = pd.DataFrame(rows)
        ch = build_valuation_charts(df, months=12)["charts"][0]
        got = [p[0] for p in ch["series"][0]["data"]]
        # 2025-12-21 为周日：滚动 12 个月的起点，2025-12-19 应被排除
        assert got == ["2025-12-22", "2026-12-21"]
        # 自定义精确区间仍以 start/end 为准
        exact = build_valuation_charts(df, start="2025-12-19", end="2025-12-19")["charts"][0]
        assert [p[0] for p in exact["series"][0]["data"]] == ["2025-12-19"]

    def test_index_range_return_stats(self):
        """指数区间统计：区间涨幅、最大回撤、最大涨幅、最高/最低点按所选区间计算。"""
        df = self.df.copy()
        dates = ["2026-11-%02d" % d for d in range(18, 23)]
        df.loc[df["series_code"] == "hs300_fed", "close"] = [100.0, 120.0, 80.0, 150.0, 110.0]
        data = build_valuation_charts(df, months=12)
        ir = data["charts"][0]["stats"]["index_return"]
        assert ir["start"] == dates[0] and ir["end"] == dates[-1]
        assert ir["pct"] == pytest.approx(10.0)
        mdd = ir["max_drawdown"]
        assert mdd["pct"] == pytest.approx(-33.33)
        assert (mdd["peak_date"], mdd["peak"]) == (dates[1], 120.0)
        assert (mdd["trough_date"], mdd["trough"]) == (dates[2], 80.0)
        mg = ir["max_gain"]
        assert mg["pct"] == pytest.approx(87.5)
        assert (mg["trough_date"], mg["trough"]) == (dates[2], 80.0)
        assert (mg["peak_date"], mg["peak"]) == (dates[3], 150.0)
        assert ir["high"] == {"date": dates[3], "value": 150.0}
        assert ir["low"] == {"date": dates[2], "value": 80.0}
        # 单一收盘价不足 2 个有效点时返回空结构（前端显示「—」）
        one = build_valuation_charts(df, start=dates[2], end=dates[2])
        assert one["charts"][0]["stats"]["index_return"]["pct"] is None

    def test_summary_latest_and_premium_matrix(self):
        data = build_valuation_charts(self.df, months=12)
        s = data["summary"]
        assert s["date"] == "2026-11-22"
        assert s["risk_premium"] == 8.0
        assert s["percentile"] == 90.0  # 自算中位秩（全部窗口）最新值
        assert s["upper1std"] == 6.0 and s["lower2std"] == 3.0
        assert s["total_days"] == 5
        prem = s["premiums"]
        assert [x["series_code"] for x in prem] == [
            "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend",
            "csi_dividend_fed", "csi_dividend_yield", "csi_dividend"]
        assert prem[0]["series_name"] == "沪深300风险溢价"
        assert prem[0]["windows"]["all"] == 90.0
        assert set(prem[0]["windows"]) == {"6m", "1y", "3y", "5y", "10y", "all"}
        # 历史不足 10 年：按已有 5 个样本计算，样本数如实记录
        assert prem[0]["samples"]["10y"] == 5
        assert prem[0]["samples"]["all"] == 5

    def test_charts_stats_use_raw_series_when_percentile_table_given(self):
        from market_data.premium_series import compute_premium_percentile_rows
        pct = pd.DataFrame(compute_premium_percentile_rows(self.df.to_dict("records")))
        pct.loc[pct["series_code"] == "hs300_fed", "pct_6m"] = 77.77
        data = build_valuation_charts(self.df, pct, months=12)
        # 摘要仍取百分位表的 pct_all；各图均值/分位按所选区间原始序列计算，不受派生表影响
        assert data["summary"]["percentile"] == 90.0
        st = data["charts"][0]["stats"]
        assert st["p50"] == pytest.approx(6.0)
        assert st["n"] == 5
        assert data["charts"][0]["series"][0]["name"] == "风险溢价率"

    def test_index_pe_charts_unit_and_dim(self):
        """指数 PE 8 图：单位倍、分组 dim、标题与统计口径与权益溢价一致。"""
        pe_rows = []
        pe_vals = {
            "pe_kc50": 42.0, "pe_cyb": 30.0, "pe_kczz": 52.0,
            "pe_csi500": 22.0, "pe_csi1000": 36.0, "pe_csi2000": 105.0,
            "pe_ndx": 26.0, "pe_spx": 23.0,
        }
        for code, base in pe_vals.items():
            for i, d in enumerate(["2026-11-18", "2026-11-19", "2026-11-20",
                                   "2026-11-21", "2026-11-22"]):
                pe_rows.append({
                    "trade_date": d, "series_code": code,
                    "risk_premium": base + i, "ratio": None, "close": 1000.0 + i,
                })
        data = build_valuation_charts(pd.DataFrame(pe_rows), months=12)
        charts = {c["id"]: c for c in data["charts"]}
        assert charts["val_pe_kc50"]["title"] == "图8：科创50PE"
        assert charts["val_pe_csi2000"]["title"] == "图13：中证2000PE"
        assert charts["val_pe_spx"]["title"] == "图15：标普500PE"
        kc = charts["val_pe_kc50"]
        assert kc["metric_unit"] == "倍" and kc["dim"] == "tech"
        assert kc["y_axes"][0]["name"] == "PE (倍)"
        assert kc["stats"]["mean"] == pytest.approx(44.0)
        assert kc["stats"]["value"] == pytest.approx(46.0)
        assert kc["stats"]["cur_pct"] == pytest.approx(90.0)
        assert [s["name"] for s in kc["series"]] == ["PE", "科创50"]
        assert charts["val_pe_csi500"]["dim"] == "mid"
        assert charts["val_pe_ndx"]["dim"] == "overseas"
        # 原 7 图单位仍为 %
        assert charts["val_hs300_fed"]["metric_unit"] == "%"

    def test_empty_input(self):
        data = build_valuation_charts(pd.DataFrame(), months=12)
        assert data["summary"] == {}
        assert [c["id"] for c in data["charts"]] == self.SPEC_IDS
        assert all(c["stats"]["n"] == 0 and c["series"] == [] for c in data["charts"])


class TestBroadEtfDashboard:
    """宽基维度：六大宽基指数各有 Top5 份额/申赎净流入 + 合计流通份额/申赎净流入（叠自身指数）。"""

    @staticmethod
    def _df():
        return pd.DataFrame([
            {"基金代码": "588000", "基金简称": "科创50ETF华夏", "交易日期": "2026-11-20",
             "份额(亿份)": 10.0, "规模(亿元)": 20.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 2.0},
            {"基金代码": "588080", "基金简称": "科创50ETF易方达", "交易日期": "2026-11-20",
             "份额(亿份)": 5.0, "规模(亿元)": 12.0,
             "份额变化(亿份)": -0.5, "规模变化(亿元)": -1.0, "净流入(亿元)": -1.0},
        ])

    def test_kc50_charts(self):
        tags = {"588000": ["科创50", "宽基"], "588080": ["科创50", "宽基"]}
        charts = build_etf_charts(self._df(), tags, months=1)
        top5 = next(c for c in charts if c["id"] == "etf_kc50_top5")
        assert top5["dim"] == "broad" and top5["pair"] == "kc50"
        assert [m["code"] for m in top5["rank_meta"]] == ["588000", "588080"]
        assert top5["series"][1]["data"] == [
            ["科创50ETF华夏", 2.0], ["科创50ETF易方达", -1.0]]
        stock = next(c for c in charts if c["id"] == "etf_kc50_stock")
        assert stock["pair"] == "kc50"
        assert "合计流通份额" in stock["title"] and "申赎净流入" in stock["title"]
        assert stock["series"][0]["data"] == [["2026-11-20", 15.0]]
        assert stock["series"][1]["data"] == [["2026-11-20", 1.0]]  # 2 + (-1)

    def test_broad_cumulative_after_main_chart(self):
        """宽基主图后新增整行图：每日总份额 + 累计申赎净流入。"""
        df = pd.DataFrame([
            {"基金代码": "588000", "基金简称": "科创50ETF华夏", "交易日期": "2026-11-20",
             "份额(亿份)": 10.0, "规模(亿元)": 20.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 1.5},
            {"基金代码": "588080", "基金简称": "科创50ETF易方达", "交易日期": "2026-11-20",
             "份额(亿份)": 5.0, "规模(亿元)": 12.0,
             "份额变化(亿份)": -0.5, "规模变化(亿元)": -1.0, "净流入(亿元)": -0.5},
            {"基金代码": "588000", "基金简称": "科创50ETF华夏", "交易日期": "2026-11-21",
             "份额(亿份)": 12.0, "规模(亿元)": 23.0,
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 3.0, "净流入(亿元)": 2.0},
            {"基金代码": "588080", "基金简称": "科创50ETF易方达", "交易日期": "2026-11-21",
             "份额(亿份)": 6.0, "规模(亿元)": 13.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 1.0, "净流入(亿元)": 1.0},
        ])
        tags = {"588000": ["科创50", "宽基"], "588080": ["科创50", "宽基"]}
        charts = build_etf_charts(df, tags, months=1)
        ids = [c["id"] for c in charts]
        assert ids.index("etf_broad_cumulative") == ids.index("etf_broad") + 1
        cum = next(c for c in charts if c["id"] == "etf_broad_cumulative")
        assert cum["dim"] == "broad" and cum["wide"] is True
        assert cum["title"] == "宽基维度 · 每日总份额/累计申赎净流入"
        assert [a["name"] for a in cum["y_axes"]] == [
            "每日总份额 (亿份)", "累计申赎净流入 (亿元)"]
        assert cum["series"][0]["data"] == [
            ["2026-11-20", 15.0], ["2026-11-21", 18.0]]
        assert cum["series"][0]["type"] == "bar"       # 每日总份额改柱状图
        assert cum["series"][1]["type"] == "line"      # 累计申赎净流入保持折线
        assert cum["series"][1]["data"] == [
            ["2026-11-20", 1.0], ["2026-11-21", 4.0]]

    def test_broad_level_charts_axis_plan(self):
        """宽基存量图的轴方案：累计图两轴共用 0 点；六类合计图份额叠到指数格。

        累计图没有指数可叠，左轴总份额（恒正）+ 右轴累计净流入（正负都有），只能靠
        zero_align 把两条 0 线并到同一格位。
        六类合计图改走 share_on_index：份额与指数同属点位/存量量纲，上格并排两条纵轴，
        下格只留净流入单轴，两格各自自适应，份额曲线不再被负半区压平。
        """
        tags = {"588000": ["科创50", "宽基"], "588080": ["科创50", "宽基"]}
        cum = next(c for c in build_etf_charts(self._df(), tags, months=1, dim="broad")
                   if c["id"] == "etf_broad_cumulative")
        assert cum.get("zero_align") is True
        assert len(cum["y_axes"]) == 2
        for slug in ("hs300", "kc50", "cyb", "sz50", "a500", "a1000"):
            charts = build_etf_charts(self._df(), tags, months=1, dim=f"broad-{slug}")
            chart = next(c for c in charts if c["id"] == f"etf_{slug}_stock")
            assert chart.get("share_on_index") is True, f"etf_{slug}_stock 缺少 share_on_index"
            assert not chart.get("zero_align"), f"etf_{slug}_stock 拆格后不应再对齐 0 点"
            assert [a["name"] for a in chart["y_axes"]] == ["流通份额 (亿份)", "申赎净流入 (亿元)"]

    def test_huijin_total_view_has_scale_and_cumulative(self):
        """汇金「每个交易日总份额」新增总规模与累计申赎净流入。"""
        df = pd.DataFrame([
            {"基金代码": "510050", "基金简称": "50ETF", "交易日期": "2026-11-18",
             "份额(亿份)": 10.0, "规模(亿元)": 35.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 1.5},
            {"基金代码": "510050", "基金简称": "50ETF", "交易日期": "2026-11-19",
             "份额(亿份)": 12.0, "规模(亿元)": 40.0,
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 3.0, "净流入(亿元)": 2.0},
        ])
        res = build_etf_daily_detail(df, {"510050": ["汇金"]}, months=1, view="total")
        assert res["dim"] == "huijin"
        first, last = res["rows"][1], res["rows"][0]
        assert first["cap"] == 35.0 and first["cum_share"] == 1.0
        assert first["cum_net"] == 1.5
        assert last["cap"] == 40.0 and last["cum_share"] == 3.0
        assert last["cum_net"] == 3.5
        assert res["total"]["cap"] == 40.0
        assert res["total"]["cum_share"] == 3.0
        assert res["total"]["cum_net"] == 3.5

    def test_daily_detail_uses_full_name_map(self):
        """当日明细展示优先用完整中文名映射，缺失时回退场内简称。"""
        df = pd.DataFrame([
            {"基金代码": "512100", "基金简称": "1000ETF", "交易日期": "2026-11-19",
             "份额(亿份)": 10.0, "规模(亿元)": 35.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 1.5},
            {"基金代码": "510310", "基金简称": "HS300ETF", "交易日期": "2026-11-19",
             "份额(亿份)": 8.0, "规模(亿元)": 30.0,
             "份额变化(亿份)": 0.5, "规模变化(亿元)": 1.0, "净流入(亿元)": 0.5},
        ])
        tags = {"512100": ["汇金"], "510310": ["汇金"]}
        name_map = {"512100": "中证1000ETF南方", "510310": "沪深300ETF易方达"}
        # view=total 当日明细
        res = build_etf_daily_detail(df, tags, months=1, view="total",
                                     date="2026-11-19", name_map=name_map)
        names = {r["code"]: r["name"] for r in res["rows"]}
        assert names["512100"] == "中证1000ETF南方"
        assert names["510310"] == "沪深300ETF易方达"
        # 不传映射时回退场内简称
        res2 = build_etf_daily_detail(df, tags, months=1, view="total", date="2026-11-19")
        names2 = {r["code"]: r["name"] for r in res2["rows"]}
        assert names2["512100"] == "1000ETF"
        # 映射缺项时该项回退简称
        res3 = build_etf_daily_detail(df, tags, months=1, view="total",
                                      date="2026-11-19", name_map={"512100": "中证1000ETF南方"})
        names3 = {r["code"]: r["name"] for r in res3["rows"]}
        assert names3["512100"] == "中证1000ETF南方" and names3["510310"] == "HS300ETF"
        # view=change 当日明细同样用完整名
        chg = build_etf_daily_detail(df, tags, months=1, view="change",
                                     date="2026-11-19", name_map=name_map)
        assert {r["code"]: r["name"] for r in chg["rows"]}["512100"] == "中证1000ETF南方"

    def test_broad_total_view_has_cumulative_fields(self):
        """宽基维度按交易日汇总：总份额/总规模/份额变化/申赎净流入/累计值/ETF数。"""
        df = pd.DataFrame([
            {"基金代码": "510300", "基金简称": "沪深300ETF", "交易日期": "2026-11-18",
             "份额(亿份)": 10.0, "规模(亿元)": 40.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 1.5},
            {"基金代码": "510310", "基金简称": "沪深300ETF2", "交易日期": "2026-11-18",
             "份额(亿份)": 5.0, "规模(亿元)": 20.0,
             "份额变化(亿份)": -0.5, "规模变化(亿元)": -1.0, "净流入(亿元)": -0.5},
            {"基金代码": "510300", "基金简称": "沪深300ETF", "交易日期": "2026-11-19",
             "份额(亿份)": 12.0, "规模(亿元)": 45.0,
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 3.0, "净流入(亿元)": 2.0},
            {"基金代码": "510310", "基金简称": "沪深300ETF2", "交易日期": "2026-11-19",
             "份额(亿份)": 6.0, "规模(亿元)": 22.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 1.0},
        ])
        tags = {"510300": ["宽基"], "510310": ["宽基"]}
        res = build_etf_daily_detail(df, tags, months=1, view="total", dim="broad")
        assert res["dim"] == "broad"
        first, last = res["rows"][1], res["rows"][0]
        assert (first["date"], first["shares"], first["cap"], first["count"]) == (
            "2026-11-18", 15.0, 60.0, 2)
        assert first["cum_share"] == 0.5 and first["cum_net"] == 1.0
        assert (last["date"], last["shares"], last["cap"], last["count"]) == (
            "2026-11-19", 18.0, 67.0, 2)
        assert last["change"] == 3.0 and last["net"] == 3.0
        assert last["cum_share"] == 3.5 and last["cum_net"] == 4.0
        assert res["total"]["cap"] == 67.0

    def test_broad_day_detail_server_pagination(self):
        """宽基当日明细按 page/page_size 服务端分页。"""
        df = pd.DataFrame([
            {"基金代码": code, "基金简称": name, "交易日期": "2026-11-19",
             "份额(亿份)": shares, "规模(亿元)": cap,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 2.0}
            for code, name, shares, cap in [
                ("510300", "沪深300ETF", 12.0, 45.0),
                ("510310", "沪深300ETF2", 6.0, 22.0),
                ("510330", "沪深300ETF3", 3.0, 11.0),
            ]
        ])
        tags = {c: ["宽基"] for c in ["510300", "510310", "510330"]}
        p1 = build_etf_daily_detail(df, tags, months=1, view="total", dim="broad",
                                    date="2026-11-19", page=1, page_size=1)
        assert p1["dim"] == "broad" and p1["total"] == 3 and p1["pages"] == 3
        assert len(p1["rows"]) == 1
        assert p1["rows"][0]["code"] == "510300"
        assert p1["rows"][0]["cap"] == 45.0 and p1["rows"][0]["net"] == 2.0
        assert p1["total_shares"] == 21.0 and p1["total_cap"] == 78.0
        p2 = build_etf_daily_detail(df, tags, months=1, view="total", dim="broad",
                                    date="2026-11-19", page=2, page_size=1)
        assert p2["page"] == 2 and p2["rows"][0]["code"] == "510310"

    def test_broad_main_and_kc50_overlay_index(self):
        df = self._df()
        tags = {"588000": ["科创50", "宽基"], "588080": ["科创50", "宽基"]}
        idx = pd.DataFrame([
            {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-11-20", "收盘价": 3900.0},
            {"指数代码": "000688", "指数名称": "科创50", "交易日期": "2026-11-20", "收盘价": 1000.0},
        ])
        charts = build_etf_charts(df, tags, months=1, index_df=idx, index_code="000001")
        main = next(c for c in charts if c["id"] == "etf_broad")
        assert main["layout"] == "etf_overlay" and main["index_code"] == "000001"
        assert main["index_data"] == [["2026-11-20", 3900.0]]
        stock = next(c for c in charts if c["id"] == "etf_kc50_stock")
        assert stock["layout"] == "etf_overlay"
        assert stock["index_code"] == "000688"  # 固定科创50，不随用户选择变化
        assert stock["index_data"] == [["2026-11-20", 1000.0]]

    def test_all_six_broad_indices_have_isomorphic_charts(self):
        """六大宽基指数：每个都产出同构 Top5 + 合计图，pair 唯一且叠自身指数。"""
        from market_data.processors.dashboard import BROAD_INDEX_SPECS
        specs = BROAD_INDEX_SPECS
        df = pd.DataFrame([
            {"基金代码": f"9{i:05d}", "基金简称": f"{tag}ETF{i}", "交易日期": "2026-11-20",
             "份额(亿份)": 10.0, "规模(亿元)": 20.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 2.0}
            for i, (tag, _, _) in enumerate(specs)
        ])
        tags = {f"9{i:05d}": [tag, "宽基"] for i, (tag, _, _) in enumerate(specs)}
        idx = pd.DataFrame([
            {"指数代码": code, "指数名称": tag, "交易日期": "2026-11-20", "收盘价": 1000.0 + i}
            for i, (tag, _, code) in enumerate(specs)
        ])
        charts = build_etf_charts(df, tags, months=1, index_df=idx, index_code="000001")
        ids = [c["id"] for c in charts]
        assert len(ids) == 18  # 汇金2 + 黄金2 + 宽基主图1 + 宽基累计1 + 六大宽基×2
        pairs = []
        for tag, slug, code in specs:
            top5 = next(c for c in charts if c["id"] == f"etf_{slug}_top5")
            stock = next(c for c in charts if c["id"] == f"etf_{slug}_stock")
            assert top5["dim"] == stock["dim"] == "broad"
            assert top5["layout"] == "etf_rank" and top5["pair"] == stock["pair"] == slug
            assert tag in top5["title"] and tag in stock["title"]
            assert [m["code"] for m in top5["rank_meta"]] == [f"9{specs.index((tag, slug, code)):05d}"]
            assert stock["layout"] == "etf_overlay" and stock["index_code"] == code
            assert stock["etf_count"] == 1
            pairs.append(slug)
        assert len(set(pairs)) == 6  # 每组 pair 唯一，前端不会跨组并排

    def test_broad_chart_order(self):
        """宽基图排列顺序：沪深300→科创50→创业板→上证50→中证500→中证1000。"""
        specs = [
            ("沪深300", "hs300", "000300"), ("科创50", "kc50", "000688"),
            ("创业板", "cyb", "399006"), ("上证50", "sz50", "000016"),
            ("中证500", "a500", "000905"), ("中证1000", "a1000", "000852"),
        ]
        df = pd.DataFrame([
            {"基金代码": f"9{i:05d}", "基金简称": f"{tag}ETF{i}", "交易日期": "2026-11-20",
             "份额(亿份)": 10.0, "规模(亿元)": 20.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 2.0}
            for i, (tag, _, _) in enumerate(specs)
        ])
        tags = {f"9{i:05d}": [tag, "宽基"] for i, (tag, _, _) in enumerate(specs)}
        charts = build_etf_charts(df, tags, months=1)
        stock_slugs = [c["pair"] for c in charts if c["id"].endswith("_stock")]
        assert stock_slugs == ["hs300", "kc50", "cyb", "sz50", "a500", "a1000"]
        # 每组并排顺序：合计图在左、Top5 柱状排名图在右
        broad_ids = [c["id"] for c in charts
                     if c["dim"] == "broad" and (c["id"].endswith("_stock") or c["id"].endswith("_top5"))]
        for i, slug in enumerate(["hs300", "kc50", "cyb", "sz50", "a500", "a1000"]):
            assert broad_ids[2 * i] == f"etf_{slug}_stock"
            assert broad_ids[2 * i + 1] == f"etf_{slug}_top5"


class TestGoldCumulativeDashboard:
    """黄金维度：累计份额变化 / 累计申赎净流入 / 总份额。"""

    def test_gold_cumulative_chart(self):
        df = pd.DataFrame([
            {"基金代码": "518880", "基金简称": "黄金ETF", "交易日期": "2026-11-18",
             "份额(亿份)": 10.0, "规模(亿元)": 30.0,
             "份额变化(亿份)": 1.0, "规模变化(亿元)": 2.0, "净流入(亿元)": 1.5},
            {"基金代码": "518880", "基金简称": "黄金ETF", "交易日期": "2026-11-19",
             "份额(亿份)": 12.0, "规模(亿元)": 33.0,
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 3.0, "净流入(亿元)": 2.5},
        ])
        charts = build_etf_charts(df, {"518880": ["黄金"]}, months=1)
        cum = next(c for c in charts if c["id"] == "etf_gold_cumulative")
        assert cum["wide"] is True and cum["dim"] == "gold"
        assert cum["title"] == "黄金维度 · 区间累计份额变化及资金流入"
        assert [a["name"] for a in cum["y_axes"]] == [
            "累计份额变化 (亿份)", "累计申赎净流入 (亿元)", "总份额 (亿份)"]
        assert cum["series"][0]["data"] == [
            ["2026-11-18", 1.0], ["2026-11-19", 3.0]]
        assert cum["series"][1]["data"] == [
            ["2026-11-18", 1.5], ["2026-11-19", 4.0]]
        assert cum["series"][2]["data"] == [
            ["2026-11-18", 10.0], ["2026-11-19", 12.0]]
        assert [s["type"] for s in cum["series"]] == ["line", "line", "bar"]  # 总份额改柱状图
        # 汇金累计图不再生成
        assert all(c["id"] != "etf_huijin_cumulative" for c in charts)


class TestOverviewSummary:
    """总览一屏汇总：资产细分、当日完成度、每日采集与最近任务。"""

    @staticmethod
    def _stat(run_date: str, category: str, code: str, rows: int = 1) -> dict:
        return {
            "run_id": f"run_{run_date}", "run_type": "full", "run_date": run_date,
            "category": category, "code": code, "name": code, "rows": rows,
            "collected_at": f"{run_date} 09:00:00",
        }

    def test_summary_endpoint_breakdown_and_daily(self, client, db_path, config):
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["黄金"]}
        storage.save_etf_config(db_path, etf_cfg)
        storage.save_index_config(db_path, {
            "codes": ["000001", "000300", "000688"], "lookback_days": 1,
            "start_date": "", "end_date": "",
        })
        storage.append_collection_stats(db_path, [
            self._stat("2026-11-27", "宏观", "M2"),
            self._stat("2026-11-27", "ETF", "510050"),
            self._stat("2026-11-27", "指数", "000001"),
            self._stat("2026-11-27", "交易", "exchange"),
            self._stat("2026-11-26", "宏观", "M2"),
        ])
        data = client.get("/api/overview/summary?days=7").json()
        cats = {c["key"]: c for c in data["categories"]}
        assert set(cats) == {"macro", "etf", "index", "trade"}
        # 预期来自配置，不硬编码：指数 8 个标的
        assert cats["index"]["expected"] == 3  # 来自 index_config，不硬编码 8
        assert cats["etf"]["expected"] == 2
        _trade_names = {str(it["code"]): str(it["name"]) for it in trade_catalog()}
        assert any(s["name"] == _trade_names["exchange"] for s in cats["trade"]["subs"])
        assert all(c["sub_total"] >= 1 for c in cats.values())
        assert data["as_of"] == "2026-11-27"
        assert [d["date"] for d in data["daily"]] == ["2026-11-27", "2026-11-26"]
        assert data["daily"][0]["categories"]["index"]["actual"] == 1
        assert data["daily"][1]["categories"]["index"]["actual"] == 0
        assert data["daily"][0]["categories"]["macro"]["actual"] == 1

    def test_trade_expected_follows_config_source_of_truth(self, db_path, config):
        """交易应收源来自 config.trade.sources，数量/名称全部动态，不硬编码。"""
        names = {str(it["code"]): str(it["name"]) for it in trade_catalog()}
        cfg = dict(config)
        cfg["trade"] = {"sources": ["exchange", "breadth", "risk_premium"]}
        out = build_overview_summary(db_path, cfg, days=3)
        trade = next(c for c in out["categories"] if c["key"] == "trade")
        assert trade["expected"] == len(cfg["trade"]["sources"])
        assert trade["sub_total"] == len(cfg["trade"]["sources"])
        # 资产表里有但配置未列的源归入「其他」，保持分布总量守恒，但不计入完成度分母
        assert {"exchange", "breadth", "risk_premium"} <= {s["key"] for s in trade["subs"]}
        assert any(s["key"] == "其他" and s["expected"] == 0 for s in trade["subs"])
        # 细分名称来自采集器目录，不是总览模块内的硬编码表
        assert next(s["name"] for s in trade["subs"] if s["key"] == "exchange") == names["exchange"]
        # 配置为空时回退目录全集，不再出现预期 0 的退化口径
        cfg["trade"] = {"sources": []}
        out2 = build_overview_summary(db_path, cfg, days=3)
        trade2 = next(c for c in out2["categories"] if c["key"] == "trade")
        assert trade2["expected"] == len(names)
        assert {s["key"] for s in trade2["subs"]} == set(names)

    def test_summary_keeps_recent_tasks(self, db_path, config):
        tasks = [{"id": "t1", "name": "全量采集", "status": "success"}]
        out = build_overview_summary(db_path, config, days=3, recent_tasks=tasks)
        assert out["recent_tasks"] == tasks
        assert out["days"] == 3


class TestEtfTimeDimension:
    """ETF 看板日/周/月时间维度：周/月由 DWS 聚合表提供，缓存互相隔离。"""

    def test_build_etf_charts_aggregates_by_period_label(self):
        # 周/月数据由 DWS 预先聚合，日期列直接是周期起始日；绘图层只负责按该标签汇总
        df = pd.DataFrame([
            {"基金代码": "510050", "交易日期": "2026-11-02",
             "份额变化(亿份)": 2.0, "规模变化(亿元)": 3.0, "净流入(亿元)": 2.5},
            {"基金代码": "510300", "交易日期": "2026-11-02",
             "份额变化(亿份)": 4.0, "规模变化(亿元)": 5.0, "净流入(亿元)": 4.5},
        ])
        charts = build_etf_charts(
            df, {"510050": ["汇金"], "510300": ["汇金"]}, months=0, period="week")
        hj = charts[0]
        assert hj["period"] == "week"
        assert "按周汇总" in hj["note"]
        # 同一周期的多只 ETF 合并成一根柱子，日期为周期起始日
        assert hj["series"][0]["data"] == [["2026-11-02", 6.0]]
        assert hj["series"][1]["data"] == [["2026-11-02", 7.0]]
        # 默认日维度保持原样，不额外写时间维度注释
        day = build_etf_charts(df, {"510050": ["汇金"]}, months=0)[0]
        assert day["period"] == "day"
        assert "按周汇总" not in day["note"]

    def test_api_period_is_isolated_and_reaches_huijin_broad(self, client, db_path, config):
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金", "宽基"]}
        storage.save_etf_config(db_path, etf_cfg)
        runtime._invalidate_dash_cache()

        def chart(payload, cid):
            return next(c for c in payload["charts"] if c["id"] == cid)

        day = client.get("/api/dashboard/etf?months=12&dim=all&period=day").json()
        week = client.get("/api/dashboard/etf?months=12&dim=all&period=week").json()
        month = client.get("/api/dashboard/etf?months=12&dim=all&period=month").json()
        assert (day["params"]["period"], week["params"]["period"],
                month["params"]["period"]) == ("day", "week", "month")

        # 样本中 510050 有 10-19、10-20 两个交易日，落在同一周/同一月；
        # 日频首日无基准，份额变化按既有口径补 0，周/月聚合后合并为一根柱子
        assert [d for d, _ in chart(day, "etf_huijin")["series"][0]["data"]] == [
            "2026-10-19", "2026-10-20"]
        assert [d for d, _ in chart(week, "etf_huijin")["series"][0]["data"]] == ["2026-10-19"]
        assert [d for d, _ in chart(month, "etf_huijin")["series"][0]["data"]] == ["2026-10-01"]
        # 宽基主图同样跟随时间维度，份额变化与申赎净流入两条序列都在
        assert [d for d, _ in chart(week, "etf_broad")["series"][0]["data"]] == ["2026-10-19"]
        assert [s["name"] for s in chart(week, "etf_broad")["series"]] == [
            "宽基·流通份额变化", "宽基·申赎净流入"]
        assert chart(week, "etf_huijin")["period"] == "week"
        assert "按周汇总" in chart(week, "etf_huijin")["note"]

        # 重复请求命中缓存但仍返回周粒度，不会串到日粒度
        again = client.get("/api/dashboard/etf?months=12&dim=all&period=week").json()
        assert again["cached"] is True
        assert [d for d, _ in chart(again, "etf_huijin")["series"][0]["data"]] == ["2026-10-19"]
        # 非法维度回退到日，不让坏参数穿透到 DWS 查询
        bad = client.get("/api/dashboard/etf?months=12&dim=all&period=quarter").json()
        assert bad["params"]["period"] == "day"


class TestFuturesDashboard:
    """股指期货看板：4 品种 × 双口径（current 当前主力单合约 / rolling 滚动主力），各 4 张上下双图。"""

    @staticmethod
    def _df():
        rows = []
        for idx, (code, name, spot) in enumerate((
            ("IF", "沪深300股指期货", "000300"), ("IH", "上证50股指期货", "000016"),
            ("IC", "中证500股指期货", "000905"), ("IM", "中证1000股指期货", "000852"),
        )):
            for j, day in enumerate(("2026-11-10", "2026-11-11", "2026-12-01")):
                long_oi = 30000 + idx * 1000 + j * 100
                short_oi = 28000 + idx * 800 + j * 50
                settle = 4000.0 + idx * 300 + j * 10
                spot_close = settle + 20.0 + j
                rows.append({
                    "trade_date": day, "variety": code, "variety_name": name,
                    "spot_code": spot, "contract": f"{code}2612",
                    "long_oi": long_oi, "long_oi_chg": -100 + j,
                    "short_oi": short_oi, "short_oi_chg": 50 + j,
                    "net_position": long_oi - short_oi,
                    "futures_settle": settle, "spot_close": spot_close,
                    "spot_change": -1.5 + j, "basis": spot_close - settle,
                    "source": "test", "collected_at": "2026-12-01 11:00:00",
                })
        return pd.DataFrame(rows)

    @classmethod
    def _contracts(cls):
        # 与主力表同值的全合约表样本（只有各品种当前主力合约 IF2612 等）
        return pd.DataFrame(cls._df())

    @staticmethod
    def _roll_data():
        """IF 9-16~9-18：9-17 仍 IF2609、9-18 切 IF2612；全合约表提前保存 IF2612 全生命周期。"""
        main_rows = []
        for day, ct, lo, so, settle, spot in (
            ("2026-09-16", "IF2609", 40000, 43000, 4476.8, 4460.0),
            ("2026-09-17", "IF2609", 26292, 28610, 4460.8, 4380.0),
            ("2026-09-18", "IF2612", 112113, 137263, 4426.6, 4507.39),
        ):
            main_rows.append({
                "trade_date": day, "variety": "IF", "variety_name": "沪深300股指期货",
                "spot_code": "000300", "contract": ct,
                "long_oi": lo, "long_oi_chg": 1, "short_oi": so, "short_oi_chg": 2,
                "net_position": lo - so, "futures_settle": settle,
                "spot_close": spot, "spot_change": 1.0, "basis": spot - settle,
                "source": "test", "collected_at": "2026-09-18 15:10:00",
            })
        contract_rows = []
        for day, ct, lo, so, settle, spot in (
            ("2026-09-16", "IF2609", 40000, 43000, 4476.8, 4460.0),
            ("2026-09-17", "IF2609", 26292, 28610, 4460.8, 4380.0),
            ("2026-09-18", "IF2609", 0, 0, 4508.38, 4507.39),
            ("2026-09-16", "IF2612", 60000, 80000, 4388.0, 4460.0),
            ("2026-09-17", "IF2612", 106808, 131055, 4369.6, 4380.0),
            ("2026-09-18", "IF2612", 112113, 137263, 4426.6, 4507.39),
        ):
            contract_rows.append({
                "trade_date": day, "variety": "IF", "variety_name": "沪深300股指期货",
                "spot_code": "000300", "contract": ct,
                "long_oi": lo, "long_oi_chg": 1, "short_oi": so, "short_oi_chg": 2,
                "net_position": lo - so, "futures_settle": settle,
                "spot_close": spot, "spot_change": 1.0, "basis": spot - settle,
                "source": "test", "collected_at": "2026-09-18 15:10:00",
            })
        return pd.DataFrame(main_rows), pd.DataFrame(contract_rows)

    def test_eight_charts_current_and_rolling_series(self):
        charts = build_index_futures_charts(self._df(), self._contracts(), months=0)
        assert [c["id"] for c in charts] == [
            "futures_IF", "futures_IH", "futures_IC", "futures_IM",
            "futures_IF_rolling", "futures_IH_rolling", "futures_IC_rolling", "futures_IM_rolling"]
        assert [c["mode"] for c in charts] == ["current"] * 4 + ["rolling"] * 4
        assert [c["layout"] for c in charts] == ["trade_futures_split"] * 8
        # 8 张图（两口径 × 4 品种）均带基差 0 分界线配置
        assert all(c["mark_lines"] == [{
            "y": 0, "label": "0 分界线", "color": "#e0a100", "text_color": "#a87900",
        }] for c in charts)
        assert [c["title"] for c in charts[:4]] == [
            "图1：IF 沪深300股指期货", "图2：IH 上证50股指期货",
            "图3：IC 中证500股指期货", "图4：IM 中证1000股指期货"]
        assert all(c["wide"] and c["tall"] for c in charts)
        assert [c["variety"] for c in charts[:4]] == ["IF", "IH", "IC", "IM"]
        assert all(c["contract"] == f"{c['variety']}2612" for c in charts)
        assert all(c["fallback"] is False for c in charts[:4])
        first = charts[0]
        assert first["subtitle"] == "IF2612 · 2026-11-10 ~ 2026-12-01"
        assert [a["name"] for a in first["y_axes"]] == [
            "多 / 空单量 (手)", "净仓位 (手)",
            "期指结算价 / 基准指数 (点)", "基差 (点)"]
        assert [s["name"] for s in first["series"]] == [
            "多单量", "空单量", "净仓位", "期指结算价", "基准指数", "基差"]
        assert [s["y_axis_index"] for s in first["series"]] == [0, 0, 1, 2, 2, 3]
        by_name = {s["name"]: s for s in first["series"]}
        assert by_name["多单量"]["data"] == [
            ["2026-11-10", 30000.0], ["2026-11-11", 30100.0], ["2026-12-01", 30200.0]]
        assert by_name["空单量"]["data"][0] == ["2026-11-10", 28000.0]
        assert by_name["净仓位"]["data"][0] == ["2026-11-10", 2000.0]
        assert by_name["期指结算价"]["data"][0] == ["2026-11-10", 4000.0]
        assert by_name["基准指数"]["data"][0] == ["2026-11-10", 4020.0]
        assert by_name["基差"]["data"][0] == ["2026-11-10", 20.0]
        # 第二品种数值独立，不串品种
        assert charts[1]["series"][0]["data"][0] == ["2026-11-10", 31000.0]
        assert charts[1]["series"][3]["data"][0] == ["2026-11-10", 4300.0]
        # 滚动主力：无换月时标记为空，副标题标明口径
        roll = charts[4]
        assert roll["subtitle"] == "滚动主力 · 换月 0 次"
        assert roll["roll_dates"] == []
        assert len(roll["contract_segments"]) == 1
        assert roll["series"][0]["data"] == by_name["多单量"]["data"]

    def test_current_view_uses_current_contract_lifecycle_without_roll_jump(self):
        main, contracts = self._roll_data()
        charts = build_index_futures_charts(main, contracts, months=0)
        cur = charts[0]
        roll = charts[4]
        assert cur["mode"] == "current" and cur["contract"] == "IF2612"
        assert cur["subtitle"] == "IF2612 · 2026-09-16 ~ 2026-09-18"
        assert cur["fallback"] is False
        cur_net = {s["name"]: s for s in cur["series"]}["净仓位"]["data"]
        # 当前主力单合约取 IF2612 自身全生命周期：9-17 已是 -24247（不是当时主力 IF2609 的 -2318）
        assert cur_net == [
            ["2026-09-16", -20000.0], ["2026-09-17", -24247.0], ["2026-09-18", -25150.0]]
        assert roll["mode"] == "rolling"
        assert roll["subtitle"] == "滚动主力 · 换月 1 次"
        assert roll["roll_dates"] == [
            {"date": "2026-09-18", "from": "IF2609", "to": "IF2612"}]
        assert [seg["contract"] for seg in roll["contract_segments"]] == ["IF2609", "IF2612"]
        assert roll["contract_segments"][0]["start"] == "2026-09-16"
        assert roll["contract_segments"][0]["end"] == "2026-09-17"
        roll_net = {s["name"]: s for s in roll["series"]}["净仓位"]["data"]
        assert roll_net == [
            ["2026-09-16", -3000.0], ["2026-09-17", -2318.0], ["2026-09-18", -25150.0]]

    def test_current_view_falls_back_to_main_same_contract_only(self):
        """全合约表未回补/为空：当前视图仍只取主力表里当前合约的行，不混入旧主力。"""
        main, _ = self._roll_data()
        charts = build_index_futures_charts(main, None, months=0)
        cur = charts[0]
        assert cur["mode"] == "current" and cur["contract"] == "IF2612"
        assert cur["fallback"] is True
        assert [p[0] for p in cur["series"][0]["data"]] == ["2026-09-18"]
        assert [s["name"] for s in cur["series"]][0] == "多单量"

    def test_unbackfilled_legacy_rows_are_excluded(self):
        """线上增量补列后未回补的旧口径行（新列为 NULL、basis 旧值）不参与绘图。"""
        df = self._df()
        legacy = pd.DataFrame([{
            "trade_date": "2026-12-02", "variety": "IF", "spot_code": "000300",
            "basis": 999.0,
        }])
        merged = pd.concat([df, legacy], ignore_index=True)
        charts = build_index_futures_charts(merged, self._contracts(), months=0)
        first = {s["name"]: s for s in charts[0]["series"]}
        dates = {p[0] for p in first["基差"]["data"]}
        assert dates == {"2026-11-10", "2026-11-11", "2026-12-01"}
        assert 999.0 not in [p[1] for p in first["基差"]["data"]]
        assert all("2026-12-02" not in p[0] for s in charts[0]["series"] for p in s["data"])
        assert all("2026-12-02" not in p[0] for c in charts for s in c["series"] for p in s["data"])

    def test_months_and_date_range_filter_both_modes(self):
        df, contracts = self._df(), self._contracts()
        recent = build_index_futures_charts(df, contracts, months=1)
        assert recent[0]["mode"] == "current"
        # 近1月从最新日 2026-12-01 往前滚动 1 个自然月（含端点）→ 11-01 起，首个数据日为 11-10
        assert recent[0]["series"][4]["data"][0][0] == "2026-11-10"
        assert recent[4]["mode"] == "rolling"
        assert recent[4]["series"][4]["data"][0][0] == "2026-11-10"
        ranged = build_index_futures_charts(
            df, contracts, months=12, start="2026-11-11", end="2026-11-11")
        for c in ranged:
            for s in c["series"]:
                assert [p[0] for p in s["data"]] == ["2026-11-11"], c["id"]
        empty = build_index_futures_charts(pd.DataFrame(), pd.DataFrame(), months=12)
        assert [c["id"] for c in empty] == [
            "futures_IF", "futures_IH", "futures_IC", "futures_IM",
            "futures_IF_rolling", "futures_IH_rolling", "futures_IC_rolling", "futures_IM_rolling"]
        assert all(c["series"] == [] for c in empty)
        assert all(c["mode"] == "current" for c in empty[:4])
        assert all(c["mode"] == "rolling" for c in empty[4:])

    def test_futures_group_api_and_snapshot(self, client, db_path):
        storage.upsert_trade_index_futures(db_path, self._df(), "test")
        storage.upsert_trade_index_futures_contracts(db_path, self._contracts(), "test")
        runtime._invalidate_dash_cache()
        res = client.get("/api/dashboard/futures?months=0")
        assert res.status_code == 200
        data = res.json()
        assert data["group"] == "futures"
        assert [c["id"] for c in data["charts"]] == [
            "futures_IF", "futures_IH", "futures_IC", "futures_IM",
            "futures_IF_rolling", "futures_IH_rolling", "futures_IC_rolling", "futures_IM_rolling"]
        assert [c["mode"] for c in data["charts"]] == ["current"] * 4 + ["rolling"] * 4
        assert data["charts"][0]["contract"] == "IF2612"
        assert data["charts"][0]["series"][0]["data"][-1] == ["2026-12-01", 30200.0]
        assert data["charts"][0]["series"][5]["data"][-1] == ["2026-12-01", 22.0]
        again = client.get("/api/dashboard/futures?months=0")
        assert again.json()["charts"] == data["charts"]
        assert again.headers.get("x-dash-cache") == "snapshot"
        # 自定义区间走切片：两口径同时按同一区间裁剪，模式元信息保留
        sliced = client.get(
            "/api/dashboard/futures?months=12&start=2026-11-11&end=2026-11-11").json()
        assert len(sliced["charts"]) == 8
        for c in sliced["charts"]:
            assert [p[0] for p in c["series"][0]["data"]] == ["2026-11-11"]
        assert sliced["charts"][0]["mode"] == "current"
        assert sliced["charts"][4]["mode"] == "rolling"


def test_financing_dashboard_group_returns_five_annual_charts(client, db_path):
    """融资回报看板分组：5 图年度序列，走快照缓存，不随 months 参数裁剪。"""
    from market_data import storage as st
    from market_data.processors import financing as fin
    st.add_financing_year(
        db_path, "2025", 2025, 0,
        fin.validate_row_values("market_total", {
            "ipo_count": 116, "ipo_amount": 1317.7,
            "placement_count": 155, "placement_amount": 8244.6, "placement_share": 86.2,
            "dividend_count": 3544, "dividend_total": 25186.99, "dividend_coverage": 64.6,
            "buyback_count": 1495, "buyback_amount": 1428.1, "buyback_coverage": 27.3,
            "reduction_amount": 4000,
        }) + fin.validate_row_values("buyback_detail", {
            "equity_incentive_amount": 856.9, "equity_incentive_pct": 60,
            "cancelled_amount": 571.2, "cancelled_pct": 40, "buyback_amount": 1428.1,
        }) + fin.validate_row_values("reduction_detail", {
            "reduction_amount": 4000, "reduction_share": 41.83,
        }),
    )
    runtime._invalidate_dash_cache()
    res = client.get("/api/dashboard/financing?months=12")
    assert res.status_code == 200
    data = res.json()
    assert data["group"] == "financing"
    assert [c["id"] for c in data["charts"]] == [
        "fin_scale_return", "fin_scale", "fin_counts", "fin_coverage", "fin_buyback_usage"]
    assert all(c["adaptive_axis"] is True for c in data["charts"])
    c1 = data["charts"][0]
    assert [s["name"] for s in c1["series"]] == ["融资规模", "回报规模", "股东减持规模"]
    assert c1["series"][0]["data"] == [["2025", 9562.3]]
    assert c1["series"][2]["data"] == [["2025", 4000]]
    c2 = data["charts"][1]
    assert c2["title"] == "图2：融资规模"
    assert [s["name"] for s in c2["series"]] == [
        "IPO募资", "定增募资", "股东减持规模", "定增占股权融资%", "减持占股权融资%"]
    assert c2["series"][4]["data"] == [["2025", 41.83]]  # 取自减持明细
    c4 = data["charts"][3]
    assert c4["title"] == "图4：回报规模"
    assert [s["name"] for s in c4["series"]] == [
        "分红规模", "回购规模", "分红覆盖率%", "回购覆盖率%"]
    assert data["charts"][4]["title"] == "图5：回购用途"
    again = client.get("/api/dashboard/financing")
    assert again.headers.get("x-dash-cache") == "snapshot"
    assert again.json()["charts"] == data["charts"]


class TestDashboardGroups:
    """看板按展示内容拆分后的分组接口：元信息、聚合一致性、ETF 维度过滤、非法参数。"""

    GROUP_PATHS = {
        "meta": "/api/dashboard/meta",
        "macro": "/api/dashboard/macro",
        "macro_us": "/api/dashboard/macro-us",
        "fund": "/api/dashboard/fund",
        "etf": "/api/dashboard/etf",
        "trade": "/api/dashboard/trade",
        "glance": "/api/dashboard/glance",
        "futures": "/api/dashboard/futures",
        "bond": "/api/dashboard/bond",
        "valuation": "/api/dashboard/valuation",
        "financing": "/api/dashboard/financing",
    }

    def test_all_groups_share_metadata(self, client):
        """各分组接口都带统一元信息，且 group 标识与路径一致。"""
        runtime._invalidate_dash_cache()
        for group, path in self.GROUP_PATHS.items():
            data = client.get(path).json()
            assert data["group"] == group, path
            assert isinstance(data["cached"], bool), path
            assert data["generated_at"] and data["data_version"], path
            assert isinstance(data["params"], dict), path

    def test_etf_dimensions_partition_all_charts(self, client, db_path, config):
        """ETF 维度拆分后，各维度图表并集恰好等于全量 18 图，且互不重叠。"""
        runtime._invalidate_dash_cache()
        storage.upsert_index(db_path, _index_rows(), "test")
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["黄金", "宽基"]}
        storage.save_etf_config(db_path, etf_cfg)

        all_ids = [c["id"] for c in client.get(
            "/api/dashboard/etf?months=12&dim=all").json()["charts"]]
        assert len(all_ids) == 18

        subs = ["huijin", "gold", "broad"] + [
            f"broad-{s}" for s in ("hs300", "kc50", "cyb", "sz50", "a500", "a1000")]
        union: list[str] = []
        for dim in subs:
            ids = [c["id"] for c in client.get(
                f"/api/dashboard/etf?months=12&dim={dim}").json()["charts"]]
            assert ids, dim
            assert not set(ids) & set(union), f"{dim} 与已取维度重复"
            union.extend(ids)
        assert sorted(union) == sorted(all_ids)

    def test_groups_cover_every_chart(self, client, db_path, config):
        """各分组接口的图表 id 加总覆盖全部看板内容，不留遗漏。"""
        runtime._invalidate_dash_cache()
        storage.upsert_derived(db_path, _derived_rows(["GOLD_NEW_TON", "M2_YOY"], ["2026-10"]))
        storage.upsert_index(db_path, _index_rows(), "test")
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["黄金", "宽基"]}
        storage.save_etf_config(db_path, etf_cfg)

        for group in ("macro", "macro_us", "fund", "trade", "futures", "bond", "valuation", "financing"):
            data = client.get(self.GROUP_PATHS[group]).json()
            assert data["charts"], group
            assert all(c.get("id") for c in data["charts"]), group

        etf_group = client.get("/api/dashboard/etf?months=12&dim=all").json()
        assert len(etf_group["charts"]) == 18
        assert etf_group["index_options"]

    def test_meta_group_carries_shared_options(self, client, db_path):
        storage.upsert_index(db_path, _index_rows(), "test")
        meta = client.get("/api/dashboard/meta").json()
        assert {"code": "000001", "name": "上证指数"} in meta["index_options"]
        assert [p["value"] for p in meta["etf_periods"]] == ["day", "week", "month"]
        assert meta["bond_default_terms"]

    def test_etf_dim_filters_before_build(self, client, db_path, config):
        """dim 在构建前过滤：各维度只返回本维度图表，all 保留全部。"""
        runtime._invalidate_dash_cache()
        storage.upsert_index(db_path, _index_rows(), "test")
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"], "159915": ["黄金", "宽基"]}
        storage.save_etf_config(db_path, etf_cfg)

        all_ids = [c["id"] for c in client.get(
            "/api/dashboard/etf?months=12&dim=all").json()["charts"]]
        hj = [c["id"] for c in client.get(
            "/api/dashboard/etf?months=12&dim=huijin").json()["charts"]]
        gold = [c["id"] for c in client.get(
            "/api/dashboard/etf?months=12&dim=gold").json()["charts"]]
        broad = [c["id"] for c in client.get(
            "/api/dashboard/etf?months=12&dim=broad").json()["charts"]]

        assert hj and all(i.startswith("etf_huijin") for i in hj)
        assert gold and all("gold" in i for i in gold)
        assert broad and not any("huijin" in i or "gold" in i for i in broad)
        assert set(hj + gold + broad).issubset(set(all_ids))
        assert len(hj) < len(all_ids) and len(gold) < len(all_ids)

    def test_etf_group_period_and_overlay(self, client, db_path, config):
        """ETF 分组接口按前端约定透传 period / overlay_index / dim。"""
        runtime._invalidate_dash_cache()
        storage.upsert_index(db_path, _index_rows(), "test")
        etf_cfg = dict(config["etf"])
        etf_cfg["tags"] = {"510050": ["汇金"]}
        storage.save_etf_config(db_path, etf_cfg)

        data = client.get(
            "/api/dashboard/etf?months=12&period=week&overlay_index=000001&dim=huijin").json()
        assert data["params"]["period"] == "week"
        assert data["params"]["dim"] == "huijin"
        assert data["charts"][0]["period"] == "week"

    def test_illegal_dim_rejected(self, client):
        """非法 dim 返回 400，不让坏参数穿透到构建层。"""
        assert client.get("/api/dashboard/etf?dim=unknown").status_code == 400

    def test_group_snapshot_repeatable_and_tagged(self, client):
        """同一参数重复请求内容稳定，且带 group / params / cached 标识。

        （旧版这里断言的是 `DASH_GROUP_REV` 源码指纹；快照改为进程内整本替换后
        结构版本已下线，改为直接断言「可重复 + 契约字段齐全」。）
        """
        runtime._invalidate_dash_cache()
        first = client.get("/api/dashboard/fund").json()
        second = client.get("/api/dashboard/fund").json()
        assert first["charts"] == second["charts"]
        assert second["group"] == "fund" and second["params"]["months"] == 36
        assert isinstance(second["cached"], bool)


class TestOverviewMarginWindows:
    """总览「每日市场成交与两融净增」：相邻有值披露日 diff + 窗口汇总 + 逐日明细。"""

    @staticmethod
    def _build(build, **kwargs):
        from market_data.processors.dashboard import build_overview_margin_windows
        return build_overview_margin_windows(build, **kwargs)

    def test_adjacent_disclosure_diff_skips_nan_rows(self):
        """两融 T+1、节假日 NaN：增量必须按相邻有值披露日相减，首个披露日为 0。"""
        df = pd.DataFrame({
            "trade_date": ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"],
            "margin_balance": [1000.0, None, 1015.5, 1010.0, 1020.0],
        })
        out = self._build(df)
        by_key = {w["key"]: w for w in out["windows"]}
        assert out["latest"] == "2026-12-05"
        # day = 最新日 1020 - 上一有值日 1010
        assert by_key["day"]["net"] == pytest.approx(10.0)
        assert by_key["day"]["from"] == "2026-12-05"
        # week 含 12-01~12-05：0 + 15.5 + (-5.5) + 10 = 20，等价于 1020-1000
        assert by_key["week"]["net"] == pytest.approx(20.0)
        assert by_key["week"]["days"] == 4

    def test_daily_week_window_includes_pending_disclosure(self):
        """逐日窗口以最新交易日为终点：末尾两融未披露日保留在 daily，但不计入周净增。"""
        df = pd.DataFrame({
            "trade_date": ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"],
            "total_amount": [10000.0, 11000.0, 12000.0, 13000.0, 14000.0],
            "margin_balance": [1000.0, None, 1015.5, 1010.0, None],
        })
        out = self._build(df, include_daily=True)
        summary = out["summary"]
        assert summary["from"] == "2026-12-01"
        assert summary["to"] == "2026-12-05"
        assert summary["days"] == 5
        # 有值披露日：12-01(0)、12-03(+15.5)、12-04(-5.5)；12-05 待披露
        assert summary["margin_days"] == 3
        assert summary["margin_net"] == pytest.approx(10.0)
        assert summary["latest_margin_date"] == "2026-12-04"
        assert summary["amount_avg"] == pytest.approx(12000.0)
        assert summary["amount_ma20"] == pytest.approx(12000.0)
        daily = out["daily"]
        assert [r["date"] for r in daily] == [
            "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04", "2026-12-05"]
        assert daily[-1]["margin_chg"] is None
        assert daily[0]["amount"] == pytest.approx(10000.0)
        # 窗口外日期不进入 daily
        df2 = df.copy()
        df2.loc[len(df2)] = {
            "trade_date": "2026-12-12", "total_amount": 15000.0, "margin_balance": 1030.0}
        out2 = self._build(df2, include_daily=True)
        assert out2["summary"]["from"] == "2026-12-12"
        assert len(out2["daily"]) == 1

    def test_empty_and_missing_column(self):
        """空表 / 缺 margin_balance 列时返回空结构，不抛异常。"""
        assert self._build(pd.DataFrame())["windows"] == []
        assert self._build(pd.DataFrame({"trade_date": ["2026-12-04"]}))["windows"] == []
        daily_empty = self._build(pd.DataFrame({"trade_date": ["2026-12-04"]}),
                                  include_daily=True)
        assert daily_empty["windows"] == []
        assert len(daily_empty["daily"]) == 1
        assert daily_empty["daily"][0]["margin_chg"] is None
        assert daily_empty["summary"]["days"] == 1
        assert daily_empty["summary"]["margin_days"] == 0
        assert daily_empty["summary"]["margin_net"] == 0.0

    def test_flow_endpoint_carries_margin(self, client, db_path):
        """总览卡片接口一次带出申赎 dims（含逐日）与两融成交 margin（含逐日/摘要）。"""
        storage.upsert_trade(db_path, pd.DataFrame([
            {"trade_date": "2026-12-03", "margin_balance": 1000.0},
            {"trade_date": "2026-12-04", "margin_balance": 1012.5},
        ]), "margin_card_test")
        data = client.get("/api/overview/flow-windows").json()
        assert "dims" in data and "margin" in data
        by_key = {w["key"]: w for w in data["margin"]["windows"]}
        assert set(by_key) == {"day", "week"}
        assert by_key["day"]["net"] == pytest.approx(12.5)
        assert data["margin"]["summary"]["margin_net"] == pytest.approx(12.5)
        assert [r["date"] for r in data["margin"]["daily"]] == ["2026-12-03", "2026-12-04"]
        for dim in ("huijin", "gold", "broad"):
            assert "daily" in data["dims"][dim]


class TestOverviewFlowDaily:
    """总览「近一周每日申赎净流入」：逐日明细只保留最新交易日回推 6 个自然日。"""

    def test_daily_only_covers_week_window(self):
        from market_data.processors.dashboard import build_overview_flow_windows
        rows = []
        for day, net in [
            ("2026-12-01", 10.0), ("2026-12-03", 20.0), ("2026-12-04", 30.0),
            ("2026-12-08", 40.0), ("2026-12-10", 50.0), ("2026-12-14", 60.0),
        ]:
            rows.append({
                "基金代码": "510050", "交易日期": day,
                "份额变化(亿份)": 1.0, "净流入(亿元)": net,
            })
        df = pd.DataFrame(rows)
        out = build_overview_flow_windows(df, {"510050": ["汇金"]}, include_daily=True)
        huijin = out["huijin"]
        week = next(w for w in huijin["windows"] if w["key"] == "week")
        assert week["from"] == "2026-12-08"
        assert week["to"] == "2026-12-14"
        assert week["net"] == pytest.approx(150.0)
        assert [r["date"] for r in huijin["daily"]] == ["2026-12-08", "2026-12-10", "2026-12-14"]
        assert [r["net"] for r in huijin["daily"]] == [40.0, 50.0, 60.0]
        # 未要求逐日时保持旧结构，不返回 daily
        plain = build_overview_flow_windows(df, {"510050": ["汇金"]})
        assert "daily" not in plain["huijin"]
        assert plain["gold"]["windows"] == []


class TestDashSnapshotServing:
    """快照册对外行为：命中即零计算、bundle 结构合法、未知分组不拖垮整包。"""

    @pytest.mark.parametrize("dim", ["huijin", "gold", "broad"])
    def test_etf_request_hits_snapshot_without_requery(self, client, dim):
        params = {"months": 12, "period": "day", "overlay_index": "000001", "dim": dim}
        client.get("/api/dashboard/etf", params=params)
        res = client.get("/api/dashboard/etf", params=params)
        assert res.headers.get("x-dash-cache") == "snapshot"

    def test_bundle_returns_valid_json(self, client):
        """bundle 用字节拼接组装，少一个括号就是无效 JSON（真实踩过）。"""
        res = client.get("/api/dashboard/bundle", params={
            "months": 12, "parts": "macro,etf:broad:day:000001",
        })
        assert res.status_code == 200
        data = json.loads(res.content)
        assert set(data["parts"]) == {"macro", "etf:broad:day:000001"}
        assert isinstance(data["parts"]["macro"], dict)

    def test_bundle_unknown_group_isolated(self, client):
        res = client.get("/api/dashboard/bundle", params={"parts": "macro,not-a-group"})
        data = json.loads(res.content)
        assert "error" in data["parts"]["not-a-group"]
        assert "charts" in data["parts"]["macro"]


class TestOverviewMarketWatch:
    """总览新增两张卡：近一周股指期货净持仓走势（线=净持仓、柱=基差）与主要指数估值。"""

    def _futures_df(self):
        rows = []
        dates = ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"]
        for idx, code in enumerate(("IF", "IH", "IC", "IM")):
            for j, day in enumerate(dates):
                # 固定主力合约 2703：净持仓逐日走弱，基差为点
                rows.append({
                    "trade_date": day, "variety": code, "contract": f"{code}2703",
                    "long_oi": 20000 + idx * 1000 + j * 100,
                    "short_oi": 22000 + idx * 1000 + j * 100 + (idx + 1) * 500,
                    "net_position": -(2000 + idx * 500 + j * 100),
                    "basis": 50.0 + idx * 10 + j,
                })
            # 最新日旧合约持仓量更小：主力合约判定应取持仓量（多+空）最大的 2703
            rows.append({
                "trade_date": "2026-12-21", "variety": code, "contract": f"{code}2612",
                "long_oi": 100, "short_oi": 100, "net_position": 0, "basis": 0.0,
            })
        return pd.DataFrame(rows)

    def test_futures_fixed_at_latest_main_contract(self):
        out = build_overview_market_watch(self._futures_df(), None, None)["futures"]
        assert out["dates"] == ["2026-12-15", "2026-12-16", "2026-12-17",
                                "2026-12-18", "2026-12-21"]
        assert [v["code"] for v in out["varieties"]] == ["IF", "IH", "IC", "IM"]
        assert all(v["contract"] == f"{v['code']}2703" for v in out["varieties"])
        # 净持仓 / 基差单位换算：万手与点
        assert out["varieties"][0]["net"] == [-0.2, -0.21, -0.22, -0.23, -0.24]
        assert out["varieties"][0]["basis"] == [50.0, 51.0, 52.0, 53.0, 54.0]
        assert out["varieties"][3]["net"][-1] == -0.39
        # 周合计净持仓 = 末日四品种合计；周变动 = 末日合计 − 首日合计
        latest = sum(v["net"][-1] for v in out["varieties"])
        first = sum(v["net"][0] for v in out["varieties"])
        assert out["summary"]["total_net"] == pytest.approx(round(latest, 2))
        assert out["summary"]["week_change"] == pytest.approx(round(latest - first, 2))
        # 净空最大品种与最新基差均值
        assert out["summary"]["max_short"]["code"] == "IM"
        assert out["summary"]["max_short"]["value"] == pytest.approx(-0.39)
        assert out["summary"]["basis_avg"] == pytest.approx(
            round((54.0 + 64.0 + 74.0 + 84.0) / 4, 2))
        assert out["summary"]["from"] == "2026-12-15"
        assert out["summary"]["to"] == "2026-12-21"
        assert out["summary"]["days"] == 5

    def test_empty_futures_returns_blank_structure(self):
        out = build_overview_market_watch(pd.DataFrame(), None, None)["futures"]
        assert out["dates"] == [] and out["varieties"] == []
        assert out["summary"]["days"] == 0
        assert out["summary"]["max_short"] == {"code": "", "name": "", "value": None}

    def test_valuation_rows_order_and_metric_units(self):
        dates = ["2026-12-18", "2026-12-21"]
        raw_rows, pct_rows, roe_rows = [], [], []
        for idx, (key, _name, _code, rp_code, pe_code, pb_code, roe_code, _imp) in \
                enumerate(OVERVIEW_VALUATION_DEFS):
            for offset, series in enumerate(c for c in (rp_code, pe_code, pb_code) if c):
                base = 10.0 + idx + offset
                for j, day in enumerate(dates):
                    raw_rows.append({
                        "trade_date": day, "series_code": series,
                        "risk_premium": base + j, "close": 1000.0 + idx * 100 + j,
                    })
                    pct_rows.append({
                        "trade_date": day, "series_code": series, "value": base + j,
                        "pct_5y": 20.0 + idx, "pct_10y": 30.0 + idx,
                        "pct_3y": 40.0 + idx, "pct_1y": 50.0 + idx,
                    })
            if roe_code:
                for j, day in enumerate(dates):
                    roe_rows.append({
                        "trade_date": day, "index_code": roe_code,
                        "roe_ttm": 6.0 + idx + j,
                    })
        val = build_overview_market_watch(
            None, pd.DataFrame(raw_rows), pd.DataFrame(pct_rows),
            roe_df=pd.DataFrame(roe_rows))["valuation"]
        assert val["as_of"] == "2026-12-21"
        assert [it["name"] for it in val["items"]] == [
            "上证指数", "沪深300", "科创50", "创业板指", "科创综指", "中证500",
            "中证1000", "中证2000", "中证红利", "纳斯达克100", "标普500", "全A"]
        assert [it["key"] for it in val["items"] if it["important"]] == [
            "kc50", "cyb", "ndx", "spx"]
        assert len(val["items"]) == 12
        # 中证红利：风险溢价（首指标）+ PE + PB + ROE
        div = next(it for it in val["items"] if it["key"] == "csi_dividend")
        assert div["series_code"] == "csi_dividend_fed"
        assert div["metric"] == "risk_premium"
        assert div["metric_label"] == "风险溢价率" and div["unit"] == "%"
        assert div["date"] == "2026-12-21"
        assert div["point"] == pytest.approx(1801.0)
        assert div["change_pct"] == pytest.approx(0.06)
        assert div["pct_5y"] == pytest.approx(28.0)
        assert div["pct_10y"] == pytest.approx(38.0)
        assert {m["metric"] for m in div["metrics"]} == {
            "risk_premium", "pe", "pb", "roe"}
        # 科创50：PE/PB/ROE（无风险溢价）
        kc50 = next(it for it in val["items"] if it["key"] == "kc50")
        assert [m["metric"] for m in kc50["metrics"]] == ["pe", "pb", "roe"]
        assert kc50["metrics"][0]["unit"] == "倍"
        assert kc50["metrics"][2]["unit"] == "%"
        # 全A：风险溢价 + PE + PB，不采 ROE
        all_a = next(it for it in val["items"] if it["key"] == "all_a")
        assert [m["metric"] for m in all_a["metrics"]] == ["risk_premium", "pe", "pb"]
        # 缺失序列保留行与指标，值为 None
        empty = build_overview_market_watch(None, None, None)["valuation"]
        assert len(empty["items"]) == 12 and empty["as_of"] == ""
        assert all(m["value"] is None and m.get("pct_5y") is None
                   for it in empty["items"] for m in it["metrics"])
        assert all(it["value"] is None and it["pct_5y"] is None for it in empty["items"])
        assert all(it["change_pct"] is None for it in empty["items"])

    def _bonds_df(self):
        dates = ["2026-12-15", "2026-12-16", "2026-12-17", "2026-12-18", "2026-12-21"]
        cn = [1.5010, 1.5018, 1.4908, 1.5054, 1.5150]
        us = [4.8400, 4.9000, 4.9900, 4.9800, 5.0200]
        return pd.DataFrame([
            {"trade_date": d, "cn_10y": c, "us_10y": u,
             "source": "测试", "collected_at": "2026-12-21 18:00:00"}
            for d, c, u in zip(dates, cn, us)
        ])

    def test_market_watch_endpoint_and_cache(self, client, db_path):
        # 空库：返回完整结构，前端可展示占位
        empty = client.get("/api/overview/market-watch").json()
        assert empty["futures"]["dates"] == []
        assert [it["name"] for it in empty["valuation"]["items"]][2] == "科创50"

        storage.upsert_trade_index_futures_contracts(
            db_path, self._futures_df(), "mw_test")
        storage.upsert_trade_risk_premium(db_path, pd.DataFrame([
            {"trade_date": "2026-12-21", "series_code": "csi_dividend_fed",
             "risk_premium": 9.6916, "close": 5528.6037, "series_name": "中证红利风险溢价率(FED差值)"},
            {"trade_date": "2026-12-21", "series_code": "wind_a_fed",
             "risk_premium": 3.5457, "close": 5502.2, "series_name": "万得全A风险溢价率(FED差值)"},
        ]), "mw_test")
        storage.upsert_trade_risk_premium_percentile(db_path, pd.DataFrame([
            {"trade_date": "2026-12-21", "series_code": "csi_dividend_fed", "value": 9.6916,
             "pct_5y": 6.07, "pct_10y": 33.5, "pct_3y": 10.14, "pct_1y": 28.42},
            {"trade_date": "2026-12-21", "series_code": "wind_a_fed", "value": 3.5457,
             "pct_5y": 76.84, "pct_10y": 84.21, "pct_3y": 62.21, "pct_1y": 94.3},
        ]), "mw_test")

        data = client.get("/api/overview/market-watch").json()
        assert data["futures"]["summary"]["days"] == 5
        assert data["futures"]["varieties"][0]["contract"] == "IF2703"
        div = next(it for it in data["valuation"]["items"] if it["key"] == "csi_dividend")
        assert div["value"] == pytest.approx(9.69)
        assert div["point"] == pytest.approx(5528.6)
        assert div["pct_5y"] == pytest.approx(6.07)
        # 近一周 10 年期中美国债收益率：左轴中债 / 右轴美债，不返回中美利差
        storage.upsert_trade_bond_yield(db_path, self._bonds_df(), "mw_test")
        bond_data = client.get("/api/overview/market-watch").json()
        bonds = bond_data["bonds"]
        assert bonds["days"] == 5
        assert bonds["from"] == "2026-12-15" and bonds["to"] == "2026-12-21"
        cn = next(s for s in bonds["series"] if s["key"] == "cn")
        us = next(s for s in bonds["series"] if s["key"] == "us")
        assert cn["name"] == "中国 10 年期国债收益率"
        assert us["name"] == "美国 10 年期国债收益率"
        assert cn["latest"] == pytest.approx(1.515)
        assert us["latest"] == pytest.approx(5.02)
        import json as _json
        bond_text = _json.dumps(bond_data, ensure_ascii=False)
        assert "利差" not in bond_text and "spread" not in bond_text

        # 再次请求命中进程内缓存，返回相同内容
        again = client.get("/api/overview/market-watch").json()
        assert again["futures"]["summary"] == data["futures"]["summary"]
        assert again["valuation"] == data["valuation"]
        assert again["bonds"] == bonds

    def test_bonds_dual_series_no_spread(self):
        out = build_overview_market_watch(None, None, None, self._bonds_df())["bonds"]
        assert set(out) == {"from", "to", "days", "dates", "series"}
        assert out["dates"] == ["2026-12-15", "2026-12-16", "2026-12-17",
                                "2026-12-18", "2026-12-21"]
        assert [s["key"] for s in out["series"]] == ["cn", "us"]
        assert [s["series_code"] for s in out["series"]] == ["cn_10y", "us_10y"]
        cn, us = out["series"]
        assert cn["values"] == [1.501, 1.5018, 1.4908, 1.5054, 1.515]
        assert us["values"] == [4.84, 4.9, 4.99, 4.98, 5.02]
        assert cn["first"] == pytest.approx(1.501) and cn["latest"] == pytest.approx(1.515)
        assert cn["change_bp"] == pytest.approx(1.4)
        assert cn["high"] == pytest.approx(1.515) and cn["low"] == pytest.approx(1.4908)
        assert us["first"] == pytest.approx(4.84) and us["latest"] == pytest.approx(5.02)
        assert us["change_bp"] == pytest.approx(18.0)
        assert us["high"] == pytest.approx(5.02) and us["low"] == pytest.approx(4.84)
        # 不返回 / 不计算中美利差
        for s in out["series"]:
            assert not {"spread", "spread_bp", "cn_us_spread"} & set(s)
        import json as _json
        text = _json.dumps(out, ensure_ascii=False)
        assert "利差" not in text and "spread" not in text

    def test_bonds_takes_last_five_trading_days(self):
        rows = [{"trade_date": f"2026-12-{d:02d}", "cn_10y": 9.0, "us_10y": 9.0}
                for d in (1, 2)]  # 更早的 2 日应被截掉
        rows += [{"trade_date": d, "cn_10y": 1.5, "us_10y": 5.0}
                 for d in ("2026-12-15", "2026-12-16", "2026-12-17",
                           "2026-12-18", "2026-12-21")]
        out = build_overview_market_watch(None, None, None, pd.DataFrame(rows))["bonds"]
        assert out["from"] == "2026-12-15" and out["to"] == "2026-12-21"
        assert out["days"] == 5
        assert out["series"][0]["low"] == pytest.approx(1.5)
        assert out["series"][1]["low"] == pytest.approx(5.0)

    def test_bonds_empty_returns_blank_structure(self):
        out = build_overview_market_watch(None, None, None, None)["bonds"]
        assert out["dates"] == [] and out["days"] == 0
        assert out["from"] == "" and out["to"] == ""
        assert [s["key"] for s in out["series"]] == ["cn", "us"]
        assert all(s["values"] == [] and s["latest"] is None and s["change_bp"] is None
                   for s in out["series"])


class TestSharedRangeAndAuxCharts:
    """v3.3：日交易 8 图共用时间区间、宏观巴菲特指标 70% 分界线、债券中美实际利率。"""

    def _seed(self, db_path):
        dates = pd.bdate_range("2026-06-01", periods=130).strftime("%Y-%m-%d")
        rows = [{
            "trade_date": d, "total_amount": 10000.0 + i * 10,
            "turnover_rate": 1.0 + (i % 7) * 0.1,
            "financing_buy_pct": 8.0 + (i % 5) * 0.2,
            "cn_2y": 1.2, "cn_10y": 1.7, "us_2y": 4.2, "us_10y": 4.8,
        } for i, d in enumerate(dates)]
        storage.upsert_trade(db_path, pd.DataFrame(rows), "test")
        storage.upsert_derived(db_path, pd.DataFrame([
            {"code": "BUFFETT_RATIO", "date": "2026-10", "value": 66.5},
            {"code": "BUFFETT_RATIO", "date": "2026-11", "value": 72.8},
            {"code": "REAL_RATE", "date": "2026-10", "value": 1.05},
            {"code": "REAL_RATE", "date": "2026-11", "value": 0.95},
            {"code": "REAL_RATE_US", "date": "2026-10", "value": 1.45},
            {"code": "REAL_RATE_US", "date": "2026-11", "value": 1.30},
        ]))

    def test_trade_eight_charts_share_days_window(self, client, db_path):
        runtime._invalidate_dash_cache()
        self._seed(db_path)
        for days in (60, 90, 120):
            res = client.get(f"/api/dashboard/trade?days={days}").json()
            charts = res["charts"]
            assert len(charts) == 6
            by_id = {ch["id"]: ch for ch in charts}
            pairs = [ch["series"][0]["data"] for ch in charts if ch["series"]]
            assert len(pairs) >= 4
            # 图1–图8 共用所选时间区间（无 pct_range 二次截断）：末日一致、起点不早于窗口起点
            assert len({p[-1][0] for p in pairs}) == 1
            m0 = by_id["trade_market"]["series"][0]["data"]
            t0 = by_id["trade_turnover"]["series"][0]["data"]
            assert len(m0) == days and len(t0) == days
            assert m0[0][0] == t0[0][0] and m0[-1][0] == t0[-1][0]
            assert len(by_id["trade_financing_pct"]["series"][0]["data"]) == days
        c60 = client.get("/api/dashboard/trade?days=60").json()["charts"][4]["series"][0]["data"]
        c120 = client.get("/api/dashboard/trade?days=120").json()["charts"][4]["series"][0]["data"]
        assert c60[0][0] > c120[0][0]

    def test_trade_pct_stats_and_quantile_lines_follow_selected_range(self, client, db_path):
        """图5/图6 的分位水平线与当前值百分位按所选区间全部样本计算，切换区间即重算。"""
        runtime._invalidate_dash_cache()
        # 带长期趋势的样本：不同长度区间的分位分布必然不同
        dates = pd.bdate_range("2026-01-05", periods=160).strftime("%Y-%m-%d")
        rows = [{
            "trade_date": d,
            "turnover_rate": 0.8 + i * 0.004,
            "financing_buy_pct": 6.5 + i * 0.02,
        } for i, d in enumerate(dates)]
        storage.upsert_trade(db_path, pd.DataFrame(rows), "test")
        r60 = {c["id"]: c for c in client.get("/api/dashboard/trade?days=60").json()["charts"]}
        r120 = {c["id"]: c for c in client.get("/api/dashboard/trade?days=120").json()["charts"]}
        for cid in ("trade_turnover", "trade_financing_pct"):
            a, b = r60[cid], r120[cid]
            assert len(a["y_axes"]) == 1 and len(a["series"]) == 1
            assert [ln["label"].split()[0] for ln in a["mark_lines"]] == ["90", "50", "10"]
            assert len(a["mark_areas"]) == 1
            assert a["stats"]["n"] == 60 and b["stats"]["n"] == 120
            assert a["stats"]["cur_pct"] is not None
            assert a["mark_lines"][0]["y"] != b["mark_lines"][0]["y"]
            assert a["stats"]["value"] == b["stats"]["value"]  # 当前值同为区间末日
        # 图6 断点（2023-08-28）之后：种子区间 2026 年全部在断点后，样本数与图5 一致
        assert r120["trade_financing_pct"]["stats"]["n"] == 120

    def test_macro_buffett_and_real_rate_api(self, client, db_path):
        runtime._invalidate_dash_cache()
        self._seed(db_path)
        macro = client.get("/api/dashboard/macro?months=12").json()
        by_id = {c["id"]: c for c in macro["charts"]}
        buffett, rr = by_id["buffett"], by_id["trade_real_rate"]
        assert buffett["title"] == "图11：巴菲特指标"
        assert buffett["adaptive_axis"] is True
        assert [ln["y"] for ln in buffett["mark_lines"]] == [80, 100]
        assert len(buffett["mark_areas"]) == 3
        assert [d[1] for d in buffett["series"][0]["data"]] == [66.5, 72.8]
        assert rr["id"] == "trade_real_rate" and rr["title"] == "图12：中美实际利率"
        assert rr["adaptive_axis"] is True and rr["mark_lines"][0]["y"] == 0
        assert [s["name"] for s in rr["series"]] == ["中国实际利率", "美国实际利率"]
        assert [d[1] for d in rr["series"][0]["data"]] == [1.05, 0.95]
        assert [d[1] for d in rr["series"][1]["data"]] == [1.45, 1.30]

        bond = client.get("/api/dashboard/bond?months=12").json()
        assert [c["id"] for c in bond["charts"]] == [
            "trade_bond_cn", "trade_bond_us", "trade_bond_spread", "trade_bond_us_spread"]
        assert [t["code"] for t in bond["terms"]].count("cn_2y") == 1
        assert [t["code"] for t in bond["terms"]].count("us_2y") == 1
        us_spread = bond["charts"][3]["series"][0]
        assert us_spread["name"] == "美债 10Y−2Y 利差"
        assert us_spread["data"][-1][1] == 0.6
        assert us_spread["parts"][-1][1:] == [4.8, 4.2]

    def test_buffett_and_real_rate_daily_series_api(self, client, db_path):
        """v3.5：图11/图12 按交易日逐日计算并更新；GDP/CPI 取最近一期。"""
        from market_data.api import tasks

        storage.upsert_trade_a_share_mc(db_path, pd.DataFrame([
            {"trade_date": "2026-12-21", "sse_total_mv": 6e5, "szse_total_mv": 3.5e13, "a_share_mc": 950000.0},
            {"trade_date": "2026-12-22", "sse_total_mv": 6.3e5, "szse_total_mv": 3.6e13, "a_share_mc": 990000.0},
        ]), "t")
        storage.upsert_trade_bond_yield(db_path, pd.DataFrame([
            {"trade_date": "2026-12-21", "cn_10y": 1.80, "us_10y": 4.20},
            {"trade_date": "2026-12-22", "cn_10y": 1.85, "us_10y": 4.25},
        ]), "t")
        storage.upsert_macro(db_path, pd.DataFrame([
            {"指标代码": "CPI", "指标名称": "CPI", "日期": "2026-11", "数值": 100.7,
             "单位": "%", "同比(%)": 0.7, "环比(%)": None, "数据源": "t", "采集时间": "t"},
            {"指标代码": "US_CPI", "指标名称": "美国CPI", "日期": "2026-11", "数值": 2.4,
             "单位": "%", "同比(%)": None, "环比(%)": None, "数据源": "t", "采集时间": "t"},
            {"指标代码": "CN_GDP", "指标名称": "GDP", "日期": "2025-09", "数值": 1010.0,
             "单位": "亿元", "同比(%)": None, "环比(%)": None, "数据源": "t", "采集时间": "t"},
            {"指标代码": "CN_GDP", "指标名称": "GDP", "日期": "2025-12", "数值": 1400.0,
             "单位": "亿元", "同比(%)": None, "环比(%)": None, "数据源": "t", "采集时间": "t"},
            {"指标代码": "CN_GDP", "指标名称": "GDP", "日期": "2026-03", "数值": 330.0,
             "单位": "亿元", "同比(%)": None, "环比(%)": None, "数据源": "t", "采集时间": "t"},
            {"指标代码": "CN_GDP", "指标名称": "GDP", "日期": "2026-06", "数值": 700.0,
             "单位": "亿元", "同比(%)": None, "环比(%)": None, "数据源": "t", "采集时间": "t"},
            {"指标代码": "CN_GDP", "指标名称": "GDP", "日期": "2026-09", "数值": 1080.0,
             "单位": "亿元", "同比(%)": None, "环比(%)": None, "数据源": "t", "采集时间": "t"},
        ]), "t")
        tasks._recompute_derived(runtime._cfg(), trigger="test_daily")
        runtime._invalidate_dash_cache()

        charts = {c["id"]: c for c in client.get("/api/dashboard/macro?start=2026-12-01&end=2026-12-31").json()["charts"]}
        b_data = charts["buffett"]["series"][0]["data"]
        assert [d[0] for d in b_data] == ["2026-12-21", "2026-12-22"]
        assert b_data[0][1] == pytest.approx(950000 / 1470 * 100, abs=1e-2)
        assert b_data[1][1] == pytest.approx(990000 / 1470 * 100, abs=1e-2)
        rr = {s["name"]: s["data"] for s in charts["trade_real_rate"]["series"]}
        # 12 月 CPI 未发布：取最近一期 2026-11（CPI 0.7 / US_CPI 2.4）
        assert rr["中国实际利率"] == [["2026-12-21", pytest.approx(1.1)], ["2026-12-22", pytest.approx(1.15)]]
        assert rr["美国实际利率"] == [["2026-12-21", pytest.approx(1.8)], ["2026-12-22", pytest.approx(1.85)]]
        # 处理页按月查询卡片去重后，每项指标仅 1 行且为当月最新交易日
        derived_view = client.get("/api/derived?month=2026-12").json()
        aux_rows = [r for r in derived_view["rows"] if r["code"] in ("BUFFETT_RATIO", "REAL_RATE", "REAL_RATE_US")]
        assert len(aux_rows) == 3 and all(r["date"] == "2026-12-22" for r in aux_rows)
