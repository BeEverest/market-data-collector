"""数据资产接口：表清单、采集指标、数据质量。

覆盖三件事：
1. 三个接口在空库与有数据两种情况下都能返回完整结构（不抛 500）；
2. 统计口径正确：行数现场 COUNT、宏观按 code 聚合、ETF 按标的聚合；
3. 质量评分能识别真实缺口（这里故意让 ETF 漏一个交易日）。
"""
from __future__ import annotations

import json
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data import app as asgi_app
from market_data.api import state
from market_data.processors import assets as assets_proc
from market_data.schema_catalog import CONSISTENCY_CHECKS, TRADE_SOURCE_TABLES

CAL_DATES = ["2026-11-30", "2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]
ETF_DATES = ["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"]   # 故意缺 11-30


@pytest.fixture(autouse=True)
def _clear_assets_cache():
    """三个视图按 60 秒 TTL 缓存，跨用例必须清，否则读到上一个用例的库。"""
    assets_proc.clear_cache()
    yield
    assets_proc.clear_cache()


@pytest.fixture
def calendar(tmp_path: Path, monkeypatch):
    """隔离交易日历：默认实现会读仓库 data/trade_calendar.json（生产文件）。"""
    path = tmp_path / "trade_calendar.json"
    path.write_text(json.dumps({"updated": "2026-12-04T15:00:00", "dates": CAL_DATES},
                               ensure_ascii=False), encoding="utf-8")
    monkeypatch.setattr(assets_proc, "CAL_FILE", path)
    return CAL_DATES


@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    with TestClient(asgi_app) as c:
        yield c


def _seed(db_path: Path) -> None:
    with closing(storage.connect(db_path)) as conn:
        conn.executemany(
            "INSERT INTO etf_observation(biz_key, code, name, market, trade_date, shares, nav, "
            "market_cap, source, collected_at, run_id) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [(f"{code}_{d}", code, "测试ETF", "SH", d, 100.0, 1.0, 100.0, "test",
              f"{d} 15:00:00", "r1")
             for code in ("510050", "159915") for d in ETF_DATES],
        )
        conn.executemany(
            "INSERT INTO macro_observation(biz_key, code, name, date, value, unit, source, "
            "collected_at, run_id) VALUES (?,?,?,?,?,?,?,?,?)",
            [("CPI_202611", "CPI", "居民消费价格指数", "2026-11", 101.2, "%", "test",
              "2026-11-30 10:00:00", "r1"),
             ("M2_202611", "M2", "广义货币供应量", "2026-11", 300000.0, "亿元", "test",
              "2026-11-30 10:00:00", "r1"),
             ("CPI_202610", "CPI", "居民消费价格指数", "2026-10", 100.8, "%", "test",
              "2026-10-31 10:00:00", "r0")],
        )
        conn.execute(
            "INSERT INTO trade_observation(biz_key, trade_date, total_amount, concentration5, "
            "cn_10y, risk_premium, computed_at) VALUES ('20261204','2026-12-04',9000.0,35.5,2.1,4.8,'2026-12-04 18:00:00')")
        conn.executemany(
            "INSERT INTO interface_run(biz_key, run_id, run_type, run_date, run_time, category, "
            "interface_key, interface_name, status, attempts, rows, duration_sec) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            [("i1", "r1", "full", "2026-12-04", "2026-12-04 07:15:00", "ETF", "etf.share",
              "ETF份额", "success", 1, 2, 0.5),
             ("i2", "r1", "full", "2026-12-04", "2026-12-04 07:16:00", "ETF", "etf.share",
              "ETF份额", "failed", 3, 0, 8.2)],
        )
        conn.commit()


# ---------------------------------------------------------------- 接口
def test_tables_reports_structure_and_counts(client, db_path):
    _seed(db_path)
    data = client.get("/api/assets/tables").json()
    assert data["totals"]["table_count"] >= 28          # init_schema 建的全量表
    assert data["totals"]["row_count"] >= 9             # 2 ETF × 4 天 + 3 宏观 + 1 交易 + 2 接口
    by_name = {t["name"]: t for t in data["tables"]}
    assert by_name["etf_observation"]["rows"] == 8
    assert by_name["etf_observation"]["span"]["latest"] == "2026-12-04"
    assert by_name["macro_observation"]["rows"] == 3
    assert by_name["etf_observation"]["index_count"] >= 2
    # 分组必须覆盖业务与运行两类，否则前端「分层概览」会缺块
    keys = {g["key"] for g in data["groups"]}
    assert {"ods", "trade", "dws", "ops", "config"} <= keys
    assert data["totals"]["index_count"] >= 36

    # 表明细元数据：字段带类型与释义、索引带列与用途，供前端弹窗直接渲染
    etf = by_name["etf_observation"]
    col = {c["name"]: c for c in etf["columns"]}
    assert col["trade_date"]["type"].upper().startswith("TEXT")
    assert col["trade_date"]["comment"]                  # 业务字段必须有释义
    assert col["biz_key"]["comment"]                     # 没单列的字段回退到公共词典
    assert any(i["name"] == "idx_etf_code_date" and "code" in i["columns"] for i in etf["indexes"])
    assert etf["indexes"] and all(i["purpose"] for i in etf["indexes"])
    assert isinstance(etf["triggers"], list)
    assert [i["name"] for i in etf["indexes"]] == [
        n for n in [i["name"] for i in etf["indexes"]] if not n.startswith("sqlite_autoindex_")]
    # 分组名：派生计算那层对外称「宏观指标层」
    assert by_name["derived_indicator"]["group_name"] == "宏观指标层"


