"""任务中心单元测试：排队、状态流转、取消、失败留痕与启动收尾。

任务中心是「采集任务 / 数据处理任务」的统一执行层，出错的代价很实在：
排队任务不落库就看不过见、进程重启后状态卡在「运行中」、失败没有原因。
这里覆盖这些边界，全部用临时库，不碰真实数据。
"""
from __future__ import annotations

import threading
import time

import pytest

import market_data.storage as storage
from market_data.task_center import CATEGORY_COLLECT, CATEGORY_FLOW, CATEGORY_PROCESS, STATUS_CANCELLED, STATUS_FAILED, STATUS_QUEUED, STATUS_RUNNING, STATUS_SUCCESS, TASK_KINDS, TaskCenter, TaskHandle, TaskSpec


@pytest.fixture
def center(db_path):
    storage.init_schema(db_path)
    return TaskCenter(lambda: str(db_path))


def wait_for(predicate, timeout: float = 6.0, interval: float = 0.02):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return False


class TestExecution:
    def test_success_is_persisted_with_result_and_logs(self, center):
        def runner(handle: TaskHandle):
            _ = handle.params  # 句柄可读参数
            return "完成 3 行"

        task_id = center.submit(TaskSpec(kind="derived_recompute", params={"month": "2026-11"},
                                         runner=runner))
        assert wait_for(lambda: center.get(task_id)["status"] == STATUS_SUCCESS)

        task = center.get(task_id)
        assert task["category"] == CATEGORY_PROCESS
        assert task["result"] == "完成 3 行"
        assert task["duration_ms"] is not None
        assert task["queued_at"] and task["start_at"] and task["end_at"]
        assert isinstance(task["logs"], list)

    def test_failure_records_exception_type_and_message(self, center):
        def runner(handle):
            raise RuntimeError("上游接口 500")

        task_id = center.submit(TaskSpec(kind="collect_full", runner=runner))
        assert wait_for(lambda: center.get(task_id)["status"] == STATUS_FAILED)

        task = center.get(task_id)
        assert "RuntimeError" in task["error"]
        assert "上游接口 500" in task["error"]

    def test_tasks_run_serially_not_concurrently(self, center):
        """SQLite 单写入者，任务必须排队串行，不能并发写。"""
        gate = threading.Event()
        order: list[str] = []

        def slow(handle):
            order.append("start-1")
            gate.wait(3)
            order.append("end-1")
            return "one"

        def fast(handle):
            order.append("start-2")
            return "two"

        first = center.submit(TaskSpec(kind="collect_full", runner=slow))
        assert wait_for(lambda: center.get(first)["status"] == STATUS_RUNNING)
        second = center.submit(TaskSpec(kind="derived_recompute", runner=fast))

        # 第一个还没结束，第二个必须处于排队状态，且没有开始执行
        assert center.get(second)["status"] == STATUS_QUEUED
        assert "start-2" not in order
        gate.set()

        assert wait_for(lambda: center.get(second)["status"] == STATUS_SUCCESS)
        assert order == ["start-1", "end-1", "start-2"]

    def test_queued_task_is_visible_before_it_starts(self, center):
        """排队任务必须已落库，否则任务中心看不到，用户以为没提交成功。"""
        gate = threading.Event()
        blocker = center.submit(TaskSpec(kind="collect_full",
                                         runner=lambda h: gate.wait(3) and "ok"))
        assert wait_for(lambda: center.get(blocker)["status"] == STATUS_RUNNING)

        queued = center.submit(TaskSpec(kind="collect_partial",
                                        params={"category": "index", "codes": ["000001"]},
                                        runner=lambda h: "ok"))
        task = center.get(queued)
        assert task is not None
        assert task["status"] == STATUS_QUEUED
        assert task["params"]["category"] == "index"
        gate.set()
        assert wait_for(lambda: center.get(queued)["status"] == STATUS_SUCCESS)


