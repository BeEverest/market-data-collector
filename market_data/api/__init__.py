"""Web API 层：按业务域拆分 FastAPI 路由。

模块按依赖上下分层，导入顺序即拓扑序（下层先导入、上层后导入）：

| 层 | 模块 | 职责 |
| --- | --- | --- |
| 0 | ``state`` | 全局状态与常量：配置缓存句柄、日志缓冲、看板常量、安全守卫 |
| 1 | ``runtime`` | 运行时依赖：配置 / DB 路径 / 实时日志 / 看板缓存与并发闸门 / 耗时队列 / 调度器 |
| 2 | ``security`` | 鉴权中间件、安全响应头、审计 |
| 2 | ``dataio`` | 数据读取与公共件：分页、DataFrame 转记录、导出路径校验 |
| 3 | ``tasks`` | 任务执行体：采集 / 派生 / 交易计算 / 编排 / 重试 |
| 4 | ``auth`` ``system`` ``overview`` ``monitor`` ``data`` |
| 4 | ``dashboard`` ``export`` ``taskapi`` ``collect`` ``settings`` | 各业务域路由 |

``runtime`` 与 ``tasks`` 在运行期互相引用（调度器要提交任务、任务要读配置），
两条边通过模块级的 ``_bind()`` 延迟注入打破导入环，不影响运行期调用。
"""
from __future__ import annotations

from fastapi import APIRouter

from . import (  # noqa: F401  — 顺序即依赖顺序，不可调整
    state,
    runtime,
    security,
    dataio,
    tasks,
    auth,
    system,
    overview,
    monitor,
    data,
    dashboard,
    export,
    taskapi,
    collect,
    settings,
)

# 打破 runtime <-> tasks 的导入环：全部模块导入完成后一次性注入跨层名字。
runtime._bind(tasks=tasks, state=state)
tasks._bind(runtime=runtime, state=state, dataio=dataio)

# 汇总全部子模块的路由，供主应用一次性挂载。
MODULES = (auth, system, overview, monitor, data, dashboard, export,
           taskapi, collect, settings)
api_router = APIRouter()
for _m in MODULES:
    api_router.include_router(_m.router)

__all__ = ["api_router", "MODULES", "state", "runtime", "security", "dataio",
           "tasks", "auth", "system", "overview", "monitor", "data",
           "dashboard", "export", "taskapi", "collect", "settings"]
