"""可管理的定时任务：存储 CRUD、API 校验、独立触发与冷却。"""
from __future__ import annotations

from datetime import datetime

import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data.api import runtime, state, tasks
from market_data import app as asgi_app
@pytest.fixture
def client(base, config_file, monkeypatch):
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    with TestClient(asgi_app) as c:
        yield c


class TestScheduledTaskStorage:
    def test_seed_is_idempotent_and_keeps_user_edits(self, db_path):
        assert storage.seed_scheduled_tasks(db_path) == 3
        assert storage.seed_scheduled_tasks(db_path) == 0
        seed = storage.get_scheduled_task(db_path, "margin_daily")
        assert seed["name"] == "两融账户采集"
        assert seed["kind"] == "collect_trade"
        assert seed["params"]["sources"] == ["margin"]
        cleanup = storage.get_scheduled_task(db_path, "api_timing_cleanup")
        assert cleanup["params"] == {"keep_days": 3}
        assert cleanup["time"] == "03:30" and cleanup["enabled"] is True
        # 股指期货独立于主调度：每日 17:00 采当天（window=today）
        ifut = storage.get_scheduled_task(db_path, "index_futures_daily")
        assert ifut["name"] == "股指期货持仓与基差采集"
        assert ifut["kind"] == "collect_trade"
        assert ifut["params"] == {"sources": ["index_futures"], "window": "today"}
        assert ifut["time"] == "17:00" and ifut["enabled"] is True

        storage.update_scheduled_task(db_path, "margin_daily",
                                      {"enabled": True, "time": "11:30"})
        storage.seed_scheduled_tasks(db_path)
        kept = storage.get_scheduled_task(db_path, "margin_daily")
        assert kept["enabled"] is True and kept["time"] == "11:30"

    def test_margin_repeat_minutes_migrates_legacy_default_to_zero(self, db_path):
        """存量库的 repeat_minutes=30（旧默认）应降为 0：两融每天只更新一次，
        窗口内每 30 分钟重采纯属浪费接口配额。"""
        storage.seed_scheduled_tasks(db_path)
        # 模拟存量库：写回旧默认 30
        storage.update_scheduled_task(db_path, "margin_daily", {"repeat_minutes": 30})
        assert storage.get_scheduled_task(db_path, "margin_daily")["repeat_minutes"] == 30

        storage.seed_scheduled_tasks(db_path)
        assert storage.get_scheduled_task(db_path, "margin_daily")["repeat_minutes"] == 0

    def test_margin_user_customized_repeat_minutes_is_preserved(self, db_path):
        """用户显式改过（≠旧默认 30）的值不得被迁移覆盖。"""
        storage.seed_scheduled_tasks(db_path)
        storage.update_scheduled_task(db_path, "margin_daily", {"repeat_minutes": 15})
        storage.seed_scheduled_tasks(db_path)
        assert storage.get_scheduled_task(db_path, "margin_daily")["repeat_minutes"] == 15

    def test_crud_roundtrip(self, db_path):
        created = storage.create_scheduled_task(db_path, {
            "id": "bond_daily", "name": "国债收益率采集", "kind": "collect_trade",
            "params": {"sources": ["bond_yield"]}, "enabled": True,
            "time": "10:30", "catch_up_minutes": 60, "repeat_minutes": 15,
        })
        assert created["id"] == "bond_daily" and created["enabled"] is True
        assert storage.get_scheduled_task(db_path, "bond_daily")["params"]["sources"] == ["bond_yield"]

        updated = storage.update_scheduled_task(db_path, "bond_daily", {"enabled": False})
        assert updated["enabled"] is False
        assert updated["time"] == "10:30"  # 未改字段保留

        ids = [t["id"] for t in storage.list_scheduled_tasks(db_path)]
        assert "bond_daily" in ids
        assert storage.delete_scheduled_task(db_path, "bond_daily") is True
        assert storage.get_scheduled_task(db_path, "bond_daily") is None
        assert storage.delete_scheduled_task(db_path, "bond_daily") is False


