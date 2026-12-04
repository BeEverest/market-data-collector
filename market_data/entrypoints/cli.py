"""命令行采集入口：``python -m market_data.entrypoints.cli``。

实现见 ``market_data.pipeline``（参数解析、采集编排、落库与导出全在其中）。
"""
from __future__ import annotations

from ..pipeline import main

__all__ = ["main"]

if __name__ == "__main__":
    raise SystemExit(main())
