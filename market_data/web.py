"""投研大盘数据采集系统 - Web 看板服务入口。

启动：
    python -m market_data.web                 # 按 config.json 的 web.host/port 启动
    python -m market_data.web --port 9000     # 覆盖端口（PORT 环境变量优先级次之）

浏览器访问 http://127.0.0.1:8000 。所有采集/重跑在后台线程执行，前端轮询任务状态。
业务数据、接口监控与 ETF 配置以 SQLite 为主存储；CSV/Excel 为按需导出快照。

本模块只做一件事：命令行入口 ``main()``——解析监听地址、执行启动准备、拉起 uvicorn。
应用对象是 ``market_data.asgi.app``，由 ``market_data.asgi.create_app()`` 装配；业务实现
分布在 ``market_data.api`` 各子模块。二者都由 ``market_data/__init__.py`` 以惰性属性
导出（``from market_data import app``），因此 ``uvicorn market_data:app`` 也能直接跑。
"""
from __future__ import annotations

import argparse
import logging
import os

import uvicorn

from .api import runtime, startup


def _resolve_bind(host=None, port=None) -> tuple[str, int]:
    """命令行参数 > PORT 环境变量 > config.json 的 web 段。"""
    cfg = runtime._cfg().get("web", {})
    env_port = os.environ.get("PORT")
    bind_host = host or cfg.get("host", "0.0.0.0")
    bind_port = port or (int(env_port) if env_port else int(cfg.get("port", 8000)))
    return bind_host, bind_port


def main(argv: list[str] | None = None) -> None:
    """命令行入口：按配置或命令行参数启动 uvicorn。

    启动前的准备（任务收尾、权限初始化、DWS 补建、预热、任务种子、调度器）
    全部在 ``startup.prepare_runtime()`` 里，详细原因见该模块文档。
    """
    parser = argparse.ArgumentParser(
        prog="market-data-web",
        description="投研大盘数据采集系统 Web 看板",
    )
    parser.add_argument("--host", default=None, help="监听地址（覆盖配置）")
    parser.add_argument("--port", type=int, default=None, help="监听端口（覆盖配置）")
    args = parser.parse_args(argv)

    # 导入 app 会装配路由与静态资源，放在参数解析之后，保证 --help 不做重活。
    from .asgi import app

    host, port = _resolve_bind(args.host, args.port)
    startup.prepare_runtime()
    logging.getLogger("market_data.web").info("Web 看板启动：http://%s:%s", host, port)
    # log_level 保持 info：发布/守护脚本依赖 "Uvicorn running on ..." 启动行判定就绪。
    # access_log 关掉：看板每几秒轮询多个接口，访问日志会迅速淹没业务日志。
    uvicorn.run(app, host=host, port=port, log_level="info", access_log=False)


if __name__ == "__main__":
    main()
