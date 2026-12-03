"""兼容门面：实现已迁至 :mod:`market_data.task_center`。

保留本模块只为兼容既有用法（``import task_center`` / ``from task_center import X`` /
测试里的 ``monkeypatch.setattr(task_center, "X", v)``）。

**赋值广播**：``task_center.X = v`` 会同时写回实现模块，避免门面与实现各持一份副本。
"""
from __future__ import annotations

import sys
from importlib import import_module as _import_module

_impl = _import_module("market_data.task_center")

for _name in dir(_impl):
    if _name.startswith("__"):
        continue
    if _name not in globals():
        globals()[_name] = getattr(_impl, _name)


class _Facade(type(sys)):
    """``task_center.X = v`` 时把新值同步进实现模块，保证进程内只有一份有效值。"""

    def __setattr__(cls, name, value):
        super().__setattr__(name, value)
        if name in getattr(_impl, "__dict__", {}):
            try:
                setattr(_impl, name, value)
            except Exception:  # noqa: BLE001
                pass


sys.modules[__name__].__class__ = _Facade

del _name  # _impl 保留：__setattr__ 广播时需要它