class TestCancel:
    def test_cancel_queued_task(self, center):
        gate = threading.Event()
        running = center.submit(TaskSpec(kind="collect_full",
                                         runner=lambda h: gate.wait(3) and "ok"))
        assert wait_for(lambda: center.get(running)["status"] == STATUS_RUNNING)

        waiting = center.submit(TaskSpec(kind="collect_full", runner=lambda h: "never"))
        assert center.get(waiting)["status"] == STATUS_QUEUED

        result = center.cancel(waiting)
        assert result["ok"] is True
        assert center.get(waiting)["status"] == STATUS_CANCELLED

        gate.set()
        assert wait_for(lambda: center.get(running)["status"] == STATUS_SUCCESS)
        # 被取消的任务不会真的执行
        assert center.get(waiting)["result"] in (None, "")

    def test_cancel_running_task_stops_at_checkpoint(self, center):
        started = threading.Event()
        release = threading.Event()

        def runner(handle):
            started.set()
            release.wait(3)
            handle.check()          # 检查点：已请求取消则抛出
            return "不应到达"

        task_id = center.submit(TaskSpec(kind="process_batch", runner=runner))
        assert started.wait(3)
        center.cancel(task_id)
        release.set()
        assert wait_for(lambda: center.get(task_id)["status"] == STATUS_CANCELLED)

    def test_cancel_finished_task_is_noop(self, center):
        task_id = center.submit(TaskSpec(kind="derived_recompute", runner=lambda h: "ok"))
        assert wait_for(lambda: center.get(task_id)["status"] == STATUS_SUCCESS)
        result = center.cancel(task_id)
        assert result["ok"] is False
        assert center.get(task_id)["status"] == STATUS_SUCCESS

    def test_cancel_unknown_task_raises(self, center):
        with pytest.raises(KeyError):
            center.cancel("nope")


