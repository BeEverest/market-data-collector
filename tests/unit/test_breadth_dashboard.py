"""日交易看板「市场宽度与出清度」5 图构建单元测试。"""
from __future__ import annotations

import pandas as pd

from market_data.processors.dashboard import build_breadth_charts

DATES = ["2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23", "2026-10-26"]


def _frames():
    hl = pd.DataFrame([
        {"trade_date": d, "new_high_cnt": 100 + i * 10, "new_high60_cnt": 50 + i * 5,
         "new_high120_cnt": 20 + i * 2, "new_low_cnt": 900 - i * 20,
         "new_low60_cnt": 300 - i * 10, "new_low120_cnt": 150 - i * 5}
        for i, d in enumerate(DATES)
    ])
    ma = pd.DataFrame([
        {"trade_date": d, "ma5_above_pct": 40.0 + i, "ma20_above_pct": 35.0 + i,
         "ma60_above_pct": 30.0 + i, "ma5_above_cnt": 2000 + i * 100,
         "ma20_above_cnt": 1800 + i * 80, "ma60_above_cnt": 1500 + i * 60}
        for i, d in enumerate(DATES)
    ])
    dd = pd.DataFrame([
        {"trade_date": d, "dd50_ratio": 10.0 + i, "dd50_count": 30 + i,
         "valid_count": 298, "hs300_close": 3800.0 + i * 10}
        for i, d in enumerate(DATES)
    ])
    idx = pd.DataFrame([
        {"指数代码": "000001", "指数名称": "上证指数", "交易日期": d,
         "开盘价": 3300 + i, "最高价": 3340 + i, "最低价": 3290 + i,
         "收盘价": 3320.0 + i * 5, "成交量": 1, "涨跌幅(%)": 0.1,
         "数据源": "test", "采集时间": "test"}
        for i, d in enumerate(DATES)
    ] + [
        {"指数代码": "000300", "指数名称": "沪深300", "交易日期": d,
         "开盘价": 3800, "最高价": 3850, "最低价": 3790, "收盘价": 9999.0,
         "成交量": 1, "涨跌幅(%)": 0.1, "数据源": "test", "采集时间": "test"}
        for d in DATES
    ])
    return hl, ma, dd, idx


def test_five_charts_layout_and_metadata():
    hl, ma, dd, idx = _frames()
    charts = build_breadth_charts(hl, ma, dd, idx, months=0)
    assert [c["id"] for c in charts] == [
        "breadth_high", "breadth_low", "breadth_ma_pct", "breadth_ma_cnt", "breadth_hs300_dd50"]
    assert [c["title"] for c in charts] == [
        "图1：20/60/120日新高及恐贪指数", "图2：20/60/120日新低",
        "图3：5/20/60日均线以上比例", "图4：5/20/60日均线以上数量",
        "图5：沪深300回撤超50%占比"]
    for c in charts:
        assert c["layout"] == "breadth_split"
        assert c["wide"] is True and c["tall"] is True
        assert c["index_data"], c["id"]
        assert len(c["index_data"]) == len(DATES)
    # 图1/图2 启用区间分位（90/50 分位线由前端按所选区间计算）
    assert charts[0]["pct_lines"] is True and charts[1]["pct_lines"] is True
    assert not charts[2].get("pct_lines")
    # 图3 50% 分界 / 图4 柱状 / 图5 20% 阈值
    assert charts[2]["mark_lines"][0]["y"] == 50
    assert charts[2]["mark_lines"][0]["label"] == "50% 分界线"
    assert charts[3].get("bar") is True
    assert charts[4]["mark_lines"][0]["y"] == 20
    assert charts[4]["mark_lines"][0]["label"] == "20% 阈值线"
    assert charts[4]["index_name"] == "沪深300"


def test_series_colors_and_index_alignment():
    hl, ma, dd, idx = _frames()
    charts = build_breadth_charts(hl, ma, dd, idx, months=0)
    # 三条序列统一蓝 / 橙金 / 绿
    for i in (0, 1, 2, 3):
        vis = [s for s in charts[i]["series"] if not s.get("aux")]
        assert [s["color"] for s in vis] == ["#5b9bff", "#f5b85c", "#35c98b"]
        assert vis[0]["data"][0] == [DATES[0], vis[0]["data"][0][1]]
    high = charts[0]
    assert high["series"][0]["name"] == "20日新高"
    assert high["index_name"] == "上证指数"
    # 上证指数对齐：不取 000300 的 9999，取 000001 收盘
    assert high["index_data"][0] == [DATES[0], 3320.0]
    low = charts[1]
    assert low["series"][0]["name"] == "20日新低"
    assert low["unit"] == "家" and low["dp"] == 0
    pct = charts[2]
    assert pct["unit"] == "%" and pct["dp"] == 1
    cnt = charts[3]
    assert cnt["series"][0]["name"] == "5日均线上方家数"
    dd50 = charts[4]
    assert dd50["unit"] == "%" and dd50["dp"] == 2
    vis = [s for s in dd50["series"] if not s.get("aux")]
    assert len(vis) == 1 and vis[0]["color"] == "#ff5b52" and vis[0].get("area") is True
    aux = {s["key"]: s for s in dd50["series"] if s.get("aux")}
    assert set(aux) == {"dd50_count", "valid_count"}
    # 图5 叠加沪深300收盘（来自回撤表 hs300_close，不使用指数表 9999）
    assert dd50["index_data"][0] == [DATES[0], 3800.0]


