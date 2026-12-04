"""投研大盘数据采集系统主包。

目录组织参考 deepseek-ai/DeepInfer 的分层方式：

- 单一主包 ``market_data``，下面按职责划分子包，每个子包用 ``__init__.py``
  显式导出公共 API，子包内部实现不对包外直接暴露。
- ``entrypoints`` 只放进程入口（命令行 / Web 服务），不含业务实现。
- 子包之间只允许单向依赖：``api`` → ``storage`` / ``collectors`` /
  ``processors`` / ``security``，底层不反向依赖上层。

入口说明：仓库根目录的 ``web_app.py`` / ``main.py`` 是进程入口；
业务逻辑统一通过 ``market_data.*`` 引用，不经过兼容门面。
"""

__version__ = "1.0.0"
