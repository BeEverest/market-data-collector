"""实时快照日期锚定：禁止把盘中值错标到上一交易日。"""
from __future__ import annotations

from datetime import datetime

import pandas as pd

from market_data.collectors import trade as trade_collector
from market_data.collectors.trade import _snapshot_trade_date


class TestSnapshotTradeDate:
    def test_full_date_timestamp_wins(self):
        df = pd.DataFrame({"时间戳": ["2026-11-25 15:30:01", "2026-11-25 15:30:02"]})
        got = _snapshot_trade_date(df, datetime(2026, 11, 26, 10, 30))
        assert got == "2026-11-25"

    def test_intraday_pure_time_never_backfills_previous_day(self):
        df = pd.DataFrame({"时间戳": ["10:28:59", "10:29:00"]})
        assert _snapshot_trade_date(df, datetime(2026, 11, 26, 10, 29)) == ""

    def test_after_close_pure_time_uses_today(self):
        df = pd.DataFrame({"时间戳": ["15:30:01", "15:30:01"]})
        assert _snapshot_trade_date(df, datetime(2026, 11, 26, 15, 30)) == "2026-11-26"

    def test_weekend_after_close_still_rejected(self):
        df = pd.DataFrame({"时间戳": ["15:30:01", "15:30:01"]})
        assert _snapshot_trade_date(df, datetime(2026, 11, 28, 15, 30)) == ""


class _FakeMonitor:
    def __init__(self):
        self.records = []

    def record(self, **kwargs):
        self.records.append(kwargs)


def test_collect_snapshot_skips_before_close_without_failure(monkeypatch):
    """盘中（当日）不调用快照接口，也不产出失败监控；避免错标到上一交易日。"""
    monkeypatch.setattr(trade_collector, "_snapshot_market_closed", lambda now=None: False)
    mon = _FakeMonitor()
    today = datetime.now().date().isoformat()

    out = trade_collector._collect_snapshot(
        today, today, retries=1, retry_interval=0,
        monitor=mon, collected_at=f"{today} 12:54:21",
    )

    assert out.empty
    assert len(mon.records) == 1
    assert mon.records[0]["status"] == "success"
    assert mon.records[0]["params"]["skipped"] is True
    assert "不回退" in mon.records[0]["params"]["reason"]


def test_collect_snapshot_history_bypasses_close_guard(monkeypatch):
    """明确指定的历史交易日走补数路径，不受收盘保护拦截，也不调用实时接口。"""
    import market_data.collectors.snapshot_history as snapshot_history

    called: dict = {}
    fake = pd.DataFrame([{
        "trade_date": "2026-11-26", "code": "600000", "name": "浦发银行",
        "pct_change": 0.0, "volume": 100, "amount": 1000.0,
        "last_price": 10.2, "source": "hist", "collected_at": "2026-12-03 11:00:00",
    }])

    def _fake_history(db_path, start, end, *, collected_at=None):
        called.update(db_path=db_path, start=start, end=end, collected_at=collected_at)
        return fake

    monkeypatch.setattr(snapshot_history, "collect_snapshot_history", _fake_history)
    monkeypatch.setattr(trade_collector, "_snapshot_market_closed", lambda now=None: False)
    mon = _FakeMonitor()

    out = trade_collector._collect_snapshot(
        "2026-11-26", "2026-12-02", retries=1, retry_interval=0,
        monitor=mon, collected_at="2026-12-03 11:00:00", db_path="/tmp/test.db",
    )

    assert len(out) == 1
    assert called["start"] == "2026-11-26" and called["end"] == "2026-12-02"
    assert called["db_path"] == "/tmp/test.db"
    assert mon.records[0]["params"]["mode"] == "history"
    assert mon.records[0]["rows"] == 1
