"""兼容门面：实现已迁至 :mod:`market_data.processors`。

机制同 ``collectors/__init__.py``：把 ``sys.modules['processors']`` 替换为真实包
并预注册全部子模块别名，保证 ``from processors.dashboard import X`` 与
``market_data.processors.dashboard`` 是同一个模块对象，不出现两份模块级状态。
"""
from __future__ import annotations

import importlib
import pkgutil
import sys

_real = importlib.import_module("market_data.processors")

for _info in pkgutil.iter_modules(_real.__path__):
    sys.modules[f"{__name__}.{_info.name}"] = importlib.import_module(
        f"market_data.processors.{_info.name}"
    )

sys.modules[__name__] = _real
