"""akshare 全局兜底超时。

背景：akshare 的接口普遍不传 ``timeout``，遇到上游半开连接会无限期阻塞，
采集线程与调度器同在一个进程，一次挂死就表现为「任务一直运行中」。
62 处调用点无法逐一保证，因此在 ``requests`` 的适配器层补默认值。

这里守住三条：
1. 调用方没传 timeout 时补兜底值；
2. 调用方显式传了 timeout（含 (connect, read) 元组）就尊重调用方；
3. 重复安装只更新秒数，不会层层包装 ``HTTPAdapter.send``。
"""
from __future__ import annotations

import requests
from requests.adapters import HTTPAdapter

from market_data.api import runtime
from market_data.collectors import ak_compat


def _prepare():
    return requests.Request("GET", "http://example.invalid/probe").prepare()


class TestInstallHttpTimeout:
    def test_fills_default_when_absent(self, monkeypatch):
        seen: list[object] = []

        def fake_send(self, request, **kwargs):
            seen.append(kwargs.get("timeout"))
            return "ok"

        monkeypatch.setattr(HTTPAdapter, "send", fake_send)
        monkeypatch.setitem(ak_compat._TIMEOUT_STATE, "seconds", 0.0)

        ak_compat.install_http_timeout(7)
        assert HTTPAdapter().send(_prepare()) == "ok"
        assert seen == [7]

    def test_keeps_explicit_timeout(self, monkeypatch):
        seen: list[object] = []

        def fake_send(self, request, **kwargs):
            seen.append(kwargs.get("timeout"))
            return "ok"

        monkeypatch.setattr(HTTPAdapter, "send", fake_send)
        monkeypatch.setitem(ak_compat._TIMEOUT_STATE, "seconds", 0.0)

        ak_compat.install_http_timeout(7)
        HTTPAdapter().send(_prepare(), timeout=(3, 10))
        assert seen == [(3, 10)]

    def test_reinstall_updates_without_stacking(self, monkeypatch):
        seen: list[object] = []

        def fake_send(self, request, **kwargs):
            seen.append(kwargs.get("timeout"))
            return "ok"

        monkeypatch.setattr(HTTPAdapter, "send", fake_send)
        monkeypatch.setitem(ak_compat._TIMEOUT_STATE, "seconds", 0.0)

        ak_compat.install_http_timeout(5)
        ak_compat.install_http_timeout(9)

        assert getattr(HTTPAdapter.send, "_mdc_timeout_patch", False)
        HTTPAdapter().send(_prepare())
        # 只经过一层包装：fake_send 收到一次调用，值为最新设置的 9
        assert seen == [9]

    def test_zero_disables(self, monkeypatch):
        seen: list[object] = []

        def fake_send(self, request, **kwargs):
            seen.append(kwargs.get("timeout"))
            return "ok"

        monkeypatch.setattr(HTTPAdapter, "send", fake_send)
        monkeypatch.setitem(ak_compat._TIMEOUT_STATE, "seconds", 0.0)

        ak_compat.install_http_timeout(0)
        HTTPAdapter().send(_prepare())
        assert seen == [None]


class TestStartupReadsConfig:
    def test_uses_configured_seconds(self, monkeypatch):
        import market_data.api.startup as startup

        captured: list[float] = []
        monkeypatch.setattr(ak_compat, "install_http_timeout", lambda s=30.0: captured.append(s) or s)
        monkeypatch.setattr(runtime, "_cfg", lambda: {"collector": {"http_timeout": 12}})

        startup.install_http_timeout()
        assert captured == [12.0]

    def test_defaults_to_30(self, monkeypatch):
        import market_data.api.startup as startup

        captured: list[float] = []
        monkeypatch.setattr(ak_compat, "install_http_timeout", lambda s=30.0: captured.append(s) or s)
        monkeypatch.setattr(runtime, "_cfg", lambda: {})

        startup.install_http_timeout()
        assert captured == [30.0]

    def test_swallows_error(self, monkeypatch):
        import market_data.api.startup as startup

        def boom(*a, **k):
            raise RuntimeError("boom")

        monkeypatch.setattr(ak_compat, "install_http_timeout", boom)
        monkeypatch.setattr(runtime, "_cfg", lambda: {})
        startup.install_http_timeout()  # 不应抛出
