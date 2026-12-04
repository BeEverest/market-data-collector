#!/usr/bin/env python3
"""投研大盘数据采集模块 - 命令行入口（兼容门面）。

本文件只做入口委托，采集编排的实现全部在 market_data.pipeline。
这样 market_data/api 依赖的是主包内的 pipeline，不会反向依赖根目录脚本。

**赋值广播**：历史测试用 `monkeypatch.setattr(main, "_collect", ...)`、
`main.collect_macro` 等方式给采集流程打桩。若只做 re-export，补丁会落在门面上、
而实现模块仍读自己的全局名，表现为「打了补丁不生效」。因此这里：
  1. 把实现模块的全部公开+私有名字镜像到本模块（`collect_macro` 等被测试引用的
     中转符号同样可访问）；
  2. 把模块的 __setattr__ 改为同时写回 pipeline，保证进程内只有一份有效值。

用法：
    python main.py                       # 采集全部数据，导出 CSV + Excel + 监控报告
    python main.py --macro-only          # 仅采集宏观数据
    python main.py --etf-only            # 仅采集 ETF 数据
    python main.py --config my.json      # 指定配置文件
    python main.py --output-format csv   # 覆盖导出格式（csv / excel / both）
    python main.py --monitor-report      # 仅生成运维监控报告（不采集）
    python main.py --retry-failed        # 重跑最近批次的失败接口，并合并结果
"""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from market_data import pipeline as _impl  # noqa: E402

# 镜像实现模块的全部名字（含下划线开头的私有函数与内部中转符号）
globals().update({k: v for k, v in vars(_impl).items()
                  if not k.startswith("__") and k != "_impl"})


class _Facade(type(sys)):
    """赋值同时写回实现模块，保证 monkeypatch 打在主模块上也能生效。"""

    def __setattr__(cls, name, value):
        super().__setattr__(name, value)
        if name in getattr(_impl, "__dict__", {}):
            try:
                setattr(_impl, name, value)
            except Exception:
                pass


sys.modules[__name__].__class__ = _Facade


if __name__ == "__main__":
    raise SystemExit(main())  # noqa: F821 — main 由包级门面 _impl 提供
