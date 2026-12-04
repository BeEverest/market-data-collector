"""定时调度配置测试：验证 run_type 合法取值与持久化。"""
from __future__ import annotations

import json
from datetime import datetime, timedelta

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import market_data.pipeline as _pipeline
import market_data.storage as _storage
from market_data import app as asgi_app
from market_data.api import runtime, settings, state, tasks

@pytest.fixture
def client(base, config_file, monkeypatch):
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    with TestClient(asgi_app) as c:
        yield c


class TestSchedulerRunType:
    @pytest.mark.parametrize("run_type", ["full", "macro", "etf", "index", "trade"])
    def test_all_ui_run_types_are_accepted(self, client, run_type, db_path):
        r = client.post("/api/scheduler", json={"run_type": run_type})
        assert r.status_code == 200
        assert r.json()["config"]["run_type"] == run_type
        # 唯一真相源：SQLite scheduler_config
        import market_data.storage as storage
        assert storage.get_scheduler_config(db_path)["run_type"] == run_type
        # config.json 仅作镜像
        cfg = json.loads(state.CONFIG_PATH.read_text(encoding="utf-8"))
        assert cfg["scheduler"]["run_type"] == run_type

    def test_invalid_run_type_rejected(self, client):
        r = client.post("/api/scheduler", json={"run_type": "unknown"})
        assert r.status_code == 400
        assert "full/macro/etf/index/trade" in r.json()["detail"]

    def test_repeat_minutes_roundtrip_and_validation(self, client, db_path):
        """重复触发冷却间隔走 SQLite 真相源，镜像回写 config.json。"""
        import market_data.storage as storage

        r = client.post("/api/scheduler", json={"repeat_minutes": 15})
        assert r.status_code == 200
        data = r.json()["config"]
        assert data["repeat_minutes"] == 15
        assert storage.get_scheduler_config(db_path)["repeat_minutes"] == 15
        mirror = json.loads(state.CONFIG_PATH.read_text(encoding="utf-8"))
        assert mirror["scheduler"]["repeat_minutes"] == 15

        for bad in (-1, 721, "abc"):
            r = client.post("/api/scheduler", json={"repeat_minutes": bad})
            assert r.status_code == 400
            assert "repeat_minutes" in r.json()["detail"]
        assert client.get("/api/scheduler").json()["repeat_minutes"] == 15

    def test_enable_and_time_roundtrip(self, client, db_path):
        r = client.post("/api/scheduler", json={"enabled": True, "time": "09:15", "run_type": "index"})
        assert r.status_code == 200
        data = client.get("/api/scheduler").json()
        assert data["enabled"] is True and data["time"] == "09:15" and data["run_type"] == "index"
        # 改写 config.json 镜像为其他值，读取仍以 SQLite 为准（证明无硬编码/无镜像依赖）
        import market_data.storage as storage
        assert storage.get_scheduler_config(db_path)["time"] == "09:15"
        mirror = json.loads(state.CONFIG_PATH.read_text(encoding="utf-8"))
        mirror["scheduler"]["time"] = "23:59"
        state.CONFIG_PATH.write_text(json.dumps(mirror, ensure_ascii=False), encoding="utf-8")
        assert client.get("/api/scheduler").json()["time"] == "09:15"

    def test_sqlite_is_source_of_truth_on_startup(self, client, db_path):
        """预置 SQLite 配置，即使 config.json 是旧值，读取也应以 SQLite 为准。"""
        import market_data.storage as storage
        storage.save_scheduler_config(db_path, {
            "enabled": True, "time": "06:45", "run_type": "macro", "macro_lookback_months": 3,
        })
        data = client.get("/api/scheduler").json()
        assert data["time"] == "06:45" and data["run_type"] == "macro"
        assert data["macro_lookback_months"] == 3

    def test_no_hardcoded_schedule_time_in_frontend(self, frontend_js_source):
        """前端不得再硬编码 03:17：调度配置必须来自 API。"""
        js = frontend_js_source
        assert "03:17" not in js
        assert "031700" not in js


