"""任务中心接口。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations


import json

from fastapi import APIRouter, HTTPException

# 业务层依赖（单向，不反向引用上层）

router = APIRouter()

from . import runtime, tasks  # 模块级引用：调用时才取属性，测试打桩才能穿透

@router.get("/api/jobs/{job_id}")
def api_job(job_id: str):
    """兼容旧前端的任务查询：返回 status / logs / result，数据来自 task_run 表。"""
    task = runtime.TASK_CENTER.get(job_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {
        "id": task["id"], "kind": task["kind"], "status": task["status"],
        "start": task["start_at"], "end": task["end_at"],
        "logs": task.get("logs") or [], "result": task.get("result"),
        "error": task.get("error"),
    }

@router.get("/api/jobs")
def api_jobs():
    tasks = runtime.TASK_CENTER.list_tasks(limit=20)
    return {"jobs": [{
        "id": t["id"], "kind": t["kind"], "status": t["status"],
        "start": t["start_at"], "end": t["end_at"],
    } for t in tasks]}

@router.get("/api/tasks")
def api_tasks(category: str | None = None, status: str | None = None,
              page: int = 1, page_size: int = 20, limit: int | None = None):
    """任务分页列表，按入队时间倒序。

    `page/page_size` 为标准分页；`limit` 保留给旧调用（等价于单页取 N 条，不分页）。
    """
    if limit is not None:
        page_size = max(1, min(int(limit or 50), 200))
        page = 1
    result = runtime.TASK_CENTER.page(category=category, status=status,
                              page=page, page_size=page_size)
    result.update({"counts": runtime.TASK_CENTER.counts(), "running": runtime.TASK_CENTER.is_busy()})
    return result

@router.get("/api/tasks/exchange-cooldown")
def api_exchange_cooldown():
    """交易所采集失败冷却状态（上交所需手动恢复；深交所到参考时间自动恢复后续请求）。"""
    from market_data.collectors import trade as trade_collector

    db = runtime._db_path(runtime._cfg())
    cooldowns = trade_collector.exchange_cooldown_status(db)
    return {"cooldowns": cooldowns,
            "any_active": any(c["active"] for c in cooldowns),
            "manual_recovery": any(c["active"] and c.get("manual_recovery") for c in cooldowns),
            "auto_recovery": any(c["active"] and c.get("auto_recovery") for c in cooldowns)}

@router.post("/api/tasks/exchange-cooldown/recover")
def api_exchange_cooldown_recover(payload: dict | None = None):
    """手动恢复交易所采集：清除指定市场（sse / szse / all）的失败冷却标记。"""
    payload = payload or {}
    market = str(payload.get("market") or "all").strip().lower()
    if market not in ("all", "sse", "szse"):
        raise HTTPException(status_code=400, detail="market 只能是 sse、szse 或 all")
    db = runtime._db_path(runtime._cfg())
    if db is None:
        raise HTTPException(status_code=503, detail="未配置数据库")
    from market_data.collectors import trade as trade_collector

    cleared = trade_collector.reset_exchange_cooldown(db, market)
    labels = {"sse": "上交所", "szse": "深交所"}
    name = "、".join(labels.get(m, m) for m in cleared)
    return {
        "ok": True, "cleared": cleared,
        "reason": (f"已手动恢复{name}采集；下次采集将重新请求" if cleared
                   else "该市场当前不在冷却中"),
        "cooldowns": trade_collector.exchange_cooldown_status(db),
    }

@router.get("/api/tasks/{task_id}")
def api_task(task_id: str):
    task = runtime.TASK_CENTER.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    return task

@router.post("/api/tasks")
def api_task_create(payload: dict | None = None):
    """按类型创建并执行任务：{kind, params}。供任务中心「立即执行」使用。"""
    payload = payload or {}
    kind = str(payload.get("kind") or "").strip()
    if not kind:
        raise HTTPException(status_code=400, detail="缺少任务类型 kind")
    try:
        runner, name, params = tasks._build_task_runner(kind, payload.get("params") or {})
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    task_id = tasks._submit_runner(kind, runner, name=name, params=params, trigger="manual")
    return {"task_id": task_id, "id": task_id}

@router.post("/api/tasks/{task_id}/cancel")
def api_task_cancel(task_id: str):
    try:
        return runtime.TASK_CENTER.cancel(task_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="任务不存在")

@router.post("/api/tasks/{task_id}/force-stop")
def api_task_force_stop(task_id: str):
    """强制停止任务：立即置为已取消并释放任务队列（不等任务检查点）。"""
    try:
        return runtime.TASK_CENTER.force_stop(task_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="任务不存在")

def _retry_mode(mode: str | None) -> str:
    """restart=重头重跑（默认，等价旧行为）；resume=从失败节点续跑。"""
    m = str(mode or "restart").strip().lower()
    if m not in ("restart", "resume"):
        raise HTTPException(status_code=400, detail="mode 只能是 restart（重头重跑）或 resume（从失败节点续跑）")
    return m

def _resume_index(task: dict) -> int | None:
    """失败节点下标：第一个 failed 步骤；没有则退化为第一个 pending/running。

    只有编排任务（kind=orchestration）才有步骤概念；采集/重算类任务失败后
    只能整件事重来，所以返回 None。
    """
    if str(task.get("kind") or "") != "orchestration":
        return None
    steps = task.get("steps") or []
    for i, st in enumerate(steps):
        if str(st.get("status")) == "failed":
            return i
    for i, st in enumerate(steps):
        if str(st.get("status")) in ("pending", "running"):
            return i
    return None

@router.post("/api/tasks/{task_id}/retry")
def api_task_retry(task_id: str, mode: str = "restart"):
    """重跑任务：`mode=restart` 重头再来，`mode=resume` 从失败节点续跑。

    两种语义必须分开：编排任务失败在「数仓重建」时，续跑只该重跑失败那一步；
    而采集/重算类任务没有步骤，只能整件事重来（请求 resume 会得到 400）。
    """
    task = runtime.TASK_CENTER.get(task_id)
    if not task:
        raise HTTPException(status_code=404, detail="任务不存在")
    m = _retry_mode(mode)
    params = dict(task.get("params") or {})
    resume_from = None
    if m == "resume":
        resume_from = _resume_index(task)
        if resume_from is None:
            raise HTTPException(
                status_code=400,
                detail="该任务没有可续跑的失败节点（仅编排任务支持从失败步骤续跑，其它任务请用重头重跑）")
        params["resume_from"] = resume_from
    else:
        params.pop("resume_from", None)     # 重头重跑不能带上上次的续跑下标
    try:
        runner, name, params = tasks._build_task_runner(task["kind"], params)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    new_id = tasks._submit_runner(task["kind"], runner, name=name, params=params,
                                  trigger="retry" if m == "restart" else "resume")
    return {"task_id": new_id, "id": new_id, "source_task": task_id,
            "mode": m, "resume_from": resume_from}

def _params_key(params) -> str:
    """参数指纹：用于判断「同类型同参数的任务是否已在队列里」。"""
    try:
        return json.dumps(params or {}, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return str(params)


@router.post("/api/tasks/retry-failed")
def api_task_retry_failed(category: str | None = None, limit: int = 20,
                          mode: str = "restart"):
    """一键重跑失败任务（按入队时间倒序，最多 limit 条）。

    只挑 `status=failed`；`cancelled` 不算失败（用户主动取消的通常不该被批量重跑）。

    去重规则：队列里已有 **同 kind + 同参数** 的 queued/running 任务时跳过，
    否则连点几次「重跑失败」会把同一件事排进队列很多遍，串行 worker 要跑很久。
    单条重跑（`/api/tasks/{id}/retry`）不做这个去重，那是用户的明确指令。
    """
    limit = max(1, min(int(limit or 20), 50))
    m = _retry_mode(mode)
    cat = (category or "").strip() or None
    failed = runtime.TASK_CENTER.list_tasks(category=cat, status="failed", limit=limit)
    if not failed:
        return {"scanned": 0, "retried": 0, "task_ids": [], "skipped": []}

    busy: set[tuple[str, str]] = set()
    for st in ("queued", "running"):
        for t in runtime.TASK_CENTER.list_tasks(status=st, limit=200):
            busy.add((str(t.get("kind") or ""), _params_key(t.get("params"))))

    task_ids: list[str] = []
    skipped: list[dict] = []
    for t in failed:
        key = (str(t.get("kind") or ""), _params_key(t.get("params")))
        if key in busy:
            skipped.append({"id": t["id"], "reason": "同类型同参数的任务已在排队或运行"})
            continue
        params = dict(t.get("params") or {})
        if m == "resume":
            idx = _resume_index(t)
            if idx is None:
                skipped.append({"id": t["id"], "reason": "无失败节点可续跑（非编排任务）"})
                continue
            params["resume_from"] = idx
        else:
            params.pop("resume_from", None)
        try:
            runner, name, params = tasks._build_task_runner(t["kind"], params)
        except ValueError as exc:      # 参数已失效（如引用了不存在的标的）
            skipped.append({"id": t["id"], "reason": str(exc)})
            continue
        task_ids.append(tasks._submit_runner(t["kind"], runner, name=name,
                                             params=params,
                                             trigger="retry" if m == "restart" else "resume"))
        busy.add(key)
    return {"scanned": len(failed), "retried": len(task_ids), "mode": m,
            "task_ids": task_ids, "skipped": skipped}


@router.post("/api/tasks/{task_id}/delete")
def api_task_delete(task_id: str):
    """删除任务执行留痕；运行/排队中的任务要先取消，避免删记录但任务仍在跑。"""
    try:
        result = runtime.TASK_CENTER.delete(task_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="任务不存在")
    if not result.get("ok"):
        raise HTTPException(status_code=409, detail=result.get("reason") or "任务无法删除")
    return result
