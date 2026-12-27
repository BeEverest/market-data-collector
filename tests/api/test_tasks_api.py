"""任务中心 Web 接口测试：提交、查询、取消、重试与调度编排。

这些接口是页面上「任务中心 / 数据处理 / 任务调度」三处的数据来源，
这里用 TestClient 走真实路由，覆盖契约与错误分支。
"""
from __future__ import annotations

import json
import time

import pandas as pd
import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data.api import state, tasks
from market_data import app as asgi_app
@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    # 任务执行体统一打桩，避免真的去采集/重算
    monkeypatch.setattr(tasks, "_recompute_derived",
                        lambda *a, **k: 42)
    monkeypatch.setattr(tasks, "_recompute_trade",
                        lambda *a, **k: 7)
    with TestClient(asgi_app) as c:
        yield c


def wait_task(client, task_id, timeout=6.0):
    deadline = time.time() + timeout
    while time.time() < deadline:
        data = client.get(f"/api/tasks/{task_id}").json()
        if data["status"] in ("success", "failed", "cancelled"):
            return data
        time.sleep(0.03)
    raise AssertionError(f"任务未在 {timeout}s 内结束：{client.get(f'/api/tasks/{task_id}').json()}")


class TestTaskList:
    def test_empty_list_shape(self, client):
        data = client.get("/api/tasks").json()
        assert data["tasks"] == []
        assert data["counts"] == {}
        assert data["running"] is False

    def test_unknown_task_404(self, client):
        assert client.get("/api/tasks/nope").status_code == 404

    def test_cancel_unknown_task_404(self, client):
        assert client.post("/api/tasks/nope/cancel").status_code == 404

    def test_retry_unknown_task_404(self, client):
        assert client.post("/api/tasks/nope/retry").status_code == 404


class TestTaskCreate:
    def test_missing_kind_rejected(self, client):
        r = client.post("/api/tasks", json={})
        assert r.status_code == 400
        assert "kind" in r.json()["detail"]

    def test_unknown_kind_rejected(self, client):
        r = client.post("/api/tasks", json={"kind": "not_a_task"})
        assert r.status_code == 400
        assert "不支持" in r.json()["detail"]

    def test_create_derived_task_runs_to_success(self, client):
        r = client.post("/api/tasks", json={"kind": "derived_recompute",
                                            "params": {"month": "2026-11"}})
        assert r.status_code == 200
        task_id = r.json()["task_id"]
        assert task_id

        task = wait_task(client, task_id)
        assert task["status"] == "success"
        assert task["category"] == "process"
        assert "42" in (task["result"] or "")

        listed = client.get("/api/tasks?category=process").json()
        assert any(t["id"] == task_id for t in listed["tasks"])

    def test_exact_collect_requires_category_and_codes(self, client):
        r = client.post("/api/tasks", json={"kind": "collect_partial", "params": {}})
        assert r.status_code == 200
        task = wait_task(client, r.json()["task_id"])
        assert task["status"] == "failed"
        assert "category" in (task["error"] or "")


class TestTaskRetry:
    def test_retry_creates_new_task_with_same_kind(self, client):
        first = client.post("/api/tasks", json={"kind": "derived_recompute"}).json()["task_id"]
        wait_task(client, first)

        r = client.post(f"/api/tasks/{first}/retry")
        assert r.status_code == 200
        second = r.json()["task_id"]
        assert second and second != first
        assert r.json()["source_task"] == first

        again = wait_task(client, second)
        assert again["kind"] == "derived_recompute"
        assert again["status"] == "success"

    def test_retry_unsupported_kind_returns_400(self, client):
        """导入/重跑这类依赖外部输入的任务不支持原样重放。"""
        r = client.post("/api/tasks", json={"kind": "retry_failed"})
        # retry_failed 不在可重建表内 → 直接 400
        assert r.status_code == 400


