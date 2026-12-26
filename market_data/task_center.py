"""
归属：market_data.task_center（原根目录 task_center.py）。任务中心：采集任务与数据处理任务的统一排队、执行与留痕。

## 为什么要抽这一层

改造前「采集」和「数据处理」是两套逻辑：

- 采集走 `_submit` + 内存字典 `_jobs`，进程重启后任务记录全部丢失，看不到历史；
- 派生/交易重算直接同步跑在 HTTP 请求里，全量重算耗时一长就会把请求拖到超时；
- 两者抢同一个写入锁，并发提交直接 409 拒绝，用户只能反复重试。

现在统一为「任务」：

| 概念 | 说明 |
|---|---|
| 采集任务 `collect` | 全量采集 / 按类别精确采集 / 交易原始数据采集 / 文件导入 |
| 数据处理任务 `process` | 宏观指标重算 / 交易 11 指标重算 / 数仓分层重建 |

## 执行模型

- **单 worker 串行**：SQLite 是单写入者，并发写只会互相锁；排队比并发更稳，也让「正在运行」的含义唯一。
- **状态机**：`queued → running → success / failed / cancelled`，每次流转都落库。
- **取消**：排队中的任务可直接移出队列；已开始的采集任务在检查点抛 `TaskCancelled` 终止
  （采集按代码逐个执行，检查点放在每个代码/接口之后）。
- **强制停止**：与取消不同，不等检查点——立即写 `cancelled`、放弃当前 worker 线程并向其注入
  `TaskCancelled`，同时启动新 worker 接管后续排队任务；旧线程之后不再改写任务状态。
- **留痕**：任务执行期间的日志被截获存进 `task_run.logs`（最近 500 条），详情页可直接复盘。

任务记录写库失败不影响任务本身执行，只降级为「无历史」。
"""
from __future__ import annotations

import ctypes
import json
import logging
import queue
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

from market_data import storage

logger = logging.getLogger(__name__)

# 任务类别
CATEGORY_COLLECT = "collect"
CATEGORY_PROCESS = "process"
CATEGORY_FLOW = "flow"

# 任务类型 -> 展示名（新增类型时在这里登记，前端按 category 分组展示）
TASK_KINDS: dict[str, dict] = {
    "collect_full": {"name": "全量采集", "category": CATEGORY_COLLECT},
    "collect_partial": {"name": "精确采集", "category": CATEGORY_COLLECT},
    "collect_trade": {"name": "交易数据采集", "category": CATEGORY_COLLECT},
    "retry_failed": {"name": "失败接口重跑", "category": CATEGORY_COLLECT},
    "derived_recompute": {"name": "宏观指标重算", "category": CATEGORY_PROCESS},
    "trade_recompute": {"name": "交易指标重算", "category": CATEGORY_PROCESS},
    "dw_rebuild": {"name": "数仓分层重建", "category": CATEGORY_PROCESS},
    "process_batch": {"name": "数据处理批任务", "category": CATEGORY_PROCESS},
    # 编排任务：一个任务内按顺序执行多个步骤（采集 → 派生 → 交易 → 数仓），
    # 每步状态单独留痕在 task_run.steps，失败策略由步骤的 on_error 决定。
    "orchestration": {"name": "定时编排", "category": CATEGORY_FLOW},
}

STATUS_QUEUED = "queued"
STATUS_RUNNING = "running"
STATUS_SUCCESS = "success"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"

LOG_KEEP = 500
# 最近一周的任务留痕要保留，便于复盘调度/采集问题；前端按钮同步置灰
DELETE_KEEP_DAYS = 7


class TaskCancelled(Exception):
    """任务被用户取消。"""


@dataclass
class TaskSpec:
    kind: str
    params: dict = field(default_factory=dict)
    trigger: str = "manual"
    name: str = ""
    runner: Callable[["TaskHandle"], str | None] | None = None  # 无 runner 的任务只有 kind，不执行

    @property
    def category(self) -> str:
        return TASK_KINDS.get(self.kind, {}).get("category", CATEGORY_COLLECT)

    @property
    def display_name(self) -> str:
        base = TASK_KINDS.get(self.kind, {}).get("name", self.kind)
        return self.name or base