class TestForceStop:
    def test_force_stop_queued_task(self, center):
        """排队中的强制停止与取消等价：直接取消且永不执行。"""
        gate = threading.Event()
        running = center.submit(TaskSpec(kind="collect_full",
                                         runner=lambda h: gate.wait(3) and "ok"))
        assert wait_for(lambda: center.get(running)["status"] == STATUS_RUNNING)
        waiting = center.submit(TaskSpec(kind="collect_full", runner=lambda h: "never"))
        assert center.get(waiting)["status"] == STATUS_QUEUED

        result = center.force_stop(waiting)
        assert result["ok"] is True
        assert result["task"]["status"] == STATUS_CANCELLED
        assert "强制停止" in (result["task"]["error"] or "")
        gate.set()
        assert wait_for(lambda: center.get(running)["status"] == STATUS_SUCCESS)
        assert center.get(waiting)["result"] in (None, "")

    def test_force_stop_running_releases_queue_and_keeps_cancelled(self, center):
        """运行中强制停止：立即取消、释放队列（后续任务不等旧线程结束即可执行），旧线程不得改写状态。"""
        started = threading.Event()
        release = threading.Event()

        def blocked_runner(handle):
            started.set()
            release.wait(5)      # 模拟卡住的外部请求（C 层等待，不被立即打断）
            return "旧任务结果"

        first = center.submit(TaskSpec(kind="collect_full", runner=blocked_runner))
        assert started.wait(3)
        assert wait_for(lambda: center.get(first)["status"] == STATUS_RUNNING)
        old_worker = center._worker
        second = center.submit(TaskSpec(kind="derived_recompute", runner=lambda h: "新任务结果"))
        assert center.get(second)["status"] == STATUS_QUEUED

        result = center.force_stop(first)
        assert result["ok"] is True
        assert result["task"]["status"] == STATUS_CANCELLED
        assert "强制停止" in (result["task"]["error"] or "")
        assert center._worker is not old_worker and center._worker.is_alive()

        # 后续任务不需等旧线程结束即可执行成功
        assert wait_for(lambda: center.get(second)["status"] == STATUS_SUCCESS, timeout=3)
        assert center.get(second)["result"] == "新任务结果"

        # 旧线程任其结束：不得把「已取消」覆盖成成功或失败
        release.set()
        assert wait_for(lambda: not old_worker.is_alive(), timeout=3)
        final = center.get(first)
        assert final["status"] == STATUS_CANCELLED
        assert "强制停止" in (final["error"] or "")
        assert final["result"] in (None, "")

    def test_force_stop_injects_cancelled_into_python_loop(self, center):
        """纯 Python 循环任务会被异步注入 TaskCancelled 尽快结束（阻塞 IO 返回后生效）。"""
        def loop_runner(handle):
            while True:
                time.sleep(0.01)

        task_id = center.submit(TaskSpec(kind="process_batch", runner=loop_runner))
        assert wait_for(lambda: center.get(task_id)["status"] == STATUS_RUNNING)
        old_worker = center._worker
        result = center.force_stop(task_id)
        assert result["ok"] is True and result["task"]["status"] == STATUS_CANCELLED
        assert wait_for(lambda: not old_worker.is_alive(), timeout=3)
        assert center.get(task_id)["status"] == STATUS_CANCELLED
        # 停止后任务中心仍可正常工作
        next_id = center.submit(TaskSpec(kind="derived_recompute", runner=lambda h: "next"))
        assert wait_for(lambda: center.get(next_id)["status"] == STATUS_SUCCESS, timeout=3)

    def test_force_stop_old_thread_logs_do_not_leak_to_new_task(self, center):
        """强制停止后旧线程仍短暂存活，其日志不能串进新任务的 logs。"""
        import logging

        logger = logging.getLogger("test.task_center.force_stop")
        started = threading.Event()
        release = threading.Event()

        def old_runner(handle):
            started.set()
            release.wait(5)
            logger.warning("旧任务-迟到日志")
            return "旧"

        def new_runner(handle):
            logger.warning("新任务日志")
            return "新"

        first = center.submit(TaskSpec(kind="collect_full", runner=old_runner))
        assert started.wait(3)
        old_worker = center._worker
        second = center.submit(TaskSpec(kind="derived_recompute", runner=new_runner))
        assert center.force_stop(first)["ok"] is True
        assert wait_for(lambda: center.get(second)["status"] == STATUS_SUCCESS, timeout=3)
        new_logs = [str(item.get("message")) for item in (center.get(second)["logs"] or [])]
        assert any("新任务日志" in m for m in new_logs)
        release.set()
        assert wait_for(lambda: not old_worker.is_alive(), timeout=3)
        time.sleep(0.05)
        new_logs = [str(item.get("message")) for item in (center.get(second)["logs"] or [])]
        assert not any("旧任务" in m for m in new_logs)

    def test_force_stop_finished_task_is_noop(self, center):
        task_id = center.submit(TaskSpec(kind="derived_recompute", runner=lambda h: "ok"))
        assert wait_for(lambda: center.get(task_id)["status"] == STATUS_SUCCESS)
        result = center.force_stop(task_id)
        assert result["ok"] is False and "已结束" in result["reason"]
        assert center.get(task_id)["status"] == STATUS_SUCCESS

    def test_force_stop_unknown_task_raises(self, center):
        with pytest.raises(KeyError):
            center.force_stop("nope")


