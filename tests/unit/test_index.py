"""指数采集扩展单元测试：采集器、存储、导出与 API。"""
from __future__ import annotations

import zipfile
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

import market_data.transfer.exporter as exporter
import market_data.storage as storage
from market_data.collectors import index as idx_mod


# ---------------- 采集器 ----------------
class TestIndexCollector:
    def test_catalog_has_six_broad_indices_plus_benchmark(self):
        cat = idx_mod.catalog()
        codes = {it["code"] for it in cat}
        # 000905 中证500 为 Web 新增指数预设项，必须在目录内才能保存配置并采集。
        assert codes == {"000001", "000016", "000300", "000510", "000905", "000852", "000688",
                         "399006", "990001", "990002"}
        names = {it["code"]: it["name"] for it in cat}
        assert names["000852"] == "中证1000"  # 与看板 ETF 标签「中证1000」一致
        assert names["000905"] == "中证500"
        assert all(it["granularity"] == "交易日" for it in cat)
        # COMEX 黄金归入指数目录，但接口/单位与 A 股指数不同
        comex = next(it for it in cat if it["code"] == "990001")
        assert names["990001"] == "COMEX黄金"
        assert comex["iface"] == "futures.GC"
        assert comex["unit"] == "美元/盎司"
        assert "外盘期货" in comex["source"]
        # 美元指数：东财全球指数，单位是点，供黄金维度与 COMEX 黄金同图叠加
        usdx = next(it for it in cat if it["code"] == "990002")
        assert names["990002"] == "美元指数"
        assert usdx["iface"] == "index.UDI"
        assert usdx["unit"] == "点"
        assert "东方财富" in usdx["source"]

    def test_broad_index_codes_are_cataloged(self):
        """宽基看板使用的六个指数必须全部可采集，避免合计图退化为无指数叠加。"""
        from market_data.processors.dashboard import BROAD_INDEX_SPECS
        catalog_codes = {it["code"] for it in idx_mod.catalog()}
        spec_codes = {code for _, _, code in BROAD_INDEX_SPECS}
        assert spec_codes == {"000016", "000300", "000905", "000852", "000688", "399006"}
        assert spec_codes <= catalog_codes

    def test_output_columns_include_pct_change(self):
        assert "涨跌幅(%)" in idx_mod.OUTPUT_COLUMNS
        assert "成交量" in idx_mod.OUTPUT_COLUMNS
        assert idx_mod.OUTPUT_COLUMNS[-2:] == ["数据源", "采集时间"]

    def test_default_range_is_one_year(self):
        start, end = idx_mod._default_range(365)
        from datetime import date
        assert (date.fromisoformat(end) - date.fromisoformat(start)).days == 365

    def test_collect_with_mocked_akshare(self, monkeypatch):
        """Mock 底层接口，验证范围过滤、字段与涨跌幅计算。"""
        dates = ["2026-11-18", "2026-11-19", "2026-11-20", "2026-11-21"]
        raw = pd.DataFrame({
            "date": dates,
            "open": [10.0, 11.0, 12.0, 13.0],
            "high": [10.5, 11.5, 12.5, 13.5],
            "low": [9.5, 10.5, 11.5, 12.5],
            "close": [10.0, 11.0, 12.0, 12.0],
            "volume": [100, 110, 120, 130],
        })
        monkeypatch.setattr(idx_mod, "_fetch_index", lambda symbol, **kw: raw.copy())

        df = idx_mod.collect_index(
            codes=["000001"], start_date="2026-11-19", end_date="2026-11-20", retries=1
        )
        assert list(df.columns) == idx_mod.OUTPUT_COLUMNS
        assert len(df) == 2
        assert df["指数代码"].tolist() == ["000001", "000001"]
        # 涨跌幅基于完整历史：11-19 基于 11-18(10) -> 10%；11-20 基于 11-19(11) -> 9.09%
        assert round(df.iloc[0]["涨跌幅(%)"], 2) == 10.0
        assert round(df.iloc[1]["涨跌幅(%)"], 2) == 9.09

    def test_comex_gold_uses_futures_interface(self, monkeypatch):
        """COMEX 黄金必须走外盘期货接口（symbol=GC），输出仍是指数表 schema。"""
        raw = pd.DataFrame({
            "date": ["2026-11-18", "2026-11-19", "2026-11-20"],
            "open": [3800.0, 3810.0, 3820.0], "high": [3810.0, 3820.0, 3830.0],
            "low": [3790.0, 3800.0, 3810.0], "close": [3800.0, 3810.0, 3815.0],
            "volume": [0, 0, 0],
        })
        seen = {}

        def fake(symbol, **kw):
            seen.update(symbol=symbol, iface=kw.get("iface"))
            return raw.copy()

        monkeypatch.setattr(idx_mod, "_fetch_index", fake)
        df = idx_mod.collect_index(codes=["990001"], start_date="2026-11-19",
                                   end_date="2026-11-20")
        assert seen == {"symbol": "GC", "iface": "futures_foreign_hist_sina"}
        assert list(df.columns) == idx_mod.OUTPUT_COLUMNS
        assert df["指数代码"].tolist() == ["990001", "990001"]
        assert df["指数名称"].tolist() == ["COMEX黄金", "COMEX黄金"]
        assert "外盘期货" in df["数据源"].iloc[0]
        assert round(df.iloc[0]["涨跌幅(%)"], 2) == 0.26

    def test_usd_index_uses_eastmoney_global_interface(self, monkeypatch):
        """美元指数（990002）走东财全球指数接口：中文列归一、无成交量补 0、涨跌幅照算。"""
        raw = pd.DataFrame({
            "日期": ["2026-11-18", "2026-11-19", "2026-11-20"],
            "代码": ["UDI", "UDI", "UDI"], "名称": ["美元指数"] * 3,
            "今开": [106.0, 106.2, 106.5], "最新价": [106.1, 106.4, 106.3],
            "最高": [106.2, 106.5, 106.6], "最低": [105.9, 106.1, 106.2],
            "振幅": [0.1, 0.2, 0.3],
        })
        seen = {}

        def fake_global(symbol):
            seen["symbol"] = symbol
            return raw.copy()

        monkeypatch.setattr(idx_mod, "index_global_daily", fake_global)
        df = idx_mod.collect_index(codes=["990002"], start_date="2026-11-19",
                                   end_date="2026-11-20")
        assert seen["symbol"] == "美元指数"
        assert list(df.columns) == idx_mod.OUTPUT_COLUMNS
        assert df["指数代码"].tolist() == ["990002", "990002"]
        assert df["指数名称"].tolist() == ["美元指数", "美元指数"]
        assert df["收盘价"].tolist() == [106.4, 106.3]
        assert df["成交量"].tolist() == [0.0, 0.0]  # 接口无成交量列 → 补 0
        assert "东方财富" in df["数据源"].iloc[0]
        assert round(df.iloc[0]["涨跌幅(%)"], 2) == round((106.4 / 106.1 - 1) * 100, 2)

    def test_usd_index_meta_resolves_from_catalog(self):
        """配置接口用 resolve_meta 校验：990002 必须能解析出采集元数据，否则保存会被 400 拦。"""
        meta = idx_mod.resolve_meta("990002")
        assert meta["name"] == "美元指数"
        assert meta["iface"] == "index_global_hist_em"
        assert meta["symbol"] == "美元指数"

    def test_dxy_from_ecb_rates_matches_ice_formula(self):
        """ECB 参考汇率（1 USD = x 外币）按 ICE 公式能算出 DXY 同量纲数值。"""
        rates = {"EUR": 0.93423, "GBP": 0.78368, "JPY": 162.01,
                 "CAD": 1.4444, "SEK": 10.6208, "CHF": 0.87126}
        assert round(idx_mod._dxy_from_ecb_rates(rates), 2) == 106.31
        assert idx_mod._dxy_from_ecb_rates({"EUR": 0.93}) is None
        assert idx_mod._dxy_from_ecb_rates({"EUR": 0, "GBP": 0.78, "JPY": 162,
                                            "CAD": 1.44, "SEK": 10.6, "CHF": 0.87}) is None

    def test_fetch_dxy_ecb_parses_rates_and_fills_ohlc(self, monkeypatch):
        """Frankfurter 按日汇率：逐日合成、开高低收同值、量 0、缺币种的日期跳过。"""
        class FakeResp:
            def raise_for_status(self):
                return None

            def json(self):
                return {"base": "USD", "rates": {
                    "2026-12-15": {"EUR": 0.93171, "GBP": 0.7797, "JPY": 162.04,
                                   "CAD": 1.4432, "SEK": 10.5716, "CHF": 0.86844},
                    "2026-12-16": {"EUR": 0.93423, "GBP": 0.78368, "JPY": 162.01,
                                   "CAD": 1.4444, "SEK": 10.6208, "CHF": 0.87126},
                    "2026-12-17": {"EUR": 0.934},
                }}

        seen = {}

        def fake_get(url, params=None, timeout=None):
            seen.update(url=url, params=params, timeout=timeout)
            return FakeResp()

        monkeypatch.setattr(idx_mod.requests, "get", fake_get)
        df = idx_mod._fetch_dxy_ecb("2026-12-15", "2026-12-17")
        assert list(df.columns) == ["date", "open", "high", "low", "close", "volume"]
        assert df["date"].tolist() == ["2026-12-15", "2026-12-16"]
        assert round(df.iloc[0]["close"], 2) == 106.04
        assert round(df.iloc[1]["close"], 2) == 106.31
        assert df["open"].tolist() == df["close"].tolist()
        assert df["volume"].tolist() == [0.0, 0.0]
        assert seen["params"]["base"] == "USD" and "SEK" in seen["params"]["symbols"]

    def test_usd_index_falls_back_to_ecb_when_eastmoney_rate_limited(self, monkeypatch):
        """东财限流时美元指数自动回退 ECB 合成，数据源标注备用来源。"""
        def boom(symbol):
            raise RuntimeError("Push2RateLimitError: 断开了连接")

        monkeypatch.setattr(idx_mod, "index_global_daily", boom)
        fb = pd.DataFrame({
            "date": ["2026-12-15", "2026-12-16"],
            "open": [106.04, 106.31], "high": [106.04, 106.31],
            "low": [106.04, 106.31], "close": [106.04, 106.31], "volume": [0.0, 0.0],
        })
        monkeypatch.setattr(idx_mod, "_fetch_dxy_ecb", lambda *a, **kw: fb.copy())
        raw = idx_mod._fetch_index("美元指数", iface="index_global_hist_em", retries=1)
        assert raw["close"].tolist() == [106.04, 106.31]
        assert raw.attrs["source"] == idx_mod.ECB_DXY_SOURCE

        df = idx_mod.collect_index(codes=["990002"], start_date="2026-12-15",
                                   end_date="2026-12-16")
        assert df["收盘价"].tolist() == [106.04, 106.31]
        assert df["数据源"].tolist() == [idx_mod.ECB_DXY_SOURCE] * 2
        assert df["指数名称"].tolist() == ["美元指数", "美元指数"]
        # 涨跌幅按相邻收盘算：106.31 / 106.04 - 1
        assert round(df.iloc[1]["涨跌幅(%)"], 2) == round((106.31 / 106.04 - 1) * 100, 2)

    def test_usd_rate_limit_does_not_retry_eastmoney(self, monkeypatch):
        """东财 push2 限流时只调用一次（重试会延长封禁），随后回退 ECB。"""
        calls = []

        def boom(symbol):
            calls.append(symbol)
            raise RuntimeError("Push2RateLimitError: 断开了连接")

        monkeypatch.setattr(idx_mod, "index_global_daily", boom)
        fb = pd.DataFrame({
            "date": ["2026-12-15", "2026-12-16"],
            "open": [106.04, 106.31], "high": [106.04, 106.31],
            "low": [106.04, 106.31], "close": [106.04, 106.31], "volume": [0.0, 0.0],
        })
        monkeypatch.setattr(idx_mod, "_fetch_dxy_ecb", lambda *a, **kw: fb.copy())
        raw = idx_mod._fetch_index("美元指数", iface="index_global_hist_em",
                                   retries=3, retry_interval=2.0)
        assert calls == ["美元指数"]
        assert raw.attrs["source"] == idx_mod.ECB_DXY_SOURCE

    def test_usd_fallback_monitor_params_match_original_failure(self, monkeypatch, tmp_path):
        """回退 ECB 成功时监控参数仍用标准目录来源，与失败记录参数一致可判定已重跑成功。"""
        import json

        from market_data.monitoring import Monitor, failure_task_id

        def boom(symbol):
            raise RuntimeError("Push2RateLimitError: 断开了连接")

        monkeypatch.setattr(idx_mod, "index_global_daily", boom)
        fb = pd.DataFrame({
            "date": ["2025-01-01", "2025-01-02", "2025-01-03"],
            "open": [106.0, 106.1, 106.2], "high": [106.0, 106.1, 106.2],
            "low": [106.0, 106.1, 106.2],
            "close": [106.0, 106.1, 106.2], "volume": [0.0, 0.0, 0.0],
        })
        monkeypatch.setattr(idx_mod, "_fetch_dxy_ecb", lambda *a, **kw: fb.copy())
        mon = Monitor(tmp_path)
        df = idx_mod.collect_index(codes=["990002"], start_date="2025-01-01",
                                   end_date="2025-01-03", lookback_days=1, monitor=mon)
        assert df["数据源"].tolist() == [idx_mod.ECB_DXY_SOURCE] * 3
        rec = mon.records[0]
        assert rec["status"] == "success"
        params = json.loads(rec["params"])
        original = {
            "code": "990002", "symbol": "美元指数", "start": "2025-01-01",
            "end": "2025-01-03", "interface": "index_global_hist_em",
            "source": "东方财富全球指数（akshare 封装）", "lookback_days": 1,
            "受影响标的": "美元指数(990002)",
        }
        assert params == original
        assert failure_task_id(rec["interface_key"], params) == failure_task_id(
            "index.UDI", original)

    def test_non_usd_index_does_not_fall_back(self, monkeypatch):
        def boom(symbol):
            raise RuntimeError("limit")

        monkeypatch.setattr(idx_mod, "index_global_daily", boom)
        called = []
        monkeypatch.setattr(idx_mod, "_fetch_dxy_ecb", lambda *a, **kw: called.append(1))
        with pytest.raises(RuntimeError):
            idx_mod._fetch_index("其他指数", iface="index_global_hist_em", retries=1)
        assert called == []

    def test_eastmoney_success_prefers_original_source(self, monkeypatch):
        raw = pd.DataFrame({"日期": ["2026-12-16"], "今开": [106.2], "最新价": [106.3],
                            "最高": [106.4], "最低": [106.1], "振幅": [0.1]})
        monkeypatch.setattr(idx_mod, "index_global_daily", lambda symbol: raw.copy())
        df = idx_mod.collect_index(codes=["990002"], start_date="2026-12-16",
                                   end_date="2026-12-16")
        assert df["数据源"].iloc[0] == "东方财富全球指数（akshare 封装）"
        assert df["收盘价"].iloc[0] == 106.3

    def test_collect_unknown_code_returns_empty(self):
        df = idx_mod.collect_index(codes=["999999"])
        assert df.empty and list(df.columns) == idx_mod.OUTPUT_COLUMNS

    def test_resolve_meta_infers_exchange_for_unknown_index(self):
        """目录外的 A 股指数按前缀推断交易所：399→sz、000→sh、其它不支持。"""
        meta = idx_mod.resolve_meta("399330", "深证100")
        assert meta["symbol"] == "sz399330"
        assert meta["name"] == "深证100"
        assert meta["iface"] == "index_zh_daily_sina"
        # 目录内标的仍以目录为准（名称不被覆盖）
        assert idx_mod.resolve_meta("000905")["symbol"] == "sh000905"
        assert idx_mod.resolve_meta("000905")["name"] == "中证500"
        # 北证 / 非法代码没有稳定的新浪指数 symbol
        assert idx_mod.resolve_meta("899050") is None
        assert idx_mod.resolve_meta("999999") is None

    def test_collect_unknown_ashare_index(self, monkeypatch):
        """新增的深证100（399330）能按 sz399330 取数并入库，不再被目录白名单拦掉。"""
        raw = pd.DataFrame({
            "date": ["2026-11-18", "2026-11-19", "2026-11-20"],
            "open": [10, 11, 12], "high": [11, 12, 13],
            "low": [9, 10, 11], "close": [10, 11, 12], "volume": [100, 110, 120],
        })
        seen = {}

        def fake(symbol, **kw):
            seen["symbol"] = symbol
            return raw.copy()

        monkeypatch.setattr(idx_mod, "_fetch_index", fake)
        df = idx_mod.collect_index(codes=["399330"], start_date="2026-11-19",
                                   end_date="2026-11-20", names={"399330": "深证100"})
        assert seen["symbol"] == "sz399330"
        assert df["指数代码"].tolist() == ["399330", "399330"]
        # 配置里的自定义名称随采集入库，看板叠加下拉才显示「深证100」而不是代码
        assert df["指数名称"].tolist() == ["深证100", "深证100"]
        assert round(df.iloc[0]["涨跌幅(%)"], 2) == 10.0

    def test_default_range_is_last_completed_trade_day(self, monkeypatch):
        """两端日期留空时，默认采集最近一个已结束交易日（单日）。"""
        raw = pd.DataFrame({
            "date": ["2026-11-18", "2026-11-19", "2026-11-20"],
            "open": [10, 11, 12], "high": [11, 12, 13],
            "low": [9, 10, 11], "close": [10, 11, 12], "volume": [100, 110, 120],
        })
        monkeypatch.setattr(idx_mod, "_fetch_index", lambda symbol, **kw: raw.copy())
        monkeypatch.setattr(idx_mod, "last_completed_trade_day", lambda: "2026-11-20")

        df = idx_mod.collect_index(codes=["000001"])
        assert df["交易日期"].tolist() == ["2026-11-20"]
        # 单日采集也必须带涨跌幅（基于前一日 11 -> 12 = 9.09%），不能因裁剪成 1 行而变 NaN
        assert not pd.isna(df.iloc[0]["涨跌幅(%)"])
        assert round(df.iloc[0]["涨跌幅(%)"], 2) == 9.09

    def test_single_day_collect_keeps_pct_change(self, monkeypatch):
        """显式单日采集（定时调度口径）涨跌幅非空——回归 11-20 缺失问题。"""
        raw = pd.DataFrame({
            "date": ["2026-11-18", "2026-11-19", "2026-11-20"],
            "open": [10, 11, 12], "high": [11, 12, 13],
            "low": [9, 10, 11], "close": [10, 11, 12], "volume": [100, 110, 120],
        })
        monkeypatch.setattr(idx_mod, "_fetch_index", lambda symbol, **kw: raw.copy())

        df = idx_mod.collect_index(
            codes=["000001"], start_date="2026-11-20", end_date="2026-11-20"
        )
        assert len(df) == 1
        assert round(df.iloc[0]["涨跌幅(%)"], 2) == 9.09

    def test_explicit_date_still_wins(self, monkeypatch):
        """显式 start/end 优先于默认锚点。"""
        raw = pd.DataFrame({
            "date": ["2026-11-18", "2026-11-19", "2026-11-20"],
            "open": [10, 11, 12], "high": [11, 12, 13],
            "low": [9, 10, 11], "close": [10, 11, 12], "volume": [100, 110, 120],
        })
        monkeypatch.setattr(idx_mod, "_fetch_index", lambda symbol, **kw: raw.copy())
        monkeypatch.setattr(idx_mod, "last_completed_trade_day", lambda: "2026-11-20")

        df = idx_mod.collect_index(codes=["000001"], start_date="2026-11-18", end_date="2026-11-19")
        assert set(df["交易日期"]) == {"2026-11-18", "2026-11-19"}


