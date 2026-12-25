"""服务启动流程。

这些动作**只在真正启动 Web 服务时**执行（由 ``market_data.web.main()`` 调用），不能放到
``app`` 构造阶段——否则测试只要导入 ``market_data.asgi`` 就会拉起后台线程、跑调度器、写种子。

早先拆分入口模块时这整段启动逻辑曾随 ``main()`` 简化而丢失，表现为：定时采集不触发、
首屏变慢、遗留任务卡在「运行中」。测试全绿也发现不了，因为没有任何用例覆盖 ``main()``。
"""
from __future__ import annotations

import logging
import threading

from ..collectors.trade_calendar import last_completed_trade_day
from ..processors import dw as dw_etl
from ..storage import seed_scheduled_tasks
from . import runtime  # 模块级引用：调用时才取属性，测试打桩才能穿透

logger = logging.getLogger(__name__)


def recover_tasks() -> None:
    """上次进程遗留的 queued/running 记录标记为中断，避免状态卡在「运行中」。"""
    try:
        runtime.TASK_CENTER.recover_stale()
    except Exception as exc:  # noqa: BLE001 - 收尾失败不该阻断启动
        logger.warning("任务收尾失败：%s", exc)


def init_auth() -> None:
    """权限初始化：库里无用户时建默认管理员；顺带清理过期会话。

    只在确实缺失时写入，绝不覆盖已有账号与密码。
    """
    try:
        from ..security import accounts
        from .security import _auth_enabled

        auth_db = runtime._db_path(runtime._cfg())
        if auth_db and _auth_enabled():
            accounts.ensure_default_admin(auth_db)
            accounts.purge_expired(auth_db)
    except Exception as exc:  # noqa: BLE001
        logger.warning("权限初始化失败：%s", exc)


def ensure_dws() -> None:
    """DWS 汇总层按水位懒加载：仅在落后（换版本/换库）时补建，正常重启直接跳过。

    服务启动/重启是纯只读动作：不清空数据，也不触发任何采集。
    """
    try:
        dw_path = runtime._db_path(runtime._cfg())
        if dw_path:
            info = dw_etl.refresh_dws(dw_path)
            if info.get("rebuilt"):
                logger.info("启动时补建 DWS：%d 行，%d ms", info["rows"], info["ms"])
    except Exception as exc:  # noqa: BLE001 - 建不出来也不该阻断服务启动
        logger.warning("启动时检查 DWS 失败：%s", exc)


def apply_data_repairs() -> None:
    """执行待处理的一次性数据修复补丁（幂等，只补缺失列；失败不阻断启动）。"""
    try:
        db_path = runtime._db_path(runtime._cfg())
        if db_path:
            from ..storage import apply_exchange_szse_repair

            apply_exchange_szse_repair(db_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("启动数据修复失败：%s", exc)


def install_http_timeout() -> None:
    """给 requests 装兜底超时，避免上游接口半开连接把采集线程挂死。

    akshare 的接口普遍不传 timeout，62 处调用点无法逐一保证；在适配器层补默认值
    是唯一能全覆盖的位置。放在预热之前，保证第一次联网调用就已生效。
    """
    try:
        from ..collectors.ak_compat import install_http_timeout as _install

        section = runtime._cfg().get("collector") or {}
        seconds = section.get("http_timeout", 30)
        _install(float(seconds))
        logger.info("HTTP 兜底超时：%s 秒（显式传入 timeout 的调用不受影响）", seconds)
    except Exception as exc:  # noqa: BLE001 - 补丁失败只是回到旧行为，不阻断启动
        logger.warning("HTTP 兜底超时安装失败：%s", exc)


def _warm_up() -> None:
    """预热交易日历（/api/status 依赖）与 ETF 名称快照。

    两者都会联网，放在后台线程，首个页面请求不必为此等上几百毫秒到十几秒。
    """
    try:
        last_completed_trade_day()
    except Exception as exc:  # noqa: BLE001
        logger.debug("交易日历预热失败：%s", exc)
    try:
        runtime._fund_name_map()
    except Exception as exc:  # noqa: BLE001
        logger.debug("ETF 名称快照预热失败：%s", exc)


def warm_up_async() -> None:
    threading.Thread(target=_warm_up, daemon=True, name="warm-up").start()


def seed_tasks() -> None:
    """定时任务种子：首次启动写入「两融账户采集」等默认任务；已改过的任务不覆盖。"""
    try:
        sched_db = runtime._db_path(runtime._cfg())
        if sched_db:
            added = seed_scheduled_tasks(sched_db)
            if added:
                logger.info("定时任务种子写入：%d 条（可在任务调度页增删改）", added)
    except Exception as exc:  # noqa: BLE001 - 种子失败不该阻断服务
        logger.warning("定时任务种子写入失败：%s", exc)


def start_scheduler() -> None:
    runtime.scheduler.start()


def prepare_runtime() -> None:
    """启动前的完整准备。顺序有意如此：先收尾/鉴权，再补数据，最后才起调度器。"""
    recover_tasks()
    init_auth()
    install_http_timeout()
    ensure_dws()
    apply_data_repairs()
    warm_up_async()
    seed_tasks()
    start_scheduler()