class TestTaskDelete:
    @staticmethod
    def _seed(db_path, task_id, days_ago):
        from datetime import datetime, timedelta

        ts = (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")
        with storage.connect(db_path) as conn:
            conn.execute(
                "INSERT INTO task_run(id, kind, category, name, trigger_type, params, "
                "status, queued_at, start_at, end_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (task_id, "derived_recompute", "process", "宏观指标重算", "manual",
                 "{}", "success", ts, ts, ts),
            )

    def test_delete_finished_task_older_than_week(self, client, db_path):
        self._seed(db_path, "old0000000001", 9)
        r = client.post("/api/tasks/old0000000001/delete")
        assert r.status_code == 200
        assert r.json()["deleted"] == 1
        assert client.get("/api/tasks/old0000000001").status_code == 404
        assert all(t["id"] != "old0000000001" for t in client.get("/api/tasks").json()["tasks"])

    def test_delete_within_last_week_409(self, client, db_path):
        """最近一周的任务前端置灰，接口也要兜底拒绝。"""
        self._seed(db_path, "recent000001", 6)
        r = client.post("/api/tasks/recent000001/delete")
        assert r.status_code == 409
        assert "最近一周" in r.json()["detail"]
        assert client.get("/api/tasks/recent000001").status_code == 200

    def test_delete_unknown_task_404(self, client):
        assert client.post("/api/tasks/nope/delete").status_code == 404

    def test_delete_running_task_409(self, client, db_path):
        """运行中的任务先取消再删，避免留痕消失但任务还在跑。"""
        with storage.connect(db_path) as conn:
            conn.execute(
                "INSERT INTO task_run(id, kind, category, name, trigger_type, params, "
                "status, queued_at) VALUES(?,?,?,?,?,?,?,?)",
                ("running000001", "collect_full", "collect", "全量采集", "manual",
                 "{}", "running", "2026-11-29 16:00:00"),
            )
        r = client.post("/api/tasks/running000001/delete")
        assert r.status_code == 409
        assert "取消" in r.json()["detail"]
        assert client.get("/api/tasks/running000001").status_code == 200


class TestJobsCompat:
    """旧前端仍在轮询 /api/jobs，改造后必须保持同样的返回结构。"""

    def test_job_endpoint_exposes_status_and_logs(self, client):
        task_id = client.post("/api/tasks", json={"kind": "derived_recompute"}).json()["task_id"]
        wait_task(client, task_id)

        job = client.get(f"/api/jobs/{task_id}").json()
        assert job["id"] == task_id
        assert job["status"] == "success"
        assert isinstance(job["logs"], list)
        assert job["start"] and job["end"]

    def test_jobs_list_contains_task(self, client):
        task_id = client.post("/api/tasks", json={"kind": "derived_recompute"}).json()["task_id"]
        wait_task(client, task_id)
        jobs = client.get("/api/jobs").json()["jobs"]
        assert any(j["id"] == task_id for j in jobs)

    def test_unknown_job_404(self, client):
        assert client.get("/api/jobs/nope").status_code == 404


class TestAsyncRecompute:
    def test_derived_recompute_async_returns_task(self, client):
        r = client.post("/api/derived/recompute", json={"async": True, "month": "2026-11"})
        assert r.status_code == 200
        body = r.json()
        assert body["async"] is True
        assert body["task_id"]

        task = wait_task(client, body["task_id"])
        assert task["kind"] == "derived_recompute"
        assert task["status"] == "success"

    def test_derived_recompute_sync_still_works(self, client):
        """默认同步路径保持兼容，前端老代码不需要改。"""
        r = client.post("/api/derived/recompute", json={})
        assert r.status_code == 200
        assert r.json()["rows"] == 42

    def test_trade_recompute_async_returns_task(self, client):
        r = client.post("/api/trade/recompute", json={"async": True, "full": True})
        assert r.status_code == 200
        task = wait_task(client, r.json()["task_id"])
        assert task["kind"] == "trade_recompute"
        assert task["status"] == "success"


