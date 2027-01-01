"""AMAC 公募基金采集：解析纯函数与 collect_macro 注入路径（不联网）。"""
from __future__ import annotations


from market_data.collectors import macro as macro_collector
from market_data.collectors import macro_amac_fund as amac


class TestParseAssetStatics:
    def test_parse_2026_09(self):
        payload = {
            "data": {"errcode": 0, "data": {
                "curDate": "2026-09",
                "assetStaticsVOS": [
                    {"fundType": "基金数量（只）", "gpFund": "4018.00",
                     "totalFund": "14760.00", "fundInFund": "670.00", "closedFund": None},
                    {"fundType": "基金份额（亿份）", "gpFund": "39984.45", "totalFund": "339801.32"},
                    {"fundType": "基金净值（亿元）", "gpFund": "47897.65", "totalFund": "393204.86"},
                ],
            }},
        }
        # 直接测解析逻辑（复用 _normalize_kind / _to_float，避免联网）
        rows = payload["data"]["data"]["assetStaticsVOS"]
        out: dict[str, dict[str, float]] = {}
        for row in rows:
            kind = amac._normalize_kind(row.get("fundType"))
            prefix = amac.STAT_KINDS.get(kind)
            if not prefix:
                continue
            code_prefix = prefix[0]
            for field, (suffix, _cn) in amac.CLASS_FIELDS.items():
                num = amac._to_float(row.get(field))
                if num is not None:
                    out.setdefault(f"{code_prefix}_{suffix}", {})["2026-09"] = num
        assert out["AMAC_NUM_STOCK"] == {"2026-09": 4018.0}
        assert out["AMAC_NAV_TOTAL"] == {"2026-09": 393204.86}
        assert out["AMAC_SHARE_TOTAL"] == {"2026-09": 339801.32}
        assert out["AMAC_NUM_FOF"] == {"2026-09": 670.0}
        assert "AMAC_NAV_CLOSED" not in out  # 未纳入的字段不产出

    def test_to_float_skips_invalid(self):
        assert amac._to_float("123.45") == 123.45
        assert amac._to_float(None) is None
        assert amac._to_float("") is None
        assert amac._to_float("abc") is None

    def test_month_from_update(self):
        assert amac._month_from_update("2026-12-02") == "2026-12"
        assert amac._month_from_update("") == ""

    def test_legacy_kind_normalization(self):
        """AMAC 历史数据用半角括号 + 简写（如「净值(亿元)」「基金数量(只)」）。"""
        assert amac._normalize_kind("净值(亿元)") == "基金净值（亿元）"
        assert amac._normalize_kind("份额(亿份)") == "基金份额（亿份）"
        assert amac._normalize_kind("基金数量(只)") == "基金数量（只）"
        assert amac._normalize_kind("基金净值（亿元）") == "基金净值（亿元）"
        assert amac.STAT_KINDS[amac._normalize_kind("净值(亿元)")][0] == "AMAC_NAV"

    def test_codes_registered_in_catalog(self):
        catalog = {c["code"] for c in macro_collector.CATALOG}
        for code in ("AMAC_FUND_NUM", "AMAC_FUND_SCALE", "AMAC_MGR_NUM",
                     "AMAC_NAV_TOTAL", "AMAC_SHARE_STOCK", "AMAC_NUM_FOF"):
            assert code in catalog
        assert macro_collector.CODE_TO_IFACE["AMAC_NAV_TOTAL"] == macro_collector.AMAC_FUND_IFACE


class TestResolveTargetCodes:
    """精确采集代码归一：聚合项展开为真实 AMAC 代码，未知代码拒绝而非回退全量。"""

    def test_empty_means_full_scope(self):
        assert macro_collector.resolve_target_codes([]) == (None, None)
        assert macro_collector.resolve_target_codes(None) == (None, None)

    def test_amac_group_expands_to_all_amac_codes(self):
        codes, only = macro_collector.resolve_target_codes(["AMAC_FUND_GROUP"])
        expected = {c["code"] for c in macro_collector.CATALOG
                    if c["iface"] == macro_collector.AMAC_FUND_IFACE}
        assert len(expected) == 27
        assert codes == expected
        assert "AMAC_FUND_GROUP" not in codes
        assert only == {macro_collector.AMAC_FUND_IFACE}

    def test_single_code_maps_to_its_iface(self):
        codes, only = macro_collector.resolve_target_codes(["M2"])
        assert codes == {"M2"}
        assert only == {"macro_china_money_supply"}

    def test_unknown_code_raises_instead_of_fallback(self):
        import pytest

        with pytest.raises(ValueError, match="未知宏观指标代码"):
            macro_collector.resolve_target_codes(["NOT_A_CODE"])


class TestCollectMacroInjection:
    def test_injected_amac_map_flows_to_output(self):
        fund_map = {
            "AMAC_FUND_NUM": {"2026-09": 14833.0},
            "AMAC_NAV_TOTAL": {"2026-09": 393204.86},
        }
        df = macro_collector.collect_macro(amac_fund_map=fund_map)
        amac_rows = df[df["指标代码"].str.startswith("AMAC_")]
        assert len(amac_rows) == 2
        by_code = dict(zip(amac_rows["指标代码"], amac_rows["数值"]))
        assert by_code["AMAC_FUND_NUM"] == 14833.0
        assert by_code["AMAC_NAV_TOTAL"] == 393204.86
        assert set(amac_rows["单位"]) == {"只", "亿元"}
        assert all(amac_rows["数据源"] == macro_collector.AMAC_FUND_SOURCE)

    def test_injected_respects_date_window(self):
        fund_map = {"AMAC_NAV_TOTAL": {"2025-01": 100.0, "2026-09": 200.0}}
        df = macro_collector.collect_macro(amac_fund_map=fund_map,
                                           start_date="2026-01", end_date="2026-12")
        amac_rows = df[df["指标代码"] == "AMAC_NAV_TOTAL"]
        assert list(amac_rows["日期"]) == ["2026-09"]

    def test_empty_map_produces_no_amac_rows(self):
        df = macro_collector.collect_macro(amac_fund_map={})
        assert not df["指标代码"].str.startswith("AMAC_").any()