def test_metrics_aggregates_by_code_and_source(client, db_path):
    _seed(db_path)
    data = client.get("/api/assets/metrics?days=30").json()
    assert data["macro"]["count"] == 2                   # CPI / M2
    assert data["macro"]["periods"] == 3                 # CPI 两期 + M2 一期
    assert data["macro"]["latest"] == "2026-11"
    assert data["etf"]["code_count"] == 2
    assert data["etf"]["day_count"] == len(ETF_DATES)
    assert data["etf"]["row_count"] == 8
    # 交易源清单来自 TRADE_SOURCE_TABLES，不再从 QUALITY_CHECKS 推导。
    # 个股快照当初不在质检清单里，跟着推导就被漏统计了（页头写 8 张、实际 7 行）。
    trade = data["trade"]
    tables = [x["table"] for x in trade]
    assert tables == list(TRADE_SOURCE_TABLES)
    assert "trade_snapshot_raw" in tables
    assert len(tables) == len(set(tables))
    assert trade[0]["rows"] == 1
    # 接口健康：同一 interface_key 聚合，成功/失败各一条
    iface = next(x for x in data["interfaces"] if x["key"] == "etf.share")
    assert iface["calls"] == 2 and iface["success"] == 1 and iface["failed"] == 1
    assert iface["success_rate"] == 50.0


def test_quality_flags_suppressed_trading_day(client, db_path, calendar):
    _seed(db_path)
    data = client.get("/api/assets/quality?days=30").json()
    assert data["calendar_ready"] is True
    assert len(data["dimensions"]) == 5
    assert abs(sum(d["weight"] for d in data["dimensions"]) - 1.0) < 1e-6
    assert 0 <= data["score"] <= 100

    etf_cont = next(c for c in data["continuity"] if c["table"] == "etf_observation")
    assert etf_cont["window_days"] == len(CAL_DATES)
    assert etf_cont["missing_days"] == 1                 # 缺 2026-11-30
    assert "2026-11-30" in etf_cont["missing_sample"]
    assert etf_cont["score"] < 100

    # 对账项跟随 schema_catalog 的清单（表存在才纳入），不在这里写死数量：
    # 清单缩过（去掉已下线的 dash 快照版本对账）就会让硬编码的 3 失配。
    assert [c["label"] for c in data["consistency"]] == [c["label"] for c in CONSISTENCY_CHECKS]
    assert isinstance(data["issues"], list)

    # 个股快照已纳入质检：种子没给它插数据，应明确报「尚无数据」而不是被静默跳过
    snap = next(c for c in data["freshness"] if c["table"] == "trade_snapshot_raw")
    assert snap["empty"] is True and snap["status"] == "error"
    assert any("个股快照" in i["msg"] for i in data["issues"])


