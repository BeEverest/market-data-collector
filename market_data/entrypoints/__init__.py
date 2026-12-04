"""投研大盘数据采集系统 - 进程入口（命令行 / Web 服务）。

仓库根目录不放可执行 .py：两个入口都在本包内，按模块方式启动：

    python -m market_data.entrypoints.cli    --macro-only
    python -m market_data.entrypoints.web    --port 8000

``market_data.web`` / ``market_data.cli`` 保留为入口的模块别名，供容器
``cmd`` / ``pyproject`` 的 ``project.scripts`` 引用；两者都只是模块位
（``python -m`` 目标），不含任何业务实现。
"""