class TestScheduledTaskWindow:
    def test_seed_defaults_to_t2(self, db_path):
        storage.seed_scheduled_tasks(db_path)
        params = storage.get_scheduled_task(db_path, "margin_daily")["params"]
        assert params == {"sources": ["margin"], "window": "t2"}

    def test_seed_migrates_old_params_but_keeps_user_edits(self, db_path):
        storage.create_scheduled_task(db_path, {
            "id": "margin_daily", "name": "两融账户采集", "kind": "collect_trade",
            "params": {"sources": ["margin"]}, "enabled": True,
            "time": "12:00", "catch_up_minutes": 180, "repeat_minutes": 30,
        })
        storage.seed_scheduled_tasks(db_path)
        assert storage.get_scheduled_task(db_path, "margin_daily")["params"]["window"] == "t2"

        custom = {"sources": ["margin"], "window": "custom",
                  "start": "2026-12-01", "end": "2026-12-02"}
        storage.update_scheduled_task(db_path, "margin_daily", {"params": custom})
        storage.seed_scheduled_tasks(db_path)
        assert storage.get_scheduled_task(db_path, "margin_daily")["params"] == custom

    def test_resolve_t2_to_concrete_day(self, monkeypatch):
        monkeypatch.setattr(
            tasks, "last_completed_trade_day_n",
            lambda n: "2026-12-01" if n == 2 else "2026-12-02")
        got = tasks._resolve_task_window({"sources": ["margin"], "window": "t2"})
        assert got["start"] == got["end"] == "2026-12-01"
        assert got["window"] == "t2"

    def test_resolve_today_to_current_date(self):
        """window=today/t0 都解析为当天单日区间（当日实时快照 / 股指期货用），tN 取不到当天。"""
        today = tasks.datetime.now().date().isoformat()
        got = tasks._resolve_task_window({"sources": ["snapshot"], "window": "today"})
        assert got["start"] == got["end"] == today
        assert got["window"] == "today"
        t0 = tasks._resolve_task_window({"sources": ["snapshot"], "window": "t0"})
        assert t0["start"] == t0["end"] == today
        assert t0["window"] == "today"
        assert tasks._window_desc({"window": "today"}) == "当天"

    def test_resolve_custom_and_default(self, monkeypatch):
        custom = tasks._resolve_task_window(
            {"window": "custom", "start": "2026-12-01", "end": "2026-12-02"})
        assert custom["start"] == "2026-12-01" and custom["end"] == "2026-12-02"
        default = tasks._resolve_task_window(
            {"window": "default", "start": "2026-11-30"})
        assert "window" not in default and default["start"] == "2026-11-30"

    def test_catalog_exposes_window_desc(self, client, db_path):
        storage.seed_scheduled_tasks(db_path)
        data = client.get("/api/scheduled-tasks").json()
        margin = next(t for t in data["tasks"] if t["id"] == "margin_daily")
        assert margin["window_desc"] == "T-2 交易日"
        ifut = next(t for t in data["tasks"] if t["id"] == "index_futures_daily")
        assert ifut["window_desc"] == "当天"
        assert ifut["time"] == "17:00"

    def test_invalid_window_rejected_by_api(self, client):
        r = client.post("/api/scheduled-tasks", json={
            "name": "非法窗口", "kind": "collect_trade", "time": "09:00",
            "params": {"window": "custom"},
        })
        assert r.status_code == 400
        assert "窗口" in r.json()["detail"]