class TaskHandle:
    """交给任务函数的句柄：读参数、写结果、检查取消、上报编排步骤。"""

    def __init__(self, task_id: str, params: dict, persist_steps=None):
        self.id = task_id
        self.params = params
        self._persist_steps = persist_steps

    def check(self) -> None:
        """在耗时循环里调用；已请求取消则抛出。"""
        if TaskCenter.is_cancelled(self.id):
            raise TaskCancelled("任务已取消")

    def progress(self, text: str) -> None:
        logger.info("[%s] %s", self.id, text)

    def set_steps(self, steps: list[dict]) -> None:
        """把编排步骤的当前状态落库，任务详情页可实时看到执行到第几步。"""
        if self._persist_steps:
            try:
                self._persist_steps(steps)
            except Exception:  # noqa: BLE001 - 上报失败不影响任务执行
                pass


class _TaskLogHandler(logging.Handler):
    """把任务执行期间的日志截获到任务记录（同时仍会流向 root handler）。"""

    def __init__(self, sink: list, thread_id: int | None = None):
        super().__init__()
        self.sink = sink
        self.thread_id = thread_id

    def emit(self, record: logging.LogRecord):
        # 强制停止后旧任务线程可能短暂存活，只截获本任务线程的日志，避免串进新任务
        if self.thread_id is not None and threading.get_ident() != self.thread_id:
            return
        try:
            self.sink.append({
                "time": datetime.now().strftime("%H:%M:%S"),
                "level": record.levelname,
                "message": record.getMessage(),
            })
            if len(self.sink) > LOG_KEEP:
                del self.sink[: len(self.sink) - LOG_KEEP]
        except Exception:  # noqa: BLE001 - 日志截获失败不影响任务
            pass


