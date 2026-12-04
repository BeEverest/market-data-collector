#!/usr/bin/env python3
"""投研大盘数据采集模块 - 命令行入口。

本文件只做入口委托：参数解析、采集编排与落库全部在 market_data.pipeline。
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

from market_data.pipeline import main

if __name__ == "__main__":
    raise SystemExit(main())
