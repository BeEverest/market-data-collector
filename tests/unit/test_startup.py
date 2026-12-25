"""启动流程守护。

背景：早先拆分入口模块时，``main()`` 被简化为只剩 ``uvicorn.run``，把任务收尾、
权限初始化、DWS 补建、预热、任务种子、调度器启动**六件事全丢了**。因为没有用例覆盖
``main()``，772 项测试全绿也没发现，直到线上发现定时采集不再触发。

本文件守住两条：
1. ``prepare_runtime()`` 必须按顺序调齐各步；
2. ``market_data.web.main()`` 必须调用 ``prepare_runtime()``（这条直接防住"再次被简化掉"）。
"""
from __future__ import annotations

from market_data.api import runtime



class TestPrepareRuntimeOrder:
    def test_calls_all_steps_in_order(self, monkeypatch):
        import market_data.api.startup as startup

        calls: list[str] = []
        monkeypatch.setattr(startup, "recover_tasks", lambda: calls.append("recover"))
        monkeypatch.setattr(startup, "init_auth", lambda: calls.append("auth"))
        monkeypatch.setattr(startup, "install_http_timeout", lambda: calls.append("timeout"))
        monkeypatch.setattr(startup, "ensure_dws", lambda: calls.append("dws"))
        monkeypatch.setattr(startup, "apply_data_repairs", lambda: calls.append("repair"))
        monkeypatch.setattr(startup, "warm_up_async", lambda: calls.append("warm_up"))
        monkeypatch.setattr(startup, "seed_tasks", lambda: calls.append("seed"))
        monkeypatch.setattr(startup, "start_scheduler", lambda: calls.append("scheduler"))

        startup.prepare_runtime()

        assert calls == ["recover", "auth", "timeout", "dws", "repair", "warm_up", "seed", "scheduler"]

    def test_scheduler_starts_last(self, monkeypatch):
        """调度器必须最后启动：否则它会抢在种子/预热之前跑起来。"""
        import market_data.api.startup as startup

        order: list[str] = []
        for name in ("recover_tasks", "init_auth", "install_http_timeout",
                     "ensure_dws", "apply_data_repairs", "warm_up_async", "seed_tasks"):
            monkeypatch.setattr(startup, name, lambda n=name: order.append(n))
        monkeypatch.setattr(startup, "start_scheduler", lambda: order.append("scheduler"))

        startup.prepare_runtime()
        assert order[-1] == "scheduler"

    def test_timeout_installed_before_warm_up(self, monkeypatch):
        """兜底超时必须早于预热：预热是进程里第一次联网，不能先裸奔。"""
        import market_data.api.startup as startup

        order: list[str] = []
        for name in ("recover_tasks", "init_auth", "install_http_timeout",
                     "ensure_dws", "apply_data_repairs", "warm_up_async", "seed_tasks", "start_scheduler"):
            monkeypatch.setattr(startup, name, lambda n=name: order.append(n))

        startup.prepare_runtime()
        assert order.index("install_http_timeout") < order.index("warm_up_async")


