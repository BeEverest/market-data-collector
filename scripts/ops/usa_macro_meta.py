"""运维脚本专用的美国宏观口径常量（仅标准库，不依赖 pandas/akshare）。

服务器上的系统 python3 通常没有项目运行依赖（pandas 等只装在 Docker 镜像里），
而 ``scripts/ops`` 下的部署脚本必须能在裸机直接执行，所以口径常量在这里独立定义。
来源：``market_data/collectors/macro_usa_em.py``；
``tests/unit/test_migrate_online_20261219.py`` 会断言两处完全一致，防止漂移。
"""
from __future__ import annotations

US_EM_SOURCE = "东方财富（美国经济数据）"

# 东财 RPT_ECONOMICVALUE_USA 的 8 个指标代码（顺序与 US_EM_SERIES 一致）
US_EM_CODES: tuple[str, ...] = (
    "US_GDP",
    "US_CPI",
    "US_CORE_CPI",
    "US_CORE_PPI_YOY",
    "US_NONFARM",
    "US_RATE_UPPER",
    "US_RATE_LOWER",
    "US_UNEMPLOYMENT_RATE",
)

# 旧 FRED 口径的 7 个指标代码（历史替换时需要删除）
US_LEGACY_CODES: tuple[str, ...] = (
    "US_GDP",
    "US_CPI",
    "US_CORE_CPI",
    "US_PPI",
    "US_NONFARM",
    "US_RATE_UPPER",
    "US_RATE_LOWER",
)
