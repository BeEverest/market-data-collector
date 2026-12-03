"""兼容门面：实现已迁至 :mod:`market_data.security.accounts`。

保留本模块只为兼容既有用法——``import auth`` / ``from auth import hash_password``
以及测试里的 ``monkeypatch.setattr(auth, "X", v)`` 都无需改动。

**赋值广播**：``auth.X = v`` 会同时写回实现模块。原因是门面用
``globals()[name] = getattr(impl, name)`` 复制的是「值的副本引用」，
若只改门面，实现内部读到的仍是旧值（阶段 2 在 web_app 上踩过同样的坑）。
"""
from __future__ import annotations

import sys

from market_data.security import accounts as _impl

for _name in dir(_impl):
    if _name.startswith("__"):
        continue
    if _name not in globals():
        globals()[_name] = getattr(_impl, _name)


class _Facade(type(sys)):
    """``auth.X = v`` 时把新值同步进实现模块，保证进程内只有一份有效值。"""

    def __setattr__(cls, name, value):
        super().__setattr__(name, value)
        if name in getattr(_impl, "__dict__", {}):
            try:
                setattr(_impl, name, value)
            except Exception:  # noqa: BLE001 - 广播失败不影响门面本身可用
                pass


sys.modules[__name__].__class__ = _Facade

del _name  # _impl 保留：__setattr__ 广播时需要它