class TestInitAuth:
    """init_auth 吞异常，必须靠副作用断言——否则名字写错也只是打一行 WARNING。

    历史事故：清理 api 层 ``from auth import *`` 后，``from . import auth`` 拿到的
    是 api.auth 模块（不再有 accounts 的符号），``ensure_default_admin`` 直接
    AttributeError 并被 except 吞掉，启动日志只有一行 WARNING，默认管理员从此不建。
    """

    def test_creates_default_admin_in_empty_db(self, tmp_path, monkeypatch):
        import market_data.api.security as api_security
        import market_data.api.startup as startup
        from market_data.security import accounts

        db = tmp_path / "auth.db"
        monkeypatch.setattr(api_security, "_auth_enabled", lambda: True)
        monkeypatch.setattr(runtime, "_db_path", lambda cfg: str(db))
        monkeypatch.setattr(runtime, "_cfg", lambda: {})

        startup.init_auth()

        users = accounts.list_users(db)
        assert [u["username"] for u in users] == ["admin"]
        assert users[0]["role"] == "admin"

    def test_calls_accounts_not_api_auth_module(self, tmp_path, monkeypatch):
        """直接盯调用目标：必须落到 market_data.security.accounts 上。"""
        import market_data.api.security as api_security
        import market_data.api.startup as startup
        from market_data.security import accounts

        calls: list[str] = []
        monkeypatch.setattr(api_security, "_auth_enabled", lambda: True)
        monkeypatch.setattr(runtime, "_db_path", lambda cfg: str(tmp_path / "x.db"))
        monkeypatch.setattr(runtime, "_cfg", lambda: {})
        monkeypatch.setattr(accounts, "ensure_default_admin",
                            lambda p: calls.append(f"ensure:{p}"))
        monkeypatch.setattr(accounts, "purge_expired", lambda p: calls.append("purge"))

        startup.init_auth()

        assert calls[0].startswith("ensure:")
        assert calls[-1] == "purge"

    def test_skips_when_auth_disabled(self, tmp_path, monkeypatch):
        import market_data.api.security as api_security
        import market_data.api.startup as startup
        from market_data.security import accounts

        calls: list[str] = []
        monkeypatch.setattr(api_security, "_auth_enabled", lambda: False)
        monkeypatch.setattr(runtime, "_db_path", lambda cfg: str(tmp_path / "x.db"))
        monkeypatch.setattr(runtime, "_cfg", lambda: {})
        monkeypatch.setattr(accounts, "ensure_default_admin", lambda p: calls.append("ensure"))

        startup.init_auth()

        assert calls == []


class TestStepsAreFaultTolerant:
    """启动步骤失败不得阻断服务：每个步骤自身吞异常。"""

    def test_recover_tasks_swallows_error(self, monkeypatch):
        import market_data.api.startup as startup
        monkeypatch.setattr(runtime.TASK_CENTER, "recover_stale",
                            lambda: (_ for _ in ()).throw(RuntimeError("boom")))
        startup.recover_tasks()  # 不应抛出

    def test_seed_tasks_swallows_error(self, monkeypatch):
        import market_data.api.startup as startup

        monkeypatch.setattr(startup, "seed_scheduled_tasks",
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        monkeypatch.setattr(runtime, "_db_path", lambda cfg: "/tmp/fake.db")
        monkeypatch.setattr(runtime, "_cfg", lambda: {})
        startup.seed_tasks()  # 不应抛出

    def test_ensure_dws_swallows_error(self, monkeypatch):
        import market_data.api.startup as startup

        monkeypatch.setattr(startup.dw_etl, "refresh_dws",
                            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom")))
        monkeypatch.setattr(runtime, "_db_path", lambda cfg: "/tmp/fake.db")
        monkeypatch.setattr(runtime, "_cfg", lambda: {})
        startup.ensure_dws()  # 不应抛出


class TestMainWiresStartup:
    """守住「main() 必须调用 prepare_runtime()」这条底线。"""

    def test_main_calls_prepare_runtime(self, monkeypatch):
        import market_data.web as web

        called: list[str] = []
        monkeypatch.setattr(web.startup, "prepare_runtime",
                            lambda: called.append("prepared"))
        monkeypatch.setattr(runtime, "_cfg", lambda: {"web": {"host": "127.0.0.1", "port": 1}})
        monkeypatch.setattr(web.uvicorn, "run", lambda *a, **k: None)

        web.main([])  # 不读 sys.argv：pytest 自己的参数会被 argparse 当成非法参数

        assert called == ["prepared"], "main() 必须执行启动准备，否则定时调度与预热全部失效"

    def test_main_does_not_prepare_on_import(self):
        """导入入口模块不应触发启动流程：否则测试一导入就起了调度器。"""
        import market_data.api.startup as startup

        # 模块导入阶段 prepare_runtime 不得被执行过（这里只做静态断言：它不是模块级调用）
        import inspect

        src = inspect.getsource(startup)
        assert "prepare_runtime()" not in src.split("def prepare_runtime")[0], \
            "prepare_runtime 不应在模块级被调用"