class TestSchedulerPipeline:
    def test_default_pipeline_is_collect_process(self, client):
        assert client.get("/api/scheduler").json()["pipeline"] == "collect_process"

    def test_invalid_pipeline_rejected(self, client):
        r = client.post("/api/scheduler", json={"pipeline": "whatever"})
        assert r.status_code == 400
        assert "pipeline" in r.json()["detail"]

    def test_pipeline_can_be_switched_to_process_only(self, client):
        r = client.post("/api/scheduler", json={"pipeline": "process_only"})
        assert r.status_code == 200
        assert r.json()["config"]["pipeline"] == "process_only"
        assert client.get("/api/scheduler").json()["pipeline"] == "process_only"


class TestTaskPagination:
    def test_default_page_shape(self, client):
        data = client.get("/api/tasks").json()
        for key in ("tasks", "total", "pages", "page", "page_size", "counts", "running"):
            assert key in data
        assert data["page"] == 1 and data["page_size"] == 20

    def test_limit_kept_for_compat(self, client):
        data = client.get("/api/tasks?limit=5").json()
        assert data["page_size"] == 5 and data["page"] == 1

    def test_page_size_is_clamped(self, client):
        assert client.get("/api/tasks?page_size=9999").json()["page_size"] == 100

    def test_new_task_appears_on_first_page(self, client):
        task_id = client.post("/api/tasks", json={"kind": "derived_recompute"}).json()["task_id"]
        wait_task(client, task_id)
        data = client.get("/api/tasks?page=1&page_size=5").json()
        assert data["tasks"][0]["id"] == task_id   # 按入队时间倒序，最新在最前
        assert data["total"] >= 1


class TestSchedulerFlow:
    """任务编排：预设模板 + 自定义步骤 + 触发窗口参数。"""

    def test_view_exposes_presets_stages_and_flow(self, client):
        data = client.get("/api/scheduler").json()
        assert {p["key"] for p in data["presets"]} == {
            "collect_process", "collect_only", "process_only", "custom"}
        assert {s["stage"] for s in data["stages"]} == {
            "collect", "derived", "trade", "dw"}
        assert [s["stage"] for s in data["flow"]] == [
            "collect", "derived", "trade", "dw"]
        assert data["flow_summary"].startswith("数据采集 → ")
        # 派生步骤对外显示名改为「宏观指标重算」，stage key 保持 derived 兼容历史数据
        derived = next(s for s in data["stages"] if s["stage"] == "derived")
        assert derived["name"] == "宏观指标重算"

    def test_custom_flow_switches_pipeline_to_custom(self, client):
        r = client.post("/api/scheduler", json={"flow": [{"stage": "derived"}, {"stage": "dw"}]})
        assert r.status_code == 200
        cfg = r.json()["config"]
        assert cfg["pipeline"] == "custom"
        assert [s["stage"] for s in cfg["flow"]] == ["derived", "dw"]

    def test_unknown_stage_rejected(self, client):
        r = client.post("/api/scheduler", json={"flow": [{"stage": "nope"}]})
        assert r.status_code == 400
        assert "未知编排步骤" in r.json()["detail"]

    def test_empty_flow_rejected(self, client):
        assert client.post("/api/scheduler", json={"flow": []}).status_code == 400

    def test_duplicate_stage_is_dropped(self, client):
        r = client.post("/api/scheduler", json={"flow": ["collect", "collect"]})
        assert [s["stage"] for s in r.json()["config"]["flow"]] == ["collect"]

    def test_switch_back_to_preset_ignores_custom_flow(self, client, db_path):
        client.post("/api/scheduler", json={"flow": ["collect", "dw"]})
        r = client.post("/api/scheduler", json={"pipeline": "collect_only"})
        # 生效的是预设模板，自定义步骤在库里已清空，避免下次切回 custom 时残留
        assert [s["stage"] for s in r.json()["config"]["flow"]] == ["collect"]
        assert storage.get_scheduler_config(db_path)["flow"] == []

    def test_catch_up_minutes_bounds(self, client):
        assert client.post("/api/scheduler", json={"catch_up_minutes": -1}).status_code == 400
        assert client.post("/api/scheduler", json={"catch_up_minutes": 721}).status_code == 400
        r = client.post("/api/scheduler", json={"catch_up_minutes": 45})
        assert r.json()["config"]["catch_up_minutes"] == 45


