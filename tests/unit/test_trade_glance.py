"""日交易看板「市场速览」构建单元测试。"""
from __future__ import annotations

import pandas as pd

from market_data.processors.glance import (
    GLANCE_FOCUS_NAMES,
    GLANCE_INDEX_ROWS,
    build_trade_glance,
)

DATES = [f"2026-11-{d:02d}" for d in range(1, 31)]
N = len(DATES)
FUT_DATES = DATES[-3:]


def _trade_df() -> pd.DataFrame:
    amount = [10000 + i * 100 for i in range(N)]
    amount[-3:] = [9000, 8800, 8600]        # 最后 3 日缩量，连续低于 MA20
    margin = [18000 + i * 10 for i in range(N)]
    margin[-4:] = [18300, 18280, 18250, 18200]  # 最后 3 日回落
    return pd.DataFrame({
        "trade_date": DATES,
        "total_amount": amount,
        "concentration5": [42.0 + i * 0.1 for i in range(N)],
        "margin_balance": margin,
        "margin_ratio": [245.0] * N,
        "margin_financing_ratio": [80.0] * N,
        "financing_to_float_mv": [2.5] * N,
        "financing_buy_pct": [9.0] * N,
        "debt_investors": [450000] * N,
        "active_investors": [540000] * N,
        "up_count": [2000] * N,
        "down_count": [3000] * N,
        "turnover_rate": [1.3 + i * 0.01 for i in range(N)],
    })


def _frames():
    hl = pd.DataFrame([
        {"trade_date": d, "new_high_cnt": 100 + i, "new_high60_cnt": 50 + i,
         "new_high120_cnt": 20 + i, "new_low_cnt": 900 - i * 10,
         "new_low60_cnt": 300 - i * 5, "new_low120_cnt": 150 - i * 2}
        for i, d in enumerate(DATES)
    ])
    ma = pd.DataFrame([
        {"trade_date": d, "ma5_above_pct": 40.0 + i * 0.1, "ma20_above_pct": 35.0 + i * 0.1,
         "ma60_above_pct": 30.0 + i * 0.1, "ma5_above_cnt": 2000 + i,
         "ma20_above_cnt": 1800 + i, "ma60_above_cnt": 1500 + i,
         "active_stock_cnt": 5200, "constituent_stock_cnt": 5200}
        for i, d in enumerate(DATES)
    ])
    dd = pd.DataFrame([
        {"trade_date": d, "dd50_ratio": 10.0 + i * 0.5, "dd50_count": 30 + i,
         "valid_count": 298, "hs300_close": 3800.0 + i * 5}
        for i, d in enumerate(DATES)
    ])
    idx = pd.DataFrame([
        {"指数代码": "000001", "指数名称": "上证指数", "交易日期": d,
         "开盘价": 3300 + i, "最高价": 3340 + i, "最低价": 3290 + i,
         "收盘价": 3300.0 + i * 2, "成交量": 1, "涨跌幅(%)": 0.1,
         "数据源": "test", "采集时间": "test"}
        for i, d in enumerate(DATES)
    ])
    fg = pd.DataFrame([
        {"trade_date": d, "fear_greed": 25.0 + i} for i, d in enumerate(DATES)
    ])
    return hl, ma, dd, idx, fg


def _futures_df() -> pd.DataFrame:
    rows = []
    for k, (code, name, spot) in enumerate((
        ("IF", "沪深300股指期货", "000300"), ("IH", "上证50股指期货", "000016"),
        ("IC", "中证500股指期货", "000905"), ("IM", "中证1000股指期货", "000852"),
    )):
        for j, day in enumerate(FUT_DATES):
            long_oi = 30000 + k * 1000 + j * 100
            short_oi = long_oi + 1000          # 净仓位 -1000
            settle = 4000.0 + k * 300 + j * 10
            spot_close = settle + 20.0 + j     # 基差为正 → 贴水
            rows.append({
                "trade_date": day, "variety": code, "variety_name": name,
                "spot_code": spot, "contract": f"{code}2612",
                "long_oi": long_oi, "short_oi": short_oi,
                "net_position": long_oi - short_oi,
                "futures_settle": settle, "spot_close": spot_close,
                "basis": spot_close - settle,
                "source": "test", "collected_at": "test",
            })
    return pd.DataFrame(rows)