class TestDelete:
    @staticmethod
    def _seed_finished(db_path, task_id, days_ago):
        from datetime import datetime, timedelta

        ts = (datetime.now() - timedelta(days=days_ago)).strftime("%Y-%m-%d %H:%M:%S")
        with storage.connect(db_path) as conn:
            conn.execute(
                "INSERT INTO task_run(id, kind, category, name, trigger_type, params, "
                "status, queued_at, start_at, end_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                (task_id, "derived_recompute", CATEGORY_PROCESS, "宏观指标重算",
                 "manual", "{}", STATUS_SUCCESS, ts, ts, ts),
            )

    def test_delete_within_last_week_is_rejected(self, center, db_path):
        """最近一周的任务留痕要保留，便于复盘调度/采集问题。"""
        self._seed_finished(db_path, "recent000001", 6)
        result = center.delete("recent000001")
        assert result["ok"] is False
        assert "最近一周" in result["reason"]
        assert center.get("recent000001") is not None

    def test_delete_finished_task_removes_record(self, center, db_path):
        self._seed_finished(db_path, "finish000001", 9)
        result = center.delete("finish000001")
        assert result["ok"] is True and result["deleted"] == 1
        assert center.get("finish000001") is None
        assert center.count() == 0

    def test_delete_running_task_is_rejected(self, center):
        gate = threading.Event()

        def runner(handle):
            gate.wait(3)
            return "ok"

        task_id = center.submit(TaskSpec(kind="collect_full", runner=runner))
        assert wait_for(lambda: center.get(task_id)["status"] == STATUS_RUNNING)
        try:
            result = center.delete(task_id)
            assert result["ok"] is False
            assert "取消" in result["reason"]
            assert center.get(task_id) is not None
        finally:
            gate.set()

    def test_delete_queued_task_is_rejected(self, center):
        gate = threading.Event()
        blocker = center.submit(TaskSpec(kind="collect_full",
                                         runner=lambda h: gate.wait(3) and "ok"))
        assert wait_for(lambda: center.get(blocker)["status"] == STATUS_RUNNING)
        waiting = center.submit(TaskSpec(kind="collect_full", runner=lambda h: "never"))
        try:
            assert center.delete(waiting)["ok"] is False
        finally:
            gate.set()

    def test_delete_unknown_task_raises(self, center):
        with pytest.raises(KeyError):
            center.delete("nope")


class TestRecoveryAndQuery:
    def test_recover_stale_marks_interrupted_tasks_failed(self, center, db_path):
        """进程重启后，上次遗留的 running/queued 必须收尾，否则永远卡在运行中。"""
        task_id = "stale000001"
        with storage.connect(db_path) as conn:
            conn.execute(
                "INSERT INTO task_run(id, kind, category, name, trigger_type, params, "
                "status, queued_at) VALUES(?,?,?,?,?,?,?,?)",
                (task_id, "collect_full", CATEGORY_COLLECT, "全量采集", "manual",
                 "{}", STATUS_RUNNING, "2026-11-28 10:00:00"),
            )
        assert center.recover_stale() == 1
        task = center.get(task_id)
        assert task["status"] == STATUS_FAILED
        assert "服务重启" in task["error"]

    def test_list_filters_and_counts(self, center):
        ok = center.submit(TaskSpec(kind="derived_recompute", runner=lambda h: "ok"))
        wait_for(lambda: center.get(ok)["status"] == STATUS_SUCCESS)

        gate = threading.Event()
        center.submit(TaskSpec(kind="collect_full", runner=lambda h: gate.wait(2) and "x"))
        time.sleep(0.1)
        try:
            collect_only = center.list_tasks(category=CATEGORY_COLLECT)
            assert collect_only and all(t["category"] == CATEGORY_COLLECT for t in collect_only)
            process_only = center.list_tasks(category=CATEGORY_PROCESS)
            assert process_only and all(t["category"] == CATEGORY_PROCESS for t in process_only)
            assert center.list_tasks(status=STATUS_SUCCESS)
            counts = center.counts()
            assert counts.get(STATUS_SUCCESS, 0) >= 1
        finally:
            gate.set()

    def test_is_busy_reflects_queue_and_running(self, center):
        assert center.is_busy() is False
        gate = threading.Event()
        center.submit(TaskSpec(kind="collect_full", runner=lambda h: gate.wait(2) and "x"))
        assert wait_for(lambda: center.is_busy())
        gate.set()
        assert wait_for(lambda: center.is_busy() is False)