class TestOrchestrationTask:
    def test_runs_steps_in_order_and_records_each_step(self, client):
        r = client.post("/api/tasks", json={
            "kind": "orchestration",
            "params": {"steps": [{"stage": "derived"}, {"stage": "trade"}]},
        })
        assert r.status_code == 200
        task = wait_task(client, r.json()["task_id"])
        assert task["status"] == "success"
        assert task["category"] == "flow"
        assert [s["stage"] for s in task["steps"]] == ["derived", "trade"]
        assert [s["status"] for s in task["steps"]] == ["success", "success"]

    def test_retry_replays_same_steps(self, client):
        first = client.post("/api/tasks", json={
            "kind": "orchestration", "params": {"steps": [{"stage": "derived"}]},
        }).json()["task_id"]
        wait_task(client, first)
        r = client.post(f"/api/tasks/{first}/retry")
        assert r.status_code == 200
        again = wait_task(client, r.json()["task_id"])
        assert again["kind"] == "orchestration"
        assert [s["stage"] for s in again["steps"]] == ["derived"]

    def test_collect_step_includes_trade_with_scheduled_run_type(self, client, monkeypatch):
        """数据采集步骤内含交易原始采集，且以 scheduled 口径记录。

        这是「交易指标当日采集未完成」的根因回归：交易采集曾藏在
        trigger=='定时调度' 分支里导致编排漏采；现并入 collect 步骤统一触发。
        """
        calls = []
        monkeypatch.setattr(tasks, "_do_collect_trade",
                            lambda **kw: calls.append(kw) or "交易 6 源采集完成")
        monkeypatch.setattr(tasks, "_do_collect", lambda *a, **kw: "宏观/ETF/指数采集完成")
        r = client.post("/api/tasks", json={
            "kind": "orchestration",
            "params": {"steps": [{"stage": "collect"}]},
        })
        assert r.status_code == 200
        task = wait_task(client, r.json()["task_id"])
        assert task["status"] == "success"
        assert [s["stage"] for s in task["steps"]] == ["collect"]
        assert len(calls) == 1
        assert calls[0]["run_type"] == "scheduled"

    def test_scheduled_snapshot_backfill_uses_custom_failed_date(self, client, monkeypatch):
        """任务调度：custom 窗口把失败日期 2026-12-01 原样交给交易采集。

        任务中心「立即执行」复用同一执行体；日期在 _build_task_runner 里解析，
        不能退化成默认 T-1（那样补不到失败日，只会重采当天）。
        """
        calls = []
        monkeypatch.setattr(
            tasks, "_do_collect_trade",
            lambda sources, start, end, **kw: calls.append(
                {"sources": sources, "start": start, "end": end, **kw}
            ) or "个股快照 2026-12-01 补数完成",
        )
        r = client.post("/api/tasks", json={
            "kind": "collect_trade",
            "params": {"sources": ["snapshot"], "window": "custom",
                       "start": "2026-12-01", "end": "2026-12-01"},
        })
        assert r.status_code == 200
        task = wait_task(client, r.json()["task_id"])
        assert task["status"] == "success"
        assert calls[0]["sources"] == ["snapshot"]
        assert calls[0]["start"] == calls[0]["end"] == "2026-12-01"

    @pytest.mark.parametrize("run_type", ["full", "trade", "macro", "etf", "index"])
    def test_scheduled_run_type_controls_trade_collection(self, client, monkeypatch, run_type):
        """定时编排按采集范围决定是否采交易：full/trade 采，macro/etf/index 跳过。

        定时任务 params 带 run_type（由 _scheduler_cfg 下发），范围真正生效；
        手动任务不带 run_type 时仍按勾选步骤执行（见上一条测试）。
        """
        trade_calls = []
        collect_calls = []
        monkeypatch.setattr(tasks, "_do_collect_trade",
                            lambda **kw: trade_calls.append(kw) or "交易采集完成")
        monkeypatch.setattr(tasks, "_do_collect",
                            lambda *a, **kw: collect_calls.append(kw) or "采集完成")
        r = client.post("/api/tasks", json={
            "kind": "orchestration",
            "params": {
                "trigger": "schedule",
                "run_type": run_type,
                "steps": [{"stage": "collect"}],
            },
        })
        assert r.status_code == 200
        task = wait_task(client, r.json()["task_id"])
        assert task["status"] == "success"
        should_collect_trade = run_type in ("full", "trade")
        assert bool(trade_calls) is should_collect_trade
        # 仅交易范围跳过宏观/ETF/指数采集；其余范围照常执行 collect 步骤
        should_collect_macro = run_type != "trade"
        assert bool(collect_calls) is should_collect_macro

    def test_scheduled_orchestration_enables_macro_rolling_window(self, client, monkeypatch):
        """定时编排的采集步骤必须开启宏观滚动窗口，避免漏采刚发布的上月数据。

        回归：默认调度 pipeline=collect_process 走 _do_collect(trigger="定时编排")，
        旧实现只在 trigger=="定时调度" 时才传 macro_current_month=True，导致
        macro.start_date 为空时锁死当月、上月数据被裁剪丢弃。
        """
        captured = []
        monkeypatch.setattr(
            tasks._pipeline, "_collect",
            lambda *a, **k: captured.append(k) or (pd.DataFrame(), pd.DataFrame(), pd.DataFrame()),
        )
        monkeypatch.setattr(tasks._pipeline, "_finish", lambda *a, **k: None)
        monkeypatch.setattr(tasks, "_do_collect_trade", lambda **kw: "交易采集完成")

        # 定时编排（调度器下发 run_type）→ 开启滚动窗口
        r = client.post("/api/tasks", json={
            "kind": "orchestration",
            "params": {"trigger": "schedule", "run_type": "full",
                       "steps": [{"stage": "collect"}]},
        })
        assert r.status_code == 200
        assert wait_task(client, r.json()["task_id"])["status"] == "success"
        assert len(captured) == 1
        assert captured[0]["macro_current_month"] is True

        # 手动编排（任务中心未传 run_type）→ 保持原有区间语义
        r = client.post("/api/tasks", json={
            "kind": "orchestration",
            "params": {"steps": [{"stage": "collect"}]},
        })
        assert r.status_code == 200
        assert wait_task(client, r.json()["task_id"])["status"] == "success"
        assert len(captured) == 2
        assert captured[1]["macro_current_month"] is False