def _risk_df() -> pd.DataFrame:
    specs = {
        "pe_sh": 3000.0, "pe_hs300": 3800.0, "pe_kc50": 1000.0,
        "pe_cyb": 2000.0, "pe_zzhl": 5000.0, "pe_ndx": 20000.0,
    }
    rows = []
    for code, base in specs.items():
        for i, day in enumerate(DATES):
            rows.append({
                "trade_date": day, "series_code": code,
                "close": base + i * 10, "risk_premium": 1.0,
                "series_name": code,
            })
    return pd.DataFrame(rows)


def _build():
    hl, ma, dd, idx, fg = _frames()
    return build_trade_glance(
        trade_df=_trade_df(), high_low_df=hl, ma_stats_df=ma, hs300_dd_df=dd,
        index_df=idx, fear_greed_df=fg, futures_df=_futures_df(),
        futures_contracts_df=_futures_df(), risk_premium_df=_risk_df(),
    )


def test_empty_input_returns_full_structure():
    g = build_trade_glance()
    assert len(g["index_strip"]["rows"]) == len(GLANCE_INDEX_ROWS) == 8
    assert all(r["close"] is None and r["date"] == "" for r in g["index_strip"]["rows"])
    assert [c["title"] for c in g["cards"]] == ["量能", "杠杆资金", "市场宽度", "出清与情绪", "期指定价"]
    assert [s["no"] for s in g["sections"]] == ["①", "②", "③", "④"]
    assert [len(s["rows"]) for s in g["sections"]] == [5, 7, 14, 6]
    assert g["futures"]["rows"] == []
    assert "暂无股指期货持仓数据" in g["futures"]["read_html"]
    assert "inventory" not in g
    assert [n["no"] for n in g["notes"]] == ["组织", "口径", "颜色", "实现"]
    assert g["focus_names"] == list(GLANCE_FOCUS_NAMES)


def test_index_strip_rows_order_and_returns():
    g = _build()
    strip = g["index_strip"]
    rows = strip["rows"]
    assert [r["name"] for r in rows] == [s["name"] for s in GLANCE_INDEX_ROWS]
    assert [r["name"] for r in rows if r["highlight"]] == ["科创50", "中证红利"]
    assert strip["highlight_names"] == ["科创50", "中证红利"]
    assert [r["name"] for r in rows if r["sep"]] == ["纳斯达克100"]
    sh = rows[0]
    assert sh["date"] == "2026-11-30"
    assert sh["close"] == 3290.0
    # 最新涨幅：3290 / 3280 − 1 = +0.30%
    assert sh["r1"] == 0.3
    assert "5 个交易日前" in sh["t5"] and "20 个交易日前" in sh["t20"]
    # 美元指数 / COMEX黄金不在测试指数表内 → 占位不报错
    usd = next(r for r in rows if r["name"] == "美元指数")
    assert usd["close"] is None and usd["r1"] is None
    # 副标题给出两类数据实际日期
    assert "2026-11-30 收盘" in strip["sub_html"]


def test_cards_derive_tags_and_values():
    g = _build()
    cards = {c["title"]: c for c in g["cards"]}
    assert cards["量能"]["tag"] == "缩量"
    assert cards["量能"]["main"] == "0.86" and cards["量能"]["unit"] == "万亿元"
    assert cards["量能"]["label_hl"] is True
    assert any("连续 <b>3</b> 日低于 20 日均线" in ln for ln in cards["量能"]["lines_html"])

    assert cards["杠杆资金"]["tag"] == "连续3日回落"
    assert cards["杠杆资金"]["main"] == "18,200.00"
    assert any("担保比例" in ln and "245.00%" in ln for ln in cards["杠杆资金"]["lines_html"])

    assert cards["市场宽度"]["tag"] == "均线下方"
    assert cards["市场宽度"]["main"] == "0.67"
    assert cards["市场宽度"]["label"] == "上涨 2,000 / 下跌 3,000"

    assert cards["出清与情绪"]["tag"] == "出清高位 · 情绪回升"
    assert cards["出清与情绪"]["main"] == "24.50%"
    assert any("恐贪指数" in ln and "54.00" in ln for ln in cards["出清与情绪"]["lines_html"])

    assert cards["期指定价"]["tag"] == "全面净空 · 贴水"
    assert cards["期指定价"]["main"] == "-4,000"
    assert any("基差率" in ln for ln in cards["期指定价"]["lines_html"])


