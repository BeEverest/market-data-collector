"""全A个股快照采集：代码迁移、K线解析、按日构建与残缺闸门。"""
from __future__ import annotations

import pandas as pd

from market_data.collectors import snapshot


def test_to_mcp_code_migrates_beijing_legacy_codes():
    assert snapshot.to_mcp_code("bj430017") == "920017.BJ"
    assert snapshot.to_mcp_code("sh600000") == "600000.SH"
    assert snapshot.to_mcp_code("sz000001") == "000001.SZ"
    assert snapshot.to_mcp_code("600000") == "600000.SH"


def test_parse_kline_row_converts_lots_to_shares():
    line = "2026-12-02,10.0,10.26,10.3,10.1,728977,749426325.0,0,0.0,10.2,10.4,100"
    got = snapshot.parse_kline_row(line, "2026-12-02")
    assert got == {
        "last_price": 10.26,
        "volume": 72897700,
        "amount": 749426325.0,
        "pct_change": 0.0,
    }
    assert snapshot.parse_kline_row(line, "2026-12-01") is None


def test_workdays_skips_weekend():
    days = snapshot._workdays("2026-11-26", "2026-12-02")
    assert days == ["2026-11-26", "2026-11-27", "2026-11-30",
                    "2026-12-01", "2026-12-02"]


def _history(db_path, start, end, **kwargs):
    """调用统一的内部补数函数，只取 DataFrame 部分。"""
    frame, _meta = snapshot._collect_history(
        start, end, db_path=db_path, workers=kwargs.get("workers", 12),
        retries=kwargs.get("retries", 3),
        collected_at=kwargs.get("collected_at", "2026-12-04 00:00:00"),
        min_rows=kwargs.get("min_rows"))
    return frame


def test_collect_snapshot_requires_db_and_codes(monkeypatch):
    assert _history("", "2026-11-26", "2026-11-26").empty

    class _Conn:
        def execute(self, sql):
            return []

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(snapshot.storage, "connect", lambda path: _Conn())
    assert _history("/tmp/x.db", "2026-11-26", "2026-11-26").empty


def test_collect_snapshot_builds_rows(monkeypatch):
    class _Conn:
        def execute(self, sql):
            if "name" in sql:
                return [{"code": "600000", "name": "浦发银行"}]
            return [("600000",), ("000001",)]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(snapshot.storage, "connect", lambda path: _Conn())
    monkeypatch.setattr(snapshot, "fetch_history", lambda code, day, retries=3: {
        "last_price": 10.26, "volume": 100000, "amount": 1026000.0, "pct_change": 0.5,
    })

    out = _history("/tmp/x.db", "2026-11-26", "2026-11-26", min_rows=1)
    assert len(out) == 2
    assert set(out["code"]) == {"600000", "000001"}
    assert set(out["trade_date"]) == {"2026-11-26"}
    assert out.iloc[0]["source"] == snapshot.SOURCE_HIST
    assert out.iloc[0]["name"] == "浦发银行"


def test_to_sina_code_maps_exchanges():
    assert snapshot.to_sina_code("600000.SH") == "sh600000"
    assert snapshot.to_sina_code("000001.SZ") == "sz000001"
    assert snapshot.to_sina_code("920047.BJ") == "bj920047"


def test_parse_sina_daily_computes_pct_change():
    df = pd.DataFrame([
        {"date": "2026-12-02", "close": 5.0, "volume": 78688620.0,
         "amount": 391126694.0},
        {"date": "2026-12-03", "close": 5.05, "volume": 67656927.0,
         "amount": 346215418.0},
    ])
    got = snapshot.parse_sina_daily(df, "2026-12-03")
    assert got == {
        "last_price": 5.05, "volume": 67656927, "amount": 346215418.0,
        "pct_change": 1.0,
    }
    assert snapshot.parse_sina_daily(df, "2026-12-04") is None


def test_collect_snapshot_discards_truncated_day(monkeypatch):
    """残缺日（不足阈值）整日丢弃，避免少量个股污染集中度/涨跌家数。"""
    class _Conn:
        def execute(self, sql):
            if "name" in sql:
                return [{"code": "600000", "name": "浦发银行"}]
            return [("600000",), ("000001",)]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(snapshot.storage, "connect", lambda path: _Conn())
    monkeypatch.setattr(snapshot, "fetch_history", lambda code, day, retries=3: {
        "last_price": 10.26, "volume": 100000, "amount": 1026000.0, "pct_change": 0.5,
    })
    # 默认阈值 4800：2 只成功视为残缺，整日不落库。
    assert _history("/tmp/x.db", "2026-11-26", "2026-11-26").empty


def test_fetch_history_uses_sina_source(monkeypatch):
    """新浪主源成功时不再走东财，且打上新浪来源标记。"""
    monkeypatch.setattr(snapshot, "_fetch_sina", lambda code, day, start_date=None: {
        "last_price": 5.05, "volume": 67656927, "amount": 346215418.0,
        "pct_change": 1.0,
    })
    got = snapshot.fetch_history("600094.SH", "2026-12-03")
    assert got["_source"] == snapshot.SOURCE_HIST
    assert got["last_price"] == 5.05