class TestRetryFailedBatch:
    """一键重跑失败任务：只挑 failed、按类别过滤、同参数去重。"""

    @staticmethod
    def _fail(kind: str, params: dict, name: str = "失败样例") -> str:
        def boom(handle=None):
            raise RuntimeError("模拟失败")
        return tasks._submit_runner(kind, boom, name=name, params=params, trigger="manual")

    def _patch_submit(self, monkeypatch) -> list[tuple]:
        calls: list[tuple] = []

        def fake(kind, runner, *, name="", params=None, trigger="manual"):
            calls.append((kind, trigger, json.dumps(params or {}, sort_keys=True)))
            return f"new-{len(calls)}"

        monkeypatch.setattr(tasks, "_submit_runner", fake)
        return calls

    def test_batch_retries_each_failed_task(self, client, monkeypatch):
        ids = [self._fail("derived_recompute", {"month": m}) for m in ("2026-10", "2026-11")]
        for tid in ids:
            assert wait_task(client, tid)["status"] == "failed"
        calls = self._patch_submit(monkeypatch)

        data = client.post("/api/tasks/retry-failed").json()
        assert data["scanned"] == 2 and data["retried"] == 2
        assert data["skipped"] == [] and len(data["task_ids"]) == 2
        assert {c[1] for c in calls} == {"retry"}

    def test_same_params_skipped_to_avoid_duplicate_queue(self, client, monkeypatch):
        """两条内容相同的失败任务只排一次：否则连点几次就把队列灌满。"""
        for _ in range(2):
            tid = self._fail("derived_recompute", {"month": "2026-09"})
            assert wait_task(client, tid)["status"] == "failed"
        calls = self._patch_submit(monkeypatch)

        data = client.post("/api/tasks/retry-failed").json()
        assert data["retried"] == 1
        assert len(data["skipped"]) == 1
        assert "已在排队或运行" in data["skipped"][0]["reason"]
        assert len(calls) == 1

    def test_category_filter(self, client, monkeypatch):
        collect_id = self._fail("collect_full", {}, name="全量采集")
        process_id = self._fail("derived_recompute", {"month": "2026-08"})
        for tid in (collect_id, process_id):
            assert wait_task(client, tid)["status"] == "failed"
        calls = self._patch_submit(monkeypatch)

        data = client.post("/api/tasks/retry-failed?category=collect").json()
        assert data["retried"] == 1
        assert [c[0] for c in calls] == ["collect_full"]

    def test_cancelled_not_retried(self, client, monkeypatch):
        """取消是用户主动行为，不该被批量重跑。"""
        tid = tasks._submit_runner("derived_recompute", lambda handle=None: 1,
                                   name="待取消", params={"month": "2026-07"}, trigger="manual")
        client.post(f"/api/tasks/{tid}/cancel")
        calls = self._patch_submit(monkeypatch)
        data = client.post("/api/tasks/retry-failed").json()
        assert data["retried"] == 0 and calls == []

    def test_nothing_failed_returns_zero(self, client):
        data = client.post("/api/tasks/retry-failed").json()
        assert data == {"scanned": 0, "retried": 0, "task_ids": [], "skipped": []}


