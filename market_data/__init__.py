"""投研大盘数据采集系统主包。

目录组织参考 deepseek-ai/DeepInfer 的分层方式：

- 单一主包 ``market_data``，下面按职责划分子包，每个子包用 ``__init__.py``
  显式导出公共 API，子包内部实现不对包外直接暴露。
- ``entrypoints`` 只放进程入口（命令行 / Web 服务），不含业务实现。
- 子包之间只允许单向依赖：``api`` → ``storage`` / ``collectors`` /
  ``processors`` / ``security``，底层不反向依赖上层。

进程入口（仓库根目录不保留任何 .py 文件，全部通过 ``python -m`` 启动）：

| 用途 | 命令 | 实现 |
| --- | --- | --- |
| Web 看板 | ``python -m market_data.entrypoints.web`` | ``web.main()`` |
| 命令行采集 | ``python -m market_data.entrypoints.cli`` | ``pipeline.main()`` |

ASGI 服务器可直接指向本包：``uvicorn market_data:app``。``app`` 与 ``create_app``
以惰性属性导出，导入本包本身不触发装配（避免测试一 import 就建路由、起依赖链）。
"""

__version__ = "1.0.0"

__all__ = ["__version__", "app", "create_app"]


def __getattr__(name):
    """惰性导出装配结果：只有真正取 ``market_data.app`` 时才构造。

    必须用 ``importlib.import_module``：``from . import app`` 遇到同名属性缺失时
    会回落到 ``__getattr__``，在这里就是无限递归。
    """
    if name in ("app", "create_app"):
        import importlib

        return getattr(importlib.import_module(".asgi", __name__), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