class TestRegistry:
    def test_kinds_cover_all_categories(self):
        """采集 / 数据处理 / 编排 三类任务都要在注册表里有归属。"""
        cats = {v["category"] for v in TASK_KINDS.values()}
        assert cats == {CATEGORY_COLLECT, CATEGORY_PROCESS, CATEGORY_FLOW}
        assert TASK_KINDS["orchestration"]["category"] == CATEGORY_FLOW

    def test_display_name_and_category_fall_back_safely(self):
        spec = TaskSpec(kind="unknown_kind", runner=lambda h: None)
        assert spec.category == CATEGORY_COLLECT      # 未知类型不抛异常
        assert spec.display_name == "unknown_kind"

    def test_explicit_name_overrides_registry(self):
        spec = TaskSpec(kind="collect_full", name="定时采集（macro）", runner=lambda h: None)
        assert spec.display_name == "定时采集（macro）"


class TestPagination:
    """任务列表分页：按入队时间倒序，页数/总数正确，越界页码自动钳位。"""

    def _seed(self, center, n, kind="collect_full"):
        ids = []
        for _ in range(n):
            ids.append(center.submit(TaskSpec(kind=kind, runner=lambda h: "ok")))
            wait_for(lambda: not center.is_busy())
        return ids

    def test_splits_pages_and_sorts_desc(self, center):
        ids = self._seed(center, 5)
        page1 = center.page(page=1, page_size=2)
        assert page1["total"] == 5 and page1["pages"] == 3
        assert len(page1["tasks"]) == 2
        # 最新入队的排在最前（同一秒入队时靠 rowid 兜底，分页不会漂移）
        assert page1["tasks"][0]["id"] == ids[-1]
        page3 = center.page(page=3, page_size=2)
        assert len(page3["tasks"]) == 1
        assert page3["tasks"][0]["id"] == ids[0]

    def test_out_of_range_page_is_clamped(self, center):
        self._seed(center, 3)
        assert center.page(page=99, page_size=2)["page"] == 2

    def test_count_and_page_respect_filters(self, center):
        self._seed(center, 2, kind="collect_full")
        center.submit(TaskSpec(kind="derived_recompute", runner=lambda h: "ok"))
        wait_for(lambda: not center.is_busy())
        assert center.count(category="collect") == 2
        assert center.count(category="process") == 1
        assert center.page(category="process", page_size=10)["total"] == 1


class TestOrchestrationSteps:
    def test_steps_are_persisted_from_handle(self, center):
        """编排任务的分步状态要能落库，否则详情页看不出卡在第几步。"""

        def runner(handle):
            handle.set_steps([{"stage": "collect", "status": "running"}])
            handle.set_steps([{"stage": "collect", "status": "success", "result": "1 行"}])
            return "编排 1 步：成功 1 步"

        task_id = center.submit(TaskSpec(kind="orchestration", runner=runner))
        assert wait_for(lambda: (center.get(task_id) or {}).get("status") == STATUS_SUCCESS)
        steps = center.get(task_id)["steps"]
        assert steps[-1]["status"] == "success"
        assert steps[-1]["result"] == "1 行"

    def test_scheduled_today_detects_schedule_trigger(self, center):
        from datetime import datetime

        day = datetime.now().strftime("%Y-%m-%d")
        assert center.scheduled_today(day) is False
        task_id = center.submit(TaskSpec(kind="orchestration", trigger="schedule",
                                        runner=lambda h: "ok"))
        assert wait_for(lambda: (center.get(task_id) or {}).get("status") == STATUS_SUCCESS)
        # 只认调度触发的编排任务，手动/重试的不算
        assert center.scheduled_today(day) is True
        assert center.scheduled_today("2000-01-01") is False

    def test_last_scheduled_at_returns_queued_time(self, center):
        """冷却式重复触发依赖最近一次调度时刻，跨重启也要能从库里恢复。"""
        from datetime import datetime

        day = datetime.now().strftime("%Y-%m-%d")
        assert center.last_scheduled_at(day) is None
        task_id = center.submit(TaskSpec(kind="orchestration", trigger="schedule",
                                        runner=lambda h: "ok"))
        assert wait_for(lambda: (center.get(task_id) or {}).get("status") == STATUS_SUCCESS)
        stored = center.last_scheduled_at(day)
        assert stored and stored.startswith(day)
        assert stored == center.get(task_id)["queued_at"]
        assert center.last_scheduled_at("2000-01-01") is None