class TestRetryModes:
    """重跑语义分流：restart=重头重跑，resume=从失败节点续跑（仅编排任务）。"""

    STEPS = [
        {"stage": "derived", "name": "宏观重算", "status": "success", "error": ""},
        {"stage": "trade", "name": "交易重算", "status": "failed", "error": "RuntimeError: boom"},
        {"stage": "dw", "name": "数仓重建", "status": "skipped", "error": "前序步骤失败，已中止"},
    ]

    def _failed_orchestration(self, client) -> str:
        def orch(handle):
            handle.set_steps([dict(s) for s in self.STEPS])
            raise RuntimeError("第 2 步失败")
        tid = tasks._submit_runner("orchestration", orch, name="任务编排",
                                   params={"steps": [{"stage": "derived"}, {"stage": "trade"},
                                                     {"stage": "dw"}]}, trigger="manual")
        assert wait_task(client, tid)["status"] == "failed"
        return tid

    def _capture(self, monkeypatch) -> list[dict]:
        calls: list[dict] = []
        monkeypatch.setattr(tasks, "_build_task_runner",
                            lambda kind, params: (lambda handle=None: "ok", "任务编排", dict(params)))

        def fake(kind, runner, *, name="", params=None, trigger="manual"):
            calls.append({"kind": kind, "trigger": trigger, "params": dict(params or {})})
            return f"new-{len(calls)}"
        monkeypatch.setattr(tasks, "_submit_runner", fake)
        return calls

    def test_resume_starts_from_failed_step(self, client, monkeypatch):
        tid = self._failed_orchestration(client)
        calls = self._capture(monkeypatch)
        data = client.post(f"/api/tasks/{tid}/retry?mode=resume").json()
        assert data["mode"] == "resume" and data["resume_from"] == 1
        assert calls[0]["params"]["resume_from"] == 1
        assert calls[0]["trigger"] == "resume"

    def test_restart_drops_resume_marker(self, client, monkeypatch):
        tid = self._failed_orchestration(client)
        calls = self._capture(monkeypatch)
        data = client.post(f"/api/tasks/{tid}/retry?mode=restart").json()
        assert data["mode"] == "restart" and data["resume_from"] is None
        assert "resume_from" not in calls[0]["params"]
        assert calls[0]["trigger"] == "retry"

    def test_resume_rejected_for_non_orchestration(self, client):
        tid = tasks._submit_runner("derived_recompute",
                                   lambda handle=None: (_ for _ in ()).throw(RuntimeError("x")),
                                   name="重算", params={"month": "2026-11"}, trigger="manual")
        assert wait_task(client, tid)["status"] == "failed"
        r = client.post(f"/api/tasks/{tid}/retry?mode=resume")
        assert r.status_code == 400 and "续跑" in r.json()["detail"]

    def test_invalid_mode_rejected(self, client):
        tid = self._failed_orchestration(client)
        assert client.post(f"/api/tasks/{tid}/retry?mode=whatever").status_code == 400

    def test_bulk_resume_skips_tasks_without_steps(self, client, monkeypatch):
        self._failed_orchestration(client)   # 只有它能续跑
        plain = tasks._submit_runner("derived_recompute",
                                     lambda handle=None: (_ for _ in ()).throw(RuntimeError("x")),
                                     name="重算", params={"month": "2026-05"}, trigger="manual")
        assert wait_task(client, plain)["status"] == "failed"
        calls = self._capture(monkeypatch)

        data = client.post("/api/tasks/retry-failed?mode=resume").json()
        assert data["mode"] == "resume" and data["retried"] == 1
        assert any("无失败节点可续跑" in s["reason"] for s in data["skipped"])
        assert calls[0]["params"]["resume_from"] == 1


