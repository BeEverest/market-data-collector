"""ASGI 应用装配：在共享的 ``state.app`` 上挂路由与系统级组件。

``state.app`` 是进程内唯一实例——各子模块的 ``@router`` 与测试用的 TestClient
都指向它，这里只做一次性的"挂载"工作，不重建对象。

``market_data/__init__.py`` 把 ``app`` 以惰性属性导出，因此：
    uvicorn market_data:app --host 0.0.0.0 --port 8000
即可启动，无需任何入口脚本。

文件名不叫 ``app.py`` 是刻意的：包里若有 ``app`` 子模块，那么 ``from market_data import app``
拿到的会是模块而不是 FastAPI 实例（``import`` 的 fromlist 处理优先取子模块），
``uvicorn market_data:app`` 也会直接失败。
"""
from __future__ import annotations

from .api import api_router, state, system

# 装配完成标记。挂载是一次性动作：重复 include_router 会产生重复路由，
# 重复 install 会**再叠一层中间件**（鉴权中间件带限流计数，叠两层等于每个请求
# 记两次数，正常翻页就会提前撞 429）。用标记让 create_app() 幂等。
_ASSEMBLED = "_market_data_assembled"


def create_app():
    """挂载路由与静态资源，返回进程内单例 ``state.app``（幂等）。"""
    if getattr(state.app, _ASSEMBLED, False):
        return state.app
    state.app.include_router(api_router)
    system.install(state.app)
    setattr(state.app, _ASSEMBLED, True)
    return state.app


app = create_app()

__all__ = ["app", "create_app"]
