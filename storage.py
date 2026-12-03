"""SQLite 主存储层 —— 兼容门面。

实现已按职责拆分到 ``market_data.storage`` 子包：

=================  ==========================================================
模块               职责
=================  ==========================================================
``core``           连接 / 建表 / 元数据与版本号 / 业务主键 / ADS 快照
``observations``   宏观、衍生指标、ETF 日频、指数日线读写
``trade``          交易原始表与交易汇总理层读写
``timing``         接口监控、耗时、采集统计、状态汇总
``config``         ETF / 指数 / 调度器配置读写
``scheduled``      定时任务存储与运行历史
``maintenance``    数据清理与运维
=================  ==========================================================

本模块把子包的全部公共与半公开（下划线）名字重新导出，保证既有
``import storage`` / ``storage.xxx`` 调用与测试夹具零改动即可继续工作。

设计约定（历史沿革保留）：

- 宏观业务主键：{指标代码}_{YYYYMM}，例如 M2_202610
- ETF 业务主键：{6位基金代码}_{YYYYMMDD}，例如 510050_20261020
- 监控业务主键：{run_id}_{接口键}_{运行时间}_{序号}
- 正常写入使用 ON CONFLICT(biz_key) DO UPDATE，保证重跑/精确采集不产生重复行；
  深交所失败兜底行例外，仅对已存在业务键 DO NOTHING，禁止覆盖或凭空新增采集原数据。
"""
from __future__ import annotations

from market_data import storage as _impl
from market_data.storage import *  # noqa: F401,F403
from market_data.storage import __all__ as _impl_all

# 子包中所有非 __all__ 的属性（含 _clean / _bump_key 等下划线工具函数）
# 一并镜像到本模块命名空间，保持门面对调用方完全透明。
for _name in dir(_impl):
    if _name.startswith("__"):
        continue
    if _name not in globals():
        globals()[_name] = getattr(_impl, _name)

__all__ = list(_impl_all)

del _name, _impl, _impl_all