class TestSchedulerCooldownDecision:
    """窗口内触发判定：0=每日一次；>0=仅失败后按间隔重试，成功过则不再触发。"""

    @staticmethod
    def _stub_task_center(monkeypatch, stored=None, scheduled=False, succeeded=False):
        monkeypatch.setattr(
            runtime.TASK_CENTER, "last_scheduled_at",
            lambda day, kind="orchestration": stored,
        )
        monkeypatch.setattr(
            runtime.TASK_CENTER, "scheduled_today",
            lambda day, kind="orchestration": scheduled,
        )
        monkeypatch.setattr(
            runtime.TASK_CENTER, "scheduled_succeeded_today",
            lambda day, kind="orchestration": succeeded,
        )

    def test_first_trigger_in_window_is_allowed(self, monkeypatch):
        self._stub_task_center(monkeypatch)
        now = datetime(2026, 12, 1, 10, 58)
        blocked, reason, key, last_at = runtime.Scheduler()._should_skip_by_cooldown(
            now, {"repeat_minutes": 30})
        assert (blocked, reason, key, last_at) == (False, "", "", None)

    def test_retry_waits_for_interval_after_failure(self, monkeypatch):
        """上一次编排失败且还在重试间隔内：跳过。"""
        self._stub_task_center(monkeypatch)
        now = datetime(2026, 12, 1, 10, 58)
        sched = runtime.Scheduler()
        sched._last_triggered_at = now - timedelta(minutes=10)
        blocked, reason, key, _ = sched._should_skip_by_cooldown(
            now, {"repeat_minutes": 30})
        assert blocked is True
        assert "10 分钟前结束且未成功" in reason
        assert key.startswith("retry-wait:30:")

    def test_retry_allowed_after_interval_when_failed(self, monkeypatch):
        """上一次编排失败且已过重试间隔：允许重试。"""
        self._stub_task_center(monkeypatch)
        now = datetime(2026, 12, 1, 10, 58)
        sched = runtime.Scheduler()
        sched._last_triggered_at = now - timedelta(minutes=31)
        blocked, reason, key, _ = sched._should_skip_by_cooldown(
            now, {"repeat_minutes": 30})
        assert (blocked, reason, key) == (False, "", "")

    def test_success_today_blocks_any_further_trigger(self, monkeypatch):
        """今日已成功：即使间隔早过也不允许再触发（避免重复采集）。"""
        self._stub_task_center(monkeypatch, succeeded=True)
        now = datetime(2026, 12, 1, 10, 58)
        sched = runtime.Scheduler()
        sched._last_triggered_at = now - timedelta(minutes=90)
        blocked, reason, key, _ = sched._should_skip_by_cooldown(
            now, {"repeat_minutes": 15})
        assert blocked is True
        assert reason == "今日编排已成功，不再重复触发"
        assert key == "already-succeeded"

    def test_db_fallback_after_restart_keeps_cooldown(self, monkeypatch):
        last_at = datetime(2026, 12, 1, 10, 48)
        self._stub_task_center(monkeypatch, stored=last_at.strftime("%Y-%m-%d %H:%M:%S"))
        now = datetime(2026, 12, 1, 10, 58)
        blocked, reason, key, restored = runtime.Scheduler()._should_skip_by_cooldown(
            now, {"repeat_minutes": 30})
        assert blocked is True
        assert restored == last_at
        assert "10 分钟前结束且未成功" in reason

    def test_repeat_zero_keeps_daily_once(self, monkeypatch):
        now = datetime(2026, 12, 1, 10, 58)
        self._stub_task_center(monkeypatch, scheduled=True)
        blocked, reason, key, _ = runtime.Scheduler()._should_skip_by_cooldown(
            now, {"repeat_minutes": 0})
        assert blocked is True
        assert reason == "今日已触发过，跳过（每天仅一次）"
        assert key == "already-once"


class TestScheduleWindows:
    def test_windows_follow_real_config(self, client, base, config_file, monkeypatch, db_path):
        """采集窗口来自真实配置：宏观回溯月数、指数/交易锚定最近交易日。"""
        import market_data.storage as storage
        # 写真实配置：宏观回溯 3 月、指数显式区间（应被忽略）、ETF 结束日
        storage.save_scheduler_config(db_path, {
            "enabled": True, "time": "09:00", "run_type": "full", "macro_lookback_months": 3,
        })
        idx_cfg = storage.get_index_config(db_path, {"start_date": "2020-01-02", "end_date": "2020-12-31"})
        idx_cfg["start_date"] = "2020-01-02"
        idx_cfg["end_date"] = "2020-12-31"
        storage.save_index_config(db_path, idx_cfg)
        last = "2026-11-25"
        monkeypatch.setattr(settings, "_last_trade_day", lambda: last)

        data = client.get("/api/schedule-windows").json()
        # 宏观：当前月起往前 3 个月 = 4 期
        assert data["macro"]["months"] == 4
        assert data["macro"]["end"] == datetime.now().strftime("%Y-%m")
        # 指数与 ETF / 交易一致：锚定最近交易日，不读持久化显式区间
        assert data["index"]["start"] == last
        assert data["index"]["end"] == last
        # 交易/最后交易日非空
        assert data["trade"]["start"] and data["last_trade_date"]

    def test_etf_window_ignores_persisted_end_date(self, client, monkeypatch, db_path):
        """ETF 窗口只看交易日锚点，持久化 start_date/end_date 不再优先。"""
        import market_data.storage as storage

        storage.save_etf_config(db_path, {
            "codes": ["510050"], "start_date": "1999-01-01",
            "end_date": "1999-12-31", "default_trade_days": 1,
        })
        last = "2026-11-25"
        monkeypatch.setattr(settings, "_last_trade_day", lambda: last)

        data = client.get("/api/schedule-windows").json()
        assert data["etf"]["end"] == last
        assert data["etf"]["days"] == 1
        assert data["etf"]["start"] != "1999-01-01"

    def test_frontend_no_hardcoded_windows(self, frontend_js_source):
        """前端采集窗口表格不得再写死"最近 N 个交易日"。"""
        js = frontend_js_source
        assert "schedule-windows" in js
        assert "最近 1 个交易日" not in js
        assert "最近 ${Number(ETF_CFG" not in js


