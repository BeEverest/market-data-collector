"""采集器纯逻辑单元测试：日期/数值归一化、指标目录与接口调用重试。"""
from __future__ import annotations

from unittest.mock import Mock

import pandas as pd

from market_data.collectors import macro
from market_data.collectors import macro_usa_em


class TestNormalizeMonth:
    def test_supported_formats(self):
        assert macro._normalize_month("2026年10月份") == "2026-10"
        assert macro._normalize_month("2026-10") == "2026-10"
        assert macro._normalize_month("2026.10") == "2026-10"
        assert macro._normalize_month("2026/10") == "2026-10"
        assert macro._normalize_month("201610") == "2016-10"
        assert macro._normalize_month("2026-1") == "2026-01"

    def test_empty_value(self):
        assert macro._normalize_month(None) == ""
        assert macro._normalize_month("  ") == ""


class TestNormalizeQuarter:
    def test_range_and_single_quarter(self):
        assert macro._normalize_quarter("2026年第1-3季度") == "2026-09"
        assert macro._normalize_quarter("2025年第4季度") == "2025-12"
        assert macro._normalize_quarter("2026年第1季度") == "2026-03"

    def test_chinese_quarter_names(self):
        assert macro._normalize_quarter("2026年第三季度") == "2026-09"
        assert macro._normalize_quarter("2021年第一季度") == "2021-03"
        assert macro._normalize_quarter("2026年第二季度") == "2026-06"
        assert macro._normalize_quarter("2025年第四季度") == "2025-12"

    def test_falls_back_to_month(self):
        assert macro._normalize_quarter("2026-10") == "2026-10"


class TestNbsProsperity:
    """景气与库存 7 指标：国家统计局宽表按行名解析（去空白匹配）+ 季度中文列名→季末月。"""

    def test_parse_nbs_wide_monthly_and_quarterly(self):
        raw = pd.DataFrame(
            {"2026年11月": [49.4, 48.9], "2026年10月": [49.0, None],
             "2026年9月": [49.8, 48.5]},
            index=["新订单指数(%)", "产成品库存指数(%)"],
        )
        out = macro._parse_nbs_wide(raw, (("PMI_NEW_ORDERS", "新订单指数(%)"),
                                          ("PMI_INVENTORY", "产成品库存指数(%)")))
        assert list(out.columns) == ["系列", "月份", "数值"]
        new_orders = out[out["系列"] == "PMI_NEW_ORDERS"]
        inv = out[out["系列"] == "PMI_INVENTORY"]
        assert list(zip(new_orders["月份"], new_orders["数值"])) == [
            ("2026-09", 49.8), ("2026-10", 49.0), ("2026-11", 49.4)]
        # 缺值月份跳过，不补 0 / 不插值
        assert list(zip(inv["月份"], inv["数值"])) == [("2026-09", 48.5), ("2026-11", 48.9)]

        q_raw = pd.DataFrame(
            {"2026年第三季度": [73.2], "2026年第二季度": [73.5]},
            index=["工业产能利用率_累计值(%)"],
        )
        q = macro._parse_nbs_wide(
            q_raw, (("CAPACITY_UTIL_CUM", "工业产能利用率_累计值(%)"),), quarterly=True)
        assert list(zip(q["月份"], q["数值"])) == [("2026-06", 73.5), ("2026-09", 73.2)]

    def test_parse_nbs_wide_missing_row_or_empty(self):
        raw = pd.DataFrame({"2026年11月": [1.0]}, index=["其他指标(%)"])
        assert macro._parse_nbs_wide(
            raw, (("FINISHED_INV_YOY", "产成品存货增减(%)"),)).empty
        assert macro._parse_nbs_wide(None, (("X", "Y"),)).empty

    def test_fetchers_registered_with_catalog_and_monitor_names(self):
        for iface, _kind, _path, _period, _quarterly, _rows in macro.NBS_PROSPERITY_SPECS:
            assert iface in macro.CUSTOM_FETCHERS
            assert iface in macro.IFACE_NAMES
            assert iface in set(macro.CODE_TO_IFACE.values())
        assert macro.CODE_TO_IFACE["FINISHED_INV_YOY"] == macro.NBS_FINISHED_INV_IFACE
        assert macro.CODE_TO_IFACE["IA_YOY"] == macro.NBS_IND_VA_IFACE
        assert macro.CODE_TO_IFACE["CAPACITY_UTIL_CUM"] == macro.NBS_CAPACITY_IFACE


class TestToFloat:
    def test_valid_values(self):
        assert macro._to_float("8.2%") == 8.2
        assert macro._to_float("1,234.5") == 1234.5
        assert macro._to_float(3.5) == 3.5
        assert macro._to_float("-2.1") == -2.1

    def test_invalid_values(self):
        for raw in (None, "", "-", "--", "nan", "None", "NaN", "abc"):
            assert macro._to_float(raw) is None