def test_sections_rows_percentiles_and_highlight():
    g = _build()
    secs = g["sections"]
    # 高亮行：量能 2 + 杠杆 2 + 宽度 3 + 出清 1 = 8
    hl_labels = [r["label"] for s in secs for r in s["rows"] if r["hl"]]
    assert hl_labels == [
        "全A成交额", "成交集中度前5%", "两融余额", "平均维持担保比例",
        "20日新高", "20日新低", "20日均线上方占比", "沪深300回撤超50%占比"]

    amt = secs[0]["rows"][0]
    assert amt["value"] == 0.86 and amt["dp"] == 2
    assert amt["d1"] == -0.02
    # 全A成交额最新值 0.86 为区间最低（中位秩 (0 + 0.5×1)/30 → 1.7%），样本仅 30 天 → short 标记
    assert amt["pct3"]["pct"] == 1.7 and amt["pct3"]["n"] == N
    assert amt["pct3"]["start"] == "2023-11-30"
    assert amt["pct3"]["short"] is True
    assert amt["pct5"]["label"] == "近5年" and amt["pct5"]["short"] is True
    assert "低于20日均线" in amt["note_html"]

    # 政策常量 / 样本数不展示分位
    mg_ratio = secs[1]["rows"][6]
    assert mg_ratio["value"] == 80.0 and mg_ratio["pct3"] is None and mg_ratio["pct5"] is None
    assert "80%" in mg_ratio["note_html"]
    valid = secs[3]["rows"][2]
    assert valid["label"] == "有效样本数" and valid["pct3"] is None
    assert "不展示分位" in valid["note_html"]

    nh20 = next(r for r in secs[2]["rows"] if r["label"] == "20日新高")
    assert nh20["value"] == 129 and nh20["hl"] is True
    assert nh20["d1"] == 1
    assert "20日新低为新高 4.7 倍" in nh20["note_html"]
    p20 = next(r for r in secs[2]["rows"] if r["label"] == "20日均线上方占比")
    assert p20["pp"] is True and "低于 50% 分界线" in p20["note_html"]

    dd50 = secs[3]["rows"][0]
    assert dd50["value"] == 24.5 and dd50["pp"] is True
    assert "高于 20% 阈值线" in dd50["note_html"]
    fg = next(r for r in secs[3]["rows"] if r["label"] == "恐贪指数")
    assert fg["value"] == 54.0 and "中立" in fg["note_html"]

    # 读数文字包含关键结论
    assert "读数：缩量" in secs[0]["read_html"]
    assert "杠杆资金连续回落" in secs[1]["read_html"]
    assert "宽度偏弱" in secs[2]["read_html"]
    assert "出清高位、情绪边际回升" in secs[3]["read_html"]
    assert "四品种全面净空、全部贴水" in g["futures"]["read_html"]
    # 表格列宽 9 列（指标/最新值/3 个变化/2 个分位/走势/要点）
    assert len(secs[0]["columns"]) == 9 and len(g["futures"]["columns"]) == 10
    # 5 个观察角度主/副标题与主题色（区块横幅与顶部色卡共用）
    titled = secs + [g["futures"]]
    assert [(s["no"], s["main_title"], s["subtitle"]) for s in titled] == [
        ("①", "量能", "成交额、换手率与参与度"),
        ("②", "杠杆资金", "余额、融资买入与担保"),
        ("③", "市场宽度", "涨跌、新高新低与均线位置"),
        ("④", "出清与情绪", "回撤出清程度、恐贪指数与指数位置"),
        ("⑤", "期指定价", "净仓位、基差与多空比"),
    ]
    assert [s["accent"] for s in titled] == [
        "#5b9bff", "#f5b85c", "#35c98b", "#ff5b52", "#c084fc"]


def test_futures_matrix():
    g = _build()
    fut = g["futures"]
    assert [r["code"] for r in fut["rows"]] == ["IF", "IH", "IC", "IM"]
    assert all(r["contract"].endswith("2612") for r in fut["rows"])
    first = fut["rows"][0]
    assert first["net"] == -1000 and first["net_d1"] == 0
    assert first["ratio"] == round(30000 / 31000, 2)
    assert first["basis_rate"] == 0.54
    assert first["net_pct"] is not None
    assert "inventory" not in g


def test_notes_reference_actual_data_dates():
    g = _build()
    notes = {n["no"]: n["html"] for n in g["notes"]}
    assert "trade_risk_premium_raw.close" in notes["口径"]
    assert "2026-11-30" in notes["口径"]
    assert "科创50、中证红利" in notes["颜色"]
    assert "/api/dashboard/glance" in notes["实现"]
    assert g["updated"]["index"] == "2026-11-30"
    assert g["updated"]["trade"] == "2026-11-30"
