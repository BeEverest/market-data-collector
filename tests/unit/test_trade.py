"""交易数据层测试：原始数据落库 + 计算层口径 + 重算 + 看板装配。"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pandas as pd
import pytest

_SCRIPTS_BACKFILL = Path(__file__).resolve().parents[2] / "scripts" / "backfill"
if str(_SCRIPTS_BACKFILL) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_BACKFILL))

from market_data import pipeline as main
import market_data.storage as storage
from market_data.collectors import ak_compat
from market_data.collectors import trade as trade_collector
from market_data.monitoring import Monitor
from market_data.processors.dashboard import build_bond_charts, build_trade_charts
from market_data.processors.trade import INDICATORS, compute_trade, latest_snapshot, margin_policy_for, recompute_trade


def _snapshot(n=100):
    """构造个股快照：成交额递减，涨跌幅可统计。"""
    rows = []
    for i in range(n):
        rows.append({
            "code": str(600000 + i).zfill(6), "name": f"股{i}",
            "pct_change": 1.0 if i < 40 else (-1.0 if i < 90 else 0.0),
            "volume": 1e6, "amount": float(10_000_000 - i * 50_000),
        })
    return pd.DataFrame(rows)


class _FakeMonitor:
    """采集测试用的轻量监控，只记录调用参数。"""

    def __init__(self):
        self.records = []

    def record(self, **kw):
        self.records.append(kw)


def _force_mcp_error(monkeypatch, message="你的积分已用完～请购买套餐包"):
    """让涨跌家数的 MCP 主链路稳定失败，以便验证降级路径。"""
    import backfill_trade_eastmoney as eastmoney

    def boom(*args, **kwargs):
        raise RuntimeError(message)

    monkeypatch.setattr(eastmoney, "mcp_call", boom)


class TestMarginPolicy:
    def test_policy_by_date(self):
        # 用权威阶梯（与 DEFAULT_MARGIN_POLICY/config.json 一致）验证五段生效日
        policy = [
            {"effective": "2010-03-31", "value": 50.0},
            {"effective": "2015-11-23", "value": 100.0},
            {"effective": "2023-09-11", "value": 80.0},
            {"effective": "2026-01-19", "value": 100.0},
            {"effective": "2026-11-30", "value": 80.0},
        ]
        assert margin_policy_for(policy, "2015-01-05") == 50.0
        assert margin_policy_for(policy, "2015-11-22") == 50.0
        assert margin_policy_for(policy, "2015-11-23") == 100.0
        assert margin_policy_for(policy, "2020-01-01") == 100.0
        assert margin_policy_for(policy, "2023-09-08") == 100.0
        assert margin_policy_for(policy, "2023-09-11") == 80.0
        assert margin_policy_for(policy, "2026-01-16") == 80.0
        assert margin_policy_for(policy, "2026-01-19") == 100.0
        assert margin_policy_for(policy, "2026-11-24") == 100.0  # 11/30 尚未生效
        assert margin_policy_for(policy, "2026-11-30") == 80.0

    def test_default_policy_matches_authoritative_steps(self):
        from market_data.processors.trade import DEFAULT_MARGIN_POLICY
        assert [(s["effective"], s["value"]) for s in DEFAULT_MARGIN_POLICY] == [
            ("2010-03-31", 50.0), ("2015-11-23", 100.0), ("2023-09-11", 80.0),
            ("2026-01-19", 100.0), ("2026-11-30", 80.0),
        ]


class TestComputeTrade:
    def test_all_formulas(self):
        ex = {"sse_amount": 7000.0, "szse_amount": 7.0e11,
              "sse_float_mv": 500000.0, "szse_float_mv": 2.9e13}
        mg = {"margin_ratio": 247.0, "financing_balance": 21000.0,
              "securities_balance": 290.0, "financing_buy": 1200.0,
              "debt_investors": 1968001.0, "active_investors": 540230.0}
        policy = [{"effective": "2023-08-28", "value": 80.0}]
        r = compute_trade(ex, mg, _snapshot(), policy, "2026-11-24")
        assert r["total_amount"] == pytest.approx(7000 + 7000)  # 深 7e11/1e8=7000
        assert r["margin_balance"] == pytest.approx(21290.0)
        assert r["margin_ratio"] == 247.0
        assert r["margin_financing_ratio"] == 80.0
        assert r["debt_investors"] == 1968001.0
        assert r["active_investors"] == 540230.0
        # 集中度：前5%成交额 / 总成交额
        amt = _snapshot()["amount"].sort_values(ascending=False)
        assert r["concentration5"] == pytest.approx(
            amt.head(5).sum() / amt.sum() * 100, abs=1e-3)
        # 融资余额占流通市值比
        assert r["financing_to_float_mv"] == pytest.approx(
            21000.0 / (500000.0 + 2.9e13 / 1e8) * 100, abs=1e-3)
        # 融资买入额占比
        assert r["financing_buy_pct"] == pytest.approx(1200.0 / 14000.0 * 100, abs=1e-3)
        # 涨跌家数
        assert r["up_count"] == 40 and r["down_count"] == 50 and r["flat_count"] == 10
        assert set(r["source_set"].split("+")) == {"exchange", "margin", "snapshot"}

    def test_source_values_take_priority_over_snapshot(self):
        """乐咕/东财原始值有效时直接取，快照派生不得覆盖。"""
        # 快照全是上涨、成交额巨大，派生值会与原始值明显不同
        snap = _snapshot(100).assign(amount=1e12, pct_change=1.0)
        r = compute_trade(None, None, snap, None, "2026-12-02",
                          congestion_row={"concentration5": 47.71},
                          breadth_row={"up_count": 3803, "down_count": 1598,
                                       "flat_count": 60})
        assert r["concentration5"] == pytest.approx(47.71)
        assert (r["up_count"], r["down_count"], r["flat_count"]) == (3803, 1598, 60)
        sources = set(r["source_set"].split("+"))
        assert "congestion" in sources and "breadth" in sources
        assert "snapshot" not in sources

    def test_missing_sources_yield_none(self):
        r = compute_trade(None, None, None, None, "2026-11-24")
        assert r["total_amount"] is None
        assert r["concentration5"] is None
        assert r["up_count"] is None
        assert r["source_set"] == ""

    def test_congestion_fallback_without_snapshot(self):
        r = compute_trade(None, None, None, None, "2022-07-06",
                          congestion_row={"concentration5": 41.88})
        assert r["concentration5"] == pytest.approx(41.88)
        assert r["source_set"] == "congestion"

    def test_risk_premium_is_source_value(self):
        r = compute_trade(None, None, None, None, "2026-11-26",
                          risk_row={"risk_premium": 5.8757, "ratio": 4.6926})
        assert r["risk_premium"] == pytest.approx(5.8757)
        assert "risk_premium" in r["source_set"].split("+")


class TestTradeStorage:
    def test_raw_upsert_idempotent(self, db_path):
        ex = pd.DataFrame([{"trade_date": "2026-11-24", "sse_amount": 7000.0,
                            "szse_amount": 7e11, "source": "test", "collected_at": "now"}])
        assert storage.upsert_trade_exchange(db_path, ex, "run1") == 1
        assert storage.upsert_trade_exchange(db_path, ex, "run2") == 1  # 幂等覆盖
        got = storage.read_trade_raw(db_path, "exchange")
        assert len(got) == 1 and got.iloc[0]["run_id"] == "run2"

    def test_exchange_upsert_preserves_existing_when_new_is_null(self, db_path):
        """深交所临时不可达时半行结果（深市列为 NULL）不得擦掉库内已有深交所原值。"""
        full = pd.DataFrame([{
            "trade_date": "2020-12-25", "sse_amount": 3591.0, "sse_volume": None,
            "sse_float_mv": None, "sse_total_mv": None,
            "szse_amount": 4.369e11, "szse_float_mv": 2.5687e13, "szse_total_mv": 3.3327e13,
            "source": "hist", "collected_at": "then"}])
        assert storage.upsert_trade_exchange(db_path, full, "run1") == 1
        partial = pd.DataFrame([{
            "trade_date": "2020-12-25", "sse_amount": 3607.41, "sse_volume": 296.47,
            "sse_float_mv": 370704.62, "sse_total_mv": 444521.77,
            "szse_amount": None, "szse_float_mv": None, "szse_total_mv": None,
            "source": "official", "collected_at": "now"}])
        assert storage.upsert_trade_exchange(db_path, partial, "run2") == 1
        row = storage.read_trade_raw(db_path, "exchange").iloc[0]
        assert row["sse_amount"] == pytest.approx(3607.41)
        assert row["sse_volume"] == pytest.approx(296.47)
        assert row["szse_amount"] == pytest.approx(4.369e11)
        assert row["szse_total_mv"] == pytest.approx(3.3327e13)
        assert row["run_id"] == "run2"

    def test_exchange_szse_repair_fills_only_null_and_is_idempotent(self, db_path):
        storage.upsert_trade_exchange(db_path, pd.DataFrame([{
            "trade_date": "2020-12-25", "sse_amount": 3607.41,
            "szse_amount": None, "szse_float_mv": None, "szse_total_mv": None,
            "source": "official", "collected_at": "now"}]), "r1")
        storage.upsert_trade_exchange(db_path, pd.DataFrame([{
            "trade_date": "2020-12-24", "sse_amount": 3633.0,
            "szse_amount": 1.0, "szse_float_mv": 2.0, "szse_total_mv": 3.0,
            "source": "hist", "collected_at": "old"}]), "r0")
        assert storage.apply_exchange_szse_repair(db_path) == 1
        rows = {r["trade_date"]: r for _, r in storage.read_trade_raw(db_path, "exchange").iterrows()}
        assert rows["2020-12-25"]["szse_amount"] == pytest.approx(436900497880.17)
        assert rows["2020-12-25"]["szse_total_mv"] == pytest.approx(33326860305281.57)
        # 非补丁日期与非 NULL 值不受影响
        assert rows["2020-12-24"]["szse_total_mv"] == pytest.approx(3.0)
        # 已修复过 -> 直接跳过
        assert storage.apply_exchange_szse_repair(db_path) == 0
        assert storage.get_meta(db_path, "repair_20261226_exchange_szse") == "1"

    def test_collect_exchange_skips_szse_when_existing_complete(self, db_path, monkeypatch):
        """已有完整深交所原值：跳过深交所请求、复用库内值；不再生成 a_share_mc 采集结果。"""
        from market_data.collectors import trade as tc
        storage.upsert_trade_exchange(db_path, pd.DataFrame([{
            "trade_date": "2010-01-04", "sse_amount": 1339.25,
            "sse_volume": 109.6, "sse_float_mv": 113779.43, "sse_total_mv": 182783.4,
            "szse_amount": 8.2e10, "szse_float_mv": 3.6e12, "szse_total_mv": 5.93e12,
            "source": "hist", "collected_at": "old"}]), "r0")
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2010-01-04"])
        monkeypatch.setattr(tc, "_fetch_sse_daily_raw", lambda ymd: {
            "sse_amount": 1339.25, "sse_volume": 109.607, "sse_float_mv": 113779.43,
            "sse_total_mv": 182783.4})

        def _no_szse(*a, **k):
            raise AssertionError("深交所已有完整原值不应再请求")

        monkeypatch.setattr(tc, "_fetch_szse_summary_raw", _no_szse)
        out = tc.collect_trade(sources=["exchange"], start_date="2010-01-04",
                               end_date="2010-01-04", retries=1, db_path=db_path)
        ex = out["exchange"].iloc[0]
        assert ex["sse_volume"] == pytest.approx(109.607)
        assert ex["szse_total_mv"] == pytest.approx(5.93e12)
        # a_share_mc 不再随采集生成，由交易计算统一从 exchange 原始表刷新
        assert "a_share_mc" not in out

    def test_trade_biz_key(self):
        assert storage.trade_biz_key("2026-11-24") == "20261124"
        assert storage.trade_raw_biz_key("EX", "2026-11-24") == "EX_20261124"
        assert storage.trade_raw_biz_key("CG", "2026-11-24") == "CG_20261124"
        assert storage.trade_snapshot_biz_key("1", "2026-11-24") == "000001_20261124"

    def test_congestion_raw_upsert_idempotent(self, db_path):
        cg = pd.DataFrame([{"trade_date": "2022-07-06", "concentration5": 41.88,
                            "source": "乐咕", "collected_at": "now"}])
        assert storage.upsert_trade_congestion(db_path, cg, "run1") == 1
        assert storage.upsert_trade_congestion(db_path, cg, "run2") == 1
        got = storage.read_trade_raw(db_path, "congestion")
        assert len(got) == 1
        assert got.iloc[0]["concentration5"] == pytest.approx(41.88)
        assert got.iloc[0]["run_id"] == "run2"

    def test_risk_premium_raw_upsert_idempotent(self, db_path):
        rp = pd.DataFrame([{
            "trade_date": "2026-11-26", "risk_premium": 5.8757, "ratio": 4.6926,
            "close": 3900.55, "ma70": 5.7692, "avg": 5.722,
            "upper1std": 6.2953, "lower1std": 5.1487,
            "upper2std": 6.8686, "lower2std": 4.5754,
            "source": "funddb", "collected_at": "now",
        }])
        assert storage.upsert_trade_risk_premium(db_path, rp, "run1") == 1
        assert storage.upsert_trade_risk_premium(db_path, rp, "run2") == 1
        got = storage.read_trade_raw(db_path, "risk_premium")
        assert len(got) == 1
        assert got.iloc[0]["risk_premium"] == pytest.approx(5.8757)
        assert got.iloc[0]["ratio"] == pytest.approx(4.6926)
        assert got.iloc[0]["run_id"] == "run2"

    def test_recompute_uses_risk_premium(self, db_path):
        storage.upsert_trade_risk_premium(db_path, pd.DataFrame([{
            "trade_date": "2026-11-26", "risk_premium": 5.8757,
            "source": "funddb", "collected_at": "now",
        }]), "run1")
        n = recompute_trade(db_path, config={}, full=True)
        assert n == 1
        df = storage.read_trade(db_path)
        assert df.iloc[0]["risk_premium"] == pytest.approx(5.8757)
        assert "risk_premium" in df.iloc[0]["source_set"].split("+")

    def test_recompute_and_read(self, db_path):
        storage.upsert_trade_exchange(db_path, pd.DataFrame([{
            "trade_date": "2026-11-24", "sse_amount": 7000.0, "szse_amount": 7e11,
            "sse_float_mv": 500000.0, "szse_float_mv": 2.9e13,
            "source": "test", "collected_at": "now"}]), "run1")
        storage.upsert_trade_snapshot(db_path, _snapshot(5000).assign(
            trade_date="2026-11-24", source="test", collected_at="now"), "run1")
        config = {"trade_policy": {"margin_ratio": [{"effective": "2023-08-28", "value": 80.0}]}}
        n = recompute_trade(db_path, config=config, full=True)
        assert n == 1
        df = storage.read_trade(db_path)
        assert len(df) == 1
        assert df.iloc[0]["total_amount"] == pytest.approx(14000.0)
        assert df.iloc[0]["concentration5"] > 0
        snap = latest_snapshot(db_path)
        assert snap["coverage"]["trade_days"] == 1
        assert len(snap["indicators"]) == 22

    def test_recompute_ignores_truncated_snapshot(self, db_path):
        """残缺快照（实测只回补 18 只）不得覆盖乐咕集中度与东财涨跌家数。"""
        day = "2026-12-03"
        storage.upsert_trade_exchange(db_path, pd.DataFrame([{
            "trade_date": day, "sse_amount": 8000.0, "szse_amount": 8e11,
            "source": "test", "collected_at": "now"}]), "run1")
        storage.upsert_trade_snapshot(db_path, _snapshot(18).assign(
            trade_date=day, source="test", collected_at="now"), "run1")
        storage.upsert_trade_congestion(db_path, pd.DataFrame([{
            "trade_date": day, "concentration5": 45.49,
            "source": "乐咕", "collected_at": "now"}]), "run1")
        storage.upsert_trade_breadth(db_path, pd.DataFrame([{
            "trade_date": day, "up_count": 3534, "down_count": 1866, "flat_count": 176,
            "source": "东财", "collected_at": "now"}]), "run1")

        n = recompute_trade(db_path, config={}, full=True)
        assert n == 1
        rec = storage.read_trade(db_path).iloc[0]
        assert rec["concentration5"] == pytest.approx(45.49)
        assert rec["up_count"] == 3534 and rec["down_count"] == 1866
        sources = rec["source_set"].split("+")
        assert "congestion" in sources and "breadth" in sources
        assert "snapshot" not in sources

    def test_recompute_uses_congestion_fallback(self, db_path):
        storage.upsert_trade_exchange(db_path, pd.DataFrame([{
            "trade_date": "2022-07-06", "sse_amount": 5000.0, "szse_amount": 5.9e11,
            "source": "test", "collected_at": "now"}]), "run1")
        storage.upsert_trade_congestion(db_path, pd.DataFrame([{
            "trade_date": "2022-07-06", "concentration5": 41.88,
            "source": "乐咕", "collected_at": "now"}]), "run1")
        n = recompute_trade(db_path, config={}, full=True)
        assert n == 1
        df = storage.read_trade(db_path)
        assert df.iloc[0]["concentration5"] == pytest.approx(41.88)
        assert "congestion" in df.iloc[0]["source_set"].split("+")

    def test_precise_sources_include_breadth_and_congestion(self, monkeypatch):
        calls = []

        def fake(name):
            def inner(*args, **kwargs):
                calls.append(name)
                return pd.DataFrame([{"trade_date": "2026-11-25"}])
            return inner

        monkeypatch.setattr(trade_collector, "_collect_breadth", fake("breadth"))
        monkeypatch.setattr(trade_collector, "_collect_congestion", fake("congestion"))
        monkeypatch.setattr(trade_collector, "_collect_risk_premium", fake("risk_premium"))
        raw = trade_collector.collect_trade(
            sources=["breadth", "congestion", "risk_premium"],
            start_date="2026-11-25", end_date="2026-11-25", monitor=None,
        )
        assert set(raw) == {"breadth", "congestion", "risk_premium"}
        assert calls == ["breadth", "congestion", "risk_premium"]

    def test_mcp_quota_message_is_business_error(self):
        """MCP 返回 message 但无 data 时必须抛错，不能被解析成空数据。"""
        from backfill_trade_eastmoney import _check_mcp_payload

        with pytest.raises(RuntimeError, match="积分已用完"):
            _check_mcp_payload({"message": "你的积分已用完～请购买套餐包"})
        assert _check_mcp_payload({"data": []}) == {"data": []}

    def test_breadth_mcp_error_recorded_as_failed(self, monkeypatch, db_path):
        """涨跌家数采集遇到 MCP 业务错误时，监控记为失败并保留原因。"""
        import importlib
        import json as json_mod

        import akshare as ak

        mcp_mod = importlib.import_module("backfill_trade_eastmoney")

        class FakeResp:
            def __init__(self, payload):
                self.payload = payload

            def raise_for_status(self):
                pass

            def json(self):
                return self.payload

        def fake_post(self, url, headers=None, json=None, timeout=None):
            if (json or {}).get("method") == "initialize":
                return FakeResp({"result": {}})
            inner = json_mod.dumps({"message": "你的积分已用完～请购买套餐包"}, ensure_ascii=False)
            return FakeResp({"result": {"content": [{"text": inner}]}})

        # 保留真实 mcp_call，只替换底层 HTTP 响应，验证业务错误识别链路
        monkeypatch.setattr(mcp_mod.requests.Session, "post", fake_post)
        # 降级路径也不允许访问真实行情，保证断言稳定
        monkeypatch.setattr(ak, ak_compat.resolve_name("stock_zh_a_spot"), lambda: (_ for _ in ()).throw(
            RuntimeError("新浪快照不可用")))

        mon = _FakeMonitor()
        df = trade_collector._collect_breadth(
            "2026-11-25", "2026-11-25", monitor=mon,
            collected_at="2026-11-26 21:18:36", db_path=db_path,
        )
        assert df.empty
        assert len(mon.records) == 1
        assert mon.records[0]["status"] == "failed"
        assert "积分已用完" in mon.records[0]["error"]

    def test_breadth_fallback_uses_stored_snapshot_and_logs_degrade(self, monkeypatch, db_path):
        """MCP 失败时优先从已落库快照派生涨跌家数，并保留降级证据。"""
        day = "2026-11-25"
        snap = _snapshot(100).assign(trade_date=day, source="test", collected_at="now")
        assert storage.upsert_trade_snapshot(db_path, snap, "run1") == 100
        _force_mcp_error(monkeypatch)

        mon = _FakeMonitor()
        df = trade_collector._collect_breadth(
            day, day, monitor=mon, collected_at="2026-11-26 21:30:00", db_path=db_path,
        )
        assert len(df) == 1
        assert df.iloc[0]["trade_date"] == day
        assert df.iloc[0]["up_count"] == 40
        assert df.iloc[0]["down_count"] == 50
        assert df.iloc[0]["flat_count"] == 10
        assert "MCP失败降级派生" in df.iloc[0]["source"]
        assert len(mon.records) == 1
        rec = mon.records[0]
        assert rec["status"] == "success"
        assert rec["interface_name"] == "涨跌家数(新浪降级)"
        assert rec["params"]["degraded_from"] == "mx_comprehensive_finance_data"
        assert rec["rows"] == 1
        assert "积分已用完" in rec["error"]

    def test_breadth_fallback_does_not_overwrite_existing_raw(self, monkeypatch, db_path):
        """已落库的涨跌家数原数据不被降级结果覆盖。"""
        day = "2026-11-25"
        snap = _snapshot(100).assign(trade_date=day, source="test", collected_at="now")
        storage.upsert_trade_snapshot(db_path, snap, "run1")
        original = pd.DataFrame([{
            "trade_date": day, "up_count": 1, "down_count": 2, "flat_count": 3,
            "source": "eastmoney", "collected_at": "old",
        }])
        assert storage.upsert_trade_breadth(db_path, original, "run1") == 1
        _force_mcp_error(monkeypatch)

        mon = _FakeMonitor()
        df = trade_collector._collect_breadth(
            day, day, monitor=mon, collected_at="2026-11-26 21:30:00", db_path=db_path,
        )
        assert df.empty
        got = storage.read_trade_raw(db_path, "breadth", start=day, end=day)
        assert len(got) == 1
        assert got.iloc[0]["up_count"] == 1
        assert got.iloc[0]["down_count"] == 2
        assert got.iloc[0]["flat_count"] == 3
        assert got.iloc[0]["source"] == "eastmoney"
        assert mon.records[0]["status"] == "success"
        assert mon.records[0]["interface_name"] == "涨跌家数(已存在跳过)"

    def test_breadth_fallback_realtime_rejects_history(self, monkeypatch, db_path):
        """实时新浪快照只能降级当日，不得跨日补历史。"""
        import akshare as ak

        _force_mcp_error(monkeypatch)
        monkeypatch.setattr(ak, ak_compat.resolve_name("stock_zh_a_spot"), lambda: pd.DataFrame({
            "涨跌幅": [1.0, -1.0, 0.0],
        }))
        monkeypatch.setattr(trade_collector, "sina_snapshot_trade_date", lambda: "2026-11-26")

        mon = _FakeMonitor()
        df = trade_collector._collect_breadth(
            "2020-01-02", "2020-01-02", monitor=mon,
            collected_at="2026-11-26 21:30:00", db_path=db_path,
        )
        assert df.empty
        assert mon.records[0]["status"] == "failed"
        assert "历史日期禁止跨日降级" in mon.records[0]["error"]

    def test_breadth_fallback_realtime_accepts_current_range(self, monkeypatch, db_path):
        """请求区间包含实时快照交易日时，允许从新浪快照派生。"""
        import akshare as ak

        _force_mcp_error(monkeypatch)
        monkeypatch.setattr(ak, ak_compat.resolve_name("stock_zh_a_spot"), lambda: pd.DataFrame({
            "涨跌幅": [1.0, -1.0, 0.0],
        }))
        monkeypatch.setattr(trade_collector, "sina_snapshot_trade_date", lambda: "2026-11-26")

        mon = _FakeMonitor()
        df = trade_collector._collect_breadth(
            "2026-11-26", "2026-11-26", monitor=mon,
            collected_at="2026-11-26 21:30:00", db_path=db_path,
        )
        assert len(df) == 1
        assert df.iloc[0]["up_count"] == 1
        assert df.iloc[0]["down_count"] == 1
        assert df.iloc[0]["flat_count"] == 1
        assert mon.records[0]["status"] == "success"
        assert mon.records[0]["interface_name"] == "涨跌家数(新浪降级)"
        assert "积分已用完" in mon.records[0]["error"]

    def test_clear_tables_protect_raw_not_derived(self):
        assert "trade_exchange_raw" not in storage.CLEAR_TABLES
        assert "trade_congestion_raw" not in storage.CLEAR_TABLES
        assert "trade_observation" not in storage.CLEAR_TABLES  # 计算表不随清理删除
        assert all(table not in storage.CLEAR_TABLES for table in storage.COLLECTED_DATA_TABLES)


class TestRiskPremiumCollector:
    """权益溢价/中证红利 6 采集序列直采测试（equity-bond + index-valuation 两个接口）。"""

    @staticmethod
    def _series_payload():
        return {"tab": "fed", "name": "沪深300", "series": [
            {"date": "2026-11-24", "value": 5.7221, "ratio": 4.60, "close": 3963.82,
             "ma70": 5.70, "avg": 5.71, "upper1std": 6.29, "lower1std": 5.14,
             "upper2std": 6.86, "lower2std": 4.57},
            {"date": "2026-11-25", "value": 5.8757, "ratio": 4.6926, "close": 3898.24,
             "ma70": 5.7692, "avg": 5.722, "upper1std": 6.2953, "lower1std": 5.1487,
             "upper2std": 6.8686, "lower2std": 4.5754},
            {"date": "2026-11-26", "value": 5.9, "ratio": 4.7, "close": 3900.55},
        ]}

    @staticmethod
    def _index_payload(metric):
        # 指数估值接口：premium_diff=风险溢价率，xilv=股息率，pe=指数 PE（倍），pb=指数 PB（倍）；
        # 与 equity-bond 字段不同（无 ratio，有 roll_avg）
        if metric == "pb":
            return {"code": "000688.SH", "name": "科创50", "metric": "pb", "series": [
                {"date": "2026-11-24", "value": 6.0, "close": 1310.0},
                {"date": "2026-11-25", "value": 6.1, "close": 1325.5},
                {"date": "2026-11-26", "value": 6.2, "close": 1330.0},
            ]}
        if metric == "pe":
            return {"code": "000688.SH", "name": "科创50", "metric": "pe", "series": [
                {"date": "2026-11-24", "value": 42.1, "close": 1310.0,
                 "roll_avg": None, "ma70": None, "upper1std": None, "lower1std": None,
                 "upper2std": None, "lower2std": None},
                {"date": "2026-11-25", "value": 43.627, "close": 1325.5,
                 "roll_avg": None, "ma70": None, "upper1std": None, "lower1std": None,
                 "upper2std": None, "lower2std": None},
                {"date": "2026-11-26", "value": 44.0, "close": 1330.0},
            ]}
        value = 9.6916 if metric == "premium_diff" else 4.2251
        return {"code": "000922.CSI", "name": "中证红利", "metric": metric, "series": [
            {"date": "2026-11-24", "value": round(value - 0.1, 4), "close": 5520.0,
             "roll_avg": 10.0, "ma70": 9.5, "upper1std": 12.0, "lower1std": 8.0,
             "upper2std": 14.0, "lower2std": 6.0},
            {"date": "2026-11-25", "value": value, "close": 5528.6,
             "roll_avg": 10.1, "ma70": 9.6, "upper1std": 12.1, "lower1std": 8.1,
             "upper2std": 14.1, "lower2std": 6.1},
            {"date": "2026-11-26", "value": round(value + 0.1, 4), "close": 5534.5},
        ]}

    @staticmethod
    def _fake_resp(payload):
        class FakeResp:
            def raise_for_status(self):
                pass

            def json(self):
                return payload
        return FakeResp()

    def test_collect_six_series_filters_range_and_keeps_source_fields(self, monkeypatch):
        import requests

        calls = []

        def fake_get(url, params=None, **kw):
            p = dict(params or {})
            calls.append((url, p))
            if url == trade_collector.FUNDDB_INDEX_VALUATION_API:
                return TestRiskPremiumCollector._fake_resp(
                    TestRiskPremiumCollector._index_payload(p["metric"]))
            return TestRiskPremiumCollector._fake_resp(
                TestRiskPremiumCollector._series_payload())

        monkeypatch.setattr(requests, "get", fake_get)

        mon = _FakeMonitor()
        df = trade_collector._collect_risk_premium(
            "2026-11-25", "2026-11-25", monitor=mon,
            collected_at="2026-11-26 23:00:00", retries=1, retry_interval=0,
        )
        # 4 个 equity-bond + 26 个 index-valuation（中证红利 2 + 指数 PE 12 + 指数 PB 12）序列各请求一次，
        # 仅按区间 11-25 过滤
        assert len(calls) == 30
        eb = [p for u, p in calls if u == trade_collector.FUNDDB_EQUITY_BOND_API]
        idx = [p for u, p in calls if u == trade_collector.FUNDDB_INDEX_VALUATION_API]
        assert len(eb) == 4 and len(idx) == 26
        assert {(c["tab"], c["code"]) for c in eb} == {
            ("fed", "000300.SH"), ("fed", "881001.WI"),
            ("dividend", "000300.SH"), ("dividend", "881001.WI"),
        }
        assert {c["mode"] for c in eb} == {"diff"}
        assert {c["years"] for c in eb} == {"1"}  # 近一年区间用 years=1
        pe_pairs = {
            ("000922.CSI", "premium_diff"), ("000922.CSI", "xilv"),
            ("000688.SH", "pe"), ("399006.SZ", "pe"), ("000001.SH", "pe"), ("000680.SH", "pe"),
            ("000905.SH", "pe"), ("000852.SH", "pe"), ("932000.CSI", "pe"),
            ("NDX.GI", "pe"), ("SPX.GI", "pe"),
            ("000300.SH", "pe"), ("000922.CSI", "pe"), ("881001.WI", "pe"),
        }
        pb_pairs = {
            (code, "pb") for code in (
                "000688.SH", "399006.SZ", "000001.SH", "000680.SH", "000905.SH",
                "000852.SH", "932000.CSI", "NDX.GI", "SPX.GI", "000300.SH",
                "000922.CSI", "881001.WI")
        }
        assert {(c["code"], c["metric"]) for c in idx} == pe_pairs | pb_pairs
        assert {c["years2"] for c in idx} == {"10"}
        assert len(df) == 30
        assert set(df["series_code"]) == {
            "hs300_fed", "wind_a_fed", "hs300_dividend", "wind_a_dividend",
            "csi_dividend_fed", "csi_dividend_yield",
            "pe_kc50", "pe_cyb", "pe_sh", "pe_kczz", "pe_csi500", "pe_csi1000", "pe_csi2000",
            "pe_ndx", "pe_spx", "pe_hs300", "pe_zzhl", "pe_wind_a",
            "pb_kc50", "pb_cyb", "pb_sh", "pb_kczz", "pb_csi500", "pb_csi1000", "pb_csi2000",
            "pb_ndx", "pb_spx", "pb_hs300", "pb_zzhl", "pb_wind_a"}
        row = df[df["series_code"] == "hs300_fed"].iloc[0]
        assert row["trade_date"] == "2026-11-25"
        assert row["risk_premium"] == pytest.approx(5.8757)
        assert row["ratio"] == pytest.approx(4.6926)
        assert row["close"] == pytest.approx(3898.24)
        assert row["ma70"] == pytest.approx(5.7692)
        assert row["avg"] == pytest.approx(5.722)
        assert row["upper1std"] == pytest.approx(6.2953)
        assert row["lower1std"] == pytest.approx(5.1487)
        assert row["upper2std"] == pytest.approx(6.8686)
        assert row["lower2std"] == pytest.approx(4.5754)
        assert "韭圈儿" in row["source"]
        # 中证红利：风险溢价率/股息率原值分别落库，收盘同源
        csi_fed = df[df["series_code"] == "csi_dividend_fed"].iloc[0]
        assert csi_fed["trade_date"] == "2026-11-25"
        assert csi_fed["risk_premium"] == pytest.approx(9.6916)
        assert csi_fed["close"] == pytest.approx(5528.6)
        assert csi_fed["avg"] == pytest.approx(10.1)  # 源 roll_avg 落 avg
        assert csi_fed["source"] == "韭圈儿·指数估值(PE/风险溢价/股息率)"
        csi_yield = df[df["series_code"] == "csi_dividend_yield"].iloc[0]
        assert csi_yield["risk_premium"] == pytest.approx(4.2251)
        assert csi_yield["close"] == pytest.approx(5528.6)
        pe = df[df["series_code"] == "pe_kc50"].iloc[0]
        assert pe["series_name"] == "科创50PE"
        assert pe["risk_premium"] == pytest.approx(43.627)
        assert pe["ratio"] is None
        assert pe["close"] == pytest.approx(1325.5)
        assert pe["source"] == "韭圈儿·指数估值(PE/风险溢价/股息率)"
        assert len(mon.records) == 30
        assert all(r["status"] == "success" for r in mon.records)
        assert {r["interface_key"] for r in mon.records} == {
            "trade.risk_premium.hs300_fed", "trade.risk_premium.wind_a_fed",
            "trade.risk_premium.hs300_dividend", "trade.risk_premium.wind_a_dividend",
            "trade.risk_premium.csi_dividend_fed", "trade.risk_premium.csi_dividend_yield",
            "trade.risk_premium.pe_kc50", "trade.risk_premium.pe_cyb",
            "trade.risk_premium.pe_sh",
            "trade.risk_premium.pe_kczz", "trade.risk_premium.pe_csi500",
            "trade.risk_premium.pe_csi1000", "trade.risk_premium.pe_csi2000",
            "trade.risk_premium.pe_ndx", "trade.risk_premium.pe_spx",
            "trade.risk_premium.pe_hs300", "trade.risk_premium.pe_zzhl",
            "trade.risk_premium.pe_wind_a",
            "trade.risk_premium.pb_kc50", "trade.risk_premium.pb_cyb",
            "trade.risk_premium.pb_sh", "trade.risk_premium.pb_kczz",
            "trade.risk_premium.pb_csi500", "trade.risk_premium.pb_csi1000",
            "trade.risk_premium.pb_csi2000", "trade.risk_premium.pb_ndx",
            "trade.risk_premium.pb_spx", "trade.risk_premium.pb_hs300",
            "trade.risk_premium.pb_zzhl", "trade.risk_premium.pb_wind_a",
        }
        assert all(r["rows"] == 1 for r in mon.records)

    def test_collect_failure_recorded_as_failed(self, monkeypatch):
        import requests

        def boom(*args, **kwargs):
            raise RuntimeError("funddb unavailable")

        monkeypatch.setattr(requests, "get", boom)
        mon = _FakeMonitor()
        df = trade_collector._collect_risk_premium(
            "2026-11-25", "2026-11-25", monitor=mon,
            collected_at="2026-11-26 23:00:00", retries=1, retry_interval=0,
        )
        assert df.empty
        # 30 个采集序列各自独立重试/失败记录，单个失败不阻断其余序列
        assert len(mon.records) == 30
        assert all(r["status"] == "failed" for r in mon.records)
        assert all("funddb unavailable" in r["error"] for r in mon.records)
        assert {r["interface_key"] for r in mon.records} == {
            "trade.risk_premium.hs300_fed", "trade.risk_premium.wind_a_fed",
            "trade.risk_premium.hs300_dividend", "trade.risk_premium.wind_a_dividend",
            "trade.risk_premium.csi_dividend_fed", "trade.risk_premium.csi_dividend_yield",
            "trade.risk_premium.pe_kc50", "trade.risk_premium.pe_cyb",
            "trade.risk_premium.pe_sh",
            "trade.risk_premium.pe_kczz", "trade.risk_premium.pe_csi500",
            "trade.risk_premium.pe_csi1000", "trade.risk_premium.pe_csi2000",
            "trade.risk_premium.pe_ndx", "trade.risk_premium.pe_spx",
            "trade.risk_premium.pe_hs300", "trade.risk_premium.pe_zzhl",
            "trade.risk_premium.pe_wind_a",
            "trade.risk_premium.pb_kc50", "trade.risk_premium.pb_cyb",
            "trade.risk_premium.pb_sh", "trade.risk_premium.pb_kczz",
            "trade.risk_premium.pb_csi500", "trade.risk_premium.pb_csi1000",
            "trade.risk_premium.pb_csi2000", "trade.risk_premium.pb_ndx",
            "trade.risk_premium.pb_spx", "trade.risk_premium.pb_hs300",
            "trade.risk_premium.pb_zzhl", "trade.risk_premium.pb_wind_a",
        }

    def test_collect_one_series_failure_keeps_others(self, monkeypatch):
        """单个序列失败：其余 29 个采集序列仍返回落库数据，监控各记各的。"""
        import requests

        def fake_get(url, params=None, **kw):
            p = dict(params or {})
            if p.get("code") == "881001.WI" and p.get("tab") == "dividend":
                raise RuntimeError("one series down")
            if url == trade_collector.FUNDDB_INDEX_VALUATION_API:
                return TestRiskPremiumCollector._fake_resp(
                    TestRiskPremiumCollector._index_payload(p["metric"]))
            return TestRiskPremiumCollector._fake_resp(
                TestRiskPremiumCollector._series_payload())

        monkeypatch.setattr(requests, "get", fake_get)
        mon = _FakeMonitor()
        df = trade_collector._collect_risk_premium(
            "2026-11-25", "2026-11-25", monitor=mon,
            collected_at="2026-11-26 23:00:00", retries=1, retry_interval=0,
        )
        assert len(df) == 29
        assert "wind_a_dividend" not in set(df["series_code"])
        failed = [r for r in mon.records if r["status"] == "failed"]
        assert len(failed) == 1
        assert failed[0]["interface_key"] == "trade.risk_premium.wind_a_dividend"

    def test_full_history_backfill_uses_all_years(self, monkeypatch):
        import requests

        seen = []

        class FakeResp:
            def raise_for_status(self):
                pass

            def json(self):
                return {"series": []}

        def fake_get(url, params=None, **kw):
            seen.append((url, dict(params or {})))
            return FakeResp()

        monkeypatch.setattr(requests, "get", fake_get)
        mon = _FakeMonitor()
        trade_collector._collect_risk_premium(
            "2007-01-01", "2026-12-18", monitor=mon,
            collected_at="2026-12-21 10:00:00", retries=1, retry_interval=0,
        )
        assert len(seen) == 30
        eb = [p for u, p in seen if u == trade_collector.FUNDDB_EQUITY_BOND_API]
        idx = [p for u, p in seen if u == trade_collector.FUNDDB_INDEX_VALUATION_API]
        assert eb and {p["years"] for p in eb} == {"-1"}
        assert len(idx) == 26 and {p["years2"] for p in idx} == {"10"}

    def test_collect_subset_series_only_requests_selected(self, monkeypatch):
        """series_codes 仅请求所选指标（PE + 权益溢价混选），监控只记所选序列。"""
        import requests

        calls = []

        def fake_get(url, params=None, **kw):
            p = dict(params or {})
            calls.append((url, p))
            if url == trade_collector.FUNDDB_INDEX_VALUATION_API:
                if p.get("metric") == "pe":
                    return TestRiskPremiumCollector._fake_resp(
                        TestRiskPremiumCollector._index_payload("pe"))
                return TestRiskPremiumCollector._fake_resp(
                    TestRiskPremiumCollector._index_payload(p["metric"]))
            return TestRiskPremiumCollector._fake_resp(
                TestRiskPremiumCollector._series_payload())

        monkeypatch.setattr(requests, "get", fake_get)
        mon = _FakeMonitor()
        df = trade_collector._collect_risk_premium(
            "2026-11-25", "2026-11-25", monitor=mon,
            collected_at="2026-11-26 23:00:00", retries=1, retry_interval=0,
            series_codes=["pe_kc50", "csi_dividend_yield"],
        )
        assert len(calls) == 2
        assert set(df["series_code"]) == {"pe_kc50", "csi_dividend_yield"}
        assert {r["interface_key"] for r in mon.records} == {
            "trade.risk_premium.pe_kc50", "trade.risk_premium.csi_dividend_yield"}

        # 只选派生项 csi_dividend：采集层不发任何请求（派生由任务层本地重算）
        calls.clear()
        mon2 = _FakeMonitor()
        df2 = trade_collector._collect_risk_premium(
            "2026-11-25", "2026-11-25", monitor=mon2,
            collected_at="2026-11-26 23:00:00", retries=1, retry_interval=0,
            series_codes=["csi_dividend"],
        )
        assert calls == [] and df2.empty and mon2.records == []

    def test_collect_unknown_series_rejected(self):
        with pytest.raises(ValueError, match="未知权益溢价/指数PE序列"):
            trade_collector._collect_risk_premium(
                "2026-11-25", "2026-11-25", monitor=_FakeMonitor(),
                collected_at="2026-11-26 23:00:00", series_codes=["not_a_code"],
            )

    def test_catalog_exposes_direct_source(self):
        codes = {it["code"] for it in trade_collector.catalog()}
        assert "risk_premium" in codes
        item = next(it for it in trade_collector.catalog() if it["code"] == "risk_premium")
        assert item["unit"] == "% / 倍"
        assert item["granularity"] == "交易日"
        assert "equity-bond" in item["iface"] and "index-valuation" in item["iface"]
        assert "权益溢价" in item["name"] and "指数估值" in item["name"]
        assert "35 指标" in item["name"]


class TestAShareMCCollector:
    """A股总市值不再独立采集：由交易计算从交易所概况生成并写入 a_share_mc 原始表。"""

    def test_exchange_to_a_share_mc(self):
        from market_data.collectors import trade as tc
        assert "a_share_mc" not in {it["code"] for it in tc.catalog()}
        assert "a_share_mc" not in tc.SOURCES_KEYS
        # 仅选 a_share_mc 时不会误回退采全部源
        assert tc.collect_trade(sources=["a_share_mc"], start_date="2026-12-22",
                                end_date="2026-12-22", retries=1) == {}

    def test_sync_a_share_mc_from_exchange(self, db_path):
        from market_data.processors.trade import sync_a_share_mc_from_exchange
        storage.upsert_trade_exchange(db_path, pd.DataFrame([
            {"trade_date": "2026-12-22", "sse_total_mv": 631535.17,
             "szse_total_mv": 35918072752474.43, "source": "exchange", "collected_at": "2026-12-22 18:00:00"},
            {"trade_date": "2026-12-21", "sse_total_mv": None,
             "szse_total_mv": 3.0e13, "source": "exchange", "collected_at": "2026-12-21 18:00:00"},
            {"trade_date": "2009-12-31", "sse_total_mv": 1.0, "szse_total_mv": 1.0e12},
        ]), "r1")
        # 保留库内已有的早年历史行（exchange 早年缺上交所总市值时不清除）
        storage.upsert_trade_a_share_mc(db_path, pd.DataFrame([
            {"trade_date": "2010-01-04", "sse_total_mv": 182783.4,
             "szse_total_mv": 5.93e12, "a_share_mc": 242083.4, "source": "old"}]), "old")
        n = sync_a_share_mc_from_exchange(db_path, None, run_id="r2")
        assert n == 1
        got = storage.read_trade_raw(db_path, "a_share_mc")
        by_day = {str(r["trade_date"]): r for _, r in got.iterrows()}
        assert set(by_day) == {"2010-01-04", "2026-12-22"}
        row = by_day["2026-12-22"]
        assert row["sse_total_mv"] == pytest.approx(631535.17)
        assert row["szse_total_mv"] == pytest.approx(35918072752474.43)
        assert row["a_share_mc"] == pytest.approx(990715.90, abs=0.01)
        assert by_day["2010-01-04"]["a_share_mc"] == pytest.approx(242083.4)
        # 指定日期只刷新该日；重复执行幂等
        assert sync_a_share_mc_from_exchange(db_path, ["2026-12-22"], run_id="r3") == 1
        assert sync_a_share_mc_from_exchange(db_path, ["2026-12-21"], run_id="r4") == 0

    def test_a_share_mc_storage_upsert(self, tmp_path):
        db = str(tmp_path / "t.db")
        from market_data.storage import read_trade_raw, upsert_trade_a_share_mc
        df = pd.DataFrame([{"trade_date": "2026-12-22", "sse_total_mv": 631535.17,
                            "szse_total_mv": 3.59e13, "a_share_mc": 990715.9}])
        assert upsert_trade_a_share_mc(db, df, "r1") == 1
        assert upsert_trade_a_share_mc(db, df, "r2") == 1  # 幂等
        got = read_trade_raw(db, "a_share_mc")
        assert len(got) == 1 and got.iloc[0]["a_share_mc"] == pytest.approx(990715.9)

    def test_sse_raw_json_by_product_code(self, monkeypatch):
        import requests
        from market_data.collectors import trade as tc

        class _Resp:
            def __init__(self, rows):
                self._rows = rows
            def raise_for_status(self):
                return None
            def json(self):
                return {"result": self._rows}

        # 新式：含 PRODUCT_CODE=17 股票合计行
        rows_new = [
            {"PRODUCT_CODE": "01", "TOTAL_VALUE": "100.0", "TRADE_AMT": "10.0"},
            {"PRODUCT_CODE": "17", "TOTAL_VALUE": "626901.11", "NEGO_VALUE": "566630.17",
             "TRADE_AMT": "5919.72", "TRADE_VOL": "395.86"},
        ]
        monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(rows_new))
        got = tc._fetch_sse_daily_raw("20261223")
        assert got["sse_total_mv"] == pytest.approx(626901.11)
        assert got["sse_float_mv"] == pytest.approx(566630.17)

        # 2021-12-27 早期格式：仅 01/02/03 分项，无 17 → 三项求和
        rows_old = [
            {"PRODUCT_CODE": "01", "TOTAL_VALUE": "460265.43", "TRADE_AMT": "3000.0"},
            {"PRODUCT_CODE": "02", "TOTAL_VALUE": "893.68", "TRADE_AMT": "50.0"},
            {"PRODUCT_CODE": "03", "TOTAL_VALUE": "54257.56", "TRADE_AMT": "1043.25"},
        ]
        monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(rows_old))
        got_old = tc._fetch_sse_daily_raw("20211227")
        assert got_old["sse_total_mv"] == pytest.approx(515416.67)
        assert got_old["sse_amount"] == pytest.approx(4093.25)

        # 窗口外返回空 result：返回 None，不抛异常
        monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp([]))
        assert tc._fetch_sse_daily_raw("20211008") is None

    def test_szse_raw_xlsx_nan_and_comma_safe(self, monkeypatch):
        import io
        import requests
        from market_data.collectors import trade as tc

        buf = io.BytesIO()
        pd.DataFrame([
            {"证券类别": " 股票", "数量(只)": 2553, "成交金额(元)": "568,794,612,066.88",
             "总市值(元)": "36,994,187,423,211.31", "流通市值(元)": float("nan")},
            {"证券类别": "主板A股", "数量(只)": 1474, "成交金额(元)": "370,422,135,493.91",
             "总市值(元)": "24,086,340,293,828.94", "流通市值(元)": float("nan")},
        ]).to_excel(buf, index=False)
        raw_bytes = buf.getvalue()

        class _Resp:
            content = raw_bytes
            def raise_for_status(self):
                return None

        monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp())
        got = tc._fetch_szse_summary_raw("20211008")
        assert got["szse_total_mv"] == pytest.approx(36994187423211.31)
        assert got["szse_amount"] == pytest.approx(568794612066.88)

        class _Html:
            content = b"<html>maintain</html>"
            def raise_for_status(self):
                return None

        monkeypatch.setattr(requests, "get", lambda *a, **k: _Html())
        assert tc._fetch_szse_summary_raw("20211004") is None

    def test_sse_old_product_type_12_parsing(self, monkeypatch):
        import requests
        from market_data.collectors import trade as tc

        class _Resp:
            def __init__(self, rows):
                self._rows = rows
            def raise_for_status(self):
                return None
            def json(self):
                return {"result": self._rows}

        # 2010 老格式：productType=1 主板A、2 B股、12 股票合计、37 科创板（2010 为空）
        rows_2010 = [
            {"productType": "1", "searchDate": "2010-01-04", "marketValue": "181929.37",
             "negotiableValue": "112925.39", "trdAmt": "1335.65", "trdVol": "1090502.73"},
            {"productType": "2", "searchDate": "2010-01-04", "marketValue": "854.04"},
            {"productType": "12", "searchDate": "2010-01-04", "marketValue": "182783.4",
             "negotiableValue": "113779.43", "trdAmt": "1339.25", "trdVol": "1096070.39"},
        ]
        monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(rows_2010))
        got = tc._fetch_sse_daily_raw("20100104")
        assert got["sse_total_mv"] == pytest.approx(182783.4)
        assert got["sse_amount"] == pytest.approx(1339.25)
        # 老接口 trdVol 单位为万股，入库统一换算为亿股（与新接口一致）
        assert got["sse_volume"] == pytest.approx(1096070.39 / 10000)

        # 非交易日空 marketValue 返回 None（两路均无数据）
        rows_empty = [{"productType": "12", "searchDate": "2021-10-01", "marketValue": ""}]
        monkeypatch.setattr(requests, "get", lambda *a, **k: _Resp(rows_empty))
        assert tc._fetch_sse_daily_raw("20211001") is None

    def test_collect_exchange_skips_pre_2010_days(self, monkeypatch):
        from market_data.collectors import trade as tc
        monkeypatch.setattr(tc, "trade_dates_between",
                            lambda s, e: ["2009-12-31", "2010-01-04", "2010-01-05"])
        sse_seen, szse_seen = [], []

        def fake_sse(ymd):
            sse_seen.append(ymd)
            return {"sse_amount": 1339.25, "sse_volume": 1096070.0,
                    "sse_float_mv": 113779.43, "sse_total_mv": 182783.4}

        def fake_szse(ymd):
            szse_seen.append(ymd)
            return {"szse_amount": 8.2e10, "szse_float_mv": 3.6e12,
                    "szse_total_mv": 5.93e12}

        monkeypatch.setattr(tc, "_fetch_sse_daily_raw", fake_sse)
        monkeypatch.setattr(tc, "_fetch_szse_summary_raw", fake_szse)
        out = tc.collect_trade(sources=["exchange"], start_date="2009-12-31",
                               end_date="2010-01-05", retries=1)
        assert sorted(sse_seen) == ["20100104", "20100105"]
        assert sorted(szse_seen) == ["20100104", "20100105"]
        assert list(out["exchange"]["trade_date"]) == ["2010-01-04", "2010-01-05"]
        assert "a_share_mc" not in out


    def test_akshare_fallback_parsers(self, monkeypatch):
        """备用源解析：akshare 上交所长表按「单日情况」取值、深交所 xlsx 取「股票」行（元）。"""
        from market_data.collectors import trade as tc

        def fake_resolve(name):
            if name == "stock_sse_deal_daily":
                return lambda date: pd.DataFrame([
                    {"单日情况": "挂牌数", "股票": 2500.0},
                    {"单日情况": "市价总值", "股票": 623373.42},
                    {"单日情况": "流通市值", "股票": 563457.39},
                    {"单日情况": "成交金额", "股票": 5570.6},
                    {"单日情况": "成交量", "股票": 386.86},
                ])
            if name == "stock_szse_summary":
                return lambda date: pd.DataFrame([
                    {"证券类别": " 股票 ", "数量": 2910, "成交金额": 659121898224.9,
                     "总市值": 35451196872286.58, "流通市值": 29999999999999.0},
                    {"证券类别": "主板A股", "数量": 1500, "成交金额": 1.0,
                     "总市值": 2.0, "流通市值": 3.0},
                ])
            raise AssertionError(name)

        monkeypatch.setattr(tc.ak_compat, "resolve", fake_resolve)
        sse = tc._fetch_sse_daily_ak("20261225")
        assert sse == {
            "sse_amount": pytest.approx(5570.6),
            "sse_volume": pytest.approx(386.86),
            "sse_float_mv": pytest.approx(563457.39),
            "sse_total_mv": pytest.approx(623373.42),
        }
        szse = tc._fetch_szse_summary_ak("20261225")
        assert szse["szse_amount"] == pytest.approx(659121898224.9)
        assert szse["szse_total_mv"] == pytest.approx(35451196872286.58)
        assert szse["szse_float_mv"] == pytest.approx(29999999999999.0)

    def test_exchange_uses_akshare_fallback_when_direct_unreachable(self, monkeypatch, db_path):
        """官方直连网络不可达（Errno 101）时自动回退 akshare 封装备用源并落库完整沪深数据。"""
        from market_data.collectors import trade as tc

        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-25"])

        def boom(*a, **k):
            raise ConnectionError(
                "HTTPSConnectionPool(host='www.szse.cn', port=443): "
                "[Errno 101] Network is unreachable")

        monkeypatch.setattr(tc, "_fetch_sse_daily_raw", boom)
        monkeypatch.setattr(tc, "_fetch_szse_summary_raw", boom)
        monkeypatch.setattr(tc, "_fetch_sse_daily_ak", lambda ymd: {
            "sse_amount": 5570.6, "sse_volume": 386.86,
            "sse_float_mv": 563457.39, "sse_total_mv": 623373.42})
        monkeypatch.setattr(tc, "_fetch_szse_summary_ak", lambda ymd: {
            "szse_amount": 659121898224.9, "szse_float_mv": 29999999999999.0,
            "szse_total_mv": 35451196872286.58})
        mon = _FakeMonitor()
        raw = tc.collect_trade(
            sources=["exchange"], start_date="2026-12-25", end_date="2026-12-25",
            retries=1, retry_interval=0, monitor=mon, db_path=db_path)
        ex = raw["exchange"].iloc[0]
        assert ex["trade_date"] == "2026-12-25"
        assert ex["source"] == tc.SOURCE_EXCHANGE_AK
        assert ex["sse_amount"] == pytest.approx(5570.6)
        assert ex["szse_amount"] == pytest.approx(659121898224.9)
        assert ex["szse_total_mv"] == pytest.approx(35451196872286.58)
        assert ex["szse_float_mv"] == pytest.approx(29999999999999.0)
        ok = [r for r in mon.records if r.get("status") == "success"]
        assert len(ok) == 2
        assert all(r["params"].get("fallback") == "akshare" for r in ok)
        assert not [r for r in mon.records if r.get("status") == "failed"]

    def test_exchange_fallback_failure_combines_errors(self, monkeypatch):
        """主源与备用源均失败时保留两侧原因，且不改写为成功。"""
        from market_data.collectors import trade as tc

        def boom(*a, **k):
            raise ConnectionError("official network unreachable")

        def bak_boom(*a, **k):
            raise RuntimeError("akshare timeout")

        data, err, used, used_bk = tc._fetch_exchange_with_fallback(
            "20261225", boom, bak_boom, retries=1, retry_interval=0)
        assert data is None and used_bk is False and used == 2
        msg = str(err)
        assert "官方直连失败" in msg and "official network unreachable" in msg
        assert "备用 akshare 封装失败" in msg and "akshare timeout" in msg

        # 主源正常返回空（非交易日/空表）时，备用源异常不升级为失败
        data2, err2, _, _ = tc._fetch_exchange_with_fallback(
            "20261225", lambda ymd: None, bak_boom, retries=1, retry_interval=0)
        assert data2 is None and err2 is None


    def test_exchange_failure_sets_cooldown_and_skips_followup(self, monkeypatch, db_path):
        """深交所主/备源均失败后写入冷却：冷却期内后续采集直接跳过深交所，不再撞击也不重复记失败。"""
        from market_data.collectors import trade as tc
        storage.init_schema(db_path)
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-25"])
        monkeypatch.setattr(tc, "_fetch_sse_daily_raw", lambda ymd: {
            "sse_amount": 5570.6, "sse_volume": 386.86,
            "sse_float_mv": 563457.39, "sse_total_mv": 623373.42})
        calls = {"primary": 0, "backup": 0}

        def boom(*a, **k):
            calls["primary"] += 1
            raise ConnectionError("[Errno 101] Network is unreachable")

        def bak_boom(*a, **k):
            calls["backup"] += 1
            raise RuntimeError("akshare blocked")

        monkeypatch.setattr(tc, "_fetch_szse_summary_raw", boom)
        monkeypatch.setattr(tc, "_fetch_szse_summary_ak", bak_boom)
        mon = _FakeMonitor()
        raw = tc.collect_trade(
            sources=["exchange"], start_date="2026-12-25", end_date="2026-12-25",
            retries=1, retry_interval=0, monitor=mon, db_path=db_path)
        ex = raw["exchange"].iloc[0]
        assert ex["sse_amount"] == pytest.approx(5570.6)
        assert ex.get("szse_amount") is None
        assert calls == {"primary": 1, "backup": 1}
        key = tc.EXCHANGE_COOLDOWN_META_KEYS["szse"]
        until = int(float(storage.get_meta(db_path, key)))
        assert until > int(time.time()) + tc.EXCHANGE_FAIL_COOLDOWN_SECONDS - 60
        failed = [r for r in mon.records
                  if r.get("interface_key") == "trade.szse_summary" and r.get("status") == "failed"]
        assert len(failed) == 1

        # 冷却期内再次采集：深交所不发任何请求、不再记失败；上交所仍正常采集
        mon2 = _FakeMonitor()
        raw2 = tc.collect_trade(
            sources=["exchange"], start_date="2026-12-25", end_date="2026-12-25",
            retries=1, retry_interval=0, monitor=mon2, db_path=db_path)
        assert calls == {"primary": 1, "backup": 1}
        assert raw2["exchange"].iloc[0]["sse_amount"] == pytest.approx(5570.6)
        assert not [r for r in mon2.records if r.get("interface_key") == "trade.szse_summary"]
        assert [r for r in mon2.records if r.get("interface_key") == "trade.sse_deal_daily"
                and r.get("status") == "success"]

    def test_exchange_sse_cooldown_requires_manual_recovery(self, monkeypatch, db_path):
        """上交所冷却不会到点自动恢复：参考时间已过仍跳过；手动恢复后才重新请求，成功不新增冷却。"""
        from market_data.collectors import trade as tc
        storage.init_schema(db_path)
        key = tc.EXCHANGE_COOLDOWN_META_KEYS["sse"]
        storage.set_meta(db_path, key, str(int(time.time()) - 5))
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-25"])
        sse_called = []
        monkeypatch.setattr(tc, "_fetch_sse_daily_raw", lambda ymd: (
            sse_called.append(ymd) or {
                "sse_amount": 5570.6, "sse_volume": 386.86,
                "sse_float_mv": 563457.39, "sse_total_mv": 623373.42}))
        monkeypatch.setattr(tc, "_fetch_szse_summary_raw", lambda ymd: {
            "szse_amount": 659121898224.9, "szse_float_mv": 29999999999999.0,
            "szse_total_mv": 35451196872286.58})
        monkeypatch.setattr(tc, "_fetch_szse_summary_ak",
                            lambda ymd: (_ for _ in ()).throw(AssertionError("不应调用备用源")))

        # 参考时间早已过期，但未手动恢复：上交所仍被跳过，深交所不受影响
        raw = tc.collect_trade(
            sources=["exchange"], start_date="2026-12-25", end_date="2026-12-25",
            retries=1, retry_interval=0, db_path=db_path)
        assert sse_called == []
        assert raw["exchange"].iloc[0].get("sse_amount") is None
        assert raw["exchange"].iloc[0]["szse_amount"] == pytest.approx(659121898224.9)
        st = {x["market"]: x for x in tc.exchange_cooldown_status(db_path)}
        assert st["sse"]["active"] is True and st["sse"]["manual_recovery"] is True
        assert st["sse"]["auto_recovery"] is False
        assert st["szse"]["active"] is False

        # 手动恢复后重新请求并成功
        assert tc.reset_exchange_cooldown(db_path, "sse") == ["sse"]
        assert tc.exchange_cooldown_status(db_path)[0]["active"] is False
        sse_called.clear()
        raw2 = tc.collect_trade(
            sources=["exchange"], start_date="2026-12-25", end_date="2026-12-25",
            retries=1, retry_interval=0, db_path=db_path)
        assert sse_called == ["20261225"]
        assert raw2["exchange"].iloc[0]["sse_amount"] == pytest.approx(5570.6)
        # 成功后不重新写入冷却
        assert storage.get_meta(db_path, key) == ""
        assert tc.exchange_cooldown_status(db_path)[0]["active"] is False

    def test_exchange_szse_cooldown_auto_recovers_without_resuming_skipped(self, monkeypatch, db_path):
        """深交所冷却到期自动恢复后续请求，但不自动重跑/补采冷却期间跳过的日期。"""
        from market_data.collectors import trade as tc
        storage.init_schema(db_path)
        key = tc.EXCHANGE_COOLDOWN_META_KEYS["szse"]
        storage.set_meta(db_path, key, str(int(time.time()) + 600))
        all_days = ("2026-12-24", "2026-12-25")
        monkeypatch.setattr(tc, "trade_dates_between",
                            lambda s, e: [d for d in all_days if s <= d <= e])
        monkeypatch.setattr(tc, "_fetch_sse_daily_raw", lambda ymd: {
            "sse_amount": 5570.6, "sse_volume": 386.86,
            "sse_float_mv": 563457.39, "sse_total_mv": 623373.42})
        called = []
        monkeypatch.setattr(tc, "_fetch_szse_summary_raw", lambda ymd: (
            called.append(ymd) or {
                "szse_amount": 659121898224.9, "szse_float_mv": 29999999999999.0,
                "szse_total_mv": 35451196872286.58}))
        monkeypatch.setattr(tc, "_fetch_szse_summary_ak",
                            lambda ymd: (_ for _ in ()).throw(AssertionError("不应调用备用源")))

        # 冷却期内：深交所跳过，不请求、不记失败，仅落上交所
        mon = _FakeMonitor()
        raw = tc.collect_trade(
            sources=["exchange"], start_date="2026-12-24", end_date="2026-12-24",
            retries=1, retry_interval=0, monitor=mon, db_path=db_path)
        assert called == []
        assert raw["exchange"].iloc[0].get("szse_amount") is None
        assert raw["exchange"].iloc[0]["sse_amount"] == pytest.approx(5570.6)
        assert not [r for r in mon.records if r.get("interface_key") == "trade.szse_summary"]

        # 模拟时间过去：冷却到期后状态自动失效（只读查询，不产生任何请求/任务）
        storage.set_meta(db_path, key, str(int(time.time()) - 5))
        st = {x["market"]: x for x in tc.exchange_cooldown_status(db_path)}
        assert st["szse"]["active"] is False and st["szse"]["expired"] is True
        assert st["szse"]["auto_recovery"] is True and st["szse"]["manual_recovery"] is False
        assert called == []

        # 新的采集任务只采集自身请求的 12-25，不会自动补跑 12-24；到期标记清空
        raw2 = tc.collect_trade(
            sources=["exchange"], start_date="2026-12-25", end_date="2026-12-25",
            retries=1, retry_interval=0, db_path=db_path)
        assert called == ["20261225"]
        assert raw2["exchange"].iloc[0]["szse_amount"] == pytest.approx(659121898224.9)
        assert storage.get_meta(db_path, key) == ""
        assert tc.exchange_cooldown_status(db_path)[1]["active"] is False

    def test_exchange_cooldown_status_and_reset_all(self, db_path):
        """冷却状态查询与手动恢复：all 清除两市场；重复恢复返回空列表。"""
        from market_data.collectors import trade as tc
        storage.init_schema(db_path)
        assert [x["active"] for x in tc.exchange_cooldown_status(db_path)] == [False, False]
        for m in ("sse", "szse"):
            storage.set_meta(db_path, tc.EXCHANGE_COOLDOWN_META_KEYS[m], str(int(time.time()) + 600))
        st = {x["market"]: x for x in tc.exchange_cooldown_status(db_path)}
        assert st["sse"]["active"] and st["szse"]["active"] and st["sse"]["name"] == "上交所"
        assert st["sse"]["manual_recovery"] is True and st["sse"]["auto_recovery"] is False
        assert st["szse"]["auto_recovery"] is True and st["szse"]["manual_recovery"] is False
        assert st["szse"]["until_text"] and st["szse"]["expired"] is False
        assert tc.reset_exchange_cooldown(db_path, "all") == ["sse", "szse"]
        assert tc.reset_exchange_cooldown(db_path, None) == []
        assert [x["active"] for x in tc.exchange_cooldown_status(db_path)] == [False, False]

    def test_exchange_cooldown_survives_restart_via_meta(self, monkeypatch, db_path):
        """冷却状态存 meta：新进程（重新调用函数）仍读取冷却并跳过。"""
        from market_data.collectors import trade as tc
        storage.init_schema(db_path)
        until = int(time.time()) + 1800
        storage.set_meta(db_path, tc.EXCHANGE_COOLDOWN_META_KEYS["szse"], str(until))
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-25"])
        monkeypatch.setattr(tc, "_fetch_sse_daily_raw", lambda ymd: {
            "sse_amount": 5570.6, "sse_volume": 386.86,
            "sse_float_mv": 563457.39, "sse_total_mv": 623373.42})
        monkeypatch.setattr(tc, "_fetch_szse_summary_raw",
                            lambda ymd: (_ for _ in ()).throw(AssertionError("冷却期不应请求深交所")))
        monkeypatch.setattr(tc, "_fetch_szse_summary_ak",
                            lambda ymd: (_ for _ in ()).throw(AssertionError("冷却期不应请求深交所备用源")))
        raw = tc.collect_trade(
            sources=["exchange"], start_date="2026-12-25", end_date="2026-12-25",
            retries=1, retry_interval=0, db_path=db_path)
        assert raw["exchange"].iloc[0].get("szse_amount") is None
        assert raw["exchange"].iloc[0]["sse_amount"] == pytest.approx(5570.6)


class TestTradeCharts:
    def test_build_three_charts(self):
        df = pd.DataFrame([{
            "trade_date": "2026-11-24", "total_amount": 14000.0, "concentration5": 47.5,
            "margin_balance": 21290.0, "margin_ratio": 247.0, "up_count": 1951,
            "down_count": 3498, "debt_investors": 1968001.0,
            "active_investors": 540230.0,
        }])
        charts = build_trade_charts(df)
        # 风险溢价率已迁至「估值」维度，国债收益率已迁至「债券」维度
        assert [c["id"] for c in charts] == [
            "trade_market", "trade_margin", "trade_margin_flow", "trade_margin_aux",
            "trade_turnover", "trade_financing_pct"]
        # _chart 会过滤无数据的序列：图1 四序列中成交额/集中度/涨跌家数均有值
        assert {s["name"] for s in charts[0]["series"]} == {
            "全A成交额", "成交集中度(前5%)", "上涨家数", "下跌家数"}
        # 图2 仅有值的三序列保留（维持担保比例/两融余额/参与交易投资者数）；
        # 融资保证金比例、融资余额占流通市值比已拆至图4，本样本无这两列数据时序列为空
        assert {s["name"] for s in charts[1]["series"]} == {
            "平均维持担保比例", "两融余额", "参与交易投资者数"}
        assert charts[3]["id"] == "trade_margin_aux" and charts[3]["series"] == []
        # 图3 只有单日样本：没有前值可比，增量序列为空被 _chart 过滤，整图无序列
        assert charts[2]["series"] == []
        investors = next(s for s in charts[1]["series"] if s["name"] == "参与交易投资者数")
        assert investors["data"] == [["2026-11-24", 54.02]]
        # 成交额从亿元换算为万亿元并保留两位小数：14000 亿元 -> 1.4 万亿元。
        assert charts[0]["series"][0]["data"] == [["2026-11-24", 1.4]]
        assert charts[0]["layout"] == "trade_market_split"

    def test_empty_df(self):
        charts = build_trade_charts(pd.DataFrame())
        assert len(charts) == 6 and all(c["series"] == [] for c in charts)


def test_indicator_codes():
    assert set(INDICATORS) == {
        "TOTAL_AMOUNT", "CONCENTRATION5", "MARGIN_RATIO", "MARGIN_FINANCING_RATIO",
        "MARGIN_BALANCE", "FINANCING_BALANCE", "SECURITIES_BALANCE",
        "FINANCING_TO_FLOAT_MV", "FINANCING_BUY_PCT", "ACTIVE_INVESTORS",
        "RISK_PREMIUM", "TURNOVER_RATE",
        "CN_BOND_1Y", "CN_BOND_2Y", "CN_BOND_5Y", "CN_BOND_10Y", "CN_BOND_30Y",
        "US_BOND_1Y", "US_BOND_2Y", "US_BOND_5Y", "US_BOND_10Y", "US_BOND_30Y",
    }


class TestBondYield:
    """日交易 · 国债收益率：中/美各 1·2·5·10·30 年，采集直取、计算透传、看板双轴。"""

    @staticmethod
    def _bond_row(**kw):
        base = {"trade_date": "2026-12-01", "cn_1y": 1.1713, "cn_2y": 1.2035,
                "cn_5y": 1.3075, "cn_10y": 1.5626, "cn_30y": 2.0471,
                "us_1y": 4.7003, "us_2y": 4.6234, "us_5y": 4.89,
                "us_10y": 5.06, "us_30y": 5.41}
        base.update(kw)
        return base

    def test_indicators_group_and_unit(self):
        for code in ("CN_BOND_1Y", "CN_BOND_2Y", "CN_BOND_5Y", "CN_BOND_10Y", "CN_BOND_30Y",
                     "US_BOND_1Y", "US_BOND_2Y", "US_BOND_5Y", "US_BOND_10Y", "US_BOND_30Y"):
            meta = INDICATORS[code]
            assert meta["group"] == "C"
            assert meta["unit"] == "%"
            assert "国债收益率" in meta["name"]

    def test_compute_trade_passes_through_yields(self):
        rec = compute_trade(None, None, None, None, "2026-12-01",
                            bond_row=self._bond_row())
        assert rec["cn_1y"] == pytest.approx(1.1713)
        assert rec["cn_2y"] == pytest.approx(1.2035)
        assert rec["cn_30y"] == pytest.approx(2.0471)
        assert rec["us_1y"] == pytest.approx(4.7003)
        assert rec["us_2y"] == pytest.approx(4.6234)
        assert rec["us_30y"] == pytest.approx(5.41)
        assert "bond_yield" in rec["source_set"]

    def test_missing_bond_row_leaves_columns_none(self):
        rec = compute_trade(None, None, None, None, "2026-12-01")
        for col in ("cn_1y", "cn_2y", "cn_5y", "cn_10y", "cn_30y",
                    "us_1y", "us_2y", "us_5y", "us_10y", "us_30y"):
            assert rec[col] is None
        assert "bond_yield" not in rec["source_set"]

    def test_partial_yields_keep_none(self):
        """源缺某期限时该列留空，不用其它期限填充（不做跨期限/跨日插值）。"""
        rec = compute_trade(None, None, None, None, "2026-11-26",
                            bond_row=self._bond_row(us_1y=4.5723,
                                                    us_5y=None, us_10y=None, us_30y=None))
        assert rec["us_1y"] == pytest.approx(4.5723)
        assert rec["us_5y"] is None and rec["us_10y"] is None and rec["us_30y"] is None
        assert rec["cn_10y"] == pytest.approx(1.5626)

    def test_raw_roundtrip_and_recompute_fills_wide_table(self, base, config, db_path):
        df = pd.DataFrame([
            self._bond_row(),
            self._bond_row(trade_date="2026-12-02", cn_1y=1.18, us_10y=5.10),
        ])
        written = storage.upsert_trade_bond_yield(db_path, df, "rid")
        assert written == 2

        raw = storage.read_trade_raw(db_path, "bond_yield", "2026-12-01", "2026-12-02")
        assert len(raw) == 2
        assert set(raw["trade_date"]) == {"2026-12-01", "2026-12-02"}

        recompute_trade(db_path, config=config, full=False)
        wide = storage.read_trade(db_path, "2026-12-01", "2026-12-02")
        row = wide[wide["trade_date"] == "2026-12-01"].iloc[0]
        assert row["cn_1y"] == pytest.approx(1.1713)
        assert row["us_30y"] == pytest.approx(5.41)

    def test_recompute_is_idempotent_for_yields(self, base, config, db_path):
        df = pd.DataFrame([self._bond_row()])
        storage.upsert_trade_bond_yield(db_path, df, "rid")
        recompute_trade(db_path, config=config, full=False)
        first = storage.read_trade(db_path, "2026-12-01", "2026-12-01")["cn_10y"].iloc[0]
        recompute_trade(db_path, config=config, full=False)
        second = storage.read_trade(db_path, "2026-12-01", "2026-12-01")["cn_10y"].iloc[0]
        assert first == second == pytest.approx(1.5626)

    def test_bond_yield_is_immutable_raw_table(self):
        assert "trade_bond_yield_raw" in storage.IMMUTABLE_RAW_TABLES

    def test_upsert_bond_yield_keeps_existing_when_new_value_null(self, db_path):
        """单源本次缺值（NULL）不得覆盖已有历史值；有新值时才覆盖。"""
        storage.upsert_trade_bond_yield(db_path, pd.DataFrame([
            {"trade_date": "2026-12-01", "cn_1y": 1.17, "cn_5y": 1.31,
             "cn_10y": 1.56, "cn_30y": 2.05, "us_1y": 4.70, "us_5y": 4.89,
             "us_10y": 5.06, "us_30y": 5.41},
        ]), "r1")
        # 模拟中债长区间静默空返：cn 四列全 None，美债有值
        storage.upsert_trade_bond_yield(db_path, pd.DataFrame([
            {"trade_date": "2026-12-01", "cn_1y": None, "cn_5y": None,
             "cn_10y": None, "cn_30y": None, "us_1y": 4.72, "us_5y": 4.90,
             "us_10y": 5.08, "us_30y": 5.43},
        ]), "r2")
        row = storage.read_trade_raw(db_path, "bond_yield", "2026-12-01", "2026-12-01").iloc[0]
        assert row["cn_1y"] == pytest.approx(1.17)
        assert row["cn_5y"] == pytest.approx(1.31)
        assert row["cn_10y"] == pytest.approx(1.56)
        assert row["cn_30y"] == pytest.approx(2.05)
        assert row["us_10y"] == pytest.approx(5.08)
        assert row["run_id"] == "r2"
        # 有新值时正常覆盖
        storage.upsert_trade_bond_yield(db_path, pd.DataFrame([
            {"trade_date": "2026-12-01", "cn_1y": 1.20, "cn_5y": 1.35,
             "cn_10y": 1.60, "cn_30y": 2.10, "us_1y": None, "us_5y": None,
             "us_10y": None, "us_30y": None},
        ]), "r3")
        row = storage.read_trade_raw(db_path, "bond_yield", "2026-12-01", "2026-12-01").iloc[0]
        assert row["cn_10y"] == pytest.approx(1.60)
        assert row["us_10y"] == pytest.approx(5.08)

    @staticmethod
    def _fake_ak(monkeypatch, *, china_empty=False, max_span=365):
        """构造假 akshare：中债跨度超过 max_span 天即静默返回空，模拟上游真实行为。"""
        import types
        from datetime import date, timedelta
        calls = []

        def _days(s, e):
            d = date(int(s[:4]), int(s[4:6]), int(s[6:8]))
            end = date(int(e[:4]), int(e[4:6]), int(e[6:8]))
            while d <= end:
                if d.weekday() < 5:
                    yield d
                d += timedelta(days=1)

        def bond_china_yield(start_date, end_date):
            calls.append((start_date, end_date))
            s = date(int(start_date[:4]), int(start_date[4:6]), int(start_date[6:8]))
            e = date(int(end_date[:4]), int(end_date[4:6]), int(end_date[6:8]))
            if china_empty or (e - s).days > max_span:
                return pd.DataFrame()
            rows = []
            for d in _days(start_date, end_date):
                day = d.strftime("%Y-%m-%d")
                # 真实接口同一天返回多条曲线（国开债排在国债之后）：去重必须按「曲线 + 日期」
                rows.append({"曲线名称": "中债国债收益率曲线", "日期": day,
                             "1年": 1.1, "5年": 1.3, "10年": 1.5, "30年": 2.0})
                rows.append({"曲线名称": "中债国开债收益率曲线", "日期": day,
                             "1年": 1.4, "5年": 1.7, "10年": 1.9, "30年": 2.3})
            return pd.DataFrame(rows)

        def bond_zh_us_yield_em(start_date):
            start = "2023-01-01"
            rows = [{"日期": d.strftime("%Y-%m-%d"),
                     "中国国债收益率2年": 1.2,
                     "美国国债收益率2年": 3.9, "美国国债收益率5年": 4.1,
                     "美国国债收益率10年": 4.3, "美国国债收益率30年": 4.5}
                    for d in _days(start.replace("-", ""), "20261222")]
            return pd.DataFrame(rows)

        def bond_gb_us_sina(symbol):
            rows = [{"date": d.strftime("%Y-%m-%d"), "close": 4.0}
                    for d in _days("20230101", "20261222")]
            return pd.DataFrame(rows)

        fake = types.SimpleNamespace(
            bond_china_yield=bond_china_yield,
            bond_zh_us_yield_em=bond_zh_us_yield_em,
            bond_gb_us_sina=bond_gb_us_sina,
        )
        monkeypatch.setitem(sys.modules, "akshare", fake)
        return calls

    def test_collect_bond_china_long_range_is_chunked(self, monkeypatch):
        """长区间（>1 年）按 ≤360 天分段采集中债，避免上游静默返回空。"""
        calls = self._fake_ak(monkeypatch)
        out = trade_collector._collect_bond_yield(
            "2023-01-03", "2026-12-22", monitor=None, collected_at="2026-12-22 18:00:00",
            retries=1, retry_interval=0)
        assert len(calls) >= 4
        assert all(
            (pd.Timestamp(e) - pd.Timestamp(s)).days < trade_collector.BOND_CHINA_MAX_SPAN_DAYS
            for s, e in calls
        ), calls
        # 首尾均覆盖到，中国国债 10 年期逐年有值（不再被长区间空返清空）
        assert out["trade_date"].min() == "2023-01-03"
        assert out["trade_date"].max() == "2026-12-22"
        assert out["cn_10y"].notna().sum() > 900
        assert out["us_10y"].notna().sum() > 900
        assert out.loc[out["trade_date"] == "2023-01-03", "cn_10y"].iloc[0] == pytest.approx(1.5)
        # 2 年期：中国 2 年与美国 2 年均来自东财中美国债收益率接口
        assert out["cn_2y"].notna().sum() > 900
        assert out["us_2y"].notna().sum() > 900
        first = out[out["trade_date"] == "2023-01-03"].iloc[0]
        assert first["cn_2y"] == pytest.approx(1.2) and first["us_2y"] == pytest.approx(3.9)

    def test_collect_bond_china_empty_is_reported_as_partial_error(self, monkeypatch):
        """中国源空返时不再静默：监控 partial_errors / error 显式记录，美债数据仍正常。"""
        self._fake_ak(monkeypatch, china_empty=True)
        monitor = _FakeMonitor()
        out = trade_collector._collect_bond_yield(
            "2026-12-21", "2026-12-22", monitor=monitor, collected_at="2026-12-22 18:00:00",
            retries=1, retry_interval=0)
        assert not out.empty and out["us_10y"].notna().all()
        assert out["cn_10y"].isna().all()
        rec = monitor.records[0]
        assert rec["status"] == "success"
        assert rec["params"]["partial_errors"], rec["params"]
        assert any("中国国债收益率" in e for e in rec["params"]["partial_errors"])
        assert "中国国债收益率" in rec["error"]

    def test_bond_charts_china_us_separate_single_axis(self):
        df = pd.DataFrame([
            {"trade_date": "2026-11-30", "cn_1y": 1.17, "cn_5y": 1.31, "cn_10y": 1.58,
             "cn_30y": 2.07, "us_1y": 4.64, "us_5y": 4.76, "us_10y": 4.93, "us_30y": 5.31},
            {"trade_date": "2026-12-01", "cn_1y": 1.18, "cn_5y": 1.32, "cn_10y": 1.56,
             "cn_30y": 2.05, "us_1y": 4.70, "us_5y": 4.89, "us_10y": 5.06, "us_30y": 5.41},
        ])
        trade = build_trade_charts(df, months=0)
        assert [c["id"] for c in trade] == [
            "trade_market", "trade_margin", "trade_margin_flow", "trade_margin_aux",
            "trade_turnover", "trade_financing_pct"]
        charts = build_bond_charts(df, months=0)
        assert [c["id"] for c in charts] == [
            "trade_bond_cn", "trade_bond_us", "trade_bond_spread", "trade_bond_us_spread"]
        assert [c["title"] for c in charts] == [
            "中国国债收益率曲线", "美国国债收益率曲线", "中美国债利差（美 − 中）",
            "图4：美国国债 10Y−2Y 利差"]
        assert all(c["layout"] == "trade_bond_yield" for c in charts)
        assert [a["name"] for a in charts[0]["y_axes"]] == ["中国国债 (%)"]
        assert [a["name"] for a in charts[1]["y_axes"]] == ["美国国债 (%)"]
        assert [a["name"] for a in charts[2]["y_axes"]] == ["中美利差 (%)"]
        cn = {s["name"]: s for s in charts[0]["series"]}
        us = {s["name"]: s for s in charts[1]["series"]}
        spread = {s["name"]: s for s in charts[2]["series"]}
        assert set(cn) == {"中国国债1年", "中国国债5年", "中国国债10年", "中国国债30年"}
        assert set(us) == {"美国国债1年", "美国国债5年", "美国国债10年", "美国国债30年"}
        assert set(spread) == {"中美利差1年", "中美利差5年", "中美利差10年", "中美利差30年"}
        # 三个图各自单轴（y_axis_index 恒为 0）
        assert all(s["y_axis_index"] == 0
                   for c in charts for s in c["series"])
        assert cn["中国国债10年"]["data"] == [
            ["2026-11-30", 1.58], ["2026-12-01", 1.56]]
        assert us["美国国债30年"]["data"] == [
            ["2026-11-30", 5.31], ["2026-12-01", 5.41]]
        # 利差图（第三张）：美 − 中，带 term / 固定期限色 / tooltip 分项
        s10 = spread["中美利差10年"]
        assert s10["term"] == "10y" and s10["color"] == "#ea8c28"
        assert s10["data"] == [
            ["2026-11-30", 3.35], ["2026-12-01", 3.5]]
        assert s10["parts"] == [
            ["2026-11-30", 4.93, 1.58], ["2026-12-01", 5.06, 1.56]]
        assert spread["中美利差1年"]["data"] == [
            ["2026-11-30", 3.47], ["2026-12-01", 3.52]]
        assert spread["中美利差30年"]["term"] == "30y"
        assert spread["中美利差30年"]["data"] == [
            ["2026-11-30", 3.24], ["2026-12-01", 3.36]]
        # 空数据仍返回四张空图
        empty = build_bond_charts(pd.DataFrame(), months=0)
        assert [c["id"] for c in empty] == [
            "trade_bond_cn", "trade_bond_us", "trade_bond_spread", "trade_bond_us_spread"]
        assert all(c["series"] == [] for c in empty)

    def test_bond_spread_missing_side_day_is_gap(self):
        """利差任一边缺值该日留空不插值；负值（倒挂）按原值返回。"""
        df = pd.DataFrame([
            {"trade_date": "2026-11-30", "cn_10y": 1.50, "us_10y": 1.40},
            {"trade_date": "2026-12-01", "cn_10y": None, "us_10y": 4.80},
            {"trade_date": "2026-12-02", "cn_10y": 1.55, "us_10y": None},
            {"trade_date": "2026-12-03", "cn_10y": 1.52, "us_10y": 4.84},
        ])
        charts = build_bond_charts(df, months=0)
        assert [c["id"] for c in charts] == [
            "trade_bond_cn", "trade_bond_us", "trade_bond_spread", "trade_bond_us_spread"]
        spread = {s["name"]: s for s in charts[2]["series"]}
        s10 = spread["中美利差10年"]
        assert s10["data"] == [["2026-11-30", -0.1], ["2026-12-03", 3.32]]
        assert s10["parts"] == [
            ["2026-11-30", 1.4, 1.5], ["2026-12-03", 4.84, 1.52]]


    def test_two_year_yields_roundtrip_into_wide_table(self, base, config, db_path):
        storage.upsert_trade_bond_yield(db_path, pd.DataFrame([{
            "trade_date": "2026-12-01", "cn_2y": 1.2035, "us_2y": 4.6234,
            "cn_10y": 1.5626, "us_10y": 5.06, "source": "test", "collected_at": "now",
        }]), "rid")
        raw = storage.read_trade_raw(db_path, "bond_yield", "2026-12-01", "2026-12-01").iloc[0]
        assert raw["cn_2y"] == pytest.approx(1.2035) and raw["us_2y"] == pytest.approx(4.6234)
        recompute_trade(db_path, config=config, full=False)
        wide = storage.read_trade(db_path, "2026-12-01", "2026-12-01").iloc[0]
        assert wide["cn_2y"] == pytest.approx(1.2035) and wide["us_2y"] == pytest.approx(4.6234)
        # 单源缺值（None）不覆盖已有 2 年值
        storage.upsert_trade_bond_yield(db_path, pd.DataFrame([{
            "trade_date": "2026-12-01", "cn_2y": None, "us_2y": None,
            "source": "test", "collected_at": "now2",
        }]), "rid2")
        raw = storage.read_trade_raw(db_path, "bond_yield", "2026-12-01", "2026-12-01").iloc[0]
        assert raw["cn_2y"] == pytest.approx(1.2035) and raw["us_2y"] == pytest.approx(4.6234)

    def test_bond_us_10y_2y_spread_chart(self):
        """图4 美债 10Y−2Y 利差：us_10y − us_2y，任一边缺值留空，负值（倒挂）保留原值。"""
        df = pd.DataFrame([
            {"trade_date": "2026-11-30", "us_2y": 4.60, "us_10y": 4.93},
            {"trade_date": "2026-12-01", "us_2y": None, "us_10y": 5.06},
            {"trade_date": "2026-12-02", "us_2y": 4.80, "us_10y": None},
            {"trade_date": "2026-12-03", "us_2y": 4.90, "us_10y": 4.70},
        ])
        charts = build_bond_charts(df, months=0)
        assert [c["id"] for c in charts] == [
            "trade_bond_cn", "trade_bond_us", "trade_bond_spread", "trade_bond_us_spread"]
        chart = charts[3]
        assert chart["title"] == "图4：美国国债 10Y−2Y 利差"
        assert chart["y_axes"] == [{"name": "美债10Y−2Y利差 (%)", "position": "left"}]
        assert len(chart["series"]) == 1
        s = chart["series"][0]
        assert s["name"] == "美债 10Y−2Y 利差" and s["y_axis_index"] == 0
        assert s["data"] == [["2026-11-30", 0.33], ["2026-12-03", -0.2]]
        assert s["parts"] == [
            ["2026-11-30", 4.93, 4.6], ["2026-12-03", 4.7, 4.9]]


class TestIndexFutures:
    """日交易 · 股指期货持仓与基差（中金所官方数据：前20会员合计、主力合约）。"""

    SPECS = (
        ("IF", "沪深300股指期货", "000300"),
        ("IH", "上证50股指期货", "000016"),
        ("IC", "中证500股指期货", "000905"),
        ("IM", "中证1000股指期货", "000852"),
    )

    @staticmethod
    def _rank_df():
        rows = []
        # 每个品种 3 个合约：2612 为当月（最小），2701/2703 为远月；汇总行 rank=999
        for idx, (code, _, _) in enumerate(TestIndexFutures.SPECS):
            for ci, month in enumerate(("2612", "2701", "2703")):
                sym = f"{code}{month}"
                base_long = 34229 + idx * 1000 + ci * 500
                base_short = 36788 + idx * 1000 + ci * 400
                rows.append({
                    "symbol": sym, "variety": code, "rank": 999,
                    "vol": 100 + ci, "vol_chg": 1,
                    "vol_party_name": None, "long_party_name": None, "short_party_name": None,
                    "long_open_interest": base_long,
                    "long_open_interest_chg": -18744 if ci == 0 else 123,
                    "short_open_interest": base_short,
                    "short_open_interest_chg": -20062 if ci == 0 else 456,
                })
            # 非汇总的会员明细行（rank=1）数值更大，不能被选中
            rows.append({
                "symbol": f"{code}2612", "variety": code, "rank": 1,
                "vol": 999999, "vol_chg": 0,
                "vol_party_name": "某会员", "long_party_name": "某会员", "short_party_name": "某会员",
                "long_open_interest": 999999, "long_open_interest_chg": 0,
                "short_open_interest": 888888, "short_open_interest_chg": 0,
            })
        return pd.DataFrame(rows)

    @staticmethod
    def _daily_df():
        rows = []
        for idx, (code, _, _) in enumerate(TestIndexFutures.SPECS):
            for ci, month in enumerate(("2612", "2701", "2703")):
                rows.append({
                    "symbol": f"{code}{month}", "date": "20261217",
                    "settle": 3993.4 + idx * 100 + ci * 10,
                    "close": 3992.0, "volume": 1000, "open_interest": 1000,
                })
        return pd.DataFrame(rows)

    @staticmethod
    def _index_series():
        raw = {}
        closes = {"000300": [3992.542, 3990.696], "000016": [2772.236, 2782.572],
                  "000905": [6536.214, 6477.868], "000852": [6203.242, 6130.159]}
        for code, (c_prev, c_now) in closes.items():
            raw[code] = trade_collector._normalize_index_series(pd.DataFrame({
                "date": ["2026-12-16", "2026-12-17"],
                "close": [c_prev, c_now],
            }))
        return raw

    def test_advance_main_contract_rule(self):
        """东财主力连续切换规则：收盘判定、次日生效；中金所失去双最大则取成交量最大。"""
        def daily(variety, rows):
            return pd.DataFrame([
                {"symbol": f"{variety}{month}", "volume": vol, "open_interest": oi}
                for month, vol, oi in rows])

        advance = trade_collector._advance_main_contract
        # 9-16：IF2609 成交量最大、IF2612 持仓量最大，当前主力 IF2609 仍为成交量最大 → 维持
        d0916 = daily("IF", [("2609", 60392, 57081), ("2612", 51984, 145927)])
        assert advance("IF2609", d0916, "IF") == "IF2609"
        # 9-17：IF2612 成交量与持仓量同时最大 → 次日(9-18)切到 IF2612
        d0917 = daily("IF", [("2609", 43664, 34034), ("2612", 52271, 153599)])
        assert advance("IF2609", d0917, "IF") == "IF2612"
        # 12-17：IF2612 成交量最大、IF2703 持仓量最大，当前主力 IF2612 保住 → 12-18 不切
        d1217 = daily("IF", [("2612", 44172, 42598), ("2703", 38547, 135719)])
        assert advance("IF2612", d1217, "IF") == "IF2612"
        # 12-18：IF2703 成交量与持仓量同时最大 → 12-21 切到 IF2703
        d1218 = daily("IF", [("2612", 25397, 0), ("2703", 52804, 145979)])
        assert advance("IF2612", d1218, "IF") == "IF2703"
        # 当前主力既非成交量最大也非持仓量最大 → 让位给成交量最大合约
        d_lost = daily("IF", [("2612", 10, 100), ("2701", 20, 200), ("2703", 999, 50)])
        assert advance("IF2612", d_lost, "IF") == "IF2703"
        # 无历史状态时取当日成交量最大
        assert advance(None, d0916, "IF") == "IF2609"
        # 空日行情保持原状态
        assert advance("IF2612", pd.DataFrame(), "IF") == "IF2612"
        assert trade_collector._futures_contract_key("IF2612", "IF") == (26, 12)
        assert trade_collector._futures_contract_key("IF2613", "IF") is None
        assert trade_collector._futures_contract_key("IH2701", "IF") is None

    def test_collect_switches_main_contract_after_close(self, monkeypatch):
        """9/16~9/18：9-16/9-17 仍为 IF2609，9-17 收盘量仓双最大切换后 9-18 取 IF2612。

        9-18 的数值与用户提供的东财主连截图逐字段对齐（多单 112113/5684、
        空单 137263/6208、净仓 -25150、结算价 4426.60、基准指数 4507.39、
        涨跌 47.24、基差 80.79）。
        """
        specs = {
            "2026-09-16": {
                "2609": (60392, 57081, 4476.8), "2610": (19809, 40301, 4447.8),
                "2612": (51984, 145927, 4388.0), "2703": (9799, 48195, 4309.4)},
            "2026-09-17": {
                "2609": (43664, 34034, 4460.8), "2610": (24016, 47375, 4430.8),
                "2612": (52271, 153599, 4369.6), "2703": (9865, 51671, 4286.8)},
            "2026-09-18": {
                "2609": (24622, 0, 4508.38), "2610": (28325, 54976, 4482.0),
                "2612": (60879, 161098, 4426.60), "2703": (11403, 54137, 4347.2)},
        }

        def fake_daily(day):
            rows = []
            for month, (vol, oi, settle) in specs[day].items():
                rows.append({"symbol": f"IF{month}", "date": day.replace("-", ""),
                             "settle": settle, "volume": vol, "open_interest": oi})
            return pd.DataFrame(rows)

        def fake_rank(day):
            rows = []
            for month in specs[day]:
                long_oi, long_chg, short_oi, short_chg = 100, 1, 120, 2
                if day == "2026-09-18" and month == "2612":
                    long_oi, long_chg, short_oi, short_chg = 112113, 5684, 137263, 6208
                rows.append({
                    "symbol": f"IF{month}", "variety": "IF", "rank": 999,
                    "long_open_interest": long_oi, "long_open_interest_chg": long_chg,
                    "short_open_interest": short_oi, "short_open_interest_chg": short_chg,
                })
            return pd.DataFrame(rows)

        def fake_index(spot_code):
            return pd.DataFrame({
                "date": ["2026-09-15", "2026-09-16", "2026-09-17", "2026-09-18"],
                "close": [4460.15, 4460.15, 4460.15, 4507.39],
            })

        monkeypatch.setattr(trade_collector, "_fetch_futures_rank", fake_rank)
        monkeypatch.setattr(trade_collector, "_fetch_futures_daily", fake_daily)
        monkeypatch.setattr(trade_collector, "_fetch_futures_index", fake_index)
        mon = _FakeMonitor()
        df = trade_collector._collect_index_futures(
            "2026-09-16", "2026-09-18", monitor=mon,
            collected_at="2026-09-19 01:00:00", retries=1, retry_interval=0,
            trade_dates=["2026-09-16", "2026-09-17", "2026-09-18"])
        by_day = {str(r["trade_date"]): r for _, r in df.iterrows()}
        assert by_day["2026-09-16"]["contract"] == "IF2609"
        assert by_day["2026-09-17"]["contract"] == "IF2609"
        hit = by_day["2026-09-18"]
        assert hit["contract"] == "IF2612"
        assert (hit["long_oi"], hit["long_oi_chg"]) == (112113, 5684)
        assert (hit["short_oi"], hit["short_oi_chg"]) == (137263, 6208)
        assert hit["net_position"] == -25150
        assert hit["futures_settle"] == pytest.approx(4426.60)
        assert hit["spot_close"] == pytest.approx(4507.39)
        assert hit["spot_change"] == pytest.approx(47.24)
        assert hit["basis"] == pytest.approx(80.79)
        # 同批旁路产出全合约行（每合约一行），供看板「当前主力单合约」完整历史使用
        cdf = df.attrs["contract_rows"]
        assert len(cdf) == 3 * 4  # 3 个交易日 × 每日 4 个 IF 合约
        c_by = {(str(r["trade_date"]), r["contract"]): r for _, r in cdf.iterrows()}
        assert set(c_by) >= {("2026-09-18", "IF2609"), ("2026-09-18", "IF2612"),
                             ("2026-09-18", "IF2703")}
        c18 = c_by[("2026-09-18", "IF2612")]
        assert (c18["long_oi"], c18["short_oi"], c18["net_position"]) == (112113, 137263, -25150)
        assert c18["futures_settle"] == pytest.approx(4426.60)
        assert c18["basis"] == pytest.approx(80.79)
        # 9-18 当天非主力 IF2609 也保留真实结算价 4508.38（持仓归零）
        c09 = c_by[("2026-09-18", "IF2609")]
        assert c09["futures_settle"] == pytest.approx(4508.38)
        # 9-17 的 IF2612（尚未成为主力）已入全合约表：净持仓 -247? 按夹具值 100-120=-20
        c17 = c_by[("2026-09-17", "IF2612")]
        assert c17["long_oi"] == 100 and c17["short_oi"] == 120 and c17["net_position"] == -20
        # 监控口径不变：IF 成功（本夹具只构造 IF，其余品种按各自失败记录）
        assert {r["interface_key"]: r["status"] for r in mon.records}[
            "trade.index_futures.IF"] == "success"

    def test_non_main_missing_component_skipped_with_warning(self):
        """非主力合约缺结算价/汇总只跳过该合约并告警，不影响主力行成功。"""
        rank = self._rank_df()
        daily = self._daily_df()
        # 去掉非主力合约 IF2703 的日行情（若有），保留主力 IF2612
        daily = daily[daily["symbol"].astype(str) != "IF2703"]
        # 夹具本身若含 IF2703，则其全合约行应被跳过并给出告警
        rows, errors = trade_collector._build_futures_day_rows(
            "2026-12-17", rank, daily, self._index_series(),
            collected_at="2026-12-18 11:00:00",
            contract_rows_out=[], contract_warnings_out=[])
        assert errors == {}
        # 主力行仍正常
        assert {r["variety"] for r in rows} == {"IF", "IH", "IC", "IM"}
        contracts = [r for r in rank[rank["rank"].astype(str) == "999"]["symbol"].astype(str)
                     if r.startswith("IF")]
        assert "IF2703" in contracts
        found: list[dict] = []
        warns: list[str] = []
        rows2, errors2 = trade_collector._build_futures_day_rows(
            "2026-12-17", rank, daily, self._index_series(),
            collected_at="2026-12-18 11:00:00",
            contract_rows_out=found, contract_warnings_out=warns)
        assert errors2 == {}
        assert len(rows2) == 4
        assert all(r["contract"] != "IF2703" for r in found)
        assert any(r["contract"] == "IF2612" for r in found)
        assert any("IF2703" in w for w in warns)

    def test_prior_state_from_db_advances_next_day(self, monkeypatch, db_path):
        """库内上一交易日主力 + 上一交易日量仓 → 次日生效主力。"""
        rec = {
            "trade_date": "2026-12-17", "variety": "IF", "variety_name": "沪深300股指期货",
            "spot_code": "000300", "contract": "IF2612",
            "long_oi": 34229, "long_oi_chg": -18744,
            "short_oi": 36788, "short_oi_chg": -20062, "net_position": -2559,
            "futures_settle": 3993.4, "spot_close": 3992.542, "spot_change": -2.661, "basis": -0.858,
        }
        storage.upsert_trade_index_futures(db_path, pd.DataFrame([rec]), "t")
        daily_1217 = pd.DataFrame([
            {"symbol": "IF2612", "volume": 44172, "open_interest": 42598},
            {"symbol": "IF2703", "volume": 38547, "open_interest": 135719},
        ])
        monkeypatch.setattr(trade_collector, "_fetch_futures_daily", lambda day: daily_1217)
        state, _ = trade_collector._load_prior_main_state(db_path, "2026-12-18", 1, 0)
        assert state["IF"] == "IF2612"
        # 若上一交易日量仓双最大为 IF2703，则次日切到 IF2703
        daily_1217_both = pd.DataFrame([
            {"symbol": "IF2612", "volume": 25397, "open_interest": 0},
            {"symbol": "IF2703", "volume": 52804, "open_interest": 145979},
        ])
        monkeypatch.setattr(trade_collector, "_fetch_futures_daily", lambda day: daily_1217_both)
        state2, _ = trade_collector._load_prior_main_state(db_path, "2026-12-18", 1, 0)
        assert state2["IF"] == "IF2703"

    def test_normalize_index_series_change(self):
        raw = pd.DataFrame({"date": ["2026-12-16", "2026-12-17"], "close": [2772.236, 2782.572]})
        out = trade_collector._normalize_index_series(raw)
        assert out["trade_date"].tolist() == ["2026-12-16", "2026-12-17"]
        assert pd.isna(out.loc[0, "spot_change"])
        assert out.loc[1, "spot_change"] == pytest.approx(10.336)

    def test_build_day_rows_metrics(self):
        rows, errors = trade_collector._build_futures_day_rows(
            "2026-12-17", self._rank_df(), self._daily_df(), self._index_series(),
            collected_at="2026-12-18 11:00:00")
        assert errors == {}
        assert [r["variety"] for r in rows] == ["IF", "IH", "IC", "IM"]
        by_var = {r["variety"]: r for r in rows}
        if_row = by_var["IF"]
        assert if_row["variety_name"] == "沪深300股指期货"
        assert if_row["spot_code"] == "000300"
        assert if_row["contract"] == "IF2612"
        assert (if_row["long_oi"], if_row["long_oi_chg"]) == (34229, -18744)
        assert (if_row["short_oi"], if_row["short_oi_chg"]) == (36788, -20062)
        assert if_row["net_position"] == 34229 - 36788  # 负 = 净空
        assert if_row["futures_settle"] == pytest.approx(3993.4)
        assert if_row["spot_close"] == pytest.approx(3990.696)
        assert if_row["spot_change"] == pytest.approx(-1.846)
        assert if_row["basis"] == pytest.approx(3990.696 - 3993.4, abs=1e-4)  # 正负=现货−期货
        ih = by_var["IH"]
        assert ih["contract"] == "IH2612"
        assert ih["futures_settle"] == pytest.approx(4093.4)
        assert ih["spot_close"] == pytest.approx(2782.572)
        assert ih["spot_change"] == pytest.approx(10.336)
        assert ih["basis"] == pytest.approx(2782.572 - 4093.4, abs=1e-4)

    def test_build_day_rows_missing_components_reported(self):
        rank = self._rank_df()
        rank = rank[~((rank["symbol"] == "IH2612") & (rank["rank"] == 999))]
        daily = self._daily_df()
        daily = daily[~daily["symbol"].astype(str).str.startswith("IC")]
        series = self._index_series()
        series.pop("000852")
        rows, errors = trade_collector._build_futures_day_rows(
            "2026-12-17", rank, daily, series, collected_at="2026-12-18 11:00:00")
        assert [r["variety"] for r in rows] == ["IF"]
        assert set(errors) == {"IH", "IC", "IM"}
        assert "汇总行" in errors["IH"]
        assert "未找到可用合约" in errors["IC"]
        assert "000852" in errors["IM"]

    def test_collect_four_varieties_single_failure_isolated(self, monkeypatch):
        rank = self._rank_df()
        rank = rank[~((rank["symbol"] == "IH2612") & (rank["rank"] == 999))]

        def fake_rank(day):
            return rank

        def fake_daily(day):
            return self._daily_df()

        def fake_index(spot_code):
            closes = {"000300": [3992.542, 3990.696], "000016": [2772.236, 2782.572],
                      "000905": [6536.214, 6477.868], "000852": [6203.242, 6130.159]}
            return pd.DataFrame({"date": ["2026-12-16", "2026-12-17"],
                                 "close": closes[spot_code]})

        monkeypatch.setattr(trade_collector, "_fetch_futures_rank", fake_rank)
        monkeypatch.setattr(trade_collector, "_fetch_futures_daily", fake_daily)
        monkeypatch.setattr(trade_collector, "_fetch_futures_index", fake_index)
        mon = _FakeMonitor()
        df = trade_collector._collect_index_futures(
            "2026-12-17", "2026-12-17", monitor=mon,
            collected_at="2026-12-18 11:00:00", retries=1, retry_interval=0,
            trade_dates=["2026-12-17"])
        assert set(df["variety"]) == {"IF", "IC", "IM"}
        assert len(df) == 3
        by_key = {r["interface_key"]: r for r in mon.records}
        assert set(by_key) == {f"trade.index_futures.{h}" for h in ("IF", "IH", "IC", "IM")}
        assert by_key["trade.index_futures.IH"]["status"] == "failed"
        assert by_key["trade.index_futures.IH"]["rows"] == 0
        assert all(by_key[f"trade.index_futures.{h}"]["status"] == "success"
                   for h in ("IF", "IC", "IM"))

        # 排名接口整体失败：四品种均 failed、返回空表，不抛异常
        monkeypatch.setattr(trade_collector, "_fetch_futures_rank",
                            lambda day: (_ for _ in ()).throw(RuntimeError("blocked")))
        mon2 = _FakeMonitor()
        empty = trade_collector._collect_index_futures(
            "2026-12-17", "2026-12-17", monitor=mon2,
            collected_at="2026-12-18 11:00:00", retries=1, retry_interval=0,
            trade_dates=["2026-12-17"])
        assert empty.empty
        assert {r["status"] for r in mon2.records} == {"failed"}
        assert all("blocked" in r["error"] for r in mon2.records)

    def test_collect_range_skips_failed_day_but_warns(self, monkeypatch):
        calls = {"rank": 0}

        def fake_rank(day):
            calls["rank"] += 1
            if day == "2026-12-18":
                raise RuntimeError("timeout")
            return self._rank_df()

        def fake_index(spot_code):
            closes = {"000300": [3992.542, 3990.696], "000016": [2772.236, 2782.572],
                      "000905": [6536.214, 6477.868], "000852": [6203.242, 6130.159]}
            return pd.DataFrame({"date": ["2026-12-16", "2026-12-17"],
                                 "close": closes[spot_code]})

        monkeypatch.setattr(trade_collector, "_fetch_futures_rank", fake_rank)
        monkeypatch.setattr(trade_collector, "_fetch_futures_daily", lambda day: self._daily_df())
        monkeypatch.setattr(trade_collector, "_fetch_futures_index", fake_index)
        mon = _FakeMonitor()
        df = trade_collector._collect_index_futures(
            "2026-12-17", "2026-12-18", monitor=mon,
            collected_at="2026-12-18 11:00:00", retries=1, retry_interval=0,
            trade_dates=["2026-12-17", "2026-12-18"])
        assert set(df["trade_date"]) == {"2026-12-17"}
        assert len(df) == 4
        by_key = {r["interface_key"]: r for r in mon.records}
        for h in ("IF", "IH", "IC", "IM"):
            assert by_key[f"trade.index_futures.{h}"]["status"] == "failed"
            assert "2026-12-18" in by_key[f"trade.index_futures.{h}"]["error"]
            assert by_key[f"trade.index_futures.{h}"]["rows"] == 1

    def test_collect_trade_dispatches_index_futures(self, monkeypatch):
        called = {}

        def fake(start, end, **kw):
            called["args"] = (start, end)
            return pd.DataFrame([{"trade_date": "2026-12-17", "variety": "IF"}])

        monkeypatch.setattr(trade_collector, "_collect_index_futures", fake)
        raw = trade_collector.collect_trade(
            sources=["index_futures"], start_date="2026-12-17", end_date="2026-12-18")
        assert set(raw) == {"index_futures"}
        assert called["args"] == ("2026-12-17", "2026-12-18")
        assert len(raw["index_futures"]) == 1

    def test_raw_upsert_idempotent_and_immutable(self, db_path):
        rec = {
            "trade_date": "2026-12-17", "variety": "IF", "variety_name": "沪深300股指期货",
            "spot_code": "000300", "contract": "IF2612",
            "long_oi": 34229, "long_oi_chg": -18744,
            "short_oi": 36788, "short_oi_chg": -20062, "net_position": -2559,
            "futures_settle": 3993.4, "spot_close": 3992.542,
            "spot_change": -2.661, "basis": -0.858,
            "source": "test", "collected_at": "now",
        }
        df = pd.DataFrame([rec])
        assert storage.upsert_trade_index_futures(db_path, df, "run1") == 1
        assert storage.upsert_trade_index_futures(
            db_path, df.assign(basis=7.576, net_position=123), "run2") == 1
        got = storage.read_trade_raw(db_path, "index_futures")
        assert len(got) == 1
        row = got.iloc[0]
        assert row["contract"] == "IF2612"
        assert row["long_oi"] == 34229 and row["long_oi_chg"] == -18744
        assert row["short_oi"] == 36788 and row["short_oi_chg"] == -20062
        assert row["net_position"] == 123
        assert row["futures_settle"] == pytest.approx(3993.4)
        assert row["basis"] == pytest.approx(7.576)
        assert row["run_id"] == "run2"
        assert "trade_index_futures_raw" in storage.IMMUTABLE_RAW_TABLES

    def test_contracts_upsert_read_idempotent_and_no_new_row_log(self, db_path):
        recs = [
            {"trade_date": "2026-09-17", "variety": "IF", "variety_name": "沪深300股指期货",
             "spot_code": "000300", "contract": "IF2612",
             "long_oi": 106808, "long_oi_chg": 1, "short_oi": 131055, "short_oi_chg": 2,
             "net_position": -24247, "futures_settle": 4369.6,
             "spot_close": 4380.0, "spot_change": 1.2, "basis": 10.4,
             "source": "test", "collected_at": "2026-09-17 15:10:00"},
            {"trade_date": "2026-09-17", "variety": "IF", "variety_name": "沪深300股指期货",
             "spot_code": "000300", "contract": "IF2609",
             "long_oi": 26292, "long_oi_chg": -3, "short_oi": 28610, "short_oi_chg": -4,
             "net_position": -2318, "futures_settle": 4460.8,
             "spot_close": 4380.0, "spot_change": 1.2, "basis": -80.8,
             "source": "test", "collected_at": "2026-09-17 15:10:00"},
        ]
        assert storage.upsert_trade_index_futures_contracts(db_path, pd.DataFrame(recs), "r1") == 2
        got = storage.read_trade_index_futures_contracts(db_path)
        assert list(got.columns) == list(storage.trade.INDEX_FUTURES_RAW_COLUMNS)
        assert got["biz_key"].tolist() == ["IF2609_20260917", "IF2612_20260917"]
        only = storage.read_trade_index_futures_contracts(db_path, contract="IF2612")
        assert only["biz_key"].tolist() == ["IF2612_20260917"]
        # 同 biz_key 幂等 upsert 覆盖且不写 new_row_log 流水（不挂触发器）
        assert storage.upsert_trade_index_futures_contracts(
            db_path, pd.DataFrame([{**recs[0], "basis": 99.9}]), "r2") == 1
        got2 = storage.read_trade_index_futures_contracts(db_path, contract="IF2612")
        assert len(got2) == 1 and got2.iloc[0]["basis"] == pytest.approx(99.9)
        assert got2.iloc[0]["run_id"] == "r2"
        assert "trade_index_futures_contract_raw" in storage.IMMUTABLE_RAW_TABLES
        with storage.connect(db_path) as conn:
            assert conn.execute("SELECT COUNT(*) FROM new_row_log").fetchone()[0] == 0
        # 跳过缺合约或日期的行
        bad = pd.DataFrame([{"trade_date": "2026-09-17", "variety": "IF", "long_oi": 1}])
        assert storage.upsert_trade_index_futures_contracts(db_path, bad, "r3") == 0

    def test_legacy_table_migrated_to_new_schema(self, tmp_path):
        """旧 TinySoft 表启动时重建为标准 18 列：旧列删除，旧行按标准列保留，旧流水不动。"""
        import sqlite3
        db = tmp_path / "legacy.db"
        with sqlite3.connect(db) as con:
            con.execute("""CREATE TABLE trade_index_futures_raw (
                biz_key TEXT PRIMARY KEY, trade_date TEXT, variety TEXT,
                futures_price REAL, annual_basis_pct REAL)""")
            con.execute("""CREATE TABLE new_row_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT, run_id TEXT, run_date TEXT,
                category TEXT, code TEXT, collected_at TEXT)""")
            con.execute("INSERT INTO trade_index_futures_raw VALUES('IF_20261217','2026-12-17','IF',1.0,2.0)")
            con.execute("""INSERT INTO new_row_log(run_id, run_date, category, code, collected_at)
                           VALUES('old','2026-12-18','交易','index_futures','x')""")
        storage.init_schema(db)
        with sqlite3.connect(db) as con:
            cols = [r[1] for r in con.execute("PRAGMA table_info(trade_index_futures_raw)")]
            assert cols == list(storage.trade.INDEX_FUTURES_RAW_COLUMNS)
            assert "futures_price" not in cols and "annual_basis_pct" not in cols
            assert con.execute("SELECT COUNT(*) FROM trade_index_futures_raw").fetchone()[0] == 1
            row = con.execute(
                "SELECT biz_key, trade_date, variety, long_oi, contract"
                " FROM trade_index_futures_raw").fetchone()
            assert row == ("IF_20261217", "2026-12-17", "IF", None, None)
            assert con.execute("SELECT COUNT(*) FROM new_row_log "
                               "WHERE category='交易' AND code='index_futures'").fetchone()[0] == 1
            assert con.execute("SELECT COUNT(*) FROM new_row_log WHERE run_id='old'").fetchone()[0] == 1

        # 新口径 upsert 覆盖同 biz_key 的标准列；读取固定返回标准 18 列
        df = pd.DataFrame([{
            "trade_date": "2026-12-17", "variety": "IF", "variety_name": "沪深300股指期货",
            "spot_code": "000300", "contract": "IF2612",
            "long_oi": 112113, "long_oi_chg": 5684, "short_oi": 137263,
            "short_oi_chg": 6208, "net_position": -25150,
            "futures_settle": 4426.60, "spot_close": 4507.39,
            "spot_change": 47.237, "basis": 80.793,
            "source": "test", "collected_at": "2026-12-18 15:10:00",
        }])
        assert storage.upsert_trade_index_futures(db, df, "new") == 1
        got = storage.read_trade_raw(db, "index_futures")
        assert list(got.columns) == list(storage.trade.INDEX_FUTURES_RAW_COLUMNS)
        assert len(got) == 1
        assert got.iloc[0]["long_oi"] == 112113 and got.iloc[0]["contract"] == "IF2612"

    def test_backfill_complete_dates_ignores_unbackfilled_legacy_rows(self, tmp_path):
        """增量补列后的旧口径行新列为 NULL，不能算已完整跳过，否则不会回补。"""
        import sqlite3
        import backfill_index_futures as bf
        db = tmp_path / "legacy.db"
        with sqlite3.connect(db) as con:
            con.execute("""CREATE TABLE trade_index_futures_raw (
                biz_key TEXT PRIMARY KEY, trade_date TEXT, variety TEXT)""")
            for code in ("IF", "IH", "IC", "IM"):
                con.execute(
                    "INSERT INTO trade_index_futures_raw VALUES(?, '2026-12-17', ?)",
                    (f"{code}_20261217", code))
        # init_schema 增量补列后旧行 long_oi/contract 仍为 NULL
        assert bf._complete_dates(str(db), "2026-12-17", "2026-12-17") == set()
        storage.upsert_trade_index_futures(db, pd.DataFrame([{
            "trade_date": "2026-12-17", "variety": "IF", "variety_name": "沪深300股指期货",
            "spot_code": "000300", "contract": "IF2612",
            "long_oi": 1, "short_oi": 2, "net_position": -1,
            "futures_settle": 1.0, "spot_close": 1.0, "spot_change": 0.0, "basis": 0.0,
        }]), "new")
        # 仅 1 个品种为新口径完整行，仍不足四品种齐全
        assert bf._complete_dates(str(db), "2026-12-17", "2026-12-17") == set()
        storage.upsert_trade_index_futures(db, pd.DataFrame([
            {"trade_date": "2026-12-17", "variety": code, "contract": f"{code}2612",
             "long_oi": 1, "short_oi": 2, "net_position": -1,
             "futures_settle": 1.0, "spot_close": 1.0, "spot_change": 0.0, "basis": 0.0}
            for code in ("IH", "IC", "IM")
        ]), "new2")
        # 主力表四品种齐全，但全合约表尚未回补 → 仍不算完成
        assert bf._complete_dates(str(db), "2026-12-17", "2026-12-17") == set()
        # 补齐四个主力合约在全合约表的当日行后，该日才算完整可跳过
        storage.upsert_trade_index_futures_contracts(db, pd.DataFrame([
            {"trade_date": "2026-12-17", "variety": code, "contract": f"{code}2612",
             "long_oi": 1, "short_oi": 2, "net_position": -1,
             "futures_settle": 1.0, "spot_close": 1.0, "spot_change": 0.0, "basis": 0.0}
            for code in ("IF", "IH", "IC", "IM")
        ]), "new3")
        assert bf._complete_dates(str(db), "2026-12-17", "2026-12-17") == {"2026-12-17"}

    def test_backfill_script_defaults_and_run(self, monkeypatch, tmp_path):
        import backfill_index_futures as bf

        args = bf.parse_args([])
        assert args.start == "2024-01-01"
        captured = {}

        def fake_dates(start, end):
            captured["dates_range"] = (start, end)
            return ["2024-01-02", "2026-12-17"]

        def fake_collect(sources, start_date, end_date, **kw):
            captured["args"] = (sources, start_date, end_date)
            captured["db_path"] = kw.get("db_path")
            rows = []
            for day in ("2024-01-02", "2026-12-17"):
                for code, name, spot in self.SPECS:
                    rows.append({
                        "trade_date": day, "variety": code, "variety_name": name,
                        "spot_code": spot, "contract": f"{code}2612",
                        "long_oi": 1, "short_oi": 2, "net_position": -1,
                        "futures_settle": 1.0, "spot_close": 1.0,
                        "spot_change": 0.0, "basis": 0.0,
                        "source": "test", "collected_at": "now",
                    })
            main_df = pd.DataFrame(rows)
            contracts = pd.DataFrame([
                {**r, "contract": f"{r['variety']}2612"} for r in rows
            ] + [
                {**r, "contract": f"{r['variety']}2703"} for r in rows
            ])
            main_df.attrs["contract_rows"] = contracts
            return {"index_futures": main_df}

        monkeypatch.setattr(bf.trade_calendar, "trade_dates_between", fake_dates)
        monkeypatch.setattr(bf.trade_collector, "collect_trade", fake_collect)
        monkeypatch.setattr(bf.storage, "upsert_trade_index_futures",
                            lambda db, df, rid: len(df))
        monkeypatch.setattr(bf.storage, "upsert_trade_index_futures_contracts",
                            lambda db, df, rid: len(df))
        monkeypatch.setattr(bf, "ROOT", tmp_path)
        assert bf.main(["--start", "2024-01-01", "--end", "2026-12-18"]) == 0
        assert captured["dates_range"] == ("2024-01-01", "2026-12-18")
        assert captured["args"] == (["index_futures"], "2024-01-02", "2026-12-17")
        assert captured["db_path"] == str(bf.ROOT / "") or captured["db_path"] is not None
        assert bf.parse_args(["--force"]).force is True
        report = json.loads((tmp_path / "data" / "index_futures_backfill_report.json").read_text())
        assert report["written"] == 8 and report["rows"] == 8
        assert report["written_contracts"] == 16 and report["contract_rows"] == 16
        assert report["failed_days"] == []
        assert report["per_variety"]["IF"]["rows"] == 2
        assert report["per_variety"]["IF"]["start"] == "2024-01-02"
        assert report["per_variety"]["IM"]["end"] == "2026-12-17"


class TestFinishTradeStats:
    """_finish_trade 采集统计口径：成功执行的源即计入当日完成度（含成功但 0 行）。"""

    @staticmethod
    def _monitor(base, db_path):
        return Monitor(base, run_type="scheduled", db_path=db_path)

    def test_success_but_empty_source_counts_as_collected(self, base, config, db_path):
        """周末回溯日数据已存在时两融/快照返回 0 行，接口成功仍应计入已采集。"""
        mon = self._monitor(base, db_path)
        mon.records = [
            {"interface_key": "trade.margin_account", "status": "success", "rows": 0},
            {"interface_key": "trade.stock_snapshot", "status": "success", "rows": 0},
            {"interface_key": "trade.market_breadth", "status": "failed",
             "rows": 0, "error": "接口不可用"},
        ]
        raw = {
            "margin": pd.DataFrame(),           # 成功但 0 行 -> 应计入
            "snapshot": pd.DataFrame(),          # 成功但 0 行 -> 应计入
            "breadth": pd.DataFrame(),           # 接口失败 -> 不计入
        }
        main._finish_trade(mon, raw, config)
        stats = storage.read_collection_stats(db_path)
        trade_codes = set(stats.loc[stats["category"] == "交易", "code"])
        assert trade_codes == {"margin", "snapshot"}
        # rows 如实记录为 0，不虚增采集量
        assert int(stats.loc[stats["code"] == "margin", "rows"].iloc[0]) == 0

    def test_risk_premium_selected_series_completion(self, base, config, db_path):
        """精确采集只选部分权益溢价/PE 指标时，完成度只要求所选采集序列成功。"""
        raw = {"risk_premium": pd.DataFrame([{
            "trade_date": "2026-11-25", "series_code": "pe_kc50",
            "series_name": "科创50PE", "risk_premium": 43.0, "close": 1300.0,
            "source": "韭神", "collected_at": "2026-11-26 08:00:00",
        }])}
        mon = self._monitor(base, db_path)
        mon.records = [
            {"interface_key": "trade.risk_premium.pe_kc50", "status": "success", "rows": 1},
        ]
        # 选了 2 个采集序列只成功 1 个：不计入完成度
        main._finish_trade(mon, raw, config,
                           risk_premium_codes=["pe_kc50", "pe_cyb"])
        stats = storage.read_collection_stats(db_path)
        assert stats.empty or "risk_premium" not in set(
            stats.loc[stats["category"] == "交易", "code"])

        mon2 = self._monitor(base, db_path)
        mon2.records = [
            {"interface_key": "trade.risk_premium.pe_kc50", "status": "success", "rows": 1},
        ]
        # 只选了 pe_kc50：所选采集序列全部成功即计入
        main._finish_trade(mon2, raw, config, risk_premium_codes=["pe_kc50"])
        stats2 = storage.read_collection_stats(db_path)
        assert "risk_premium" in set(stats2.loc[stats2["category"] == "交易", "code"])

    def test_index_futures_requires_all_four_varieties(self, base, config, db_path):
        """股指期货持仓与基差四品种须全部成功才计入已采集；缺一品种记失败。"""
        mon = self._monitor(base, db_path)
        mon.records = [
            {"interface_key": "trade.index_futures.IF", "status": "success", "rows": 1},
            {"interface_key": "trade.index_futures.IH", "status": "success", "rows": 1},
            {"interface_key": "trade.index_futures.IC", "status": "success", "rows": 1},
            {"interface_key": "trade.index_futures.IM", "status": "failed", "error": "timeout"},
        ]
        main._finish_trade(mon, {"index_futures": pd.DataFrame([{"trade_date": "2026-12-17"}])}, config)
        stats = storage.read_collection_stats(db_path)
        assert stats.empty or "index_futures" not in set(
            stats.loc[stats["category"] == "交易", "code"])

        # 四个品种都成功后才计入
        mon2 = self._monitor(base, db_path)
        mon2.records = [
            {"interface_key": f"trade.index_futures.{h}", "status": "success", "rows": 1}
            for h in ("IF", "IH", "IC", "IM")
        ]
        main._finish_trade(mon2, {"index_futures": pd.DataFrame([{"trade_date": "2026-12-18"}])}, config)
        stats2 = storage.read_collection_stats(db_path)
        assert "index_futures" in set(stats2.loc[stats2["category"] == "交易", "code"])

    def test_index_futures_writes_contract_table_without_new_source(self, base, config, db_path):
        """_finish_trade（定时全量/精确采集/任务中心共用）双写主力表与全合约表，不新增采集源。"""
        mon = self._monitor(base, db_path)
        mon.records = [
            {"interface_key": f"trade.index_futures.{h}", "status": "success", "rows": 1}
            for h in ("IF", "IH", "IC", "IM")
        ]
        main_rows = pd.DataFrame([
            {"trade_date": "2026-09-17", "variety": code, "contract": f"{code}2609",
             "long_oi": 10, "short_oi": 12, "net_position": -2,
             "futures_settle": 4000.0, "spot_close": 4001.0, "spot_change": 1.0,
             "basis": 1.0, "source": "test", "collected_at": "2026-09-17 15:10:00"}
            for code in ("IF", "IH", "IC", "IM")
        ])
        contracts = pd.DataFrame([
            {"trade_date": "2026-09-17", "variety": code, "contract": f"{code}{month}",
             "long_oi": 10, "short_oi": 12, "net_position": -2,
             "futures_settle": 4000.0, "spot_close": 4001.0, "spot_change": 1.0,
             "basis": 1.0, "source": "test", "collected_at": "2026-09-17 15:10:00"}
            for code in ("IF", "IH", "IC", "IM") for month in ("2609", "2612")
        ])
        main_rows.attrs["contract_rows"] = contracts
        written = main._finish_trade(mon, {"index_futures": main_rows}, config)
        assert written["index_futures"] == 4
        assert written["index_futures_contracts"] == 8
        got_main = storage.read_trade_raw(db_path, "index_futures")
        got_contracts = storage.read_trade_index_futures_contracts(db_path)
        assert len(got_main) == 4 and len(got_contracts) == 8
        assert set(got_contracts["contract"]) == {f"{c}{m}" for c in ("IF", "IH", "IC", "IM")
                                                  for m in ("2609", "2612")}
        # 采集统计仍只记 index_futures 一个源（全合约表不单独计源）
        stats = storage.read_collection_stats(db_path)
        trade_codes = set(stats.loc[stats["category"] == "交易", "code"])
        assert trade_codes == {"index_futures"}
        assert "index_futures_contract" not in trade_codes

    def test_failed_source_excluded_from_stats(self, base, config, db_path):
        """接口失败的源不计入当日完成度，即使返回了部分数据。"""
        mon = self._monitor(base, db_path)
        mon.records = [
            {"interface_key": "trade.congestion", "status": "failed", "error": "502"},
        ]
        raw = {"congestion": pd.DataFrame([{"trade_date": "2026-11-27", "congestion": 10.0}])}
        main._finish_trade(mon, raw, config)
        stats = storage.read_collection_stats(db_path)
        assert stats.empty or "congestion" not in set(stats.loc[stats["category"] == "交易", "code"])

class TestRetainedDailySources:
    """指数 ROE_TTM（index_roe）与 20/60/120日新高新低（high_low）迁入日交易采集。"""

    def test_index_roe_parse_and_upsert_idempotent(self, tmp_path):
        from market_data.collectors import trade as tc
        from market_data.storage import upsert_trade_index_roe, read_trade_raw, IMMUTABLE_RAW_TABLES
        recs = [
            {"date": "2026-12-22", "value": 8.51234},
            {"date": "2026-12-23", "value": 8.6},
            {"date": "2026-12-23", "value": 8.61},
            {"date": "2026-12-20", "value": None},
        ]
        df = tc.parse_index_roe_series(recs, index_code="hs300", index_name="沪深300",
                                       start="2026-12-23", end="2026-12-23",
                                       collected_at="2026-12-24 10:00:00")
        assert len(df) == 1 and df.iloc[0]["roe_ttm"] == 8.61
        db = tmp_path / "t.db"
        assert "trade_index_roe_raw" in IMMUTABLE_RAW_TABLES
        assert "trade_high_low_raw" in IMMUTABLE_RAW_TABLES
        assert "trade_ma_stats_raw" in IMMUTABLE_RAW_TABLES
        assert "trade_hs300_dd_raw" in IMMUTABLE_RAW_TABLES
        assert "fundamental_monthly" not in IMMUTABLE_RAW_TABLES
        assert upsert_trade_index_roe(db, df, "r1") == 1
        assert upsert_trade_index_roe(db, df, "r2") == 1
        got = read_trade_raw(db, "index_roe")
        assert len(got) == 1 and got.iloc[0]["roe_ttm"] == 8.61 and got.iloc[0]["index_name"] == "沪深300"

    def test_high_low_parse_and_upsert_idempotent(self, tmp_path):
        from market_data.collectors import trade as tc
        from market_data.storage import upsert_trade_high_low, read_trade_raw
        raw = pd.DataFrame([
            {"date": "2026-12-22", "high20": 400, "low20": 230,
             "high60": 999, "low60": 12, "high120": 888, "low120": 3},
            {"date": "2026-12-23", "high20": 380, "low20": 260,
             "high60": None, "low60": 9, "high120": 700, "low120": 4},
            {"date": "2026-12-24", "high20": 380, "low20": 260,
             "high60": 300, "low60": 80, "high120": 280, "low120": 40},
        ])
        df = tc.parse_high_low_rows(raw, "2026-12-23", "2026-12-24", "2026-12-24 10:00:00")
        assert len(df) == 1
        assert list(df.columns) == ["trade_date", "new_high_cnt", "new_low_cnt",
                                    "new_high60_cnt", "new_low60_cnt",
                                    "new_high120_cnt", "new_low120_cnt",
                                    "source", "collected_at"]
        row = df.iloc[0]
        assert (int(row["new_high_cnt"]), int(row["new_low_cnt"])) == (380, 260)
        assert (int(row["new_high60_cnt"]), int(row["new_low60_cnt"])) == (300, 80)
        assert (int(row["new_high120_cnt"]), int(row["new_low120_cnt"])) == (280, 40)
        db = tmp_path / "t.db"
        assert upsert_trade_high_low(db, df, "r1") == 1
        assert upsert_trade_high_low(db, df, "r2") == 1
        got = read_trade_raw(db, "high_low")
        assert len(got) == 1 and int(got.iloc[0]["new_high_cnt"]) == 380
        assert int(got.iloc[0]["new_high60_cnt"]) == 300
        assert int(got.iloc[0]["new_high120_cnt"]) == 280
        assert read_trade_raw(db, "high_low", start="2026-12-25").empty

    def test_old_high_low_table_gains_60_120_columns_without_row_loss(self, tmp_path):
        """旧库只有 20 日列：init_schema 幂等补 60/120 列，旧行保留（新列为 NULL）。"""
        import sqlite3
        from market_data.storage import init_schema, read_trade_raw
        db = tmp_path / "old.db"
        conn = sqlite3.connect(db)
        conn.execute(
            """CREATE TABLE trade_high_low_raw (
                biz_key TEXT PRIMARY KEY, trade_date TEXT NOT NULL,
                new_high_cnt INTEGER, new_low_cnt INTEGER,
                source TEXT, collected_at TEXT, run_id TEXT
            )""")
        conn.execute(
            "INSERT INTO trade_high_low_raw VALUES('HL_20261222','2026-12-22',400,230,'legu','x','r')")
        conn.commit()
        conn.close()
        init_schema(db)
        got = read_trade_raw(db, "high_low")
        assert len(got) == 1 and int(got.iloc[0]["new_high_cnt"]) == 400
        for col in ("new_high60_cnt", "new_low60_cnt", "new_high120_cnt", "new_low120_cnt"):
            assert col in got.columns and pd.isna(got.iloc[0][col])


class TestHighLowSelfCalc:
    """乐咕近期数据缺失时，用全A快照样本 + 腾讯前复权日K自算20/60/120日新高/新低。"""

    def test_parse_tx_kline_payload(self):
        from market_data.collectors import trade as tc
        payload = {"data": {"sh600000": {"qfqday": [
            ["2026-12-24", "10.00", "10.50", "10.70", "9.90", "1000"],
            ["2026-12-25", "10.50", "10.80", "10.90", "10.40", "1200"],
        ]}}}
        rows = tc.parse_tx_kline_payload(payload, "sh600000")
        assert rows == [("2026-12-24", 10.5, 1000.0), ("2026-12-25", 10.8, 1200.0)]
        assert tc.parse_tx_kline_payload({"data": {}}, "sz000001") == []

    def test_compute_high_low_self_window_suspended_and_no_history(self):
        from market_data.collectors import trade as tc
        dates = pd.bdate_range("2025-01-01", periods=130).strftime("%Y-%m-%d").tolist()
        target = dates[-1]
        klines = {}
        # A：单调上升 → 20/60/120日全部新高；第 0 日尖峰在 120 日窗口外（前119日）不应干扰
        klines["sh600001"] = [(d, float(i + 1), 100.0) for i, d in enumerate(dates)]
        klines["sh600001"][0] = (dates[0], 999.0, 100.0)
        # B：单调下降 → 20/60/120日全部新低；第 0 日低点在 120 日窗口外
        klines["sz000001"] = [(d, float(130 - i), 100.0) for i, d in enumerate(dates)]
        klines["sz000001"][0] = (dates[0], 0.01, 100.0)
        # E：当日收盘等于前 N-1 日最高收盘（并列也计新高）
        klines["sz000002"] = [(d, float(i + 1), 100.0) for i, d in enumerate(dates[:-1])]
        klines["sz000002"].append((target, 129.0, 100.0))
        # C：新股当日仅有 1 根K线，无前收 → 不参与
        klines["sz301999"] = [(target, 30.0, 100.0)]
        # D：当日停牌/无成交（volume=0）→ 不参与
        klines["sh600002"] = [(d, float(i + 1), 0.0 if d == target else 100.0)
                               for i, d in enumerate(dates)]
        df = tc.compute_high_low_self(klines, [target], "2026-12-26 12:00:00")
        assert len(df) == 1
        row = df.iloc[0]
        # A + E 为新高，B 为新低；三个窗口一致
        assert (int(row["new_high_cnt"]), int(row["new_low_cnt"])) == (2, 1)
        assert (int(row["new_high60_cnt"]), int(row["new_low60_cnt"])) == (2, 1)
        assert (int(row["new_high120_cnt"]), int(row["new_low120_cnt"])) == (2, 1)
        assert row["source"] == tc.SOURCE_HIGH_LOW_SELF
        # 窗口按全市场交易日序列：缺少足够历史的日期不产出
        assert tc.compute_high_low_self(klines, [dates[0]], "now").empty

    def test_high_low_self_cutoff_is_30_natural_days_before_latest_trade_day(self):
        from market_data.collectors import trade as tc
        assert tc.high_low_self_cutoff("2026-12-25") == "2026-11-25"
        assert tc.high_low_self_cutoff("2026-03-31") == "2026-03-01"

    def test_collect_high_low_splits_legu_history_and_recent_self_calc(self, tmp_path, monkeypatch):
        """早于自算窗口走乐咕；窗口内走自算；库内已有乐咕历史保留。"""
        from market_data.collectors import trade as tc
        from market_data.storage import init_schema, upsert_trade_high_low, read_trade_raw
        db = tmp_path / "t.db"
        init_schema(db)
        old_legu = pd.DataFrame([{
            "trade_date": "2026-12-15", "new_high_cnt": 599, "new_low_cnt": 95,
            "new_high60_cnt": 700, "new_low60_cnt": 11,
            "new_high120_cnt": 650, "new_low120_cnt": 5,
            "source": tc.SOURCE_HIGH_LOW, "collected_at": "2026-12-24 19:24:10",
        }])
        assert upsert_trade_high_low(db, old_legu, "old") == 1
        # 自算窗口起点 = 2026-12-15：12-14 走乐咕；12-15 窗口内但库内已有乐咕保留；12-16 自算
        monkeypatch.setattr(tc, "high_low_self_cutoff", lambda: "2026-12-15")
        monkeypatch.setattr(tc, "trade_dates_between",
                            lambda s, e: ["2026-12-14", "2026-12-15", "2026-12-16"])
        fresh = pd.DataFrame([{"date": "2026-12-14", "high20": 800, "low20": 50,
                                "high60": 900, "low60": 20,
                                "high120": 950, "low120": 10}])
        monkeypatch.setattr(tc, "_fetch_legu_high_low", lambda r, i: fresh)
        seen = {}

        def fake_self(dates, **kwargs):
            seen["dates"] = dates
            return pd.DataFrame([{
                "trade_date": dates[0], "new_high_cnt": 347, "new_low_cnt": 153,
                "new_high60_cnt": 410, "new_low60_cnt": 60,
                "new_high120_cnt": 390, "new_low120_cnt": 30,
                "source": tc.SOURCE_HIGH_LOW_SELF, "collected_at": kwargs["collected_at"],
            }]), {"rows": 1, "reason": ""}

        monkeypatch.setattr(tc, "_self_calc_high_low", fake_self)
        out = tc._collect_high_low("2026-12-14", "2026-12-16", retries=1,
                                   retry_interval=0, monitor=None,
                                   collected_at="2026-12-26 18:00:00", db_path=str(db))
        assert seen["dates"] == ["2026-12-16"]
        assert out["trade_date"].tolist() == ["2026-12-14", "2026-12-16"]
        by_day = out.set_index("trade_date")
        assert int(by_day.loc["2026-12-14", "new_high_cnt"]) == 800
        assert int(by_day.loc["2026-12-14", "new_high60_cnt"]) == 900
        assert int(by_day.loc["2026-12-14", "new_high120_cnt"]) == 950
        assert by_day.loc["2026-12-14", "source"] == tc.SOURCE_HIGH_LOW
        assert int(by_day.loc["2026-12-16", "new_high_cnt"]) == 347
        assert int(by_day.loc["2026-12-16", "new_low120_cnt"]) == 30
        assert by_day.loc["2026-12-16", "source"] == tc.SOURCE_HIGH_LOW_SELF
        assert out.attrs["notes"] == ""
        # 已落库且六项齐全的乐咕历史行保持原样，不被自算/新采集覆盖
        got = read_trade_raw(db, "high_low", "2026-12-15", "2026-12-15")
        assert int(got.iloc[0]["new_high_cnt"]) == 599
        assert int(got.iloc[0]["new_high60_cnt"]) == 700
        assert got.iloc[0]["source"] == tc.SOURCE_HIGH_LOW

    def test_collect_high_low_incomplete_legu_row_is_backfilled_by_self(self, tmp_path, monkeypatch):
        """旧乐咕行缺 60/120 日字段不算覆盖，窗口内由自算补全并覆盖。"""
        from market_data.collectors import trade as tc
        from market_data.storage import init_schema, upsert_trade_high_low, read_trade_raw
        db = tmp_path / "t.db"
        init_schema(db)
        old = pd.DataFrame([{
            "trade_date": "2026-12-15", "new_high_cnt": 599, "new_low_cnt": 95,
            "source": tc.SOURCE_HIGH_LOW, "collected_at": "old",
        }])
        assert upsert_trade_high_low(db, old, "old") == 1
        monkeypatch.setattr(tc, "high_low_self_cutoff", lambda: "2026-12-15")
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-15"])
        monkeypatch.setattr(tc, "_fetch_legu_high_low",
                            lambda r, i: (_ for _ in ()).throw(AssertionError("窗口内不请求乐咕")))
        seen = {}

        def fake_self(dates, **kwargs):
            seen["dates"] = dates
            return pd.DataFrame([{
                "trade_date": dates[0], "new_high_cnt": 600, "new_low_cnt": 96,
                "new_high60_cnt": 700, "new_low60_cnt": 12,
                "new_high120_cnt": 650, "new_low120_cnt": 5,
                "source": tc.SOURCE_HIGH_LOW_SELF, "collected_at": kwargs["collected_at"],
            }]), {"rows": 1, "reason": ""}

        monkeypatch.setattr(tc, "_self_calc_high_low", fake_self)
        out = tc._collect_high_low("2026-12-15", "2026-12-15", retries=1,
                                   retry_interval=0, monitor=None,
                                   collected_at="2026-12-26 18:00:00", db_path=str(db))
        assert seen["dates"] == ["2026-12-15"]
        assert int(out.iloc[0]["new_high60_cnt"]) == 700
        # 采集落库由 pipeline._finish_trade 幂等写入，这里模拟落库并验证覆盖旧行
        assert upsert_trade_high_low(db, out, "new") == 1
        got = read_trade_raw(db, "high_low", "2026-12-15", "2026-12-15")
        assert int(got.iloc[0]["new_high_cnt"]) == 600
        assert int(got.iloc[0]["new_high120_cnt"]) == 650
        assert got.iloc[0]["source"] == tc.SOURCE_HIGH_LOW_SELF

    def test_collect_high_low_recent_window_uses_self_without_legu(self, tmp_path, monkeypatch):
        """近30自然日窗口内只走自算，不请求乐咕接口。"""
        from market_data.collectors import trade as tc
        from market_data.storage import init_schema
        db = tmp_path / "t.db"
        init_schema(db)
        monkeypatch.setattr(tc, "high_low_self_cutoff", lambda: "2026-11-25")
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-25"])
        legu_called = {"n": 0}

        def boom(r, i):
            legu_called["n"] += 1
            raise AssertionError("近30日不应请求乐咕")

        monkeypatch.setattr(tc, "_fetch_legu_high_low", boom)

        def fake_self(dates, **kwargs):
            return pd.DataFrame([{
                "trade_date": dates[0], "new_high_cnt": 205, "new_low_cnt": 2509,
                "new_high60_cnt": 330, "new_low60_cnt": 1400,
                "new_high120_cnt": 280, "new_low120_cnt": 900,
                "source": tc.SOURCE_HIGH_LOW_SELF, "collected_at": kwargs["collected_at"],
            }]), {"rows": 1, "reason": ""}

        monkeypatch.setattr(tc, "_self_calc_high_low", fake_self)
        out = tc._collect_high_low("2026-12-25", "2026-12-25", retries=1,
                                   retry_interval=0, monitor=None,
                                   collected_at="2026-12-26 18:00:00", db_path=str(db))
        assert legu_called["n"] == 0
        assert len(out) == 1
        assert int(out.iloc[0]["new_high_cnt"]) == 205
        assert int(out.iloc[0]["new_low_cnt"]) == 2509
        assert int(out.iloc[0]["new_high60_cnt"]) == 330
        assert int(out.iloc[0]["new_low120_cnt"]) == 900
        assert out.iloc[0]["source"] == tc.SOURCE_HIGH_LOW_SELF
        assert out.attrs["notes"] == ""

    def test_collect_high_low_legu_failure_is_explicit_in_monitor_and_notes(self, tmp_path,
                                                                             monkeypatch, caplog):
        """乐咕段失败：原因写入监控 params/error、日志与 df.attrs，不再静默兜底自算。"""
        import json
        import logging as _logging
        from market_data.collectors import trade as tc
        from market_data.monitoring import Monitor
        db = tmp_path / "t.db"
        monkeypatch.setattr(tc, "high_low_self_cutoff", lambda: "2026-12-20")
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-10"])

        def boom(r, i):
            raise RuntimeError("legu masked")

        monkeypatch.setattr(tc, "_fetch_legu_high_low", boom)
        self_called = {"n": 0}

        def fake_self(*a, **k):
            self_called["n"] += 1
            return tc._empty_high_low_df(), {"rows": 0, "reason": "不应走到自算"}

        monkeypatch.setattr(tc, "_self_calc_high_low", fake_self)
        mon = Monitor(tmp_path, run_type="interface")
        with caplog.at_level(_logging.WARNING, logger=tc.__name__):
            out = tc._collect_high_low("2026-12-10", "2026-12-10", retries=1,
                                       retry_interval=0, monitor=mon,
                                       collected_at="2026-12-26 18:00:00", db_path=str(db))
        assert self_called["n"] == 0
        assert out.empty
        assert "乐咕接口失败" in out.attrs["notes"] and "legu masked" in out.attrs["notes"]
        assert "legu masked" in out.attrs["legu_error"]
        rec = mon.records[-1]
        assert rec["status"] == "failed"
        assert "乐咕接口失败" in rec["error"] and "legu masked" in rec["error"]
        params = json.loads(rec["params"])
        assert params["self_cutoff"] == "2026-12-20"
        assert params["legu_days"] == 1 and params["self_days"] == 0
        assert params["legu_missing_count"] == 1
        assert "legu masked" in params["legu_error"]
        assert "乐咕采集失败" in caplog.text or "采集失败" in caplog.text

    def test_collect_high_low_self_failure_is_explicit_in_monitor_and_notes(self, tmp_path,
                                                                             monkeypatch, caplog):
        """自算段失败：原因写入监控 params/error、日志与 df.attrs。"""
        import json
        import logging as _logging
        from market_data.collectors import trade as tc
        from market_data.monitoring import Monitor
        db = tmp_path / "t.db"
        monkeypatch.setattr(tc, "high_low_self_cutoff", lambda: "2026-11-25")
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-25"])
        monkeypatch.setattr(tc, "_fetch_legu_high_low",
                            lambda r, i: (_ for _ in ()).throw(AssertionError("不应请求乐咕")))

        def fake_self(dates, **kwargs):
            return tc._empty_high_low_df(), {
                "rows": 0, "reason": "腾讯前复权日K覆盖不足：成功 10/5224 只（低于完整度闸门 4800）"}

        monkeypatch.setattr(tc, "_self_calc_high_low", fake_self)
        mon = Monitor(tmp_path, run_type="interface")
        with caplog.at_level(_logging.WARNING, logger=tc.__name__):
            out = tc._collect_high_low("2026-12-25", "2026-12-25", retries=1,
                                       retry_interval=0, monitor=mon,
                                       collected_at="2026-12-26 18:00:00", db_path=str(db))
        assert out.empty
        assert "自算失败：腾讯前复权日K覆盖不足" in out.attrs["notes"]
        assert "腾讯前复权日K覆盖不足" in out.attrs["self_error"]
        rec = mon.records[-1]
        assert rec["status"] == "failed"
        assert "自算失败：腾讯前复权日K覆盖不足" in rec["error"]
        assert "腾讯前复权日K覆盖不足" in rec["error"]
        params = json.loads(rec["params"])
        assert params["self_days"] == 1 and params["self_missing_count"] == 1
        assert "腾讯前复权日K覆盖不足" in params["self_error"]
        assert "自算缺失 1 日" in caplog.text


class TestMaStatsCollect:
    """5/20/60日均线统计（全部A股）：乐咕解析、自算口径、共享日K取数与30自然日分界。"""

    def test_ma_stats_parse_and_upsert_idempotent(self, tmp_path):
        from market_data.collectors import trade as tc
        from market_data.storage import upsert_trade_ma_statistics, read_trade_raw
        raw = {"data": [
            {"date": "2026-12-22", "value5": 73, "value10": 0, "value20": 50, "value60": 19},
            {"date": "2026-12-23", "value5": 13.4, "value10": 0, "value20": 25, "value60": 14},
            {"date": "2026-12-24", "value5": 0, "value10": 0, "value20": 0, "value60": 0},
            {"date": "2026-12-25", "value5": 55, "value20": 66, "value60": None},
            {"date": "2026-12-20", "value5": 11, "value20": 22, "value60": 33},
        ]}
        df = tc.parse_ma_stats_rows(raw, "2026-12-22", "2026-12-24", "2026-12-24 10:00:00")
        assert list(df.columns) == ["trade_date", *tc.MA_STATS_COLUMNS,
                                    *tc.MA_STATS_SELF_COUNT_COLUMNS,
                                    "source", "collected_at"]
        assert len(df) == 3
        first = df.set_index("trade_date").loc["2026-12-22"]
        assert (first["ma5_above_pct"], first["ma20_above_pct"],
                first["ma60_above_pct"]) == (73.0, 50.0, 19.0)
        assert first["source"] == tc.SOURCE_MA_STATS
        # 乐咕历史行不含股票数量，两列为空
        assert df["active_stock_cnt"].isna().all()
        assert df["constituent_stock_cnt"].isna().all()
        row24 = df.set_index("trade_date").loc["2026-12-24"]
        assert (row24["ma5_above_pct"], row24["ma20_above_pct"],
                row24["ma60_above_pct"]) == (0.0, 0.0, 0.0)
        assert df.set_index("trade_date").loc["2026-12-23", "ma5_above_pct"] == 13.4
        db = tmp_path / "t.db"
        assert upsert_trade_ma_statistics(db, df, "r1") == 3
        assert upsert_trade_ma_statistics(db, df, "r2") == 3
        got = read_trade_raw(db, "ma_stats", "2026-12-22", "2026-12-24")
        assert len(got) == 3
        assert float(got.set_index("trade_date").loc["2026-12-22", "ma60_above_pct"]) == 19.0
        assert pd.isna(got.set_index("trade_date").loc["2026-12-22", "active_stock_cnt"])
        assert read_trade_raw(db, "ma_stats", start="2026-12-26").empty

    def test_compute_ma_stats_self_definition_strict_and_insufficient_history(self):
        from market_data.collectors import trade as tc
        dates = pd.bdate_range("2025-01-01", periods=70).strftime("%Y-%m-%d").tolist()
        target = dates[-1]
        klines = {
            # A 单调上升：5/20/60 日都高于均线
            "sh600001": [(d, float(i + 1), 100.0) for i, d in enumerate(dates)],
            # B 单调下降：都低于均线
            "sz000001": [(d, float(70 - i), 100.0) for i, d in enumerate(dates)],
            # C 恒定：收盘等于均线，严格大于不计
            "sz000002": [(d, 10.0, 100.0) for d in dates],
            # D 新股仅 10 日历史：5 日计入，20/60 日历史不足不计入分子但计入分母
            "sz301999": [(d, float(i + 1), 100.0) for i, d in enumerate(dates[-10:])],
            # E 当日停牌（volume=0）：不参与统计
            "sh600002": [(d, float(i + 1), 0.0 if d == target else 100.0)
                         for i, d in enumerate(dates)],
        }
        df = tc.compute_ma_stats_self(klines, [target], "2026-12-26 12:00:00")
        assert len(df) == 1
        row = df.iloc[0]
        assert row["ma5_above_pct"] == 50.0     # A + D，分母 4
        assert row["ma20_above_pct"] == 25.0    # 仅 A
        assert row["ma60_above_pct"] == 25.0    # 仅 A
        # 当日活跃（分母）4 只，停牌的 E 不计；有效成分股总数 5 只（E 其他日有成交）
        assert row["active_stock_cnt"] == 4
        assert row["constituent_stock_cnt"] == 5
        # 各窗口上方家数（占比分子）：5 日 A、D 共 2 家；20/60 日仅 A 1 家（分母统一为 4）
        assert row["ma5_above_cnt"] == 2
        assert row["ma20_above_cnt"] == 1
        assert row["ma60_above_cnt"] == 1
        assert row["source"] == tc.SOURCE_MA_STATS_SELF
        assert row["collected_at"] == "2026-12-26 12:00:00"
        # 缺少足够交易日序列时该日不产出
        assert tc.compute_ma_stats_self(klines, [dates[0]], "now").empty

    def test_compute_ma_stats_self_rounds_one_decimal(self):
        from market_data.collectors import trade as tc
        dates = pd.bdate_range("2025-01-01", periods=70).strftime("%Y-%m-%d").tolist()
        target = dates[-1]
        klines = {
            "sh600001": [(d, float(i + 1), 100.0) for i, d in enumerate(dates)],
            "sz000001": [(d, float(i + 2), 100.0) for i, d in enumerate(dates)],
            "sz000002": [(d, float(400 - i), 100.0) for i, d in enumerate(dates)],
        }
        df = tc.compute_ma_stats_self(klines, [target], "now")
        row = df.iloc[0]
        assert row["ma5_above_pct"] == 66.7
        assert row["ma20_above_pct"] == 66.7
        assert row["ma60_above_pct"] == 66.7
        assert row["active_stock_cnt"] == 3
        assert row["constituent_stock_cnt"] == 3
        assert row["ma5_above_cnt"] == 2
        assert row["ma20_above_cnt"] == 2
        assert row["ma60_above_cnt"] == 2

    def test_ma_stats_old_table_gets_stock_count_columns_without_data_loss(self, tmp_path):
        """旧库 trade_ma_stats_raw 无数量列：init_schema 只补列，历史行保留、新列为空。"""
        import sqlite3
        from market_data.collectors import trade as tc
        from market_data.storage import upsert_trade_ma_statistics, read_trade_raw
        db = tmp_path / "old.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE trade_ma_stats_raw (biz_key TEXT PRIMARY KEY,"
            " trade_date TEXT NOT NULL, ma5_above_pct REAL, ma20_above_pct REAL,"
            " ma60_above_pct REAL, source TEXT, collected_at TEXT, run_id TEXT)")
        conn.execute(
            "INSERT INTO trade_ma_stats_raw VALUES('MA_20261215','2026-12-15',"
            "66.7,50.1,40.2,'legu','2026-12-15 18:00:00','old')")
        conn.commit()
        conn.close()
        storage.init_schema(db)
        got = read_trade_raw(db, "ma_stats", "2026-12-15", "2026-12-15")
        assert len(got) == 1 and float(got.iloc[0]["ma60_above_pct"]) == 40.2
        assert pd.isna(got.iloc[0]["active_stock_cnt"])
        new = pd.DataFrame([{
            "trade_date": "2026-12-25", "ma5_above_pct": 13.9,
            "ma20_above_pct": 23.0, "ma60_above_pct": 20.2,
            "ma5_above_cnt": 5070, "ma20_above_cnt": 5002, "ma60_above_cnt": 4821,
            "active_stock_cnt": 5077, "constituent_stock_cnt": 5224,
            "source": tc.SOURCE_MA_STATS_SELF, "collected_at": "2026-12-28 22:00:00",
        }])
        assert upsert_trade_ma_statistics(db, new, "r1") == 1
        got = read_trade_raw(db, "ma_stats", "2026-12-25", "2026-12-25")
        assert int(got.iloc[0]["ma5_above_cnt"]) == 5070
        assert int(got.iloc[0]["ma20_above_cnt"]) == 5002
        assert int(got.iloc[0]["ma60_above_cnt"]) == 4821
        assert int(got.iloc[0]["active_stock_cnt"]) == 5077
        assert int(got.iloc[0]["constituent_stock_cnt"]) == 5224

    def test_ma_stats_old_stock_cnt_columns_renamed_to_above_cnt(self, tmp_path):
        """旧表三列为 ma*_stock_cnt（窗口统计股票数）：init_schema 改名为 ma*_above_cnt，值先保留待回填。"""
        import sqlite3
        from market_data.storage import init_schema, read_trade_raw
        db = tmp_path / "old2.db"
        conn = sqlite3.connect(db)
        conn.execute(
            "CREATE TABLE trade_ma_stats_raw (biz_key TEXT PRIMARY KEY,"
            " trade_date TEXT NOT NULL, ma5_above_pct REAL, ma20_above_pct REAL,"
            " ma60_above_pct REAL, ma5_stock_cnt INTEGER, ma20_stock_cnt INTEGER,"
            " ma60_stock_cnt INTEGER, active_stock_cnt INTEGER, constituent_stock_cnt INTEGER,"
            " source TEXT, collected_at TEXT, run_id TEXT)")
        conn.execute(
            "INSERT INTO trade_ma_stats_raw VALUES('MA_20261225','2026-12-25',13.9,23.0,"
            "20.2,5214,5212,5205,5216,5224,'self','2026-12-25 18:00:00','r')")
        conn.commit()
        conn.close()
        init_schema(db)
        got = read_trade_raw(db, "ma_stats", "2026-12-25", "2026-12-25")
        assert len(got) == 1
        assert int(got.iloc[0]["ma5_above_cnt"]) == 5214
        assert int(got.iloc[0]["ma20_above_cnt"]) == 5212
        assert int(got.iloc[0]["ma60_above_cnt"]) == 5205
        assert int(got.iloc[0]["active_stock_cnt"]) == 5216
        assert int(got.iloc[0]["constituent_stock_cnt"]) == 5224
        with sqlite3.connect(db) as conn2:
            cols = {r[1] for r in conn2.execute("PRAGMA table_info(trade_ma_stats_raw)")}
        assert not ({"ma5_stock_cnt", "ma20_stock_cnt", "ma60_stock_cnt"} & cols)

    def test_self_klines_cache_shared_between_high_low_and_ma_stats(self, tmp_path, monkeypatch):
        from market_data.collectors import trade as tc
        db = tmp_path / "t.db"
        storage.init_schema(db)
        dates = pd.bdate_range("2025-01-01", periods=70).strftime("%Y-%m-%d").tolist()
        codes = ["sh600001", "sz000001", "sz000002"]
        calls: list[str] = []

        def fake_tx(code, beg, end, retries=3, retry_interval=0.5):
            calls.append(code)
            if code == "sh600001":
                return [(d, float(i + 1), 100.0) for i, d in enumerate(dates)]
            if code == "sz000001":
                return [(d, float(70 - i), 100.0) for i, d in enumerate(dates)]
            return [(d, 10.0, 100.0) for d in dates]

        monkeypatch.setattr(tc, "_snapshot_high_low_universe",
                            lambda db_path, end: ("2025-04-10", codes, "2025-01-01"))
        monkeypatch.setattr(tc, "_fetch_tx_kline", fake_tx)
        monkeypatch.setattr(tc, "HIGH_LOW_MIN_KLINE_CODES", 1)
        monkeypatch.setattr(tc, "HIGH_LOW_MIN_ACTIVE", 1)
        cache: dict = {}
        targets = [dates[-1]]
        hi_df, hi_info = tc._self_calc_high_low(
            targets, db_path=db, collected_at="now", retries=1, cache=cache)
        first_calls = len(calls)
        assert not hi_df.empty and first_calls > 0
        ma_df, ma_info = tc._self_calc_ma_stats(
            targets, db_path=db, collected_at="now", retries=1, cache=cache)
        # 第二次命中同一任务缓存，不再请求腾讯日K
        assert len(calls) == first_calls
        assert not ma_df.empty and ma_info["fetched"] == len(codes)
        assert hi_info["rows"] == 1 and ma_info["rows"] == 1

    def test_collect_ma_stats_splits_legu_and_self_and_preserves_legu(self, tmp_path, monkeypatch):
        from market_data.collectors import trade as tc
        from market_data.storage import init_schema, upsert_trade_ma_statistics, read_trade_raw
        db = tmp_path / "t.db"
        init_schema(db)
        old_legu = pd.DataFrame([{
            "trade_date": "2026-12-15", "ma5_above_pct": 66.7,
            "ma20_above_pct": 50.1, "ma60_above_pct": 40.2,
            "source": tc.SOURCE_MA_STATS, "collected_at": "2026-12-24 19:24:10",
        }])
        assert upsert_trade_ma_statistics(db, old_legu, "old") == 1
        monkeypatch.setattr(tc, "high_low_self_cutoff", lambda: "2026-12-15")
        monkeypatch.setattr(tc, "trade_dates_between",
                            lambda s, e: ["2026-12-14", "2026-12-15", "2026-12-16"])
        monkeypatch.setattr(tc, "_fetch_legu_ma_stats", lambda r, i: [
            {"date": "2026-12-14", "value5": 73, "value20": 50, "value60": 19}])
        seen = {}

        def fake_self(dates, **kwargs):
            seen["dates"] = dates
            seen["cache"] = kwargs.get("cache")
            return pd.DataFrame([{
                "trade_date": dates[0], "ma5_above_pct": 13.1,
                "ma20_above_pct": 25.8, "ma60_above_pct": 14.4,
                "ma5_above_cnt": 4990, "ma20_above_cnt": 4920, "ma60_above_cnt": 4750,
                "active_stock_cnt": 4998, "constituent_stock_cnt": 5224,
                "source": tc.SOURCE_MA_STATS_SELF, "collected_at": kwargs["collected_at"],
            }]), {"rows": 1, "reason": ""}

        monkeypatch.setattr(tc, "_self_calc_ma_stats", fake_self)
        cache: dict = {}
        out = tc._collect_ma_stats("2026-12-14", "2026-12-16", retries=1,
                                   retry_interval=0, monitor=None,
                                   collected_at="2026-12-26 18:00:00", db_path=str(db),
                                   self_cache=cache)
        assert seen["dates"] == ["2026-12-16"] and seen["cache"] is cache
        assert out["trade_date"].tolist() == ["2026-12-14", "2026-12-16"]
        by_day = out.set_index("trade_date")
        assert by_day.loc["2026-12-14", "ma5_above_pct"] == 73.0
        assert by_day.loc["2026-12-14", "source"] == tc.SOURCE_MA_STATS
        assert by_day.loc["2026-12-16", "ma5_above_pct"] == 13.1
        assert by_day.loc["2026-12-16", "ma60_above_pct"] == 14.4
        assert by_day.loc["2026-12-16", "ma5_above_cnt"] == 4990
        assert by_day.loc["2026-12-16", "ma20_above_cnt"] == 4920
        assert by_day.loc["2026-12-16", "ma60_above_cnt"] == 4750
        assert by_day.loc["2026-12-16", "active_stock_cnt"] == 4998
        assert by_day.loc["2026-12-16", "constituent_stock_cnt"] == 5224
        assert pd.isna(by_day.loc["2026-12-14", "active_stock_cnt"])
        assert pd.isna(by_day.loc["2026-12-14", "ma5_above_cnt"])
        assert out.attrs["notes"] == ""
        got = read_trade_raw(db, "ma_stats", "2026-12-15", "2026-12-15")
        assert float(got.iloc[0]["ma5_above_pct"]) == 66.7
        assert got.iloc[0]["source"] == tc.SOURCE_MA_STATS

    def test_collect_ma_stats_recent_window_uses_self_without_legu(self, tmp_path, monkeypatch):
        from market_data.collectors import trade as tc
        from market_data.storage import init_schema
        db = tmp_path / "t.db"
        init_schema(db)
        monkeypatch.setattr(tc, "high_low_self_cutoff", lambda: "2026-11-25")
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-25"])
        legu_called = {"n": 0}

        def boom(r, i):
            legu_called["n"] += 1
            raise AssertionError("近30日不应请求乐咕")

        monkeypatch.setattr(tc, "_fetch_legu_ma_stats", boom)

        def fake_self(dates, **kwargs):
            return pd.DataFrame([{
                "trade_date": dates[0], "ma5_above_pct": 13.1,
                "ma20_above_pct": 25.8, "ma60_above_pct": 14.4,
                "source": tc.SOURCE_MA_STATS_SELF, "collected_at": kwargs["collected_at"],
            }]), {"rows": 1, "reason": ""}

        monkeypatch.setattr(tc, "_self_calc_ma_stats", fake_self)
        out = tc._collect_ma_stats("2026-12-25", "2026-12-25", retries=1,
                                   retry_interval=0, monitor=None,
                                   collected_at="2026-12-26 18:00:00", db_path=str(db))
        assert legu_called["n"] == 0
        assert len(out) == 1 and out.iloc[0]["ma5_above_pct"] == 13.1
        assert out.iloc[0]["source"] == tc.SOURCE_MA_STATS_SELF
        assert out.attrs["notes"] == ""

    def test_collect_ma_stats_legu_failure_is_explicit_in_monitor_and_notes(self, tmp_path,
                                                                             monkeypatch, caplog):
        import logging as _logging
        from market_data.collectors import trade as tc
        from market_data.monitoring import Monitor
        db = tmp_path / "t.db"
        monkeypatch.setattr(tc, "high_low_self_cutoff", lambda: "2026-12-20")
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-10"])

        def boom(r, i):
            raise RuntimeError("legu ma masked")

        monkeypatch.setattr(tc, "_fetch_legu_ma_stats", boom)
        self_called = {"n": 0}

        def fake_self(*a, **k):
            self_called["n"] += 1
            return tc._empty_ma_stats_df(), {"rows": 0, "reason": "不应走到自算"}

        monkeypatch.setattr(tc, "_self_calc_ma_stats", fake_self)
        mon = Monitor(tmp_path, run_type="interface")
        with caplog.at_level(_logging.WARNING, logger=tc.__name__):
            out = tc._collect_ma_stats("2026-12-10", "2026-12-10", retries=1,
                                       retry_interval=0, monitor=mon,
                                       collected_at="2026-12-26 18:00:00", db_path=str(db))
        assert self_called["n"] == 0
        assert out.empty
        assert "乐咕接口失败" in out.attrs["notes"] and "legu ma masked" in out.attrs["notes"]
        assert "legu ma masked" in out.attrs["legu_error"]
        rec = mon.records[-1]
        assert rec["status"] == "failed" and rec["interface_key"] == "trade.ma_stats"
        assert "乐咕接口失败" in rec["error"] and "legu ma masked" in rec["error"]
        params = json.loads(rec["params"])
        assert params["self_cutoff"] == "2026-12-20"
        assert params["legu_days"] == 1 and params["self_days"] == 0
        assert params["legu_missing_count"] == 1
        assert "legu ma masked" in params["legu_error"]
        assert "采集失败" in caplog.text

    def test_collect_ma_stats_self_failure_is_explicit_in_monitor_and_notes(self, tmp_path,
                                                                             monkeypatch, caplog):
        import logging as _logging
        from market_data.collectors import trade as tc
        from market_data.monitoring import Monitor
        db = tmp_path / "t.db"
        monkeypatch.setattr(tc, "high_low_self_cutoff", lambda: "2026-11-25")
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-12-25"])
        monkeypatch.setattr(tc, "_fetch_legu_ma_stats",
                            lambda r, i: (_ for _ in ()).throw(AssertionError("不应请求乐咕")))

        def fake_self(dates, **kwargs):
            return tc._empty_ma_stats_df(), {
                "rows": 0, "reason": "腾讯前复权日K覆盖不足：成功 10/5224 只（低于完整度闸门 4800）"}

        monkeypatch.setattr(tc, "_self_calc_ma_stats", fake_self)
        mon = Monitor(tmp_path, run_type="interface")
        with caplog.at_level(_logging.WARNING, logger=tc.__name__):
            out = tc._collect_ma_stats("2026-12-25", "2026-12-25", retries=1,
                                       retry_interval=0, monitor=mon,
                                       collected_at="2026-12-26 18:00:00", db_path=str(db))
        assert out.empty
        assert "自算失败：腾讯前复权日K覆盖不足" in out.attrs["notes"]
        rec = mon.records[-1]
        assert rec["status"] == "failed" and rec["interface_key"] == "trade.ma_stats"
        params = json.loads(rec["params"])
        assert params["self_days"] == 1 and params["self_missing_count"] == 1
        assert "腾讯前复权日K覆盖不足" in params["self_error"]
        assert "自算缺失 1 日" in caplog.text

    def test_finish_trade_writes_ma_stats_and_collection_stats(self, base, config, db_path, caplog):
        from market_data.collectors import trade as tc
        import logging as _logging
        mon = Monitor(base, run_type="scheduled", db_path=db_path)
        mon.records = [{"interface_key": "trade.ma_stats", "status": "success", "rows": 1}]
        df = pd.DataFrame([{
            "trade_date": "2026-12-25", "ma5_above_pct": 13.9,
            "ma20_above_pct": 23.0, "ma60_above_pct": 20.2,
            "source": tc.SOURCE_MA_STATS_SELF, "collected_at": "2026-12-26 18:00:00",
        }])
        df.attrs["notes"] = "乐咕未覆盖 1 个早于自算窗口的交易日"
        with caplog.at_level(_logging.WARNING, logger=main.logger.name):
            written = main._finish_trade(mon, {"ma_stats": df}, config)
        assert written["ma_stats"] == 1
        got = storage.read_trade_raw(db_path, "ma_stats")
        assert len(got) == 1 and float(got.iloc[0]["ma5_above_pct"]) == 13.9
        stats = storage.read_collection_stats(db_path)
        assert "ma_stats" in set(stats.loc[stats["category"] == "交易", "code"])
        assert "5/20/60日均线统计采集说明" in caplog.text


class TestHs300DrawdownCollect:
    """沪深300回撤超50%占比：乐咕解析、250日回撤自算口径、遮罩日补齐与失败记录。"""

    def test_parse_hs300_dd_rows_and_close_map(self):
        from market_data.collectors import trade as tc
        payload = {
            "dates": ["2026-08-03", "2026-08-04", "2026-08-05", "2026-08-06"],
            "close": [4543.18, 4600.93, 4658.15, 4651.31],
            "ratio": [7.02, None, None, None],
            "overCount": [21, None, None, None],
            "totalCount": [299, None, None, None],
            "latestDate": "2026-08-03", "maskFromDate": "2026-08-04",
        }
        df, close_map = tc.parse_hs300_dd_rows(
            payload, "2026-08-01", "2026-08-06", "2026-08-06 18:00:00")
        assert list(df.columns) == ["trade_date", *tc.HS300_DD_COLUMNS,
                                    "source", "collected_at"]
        assert len(df) == 1
        row = df.iloc[0]
        assert (row["dd50_ratio"], row["dd50_count"], row["valid_count"],
                row["hs300_close"]) == (7.02, 21, 299, 4543.18)
        assert row["source"] == tc.SOURCE_HS300_DD
        assert len(close_map) == 4 and close_map["2026-08-04"] == 4600.93

    def test_compute_hs300_dd_self_strict_and_lookback(self):
        from market_data.collectors import trade as tc
        dates = pd.bdate_range("2024-01-01", periods=300).strftime("%Y-%m-%d").tolist()
        target = dates[-1]
        # A: 从 200 跌到 100（相对最高峰回撤 50%，不严格大于）→ 不计
        # B: 从 200 跌到 99（回撤 50.5%）→ 计入
        # C: 从 100 涨到 200 → 不计
        # D: 上市仅 10 日：不足 250 日历史 → 剔除出分母与分子
        # E: 当日停牌 volume=0 → 剔除
        peak_i = len(dates) - tc.HS300_DD_LOOKBACK_DAYS
        klines = {
            "sh600001": [(d, 200.0 if i == peak_i else 100.0, 100.0)
                         for i, d in enumerate(dates)],
            "sh600002": [(d, 200.0 if i == peak_i else 99.0, 100.0)
                         for i, d in enumerate(dates)],
            "sh600003": [(d, float(100 + i), 100.0) for i, d in enumerate(dates)],
            "sh600004": [(d, float(i + 1), 100.0) for i, d in enumerate(dates[-10:])],
            "sh600005": [(d, 100.0, 0.0 if d == target else 100.0) for d in dates],
        }
        df = tc.compute_hs300_dd_self(klines, [target], "2026-08-04 18:00:00",
                                      {target: 4600.93})
        assert len(df) == 1
        row = df.iloc[0]
        assert row["dd50_count"] == 1     # 仅 B
        assert row["valid_count"] == 3    # A/B/C（D 历史不足，E 停牌）
        assert row["dd50_ratio"] == round(1 / 3 * 100, 2)
        assert row["hs300_close"] == 4600.93
        assert row["source"] == tc.SOURCE_HS300_DD_SELF
        assert tc.compute_hs300_dd_self(klines, [dates[0]], "now").empty

    def test_compute_hs300_dd_self_250_day_window(self):
        from market_data.collectors import trade as tc
        dates = pd.bdate_range("2024-01-01", periods=300).strftime("%Y-%m-%d").tolist()
        target = dates[-1]
        # 第 0 日 200 在 250 日窗口之外，不应作为最高收盘
        klines = {"sh600001": [(d, 200.0 if i == 0 else 100.0, 100.0)
                               for i, d in enumerate(dates)]}
        df = tc.compute_hs300_dd_self(klines, [target], "now")
        assert df.iloc[0]["dd50_count"] == 0 and df.iloc[0]["dd50_ratio"] == 0.0

    def test_collect_hs300_dd_splits_legu_and_self_and_preserves_legu(self, tmp_path, monkeypatch):
        from market_data.collectors import trade as tc
        from market_data.storage import init_schema, upsert_trade_hs300_drawdown, read_trade_raw
        db = tmp_path / "t.db"
        init_schema(db)
        old_legu = pd.DataFrame([{
            "trade_date": "2026-08-04", "dd50_ratio": 6.35,
            "dd50_count": 19, "valid_count": 299, "hs300_close": 4600.93,
            "source": tc.SOURCE_HS300_DD, "collected_at": "2026-08-04 18:00:00",
        }])
        assert upsert_trade_hs300_drawdown(db, old_legu, "old") == 1
        payload = {
            "dates": ["2026-08-03"], "close": [4543.18],
            "ratio": [7.02], "overCount": [21], "totalCount": [299],
            "latestDate": "2026-08-03", "maskFromDate": "2026-08-04",
        }
        monkeypatch.setattr(tc, "_fetch_legu_hs300_dd", lambda r, i: payload)
        monkeypatch.setattr(tc, "trade_dates_between",
                            lambda s, e: ["2026-08-03", "2026-08-04", "2026-08-05"])
        seen = {}

        def fake_self(dates, **kwargs):
            seen["dates"] = dates
            seen["close_map"] = kwargs.get("close_map")
            return pd.DataFrame([{
                "trade_date": dates[0], "dd50_ratio": 5.69, "dd50_count": 17,
                "valid_count": 299, "hs300_close": 4658.15,
                "source": tc.SOURCE_HS300_DD_SELF,
                "collected_at": kwargs["collected_at"],
            }]), {"rows": 1, "reason": ""}

        monkeypatch.setattr(tc, "_self_calc_hs300_dd", fake_self)
        out = tc._collect_hs300_dd("2026-08-03", "2026-08-05", retries=1,
                                   retry_interval=0, monitor=None,
                                   collected_at="2026-12-29 18:00:00", db_path=str(db))
        assert seen["dates"] == ["2026-08-05"]
        assert seen["close_map"]["2026-08-03"] == 4543.18
        assert out["trade_date"].tolist() == ["2026-08-03", "2026-08-05"]
        by_day = out.set_index("trade_date")
        assert by_day.loc["2026-08-03", "dd50_ratio"] == 7.02
        assert by_day.loc["2026-08-03", "source"] == tc.SOURCE_HS300_DD
        assert by_day.loc["2026-08-05", "dd50_ratio"] == 5.69
        assert out.attrs["notes"] == ""
        got = read_trade_raw(db, "hs300_dd", "2026-08-04", "2026-08-04")
        assert float(got.iloc[0]["dd50_ratio"]) == 6.35
        assert got.iloc[0]["source"] == tc.SOURCE_HS300_DD

    def test_collect_hs300_dd_legu_failure_is_explicit(self, tmp_path, monkeypatch, caplog):
        import logging as _logging
        from market_data.collectors import trade as tc
        from market_data.monitoring import Monitor
        monkeypatch.setattr(tc, "_fetch_legu_hs300_dd",
                            lambda r, i: (_ for _ in ()).throw(RuntimeError("legu dd masked")))
        monkeypatch.setattr(tc, "trade_dates_between", lambda s, e: ["2026-08-03"])
        self_called = {"n": 0}

        def fake_self(*a, **k):
            self_called["n"] += 1
            return tc._empty_hs300_dd_df(), {"rows": 0, "reason": "不应走到自算"}

        monkeypatch.setattr(tc, "_self_calc_hs300_dd", fake_self)
        mon = Monitor(tmp_path, run_type="interface")
        with caplog.at_level(_logging.WARNING, logger=tc.__name__):
            out = tc._collect_hs300_dd("2026-08-03", "2026-08-03", retries=1,
                                       retry_interval=0, monitor=mon,
                                       collected_at="2026-12-29 18:00:00", db_path=str(tmp_path / "t.db"))
        assert self_called["n"] == 0 and out.empty
        assert "legu dd masked" in out.attrs["notes"]
        rec = mon.records[-1]
        assert rec["status"] == "failed" and rec["interface_key"] == "trade.hs300_dd"
        assert "legu dd masked" in rec["error"]
        assert "采集失败" in caplog.text

    def test_finish_trade_writes_hs300_dd(self, base, config, db_path, caplog):
        from market_data.collectors import trade as tc
        import logging as _logging
        from market_data import pipeline as main
        mon = Monitor(base, run_type="scheduled", db_path=db_path)
        mon.records = [{"interface_key": "trade.hs300_dd", "status": "success", "rows": 1}]
        df = pd.DataFrame([{
            "trade_date": "2026-12-29", "dd50_ratio": 5.69, "dd50_count": 17,
            "valid_count": 299, "hs300_close": 3912.01,
            "source": tc.SOURCE_HS300_DD_SELF, "collected_at": "2026-12-29 18:00:00",
        }])
        df.attrs["notes"] = "乐咕未覆盖 1 个交易日"
        with caplog.at_level(_logging.WARNING, logger=main.logger.name):
            written = main._finish_trade(mon, {"hs300_dd": df}, config)
        assert written["hs300_dd"] == 1
        got = storage.read_trade_raw(db_path, "hs300_dd")
        assert len(got) == 1 and float(got.iloc[0]["dd50_ratio"]) == 5.69
        stats = storage.read_collection_stats(db_path)
        assert "hs300_dd" in set(stats.loc[stats["category"] == "交易", "code"])
        assert "沪深300回撤超50%占比采集说明" in caplog.text



class TestTradeRangePercentile:
    """图5/图6 所选区间分位口径：全样本线性插值 + 当前值中位秩百分位，切换区间即重算。"""

    def test_range_window_stats_linear_quantile_and_midrank(self):
        from market_data.processors.dashboard import range_window_stats
        dates = [f"2026-01-{i:02d}" for i in range(1, 11)]
        vals = [1, 2, 3, 4, 5, 6, 7, 8, 9, 10]
        st = range_window_stats(dates, vals)
        # numpy.percentile linear: p10=1.9, p50=5.5, p90=9.1
        assert st["p10"] == 1.9 and st["p50"] == 5.5 and st["p90"] == 9.1
        assert st["value"] == 10 and st["n"] == 10
        # 中位秩：低于 10 的有 9 个、等于的有 1 个 -> (9 + 0.5)/10*100 = 95
        assert st["cur_pct"] == 95.0
        # 空样本
        empty = range_window_stats([], [])
        assert empty["p10"] is None and empty["cur_pct"] is None and empty["n"] == 0

    def test_range_window_stats_breaks_exclude_pre_break_samples(self):
        from market_data.processors.dashboard import range_window_stats
        dates = ["2023-08-25", "2023-08-28", "2023-08-29", "2023-08-30"]
        vals = [50.0, 8.0, 9.0, 10.0]
        st = range_window_stats(dates, vals, breaks=["2023-08-28"])
        assert st["n"] == 3
        assert st["p10"] == 8.2 and st["p50"] == 9.0 and st["p90"] == 9.8
        assert st["cur_pct"] == round((2 + 0.5) / 3 * 100, 2)
        # 所选区间全在断点前 -> 样本为空
        before = range_window_stats(dates[:1], vals[:1], breaks=["2023-08-28"])
        assert before["p10"] is None

    def test_trade_charts_turnover_and_financing_pct_use_selected_window(self):
        dates = [f"2026-01-{i:02d}" for i in range(1, 21)]
        rows = []
        for idx, d in enumerate(dates):
            rows.append({
                "trade_date": d,
                "turnover_rate": 0.8 + idx * 0.02,
                "financing_buy_pct": 7.0 + idx * 0.1,
            })
        df = pd.DataFrame(rows)
        c60 = {c["id"]: c for c in build_trade_charts(df, days=10)}
        c120 = {c["id"]: c for c in build_trade_charts(df, days=20)}
        for cid, main_name in (("trade_turnover", "自由流通换手率"),
                               ("trade_financing_pct", "融资买入额占比")):
            ch = c60[cid]
            assert len(ch["y_axes"]) == 1
            assert [s["name"] for s in ch["series"]] == [main_name]
            assert [ln["label"].split()[0] for ln in ch["mark_lines"]] == ["90", "50", "10"]
            assert all("分位" in ln["label"] and "%" in ln["label"] for ln in ch["mark_lines"])
            assert len(ch["mark_areas"]) == 1 and ch["mark_areas"][0]["y0"] <= ch["mark_areas"][0]["y1"]
            assert ch["stats"]["n"] == 10 and ch["stats"]["cur_pct"] == 95.0
            # 切换区间：样本数、分位值、当前百分位均随新区间重算
            assert c120[cid]["stats"]["n"] == 20
            assert c120[cid]["stats"]["cur_pct"] == 97.5
            assert c120[cid]["mark_areas"][0]["y0"] != ch["mark_areas"][0]["y0"]
