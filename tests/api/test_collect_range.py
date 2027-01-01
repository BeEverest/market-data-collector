"""全量采集日期范围：验证前端参数贯穿 API 层与三类采集器。"""
from __future__ import annotations

from datetime import datetime
from unittest.mock import Mock

import pandas as pd
import pytest

from market_data import pipeline as main
from market_data.api import collect, tasks


@pytest.fixture
def range_config():
    return {
        "fetch": {"retry": 1, "retry_interval_sec": 0, "timeout_sec": 5},
        "macro": {"start_date": "2020-01-01", "end_date": "2020-12-31"},
        "etf": {
            "codes": ["510050"], "start_date": "2020-01-01", "end_date": "2020-12-31",
            "listing_dates": {"510050": "2004-12-30"},
        },
        "index": {
            "codes": ["000001"], "start_date": "2020-01-01", "end_date": "2020-12-31",
            "lookback_days": 365,
        },
    }


def _capture_collectors(monkeypatch):
    captured = {}
    monkeypatch.setattr(main, "_save_listing_dates", lambda cfg: None)
    for name in ("collect_macro", "collect_etf", "collect_index"):
        monkeypatch.setattr(
            main, name,
            lambda _n=name, **kw: (captured.update({_n: kw}) or pd.DataFrame()),
        )
    return captured


class TestPreciseMacroAmacGroup:
    """精确采集「公募基金行业」聚合项：只调 AMAC 接口并写入真实 AMAC 指标。"""

    def test_group_code_expands_and_only_hits_amac(self, monkeypatch, range_config):
        captured = _capture_collectors(monkeypatch)
        monkeypatch.setattr(main, "_read_base", lambda category, cfg: pd.DataFrame())
        monkeypatch.setattr(main, "_finish", lambda *a, **k: None)
        monkeypatch.setattr(main, "_merge_patch", lambda base, patch, keys: patch)

        main.collect_interface(range_config, "macro", ["AMAC_FUND_GROUP"],
                               start="2026-11-01", end="2026-11-30")
        kw = captured["collect_macro"]
        assert kw["only"] == {main.CODE_TO_IFACE["AMAC_FUND_NUM"]}
        assert kw["only"] == {"amac_public_fund"}
        assert "AMAC_FUND_GROUP" not in kw["codes"]
        assert "AMAC_NAV_TOTAL" in kw["codes"] and len(kw["codes"]) == 27
        assert kw["start_date"] == "2026-11-01" and kw["end_date"] == "2026-11-30"

    def test_unknown_macro_code_rejected(self, monkeypatch, range_config):
        import pytest

        _capture_collectors(monkeypatch)
        with pytest.raises(ValueError, match="未知宏观指标代码"):
            main.collect_interface(range_config, "macro", ["AMAC_FUND_GROUPX"],
                                   start="2026-11-01", end="2026-11-30")