class TestOrchestrationResume:
    """编排执行体本身：续跑时已完成步骤标记 skipped，且不再调用其执行器。"""

    def test_previous_steps_skipped_and_not_executed(self, monkeypatch):
        calls: list[str] = []

        def runner(name):
            def run(params, handle):
                calls.append(name)
                return f"{name} ok"
            return run

        monkeypatch.setattr(tasks, "_flow_runners",
                            lambda: {"derived": runner("derived"), "trade": runner("trade")})

        class Handle:
            params = {"steps": [{"stage": "derived"}, {"stage": "trade"}], "resume_from": 1}

            def __init__(self):
                self.steps = []

            def set_steps(self, state):
                self.steps = [dict(x) for x in state]

            def check(self):
                pass

        h = Handle()
        text = tasks._do_orchestration(h)
        assert calls == ["trade"], "已完成的步骤不应该被重跑"
        assert h.steps[0]["status"] == "skipped"
        assert h.steps[1]["status"] == "success"
        # derived 记为 skipped（不计成功），trade 成功 → 编排 2 步：成功 1 步
        assert "编排 2 步" in text and "成功 1 步" in text


class TestTaskForceStopApi:
    def test_force_stop_unknown_task_404(self, client):
        assert client.post("/api/tasks/nope/force-stop").status_code == 404

    def test_force_stop_finished_task_returns_not_ok(self, client):
        task_id = client.post("/api/tasks", json={"kind": "derived_recompute"}).json()["task_id"]
        wait_task(client, task_id)
        r = client.post(f"/api/tasks/{task_id}/force-stop")
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is False and "已结束" in body["reason"]
        assert client.get(f"/api/tasks/{task_id}").json()["status"] == "success"

    def test_force_stop_running_task_releases_queue(self, client, monkeypatch):
        import threading

        started = threading.Event()
        release = threading.Event()

        def slow(*a, **k):
            started.set()
            release.wait(5)
            return 99

        monkeypatch.setattr(tasks, "_recompute_derived", slow)
        first = client.post("/api/tasks", json={"kind": "derived_recompute"}).json()["task_id"]
        assert started.wait(3), "首个任务应进入运行"
        try:
            r = client.post(f"/api/tasks/{first}/force-stop")
            assert r.status_code == 200
            body = r.json()
            assert body["ok"] is True
            assert body["task"]["status"] == "cancelled"
            assert "强制停止" in (body["task"]["error"] or "")

            # 队列已释放：新任务不等旧线程结束即可成功
            monkeypatch.setattr(tasks, "_recompute_derived", lambda *a, **k: 7)
            second = client.post("/api/tasks", json={"kind": "derived_recompute"}).json()["task_id"]
            done = wait_task(client, second)
            assert done["status"] == "success"
            assert client.get(f"/api/tasks/{first}").json()["status"] == "cancelled"
        finally:
            release.set()


