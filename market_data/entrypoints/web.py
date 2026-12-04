"""Web 服务进程入口：``python -m market_data.entrypoints.web``。

命令行实现见 ``market_data.web.main``，应用装配见 ``market_data.app``。
本包只放进程入口，不含业务实现；库代码不要 import 本包。
"""
from __future__ import annotations

from ..web import main

__all__ = ["main"]

if __name__ == "__main__":
    main()