class TestScheduledTaskApi:
    def test_list_contains_seed_and_kind_catalog(self, client, db_path):
        storage.seed_scheduled_tasks(db_path)
        data = client.get("/api/scheduled-tasks").json()
        assert any(t["id"] == "margin_daily" for t in data["tasks"])
        kinds = {k["key"] for k in data["kinds"]}
        assert "collect_trade" in kinds and "dw_rebuild" in kinds

    def test_cleanup_kind_catalog_and_keep_days_validation(self, client, db_path):
        storage.seed_scheduled_tasks(db_path)
        data = client.get("/api/scheduled-tasks").json()
        kinds = {k["key"]: k for k in data["kinds"]}
        assert "api_timing_cleanup" in kinds
        cleanup = next(t for t in data["tasks"] if t["id"] == "api_timing_cleanup")
        assert cleanup["kind_name"] == "看板接口耗时清理"
        assert cleanup["window_desc"] == "—", "清理任务不该显示采集窗口口径"
        assert cleanup["params"] == {"keep_days": 3}

        payload = {"name": "耗时清理", "kind": "api_timing_cleanup",
                   "time": "03:30", "params": {"keep_days": 0}}
        assert client.post("/api/scheduled-tasks", json=payload).status_code == 400
        payload["params"] = {"keep_days": "3"}
        r = client.post("/api/scheduled-tasks", json=payload)
        assert r.status_code == 200
        assert r.json()["task"]["params"]["keep_days"] == 3
        task_id = r.json()["task"]["id"]
        # 部分更新只改 params 时也要按存量 kind 校验
        r = client.put(f"/api/scheduled-tasks/{task_id}", json={"params": {"keep_days": -1}})
        assert r.status_code == 400

    def test_cleanup_runner_keeps_recent_days(self, client, db_path):
        storage.seed_scheduled_tasks(db_path)
        rows = [{
            "biz_key": f"c{i}", "req_date": f"2026-11-{20 + i:02d}",
            "req_time": f"2026-11-{20 + i:02d} 10:00:00", "path": "/api/dashboard",
            "status_code": 200, "duration_ms": 10, "cache_status": "memory",
            "params": "{}",
        } for i in range(10)]
        storage.append_api_timing(db_path, rows)
        runner, name, _params = tasks._build_task_runner(
            "api_timing_cleanup", {"keep_days": 3})
        assert name == "看板接口耗时清理"
        msg = runner()
        assert "清理 7 条" in msg
        assert len(storage.read_api_timing(db_path)) == 3

    def test_create_update_delete(self, client):
        r = client.post("/api/scheduled-tasks", json={
            "name": "数仓重建", "kind": "dw_rebuild", "time": "13:00", "enabled": True,
        })
        assert r.status_code == 200
        task_id = r.json()["task"]["id"]

        r = client.put(f"/api/scheduled-tasks/{task_id}", json={"time": "14:00", "enabled": False})
        assert r.status_code == 200
        assert r.json()["task"]["time"] == "14:00" and r.json()["task"]["enabled"] is False

        r = client.delete(f"/api/scheduled-tasks/{task_id}")
        assert r.status_code == 200
        assert client.get("/api/scheduled-tasks").json()["tasks"] == [] or \
            all(t["id"] != task_id for t in client.get("/api/scheduled-tasks").json()["tasks"])

    @pytest.mark.parametrize("payload,field", [
        ({"name": "", "kind": "dw_rebuild", "time": "09:00"}, "名称"),
        ({"name": "x", "kind": "unknown", "time": "09:00"}, "类型"),
        ({"name": "x", "kind": "dw_rebuild", "time": "25:00"}, "time"),
        ({"name": "x", "kind": "dw_rebuild", "time": "09:00", "repeat_minutes": -1}, "repeat"),
    ])
    def test_invalid_payload_rejected(self, client, payload, field):
        r = client.post("/api/scheduled-tasks", json=payload)
        assert r.status_code == 400

    def test_run_submit(self, client, db_path, monkeypatch):
        storage.seed_scheduled_tasks(db_path)
        calls = []
        monkeypatch.setattr(tasks, "_submit_runner",
                            lambda kind, runner, **kw: calls.append((kind, kw)) or "tid1")
        r = client.post("/api/scheduled-tasks/margin_daily/run", json={})
        assert r.status_code == 200
        assert calls[0][0] == "collect_trade"
        assert calls[0][1]["params"]["sources"] == ["margin"]
        assert calls[0][1]["trigger"] == "manual"

    def test_run_missing_task(self, client):
        assert client.post("/api/scheduled-tasks/not-exist/run", json={}).status_code == 404