@pytest.fixture
def index_df() -> pd.DataFrame:
    return pd.DataFrame([
        {
            "指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-11-20",
            "开盘价": 3000.0, "最高价": 3050.0, "最低价": 2990.0, "收盘价": 3040.0,
            "成交量": 1.0e8, "涨跌幅(%)": 1.5, "数据源": "新浪财经",
            "采集时间": "2026-11-22 21:00:00",
        },
        {
            "指数代码": "000300", "指数名称": "沪深300", "交易日期": "2026-11-20",
            "开盘价": 4000.0, "最高价": 4050.0, "最低价": 3980.0, "收盘价": 4020.0,
            "成交量": 2.0e8, "涨跌幅(%)": 0.8, "数据源": "新浪财经",
            "采集时间": "2026-11-22 21:00:00",
        },
        {
            "指数代码": "000001", "指数名称": "上证指数", "交易日期": "2026-11-19",
            "开盘价": 2980.0, "最高价": 3010.0, "最低价": 2970.0, "收盘价": 2995.0,
            "成交量": 9.0e7, "涨跌幅(%)": np.nan, "数据源": "新浪财经",
            "采集时间": "2026-11-22 21:00:00",
        },
    ])


# ---------------- 存储 ----------------
class TestIndexStorage:
    def test_biz_key(self):
        assert storage.index_biz_key("1", "2026-11-20") == "000001_20261120"
        assert storage.index_biz_key("399006", "20261120") == "399006_20261120"

    def test_upsert_idempotent(self, db_path, index_df):
        assert storage.upsert_index(db_path, index_df, "run1") == 3
        assert storage.upsert_index(db_path, index_df, "run2") == 3
        total, _ = storage.read_index(db_path)
        assert total == 3

    def test_read_filter_and_pagination(self, db_path, index_df):
        storage.upsert_index(db_path, index_df, "run1")
        total, df = storage.read_index(db_path, code="000001")
        assert total == 2 and set(df["交易日期"]) == {"2026-11-19", "2026-11-20"}
        total2, df2 = storage.read_index(db_path, start="2026-11-20", limit=1, offset=0)
        assert total2 == 2 and len(df2) == 1
        _, all_df = storage.read_index(db_path)
        assert list(all_df.columns) == storage.INDEX_COLUMNS
        assert "涨跌幅(%)" in all_df.columns

    def test_read_index_window_months_rolls_from_latest_date(self, db_path, index_df):
        """window_months 以最新交易日滚动 N 个自然月（含端点），不是对齐月初。"""
        extra = index_df.iloc[[0, 0]].copy()
        extra["交易日期"] = ["2025-11-20", "2025-11-19"]
        storage.upsert_index(db_path, extra, "run1")
        storage.upsert_index(db_path, index_df, "run1")
        total, df = storage.read_index(db_path, code="000001", window_months=12)
        days = sorted(df["交易日期"].astype(str).tolist())
        # 2026-11-20 往前滚 12 个月 = 2025-11-20（含端点）：11-20 保留、11-19 排除
        assert days == ["2025-11-20", "2026-11-19", "2026-11-20"]
        assert total == 3

    def test_index_stats(self, db_path, index_df):
        storage.upsert_index(db_path, index_df, "run1")
        stats = storage.index_stats(db_path)
        assert stats["000001"]["rows"] == 2
        assert stats["000300"]["rows"] == 1
        assert stats["000001"]["last_date"] == "2026-11-20"

    def test_status_counts_include_index(self, db_path, index_df):
        storage.upsert_index(db_path, index_df, "run1")
        counts = storage.status_counts(db_path)
        assert counts["index_rows"] == 3
        assert counts["index_codes"] == 2

    def test_index_config_roundtrip(self, db_path):
        cfg = {"codes": ["000001", "399006"], "lookback_days": 180,
               "start_date": "", "end_date": ""}
        storage.save_index_config(db_path, cfg)
        got = storage.get_index_config(db_path)
        assert got["codes"] == ["000001", "399006"]
        assert got["lookback_days"] == 180

    def test_index_config_uses_default_when_missing(self, db_path):
        got = storage.get_index_config(db_path, {"codes": ["000001"], "lookback_days": 365})
        assert got["codes"] == ["000001"]
        assert got["lookback_days"] == 365