class TestCollectDateOverride:
    def test_override_applies_to_all_three_categories(self, monkeypatch, range_config):
        captured = _capture_collectors(monkeypatch)
        main._collect(
            range_config, Mock(), start_date="2024-01-01", end_date="2024-06-30"
        )
        for name in ("collect_macro", "collect_etf", "collect_index"):
            assert captured[name]["start_date"] == "2024-01-01"
            assert captured[name]["end_date"] == "2024-06-30"

    def test_falls_back_to_config_when_no_override(self, monkeypatch, range_config):
        captured = _capture_collectors(monkeypatch)
        main._collect(range_config, Mock())
        # 仅宏观回退配置；ETF/指数均已改为最近交易日，不再读取持久化 start/end。
        assert captured["collect_macro"]["start_date"] == "2020-01-01"
        assert captured["collect_macro"]["end_date"] == "2020-12-31"
        for name in ("collect_etf", "collect_index"):
            assert captured[name]["start_date"] is None
            assert captured[name]["end_date"] is None

    def test_partial_override_only_replaces_given_side(self, monkeypatch, range_config):
        captured = _capture_collectors(monkeypatch)
        main._collect(range_config, Mock(), start_date="2023-05-01")
        assert captured["collect_macro"]["start_date"] == "2023-05-01"
        assert captured["collect_macro"]["end_date"] == "2020-12-31"
        assert captured["collect_etf"]["start_date"] == "2023-05-01"
        assert captured["collect_etf"]["end_date"] is None

    def test_exact_etf_uses_form_range_not_persisted_config(self, monkeypatch, range_config):
        """精确采集：表单临时日期仍有效，但配置中的持久化 ETF 日期不再兜底。"""
        captured = _capture_collectors(monkeypatch)
        monkeypatch.setattr(main, "_read_base", lambda category, cfg: pd.DataFrame())
        monkeypatch.setattr(main, "_finish", lambda *a, **k: None)
        monkeypatch.setattr(main, "_merge_patch", lambda base, patch, keys: patch)

        main.collect_interface(
            range_config, "etf", [], start="2024-03-01", end="2024-03-05"
        )
        assert captured["collect_etf"]["start_date"] == "2024-03-01"
        assert captured["collect_etf"]["end_date"] == "2024-03-05"

        captured.clear()
        main.collect_interface(range_config, "etf", [], start=None, end=None)
        assert captured["collect_etf"]["start_date"] is None
        assert captured["collect_etf"]["end_date"] is None

    def test_exact_index_uses_form_range_not_persisted_config(self, monkeypatch, range_config):
        """精确采集指数：表单日期优先，配置里的持久化日期不再兜底（与 ETF 一致）。"""
        captured = _capture_collectors(monkeypatch)
        monkeypatch.setattr(main, "_read_base", lambda category, cfg: pd.DataFrame())
        monkeypatch.setattr(main, "_finish", lambda *a, **k: None)
        monkeypatch.setattr(main, "_merge_patch", lambda base, patch, keys: patch)

        main.collect_interface(
            range_config, "index", [], start="2024-03-01", end="2024-03-05"
        )
        assert captured["collect_index"]["start_date"] == "2024-03-01"
        assert captured["collect_index"]["end_date"] == "2024-03-05"

        captured.clear()
        main.collect_interface(range_config, "index", [], start=None, end=None)
        assert captured["collect_index"]["start_date"] is None
        assert captured["collect_index"]["end_date"] is None

    def test_trade_default_ignores_persisted_config_range(self, monkeypatch, range_config):
        """交易默认采集同样不读取持久化日期，只认调用方显式参数。"""
        captured = {}
        monkeypatch.setattr(
            main, "collect_trade",
            lambda **kw: captured.update(kw) or {"exchange": pd.DataFrame()},
        )
        cfg = dict(range_config)
        cfg["trade"] = {
            "sources": ["exchange"], "start_date": "2020-01-01", "end_date": "2020-12-31",
        }

        main.collect_trade_raw(cfg, Mock())
        assert captured["start_date"] is None
        assert captured["end_date"] is None

        captured.clear()
        main.collect_trade_raw(cfg, Mock(), start_date="2024-01-01", end_date="2024-01-02")
        assert captured["start_date"] == "2024-01-01"
        assert captured["end_date"] == "2024-01-02"

    def test_risk_premium_codes_pass_through_to_collector(self, monkeypatch, range_config):
        """精确采集 series_codes 必须贯穿 pipeline → collect_trade，且只对交易源生效。"""
        captured = {}
        monkeypatch.setattr(
            main, "collect_trade",
            lambda **kw: captured.update(kw) or {"risk_premium": pd.DataFrame()},
        )
        main.collect_trade_raw(
            range_config, Mock(), start_date="2026-11-25", end_date="2026-11-25",
            sources=["risk_premium"], risk_premium_codes=["pe_kc50", "csi_dividend"])
        assert captured["sources"] == ["risk_premium"]
        assert captured["risk_premium_codes"] == ["pe_kc50", "csi_dividend"]

    def test_precise_snapshot_backfill_passes_failed_date(self, monkeypatch, range_config):
        """精确采集 category=trade + codes=['snapshot'] 补失败日期，日期必须贯穿到采集层。

        2026-12-01 是历史日，collect_snapshot 据此切到逐股补数模式；这里验证入口
        不把显式日期丢掉（丢掉就会退化成当日实时接口，快照 0 行）。
        """
        captured = {}
        monkeypatch.setattr(
            main, "collect_trade",
            lambda **kw: captured.update(kw) or {"snapshot": pd.DataFrame()},
        )
        monkeypatch.setattr(main, "_finish_trade", lambda *a, **k: {"snapshot": 0})
        main.collect_interface(
            range_config, "trade", ["snapshot"],
            start="2026-12-01", end="2026-12-01",
        )
        assert captured["sources"] == ["snapshot"]
        assert captured["start_date"] == captured["end_date"] == "2026-12-01"

    def test_single_category_still_respects_its_own_flags(self, monkeypatch, range_config):
        captured = _capture_collectors(monkeypatch)
        main._collect(range_config, Mock(), etf_only=True, start_date="2024-01-01")
        assert "collect_macro" not in captured
        assert "collect_index" not in captured
        assert captured["collect_etf"]["start_date"] == "2024-01-01"

    def test_scheduled_macro_uses_rolling_window(self, monkeypatch, range_config):
        """定时调度：宏观滚动窗口（默认当前月+前2月），忽略 config 与外部区间；ETF/指数不受影响。"""
        captured = _capture_collectors(monkeypatch)
        main._collect(
            range_config, Mock(), start_date="2019-01-01", end_date="2019-12-31",
            macro_current_month=True,
        )
        month = datetime.now().strftime("%Y-%m")
        assert captured["collect_macro"]["end_date"] == month
        # 默认 lookback=2：起点为当月往前 2 个月
        y, mo = (int(x) for x in month.split("-"))
        total = y * 12 + (mo - 1) - 2
        expected_start = f"{total // 12:04d}-{total % 12 + 1:02d}"
        assert captured["collect_macro"]["start_date"] == expected_start
        assert captured["collect_etf"]["start_date"] == "2019-01-01"
        assert captured["collect_etf"]["end_date"] == "2019-12-31"
        assert captured["collect_index"]["start_date"] == "2019-01-01"
        assert captured["collect_index"]["end_date"] == "2019-12-31"

    def test_scheduled_macro_lookback_from_config(self, monkeypatch, range_config):
        """lookback 可由 scheduler.macro_lookback_months 配置，且被钳制在 0~12。"""
        captured = _capture_collectors(monkeypatch)
        range_config["scheduler"] = {"macro_lookback_months": 0}
        main._collect(range_config, Mock(), macro_current_month=True)
        month = datetime.now().strftime("%Y-%m")
        assert captured["collect_macro"]["start_date"] == month
        assert captured["collect_macro"]["end_date"] == month

    def test_manual_macro_keeps_config_range(self, monkeypatch, range_config):
        """手动采集：显式关闭当月模式，宏观保持 config 区间。"""
        captured = _capture_collectors(monkeypatch)
        main._collect(range_config, Mock(), macro_current_month=False)
        assert captured["collect_macro"]["start_date"] == "2020-01-01"
        assert captured["collect_macro"]["end_date"] == "2020-12-31"


