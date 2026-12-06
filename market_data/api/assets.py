"""数据资产接口：表清单、采集指标、数据质量。

三个接口都是只读聚合，口径全部落在 ``processors.assets`` 里，
本层只负责取库路径、传参、把「库不存在」翻译成明确的 HTTP 状态。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

from ..processors import assets as assets_proc

router = APIRouter()

from . import runtime  # 模块级引用：调用时才取属性，测试打桩才能穿透


def _db_or_503() -> str:
    db_path = runtime._db_path(runtime._cfg())
    if not db_path:
        raise HTTPException(status_code=503, detail="数据库未就绪：配置中缺少 storage.db_path")
    return str(db_path)


@router.get("/api/assets/tables")
def api_assets_tables(refresh: bool = False):
    """表清单：分组、行数、体积、列/索引/触发器数量、数据覆盖区间。

    体积含该表自身的索引与 SQLite 自动创建的主键索引；行数现场 ``COUNT``，
    不做估算——页面上的数字要和 ``SELECT COUNT(*)`` 对得上。
    """
    if refresh:
        assets_proc.clear_cache()
    return assets_proc.build_assets_tables(_db_or_503())


@router.get("/api/assets/metrics")
def api_assets_metrics(days: int = Query(30, ge=1, le=365), refresh: bool = False):
    """采集指标：宏观与派生指标逐项覆盖、ETF/指数标的与交易日、交易各源、接口成功率。"""
    if refresh:
        assets_proc.clear_cache()
    return assets_proc.build_assets_metrics(_db_or_503(), days=days)


@router.get("/api/assets/quality")
def api_assets_quality(days: int = Query(7, ge=1, le=90), refresh: bool = False):
    """数据质量：五维评分 + 明细 + 问题清单。

    基准日取磁盘交易日历里「最近已收盘的交易日」，不联网；日历不可用时退回今天。
    """
    if refresh:
        assets_proc.clear_cache()
    return assets_proc.build_assets_quality(_db_or_503(), days=days)