class TestNbsFaiCumYoy:
    """统计局固定资产投资额累计增长：宽表转长表。"""

    def _raw(self):
        return pd.DataFrame(
            {
                "2026年11月": ["-12.1", -8.9],
                "2026年10月": ["-11.4", -8.1],
                "2026年2月": ["-2.6", 1.8],
            },
            index=["民间固定资产投资累计增长(%)", "固定资产投资额累计增长 (%)"],
        )

    def test_parse_picks_target_indicator_and_normalizes_month(self):
        df = macro._parse_nbs_fai_cum_yoy(self._raw())
        assert list(df.columns) == ["月份", "数值"]
        assert list(df["月份"]) == ["2026-02", "2026-10", "2026-11"]
        assert list(df["数值"]) == [1.8, -8.1, -8.9]

    def test_parse_missing_indicator_or_empty_returns_empty(self):
        raw = pd.DataFrame({"2026年11月": ["-12.1"]},
                           index=["民间固定资产投资累计增长(%)"])
        assert macro._parse_nbs_fai_cum_yoy(raw).empty
        assert macro._parse_nbs_fai_cum_yoy(pd.DataFrame()).empty
        assert macro._parse_nbs_fai_cum_yoy(None).empty

    def test_parse_skips_null_values_and_dedups(self):
        raw = pd.DataFrame(
            {"2026年11月": [None], "2026年10月": [None]},
            index=["固定资产投资额累计增长(%)"],
        )
        assert macro._parse_nbs_fai_cum_yoy(raw).empty
        dup = pd.DataFrame(
            {"2026年11月": [1.0], "2026-11": [2.0]},
            index=["固定资产投资额累计增长(%)"],
        )
        df = macro._parse_nbs_fai_cum_yoy(dup)
        assert list(df["数值"]) == [2.0]


class TestCatalog:
    def test_codes_are_unique_and_complete(self):
        codes = [item["code"] for item in macro.catalog()]
        assert len(codes) == len(set(codes)) == 60   # A_SHARE_MC 已改为日交易采集；+7 景气与库存
        for code in ("M2", "CN_GDP", "FAI_CUM_YOY", "US_GDP", "US_CORE_CPI", "US_CORE_PPI_YOY",
                     "US_RATE_UPPER", "US_RATE_LOWER", "US_UNEMPLOYMENT_RATE",
                     "AMAC_FUND_NUM", "AMAC_NAV_TOTAL", "AMAC_SHARE_TOTAL",
                     "FINISHED_INV_YOY", "IA_YOY", "IA_CUM_YOY", "PMI_COMPOSITE",
                     "PMI_NEW_ORDERS", "PMI_INVENTORY", "CAPACITY_UTIL_CUM"):
            assert code in codes

    def test_amac_items_grouped_as_fund_industry(self):
        """公募基金指标在目录里统一归类，非 AMAC 指标不加 category。"""
        items = macro.catalog()
        amac = [x for x in items if x["iface"] == macro.AMAC_FUND_IFACE]
        assert len(amac) == 27
        assert all(x["category"] == macro.AMAC_CATEGORY for x in amac)
        assert all("category" not in x for x in items if x["iface"] != macro.AMAC_FUND_IFACE)

    def test_catalog_returns_copies(self):
        first = macro.catalog()
        first[0]["name"] = "changed"
        assert macro.catalog()[0]["name"] != "changed"

    def test_code_to_iface_mapping(self):
        assert macro.CODE_TO_IFACE["M2"] == "macro_china_money_supply"
        assert macro.CODE_TO_IFACE["US_RATE_LOWER"] == "em_usa_rate_lower"
        assert macro.CODE_TO_IFACE["US_CORE_PPI_YOY"] == "em_usa_core_ppi_yoy"
        assert macro.CODE_TO_IFACE["US_UNEMPLOYMENT_RATE"] == "em_usa_unemployment_rate"
        assert macro.CODE_TO_IFACE["FAI_CUM_YOY"] == macro.NBS_FAI_IFACE
        assert macro.CUSTOM_FETCHERS[macro.NBS_FAI_IFACE] is macro._fetch_nbs_fai_cum_yoy
        assert macro.IFACE_NAMES[macro.NBS_FAI_IFACE] == "国家统计局：固定资产投资额累计增长"
        assert not any(k.startswith("fred_") for k in macro.CODE_TO_IFACE.values())


