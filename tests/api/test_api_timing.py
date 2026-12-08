"""看板接口耗时监控：存储统计 + 中间件落库 + 查询/导出接口 + 前端视图。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data.api import runtime, state
from market_data import app as asgi_app
@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    with TestClient(asgi_app) as c:
        yield c


def _seed(db_path, n=6):
    rows = []
    caches = ["memory", "ads", "miss", "memory", "ads", "error"]
    for i in range(n):
        rows.append({
            "biz_key": f"timing-{i}",
            "req_time": f"2026-12-02 10:00:{i:02d}",
            "path": "/api/dashboard" if i % 2 == 0 else "/api/dashboard/etf-daily",
            "status_code": 500 if caches[i % len(caches)] == "error" else 200,
            "duration_ms": 100 + i * 50,
            "cache_status": caches[i % len(caches)],
            "build_ms": None,
            "resp_bytes": 1024,
            "params": '{"months":12}',
        })
    storage.append_api_timing(db_path, rows)
    return rows


class TestApiTimingStorage:
    def test_append_and_read(self, db_path):
        storage.init_schema(db_path)
        _seed(db_path, 3)
        df = storage.read_api_timing(db_path)
        assert len(df) == 3
        assert list(df["req_time"]) == sorted(df["req_time"].tolist(), reverse=True)
        assert {"biz_key", "req_time", "path", "duration_ms", "cache_status"} <= set(df.columns)

    def test_stats_summary(self, db_path):
        storage.init_schema(db_path)
        _seed(db_path, 6)
        s = storage.api_timing_stats(db_path)
        assert s["total"] == 6
        assert s["success"] == 5 and s["failed"] == 1
        assert s["success_rate"] == pytest.approx(83.3, abs=0.1)
        assert s["avg_ms"] == pytest.approx(225.0)
        assert s["p95_ms"] >= s["p50_ms"]
        assert s["memory_hits"] == 2 and s["ads_hits"] == 2 and s["misses"] == 1
        assert s["cache_hit_rate"] == pytest.approx(66.7, abs=0.1)
        assert len(s["by_path"]) == 2
        assert s["daily"][0]["date"] == "2026-12-02"

    def test_filters(self, db_path):
        storage.init_schema(db_path)
        _seed(db_path, 6)
        assert len(storage.read_api_timing(db_path, cache_status="memory")) == 2
        assert len(storage.read_api_timing(db_path, start="2026-12-03")) == 0
        assert len(storage.read_api_timing(db_path, keyword="etf-daily")) == 3
        s = storage.api_timing_stats(db_path, start="2026-12-03")
        assert s["total"] == 0

    def test_delete_by_biz_keys(self, db_path):
        storage.init_schema(db_path)
        _seed(db_path, 6)
        # 不存在的 key 不计入删除条数；空列表直接返回 0
        assert storage.delete_api_timing(db_path, ["timing-1", "timing-3", "missing"]) == 2
        left = set(storage.read_api_timing(db_path)["biz_key"])
        assert len(left) == 4
        assert "timing-1" not in left and "timing-3" not in left
        assert storage.delete_api_timing(db_path, []) == 0
        assert storage.delete_api_timing(db_path, ["timing-0", "timing-0"]) == 1

    def test_delete_before_keeps_latest_days(self, db_path):
        storage.init_schema(db_path)
        rows = [{
            "biz_key": f"d{i}", "req_date": f"2026-11-{20 + i:02d}",
            "req_time": f"2026-11-{20 + i:02d} 10:00:00", "path": "/api/dashboard",
            "status_code": 200, "duration_ms": 10, "cache_status": "memory",
            "params": "{}",
        } for i in range(10)]
        storage.append_api_timing(db_path, rows)
        got = storage.delete_api_timing_before(db_path, 7)
        assert got == {"deleted": 3, "latest": "2026-11-29",
                       "cutoff": "2026-11-23", "keep_days": 7}
        left = storage.read_api_timing(db_path)
        assert len(left) == 7
        assert set(left["req_date"]) == {f"2026-11-{d:02d}" for d in range(23, 30)}
        # 即便收到 1 天，也只保留最新那一天，绝不整表清空
        assert storage.delete_api_timing_before(db_path, 1)["deleted"] == 6
        assert len(storage.read_api_timing(db_path)) == 1

    @pytest.mark.parametrize("bad", [0, -1, 99999, "x", None])
    def test_delete_before_rejects_bad_keep_days(self, db_path, bad):
        storage.init_schema(db_path)
        with pytest.raises(ValueError, match="keep_days"):
            storage.delete_api_timing_before(db_path, bad)

    def test_delete_before_empty_table(self, db_path):
        storage.init_schema(db_path)
        got = storage.delete_api_timing_before(db_path, 7)
        assert got["deleted"] == 0 and got["latest"] == ""

    def test_keep_cap(self, db_path):
        storage.init_schema(db_path)
        rows = [{
            "biz_key": f"k{i}", "req_time": f"2026-12-02 10:{i // 60:02d}:{i % 60:02d}",
            "path": "/api/dashboard", "status_code": 200, "duration_ms": 10,
            "cache_status": "memory", "params": "{}",
        } for i in range(storage.API_TIMING_KEEP + 5)]
        storage.append_api_timing(db_path, rows)
        assert len(storage.read_api_timing(db_path, limit=30000)) == storage.API_TIMING_KEEP


class TestApiTimingApi:
    def test_timing_recorded_on_dashboard_call(self, client, db_path):
        client.get("/api/dashboard/macro")
        # 耗时改为内存队列 + 后台批量落库（避免每请求两次写事务争锁），
        # 测试里显式触发一次 flush 再断言，不依赖后台线程的 2 秒节拍。
        runtime._flush_timing_queue()
        df = storage.read_api_timing(db_path)
        assert len(df) >= 1
        row = df.iloc[0]
        assert row["path"] in state.DASH_TIMING_PATHS
        # 快照册上线后，命中路径统一叫 snapshot；slice/overlay 是参数未预生成时的
        # 轻量重组，compute 是彻底回退现算（三者都不再是旧的 memory/ads/miss）
        assert row["cache_status"] in ("snapshot", "slice", "overlay", "compute", "bundle", "error")
        assert row["duration_ms"] >= 0

    def test_timing_queue_is_batched(self, client, db_path):
        """多次请求应合并成批量写入，而不是每请求一次事务。"""
        for _ in range(5):
            client.get("/api/dashboard/macro")
        pending = len(runtime._TIMING_QUEUE)
        assert pending >= 1
        runtime._flush_timing_queue()
        assert len(runtime._TIMING_QUEUE) == 0
        df = storage.read_api_timing(db_path)
        assert len(df) >= pending

    def test_report_endpoint(self, client, db_path):
        storage.init_schema(db_path)
        _seed(db_path, 6)
        rep = client.get("/api/monitor/api-timing").json()
        assert rep["summary"]["total"] == 6
        assert rep["total"] == 6 and rep["pages"] == 1
        assert len(rep["rows"]) == 6
        assert rep["rows"][0]["cache_status"] in ("memory", "ads", "miss", "error", "direct")

    def test_report_filters(self, client, db_path):
        storage.init_schema(db_path)
        _seed(db_path, 6)
        rep = client.get("/api/monitor/api-timing?cache_status=memory").json()
        assert rep["total"] == 2
        rep2 = client.get("/api/monitor/api-timing?start=2026-12-03").json()
        assert rep2["total"] == 0

    def test_delete_endpoint(self, client, db_path):
        storage.init_schema(db_path)
        _seed(db_path, 6)
        before = client.get("/api/monitor/api-timing").json()["total"]
        r = client.request("DELETE", "/api/monitor/api-timing",
                           json={"biz_keys": ["timing-0", "timing-2"]})
        assert r.status_code == 200
        assert r.json() == {"deleted": 2, "requested": 2}
        after = client.get("/api/monitor/api-timing").json()
        assert after["total"] == before - 2
        assert after["summary"]["total"] == before - 2
        # 删除不存在记录返回 0，不报错
        assert client.request("DELETE", "/api/monitor/api-timing",
                              json={"biz_keys": ["nope"]}).json()["deleted"] == 0

    @pytest.mark.parametrize("payload", [{"biz_keys": []}, {"bad": 1}])
    def test_delete_endpoint_rejects_invalid(self, client, db_path, payload):
        r = client.request("DELETE", "/api/monitor/api-timing", json=payload)
        assert r.status_code == 400

    def test_export(self, client, db_path):
        storage.init_schema(db_path)
        _seed(db_path, 3)
        resp = client.post("/api/export/api-timing")
        assert resp.status_code == 200
        files = resp.json()["files"]
        assert files and "看板接口耗时" in files[0]