def test_date_window_filters_series_and_index():
    hl, ma, dd, idx = _frames()
    charts = build_breadth_charts(hl, ma, dd, idx, months=0,
                                  start="2026-10-21", end="2026-10-23")
    for c in charts:
        vis = [s for s in c["series"] if not s.get("aux")]
        dates = [p[0] for p in vis[0]["data"]]
        assert dates == ["2026-10-21", "2026-10-22", "2026-10-23"], c["id"]
        assert [p[0] for p in c["index_data"]] == ["2026-10-21", "2026-10-22", "2026-10-23"]


def test_chart1_index_uses_index_daily_full_dates():
    """图1 上证指数直接取指数日线：覆盖新高序列尚无数据的交易日，不被对齐截断。"""
    hl, ma, dd, idx = _frames()
    extra = pd.DataFrame([
        {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-10-16",
         "开盘价": 3200, "最高价": 3250, "最低价": 3190, "收盘价": 3230.0,
         "成交量": 1, "涨跌幅(%)": 0.1, "数据源": "test", "采集时间": "test"},
        {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-10-19",
         "开盘价": 3200, "最高价": 3250, "最低价": 3190, "收盘价": 3240.0,
         "成交量": 1, "涨跌幅(%)": 0.1, "数据源": "test", "采集时间": "test"},
    ])
    idx2 = pd.concat([idx, extra], ignore_index=True)
    charts = build_breadth_charts(hl, ma, dd, idx2, months=0)
    assert [p[0] for p in charts[0]["index_data"]] == ["2026-10-16", "2026-10-19"] + DATES
    assert charts[0]["index_data"][0] == ["2026-10-16", 3230.0]
    # 图2–图4 仍按各自指标日期对齐
    assert [p[0] for p in charts[1]["index_data"]] == DATES


def test_chart1_index_daily_respects_precise_window():
    hl, ma, dd, idx = _frames()
    extra = pd.DataFrame([
        {"指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-10-19",
         "开盘价": 3200, "最高价": 3250, "最低价": 3190, "收盘价": 3240.0,
         "成交量": 1, "涨跌幅(%)": 0.1, "数据源": "test", "采集时间": "test"},
    ])
    idx2 = pd.concat([idx, extra], ignore_index=True)
    charts = build_breadth_charts(hl, ma, dd, idx2, months=0,
                                  start="2026-10-21", end="2026-10-23")
    assert [p[0] for p in charts[0]["index_data"]] == [
        "2026-10-21", "2026-10-22", "2026-10-23"]


def test_empty_frames_still_return_five_charts():
    empty = pd.DataFrame()
    charts = build_breadth_charts(empty, empty, empty, empty, months=12)
    assert len(charts) == 5
    assert all(c["series"] and all(s["data"] == [] for s in c["series"]) for c in charts)
    assert all(c["index_data"] == [] for c in charts)


def test_chart1_overlays_fear_greed_on_right_axis():
    """图1 上图叠加恐贪指数：右轴 0–100 从 0 开始，含五档情绪与 30/70/50 参考线。"""
    hl, ma, dd, idx = _frames()
    fg = pd.DataFrame([
        {"trade_date": d, "fear_greed": 10.0 + i * 15.0,
         "source": "韭圈儿·恐贪指数(fear-greed)", "collected_at": "test"}
        for i, d in enumerate(DATES)
    ])
    charts = build_breadth_charts(hl, ma, dd, idx, fg, months=0)
    high = charts[0]["fear_greed"]
    assert high["name"] == "恐贪指数"
    assert high["color"] == "#22d3ee"
    assert high["min"] == 0 and high["max"] == 100
    assert len(high["data"]) == len(DATES)
    assert high["data"][0] == [DATES[0], 10.0]
    assert [m["label"] for m in high["moods"]] == ["极度恐惧", "恐惧", "中立", "贪婪", "极度贪婪"]
    assert [m["hi"] for m in high["moods"]] == [10, 30, 70, 90, 100]
    # 仅图1 携带恐贪指数
    assert all("fear_greed" not in c for c in charts[1:])


def test_chart1_fear_greed_filters_by_window_and_handles_missing():
    hl, ma, dd, idx = _frames()
    fg = pd.DataFrame([
        {"trade_date": d, "fear_greed": 20.0 + i,
         "source": "test", "collected_at": "test"}
        for i, d in enumerate(DATES)
    ])
    charts = build_breadth_charts(hl, ma, dd, idx, fg, months=0,
                                  start="2026-10-21", end="2026-10-23")
    assert [p[0] for p in charts[0]["fear_greed"]["data"]] == [
        "2026-10-21", "2026-10-22", "2026-10-23"]
    # 无恐贪数据时仍返回 5 图，fear_greed.data 为空
    charts2 = build_breadth_charts(hl, ma, dd, idx, None, months=0)
    assert charts2[0]["fear_greed"]["data"] == []
    assert [m["label"] for m in charts2[0]["fear_greed"]["moods"]] == [
        "极度恐惧", "恐惧", "中立", "贪婪", "极度贪婪"]


def test_fear_greed_mood_thresholds():
    from market_data.processors.dashboard import fear_greed_mood

    assert fear_greed_mood(0)["label"] == "极度恐惧"
    assert fear_greed_mood(9.99)["label"] == "极度恐惧"
    assert fear_greed_mood(10)["label"] == "恐惧"
    assert fear_greed_mood(29.9)["label"] == "恐惧"
    assert fear_greed_mood(30)["label"] == "中立"
    assert fear_greed_mood(35.78)["label"] == "中立"
    assert fear_greed_mood(70)["label"] == "贪婪"
    assert fear_greed_mood(90)["label"] == "极度贪婪"
    assert fear_greed_mood(100)["label"] == "极度贪婪"
    assert fear_greed_mood(None) is None