class TestFetch:
    def test_only_filter_skips_call_and_monitor(self):
        ak = Mock()
        mon = Mock()
        result = macro._fetch(ak, "my_fn", monitor=mon, only={"other_fn"})
        assert result.empty
        ak.my_fn.assert_not_called()
        mon.record.assert_not_called()

    def test_success_records_monitor(self):
        ak = Mock()
        ak.my_fn.return_value = pd.DataFrame([{"x": 1}, {"x": 2}])
        mon = Mock()
        result = macro._fetch(ak, "my_fn", monitor=mon, params={"code": "M2"})
        assert len(result) == 2
        kwargs = mon.record.call_args.kwargs
        assert kwargs["status"] == "success"
        assert kwargs["rows"] == 2
        # 监控参数补全：原始参数 + 接口标识 + 数据源 + 受影响标的
        assert kwargs["params"] == {
            "code": "M2", "interface": "my_fn", "source": "akshare",
            "受影响标的": "my_fn",
        }

    def test_retry_then_failure_is_recorded(self):
        ak = Mock()
        ak.my_fn.side_effect = RuntimeError("boom")
        mon = Mock()
        result = macro._fetch(ak, "my_fn", monitor=mon, retries=2, retry_interval=0)
        assert result.empty
        assert ak.my_fn.call_count == 2
        kwargs = mon.record.call_args.kwargs
        assert kwargs["status"] == "failed"
        assert kwargs["attempts"] == 2
        assert "RuntimeError: boom" in kwargs["error"]

    def test_empty_dataframe_counts_as_failure_reason(self):
        ak = Mock()
        ak.my_fn.return_value = pd.DataFrame()
        mon = Mock()
        result = macro._fetch(ak, "my_fn", monitor=mon, retries=1)
        assert result.empty
        assert "接口返回空数据" in mon.record.call_args.kwargs["error"]

    def test_retry_can_succeed_on_second_attempt(self):
        ak = Mock()
        ak.my_fn.side_effect = [RuntimeError("once"), pd.DataFrame([{"x": 1}])]
        mon = Mock()
        result = macro._fetch(ak, "my_fn", monitor=mon, retries=2, retry_interval=0)
        assert len(result) == 1
        assert mon.record.call_args.kwargs["attempts"] == 2
        assert mon.record.call_args.kwargs["status"] == "success"


class TestMacroScopeLog:
    """日志里的采集范围必须来自目录，不能写死后随 CATALOG 变化而失真。"""

    def test_scope_count_follows_catalog(self, caplog, monkeypatch):
        import logging

        import market_data.pipeline as pipeline

        monkeypatch.setattr(pipeline, "collect_macro", lambda **kw: pd.DataFrame())
        with caplog.at_level(logging.INFO, logger="market_data"):
            pipeline._collect({"fetch": {}, "macro": {}}, Mock(), macro_only=True)
        msg = next(r.getMessage() for r in caplog.records if "[宏观] 开始采集" in r.getMessage())
        assert f"{len(macro.CODE_TO_IFACE)} 项指标" in msg
        assert f"{len(set(macro.CODE_TO_IFACE.values()))} 个接口" in msg
        assert "25 项指标" not in msg


class TestUsMacroEm:
    """东财美国经济数据：报告期归一、空值过滤与指标口径映射。"""

    def test_normalize_em_period(self):
        assert macro_usa_em.normalize_em_period("2026-11-01") == "2026-11"
        assert macro_usa_em.normalize_em_period("2026-03-01 00:00:00") == "2026-03"
        assert macro_usa_em.normalize_em_period("", "2026年11月") == "2026-11"
        assert macro_usa_em.normalize_em_period("", "2026第1季度") == "2026-03"
        assert macro_usa_em.normalize_em_period("", "2026第4季度") == "2026-12"
        assert macro_usa_em.normalize_em_period("202611") == "2026-11"
        assert macro_usa_em.normalize_em_period("bad") == ""

    def test_parse_us_em_rows_filters_unpublished_and_dedups(self):
        rows = [
            {"REPORT_DATE": "2026-11-01", "REPORT_DATE_CH": "", "VALUE": 3.7},
            {"REPORT_DATE": "2026-10-01", "REPORT_DATE_CH": "", "VALUE": 3.4},
            {"REPORT_DATE": "2026-12-01", "REPORT_DATE_CH": "", "VALUE": None},
            {"REPORT_DATE": "2026-11-01", "REPORT_DATE_CH": "", "VALUE": "3.8%"},
        ]
        df = macro_usa_em.parse_us_em_rows(rows)
        assert list(df["日期"]) == ["2026-10", "2026-11"]
        assert list(df["数值"]) == [3.4, 3.8]
        assert macro_usa_em.parse_us_em_rows([]).empty

    def test_series_uses_eastmoney_and_no_fred(self):
        codes = macro_usa_em.US_EM_CODES
        assert "US_UNEMPLOYMENT_RATE" in codes
        assert "US_CORE_PPI_YOY" in codes
        assert "US_PPI" not in codes
        assert len(codes) == len(set(codes)) == 8
        assert set(codes) == {i[1] for i in macro_usa_em.US_EM_SERIES.values()}
        assert set(macro_usa_em.US_EM_SERIES) == set(macro.CUSTOM_FETCHERS) & set(macro_usa_em.US_EM_SERIES)
        assert all(v[0].startswith("EMG") for v in macro_usa_em.US_EM_SERIES.values())
        assert all(v[3] for v in macro_usa_em.US_EM_SERIES.values())