class TestExchangeCooldownApi:
    def test_cooldown_status_and_manual_recover(self, client, db_path):
        from market_data.collectors.trade import EXCHANGE_COOLDOWN_META_KEYS

        storage.init_schema(db_path)
        for m in ("sse", "szse"):
            storage.set_meta(db_path, EXCHANGE_COOLDOWN_META_KEYS[m], str(int(time.time()) + 600))

        data = client.get("/api/tasks/exchange-cooldown").json()
        assert data["any_active"] is True and data["manual_recovery"] is True
        assert data["auto_recovery"] is True
        by = {c["market"]: c for c in data["cooldowns"]}
        assert by["sse"]["active"] is True and by["sse"]["name"] == "上交所"
        assert by["sse"]["manual_recovery"] is True and by["sse"]["auto_recovery"] is False
        assert by["szse"]["active"] is True and by["szse"]["name"] == "深交所"
        assert by["szse"]["manual_recovery"] is False and by["szse"]["auto_recovery"] is True
        assert by["szse"]["until_text"] and by["szse"]["expired"] is False

        r = client.post("/api/tasks/exchange-cooldown/recover", json={"market": "szse"})
        assert r.status_code == 200
        body = r.json()
        assert body["ok"] is True and body["cleared"] == ["szse"]
        assert "深交所" in body["reason"]
        remain = {c["market"]: c["active"] for c in body["cooldowns"]}
        assert remain == {"sse": True, "szse": False}

        # 重复恢复（已不在冷却）返回空 cleared，不报错
        r2 = client.post("/api/tasks/exchange-cooldown/recover", json={"market": "szse"})
        assert r2.status_code == 200 and r2.json()["cleared"] == []
        assert "不在冷却中" in r2.json()["reason"]

        r3 = client.post("/api/tasks/exchange-cooldown/recover", json={"market": "bogus"})
        assert r3.status_code == 400

    def test_szse_cooldown_expires_automatically(self, client, db_path):
        """深交所冷却到参考时间自动失效（active=false/expired=true），上交所仍视为生效。"""
        from market_data.collectors.trade import EXCHANGE_COOLDOWN_META_KEYS

        storage.init_schema(db_path)
        past = str(int(time.time()) - 5)
        storage.set_meta(db_path, EXCHANGE_COOLDOWN_META_KEYS["szse"], past)
        storage.set_meta(db_path, EXCHANGE_COOLDOWN_META_KEYS["sse"], past)

        data = client.get("/api/tasks/exchange-cooldown").json()
        by = {c["market"]: c for c in data["cooldowns"]}
        assert by["szse"]["active"] is False and by["szse"]["expired"] is True
        assert by["szse"]["auto_recovery"] is True and by["szse"]["manual_recovery"] is False
        assert by["sse"]["active"] is True and by["sse"]["expired"] is False
        assert data["any_active"] is True and data["manual_recovery"] is True

    def test_cooldown_default_inactive(self, client):
        data = client.get("/api/tasks/exchange-cooldown").json()
        assert data["any_active"] is False
        assert data["manual_recovery"] is False and data["auto_recovery"] is False
        assert [c["active"] for c in data["cooldowns"]] == [False, False]