def test_quality_issue_details_are_actionable(client, db_path, calendar):
    """待处理问题必须能点开看到具体明细：空值率给具体日期、任务失败给任务名/错误。"""
    from datetime import datetime

    _seed(db_path)
    now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with closing(storage.connect(db_path)) as conn:
        # 1) 字段空值：2026-12-03 的 510050 净值缺失
        conn.execute(
            "UPDATE etf_observation SET nav = NULL WHERE code='510050' AND trade_date='2026-12-03'")
        # 2) 失败任务：带具体任务名、参数与错误
        conn.execute(
            "INSERT INTO task_run(id, kind, category, name, trigger_type, params, status, "
            "queued_at, start_at, end_at, error) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            ("t-fail-1", "collect_trade", "collect", "ETF 日频采集", "schedule",
             '{"codes": ["510050"]}', "failed", now, now, now, "TimeoutError: 天天基金超时"))
        # 3) 失败接口：补一条错误文本，核对明细记录
        conn.execute("UPDATE interface_run SET error = 'timeout' WHERE biz_key = 'i2'")
        # 4) 非交易日行：2026-11-29 不在交易日历内
        conn.execute(
            "INSERT INTO trade_observation(biz_key, trade_date, total_amount, concentration5, "
            "cn_10y, risk_premium, computed_at) "
            "VALUES ('20261129','2026-11-29',8000.0,34.0,2.0,4.5,'2026-11-29 18:00:00')")
        conn.commit()

    data = client.get("/api/assets/quality?days=30").json()
    issues = data["issues"]
    assert all("kind" in i and "detail" in i for i in issues), issues

    # 空值率：指出具体日期，并带样本量/窗口
    null_issue = next(i for i in issues if i["kind"] == "null_rate"
                      and i["detail"]["column"] == "nav")
    assert null_issue["detail"]["dates"] == ["2026-12-03"]
    assert null_issue["detail"]["nulls"] == 1 and null_issue["detail"]["total"] == 8
    assert null_issue["detail"]["window_from"] == CAL_DATES[0]
    assert null_issue["detail"]["window_to"] == CAL_DATES[-1]

    # 连续性缺口：列出缺失的具体交易日
    cont_issue = next(i for i in issues if i["kind"] == "continuity"
                      and i["table"] == "etf_observation")
    assert cont_issue["detail"]["missing_dates"] == ["2026-11-30"]
    assert cont_issue["detail"]["missing_days"] == 1

    # 任务失败：msg 带任务名，明细带任务名称/ID/参数/错误
    task_issue = next(i for i in issues if i["kind"] == "task_fail")
    assert "ETF 日频采集" in task_issue["msg"]
    task = next(t for t in task_issue["detail"]["tasks"] if t["id"] == "t-fail-1")
    assert task["name"] == "ETF 日频采集"
    assert task["error"] == "TimeoutError: 天天基金超时"
    assert task["params"] == {"codes": ["510050"]}
    assert task_issue["detail"]["task_name_counts"][0]["name"] == "ETF 日频采集"

    # 接口失败：汇总到具体接口并保留调用错误明细
    iface_issue = next(i for i in issues if i["kind"] == "interface_fail")
    assert any(x["key"] == "etf.share" and x["failed"] == 1
               for x in iface_issue["detail"]["by_interface"])
    assert any(r["key"] == "etf.share" and r["error"] == "timeout"
               for r in iface_issue["detail"]["records"])
    assert "ETF份额" in iface_issue["msg"]

    # 非交易日说明：给出具体日期
    non_trade = next(i for i in issues if i["kind"] == "non_trading")
    assert "2026-11-29" in non_trade["detail"]["dates"]

    # 空表：说明类型与缺失数据类
    empty_issue = next(i for i in issues if i["kind"] == "empty"
                       and i["table"] == "trade_snapshot_raw")
    assert "个股快照" in empty_issue["detail"]["label"]


def test_quality_on_empty_database_does_not_crash(client):
    """刚部署、还没采集时页面也要能打开：空表记为「尚无数据」，不能 500。"""
    data = client.get("/api/assets/quality").json()
    assert data["score"] >= 0
    empty = [f for f in data["freshness"] if f.get("empty")]
    assert empty, "空表应标记 empty 并给出「尚无数据」"
    assert any("尚无数据" in i["msg"] for i in data["issues"])


def test_refresh_parameter_accepted(client, db_path):
    _seed(db_path)
    assert client.get("/api/assets/tables?refresh=1").status_code == 200
    assert client.get("/api/assets/metrics?refresh=1").status_code == 200
    assert client.get("/api/assets/quality?refresh=1").status_code == 200


def test_days_parameter_validated(client):
    assert client.get("/api/assets/metrics?days=0").status_code == 422
    assert client.get("/api/assets/quality?days=999").status_code == 422


# ---------------------------------------------------------------- 权限与装配
def test_module_registered_for_roles():
    from market_data.security.accounts import PATH_ROLES, ROLE_MODULES
    for role in ("admin", "normal", "ops"):
        assert "assets" in ROLE_MODULES[role]
    assert "assets" not in ROLE_MODULES["preview"]
    assert PATH_ROLES["/api/assets/"] == ("admin", "normal", "ops")


def test_routes_mounted(client):
    """三个接口都必须真的能路由到。

    不能断言 ``api_router.routes`` 里的 path：FastAPI 0.165 起 include_router
    把子路由包成 ``_IncludedRouter`` 延迟展开，那里的子路由没有 path 属性。
    直接从 HTTP 层验证，反而更贴近用户实际路径。
    """
    for path in ("/api/assets/tables", "/api/assets/metrics", "/api/assets/quality"):
        assert client.get(path).status_code == 200, path


# ---------------------------------------------------------------- 前端接线
def test_frontend_wires_assets_module(frontend_js_source):
    """视图函数挂在 14-assets.js，NAV 与 VIEWS 必须都接上，否则导航点了白屏。"""
    assert "'assets-tables': assetTablesView" in frontend_js_source
    assert "assets-tables" in frontend_js_source
    assert "data-mod=\"assets\"" in (Path(__file__).resolve().parents[2] / "static" / "index.html").read_text(encoding="utf-8")
    assert "loadAssetView" in frontend_js_source