class TaskCenter:
    """单例式任务中心：一个队列 + 一个 worker 线程。"""

    _cancelled: set[str] = set()
    _cancel_lock = threading.Lock()
    _instance: "TaskCenter | None" = None

    def __init__(self, db_provider: Callable[[], str | None]):
        self._db_provider = db_provider
        self._queue: "queue.Queue[str]" = queue.Queue()
        self._specs: dict[str, TaskSpec] = {}
        self._lock = threading.Lock()
        self._worker: threading.Thread | None = None
        self._running_id: str | None = None
        self.running = threading.Event()
        # 被强制停止的任务：旧线程退出时不得再改写 status/error（防止覆盖「已取消」）
        self._forced: set[str] = set()

    # ---------------- 单例 ----------------
    @classmethod
    def instance(cls, db_provider: Callable[[], str | None] | None = None) -> "TaskCenter":
        if cls._instance is None:
            cls._instance = cls(db_provider or (lambda: None))
        elif db_provider is not None:
            cls._instance._db_provider = db_provider
        return cls._instance

    # ---------------- 取消标记 ----------------
    @classmethod
    def is_cancelled(cls, task_id: str) -> bool:
        with cls._cancel_lock:
            return task_id in cls._cancelled

    @classmethod
    def _mark_cancelled(cls, task_id: str) -> None:
        with cls._cancel_lock:
            cls._cancelled.add(task_id)

    @classmethod
    def _clear_cancelled(cls, task_id: str) -> None:
        with cls._cancel_lock:
            cls._cancelled.discard(task_id)

    # ---------------- 提交 ----------------
    def submit(self, spec: TaskSpec) -> str:
        task_id = uuid.uuid4().hex[:12]
        self._ensure_worker()
        with self._lock:
            self._specs[task_id] = spec
        self._write(task_id, spec, status=STATUS_QUEUED, queued_at=_now())
        self._queue.put(task_id)
        logger.info("任务已入队：%s（%s / %s）", task_id, spec.category, spec.display_name)
        return task_id

    def _ensure_worker(self) -> None:
        with self._lock:
            if self._worker and self._worker.is_alive():
                return
            worker = threading.Thread(target=self._loop, daemon=True, name="task-center")
            self._worker = worker
        worker.start()

    # ---------------- 执行 ----------------
    def _loop(self) -> None:
        me = threading.current_thread()
        while True:
            with self._lock:
                # 被强制停止后放弃的旧 worker 不能再取新任务，否则会和接管的新 worker 并发执行
                if self._worker is not me:
                    return
            task_id = self._queue.get()
            taken = task_id
            try:
                with self._lock:
                    if self._worker is not me:
                        self._queue.put(task_id)   # 交还队列，由新 worker 处理
                        return
                    spec = self._specs.get(task_id)
                if spec is None:
                    continue
                if self.is_cancelled(task_id):
                    self._finish(task_id, STATUS_CANCELLED, error="排队期间被取消")
                    self._clear_cancelled(task_id)
                    with self._lock:
                        self._specs.pop(task_id, None)
                    continue
                self._execute(task_id, spec)
            except TaskCancelled:
                # 异步注入可能落在取任务之后、执行之前：尚未开始或被强停的任务按状态归还
                task = self.get(taken)
                if task and task["status"] == STATUS_QUEUED and not self.is_cancelled(taken):
                    self._queue.put(taken)
                return

    def _is_owner(self, task_id: str, me: threading.Thread) -> bool:
        """当前线程是否仍是该任务的合法执行者（强制停止后旧线程不再是）。"""
        with self._lock:
            if task_id in self._forced:
                return False
            return self._worker is me and self._running_id == task_id

    def _execute(self, task_id: str, spec: TaskSpec) -> None:
        me = threading.current_thread()
        logs: list[dict] = []
        handler = _TaskLogHandler(logs, thread_id=me.ident)
        root = logging.getLogger()
        root.addHandler(handler)
        started = time.perf_counter()
        with self._lock:
            self._running_id = task_id
        self.running.set()
        self._write(task_id, spec, status=STATUS_RUNNING, start_at=_now())
        try:
            result = spec.runner(TaskHandle(task_id, spec.params,
                                            persist_steps=lambda s: self._write_steps(task_id, s))
                                 ) if spec.runner else None
            elapsed = int((time.perf_counter() - started) * 1000)
            # 注意用 is None 判断：0 行也是有效结果，不能被 `or ""` 吞掉
            if self._is_owner(task_id, me):
                self._finish(task_id, STATUS_SUCCESS,
                             result="" if result is None else str(result),
                             duration_ms=elapsed, logs=logs)
        except TaskCancelled as exc:
            elapsed = int((time.perf_counter() - started) * 1000)
            if self._is_owner(task_id, me):
                self._finish(task_id, STATUS_CANCELLED, error=str(exc),
                             duration_ms=elapsed, logs=logs)
        except Exception as exc:  # noqa: BLE001 - 任何异常都要落库，不能吞掉任务状态
            elapsed = int((time.perf_counter() - started) * 1000)
            logger.exception("任务执行失败：%s", task_id)
            if self._is_owner(task_id, me):
                self._finish(task_id, STATUS_FAILED, error=f"{type(exc).__name__}: {exc}",
                             duration_ms=elapsed, logs=logs)
        finally:
            try:
                root.removeHandler(handler)
            except Exception:  # noqa: BLE001 - 清理失败不能阻断后续状态收尾
                pass
            with self._lock:
                owned = self._worker is me and self._running_id == task_id
                if owned:
                    self._running_id = None
                self._specs.pop(task_id, None)
                self._forced.discard(task_id)
            if owned:
                self.running.clear()
            self._clear_cancelled(task_id)

    # ---------------- 查询 / 操作 ----------------
    def get(self, task_id: str) -> dict | None:
        db = self._db_provider()
        if not db:
            return None
        with storage.connect(db) as conn:
            row = conn.execute("SELECT * FROM task_run WHERE id=?", (task_id,)).fetchone()
        return _row_to_task(row) if row else None

    def list_tasks(self, category: str | None = None, status: str | None = None,
             limit: int = 50, offset: int = 0) -> list[dict]:
        """任务列表：按入队时间倒序（同一秒内按写入顺序倒序，保证分页稳定）。"""
        db = self._db_provider()
        if not db:
            return []
        where, args = _filter_sql(category, status)
        with storage.connect(db) as conn:
            rows = conn.execute(
                f"SELECT * FROM task_run{where} ORDER BY queued_at DESC, rowid DESC "
                "LIMIT ? OFFSET ?",
                args + [int(limit), max(0, int(offset))],
            ).fetchall()
        return [_row_to_task(r, with_logs=False) for r in rows]

    def count(self, category: str | None = None, status: str | None = None) -> int:
        """当前筛选条件下的任务总数，供分页计算总页数。"""
        db = self._db_provider()
        if not db:
            return 0
        where, args = _filter_sql(category, status)
        with storage.connect(db) as conn:
            row = conn.execute(f"SELECT COUNT(*) AS n FROM task_run{where}", args).fetchone()
        return int(row["n"] if row else 0)

    def page(self, category: str | None = None, status: str | None = None,
             page: int = 1, page_size: int = 20) -> dict:
        """分页查询：页码越界自动钳到最后一页，返回 total/pages 供前端渲染分页条。"""
        page_size = max(1, min(int(page_size or 20), 100))
        total = self.count(category=category, status=status)
        pages = max(1, (total + page_size - 1) // page_size)
        page = max(1, min(int(page or 1), pages))
        return {
            "tasks": self.list_tasks(category=category, status=status,
                               limit=page_size, offset=(page - 1) * page_size),
            "total": total, "pages": pages, "page": page, "page_size": page_size,
        }

    def cancel(self, task_id: str) -> dict:
        """取消任务：排队中直接出队；运行中打标记，由任务检查点终止。"""
        task = self.get(task_id)
        if not task:
            raise KeyError(task_id)
        if task["status"] in (STATUS_SUCCESS, STATUS_FAILED, STATUS_CANCELLED):
            return {"ok": False, "reason": "任务已结束", "task": task}
        self._mark_cancelled(task_id)
        if task["status"] == STATUS_QUEUED:
            # 直接从队列摘除，worker 取到时会因取消标记而跳过
            self._finish(task_id, STATUS_CANCELLED, error="排队期间被取消")
            return {"ok": True, "reason": "已取消（排队中）", "task": self.get(task_id)}
        return {"ok": True,
                "reason": "已请求取消；数据处理任务会在下一步骤前终止，采集任务会跑完当前批次",
                "task": self.get(task_id)}

    def force_stop(self, task_id: str) -> dict:
        """强制停止任务：不等检查点，立即结束任务并释放任务队列。

        与 cancel 的区别：cancel 只对运行中任务打标记、由任务在检查点自行终止
        （无检查点的采集任务可能跑完整批才停）；force_stop 适用于卡住/必须立即
        腾出队列的场景：
          - 排队中：直接置 cancelled（不会执行）；
          - 运行中：立即写 cancelled，放弃当前 worker 并向旧线程注入 TaskCancelled，
            启动新 worker 接管后续排队任务。旧线程之后不再改写任务状态，已写入的
            数据不会回滚；若旧线程正阻塞在外部请求中，需等该请求返回后才真正退出。
        """
        task = self.get(task_id)
        if not task:
            raise KeyError(task_id)
        if task["status"] in (STATUS_SUCCESS, STATUS_FAILED, STATUS_CANCELLED):
            return {"ok": False, "reason": "任务已结束", "task": task}
        self._mark_cancelled(task_id)
        if task["status"] == STATUS_QUEUED:
            self._finish(task_id, STATUS_CANCELLED, error="排队期间被强制停止")
            with self._lock:
                self._specs.pop(task_id, None)
            return {"ok": True, "reason": "已强制停止（排队中，尚未执行）", "task": self.get(task_id)}

        with self._lock:
            worker = self._worker if self._running_id == task_id else None
            if worker is not None:
                self._forced.add(task_id)
                # 先放弃当前 worker，旧线程收尾时看到 owner 已变，不会覆盖新状态
                self._worker = None
                self._running_id = None
        if worker is not None:
            self.running.clear()
        self._finish(task_id, STATUS_CANCELLED, error="被用户强制停止")
        if worker is None:
            return {"ok": True, "reason": "任务已标记为取消（不在当前执行线程中）",
                    "task": self.get(task_id)}
        self._abort_thread(worker)
        self._ensure_worker()
        return {"ok": True, "reason": "已强制停止，后续待执行任务继续运行",
                "task": self.get(task_id)}

    @staticmethod
    def _abort_thread(worker: threading.Thread) -> None:
        """向旧 worker 线程异步注入 TaskCancelled，促使其尽快退出。

        异步异常在下一次 Python 字节码执行时生效：阻塞中的网络/IO 调用返回后才会抛出。
        它只是加速释放，不承担界面状态与队列恢复（那由放弃 worker + 新 worker 保证）。
        """
        tid = worker.ident
        if not tid:
            return
        try:
            res = ctypes.pythonapi.PyThreadState_SetAsyncExc(
                ctypes.c_ulong(tid), ctypes.py_object(TaskCancelled))
            if res > 1:  # 异常状态异常时回滚，避免影响其它线程
                ctypes.pythonapi.PyThreadState_SetAsyncExc(ctypes.c_ulong(tid), None)
        except Exception:  # noqa: BLE001 - 注入失败只退化为旧线程跑完自行退出
            logger.debug("向任务执行线程 %s 注入取消异常失败", tid, exc_info=True)

    def delete(self, task_id: str) -> dict:
        """删除任务留痕：只删已结束任务，运行/排队中的任务必须先取消。

        删除的只是 task_run 记录，不会触碰任何采集原数据、配置或监控记录。
        最近一周（按入队时间）的任务要保留便于复盘，前端按钮同步置灰。
        调度触发的任务被删掉后，当天的冷却/去重依据会消失（进程重启时
        可能重复触发一次），所以前端确认文案里对此做了提示。
        """
        task = self.get(task_id)
        if not task:
            raise KeyError(task_id)
        if task["status"] in (STATUS_QUEUED, STATUS_RUNNING):
            return {"ok": False, "reason": "任务尚未结束，请先取消再删除", "task": task}
        if _within_delete_window(task.get("queued_at")):
            return {"ok": False, "reason": f"最近一周内的任务不可删除（保留 {DELETE_KEEP_DAYS} 天便于复盘）",
                    "task": task}
        db = self._db_provider()
        if not db:
            return {"ok": False, "reason": "未配置数据库", "task": task}
        with storage.connect(db) as conn:
            cur = conn.execute("DELETE FROM task_run WHERE id=?", (task_id,))
        self._clear_cancelled(task_id)
        return {"ok": bool(cur.rowcount), "deleted": int(cur.rowcount), "task": task}

    def counts(self) -> dict:
        db = self._db_provider()
        if not db:
            return {}
        with storage.connect(db) as conn:
            rows = conn.execute(
                "SELECT status, COUNT(*) AS n FROM task_run GROUP BY status"
            ).fetchall()
        return {str(r["status"]): int(r["n"]) for r in rows}

    def recover_stale(self) -> int:
        """服务启动时收尾：把上个进程遗留的 queued/running 任务标记为失败。

        任务在内存队列里排队，进程一重启队列就没了，这些记录会永远停在「运行中」，
        既误导看板状态也无法重试。这里统一改成 failed 并注明原因。
        """
        db = self._db_provider()
        if not db:
            return 0
        try:
            with storage.connect(db) as conn:
                cur = conn.execute(
                    "UPDATE task_run SET status=?, end_at=?, error=? "
                    "WHERE status IN (?, ?)",
                    (STATUS_FAILED, _now(), "服务重启，任务中断",
                     STATUS_QUEUED, STATUS_RUNNING),
                )
                n = int(cur.rowcount or 0)
        except Exception as exc:  # noqa: BLE001 - 收尾失败不该阻断启动
            logger.debug("任务收尾失败：%s", exc)
            return 0
        if n:
            logger.warning("启动收尾：%d 个未完成任务已标记为失败（服务重启中断）", n)
        return n

    def is_busy(self) -> bool:
        """有任务正在执行或队列里还有待跑任务。"""
        return self.running.is_set() or not self._queue.empty()

    def last_scheduled_at(self, day: str, kind: str = "orchestration",
                          name: str | None = None) -> str | None:
        """当天最近一次调度触发的 queued_at（YYYY-MM-DD HH:MM:SS），无则 None。

        用于调度器的「触发后冷却 N 分钟」判定：跨进程重启后内存标记丢失，
        仍能从库里的任务留痕推算出上次触发时刻，避免重启即重复触发。

        name 给定则按任务名精确匹配（可管理的定时任务各有独立 name，用来做
        每个任务自己的冷却判定）；否则按 kind 匹配，保持主调度的原有行为。
        """
        db = self._db_provider()
        if not db:
            return None
        where, key = ("name=?", name) if name is not None else ("kind=?", kind)
        try:
            with storage.connect(db) as conn:
                row = conn.execute(
                    f"SELECT queued_at FROM task_run WHERE {where} AND trigger_type='schedule' "
                    "AND substr(queued_at, 1, 10)=? ORDER BY queued_at DESC LIMIT 1",
                    (key, day),
                ).fetchone()
        except Exception:  # noqa: BLE001 - 查询失败按「无记录」处理，宁可多跑一次
            return None
        return str(row["queued_at"]) if row else None

    def scheduled_today(self, day: str, kind: str = "orchestration",
                        name: str | None = None) -> bool:
        """当天是否已有调度触发的任务记录。

        调度器内存里的「今日已触发」标记会随进程重启丢失，重启后若仍在补跑窗口内
        就会重复触发一次。这里用库里的任务记录做第二道判断，跨重启也成立。
        name 给定则按任务名精确匹配（独立定时任务各自冷却），否则按 kind。
        """
        db = self._db_provider()
        if not db:
            return False
        where, key = ("name=?", name) if name is not None else ("kind=?", kind)
        try:
            with storage.connect(db) as conn:
                row = conn.execute(
                    f"SELECT 1 FROM task_run WHERE {where} AND trigger_type='schedule' "
                    "AND substr(queued_at, 1, 10)=? LIMIT 1",
                    (key, day),
                ).fetchone()
        except Exception:  # noqa: BLE001 - 查询失败按「未触发」处理，宁可多跑一次
            return False
        return row is not None

    def scheduled_succeeded_today(self, day: str, kind: str = "orchestration",
                                  name: str | None = None) -> bool:
        """当天是否已有调度触发且「成功结束」的任务记录。

        调度器的重试只针对失败场景：一旦今日编排成功，无论距上次多久都不应再跑，
        否则会白白重复采集、重复消耗外部接口配额。查询失败按「未成功」处理——
        宁可多跑一次，也不要因为读库异常把当天的正常采集吞掉。
        name 给定则按任务名精确匹配（独立定时任务各自判断），否则按 kind。
        """
        db = self._db_provider()
        if not db:
            return False
        where, key = ("name=?", name) if name is not None else ("kind=?", kind)
        try:
            with storage.connect(db) as conn:
                row = conn.execute(
                    f"SELECT 1 FROM task_run WHERE {where} AND trigger_type='schedule' "
                    "AND status='success' AND substr(queued_at, 1, 10)=? LIMIT 1",
                    (key, day),
                ).fetchone()
        except Exception:  # noqa: BLE001 - 查询失败按「未成功」处理，宁可多跑一次
            return False
        return row is not None

    # ---------------- 落库 ----------------
    def _write(self, task_id: str, spec: TaskSpec, **fields) -> None:
        db = self._db_provider()
        if not db:
            return
        payload = {
            "id": task_id,
            "kind": spec.kind,
            "category": spec.category,
            "name": spec.display_name,
            "trigger_type": spec.trigger,
            "params": json.dumps(spec.params or {}, ensure_ascii=False),
            "status": STATUS_QUEUED,
            "queued_at": _now(),
        }
        payload.update(fields)
        # 兜底：dict/list 不能直接进 SQLite 参数，统一转 JSON 文本
        payload = {
            k: (json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v)
            for k, v in payload.items()
        }
        cols = ", ".join(payload)
        marks = ", ".join("?" for _ in payload)
        try:
            with storage.connect(db) as conn:
                conn.execute(
                    f"INSERT INTO task_run({cols}) VALUES({marks}) "
                    "ON CONFLICT(id) DO UPDATE SET "
                    + ", ".join(f"{k}=excluded.{k}" for k in payload if k != "id"),
                    list(payload.values()),
                )
        except Exception as exc:  # noqa: BLE001 - 留痕失败不该影响任务
            logger.debug("任务记录写库失败：%s", exc)

    def _write_steps(self, task_id: str, steps: list[dict]) -> None:
        """编排任务分步状态增量落库（每步开始/结束各写一次，详情页可实时看）。"""
        db = self._db_provider()
        if not db:
            return
        try:
            with storage.connect(db) as conn:
                conn.execute(
                    "UPDATE task_run SET steps=? WHERE id=?",
                    (json.dumps(steps, ensure_ascii=False), task_id),
                )
        except Exception as exc:  # noqa: BLE001 - 步骤留痕失败不影响任务
            logger.debug("任务步骤写库失败：%s", exc)

    def _finish(self, task_id: str, status: str, result: str | None = None,
                error: str | None = None, duration_ms: int | None = None,
                logs: list | None = None) -> None:
        db = self._db_provider()
        if not db:
            return
        try:
            with storage.connect(db) as conn:
                conn.execute(
                    "UPDATE task_run SET status=?, end_at=?, result=?, error=?, "
                    "duration_ms=COALESCE(?, duration_ms), "
                    "logs=COALESCE(?, logs) WHERE id=?",
                    (status, _now(), result, error, duration_ms,
                     json.dumps(logs, ensure_ascii=False) if logs is not None else None,
                     task_id),
                )
        except Exception as exc:  # noqa: BLE001
            logger.debug("任务状态写库失败：%s", exc)
        if status == STATUS_SUCCESS:
            logger.info("任务完成：%s", task_id)
        elif status == STATUS_FAILED:
            logger.warning("任务失败：%s | %s", task_id, error)
        elif status == STATUS_CANCELLED:
            logger.warning("任务取消：%s | %s", task_id, error)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _within_delete_window(queued_at) -> bool:
    """入队时间是否落在删除保护窗口内；时间格式异常按保护处理，避免绕过。"""
    try:
        dt = datetime.strptime(str(queued_at)[:19], "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return True
    return dt >= datetime.now() - timedelta(days=DELETE_KEEP_DAYS)


def _filter_sql(category: str | None, status: str | None) -> tuple[str, list]:
    """拼接任务列表的 WHERE 子句（表名列名均为内部常量，参数走占位符）。"""
    clauses, args = [], []
    if category:
        clauses.append("category=?")
        args.append(category)
    if status:
        clauses.append("status=?")
        args.append(status)
    return ((" WHERE " + " AND ".join(clauses)) if clauses else ""), args


def _row_to_task(row, with_logs: bool = True) -> dict:
    def _loads(raw, default):
        try:
            return json.loads(raw) if raw else default
        except (TypeError, ValueError):
            return default

    task = {
        "id": row["id"],
        "kind": row["kind"],
        "category": row["category"],
        "name": row["name"],
        "trigger": row["trigger_type"],
        "params": _loads(row["params"], {}),
        "status": row["status"],
        "queued_at": row["queued_at"],
        "start_at": row["start_at"],
        "end_at": row["end_at"],
        "duration_ms": row["duration_ms"],
        "result": row["result"],
        "error": row["error"],
    }
    if with_logs:
        task["logs"] = _loads(row["logs"], [])
    task["steps"] = _loads(row["steps"], []) if "steps" in row.keys() else []
    return task
