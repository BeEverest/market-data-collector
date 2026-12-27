"""全A个股快照采集：代码迁移、K线解析、按日构建与残缺闸门。"""
from __future__ import annotations

import inspect
import sys
import types
from datetime import datetime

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
        start, end, db_path=db_path, workers=kwargs.get("workers", snapshot.HISTORY_WORKERS_DEFAULT),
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


def test_fetch_sina_resolves_renamed_akshare_interface(monkeypatch):
    """akshare 1.20.46 起 stock_zh_a_daily 更名，补数必须解析到新名。

    旧实现直接 `ak.stock_zh_a_daily`，新版上抛 AttributeError 被 except 吞掉，
    每次都落到东财兜底；东财一断就连 5000 只全失败、整日被残缺闸门丢弃。
    """
    called = []

    def hist_sina(*, symbol, start_date, end_date, adjust):
        called.append((symbol, start_date, end_date, adjust))
        return pd.DataFrame([
            {"date": "2026-12-05", "close": 10.0, "volume": 100, "amount": 1000},
            {"date": "2026-12-08", "close": 11.0, "volume": 200, "amount": 2200},
        ])

    fake_ak = types.SimpleNamespace(stock_zh_a_hist_sina=hist_sina)
    monkeypatch.setitem(sys.modules, "akshare", fake_ak)
    got = snapshot._fetch_sina("600000.SH", "2026-12-08")
    assert called == [("sh600000", "20261201", "20261208", "")]
    assert got == {"last_price": 11.0, "volume": 200, "amount": 2200, "pct_change": 10.0}


def test_history_workers_default_is_conservative():
    """历史补数默认 4 并发、硬上限 8，避免逐股拉全 A 被源站限流。"""
    assert snapshot.HISTORY_WORKERS_DEFAULT == 4
    assert snapshot.HISTORY_WORKERS_MAX == 8
    assert inspect.signature(snapshot.collect_snapshot).parameters["workers"].default == 4
    assert snapshot._history_workers(None) == 4
    assert snapshot._history_workers(0) == 4
    assert snapshot._history_workers(1) == 1
    assert snapshot._history_workers(12) == 8
    assert snapshot._history_workers(99) == 8


def test_is_delisted_name_marks_tui_market_and_suffix():
    assert snapshot.is_delisted_name("退市锦港")
    assert snapshot.is_delisted_name("萃华退")
    assert snapshot.is_delisted_name(" *ST退 ")
    assert not snapshot.is_delisted_name("ST龙元")
    assert not snapshot.is_delisted_name("平安银行")
    assert not snapshot.is_delisted_name("")
    assert not snapshot.is_delisted_name(None)


def test_filter_active_snapshot_drops_suspended_and_delisted():
    df = pd.DataFrame([
        {"code": "000001", "name": "平安银行", "volume": 1000, "amount": 10000.0},
        {"code": "000610", "name": "*ST西旅", "volume": 0, "amount": 0.0},
        {"code": "600000", "name": "浦发银行", "volume": None, "amount": None},
        {"code": "600190", "name": "退市锦港", "volume": 5000, "amount": 50000.0},
    ])
    got = snapshot.filter_active_snapshot(df)
    assert got["code"].tolist() == ["000001"]
    assert snapshot.filter_active_snapshot(pd.DataFrame()).empty
    assert snapshot.filter_active_snapshot(None).empty


def test_collect_history_excludes_delisted_codes_and_suspended_rows(monkeypatch):
    """历史补数：代码池剔除退市股；当日停牌（volume<=0）的成功返回也过滤掉。"""
    class _Conn:
        def execute(self, sql):
            if "name" in sql:
                return [
                    {"code": "600000", "name": "浦发银行"},
                    {"code": "000001", "name": "平安银行"},
                    {"code": "600190", "name": "退市锦港"},
                ]
            return [("600000",), ("000001",), ("600190",)]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    fetched: list[str] = []

    def fake_fetch(code, day, retries=3):
        fetched.append(code)
        if code == "000001.SZ":
            return {"last_price": 0.0, "volume": 0, "amount": 0.0, "pct_change": 0.0}
        return {"last_price": 10.0, "volume": 100000, "amount": 1000000.0,
                "pct_change": 1.0}

    monkeypatch.setattr(snapshot.storage, "connect", lambda path: _Conn())
    monkeypatch.setattr(snapshot, "fetch_history", fake_fetch)

    out = _history("/tmp/x.db", "2026-12-25", "2026-12-25", min_rows=2)
    assert "600190.SH" not in fetched
    assert set(fetched) == {"600000.SH", "000001.SZ"}
    assert out["code"].tolist() == ["600000"]
    assert out.iloc[0]["name"] == "浦发银行"


def test_collect_realtime_drops_suspended_and_delisted(monkeypatch):
    raw = pd.DataFrame({
        "代码": ["000001", "600000", "000610", "600190"],
        "名称": ["平安银行", "浦发银行", "*ST西旅", "退市锦港"],
        "涨跌幅": [1.0, -1.0, 0.0, 0.0],
        "成交量": [100000, 200000, 0, 5000],
        "成交额": [1000000.0, 2000000.0, 0.0, 50000.0],
        "最新价": [10.0, 20.0, 0.0, 0.5],
        "时间戳": ["15:30:01"] * 4,
    })
    monkeypatch.setattr(snapshot, "fetch_with_retry", lambda *a, **k: raw)

    out, meta = snapshot._collect_realtime(
        "2026-12-25", "2026-12-25", retries=1, retry_interval=0,
        collected_at="2026-12-25 16:00:00", now=datetime(2026, 12, 25, 16, 0),
    )
    assert out["code"].tolist() == ["000001", "600000"]
    assert meta["status"] == "success"
    assert meta["params"]["raw_rows"] == 4
    assert meta["params"]["excluded_rows"] == 2
