#!/usr/bin/env python3
"""投研大盘数据采集系统 - Web 看板服务（兼容门面）。

启动：
    python web_app.py                # 按 config.json 的 web.host/port 启动
    python web_app.py --port 9000    # 覆盖端口

浏览器访问 http://127.0.0.1:8000 。所有采集/重跑在后台线程执行，前端轮询任务状态。
业务数据、接口监控与 ETF 配置以 SQLite 为主存储；CSV/Excel 为按需导出快照。

实现已按职责拆分到 ``market_data.api`` 子包（详见该包文档）。本模块只做三件事：

1. 建立 ``app`` 实例并挂载全部子路由、中间件与静态资源；
2. 把子包里的全部符号（含下划线内部函数）镜像到本模块命名空间，使既有
   ``web_app.xxx`` 引用与测试夹具零改动即可工作；
3. 保留命令行入口 ``main()``。

镜像采用「同对象引用」而非复制：``_DASH_RESP_CACHE`` / ``TASK_CENTER`` 这类可变全局
在子包与门面之间必须指向同一个对象。未枚举到的名字由 ``__getattr__`` 回落到子包。
"""
from __future__ import annotations

import argparse
import logging
import os
import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import uvicorn  # noqa: E402

from market_data import pipeline as _pipeline_mod  # noqa: E402
from market_data.api import MODULES, api_router  # noqa: E402
from market_data.api import (  # noqa: E402
    auth, collect, dashboard, data, dataio, export, monitor, overview,
    runtime, security, settings, startup, state, system, taskapi, tasks,
)

# pipeline 也纳入：api 层通过 `_pipeline.xxx` 调用采集编排，
# 测试里的 web_app._collect / web_app.load_config 等补丁必须能落到 pipeline 上。
_SUBMODULES = (state, runtime, security, dataio, tasks, auth, system, overview,
               monitor, data, dashboard, export, taskapi, collect, settings,
               _pipeline_mod)

# 主应用实例：与拆分前完全一致，子包里的路由都挂到它上面。
app = state.app
app.include_router(api_router)
system.install(app)

# 子包公共 API 全部导出（路由函数、执行体、常量、可变全局）。
for _m in _SUBMODULES:
    for _k in dir(_m):
        if _k.startswith("__") or _k in {"router", "app"}:
            continue
        if _k not in globals():
            globals()[_k] = getattr(_m, _k)


# 门面 ↔ 子包的同步机制
# ---------------------------------------------------------------------------
# 测试与外部脚本习惯 monkeypatch.setattr(web_app, "CONFIG_PATH", tmp)、
# web_app._submit = fake 这类写法。子包内各模块用裸名引用这些符号，
# 只改门面局部变量不会生效，因此赋值时要把新值广播给所有持有该名字的子模块，
# 保证整个进程只存在一份有效值——这也是 80+ 处既有测试零改动的前提。
# pipeline 也纳入：api 层通过 `_pipeline.xxx` 调用采集编排，
# 测试里的 web_app._collect / web_app.load_config 等补丁必须能落到 pipeline 上。
_SUBMODULES = (state, runtime, security, dataio, tasks, auth, system, overview,
               monitor, data, dashboard, export, taskapi, collect, settings,
               _pipeline_mod)
# 导入时快照每个名字的首个归属模块，用于区分「门面自有名字」与「子包共享名字」。
_HOME: dict[str, object] = {}
for _m in _SUBMODULES:
    for _k in dir(_m):
        if _k.startswith("__"):
            continue
        _HOME.setdefault(_k, _m)


class _FacadeModule(type(sys)):
    """``web_app.X = v`` 时把 v 广播到所有定义了 X 的子模块。"""

    def __setattr__(cls, name, value):
        super().__setattr__(name, value)
        if name not in _HOME:
            return
        for mod in _SUBMODULES:
            if name in getattr(mod, "__dict__", {}):
                try:
                    setattr(mod, name, value)
                except Exception:  # noqa: BLE001 - 广播失败不应影响主流程
                    pass


sys.modules[__name__].__class__ = _FacadeModule


def __getattr__(name: str):
    """模块级属性回落：``web_app.xxx`` 未在门面本地定义时，到子包里按名查找。"""
    for m in _SUBMODULES:
        if hasattr(m, name):
            return getattr(m, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def main() -> None:
    """命令行入口：按配置或命令行参数启动 uvicorn。

    启动前的准备（任务收尾、权限初始化、DWS 补建、预热、任务种子、调度器）
    全部在 ``startup.prepare_runtime()`` 里，详细原因见该模块文档。
    """
    cfg = _cfg().get("web", {})
    host = _HOST_OVERRIDE or cfg.get("host", "0.0.0.0")
    env_port = os.environ.get("PORT")
    port = _PORT_OVERRIDE or (int(env_port) if env_port else cfg.get("port", 8000))

    startup.prepare_runtime()
    logging.getLogger("market_data.web").info("Web 看板启动：http://%s:%s", host, port)
    # log_level 保持 info：发布/守护脚本依赖 "Uvicorn running on ..." 启动行判定就绪。
    # access_log 关掉：看板每几秒轮询多个接口，访问日志会迅速淹没业务日志。
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)


_HOST_OVERRIDE: str | None = None
_PORT_OVERRIDE: int | None = None

if __name__ == "__main__":
    _parser = argparse.ArgumentParser(description="投研大盘数据采集系统 Web 看板")
    _parser.add_argument("--host", default=None, help="监听地址（覆盖配置）")
    _parser.add_argument("--port", type=int, default=None, help="监听端口（覆盖配置）")
    _args = _parser.parse_args()
    _HOST_OVERRIDE, _PORT_OVERRIDE = _args.host, _args.port
    main()
