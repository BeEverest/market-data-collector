"""恐贪指数采集（fear_greed）单元测试：解析过滤、首次回填、失败监控。"""
from __future__ import annotations

import pandas as pd
import pytest
import requests

from market_data.collectors import trade as trade_collector


class _FakeMonitor:
    def __init__(self):
        self.records = []

    def record(self, **kw):
        self.records.append(kw)


def _payload():
    return {"history": [
        {"date": "2026-12-29", "value": 21.11},
        {"date": "2026-12-30", "value": 26.67},
        {"date": "2026-12-31", "value": 35.78},
        {"date": "2026-12-28", "value": "10.61"},
    ], "value": 35.78, "date": "2026-12-31"}


def _fake_resp(payload):
    class FakeResp:
        def raise_for_status(self):
            pass

        def json(self):
            return payload
    return FakeResp()


def test_parse_fear_greed_rows_filters_sorts_and_only_keeps_value():
    df = trade_collector.parse_fear_greed_rows(
        _payload(), "2026-12-29", "2026-12-31", "2027-01-02 17:00:00")
    assert list(df.columns) == ["trade_date", "fear_greed", "source", "collected_at"]
    assert list(df["trade_date"]) == ["2026-12-29", "2026-12-30", "2026-12-31"]
    assert list(df["fear_greed"]) == [21.11, 26.67, 35.78]
    assert set(df["source"]) == {trade_collector.SOURCE_FEAR_GREED}
    assert "上证指数" not in "".join(df.columns)


def test_parse_fear_greed_rows_skips_invalid_entries():
    df = trade_collector.parse_fear_greed_rows({"history": [
        {"date": "2026-12-28", "value": None},
        {"date": "2026-12-29", "value": "nan"},
        {"date": "", "value": 10},
        {"date": "2026-12-30", "value": 26.67},
        "bad",
    ]}, None, None, "t")
    assert list(df["trade_date"]) == ["2026-12-30"]
    assert trade_collector.parse_fear_greed_rows({}, None, None, "t").empty


def test_collect_fear_greed_filters_range_and_reports(monkeypatch):
    calls = []

    def fake_get(url, **kw):
        calls.append((url, kw))
        return _fake_resp(_payload())

    monkeypatch.setattr(requests, "get", fake_get)
    mon = _FakeMonitor()
    df = trade_collector._collect_fear_greed(
        "2026-12-30", "2026-12-31", retries=1, retry_interval=0,
        monitor=mon, collected_at="2027-01-02 17:00:00")
    assert len(calls) == 1 and calls[0][0] == trade_collector.FUNDDB_FEAR_GREED_API
    assert list(df["trade_date"]) == ["2026-12-30", "2026-12-31"]
    assert mon.records and mon.records[0]["interface_key"] == "trade.fear_greed"
    assert mon.records[0]["status"] == "success"
    assert mon.records[0]["rows"] == 2


def test_collect_fear_greed_backfills_all_history_when_db_empty(monkeypatch, tmp_path):
    from market_data import storage

    db = tmp_path / "fear_greed.db"
    storage.init_schema(str(db))
    monkeypatch.setattr(requests, "get", lambda *a, **k: _fake_resp(_payload()))
    df = trade_collector._collect_fear_greed(
        "2026-12-31", "2026-12-31", retries=1, retry_interval=0,
        monitor=None, collected_at="t", db_path=str(db))
    # 首次（库内无数据）自动回填全部历史，不受单日区间限制
    assert list(df["trade_date"]) == ["2026-12-28", "2026-12-29", "2026-12-30", "2026-12-31"]
    storage.upsert_trade_fear_greed(str(db), df, "test")
    # 第二次库里已有数据 → 按传入区间增量
    df2 = trade_collector._collect_fear_greed(
        "2026-12-31", "2026-12-31", retries=1, retry_interval=0,
        monitor=None, collected_at="t", db_path=str(db))
    assert list(df2["trade_date"]) == ["2026-12-31"]


def test_collect_fear_greed_failure_recorded(monkeypatch):
    def boom(*a, **k):
        raise RuntimeError("网络错误")

    monkeypatch.setattr(requests, "get", boom)
    mon = _FakeMonitor()
    df = trade_collector._collect_fear_greed(
        "2026-12-31", "2026-12-31", retries=2, retry_interval=0,
        monitor=mon, collected_at="t")
    assert df.empty
    assert mon.records[-1]["interface_key"] == "trade.fear_greed"
    assert mon.records[-1]["status"] == "failed"


def test_sources_and_catalog_include_fear_greed():
    assert "fear_greed" in trade_collector.SOURCES_KEYS
    item = next(c for c in trade_collector.catalog() if c["code"] == "fear_greed")
    assert item["name"] == "恐贪指数" and item["unit"] == "分"
