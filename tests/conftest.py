"""公共测试夹具：全部使用临时目录，绝不污染真实 database/、data/ 数据。"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pandas as pd
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture(scope="session", autouse=True)
def _isolate_live_log_file_for_all_tests(tmp_path_factory):
    """全局隔离实时日志：任何测试的 logger 都不得写进生产 data/live_monitor.log。

    LiveLogHandler 常驻 root logger，采集器测试里的模拟异常会经 root 写入实时日志，
    前端会把这些假失败展示成真实采集失败，但 interface_run 中并无对应记录。
    这里在会话开始时就把文件、内存缓冲和序号切到临时目录，覆盖所有测试模块。
    """
    import itertools
    from collections import deque

    from market_data.api import state
    patch = pytest.MonkeyPatch()
    log_dir = tmp_path_factory.mktemp("live_log")
    patch.setattr(state, "LIVE_LOG_FILE", log_dir / "live_monitor.log")
    patch.setattr(state, "LIVE_LOG_MAX_BYTES", 15 * 1024 * 1024)
    patch.setattr(state, "LIVE_LOG_LIMIT", 10000)
    patch.setattr(state, "_live_logs", deque(maxlen=10000))
    patch.setattr(state, "_live_seq", itertools.count(1))
    patch.setattr(state, "_live_loaded", False)
    patch.setattr(state, "_live_file_lines", 0)
    try:
        yield
    finally:
        patch.undo()


@pytest.fixture(autouse=True)
def _disable_auth_for_legacy_tests(monkeypatch):
    """历史用例用 TestClient 直接调接口、不带会话，统一关闭鉴权。

    新增的鉴权测试在自己的用例里把 security._auth_enabled 重新 patch 回 True，
    后执行的 patch 会覆盖这里的默认值，因此两套用例互不干扰。
    """
    from market_data.api import security

    # 首启管理员默认走随机密码，测试固定为 admin123 以便既有用例登录
    monkeypatch.setenv("MDC_ADMIN_PASSWORD", "admin123")
    monkeypatch.setattr(security, "_auth_enabled", lambda: False)


@pytest.fixture(autouse=True)
def _reset_catalog_cache():
    """目录接口带 120s 全局缓存，各用例使用不同临时 config。

    缓存不失效会让后面的用例读到前面用例的目录（曾导致 test_index 的
    `/api/catalog` 断言找不到 000001），因此逐例清空。看板接口同理：
    快照按 data_version 复用，换库后若不清理会直接返回上一个用例的快照
    （并发跑时表现为 etf_count/图表数对不上）。
    """
    from market_data.api import runtime, state

    def _purge():
        state._CATALOG_CACHE.update({"at": 0.0, "data": None})
        # 看板数据现在是「按版本整本替换」的快照，清空语义由统一入口承担
        runtime._invalidate_dash_cache()
        runtime._cfg_invalidate()
        # ETF 名称映射带进程内 TTL 缓存；用例之间必须复位，否则前一个用例的
        # 全称映射会污染后续用例（表现为排名图显示全称而非场内简称）。
        runtime._name_map_state.update(
            {"at": 0.0, "map": None, "db": None, "refreshing": False, "failed_at": 0.0})

    _purge()
    yield
    _purge()


@pytest.fixture
def base(tmp_path: Path) -> Path:
    """隔离的项目根目录。"""
    (tmp_path / "output").mkdir(exist_ok=True)
    return tmp_path


# ---------------- 前端源码辅助（static/js/*.js 按职责拆分） ----------------
def _frontend_js_files(root: Path) -> list[Path]:
    """返回前端全部 js 源文件（按文件名排序）。

    前端拆分为 static/js/*.js 多个传统 script，共享全局作用域。
    需要"读取前端源码做静态断言"的测试统一走这里，避免写死某一个文件名。
    """
    return sorted((root / "static" / "js").glob("*.js"))


@pytest.fixture(scope="session")
def project_root() -> Path:
    return ROOT


@pytest.fixture(scope="session")
def frontend_js_files(project_root: Path) -> list[Path]:
    """前端全部 js 源文件路径（session 级，只读）。"""
    return _frontend_js_files(project_root)


@pytest.fixture(scope="session")
def frontend_js_source(frontend_js_files: list[Path]) -> str:
    """前端全部 js 源码按顺序拼接成一个字符串，供内容断言使用。"""
    return "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in frontend_js_files)


@pytest.fixture
def config(base: Path) -> dict:
    """测试配置：SQLite 指向临时目录，关闭自动导出。"""
    return {
        "storage": {
            "backend": "sqlite",
            "db_path": str(base / "output" / "test.db"),
            "auto_export_on_collect": False,
        },
        "output": {
            "dir": "output",
            "formats": ["csv", "excel"],
            "filename_prefix": "market_data",
            "keep_snapshots": 3,
        },
        "etf": {
            "codes": ["510050", "159915"],
            "listing_dates": {"510050": "2004-12-30", "159915": "2011-09-20"},
            "start_date": "",
            "end_date": "",
            "default_trade_days": 20,
        },
        "macro": {"start_date": "2024-01"},
        "monitor": {"history_file": str(base / "output" / "monitor" / "interface_runs.jsonl")},
        "scheduler": {"enabled": False, "time": "08:30", "run_type": "full"},
        "web": {"host": "127.0.0.1", "port": 8000},
    }


@pytest.fixture
def config_file(base: Path, config: dict) -> Path:
    path = base / "config.json"
    path.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    return path


@pytest.fixture
def db_path(config: dict) -> Path:
    return Path(config["storage"]["db_path"])


@pytest.fixture
def macro_df() -> pd.DataFrame:
    return pd.DataFrame([
        {
            "指标代码": "M2", "指标名称": "广义货币(M2)", "日期": "2026-10",
            "数值": 3150000.0, "单位": "亿元", "同比(%)": 8.2, "环比(%)": 0.4,
            "数据源": "PBC", "采集时间": "2026-11-01 09:00:00",
        },
        {
            "指标代码": "M2", "指标名称": "广义货币(M2)", "日期": "2026-09",
            "数值": 3135000.0, "单位": "亿元", "同比(%)": 8.0, "环比(%)": 0.3,
            "数据源": "PBC", "采集时间": "2026-10-01 09:00:00",
        },
        {
            "指标代码": "CPI", "指标名称": "居民消费价格指数CPI", "日期": "2026-10",
            "数值": 100.2, "单位": "上年同月=100", "同比(%)": 0.2, "环比(%)": None,
            "数据源": "NBS", "采集时间": "2026-11-01 09:00:00",
        },
    ])


@pytest.fixture
def etf_df() -> pd.DataFrame:
    return pd.DataFrame([
        {
            "基金代码": "510050", "基金简称": "50ETF", "交易市场": "SH",
            "交易日期": "2026-10-20", "份额(亿份)": 100.0, "单位净值(元)": 3.5,
            "规模(亿元)": 350.0, "数据源": "SSE+天天基金",
            "采集时间": "2026-10-21 08:00:00",
        },
        {
            "基金代码": "159915", "基金简称": "创业板ETF", "交易市场": "SZ",
            "交易日期": "2026-10-20", "份额(亿份)": 50.0, "单位净值(元)": 2.4,
            "规模(亿元)": 120.0, "数据源": "SZSE+天天基金",
            "采集时间": "2026-10-21 08:00:00",
        },
        {
            "基金代码": "510050", "基金简称": "50ETF", "交易市场": "SH",
            "交易日期": "2026-10-19", "份额(亿份)": 98.0, "单位净值(元)": 3.48,
            "规模(亿元)": 341.04, "数据源": "SSE+天天基金",
            "采集时间": "2026-10-20 08:00:00",
        },
    ])


@pytest.fixture
def run_records() -> list[dict]:
    """两条成功 + 两条失败，覆盖失败批次与重试成功场景。"""
    return [
        {
            "run_id": "20261101_090000_full", "run_type": "full", "run_date": "2026-11-01",
            "run_time": "2026-11-01 09:00:00", "category": "宏观",
            "interface_key": "macro.macro_china_money_supply", "interface_name": "货币供应量",
            "params": '{"code": "M2"}', "status": "success", "attempts": 1,
            "rows": 24, "error": "", "duration_sec": 1.2,
        },
        {
            "run_id": "20261101_090000_full", "run_type": "full", "run_date": "2026-11-01",
            "run_time": "2026-11-01 09:00:10", "category": "宏观",
            "interface_key": "macro.macro_china_cpi", "interface_name": "CPI",
            "params": '{"code": "CPI"}', "status": "failed", "attempts": 3,
            "rows": 0, "error": "TimeoutError: 读超时", "duration_sec": 6.0,
        },
        {
            "run_id": "20261102_090000_full", "run_type": "full", "run_date": "2026-11-02",
            "run_time": "2026-11-02 09:00:00", "category": "ETF",
            "interface_key": "etf.sse_shares", "interface_name": "上交所份额",
            "params": '{"date": "2026-11-01"}', "status": "failed", "attempts": 2,
            "rows": 0, "error": "ValueError: 无数据", "duration_sec": 3.0,
        },
        {
            "run_id": "20261102_100000_retry", "run_type": "retry", "run_date": "2026-11-02",
            "run_time": "2026-11-02 10:00:00", "category": "ETF",
            "interface_key": "etf.sse_shares", "interface_name": "上交所份额",
            "params": '{"date": "2026-11-01"}', "status": "success", "attempts": 1,
            "rows": 5, "error": "", "duration_sec": 1.0,
        },
    ]