class TestScheduledTaskTrigger:
    @staticmethod
    def _prepare(monkeypatch, db_path, *, repeat=0):
        storage.seed_scheduled_tasks(db_path)
        storage.update_scheduled_task(db_path, "margin_daily",
                                      {"enabled": True, "time": "10:00",
                                       "catch_up_minutes": 120, "repeat_minutes": repeat})
        calls = []
        monkeypatch.setattr(tasks, "_submit_runner",
                            lambda kind, runner, **kw: calls.append(kw) or "tid")
        monkeypatch.setattr(runtime.TASK_CENTER, "last_scheduled_at",
                            lambda day, kind="orchestration", name=None: None)
        monkeypatch.setattr(runtime.TASK_CENTER, "scheduled_today",
                            lambda day, kind="orchestration", name=None: False)
        return calls

    def test_due_before_time_and_catch_up_respected(self, base, config_file, monkeypatch, db_path):
        monkeypatch.setattr(state, "CONFIG_PATH", config_file)
        monkeypatch.setattr(state, "BASE_DIR", base)
        calls = self._prepare(monkeypatch, db_path)
        sched = runtime.Scheduler()

        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 9, 0))   # 未到点
        assert calls == []
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 13, 0))  # 超过补跑窗口
        assert calls == []
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 11, 0))  # 窗口内
        assert len(calls) == 1
        assert calls[0]["name"] == "两融账户采集" and calls[0]["trigger"] == "schedule"

    def test_once_per_day_dedup(self, base, config_file, monkeypatch, db_path):
        monkeypatch.setattr(state, "CONFIG_PATH", config_file)
        monkeypatch.setattr(state, "BASE_DIR", base)
        calls = self._prepare(monkeypatch, db_path)
        sched = runtime.Scheduler()
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 11, 0))
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 11, 1))
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 11, 30))
        assert len(calls) == 1

    def test_repeat_cooldown(self, base, config_file, monkeypatch, db_path):
        monkeypatch.setattr(state, "CONFIG_PATH", config_file)
        monkeypatch.setattr(state, "BASE_DIR", base)
        calls = self._prepare(monkeypatch, db_path, repeat=10)
        sched = runtime.Scheduler()
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 11, 0))
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 11, 5))
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 11, 12))
        assert len(calls) == 2

    def test_index_futures_daily_triggers_at_17_today(self, base, config_file, monkeypatch, db_path):
        """股指期货独立任务：每日 17:00 到期触发，只采 index_futures 当天。"""
        monkeypatch.setattr(state, "CONFIG_PATH", config_file)
        monkeypatch.setattr(state, "BASE_DIR", base)
        calls = self._prepare(monkeypatch, db_path)
        sched = runtime.Scheduler()
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 16, 59))
        assert calls == []
        sched._tick_scheduled_tasks(datetime(2026, 12, 3, 17, 0))
        assert len(calls) == 1
        assert calls[0]["name"] == "股指期货持仓与基差采集"
        assert calls[0]["trigger"] == "schedule"
        assert calls[0]["params"]["sources"] == ["index_futures"]
        assert calls[0]["params"]["window"] == "today"

    def test_disabled_task_not_triggered(self, base, config_file, monkeypatch, db_path):
        monkeypatch.setattr(state, "CONFIG_PATH", config_file)
        monkeypatch.setattr(state, "BASE_DIR", base)
        calls = self._prepare(monkeypatch, db_path)
        storage.update_scheduled_task(db_path, "margin_daily", {"enabled": False})
        runtime.Scheduler()._tick_scheduled_tasks(datetime(2026, 12, 3, 11, 0))
        assert calls == []
