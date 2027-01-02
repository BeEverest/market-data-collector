"""前端 Web 页面自动化测试（Playwright + 真实浏览器）。

覆盖：页面初始化/全视图渲染、图1多序列 X 轴并集（2026-10 回归）、
看板日期区间联动、数据预览筛选、运维监控筛选。

用例使用临时 SQLite 与临时配置，不污染真实 database/、data/，不触发任何采集/清理写操作。
需要 Playwright 与 Chromium；缺少任一依赖时自动跳过。
"""
from __future__ import annotations

import json
import re
import shutil
import threading
import time
from datetime import date as _date, timedelta
from pathlib import Path

import pandas as pd
import pytest
import uvicorn

import market_data.storage as storage
from market_data import app as asgi_app
from market_data.api import (
    overview as api_overview,
    runtime as api_runtime,
    security as api_security,
    state as api_state,
)
from market_data.collectors.trade import catalog as trade_catalog

pytest.importorskip("playwright.sync_api")
from playwright.sync_api import sync_playwright  # noqa: E402

pytestmark = pytest.mark.webui

LATEST_MONTH = "2026-10"
TRADE_YOY_LAST = 25.2571


def _seed_data(root: Path) -> tuple[Path, dict]:
    output = root / "output"
    output.mkdir(parents=True, exist_ok=True)
    db_path = output / "market_data.db"
    cfg = {
        "storage": {"backend": "sqlite", "db_path": str(db_path), "auto_export_on_collect": False},
        "output": {"dir": str(output / "exports"), "formats": ["csv", "excel"],
                   "filename_prefix": "market_data", "keep_snapshots": 3},
        "etf": {
            "codes": ["510050", "159915", "510300"],
            "listing_dates": {"510050": "2004-12-30", "159915": "2011-09-20", "510300": "2012-05-28"},
            "start_date": "", "end_date": "", "default_trade_days": 20,
        },
        "index": {"codes": ["000001"], "start_date": "", "end_date": "", "lookback_days": 365},
        "macro": {"start_date": "2025-01"},
        "monitor": {"history_file": str(output / "monitor" / "interface_runs.jsonl")},
        "scheduler": {"enabled": False, "time": "08:30", "run_type": "full", "macro_lookback_months": 2},
        "web": {"host": "127.0.0.1", "port": 8000},
    }
    cfg_path = root / "config.json"
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")

    storage.init_schema(db_path)
    months = ["2025-12"] + [f"2026-{m:02d}" for m in range(1, 11)]
    macro_rows = []
    for i, month in enumerate(months):
        for code, name, unit, value in [
            ("M2", "广义货币(M2)", "亿元", 3000000 + i * 10000),
            ("CPI", "居民消费价格指数CPI", "上年同月=100", 100.2),
            ("EXPORT", "出口额", "亿美元", 3000 + i * 100),
            ("RMB_DEPOSIT", "人民币存款余额", "亿元", 100000 + (100 if i % 2 else 0)),
            ("HH_DEPOSIT", "居民储蓄存款余额", "亿元", 1_500_000 + i * 1_000),
            ("RMB_LOAN", "人民币贷款余额", "亿元", 2_000_000 + i * 10_000),
        ]:
            macro_rows.append({
                "指标代码": code, "指标名称": name, "日期": month, "数值": value,
                "单位": unit, "同比(%)": 5.0 + i * 0.1, "环比(%)": 0.2,
                "数据源": "测试源", "采集时间": "2026-11-26 10:00:00",
            })
    # 固定资产投资额累计增长（国家统计局）：由正转负的样例，用于图3 自适应轴与 0 警戒线
    for i, month in enumerate(months):
        macro_rows.append({
            "指标代码": "FAI_CUM_YOY", "指标名称": "固定资产投资额累计增长", "日期": month,
            "数值": round(1.0 - i * 0.5, 2), "单位": "%", "同比(%)": None, "环比(%)": None,
            "数据源": "国家统计局（akshare 封装）", "采集时间": "2026-11-26 10:00:00",
        })
    # 景气与库存（图13–图17）：产成品存货 / 规上工业增加值 / 综合与制造业PMI分项 / 产能利用率
    for i, month in enumerate(months):
        for code, name, unit, value in [
            ("FINISHED_INV_YOY", "产成品存货同比", "%", round(8.0 + i * 0.3, 2)),
            ("IA_YOY", "规上工业增加值同比增长", "%", round(5.0 + i * 0.1, 2)),
            ("IA_CUM_YOY", "规上工业增加值累计增长", "%", round(5.5 + i * 0.05, 2)),
            ("PMI_COMPOSITE", "综合PMI产出指数", "指数", round(50.0 + i * 0.1, 2)),
            ("PMI_MFG", "制造业PMI", "指数", round(49.4 + i * 0.05, 2)),
            ("PMI_NONMFG", "非制造业PMI", "指数", round(50.3 - i * 0.03, 2)),
            ("PMI_NEW_ORDERS", "制造业新订单指数", "指数", round(49.0 + i * 0.2, 2)),
            ("PMI_INVENTORY", "制造业产成品库存指数", "指数", round(48.6 + i * 0.05, 2)),
            ("CAPACITY_UTIL_CUM", "工业产能利用率累计值", "%", round(74.0 + (i % 4) * 0.3, 2)),
        ]:
            macro_rows.append({
                "指标代码": code, "指标名称": name, "日期": month, "数值": value,
                "单位": unit, "同比(%)": None, "环比(%)": None,
                "数据源": "国家统计局（akshare 封装）", "采集时间": "2026-11-26 10:00:00",
            })
    # 去年同月贷款余额，供图5「人民币贷款当月新增同比」（余额同比）计算
    for m in range(1, 13):
        month = f"2025-{m:02d}"
        macro_rows.append({
            "指标代码": "RMB_LOAN", "指标名称": "人民币贷款余额", "日期": month,
            "数值": 1_900_000 + m * 8_000, "单位": "亿元", "同比(%)": None, "环比(%)": None,
            "数据源": "测试源", "采集时间": "2026-11-26 10:00:00",
        })
    for month, value, yoy in [
        ("2025-12", 1401879.2, 5.0), ("2026-03", 334192.9, 5.0),
        ("2026-06", 695704.0, 4.7), ("2026-09", 1071071.2, 4.6),
    ]:
        macro_rows.append({
            "指标代码": "CN_GDP", "指标名称": "中国GDP(季度绝对值)", "日期": month,
            "数值": value, "单位": "亿元", "同比(%)": yoy, "环比(%)": None,
            "数据源": "国家统计局", "采集时间": "2026-11-26 10:00:00",
        })
    # 美国宏观观测（东财口径）：数据处理页「宏观指标卡片」与新口径看板共用
    for month in ("2026-09", "2026-10", "2026-11"):
        for code, name, unit, value in [
            ("US_CPI", "美国CPI同比", "%", 3.7),
            ("US_CORE_CPI", "美国核心CPI同比", "%", 2.9),
            ("US_CORE_PPI_YOY", "美国核心PPI同比", "%", 4.9),
            ("US_NONFARM", "美国新增非农就业人数", "千人", -6.0),
            ("US_UNEMPLOYMENT_RATE", "美国失业率", "%", 4.0),
            ("US_RATE_UPPER", "美国联邦基金目标利率上限", "%", 4.25),
            ("US_RATE_LOWER", "美国联邦基金目标利率下限", "%", 4.0),
            ("US_GDP", "美国GDP季调环比", "%", 2.0),
        ]:
            macro_rows.append({
                "指标代码": code, "指标名称": name, "日期": month, "数值": value,
                "单位": unit, "同比(%)": None, "环比(%)": None,
                "数据源": "东方财富（美国经济数据）", "采集时间": "2026-11-26 10:00:00",
            })
    storage.upsert_macro(db_path, pd.DataFrame(macro_rows), "webui_test")

    trade_yoy_values = [3.2682, 16.1405, 21.3822, 18.2998, 18.3804, 19.2561,
                        21.215, 21.8514, 22.4402, 23.8539, TRADE_YOY_LAST]
    derived_rows = []
    for i, month in enumerate(months):
        derived_rows.append({
            "code": "TRADE_YOY", "name": "进出口同比", "date": month,
            "value": trade_yoy_values[i], "unit": "%", "formula": "累计进出口同比",
            "grp": "A", "source": "macro_observation", "computed_at": "2026-11-26 10:00:00",
        })
        for code, value in [
            ("M2_YOY", 8.0 + i * 0.1), ("CPI_YOY", 0.2),
            ("PPI_YOY", 2.0 + i * 0.2),
            ("CPI_PPI_GAP", round(0.2 - (2.0 + i * 0.2), 2)),
            ("RETAIL_SALES_YOY", 3.0 + i * 0.1),
            ("SFR_STOCK_YOY", 8.0 + i * 0.1),
            ("M1_YOY", round(5.0 + i * 0.15, 2)),
            ("M1_M2_GAP", round((5.0 + i * 0.15) - (8.0 + i * 0.1), 2)),
            ("RMB_LOAN_NEW", 100.0 if i % 2 else -100.0),
            ("HH_DEPOSIT_NEW_YOY", 50.0 if i % 2 else -50.0),
            ("GOLD_NEW_TON", 2.0 if i % 2 else -2.0),
            ("PMI_SCISSORS", round(0.4 + i * 0.15, 2)),
        ]:
            derived_rows.append({
                "code": code, "name": code, "date": month, "value": value, "unit": "%",
                "formula": "test", "grp": "A", "source": "macro_observation",
                "computed_at": "2026-11-26 10:00:00",
            })
    storage.upsert_derived(db_path, pd.DataFrame(derived_rows))

    etf_rows = []
    for date, base in [("2026-10-23", 100.0), ("2026-10-26", 102.0)]:
        for code, name, nav, tag in [
            ("510050", "50ETF", 3.5, "汇金"), ("159915", "创业板ETF", 2.4, "黄金"),
            # 宽基维度也要有样本，否则四窗口卡片只能测到空态
            ("510300", "沪深300ETF", 4.0, "宽基"),
        ]:
            etf_rows.append({
                "基金代码": code, "基金简称": name, "交易市场": "SH", "交易日期": date,
                "份额(亿份)": base, "单位净值(元)": nav, "规模(亿元)": base * nav,
                "数据源": "SSE+天天基金", "采集时间": "2026-11-26 10:00:00",
            })
    storage.upsert_etf(db_path, pd.DataFrame(etf_rows), "webui_test")
    storage.save_etf_config(db_path, {
        "codes": ["510050", "159915", "510300"],
        "listing_dates": {"510050": "2004-12-30", "159915": "2011-09-20", "510300": "2012-05-28"},
        "start_date": "", "end_date": "", "default_trade_days": 20,
        "tags": {"510050": ["汇金"], "159915": ["黄金"], "510300": ["宽基", "沪深300"]},
    })
    storage.save_index_config(db_path, cfg["index"])
    # 宽基合计图（etf_hs300_stock）叠加沪深300指数：无指数日线时后端不标 layout=etf_overlay，
    # share_on_index 布局不会生效，因此补两日 000300 日线样本。
    storage.upsert_index(db_path, pd.DataFrame([
        {
            "指数代码": "000300", "指数名称": "沪深300", "交易日期": day,
            "开盘价": close - 15, "最高价": close + 20, "最低价": close - 25,
            "收盘价": close, "成交量": 1200000.0, "涨跌幅(%)": 0.5,
            "数据源": "测试源", "采集时间": "2026-11-26 10:00:00",
        }
        for day, close in (("2026-10-23", 3900.0), ("2026-10-26", 3950.0))
    ]), "webui_test")
    # 总览「每日采集情况」按 collection_stat 取数，种子里补两日真实采集记录
    stats = []
    for day in ("2026-10-26", "2026-10-23"):
        for category, code in [("宏观", "M2"), ("ETF", "510050"),
                               ("指数", "000001"), ("交易", "exchange")]:
            stats.append({
                "run_id": f"webui_{day}", "run_type": "full", "run_date": day,
                "category": category, "code": code, "name": code, "rows": 2,
                "collected_at": f"{day} 10:00:00",
            })
    storage.append_collection_stats(db_path, stats)

    trade_rows = []
    for i, (date, amount) in enumerate([("2026-10-23", 7000.0), ("2026-10-26", 7200.0)]):
        trade_rows.append({
            "trade_date": date, "total_amount": amount, "concentration5": 45.2,
            "margin_ratio": 265.0, "margin_financing_ratio": 22.5,
            "margin_balance": 18000.0 + i * 50, "financing_balance": 17500.0,
            "securities_balance": 500.0, "financing_to_float_mv": 2.3,
            "financing_buy_pct": 8.5, "debt_investors": 500000,
            "up_count": 2200, "down_count": 1800, "flat_count": 200,
            # 国债收益率（图3/图4）：中美各 5 个期限（1/2/5/10/30 年），单位 %
            "cn_1y": 1.15 + i * 0.01, "cn_2y": 1.22 + i * 0.01, "cn_5y": 1.30 + i * 0.01,
            "cn_10y": 1.55 + i * 0.01, "cn_30y": 2.05 + i * 0.01,
            "us_1y": 4.60 + i * 0.03, "us_2y": 4.70 + i * 0.03, "us_5y": 4.75 + i * 0.04,
            "us_10y": 4.90 + i * 0.05, "us_30y": 5.25 + i * 0.06,
            "source_set": "测试", "computed_at": "2026-11-26 10:00:00",
        })
    storage.upsert_trade(db_path, pd.DataFrame(trade_rows), "webui_test")

    # 市场宽度与出清度（日交易新 Tab）：新高/新低、均线统计、沪深300回撤 + 上证指数日线
    breadth_dates = ["2026-10-19", "2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23", "2026-10-26"]
    storage.upsert_index(db_path, pd.DataFrame([
        {
            "指数代码": "000001", "指数名称": "上证指数", "交易日期": day,
            "开盘价": 3300 + i * 5, "最高价": 3340 + i * 5, "最低价": 3290 + i * 5,
            "收盘价": 3320.0 + i * 8, "成交量": 1.2e8, "涨跌幅(%)": 0.3,
            "数据源": "测试源", "采集时间": "2026-11-26 10:00:00",
        }
        for i, day in enumerate(breadth_dates)
    ]), "webui_test")
    storage.upsert_trade_high_low(db_path, pd.DataFrame([
        {
            "trade_date": day, "new_high_cnt": 120 + i * 40, "new_high60_cnt": 60 + i * 20,
            "new_high120_cnt": 30 + i * 10, "new_low_cnt": 600 - i * 60,
            "new_low60_cnt": 260 - i * 30, "new_low120_cnt": 120 - i * 15,
            "source": "测试源", "collected_at": "2026-11-26 10:00:00",
        }
        for i, day in enumerate(breadth_dates)
    ]), "webui_test")
    storage.upsert_trade_ma_statistics(db_path, pd.DataFrame([
        {
            "trade_date": day, "ma5_above_pct": 42.0 + i * 2, "ma20_above_pct": 38.0 + i * 1.5,
            "ma60_above_pct": 33.0 + i, "ma5_above_cnt": 2100 + i * 120,
            "ma20_above_cnt": 1900 + i * 80, "ma60_above_cnt": 1650 + i * 50,
            "active_stock_cnt": 5200, "constituent_stock_cnt": 5200,
            "source": "测试源", "collected_at": "2026-11-26 10:00:00",
        }
        for i, day in enumerate(breadth_dates)
    ]), "webui_test")
    storage.upsert_trade_hs300_drawdown(db_path, pd.DataFrame([
        {
            "trade_date": day, "dd50_ratio": 12.5 + i * 3.2, "dd50_count": 37 + i * 9,
            "valid_count": 298, "hs300_close": 3880.0 + i * 12,
            "source": "测试源", "collected_at": "2026-11-26 10:00:00",
        }
        for i, day in enumerate(breadth_dates)
    ]), "webui_test")
    storage.upsert_trade_fear_greed(db_path, pd.DataFrame([
        {
            "trade_date": day, "fear_greed": 20.0 + i * 8.0,
            "source": "韭圈儿·恐贪指数(fear-greed)", "collected_at": "2026-11-26 10:00:00",
        }
        for i, day in enumerate(breadth_dates)
    ]), "webui_test")

    # 权益溢价与中证红利（7 序列）+ 6 窗口百分位派生表（估值看板 / 交易计算页 / 数据预览）
    from market_data.premium_series import compute_premium_percentile_rows

    prem_dates = ["2026-10-19", "2026-10-20", "2026-10-21",
                  "2026-10-22", "2026-10-23", "2026-10-26"]
    prem_specs = {
        "hs300_fed": ([5.0, 5.2, 5.5, 6.0, 6.5, 7.0], 3900.0),
        "wind_a_fed": ([3.0, 3.2, 3.5, 4.0, 4.5, 5.0], 5000.0),
        "hs300_dividend": ([1.0, 1.2, 1.5, 2.0, 2.5, 3.0], 3900.0),
        "wind_a_dividend": ([0.5, 0.7, 1.0, 1.5, 2.0, 2.5], 5000.0),
        "csi_dividend_fed": ([4.0, 4.2, 4.5, 5.0, 5.5, 6.0], 5500.0),
        "csi_dividend_yield": ([2.0, 2.2, 2.5, 3.0, 3.5, 4.0], 5500.0),
        "csi_dividend": ([1.0, 1.2, 1.5, 2.0, 2.5, 3.0], 5500.0),
    }
    prem_rows = []
    for code, (vals, close) in prem_specs.items():
        for day, val in zip(prem_dates, vals):
            prem_rows.append({
                "trade_date": day, "series_code": code, "risk_premium": val,
                "ratio": 3.0, "close": close, "ma70": 5.0, "avg": 5.0,
                "upper1std": 6.0, "lower1std": 4.0, "upper2std": 7.0, "lower2std": 3.0,
                "source": "韭圈儿·股债性价比(FED/股息溢价)",
                "collected_at": "2026-10-27 08:00:00",
            })
    # 指数 PE 12 序列（科技 / 中小盘 / 海外 / 沪深300 / 中证红利 / 上证 / 全A）+ PB 12 序列
    pe_specs = {
        "pe_kc50": ([40.0, 41.0, 42.0, 43.0, 44.0, 45.0], 1300.0),
        "pe_cyb": ([30.0, 31.0, 32.0, 33.0, 34.0, 35.0], 2200.0),
        "pe_kczz": ([50.0, 51.0, 52.0, 53.0, 54.0, 55.0], 4500.0),
        "pe_csi500": ([20.0, 21.0, 22.0, 23.0, 24.0, 25.0], 6000.0),
        "pe_csi1000": ([35.0, 36.0, 37.0, 38.0, 39.0, 40.0], 6500.0),
        "pe_csi2000": ([100.0, 102.0, 104.0, 106.0, 108.0, 110.0], 3000.0),
        "pe_ndx": ([25.0, 26.0, 27.0, 28.0, 29.0, 30.0], 20000.0),
        "pe_spx": ([22.0, 23.0, 24.0, 25.0, 26.0, 27.0], 6000.0),
        "pe_sh": ([14.0, 14.1, 14.2, 14.3, 14.4, 14.5], 3600.0),
        "pe_hs300": ([12.0, 12.1, 12.2, 12.3, 12.4, 12.5], 3900.0),
        "pe_zzhl": ([7.0, 7.1, 7.2, 7.3, 7.4, 7.5], 5500.0),
        "pe_wind_a": ([18.0, 18.1, 18.2, 18.3, 18.4, 18.5], 5000.0),
    }
    pb_specs = {
        "pb_kc50": ([6.0, 6.1, 6.2, 6.3, 6.4, 6.5], 1300.0),
        "pb_cyb": ([2.0, 2.03, 2.06, 2.09, 2.12, 2.15], 2200.0),
        "pb_sh": ([1.4, 1.41, 1.42, 1.43, 1.44, 1.45], 3600.0),
        "pb_kczz": ([3.0, 3.05, 3.1, 3.15, 3.2, 3.25], 4500.0),
        "pb_csi500": ([1.9, 1.92, 1.94, 1.96, 1.98, 2.0], 6000.0),
        "pb_csi1000": ([1.9, 1.92, 1.94, 1.96, 1.98, 2.0], 6500.0),
        "pb_csi2000": ([2.0, 2.02, 2.04, 2.06, 2.08, 2.1], 3000.0),
        "pb_ndx": ([7.0, 7.1, 7.2, 7.3, 7.4, 7.5], 20000.0),
        "pb_spx": ([5.0, 5.05, 5.1, 5.15, 5.2, 5.25], 6000.0),
        "pb_hs300": ([1.3, 1.31, 1.32, 1.33, 1.34, 1.35], 3900.0),
        "pb_zzhl": ([0.9, 0.91, 0.92, 0.93, 0.94, 0.95], 5500.0),
        "pb_wind_a": ([1.5, 1.51, 1.52, 1.53, 1.54, 1.55], 5000.0),
    }
    for code, (vals, close) in {**pe_specs, **pb_specs}.items():
        for day, val in zip(prem_dates, vals):
            prem_rows.append({
                "trade_date": day, "series_code": code, "risk_premium": val,
                "ratio": None, "close": close, "ma70": None, "avg": None,
                "upper1std": None, "lower1std": None, "upper2std": None, "lower2std": None,
                "source": "韭圈儿·指数估值(PE/PB/风险溢价/股息率)",
                "collected_at": "2026-10-27 08:00:00",
            })
    storage.upsert_trade_risk_premium(db_path, pd.DataFrame(prem_rows), "webui_test")
    prem_pct = pd.DataFrame(compute_premium_percentile_rows(prem_rows))
    prem_pct["computed_at"] = "2026-10-27 08:05:00"
    prem_pct["run_id"] = "webui_test"
    storage.replace_trade_risk_premium_percentile(db_path, prem_pct, "webui_test")
    # 指数 ROE_TTM（11 指数，不含全A）：估值看板 ROE 图与总览 ROE 行
    roe_specs = {
        "sh": (8.0, "上证指数"), "hs300": (10.0, "沪深300"), "kc50": (12.0, "科创50"),
        "cyb": (11.0, "创业板指"), "zzhl": (9.5, "中证红利"), "zz500": (8.5, "中证500"),
        "kczz": (12.5, "科创综指"), "zz1000": (8.2, "中证1000"), "zz2000": (7.5, "中证2000"),
        "ndx": (20.0, "纳斯达克100"), "spx": (18.0, "标普500"),
    }
    roe_rows = []
    for code, (base, name) in roe_specs.items():
        for i, day in enumerate(prem_dates):
            roe_rows.append({
                "trade_date": day, "index_code": code, "index_name": name,
                "roe_ttm": round(base + i * 0.1, 4),
                "source": "韭圈儿·指数估值(metric=roe)",
                "collected_at": "2026-10-27 08:00:00",
            })
    storage.upsert_trade_index_roe(db_path, pd.DataFrame(roe_rows), "webui_test")

    # 股指期货持仓与基差（日交易顶部「股指期货」Tab）：4 品种 × 2 个交易日
    futures_rows = []
    for idx, (code, name, spot) in enumerate((
        ("IF", "沪深300股指期货", "000300"), ("IH", "上证50股指期货", "000016"),
        ("IC", "中证500股指期货", "000905"), ("IM", "中证1000股指期货", "000852"),
    )):
        for j, day in enumerate(("2026-10-23", "2026-10-26")):
            long_oi = 30000 + idx * 1000 + j * 100
            short_oi = 28000 + idx * 800 + j * 50
            settle = 4000.0 + idx * 300 + j * 10
            spot_close = settle + 20.0 + j
            futures_rows.append({
                "trade_date": day, "variety": code, "variety_name": name,
                "spot_code": spot, "contract": f"{code}2612",
                "long_oi": long_oi, "long_oi_chg": -100 + j,
                "short_oi": short_oi, "short_oi_chg": 50 + j,
                "net_position": long_oi - short_oi,
                "futures_settle": settle, "spot_close": spot_close,
                "spot_change": -1.5 + j, "basis": spot_close - settle,
                "source": "webui_test", "collected_at": "2026-11-26 10:00:00",
            })
    storage.upsert_trade_index_futures(db_path, pd.DataFrame(futures_rows), "webui_test")
    # 全合约每日汇总（当前主力单合约完整历史来源）：同值种子，供默认 current 视图使用
    storage.upsert_trade_index_futures_contracts(
        db_path, pd.DataFrame(futures_rows), "webui_test")

    # 接口运行记录用相对日期（今天前 3 天）：资产质量页「近 N 天」窗口按 date('now') 过滤，
    # 固定日期会随时间流逝滑出 30 天窗口，导致用例失效。
    recent_day = (_date.today() - timedelta(days=3)).strftime("%Y-%m-%d")
    recent_run = recent_day.replace("-", "") + "_100000_full"
    storage.append_interface_runs(db_path, [
        {
            "run_id": recent_run, "run_type": "full", "run_date": recent_day,
            "run_time": f"{recent_day} 10:00:00", "category": "宏观",
            "interface_key": "macro.m2", "interface_name": "货币供应量",
            "params": '{"code":"M2"}', "status": "success", "attempts": 1,
            "rows": 11, "error": "", "duration_sec": 0.5,
        },
        {
            "run_id": recent_run, "run_type": "full", "run_date": recent_day,
            "run_time": f"{recent_day} 10:00:10", "category": "宏观",
            "interface_key": "macro.cpi", "interface_name": "CPI",
            "params": '{"code":"CPI"}', "status": "failed", "attempts": 3,
            "rows": 0, "error": "TimeoutError: 读超时", "duration_sec": 3.0,
        },
        {
            "run_id": recent_run, "run_type": "full", "run_date": recent_day,
            "run_time": f"{recent_day} 10:00:20", "category": "ETF",
            "interface_key": "etf.sse_shares", "interface_name": "上交所份额",
            "params": '{"date":"2026-10-26"}', "status": "failed", "attempts": 2,
            "rows": 0, "error": "ValueError: 无数据", "duration_sec": 2.0,
        },
    ])
    return cfg_path, cfg


def _reset_server_singletons():
    """复位进程内与 app 共享的可变单例，消除 WebUI 用例间的状态累积。

    live_server 已改为 function 级（每例独立 DB/config/server），但 app 只被
    import 一次，路由引用的全局单例仍跨用例共享：限流令牌桶、登录爆破锁定、任务
    队列/取消集合、调度触发记忆、名称映射与各类缓存。conftest 的 autouse fixture
    只清了 catalog/dash/cfg，这里补齐其余，使每个用例都从干净状态起步。
    """
    from market_data.task_center import TaskCenter

    # 安全门面：重建令牌桶 / 登录爆破锁定 / 审计缓冲；stamp 置空令下次请求重新按
    # 当前 config 的 security 段 configure，避免沿用上一例被锁定的登录状态。
    api_state._SEC_GUARD.configure(None)
    api_state._SEC_CFG_STAMP["stamp"] = None

    # 任务中心：先等在跑的任务收尾，再清空队列/规格/取消集合/运行标记，
    # 防止上一例的异步任务写入下一例的新库。
    tc = api_runtime.TASK_CENTER
    if tc.running.is_set():
        tc.running.wait(timeout=15)
    while True:
        try:
            tc._queue.get_nowait()
        except Exception:  # noqa: BLE001 - 队列取空即退出循环
            break
    with tc._lock:
        tc._specs.clear()
        tc._running_id = None
        tc._forced.clear()
    tc.running.clear()
    TaskCenter._cancelled.clear()

    # 调度器触发记忆
    sched = api_runtime.scheduler
    sched._task_last_at.clear()
    sched._last_triggered = None
    sched._last_triggered_at = None

    # 名称映射 / 总览窗口缓存 / 看板与目录缓存 / 配置缓存
    api_runtime._name_map_state.update({"at": 0.0, "map": None, "refreshing": False, "failed_at": 0.0})
    api_overview._OVERVIEW_FLOW_CACHE.update({"key": None, "data": None})
    api_overview._OVERVIEW_MARKET_CACHE.update({"key": None, "data": None})
    api_runtime._invalidate_dash_cache()
    api_state._CATALOG_CACHE.update({"at": 0.0, "data": None})
    api_runtime._cfg_invalidate()

    # 看板耗时队列（单飞锁与并发闸门已随快照册下线）
    api_runtime._TIMING_QUEUE.clear()


@pytest.fixture
def live_server(tmp_path):
    """每个用例启动独立的 FastAPI 服务（独立临时库/配置），彻底隔离状态。

    旧版为 module 级：所有用例共享一个库与 config.json，创建用户/任务、改配置、
    调度种子等写操作在用例间累积，导致全量跑时顺序相关的 flaky（单跑都通过）。
    改为 function 级后每例独立 seed，写操作不再串扰；代价是每例启停一次服务。
    """
    cfg_path, _ = _seed_data(tmp_path)
    _reset_server_singletons()
    patch = pytest.MonkeyPatch()
    patch.setattr(api_state, "CONFIG_PATH", cfg_path)
    patch.setattr(api_runtime, "get_fund_name_map", lambda: {})

    server = uvicorn.Server(uvicorn.Config(
        asgi_app, host="127.0.0.1", port=0, log_level="error", access_log=False,
    ))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.time() + 15
    while not server.started and time.time() < deadline:
        time.sleep(0.05)
    if not server.started:
        server.should_exit = True
        thread.join(timeout=5)
        patch.undo()
        pytest.fail("Web UI 测试服务启动超时")

    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(timeout=5)
        patch.undo()


@pytest.fixture(scope="module")
def browser():
    executable = (shutil.which("chromium") or shutil.which("chromium-browser")
                  or shutil.which("google-chrome"))
    if not executable:
        pytest.skip("未找到 Chromium，跳过 Web UI 测试")
    pw = sync_playwright().start()
    try:
        driver = pw.chromium.launch(
            headless=True, executable_path=executable, args=["--no-sandbox", "--disable-dev-shm-usage"],
        )
    except Exception as exc:  # pragma: no cover - 环境差异  # noqa: BLE001
        pw.stop()
        pytest.skip(f"Chromium 启动失败：{exc}")
    try:
        yield driver
    finally:
        driver.close()
        pw.stop()


@pytest.fixture
def page(browser, live_server):
    tab = browser.new_page(viewport={"width": 1440, "height": 1000})
    errors: list[str] = []
    tab.on("pageerror", lambda err: errors.append(str(err)))
    tab.goto(live_server, wait_until="domcontentloaded", timeout=30000)
    tab.wait_for_selector("#views .view.active", timeout=15000)
    tab.wait_for_timeout(300)
    tab._js_errors = errors  # type: ignore[attr-defined]
    try:
        yield tab
    finally:
        tab.close()


def _switch(page, view_id: str):
    page.evaluate("id => switchView(id)", view_id)
    # 首屏改为「先出骨架、后台补数据」，切页后要等基础数据就绪再断言，
    # 否则可能读到渲染时还没填上数据的空表格。
    page.wait_for_function("() => window.__APP_DATA_READY === true", timeout=20000)
    page.wait_for_timeout(350)


def _click_tab_and_wait(page, selector: str, view_id: str):
    """点击顶部维度标签并等待目标视图激活。

    看板数据是一次请求返回全部维度并缓存在内存（`dashLastKey`），切换到已加载的
    维度时不会再次发起 /api/dashboard 请求，因此不能用 expect_response 等待。
    """
    page.locator(selector).click()
    page.wait_for_function(
        "id => document.querySelector('.view.active')?.id === 'v-' + id",
        arg=view_id, timeout=20000)
    page.wait_for_timeout(400)


def _chart(page, chart_id: str):
    page.wait_for_function(
        """id => {
          const card = document.querySelector(`[data-chart-card="${id}"]`);
          const dom = card && card.querySelector('.chart-box');
          return !!(dom && window.echarts && echarts.getInstanceByDom(dom));
        }""",
        arg=chart_id, timeout=15000,
    )
    return page.evaluate(
        """id => {
          const card = document.querySelector(`[data-chart-card="${id}"]`);
          const dom = card.querySelector('.chart-box');
          const opt = echarts.getInstanceByDom(dom).getOption();
          return {
            categories: (opt.xAxis[0].data || []).map(String),
            series: (opt.series || []).map(s => ({
              name: s.name, data: s.data, type: s.type, yAxisIndex: s.yAxisIndex
            })),
          };
        }""",
        arg=chart_id,
    )


def _write_financing_xlsx(path: Path) -> None:
    """生成融资回报人工导入模板（3 年 × 18 指标，含减持；2026* 减持占比填「—」；合计行 1 条）。"""
    meta = {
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
    years = {
        "2016": {
            "IPO家数": 100, "IPO募资": 1000, "定增家次": 10, "定增募资": 2000,
            "定增占股权融资": 66.7, "分红公司数": 300, "分红总额": 5000,
            "分红覆盖率": 50.0, "回购公司数": 20, "回购金额": 50,
            "回购覆盖率": 10.0, "股权激励等": 30, "股权激励占比": 60.0,
            "注销式": 20, "注销占比": 40.0, "A股公司总数": 600,
            "减持规模": 800, "减持占股权融资": 26.7,
        },
        "2025": {
            "IPO家数": 110, "IPO募资": 1500, "定增家次": 20, "定增募资": 2500,
            "定增占股权融资": 62.5, "分红公司数": 400, "分红总额": 500,
            "分红覆盖率": 55.0, "回购公司数": 30, "回购金额": 60,
            "回购覆盖率": 12.0, "股权激励等": 36, "股权激励占比": 60.0,
            "注销式": 24, "注销占比": 40.0, "A股公司总数": 700,
            "减持规模": 1000, "减持占股权融资": 25.0,
        },
        "2026*": {
            "IPO家数": 120, "IPO募资": 2000, "定增家次": 30, "定增募资": 3000,
            "定增占股权融资": 60.0, "分红公司数": 500, "分红总额": 600,
            "分红覆盖率": 60.0, "回购公司数": 40, "回购金额": 80,
            "回购覆盖率": 15.0, "股权激励等": 50, "股权激励占比": 62.5,
            "注销式": 30, "注销占比": 37.5, "A股公司总数": 800,
            "减持规模": 1200, "减持占股权融资": "—",
        },
    }
    rows: list[list[object]] = []
    for year, vals in years.items():
        for name, (cat, unit) in meta.items():
            note = "2026H1全渠道测试口径" if (year == "2026*" and name == "减持规模") else None
            rows.append([year, cat, name, vals[name], unit, note])
    rows.append(["10年合计(16-25)", "IPO", "IPO家数", 1000, "家", "仅含2016-2025"])
    pd.DataFrame(rows, columns=["年份", "指标分类", "指标名称", "数值", "单位", "口径备注"]).to_excel(
        path, index=False, sheet_name="00_数据导入模板")


def _open_financing_with_data(page, tmp_path: Path):
    """在采集控制台导入融资回报模板，再切到数据预览-融资回报并等表格就绪。"""
    xlsx = tmp_path / "融资回报.xlsx"
    _write_financing_xlsx(xlsx)
    _switch(page, "console")
    console = page.locator("#v-console")
    assert console.locator("[data-financing-file]").count() == 1
    console.locator("[data-financing-file]").set_input_files(str(xlsx))
    with page.expect_response(lambda r: "/api/import/financing" in r.url, timeout=20000) as resp_info:
        console.locator('[data-act="financing-import"]').click()
    assert resp_info.value.status == 200
    page.wait_for_function(
        "() => (State.PREVIEW_STATE.financing.years || []).length === 3", timeout=20000)
    _switch(page, "prev-financing")
    page.wait_for_function(
        "() => document.querySelectorAll('#v-prev-financing [data-preview-table=\"financing\"] tbody tr').length === 3",
        timeout=20000)


class TestWebPage:
    def test_header_clock_shows_date_and_time(self, page):
        """顶部时钟显示「日期 + 时间」，与实时监控日志同一口径。"""
        page.wait_for_function(
            "() => /^\\d{4}-\\d{2}-\\d{2} \\d{2}:\\d{2}:\\d{2}$/.test("
            "document.getElementById('hdTime').textContent.trim())",
            timeout=10000,
        )
        text = page.locator("#hdTime").inner_text().strip()
        assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$", text)
        # 顶部时钟与日志时间戳共用同一格式化函数
        assert re.match(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$",
                        page.evaluate("() => nowStamp()"))
        assert page._js_errors == []

    def test_header_status_uses_task_running_and_clears_on_terminal(self, page):
        """顶部状态统一显示「任务正在运行」；取消任务也视为终态，不再卡住。"""
        page.evaluate("() => setBusy(true, '数据采集')")
        assert page.locator("#hdStatus").inner_text().strip() == "任务正在运行"
        parent_class = page.locator("#hdStatus").locator("..").get_attribute("class") or ""
        assert "busy" in parent_class

        page.evaluate("() => setBusy(false)")
        assert page.locator("#hdStatus").inner_text().strip() == "系统正常"
        assert "busy" not in (page.locator("#hdStatus").locator("..").get_attribute("class") or "")

        terminal = page.evaluate("""() => ['queued','running','success','failed',
          'cancelled','done','error','completed','finished'].map(s => [s, isJobTerminal(s)])""")
        assert dict(terminal) == {
            'queued': False, 'running': False, 'success': True, 'failed': True,
            'cancelled': True, 'done': True, 'error': True, 'completed': True,
            'finished': True,
        }
        assert page._js_errors == []

    def test_all_views_render_without_js_errors(self, page):
        """全部视图均可渲染，切换过程中不产生未捕获 JS 异常。"""
        view_ids = page.evaluate("Object.keys(VIEWS)")
        assert len(view_ids) >= 20
        for view_id in view_ids:
            _switch(page, view_id)
        page.wait_for_timeout(500)
        assert page.locator("#views .view").count() >= 20
        assert page._js_errors == []

    def test_overview_direct_metrics_and_daily_breakdown(self, page):
        """总览无二级导航；直接展示完成度、细分分布、最近任务与每日采集明细。"""
        assert page.evaluate("NAV.overview.groups.length") == 0
        assert page.evaluate("NAV.overview.view") == "ovCollect"
        page.locator('.mod[data-mod="overview"]').click()
        page.wait_for_function('() => window.__APP_DATA_READY === true', timeout=30000)
        view = page.locator("#v-ovCollect")
        assert "当日采集完成度" in view.inner_text()
        assert view.locator("[data-ov-today] .stat-card").count() == 4
        # 交易指标数量/名称完全来自配置与采集器目录，不在测试里硬编码统计数字
        expect_trade = len(trade_catalog())
        trade = page.evaluate("""() => {
            const c = (State.OV_SUMMARY?.categories||[]).find(x => x.key==='trade');
            return c ? {expected:c.expected, subs:(c.subs||[]).map(s=>s.key)} : null;
        }""")
        assert trade and trade["expected"] == expect_trade, trade
        assert {str(it["code"]) for it in trade_catalog()} == set(trade["subs"]), trade
        assert view.locator("#ovAssetChart").count() == 1
        assert view.locator("[data-recent-runs]").count() == 1
        rows = view.locator(".ov-daily-row")
        assert rows.count() >= 2
        heads = view.locator("[data-ov-daily] thead th").all_inner_texts()
        assert "指数" in heads and "细分" in heads
        view.locator(".ov-daily-toggle").first.click()
        page.wait_for_timeout(300)
        detail = view.locator(".ov-daily-detail-row:not([hidden])")
        assert detail.count() == 1
        assert detail.locator(".ov-detail-group").count() == 4
        assert page.evaluate("() => State.OV_SUMMARY?.categories?.length") == 4
        assert page._js_errors == []

    def test_etf_calc_dim_tabs_and_huijin_columns(self, page):
        """ETF 计算页顶部有汇金/宽基导航；汇金改为单表，支持明细分页与按区间导出。"""
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url)
                if "/api/dashboard/etf-daily?" in r.url else None)
        _switch(page, "etfcalc")
        page.wait_for_selector("#v-etfcalc [data-etfcalc-huijin-body] thead th", timeout=10000)
        view = page.locator("#v-etfcalc")
        assert view.locator("[data-calc-dim]").count() == 2
        assert "active" in (view.locator('[data-calc-dim="huijin"]')
                            .get_attribute("class") or "")
        heads = view.locator("[data-etfcalc-huijin-body] thead th").all_inner_texts()
        assert heads == ["交易日", "汇金总份额(亿份)", "汇金总规模(亿元)", "份额变化(亿份)",
                         "申赎净流入(亿元)", "累计份额变化(亿份)", "累计申赎净流入(亿元)",
                         "累计规模变化(亿元)", "ETF数", "当日明细"]
        assert view.locator("[data-etfcalc-body]").count() == 0
        assert view.locator("[data-etfcalc-shares-body]").count() == 0
        assert view.locator(".etf-huijin-calc-toggle").count() > 0
        view.locator(".etf-huijin-calc-toggle").first.click()
        page.wait_for_timeout(600)
        detail = view.locator(".etf-huijin-calc-detail-row:not([hidden])")
        assert detail.count() == 1
        assert detail.locator(".etf-day-detail-table").count() == 1

        view.locator('[data-calc-dim="broad"]').click()
        page.wait_for_timeout(600)
        assert page.evaluate("State.etfCalcDim") == "broad"
        assert view.locator('[data-calc-pane="broad"]').is_visible()
        assert not view.locator('[data-calc-pane="huijin"]').is_visible()
        assert any("dim=broad" in u and "view=total" in u for u in reqs)
        with page.expect_request(
                lambda r: "/api/export/etfcalc" in r.url, timeout=10000) as info:
            view.locator('[data-act="etfcalc-export"]').click()
        export_url = info.value.url
        assert "dim=broad" in export_url and "months=" in export_url
        assert page._js_errors == []

    def test_etf_calc_broad_index_type_filter(self, page):
        """数据处理 · ETF 计算 · 宽基页签：指数类型筛选默认全部，切换后重算汇总/表头/明细/导出。"""
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url)
                if "/api/dashboard/etf-daily?" in r.url else None)
        _switch(page, "etfcalc")
        page.wait_for_selector("#v-etfcalc [data-etfcalc-huijin-body] thead th", timeout=10000)
        view = page.locator("#v-etfcalc")
        # 筛选控件只出现在宽基页签，汇金页签没有
        assert view.locator('[data-calc-pane="huijin"] [data-calc-index-type]').count() == 0
        view.locator('[data-calc-dim="broad"]').click()
        page.wait_for_selector('#v-etfcalc [data-calc-pane="broad"] [data-calc-index-type]',
                               timeout=10000)
        sel = view.locator('[data-calc-index-type]')
        assert sel.input_value() == "all"
        opts = sel.locator("option").all_inner_texts()
        assert opts == ["全部", "上证50", "沪深300", "中证500", "中证1000", "科创50", "创业板"]
        page.wait_for_function(
            "() => [...document.querySelectorAll('#v-etfcalc [data-etfcalc-broad-body] thead th')]"
            ".map(x => x.textContent).join('|').includes('宽基总份额')", timeout=15000)

        # 切换为「沪深300」：请求带 index_type，表头/合计条前缀同步变化，数据按筛选集合重算
        with page.expect_request(lambda r: "/api/dashboard/etf-daily?" in r.url
                                 and "index_type=" in r.url, timeout=15000):
            sel.select_option("沪深300")
        page.wait_for_function(
            "() => [...document.querySelectorAll('#v-etfcalc [data-etfcalc-broad-body] thead th')]"
            ".map(x => x.textContent).join('|').includes('沪深300总份额')", timeout=15000)
        heads = view.locator("[data-etfcalc-broad-body] thead th").all_inner_texts()
        assert heads[0] == "交易日" and heads[1] == "沪深300总份额(亿份)"
        summary = view.locator("[data-etfcalc-broad-summary]").inner_text()
        assert summary.startswith("沪深300合计") and "只 ETF" in summary
        assert page.evaluate("State.etfCalcIndexType") == "沪深300"
        assert any("index_type=" in u and "dim=broad" in u for u in reqs)

        # 切换到无样本的「创业板」：空态但筛选口径回显，请求仍携带筛选参数
        with page.expect_request(lambda r: "index_type=" in r.url
                                 and "%E5%88%9B" in r.url, timeout=15000):
            sel.select_option("创业板")
        page.wait_for_function(
            "() => (document.querySelector('#v-etfcalc [data-etfcalc-broad-summary]')"
            "?.innerText || '').startsWith('创业板合计')", timeout=15000)
        assert "暂无数据" in view.locator("[data-etfcalc-broad-body]").inner_text()

        # 导出沿用当前筛选口径（中文指数类型按短码写入文件名）
        with page.expect_request(
                lambda r: "/api/export/etfcalc" in r.url, timeout=10000) as info:
            view.locator('[data-act="etfcalc-export"]').click()
        assert "index_type=" in info.value.url and "dim=broad" in info.value.url

        # 切回「全部」：表头恢复「宽基总份额」
        with page.expect_request(lambda r: "/api/dashboard/etf-daily?" in r.url
                                 and "dim=broad" in r.url and "index_type=" not in r.url,
                                 timeout=15000):
            sel.select_option("all")
        page.wait_for_function(
            "() => [...document.querySelectorAll('#v-etfcalc [data-etfcalc-broad-body] thead th')]"
            ".map(x => x.textContent).join('|').includes('宽基总份额')", timeout=15000)
        assert sel.input_value() == "all"
        assert page._js_errors == []

    def test_etf_dash_flow_cards_four_windows(self, page):
        """数据看板 · ETF 维度 · 汇金顶部四张卡片：最近一个交易日 / 近一周 / 近一个月 / 近半年。

        从左到右时间由近及远（第一张即单日）；每张给出「申赎净流入」「份额变化」并注明
        起止日期；「汇金合计」口径徽标在头部右侧，交易日数角标在底部右侧；天数必须严格递增。
        """
        _switch(page, "dashetf")
        page.locator('#v-dashetf [data-etf-dim="huijin"]').click()
        page.wait_for_selector("#v-dashetf [data-etf-flow-cards] .flow-card .fc-v",
                               timeout=20000)
        cards = page.evaluate("""() => [...document.querySelectorAll(
            '#v-dashetf [data-etf-flow-cards] .flow-card')].map(c => ({
                name: c.querySelector('.fc-name')?.innerText.trim(),
                scope: c.querySelector('.fc-scope')?.innerText.trim(),
                days: c.querySelector('.fc-days')?.innerText.trim(),
                all: c.innerText.replace(/\\s+/g, ' ').trim(),
                vals: [...c.querySelectorAll('.fc-v')].map(v => v.innerText.replace(/\\s+/g, ' ').trim())
            }))""")
        assert len(cards) == 4, cards
        assert [c["name"] for c in cards] == ["最近一个交易日", "近一周", "近一个月", "近半年"]
        # 「汇金合计」口径只出现一次，两列标签不再带前缀
        assert [c["scope"] for c in cards] == ["汇金合计"] * 4, cards
        # 交易日数角标与头部徽标位置互换后，内容也应互换
        assert all("个交易日" in c["days"] for c in cards), cards
        for c in cards:
            assert "申赎净流入" in c["all"], c["all"]
            assert "份额变化" in c["all"], c["all"]
            assert c["all"].count("汇金合计") == 1, c["all"]
            assert "亿元" in c["all"] and "亿份" in c["all"], c["all"]
            assert "交易日" in c["all"], c["all"]
            # 两个指标都必须有数值或明确空态，不能停在骨架占位
            assert len(c["vals"]) == 2, c
            assert all(v and "—" not in v for v in c["vals"]), c["vals"]

        # 位置互换校验：口径徽标在头部右上角，交易日数在底部右下角
        pos = page.evaluate("""() => [...document.querySelectorAll(
            '#v-dashetf [data-etf-flow-cards] .flow-card')].map(c => {
                const s = c.querySelector('.fc-scope').getBoundingClientRect();
                const d = c.querySelector('.fc-days').getBoundingClientRect();
                const h = c.querySelector('.fc-head').getBoundingClientRect();
                const f = c.querySelector('.fc-foot').getBoundingClientRect();
                const b = c.getBoundingClientRect();
                return {
                    scopeRight: Math.round(b.right - s.right),
                    scopeInHead: Math.abs(h.bottom - s.bottom) < 14,
                    scopeAboveName: s.top < c.querySelector('.fc-foot').getBoundingClientRect().top,
                    daysRight: Math.round(b.right - d.right),
                    daysInFoot: Math.abs(f.bottom - d.bottom) < 14,
                };
            })""")
        assert all(p["scopeRight"] <= 16 and p["scopeInHead"] and p["scopeAboveName"]
                   for p in pos), pos
        assert all(p["daysRight"] <= 16 and p["daysInFoot"] for p in pos), pos

        # 窗口天数：1/5/22/125 这类严格递增关系（时间由近及远，历史足够时）
        spans = page.evaluate("""() => [...document.querySelectorAll(
            '#v-dashetf [data-etf-flow-cards] .flow-card')].map(c => {
                const t = c.innerText.match(/(\\d+)\\s*个交易日/);
                return t ? Number(t[1]) : null;
            })""")
        assert all(s is not None for s in spans), spans
        assert spans == sorted(spans), f"窗口天数未递增：{spans}"
        assert spans[0] == 1, f"第一张（最近一个交易日）应为 1 天：{spans}"

        # D 布局：两个指标上下分行、标签靠左数值右对齐，卡内不再有任何竖线
        layout = page.evaluate("""() => [...document.querySelectorAll(
            '#v-dashetf [data-etf-flow-cards] .flow-card')].map(c => {
                const rows = [...c.querySelectorAll('.fc-row')];
                const a = rows[0].getBoundingClientRect(), b = rows[1].getBoundingClientRect();
                const k = rows[0].querySelector('.fc-k').getBoundingClientRect();
                const v = rows[0].querySelector('.fc-v').getBoundingClientRect();
                const bodyAfter = getComputedStyle(c.querySelector('.fc-body'), '::after').content;
                const daysBorder = getComputedStyle(c.querySelector('.fc-days')).borderLeftWidth;
                const cardBefore = getComputedStyle(c, '::before').content;
                return {
                    stacked: b.top >= a.bottom - 1,          // 第二行在第一行下方
                    labelLeft: k.left < v.left,              // 标签在左、数值在右
                    noBodyLine: bodyAfter === 'none' || bodyAfter === 'normal',
                    noDaysLine: parseFloat(daysBorder || 0) === 0,
                    noSideBar: cardBefore === 'none' || cardBefore === 'normal',
                };
            })""")
        assert len(layout) == 4, layout
        assert all(p["stacked"] and p["labelLeft"] for p in layout), layout
        assert all(p["noBodyLine"] and p["noDaysLine"] and p["noSideBar"] for p in layout), layout
        assert page._js_errors == []

    def test_etf_dash_flow_cards_follow_dim(self, page):
        """切到黄金/宽基时卡片保留，但口径署名与数据必须跟着维度走，不能串数。"""
        _switch(page, "dashetf")

        def cards_of(dim, label):
            page.locator(f'#v-dashetf [data-etf-dim="{dim}"]').click()
            # 骨架也用正确署名渲染，故必须等到指标位不再是占位符「—」才算数据到位
            page.wait_for_function(
                """(arg) => {
                    const b = document.querySelector('#v-dashetf [data-etf-flow-cards]');
                    if(!b || b.hidden) return false;
                    const cards = [...b.querySelectorAll('.flow-card')];
                    if(cards.length !== 4) return false;
                    if((b.querySelector('.fc-scope')?.innerText || '').trim() !== arg.scope) return false;
                    const vals = [...b.querySelectorAll('.fc-v')];
                    return vals.length === 8 && vals.every(v => v.innerText.trim() !== '—');
                }""", arg={"scope": f"{label}合计"}, timeout=20000)
            return page.evaluate("""() => {
                const b = document.querySelector('#v-dashetf [data-etf-flow-cards]');
                return {scope: b.querySelector('.fc-scope').innerText.trim(),
                        cards: [...b.querySelectorAll('.flow-card')].map(c => c.innerText.replace(/\\s+/g, ' ').trim())};
            }""")

        for dim, label in (("huijin", "汇金"), ("gold", "黄金"), ("broad", "宽基")):
            got = cards_of(dim, label)
            assert got["scope"] == f"{label}合计", got
            assert len(got["cards"]) == 4, got
            assert all(f"{label}合计" in t for t in got["cards"]), got["cards"]
            # 单日卡必须等于该维度接口的最新交易日数值（黄金 3 只、宽基 27 只，量级与汇金完全不同）
            rows = page.evaluate("""async (dim) => {
                const r = await fetch('/api/dashboard/etf-daily?months=0&view=total&dim=' + dim);
                return (await r.json()).rows || [];
            }""", dim)
            assert rows, f"{dim} 接口无逐日数据"
            latest = max(rows, key=lambda r: str(r["date"]))
            # 顺序已改为由近及远，单日卡在第一张
            day = got["cards"][0].replace(",", "").replace("+", "")
            assert str(latest["date"])[:10] in got["cards"][0], f"{dim} 单日卡日期不符"
            if latest.get("net") is not None:
                s = f"{float(latest['net']):,.2f}".replace(",", "")
                assert any(x in day for x in (s, s.rstrip("0").rstrip("."))), \
                    f"{dim} 单日净流入不一致：接口={latest['net']} 卡={got['cards'][0]}"

        # 切回汇金仍完整（不因来回切换而丢卡片或残留黄金数字）
        back = cards_of("huijin", "汇金")
        assert back["scope"] == "汇金合计" and len(back["cards"]) == 4
        assert page._js_errors == []

    def test_etf_main_charts_zero_axis_aligned(self, page):
        """汇金 / 黄金 / 宽基三张主图的左右轴 0 点必须落在同一水平线。

        左轴是份额变化（亿份）、右轴是申赎净流入（亿元），量纲不同但同为「正流入/负流出」。
        若两轴各自自适应，一张图会出现两条 0 线，正负无法目测对比。
        """
        _switch(page, "dashetf")
        res = page.evaluate("""async () => {
            const r = await fetch('/api/dashboard/etf?months=12&dim=all');
            const data = await r.json();
            const out = {};
            for(const dim of ['huijin','gold','broad']){
                const chart = (data.charts || []).find(c => c.id === 'etf_' + dim);
                if(!chart){ out[dim] = {error:'chart missing'}; continue; }
                const node = document.createElement('div');
                node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
                document.body.appendChild(node);
                const ins = renderEtfChartNode(node, chart, 12);
                const axes = ins.getOption().yAxis
                    .filter(a => a.min !== undefined && a.min !== null && Number.isFinite(Number(a.min)))
                    .map(a => ({min:Number(a.min), max:Number(a.max)}));
                out[dim] = {zero_align: chart.zero_align === true, axes};
                ins.dispose(); node.remove();
            }
            return out;
        }""")
        for dim in ("huijin", "gold", "broad"):
            got = res[dim]
            assert "error" not in got, f"{dim}: {got}"
            assert got["zero_align"] is True, f"{dim} 缺少 zero_align 标记"
            axes = got["axes"]
            assert len(axes) == 2, f"{dim} 应有两条数值轴：{axes}"
            fractions = [-a["min"] / (a["max"] - a["min"]) for a in axes]
            assert abs(fractions[0] - fractions[1]) < 1e-6, f"{dim} 两轴 0 点不重合：{fractions}"
            assert all(0 < f < 1 for f in fractions), f"{dim} 0 点不在轴内：{fractions}"
        assert page._js_errors == []

    def test_etf_broad_level_charts_axis_plan(self, page):
        """宽基累计图两轴 0 点重合；六类合计图的份额叠到指数格、净流入独立成格。

        累计图：左轴总份额（恒正）+ 右轴累计净流入（正负都有），必须共用 0 点。
        合计图：份额与指数同属点位/存量量纲，走 share_on_index —— 上格指数（左轴）+
        份额（右轴），下格净流入（单轴柱状图），两格各自自适应，曲线不再被压平。
        """
        _switch(page, "dashetf")
        res = page.evaluate("""async () => {
            const jobs = [{dim:'broad', id:'etf_broad_cumulative', kind:'cum'}];
            for(const s of ['hs300','kc50','cyb','sz50','a500','a1000'])
                jobs.push({dim:'broad-'+s, id:'etf_'+s+'_stock', kind:'stock'});
            const out = {};
            for(const job of jobs){
                const r = await fetch('/api/dashboard/etf?months=12&dim='+job.dim);
                const data = await r.json();
                const chart = (data.charts||[]).find(c => c.id === job.id);
                if(!chart){ out[job.id] = {error:'chart missing'}; continue; }
                const hasData = (chart.series||[]).some(s => (s.data||[]).length);
                if(!hasData){ out[job.id] = {kind:job.kind, empty:true, flag:chart.share_on_index === true || chart.zero_align === true}; continue; }
                const node = document.createElement('div');
                node.style.cssText = 'width:900px;height:600px;position:absolute;left:-9999px;top:0';
                document.body.appendChild(node);
                const ins = renderEtfChartNode(node, chart, 12);
                const opt = ins.getOption();
                const picked = [];
                opt.yAxis.forEach((a, i) => {
                    if(a.min === undefined || a.min === null) return;
                    picked.push({min: Number(a.min), max: Number(a.max),
                                 y: ins.convertToPixel({yAxisIndex:i}, 0)});
                });
                out[job.id] = {
                    kind: job.kind,
                    zero_align: chart.zero_align === true,
                    share_on_index: chart.share_on_index === true,
                    axes: picked,
                    axisGrids: opt.yAxis.map(a => a.gridIndex),
                    xBoundary: opt.xAxis.map(a => a.boundaryGap),
                    seriesPlan: opt.series.map(s => ({x: s.xAxisIndex, y: s.yAxisIndex,
                                                      name: s.name, type: s.type})),
                };
                ins.dispose(); node.remove();
            }
            return out;
        }""")
        for cid, got in res.items():
            assert "error" not in got, f"{cid}: {got}"
            if got["kind"] == "cum":
                assert got["zero_align"] is True, f"{cid} 缺少 zero_align 标记"
                if got.get("empty"):
                    continue
                axes = got["axes"]
                assert len(axes) == 2, f"{cid} 应有两条数值轴：{axes}"
                assert abs(axes[0]["y"] - axes[1]["y"]) < 0.5, f"{cid} 两轴 0 点像素不一致：{axes}"
                fractions = [-a["min"] / (a["max"] - a["min"]) for a in axes]
                assert all(0 < f < 1 for f in fractions), f"{cid} 0 点不在轴内：{fractions}"
                continue
            # 六类合计图：份额与指数同框（grid 0），净流入独占 grid 1
            assert got.get("empty") or got["share_on_index"] is True, f"{cid} 缺少 share_on_index 标记"
            if got.get("empty"):
                continue
            assert got["axisGrids"] == [0, 0, 1], f"{cid} 轴的分格不对：{got['axisGrids']}"
            plan = {s["name"]: s for s in got["seriesPlan"]}
            share = next(v for k, v in plan.items() if "合计流通份额" in k)
            flow = next(v for k, v in plan.items() if "合计申赎净流入" in k)
            assert (share["x"], share["y"]) == (0, 1), f"{cid} 份额应叠在指数格右轴：{share}"
            assert share["type"] == "line", f"{cid} 份额应是折线：{share}"
            assert (flow["x"], flow["y"]) == (1, 2), f"{cid} 净流入应独占下格：{flow}"
            assert flow["type"] == "bar", f"{cid} 净流入应为柱状图：{flow}"
            assert got["xBoundary"][1] is True, f"{cid} 柱状图所在类目轴需留 boundaryGap：{got['xBoundary']}"
        assert page._js_errors == []

    def test_etf_dash_flow_cards_icons_render(self, page):
        """四个窗口图标必须真实渲染。

        字体为子集（约 78 个字形），CSS 里定义了类名但子集缺字形时，
        图标会渲染成 0 宽度空白——不报错、不 404，只能靠测宽度发现。
        """
        _switch(page, "dashetf")
        page.locator('#v-dashetf [data-etf-dim="huijin"]').click()
        page.wait_for_selector("#v-dashetf [data-etf-flow-cards] .flow-card", timeout=20000)
        page.evaluate("document.fonts.ready")
        widths = page.evaluate("""() => [...document.querySelectorAll(
            '#v-dashetf [data-etf-flow-cards] .flow-card .fc-ic i')].map(e => ({
                cls: e.className, w: Math.round(e.getBoundingClientRect().width)
            }))""")
        assert len(widths) == 4, widths
        blank = [x for x in widths if x["w"] == 0]
        assert not blank, f"以下图标在字体子集中缺字形（渲染为空白）：{blank}"

    def test_etf_dash_flow_card_day_matches_daily_rows(self, page):
        """单日卡片必须等于接口最新交易日的真实净流入与份额变化（防止窗口切片错位）。"""
        _switch(page, "dashetf")
        page.locator('#v-dashetf [data-etf-dim="huijin"]').click()
        page.wait_for_selector("#v-dashetf [data-etf-flow-cards] .flow-card", timeout=20000)
        rows = page.evaluate("""async () => {
            const r = await fetch('/api/dashboard/etf-daily?months=0&view=total&dim=huijin');
            return (await r.json()).rows || [];
        }""")
        assert rows, "接口无逐日数据"
        latest = max(rows, key=lambda r: str(r["date"]))
        day = page.evaluate("""() => {
            const c = document.querySelector('#v-dashetf [data-flow-window="day"]');
            return {all: c.innerText.replace(/\\s+/g, ' ')};
        }""")
        # 卡片日期必须是接口最新交易日
        assert str(latest["date"])[:10] in day["all"], f"卡片日期不是最新交易日：{day['all']}"
        flat = day["all"].replace(",", "")

        def variants(v):
            s = f"{float(v):,.2f}".replace(",", "")
            return {s, s.rstrip("0").rstrip(".")}

        if latest.get("net") is not None:
            assert any(x in flat for x in variants(latest["net"])), \
                f"单日净流入不一致：接口={latest['net']} 卡={day['all']}"
        if latest.get("change") is not None:
            assert any(x in flat for x in variants(latest["change"])), \
                f"单日份额变化不一致：接口={latest['change']} 卡={day['all']}"

    def test_chart1_and_chart9_series(self, page):
        """图1为GDP、GDP同比；图9为进出口（出口额等月度系列含最新月份）。"""
        _switch(page, "dashmacro")
        chart = _chart(page, "gdp_trade")
        assert [s["name"] for s in chart["series"]] == ["GDP", "GDP同比"]
        gdp = next(s for s in chart["series"] if s["name"] == "GDP同比")
        assert gdp["data"]

        trade_chart = _chart(page, "import_export")
        assert LATEST_MONTH in trade_chart["categories"]
        trade = next(s for s in trade_chart["series"] if s["name"] == "进出口同比")
        pairs = dict(zip(trade_chart["categories"], trade["data"]))
        assert pairs[LATEST_MONTH] == pytest.approx(TRADE_YOY_LAST, abs=1e-4)
        assert page._js_errors == []

    def test_macro_new_prosperity_charts_render(self, page):
        """中国宏观图13–图17：产成品存货 / 规上工业增加值 / PMI / PMI剪刀差（双轴）/ 产能利用率。"""
        _switch(page, "dashmacro")
        _chart(page, "finished_inventory")
        out = page.evaluate("""() => {
          const read = id => {
            const dom = document.querySelector(`[data-chart-card="${id}"] .chart-box`);
            const ins = dom && echarts.getInstanceByDom(dom);
            if (!ins) return null;
            const o = ins.getOption();
            const s0 = (o.series || [])[0] || {};
            const ml = (s0.markLine || {}).data || [];
            return {
              title: (document.querySelector(`[data-chart-card="${id}"] h3`)?.textContent || '').trim(),
              yAxes: (o.yAxis || []).map(a => a.name),
              series: (o.series || []).map(s => ({
                name: s.name, type: s.type, showSymbol: s.showSymbol,
                points: (s.data || []).length,
                markY: ((s.markLine || {}).data || []).map(d => d.yAxis),
              })),
              s0MarkY: ml.map(d => d.yAxis),
            };
          };
          return {
            count: document.querySelectorAll('#v-dashmacro [data-chart-card]').length,
            inv: read('finished_inventory'),
            ia: read('industrial_value'),
            pmi: read('pmi'),
            scissors: read('pmi_scissors'),
            cap: read('capacity_utilization'),
          };
        }""")
        assert out["count"] == 17
        inv = out["inv"]
        assert inv["title"] == "图13：产成品存货同比"
        assert inv["yAxes"] == ["产成品存货同比 (%)"]
        assert [x["name"] for x in inv["series"]] == ["产成品存货同比"]
        assert inv["series"][0]["type"] == "line" and inv["series"][0]["points"] >= 2
        ia = out["ia"]
        assert ia["title"] == "图14：规上工业增加值"
        assert [x["name"] for x in ia["series"]] == ["规上工业增加值同比增长", "规上工业增加值累计增长"]
        assert all(x["points"] >= 2 for x in ia["series"])
        pmi = out["pmi"]
        assert pmi["title"] == "图15：PMI"
        assert [x["name"] for x in pmi["series"]] == ["综合PMI产出指数", "制造业PMI", "非制造业PMI"]
        assert pmi["s0MarkY"] == [50]  # 50 荣枯线挂在首条序列一次
        sc = out["scissors"]
        assert sc["title"] == "图16：PMI剪刀差"
        assert sc["yAxes"] == ["PMI 分项指数", "剪刀差 (百分点)"]
        assert [x["name"] for x in sc["series"]] == [
            "制造业新订单指数", "制造业产成品库存指数", "PMI剪刀差（新订单 − 产成品库存）"]
        assert sc["series"][2]["type"] == "bar"
        # 双轴参考线：50 线挂左轴首条序列、0 线挂右轴柱系列
        assert sc["series"][0]["markY"] == [50]
        assert sc["series"][2]["markY"] == [0]
        cap = out["cap"]
        assert cap["title"] == "图17：工业产能利用率累计值"
        assert [x["name"] for x in cap["series"]] == ["工业产能利用率累计值"]
        assert cap["series"][0]["showSymbol"] is True
        assert page._js_errors == []

    def test_macro_all_charts_show_latest_kpi_badge(self, page):
        """中国宏观看板 17 张图标题栏均展示「最新」徽标（样例口径：1 位小数、% 紧贴数值、其它单位留空格），
        取当前所选时间区间内各序列最后一个有效值；非中国宏观图不加该徽标。"""
        _switch(page, "dashmacro")
        _chart(page, "finished_inventory")
        out = page.evaluate("""() => {
          const cards = [...document.querySelectorAll('#v-dashmacro [data-chart-card]')];
          const res = {};
          cards.forEach(card => {
            const id = card.getAttribute('data-chart-card');
            const kpi = card.querySelector('.macro-kpi');
            res[id] = {
              text: kpi ? kpi.textContent.replace(/\\s+/g, ' ').trim() : '',
              html: kpi ? kpi.innerHTML : '',
            };
          });
          res.__count = cards.length;
          res.__nonMacro = macroKpiHtml({id:'us_gdp', title:'图1：美国GDP季调环比',
            series:[{name:'美国GDP季调环比', data:[['2026-09', 3.2]]}]});
          res.__demo = macroKpiHtml({
            id:'industrial_value', title:'图14：规上工业增加值',
            series:[
              {name:'规上工业增加值同比增长', data:[['2026-10', 5.1], ['2026-11', 4.6]]},
              {name:'规上工业增加值累计增长', data:[['2026-10', 5.3], ['2026-11', 5.2]]},
            ],
          });
          return res;
        }""")
        assert out["__count"] == 17
        assert out["__nonMacro"] == ""
        assert out["__demo"].startswith('<span class="macro-kpi"')
        assert '>最新 同比 <b>4.6%</b> · 累计 <b>5.2%</b></span>' in out["__demo"]
        assert len([k for k in out if not k.startswith("__")]) == 17
        for cid, item in out.items():
            if cid.startswith("__"):
                continue
            assert item["text"].startswith("最新 "), (cid, item)
            assert item["text"] != "最新 ", (cid, item)
        assert out["finished_inventory"]["html"] == "最新 <b>11.0%</b>（2026-10）"
        assert out["industrial_value"]["text"].startswith("最新 同比 6.0% · 累计 6.")
        assert out["pmi"]["text"].startswith("最新 综合 51.0 · 制造业 49.")
        assert out["pmi_scissors"]["html"].startswith("最新 剪刀差 <b>")
        assert "新订单 51.0 − 库存 49.1" in out["pmi_scissors"]["text"]
        assert out["capacity_utilization"]["html"] == "最新 <b>74.6%</b>（2026Q4）"
        assert out["fai_investment"]["html"] == "最新 <b>-4.0%</b>"
        assert out["gdp_trade"]["html"] == "最新 GDP <b>107.1 万亿元</b> · 同比 <b>4.6%</b>"
        assert page._js_errors == []

    def test_macro_fai_investment_chart_zero_warning_line(self, page):
        """中国宏观新增图3固定资产投资额：图序顺延、单轴自适应非 0 起点、0 轴红色警戒线。"""
        _switch(page, "dashmacro")
        _chart(page, "fai_investment")
        info = page.evaluate("""() => {
          const cards = [...document.querySelectorAll('#v-dashmacro [data-chart-card]')];
          const ids = cards.map(c => c.dataset.chartCard);
          const titles = cards.map(c => (c.querySelector('h3')?.textContent || '').trim());
          const dom = document.querySelector('[data-chart-card="fai_investment"] .chart-box');
          const inst = echarts.getInstanceByDom(dom);
          const opt = inst.getOption();
          const extent = inst.getModel().getComponent('yAxis', 0).axis.scale.getExtent();
          const series = (opt.series || [])[0] || {};
          const marks = ((series.markLine || {}).data || []).map(d => ({
            y: d.yAxis, color: d.lineStyle && d.lineStyle.color,
            label: d.label && d.label.formatter,
          }));
          return {
            count: cards.length, ids, titles,
            seriesName: series.name, seriesType: series.type,
            data: (series.data || []).length,
            yName: (opt.yAxis || [])[0]?.name,
            yScale: (opt.yAxis || [])[0]?.scale === true,
            yMin: extent[0], yMax: extent[1],
            marks,
            canvas: !!dom.querySelector('canvas'),
          };
        }""")
        assert info["count"] == 17
        assert info["ids"][:4] == ["gdp_trade", "import_export", "fai_investment", "price"]
        assert info["titles"][2] == "图3：固定资产投资额"
        assert info["titles"][3].startswith("图4：")
        assert info["titles"][10].startswith("图11：")
        assert info["titles"][11].startswith("图12：")
        assert info["titles"][15].startswith("图16：")
        assert info["titles"][16].startswith("图17：")
        assert info["seriesName"] == "固定资产投资额累计增长"
        assert info["seriesType"] == "line" and info["data"] >= 2
        assert info["yName"] == "累计增长 (%)"
        assert info["yScale"] is True
        # 自适应轴：下限低于数据最小值且非 0 起点
        assert info["yMin"] < -4.0
        # 0 轴红色虚线警戒线（只在首条序列上画一次）
        assert info["marks"] == [{"y": 0, "color": "#e5484d", "label": "0 警戒线"}]
        assert info["canvas"] is True
        # 全负区间：上限抬到 0 以保证 0 警戒线可见，下限仍非 0 起点并在最小值下方留白
        neg = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:600px;height:300px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'fai_investment', adaptive_axis:true,
            mark_lines:[{y:0, label:'0 警戒线', color:'#e5484d', text_color:'#f87171'}],
            y_axes:[{name:'累计增长 (%)', position:'left'}],
            series:[{name:'固定资产投资额累计增长', type:'line', y_axis_index:0,
                     data:[['2026-06',-5.7],['2026-09',-7.2],['2026-11',-8.9]]}],
          };
          const ins = renderChartNode(node, chart, 0, {fullRange:true, group:'macro'});
          const ext = ins.getModel().getComponent('yAxis', 0).axis.scale.getExtent();
          const texts = ins.getZr().storage.getDisplayList()
            .map(el => el.style && el.style.text).filter(Boolean);
          ins.dispose(); node.remove();
          return {min: ext[0], max: ext[1], labels: texts.filter(t => String(t).includes('警戒线'))};
        }""")
        assert neg["max"] == 0
        assert neg["min"] < -8.9
        assert neg["labels"] == ["0 警戒线"]
        assert page._js_errors == []

    def test_dashboard_default_range_last_year_not_full_load(self, page):
        """首屏补齐数据重渲染后，默认区间仍是近一年，并显式回传起始日期，不退化成全量加载。

        分组切流后宏观走 /api/dashboard/macro，日期参数由 macro_start 改为 start。
        """
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url)
                if "/api/dashboard/macro?" in r.url else None)
        page.wait_for_function("() => window.__APP_DATA_READY === true", timeout=20000)
        page.locator('.mod[data-mod="dashboard"]').click()
        with page.expect_response(lambda r: "/api/dashboard/macro" in r.url, timeout=30000):
            page.locator('.fn[data-view="dashmacro"]').click()
        page.wait_for_timeout(300)

        state = page.evaluate("""() => ({
          start: document.querySelector('#v-dashmacro [data-range-start]')?.value || '',
          end: document.querySelector('#v-dashmacro [data-range-end]')?.value || '',
          activeMonths: document.querySelector('#v-dashmacro .seg-btn.active[data-months]')?.dataset.months,
          expectedStart: shiftMonth(State.LAST, -36),
          last: State.LAST
        })""")
        assert state["start"] == state["expectedStart"]
        assert state["end"] == state["last"]
        assert state["activeMonths"] == "36"
        assert reqs
        assert "months=36" in reqs[-1]
        assert "start=" + state["start"] in reqs[-1]
        assert "macro_start=" not in reqs[-1]
        assert page._js_errors == []

    def test_dashboard_date_range_filter_updates_chart1(self, page):
        """看板日期区间真实回传后端并重绘图1。"""
        _switch(page, "dashmacro")
        view = page.locator("#v-dashmacro")
        view.locator("[data-range-start]").fill("2026-08-01")
        view.locator("[data-range-end]").fill("2026-10-31")
        view.locator("[data-range-end]").dispatch_event("change")
        page.wait_for_timeout(700)

        chart = _chart(page, "gdp_trade")
        assert chart["categories"]
        assert min(chart["categories"]) >= "2026-08"
        assert chart["categories"] == ["2026-09"]  # GDP 为季度序列，区间内仅 2026-09 季末点
        trade_chart = _chart(page, "import_export")
        assert LATEST_MONTH in trade_chart["categories"]  # 月度进出口含最新月份
        assert page._js_errors == []

    def test_trade_market_chart_uses_linked_scroll_and_wan_yi(self, page):
        """交易图1为上下双轴联动滚动，成交额按万亿元两位小数展示。"""
        _switch(page, "dashtrade")
        _chart(page, "trade_market")
        detail = page.evaluate(
            """id => {
              const card = document.querySelector(`[data-chart-card="${id}"]`);
              const dom = card.querySelector('.chart-box');
              const opt = echarts.getInstanceByDom(dom).getOption();
              return {
                xAxisCount: (opt.xAxis || []).length,
                dataZoomCount: (opt.dataZoom || []).length,
                zoomAxes: (opt.dataZoom || []).map(z => z.xAxisIndex),
                linked: (Array.isArray(opt.axisPointer) ? opt.axisPointer : [opt.axisPointer])
                  .some(p => p && p.link && p.link.length),
                amountAxis: (opt.yAxis || [])[0] && (opt.yAxis || [])[0].name,
                amountValues: ((opt.series || [])[0] || {}).data || [],
                markLines: (opt.series || [])
                  .filter(s => /集中度/.test(s.name || ''))
                  .flatMap(s => ((s.markLine || {}).data || []).map(d => ({
                    y: d.yAxis, color: d.lineStyle && d.lineStyle.color,
                  }))),
                chartHeight: dom.getBoundingClientRect().height,
                tmTall: dom.classList.contains('tm-tall'),
              };
            }""",
            arg="trade_market",
        )
        assert detail["xAxisCount"] == 2
        assert detail["dataZoomCount"] == 2
        assert detail["zoomAxes"] == [[0, 1], [0, 1]]
        assert detail["linked"] is True
        assert "万亿元" in detail["amountAxis"]
        assert all(v is None or round(float(v), 2) == float(v) for v in detail["amountValues"])
        # 40% 分界 + 50% 红色警戒线
        marks = {m["y"]: m["color"] for m in detail["markLines"]}
        assert 40 in marks and 50 in marks
        assert marks[50].lower() == "#e5484d"
        assert detail["tmTall"] is True
        assert detail["chartHeight"] >= 500
        assert page._js_errors == []

    def test_trade_market_concentration_axis_non_zero_with_bottom_padding(self, page):
        """图1 集中度右轴：非 0 起点自适应，且在最小值下方预留空间不贴横轴；成交额左轴不变。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:800px;height:560px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'trade_market', layout:'trade_market_split',
            y_axes:[{name:'成交额 (万亿元)',position:'left'},
                    {name:'集中度 (%)',position:'right'},
                    {name:'涨跌家数 (家)',position:'left'}],
            series:[
              {name:'全A成交额',type:'bar',y_axis_index:0,data:[['2026-11-20',1.8],['2026-11-21',1.9]]},
              {name:'成交额20日均线',type:'line',y_axis_index:0,data:[['2026-11-20',1.7],['2026-11-21',1.75]]},
              {name:'成交集中度(前5%)',type:'line',y_axis_index:1,data:[['2026-11-20',45.2],['2026-11-21',42.6]]},
              {name:'上涨家数',type:'line',y_axis_index:2,data:[['2026-11-20',2000],['2026-11-21',1800]]},
            ],
          };
          const ins = renderTradeMarketSplitNode(node, chart, 6);
          const opt = ins.getOption();
          const y = opt.yAxis || [];
          const conc = y[1] || {};
          const amount = y[0] || {};
          const res = {
            concScale: conc.scale === true,
            concMin: typeof conc.min === 'function' ? conc.min({min:42.6, max:45.2}) : conc.min,
            concMinFlat: typeof conc.min === 'function' ? conc.min({min:45, max:45}) : conc.min,
            amountScale: amount.scale === true,
            amountMin: typeof amount.min === 'function' ? amount.min({min:1.7, max:1.9}) : (amount.min ?? null),
            span: 45.2 - 42.6,
          };
          node.remove();
          return res;
        }""")
        assert out["concScale"] is True
        # 非 0 起点：min 位于数据最小值下方，并预留约 12% 区间高度的留白
        assert out["concMin"] < 42.6
        gap = 42.6 - out["concMin"]
        assert out["span"] * 0.12 - 0.01 <= gap <= out["span"] * 0.12 + 0.01, out
        # 平直数据（min==max）仍有留白，不贴横轴
        assert out["concMinFlat"] < 45, out
        # 成交额左轴保持默认配置，不做自适应/留白改动
        assert out["amountScale"] is False
        assert out["amountMin"] is None
        assert page._js_errors == []

    def test_trade_market_ma20_line_style(self, page):
        """图1成交额20日均线：上图左轴、金色加粗线压在柱状图之上。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:800px;height:560px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'trade_market', layout:'trade_market_split',
            y_axes:[{name:'成交额 (万亿元)',position:'left'},
                    {name:'集中度 (%)',position:'right'},
                    {name:'涨跌家数 (家)',position:'left'}],
            series:[
              {name:'全A成交额',type:'bar',y_axis_index:0,data:[['2026-11-20',1.8],['2026-11-21',1.9]]},
              {name:'成交额20日均线',type:'line',y_axis_index:0,data:[['2026-11-20',1.7],['2026-11-21',1.75]]},
              {name:'成交集中度(前5%)',type:'line',y_axis_index:1,data:[['2026-11-20',45]]},
              {name:'上涨家数',type:'line',y_axis_index:2,data:[['2026-11-20',2000]]},
            ],
          };
          const ins = renderTradeMarketSplitNode(node, chart, 6);
          const opts = ins.getOption();
          const s = (opts.series||[]).find(x=>x.name==='成交额20日均线');
          const res = s ? {
            found:true, type:s.type, yAxisIndex:s.yAxisIndex, xAxisIndex:s.xAxisIndex,
            color:s.lineStyle&&s.lineStyle.color, width:s.lineStyle&&s.lineStyle.width,
            z:s.z, zLevel:s.zLevel,
          } : {found:false};
          node.remove();
          return res;
        }""")
        assert out["found"] is True
        assert out["type"] == "line"
        assert out["yAxisIndex"] == 0 and out["xAxisIndex"] == 0  # 上图左轴，与成交额同轴
        assert out["color"].lower() == "#f0a500"
        assert out["width"] >= 2
        assert out["z"] >= 5  # 压在柱状图之上
        assert page._js_errors == []

    def test_trade_etf_chart_extrema_markers(self, page):
        """交易各图与 ETF 叠加指数区间极值：markPoint 配置 + graphic 实际标签。"""
        out = page.evaluate("""() => {
          const make = (w=800, h=600) => {
            const node = document.createElement('div');
            node.style.cssText = `width:${w}px;height:${h}px;position:fixed;left:-9999px;top:0`;
            document.body.appendChild(node); return node;
          };
          const markOf = (ins, name) => {
            const s = (ins.getOption().series || []).find(x => x.name === name) || {};
            const mp = s.markPoint || {};
            return {
              type: s.type,
              pts: (mp.data || []).map(d => ({name:d.name, coord:d.coord,
                formatter:d.label && d.label.formatter})),
            };
          };
          const labels = ins => ins.getZr().storage.getDisplayList()
            .map(el => el.style && el.style.text)
            .filter(t => t && (String(t).startsWith('最高 ') || String(t).startsWith('最低 ')));
          const res = {};
          // 图2 两融核心指标：两融余额、融资买入额占比
          {
            const node = make();
            const chart = {
              id:'trade_margin', layout:'trade_margin_split',
              series:[
                {name:'两融余额', type:'line', y_axis_index:0,
                 data:[['2026-11-10',18000],['2026-11-11',18500],['2026-11-12',18100]]},
                {name:'参与交易投资者数', type:'line', y_axis_index:2,
                 data:[['2026-11-10',520],['2026-11-11',540],['2026-11-12',530]]},
                {name:'平均维持担保比例', type:'line', y_axis_index:1,
                 data:[['2026-11-10',270],['2026-11-11',280],['2026-11-12',275]]},
                {name:'融资买入额占比', type:'line', y_axis_index:3,
                 data:[['2026-11-10',8.1],['2026-11-11',9.3],['2026-11-12',8.5]]},
              ],
            };
            const ins = renderMarginSplitNode(node, chart, 0);
            res.margin = {bal: markOf(ins, '两融余额'), ratio: markOf(ins, '融资买入额占比'),
                          other: markOf(ins, '参与交易投资者数'), labels: labels(ins)};
            ins.dispose(); node.remove();
          }
          // 图1 市场成交与集中度：全A成交额
          {
            const node = make();
            const chart = {
              id:'trade_market', layout:'trade_market_split',
              series:[
                {name:'全A成交额', type:'bar', y_axis_index:0,
                 data:[['2026-11-10',1.62],['2026-11-11',1.85],['2026-11-12',1.70],['2026-11-13',1.55]]},
                {name:'成交额20日均线', type:'line', y_axis_index:0,
                 data:[['2026-11-10',1.60],['2026-11-11',1.68],['2026-11-12',1.66],['2026-11-13',1.64]]},
                {name:'成交集中度(前5%)', type:'line', y_axis_index:1,
                 data:[['2026-11-10',45],['2026-11-11',44],['2026-11-12',43],['2026-11-13',42]]},
                {name:'上涨家数', type:'line', y_axis_index:2,
                 data:[['2026-11-10',2200],['2026-11-11',1800],['2026-11-12',2000],['2026-11-13',1500]]},
              ],
            };
            const ins = renderTradeMarketSplitNode(node, chart, 0);
            res.market = {amount: markOf(ins, '全A成交额'), labels: labels(ins)};
            ins.dispose(); node.remove();
          }
          // 图3 两融资金流：融资买入额
          {
            const node = make();
            const chart = {
              id:'trade_margin_flow', layout:'default', zoom:true,
              y_axes:[{name:'当日新增 (亿元)', position:'left'},
                      {name:'融资买入额 (亿元)', position:'right'}],
              series:[
                {name:'当日新增两融余额', type:'bar', y_axis_index:0,
                 data:[['2026-11-10',50],['2026-11-11',-30],['2026-11-12',20]]},
                {name:'融资买入额', type:'line', y_axis_index:1,
                 data:[['2026-11-10',1700],['2026-11-11',1850],['2026-11-12',1600]]},
              ],
            };
            const ins = renderChartNode(node, chart, 0, {fullRange:true});
            res.flow = {buy: markOf(ins, '融资买入额'), labels: labels(ins)};
            ins.dispose(); node.remove();
          }
          // 图4 融资保证金比例与融资余额占流通市值比：只标后者
          {
            const node = make();
            const chart = {
              id:'trade_margin_aux', zoom:true,
              y_axes:[{name:'融资保证金比例 (%)', position:'left'},
                      {name:'融资余额占流通市值比 (%)', position:'right'}],
              series:[
                {name:'融资保证金比例', type:'line', y_axis_index:0,
                 data:[['2026-11-10',100],['2026-11-11',80],['2026-11-12',100]]},
                {name:'融资余额占流通市值比', type:'line', y_axis_index:1,
                 data:[['2026-11-10',2.3],['2026-11-11',2.6],['2026-11-12',2.2]]},
              ],
            };
            const ins = renderChartNode(node, chart, 0, {fullRange:true});
            res.aux = {ratio: markOf(ins, '融资余额占流通市值比'),
                       margin: markOf(ins, '融资保证金比例'), labels: labels(ins)};
            ins.dispose(); node.remove();
          }
          // ETF 汇金 / 黄金 / 宽基叠加指数：只标首条叠加线，黄金不标美元指数
          {
            const node = make(760, 420);
            const chart = {
              id:'etf_gold', layout:'etf_overlay',
              overlays:[
                {code:'990001', name:'COMEX黄金 (美元/盎司)', unit:'美元/盎司',
                 data:[['2026-11-19',3800.0],['2026-11-20',3860.0],['2026-11-21',3760.0]]},
                {code:'990002', name:'美元指数 (点)', unit:'点',
                 data:[['2026-11-19',106.2],['2026-11-20',107.0],['2026-11-21',105.8]]},
              ],
              series:[
                {name:'黄金·流通份额变化', type:'bar', data:[['2026-11-19',-0.5],['2026-11-20',2.0],['2026-11-21',1.0]]},
                {name:'黄金·申赎净流入', type:'bar', y_axis_index:1,
                 data:[['2026-11-19',-1.5],['2026-11-20',14.0],['2026-11-21',5.0]]},
              ],
              y_axes:[{name:'份额变化 (亿份)', position:'left'},{name:'申赎净流入 (亿元)', position:'right'}],
            };
            const ins = renderEtfChartNode(node, chart, null);
            res.etf = {gold: markOf(ins, 'COMEX黄金 (美元/盎司)'),
                       usd: markOf(ins, '美元指数 (点)'),
                       share: markOf(ins, '黄金·流通份额变化'), labels: labels(ins)};
            ins.dispose(); node.remove();
          }
          // 宽基合计图（share_on_index：份额叠到上格与指数分列左右轴）
          {
            const node = make(760, 420);
            const chart = {
              id:'etf_hs300_stock', layout:'etf_overlay', share_on_index:true,
              overlays:[{code:'000300', name:'沪深300指数 (点)', unit:'点',
                data:[['2026-11-19',3900.0],['2026-11-20',3980.0],['2026-11-21',3920.0]]}],
              series:[
                {name:'合计流通份额(亿份)', type:'line', y_axis_index:0,
                 data:[['2026-11-19',1200.0],['2026-11-20',1210.0],['2026-11-21',1205.0]]},
                {name:'合计申赎净流入(亿元)', type:'line', y_axis_index:1,
                 data:[['2026-11-19',2.0],['2026-11-20',8.0],['2026-11-21',-3.0]]},
              ],
              y_axes:[{name:'流通份额 (亿份)', position:'left'},
                      {name:'申赎净流入 (亿元)', position:'right'}],
            };
            const ins = renderEtfChartNode(node, chart, null);
            res.broad = {idx: markOf(ins, '沪深300指数 (点)'),
                         share: markOf(ins, '合计流通份额(亿份)'), labels: labels(ins)};
            ins.dispose(); node.remove();
          }
          return res;
        }""")
        # 图2：两融余额 / 融资买入额占比各自 2 个极值点，其它序列不标
        assert out["margin"]["bal"]["pts"] == [
            {"name": "最高", "coord": ["2026-11-11", 18500], "formatter": "最高 18500亿"},
            {"name": "最低", "coord": ["2026-11-10", 18000], "formatter": "最低 18000亿"},
        ], out["margin"]
        assert out["margin"]["ratio"]["pts"] == [
            {"name": "最高", "coord": ["2026-11-11", 9.3], "formatter": "最高 9.3%"},
            {"name": "最低", "coord": ["2026-11-10", 8.1], "formatter": "最低 8.1%"},
        ], out["margin"]
        assert out["margin"]["other"]["pts"] == []
        assert "最高 18500亿" in out["margin"]["labels"]
        assert "最低 8.1%" in out["margin"]["labels"]

        # 图1：全A成交额（万亿元）区间最高/最低
        assert out["market"]["amount"]["pts"] == [
            {"name": "最高", "coord": ["2026-11-11", 1.85], "formatter": "最高 1.85万亿"},
            {"name": "最低", "coord": ["2026-11-13", 1.55], "formatter": "最低 1.55万亿"},
        ], out["market"]
        assert "最高 1.85万亿" in out["market"]["labels"]
        assert "最低 1.55万亿" in out["market"]["labels"]

        # 图3：只标融资买入额，不标当日新增两融余额
        assert [p["formatter"] for p in out["flow"]["buy"]["pts"]] == ["最高 1850亿", "最低 1600亿"]
        assert out["flow"]["labels"] == ["最高 1850亿", "最低 1600亿"] or set(out["flow"]["labels"]) == {"最高 1850亿", "最低 1600亿"}

        # 图4：只标融资余额占流通市值比
        assert [p["formatter"] for p in out["aux"]["ratio"]["pts"]] == ["最高 2.6%", "最低 2.2%"]
        assert out["aux"]["margin"]["pts"] == []
        assert set(out["aux"]["labels"]) == {"最高 2.6%", "最低 2.2%"}

        # ETF 叠加：只标首条叠加线（COMEX黄金），美元指数与份额/净流入柱不标
        assert [p["formatter"] for p in out["etf"]["gold"]["pts"]] == ["最高 3,860", "最低 3,760"]
        assert out["etf"]["usd"]["pts"] == []
        assert out["etf"]["share"]["pts"] == []
        assert "最高 3,860" in out["etf"]["labels"]
        assert "最低 3,760" in out["etf"]["labels"]
        # 宽基合计图分支同样只标叠加指数
        assert [p["formatter"] for p in out["broad"]["idx"]["pts"]] == ["最高 3,980", "最低 3,900"]
        assert out["broad"]["share"]["pts"] == []
        assert set(out["broad"]["labels"]) == {"最高 3,980", "最低 3,900"}
        assert page._js_errors == []

    def test_futures_basis_bar_and_axis_padding(self, page):
        """股指期货基差改柱状图；基差右轴自适应、非 0 起点、最小值下方留白。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:800px;height:600px;position:fixed;left:-9999px;top:0';
          document.body.appendChild(node);
          const dates = ['2026-11-10','2026-11-11','2026-11-12'];
          const mk = (name, yi, vals) => ({
            name, type:'line', y_axis_index:yi,
            data:dates.map((d, i) => [d, vals[i]]),
          });
          const chart = {
            id:'futures_IF', layout:'trade_futures_split',
            y_axes:[{name:'多 / 空单量 (手)',position:'left'},
                    {name:'净仓位 (手)',position:'right'},
                    {name:'期指结算价 / 基准指数 (点)',position:'left'},
                    {name:'基差 (点)',position:'right'}],
            mark_lines:[{y:0,label:'0 分界线',color:'#e0a100',text_color:'#a87900'}],
            series:[mk('多单量',0,[30000,30100,30200]), mk('空单量',0,[28000,28100,28200]),
                    mk('净仓位',1,[2000,2100,2200]), mk('期指结算价',2,[4000,4010,4020]),
                    mk('基准指数',2,[4020,4055,4038]), mk('基差',3,[20,35,18])],
          };
          const ins = renderTradeFuturesSplitNode(node, chart, 0);
          const opt = ins.getOption();
          const basis = (opt.series || []).find(s => s.name === '基差') || {};
          const axis = (opt.yAxis || [])[3] || {};
          const prices = (opt.series || []).find(s => s.name === '期指结算价') || {};
          const res = {
            basisType: basis.type,
            basisBarWidth: basis.barMaxWidth,
            axisScale: axis.scale === true,
            minPos: typeof axis.min === 'function' ? axis.min({min:18, max:35}) : axis.min,
            minNeg: typeof axis.min === 'function' ? axis.min({min:-5, max:10}) : axis.min,
            priceType: prices.type,
            markLine: (basis.markLine && basis.markLine.data || []).map(d => d.yAxis),
          };
          ins.dispose(); node.remove();
          return res;
        }""")
        assert out["basisType"] == "bar"
        assert out["priceType"] == "line"
        assert out["basisBarWidth"] == 12
        assert out["axisScale"] is True
        # 全正区间：最小值下方 12% 区间高度留白，但仍为非 0 起点
        assert out["minPos"] == pytest.approx(18 - (35 - 18) * 0.12, abs=0.01)
        assert out["minPos"] > 0
        # 含负值区间：同样在最小值下方留白
        assert out["minNeg"] == pytest.approx(-5 - 15 * 0.12, abs=0.01)
        assert out["markLine"] == [0]
        assert page._js_errors == []

    def test_gdp_right_axis_adaptive_nonzero_with_padding(self, page):
        """宏观图1 GDP：右轴 GDP 同比自适应（可非 0 起点、最小值下方留白），左轴柱保持 0 基线。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:800px;height:420px;position:fixed;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'gdp_trade',
            y_axes:[{name:'GDP (万亿元)', position:'left'},
                    {name:'GDP同比 (%)', position:'right'}],
            adaptive_axis:[1],
            series:[
              {name:'GDP', type:'bar', y_axis_index:0,
               data:[['2026-06', 69.0], ['2026-09', 107.1]]},
              {name:'GDP同比', type:'line', y_axis_index:1,
               data:[['2026-06', 4.7], ['2026-09', 4.6]]},
            ],
          };
          const ins = renderChartNode(node, chart, 0, {fullRange:true, group:'macro'});
          const y = ins.getOption().yAxis || [];
          const res = {
            leftScale: y[0].scale === true,
            rightScale: y[1].scale === true,
            rightMin: typeof y[1].min === 'function' ? y[1].min({min:4.6, max:5.4}) : y[1].min,
            leftMin: typeof y[0].min === 'function' ? 'fn' : (y[0].min ?? null),
          };
          ins.dispose(); node.remove();
          return res;
        }""")
        assert out["leftScale"] is False and out["leftMin"] is None
        assert out["rightScale"] is True
        assert out["rightMin"] == pytest.approx(4.6 - 0.8 * 0.12, abs=0.01)
        assert out["rightMin"] > 0
        assert page._js_errors == []

    def test_etf_tag_config_modal_multi_select(self, page):
        """ETF 配置：无重复 chips 行；配置弹窗多选取代旧的编辑标签。"""
        _switch(page, "etfcfg")
        # 旧的重复 chips 行已删除
        assert page.locator('#v-etfcfg [data-chips="etf"]').count() == 0
        # 每行都有「配置标签」入口（行数随种子标的数变化，这里按表格行数对齐）
        edit_btns = page.locator('#v-etfcfg [data-act="etf-tag-edit"]')
        rows_n = page.locator('#v-etfcfg tbody tr').count()
        assert rows_n >= 3 and edit_btns.count() == rows_n

        edit_btns.first.click()
        page.wait_for_selector('#modalRoot .etf-tag-picker input[type="checkbox"]')
        opts = page.locator('#modalRoot .etf-tag-picker input[type="checkbox"]')
        values = opts.evaluate_all("els => els.map(e => e.value)")
        assert values == ["汇金", "上证50", "沪深300", "中证500", "中证1000", "科创50", "创业板", "黄金", "宽基"]
        # 多选：保留已勾选的汇金，再勾沪深300
        page.locator('#modalRoot .etf-tag-picker input[value="沪深300"]').check()
        page.locator('#modalRoot [data-act="modal-ok"]').click()
        # 保存是异步的（PUT 后重新拉列表再重绘表格），固定等 600ms 在慢机器上不够。
        # 改成轮询首行标签列，出现两个标签才继续。
        page.wait_for_function(
            """() => {
                const tr = document.querySelector('#v-etfcfg tbody tr');
                if (!tr || !tr.children[2]) return false;
                const t = tr.children[2].innerText;
                return t.includes('汇金') && t.includes('沪深300');
            }""",
            timeout=15000)

        first_row_tags = page.locator('#v-etfcfg tbody tr').first.locator("td").nth(2).inner_text()
        assert "汇金" in first_row_tags and "沪深300" in first_row_tags
        assert page._js_errors == []

    def test_etf_add_modal_persists_all_fields(self, page):
        """新增 ETF 弹窗一次填齐代码/名称/标签/上市日期并写入表格。"""
        _switch(page, "etfcfg")
        before = page.locator('#v-etfcfg tbody tr').count()
        page.locator('#v-etfcfg [data-act="etf-add"]').click()
        page.wait_for_selector('#modalRoot .etf-add-form')
        page.locator('#modalRoot [data-add-code]').fill("159300")
        page.locator('#modalRoot [data-add-name]').fill("沪深300ETF测试")
        page.locator('#modalRoot [data-add-listing]').fill("2024-05-10")
        page.locator('#modalRoot .etf-tag-picker input[value="沪深300"]').check()
        page.locator('#modalRoot .etf-tag-picker input[value="汇金"]').check()
        page.locator('#modalRoot [data-act="modal-ok"]').click()
        page.wait_for_timeout(700)

        rows = page.locator('#v-etfcfg tbody tr')
        assert rows.count() == before + 1
        added = rows.last
        cells = [added.locator("td").nth(i).inner_text() for i in range(4)]
        assert cells[0] == "159300"
        assert cells[1] == "沪深300ETF测试"
        assert "汇金" in cells[2] and "沪深300" in cells[2]
        assert cells[3] == "2024-05-10"
        assert page._js_errors == []

    def test_macro_config_add_uses_modal_form(self, page):
        """宏观指标配置：新增改为弹窗表单填写。"""
        _switch(page, "maccfg")
        before = page.locator('#v-maccfg tbody tr').count()
        # 旧的 inline 输入已移除，改为按钮
        assert page.locator('#v-maccfg [data-macro-code]').count() == 0
        page.locator('#v-maccfg [data-act="macro-add"]').click()
        page.wait_for_selector('#modalRoot .etf-add-form')
        page.locator('#modalRoot [data-m-code]').fill("TEST_YOY")
        page.locator('#modalRoot [data-m-name]').fill("测试同比")
        page.locator('#modalRoot [data-m-cat]').fill("测试类")
        page.locator('#modalRoot [data-m-src]').fill("手工")
        page.locator('#modalRoot [data-m-freq]').fill("月")
        page.locator('#modalRoot [data-act="modal-ok"]').click()
        page.wait_for_timeout(400)
        rows = page.locator('#v-maccfg tbody tr')
        assert rows.count() == before + 1
        added = rows.last.inner_text()
        assert "TEST_YOY" in added and "测试同比" in added
        assert page._js_errors == []

    def test_index_config_chips_removed_and_modal_add(self, page):
        """指数配置：删除 chips 行，新增改为弹窗表单。"""
        _switch(page, "idxcfg")
        assert page.locator('#v-idxcfg [data-chips="idx"]').count() == 0
        before = page.locator('#v-idxcfg tbody tr').count()
        page.locator('#v-idxcfg [data-act="idx-add"]').click()
        page.wait_for_selector('#modalRoot .etf-add-form')
        # 用预设下拉快速填充
        page.locator('#modalRoot [data-idx-preset]').select_option("000688|科创50")
        preset_code = page.locator('#modalRoot [data-i-code]').input_value()
        assert preset_code == "000688"
        page.locator('#modalRoot [data-act="modal-ok"]').click()
        page.wait_for_timeout(600)
        rows = page.locator('#v-idxcfg tbody tr')
        assert rows.count() == before + 1
        assert any("000688" in t for t in rows.all_inner_texts())
        assert page._js_errors == []

    def test_index_config_adds_unknown_ashare_index(self, page):
        """新增目录外 A 股指数（深证100 399330）：不再被目录白名单拦掉。"""
        _switch(page, "idxcfg")
        before = page.locator('#v-idxcfg tbody tr').count()
        page.locator('#v-idxcfg [data-act="idx-add"]').click()
        page.wait_for_selector('#modalRoot .etf-add-form')
        page.locator('#modalRoot [data-i-code]').fill("399330")
        page.locator('#modalRoot [data-i-name]').fill("深证100")
        page.locator('#modalRoot [data-act="modal-ok"]').click()
        page.wait_for_timeout(900)
        rows = page.locator('#v-idxcfg tbody tr')
        assert rows.count() == before + 1
        assert any("399330" in t and "深证100" in t for t in rows.all_inner_texts())
        assert page._js_errors == []

    def test_etf_config_pagination_and_query(self, page):
        """ETF 配置：分页展示 + 代码/名称关键字与标签多条件查询。"""
        page.evaluate("() => { State.ETF_CFG_STATE.keyword=''; State.ETF_CFG_STATE.tag=''; State.ETF_CFG_STATE.page=1; }")
        _switch(page, "etfcfg")
        page.wait_for_selector('#v-etfcfg [data-etfcfg-table] tbody tr')
        # 采集区间展示来自 /api/schedule-windows，不再显示配置里的旧日期
        window_text = page.locator("#v-etfcfg [data-etf-window]").inner_text().strip()
        expected = page.evaluate("() => `${State.SCHED_WINDOWS.etf.start} ~ ${State.SCHED_WINDOWS.etf.end}`")
        assert window_text == expected
        total = page.evaluate("(State.ETF_CFG.items||[]).length")
        # 默认展示：size=10 时全部标的在一页内
        assert page.locator('#v-etfcfg [data-etfcfg-table] tbody tr').count() == min(total, 10)
        assert page.locator('#v-etfcfg [data-etfcfg-pager] [data-pager]').count() == 1
        # 关键字查询：510050
        page.locator('#v-etfcfg [data-etfcfg-kw]').fill("510050")
        page.locator('#v-etfcfg [data-act="etfcfg-filter"]').click()
        # 筛选是异步重绘，固定等 200ms 在 CI runner 上不够（读到旧的 3 行）。
        # 轮询到 1 行再断言，既不改变断言强度也不靠猜睡眠时长。
        page.wait_for_function(
            "() => document.querySelectorAll('#v-etfcfg [data-etfcfg-table] tbody tr').length === 1",
            timeout=15000)
        rows = page.locator('#v-etfcfg [data-etfcfg-table] tbody tr')
        assert rows.count() == 1
        assert "510050" in rows.first.inner_text()
        # 重置后按标签「黄金」查询（159915 为黄金）
        page.locator('#v-etfcfg [data-act="etfcfg-reset"]').click()
        page.locator('#v-etfcfg [data-etfcfg-tag]').select_option("黄金")
        page.locator('#v-etfcfg [data-act="etfcfg-filter"]').click()
        page.wait_for_function(
            "() => document.querySelectorAll('#v-etfcfg [data-etfcfg-table] tbody tr').length === 1",
            timeout=15000)
        rows = page.locator('#v-etfcfg [data-etfcfg-table] tbody tr')
        assert rows.count() == 1
        assert "159915" in rows.first.inner_text()
        assert page._js_errors == []

    def test_preview_filter_applies_code_and_date(self, page):
        """数据预览筛选按代码/日期重载表格。"""
        _switch(page, "prev-macro")
        page.wait_for_selector('#v-prev-macro [data-preview-table="macro"] tbody tr')
        bar = page.locator("#v-prev-macro [data-preview-filter]")
        bar.locator("[data-filter-code]").fill("M2")
        bar.locator("[data-filter-start]").fill("2025-01-01")
        bar.locator("[data-filter-end]").fill("2026-12-31")
        bar.locator("[data-filter-size]").select_option("100")
        bar.locator('[data-act="filter"]').click()
        page.wait_for_timeout(400)

        text = page.locator('#v-prev-macro [data-preview-table="macro"]').inner_text()
        assert "M2" in text
        assert "CPI" not in text
        assert "出口额" not in text
        assert page._js_errors == []

    def test_financing_console_import_five_tabs_and_filters(self, page, tmp_path):
        """融资回报：采集控制台导入模板；预览页 6 表分栏（含减持明细）、年份倒序、年份区间筛选、默认 25 行/页。"""
        _open_financing_with_data(page, tmp_path)
        view = page.locator("#v-prev-financing")
        # 导入入口只在采集控制台，预览页不再放上传控件
        assert view.locator("[data-financing-file]").count() == 0
        assert page.locator('#v-console [data-financing-file]').count() == 1
        assert view.locator("[data-preview-filter]").count() == 0  # 旧明细筛选条已移除
        # 旧底部说明字样已清理（「编辑 / 删除」按整年操作、同一指标跨表同步、导入入口说明）
        foot_text = view.locator(".fin-foot").inner_text()
        assert "按整年操作" not in foot_text and "导入入口" not in foot_text
        assert "同一指标跨表同步" not in foot_text
        assert "股东减持口径" in foot_text and "重要股东" in foot_text
        assert "紫底列为注销占比%" in foot_text and "净流入 = 分红总额 + 注销式回购" in foot_text
        assert "股权激励等回购" in foot_text
        # 采集控制台附上导入模板下载链接，且模板文件可访问
        tpl_link = page.locator("#v-console [data-financing-template]")
        assert tpl_link.count() == 1
        tpl_href = tpl_link.get_attribute("href")
        assert tpl_href == "/static/templates/financing-return-template.xlsx"
        assert tpl_link.get_attribute("download") == "融资回报导入模板.xlsx"
        tpl_resp = page.request.get(page.url.split("#")[0].rstrip("/") + tpl_href)
        assert tpl_resp.status == 200 and len(tpl_resp.body()) > 10000

        tabs = view.locator("[data-financing-tabs] .em-tab").all_inner_texts()
        assert [t.strip() for t in tabs] == ["市场总量", "定增明细", "分红明细", "回购及用途", "减持明细"]
        assert "active" in (view.locator('[data-act="financing-tab"][data-table="market_total"]')
                            .get_attribute("class") or "")
        # 五张表的旧标题字样与卡片副标题均已清理
        assert view.locator("[data-financing-title]").count() == 0
        view_text = view.inner_text()
        for old in ("A股IPO·定增·分红·回购 近10年合并主表（含2026年截至目前）",
                    "定增数量与规模明细", "现金分红数量与规模明细",
                    "股份回购数量与规模明细", "回购用途拆分：股权激励 vs 注销式（金额：亿元）",
                    "大股东减持规模明细（重要股东减持金额，单位：亿元）",
                    "股份回购及用途明细（数量、规模与用途拆分）",
                    "按 5 张表分栏展示", "统一数据源"):
            assert old not in view_text, old

        table = view.locator('[data-preview-table="financing"] table.fin-table')
        # 融资回报预览表头与数据统一居中展示
        aligns = table.locator("tbody tr").first.locator("td").evaluate_all(
            "els => els.map(el => getComputedStyle(el).textAlign)")
        assert aligns and set(aligns) == {"center"}
        head_aligns = table.locator("thead th").evaluate_all(
            "els => els.map(el => getComputedStyle(el).textAlign)")
        assert set(head_aligns) == {"center"}
        heads = [h.strip() for h in table.locator("thead th").all_inner_texts()]
        assert heads[:2] == ["年份", "IPO家数"]
        assert heads[-4:] == ["融资规模(亿)计算", "回报规模(亿)计算", "净流入(亿)计算", "操作"]
        assert "回购金额(亿)" in heads and "回购覆盖率%" in heads
        assert "大股东减持(亿)" in heads
        assert table.locator("thead th.fin-scale").count() == 5
        assert table.locator("thead th.fin-calc").count() == 3
        assert table.locator("tbody td.fin-calc").count() == 9  # 3 年 × 3 计算列

        rows = table.locator("tbody tr")
        assert rows.count() == 3
        first = rows.nth(0).inner_text()
        assert "2026*" in first and "初步" in first
        assert "5,000" in first and "630" in first      # 2000+3000, 600+30
        assert "-5,620" in first                         # 630 - (2000+3000+1200+50)，负值绿
        second = rows.nth(1).inner_text()
        assert "2025" in second and "4,000" in second and "524" in second  # 1500+2500, 500+24
        assert "-4,512" in second                        # 524 - (1500+2500+1000+36)
        third = rows.nth(2).inner_text()
        assert "2016" in third and "1,190" in third      # 5020 - (1000+2000+800+30)，正值红
        # 净流入：正值红色（涨）、负值绿色（跌），与 A 股红涨绿跌约定一致
        neg_cell = rows.nth(0).locator(".fin-inflow-neg")
        pos_cell = rows.nth(2).locator(".fin-inflow-pos")
        assert neg_cell.count() == 1 and pos_cell.count() == 1
        neg_color = neg_cell.evaluate("e => getComputedStyle(e).color")
        pos_color = pos_cell.evaluate("e => getComputedStyle(e).color")
        assert neg_color != pos_color, (neg_color, pos_color)
        assert pos_color == "rgb(255, 59, 48)" and neg_color == "rgb(0, 212, 126)", (pos_color, neg_color)
        assert view.locator("[data-preview-pager] [data-page-size]").input_value() == "25"
        pager_text = view.locator("[data-preview-pager] [data-pager]").evaluate(
            "el => el.textContent.replace(/\\s+/g, ' ').trim()")
        assert "共 3 条" in pager_text and "25 行/页" in pager_text

        # 年份区间筛选：起始选 2026* → 只剩 2026*；重置 → 恢复 3 行
        view.locator("[data-financing-start]").select_option("2026*")
        page.wait_for_function(
            "() => document.querySelectorAll('#v-prev-financing [data-preview-table=\"financing\"] tbody tr').length === 1",
            timeout=15000)
        only = view.locator('[data-preview-table="financing"] tbody tr').first.inner_text()
        assert "2026*" in only and "2025" not in only
        assert "筛选 1" in view.locator("[data-financing-count]").inner_text()
        view.locator('[data-act="financing-reset"]').click()
        page.wait_for_function(
            "() => document.querySelectorAll('#v-prev-financing [data-preview-table=\"financing\"] tbody tr').length === 3",
            timeout=15000)

        # 切到「回购及用途」（原回购明细与回购用途拆分合并）：列头与 2026* 数值正确
        view.locator('[data-act="financing-tab"][data-table="buyback_detail"]').click()
        page.wait_for_function(
            """() => document.querySelector("#v-prev-financing [data-act='financing-tab'][data-table='buyback_detail']")?.classList.contains('active')""",
            timeout=15000)
        assert "active" in (view.locator('[data-act="financing-tab"][data-table="buyback_detail"]')
                            .get_attribute("class") or "")
        heads2 = [h.strip() for h in view.locator('[data-preview-table="financing"] thead th').all_inner_texts()]
        assert heads2 == ["年份", "回购公司数", "回购金额(亿)", "A股公司总数", "回购覆盖率%",
                          "股权激励等(亿)", "股权激励占比%", "注销式(亿)", "注销占比%", "操作"]
        assert view.locator('[data-preview-table="financing"] thead th.fin-scale').count() == 1
        # 注销占比% 列单独强调（紫底），与其他列区分
        accent_head = view.locator('[data-preview-table="financing"] thead th.fin-accent')
        assert accent_head.count() == 1 and accent_head.inner_text().strip() == "注销占比%"
        accent_tds = view.locator('[data-preview-table="financing"] tbody td.fin-accent')
        assert accent_tds.count() == 3
        accent_bg = accent_tds.first.evaluate("e => getComputedStyle(e).backgroundColor")
        normal_bg = view.locator('[data-preview-table="financing"] tbody td:not(.fin-accent)').first.evaluate(
            "e => getComputedStyle(e).backgroundColor")
        assert accent_bg != normal_bg, (accent_bg, normal_bg)
        row0 = view.locator('[data-preview-table="financing"] tbody tr').first.inner_text()
        assert "2026*" in row0 and "800" in row0 and "15.0%" in row0 and "80" in row0
        assert "50" in row0 and "62.5%" in row0 and "30" in row0 and "37.5%" in row0

        # 切到「减持明细」：同比% 计算列、减持占股权融资「—」/空值、口径备注只读列
        view.locator('[data-act="financing-tab"][data-table="reduction_detail"]').click()
        page.wait_for_function(
            """() => document.querySelector("#v-prev-financing [data-act='financing-tab'][data-table='reduction_detail']")?.classList.contains('active')""",
            timeout=15000)
        heads3 = [h.strip() for h in view.locator('[data-preview-table="financing"] thead th').all_inner_texts()]
        assert heads3 == ["年份", "大股东减持规模(亿)", "同比%计算", "减持占股权融资%", "口径备注", "操作"]
        red_rows = view.locator('[data-preview-table="financing"] tbody tr')
        red0 = red_rows.nth(0).inner_text()
        assert "2026*" in red0 and "1,200" in red0 and "—" in red0 and "2026H1全渠道测试口径" in red0
        red1 = red_rows.nth(1).inner_text()
        assert "2025" in red1 and "1,000" in red1 and "25.0%" in red1
        assert page._js_errors == []

    def test_financing_row_add_edit_delete(self, page, tmp_path):
        """融资回报：新增年度 / 编辑跨表同步 / 删除整年，含客户端校验与确认弹窗。"""
        _open_financing_with_data(page, tmp_path)
        view = page.locator("#v-prev-financing")

        # 新增 2027（市场总量表：填 IPO募资 1000 + 定增募资 500 + 分红总额 200）
        view.locator('[data-act="financing-add"]').click()
        modal = page.locator("#modalRoot .fin-modal-box")
        modal.wait_for()
        assert modal.locator("[data-fin-col]").count() == 12  # 仅 base 列（11 项 + 大股东减持），无计算列
        assert modal.locator('[data-fin-col="financing_scale"]').count() == 0
        modal.locator("#fin-row-year").fill("2027")
        modal.locator('[data-fin-col="ipo_amount"]').fill("1000")
        modal.locator('[data-fin-col="placement_amount"]').fill("500")
        modal.locator('[data-fin-col="dividend_total"]').fill("200")
        with page.expect_response(
                lambda r: "/api/data/financing/rows" in r.url and r.request.method == "POST",
                timeout=15000) as created:
            modal.locator('[data-act="financing-row-save"]').click()
        assert created.value.status == 200
        page.wait_for_function(
            "() => document.querySelectorAll('#v-prev-financing [data-preview-table=\"financing\"] tbody tr').length === 4",
            timeout=15000)
        first = view.locator('[data-preview-table="financing"] tbody tr').first.inner_text()
        assert "2027" in first and "1,500" in first and "200" in first

        # 客户端校验：重复年度显示错误且弹窗不关闭
        view.locator('[data-act="financing-add"]').click()
        modal = page.locator("#modalRoot .fin-modal-box")
        modal.wait_for()
        modal.locator("#fin-row-year").fill("2027")
        modal.locator('[data-fin-col="ipo_count"]').fill("1")
        modal.locator('[data-act="financing-row-save"]').click()
        page.wait_for_timeout(150)
        assert "已存在" in modal.locator("[data-fin-form-err]").inner_text()
        modal.locator('[data-act="financing-row-cancel"]').click()
        assert page.locator("#modalRoot .fin-modal-box").count() == 0

        # 切到「定增明细」，2027 行已有定增募资 500；编辑为定增家次 25 / 募资 650
        view.locator('[data-act="financing-tab"][data-table="placement_detail"]').click()
        page.wait_for_function(
            """() => document.querySelector("#v-prev-financing [data-act='financing-tab'][data-table='placement_detail']")?.classList.contains('active')""",
            timeout=15000)
        first_row = view.locator('[data-preview-table="financing"] tbody tr').first.inner_text()
        assert "2027" in first_row and "500" in first_row
        view.locator('[data-act="financing-edit"][data-year="2027"]').click()
        modal = page.locator("#modalRoot .fin-modal-box")
        modal.wait_for()
        assert modal.locator("#fin-row-year").is_disabled()
        assert modal.locator("[data-fin-col]").count() == 4
        assert modal.locator('[data-fin-col="placement_amount"]').input_value() == "500"
        modal.locator('[data-fin-col="placement_count"]').fill("25")
        modal.locator('[data-fin-col="placement_amount"]').fill("650")
        with page.expect_response(
                lambda r: "/api/data/financing/rows" in r.url and r.request.method == "PUT",
                timeout=15000) as updated:
            modal.locator('[data-act="financing-row-save"]').click()
        assert updated.value.status == 200
        page.wait_for_function(
            "() => { const tr = document.querySelector('#v-prev-financing [data-preview-table=\"financing\"] tbody tr'); return tr && tr.innerText.includes('650'); }",
            timeout=15000)
        edited = view.locator('[data-preview-table="financing"] tbody tr').first.inner_text()
        assert "2027" in edited and "25" in edited and "650" in edited

        # 切回市场总量：融资规模随共享指标同步为 1,650（IPO 1000 + 定增 650）
        view.locator('[data-act="financing-tab"][data-table="market_total"]').click()
        page.wait_for_function(
            "() => { const tr = document.querySelector('#v-prev-financing [data-preview-table=\"financing\"] tbody tr'); const tab = document.querySelector('#v-prev-financing [data-act=\"financing-tab\"][data-table=\"market_total\"]'); return tab && tab.classList.contains('active') && tr && tr.innerText.includes('1,650'); }",
            timeout=15000)

        # 删除 2027（市场总量 tab = 主表整年删除）：提示 5 表同步，删除后恢复 3 行
        view.locator('[data-act="financing-delete"][data-year="2027"]').click()
        confirm = page.locator("#modalRoot .modal-box")
        confirm.wait_for()
        confirm_text = confirm.inner_text()
        assert "整年数据" in confirm_text and "5 张表同步" in confirm_text
        with page.expect_response(
                lambda r: "/api/data/financing/rows" in r.url and r.request.method == "DELETE",
                timeout=15000) as deleted:
            confirm.locator('[data-act="modal-ok"]').click()
        assert deleted.value.status == 200
        page.wait_for_function(
            "() => document.querySelectorAll('#v-prev-financing [data-preview-table=\"financing\"] tbody tr').length === 3",
            timeout=15000)
        body = view.locator('[data-preview-table="financing"] tbody').inner_text()
        assert "2027" not in body and "2026*" in body
        # 切换其它表确认 2027 也已同步移除
        view.locator('[data-act="financing-tab"][data-table="buyback_detail"]').click()
        page.wait_for_function(
            "() => document.querySelector('#v-prev-financing [data-act=\"financing-tab\"][data-table=\"buyback_detail\"]')?.classList.contains('active')",
            timeout=15000)
        assert "2027" not in view.locator('[data-preview-table="financing"] tbody').inner_text()
        assert page._js_errors == []

    def test_financing_delete_scoped_to_current_tab(self, page, tmp_path):
        """融资回报：在「分红明细」删除 2026*，只删分红指标，市场总量中的 IPO/定增/回购保留。"""
        _open_financing_with_data(page, tmp_path)
        view = page.locator("#v-prev-financing")

        view.locator('[data-act="financing-tab"][data-table="dividend_detail"]').click()
        page.wait_for_function(
            """() => document.querySelector("#v-prev-financing [data-act='financing-tab'][data-table='dividend_detail']")?.classList.contains('active')""",
            timeout=15000)
        assert view.locator('[data-preview-table="financing"] tbody tr').count() == 3
        view.locator('[data-act="financing-delete"][data-year="2026*"]').click()
        confirm = page.locator("#modalRoot .modal-box")
        confirm.wait_for()
        text = confirm.inner_text()
        assert "仅移除本表展示的指标" in text and "其它表" in text
        assert "5 张表同步" not in text
        with page.expect_response(
                lambda r: "/api/data/financing/rows" in r.url and r.request.method == "DELETE",
                timeout=15000) as deleted:
            confirm.locator('[data-act="modal-ok"]').click()
        assert deleted.value.status == 200
        resp_json = deleted.value.json()
        assert resp_json["table"] == "dividend_detail" and resp_json["deleted"] == 4
        page.wait_for_function(
            "() => document.querySelectorAll('#v-prev-financing [data-preview-table=\"financing\"] tbody tr').length === 2",
            timeout=15000)
        div_body = view.locator('[data-preview-table="financing"] tbody').inner_text()
        assert "2026*" not in div_body and "2025" in div_body

        # 切到市场总量：2026* 行仍在，IPO/定增/回购数值保留，分红列为空（—）
        view.locator('[data-act="financing-tab"][data-table="market_total"]').click()
        page.wait_for_function(
            """() => document.querySelector("#v-prev-financing [data-act='financing-tab'][data-table='market_total']")?.classList.contains('active')""",
            timeout=15000)
        assert view.locator('[data-preview-table="financing"] tbody tr').count() == 3
        row_2026 = view.locator('[data-preview-table="financing"] tbody tr').first.inner_text()
        assert "2026*" in row_2026 and "2,000" in row_2026 and "3,000" in row_2026
        assert "1,200" in row_2026  # 大股东减持保留
        assert row_2026.count("—") == 3  # 分红 3 列（公司数/总额/覆盖率）为空
        # 回购及用途 2026* 仍在
        view.locator('[data-act="financing-tab"][data-table="buyback_detail"]').click()
        page.wait_for_function(
            """() => document.querySelector("#v-prev-financing [data-act='financing-tab'][data-table='buyback_detail']")?.classList.contains('active')""",
            timeout=15000)
        assert "2026*" in view.locator('[data-preview-table="financing"] tbody tr').first.inner_text()
        assert page._js_errors == []

    def test_financing_same_indicator_syncs_across_tables(self, page, tmp_path):
        """融资回报：同一指标跨表同步（分红明细改 A股公司总数 → 回购及用途同步显示）。"""
        _open_financing_with_data(page, tmp_path)
        view = page.locator("#v-prev-financing")

        view.locator('[data-act="financing-tab"][data-table="dividend_detail"]').click()
        page.wait_for_function(
            "() => document.querySelector('#v-prev-financing [data-act=\"financing-tab\"][data-table=\"dividend_detail\"]')?.classList.contains('active')",
            timeout=15000)
        view.locator('[data-act="financing-edit"][data-year="2026*"]').click()
        modal = page.locator("#modalRoot .fin-modal-box")
        modal.wait_for()
        assert modal.locator('[data-fin-col="a_share_total"]').input_value() == "800"
        modal.locator('[data-fin-col="a_share_total"]').fill("888")
        with page.expect_response(
                lambda r: "/api/data/financing/rows" in r.url and r.request.method == "PUT",
                timeout=15000) as updated:
            modal.locator('[data-act="financing-row-save"]').click()
        assert updated.value.status == 200
        page.wait_for_function(
            "() => { const tr = document.querySelector('#v-prev-financing [data-preview-table=\"financing\"] tbody tr'); return tr && tr.innerText.includes('888'); }",
            timeout=15000)

        view.locator('[data-act="financing-tab"][data-table="buyback_detail"]').click()
        page.wait_for_function(
            "() => { const tab = document.querySelector('#v-prev-financing [data-act=\"financing-tab\"][data-table=\"buyback_detail\"]'); const tr = document.querySelector('#v-prev-financing [data-preview-table=\"financing\"] tbody tr'); return tab && tab.classList.contains('active') && tr && tr.innerText.includes('888'); }",
            timeout=15000)
        assert page._js_errors == []

    def test_preview_trade_futures_grouped_header(self, page):
        """日交易预览·股指期货：两行分组表头（多头/空头持仓、净仓位、基准指数与股指期货）。"""
        _switch(page, "prev-trade")
        page.locator('#v-prev-trade .em-tab[data-table="index_futures"]').click()
        page.wait_for_function(
            "() => document.querySelectorAll('#v-prev-trade [data-preview-table=\"trade\"] tbody tr').length > 0",
            timeout=15000)
        bar = page.locator("#v-prev-trade [data-preview-filter]")
        bar.locator("[data-filter-start]").fill("2026-10-01")
        bar.locator("[data-filter-end]").fill("2026-10-31")
        bar.locator('[data-act="filter"]').click()
        page.wait_for_timeout(500)
        table = page.locator('#v-prev-trade [data-preview-table="trade"]')
        head_rows = table.locator("thead tr")
        assert head_rows.count() == 2
        head_text = table.locator("thead").inner_text()
        for label in ("多头持仓(手)", "空头持仓(手)", "净仓位(手)", "基准指数与股指期货",
                      "多单量", "增减", "空单量", "期指结算价", "基准指数", "指数涨跌", "基差",
                      "主力合约"):
            assert label in head_text
        assert table.locator('thead th[colspan="2"]').count() == 2
        assert table.locator('thead th[colspan="4"]').count() == 1
        assert head_rows.nth(1).locator("th").count() == 8
        # 多单增减 / 空单增减 / 净仓位 三列与原始持仓/价格列视觉区分
        assert table.locator("thead th.fut-delta").count() == 3
        assert table.locator("tbody td.fut-delta").count() == table.locator("tbody tr").count() * 3
        delta_bg = table.locator("tbody td.fut-delta").first.evaluate(
            "e => getComputedStyle(e).backgroundColor")
        normal_bg = table.locator("tbody td:not(.fut-delta)").first.evaluate(
            "e => getComputedStyle(e).backgroundColor")
        assert delta_bg != normal_bg, (delta_bg, normal_bg)
        body = table.locator("tbody").inner_text()
        assert "沪深300股指期货" in body and "2026-10-23" in body
        # 表头筛选条：股指期货专属「品种」下拉，默认全部（4 品种 × 2 日 = 8 行）
        variety = bar.locator("[data-filter-variety]")
        assert variety.count() == 1
        assert variety.input_value() == ""
        opt_texts = variety.locator("option").all_inner_texts()
        assert opt_texts[0] == "品种 · 全部"
        assert opt_texts[1:] == ["IF 沪深300股指期货", "IH 上证50股指期货",
                                 "IC 中证500股指期货", "IM 中证1000股指期货"]
        assert table.locator("tbody tr").count() == 8
        # 选择 IF 立即按当前已应用区间筛选：只剩 IF 2 行
        variety.select_option("IF")
        page.wait_for_function(
            "() => document.querySelectorAll('#v-prev-trade [data-preview-table=\"trade\"] tbody tr').length === 2",
            timeout=15000)
        body_if = page.locator('#v-prev-trade [data-preview-table="trade"] tbody').inner_text()
        assert "沪深300股指期货" in body_if and "上证50股指期货" not in body_if
        assert "2026-10-23" in body_if and "2026-10-26" in body_if
        assert page.evaluate("State.PREVIEW_STATE.trade.variety") == "IF"
        # 切换其他交易表：品种下拉消失，不再携带品种条件
        page.locator('#v-prev-trade .em-tab[data-table="margin"]').click()
        page.wait_for_function(
            "() => !document.querySelector('#v-prev-trade [data-filter-variety]')",
            timeout=15000)
        assert page.evaluate("State.PREVIEW_STATE.trade.variety") == ""
        assert page._js_errors == []

    def test_monitor_default_range_includes_today(self, page):
        """运维监控默认日期上限为今天，当日运行记录不能被最近交易日截掉。"""
        _switch(page, "mon-detail")
        bar = page.locator("#v-mon-detail [data-monitor-filter]")
        today = page.evaluate("TODAY")
        assert bar.locator("[data-mon-end]").input_value() == today
        page.evaluate("""d => {
          State.MONITOR_RAW.detail.push({
            '运行日期': d, '运行时间': d + ' 21:18:36', '运行ID': 'today_probe',
            '运行类型': 'interface', '类别': '交易', '接口键': 'trade.market_breadth',
            '接口名称': '市场宽度', '调用参数': '{}', '状态': 'success',
            '尝试次数': 1, '数据行数': 0, '失败原因': '', '耗时(秒)': 0.1,
          });
          renderMonitorTable('detail');
        }""", today)
        body = page.locator('#v-mon-detail [data-monitor-table="detail"] tbody').inner_text()
        assert "today_probe" in body
        assert page._js_errors == []

    def test_monitor_failure_filter_keeps_only_failed_rows(self, page):
        """运维监控失败明细按状态筛选生效。"""
        _switch(page, "mon-failures")
        page.wait_for_function("State.MONITOR_RAW.failures.length >= 2")
        bar = page.locator("#v-mon-failures [data-monitor-filter]")
        bar.locator("[data-mon-start]").fill("2026-01-01")
        bar.locator("[data-mon-end]").fill("2026-12-31")
        bar.locator("[data-mon-status]").select_option("failed")
        bar.locator('[data-act="monitor-filter"]').click()
        page.wait_for_function(
            "document.querySelectorAll('#v-mon-failures [data-monitor-table=\"failures\"] tbody tr').length === 2"
        )

        rows = page.locator('#v-mon-failures [data-monitor-table="failures"] tbody tr')
        assert rows.count() == 2
        headers = page.locator('#v-mon-failures [data-monitor-table="failures"] thead th').all_inner_texts()
        assert "运行时间" in headers
        assert page._js_errors == []

    def test_log_line_shows_date_and_record_time(self, page):
        """实时日志显示日期 + 记录时间；旧日志只有时分秒时按当天补齐。"""
        _switch(page, "console")
        page.evaluate("""() => {
          document.getElementById('logBody').innerHTML = '';
          State.LIVE_LOG_BUFFER.length = 0;
          appendLog('带记录时间的日志', 'INFO', '2026-11-29 03:17:42');
          appendLog('旧格式时间日志', 'INFO', '04:05:06');
        }""")
        first = page.locator("#logBody .log-line", has_text="带记录时间的日志").locator(".t").inner_text()
        second = page.locator("#logBody .log-line", has_text="旧格式时间日志").locator(".t").inner_text()
        assert first == "2026-11-29 03:17:42"
        assert len(second) == 19 and second.endswith(" 04:05:06") and second[4] == '-'
        assert page._js_errors == []

    def test_live_logs_survive_view_rebuild(self, page):
        """回归：首屏 poll 推进 seq 后，fillDeferredData 的 renderViews 重建 DOM。

        旧实现把日志只写进 DOM，重建后 #logBody 清空且 seq 已推进，增量再拉不到，
        面板永久空白。修复后用内存缓冲回放，卡片也随重建补最新状态。
        """
        _switch(page, "console")
        page.wait_for_function("window.__APP_DATA_READY===true", timeout=30000)
        # 缓冲里有日志，且 DOM 已渲染（模拟首屏场景：日志先写入，随后 DOM 重建）
        page.evaluate("""() => {
          State.LIVE_LOG_BUFFER.length = 0;
          appendLog('重建前日志', 'INFO', '09:00:00');
        }""")
        assert page.evaluate("State.LIVE_LOG_BUFFER.length") >= 1
        assert page.locator("#logBody .log-line").count() >= 1
        # 重建视图 DOM：应从缓冲回放而不是清空
        page.evaluate("renderViews()")
        page.wait_for_timeout(150)
        body = page.locator("#logBody")
        assert body.locator(".log-line").count() >= 1
        assert "重建前日志" in body.inner_text()
        # 两张汇总卡片仍在，且重建后立即按当前 S 回填
        cards = page.locator("#v-console .summary-card")
        assert cards.count() == 2
        assert cards.first.locator("[data-summary-cell]").count() == 4
        assert page._js_errors == []

    def test_live_log_panel_scope_and_dom_limit(self, page):
        """实时日志面板：标注 10000 行/15M 落盘滚动，前端最多保留 10000 行。"""
        _switch(page, "console")
        assert "最近10000行" in page.locator("#v-console .log-scope").inner_text()
        assert "落盘15M滚动" in page.locator("#v-console .log-scope").inner_text()
        page.evaluate("""() => {
          const b = document.getElementById('logBody');
          b.innerHTML = Array.from({length:10005},(_,i)=>`<div class="log-line">line-${i}</div>`).join('');
          trimLogBody();
        }""")
        assert page.locator("#logBody .log-line").count() == 10000
        assert page._js_errors == []

    def test_console_shows_two_category_summary_cards(self, page):
        """采集控制台展示两张分类汇总卡片：存量汇总 / 当日净新增，各含宏观/指数/ETF/交易。"""
        _switch(page, "console")
        cards = page.locator("#v-console .summary-card")
        assert cards.count() == 2
        titles = cards.locator(".summary-title").all_inner_texts()
        assert any("采集数量汇总" in t for t in titles)
        assert any("当日净新增汇总" in t for t in titles)
        # 每张卡片都应含四个类别小计
        for i in range(cards.count()):
            labels = cards.nth(i).locator(".summary-cell-lbl").all_inner_texts()
            assert labels == ["宏观", "指数", "ETF", "交易"]
        # 第二张卡片取今日真实新增入库行数（new_row_log），不是接口返回行数累计
        net = page.evaluate("State.S.today_new")
        vals2 = cards.nth(1).locator(".summary-cell-val").all_inner_texts()
        assert vals2[0].replace(",", "") == str(int(net.get("宏观", 0)))
        subs = cards.locator(".summary-sub").all_inner_texts()
        assert all("写入累计" not in s and "仅对账" not in s for s in subs)
        assert any("幂等去重" in s for s in subs)
        assert page._js_errors == []

    def test_summary_cards_refresh_latest_status(self, page):
        """刷新卡片时使用最新 /api/status 的净新增值，不再显示写入累计。"""
        _switch(page, "console")
        status = page.evaluate("JSON.parse(JSON.stringify(State.S))")
        status["today_new"] = {"宏观": 7, "指数": 2, "ETF": 3, "交易": 1}
        status["today_written"] = {"宏观": 999999}
        status["server_time"] = "2026-11-27 15:00:00"
        body = json.dumps(status, ensure_ascii=False)
        pattern = "**/api/status*"
        page.route(pattern, lambda route: route.fulfill(
            status=200, content_type="application/json", body=body,
        ))
        try:
            page.evaluate("refreshSummaryCards()")
            page.wait_for_timeout(250)
            cards = page.locator("#v-console .summary-card")
            vals = cards.nth(1).locator(".summary-cell-val").all_inner_texts()
            assert [v.replace(",", "") for v in vals] == ["7", "2", "3", "1"]
            sub = cards.nth(1).locator(".summary-sub").inner_text()
            assert "写入累计" not in sub and "仅对账" not in sub
            assert "幂等去重" in sub
            assert page._js_errors == []
        finally:
            page.unroute(pattern)

    def test_monitor_overview_shows_today_failed_and_no_run_type_filter(self, page):
        """运行总览失败卡片显示今日失败；数据展示不再有运行类型筛选框。"""
        _switch(page, "mon-overview")
        bar = page.locator("#v-mon-overview [data-monitor-filter]")
        # 运行类型筛选框已删除
        assert bar.locator("[data-mon-run-type]").count() == 0
        assert "全部运行类型" not in page.locator("#v-mon-overview").inner_text()
        # 失败卡片显示今日失败 + 今日占比，不再显示"累计失败"卡片
        view_text = page.locator("#v-mon-overview").inner_text()
        assert "今日失败" in view_text
        assert "累计失败" not in view_text
        assert "占今日" in view_text
        assert page._js_errors == []

    def test_recent_runs_success_rate(self, page):
        """总览最近运行表新增成功率列：编排按步骤算，单步任务按整体状态算。"""
        html = page.evaluate("""() => {
          State.OV_SUMMARY = { recent_tasks: [
            {name:'全量编排', status:'success', trigger:'schedule',
             steps:[{status:'success'},{status:'success'},{status:'success'},{status:'success'}]},
            {name:'部分失败编排', status:'success', trigger:'api',
             steps:[{status:'success'},{status:'failed'},{status:'success'},{status:'success'}]},
            {name:'单步成功', status:'success', trigger:'manual', steps:[]},
            {name:'单步失败', status:'failed', trigger:'manual', steps:[]},
          ]};
          return recentRunsTable();
        }""")
        assert "成功率" in html
        # 编排 4/4=100%，部分失败 3/4=75%，单步成功 100%，单步失败 0%
        assert "100%" in html
        assert "75%" in html
        assert "0%" in html
        assert page._js_errors == []

    def test_sched_run_type_includes_trade_and_scope_note(self, page):
        """任务调度采集范围含「仅交易」，触发说明写清各范围与交易关系。"""
        _switch(page, "tasksched")
        opts = page.locator("#dpSchedRunType option")
        labels = [o.inner_text() for o in opts.all()]
        assert "全量 full" in labels            # 下拉框文案不含「含交易」括号
        assert all("含交易" not in label for label in labels)
        values = [o.get_attribute("value") for o in opts.all()]
        assert "trade" in values
        assert "full" in values and "macro" in values and "etf" in values and "index" in values
        text = page.locator("#v-tasksched").inner_text()
        # 采集范围说明：full 含交易、单项范围不采交易
        assert "四类全采" in text
        assert "不采交易" in text
        # 任务编排说明：用预设枚举 key + 步骤含义写清楚
        assert "collect_process" in text and "collect_only" in text and "process_only" in text
        assert "数据采集" in text and "宏观指标重算" in text
        # 交易采集已并入数据采集，说明里不再列出独立的「交易数据采集」编排步骤
        assert "交易数据采集" not in text
        assert page._js_errors == []

    def test_api_requests_disable_browser_cache(self, frontend_js_source):
        """所有 API 请求禁用浏览器缓存，避免状态卡片拿到旧值。"""
        assert "fetch(url, {...opts, cache:'no-store'})" in frontend_js_source

    def test_monitor_stats_dual_dimension_filter(self, page):
        """采集量统计按维度1(类别)+维度2(细分口径)两级筛选。"""
        _switch(page, "mon-stats")
        # 注入真实结构的 stats 行（类别口径 / 细分口径 / 名称）
        page.evaluate("""() => {
          State.MONITOR_RAW.stats = [
            {'类别口径':'宏观','细分口径':'M1_YOY','名称':'M1同比','运行日期':'2026-11-25'},
            {'类别口径':'宏观','细分口径':'M2_YOY','名称':'M2同比','运行日期':'2026-11-25'},
            {'类别口径':'ETF','细分口径':'510050','名称':'上证50ETF','运行日期':'2026-11-25'},
            {'类别口径':'ETF','细分口径':'159915','名称':'创业板ETF','运行日期':'2026-11-25'},
          ];
          State.MONITOR_STATE.stats = {page:1,size:25,keyword:'',run_type:'',category:'',subcode:'',status:'',start:'',end:''};
          rerenderView('mon-stats');
        }""")
        assert page.locator("#v-mon-stats [data-stat-dim1]").count() == 1
        assert page.locator("#v-mon-stats [data-mon-subcode]").count() == 1
        # 维度1=ETF → 维度2 应级联出两个 ETF 细分口径
        page.locator("#v-mon-stats [data-stat-dim1]").select_option("ETF")
        opts = page.locator("#v-mon-stats [data-mon-subcode] option").all_inner_texts()
        assert any("510050" in o for o in opts)
        assert any("159915" in o for o in opts)
        assert not any("M1_YOY" in o for o in opts)
        # 选择维度2=510050 并筛选，表格只剩对应行
        page.locator("#v-mon-stats [data-mon-subcode]").select_option("510050")
        page.locator('#v-mon-stats [data-act="monitor-filter"]').click()
        page.wait_for_timeout(150)
        body = page.locator('#v-mon-stats [data-monitor-table="stats"] tbody').inner_text()
        assert "510050" in body
        assert "159915" not in body
        assert "M1同比" not in body
        # 维度文案：维度1=采集类型，维度2=采集指标（数据键名仍为类别口径/细分口径）
        view_text = page.locator("#v-mon-stats").inner_text()
        assert "采集类型" in view_text and "采集指标" in view_text
        assert "维度1" not in view_text and "维度2" not in view_text
        heads = page.locator('#v-mon-stats [data-monitor-table="stats"] thead th').all_inner_texts()
        assert "采集类型" in heads and "采集指标" in heads
        assert "类别口径" not in heads and "细分口径" not in heads
        assert page._js_errors == []

    def test_sidebar_footer_pinned_at_bottom(self, page):
        """侧栏底部展示生产系统版权信息，并通过 flex 固定在侧栏底部。"""
        _switch(page, "console")
        foot = page.locator("#sidebar .sidebar-foot")
        assert foot.count() == 1
        text = foot.inner_text()
        assert "投研大盘数据平台" in text
        assert "生产系统" in text
        assert "2026 投研数据团队" in text
        layout = page.evaluate("""() => {
          const side = document.querySelector('#sidebar');
          const foot = side.querySelector('.sidebar-foot');
          const cs = getComputedStyle(side);
          return {
            display: cs.display, direction: cs.flexDirection,
            marginTop: parseFloat(getComputedStyle(foot).marginTop),
            gapToBottom: side.getBoundingClientRect().bottom - foot.getBoundingClientRect().bottom,
          };
        }""")
        assert layout["display"] == "flex"
        assert layout["direction"] == "column"
        # flex + margin-top:auto 让 footer 贴底：与侧栏底部距离接近 0，且上方有较大留白
        assert layout["gapToBottom"] < 2
        assert layout["marginTop"] > 0
        assert page._js_errors == []

    def test_sidebar_collapse_and_expand(self, page):
        """左侧导航可收起为图标栏、再次展开，并将状态持久化到 localStorage。"""
        # 总览已无二级导航，切到有导航项的模块再验证文字显隐
        page.evaluate("() => switchMod('collect')")
        page.wait_for_selector('#sidebar .fn span', timeout=10000)
        toggle = page.locator('#sidebar [data-act="sidebar-toggle"]')
        assert toggle.count() == 1
        expanded = page.evaluate("""() => ({
          width: document.querySelector('#sidebar').getBoundingClientRect().width,
          collapsed: document.querySelector('.layout').classList.contains('sidebar-collapsed'),
          labelVisible: getComputedStyle(document.querySelector('#sidebar .fn span')).display !== 'none'
        })""")
        assert not expanded["collapsed"]
        assert expanded["width"] > 180
        assert expanded["labelVisible"]

        toggle.click()
        # 侧边栏有 width 过渡动画，固定 250ms 在全量并发下偶发读到中间宽度（>80），
        # 改为等待实际折叠宽度到位，避免 CI 时序波动。
        page.wait_for_function(
            "() => document.querySelector('#sidebar').getBoundingClientRect().width < 80",
            timeout=5000)
        collapsed = page.evaluate("""() => ({
          width: document.querySelector('#sidebar').getBoundingClientRect().width,
          collapsed: document.querySelector('.layout').classList.contains('sidebar-collapsed'),
          labelVisible: getComputedStyle(document.querySelector('#sidebar .fn span')).display !== 'none',
          stored: localStorage.getItem('mdc_sidebar_collapsed'),
          title: document.querySelector('#sidebar [data-act="sidebar-toggle"]').title
        })""")
        assert collapsed["collapsed"]
        assert collapsed["width"] < 80
        assert not collapsed["labelVisible"]
        assert collapsed["stored"] == "1"
        assert collapsed["title"] == "展开导航"

        page.locator('#sidebar [data-act="sidebar-toggle"]').click()
        page.wait_for_function(
            "() => document.querySelector('#sidebar').getBoundingClientRect().width > 180",
            timeout=5000)
        restored = page.evaluate("""() => ({
          width: document.querySelector('#sidebar').getBoundingClientRect().width,
          collapsed: document.querySelector('.layout').classList.contains('sidebar-collapsed'),
          labelVisible: getComputedStyle(document.querySelector('#sidebar .fn span')).display !== 'none',
          stored: localStorage.getItem('mdc_sidebar_collapsed')
        })""")
        assert not restored["collapsed"]
        assert restored["width"] > 180
        assert restored["labelVisible"]
        assert restored["stored"] == "0"
        assert page._js_errors == []

    def test_console_trade_count_uses_raw_tables_sum(self, page):
        """采集数量汇总卡片的交易数=5张交易原始表行数之和。"""
        _switch(page, "console")
        page.evaluate("""() => {
          State.S.trade_rows = 2890;
          State.S.trade_raw_rows = {exchange:100, margin:200, snapshot:500, breadth:300, congestion:400};
          rerenderView('console');
        }""")
        cards = page.locator("#v-console .summary-card")
        first = cards.first
        labels = first.locator(".summary-cell-lbl").all_inner_texts()
        vals = first.locator(".summary-cell-val").all_inner_texts()
        idx = labels.index("交易")
        # 100+200+500+300+400=1500，而非 trade_rows(2890)
        assert vals[idx].replace(",", "") == "1500"
        assert page._js_errors == []

    def test_trade_config_page_add_remove_sources(self, page):
        """交易参数配置页：区间默认最近交易日、6类源目录、弹窗新增与删除。"""
        _switch(page, "tradecfg")
        assert page.locator("#v-tradecfg [data-act=\"trade-add\"]").count() == 1
        assert page.locator("#v-tradecfg [data-act=\"save-trade-config\"]").count() == 1
        # 采集区间由 /api/schedule-windows 动态给出：最近已结束交易日，不再读配置日期
        window_text = page.locator("#v-tradecfg [data-trade-window]").inner_text().strip()
        last = page.evaluate("State.LAST")
        assert window_text == f"{last} ~ {last}"
        # catalog 参考表应有 6 类源（含 breadth/congestion/risk_premium）
        cat_text = page.locator("#v-tradecfg").inner_text()
        for code in ("exchange", "margin", "snapshot", "breadth", "congestion", "risk_premium"):
            assert code in cat_text
        initial_rows = page.locator("#v-tradecfg [data-trade-src-table] tbody tr").count()
        # 弹窗填写新增：选择目录预设后代码/名称等自动带出
        page.locator('#v-tradecfg [data-act="trade-add"]').click()
        modal = page.locator("#modalRoot .modal-box")
        assert modal.locator("[data-t-code]").count() == 1
        modal.locator("[data-t-preset]").select_option("breadth")
        assert modal.locator("[data-t-code]").input_value() == "breadth"
        assert modal.locator("[data-t-name]").input_value()
        modal.locator('[data-act="modal-ok"]').click()
        page.wait_for_timeout(150)
        assert page.locator("#v-tradecfg [data-trade-src-table] tbody tr").count() == initial_rows + 1
        # 保存并复核后端已落库
        page.locator('#v-tradecfg [data-act="save-trade-config"]').click()
        page.wait_for_timeout(250)
        saved = page.evaluate("() => State.TRADE_CFG.sources")
        assert "breadth" in saved
        # 删除刚加的源
        page.locator('#v-tradecfg [data-act="trade-src-remove"][data-code="breadth"]').click()
        page.wait_for_timeout(150)
        assert page.locator("#v-tradecfg [data-trade-src-table] tbody tr").count() == initial_rows
        assert page._js_errors == []

    def test_ops_api_timing_view(self, page):
        """运维监控新增「看板接口耗时」入口：筛选/表格/导出可用，无 JS 异常。"""
        page.locator('.mod[data-mod="ops"]').click()
        nav = page.locator('.fn[data-view="mon-timing"]')
        assert nav.count() == 1
        assert "看板接口耗时" in nav.inner_text()
        nav.click()
        page.wait_for_timeout(500)
        # 导航项图标必须是字体中真实存在的 stopwatch（曾误用不存在的 timer 导致空白）
        icon = nav.locator("i.ti")
        assert icon.count() == 1
        assert "ti-stopwatch" in (icon.get_attribute("class") or "")
        rendered = page.evaluate(
            """() => {
              const el = document.querySelector('.fn[data-view="mon-timing"] i.ti');
              if (!el) return null;
              const cs = getComputedStyle(el, ':before');
              return {content: cs.content, font: cs.fontFamily,
                      loaded: document.fonts.check('16px tabler-icons')};
            }"""
        )
        assert rendered and rendered["font"] == "tabler-icons"
        assert rendered["content"] not in ("none", "normal", "")
        assert rendered["loaded"] is True
        view = page.locator("#v-mon-timing")
        assert view.is_visible()
        assert view.locator('[data-timing-filter]').count() == 1
        assert view.locator('[data-timing-table]').count() == 1
        assert view.locator('[data-tm-cache]').count() == 1
        assert view.locator('[data-act="export"][data-k="apitiming"]').count() == 1
        # 缓存状态筛选可触发加载
        view.locator('[data-tm-cache]').select_option("memory")
        view.locator('[data-act="timing-filter"]').click()
        page.wait_for_timeout(300)
        assert page._js_errors == []

    def test_ops_api_timing_batch_delete(self, page, tmp_path):
        """看板接口耗时：勾选/全选/批量删除可用，删除后汇总与明细同步刷新。"""
        db = tmp_path / "output" / "market_data.db"
        # 清掉页面加载时中间件异步落库的记录，只保留本用例种子数据
        with storage.connect(db) as conn:
            conn.execute("DELETE FROM api_timing")
        day = time.strftime("%Y-%m-%d")
        rows = [{
            "biz_key": f"webui-{i}", "req_time": f"{day} 10:00:0{i}",
            "path": "/api/dashboard/macro", "status_code": 200,
            "duration_ms": 100 + i, "cache_status": "memory", "params": "{}",
        } for i in range(5)]
        storage.append_api_timing(db, rows)

        page.locator('.mod[data-mod="ops"]').click()
        page.locator('.fn[data-view="mon-timing"]').click()
        page.wait_for_timeout(600)
        view = page.locator("#v-mon-timing")
        del_btn = view.locator('[data-act="timing-delete"]')
        assert del_btn.is_disabled(), "未勾选时删除按钮应禁用"

        first = view.locator('[data-tm-key="webui-0"]')
        third = view.locator('[data-tm-key="webui-2"]')
        assert first.count() == 1 and third.count() == 1
        first.check()
        third.check()
        assert del_btn.is_enabled()
        assert "(2)" in del_btn.inner_text()

        # 表头全选 / 取消全选同步按钮计数
        all_box = view.locator('[data-tm-all]')
        all_box.check()
        n = view.locator('[data-tm-key]').count()
        assert f"({n})" in del_btn.inner_text()
        all_box.uncheck()
        assert del_btn.is_disabled()

        # 勾选一条并确认删除
        first.check()
        page.on("dialog", lambda d: d.accept())
        del_btn.click()
        page.wait_for_function(
            '''() => !document.querySelector('[data-tm-key="webui-0"]')''',
            timeout=10000)
        left = set(storage.read_api_timing(db)["biz_key"])
        assert "webui-0" not in left
        assert "webui-2" in left, "未勾选的记录不得被删除"
        assert del_btn.is_disabled()
        assert page._js_errors == []

    def test_ops_api_timing_defaults_to_last_three_days(self, page, tmp_path):
        """调用明细默认查询最近 3 天（含今天），日期框与请求参数必须一致。"""
        from datetime import date, timedelta

        db = tmp_path / "output" / "market_data.db"
        storage.append_api_timing(db, [{
            "biz_key": "timing-default-3d", "req_time": f"{time.strftime('%Y-%m-%d')} 10:00:00",
            "path": "/api/dashboard/macro", "status_code": 200,
            "duration_ms": 100, "cache_status": "memory", "params": "{}",
        }])
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url) if "/api/monitor/api-timing?" in r.url else None)
        page.locator('.mod[data-mod="ops"]').click()
        page.locator('.fn[data-view="mon-timing"]').click()
        page.wait_for_function(
            "() => document.querySelectorAll('[data-tm-key]').length > 0", timeout=15000)
        expected = (date.today() - timedelta(days=2)).isoformat()
        view = page.locator("#v-mon-timing")
        assert view.locator('[data-tm-start]').input_value() == expected
        assert any(f"start={expected}" in u for u in reqs), reqs[:3]
        assert page._js_errors == []


class TestDashboardNewViews:
    """估值导航页与 ETF 维度标签切换（空数据也应能渲染，无 JS 异常）。"""

    def test_financing_dashboard_nav_and_adaptive_charts(self, page, tmp_path):
        """数据看板·融资回报：5 图年度序列，纵轴自适应且最小值下方留白。"""
        _open_financing_with_data(page, tmp_path)
        _switch(page, "dashfinancing")
        view = page.locator("#v-dashfinancing")
        page.wait_for_function("""() => {
          const cards = [...document.querySelectorAll('#v-dashfinancing [data-chart-card]')];
          if (cards.length !== 5) return false;
          return cards.every(card => {
            const dom = card.querySelector('.chart-box');
            const ins = dom && echarts.getInstanceByDom(dom);
            return !!(ins && (ins.getOption().yAxis || []).length > 0);
          });
        }""", timeout=30000)
        ids = view.locator("[data-chart-card]").evaluate_all(
            "els => els.map(el => el.dataset.chartCard)")
        assert ids == ["fin_scale_return", "fin_scale", "fin_counts",
                       "fin_coverage", "fin_buyback_usage"]
        titles = [t.strip() for t in view.locator("[data-chart-card] h3").all_inner_texts()]
        assert any("图1：融资、回报与股东减持" in t for t in titles)
        assert any("图2：融资规模" in t for t in titles)
        assert any("图3：融资回报公司家数" in t for t in titles)
        assert any("图4：回报规模" in t for t in titles)
        assert any("图5：回购用途" in t for t in titles)
        assert view.locator("[data-range-start]").count() == 0  # 年度序列不显示日期区间
        assert view.locator(".ctl-params").count() == 0  # 数据来源/纵轴说明字样已移除
        assert "数据来源：融资回报人工导入模板" not in view.inner_text()
        assert "纵轴自适应" not in view.inner_text()
        assert (view.locator("[data-dash-meta]").inner_text() or "").strip() == ""

        c1_series = page.evaluate("""() => {
          const dom = document.querySelector('#v-dashfinancing [data-chart-card="fin_scale_return"] .chart-box');
          const ins = echarts.getInstanceByDom(dom);
          return (ins.getOption().series || []).map(s => s.name);
        }""")
        assert c1_series == ["融资规模", "回报规模", "股东减持规模"]
        c2_series = page.evaluate("""() => {
          const dom = document.querySelector('#v-dashfinancing [data-chart-card="fin_scale"] .chart-box');
          const ins = echarts.getInstanceByDom(dom);
          return (ins.getOption().series || []).map(s => s.name);
        }""")
        assert c2_series == ["IPO募资", "定增募资", "股东减持规模",
                             "定增占股权融资%", "减持占股权融资%"]
        c4_series = page.evaluate("""() => {
          const dom = document.querySelector('#v-dashfinancing [data-chart-card="fin_coverage"] .chart-box');
          const ins = echarts.getInstanceByDom(dom);
          return (ins.getOption().series || []).map(s => s.name);
        }""")
        assert c4_series == ["分红规模", "回购规模", "分红覆盖率%", "回购覆盖率%"]
        red_share = page.evaluate("""() => {
          const dom = document.querySelector('#v-dashfinancing [data-chart-card="fin_scale"] .chart-box');
          const ins = echarts.getInstanceByDom(dom);
          const opt = ins.getOption();
          const series = (opt.series || [])[4] || {};
          const cats = ((opt.xAxis || [])[0] || {}).data || [];
          const idx = cats.indexOf('2025');
          const v = idx >= 0 ? (series.data || [])[idx] : null;
          return v && typeof v === 'object' ? v.value : v;
        }""")
        assert red_share == 25.0  # 图2 减持占股权融资% 有数据（取减持明细）

        info = page.evaluate("""() => {
          const view = document.querySelector('#v-dashfinancing');
          return [...view.querySelectorAll('[data-chart-card]')].map(card => {
            const dom = card.querySelector('.chart-box');
            const ins = echarts.getInstanceByDom(dom);
            const opt = ins.getOption();
            const axes = opt.yAxis || [];
            const series = opt.series || [];
            return axes.map((a, ai) => {
              const vals = [];
              series.forEach(s => {
                if ((s.yAxisIndex || 0) !== ai) return;
                (s.data || []).forEach(v => {
                  const raw = (v && typeof v === 'object' && 'value' in v) ? v.value : v;
                  if (raw != null && raw !== '' && Number.isFinite(Number(raw))) vals.push(Number(raw));
                });
              });
              const extent = ins.getModel().getComponent('yAxis', ai).axis.scale.getExtent();
              return {scale: a.scale === true, minVal: Math.min(...vals), axisMin: extent[0],
                      name: a.name || ''};
            });
          });
        }""")
        assert [len(axes) for axes in info] == [1, 2, 1, 2, 1]
        for axes in info:
            for ax in axes:
                assert ax["scale"] is True, ax
                assert ax["axisMin"] < ax["minVal"], ax  # 最小值与横轴之间留有空间
        assert any(ax["name"] == "占比 (%)" for ax in info[1])
        assert any(ax["name"] == "覆盖率 (%)" for ax in info[3])
        assert page._js_errors == []

    def test_valuation_nav_and_cards(self, page):
        assert "dashval" in page.evaluate("Object.keys(VIEWS)")
        _switch(page, "dashval")
        view = page.locator("#v-dashval")
        # 旧通道图与 4 张多窗口百分位图已移除，改为七指标各一图（含中证红利 3 图）
        assert view.locator('[data-chart-card="val_fed_band"]').count() == 0
        assert view.locator('[data-chart-card="val_fed_percentile"]').count() == 0
        # 顶部指数 Tab：估值总览（新增，默认）/ 万得全A / 沪深300 / 上证指数 / 中证红利 / 科技 / 中小盘 / 海外
        tabs = view.locator(".val-dim-tab")
        assert tabs.count() == 8
        assert [tabs.nth(i).inner_text().strip() for i in range(8)] == [
            "估值总览", "万得全A", "沪深300", "上证指数", "中证红利", "科技", "中小盘", "海外"]
        assert tabs.nth(0).evaluate("el => el.classList.contains('active')")
        assert view.locator("[data-val-overview] .vo-table tbody tr").count() == 29
        # 切到万得全A Tab：展示 4 张图（风险溢价率/股息溢价率/PE/PB），标题按 Tab 内重编为图1~图4
        tabs.nth(1).click()
        page.wait_for_function(
            "() => document.querySelectorAll('#v-dashval [data-chart-card]').length === 4",
            timeout=15000)
        wind_cards = view.locator("[data-chart-card]")
        assert wind_cards.count() == 4
        assert [wind_cards.nth(i).get_attribute("data-chart-card") for i in range(4)] == [
            "val_wind_fed", "val_wind_dividend", "val_pe_wind_a", "val_pb_wind_a"]
        assert [c.locator("h3").inner_text() for c in wind_cards.all()] == [
            "图1：万得全A风险溢价率", "图2：万得全A股息溢价率",
            "图3：万得全APE", "图4：万得全APB"]
        # 后端按 Tab(dim) 只返回当前图的切片数据，并回传 meta.actual / meta.available；
        # 日期框保留用户/快捷选择的区间，不再被改写成数据首末交易日
        info = page.evaluate("""() => {
          const dates = (State.DB.valuation?.charts||[]).flatMap(c => (c.series||[]).flatMap(s => (s.data||[]).map(p=>p[0])))
            .filter(d => /^\\d{4}-\\d{2}-\\d{2}$/.test(d));
          const v = document.querySelector('.view.active');
          const meta = State.DB.valuation?.meta || {};
          return {min:dates.reduce((a,b)=>a<b?a:b), max:dates.reduce((a,b)=>a>b?a:b),
                  start:v.querySelector('[data-range-start]').value,
                  end:v.querySelector('[data-range-end]').value,
                  stateLast:State.LAST,
                  ids:(State.DB.valuation?.charts||[]).map(c=>c.id),
                  meta:meta,
                  head:v.querySelector('[data-dash-meta]').textContent};
        }""")
        assert info["ids"] == ["val_wind_fed", "val_wind_dividend",
                               "val_pe_wind_a", "val_pb_wind_a"]
        assert info["meta"]["dim"] == "wind_a"
        assert info["meta"]["actual"] == {"start": info["min"], "end": info["max"], "days": 6}
        assert info["meta"]["available"]["start"] == info["min"]
        assert info["meta"]["available"]["end"] == info["max"]
        assert info["end"] == info["stateLast"]  # 快捷/默认请求的区间原样保留，不被改写
        assert info["head"] == f"实际数据 {info['min']} ~ {info['max']} · 6 个交易日"
        # 快捷区间按数据最新日滚动自然月（与后端同口径），月末对齐
        shifted = page.evaluate("""() => ({
          y1: shiftMonthDate('2026-12-21', -12),
          half: shiftMonthDate('2026-08-31', -6),
          mon: shiftMonthDate('2026-11', -12),
          span: dataSpanFromCharts([{series:[{data:[['2025-12-22',1],['2026-12-21',2]]}]}], true),
        })""")
        assert shifted == {"y1": "2025-12-21", "half": "2026-02-28",
                           "mon": "2025-11", "span": {"start": "2025-12-22", "end": "2026-12-21"}}
        # 每图 4 张 KPI 卡：指标+当前百分位、历史均值、区间分位参考、指数区间表现
        for chart_id in ("val_wind_fed", "val_wind_dividend"):
            card = view.locator(f'[data-chart-card="{chart_id}"]')
            assert card.locator(".val-kpi").count() == 4
            text = card.inner_text()
            for label in ("当前百分位", "历史均值", "区间分位参考", "指数区间表现",
                          "10 分位", "20 分位", "50 分位", "80 分位", "90 分位",
                          "区间涨幅", "最大回撤", "最大涨幅"):
                assert label in text, label
            assert card.locator(".val-kpi").evaluate_all(
                "els => new Set(els.map(e => Math.round(e.getBoundingClientRect().top))).size") == 1
        # 切到沪深300 Tab：5 张图（权益溢价 2 + PE/PB/ROE 各 1）
        tabs.nth(2).click()
        page.wait_for_function("() => document.querySelectorAll('#v-dashval [data-chart-card]').length === 5", timeout=15000)
        assert [c.get_attribute("data-chart-card") for c in view.locator("[data-chart-card]").all()] == [
            "val_hs300_fed", "val_hs300_dividend", "val_pe_hs300",
            "val_pb_hs300", "val_roe_hs300"]
        assert view.locator('[data-chart-card="val_hs300_fed"] h3').inner_text() == "图1：沪深300风险溢价率"
        assert view.locator('[data-chart-card="val_pe_hs300"] h3').inner_text() == "图3：沪深300PE"
        assert view.locator('[data-chart-card="val_pb_hs300"] h3').inner_text() == "图4：沪深300PB"
        assert view.locator('[data-chart-card="val_roe_hs300"] h3').inner_text() == "图5：沪深300ROE"
        assert view.locator(".val-dim-tab.active").inner_text().strip() == "沪深300"
        # 切到上证指数 Tab：3 张图（PE/PB/ROE）
        tabs.nth(3).click()
        page.wait_for_function("() => document.querySelectorAll('#v-dashval [data-chart-card]').length === 3", timeout=15000)
        assert [c.get_attribute("data-chart-card") for c in view.locator("[data-chart-card]").all()] == [
            "val_pe_sh", "val_pb_sh", "val_roe_sh"]
        assert [c.locator("h3").inner_text() for c in view.locator("[data-chart-card]").all()] == [
            "图1：上证指数PE", "图2：上证指数PB", "图3：上证指数ROE"]
        assert view.locator(".val-dim-tab.active").inner_text().strip() == "上证指数"
        # 切到中证红利 Tab：6 张图（权益溢价 3 + PE/PB/ROE）
        tabs.nth(4).click()
        page.wait_for_function("() => document.querySelectorAll('#v-dashval [data-chart-card]').length === 6", timeout=15000)
        assert [c.get_attribute("data-chart-card") for c in view.locator("[data-chart-card]").all()] == [
            "val_csi_dividend_fed", "val_csi_dividend_yield", "val_csi_dividend",
            "val_pe_zzhl", "val_pb_zzhl", "val_roe_zzhl"]
        assert [c.locator("h3").inner_text() for c in view.locator("[data-chart-card]").all()] == [
            "图1：中证红利风险溢价率", "图2：中证红利股息率", "图3：中证红利股息溢价率",
            "图4：中证红利PE", "图5：中证红利PB", "图6：中证红利ROE"]
        assert view.locator(".val-dim-tab.active").inner_text().strip() == "中证红利"
        # 切到科技 Tab：9 张图（3 PE + 3 PB + 3 ROE），按 Tab 内重编图1~图9
        tabs.nth(5).click()
        page.wait_for_function("() => document.querySelectorAll('#v-dashval [data-chart-card]').length === 9", timeout=15000)
        assert [c.get_attribute("data-chart-card") for c in view.locator("[data-chart-card]").all()] == [
            "val_pe_kc50", "val_pe_cyb", "val_pe_kczz",
            "val_pb_kc50", "val_pb_cyb", "val_pb_kczz",
            "val_roe_kc50", "val_roe_cyb", "val_roe_kczz"]
        assert [c.locator("h3").inner_text() for c in view.locator("[data-chart-card]").all()] == [
            "图1：科创50PE", "图2：创业板指PE", "图3：科创综指PE",
            "图4：科创50PB", "图5：创业板指PB", "图6：科创综指PB",
            "图7：科创50ROE", "图8：创业板指ROE", "图9：科创综指ROE"]
        kc_text = view.locator('[data-chart-card="val_pe_kc50"]').inner_text()
        assert "45.00 倍" in kc_text and "PE" in kc_text
        pb_text = view.locator('[data-chart-card="val_pb_kc50"]').inner_text()
        assert "6.50 倍" in pb_text and "PB" in pb_text
        roe_text = view.locator('[data-chart-card="val_roe_kc50"]').inner_text()
        assert "12.50 %" in roe_text and "ROE" in roe_text
        # 切到中小盘 / 海外 Tab
        tabs.nth(6).click()
        page.wait_for_function("() => !!document.querySelector('#v-dashval [data-chart-card=\"val_pe_csi500\"]')", timeout=15000)
        assert [c.get_attribute("data-chart-card") for c in view.locator("[data-chart-card]").all()] == [
            "val_pe_csi500", "val_pe_csi1000", "val_pe_csi2000",
            "val_pb_csi500", "val_pb_csi1000", "val_pb_csi2000",
            "val_roe_zz500", "val_roe_zz1000", "val_roe_zz2000"]
        assert view.locator('[data-chart-card="val_pe_csi500"] h3').inner_text() == "图1：中证500PE"
        tabs.nth(7).click()
        page.wait_for_function("() => !!document.querySelector('#v-dashval [data-chart-card=\"val_pe_ndx\"]')", timeout=15000)
        assert [c.get_attribute("data-chart-card") for c in view.locator("[data-chart-card]").all()] == [
            "val_pe_ndx", "val_pe_spx",
            "val_pb_ndx", "val_pb_spx", "val_roe_ndx", "val_roe_spx"]
        assert [c.locator("h3").inner_text() for c in view.locator("[data-chart-card]").all()][:2] == [
            "图1：纳斯达克100PE", "图2：标普500PE"]
        assert "中证红利" not in view.locator("[data-chart-card]").first.inner_text()
        # 顶部旧摘要卡片/矩阵不再渲染
        assert view.locator("[data-val-summary]").count() == 0
        assert view.locator("[data-val-pct-summary]").count() == 0
        # 默认时间区间 = 近3年（快捷按钮高亮 36，请求带 months=36）
        assert view.locator('.seg-btn.active[data-months]').get_attribute("data-months") == "36"
        page.wait_for_function(
            "() => (State.DASH_GROUP_KEYS.valuation || '').includes('months=36')",
            timeout=15000)
        # 底部指标含义与口径说明
        notes = view.locator("[data-val-notes]")
        assert notes.count() == 1
        notes_text = notes.inner_text()
        assert "风险溢价率" in notes_text and "股息溢价率" in notes_text and "百分位" in notes_text
        assert "中证红利" in notes_text and "股息率" in notes_text
        assert page._js_errors == []

    def test_valuation_overview_tab_table(self, page):
        """估值总览 Tab：默认进入；12 指数 29 行 PE/PB + 中证红利 3 项 + 沪深300 2 项，
        含估值状态列、★/◆ 突出显示、沪深300 不含股息率；该 Tab 隐藏日期工具栏且不随区间变化。"""
        _switch(page, "dashval")
        view = page.locator("#v-dashval")
        page.wait_for_selector("#v-dashval [data-val-overview] .vo-table", timeout=15000)
        assert view.locator(".val-dim-tab.active").inner_text().strip() == "估值总览"
        ov = view.locator("[data-val-overview]")
        # 顶部 4 张汇总卡（无「额外展示」卡）
        assert ov.locator(".vo-stat").count() == 4
        # 表头含「估值状态」列
        head = ov.locator(".vo-table thead").inner_text()
        for label in ("指数", "指标", "当前值", "估值状态",
                      "近3年百分位", "近5年百分位", "近10年百分位", "数据截至"):
            assert label in head, label
        # 12 个指数分组，共 29 行
        assert [x.strip() for x in ov.locator(".vo-idx-name").all_inner_texts()] == [
            "万得全A", "上证指数", "沪深300", "中证红利", "科创50", "科创综指",
            "创业板指", "中证500", "中证1000", "中证2000", "纳斯达克100", "标普500"]
        rows = ov.locator(".vo-table tbody tr")
        assert rows.count() == 29
        # 沪深300 不含股息率；中证红利含股息率
        hs_metrics = page.evaluate("""() => [...document.querySelectorAll(
            '#v-dashval [data-val-overview] tr[data-vo-index="沪深300"]')]
            .map(el => el.dataset.voMetric)""")
        csi_metrics = page.evaluate("""() => [...document.querySelectorAll(
            '#v-dashval [data-val-overview] tr[data-vo-index="中证红利"]')]
            .map(el => el.dataset.voMetric)""")
        assert hs_metrics == ["PE", "PB", "风险溢价率", "股息溢价率"]
        assert csi_metrics == ["PE", "PB", "风险溢价率", "股息率", "股息溢价率"]
        assert ov.locator("tr.vo-prem-row").count() == 5
        # 估值状态列每行都有徽标
        assert ov.locator(".vo-status").count() == 29
        # ★ 金色突出行 / ◆ 蓝色区别行
        assert page.evaluate("""() => [...document.querySelectorAll(
            '#v-dashval [data-val-overview] tr.vo-hl-row')]
            .map(el => el.dataset.voIndex + '/' + el.dataset.voMetric)""") == [
            "沪深300/风险溢价率", "中证红利/股息溢价率"]
        assert page.evaluate("""() => [...document.querySelectorAll(
            '#v-dashval [data-val-overview] tr.vo-focus-row')]
            .map(el => el.dataset.voIndex + '/' + el.dataset.voMetric)""") == [
            "上证指数/PE", "科创50/PE", "创业板指/PE"]
        # 行内数值与百分位格已渲染（6 个样本窗口均不足阈值 → 带 *）
        first_row = rows.first
        assert "19.57" in first_row.inner_text() or "18.50" in first_row.inner_text()
        assert first_row.locator(".vo-pct-num").count() == 3
        assert ov.locator(".vo-short").count() >= 29
        # 口径注释包含关键说明
        note = ov.locator(".vo-note").inner_text()
        assert "沪深300 追加" in note and "不含股息率" in note and "29 行" in note
        # 该 Tab 隐藏日期工具栏与旧底部指标说明；不随顶部日期区间变化（请求不带 start/end）
        assert not view.locator(".ctl-params").is_visible()
        assert not view.locator("[data-val-notes]").is_visible()
        assert "dim=overview" in page.evaluate("State.DASH_GROUP_KEYS.valuation || ''")
        assert "start=" not in page.evaluate("State.DASH_GROUP_KEYS.valuation || ''")
        assert "数据截至 PE/PB" in view.locator("[data-dash-meta]").inner_text()
        # 切到万得全A 恢复图表与工具栏/说明，再切回估值总览
        view.locator('.val-dim-tab[data-val-dim="wind_a"]').click()
        page.wait_for_function(
            "() => document.querySelectorAll('#v-dashval [data-chart-card]').length === 4",
            timeout=15000)
        assert view.locator("[data-val-overview]").count() == 0
        assert view.locator(".ctl-params").is_visible()
        assert view.locator("[data-val-notes]").is_visible()
        view.locator('.val-dim-tab[data-val-dim="overview"]').click()
        page.wait_for_selector("#v-dashval [data-val-overview] .vo-table", timeout=15000)
        assert page._js_errors == []

    def test_valuation_custom_range_validation_and_empty_state(self, page):
        """估值自定义区间：前端拦截非法日期并提示；合法区间原样回显，无数据区间显示空态。"""
        _switch(page, "dashval")
        view = page.locator("#v-dashval")
        # 默认 Tab 为估值总览（表格，无日期工具栏）；切到万得全A 再测日期区间
        view.locator('.val-dim-tab[data-val-dim="wind_a"]').click()
        page.wait_for_selector('#v-dashval [data-chart-card="val_wind_fed"]')
        hint = view.locator("[data-range-hint]")

        # 结束日期晚于最新数据日：拦截提示且不发请求（meta 仍为上次有效结果）
        view.locator("[data-range-end]").fill("2026-12-31")
        view.locator("[data-range-end]").dispatch_event("change")
        page.wait_for_timeout(150)
        assert "结束日期不能晚于最新数据日 2026-10-26" in hint.inner_text()
        assert page.evaluate("State.DB.valuation.meta.actual.end") == "2026-10-26"

        # 先改结束日再改开始日 → 精确区间 2026-10-21 ~ 2026-10-23
        view.locator("[data-range-end]").fill("2026-10-23")
        view.locator("[data-range-end]").dispatch_event("change")
        page.wait_for_function(
            "() => State.DB.valuation?.meta?.actual?.end === '2026-10-23'", timeout=15000)
        view.locator("[data-range-start]").fill("2026-10-21")
        view.locator("[data-range-start]").dispatch_event("change")
        page.wait_for_function(
            "() => (State.DB.valuation?.meta?.actual?.start || '') === '2026-10-21'", timeout=15000)
        res = page.evaluate("""() => ({
            start: document.querySelector('#v-dashval [data-range-start]').value,
            end: document.querySelector('#v-dashval [data-range-end]').value,
            meta: State.DB.valuation.meta,
            hint: document.querySelector('#v-dashval [data-range-hint]').textContent,
            head: document.querySelector('#v-dashval [data-dash-meta]').textContent,
        })""")
        assert res["start"] == "2026-10-21" and res["end"] == "2026-10-23"
        assert res["meta"]["actual"] == {
            "start": "2026-10-21", "end": "2026-10-23", "days": 3}
        assert res["meta"]["requested"]["start"] == "2026-10-21"
        assert res["hint"] == "已进入自定义日期范围"
        assert "实际数据 2026-10-21 ~ 2026-10-23" in res["head"]

        # 开始日期晚于结束日期：拦截提示，不覆盖上次有效 meta
        view.locator("[data-range-start]").fill("2026-10-27")
        view.locator("[data-range-start]").dispatch_event("change")
        page.wait_for_timeout(150)
        assert "开始日期不能晚于结束日期" in hint.inner_text()
        assert page.evaluate("State.DB.valuation.meta.actual.end") == "2026-10-23"

        # 无数据区间（周末 2026-10-24 ~ 2026-10-25）：空态 + 日期框保留用户所选
        view.locator("[data-range-end]").fill("2026-10-25")
        view.locator("[data-range-end]").dispatch_event("change")
        page.wait_for_timeout(100)
        view.locator("[data-range-start]").fill("2026-10-24")
        view.locator("[data-range-start]").dispatch_event("change")
        page.wait_for_function(
            "() => State.DB.valuation?.meta?.actual?.days === 0", timeout=15000)
        page.wait_for_selector("#v-dashval [data-val-empty]")
        assert "该区间无数据" in view.locator("[data-val-empty]").inner_text()
        assert view.locator("[data-range-start]").input_value() == "2026-10-24"
        assert view.locator("[data-range-end]").input_value() == "2026-10-25"
        assert "所选区间无数据" in view.locator("[data-dash-meta]").inner_text()
        assert page._js_errors == []

    def test_valuation_stats_chart_series_and_tooltip(self, page):
        """估值图：指标 + 均值 + 10/20/50/80/90 分位参考线 + 右轴黄线指数；tooltip 区分 % 与 点。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:700px;height:360px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'val_hs300_fed', layout:'valuation_stats', metric_label:'风险溢价率', index_name:'沪深300',
            stats:{date:'2026-11-22', n:5, value:8.0, mean:6.0,
                   p10:4.4, p20:4.8, p50:6.0, p80:7.2, p90:7.6, cur_pct:90.0},
            y_axes:[{name:'风险溢价率 (%)',position:'left'},{name:'沪深300 (点)',position:'right'}],
            series:[
              {name:'风险溢价率',type:'line',y_axis_index:0,
               data:[['2026-11-20',6.0],['2026-11-21',7.0],['2026-11-22',8.0]]},
              {name:'沪深300',type:'line',y_axis_index:1,
               data:[['2026-11-20',4100.5],['2026-11-21',4102.0],['2026-11-22',4105.0]]},
            ],
          };
          const ins = renderValuationStatsNode(node, chart, 0);
          const opt = ins.getOption();
          const tt = Array.isArray(opt.tooltip) ? opt.tooltip[0] : opt.tooltip;
          const tip = tt.formatter([
            {axisValueLabel:'2026-11-22',seriesName:'风险溢价率',value:8.0,marker:'<span>●</span>'},
            {axisValueLabel:'2026-11-22',seriesName:'历史均值',value:6.0,marker:'<span>●</span>'},
            {axisValueLabel:'2026-11-22',seriesName:'沪深300',value:4105.0,marker:'<span>●</span>'},
          ]);
          const res = {
            axisNames:(opt.yAxis||[]).map(a=>a.name),
            axisPositions:(opt.yAxis||[]).map(a=>a.position||'left'),
            series:(opt.series||[]).map(s=>[s.name,s.yAxisIndex==null?0:s.yAxisIndex,
                    (s.lineStyle||{}).color]),
            tip,
          };
          node.remove();
          return res;
        }""")
        assert out["axisNames"] == ["风险溢价率 (%)", "沪深300 (点)"]
        assert out["axisPositions"] == ["left", "right"]
        names = [s[0] for s in out["series"]]
        assert names == ["风险溢价率", "历史均值", "10分位值", "20分位值", "50分位值",
                         "80分位值", "90分位值", "沪深300"]
        assert ["10分位值", 0, "#22d3ee"] in out["series"]
        assert ["90分位值", 0, "#f472b6"] in out["series"]
        assert ["沪深300", 1, "#ffe066"] in out["series"]
        assert "8 %" in out["tip"]
        assert "4,105 点" in out["tip"] or "4105 点" in out["tip"]
        assert page._js_errors == []

    def test_valuation_event_marks_and_index_extremes(self, page):
        """估值图：924/1127 竖线仅在区间包含日期时出现；最高/最低点位以 graphic 标注。"""
        out = page.evaluate("""() => {
          const mkNode = () => {
            const node = document.createElement('div');
            node.style.cssText = 'width:700px;height:360px;position:absolute;left:-9999px;top:0';
            document.body.appendChild(node);
            return node;
          };
          const base = {
            id:'val_wind_fed', layout:'valuation_stats', metric_label:'风险溢价率',
            index_name:'万得全A', metric_unit:'%',
            stats:{date:'2026-12-01', n:5, value:4.0, mean:3.5, p10:2.5, p20:2.8,
                   p50:3.5, p80:4.2, p90:4.6, cur_pct:70.0,
                   index_return:{pct:10.0,
                     high:{date:'2024-09-24', value:7200},
                     low:{date:'2026-11-27', value:3800}}},
            series:[
              {name:'风险溢价率',type:'line',y_axis_index:0,
               data:[['2024-09-23',4.2],['2024-09-24',4.0],['2026-11-26',3.6],
                     ['2026-11-27',3.4],['2026-12-01',4.0]]},
              {name:'万得全A',type:'line',y_axis_index:1,
               data:[['2024-09-23',7000],['2024-09-24',7200],['2026-11-26',3900],
                     ['2026-11-27',3800],['2026-12-01',4000]]},
            ],
          };
          const node = mkNode();
          const ins = renderValuationStatsNode(node, base, 0);
          const opt = ins.getOption();
          const marks = ((opt.series[0]||{}).markLine||{}).data || [];
          const walk = nodes => (nodes||[]).flatMap(n => n.elements ? walk(n.elements) : (n.children ? [n, ...walk(n.children)] : [n]));
          const texts = walk(opt.graphic).filter(n => n.type === 'text').map(n => n.style.text);
          node.remove();
          // 区间不含 924/1127：不画竖线；极值点日期不在区间内也不画标注
          const node2 = mkNode();
          const narrow = {...base, series:base.series.map(s => ({...s,
            data:s.data.filter(p => !['2024-09-24','2026-11-27'].includes(p[0]))}))};
          const ins2 = renderValuationStatsNode(node2, narrow, 0);
          const marks2 = ((ins2.getOption().series[0]||{}).markLine||{}).data || [];
          const g2 = ins2.getOption().graphic || [];
          node2.remove();
          return {marks:marks.map(d => d.label.formatter), texts, marks2:marks2.length, g2:g2.length};
        }""")
        assert out["marks"] == ["924", "1127"]
        assert any("最高 7,200" in t for t in out["texts"]), out["texts"]
        assert any("最低 3,800" in t for t in out["texts"]), out["texts"]
        assert out["marks2"] == 0 and out["g2"] == 0
        assert page._js_errors == []

    def test_valuation_pe_chart_unit_and_tooltip(self, page):
        """指数 PE 图：KPI/坐标轴/tooltip 使用「倍」，右轴仍为指数点位。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:700px;height:360px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'val_pe_kc50', layout:'valuation_stats', metric_label:'PE', metric_unit:'倍',
            index_name:'科创50', dim:'tech',
            stats:{date:'2026-10-26', n:6, value:45.0, mean:42.5,
                   p10:40.5, p20:41.0, p50:42.5, p80:44.0, p90:44.5, cur_pct:92.86},
            series:[
              {name:'PE',type:'line',y_axis_index:0,
               data:[['2026-10-25',44.0],['2026-10-26',45.0]]},
              {name:'科创50',type:'line',y_axis_index:1,
               data:[['2026-10-25',1300.0],['2026-10-26',1310.0]]},
            ],
          };
          const kpi = valuationKpiHtml(chart);
          const ins = renderValuationStatsNode(node, chart, 0);
          const opt = ins.getOption();
          const tt = Array.isArray(opt.tooltip) ? opt.tooltip[0] : opt.tooltip;
          const tip = tt.formatter([
            {axisValueLabel:'2026-10-26',seriesName:'PE',value:45.0,marker:'<span>●</span>'},
            {axisValueLabel:'2026-10-26',seriesName:'科创50',value:1310.0,marker:'<span>●</span>'},
          ]);
          const res = {kpi, tip, axis:(opt.yAxis||[]).map(a=>a.name),
                       labelFmt:(opt.yAxis||[])[0].axisLabel.formatter(45)};
          node.remove();
          return res;
        }""")
        assert "45.00 倍" in out["kpi"] and "当前百分位" in out["kpi"]
        assert "45.00 %" not in out["kpi"] and "92.86%" in out["kpi"]
        assert out["axis"] == ["PE (倍)", "科创50 (点)"]
        assert out["labelFmt"] == "45.0倍"
        assert "45 倍" in out["tip"] or "45.00 倍" in out["tip"]
        assert "1,310 点" in out["tip"]
        assert page._js_errors == []

    def test_valuation_nav_icon_exists(self, page):
        """估值导航图标必须使用 CSS 中真实存在的 ti-gauge，不能是无效的 chart-gauge。"""
        icon_ok = page.evaluate("""() => {
          const item = NAV.dashboard.groups.flatMap(g => g.items).find(x => x.id === 'dashval');
          const cls = item ? 'ti-' + item.icon : '';
          const probe = document.createElement('i');
          probe.className = cls;
          document.body.appendChild(probe);
          const content = getComputedStyle(probe, '::before').content;
          probe.remove();
          return {icon: cls, ok: cls === 'ti-gauge' && content && content !== 'none' && content !== 'normal'};
        }""")
        assert icon_ok["icon"] == "ti-gauge"
        assert icon_ok["ok"] is True

    def test_trade_glance_tab_cards_tables_and_default_entry(self, page):
        """日交易「市场速览」Tab：置顶并设为日交易默认入口；指数表现 8 行（科创50/中证红利高亮）、
        5 张观察角度卡、4 组指标表 + 股指期货矩阵 + 口径注释；隐藏日期工具栏。"""
        page.locator('.mod[data-mod="dashboard"]').click()
        page.wait_for_timeout(250)
        # 左侧导航点「日交易」默认进入市场速览（置顶 Tab）
        page.locator('.fn[data-view="dashtrade"]').click()
        page.wait_for_function(
            "() => document.querySelector('.view.active')?.id === 'v-dashglance'",
            timeout=20000)
        page.wait_for_function(
            "() => !!(State.DB.glance && State.DB.glance.glance)", timeout=20000)
        page.wait_for_selector('#v-dashglance [data-glance]', timeout=15000)
        page.wait_for_timeout(300)
        view = page.locator("#v-dashglance")
        # 顶部 4 个 Tab，市场速览激活；左侧导航仍高亮「日交易」
        tabs = view.locator(".trade-dim-tab")
        assert [b.inner_text() for b in tabs.all()] == [
            "市场速览", "市场成交与两融", "股指期货", "市场宽度与出清度"]
        assert "active" in (view.locator('[data-trade-dim="glance"]').get_attribute("class") or "")
        assert page.evaluate("document.querySelector('.fn.active')?.dataset.view") == "dashtrade"
        assert "市场速览" in view.locator(".card-header h3").first.inner_text()
        # 固定快照：无日期工具栏，请求不带参数
        assert view.locator(".ctl-params").count() == 0
        assert page.evaluate("State.DASH_GROUP_KEYS.glance") == ""
        # 指数表现：8 行（5 A 股 + 纳斯达克100 + 美元指数 + COMEX黄金），高亮 科创50 / 中证红利
        idx_rows = view.locator(".gl-idx-table tbody tr")
        assert idx_rows.count() == 8
        names = [x.strip() for x in view.locator(".gl-idx-name").all_inner_texts()]
        assert names == [
            "上证指数", "沪深300", "科创50", "创业板指", "中证红利",
            "纳斯达克100", "美元指数", "COMEX黄金"]
        hl = view.locator(".gl-idx-table tr.gl-idx-hl")
        assert hl.count() == 2
        assert [x.strip() for x in hl.locator(".gl-idx-name").all_inner_texts()] == [
            "科创50", "中证红利"]
        assert "重点突出：科创50、中证红利" in view.locator(".gl-idx-hl-tag").inner_text()
        # 测试种子无 990001/990002：美元指数/COMEX黄金占位不报错
        usd_row = view.locator('.gl-idx-table tr[data-gl-idx="美元指数"]')
        assert "—" in usd_row.inner_text()
        # 顶部聚焦条 + 5 张观察角度卡
        focus = view.locator(".gl-focus-bar").inner_text()
        for nm in ("全A成交额", "成交集中度前5%", "两融余额", "平均维持担保比例",
                   "20日新高", "20日新低", "20日均线上方占比", "沪深300回撤超50%占比"):
            assert nm in focus, nm
        # 5 条主题色主/副标题区块横幅（无顶部角度色卡总览行）
        assert view.locator(".gl-nav-chip").count() == 0
        assert view.locator(".gl-sec-band").count() == 5
        assert [x.strip() for x in view.locator(".gl-sec-main").all_inner_texts()] == [
            "量能", "杠杆资金", "市场宽度", "出清与情绪", "期指定价"]
        assert [x.strip() for x in view.locator(".gl-sec-subtitle").all_inner_texts()] == [
            "成交额、换手率与参与度", "余额、融资买入与担保", "涨跌、新高新低与均线位置",
            "回撤出清程度、恐贪指数与指数位置", "净仓位、基差与多空比"]
        cards = view.locator(".gl-acard")
        assert cards.count() == 5
        assert [x.strip() for x in view.locator(".gl-ac-title").all_inner_texts()] == [
            "量能", "杠杆资金", "市场宽度", "出清与情绪", "期指定价"]
        for i in range(5):
            assert cards.nth(i).locator(".gl-spark").count() == 1
        # 4 组指标表：行数 5 / 7 / 14 / 6；高亮行合计 8（2+2+3+1）
        for no, n in (("①", 5), ("②", 7), ("③", 14), ("④", 6)):
            assert view.locator(
                f'[data-gl-sec="{no}"] .gl-table tbody tr').count() == n, no
        hl_rows = view.locator(".gl-table tr.gl-hl-row")
        assert hl_rows.count() == 8
        # 每个指标行 2 个分位列（3年/5年）且带样本不足 * 标注
        assert view.locator('.gl-pct-wrap').count() >= 50
        assert view.locator('.gl-short').count() >= 40
        title = view.locator('.gl-pct[title]').first.get_attribute('title')
        assert "分位" in title and "样本" in title
        # 政策常量 / 有效样本数不展示分位（显示 —）
        mg = view.locator('tr[data-gl-row="融资保证金比例"]')
        assert mg.locator(".gl-pct-wrap").count() == 0
        assert "不展示分位" in mg.inner_text()
        # 股指期货矩阵 4 行；无 15 图对照附表
        assert view.locator('[data-gl-sec="futures"] tbody tr').count() == 4
        assert view.locator('[data-gl-sec="futures"] tr[data-gl-fut]').count() == 4
        assert view.locator('[data-gl-sec="inventory"]').count() == 0
        # 口径注释 4 条
        notes = view.locator(".gl-notes .gl-note-row")
        assert notes.count() == 4
        assert [x.strip()[:2] for x in view.locator(".gl-notes .no").all_inner_texts()] == [
            "组织", "口径", "颜色", "实现"]
        assert "trade_risk_premium_raw.close" in view.locator(".gl-notes").inner_text()
        # 切回「市场成交与两融」恢复日期工具栏与 6 张图；再切回市场速览
        _click_tab_and_wait(
            page, '#v-dashglance .trade-dim-tab[data-trade-dim="trade"]', "dashtrade")
        assert page.locator("#v-dashtrade .ctl-params").is_visible()
        page.wait_for_function(
            "() => document.querySelectorAll('#v-dashtrade [data-chart-card]').length === 6",
            timeout=15000)
        _click_tab_and_wait(
            page, '#v-dashtrade .trade-dim-tab[data-trade-dim="glance"]', "dashglance")
        assert page.locator("#v-dashglance [data-glance]").count() == 1
        assert view.locator(".trade-dim-tab.active").inner_text().strip() == "市场速览"
        assert page._js_errors == []

    def test_trade_view_has_no_risk_chart(self, page):
        """风险溢价率在估值、国债收益率在债券；日交易下只保留图1/图2。"""
        _switch(page, "dashtrade")
        view = page.locator("#v-dashtrade")
        assert view.locator('[data-chart-card="trade_market"]').count() == 1
        assert view.locator('[data-chart-card="trade_margin"]').count() == 1
        assert view.locator('[data-chart-card="trade_margin_aux"]').count() == 1
        assert view.locator('[data-chart-card="trade_bond_cn"], [data-chart-card="trade_bond_us"]').count() == 0
        assert view.locator('[data-chart-card="trade_risk"]').count() == 0
        assert page._js_errors == []

    def test_trade_breadth_tab_five_charts(self, page):
        """日交易顶部「市场宽度与出清度」Tab：5 张上下双图 + 分位线 / 阈值线 / 分位 KPI。"""
        page.locator('.mod[data-mod="dashboard"]').click()
        page.wait_for_timeout(250)
        _switch(page, "dashtrade")
        _click_tab_and_wait(
            page, '#v-dashtrade .trade-dim-tab[data-trade-dim="breadth"]', "dashbreadth")
        page.wait_for_function(
            "() => (State.DB.breadth?.charts || []).length === 5", timeout=20000)
        page.wait_for_timeout(600)
        bview = page.locator("#v-dashbreadth")
        assert "市场宽度与出清度" in bview.locator(".card-header h3").first.inner_text()
        assert [b.inner_text() for b in bview.locator(".trade-dim-tab").all()] == [
            "市场速览", "市场成交与两融", "股指期货", "市场宽度与出清度"]
        assert "active" in (bview.locator('[data-trade-dim="breadth"]').get_attribute("class") or "")
        # 左侧导航仍高亮「日交易」
        assert page.evaluate("document.querySelector('.fn.active')?.dataset.view") == "dashtrade"
        ids = page.evaluate(
            "() => [...document.querySelectorAll('#v-dashbreadth [data-chart-card]')]"
            ".map(x => x.dataset.chartCard)")
        assert ids == ["breadth_high", "breadth_low", "breadth_ma_pct",
                       "breadth_ma_cnt", "breadth_hs300_dd50"]
        # 默认区间近 3 年
        assert "active" in (bview.locator('.seg-btn[data-months="36"]').get_attribute("class") or "")
        # 每张图都成功初始化 ECharts
        page.wait_for_function(
            """() => [...document.querySelectorAll('#v-dashbreadth [data-chart-card] .chart-box')]
                 .every(dom => !!(window.echarts && echarts.getInstanceByDom(dom)))""",
            timeout=15000)
        detail = page.evaluate("""() => {
          const out = {};
          document.querySelectorAll('#v-dashbreadth [data-chart-card]').forEach(card => {
            const id = card.dataset.chartCard;
            const ins = echarts.getInstanceByDom(card.querySelector('.chart-box'));
            const o = ins.getOption();
            const vis = (o.series || []).filter(s => !String(s.id || '').startsWith('brthr_'));
            out[id] = {
              grids: (o.grid || []).length,
              axes: (o.yAxis || []).map(a => a.name),
              yAxes: (o.yAxis || []).map(a => ({name: a.name, position: a.position,
                min: a.min, max: a.max, gridIndex: a.gridIndex})),
              zoom: (o.dataZoom || []).map(z => ({type: z.type, xAxisIndex: z.xAxisIndex})),
              legend: (o.legend && o.legend[0] && o.legend[0].data) || [],
              series: vis.map(s => ({
                name: s.name, type: s.type, xAxisIndex: s.xAxisIndex, yAxisIndex: s.yAxisIndex,
                min: (o.yAxis || [])[s.yAxisIndex]?.min,
                hasMarkArea: !!(s.markArea && s.markArea.data && s.markArea.data.length),
                markLine: s.markLine ? s.markLine.data.map(m => ({
                  y: m.yAxis, label: m.label && m.label.formatter })) : null,
                n: (s.data || []).length,
              })),
              kpi: card.querySelector('.breadth-kpi')?.innerText || '',
              ref: card.querySelector('.breadth-pct-ref')?.innerText || '',
              graphic: ((o.graphic && o.graphic[0] && o.graphic[0].elements) || []).length,
            };
          });
          // 图1 tooltip 文本校验
          const ins1 = echarts.getInstanceByDom(
            document.querySelector('[data-chart-card="breadth_high"] .chart-box'));
          const tt1 = ins1.getOption().tooltip;
          const tip1 = (Array.isArray(tt1) ? tt1[0] : tt1).formatter([
            {axisValue: '2026-10-23'}]);
          // 图5 tooltip 文本校验（含只数 / 有效样本）
          const ins5 = echarts.getInstanceByDom(
            document.querySelector('[data-chart-card="breadth_hs300_dd50"] .chart-box'));
          const tt5 = ins5.getOption().tooltip;
          const tip5 = (Array.isArray(tt5) ? tt5[0] : tt5).formatter([
            {axisValue: '2026-10-26'}]);
          return {charts: out, tip1, tip5};
        }""")
        charts = detail["charts"]
        # 全部上下双 grid，横轴 inside + slider 联动 [0,1]
        for cid, c in charts.items():
            assert c["grids"] == 2, cid
            assert [z["type"] for z in c["zoom"]] == ["inside", "slider"], cid
            assert all(z["xAxisIndex"] == [0, 1] for z in c["zoom"]), cid
            assert len(c["series"]) >= 2, cid

        high = charts["breadth_high"]
        assert high["axes"][0] == "上证指数 (点)"
        # 图1 上图右侧叠加恐贪指数轴：0–100 从 0 开始
        assert high["axes"][2] == "恐贪指数 (0–100)"
        assert high["yAxes"][2]["position"] == "right"
        assert high["yAxes"][2]["min"] == 0 and high["yAxes"][2]["max"] == 100
        assert high["yAxes"][2]["gridIndex"] == 0
        assert high["legend"] == ["20日新高", "60日新高", "120日新高", "恐贪指数"]
        assert [s["name"] for s in high["series"]] == [
            "20日新高", "60日新高", "120日新高", "上证指数", "恐贪指数"]
        assert [s["yAxisIndex"] for s in high["series"]] == [1, 1, 1, 0, 2]
        fg_s = high["series"][4]
        assert fg_s["hasMarkArea"] is True and fg_s["min"] == 0
        # 每个序列各自叠加 P90 / P50 两条 markLine
        for s in high["series"][:3]:
            assert s["markLine"] and len(s["markLine"]) == 2, s["name"]
        assert "分位" in high["kpi"] and "P90" in high["ref"] and "P50" in high["ref"]
        assert "上证指数" in high["kpi"]
        assert "恐贪指数" in high["kpi"] and "中立" in high["kpi"]
        assert high["graphic"] >= 2
        assert "20日新高" in detail["tip1"] and "上证指数" in detail["tip1"]
        assert "恐贪指数" in detail["tip1"] and "中立" in detail["tip1"]

        low = charts["breadth_low"]
        assert low["legend"] == ["20日新低", "60日新低", "120日新低"]
        assert "P90" in low["ref"] and "分位" in low["kpi"]

        pct = charts["breadth_ma_pct"]
        assert pct["axes"][1] == "均线上方占比 (%)"
        assert any(m["y"] == 50 and m["label"] == "50% 分界线"
                   for m in pct["series"][0]["markLine"])

        cnt = charts["breadth_ma_cnt"]
        assert pct["series"][0]["type"] == "line"
        assert all(s["type"] == "bar" for s in cnt["series"][:3])
        assert cnt["series"][0]["min"] == 0
        assert cnt["axes"][1] == "均线上方家数 (家)"

        dd50 = charts["breadth_hs300_dd50"]
        assert dd50["axes"][0] == "沪深300 (点)"
        assert dd50["series"][0]["type"] == "line"
        assert any(m["y"] == 20 and m["label"] == "20% 阈值线"
                   for m in dd50["series"][0]["markLine"])
        assert "回撤超50%只数 / 有效样本" in detail["tip5"]
        assert "回撤超50%占比" in dd50["kpi"] and "只" in dd50["kpi"]
        assert page._js_errors == []

    def test_trade_top_tabs_and_futures_four_charts(self, page):
        """日交易下顶部标签：市场成交与两融 / 股指期货；期货页 4 张上下双图 + 可滚动横轴。"""
        page.locator('.mod[data-mod="dashboard"]').click()
        page.wait_for_timeout(250)
        _switch(page, "dashtrade")
        view = page.locator("#v-dashtrade")
        assert [b.inner_text() for b in view.locator(".trade-dim-tab").all()] == [
            "市场速览", "市场成交与两融", "股指期货", "市场宽度与出清度"]
        assert "active" in (view.locator('[data-trade-dim="trade"]').get_attribute("class") or "")
        assert "市场成交与两融" in view.locator(".card-header h3").first.inner_text()
        fut_view = page.locator("#v-dashfutures")
        assert [b.inner_text() for b in fut_view.locator(".trade-dim-tab").all()] == [
            "市场速览", "市场成交与两融", "股指期货", "市场宽度与出清度"]

        _click_tab_and_wait(
            page, '#v-dashtrade .trade-dim-tab[data-trade-dim="futures"]', "dashfutures")
        page.wait_for_function(
            "() => (State.DB.futures?.charts || []).length === 8", timeout=20000)
        assert page.evaluate("document.querySelector('.fn.active')?.dataset.view") == "dashtrade"
        assert "active" in (fut_view.locator('[data-trade-dim="futures"]').get_attribute("class") or "")
        assert "股指期货" in fut_view.locator(".card-header h3").first.inner_text()
        # 默认展示「当前主力单合约」4 图；滚动主力 4 图同批返回、切换无需重新请求
        assert fut_view.locator("[data-chart-card]").count() == 4
        ids = page.evaluate(
            "() => [...document.querySelectorAll('#v-dashfutures [data-chart-card]')]"
            ".map(x => x.dataset.chartCard)")
        assert ids == ["futures_IF", "futures_IH", "futures_IC", "futures_IM"]
        assert [b.inner_text() for b in fut_view.locator(".futures-mode-btn").all()] == [
            "当前主力单合约", "滚动主力"]
        assert "active" in (fut_view.locator('[data-futures-mode="current"]').get_attribute("class") or "")
        assert "IF2612" in fut_view.locator('[data-chart-card="futures_IF"] .futures-subtitle').inner_text()
        page.wait_for_function(
            """() => {
                 const dom = document.querySelector('[data-chart-card="futures_IF"] .chart-box');
                 return !!(dom && window.echarts && echarts.getInstanceByDom(dom));
               }""", timeout=15000)
        detail = page.evaluate(
            """() => {
              const dom = document.querySelector('[data-chart-card="futures_IF"] .chart-box');
              const opt = echarts.getInstanceByDom(dom).getOption();
              const tt = Array.isArray(opt.tooltip) ? opt.tooltip[0] : opt.tooltip;
              let tip = '';
              try {
                tip = String(tt.formatter([
                  {seriesName:'多单量', value:30200, axisValue:'2026-10-23', color:'#f00'},
                  {seriesName:'净仓位', value:-2559, axisValue:'2026-10-23', color:'#0f0'},
                  {seriesName:'基差', value:20.5, axisValue:'2026-10-23', color:'#00f'},
                ]));
              } catch (e) { tip = 'ERR:' + e.message; }
              return {
                xAxisCount: (opt.xAxis || []).length,
                yAxisCount: (opt.yAxis || []).length,
                yAxisNames: (opt.yAxis || []).map(y => y.name),
                zoom: (opt.dataZoom || []).map(z => ({type:z.type, xAxisIndex:z.xAxisIndex})),
                series: (opt.series || []).map(s => ({
                  name:s.name, yAxisIndex:s.yAxisIndex, xAxisIndex:s.xAxisIndex})),
                basisMarkLine: ((opt.series || []).find(s => s.name === '基差')?.markLine || null),
                linked: (Array.isArray(opt.axisPointer) ? opt.axisPointer : [opt.axisPointer])
                  .some(p => p && p.link && p.link.length),
                tipText: tip,
                height: dom.getBoundingClientRect().height,
              };
            }"""
        )
        assert detail["xAxisCount"] == 2
        assert detail["yAxisCount"] == 4
        assert detail["yAxisNames"] == [
            "多 / 空单量 (手)", "净仓位 (手)",
            "期指结算价 / 基准指数 (点)", "基差 (点)"]
        assert [z["type"] for z in detail["zoom"]] == ["inside", "slider"]
        assert all(z["xAxisIndex"] == [0, 1] for z in detail["zoom"])
        assert detail["linked"] is True
        assert [s["name"] for s in detail["series"]] == [
            "多单量", "空单量", "净仓位", "期指结算价", "基准指数", "基差"]
        assert [s["yAxisIndex"] for s in detail["series"]] == [0, 0, 1, 2, 2, 3]
        assert [s["xAxisIndex"] for s in detail["series"]] == [0, 0, 0, 1, 1, 1]
        basis_ml = detail["basisMarkLine"]
        assert basis_ml and len(basis_ml["data"]) == 1
        assert basis_ml["data"][0]["yAxis"] == 0
        assert basis_ml["data"][0]["label"]["formatter"] == "0 分界线"
        assert "30,200 手" in detail["tipText"]
        assert "-2,559 手" in detail["tipText"]
        assert "20.50 点" in detail["tipText"]
        assert detail["height"] >= 500
        assert page._js_errors == []

        _click_tab_and_wait(
            page, '#v-dashfutures .trade-dim-tab[data-trade-dim="trade"]', "dashtrade")
        assert page.evaluate("document.querySelector('.fn.active')?.dataset.view") == "dashtrade"
        assert view.locator('[data-chart-card="trade_market"]').count() == 1
        assert page._js_errors == []

    def test_trade_futures_date_filter_works(self, page):
        page.locator('.mod[data-mod="dashboard"]').click()
        page.wait_for_timeout(250)
        _switch(page, "dashtrade")
        _click_tab_and_wait(
            page, '#v-dashtrade .trade-dim-tab[data-trade-dim="futures"]', "dashfutures")
        page.wait_for_function(
            "() => (State.DB.futures?.charts || []).length === 8", timeout=20000)
        fut_view = page.locator("#v-dashfutures")
        fut_view.locator("[data-range-start]").fill("2026-10-23")
        fut_view.locator("[data-range-end]").fill("2026-10-23")
        fut_view.locator("[data-range-end]").dispatch_event("change")
        page.wait_for_function(
            "() => State.DB.futures?.charts?.[0]?.series?.[0]?.data?.length === 1",
            timeout=10000)
        page.wait_for_timeout(200)
        out = page.evaluate("""() => {
          const s = State.DB.futures?.charts?.[0]?.series?.[0]?.data || [];
          const dom = document.querySelector('[data-chart-card="futures_IF"] .chart-box');
          const opt = dom && window.echarts && echarts.getInstanceByDom(dom)?.getOption();
          return {db: s.map(p => p[0]), x: (opt?.xAxis?.[0]?.data || [])};
        }""")
        assert out["db"] == ["2026-10-23"] and out["x"] == ["2026-10-23"]

    def test_trade_futures_mode_toggle_and_filter_keep_mode(self, page):
        """股指期货双口径切换：默认当前主力单合约，可切滚动主力；切换不重新请求，日期筛选保持所选口径。"""
        page.locator('.mod[data-mod="dashboard"]').click()
        page.wait_for_timeout(250)
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url) if "/api/dashboard/futures" in r.url else None)
        _switch(page, "dashtrade")
        _click_tab_and_wait(
            page, '#v-dashtrade .trade-dim-tab[data-trade-dim="futures"]', "dashfutures")
        page.wait_for_function(
            "() => (State.DB.futures?.charts || []).length === 8", timeout=20000)
        fut_view = page.locator("#v-dashfutures")
        assert page.evaluate("State.futuresMode") == "current"
        assert fut_view.locator("[data-chart-card]").count() == 4
        assert "当前主力单合约" in fut_view.locator('[data-dash-meta]').inner_text()
        n_before = len(reqs)

        # 切到滚动主力：仅本地重渲染 4 张滚动图，不再请求接口
        fut_view.locator('[data-futures-mode="rolling"]').click()
        page.wait_for_function(
            "() => [...document.querySelectorAll('#v-dashfutures [data-chart-card]')]"
            ".map(x => x.dataset.chartCard).join(',') === "
            "'futures_IF_rolling,futures_IH_rolling,futures_IC_rolling,futures_IM_rolling'",
            timeout=10000)
        assert page.evaluate("State.futuresMode") == "rolling"
        assert "active" in (fut_view.locator('[data-futures-mode="rolling"]').get_attribute("class") or "")
        assert "滚动主力" in fut_view.locator('[data-dash-meta]').inner_text()
        assert len(reqs) == n_before
        assert "滚动主力" in fut_view.locator('[data-chart-card="futures_IF_rolling"] .futures-subtitle').inner_text()
        # 滚动图带换月元信息（种子无换月：空列表）且正常绘制
        page.wait_for_function(
            """() => {
                 const dom = document.querySelector('[data-chart-card="futures_IF_rolling"] .chart-box');
                 return !!(dom && window.echarts && echarts.getInstanceByDom(dom));
               }""", timeout=15000)

        # 日期筛选重拉后仍保持滚动主力口径
        fut_view.locator("[data-range-start]").fill("2026-10-23")
        fut_view.locator("[data-range-end]").fill("2026-10-23")
        fut_view.locator("[data-range-end]").dispatch_event("change")
        page.wait_for_function(
            "() => State.DB.futures?.charts?.[4]?.series?.[0]?.data?.length === 1",
            timeout=10000)
        page.wait_for_timeout(200)
        assert page.evaluate("State.futuresMode") == "rolling"
        ids = page.evaluate(
            "() => [...document.querySelectorAll('#v-dashfutures [data-chart-card]')]"
            ".map(x => x.dataset.chartCard)")
        assert ids == ["futures_IF_rolling", "futures_IH_rolling",
                       "futures_IC_rolling", "futures_IM_rolling"]

        # 切回当前主力单合约同样本地切换
        fut_view.locator('[data-futures-mode="current"]').click()
        page.wait_for_function(
            "() => [...document.querySelectorAll('#v-dashfutures [data-chart-card]')]"
            ".map(x => x.dataset.chartCard).join(',') === "
            "'futures_IF,futures_IH,futures_IC,futures_IM'",
            timeout=10000)
        assert page.evaluate("State.futuresMode") == "current"
        assert page._js_errors == []

    def test_trade_futures_full_range_visible_and_scrollable(self, page):
        """长区间默认完整展示所选区间（日期筛选明显生效），仍保留滑块/滚轮缩放。"""
        out = page.evaluate(
            """() => {
              const node = document.createElement('div');
              node.style.cssText = 'width:800px;height:600px;position:absolute;left:-9999px;top:0';
              document.body.appendChild(node);
              const dates = [];
              for (let i = 0; i < 400; i++) {
                const d = new Date(Date.UTC(2025, 0, 1 + i));
                dates.push(d.toISOString().slice(0, 10));
              }
              const mk = (name, yi, base) => ({
                name, type:'line', y_axis_index:yi,
                data:dates.map((d, i) => [d, base + i]),
              });
              const chart = {
                id:'futures_IF', layout:'trade_futures_split',
                y_axes:[{name:'多 / 空单量 (手)',position:'left'},
                        {name:'净仓位 (手)',position:'right'},
                        {name:'期指结算价 / 基准指数 (点)',position:'left'},
                        {name:'基差 (点)',position:'right'}],
                series:[mk('多单量',0,30000), mk('空单量',0,28000),
                        mk('净仓位',1,2000), mk('期指结算价',2,4000),
                        mk('基准指数',2,4020), mk('基差',3,20)],
              };
              const ins = renderTradeFuturesSplitNode(node, chart, 0);
              const zooms = (ins.getOption().dataZoom || []).map(z => ({
                type:z.type, start:z.start, end:z.end, xAxisIndex:z.xAxisIndex}));
              node.remove();
              return zooms;
            }"""
        )
        assert [z["type"] for z in out] == ["inside", "slider"]
        assert all(z["start"] == 0 and z["end"] == 100 for z in out)
        assert all(z["xAxisIndex"] == [0, 1] for z in out)
        assert page._js_errors == []

    def test_trade_futures_basis_zero_markline_on_bottom_grid(self, page):
        """股指期货下图基差序列挂 0 分界线；只挂基差，换月竖线仍只在首条下图序列。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:800px;height:600px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const dates = ['2026-11-10','2026-11-11','2026-12-01'];
          const mk = (name, yi, base) => ({
            name, type:'line', y_axis_index:yi,
            data:dates.map((d, i) => [d, base + i]),
          });
          const chart = {
            id:'futures_IF_rolling', layout:'trade_futures_split',
            y_axes:[{name:'多 / 空单量 (手)',position:'left'},
                    {name:'净仓位 (手)',position:'right'},
                    {name:'期指结算价 / 基准指数 (点)',position:'left'},
                    {name:'基差 (点)',position:'right'}],
            mark_lines:[{y:0,label:'0 分界线',color:'#e0a100',text_color:'#a87900'}],
            roll_dates:[{date:'2026-11-11', from:'IF2611', to:'IF2612'}],
            contract_segments:[{start:'2026-11-10', end:'2026-11-10', contract:'IF2611'},
                               {start:'2026-11-11', end:'2026-12-01', contract:'IF2612'}],
            series:[mk('多单量',0,30000), mk('空单量',0,28000),
                    mk('净仓位',1,2000), mk('期指结算价',2,4000),
                    mk('基准指数',2,4020), mk('基差',3,20)],
          };
          const ins = renderTradeFuturesSplitNode(node, chart, 0);
          const opt = ins.getOption();
          const res = {};
          (opt.series || []).forEach(s => {
            if (s.markLine) res[s.name] = {
              yAxisIndex: s.yAxisIndex,
              data: s.markLine.data || [],
            };
          });
          node.remove();
          return res;
        }""")
        # 换月竖虚线：上图首条序列与下图首条序列各画一次；0 分界线只挂在基差（右轴）
        assert set(out) == {"多单量", "期指结算价", "基差"}
        assert any(x.get("xAxis") == "2026-11-11" for x in out["多单量"]["data"])
        assert any(x.get("xAxis") == "2026-11-11" for x in out["期指结算价"]["data"])
        basis = out["基差"]
        assert basis["yAxisIndex"] == 3
        assert len(basis["data"]) == 1
        assert basis["data"][0]["yAxis"] == 0
        assert basis["data"][0]["label"]["formatter"] == "0 分界线"
        assert basis["data"][0]["lineStyle"]["type"] == "dashed"
        assert page._js_errors == []

    def test_trade_margin_240pct_warning_markline(self, page):
        """图2 两融核心指标：平均维持担保比例挂 240% 警戒线，仅该序列、位于下图左轴。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:800px;height:600px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const dates = ['2026-11-10','2026-11-11'];
          const mk = (name, yi, base) => ({
            name, type:'line', y_axis_index:yi,
            data:dates.map((d, i) => [d, base + i]),
          });
          const chart = {
            id:'trade_margin', layout:'trade_margin_split',
            mark_lines:[{y:240,label:'240% 警戒线',color:'#e5484d',text_color:'#c5282d',
                         series:'平均维持担保比例'}],
            series:[mk('两融余额',0,18000), mk('参与交易投资者数',2,540),
                    mk('平均维持担保比例',1,280), mk('融资买入额占比',3,8.5)],
          };
          const ins = renderMarginSplitNode(node, chart, 0);
          const opt = ins.getOption();
          const res = {};
          (opt.series || []).forEach(s => {
            if (s.markLine) res[s.name] = {
              yAxisIndex: s.yAxisIndex,
              data: s.markLine.data || [],
            };
          });
          node.remove();
          return res;
        }""")
        assert set(out) == {"平均维持担保比例"}
        base = out["平均维持担保比例"]
        assert base["yAxisIndex"] == 2
        assert len(base["data"]) == 1
        assert base["data"][0]["yAxis"] == 240
        assert base["data"][0]["label"]["formatter"] == "240% 警戒线"
        assert base["data"][0]["lineStyle"]["color"] == "#e5484d"
        assert base["data"][0]["lineStyle"]["type"] == "dashed"
        assert page._js_errors == []

    def test_trade_margin_aux_chart_axes_scale_and_tooltip(self, page):
        """图4 独立双轴：左轴融资保证金比例从 0 起（min=0、scale=false）；右轴融资余额占流通市值比自适应非 0 起点。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:800px;height:480px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'trade_margin_aux', tall:true, zoom:true,
            y_axes:[
              {name:'融资保证金比例 (%)', position:'left'},
              {name:'融资余额占流通市值比 (%)', position:'right'},
            ],
            series:[
              {name:'融资保证金比例', type:'line', y_axis_index:0,
               data:[['2026-11-10',80.0],['2026-11-11',100.0]]},
              {name:'融资余额占流通市值比', type:'line', y_axis_index:1,
               data:[['2026-11-10',2.3],['2026-11-11',2.4]]},
            ],
          };
          const ins = renderChartNode(node, chart, 0);
          const opt = ins.getOption();
          const yAxes = (opt.yAxis || []).map(y => ({
            name:y.name, position:y.position, scale:y.scale === true,
            min:(y.min && typeof y.min === 'object' && 'value' in y.min) ? y.min.value : (y.min ?? null),
          }));
          const series = (opt.series || []).map(s => ({
            name:s.name, yAxisIndex:s.yAxisIndex == null ? 0 : s.yAxisIndex,
            xAxisIndex:s.xAxisIndex == null ? 0 : s.xAxisIndex,
          }));
          const tt = (Array.isArray(opt.tooltip) ? opt.tooltip[0] : opt.tooltip) || {};
          let tip = '';
          try {
            tip = String(tt.formatter([
              {axisValueLabel:'2026-11-11', seriesName:'融资保证金比例', value:100.0, marker:'<span>●</span>', color:'#f00'},
              {axisValueLabel:'2026-11-11', seriesName:'融资余额占流通市值比', value:2.4, marker:'<span>●</span>', color:'#00f'},
            ]));
          } catch (e) { tip = 'ERR:' + e.message; }
          const zoom = (opt.dataZoom || []).map(z => z.type);
          node.remove();
          return {yAxes, series, tip, zoom};
        }""")
        assert [a["name"] for a in out["yAxes"]] == [
            "融资保证金比例 (%)", "融资余额占流通市值比 (%)"]
        assert [a["position"] for a in out["yAxes"]] == ["left", "right"]
        assert [a["scale"] for a in out["yAxes"]] == [False, True], out["yAxes"]
        assert [a["min"] for a in out["yAxes"]] == [0, None], out["yAxes"]
        assert out["series"] == [
            {"name": "融资保证金比例", "yAxisIndex": 0, "xAxisIndex": 0},
            {"name": "融资余额占流通市值比", "yAxisIndex": 1, "xAxisIndex": 0},
        ]
        assert "100.00 %" in out["tip"] and "2.40 %" in out["tip"]
        assert out["zoom"] == ["inside", "slider"]
        assert page._js_errors == []

    def test_trade_margin_lower_axes_scale_not_zero(self, page):
        """图2 下图两轴（维持担保比例 / 融资买入额占比）均 scale=true，按区间自适应、不从 0 起。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:800px;height:600px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const dates = ['2026-11-10','2026-11-11'];
          const mk = (name, yi, base) => ({
            name, type:'line', y_axis_index:yi,
            data:dates.map((d, i) => [d, base + i]),
          });
          const chart = {
            id:'trade_margin', layout:'trade_margin_split',
            series:[mk('两融余额',0,18000), mk('参与交易投资者数',2,540),
                    mk('平均维持担保比例',1,280), mk('融资买入额占比',3,8.5)],
          };
          const ins = renderMarginSplitNode(node, chart, 0);
          const opt = ins.getOption();
          const axes = (opt.yAxis || []).map(y => ({
            name:y.name, scale:y.scale === true,
          }));
          node.remove();
          return axes;
        }""")
        assert out[2]["name"] == "维持担保比例 (%)" and out[2]["scale"] is True, out
        assert out[3]["name"] == "融资买入额占比 (%)" and out[3]["scale"] is True, out
        assert page._js_errors == []

    def test_trade_margin_balance_axis_is_scale(self, page):
        """图2 两融余额轴按数据自适应，不从 0 起（存量指标从 0 起会把曲线压平）。"""
        _switch(page, "dashtrade")
        page.wait_for_function(
            """() => {
                 const card = document.querySelector('[data-chart-card="trade_margin"]');
                 if (!card) return false;
                 const dom = card.querySelector('.chart-box');
                 return !!dom && !!window.echarts && !!echarts.getInstanceByDom(dom);
               }""", timeout=15000)
        got = page.evaluate("""() => {
          const dom = document.querySelector('[data-chart-card="trade_margin"] .chart-box');
          const ins = echarts.getInstanceByDom(dom);
          const ax = ins.getModel().getComponent('yAxis', 0).axis;
          return {name: ax.name, scale: ins.getOption().yAxis[0].scale === true,
                  extent: ax.scale.getExtent()};
        }""")
        assert got["scale"] is True, f"两融余额轴未开启自适应：{got}"
        assert got["extent"][0] > 0, f"两融余额轴仍从 0 起：{got}"
        assert page._js_errors == []

    def test_bond_nav_item_exists(self, page):
        """看板左侧导航新增「债券」入口，位于日交易与估值之间。"""
        ids = page.evaluate("""() => NAV.dashboard.groups.flatMap(g=>g.items).map(x=>x.id)""")
        assert ids == ["dashmacro", "dashetf", "dashtrade", "dashbond", "dashval", "dashfinancing"]
        page.locator('.mod[data-mod="dashboard"]').click()
        page.wait_for_timeout(250)
        page.locator('.fn[data-view="dashbond"]').click()
        page.wait_for_function("() => window.__APP_DATA_READY === true", timeout=20000)
        assert page.evaluate("State.curView") == "dashbond"
        assert page.locator("#v-dashbond").is_visible()
        assert page._js_errors == []

    def test_bond_charts_china_us_each_single_axis_with_adaptive_ticks(self, page):
        """债券页中/美收益率各一张 + 利差一张（各自单 % 轴）：刻度自适应、非 0 起点；默认 1/10 年。"""
        _switch(page, "dashbond")
        page.wait_for_function(
            """() => {
                 const cards = [...document.querySelectorAll('#v-dashbond [data-chart-card]')];
                 if (cards.length !== 4) return false;
                 return cards.every(card => {
                   const dom = card.querySelector('.chart-box');
                   const ins = dom && echarts.getInstanceByDom(dom);
                   return !!(ins && (ins.getOption().yAxis || []).length === 1);
                 });
               }""",
            timeout=20000,
        )
        default = page.evaluate("() => State.bondTerms")
        assert default == ["cn_1y", "cn_10y", "us_1y", "us_10y"]
        assert page.locator("#v-dashbond [data-bond-picker]").count() == 1
        checked = page.evaluate("""() => [...document.querySelectorAll('#v-dashbond [data-bond-term]')]
          .filter(x=>x.checked).map(x=>x.dataset.bondTerm)""")
        assert checked == default
        detail = page.evaluate(
            """() => {
              const pick = id => {
                const card = document.querySelector(`[data-chart-card="${id}"]`);
                if (!card) return null;
                const dom = card.querySelector('.chart-box');
                const ins = dom && echarts.getInstanceByDom(dom);
                if (!ins) return null;
                const opt = ins.getOption();
                const axes = opt.yAxis || [];
                const zooms = opt.dataZoom || [];
                const tt = Array.isArray(opt.tooltip) ? opt.tooltip[0] : opt.tooltip;
                let tip = '';
                try {
                  tip = String(tt.formatter([
                    {seriesName:'test', value:1.56, axisValue:'2026-12-01', color:'#f00'},
                  ]));
                } catch (e) { tip = 'ERR:' + e.message; }
                return {
                  axisCount: axes.length,
                  axisNames: axes.map(a => a.name),
                  axisScales: axes.map(a => a.scale),
                  axisIntervals: axes.map(a => a.interval),
                  labelTexts: axes.map(a => {
                    const f = a.axisLabel && a.axisLabel.formatter;
                    return typeof f === 'function' ? String(f(1.5)) : String(f);
                  }),
                  series: (opt.series || []).map(s => [s.name, s.yAxisIndex]),
                  tooltip: tip,
                  zoomTypes: zooms.map(z => z.type),
                  zoomRange: zooms.map(z => [z.start, z.end]),
                  yExtent: (() => {
                    try {
                      const model = ins.getModel ? ins.getModel() : ins._model;
                      const axis = model.getComponent('yAxis', 0).axis;
                      return axis.scale.getExtent();
                    } catch (e) { return 'ERR:' + e.message; }
                  })(),
                  titleText: card.innerText,
                };
              };
              return {
                cards: [...document.querySelectorAll('#v-dashbond [data-chart-card]')]
                  .map(c => c.dataset.chartCard),
                cn: pick('trade_bond_cn'),
                us: pick('trade_bond_us'),
                spread: pick('trade_bond_spread'),
                usSpread: pick('trade_bond_us_spread'),
              };
            }"""
        )
        assert detail["cards"] == [
            "trade_bond_cn", "trade_bond_us", "trade_bond_spread", "trade_bond_us_spread"], detail["cards"]
        cn, us, spread = detail["cn"], detail["us"], detail["spread"]
        us_spread = detail["usSpread"]
        assert cn and us and spread and us_spread
        # 每张图只有 1 个 Y 轴（中国 / 美国各自独立）
        assert cn["axisCount"] == 1 and cn["axisNames"] == ["中国国债 (%)"], cn["axisNames"]
        assert us["axisCount"] == 1 and us["axisNames"] == ["美国国债 (%)"], us["axisNames"]
        # 刻度步长不固定（交给 ECharts 按可见数据范围自适应）、scale 自适应（不从 0 开始）、刻度带 %
        for ch, side in ((cn, "中国"), (us, "美国")):
            assert ch["axisScales"] == [True], (side, ch["axisScales"])
            assert ch["axisIntervals"] == [None], (side, ch["axisIntervals"])
            # 实际刻度范围按数据自适应、不从 0 起（种子：中国 ~1.2% / 美国 ~5%）
            assert isinstance(ch["yExtent"], list) and len(ch["yExtent"]) == 2, (side, ch["yExtent"])
            assert 0 < ch["yExtent"][0] < ch["yExtent"][1], (side, ch["yExtent"])
            if side == "中国":
                assert ch["yExtent"][0] >= 1.0, (side, ch["yExtent"])
            else:
                assert ch["yExtent"][0] >= 4.0, (side, ch["yExtent"])
            assert ch["labelTexts"] == ["1.5%"], (side, ch["labelTexts"])  # 1.50 去尾零
            dec = page.evaluate("""() => {
              const card = document.querySelector('[data-chart-card="trade_bond_cn"]');
              const ins = echarts.getInstanceByDom(card.querySelector('.chart-box'));
              const f = ins.getOption().yAxis[0].axisLabel.formatter;
              return [f(1.55), f(2.0), f(null)];
            }""")
            assert dec == ["1.55%", "2%", ""], dec  # 小步长可显示两位小数
            assert "%" in ch["tooltip"], (side, ch["tooltip"])
            # 横轴可滚动/滑动：inside 滚轮缩放 + slider 底部滑块
            assert ch["zoomTypes"] == ["inside", "slider"], (side, ch["zoomTypes"])
            assert all(r == [0, 100] or (r[1] == 100 and 0 <= r[0] < 100)
                       for r in ch["zoomRange"]), (side, ch["zoomRange"])
        # 默认 4 条：中美各 1 年 / 10 年且分别落在自己图里
        assert dict(cn["series"]) == {"中国国债1年": 0, "中国国债10年": 0}, cn["series"]
        assert dict(us["series"]) == {"美国国债1年": 0, "美国国债10年": 0}, us["series"]
        assert "中国国债收益率曲线" in cn["titleText"]
        assert "美国国债收益率曲线" in us["titleText"]
        # 第三张利差图（美 − 中）：单轴、自适应、默认 1/10 年两条线、带最新利差条
        assert spread["axisCount"] == 1 and spread["axisNames"] == ["中美利差 (%)"], spread["axisNames"]
        assert spread["axisScales"] == [True] and spread["axisIntervals"] == [None]
        assert isinstance(spread["yExtent"], list) and 0 < spread["yExtent"][0] < spread["yExtent"][1]
        assert spread["labelTexts"] == ["1.5%"], spread["labelTexts"]
        assert dict(spread["series"]) == {"中美利差1年": 0, "中美利差10年": 0}, spread["series"]
        assert spread["zoomTypes"] == ["inside", "slider"]
        assert "%" in spread["tooltip"]
        assert "中美国债利差（美 − 中）" in spread["titleText"]
        latest_strip = page.locator(
            '#v-dashbond [data-chart-card="trade_bond_spread"] [data-bond-spread-latest]').inner_text()
        assert "最新利差（美 − 中，按已选期限）" in latest_strip
        assert "1年" in latest_strip and "3.47%" in latest_strip
        assert "10年" in latest_strip and "3.39%" in latest_strip
        # 第四张图：美债 10Y−2Y 利差（固定展示，单轴单线 %，不随期限多选隐藏）
        assert us_spread["axisCount"] == 1 and us_spread["axisNames"] == ["美债10Y−2Y利差 (%)"], us_spread["axisNames"]
        assert us_spread["axisScales"] == [True] and us_spread["axisIntervals"] == [None]
        assert dict(us_spread["series"]) == {"美债 10Y−2Y 利差": 0}, us_spread["series"]
        assert "%" in us_spread["tooltip"]
        assert "图4：美国国债 10Y−2Y 利差" in us_spread["titleText"]
        assert page._js_errors == []

    def test_us_bond_10y_2y_spread_inversion_mark_area_and_tooltip(self, page):
        """图4 美债 10Y−2Y 利差：负值区间画 0 分界虚线 + 倒挂浅红区域，tooltip 展示 10Y/2Y 分项。"""
        _switch(page, "dashbond")
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:640px;height:360px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'trade_bond_us_spread', layout:'trade_bond_yield',
            y_axes:[{name:'美债10Y−2Y利差 (%)', position:'left'}],
            series:[{name:'美债 10Y−2Y 利差', type:'line', y_axis_index:0, color:'#2563eb',
                     data:[['2026-11-30', 0.33], ['2026-12-01', -0.20]],
                     parts:[['2026-11-30', 4.93, 4.60], ['2026-12-01', 4.70, 4.90]]}],
          };
          const ins = renderChartNode(node, chart, null, {fullRange:true});
          const o = ins.getOption();
          const s = (o.series || [])[0] || {};
          const tt = Array.isArray(o.tooltip) ? o.tooltip[0] : o.tooltip;
          const tip = String(tt.formatter([
            {seriesName:'美债 10Y−2Y 利差', value:-0.2, dataIndex:1, color:'#2563eb'},
          ]));
          const res = {
            markLine: ((s.markLine || {}).data || []).map(d => d.yAxis),
            areaLen: ((s.markArea || {}).data || []).length,
            areaTop: s.markArea?.data?.[0]?.[0]?.yAxis,
            areaBottom: s.markArea?.data?.[0]?.[1]?.yAxis,
            yScale: (o.yAxis || [])[0]?.scale,
            tip,
          };
          ins.dispose(); node.remove();
          return res;
        }""")
        assert out["markLine"] == [0], out
        assert out["areaLen"] == 1 and out["areaTop"] == 0 and out["areaBottom"] == -0.2, out
        assert out["yScale"] is True
        assert "10 年期美债 4.7% − 2 年期美债 4.9%" in out["tip"], out["tip"]
        assert page._js_errors == []

    def test_bond_extrema_markers_per_series_in_range(self, page):
        """国债两图每条曲线各自在区间内标最高/最低点：区间裁剪、空值忽略、期限多选与区间切换后重算。"""
        # 1) 纯渲染：months 裁剪掉的旧高点不参与；空值不参与；非债券图不标
        out = page.evaluate("""() => {
          const draw = (id, layout, series, months) => {
            const node = document.createElement('div');
            node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
            document.body.appendChild(node);
            const chart = {id, layout, y_axes:[{name:'中国国债 (%)',position:'left'}], series};
            const ins = renderChartNode(node, chart, months, {fullRange:true});
            const o = ins.getOption();
            const res = {
              cats: (o.xAxis[0] || {}).data || [],
              series: (o.series || []).map(s => ({name:s.name, markPoint:s.markPoint || null})),
            };
            ins.dispose(); node.remove();
            return res;
          };
          const bond = draw('trade_bond_cn', 'trade_bond_yield', [
            {name:'中国国债1年', type:'line', y_axis_index:0, data:[
              ['2024-06-03', 9.9], ['2025-11-03', 1.5],
              ['2025-12-01', 2.8123], ['2026-01-05', 1.2]]},
            {name:'中国国债10年', type:'line', y_axis_index:0, data:[
              ['2024-06-03', 5.0], ['2025-11-03', null],
              ['2025-12-01', 4.75], ['2026-01-05', 5.3]]},
          ], 12);
          const other = draw('price', 'default', [
            {name:'CPI', type:'line', y_axis_index:0,
             data:[['2026-01-01', 1.0], ['2026-02-01', 2.0]]},
          ], null);
          return {bond, other};
        }""")
        bond = out["bond"]
        # months=12 自最后一点 2026-01-05 回推：2024-06-03（含 9.9 的旧高点）被裁剪在外
        assert bond["cats"] == ["2025-11-03", "2025-12-01", "2026-01-05"], bond["cats"]
        s0, s1 = bond["series"]
        assert s0["markPoint"] and s1["markPoint"]
        d0 = {d["name"]: d for d in s0["markPoint"]["data"]}
        assert set(d0) == {"最高", "最低"}
        assert d0["最高"]["coord"] == ["2025-12-01", 2.8123], d0["最高"]
        assert d0["最低"]["coord"] == ["2026-01-05", 1.2], d0["最低"]
        assert d0["最高"]["label"]["formatter"] == "最高 2.812%", d0["最高"]["label"]
        assert d0["最低"]["label"]["formatter"] == "最低 1.2%", d0["最低"]["label"]
        assert d0["最高"]["label"]["position"] == "top"
        assert d0["最低"]["label"]["position"] == "bottom"
        d1 = {d["name"]: d for d in s1["markPoint"]["data"]}
        assert d1["最高"]["coord"] == ["2026-01-05", 5.3], d1["最高"]
        assert d1["最低"]["coord"] == ["2025-12-01", 4.75], d1["最低"]
        assert out["other"]["series"][0]["markPoint"] is None

        # 2) 真实页面：默认 4 条曲线各自带最高/最低，点位与种子数据一致
        _switch(page, "dashbond")
        page.wait_for_function("""() => {
             const cards = [...document.querySelectorAll('#v-dashbond [data-chart-card]')];
             if (cards.length !== 4) return false;
             return cards.every(card => {
               const dom = card.querySelector('.chart-box');
               const ins = dom && echarts.getInstanceByDom(dom);
               const series = ins ? (ins.getOption().series || []) : [];
               const need = card.dataset.chartCard === 'trade_bond_us_spread' ? 1 : 2;
               return series.length >= need &&
                 series.every(s => (s.markPoint && s.markPoint.data || []).length === 2);
             });
           }""", timeout=20000)

        def page_marks():
            return page.evaluate("""() => {
              const pick = id => {
                const dom = document.querySelector(
                  `#v-dashbond [data-chart-card="${id}"] .chart-box`);
                const ins = dom && echarts.getInstanceByDom(dom);
                return ins ? (ins.getOption().series || []).map(s => ({
                  name: s.name,
                  pts: (s.markPoint && s.markPoint.data || []).map(d => ({
                    name: d.name, coord: d.coord,
                    label: d.label && d.label.formatter,
                  })),
                })) : [];
              };
              return {cn: pick('trade_bond_cn'), us: pick('trade_bond_us'),
                      sp: pick('trade_bond_spread')};
            }""")

        marks = page_marks()
        cn_by = {x["name"]: {p["name"]: p for p in x["pts"]} for x in marks["cn"]}
        us_by = {x["name"]: {p["name"]: p for p in x["pts"]} for x in marks["us"]}
        sp_by = {x["name"]: {p["name"]: p for p in x["pts"]} for x in marks["sp"]}
        assert set(cn_by) == {"中国国债1年", "中国国债10年"}, cn_by.keys()
        assert set(us_by) == {"美国国债1年", "美国国债10年"}, us_by.keys()
        assert set(sp_by) == {"中美利差1年", "中美利差10年"}, sp_by.keys()
        expect = {
            "中国国债1年": ("2026-10-26", 1.16, "2026-10-23", 1.15),
            "中国国债10年": ("2026-10-26", 1.56, "2026-10-23", 1.55),
        }
        for name, (hi_d, hi_v, lo_d, lo_v) in expect.items():
            got = cn_by[name]
            assert got["最高"]["coord"] == [hi_d, hi_v], (name, got["最高"])
            assert got["最低"]["coord"] == [lo_d, lo_v], (name, got["最低"])
            assert got["最高"]["label"] == f"最高 {hi_v}%"
            assert got["最低"]["label"] == f"最低 {lo_v}%"
        assert us_by["美国国债1年"]["最高"]["coord"] == ["2026-10-26", 4.63]
        assert us_by["美国国债1年"]["最低"]["coord"] == ["2026-10-23", 4.6]
        assert us_by["美国国债10年"]["最高"]["coord"] == ["2026-10-26", 4.95]
        assert us_by["美国国债10年"]["最低"]["coord"] == ["2026-10-23", 4.9]
        # 利差图最高/最低随对应利差线：美 1Y − 中 1Y（3.47 / 3.45）、美 10Y − 中 10Y（3.39 / 3.35）
        assert sp_by["中美利差1年"]["最高"]["coord"] == ["2026-10-26", 3.47], sp_by["中美利差1年"]
        assert sp_by["中美利差1年"]["最低"]["coord"] == ["2026-10-23", 3.45]
        assert sp_by["中美利差1年"]["最高"]["label"] == "最高 3.47%"
        assert sp_by["中美利差1年"]["最低"]["label"] == "最低 3.45%"
        assert sp_by["中美利差10年"]["最高"]["coord"] == ["2026-10-26", 3.39], sp_by["中美利差10年"]
        assert sp_by["中美利差10年"]["最低"]["coord"] == ["2026-10-23", 3.35]
        assert sp_by["中美利差10年"]["最高"]["label"] == "最高 3.39%"
        assert sp_by["中美利差10年"]["最低"]["label"] == "最低 3.35%"

        # 3) 期限多选新增中国 5 年：新曲线同样带最高/最低
        page.locator('#v-dashbond [data-act="bond-term-toggle"]').click()
        page.locator('#v-dashbond [data-bond-term="cn_5y"]').check()
        page.wait_for_function("""() => {
             const dom = document.querySelector(
               '#v-dashbond [data-chart-card="trade_bond_cn"] .chart-box');
             const ins = dom && echarts.getInstanceByDom(dom);
             const sdom = document.querySelector(
               '#v-dashbond [data-chart-card="trade_bond_spread"] .chart-box');
             const sins = sdom && echarts.getInstanceByDom(sdom);
             const series = ins ? (ins.getOption().series || []) : [];
             const sseries = sins ? (sins.getOption().series || []) : [];
             return series.length === 3 && sseries.length === 3 &&
               series.every(s => (s.markPoint && s.markPoint.data || []).length === 2) &&
               sseries.every(s => (s.markPoint && s.markPoint.data || []).length === 2);
           }""", timeout=10000)
        marks = page_marks()
        cn_by = {x["name"]: {p["name"]: p for p in x["pts"]} for x in marks["cn"]}
        sp_by = {x["name"]: {p["name"]: p for p in x["pts"]} for x in marks["sp"]}
        assert set(cn_by) == {"中国国债1年", "中国国债5年", "中国国债10年"}
        assert cn_by["中国国债5年"]["最高"]["coord"] == ["2026-10-26", 1.31]
        assert cn_by["中国国债5年"]["最低"]["coord"] == ["2026-10-23", 1.3]
        # 勾选 cn_5y 后利差图联动多出 5 年期（美 5Y 4.79 − 中 5Y 1.31 = 3.48 / 4.75 − 1.30 = 3.45）
        assert set(sp_by) == {"中美利差1年", "中美利差5年", "中美利差10年"}
        assert sp_by["中美利差5年"]["最高"]["coord"] == ["2026-10-26", 3.48]
        assert sp_by["中美利差5年"]["最低"]["coord"] == ["2026-10-23", 3.45]

        # 4) 区间收窄到单日：最高/最低重算到该日，同一日期同值
        view = page.locator("#v-dashbond")
        view.locator("[data-range-start]").fill("2026-10-23")
        view.locator("[data-range-end]").fill("2026-10-23")
        view.locator("[data-range-end]").dispatch_event("change")
        page.wait_for_function(
            """() => {
                 const dom = document.querySelector(
                   '#v-dashbond [data-chart-card="trade_bond_cn"] .chart-box');
                 const ins = dom && echarts.getInstanceByDom(dom);
                 if (!ins) return false;
                 const o = ins.getOption();
                 const cats = (o.xAxis[0] || {}).data || [];
                 const series = o.series || [];
                 return cats.length === 1 && cats[0] === '2026-10-23' &&
                   series.length === 3 && series.every(s =>
                     (s.markPoint && s.markPoint.data || []).length === 2 &&
                     s.markPoint.data.every(d =>
                       String(d.coord && d.coord[0]) === '2026-10-23'));
               }""", timeout=15000)
        marks = page_marks()
        for chart_key in ("cn", "us", "sp"):
            for item in marks[chart_key]:
                pts = {p["name"]: p for p in item["pts"]}
                assert pts["最高"]["coord"][0] == "2026-10-23", (item["name"], pts["最高"])
                assert pts["最低"]["coord"][0] == "2026-10-23", (item["name"], pts["最低"])
                assert pts["最高"]["coord"][1] == pts["最低"]["coord"][1], (item["name"], pts)
        assert page._js_errors == []

    def test_bond_spread_chart_third_card_tooltip_and_negative_line(self, page):
        """债券第三张利差图：美−中口径、tooltip 展示美/中分项、最新利差条随期限多选更新、倒挂时画 0 线。"""
        _switch(page, "dashbond")
        view = page.locator("#v-dashbond")
        page.wait_for_function("""() => {
             const cards = [...document.querySelectorAll('#v-dashbond [data-chart-card]')];
             if (cards.length !== 4) return false;
             const sp = document.querySelector('#v-dashbond [data-chart-card="trade_bond_spread"]');
             const strip = sp && sp.querySelector('[data-bond-spread-latest]');
             const dom = sp && sp.querySelector('.chart-box');
             const ins = dom && echarts.getInstanceByDom(dom);
             return !!(ins && strip && strip.innerText.includes('3.47%'));
           }""", timeout=20000)
        # 第三张卡片：标题、口径（美 − 中）
        card_text = view.locator('[data-chart-card="trade_bond_spread"]').inner_text()
        assert "中美国债利差（美 − 中）" in card_text
        # tooltip：利差 + 美 X% − 中 Y% 分项 + 完整日期
        tip = page.evaluate("""() => {
          const dom = document.querySelector(
            '#v-dashbond [data-chart-card="trade_bond_spread"] .chart-box');
          const ins = echarts.getInstanceByDom(dom);
          const o = ins.getOption();
          const cats = (o.xAxis[0] || {}).data || [];
          const idx = cats.indexOf('2026-10-26');
          const tt = Array.isArray(o.tooltip) ? o.tooltip[0] : o.tooltip;
          return tt.formatter([
            {seriesName:'中美利差10年', value:3.39, dataIndex:idx, marker:'', axisValue:'2026-10-26',
             axisValueLabel:'2026-10-26'},
          ]);
        }""")
        assert "2026-10-26" in tip
        assert "中美利差10年" in tip
        assert "3.39 %" in tip, tip
        assert "美 4.95% − 中 1.56%" in tip, tip

        # 期限多选联动：勾选 cn_5y、取消默认其余 4 项后，只剩 5 年利差
        picker = view.locator("[data-bond-picker]")
        picker.locator('[data-act="bond-term-toggle"]').click()
        picker.locator('[data-bond-term="cn_5y"]').check()
        for code in ("cn_1y", "cn_10y", "us_1y", "us_10y"):
            picker.locator(f'[data-bond-term="{code}"]').uncheck()
        page.wait_for_function("""() => {
             const dom = document.querySelector(
               '#v-dashbond [data-chart-card="trade_bond_spread"] .chart-box');
             const ins = dom && echarts.getInstanceByDom(dom);
             const names = ins ? (ins.getOption().series || []).map(s => s.name) : [];
             const strip = document.querySelector(
               '#v-dashbond [data-chart-card="trade_bond_spread"] [data-bond-spread-latest]');
             return names.length === 1 && names[0] === '中美利差5年' &&
               strip && strip.innerText.includes('3.48%');
           }""", timeout=10000)
        strip_txt = view.locator(
            '[data-chart-card="trade_bond_spread"] [data-bond-spread-latest]').inner_text()
        assert "5年" in strip_txt and "3.48%" in strip_txt
        picker.locator('[data-act="bond-term-reset"]').click()
        page.wait_for_timeout(500)

        # 最高 / 最低标注真实渲染（graphic 叠加，非仅 option）：恢复默认后可见 1 年 / 10 年利差极值标签
        labels = page.evaluate("""() => {
          const dom = document.querySelector(
            '#v-dashbond [data-chart-card="trade_bond_spread"] .chart-box');
          const ins = dom && echarts.getInstanceByDom(dom);
          if(!ins) return [];
          return ins.getZr().storage.getDisplayList()
            .map(el => el.style && el.style.text)
            .filter(t => t && (String(t).startsWith('最高 ') || String(t).startsWith('最低 ')));
        }""")
        assert "最高 3.47%" in labels and "最低 3.45%" in labels, labels
        assert "最高 3.39%" in labels and "最低 3.35%" in labels, labels

        # 倒挂（负利差）时首条序列带 0 分界线 markLine；正利差时不画
        out = page.evaluate("""() => {
          const draw = (vals) => {
            const node = document.createElement('div');
            node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
            document.body.appendChild(node);
            const chart = {id:'trade_bond_spread', layout:'trade_bond_yield',
              y_axes:[{name:'中美利差 (%)', position:'left'}],
              series:[{name:'中美利差10年', term:'10y', color:'#ea8c28', type:'line',
                y_axis_index:0, data:[['2026-10-23', vals[0]], ['2026-10-26', vals[1]]],
                parts:[['2026-10-23', 1.4, 1.5], ['2026-10-26', 4.84, 1.52]]}]};
            const ins = renderChartNode(node, chart, null, {fullRange:true});
            const s0 = ins.getOption().series[0] || {};
            const res = {markLine: s0.markLine ? (s0.markLine.data || []).map(d=>d.yAxis) : null,
                         markPoint: (s0.markPoint && s0.markPoint.data || []).length};
            ins.dispose(); node.remove(); return res;
          };
          return {neg: draw([-0.1, 3.32]), pos: draw([0.2, 3.32])};
        }""")
        assert out["neg"]["markLine"] == [0], out["neg"]
        assert out["neg"]["markPoint"] == 2, out["neg"]
        assert out["pos"]["markLine"] is None, out["pos"]
        assert out["pos"]["markPoint"] == 2
        assert page._js_errors == []

    def test_bond_term_picker_multi_select(self, page):
        """期限多选：下拉展开、取消/新增期限实时重绘、恢复默认、至少保留一项、跨刷新持久化。"""
        _switch(page, "dashbond")
        view = page.locator("#v-dashbond")
        picker = view.locator("[data-bond-picker]")
        menu = picker.locator("[data-bond-menu]")
        assert menu.is_hidden()

        # 展开下拉
        picker.locator('[data-act="bond-term-toggle"]').click()
        assert menu.is_visible()
        assert picker.locator("[data-bond-term]").count() == 10
        assert picker.locator("[data-bond-term]:checked").count() == 4
        assert "1年 / 10年" in picker.locator("[data-bond-term-label]").inner_text()

        def series_by_chart():
            # renderDash 重建 DOM 后用 setTimeout 异步初始化 ECharts，等两张实例就绪再读
            page.wait_for_function("""() => {
              const boxes = [...document.querySelectorAll(
                '#v-dashbond [data-chart-card="trade_bond_cn"] .chart-box,' +
                '#v-dashbond [data-chart-card="trade_bond_us"] .chart-box')];
              const insList = boxes.map(b => echarts.getInstanceByDom(b)).filter(Boolean);
              if (insList.length !== 2) return false;
              const names = insList.flatMap(ins => (ins.getOption().series||[]).map(s=>s.name));
              return names.length === State.bondTerms.length;
            }""", timeout=5000)
            return page.evaluate("""() => {
              const pick = id => {
                const dom = document.querySelector(
                  `#v-dashbond [data-chart-card="${id}"] .chart-box`);
                const ins = dom && echarts.getInstanceByDom(dom);
                return ins ? (ins.getOption().series||[]).map(s=>s.name) : [];
              };
              return {cn: pick('trade_bond_cn'), us: pick('trade_bond_us')};
            }""")

        def series_names():
            got = series_by_chart()
            return got["cn"] + got["us"]

        got = series_by_chart()
        assert set(got["cn"]) == {"中国国债1年", "中国国债10年"}
        assert set(got["us"]) == {"美国国债1年", "美国国债10年"}

        # 勾选中国 5 年 → 只在中国图多一条曲线
        picker.locator('[data-bond-term="cn_5y"]').check()
        got = series_by_chart()
        assert "中国国债5年" in got["cn"]
        assert len(got["cn"]) == 3 and len(got["us"]) == 2
        assert len(series_names()) == 5

        # 取消全部原有 4 项中的 3 项，仅留 cn_5y 时也正常
        for code in ("cn_1y", "cn_10y", "us_1y", "us_10y"):
            picker.locator(f'[data-bond-term="{code}"]').uncheck()
        got = series_by_chart()
        assert got["cn"] == ["中国国债5年"] and got["us"] == []

        # 最后一项不允许取消：业务会主动恢复勾选，故用 click 而非 uncheck
        # （uncheck 会因状态被业务改回 true 而抛 "did not change its state"）
        picker.locator('[data-bond-term="cn_5y"]').click()
        assert page.evaluate("() => State.bondTerms") == ["cn_5y"]
        assert picker.locator('[data-bond-term="cn_5y"]').is_checked()

        # 恢复默认
        picker.locator('[data-act="bond-term-reset"]').click()
        assert page.evaluate("() => State.bondTerms") == ["cn_1y", "cn_10y", "us_1y", "us_10y"]
        got = series_by_chart()
        assert set(got["cn"]) == {"中国国债1年", "中国国债10年"}
        assert set(got["us"]) == {"美国国债1年", "美国国债10年"}

        # 刷新后保留上次选择
        picker.locator('[data-bond-term="us_30y"]').check()
        got = series_by_chart()
        assert "美国国债30年" in got["us"]
        page.reload(wait_until="domcontentloaded")
        page.wait_for_selector("#views .view.active", timeout=15000)
        page.wait_for_function("() => window.__APP_DATA_READY === true", timeout=20000)
        page.evaluate("() => switchView('dashbond')")
        page.wait_for_timeout(600)
        assert "us_30y" in page.evaluate("() => State.bondTerms")
        assert page.locator('#v-dashbond [data-bond-term="us_30y"]').is_checked()
        assert page._js_errors == []

    def test_bond_axis_fills_selected_range(self, page):
        """切换时间区间后，国债收益率曲线横轴要铺满整个区间（不再固定近250交易日）。"""
        # 1) 纯渲染函数：600 点长区间下，fullRange=true 横轴全量，未传时保留近250交易日窗口
        out = page.evaluate("""() => {
          const mk = (opts) => {
            const node = document.createElement('div');
            node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
            document.body.appendChild(node);
            const cats = [];
            for (let i = 0; i < 600; i++) {
              const d = new Date(Date.UTC(2021, 0, 1) + i * 86400000);
              cats.push(d.toISOString().slice(0, 10));
            }
            const chart = {
              id: 'trade_bond_cn',
              layout: 'trade_bond_yield',
              y_axes: [{name:'中国国债 (%)',position:'left'}],
              series: [{name:'中国国债1年', type:'line', y_axis_index:0,
                        data: cats.map((c, i) => [c, 1.5 + i * 0.001])}],
            };
            const ins = renderChartNode(node, chart, null, opts);
            const o = ins.getOption();
            const lab = (o.xAxis[0] || {}).axisLabel || {};
            const yax = (o.yAxis[0] || {});
            const res = {
              zoom: (o.dataZoom || []).map(z => [z.type, z.start, z.end]),
              rotate: lab.rotate,
              interval: lab.interval,
              fmt: typeof lab.formatter === 'function' ? lab.formatter('2026-12-01') : String(lab.formatter),
              yScale: yax.scale,
              yInterval: yax.interval,
            };
            ins.dispose(); node.remove();
            return res;
          };
          return {full: mk({fullRange: true}), partial: mk({fullRange: false})};
        }""")
        assert [z[1:] for z in out["full"]["zoom"]] == [[0, 100], [0, 100]], out["full"]
        assert out["partial"]["zoom"][0][1] > 0, "未传 fullRange 时应保留近 250 交易日窗口"
        assert out["full"]["rotate"] == 0
        assert out["full"]["interval"] == "auto"
        assert out["full"]["fmt"] == "2026-12", out["full"]["fmt"]
        assert out["full"]["yScale"] is True
        # 国债曲线刻度步长自适应：不再设置固定 interval（由 ECharts 自动步长）
        assert out["full"]["yInterval"] is None

        # 2) 真实页面：切到近3年，横轴铺满整个所选区间
        _switch(page, "dashbond")
        view = page.locator("#v-dashbond")
        with page.expect_response(lambda r: "/api/dashboard" in r.url, timeout=30000) as resp_info:
            view.locator('[data-act="range"][data-months="36"]').click()
        assert resp_info.value.status == 200
        page.wait_for_timeout(900)
        state = page.evaluate("""() => {
          const dom = document.querySelector(
            '#v-dashbond [data-chart-card="trade_bond_cn"] .chart-box');
          const ins = dom ? echarts.getInstanceByDom(dom) : null;
          if (!ins) return null;
          const o = ins.getOption();
          const cats = (o.xAxis[0] || {}).data || [];
          return {
            points: cats.length, first: cats[0], last: cats[cats.length - 1],
            zooms: (o.dataZoom || []).map(z => [z.type, z.start, z.end]),
            start: (document.querySelector('#v-dashbond [data-range-start]') || {}).value,
          };
        }""")
        assert state and state["points"] > 0
        assert state["start"], "快捷范围应写入开始日期"
        for z in state["zooms"]:
            assert z[1] == 0 and z[2] == 100, f"横轴未铺满所选区间：{state['zooms']}"
        assert page._js_errors == []

    def test_deferred_rerender_keeps_view_and_reloads_data(self, page):
        """首屏后 fillDeferredData 重建视图 DOM：不得弹回默认页，且当前视图要重新取数。

        历史缺陷：renderViews() 会重建 #views 内所有节点，切到 ETF 计算页后
        骨架「加载中…」节点被丢弃，异步回调写到旧节点上，页面永久停在骨架，
        必须手动切走再切回才出数据。
        """
        page.evaluate("() => switchView('etfcalc')")
        page.wait_for_function("() => window.__APP_DATA_READY === true", timeout=20000)
        page.wait_for_timeout(800)
        assert page.evaluate("State.curView") == "etfcalc"
        assert page.locator("#v-etfcalc").is_visible()
        page.wait_for_selector("#v-etfcalc [data-etfcalc-huijin-body] thead th", timeout=10000)
        assert "加载中" not in page.locator("#v-etfcalc [data-etfcalc-huijin-body]").inner_text()
        assert page._js_errors == []

    def test_etf_dim_tab_click_before_data_load(self, page):
        """数据尚未加载时点击宽基：切换立即生效，随后渲染不出现汇金图。"""
        page.evaluate("() => { switchMod('dash'); switchView('dashetf'); }")
        # 不等待 /api/dashboard 返回，立即点击宽基标签（旧实现此时尚未绑定点击处理器）
        page.locator('#v-dashetf [data-etf-dim="broad"]').click()
        assert page.evaluate("State.etfDim") == "broad"
        assert page.locator('#v-dashetf .etf-dim-tab.active').get_attribute("data-etf-dim") == "broad"
        # 数据到达后按新维度渲染，汇金图不得泄漏到宽基
        page.wait_for_timeout(1500)
        assert page.locator('#v-dashetf [data-chart-card="etf_huijin"]').count() == 0
        assert page.locator('#v-dashetf [data-chart-card="etf_huijin_detail"]').count() == 0
        assert page.locator('#v-dashetf [data-chart-card="etf_broad"]').count() == 1
        assert page._js_errors == []

    def test_broad_rank_axis_label_shows_full_name(self, page):
        """宽基 Top5 X 轴显示完整中文名，不再截断为 6 字省略号。"""
        _switch(page, "dashetf")
        result = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'etf_test_top5', dim:'broad', layout:'etf_rank',
            y_axes:[{name:'净流入 (亿元)', position:'left'}],
            series:[{name:'净流入', type:'bar', y_axis_index:0,
                     data:[['中证1000ETF华夏', 1]]}],
          };
          const ins = renderEtfChartNode(node, chart, 12);
          const opt = ins.getOption();
          const f = opt.xAxis[0].axisLabel.formatter;
          return {
            category: String(opt.xAxis[0].data[0]),
            label: f('中证1000ETF华夏'),
            rotate: opt.xAxis[0].axisLabel.rotate,
          };
        }""")
        assert result["category"] == "中证1000ETF华夏"
        assert result["label"].replace("\n", "") == "中证1000ETF华夏"
        assert "…" not in result["label"]
        assert result["rotate"] == 0
        assert page._js_errors == []

    def test_broad_rank_y_axes_share_zero_line(self, page):
        """宽基 Top5 双轴图的左右 0 点必须落在同一水平线。"""
        _switch(page, "dashetf")
        axes = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'etf_test_zero_axis', dim:'broad', layout:'etf_rank',
            y_axes:[{name:'份额变化 (亿份)',position:'left'},
                    {name:'申赎净流入 (亿元)',position:'right'}],
            series:[
              {name:'份额变化',type:'bar',y_axis_index:0,
               data:[['A',10],['B',-30]]},
              {name:'申赎净流入',type:'bar',y_axis_index:1,
               data:[['A',5],['B',-100]]},
            ],
          };
          const ins = renderEtfChartNode(node, chart, 12);
          return ins.getOption().yAxis.map(a => ({min:Number(a.min), max:Number(a.max)}));
        }""")
        fractions = [-a["min"] / (a["max"] - a["min"]) for a in axes]
        assert len(fractions) == 2
        assert abs(fractions[0] - fractions[1]) < 1e-6
        assert all(0 < f < 1 for f in fractions)
        assert page._js_errors == []

    def test_broad_rank_tooltip_uses_series_units(self, page):
        """ETF 排名图 tooltip：份额变化=亿份，申赎净流入=亿元，不能统一写亿元。"""
        _switch(page, "dashetf")
        html = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'etf_test_tooltip', dim:'broad', layout:'etf_rank',
            y_axes:[{name:'份额变化 (亿份)',position:'left'},
                    {name:'申赎净流入 (亿元)',position:'right'}],
            series:[
              {name:'份额变化(亿份)',type:'bar',y_axis_index:0,data:[['A',141.77]]},
              {name:'申赎净流入(亿元)',type:'bar',y_axis_index:1,data:[['A',26.51]]},
            ],
          };
          const ins = renderEtfChartNode(node, chart, 12);
          const tip = ins.getOption().tooltip;
          const f = Array.isArray(tip) ? tip[0].formatter : tip.formatter;
          return f([
            {axisValueLabel:'沪深300ETF华夏', seriesName:'份额变化(亿份)',
             value:141.77, marker:'<span>●</span>'},
            {axisValueLabel:'沪深300ETF华夏', seriesName:'申赎净流入(亿元)',
             value:26.51, marker:'<span>●</span>'},
          ]);
        }""")
        assert "141.77 亿份" in html
        assert "26.51 亿元" in html
        assert "141.77 亿元" not in html
        assert page._js_errors == []

    def test_us_macro_price_tooltip_uses_percent(self, page):
        """美国宏观图2（东财直接同比率）：CPI/核心PPI 显示百分数，左轴标签带 %。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'us_prices',
            y_axes:[{name:'同比 (%)',position:'left'}],
            series:[
              {name:'美国CPI同比',type:'line',y_axis_index:0,data:[['2026-10',3.35]]},
              {name:'美国核心CPI同比',type:'line',y_axis_index:0,data:[['2026-10',2.85]]},
              {name:'美国核心PPI同比',type:'line',y_axis_index:0,data:[['2026-10',12.79]]},
            ],
          };
          const ins = renderChartNode(node, chart, 6);
          const tip = ins.getOption().tooltip;
          const f = Array.isArray(tip) ? tip[0].formatter : tip.formatter;
          const html = f([
            {axisValueLabel:'2026-10', seriesName:'美国CPI同比', value:3.35, marker:'<span>●</span>'},
            {axisValueLabel:'2026-10', seriesName:'美国核心PPI同比', value:12.79, marker:'<span>●</span>'},
          ]);
          const axisFmt = ins.getOption().yAxis[0].axisLabel.formatter;
          return {html, axis: axisFmt(3.35)};
        }""")
        assert "3.35 %" in out["html"]
        assert "12.79 %" in out["html"]
        assert "3.35 千人" not in out["html"]
        assert out["axis"] == "3.35%"
        assert page._js_errors == []

    def test_us_macro_price_3pct_markline(self, page):
        """图2：3% 分界线由 chart.mark_lines 驱动，只画在首条序列上。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'us_prices',
            y_axes:[{name:'同比 (%)',position:'left'}],
            mark_lines:[{y:3,label:'3% 分界线',color:'#e0a100',text_color:'#a87900'}],
            series:[
              {name:'美国CPI同比',type:'line',y_axis_index:0,
               data:[['2026-10',3.4],['2026-11',3.7]]},
              {name:'美国核心CPI同比',type:'line',y_axis_index:0,
               data:[['2026-10',2.6],['2026-11',2.9]]},
              {name:'美国核心PPI同比',type:'line',y_axis_index:0,
               data:[['2026-10',4.7],['2026-11',4.9]]},
            ],
          };
          const ins = renderChartNode(node, chart, 6);
          const opt = ins.getOption();
          return {
            first:(opt.series[0].markLine||{}).data||[],
            rest:opt.series.slice(1).map(s=>s.markLine||null),
          };
        }""")
        assert len(out["first"]) == 1
        line = out["first"][0]
        assert line["yAxis"] == 3
        assert line["label"]["formatter"] == "3% 分界线"
        assert line["lineStyle"]["color"] == "#e0a100"
        assert all(x is None for x in out["rest"])
        assert page._js_errors == []

    def test_us_employment_chart_axis_units(self, page):
        """美国就业图：非农（千人，左轴）与失业率（%，右轴）tooltip 单位区分。"""
        html = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'us_employment',
            y_axes:[{name:'新增非农就业人数 (千人)',position:'left'},
                    {name:'失业率 (%)',position:'right'}],
            series:[
              {name:'美国新增非农就业人数',type:'line',y_axis_index:0,data:[['2026-10',250]]},
              {name:'美国失业率',type:'line',y_axis_index:1,data:[['2026-10',4.0]]},
            ],
          };
          const ins = renderChartNode(node, chart, 6);
          const tip = ins.getOption().tooltip;
          const f = Array.isArray(tip) ? tip[0].formatter : tip.formatter;
          return f([
            {axisValueLabel:'2026-10', seriesName:'美国新增非农就业人数', value:250, marker:'<span>●</span>'},
            {axisValueLabel:'2026-10', seriesName:'美国失业率', value:4.0, marker:'<span>●</span>'},
          ]);
        }""")
        assert "250.00 千人" in html
        assert "4.00 %" in html
        assert page._js_errors == []

    def test_macro_charts_use_two_decimals(self, page):
        """宏观图表数值保留两位小数：消除 359.62897000000004 浮点噪声，tooltip 带轴单位。"""
        out = page.evaluate("""() => {
          const chart = {
            id:'m2_market',
            y_axes:[{name:'万亿元',position:'left'},
                    {name:'A股总市值/M2 (%)',position:'right'},
                    {name:'上证指数 (点)',position:'right',offset:52}],
            series:[
              {name:'M2',type:'line',y_axis_index:0,data:[['2026-09',359.62897000000004]]},
              {name:'A股总市值/M2',type:'line',y_axis_index:1,data:[['2026-09',30.7695]]},
              {name:'上证指数',type:'line',y_axis_index:2,data:[['2026-09',3674.492]]},
            ],
          };
          const mk = () => {
            const node = document.createElement('div');
            node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
            document.body.appendChild(node);
            return node;
          };
          const ins = renderChartNode(mk(), chart, 6);
          // group 透传路径与 id 兜底路径必须产生同一结果
          const insByGroup = renderChartNode(mk(), {...chart, id:'custom_macro'}, 6, {group:'macro'});
          const tip = ins.getOption().tooltip;
          const f = Array.isArray(tip) ? tip[0].formatter : tip.formatter;
          const rows = [
            {axisValueLabel:'2026-09', seriesIndex:0, seriesName:'M2', value:359.62897000000004, marker:'<span>●</span>'},
            {axisValueLabel:'2026-09', seriesIndex:1, seriesName:'A股总市值/M2', value:30.7695, marker:'<span>●</span>'},
            {axisValueLabel:'2026-09', seriesIndex:2, seriesName:'上证指数', value:3674.492, marker:'<span>●</span>'},
          ];
          const grpTip = insByGroup.getOption().tooltip;
          const grpF = Array.isArray(grpTip) ? grpTip[0].formatter : grpTip.formatter;
          return {
            html:f(rows),
            htmlByGroup:grpF(rows),
            axes:ins.getOption().yAxis.map(a=>a.axisLabel.formatter(359.62897000000004)),
            trim:ins.getOption().yAxis[0].axisLabel.formatter(50000),
            pctAxis:ins.getOption().yAxis[1].axisLabel.formatter(30.7695),
          };
        }""")
        html = out["html"]
        assert "359.63 万亿元" in html            # 万亿级补两位小数
        assert "30.77 %" in html                   # 百分比带单位
        assert "3,674.49 点" in html                # 点位两位小数（千分位）
        assert "359.62897000000004" not in html
        assert out["htmlByGroup"] == html
        assert out["axes"][0] == "359.63"
        assert out["trim"] == "50000"               # 刻度去掉无意义尾零，避免「50000.00」噪声
        assert out["pctAxis"] == "30.77%"
        assert page._js_errors == []

    def test_macro_m2_and_fund_charts_adaptive_nonzero_axes(self, page):
        """宏观图5 三轴、基金图1/图2 各轴：非 0 起点自适应、最小值留白；仍按时间窗口过滤。"""
        out = page.evaluate("""() => {
          const mk = () => {
            const node = document.createElement('div');
            node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
            document.body.appendChild(node);
            return node;
          };
          const months = ['2025-11','2025-12','2026-01','2026-02','2026-03','2026-04',
                          '2026-05','2026-06','2026-07','2026-08','2026-09','2026-10'];
          const vals = (base, step) => months.map((m, i) => [m, base + i * step]);
          // 宏观图5：三轴（M2 / A股总市值、市值/M2、上证指数）
          const m2 = {
            id:'m2_market', adaptive_axis:true,
            y_axes:[{name:'万亿元',position:'left'},
                    {name:'A股总市值/M2 (%)',position:'right'},
                    {name:'上证指数 (点)',position:'right',offset:52}],
            series:[
              {name:'M2',type:'line',y_axis_index:0,data:vals(300,3)},
              {name:'A股总市值',type:'line',y_axis_index:0,data:vals(80,2)},
              {name:'A股总市值/M2',type:'line',y_axis_index:1,data:vals(27,0.4)},
              {name:'上证指数',type:'line',y_axis_index:2,data:vals(3600,20)},
            ],
          };
          const insM2 = renderChartNode(mk(), m2, 6);
          const optM2 = insM2.getOption();
          const axesM2 = optM2.yAxis.map((a, ai) => {
            const m = insM2.getModel().getComponent('yAxis', ai).axis.scale.getExtent();
            return {name:a.name, scale:a.scale === true, axisMin:m[0], axisMax:m[1]};
          });
          const catsM2 = (optM2.xAxis[0].data || []).length;   // months=6 应过滤到约 7 个月
          // 基金图1/图2：双轴（净值/份额、数量）
          const fundChart = {
            id:'amac_fund_class', adaptive_axis:true,
            y_axes:[{name:'净值 (万亿元)',position:'left'},
                    {name:'份额 (万亿份)',position:'right'}],
            series:[
              {name:'股票基金',type:'line',y_axis_index:0,dash:false,value_kind:'净值',fund_type:'股票基金',
               data:vals(4.1,0.1)},
              {name:'股票基金份额',type:'line',y_axis_index:1,dash:true,value_kind:'份额',fund_type:'股票基金',
               data:vals(3.2,0.05)},
            ],
          };
          const insFund = renderChartNode(mk(), fundChart, 6);
          const optFund = insFund.getOption();
          const axesFund = optFund.yAxis.map((a, ai) => {
            const m = insFund.getModel().getComponent('yAxis', ai).axis.scale.getExtent();
            return {name:a.name, scale:a.scale === true, axisMin:m[0], axisMax:m[1]};
          });
          // 年度序列（融资回报）带 annual_axis：不走日期过滤，全部类别保留
          const fin = {
            id:'fin_scale_return', adaptive_axis:true, annual_axis:true,
            y_axes:[{name:'规模 (亿元)',position:'left'}],
            series:[{name:'融资规模',type:'bar',y_axis_index:0,
                    data:[['2016',1000],['2025',2000],['2026*',2100]]}],
          };
          const insFin = renderChartNode(mk(), fin, 1);
          const catsFin = (insFin.getOption().xAxis[0].data || []);
          return {axesM2, catsM2, axesFund, catsFin,
                  fundFmt:optFund.yAxis[0].axisLabel.formatter(4.5),
                  m2Fmt:optM2.yAxis[0].axisLabel.formatter(359.6289)};
        }""")
        # 宏观图5 三轴均启用自适应、非 0 起点且最小值在数据下方留白
        assert [a["name"] for a in out["axesM2"]] == ["万亿元", "A股总市值/M2 (%)", "上证指数 (点)"]
        for ax in out["axesM2"]:
            assert ax["scale"] is True, ax
            assert ax["axisMin"] > 0, ax
            assert ax["axisMin"] < ax["axisMax"], ax
        # months=6 时月度序列仍按时间窗口过滤（不被 adaptive_axis 绕过）
        assert out["catsM2"] < 12, out["catsM2"]
        # 基金图双轴同样自适应非 0 且保留两位小数刻度格式
        assert [a["name"] for a in out["axesFund"]] == ["净值 (万亿元)", "份额 (万亿份)"]
        for ax in out["axesFund"]:
            assert ax["scale"] is True, ax
            assert ax["axisMin"] > 0, ax
        assert out["fundFmt"] == "4.50"
        assert out["m2Fmt"] == "359.63"
        # 融资回报年度序列仍完整保留 3 个年度（annual_axis 不受 months=1 过滤）
        assert out["catsFin"] == ["2016", "2025", "2026*"]
        assert page._js_errors == []

    def test_etf_period_tabs_switch_time_dimension(self, page):
        """ETF 看板日/周/月切换：控件存在、分组请求带 period、元信息同步、其它看板不出现。

        分组切流后 ETF 走 /api/dashboard/etf，周期参数由 etf_period 改为 period。
        """
        page.locator('.mod[data-mod="dashboard"]').click()
        reqs = []
        page.on("request", lambda r: reqs.append(r.url) if "/api/dashboard/etf?" in r.url else None)
        _switch(page, "dashetf")
        view = page.locator("#v-dashetf")
        assert view.locator(".etf-period-tabs").count() == 1
        assert [b.inner_text() for b in view.locator("[data-etf-period]").all()] == ["日", "周", "月"]
        assert "active" in (view.locator('[data-etf-period="day"]').get_attribute("class") or "")
        assert page.evaluate("State.etfPeriod") == "day"

        with page.expect_response(lambda r: "/api/dashboard/etf" in r.url, timeout=30000):
            view.locator('[data-etf-period="week"]').click()
        assert page.evaluate("State.etfPeriod") == "week"
        assert "active" in (view.locator('[data-etf-period="week"]').get_attribute("class") or "")
        # renderDash 有 40ms 延后绘制与元信息更新，避免全量并发下读到旧文案
        page.wait_for_function(
            "() => (document.querySelector('#v-dashetf [data-dash-meta]')?.textContent || '').includes('时间维度：周')",
            timeout=5000)
        assert any("period=week" in u for u in reqs)

        with page.expect_response(lambda r: "/api/dashboard/etf" in r.url, timeout=30000):
            view.locator('[data-etf-period="month"]').click()
        assert page.evaluate("State.etfPeriod") == "month"
        assert any("period=month" in u for u in reqs)
        # 维度标签与时间维度互不干扰：切到宽基仍保留月粒度
        view.locator('[data-etf-dim="broad"]').click()
        page.wait_for_timeout(300)
        assert page.evaluate("State.etfPeriod") == "month"
        assert page.evaluate("State.etfDim") == "broad"

        # 非 ETF 看板不出现该控件
        _switch(page, "dashmacro")
        assert page.locator("#v-dashmacro [data-etf-period]").count() == 0
        assert page._js_errors == []

    def test_etf_dim_tabs_switch_charts(self, page):
        _switch(page, "dashetf")
        view = page.locator("#v-dashetf")
        assert view.locator(".etf-dim-tab").count() == 3
        # 默认汇金：应显示汇金图，不显示宽基专属图；每日变化累计图已移除
        assert view.locator('[data-chart-card="etf_huijin"]').count() == 1
        assert view.locator('[data-chart-card="etf_huijin_cumulative"]').count() == 0
        assert view.locator('[data-chart-card="etf_broad_cumulative"]').count() == 0
        assert view.locator('[data-chart-card="etf_kc50_top5"]').count() == 0
        # 切到宽基：主图 + 每日总份额/累计申赎净流入整行图 + 六大宽基各 2 图，六组图各自并作一排
        view.locator('[data-etf-dim="broad"]').click()
        # 六大宽基是切到宽基后按需串行补齐的（每个子维度一次请求），
        # 固定 sleep 会在慢机器上读到只补了一半的 DOM（曾出现 3~4 组就断言 6 组）。
        page.wait_for_function(
            "() => document.querySelectorAll('#v-dashetf .chart-row-pair').length === 6",
            timeout=30000)
        assert view.locator('[data-chart-card="etf_broad"]').count() == 1
        assert view.locator('[data-chart-card="etf_broad_cumulative"]').count() == 1
        assert view.locator('[data-chart-card="etf_broad_cumulative"].wide-card').count() == 1
        first_two = view.locator('[data-dash-charts] > [data-chart-card]').evaluate_all(
            "els=>els.slice(0,2).map(e=>e.dataset.chartCard)")
        assert first_two == ["etf_broad", "etf_broad_cumulative"]
        assert view.locator('[data-chart-card="etf_kc50_top5"]').count() == 1
        assert view.locator('[data-chart-card="etf_kc50_stock"]').count() == 1
        assert view.locator('[data-chart-card="etf_huijin"]').count() == 0
        assert view.locator(".chart-row-pair").count() == 6
        assert view.locator(".chart-row-pair [data-chart-card]").count() == 12
        # 每组并排：合计图在左、Top5 柱状排名图在右
        pair_order = view.locator(".chart-row-pair").first.locator("[data-chart-card]").evaluate_all(
            "els=>els.map(e=>e.dataset.chartCard)")
        assert pair_order[0].endswith("_stock") and pair_order[1].endswith("_top5")
        # 切回黄金：主图 + 累计图（整行）
        view.locator('[data-etf-dim="gold"]').click()
        page.wait_for_timeout(300)
        assert view.locator('[data-chart-card="etf_gold"]').count() == 1
        assert view.locator('[data-chart-card="etf_gold_cumulative"]').count() == 1
        assert view.locator('[data-chart-card="etf_gold_cumulative"].wide-card').count() == 1
        assert view.locator('[data-chart-card="etf_broad"]').count() == 0
        assert view.locator('[data-chart-card="etf_broad_cumulative"]').count() == 0
        assert page._js_errors == []

    def test_macro_nav_country_split_and_us_charts(self, page):
        """左侧导航只保留「宏观指标」；顶部中国/美国标签切到美国渲染 4 张东财图。

        回归：静态资源已更新但后端进程未重启时，顶部标签会出现却没有 macro_us 数据。
        必须从左侧导航真实点击进入，覆盖 switchView 程序化调用无法发现的部署时序问题。

        分组切流后进入宏观页只加载 macro 分组，macro_us 切到美国标签时按需取数。
        """
        nav = page.evaluate("""() => NAV.dashboard.groups.flatMap(g => g.items)
          .map(x => ({id:x.id, name:x.name}))""")
        assert nav == [
            {"id": "dashmacro", "name": "宏观维度"},
            {"id": "dashetf", "name": "ETF 维度"},
            {"id": "dashtrade", "name": "日交易"},
            {"id": "dashbond", "name": "债券"},
            {"id": "dashval", "name": "估值"},
            {"id": "dashfinancing", "name": "融资回报"},
        ]
        page.locator('.mod[data-mod="dashboard"]').click()
        page.locator('.fn[data-view="dashmacro"]').click()
        page.wait_for_function(
            "() => document.querySelector('.view.active')?.id === 'v-dashmacro'"
            " && (State.DB.macro?.charts || []).length > 0", timeout=30000)
        _click_tab_and_wait(page, '#v-dashmacro .macro-dim-tab[data-macro-dim="macro_us"]', "dashmacro_us")
        # 切到美国标签后才按需加载 macro_us 分组
        page.wait_for_function("() => (State.DB.macro_us?.charts || []).length === 4", timeout=30000)
        assert page.evaluate("() => State.DB.macro_us.charts.map(c => c.id)") == [
            "us_gdp", "us_prices", "us_employment", "us_rates"
        ]
        assert page.evaluate("document.querySelector('.view.active')?.id") == "v-dashmacro_us"
        # 切到美国后左侧导航仍统一高亮「宏观指标」
        assert page.evaluate("document.querySelector('.fn.active')?.dataset.view") == "dashmacro"
        view = page.locator("#v-dashmacro_us")
        assert view.locator("[data-chart-card]").count() == 4
        assert view.locator('[data-chart-card="us_gdp"]').count() == 1
        assert view.locator('[data-chart-card="us_prices"]').count() == 1
        assert view.locator('[data-chart-card="us_employment"]').count() == 1
        assert view.locator('[data-chart-card="us_rates"]').count() == 1
        assert "东方财富" in view.inner_text()
        assert "FRED" not in view.inner_text()
        assert page._js_errors == []

    def test_macro_top_tabs_switch_country(self, page):
        """宏观页面顶部中国/美国/基金行业标签：形式同 ETF 维度标签，点击切换对应视图。"""
        page.locator('.mod[data-mod="dashboard"]').click()
        _switch(page, "dashmacro")
        cn = page.locator("#v-dashmacro")
        us = page.locator("#v-dashmacro_us")
        assert cn.locator(".macro-dim-tab").count() == 3
        assert us.locator(".macro-dim-tab").count() == 3
        assert [b.inner_text() for b in cn.locator(".macro-dim-tab").all()] == ["中国", "美国", "基金行业"]
        assert "active" in (cn.locator('[data-macro-dim="macro"]').get_attribute("class") or "")
        assert "active" in (us.locator('[data-macro-dim="macro_us"]').get_attribute("class") or "")

        _click_tab_and_wait(page, '#v-dashmacro .macro-dim-tab[data-macro-dim="macro_us"]', "dashmacro_us")
        assert page.evaluate("document.querySelector('.view.active')?.id") == "v-dashmacro_us"
        assert page.evaluate("document.querySelector('.fn.active')?.dataset.view") == "dashmacro"
        assert us.locator("[data-chart-card]").count() == 4
        assert "active" in (us.locator('[data-macro-dim="macro_us"]').get_attribute("class") or "")

        _click_tab_and_wait(page, '#v-dashmacro_us .macro-dim-tab[data-macro-dim="macro"]', "dashmacro")
        assert page.evaluate("document.querySelector('.view.active')?.id") == "v-dashmacro"
        assert cn.locator("[data-chart-card]").count() > 0
        assert "active" in (cn.locator('[data-macro-dim="macro"]').get_attribute("class") or "")
        assert page._js_errors == []

    def test_fund_tab_navigation_and_two_charts(self, page):
        """宏观顶部「基金行业」标签切到独立视图，2 张 AMAC 图，左侧仍高亮宏观指标。
        并验证基金类型多选组件：默认勾选股票基金+债券基金。"""
        page.locator('.mod[data-mod="dashboard"]').click()
        _switch(page, "dashmacro")
        cn = page.locator("#v-dashmacro")
        # 顶部第三个标签为「基金行业」
        assert [b.inner_text() for b in cn.locator(".macro-dim-tab").all()] == [
            "中国", "美国", "基金行业"]
        _click_tab_and_wait(page, '#v-dashmacro .macro-dim-tab[data-macro-dim="fund"]', "dashfund")
        # 视图激活可能早于看板数据回填，等 DB.fund 就绪后再断言
        page.wait_for_function(
            "() => ((State.DB.fund && State.DB.fund.charts) || []).length === 2", timeout=20000)
        assert page.evaluate("() => (State.DB.fund?.charts || []).map(c => c.id)") == [
            "amac_fund_scale", "amac_fund_class"]
        assert page.evaluate("document.querySelector('.view.active')?.id") == "v-dashfund"
        assert page.evaluate("document.querySelector('.fn.active')?.dataset.view") == "dashmacro"
        fund = page.locator("#v-dashfund")
        assert fund.locator("[data-chart-card]").count() == 2
        assert fund.locator('[data-chart-card="amac_fund_scale"]').count() == 1
        assert fund.locator('[data-chart-card="amac_fund_class"]').count() == 1
        assert "active" in (fund.locator('[data-macro-dim="fund"]').get_attribute("class") or "")
        assert "AMAC" in fund.inner_text()
        # 基金类型多选：7 类，默认勾选股票基金 + 债券基金
        assert fund.locator('[data-fund-type]').count() == 7
        assert page.evaluate("() => State.fundTypes") == ["股票基金", "债券基金"]
        assert fund.locator('[data-fund-type="股票基金"]').is_checked()
        assert fund.locator('[data-fund-type="债券基金"]').is_checked()
        assert not fund.locator('[data-fund-type="货币市场基金"]').is_checked()
        assert "股票 / 债券" in fund.locator('[data-fund-type-label]').inner_text()
        assert page._js_errors == []

    def test_fund_type_picker_multi_select_and_persistence(self, page):
        """基金类型多选：勾选实时重绘、恢复默认、至少保留一类、刷新持久化。"""
        page.locator('.mod[data-mod="dashboard"]').click()
        _switch(page, "dashfund")
        fund = page.locator("#v-dashfund")
        # 先展开下拉（菜单默认隐藏）
        fund.locator('[data-act="fund-type-toggle"]').click()
        # 勾选货币市场基金
        fund.locator('[data-fund-type="货币市场基金"]').check()
        assert "货币市场基金" in page.evaluate("() => State.fundTypes")
        # 取消股票基金
        fund.locator('[data-fund-type="股票基金"]').uncheck()
        assert "股票基金" not in page.evaluate("() => State.fundTypes")
        # 恢复默认
        fund.locator('[data-act="fund-type-reset"]').click()
        assert page.evaluate("() => State.fundTypes") == ["股票基金", "债券基金"]
        # 至少保留一类：取消债券基金后再取消股票基金，最后一项被强制保留
        fund.locator('[data-fund-type="债券基金"]').uncheck()
        fund.locator('[data-fund-type="股票基金"]').click()
        assert page.evaluate("() => State.fundTypes") == ["股票基金"]
        assert fund.locator('[data-fund-type="股票基金"]').is_checked()
        # 刷新后持久化
        page.reload(wait_until="domcontentloaded")
        page.wait_for_function("() => window.__APP_DATA_READY === true", timeout=30000)
        assert page.evaluate("() => State.fundTypes") == ["股票基金"]
        assert page.evaluate("() => localStorage.getItem('mdp_fund_types')") is not None
        assert page._js_errors == []

    def test_fund_charts_zoom_double_axis_and_two_decimals(self, page):
        """基金行业2图：横轴可滑动、图2净值/份额双轴份额虚线、tooltip与刻度保留两位小数。"""
        out = page.evaluate("""() => {
          const node = document.createElement('div');
          node.style.cssText = 'width:600px;height:320px;position:absolute;left:-9999px;top:0';
          document.body.appendChild(node);
          const chart = {
            id:'amac_fund_class',
            y_axes:[{name:'净值 (万亿元)',position:'left'},
                    {name:'份额 (万亿份)',position:'right'}],
            series:[
              {name:'股票基金',type:'line',y_axis_index:0,dash:false,value_kind:'净值',fund_type:'股票基金',
               data:[['2026-09',4.1],['2026-10',4.53]]},
              {name:'股票基金份额',type:'line',y_axis_index:1,dash:true,value_kind:'份额',fund_type:'股票基金',
               data:[['2026-09',3.2],['2026-10',3.4]]},
            ],
          };
          const ins = renderChartNode(node, chart, 6);
          const o = ins.getOption();
          const tip = o.tooltip;
          const f = Array.isArray(tip) ? tip[0].formatter : tip.formatter;
          const html = f([
            {axisValueLabel:'2026-10', seriesName:'股票基金', value:4.5, marker:'<span>●</span>'},
            {axisValueLabel:'2026-10', seriesName:'股票基金份额', value:3.4, marker:'<span>●</span>'},
          ]);
          return {
            zoom:(o.dataZoom||[]).map(z=>z.type),
            axisNames:(o.yAxis||[]).map(a=>a.name),
            series:(o.series||[]).map(s=>({name:s.name,axis:s.yAxisIndex,lineType:s.lineStyle&&s.lineStyle.type})),
            axisFmt:o.yAxis[0].axisLabel.formatter(4.5),
            html,
          };
        }""")
        assert "inside" in out["zoom"] and "slider" in out["zoom"]
        assert out["axisNames"] == ["净值 (万亿元)", "份额 (万亿份)"]
        assert out["series"][0]["axis"] == 0 and out["series"][0]["lineType"] in (None, "solid")
        assert out["series"][1]["axis"] == 1 and out["series"][1]["lineType"] == "dashed"
        assert out["axisFmt"] == "4.50"
        assert "4.50" in out["html"] and "3.40" in out["html"]
        assert page._js_errors == []

    def test_macro_signed_bars_and_deposit_chart(self, page):
        """图3/图6/图7/图8 增量柱状图正值红、负值绿；图8 为人民币存款当月新增。"""
        page.locator('.mod[data-mod="dashboard"]').click()
        _switch(page, "dashmacro")
        view = page.locator("#v-dashmacro")
        deposit_chart = _chart(page, "loan_new_chart")
        assert [s["name"] for s in deposit_chart["series"]] == [
            "人民币存款当月新增", "人民币存款当月新增同比"]
        assert "人民币贷款当月新增" not in view.locator('[data-chart-card="loan_new_chart"]').inner_text()
        names = {
            "credit": "人民币贷款当月新增", "hh_deposit": "居民存款同比多增",
            "gold": "黄金当月新增", "loan_new_chart": "人民币存款当月新增",
        }
        # 图4 新增「人民币贷款当月新增同比」折线（余额同比%，与社融同比共左轴）
        credit_chart = _chart(page, "credit")
        loan_yoy = next(s for s in credit_chart["series"] if s["name"] == "人民币贷款当月新增同比")
        assert loan_yoy["yAxisIndex"] == 0
        assert any(v is not None for v in loan_yoy["data"])
        for chart_id, series_name in names.items():
            chart = _chart(page, chart_id)
            series = next(s for s in chart["series"] if s["name"] == series_name)
            colored = [p for p in series["data"] if isinstance(p, dict)]
            colors = {p.get("itemStyle", {}).get("color") for p in colored}
            assert "#ff3b30" in colors and "#00d47e" in colors, chart_id
            values = [p.get("value") for p in colored]
            assert any(v > 0 for v in values) and any(v < 0 for v in values), chart_id
        # 图6 同时展示居民存款余额（万亿元）右轴线
        hh_chart = _chart(page, "hh_deposit")
        assert [s["name"] for s in hh_chart["series"]] == ["居民存款同比多增", "居民存款余额"]
        assert hh_chart["series"][1]["yAxisIndex"] == 1
        hh_axis_name = page.evaluate("""() => {
          const dom = document.querySelector('[data-chart-card="hh_deposit"] .chart-box');
          return echarts.getInstanceByDom(dom).getOption().yAxis[1].name;
        }""")
        assert hh_axis_name == "居民存款余额 (万亿元)"
        assert page._js_errors == []

    def test_gold_primary_chart_wide(self, page):
        """黄金维度份额变化/申赎净流入图占满一行。"""
        _switch(page, "dashetf")
        view = page.locator("#v-dashetf")
        view.locator('[data-etf-dim="gold"]').click()
        page.wait_for_timeout(400)
        gold = view.locator('[data-chart-card="etf_gold"]')
        assert gold.count() == 1
        assert "wide-card" in (gold.get_attribute("class") or "").split()
        assert view.locator('[data-chart-card="etf_gold_cumulative"]').count() == 1
        assert page._js_errors == []

    def test_etf_cumulative_charts_title_and_bar_series(self, page):
        """黄金累计图改标题且总份额为柱状；宽基累计图每日总份额为柱状、累计净流入仍折线。"""
        _switch(page, "dashetf")
        res = page.evaluate("""async () => {
          const mk = () => {
            const node = document.createElement('div');
            node.style.cssText = 'width:900px;height:420px;position:fixed;left:-9999px;top:0';
            document.body.appendChild(node); return node;
          };
          const out = {};
          for (const [dim, cid] of [['gold','etf_gold_cumulative'],
                                    ['broad','etf_broad_cumulative']]) {
            const r = await fetch('/api/dashboard/etf?months=12&dim=' + dim);
            const data = await r.json();
            const chart = (data.charts || []).find(c => c.id === cid);
            if (!chart) { out[dim] = {error: 'chart missing'}; continue; }
            const node = mk();
            const ins = renderEtfChartNode(node, chart, 12);
            const opt = ins.getOption();
            out[dim] = {
              title: chart.title,
              cfgTypes: (chart.series || []).map(s => s.type),
              optTypes: (opt.series || []).map(s => s.type),
              xBoundary: (opt.xAxis || []).map(a => a.boundaryGap),
              axes: (opt.yAxis || []).map(a => a.name),
            };
            ins.dispose(); node.remove();
          }
          return out;
        }""")
        assert res["gold"].get("error") is None, res
        assert res["gold"]["title"] == "黄金维度 · 区间累计份额变化及资金流入"
        assert res["gold"]["cfgTypes"] == ["line", "line", "bar"]
        assert res["gold"]["optTypes"] == ["line", "line", "bar"]
        assert res["broad"]["title"] == "宽基维度 · 每日总份额/累计申赎净流入"
        assert res["broad"]["cfgTypes"] == ["bar", "line"]
        assert res["broad"]["optTypes"] == ["bar", "line"]
        # 含柱状系列时类目轴必须保留 boundaryGap，否则首尾柱被裁半
        assert all(b is True for b in res["broad"]["xBoundary"])
        assert page._js_errors == []

    def test_broad_rank_detail_collapse_and_pagination(self, page):
        """宽基 Top5 柱状图明细：可收起，分页每页 10 行；六组共用同一实现。"""
        _switch(page, "dashetf")
        view = page.locator("#v-dashetf")
        view.locator('[data-etf-dim="broad"]').click()
        # 宽基六大类各自 2 图由后台串行补齐，固定 sleep 会读到只渲染了一部分的半成品 DOM
        page.wait_for_function(
            "() => document.querySelectorAll('#v-dashetf [data-detail-for$=\"_top5\"]').length === 6",
            timeout=30000)
        assert view.locator('[data-detail-for$="_top5"]').count() == 6
        panel = view.locator('[data-detail-for="etf_hs300_top5"]')
        assert panel.is_hidden()

        # 24 条模拟数据 -> 3 页，每页 10 行；只拦截单 ETF 每日明细接口
        rows = [{
            "交易日期": f"2026-09-{24 - i:02d}",
            "净流入(亿元)": 10.0 + i,
            "份额(亿份)": 100.0 + i,
            "份额变化(亿份)": 0.5 + i,
            "份额变化率(%)": 1.0 + i / 10,
        } for i in range(24)]

        def _route_detail(route):
            query = route.request.url.split("?", 1)[1] if "?" in route.request.url else ""
            params = dict(x.split("=", 1) for x in query.split("&") if "=" in x)
            page_no = int(params.get("page", "1"))
            size = int(params.get("page_size", "10"))
            offset = (page_no - 1) * size
            route.fulfill(status=200, content_type="application/json", body=json.dumps({
                "total": len(rows), "pages": (len(rows) + size - 1) // size,
                "page": page_no, "page_size": size, "rows": rows[offset:offset + size],
            }, ensure_ascii=False))

        page.route("**/api/data/etf?*", _route_detail)
        page.evaluate("""() => {
          const chart = {id:'etf_hs300_top5', dim:'broad', detail_start:'2026-09-01',
                         detail_end:'2026-09-30', rank_meta:[{code:'510300', name:'沪深300ETF测试'}]};
          return etfOpenBroadRankDetail(chart, chart.rank_meta[0]);
        }""")
        panel.wait_for(state="visible")
        page.wait_for_function("""() => {
          const p = document.querySelector('[data-detail-for="etf_hs300_top5"]');
          return p && p.querySelectorAll('tbody tr').length === 10 && p.textContent.includes('每页 10 行');
        }""")
        assert panel.locator('[data-act="etf-rank-close"]').inner_text().strip() == "收起"
        assert "第 1/3 页" in panel.inner_text()
        first_date = panel.locator("tbody tr").first.locator("td").first.inner_text()

        panel.locator('[data-act="etf-rank-next"]').click()
        page.wait_for_function("""() => document.querySelector('[data-detail-for="etf_hs300_top5"]')
          .textContent.includes('第 2/3 页')""")
        assert panel.locator("tbody tr").count() == 10
        assert panel.locator("tbody tr").first.locator("td").first.inner_text() != first_date

        panel.locator('[data-act="etf-rank-prev"]').click()
        page.wait_for_function("""() => document.querySelector('[data-detail-for="etf_hs300_top5"]')
          .textContent.includes('第 1/3 页')""")
        # 同一根柱子的元数据再次触发即收起，第三次触发重新展开
        page.evaluate("""() => {
          const chart = {id:'etf_hs300_top5', dim:'broad', detail_start:'2026-09-01',
                         detail_end:'2026-09-30', rank_meta:[{code:'510300', name:'沪深300ETF测试'}]};
          return etfOpenBroadRankDetail(chart, chart.rank_meta[0]);
        }""")
        page.wait_for_timeout(150)
        assert panel.is_hidden()
        page.evaluate("""() => {
          const chart = {id:'etf_hs300_top5', dim:'broad', detail_start:'2026-09-01',
                         detail_end:'2026-09-30', rank_meta:[{code:'510300', name:'沪深300ETF测试'}]};
          return etfOpenBroadRankDetail(chart, chart.rank_meta[0]);
        }""")
        panel.wait_for(state="visible")
        panel.locator('[data-act="etf-rank-close"]').click()
        assert panel.is_hidden()
        assert page._js_errors == []


class TestTaskCenterPage:
    """任务中心页：列表渲染、详情弹窗、筛选与状态刷新。"""

    def _create_quick_task(self, page) -> str:
        """通过页面同源的 API 提交一个轻量任务（宏观指标重算），避免跑真实采集。"""
        return page.evaluate("""async () => {
          const r = await fetch('/api/tasks', {
            method:'POST', headers:{'Content-Type':'application/json'},
            body: JSON.stringify({kind:'derived_recompute', params:{}})
          });
          const d = await r.json();
          return d.task_id;
        }""")

    def test_no_batch_retry_failed_button(self, page):
        """筛选区不再提供批量「重跑失败」入口，只保留逐条重跑 / 续跑。"""
        _switch(page, "tasks")
        page.wait_for_selector('[data-act="task-refresh"]', timeout=10000)
        assert page.locator('[data-act="task-retry-failed"]').count() == 0
        assert page.locator('[data-act="task-retry-failed-run"]').count() == 0

    def test_task_center_lists_and_shows_detail(self, page):
        _switch(page, "tasks")
        page.wait_for_selector('[data-act="task-refresh"]', timeout=10000)
        # 任务中心不再保留「执行数据处理批任务」入口，重算统一在数据处理模块发起
        assert page.locator('[data-act="task-run-process"]').count() == 0

        task_id = self._create_quick_task(page)
        assert task_id, "任务提交后应返回 task_id"

        # 刷新列表并等待任务出现在表格里
        page.click('[data-act="task-refresh"]')
        page.wait_for_function(
            """(id) => document.body.innerText.includes(id)""", arg=task_id, timeout=15000
        )

        # 详情弹窗：能看到任务ID、参数与执行日志区
        page.click(f'[data-act="task-detail"][data-id="{task_id}"]')
        page.wait_for_selector(".modal-box", timeout=10000)
        modal_text = page.locator(".modal-box").inner_text()
        assert task_id in modal_text
        assert "数据处理任务" in modal_text
        assert "执行日志" in modal_text

        page.click('[data-act="modal-cancel"]')
        page.wait_for_selector(".modal-box", state="detached", timeout=5000)
        assert page._js_errors == []

    def test_task_center_delete_protects_recent_tasks(self, page):
        """最近一周任务的删除按钮置灰；超过一周的任务仍可在二次确认后删除。"""
        _switch(page, "tasks")
        task_id = self._create_quick_task(page)
        assert task_id
        page.wait_for_function("""(id) => {
          const t = State.TASK_STATE.tasks.find(x => x.id === id);
          return t && ['success', 'failed', 'cancelled'].includes(t.status);
        }""", arg=task_id, timeout=15000)

        # 刚跑完的任务：列表和详情的删除按钮都不可点
        page.wait_for_function("""(id) => {
          const b = document.querySelector(`[data-act="task-delete"][data-id="${id}"]`);
          return b && b.disabled;
        }""", arg=task_id, timeout=15000)
        page.click(f'[data-act="task-detail"][data-id="{task_id}"]')
        page.wait_for_selector(".modal-box", timeout=5000)
        assert page.is_disabled(f'.modal-box [data-act="task-delete"][data-id="{task_id}"]')
        page.click('[data-act="modal-cancel"]')

        # 插一条 9 天前的完成记录，验证超过一周仍可删除
        from datetime import datetime, timedelta

        cfg = json.loads(Path(api_state.CONFIG_PATH).read_text(encoding="utf-8"))
        ts = (datetime.now() - timedelta(days=9)).strftime("%Y-%m-%d %H:%M:%S")
        old_id = "webui_old_task1"
        with storage.connect(cfg["storage"]["db_path"]) as conn:
            conn.execute(
                "INSERT INTO task_run(id, kind, category, name, trigger_type, params, "
                "status, queued_at, start_at, end_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (old_id, "derived_recompute", "process", "宏观指标重算", "manual",
                 "{}", "success", ts, ts, ts),
            )
        page.evaluate("() => { State.TASK_STATE.pageSize = 100; return loadTasks(); }")
        page.wait_for_function("""(id) => State.TASK_STATE.tasks.some(t => t.id === id)""",
                               arg=old_id, timeout=15000)
        btn = page.locator(f'[data-act="task-delete"][data-id="{old_id}"]')
        assert btn.is_enabled()
        btn.click()
        page.wait_for_selector(".modal-box", timeout=5000)
        assert "删除任务记录" in page.locator(".modal-box").inner_text()
        page.click('[data-act="modal-ok"]')
        page.wait_for_function("""(id) => !State.TASK_STATE.tasks.some(t => t.id === id)""",
                               arg=old_id, timeout=15000)
        assert page._js_errors == []

    def test_task_center_exchange_cooldown_bar_and_manual_recover(self, page):
        """交易所采集失败冷却提示条：上交所显示需手动恢复、深交所提示到期自动恢复；点击恢复后清除冷却。"""
        from market_data.collectors.trade import EXCHANGE_COOLDOWN_META_KEYS

        cfg = json.loads(Path(api_state.CONFIG_PATH).read_text(encoding="utf-8"))
        db = cfg["storage"]["db_path"]
        storage.set_meta(db, EXCHANGE_COOLDOWN_META_KEYS["sse"], str(int(time.time()) + 600))
        storage.set_meta(db, EXCHANGE_COOLDOWN_META_KEYS["szse"], str(int(time.time()) + 600))
        try:
            _switch(page, "tasks")
            page.wait_for_selector(".exchange-cooldown-bar", timeout=10000)
            bar_text = page.locator(".exchange-cooldown-bar").inner_text()
            assert "深交所" in bar_text and "上交所" in bar_text and "需手动恢复" in bar_text
            assert "自动恢复后续请求" in bar_text and "不自动重跑本次失败任务" in bar_text
            assert page.locator('[data-act="exchange-cooldown-recover"][data-market="szse"]').count() == 1
            assert "立即恢复深交所" in page.locator(
                '[data-act="exchange-cooldown-recover"][data-market="szse"]').inner_text()

            page.click('[data-act="exchange-cooldown-recover"][data-market="szse"]')
            page.wait_for_selector(".modal-box", timeout=5000)
            modal_text = page.locator(".modal-box").inner_text()
            assert "立即恢复" in modal_text and "深交所" in modal_text
            assert "不会自动重跑本次失败任务" in modal_text
            page.click('[data-act="modal-ok"]')
            page.wait_for_function("""() => {
              const c = (State.TASK_STATE.cooldowns||[]).find(x => x.market === 'szse');
              return c && c.active === false;
            }""", timeout=10000)
            assert page.locator('[data-act="exchange-cooldown-recover"][data-market="szse"]').count() == 0
            assert page.locator('[data-act="exchange-cooldown-recover"][data-market="sse"]').count() == 1
            assert storage.get_meta(db, EXCHANGE_COOLDOWN_META_KEYS["szse"]) == ""
        finally:
            for key in EXCHANGE_COOLDOWN_META_KEYS.values():
                storage.set_meta(db, key, "")
        assert page._js_errors == []

    def test_task_center_force_stop_button_and_confirm(self, page):
        """任务中心运行中任务显示「强制停止」按钮，点击先弹二次确认（不直接执行）。"""
        _switch(page, "tasks")
        page.wait_for_selector('[data-act="task-refresh"]', timeout=10000)
        page.evaluate("""() => {
          stopTaskTimer();
          State.TASK_STATE.tasks = [{
            id:'fake_running_1', kind:'derived_recompute', category:'process',
            name:'宏观指标重算', trigger:'manual', status:'running',
            queued_at:'2026-12-26 15:00:00', start_at:'2026-12-26 15:00:01',
            end_at:null, duration_ms:null, result:null, error:null, steps:[]
          }];
          State.TASK_STATE.running = true;
          rerenderView('tasks');
        }""")
        btn = page.locator('[data-act="task-force-stop"][data-id="fake_running_1"]')
        assert btn.count() == 1 and btn.is_enabled()
        btn.click()
        page.wait_for_selector(".modal-box", timeout=5000)
        modal_text = page.locator(".modal-box").inner_text()
        assert "强制停止任务" in modal_text and "fake_running_1" in modal_text
        assert "释放任务队列" in modal_text
        page.click('[data-act="modal-cancel"]')
        page.wait_for_selector(".modal-box", state="detached", timeout=5000)
        # 已结束/成功任务不显示强制停止按钮
        page.evaluate("""() => {
          State.TASK_STATE.tasks = [{
            id:'fake_done_1', kind:'derived_recompute', category:'process',
            name:'宏观指标重算', trigger:'manual', status:'success',
            queued_at:'2026-12-26 15:00:00', start_at:'2026-12-26 15:00:01',
            end_at:'2026-12-26 15:00:02', duration_ms:1000, result:'ok', error:null, steps:[]
          }];
          rerenderView('tasks');
        }""")
        assert page.locator('[data-act="task-force-stop"][data-id="fake_done_1"]').count() == 0
        assert page._js_errors == []

    def test_task_center_filter_buttons(self, page):
        _switch(page, "tasks")
        page.wait_for_selector('[data-act="task-filter"]', timeout=10000)

        # 切到「数据处理任务」筛选，按钮高亮且列表请求带上 category=process
        page.click('[data-act="task-filter"][data-filter="process"]')
        page.wait_for_function("""() => {
          const b = document.querySelector('[data-act="task-filter"][data-filter="process"]');
          return b && b.className.includes('btn-primary');
        }""", timeout=10000)

        page.click('[data-act="task-filter"][data-filter="all"]')
        page.wait_for_function("""() => {
          const b = document.querySelector('[data-act="task-filter"][data-filter="all"]');
          return b && b.className.includes('btn-primary');
        }""", timeout=10000)
        assert page._js_errors == []

    def test_leaving_task_center_stops_polling(self, page):
        """离开任务中心应停掉 3 秒轮询，避免后台空转。"""
        _switch(page, "tasks")
        page.wait_for_timeout(200)
        assert page.evaluate("() => State.TASK_TIMER !== null")

        _switch(page, "ovCollect")
        page.wait_for_timeout(200)
        assert page.evaluate("() => State.TASK_TIMER === null")

    def test_task_center_pagination_and_ordering(self, page):
        """任务列表分页：页大小可切、按入队时间倒序、页码信息可见。"""
        _switch(page, "tasks")
        # 空库时列表不渲染分页条（只显示「暂无任务记录」），因此先攒够任务再等分页控件，
        # 避免依赖同 module 其它用例残留的数据（并发/乱序执行时不成立）。
        for _ in range(3):
            self._create_quick_task(page)
        page.click('[data-act="task-refresh"]')
        page.wait_for_selector("[data-act='task-pagesize']", timeout=15000)
        page.wait_for_timeout(600)

        page.select_option("[data-act='task-pagesize']", "20")
        page.wait_for_timeout(600)
        assert page.evaluate("() => State.TASK_STATE.pageSize === 20")

        # 分页条展示「按入队时间倒序」
        hint = page.locator("#v-tasks .ctl-params").last.inner_text()
        assert "按入队时间倒序" in hint and "共" in hint

        # 后端返回的列表本身是倒序的：第一行时间不早于第二行
        dates = page.evaluate("""() => State.TASK_STATE.tasks.slice(0,2).map(t=>t.queued_at)""")
        if len(dates) == 2:
            assert dates[0] >= dates[1]
        assert page._js_errors == []

    def test_task_detail_shows_orchestration_steps(self, page):
        """编排任务详情要展示分步状态，而不是只有一段结果文本。"""
        _switch(page, "tasks")
        task_id = page.evaluate("""async () => {
          const r = await fetch('/api/tasks', {
            method:'POST', headers:{'Content-Type':'application/json'},
            body: JSON.stringify({kind:'orchestration', params:{steps:[{stage:'derived'}]}})
          });
          return (await r.json()).task_id;
        }""")
        assert task_id
        page.wait_for_function("() => { loadTasks(); return true; }")
        page.wait_for_timeout(1200)
        page.click(f'[data-act="task-detail"][data-id="{task_id}"]')
        page.wait_for_selector(".modal-box", timeout=10000)
        text = page.locator(".modal-box").inner_text()
        assert "编排步骤" in text and "宏观指标重算" in text
        page.click('[data-act="modal-cancel"]')
        assert page._js_errors == []


class TestSchedulerOrchestrationPage:
    """任务调度页：预设模板与自定义编排步骤。"""

    def test_presets_and_custom_steps(self, page):
        _switch(page, "tasksched")
        page.wait_for_selector("#dpSchedPipeline", timeout=10000)

        options = page.eval_on_selector_all(
            "#dpSchedPipeline option", "els => els.map(e => e.value)")
        assert options == ["collect_process", "collect_only", "process_only", "custom"]

        # 默认不是自定义 → 步骤勾选行隐藏
        assert page.locator("#dpSchedFlowRow").is_hidden()

        # 选「自定义编排」→ 展开 4 个步骤勾选框（交易采集已并入数据采集）
        page.select_option("#dpSchedPipeline", "custom")
        page.wait_for_selector("#dpSchedFlowRow", state="visible", timeout=5000)
        assert page.locator("#dpSchedFlowRow [data-sched-stage]").count() == 4

        # 只留「宏观指标重算」，保存后生效编排只剩这一步
        for stage in ("collect", "trade", "dw"):
            page.uncheck(f"#dpSchedFlowRow [data-sched-stage='{stage}']")
        page.click('[data-act="save-sched"]')
        page.wait_for_timeout(800)
        flow = page.evaluate("() => State.S.scheduler.flow.map(s => s.stage)")
        assert flow == ["derived"]
        assert page.evaluate("() => State.S.scheduler.pipeline") == "custom"
        assert page._js_errors == []

    def test_switch_back_to_preset_collapses_steps(self, page):
        _switch(page, "tasksched")
        page.wait_for_selector("#dpSchedPipeline", timeout=10000)
        page.select_option("#dpSchedPipeline", "collect_process")
        page.click('[data-act="save-sched"]')
        page.wait_for_timeout(800)
        assert page.evaluate("() => State.S.scheduler.pipeline") == "collect_process"
        assert page.locator("#dpSchedFlowRow").is_hidden()

    def test_repeat_interval_input_and_save(self, page):
        """定时调度页暴露重复间隔，保存后写入 scheduler.repeat_minutes。"""
        _switch(page, "tasksched")
        page.wait_for_selector("#dpSchedRepeat", timeout=10000)
        assert int(page.input_value("#dpSchedRepeat") or 0) >= 0
        text = page.locator("#v-tasksched").inner_text()
        assert "重复间隔" in text and "冷却" in text
        assert "每天仅触发一次" not in text
        page.fill("#dpSchedRepeat", "15")
        page.click('[data-act="save-sched"]')
        # 并发跑时保存接口 + 回读可能有排队，5s 偏紧，放宽到 15s
        page.wait_for_function("() => State.S.scheduler && State.S.scheduler.repeat_minutes === 15", timeout=15000)
        assert page._js_errors == []

    def test_index_window_shows_last_trade_day_not_config(self, page):
        """「各指标默认采集时间」指数行：显示最近交易日，说明不含「显式配置」。"""
        _switch(page, "tasksched")
        page.wait_for_function("() => typeof State.SCHED_WINDOWS !== 'undefined' && State.SCHED_WINDOWS.index && State.SCHED_WINDOWS.index.end", timeout=10000)
        # 表格中「指数日线（全部）」所在行的四列
        row = page.evaluate("""() => {
            const tr = [...document.querySelectorAll('#v-tasksched tbody tr')]
              .find(r => r.innerText.includes('指数日线（全部）'));
            return tr ? [...tr.querySelectorAll('td')].map(td => td.innerText.trim()) : null;
        }""")
        assert row and len(row) == 4, row
        w = page.evaluate("() => State.SCHED_WINDOWS.index")
        # 采集窗口 = 最近已结束交易日（start=end），不再显示配置里的显式区间
        assert row[2] == f"{w['start']} ~ {w['end']}", row
        assert w["start"] == w["end"] == page.evaluate("() => State.SCHED_WINDOWS.last_trade_date")
        # 说明去掉「显式配置优先」字样，与 ETF / 交易口径一致
        assert "最近一个已结束交易日" in row[3], row
        assert "配置" not in row[3], row
        assert "2026-11-27" not in page.locator("#v-tasksched").inner_text()
        assert page._js_errors == []

    def test_recent_schedule_history_follows_config_card(self, page):
        """最近调度记录紧跟定时调度卡之后，说明与时间窗口卡留在后面。"""
        _switch(page, "tasksched")
        page.wait_for_selector("#dpSchedPipeline", timeout=10000)
        heads = page.eval_on_selector_all(
            "#v-tasksched h3", "els => els.map(e => e.innerText.trim())")
        assert any("定时调度" in h for h in heads)
        idx = {h: i for i, h in enumerate(heads)}
        sched = next(i for i, h in enumerate(heads) if "定时调度" in h)
        assert sched < idx["最近调度记录"] < idx["触发逻辑说明"] < idx["各指标默认采集时间"]
        assert page._js_errors == []

    def test_default_collection_time_notes(self, page, live_server):
        """「各指标默认采集时间」：交易 9 类、股指期货 T-1/收盘后发布、两融与快照独立时刻。"""
        import market_data.storage as _storage
        import json as _json
        cfg = _json.loads(api_state.CONFIG_PATH.read_text(encoding="utf-8"))
        _storage.seed_scheduled_tasks(_storage.db_path(cfg, api_state.BASE_DIR))
        _switch(page, "tasksched")
        page.wait_for_function(
            "() => typeof State.SCHED_WINDOWS !== 'undefined' && State.SCHED_WINDOWS.trade",
            timeout=10000)
        page.evaluate("async () => { await loadScheduledTasks(); rerenderView('tasksched'); }")
        card = page.locator("#v-tasksched .card").filter(has_text="各指标默认采集时间")
        text = card.inner_text()
        assert "交易原始数据（9 类）" in text
        assert "股指期货持仓与基差" in text
        assert "独立定时任务" in text and "当天" in text
        # 两融 / 快照 / 股指期货独立任务时刻来自 State.SCHED_TASKS（种子与线上配置可能不同）
        def _task_time(src):
            return page.evaluate("""(src) => {
                const t = (State.SCHED_TASKS.tasks||[]).find(
                  x => x.kind==='collect_trade' && (x.params?.sources||[]).includes(src));
                return t ? t.time : '';
            }""", src)
        margin_t = _task_time("margin")
        snap_t = _task_time("snapshot")
        fut_t = _task_time("index_futures")
        assert "两融账户" in text and margin_t and margin_t in text
        assert "全A个股快照" in text and "历史行情补数" in text and "精确采集" in text
        assert "不可回溯" not in text and "仅当日" not in text
        if snap_t:
            assert snap_t in text
        assert fut_t and fut_t in text and "收盘后发布" in text
        assert "T-1" in text
        # 说明列允许换行完整展示（cell-wrap），不再用单行省略截断（cell-clip）
        assert page.evaluate("""() => {
            const cell = document.querySelector('#v-tasksched .cell-wrap');
            if (!cell) return false;
            const st = getComputedStyle(cell);
            return st.whiteSpace === 'normal' && st.overflow !== 'hidden' && st.textOverflow !== 'ellipsis';
        }""")
        assert page._js_errors == []


class TestOverviewFlowCards:
    """总览近一周两张图表卡：每日申赎净流入（左轴汇金/宽基、右轴黄金）与每日市场成交/两融净增。"""

    def test_weekly_charts_and_kpis(self, page, live_server):
        _switch(page, "ovCollect")
        page.wait_for_function(
            "() => document.querySelectorAll('#v-ovCollect [data-ov-flow-kpi]').length === 3",
            timeout=10000)
        page.wait_for_timeout(350)
        view = page.locator("#v-ovCollect")
        txt = view.inner_text()
        for label in ("近一周 · 每日申赎净流入", "近一周 · 每日市场成交与两融净增",
                      "周合计 · 汇金", "周合计 · 黄金", "周合计 · 宽基",
                      "周日均成交", "近20日均成交", "两融周净增"):
            assert label in txt, label
        for old in ("最近一个交易日", "合计申赎净流入", "两融余额净增"):
            assert old not in txt, old

        # 前两张卡：每张 3 个 KPI + 一张 ECharts 图；另加期货净持仓图（第 3 张图）
        assert view.locator("[data-ov-flow-card]").count() == 1
        assert view.locator("[data-ov-margin-card]").count() == 1
        assert view.locator("[data-ov-fut-card]").count() == 1
        assert view.locator("[data-ov-val-card]").count() == 1
        assert view.locator("[data-ov-flow-kpi]").count() == 3
        assert view.locator("[data-ov-margin-kpi]").count() == 3
        assert view.locator(".ov-chart canvas").count() == 3

        # KPI 数值：种子库 2026-10-23 / 10-26；汇金 +7.00、黄金 +4.80、宽基 +8.00 亿元
        flow_txt = view.locator("[data-ov-flow-stats]").inner_text()
        assert "+7.00" in flow_txt and "+4.80" in flow_txt and "+8.00" in flow_txt, flow_txt
        margin_txt = view.locator("[data-ov-margin-stats]").inner_text()
        # 周日均与近20日均均为 (7000+7200)/2 = 7100 亿 = 0.71 万亿；两融 +50 亿（2 日）
        assert "0.71" in margin_txt and "+50.00" in margin_txt, margin_txt
        assert "两融周净增（2 日）" in margin_txt

        # 聚合接口：保留 day/week 窗口并新增逐日 daily / summary
        payload = page.evaluate(
            "async () => await fetch('/api/overview/flow-windows').then(r => r.json())")
        assert "rows" not in payload, payload
        assert set(payload["dims"]) == {"huijin", "gold", "broad"}
        for dim in ("huijin", "gold", "broad"):
            wins = payload["dims"][dim]["windows"]
            assert [w["key"] for w in wins] == ["day", "week"], wins
            assert [r["date"] for r in payload["dims"][dim]["daily"]] == [
                "2026-10-23", "2026-10-26"]
        ms = payload["margin"]["summary"]
        assert ms["from"] == "2026-10-23" and ms["to"] == "2026-10-26"
        assert ms["days"] == 2 and ms["margin_days"] == 2
        assert ms["margin_net"] == pytest.approx(50.0)
        assert [r["date"] for r in payload["margin"]["daily"]] == [
            "2026-10-23", "2026-10-26"]

        # 图表配置：图例区分汇金/宽基/黄金；黄金走右轴；两轴零线对齐；成交图无近20日均线
        info = page.evaluate("""() => {
          const flowNode = document.querySelector('#v-ovCollect [data-ov-flow-chart]');
          const marginNode = document.querySelector('#v-ovCollect [data-ov-margin-chart]');
          const flow = echarts.getInstanceByDom(flowNode);
          const margin = echarts.getInstanceByDom(marginNode);
          if(!flow || !margin) return null;
          const f = flow.getOption(), m = margin.getOption();
          return {
            fLegend: f.legend[0].data,
            fSeries: f.series.map(s=>({name:s.name, type:s.type, y:s.yAxisIndex, data:s.data})),
            fAxes: f.yAxis.map(a=>({name:a.name, min:a.min, max:a.max})),
            mLegend: m.legend[0].data,
            mSeries: m.series.map(s=>({name:s.name, type:s.type, y:s.yAxisIndex, data:s.data})),
          };
        }""")
        assert info, "总览两张图未初始化"
        assert info["fLegend"] == ["汇金（左轴）", "宽基（左轴）", "黄金（右轴）"]
        assert [s["name"] for s in info["fSeries"]] == [
            "汇金（左轴）", "宽基（左轴）", "黄金（右轴）"]
        assert [s["y"] for s in info["fSeries"]] == [0, 0, 1]
        assert all(s["type"] == "bar" for s in info["fSeries"])
        axes = info["fAxes"]
        f0 = -axes[0]["min"] / (axes[0]["max"] - axes[0]["min"])
        f1 = -axes[1]["min"] / (axes[1]["max"] - axes[1]["min"])
        assert abs(f0 - f1) < 1e-6, axes  # 两轴零线像素对齐

        assert info["mLegend"] == ["全A成交额（左轴）", "周日均成交", "两融净增（右轴）"]
        m_names = [s["name"] for s in info["mSeries"]]
        assert "近20日均成交" not in m_names and "近20日均成交" not in info["mLegend"]
        assert m_names[:3] == ["全A成交额（左轴）", "周日均成交", "两融净增（右轴）"]
        assert info["mSeries"][1]["type"] == "line" and info["mSeries"][2]["type"] == "line"

        # 图形下方不再保留口径注解
        flow_card_txt = view.locator("[data-ov-flow-card]").inner_text()
        margin_card_txt = view.locator("[data-ov-margin-card]").inner_text()
        assert "周合计为区间内" not in flow_card_txt
        assert "柱：" not in margin_card_txt
        assert page._js_errors == []


    def test_market_watch_futures_and_valuation(self, page, live_server):
        """总览新增：近一周股指期货净持仓走势（线+基差柱）与主要指数估值（含中证红利）。"""
        _switch(page, "ovCollect")
        page.wait_for_selector('#v-ovCollect [data-ov-val-row="csi_dividend"]', timeout=10000)
        page.wait_for_timeout(350)
        view = page.locator("#v-ovCollect")
        txt = view.inner_text()
        for label in ("近一周 · 股指期货净持仓走势", "主要指数估值",
                      "四品种合计净持仓", "周变动（较 10-23）", "净空最大",
                      "基差均值（最新）", "中证红利", "风险溢价率", "估值指标",
                      "最新涨幅"):
            assert label in txt, label
        # 表头不再出现「估值百分位（近 5 年）」字样
        assert "估值百分位" not in txt

        # 估值表 12 行，每行含 PE / PB（及风险溢价率/ROE）多个指标
        keys = view.locator("[data-ov-val-row]").evaluate_all(
            "els => els.map(e => e.dataset.ovValRow)")
        assert keys == ["sh", "hs300", "kc50", "cyb", "kczz", "csi500",
                        "csi1000", "csi2000", "csi_dividend", "ndx", "spx", "all_a"]
        payload = page.evaluate(
            "async () => await fetch('/api/overview/market-watch').then(r => r.json())")
        assert [it["name"] for it in payload["valuation"]["items"]] == [
            "上证指数", "沪深300", "科创50", "创业板指", "科创综指", "中证500",
            "中证1000", "中证2000", "中证红利", "纳斯达克100", "标普500", "全A"]
        # 4 个重要指数：整行淡蓝填充 + ★ 星标 + 亮蓝字体
        important = [it["key"] for it in payload["valuation"]["items"] if it["important"]]
        assert important == ["kc50", "cyb", "ndx", "spx"]
        marked = view.locator("[data-ov-val-row]").evaluate_all(
            "els => els.filter(e => e.classList.contains('ov-val-important'))"
            ".map(e => e.dataset.ovValRow)")
        assert marked == important
        assert view.locator(".ov-val-star").count() == 4
        div = next(it for it in payload["valuation"]["items"] if it["key"] == "csi_dividend")
        div_row = view.locator('[data-ov-val-row="csi_dividend"]')
        assert f"{div['pct_5y']:.2f}%" in div_row.inner_text()
        assert f"{div['pct_5y']:.2f}%" in (div_row.get_attribute("title") or "")
        assert div["metric"] == "risk_premium" and div["unit"] == "%"
        assert div["value"] == 6.0 and div["point"] == 5500.0
        assert div["change_pct"] == 0.0
        # 每行新增「最新涨幅」列（种子收盘价逐日持平 → 0.00%）
        chg = view.locator("[data-ov-val-chg]")
        assert chg.count() == 12
        assert chg.first.inner_text().strip() == "0.00%"
        # 多指标单元格：科创50 行同时显示 PE / PB / ROE 三个指标值
        kc_row = view.locator('[data-ov-val-row="kc50"] [data-ov-val-metric]').inner_text()
        assert "PE" in kc_row and "45.00" in kc_row
        assert "PB" in kc_row and "6.50" in kc_row
        assert "ROE" in kc_row and "12.50" in kc_row
        assert payload["futures"]["summary"]["days"] == 2

        sub = view.locator("[data-ov-fut-sub]").inner_text()
        assert "2026-10-23 ~ 2026-10-26 · 2 个交易日" in sub
        vsub = view.locator("[data-ov-val-sub]").inner_text()
        assert "2026-10-26 · PE(TTM) / PB / ROE / 风险溢价率 · 百分位为近 5 年" in vsub
        assert view.locator("[data-ov-fut-kpi]").count() == 4

        info = page.evaluate("""() => {
          const node = document.querySelector('#v-ovCollect [data-ov-fut-chart]');
          const ins = echarts.getInstanceByDom(node);
          if(!ins) return null;
          const o = ins.getOption();
          return {
            legend: o.legend[0].data,
            series: o.series.map(s => ({name:s.name, type:s.type, y:s.yAxisIndex})),
            axes: o.yAxis.map(a => a.name),
          };
        }""")
        assert info, "股指期货净持仓图未初始化"
        assert info["legend"] == ["IF 沪深300", "IH 上证50", "IC 中证500", "IM 中证1000"]
        assert [s["name"] for s in info["series"]] == [
            "IF 基差", "IH 基差", "IC 基差", "IM 基差",
            "IF 沪深300", "IH 上证50", "IC 中证500", "IM 中证1000"]
        assert [s["type"] for s in info["series"]] == ["bar"] * 4 + ["line"] * 4
        assert [s["y"] for s in info["series"]] == [1] * 4 + [0] * 4
        assert info["axes"] == ["净持仓（万手）", "基差（点）"]
        assert page._js_errors == []

    def test_market_watch_bond_yield_dual_axis_no_spread(self, page, live_server):
        """总览第三行：近一周 10 年期中美国债收益率，左轴中债 / 右轴美债，图形不画利差；
        KPI 卡片居中展示中债 / 美债 / 最新中美利差（美 − 中）。"""
        cfg = json.loads(api_state.CONFIG_PATH.read_text(encoding="utf-8"))
        db = storage.db_path(cfg, api_state.BASE_DIR)
        dates = ["2026-10-20", "2026-10-21", "2026-10-22", "2026-10-23", "2026-10-26"]
        cn = [1.4900, 1.4950, 1.4880, 1.4980, 1.5120]
        us = [4.8200, 4.8700, 4.9100, 4.8400, 5.0200]
        storage.upsert_trade_bond_yield(db, pd.DataFrame([
            {"trade_date": d, "cn_10y": c, "us_10y": u,
             "source": "webui_test", "collected_at": "2026-10-26 18:00:00"}
            for d, c, u in zip(dates, cn, us)
        ]), "webui_test")

        _switch(page, "ovCollect")
        page.evaluate("async () => { await loadOverviewMarketWatch(true); }")
        page.wait_for_selector('#v-ovCollect [data-ov-bond-kpi="spread"]', timeout=10000)
        page.wait_for_timeout(350)
        view = page.locator("#v-ovCollect")
        txt = view.inner_text()
        for label in ("近一周 · 10年期中美国债收益率",
                      "中国 10 年期国债收益率", "美国 10 年期国债收益率",
                      "最新中美利差（美 − 中）"):
            assert label in txt, label
        assert view.locator("[data-ov-bond-kpi]").count() == 3

        sub = view.locator("[data-ov-bond-sub]").inner_text()
        assert "2026-10-20 ~ 2026-10-26 · 5 个交易日" in sub
        assert "左轴=中债 / 右轴=美债" in sub
        cn_kpi = view.locator('[data-ov-bond-kpi="cn"]').inner_text()
        us_kpi = view.locator('[data-ov-bond-kpi="us"]').inner_text()
        spread_kpi = view.locator('[data-ov-bond-kpi="spread"]').inner_text()
        assert "1.51%" in cn_kpi and "+2.2bp" in cn_kpi and "1.49 → 1.512" in cn_kpi
        assert "5.02%" in us_kpi and "+20.0bp" in us_kpi and "4.82 → 5.02" in us_kpi
        # 最新利差 = 5.02 − 1.512 = 3.508 → 展示 3.51%；周变动 = (5.02−4.82) − (1.512−1.49) = +17.8bp
        assert "3.51%" in spread_kpi and "+17.8bp" in spread_kpi, spread_kpi
        assert "3.33 → 3.508" in spread_kpi, spread_kpi
        # 卡片数据居中
        align = page.evaluate("""() => {
          const el = document.querySelector('#v-ovCollect [data-ov-bond-kpi="cn"]');
          const cs = getComputedStyle(el);
          return [cs.textAlign, cs.alignItems, cs.display];
        }""")
        assert align == ["center", "center", "flex"], align

        info = page.evaluate("""() => {
          const node = document.querySelector('#v-ovCollect [data-ov-bond-chart]');
          const ins = echarts.getInstanceByDom(node);
          if(!ins) return null;
          const o = ins.getOption();
          return {
            legend: o.legend[0].data,
            series: o.series.map(s => ({
              name:s.name, type:s.type, y:s.yAxisIndex,
              dashed: !!(s.lineStyle && s.lineStyle.type === 'dashed'),
            })),
            axes: o.yAxis.map(a => ({name:a.name, pos:a.position})),
            hasSpread: o.series.some(s => String(s.name).includes('利差'))
              || o.yAxis.some(a => String(a.name).includes('利差')),
          };
        }""")
        assert info, "国债收益率图未初始化"
        assert info["legend"] == [
            "中国 10 年期国债收益率（左轴）", "美国 10 年期国债收益率（右轴）"]
        assert [x["type"] for x in info["series"]] == ["line", "line"]
        assert [x["y"] for x in info["series"]] == [0, 1]
        assert not any(x["dashed"] for x in info["series"])
        assert info["axes"] == [
            {"name": "中债（%）", "pos": "left"}, {"name": "美债（%）", "pos": "right"}]
        assert info["hasSpread"] is False
        assert page._js_errors == []


class TestScheduledTasksPage:
    """任务调度页的定时任务清单：查询、创建、编辑、启停、删除都能在浏览器完成。"""

    def test_seed_task_visible_with_management_controls(self, page, live_server):
        import market_data.storage as _storage
        import json as _json
        cfg = _json.loads(api_state.CONFIG_PATH.read_text(encoding="utf-8"))
        db = _storage.db_path(cfg, api_state.BASE_DIR)
        _storage.seed_scheduled_tasks(db)

        _switch(page, "tasksched")
        page.wait_for_function(
            "() => typeof State.SCHED_TASKS !== 'undefined' && State.SCHED_TASKS.tasks",
            timeout=10000)
        # 之前的用例可能已经加载过清单，切换视图不会重新拉取；直接读 State 会拿到
        # seed 之前的旧数据（tasks 非空 ⇒ 下面的 wait 立刻通过，但行里没有种子任务）。
        # 所以先强制刷新一次，再等目标行真正渲染出来。
        page.evaluate("async () => { await loadScheduledTasks(); rerenderView('tasksched'); }")
        page.wait_for_function(
            """() => [...document.querySelectorAll('#v-tasksched tbody tr')]
                     .some(r => r.innerText.includes('两融账户采集'))""",
            timeout=10000)
        cards = page.eval_on_selector_all(
            "#v-tasksched .card-header h3", "els => els.map(e => e.innerText.trim())")
        assert any("定时任务清单" in h for h in cards)

        row = page.evaluate("""() => {
            const tr = [...document.querySelectorAll('#v-tasksched tbody tr')]
              .find(r => r.innerText.includes('两融账户采集'));
            return tr ? tr.innerText : null;
        }""")
        assert row and "交易数据采集" in row and "12:00" in row, row
        assert '"sources":["margin"]' in row, row
        assert "T-2 交易日" in row, row
        assert page.locator('[data-act="schedtask-add"]').count() == 1
        assert page.locator('[data-act="schedtask-del"]').count() >= 1
        # 新建弹窗提供采集窗口选择（默认 / T-1 / T-2 / T-3 / 自定义）
        page.click('[data-act="schedtask-add"]')
        assert page.locator('#stWindow').count() == 1
        assert any("T-2" in o for o in page.locator('#stWindow option').all_text_contents())
        assert page._js_errors == []

    def test_create_and_delete_task_via_api_state(self, page):
        """通过页面接口创建→编辑→启停→删除，清单即时刷新。"""
        _switch(page, "tasksched")
        page.wait_for_function("() => typeof State.SCHED_TASKS !== 'undefined'", timeout=10000)
        created = page.evaluate("""async () => {
            const r = await fetch('/api/scheduled-tasks', {
                method:'POST', headers:{'Content-Type':'application/json'},
                body: JSON.stringify({name:'UT 数仓重建', kind:'dw_rebuild', time:'15:30', enabled:false})
            });
            return (await r.json()).task.id;
        }""")
        assert created
        page.evaluate("async () => { await loadScheduledTasks(); rerenderView('tasksched'); }")
        assert "UT 数仓重建" in page.locator("#v-tasksched").inner_text()

        # 编辑：改时刻并启用
        page.evaluate("""async id => {
            await fetch('/api/scheduled-tasks/'+id, {method:'PUT',
                headers:{'Content-Type':'application/json'},
                body:JSON.stringify({time:'16:45', enabled:true})});
            await loadScheduledTasks(); rerenderView('tasksched');
        }""", created)
        assert "16:45" in page.locator("#v-tasksched").inner_text()

        # 删除
        page.evaluate("""async id => {
            await fetch('/api/scheduled-tasks/'+id, {method:'DELETE'});
            await loadScheduledTasks(); rerenderView('tasksched');
        }""", created)
        assert "UT 数仓重建" not in page.locator("#v-tasksched").inner_text()
        assert page._js_errors == []


class TestAuthWebUI:
    """权限角色在真实浏览器中的导航与登录行为（鉴权逐例打开）。"""

    @pytest.fixture
    def auth_page(self, browser, live_server, monkeypatch):
        # conftest 默认关闭鉴权以兼容历史用例；本类重新打开并重载页面
        monkeypatch.setattr(api_security, "_auth_enabled", lambda: True)
        tab = browser.new_page(viewport={"width": 1440, "height": 1000})
        errors: list[str] = []
        tab.on("pageerror", lambda err: errors.append(str(err)))
        tab.goto(live_server, wait_until="domcontentloaded", timeout=30000)
        tab.wait_for_function("() => window.__AUTH_ENABLED__ === true", timeout=10000)
        tab.wait_for_selector("#views .view.active", timeout=15000)
        tab._js_errors = errors
        try:
            yield tab
        finally:
            tab.close()

    @staticmethod
    def _visible_mods(page):
        return page.evaluate(
            "() => [...document.querySelectorAll('#topMods .mod')]"
            ".filter(x => x.style.display !== 'none').map(x => x.dataset.mod)")

    def _login(self, page, username, password, expect_role=None):
        """登录并等到「整页 reload 完成 + 新 role 生效」再返回。

        登录成功后 submitLogin 会 setTimeout 300ms 整页 reload 切换登录态；
        不等 reload 就继续操作，会落在即将被销毁的旧文档上，表现为
        「#v-users 不存在」或「curView 被重置回 ovCollect」，且随机器负载随机出现。
        """
        origin = page.evaluate("() => performance.timeOrigin")
        page.click('[data-act="auth-login"]')
        page.wait_for_selector("#authPass", timeout=5000)
        page.fill("#authUser", username)
        page.fill("#authPass", password)
        page.click('[data-act="auth-login-submit"]')
        # 等「文档换了」或「role 已更新」任一发生即可（重新加载慢时也能继续）
        try:
            page.wait_for_function(
                "([t, r]) => { try { return performance.timeOrigin !== t"
                " || (State.AUTH && (!r || State.AUTH.role === r)); } catch (e) { return false; } }",
                arg=[origin, expect_role], timeout=25000)
        except Exception:  # noqa: BLE001 - 未 reload 也不算失败，交给下面的断言
            pass
        if expect_role:
            page.wait_for_function(
                "r => { try { return State.AUTH && State.AUTH.role === r; } catch (e) { return false; } }",
                arg=expect_role, timeout=25000)
        page.wait_for_selector("#views .view.active", timeout=20000)

    def test_preview_only_dashboard(self, auth_page):
        page = auth_page
        assert page.evaluate("() => State.AUTH.role") == "preview"
        assert self._visible_mods(page) == ["dashboard"]
        assert page.evaluate("() => State.curMod") == "dashboard"
        assert "预览模式" in page.locator("#hdAuth").inner_text()
        page.evaluate("() => switchMod('collect')")
        assert page.evaluate("() => State.curMod") == "dashboard"
        assert page._js_errors == []

    def test_header_status_single_line_and_no_change_pwd_button(self, auth_page):
        """顶栏状态必须单行，且不再有「改密」按钮（改由用户胶囊触发）。

        回归背景：`.status` 是 Tabler 的 inline-flex 胶囊，没有 nowrap/flex-shrink 约束，
        顶栏变窄时会被挤成「系统正 / 常」两行并撑出胶囊（线上截图复现）；
        同时顶栏按钮过多，「改密」从顶栏移除、能力保留在用户名胶囊上。
        """
        page = auth_page
        self._login(page, "admin", "admin123", "admin")

        # 1) 单行：文本高度应等于一行行高（两行会翻倍）
        box = page.evaluate("""() => {
          const pill = document.querySelector('.status');
          const span = document.getElementById('hdStatus');
          const lh = parseFloat(getComputedStyle(pill).lineHeight) || 12;
          return {text: span.textContent.trim(), pillH: pill.getBoundingClientRect().height,
                  ratio: span.getBoundingClientRect().height / lh};
        }""")
        assert box["text"] in ("系统正常", "任务正在运行")
        assert box["ratio"] <= 1.2, f"状态标签折行了：{box}"
        assert box["pillH"] <= 28, f"胶囊被两行文字撑高：{box}"

        # 2) 顶栏不再有「改密」按钮，但改密能力仍在（用户胶囊）
        assert page.locator('#hdAuth button:has-text("改密")').count() == 0
        chip = page.locator('#hdAuth .hd-chip[data-act="auth-change-password"]')
        assert chip.count() == 1 and chip.get_attribute("title") == "修改密码"
        chip.click()
        page.wait_for_selector("#modalRoot .modal-box", timeout=5000)
        assert "修改密码" in page.locator("#modalRoot .modal-head").inner_text()

    def test_admin_sees_user_management(self, auth_page):
        page = auth_page
        self._login(page, "admin", "admin123", "admin")
        page.wait_for_function("() => State.AUTH.role === 'admin'", timeout=15000)
        assert set(self._visible_mods(page)) == {
            "overview", "collect", "derived", "dashboard", "assets", "ops",
        }
        page.evaluate("() => switchMod('ops')")
        nav = page.locator('.fn[data-view="users"]')
        assert nav.count() == 1
        nav.click()
        page.wait_for_selector("#v-users.active", timeout=10000)
        page.wait_for_function("() => State.AUTH_USERS.length > 0", timeout=10000)
        assert "管理员" in page.locator("#v-users.active [data-users-body]").inner_text()
        assert page._js_errors == []

    def test_auth_bar_is_single_row(self, auth_page):
        """顶部身份区改为横向排布，身份 chip 与退出按钮不再上下堆叠。"""
        page = auth_page
        self._login(page, "admin", "admin123", "admin")
        page.wait_for_function("() => State.AUTH.role === 'admin'", timeout=15000)
        assert page.locator("#hdAuth .hd-auth").count() == 1
        chip = page.locator("#hdAuth .hd-chip").bounding_box()
        button = page.locator('#hdAuth [data-act="auth-logout"]').bounding_box()
        assert chip and button
        assert abs(chip["y"] - button["y"]) < 6
        assert button["x"] >= chip["x"] + chip["width"] - 2
        assert page.evaluate("() => getComputedStyle(document.querySelector('#hdAuth .hd-auth')).display") == "flex"
        assert page._js_errors == []

    def test_normal_and_ops_navigation(self, auth_page):
        page = auth_page
        self._login(page, "admin", "admin123", "admin")
        page.wait_for_function("() => State.AUTH.role === 'admin'", timeout=15000)
        for username, role in (("webnormal", "normal"), ("webops", "ops")):
            resp = page.request.post(
                page.url.rstrip("/") + "/api/users",
                data={"username": username, "password": "pass123",
                      "role": role, "display_name": username},
            )
            assert resp.ok, resp.text
        page.click('[data-act="auth-logout"]')
        page.wait_for_function("() => State.AUTH.role === 'preview'", timeout=15000)

        self._login(page, "webnormal", "pass123", "normal")
        page.wait_for_function("() => State.AUTH.role === 'normal'", timeout=15000)
        assert set(self._visible_mods(page)) == {
            "overview", "collect", "derived", "dashboard", "assets",
        }
        assert page.evaluate("() => canMod('ops')") is False
        assert page.evaluate("() => State.AUTH.modules.includes('users')") is False

        page.click('[data-act="auth-logout"]')
        page.wait_for_function("() => State.AUTH.role === 'preview'", timeout=15000)
        self._login(page, "webops", "pass123", "ops")
        page.wait_for_function("() => State.AUTH.role === 'ops'", timeout=15000)
        assert set(self._visible_mods(page)) == {
            "overview", "dashboard", "assets", "ops"}
        assert page.evaluate("() => canMod('collect')") is False
        assert page._js_errors == []




class TestDerivedMonthAndUsCards:
    """数据处理·宏观指标：默认上一个月，美国宏观观测同卡片展示。"""

    def test_default_prev_month_and_us_macro_cards(self, page):
        prev = page.evaluate("() => PREV_MONTH")
        now = page.evaluate("() => CURRENT_MONTH")
        assert prev != now
        api = page.evaluate("async () => (await fetch('/api/derived')).json()")
        months = [str(m) for m in api["months"]]
        older = [m for m in months if m <= prev]
        expect = prev if prev in months else (max(older) if older else (months[0] if months else prev))
        assert api["month"] == expect
        assert api["month"] <= prev
        # 美国宏观观测随当月派生指标一并返回，含新增失业率、核心 PPI 同比，不含旧 US_PPI
        us_codes = {r["code"] for r in api["us_rows"]}
        assert "US_UNEMPLOYMENT_RATE" in us_codes
        assert "US_CORE_PPI_YOY" in us_codes
        assert "US_PPI" not in us_codes
        assert all(r["grp"] == "美国宏观观测" for r in api["us_rows"])
        assert any("东方财富" in str(r["source"]) for r in api["us_rows"])

        _switch(page, "macrocalc")
        page.wait_for_function(
            "() => document.querySelector('#v-macrocalc [data-derived-body]')?.dataset.filled === '1'",
            timeout=20000)
        view = page.locator("#v-macrocalc")
        assert view.locator("[data-derived-view-month]").input_value() == expect
        assert view.locator("[data-derived-recalc-month]").input_value() == expect
        body = view.locator("[data-derived-body]")
        assert "美国宏观观测" in body.inner_text()
        assert "US_UNEMPLOYMENT_RATE" in body.inner_text()
        assert "美国失业率" in body.inner_text()
        # 「本月」快捷按钮保留，可随时切回当前月
        assert view.locator('[data-act="derived-month-now"]').inner_text() == "本月"
        view.locator('[data-act="derived-month-now"]').click()
        page.wait_for_function(
            "m => document.querySelector('#v-macrocalc [data-derived-view-month]')?.value === m",
            arg=now, timeout=20000)
        assert page.evaluate("() => State.DERIVED_MONTH") == now
        assert page._js_errors == []


class TestDashboardGroupSplit:
    """看板按展示内容拆接口后，前端默认走分组接口，不再拉聚合大响应。"""

    @staticmethod
    def _dash_requests(reqs: list[str]) -> tuple[list[str], list[str]]:
        aggregate = [u for u in reqs if "/api/dashboard?" in u
                     or u.rstrip("/").endswith("/api/dashboard")]
        group = [u for u in reqs if "/api/dashboard/" in u]
        return aggregate, group

    def test_switch_views_uses_group_endpoints(self, page):
        """切各看板视图只发分组接口，不发聚合接口，且图表数量正确。"""
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url) if "/api/dashboard" in r.url else None)

        expected = {
            "dashmacro": 17, "dashmacro_us": 4, "dashfund": 2,
            "dashtrade": 6, "dashfutures": 4, "dashbond": 4,
            "dashfinancing": 5,
        }
        for view, count in expected.items():
            _switch(page, view)
            # 看板数据异步返回后才渲染卡片：等目标视图卡片数到位再断言，避免固定等待时长导致偶发为 0
            try:
                page.wait_for_function(
                    "n => document.querySelectorAll('.view.active [data-chart-card]').length === n",
                    arg=count, timeout=15000)
            except Exception:
                pass
            got = page.evaluate(
                "() => document.querySelectorAll('.view.active [data-chart-card]').length")
            assert got == count, f"{view}: {got} != {count}"

        # 估值默认进入「估值总览」表格（非图表卡片）；切万得全A 仍返回 4 张图
        _switch(page, "dashval")
        page.wait_for_selector(".view.active [data-val-overview] .vo-table", timeout=15000)
        assert page.evaluate(
            "() => document.querySelectorAll('.view.active [data-chart-card]').length") == 0
        page.click(".view.active .val-dim-tab[data-val-dim='wind_a']")
        page.wait_for_function(
            "() => document.querySelectorAll('.view.active [data-chart-card]').length === 4",
            timeout=15000)
        aggregate, group = self._dash_requests(reqs)
        assert aggregate == [], f"不应再请求聚合接口：{aggregate}"
        assert any("/api/dashboard/macro?" in u for u in group)
        assert any("/api/dashboard/macro-us?" in u for u in group)
        assert any("/api/dashboard/fund?" in u for u in group)
        assert any("/api/dashboard/futures?" in u for u in group)
        assert any("/api/dashboard/bond?" in u for u in group)
        assert any("/api/dashboard/valuation?" in u for u in group)
        assert any("/api/dashboard/financing" in u for u in group)
        assert page._js_errors == []

    def test_etf_dim_switch_requests_dim_scoped_group(self, page):
        """ETF 维度切换带 dim 参数请求分组接口，各维度图表数正确。"""
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url) if "/api/dashboard" in r.url else None)

        _switch(page, "dashetf")
        assert page.evaluate(
            "() => document.querySelectorAll('.view.active [data-chart-card]').length") == 2
        for dim, count in (("gold", 2), ("broad", 14)):
            page.click(f".view.active .etf-dim-tab[data-etf-dim='{dim}']")
            page.wait_for_function(
                "n => document.querySelectorAll('.view.active [data-chart-card]').length === n",
                arg=count, timeout=15000,
            )

        aggregate, group = self._dash_requests(reqs)
        assert aggregate == []
        assert any("/api/dashboard/etf?" in u and "dim=gold" in u for u in group)
        assert any("/api/dashboard/etf?" in u and "dim=broad" in u for u in group)
        assert page._js_errors == []

    def test_trade_six_charts_share_date_range_filter(self, page):
        """日交易 6 图共享标准日期区间筛选（开始/结束 + 近半年/近1年/近3年/近5年/近10年），
        跟随所选区间日期请求，不再用 60/90/120 交易日按钮。"""
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url) if "/api/dashboard/trade" in r.url else None)

        _switch(page, "dashtrade")
        view = page.locator("#v-dashtrade")
        assert view.locator("[data-range-start]").count() == 1
        assert view.locator("[data-range-end]").count() == 1
        assert view.locator(".seg-btn[data-months]").count() == 5
        assert view.locator("[data-trade-days]").count() == 0
        assert page.evaluate("() => State.tradeDays === undefined")

        # 快捷区间：点「近半年」应回显 start/end 并按所选区间重新请求（不带 days）
        reqs.clear()
        view.locator('.seg-btn[data-months="6"]').click()
        page.wait_for_function(
            "() => window.__APP_DATA_READY === true", timeout=15000)
        page.wait_for_timeout(350)
        assert view.locator('.seg-btn[data-months="6"]').evaluate(
            "b => b.classList.contains('active')")
        s = view.locator("[data-range-start]").input_value()
        e = view.locator("[data-range-end]").input_value()
        assert s and e and s <= e
        trade_reqs = [u for u in reqs if "/api/dashboard/trade?" in u]
        assert trade_reqs, "切换快捷区间应重新请求日交易分组"
        assert all(("start=" in u and "end=" in u and "days=" not in u) for u in trade_reqs)

        # 手动改结束日期：6 图共用同一 start/end 请求，日期区间跟随变化
        reqs.clear()
        view.locator("[data-range-end]").fill("2026-10-24")
        view.locator("[data-range-end]").dispatch_event("change")
        page.wait_for_timeout(350)
        trade_reqs = [u for u in reqs if "/api/dashboard/trade?" in u]
        assert trade_reqs and all("end=2026-10-24" in u for u in trade_reqs)
        assert page._js_errors == []


    def test_gold_overlay_renders_two_lines(self, page):
        """黄金主图同时叠 COMEX 黄金 + 美元指数：同一上格两条线、两条纵轴各自量纲，
        下格份额/净流入整体下移到第 2、3 号纵轴，网格左右两侧一致留白。"""
        _switch(page, "dashetf")
        out = page.evaluate("""() => {
          const chart = {
            layout:'etf_overlay',
            overlays:[
              {code:'990001', name:'COMEX黄金 (美元/盎司)', unit:'美元/盎司', data:[['2026-11-19',3800.0],['2026-11-20',3820.0]]},
              {code:'990002', name:'美元指数 (点)', unit:'点', data:[['2026-11-19',106.2],['2026-11-20',106.5]]},
            ],
            series:[
              {name:'黄金·流通份额变化', type:'bar', data:[['2026-11-19',-0.5],['2026-11-20',2.0]]},
              {name:'黄金·申赎净流入', type:'bar', data:[['2026-11-19',-1.5],['2026-11-20',14.0]], y_axis_index:1},
            ],
            y_axes:[{name:'份额变化 (亿份)', position:'left'},{name:'申赎净流入 (亿元)', position:'right'}],
          };
          const node = document.createElement('div');
          node.style.cssText = 'width:760px;height:420px;position:fixed;left:-9999px;top:0';
          document.body.appendChild(node);
          const ins = renderEtfChartNode(node, chart, null);
          const o = ins.getOption();
          const res = {
            series: o.series.map(s => [s.name, s.yAxisIndex ?? 0]),
            yAxes: o.yAxis.map(a => [a.name, a.position]),
          };
          ins.dispose(); node.remove();
          return res;
        }""")
        assert out["series"] == [
            ["COMEX黄金 (美元/盎司)", 0],
            ["美元指数 (点)", 1],
            ["黄金·流通份额变化", 2],
            ["黄金·申赎净流入", 3],
        ]
        assert out["yAxes"] == [
            ["COMEX黄金 (美元/盎司)", "left"],
            ["美元指数 (点)", "right"],
            ["份额变化 (亿份)", "left"],
            ["申赎净流入 (亿元)", "right"],
        ]
        # 旧的单叠加数据结构（无 overlays，只有 index_data）仍按一条线渲染
        legacy = page.evaluate("""() => {
          const chart = {
            layout:'etf_overlay', index_name:'上证指数 (点)',
            index_data:[['2026-11-19',3400.0],['2026-11-20',3420.0]],
            series:[{name:'汇金·流通份额变化', type:'bar', data:[['2026-11-19',1.0],['2026-11-20',2.0]]}],
            y_axes:[{name:'份额变化 (亿份)', position:'left'}],
          };
          const node = document.createElement('div');
          node.style.cssText = 'width:760px;height:420px;position:fixed;left:-9999px;top:0';
          document.body.appendChild(node);
          const ins = renderEtfChartNode(node, chart, null);
          const o = ins.getOption();
          const res = {series: o.series.map(s => [s.name, s.yAxisIndex ?? 0]),
                       yAxes: o.yAxis.map(a => [a.name, a.position])};
          ins.dispose(); node.remove();
          return res;
        }""")
        assert legacy["series"] == [
            ["上证指数 (点)", 0], ["汇金·流通份额变化", 1],
        ]
        assert legacy["yAxes"] == [["上证指数 (点)", "left"], ["份额变化 (亿份)", "left"]]
        assert page._js_errors == []

    def test_trade_pct_card_shows_current_value_badge_and_range_quantile_lines(self, page):
        """图5/图6：标题仅指标名，当前值与百分位放标题栏徽标；
        10/50/90 分位水平线与 10~90 色带同轴（%）渲染，不再有右轴 0–100 分位序列。"""
        _switch(page, "dashtrade")
        out = page.evaluate("""() => {
          const chart = {
            id:'trade_turnover', title:'图5：自由流通换手率',
            y_axes:[{name:'自由流通换手率 (%)', position:'left'}],
            adaptive_axis:[0], wide:true, tall:true, zoom:true,
            series:[{name:'自由流通换手率', type:'line', y_axis_index:0, color:'#2563eb',
              data:[['2026-11-02',0.95],['2026-11-03',1.02],['2026-11-04',1.18]]}],
            mark_lines:[
              {y:1.15,label:'90 分位 1.15%',color:'#e0484b',text_color:'#c5282d',axis:0},
              {y:1.02,label:'50 分位 1.02%',color:'#8056d8',text_color:'#6d43c4',axis:0},
              {y:0.96,label:'10 分位 0.96%',color:'#16a36a',text_color:'#0e7d4f',axis:0},
            ],
            mark_areas:[{axis:0,y0:0.96,y1:1.15,color:'rgba(128,86,216,0.08)'}],
            stats:{value:1.18,cur_pct:100.0,p10:0.96,p50:1.02,p90:1.15,n:3},
          };
          const cardHtml = dashCardHtml(chart);
          const node = document.createElement('div');
          node.style.cssText = 'width:760px;height:420px;position:fixed;left:-9999px;top:0';
          document.body.appendChild(node);
          const ins = renderChartNode(node, chart, null);
          const o = ins.getOption();
          const res = {
            cardHtml,
            series: o.series.map(s => s.name),
            yAxes: o.yAxis.map(a => a.name),
            markLineYs: (o.series[0]?.markLine?.data||[]).map(d => d.yAxis),
            markAreaYs: (o.series[0]?.markArea?.data||[]).flat().map(d => d.yAxis),
          };
          ins.dispose(); node.remove();
          return res;
        }""")
        assert "图5：自由流通换手率" in out["cardHtml"]
        assert "10 / 50 / 90 分位" not in out["cardHtml"]
        assert 'class="trade-pct-kpi"' in out["cardHtml"]
        assert "当前 <b>1.18%</b> · 百分位 <b>100.0%</b>" in out["cardHtml"]
        assert out["series"] == ["自由流通换手率"]
        assert out["yAxes"] == ["自由流通换手率 (%)"]
        assert out["markLineYs"] == [1.15, 1.02, 0.96]
        assert sorted(out["markAreaYs"]) == [0.96, 1.15]
        assert page._js_errors == []

    def test_huijin_detail_cards_render_rows(self, page):
        """汇金主图下的两块明细必须真正落数据。

        回归：renderDash 曾在 ETF 分支里 `return`，导致 scheduleEtfDetailLoad 永不执行，
        两张卡片一直停在「加载中…」且请求根本不发出；另外「每日总份额」表格曾把渲染
        目标写成数据处理页的 [data-etfcalc-shares-body]，看板上找不到容器便静默不画。
        """
        daily_reqs: list[str] = []
        page.on("request", lambda r: daily_reqs.append(r.url) if "/api/dashboard/etf-daily" in r.url else None)

        _switch(page, "dashetf")
        page.wait_for_selector("#etfDailyTable .etf-day-row", timeout=25000)
        page.wait_for_selector("#etfSharesTable .etf-shares-row", timeout=25000)

        assert len(daily_reqs) >= 2, f"应同时拉取明细与总份额两个口径，实际 {daily_reqs}"
        assert any("view=total" in u for u in daily_reqs), daily_reqs

        daily_text = page.inner_text("#etfDailyTable")
        shares_text = page.inner_text("#etfSharesTable")
        assert "加载中" not in daily_text and "按天明细加载失败" not in daily_text
        assert "加载中" not in shares_text and "总份额明细加载失败" not in shares_text
        assert page.locator("#etfDailyTable .etf-day-row").count() > 0
        assert page.locator("#etfSharesTable .etf-shares-row").count() > 0
        # 累计变化图也要画出来（柱子+折线）
        assert page.evaluate("() => !!document.querySelector('#etfSharesCumChart canvas')")
        assert page._js_errors == []


    def test_etf_broad_sub_dims_refetch_on_date_change(self, page):
        """日期框改动必须同时刷新六大宽基子图，不能只换主图。

        旧实现把子图按 dim 缓存，主图按日期重新取，子图却把上一次区间的
        6 张图贴回来，看起来「日期框没联动」。
        """
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url) if "/api/dashboard" in r.url else None)

        _switch(page, "dashetf")
        page.wait_for_function(
            "() => document.querySelectorAll('.view.active [data-chart-card]').length === 2",
            timeout=15000)
        page.click(".view.active .etf-dim-tab[data-etf-dim='broad']")
        page.wait_for_function(
            "() => document.querySelectorAll('.view.active [data-chart-card]').length === 14",
            timeout=30000)

        reqs.clear()
        page.locator(".view.active [data-range-start]").fill("2026-09-01")
        page.wait_for_function(
            "() => document.querySelector('.view.active [data-range-start]')?.value === '2026-09-01'",
            timeout=10000)
        # bundle 必须带上新日期重新取；只发主图请求、子图沿用旧缓存就是回归。
        page.wait_for_function(
            "() => State.ETF_SUB_CACHE.size === 6 && State.ETF_SUB_SIG.includes('2026-09-01')",
            timeout=30000)
        bundles = [u for u in reqs if "/api/dashboard/bundle" in u]
        assert bundles and "start=2026-09-01" in bundles[0], bundles
        assert any("/api/dashboard/etf?" in u and "start=2026-09-01" in u for u in reqs)
        assert page.evaluate(
            "() => document.querySelectorAll('.view.active [data-chart-card]').length") == 14
        assert page._js_errors == []

    def test_etf_broad_sub_dims_load_progressively(self, page):
        """宽基维度先出 2 张主图，六大子维度由一次 bundle 取回后补齐到 14 图。

        改造前是 6 个独立请求串行（实测 8849→10033ms，1.18s 全耗在往返排队）；
        现在合并为 `/api/dashboard/bundle?parts=etf:broad-hs300:...,etf:broad-kc50:...`，
        但仍要求「主图先出、子图后补」，不能把 14 图一次性画完卡住首屏。
        """
        reqs: list[str] = []
        page.on("request", lambda r: reqs.append(r.url) if "/api/dashboard" in r.url else None)

        _switch(page, "dashetf")
        # 默认维度（汇金）先出 2 张主图。这里必须轮询而不是立即断言：
        # _switch 只保证基础数据就绪，图表 DOM 是随后几个微任务才挂上的，
        # 高负载下 350ms 固定等待不够，立即断言会读到 0 或 2 之间的中间态。
        page.wait_for_function(
            "() => document.querySelectorAll('.view.active [data-chart-card]').length === 2",
            timeout=15000)
        page.click(".view.active .etf-dim-tab[data-etf-dim='broad']")
        # 主图先到：dim=broad 只回 2 图
        page.wait_for_function(
            "() => document.querySelectorAll('.view.active [data-chart-card]').length === 2",
            timeout=15000)
        # 子维度串行补齐后达到 14 图
        page.wait_for_function(
            "() => document.querySelectorAll('.view.active [data-chart-card]').length === 14",
            timeout=30000)

        aggregate, group = self._dash_requests(reqs)
        assert aggregate == []
        assert any("/api/dashboard/etf?" in u and "dim=broad" in u and "broad-" not in u
                   for u in group)
        bundle = [u for u in group if "/api/dashboard/bundle" in u]
        assert bundle, f"未走 bundle 合并请求：{group}"
        assert "broad-hs300" in bundle[0] and "broad-a1000" in bundle[0]
        assert page._js_errors == []


class TestAssetsQualityIssues:
    """数据质量「待处理问题」：整行可点，明细弹窗给出具体日期/任务名/接口名与错误。"""

    def test_issue_rows_open_detail_modal(self, page, live_server):
        _switch(page, "assets-quality")
        page.wait_for_selector("#v-assets-quality .asset-issue-row", timeout=15000)
        rows = page.locator("#v-assets-quality .asset-issue-row")
        assert rows.count() > 0
        rows.first.click()
        page.wait_for_selector("#modalRoot .modal-box", timeout=5000)
        body = page.locator("#modalRoot .modal-body").inner_text()
        assert "待处理问题明细" in page.locator("#modalRoot .modal-head").inner_text()
        assert "问题类型" in body
        page.keyboard.press("Escape")
        page.wait_for_selector("#modalRoot .modal-box", state="detached", timeout=5000)

        # 30 天窗口覆盖种子里的失败接口，问题行应带具体接口名，弹窗中可见错误明细
        page.select_option("[data-asset-qdays]", "30")
        # 等待 30 天窗口重新加载并重渲染完成（行文本带「近 30 天」），再点击问题行
        page.wait_for_function(
            """() => [...document.querySelectorAll('#v-assets-quality .asset-issue-row')]
              .some(r => r.innerText.includes('近 30 天接口成功率'))""",
            timeout=15000)
        row = page.locator("#v-assets-quality .asset-issue-row", has_text="近 30 天接口成功率")
        row.click()
        page.wait_for_selector("#modalRoot .modal-box", timeout=5000)
        modal = page.locator("#modalRoot .modal-body").inner_text()
        assert "失败接口汇总" in modal or "失败调用明细" in modal
        assert "CPI" in modal and "TimeoutError" in modal
        assert page._js_errors == []


class TestTradeMarketCapWebUI:
    """数据采集-日交易去掉 A股总市值 Tab；沪深市值/A股总市值改在数据处理-交易计算按日期明细展示。"""

    def test_preview_trade_hides_a_share_mc_tab(self, page):
        cfg = json.loads(Path(api_state.CONFIG_PATH).read_text(encoding="utf-8"))
        db = cfg["storage"]["db_path"]
        storage.upsert_trade_exchange(db, pd.DataFrame([
            {"trade_date": "2026-10-26", "sse_amount": 5000.0, "sse_volume": 300.0,
             "sse_float_mv": 500000.0, "sse_total_mv": 623373.42,
             "szse_amount": 6.5e11, "szse_float_mv": 3.0e13, "szse_total_mv": 3.47e13,
             "source": "exchange", "collected_at": "2026-10-26 18:00:00"},
        ]), "webui_test")
        try:
            _switch(page, "prev-trade")
            tabs = page.locator('#v-prev-trade .em-tab').all_inner_texts()
            assert "交易所概况" in tabs
            assert "A股总市值" not in tabs
            assert page.locator('#v-prev-trade .em-tab[data-table="a_share_mc"]').count() == 0
            ids = page.evaluate("previewCodeOptions('trade').map(o=>o.v)")
            assert "a_share_mc" not in ids and "exchange" in ids
            prec = page.evaluate("precCodeOptions('trade').map(o=>o.v)")
            assert "a_share_mc" not in prec and "exchange" in prec
            # 交易所概况表头不加 A股总市值 列
            page.wait_for_selector('#v-prev-trade [data-preview-table="trade"] thead th', timeout=10000)
            head = page.locator('#v-prev-trade [data-preview-table="trade"] thead').inner_text()
            assert "沪市总市值(万亿)" in head and "深市总市值(万亿)" in head
            assert "A股总市值" not in head
            assert page._js_errors == []
        finally:
            with storage.connect(db) as conn:
                conn.execute("DELETE FROM trade_exchange_raw WHERE trade_date='2026-10-26'")

    def test_preview_trade_fear_greed_tab(self, page):
        """数据预览-日交易新增「恐贪指数」页签：数值 + 情绪档位派生列（不采上证指数收盘字段）。"""
        _switch(page, "prev-trade")
        tab = page.locator('#v-prev-trade .em-tab[data-table="fear_greed"]')
        assert tab.count() == 1
        assert tab.inner_text().strip() == "恐贪指数"
        tab.click()
        page.wait_for_function(
            """() => {
              const t = document.querySelector('#v-prev-trade [data-preview-table="trade"]');
              return t && t.innerText.includes('情绪档位') && t.innerText.includes('2026-10-26');
            }""", timeout=15000)
        head = page.locator('#v-prev-trade [data-preview-table="trade"] thead').inner_text()
        for label in ("交易日期", "恐贪指数", "情绪档位", "数据来源", "采集时间"):
            assert label in head, label
        assert "上证指数" not in head
        cells = [x.strip() for x in page.locator(
            '#v-prev-trade [data-preview-table="trade"] tbody tr').first.locator("td").all_inner_texts()]
        assert cells[0] == "2026-10-26"
        assert cells[1] == "60.00" and cells[2] == "中立"
        # 情绪档位按五档配色区分：徽标 + 数值同色（60 中立 #f4c430；28/20 恐惧 #5fb87a）
        pills = page.locator(
            '#v-prev-trade [data-preview-table="trade"] tbody .mood-pill')
        assert pills.count() == 6
        styles = [pills.nth(i).get_attribute("style") or "" for i in range(6)]
        assert styles[0].count("#f4c430") >= 1
        assert sum("#5fb87a" in s for s in styles) == 2
        num_style = page.locator(
            '#v-prev-trade [data-preview-table="trade"] tbody .fg-num').first.get_attribute("style") or ""
        assert "#f4c430" in num_style
        # 恐贪指数页签注释 0–100 范围含义与五档（含配色图例）
        note = page.locator('#v-prev-trade [data-preview-note]')
        note_txt = note.inner_text()
        assert "0–100" in note_txt and "50" in note_txt and "极度恐惧" in note_txt
        assert "极度贪婪" in note_txt
        assert note.locator(".mood-pill").count() == 5
        # 精确采集与预览下拉都新增恐贪指数
        assert "fear_greed" in page.evaluate("previewCodeOptions('trade').map(o=>o.v)")
        assert "fear_greed" in page.evaluate("precCodeOptions('trade').map(o=>o.v)")
        assert page._js_errors == []

    def test_tradecalc_market_cap_date_list(self, page):
        cfg = json.loads(Path(api_state.CONFIG_PATH).read_text(encoding="utf-8"))
        db = cfg["storage"]["db_path"]
        storage.upsert_trade_a_share_mc(db, pd.DataFrame([
            {"trade_date": "2026-10-23", "sse_total_mv": 623373.42,
             "szse_total_mv": 34707885752963.27, "a_share_mc": 970452.2775,
             "source": "exchange", "collected_at": "2026-10-23 18:00:00"},
            {"trade_date": "2026-10-26", "sse_total_mv": 631535.17,
             "szse_total_mv": 35918072752474.43, "a_share_mc": 990715.8975,
             "source": "exchange", "collected_at": "2026-10-26 18:00:00"},
        ]), "webui_test")
        try:
            _switch(page, "tradecalc")
            page.wait_for_function(
                """() => document.querySelectorAll('#v-tradecalc [data-preview-table="mktcap"] tbody tr').length === 2""",
                timeout=15000)
            card = page.locator("#v-tradecalc [data-trade-mktcap-card]")
            text = card.inner_text()
            assert "A股总市值（沪深）" in text
            head = card.locator("thead").inner_text()
            for label in ("交易日期", "沪市总市值(万亿)", "深市总市值(万亿)", "A股总市值(万亿)"):
                assert label in head, label
            rows = card.locator('[data-preview-table="mktcap"] tbody tr')
            first = [x.strip() for x in rows.first.locator("td").all_inner_texts()]
            assert first[:4] == ["2026-10-26", "63.15", "35.92", "99.07"], first
            assert card.locator("[data-mktcap-count]").inner_text().strip() == "共 2 条"

            # 按日期区间筛选
            card.locator("[data-mktcap-start]").fill("2026-10-26")
            card.locator("[data-mktcap-end]").fill("2026-10-26")
            card.locator('[data-act="mktcap-filter"]').click()
            page.wait_for_function(
                """() => document.querySelectorAll('#v-tradecalc [data-preview-table="mktcap"] tbody tr').length === 1""",
                timeout=15000)
            assert page.evaluate("State.PREVIEW_STATE.mktcap.total") == 1
            assert card.locator("[data-mktcap-count]").inner_text().strip() == "共 1 条"

            # 重置回全部历史
            card.locator('[data-act="mktcap-reset"]').click()
            page.wait_for_function(
                """() => document.querySelectorAll('#v-tradecalc [data-preview-table="mktcap"] tbody tr').length === 2""",
                timeout=15000)
            assert page.evaluate("State.PREVIEW_STATE.mktcap.total") == 2
            assert card.locator("[data-mktcap-start]").input_value() == ""
            assert page._js_errors == []
        finally:
            with storage.connect(db) as conn:
                conn.execute("DELETE FROM trade_a_share_mc_raw WHERE trade_date IN ('2026-10-23','2026-10-26')")


class TestPremiumPercentileWebUI:
    """权益溢价与指数 PE/PB 35 指标：完整百分位表只在交易计算页，数据预览另设「估值」宽表。"""

    def test_tradecalc_percentile_table(self, page):
        _switch(page, "tradecalc")
        page.wait_for_function(
            """() => {
              const t = document.querySelector('#v-tradecalc [data-preview-table="tradepct"]');
              return t && t.querySelectorAll('tbody tr').length === 25 && State.PREVIEW_STATE.tradepct.total === 186;
            }""", timeout=15000)
        card = page.locator("#v-tradecalc [data-trade-pct-card]")
        text = card.inner_text()
        assert "权益溢价百分位" in text
        assert "最新交易日" not in text
        assert "2026-10-26" in text
        head = card.locator("thead").inner_text()
        for label in ("交易日期", "指标", "当日值", "近半年", "近1年",
                      "近3年", "近5年", "近10年", "全部"):
            assert label in head, label
        rows = card.locator("tbody tr")
        assert rows.count() == 25  # 第一页 25 行（共 31 指标 × 6 交易日 = 186 行，逐日历史）
        texts = rows.all_inner_texts()
        assert any("沪深300风险溢价" in x for x in texts)
        assert any("万得全A股息溢价" in x for x in texts)
        assert any("中证红利风险溢价" in x for x in texts)
        assert any("中证红利股息率" in x for x in texts)
        assert any("中证红利股息溢价" in x for x in texts)
        tip = card.locator("tbody .pct-val").first.get_attribute("title") or ""
        assert "样本数" in tip and "天" in tip
        assert page.evaluate("State.PREVIEW_STATE.tradepct.total") == 186

        # 最新值卡片改名「交易指标最新值」并排在权益溢价百分位前；公式说明在页面底部
        html = page.locator("#v-tradecalc").inner_html()
        assert "交易指标最新值" in html and "11 项指标最新值" not in html
        assert html.index("交易指标最新值") < html.index("data-trade-pct-card")
        assert html.rindex("formula-note") > html.index("data-trade-pct-card")

        # 指标筛选：仅显示万得全A风险溢价
        page.select_option("#v-tradecalc [data-filter-variety]", "wind_a_fed")
        page.wait_for_function(
            """() => {
              const rows = [...document.querySelectorAll('#v-tradecalc [data-preview-table="tradepct"] tbody tr')];
              return rows.length === 6 && rows.every(r => r.innerText.includes('万得全A风险溢价'));
            }""", timeout=15000)
        assert page.evaluate("State.PREVIEW_STATE.tradepct.total") == 6
        assert page._js_errors == []

    def test_tradecalc_percentile_reset(self, page):
        _switch(page, "tradecalc")
        page.wait_for_function(
            "() => document.querySelectorAll('#v-tradecalc [data-preview-table=\"tradepct\"] tbody tr').length === 25",
            timeout=15000)
        # 日期筛选：只看最新交易日 31 指标
        page.fill("#v-tradecalc [data-filter-start]", "2026-10-26")
        page.fill("#v-tradecalc [data-filter-end]", "2026-10-26")
        page.click("#v-tradecalc [data-act='filter']")
        page.wait_for_function(
            "() => State.PREVIEW_STATE.tradepct.total === 31",
            timeout=15000)
        assert page.evaluate("State.PREVIEW_STATE.tradepct.total") == 31
        # 默认区间：交易计算页恢复全历史
        page.click("#v-tradecalc [data-act='filter-reset']")
        page.wait_for_function(
            "() => State.PREVIEW_STATE.tradepct.total === 186",
            timeout=15000)
        assert page.evaluate("State.PREVIEW_STATE.tradepct.total") == 186
        assert page._js_errors == []

    def test_preview_trade_no_percentile_tab(self, page):
        _switch(page, "prev-trade")
        tabs = page.locator('#v-prev-trade .em-tab').all_inner_texts()
        assert "权益溢价（7 指标）" in tabs
        assert "估值（指数PE）" in tabs
        assert "估值（指数PB）" in tabs
        assert "估值（指数ROE）" in tabs
        assert "指数ROE_TTM" not in tabs
        assert "权益溢价百分位" not in tabs
        assert page.locator('#v-prev-trade .em-tab[data-table="premium_percentile"]').count() == 0
        assert page.locator('#v-prev-trade [data-filter-variety]').count() == 0

        # 宽表仍在：7 指标 + 3 指数收盘，按交易日一行
        page.locator('#v-prev-trade .em-tab[data-table="risk_premium"]').click()
        page.wait_for_function(
            """() => {
              const t = document.querySelector('#v-prev-trade [data-preview-table="trade"]');
              return t && t.innerText.includes('万得全A风险溢价(%)') && t.innerText.includes('2026-10-26');
            }""", timeout=15000)
        head = page.locator('#v-prev-trade [data-preview-table="trade"] thead').inner_text()
        for label in ("交易日期", "万得全A风险溢价(%)", "万得全A股息溢价(%)",
                      "沪深300风险溢价(%)", "沪深300股息溢价(%)",
                      "中证红利风险溢价(%)", "中证红利股息率(%)", "中证红利股息溢价(%)",
                      "万得全A收盘", "沪深300收盘", "中证红利收盘",
                      "数据来源", "采集时间"):
            assert label in head, label
        first_row = page.locator('#v-prev-trade [data-preview-table="trade"] tbody tr').first
        cells = [x.strip() for x in first_row.locator("td").all_inner_texts()]
        assert cells[0] == "2026-10-26"
        assert cells[1] == "5" and cells[2] == "2.5"      # 万得全A风险溢价 / 股息溢价
        assert cells[3] == "7" and cells[4] == "3"        # 沪深300风险溢价 / 股息溢价
        assert cells[5] == "6" and cells[6] == "4" and cells[7] == "3"  # 中证红利 风险溢价/股息率/股息溢价
        assert cells[8] == "5,000" and cells[9] == "3,900" and cells[10] == "5,500"  # 收盘
        assert "韭圈儿" in cells[11]
        # 新增「估值（指数PE）」页签：12 列 PE 宽表（单位倍，含上证指数 / 沪深300 / 中证红利 / 万得全A）
        page.locator('#v-prev-trade .em-tab[data-table="index_pe"]').click()
        page.wait_for_function(
            """() => {
              const t = document.querySelector('#v-prev-trade [data-preview-table="trade"]');
              return t && t.innerText.includes('科创50PE(倍)') && t.innerText.includes('2026-10-26');
            }""", timeout=15000)
        pe_head = page.locator('#v-prev-trade [data-preview-table="trade"] thead').inner_text()
        for label in ("交易日期", "科创50PE(倍)", "创业板指PE(倍)", "上证指数PE(倍)",
                      "科创综指PE(倍)", "中证500PE(倍)", "中证1000PE(倍)",
                      "中证2000PE(倍)", "纳斯达克100PE(倍)", "标普500PE(倍)",
                      "沪深300PE(倍)", "中证红利PE(倍)", "万得全APE(倍)",
                      "数据来源", "采集时间"):
            assert label in pe_head, label
        pe_cells = [x.strip() for x in page.locator(
            '#v-prev-trade [data-preview-table="trade"] tbody tr').first.locator("td").all_inner_texts()]
        assert pe_cells[0] == "2026-10-26"
        assert pe_cells[1] == "45" and pe_cells[2] == "35"
        assert pe_cells[3] == "14.5"  # 上证指数PE
        assert pe_cells[9] == "27"
        assert pe_cells[12] == "18.5"  # 万得全APE
        # 「估值（指数ROE）」页签：11 列 ROE_TTM(%) 宽表，按交易日一行
        page.locator('#v-prev-trade .em-tab[data-table="index_roe"]').click()
        page.wait_for_function(
            """() => {
              const t = document.querySelector('#v-prev-trade [data-preview-table="trade"]');
              return t && t.innerText.includes('科创50ROE(%)') && t.innerText.includes('2026-10-26');
            }""", timeout=15000)
        roe_head = page.locator('#v-prev-trade [data-preview-table="trade"] thead').inner_text()
        for label in ("交易日期", "上证指数ROE(%)", "沪深300ROE(%)", "科创50ROE(%)",
                      "创业板指ROE(%)", "中证红利ROE(%)", "中证500ROE(%)", "科创综指ROE(%)",
                      "中证1000ROE(%)", "中证2000ROE(%)", "纳斯达克100ROE(%)", "标普500ROE(%)",
                      "数据来源", "采集时间"):
            assert label in roe_head, label
        roe_cells = [x.strip() for x in page.locator(
            '#v-prev-trade [data-preview-table="trade"] tbody tr').first.locator("td").all_inner_texts()]
        assert roe_cells[0] == "2026-10-26"
        assert roe_cells[1] == "8.5" and roe_cells[3] == "12.5"
        assert roe_cells[11] == "18.5"
        assert "指数估值" in roe_cells[12]
        # 权益溢价页签不含 PE 列
        assert "PE(倍)" not in head
        assert page._js_errors == []


class TestPremiumSeriesPreciseCollectWebUI:
    """采集控制台：权益溢价与指数估值下 35 项可任意勾选/单项采集。"""

    def test_console_precise_series_picker_and_payload(self, page):
        _switch(page, "console")
        row = page.locator('#v-console [data-prec-row]')
        panel = page.locator('#v-console [data-prec-series-panel]')
        assert panel.is_hidden()
        row.locator('[data-act="prec-cat"]').select_option("trade")
        row.locator('[data-prec-code]').select_option("risk_premium")
        page.wait_for_timeout(100)
        assert panel.is_visible()
        boxes = panel.locator('input[data-prec-series]')
        assert boxes.count() == 35
        assert all(boxes.nth(i).is_checked() for i in range(35))
        assert row.locator('[data-act="collect-prec"]').inner_text() == "采集所选（35 项）"
        assert panel.locator('[data-act="prec-one"]').count() == 35
        # 采集项说明：两类指标的定义、来源、单位与单项采集操作
        note = panel.locator('.prec-series-note')
        assert note.count() == 1
        note.locator('summary').click()
        text = note.inner_text()
        for token in ('采集项说明', '权益溢价（11 项，单位 %）', '指数估值 · PE（12 项，单位 倍）',
                      '指数估值 · PB（12 项，单位 倍）',
                      'metric=premium_diff', 'metric=pe', 'metric=pb', '不请求外部接口', 'years2=10',
                      '科创综指', '标普500', '上证'):
            assert token in text, token
        assert '韭圈儿·股债性价比(equity-bond)' in panel.locator(
            'input[data-prec-series][value="hs300_fed"]').locator('xpath=..').get_attribute('title')
        # 取消全选 → 按钮禁用/计数 0；只勾选派生项 → 计数 1
        panel.locator('[data-prec-series-all]').uncheck()
        assert row.locator('[data-act="collect-prec"]').inner_text() == "采集所选（0 项）"
        panel.locator('input[data-prec-series][value="csi_dividend"]').check()
        assert row.locator('[data-act="collect-prec"]').inner_text() == "采集所选（1 项）"

        # 拦截 submitJob，校验所选 payload 与单项采集 payload
        page.evaluate("""() => { window.__precCalls = [];
          window.submitJob = (url, payload, label) => { window.__precCalls.push({url, payload, label}); return Promise.resolve(); }; }""")
        page.evaluate("""() => {
          const boxes = [...document.querySelectorAll('#v-console [data-prec-series-panel] input[data-prec-series]')];
          boxes.forEach(b => { b.checked = ['pe_kc50','csi_dividend'].includes(b.value); });
          const row = document.querySelector('#v-console [data-prec-row]');
          syncPrecSeriesPanel(row);
        }""")
        row.locator('[data-act="collect-prec"]').click()
        calls = page.evaluate("window.__precCalls")
        assert len(calls) == 1
        assert calls[0]["url"] == "/api/collect/interface"
        p = calls[0]["payload"]
        assert p["category"] == "trade" and p["codes"] == ["risk_premium"]
        assert set(p["series_codes"]) == {"pe_kc50", "csi_dividend"}
        assert "2项" in calls[0]["label"]
        assert page._js_errors == []

        # 单项采集按钮：只提交该 1 项
        panel.locator('[data-act="prec-one"][data-code="pe_spx"]').click()
        calls = page.evaluate("window.__precCalls")
        assert len(calls) == 2
        assert calls[1]["payload"]["series_codes"] == ["pe_spx"]
        assert row.locator('[data-act="collect-prec"]').inner_text() == "采集所选（1 项）"
        assert panel.locator('input[data-prec-series][value="pe_spx"]').is_checked()
        assert page._js_errors == []

        # 精确采集下拉不再提供「估值指数PE」，权益溢价来源改名为「权益溢价与指数估值」
        options = row.locator('[data-prec-code] option').evaluate_all(
            "els => els.map(e => ({value: e.value, text: e.textContent}))")
        assert not any(o["value"] == "index_pe" for o in options)
        assert not any("估值指数PE" in o["text"] for o in options)
        rp = next(o for o in options if o["value"] == "risk_premium")
        assert rp["text"] == "权益溢价与指数估值（35 项可选）"
        assert panel.locator('.prec-series-head b').inner_text() == "权益溢价与指数估值（35 项）"
        assert "指数估值 · PE（12 项：科技 / 上证 / 中小盘 / 海外 / 沪深300 / 中证红利 / 万得全A）" in panel.inner_text()
        assert "指数估值 · PB（12 项：与 PE 同一指数清单）" in panel.inner_text()

        # 只勾选 11 个指数 PE：提交 risk_premium + 11 个 pe_*，不触发其他交易指标
        page.evaluate("""() => {
          const boxes = [...document.querySelectorAll('#v-console [data-prec-series-panel] input[data-prec-series]')];
          boxes.forEach(b => { b.checked = b.value.startsWith('pe_'); });
          const row = document.querySelector('#v-console [data-prec-row]');
          syncPrecSeriesPanel(row);
        }""")
        page.evaluate("window.__precCalls = []")
        row.locator('[data-act="collect-prec"]').click()
        calls = page.evaluate("window.__precCalls")
        assert len(calls) == 1
        pe_payload = calls[0]["payload"]
        assert pe_payload["category"] == "trade"
        assert pe_payload["codes"] == ["risk_premium"]
        assert set(pe_payload["series_codes"]) == {
            "pe_kc50", "pe_cyb", "pe_sh", "pe_kczz", "pe_csi500",
            "pe_csi1000", "pe_csi2000", "pe_ndx", "pe_spx", "pe_hs300", "pe_zzhl",
            "pe_wind_a"}
        assert not any(c in pe_payload["series_codes"] for c in
                       ("hs300_fed", "wind_a_fed", "csi_dividend"))
        assert "权益溢价与指数估值" in calls[0]["label"] and "12项" in calls[0]["label"]
        assert page._js_errors == []



class TestPreciseMacroAmacGroupWebUI:
    """精确采集·宏观·公募基金行业：聚合项展开为真实 AMAC 代码，不再把占位符发给后端。"""

    def test_amac_group_expands_to_real_codes(self, page):
        _switch(page, "console")
        row = page.locator('#v-console [data-prec-row]')
        row.locator('[data-act="prec-cat"]').select_option("macro")
        page.wait_for_timeout(100)
        opt = row.locator('[data-prec-code] option[value="AMAC_FUND_GROUP"]')
        assert opt.count() == 1
        assert "采集全部" in opt.inner_text()
        row.locator('[data-prec-code]').select_option("AMAC_FUND_GROUP")
        page.evaluate("""() => { window.__precCalls = [];
          window.submitJob = (url, payload, label) => { window.__precCalls.push({url, payload, label}); return Promise.resolve(); }; }""")
        row.locator('[data-act="collect-prec"]').click()
        calls = page.evaluate("window.__precCalls")
        assert len(calls) == 1
        payload = calls[0]["payload"]
        assert payload["category"] == "macro"
        assert "AMAC_FUND_GROUP" not in payload["codes"]
        assert len(payload["codes"]) == 27
        assert "AMAC_FUND_NUM" in payload["codes"] and "AMAC_NAV_TOTAL" in payload["codes"]
        assert all(c.startswith("AMAC_") for c in payload["codes"])
        assert "公募基金行业" in calls[0]["label"] and "27项" in calls[0]["label"]
        assert page._js_errors == []


class TestMacroTwoPeriodSnapCard:
    """宏观顶部「最近两期速览」卡片：三 Tab 各自指标组、随所选区间动态生成、点击联动高亮。"""

    def test_cn_snap_values_and_click_linkage(self, page):
        _switch(page, "dashmacro")
        view = page.locator("#v-dashmacro")
        head = view.locator("[data-macro-snap] .card-header").inner_text()
        assert "宏观全景速览" in head and "新" in head
        assert "8 大类" in head and "38 项指标" in head
        cats = view.locator("[data-macro-snap] .macro-snap-cat")
        assert cats.count() == 8
        assert [c.get_attribute("data-snap-cat") for c in cats.all()] == [
            "经济增长", "消费与物价", "景气与库存", "外贸与外需",
            "货币与信用", "存款与居民", "资产与估值", "利率与储备"]
        # 8 大类卡片按行网格等高对齐
        equal_h = page.evaluate("""() => {
          const els = [...document.querySelectorAll('#v-dashmacro [data-macro-snap] .macro-snap-cat')];
          const hs = els.map(e => e.getBoundingClientRect().height);
          return {display: getComputedStyle(els[0].parentElement).display,
                  maxDiff: Math.max(...hs) - Math.min(...hs)};
        }""")
        assert equal_h["display"] == "grid" and equal_h["maxDiff"] <= 1.5
        rows = view.locator("[data-macro-snap] .macro-snap-row")
        assert rows.count() == 38
        # 6 项关键观察指标高亮
        keys = view.locator("[data-macro-snap] .macro-snap-row.key .snap-row-label")
        assert [k.inner_text() for k in keys.all()] == [
            "社零同比", "CPI-PPI剪刀差", "PMI剪刀差",
            "M1-M2剪刀差", "社融存量同比", "居民存款同比多增"]
        # 制造业PMI 种子最后两期：2026-09 49.85 → 2026-10 49.90，+0.05 点
        pmi = view.locator('[data-macro-snap] .macro-snap-row', has_text="制造业PMI").first
        assert "49.85" in pmi.inner_text() and "49.90" in pmi.inner_text()
        assert "+0.05 点" in pmi.inner_text()
        assert "2026-09 → 2026-10" in (pmi.get_attribute("title") or "")
        assert "pill up" in (pmi.locator(".pill").get_attribute("class") or "")
        # 金额类按相对变化率：出口额 3,900.00 → 4,000.00（+2.56%）
        exp = view.locator('[data-macro-snap] .macro-snap-row', has_text="出口额").first
        assert "3,900.00" in exp.inner_text() and "4,000.00" in exp.inner_text()
        assert "+2.56%" in exp.inner_text()
        # 负变化显示绿色（样本：社融 -0.20 pp / 居民存款同比多增 -100.00 亿元）
        # 点击行 → 定位并高亮制造业 PMI 图
        pmi.click()
        page.wait_for_function(
            """() => document.querySelector('#v-dashmacro [data-chart-card="pmi"]')
                    ?.classList.contains('macro-snap-flash')""", timeout=10000)
        assert page._js_errors == []

    def test_us_and_fund_groups_and_range_dynamic(self, page):
        _switch(page, "dashmacro")
        # 改区间为 2026-01 ~ 2026-06 → 卡片两期随区间变化为 2026-05 → 2026-06
        page.locator('#v-dashmacro [data-range-start]').fill('2026-01-01')
        page.locator('#v-dashmacro [data-range-end]').fill('2026-06-30')
        page.locator('#v-dashmacro [data-range-end]').dispatch_event('change')
        page.wait_for_function(
            """() => [...document.querySelectorAll('#v-dashmacro [data-macro-snap] .macro-snap-row')]
                    .some(r => r.textContent.includes('制造业PMI') && r.title.includes('2026-05 → 2026-06'))""",
            timeout=15000)
        pmi = page.locator('#v-dashmacro [data-macro-snap] .macro-snap-row',
                           has_text="制造业PMI").first
        assert "2026-05 → 2026-06" in (pmi.get_attribute("title") or "")
        assert "49.65" in pmi.inner_text() and "49.70" in pmi.inner_text()  # i=5/6

        # 美国 Tab：8 张卡，美国 CPI 同比恒 3.7 → 0.00 pp
        _click_tab_and_wait(page, '#v-dashmacro .macro-dim-tab[data-macro-dim="macro_us"]',
                            "dashmacro_us")
        us = page.locator('#v-dashmacro_us [data-macro-snap] .macro-snap-tile')
        assert us.count() == 8
        assert [t.get_attribute("data-snap-chart") for t in us.all()] == [
            "us_gdp", "us_prices", "us_prices", "us_prices",
            "us_employment", "us_employment", "us_rates", "us_rates"]
        cpi = us.nth(1)
        assert "美国CPI同比" in cpi.inner_text() and "0.00 pp" in cpi.inner_text()
        cpi.click()
        page.wait_for_function(
            """() => document.querySelector('#v-dashmacro_us [data-chart-card="us_prices"]')
                    ?.classList.contains('macro-snap-flash')""", timeout=10000)

        # 基金行业 Tab：8 张卡，含规模总量与分类净值
        _click_tab_and_wait(page, '#v-dashmacro_us .macro-dim-tab[data-macro-dim="fund"]', "dashfund")
        fund = page.locator('#v-dashfund [data-macro-snap] .macro-snap-tile')
        assert fund.count() == 8
        assert "公募基金净值" in fund.first.inner_text()
        assert "股票基金净值" in fund.nth(3).inner_text()
        fund.first.click()
        page.wait_for_function(
            """() => document.querySelector('#v-dashfund [data-chart-card="amac_fund_scale"]')
                    ?.classList.contains('macro-snap-flash')""", timeout=10000)
        assert page._js_errors == []
