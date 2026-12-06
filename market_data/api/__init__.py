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
| 4 | ``dashboard`` ``export`` ``taskapi`` ``collect`` ``settings`` ``assets`` | 各业务域路由 |

``runtime`` 与 ``tasks`` 在运行期互相引用（调度器要提交任务、任务要读配置）。
两条边一律写成**模块级引用 + 调用时取属性**（``runtime._cfg()`` / ``tasks._submit_runner(...)``），
不在导入期把函数对象绑成本地副本——副本会让 ``monkeypatch.setattr(runtime, "_cfg", fake)``
穿不透，也会让「同一符号两份状态」的问题藏起来。
"""
from __future__ import annotations

from fastapi import APIRouter

from . import state, runtime, dataio, tasks, auth, system, overview, monitor, data, dashboard, export, taskapi, collect, settings, assets  # noqa: F401  — 顺序即依赖顺序，不可调整

# runtime 在 tasks 之前导入（tasks 依赖 runtime），这里把 tasks 模块对象补给它。
runtime._bind_pkg_peers()

# 汇总全部子模块的路由，供主应用一次性挂载。
MODULES = (auth, system, overview, monitor, data, dashboard, export,
           taskapi, collect, settings, assets)
api_router = APIRouter()
for _m in MODULES:
    api_router.include_router(_m.router)

__all__ = ["api_router", "MODULES", "state", "runtime", "security", "dataio",
           "tasks", "auth", "system", "overview", "monitor", "data",
           "dashboard", "export", "taskapi", "collect", "settings", "assets"]
