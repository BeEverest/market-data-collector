"""兼容门面：实现已迁至 :mod:`market_data.collectors`。

机制与其它门面不同——这里直接把 ``sys.modules['collectors']`` 替换为真实包对象，
并把每个子模块注册成 ``collectors.<name>`` 别名。这样：

* ``import collectors`` / ``from collectors import collect_etf`` 拿到真实包；
* ``import collectors.etf`` / ``from collectors.etf import X`` 命中的是
  ``market_data.collectors.etf`` **同一个模块对象**，不会产生第二份模块状态。

必须预注册子模块：若只替换包对象、不注册子模块，Python 会按 ``__path__``
重新加载一份 ``collectors.etf``，导致 ``rate_limit`` 的令牌桶、采集器缓存等
模块级状态出现两份（限流失效、缓存击穿），这种问题极难排查。
"""
from __future__ import annotations

import importlib
import pkgutil
import sys

_real = importlib.import_module("market_data.collectors")

for _info in pkgutil.iter_modules(_real.__path__):
    sys.modules[f"{__name__}.{_info.name}"] = importlib.import_module(
        f"market_data.collectors.{_info.name}"
    )

# 本模块整体让位给真实包：此后 `collectors is market_data.collectors`
sys.modules[__name__] = _real