class TestApiCollectDateRange:
    def test_passes_range_to_collect_job(self, monkeypatch):
        calls = {}

        def fake_submit(kind, func, **kwargs):
            calls["kind"] = kind
            calls["func"] = func
            return "job-123"

        monkeypatch.setattr(tasks, "_submit", fake_submit)
        monkeypatch.setattr(
            tasks, "_do_collect",
            lambda *args: calls.update(args=args) or "done",
        )

        result = collect.api_collect({"start": "2024-01-01", "end": "2024-06-30"})
        assert result == {"job_id": "job-123"}
        calls["func"]()
        assert calls["kind"] == "collect_full"
        assert calls["args"] == (False, False, False, "2024-01-01", "2024-06-30")

    def test_blank_range_becomes_none(self, monkeypatch):
        calls = {}
        monkeypatch.setattr(
            tasks, "_submit", lambda kind, func, **kw: calls.update(func=func) or "job-456"
        )
        monkeypatch.setattr(
            tasks, "_do_collect", lambda *args: calls.update(args=args) or "done"
        )

        collect.api_collect({"start": "  ", "end": ""})
        calls["func"]()
        assert calls["args"] == (False, False, False, None, None)

    def test_full_payload_without_range_still_works(self, monkeypatch):
        calls = {}
        monkeypatch.setattr(
            tasks, "_submit", lambda kind, func, **kw: calls.update(func=func) or "job-789"
        )
        monkeypatch.setattr(
            tasks, "_do_collect", lambda *args: calls.update(args=args) or "done"
        )

        collect.api_collect({"macro_only": True})
        calls["func"]()
        assert calls["args"] == (True, False, False, None, None)