# ---------------- 导出 ----------------
class TestIndexExport:
    def test_export_index_files_and_zip(self, base, config, index_df):
        files = exporter.export_index(index_df, base, config, stamp="test")
        names = [Path(f).name for f in files]
        assert names == [
            "指数数据_test.csv", "指数数据口径说明_test.csv",
            "指数数据_test.xlsx", "指数数据_test.zip",
        ]
        with zipfile.ZipFile(files[-1]) as zf:
            assert len(zf.namelist()) == 3

    def test_notes_include_pct_change(self):
        notes = exporter._notes_for({"指数", "数据源", "注意"})
        assert list(notes.columns) == ["类别", "字段 / 指标", "口径说明"]
        assert any("涨跌幅" in str(v) for v in notes["字段 / 指标"])


# ---------------- API ----------------
@pytest.fixture
def index_client(base, config, config_file, db_path, index_df, monkeypatch):
    config["index"] = {"codes": ["000001", "000300"],
                       "lookback_days": 365, "start_date": "", "end_date": ""}
    config_file.write_text(__import__("json").dumps(config, ensure_ascii=False), encoding="utf-8")
    storage.init_schema(db_path)
    storage.upsert_index(db_path, index_df, "test_run")
    storage.save_index_config(db_path, config["index"])
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    with __import__("fastapi.testclient", fromlist=["TestClient"]).TestClient(
        asgi_app
    ) as c:
        yield c