class TestSchedulerBusySkip:
    """已有任务在跑时直接跳过，绝不排队堆积重复编排。

    回归背景：repeat_minutes 曾默认为 30 与补跑窗口等宽，叠加「忙时排队」后，
    若窗口内有上一轮仍在跑，会在窗口末尾再排一次全量采集——同一时刻两个
    全量编排同时打外部接口、争抢写库。
    """

    @staticmethod
    def _run_one_tick(monkeypatch, *, busy: bool):
        """跑一次 _loop 的触发判定，返回是否提交了编排任务。"""
        submitted = []
        monkeypatch.setattr(runtime, "_scheduler_cfg", lambda: {
            "enabled": True, "time": "10:50", "run_type": "full",
            "catch_up_minutes": 30, "repeat_minutes": 0,
            "pipeline": "collect_process", "flow": [],
        })
        monkeypatch.setattr(runtime.TASK_CENTER, "is_busy", lambda: busy)
        monkeypatch.setattr(runtime.TASK_CENTER, "scheduled_today",
                            lambda day, kind="orchestration": False)
        monkeypatch.setattr(tasks, "_resolve_flow",
                            lambda cfg: [{"stage": "collect", "on_error": "stop"}])
        monkeypatch.setattr(tasks, "_submit_runner",
                            lambda *a, **k: submitted.append(k) or "t-fake")

        sched = runtime.Scheduler()
        # 独立定时任务不参与本用例，直接置空
        sched._tick_scheduled_tasks = lambda now: None
        # 起线程后立即停止，用 fake wait 让循环只走一轮
        calls = {"n": 0}

        def fake_wait(timeout):
            calls["n"] += 1
            return calls["n"] > 1  # 第一轮返回 False（继续执行循环体），之后返回 True 退出

        monkeypatch.setattr(sched._stop, "wait", fake_wait)
        # 将「现在」固定到触发窗口内
        class _FixedDT(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 12, 1, 10, 58)
        monkeypatch.setattr(runtime, "datetime", _FixedDT)
        try:
            sched._loop()
        finally:
            monkeypatch.undo()
        return submitted

    def test_busy_skips_instead_of_queueing(self, monkeypatch):
        assert self._run_one_tick(monkeypatch, busy=True) == []

    def test_idle_submits_orchestration(self, monkeypatch):
        assert len(self._run_one_tick(monkeypatch, busy=False)) == 1


def test_scheduled_collection_recomputes_derived(base, config_file, monkeypatch):
    """派生指标由定时调度触发；手动/普通采集不触发。"""
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    monkeypatch.setattr(_pipeline, "_collect", lambda *a, **k: (pd.DataFrame(), pd.DataFrame(), pd.DataFrame()))
    monkeypatch.setattr(_pipeline, "_finish", lambda *a, **k: None)
    monkeypatch.setattr(_storage, "status_counts", lambda path: {
        "macro_rows": 0, "etf_rows": 0, "index_rows": 0,
    })
    called = []
    # 定时调度以增量模式触发，必须传入本次采集 run_id
    monkeypatch.setattr(tasks, "_recompute_derived",
                        lambda cfg, trigger="手动", run_id=None: called.append((trigger, run_id)) or 3)

    tasks._do_collect(trigger="定时调度")
    assert len(called) == 1
    assert called[0][0] == "定时调度"
    assert called[0][1]  # run_id 非空，供增量识别本次变更
    tasks._do_collect(trigger="Web")
    assert len(called) == 1  # 手动/普通采集不触发派生重算


def test_scheduled_macro_uses_current_month_only(base, config_file, monkeypatch):
    """定时调度传 macro_current_month=True，手动采集传 False。"""
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    captured = {}
    monkeypatch.setattr(
        _pipeline, "_collect",
        lambda *a, **k: captured.update(k) or (pd.DataFrame(), pd.DataFrame(), pd.DataFrame()),
    )
    monkeypatch.setattr(_pipeline, "_finish", lambda *a, **k: None)
    monkeypatch.setattr(_storage, "status_counts", lambda path: {
        "macro_rows": 0, "etf_rows": 0, "index_rows": 0,
    })
    monkeypatch.setattr(tasks, "_recompute_derived", lambda *a, **k: 0)

    tasks._do_collect(trigger="定时调度")
    assert captured["macro_current_month"] is True
    tasks._do_collect(trigger="Web")
    assert captured["macro_current_month"] is False