import market_data.api.state as state  # noqa: E402
from market_data import app as asgi_app


class TestIndexApi:
    def test_data_index_pagination_and_filter(self, index_client):
        data = index_client.get("/api/data/index", params={"page": 1, "page_size": 2}).json()
        assert data["total"] == 3 and data["pages"] == 2
        assert len(data["rows"]) == 2
        assert all("涨跌幅(%)" in row for row in data["rows"])

        by_code = index_client.get("/api/data/index", params={"code": "000001"}).json()
        assert by_code["total"] == 2

    def test_status_includes_index(self, index_client):
        data = index_client.get("/api/status").json()
        assert data["index_rows"] == 3
        assert data["index_codes"] == 2

    def test_catalog_includes_index(self, index_client):
        data = index_client.get("/api/catalog").json()
        assert any(it["code"] == "000001" for it in data["index"])
        assert "index_lookback" in data["defaults"]

    def test_index_config_get_and_set(self, index_client):
        cfg = index_client.get("/api/index/config").json()
        assert set(cfg["codes"]) == {"000001", "000300"}

        res = index_client.post("/api/index/config", json={
            "codes": ["000001", "399006"], "lookback_days": 180,
        })
        assert res.status_code == 200
        cfg2 = index_client.get("/api/index/config").json()
        assert set(cfg2["codes"]) == {"000001", "399006"}
        assert cfg2["lookback_days"] == 180

    def test_index_config_rejects_unknown_code(self, index_client):
        res = index_client.post("/api/index/config", json={"codes": ["999999"]})
        assert res.status_code == 400

    def test_index_config_accepts_unknown_ashare_code(self, index_client):
        """目录外 A 股指数（深证100 399330）可新增，名称随配置回显。"""
        res = index_client.post("/api/index/config", json={
            "codes": ["000001", "399330"],
            "names": {"399330": "深证100"},
        })
        assert res.status_code == 200
        cfg = index_client.get("/api/index/config").json()
        assert "399330" in cfg["codes"]
        names = {it["code"]: it["name"] for it in cfg["items"]}
        assert names["399330"] == "深证100"
        assert names["000001"] == "上证指数"  # 目录内名称不受自定义映射影响

    def test_export_index_download(self, index_client):
        res = index_client.post("/api/export/index")
        assert res.status_code == 200
        files = res.json()["files"]
        assert files[-1].endswith(".zip")
        dl = index_client.get("/api/download", params={"name": files[-1]})
        assert dl.status_code == 200
