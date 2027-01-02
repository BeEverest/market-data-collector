"""Web API 集成测试：基于临时 SQLite，验证看板查询、监控与下载链路。"""
from __future__ import annotations

import zipfile

import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data import app as asgi_app
from market_data.api import runtime, state, tasks


@pytest.fixture
def client(base, config, config_file, db_path, macro_df, etf_df, run_records, monkeypatch):
    storage.init_schema(db_path)
    storage.upsert_macro(db_path, macro_df, "test_run")
    storage.upsert_etf(db_path, etf_df, "test_run")
    storage.append_interface_runs(db_path, run_records)
    storage.save_etf_config(db_path, config["etf"])
    # 所有路径重定向到临时目录，真实 database/、data/ 不受影响
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    # 避免 ETF 名称解析触发外部网络请求
    monkeypatch.setattr(runtime, "get_fund_name_map", lambda: {})
    with TestClient(asgi_app) as c:
        yield c


def test_etf_display_name_keeps_custom_name_when_equal_length():
    """行情全名与用户自定义名等长时不能覆盖用户填的名字。

    原 `len(full) >= len(current)` 会让「沪深300ETF富国」顶掉用户刚填的
    「沪深300ETF测试」，且是否触发取决于名称快照何时刷新，表现为偶发失败。
    """
    from market_data.api.runtime import _display_etf_name_full

    assert _display_etf_name_full(
        "159300", "沪深300ETF测试", {"159300": "沪深300ETF富国"}
    ) == "沪深300ETF测试"
    # 行情名更长时仍要补全历史简称
    assert _display_etf_name_full(
        "510050", "50ETF", {"510050": "上证50ETF华夏"}
    ) == "上证50ETF华夏"


class TestReadOnlyApis:
    def test_health(self, client):
        data = client.get("/api/health").json()
        assert data["status"] == "ok"
        assert "time" in data

    def test_status_counts(self, client):
        data = client.get("/api/status").json()
        assert data["macro_rows"] == 3
        assert data["macro_indicators"] == 2
        assert data["etf_rows"] == 3
        assert data["etf_codes"] == 2
        assert data["failed_total"] == 2
        assert isinstance(data["today_new"], dict)       # 净新增口径
        assert isinstance(data["today_written"], dict)   # 写入量累计口径（对账用）
        assert data["scheduler"]["enabled"] is False
        assert data["running"] is False

    def test_derived_api(self, client):
        r = client.get("/api/derived")
        assert r.status_code == 200
        data = r.json()
        assert {"month", "months", "rows", "count"}.issubset(data)
        recalc = client.post("/api/derived/recompute")
        assert recalc.status_code == 200 and recalc.json()["ok"] is True
        after = client.get("/api/derived").json()
        assert after["count"] >= data["count"]
        csv = client.get("/api/derived/export")
        assert csv.status_code == 200 and "text/csv" in csv.headers["content-type"]

    def test_derived_recompute_partial(self, client):
        """局部重算接受 month/code，跳过非法参数，且不影响其他派生行。"""
        client.post("/api/derived/recompute")  # 先全量建立基线
        baseline = client.get("/api/derived").json()["count"]
        assert baseline > 0

        r = client.post("/api/derived/recompute", json={"month": "2026-10"})
        assert r.status_code == 200 and r.json()["ok"] is True
        assert r.json()["month"] == "2026-10"
        assert client.get("/api/derived").json()["count"] == baseline

        r = client.post("/api/derived/recompute", json={"code": "M2_YOY"})
        assert r.status_code == 200 and r.json()["ok"] is True
        assert r.json()["code"] == "M2_YOY"
        assert client.get("/api/derived").json()["count"] == baseline

        r = client.post("/api/derived/recompute", json={"month": "2026-10", "code": "M2_YOY"})
        assert r.status_code == 200 and r.json()["ok"] is True

        assert client.post("/api/derived/recompute", json={"month": "bad"}).status_code == 400
        assert client.post("/api/derived/recompute", json={"code": "NOPE"}).status_code == 400

    def test_macro_config_roundtrip(self, client):
        """宏观配置日期区间可真实读写，非法月份被拒绝。"""
        cfg = client.get("/api/macro/config").json()
        assert cfg["start_date"] == "2024-01"
        saved = client.post("/api/macro/config", json={
            "start_date": "2025-03-01", "end_date": "2025-06-30",
        })
        assert saved.status_code == 200
        after = client.get("/api/macro/config").json()
        assert after["start_date"] == "2025-03-01"
        assert after["end_date"] == "2025-06-30"
        bad = client.post("/api/macro/config", json={"start_date": "not-month"})
        assert bad.status_code == 400

    def test_etf_tags_and_change_columns(self, client):
        cfg = client.get("/api/etf/config").json()
        # 标签枚举按 9 项配置，支持多选；「宽基」为看板维度标签，可显式配置
        assert cfg["tag_options"] == [
            "汇金", "上证50", "沪深300", "中证500", "中证1000", "科创50", "创业板", "黄金", "宽基",
        ]
        assert "宽基" in cfg["tag_options"]
        code = cfg["codes"][0]
        saved = client.post("/api/etf/config", json={"tags": {code: ["黄金", "沪深300", "汇金", "宽基"]}})
        assert saved.status_code == 200
        item = next(x for x in saved.json()["config"]["items"] if x["code"] == code)
        # 按选项顺序归一，「宽基」保留在枚举末尾
        assert item["tags"] == ["汇金", "沪深300", "黄金", "宽基"]
        bad = client.post("/api/etf/config", json={"tags": {code: ["未知标签"]}})
        assert bad.status_code == 400

        data = client.get("/api/data/etf", params={"code": "510050", "page_size": 100}).json()
        row = next(r for r in data["rows"] if r["交易日期"] == "2026-10-20")
        assert row["标签"] == "汇金、沪深300、黄金、宽基"
        assert row["份额变化(亿份)"] == pytest.approx(2.0)
        assert row["份额变化率(%)"] == pytest.approx(2 / 98 * 100, abs=1e-3)
        assert row["规模变化(亿元)"] == pytest.approx(8.96)
        assert row["规模变化率(%)"] == pytest.approx(8.96 / 341.04 * 100, abs=1e-3)

    def test_etf_names_show_full_chinese(self, client, db_path, config, monkeypatch):
        """配置页与采集数据页展示完整中文名，修复历史简称/截断名（不动原数据）。"""
        monkeypatch.setattr(runtime, "_fund_name_map", lambda: {
            "510050": "上证50ETF华夏",
            "510310": "沪深300ETF易方达",
            "159845": "中证1000ETF华夏",
        })
        # 配置里存截断名/简称，展示层应替换为完整名
        etf_cfg = dict(config["etf"])
        etf_cfg["codes"] = ["510050", "510310", "159845", "159300"]
        etf_cfg["names"] = {
            "510050": "50ETF", "510310": "沪深300ETF易方", "159845": "中证1000ETF华",
            "159300": "沪深300ETF测试",  # 自定义长名，不在映射中，应保留
        }
        storage.save_etf_config(db_path, etf_cfg)
        items = {x["code"]: x["name"] for x in client.get("/api/etf/config").json()["items"]}
        assert items["510050"] == "上证50ETF华夏"
        assert items["510310"] == "沪深300ETF易方达"
        assert items["159845"] == "中证1000ETF华夏"
        assert items["159300"] == "沪深300ETF测试"
        # 原始配置未被改写
        assert storage.get_etf_config(db_path)["names"]["510050"] == "50ETF"

        # 采集数据明细的「基金简称」也补成完整名
        data = client.get("/api/data/etf", params={"page_size": 100}).json()
        for r in data["rows"]:
            c = str(r["基金代码"]).zfill(6)
            if c == "510050":
                assert r["基金简称"] == "上证50ETF华夏"

    def test_etf_add_full_info_persisted(self, client):
        """新增 ETF：代码/名称/标签/上市日期一次写入并可从 SQLite 读回。"""
        cfg = client.get("/api/etf/config").json()
        codes = list(cfg["codes"])
        codes.append("159300")
        payload = {
            "codes": codes,
            "names": {"159300": "沪深300ETF测试"},
            "listing_dates": {"159300": "2024-05-10"},
            "tags": {"159300": ["沪深300", "汇金"]},
        }
        saved = client.post("/api/etf/config", json=payload)
        assert saved.status_code == 200
        view = saved.json()["config"]
        item = next(x for x in view["items"] if x["code"] == "159300")
        assert item["name"] == "沪深300ETF测试"
        assert item["listing_date"] == "2024-05-10"
        assert item["tags"] == ["汇金", "沪深300"]  # 按选项顺序归一
        # 重新读取（走 SQLite）仍完整
        reread = client.get("/api/etf/config").json()
        item2 = next(x for x in reread["items"] if x["code"] == "159300")
        assert item2["name"] == "沪深300ETF测试"
        assert item2["listing_date"] == "2024-05-10"
        assert item2["tags"] == ["汇金", "沪深300"]
        # 非法上市日期被拒绝
        bad = client.post("/api/etf/config", json={"listing_dates": {"159300": "2024/05/10"}})
        assert bad.status_code == 400

    def test_macro_pagination_and_date_filter(self, client):
        r = client.get("/api/data/macro", params={"page": 1, "page_size": 2})
        data = r.json()
        assert r.status_code == 200
        assert data["total"] == 3 and data["pages"] == 2
        assert len(data["rows"]) == 2

        # 前端传 YYYY-MM-DD，后端按月截取
        filtered = client.get("/api/data/macro", params={
            "code": "M2", "start": "2026-09-01", "end": "2026-10-31", "page_size": 100,
        }).json()
        assert filtered["total"] == 2
        assert {row["日期"] for row in filtered["rows"]} == {"2026-09", "2026-10"}

    def test_macro_amac_group_prefix_query(self, client, db_path):
        """公募基金行业聚合选项：按 AMAC_ 前缀返回全部 27 项，与普通 code 互不干扰。"""
        import pandas as pd
        amac = pd.DataFrame([
            {"指标代码": "AMAC_FUND_NUM", "指标名称": "公募基金数量", "日期": "2026-11",
             "数值": 14800, "单位": "只"},
            {"指标代码": "AMAC_FUND_SCALE", "指标名称": "公募基金规模", "日期": "2026-11",
             "数值": 38.0, "单位": "万亿元"},
        ])
        storage.upsert_macro(str(db_path), amac, "test_amac")
        grp = client.get("/api/data/macro",
                         params={"code": "AMAC_FUND_GROUP", "page_size": 100}).json()
        assert grp["total"] == 2
        assert {row["指标代码"] for row in grp["rows"]} == {
            "AMAC_FUND_NUM", "AMAC_FUND_SCALE"}
        # 普通 code 仍精确查询，不受前缀逻辑影响
        single = client.get("/api/data/macro",
                            params={"code": "AMAC_FUND_NUM", "page_size": 100}).json()
        assert single["total"] == 1
        assert single["rows"][0]["指标代码"] == "AMAC_FUND_NUM"

    def test_macro_page_clamped_and_page_size_capped(self, client):
        data = client.get("/api/data/macro", params={"page": 99, "page_size": 999}).json()
        assert data["page"] == data["pages"] == 1  # 3 行 / 每页 100 行 = 1 页
        assert data["page_size"] == 100

    def test_etf_filter_by_code(self, client):
        data = client.get("/api/data/etf", params={"code": "510050"}).json()
        assert data["total"] == 2
        assert all(row["基金代码"] == "510050" for row in data["rows"])

    def test_data_date_order_asc(self, client):
        """order=asc 时交易日期升序，默认 desc 降序。"""
        desc = client.get("/api/data/etf", params={"code": "510050"}).json()
        asc = client.get("/api/data/etf", params={"code": "510050", "order": "asc"}).json()
        assert desc["rows"][0]["交易日期"] == "2026-10-20"
        assert asc["rows"][0]["交易日期"] == "2026-10-19"
        # 宏观接口同样支持
        m_asc = client.get("/api/data/macro", params={"code": "M2", "order": "asc"}).json()
        assert m_asc["rows"][0]["日期"] == "2026-09"

    def test_monitor_report_and_failed(self, client):
        report = client.get("/api/monitor/report", params={"all": 1}).json()
        assert set(report) == {"运行总览", "失败明细", "接口健康度", "调用明细", "采集量统计"}
        assert len(report["调用明细"]) == 4
        times = [row["运行时间"] for row in report["运行总览"]]
        assert times == sorted(times, reverse=True)  # 运行总览按运行时间倒序
        assert "采集量统计" in report  # 新增统计 sheet
        tasks = client.get("/api/monitor/failed").json()["tasks"]
        assert len(tasks) == 1
        assert tasks[0]["interface_key"] == "etf.sse_shares"

    def test_monitor_failure_detail_has_task_id(self, client):
        fails = client.get("/api/monitor/report", params={"section": "failures"}).json()["失败明细"]
        assert all("任务ID" in row for row in fails)
        assert all("运行时间" in row for row in fails)
        tid = next(row["任务ID"] for row in fails
                   if row["运行ID"] == "20261102_090000_full")
        assert len(tid) == 12

    def test_catalog_and_etf_config(self, client):
        catalog = client.get("/api/catalog").json()
        assert len(catalog["macro"]) == 60   # A_SHARE_MC 已改为日交易采集；+7 景气与库存
        assert {item["code"] for item in catalog["etf"]} == {"510050", "159915"}
        cfg = client.get("/api/etf/config").json()
        assert set(cfg["codes"]) == {"510050", "159915"}
        listing = {item["code"]: item["listing_date"] for item in cfg["items"]}
        assert listing["510050"] == "2004-12-30"

    def test_trade_config_roundtrip(self, client):
        """交易参数配置：读写 trade.sources + 区间，拒绝非法源。"""
        cfg = client.get("/api/trade/config").json()
        assert set(cfg["sources"]) == {"exchange", "margin", "snapshot"}
        assert {it["code"] for it in cfg["catalog"]} == {
            "exchange", "margin", "snapshot", "breadth", "congestion",
            "risk_premium", "bond_yield", "index_futures", "index_roe", "high_low",
            "ma_stats", "hs300_dd", "fear_greed"}
        # A股总市值不再独立采集，配置接口不再接受
        rej = client.post("/api/trade/config", json={"sources": ["a_share_mc"]})
        assert rej.status_code == 400 and "a_share_mc" in rej.json()["detail"]

        saved = client.post("/api/trade/config", json={
            "sources": ["exchange", "breadth", "congestion", "risk_premium", "exchange"],
            "start_date": "2026-11-01", "end_date": "2026-11-25",
        })
        assert saved.status_code == 200
        c = saved.json()["config"]
        assert c["sources"] == ["exchange", "breadth", "congestion", "risk_premium"]  # 去重保序
        assert c["start_date"] == "2026-11-01"
        again = client.get("/api/trade/config").json()
        assert again["sources"] == ["exchange", "breadth", "congestion", "risk_premium"]

        bad = client.post("/api/trade/config", json={"sources": ["no_such_source"]})
        assert bad.status_code == 400
        bad_date = client.post("/api/trade/config", json={"end_date": "2026/11/25"})
        assert bad_date.status_code == 400
        # 恢复默认，避免影响其他用例
        client.post("/api/trade/config", json={
            "sources": ["exchange", "margin", "snapshot"], "start_date": "", "end_date": ""})

    def test_import_rejects_etf_not_in_config(self, client):
        """文件导入仅允许已在 ETF 配置中的标的；未配置代码返回报错信息。"""
        import io
        import pandas as pd

        def xlsx_bytes(code: str) -> bytes:
            buf = io.BytesIO()
            frame = pd.DataFrame(
                [["2026-11-25", 100000000, 200000000, "2026-11-26"]],
                columns=["截止日期", "流通份额(份)", "流通规模(元)", "公告日期"],
            )
            frame.to_excel(buf, index=False)
            buf.seek(0)
            return buf.getvalue()

        # 999999 不在配置的 ["510050","159915"] 中，应被拒绝且返回明确报错
        resp = client.post(
            "/api/import/etf",
            files={"files": ("份额与规模_999999.xlsx", xlsx_bytes("999999"),
                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert resp.status_code == 200
        data = resp.json()
        assert data["imported"] == []
        assert data["errors"], "应返回被拒绝文件的报错信息"
        assert any("不在 ETF 采样配置" in e["error"] for e in data["errors"])
        assert any("999999" in e["error"] for e in data["errors"])

        # 文件名不符合命名规则也应返回报错
        bad = client.post(
            "/api/import/etf",
            files={"files": ("随便一个文件.xlsx", xlsx_bytes("510050"),
                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
        )
        assert bad.status_code == 200
        assert any("文件名需符合" in e["error"] for e in bad.json()["errors"])


class TestHighLowImport:
    """本地新高新低数据导入接口：六项家数校验、幂等 upsert、按天预览可读。"""

    def test_import_rows_and_preview(self, client, db_path):
        rows = [
            {"trade_date": "2026-12-23", "new_high_cnt": 85, "new_low_cnt": 479,
             "new_high60_cnt": 56, "new_low60_cnt": 432,
             "new_high120_cnt": 40, "new_low120_cnt": 400,
             "source": "本地数据导入", "collected_at": "2026-12-26 00:10:00"},
            {"trade_date": "2026-12-24", "new_high_cnt": 148, "new_low_cnt": 388,
             "new_high60_cnt": 91, "new_low60_cnt": 342,
             "new_high120_cnt": 70, "new_low120_cnt": 300,
             "source": "本地数据导入", "collected_at": "2026-12-26 00:10:00"},
        ]
        resp = client.post("/api/import/high_low", json={"rows": rows})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["upserted"] == 2 and data["skipped"] == 0
        assert data["first_date"] == "2026-12-23" and data["last_date"] == "2026-12-24"

        view = client.get(
            "/api/data/trade?code=high_low&start=2026-12-23&end=2026-12-24&order=desc"
        ).json()
        assert view["total"] == 2
        first = view["rows"][0]
        assert first["交易日期"] == "2026-12-24"
        assert (first["60日新高家数"], first["60日新低家数"]) == (91, 342)
        assert (first["120日新高家数"], first["120日新低家数"]) == (70, 300)
        assert first["数据来源"] == "本地数据导入"

        # 同日期重复导入幂等覆盖，不新增行
        again = client.post("/api/import/high_low", json={"rows": [{
            **rows[1], "new_high60_cnt": 99, "new_low120_cnt": 301,
        }]})
        assert again.json()["upserted"] == 1
        view2 = client.get(
            "/api/data/trade?code=high_low&start=2026-12-23&end=2026-12-24"
        ).json()
        assert view2["total"] == 2
        row24 = next(r for r in view2["rows"] if r["交易日期"] == "2026-12-24")
        assert (row24["60日新高家数"], row24["120日新低家数"]) == (99, 301)

    def test_import_validation(self, client):
        assert client.post("/api/import/high_low", json={"rows": []}).status_code == 400
        assert client.post("/api/import/high_low", json={}).status_code == 400
        bad_date = client.post("/api/import/high_low", json={
            "rows": [{"trade_date": "2026/12/25", "new_high_cnt": 1}]
        })
        assert bad_date.status_code == 400
        # 非法计数行被跳过，合法行仍导入；invalid 返回原因
        mixed = client.post("/api/import/high_low", json={"rows": [
            {"trade_date": "2026-12-25", "new_high60_cnt": -1},
            {"trade_date": "2026-12-25", "new_high_cnt": 205, "new_low_cnt": 2509,
             "new_high60_cnt": 93, "new_low60_cnt": 1070,
             "new_high120_cnt": 65, "new_low120_cnt": 970},
        ]})
        assert mixed.status_code == 200
        body = mixed.json()
        assert body["upserted"] == 1 and body["skipped"] == 1
        assert body["invalid"] and "new_high60_cnt" in body["invalid"][0]["error"]


class TestMaStatsImport:
    """本地均线统计数据导入接口：三项占比、五项数量校验、幂等 upsert、预览可读。"""

    def test_import_rows_and_preview(self, client, db_path):
        rows = [
            {"trade_date": "2026-12-24", "ma5_above_pct": 24.1, "ma20_above_pct": 35.9,
             "ma60_above_pct": 24.9, "ma5_above_cnt": 1258, "ma20_above_cnt": 1872,
             "ma60_above_cnt": 1298, "active_stock_cnt": 5212, "constituent_stock_cnt": 5224,
             "source": "本地数据导入", "collected_at": "2026-12-29 09:00:00"},
            {"trade_date": "2026-12-25", "ma5_above_pct": 13.9, "ma20_above_pct": 23.0,
             "ma60_above_pct": 20.2, "ma5_above_cnt": 725, "ma20_above_cnt": 1200,
             "ma60_above_cnt": 1055, "active_stock_cnt": 5216, "constituent_stock_cnt": 5224,
             "source": "本地数据导入", "collected_at": "2026-12-29 09:00:00"},
        ]
        resp = client.post("/api/import/ma_stats", json={"rows": rows})
        assert resp.status_code == 200
        data = resp.json()
        assert data["ok"] is True
        assert data["upserted"] == 2 and data["skipped"] == 0
        assert data["first_date"] == "2026-12-24" and data["last_date"] == "2026-12-25"

        view = client.get(
            "/api/data/trade?code=ma_stats&start=2026-12-24&end=2026-12-25&order=desc"
        ).json()
        assert view["total"] == 2
        first = view["rows"][0]
        assert first["交易日期"] == "2026-12-25"
        assert (first["5日均线上方占比(%)"], first["60日均线上方占比(%)"]) == (13.9, 20.2)
        assert (first["5日均线上方家数(家)"], first["60日均线上方家数(家)"]) == (725, 1055)
        assert first["当日参与统计股票数(只)"] == 5216
        assert first["自算成分股总数(只)"] == 5224
        assert first["数据来源"] == "本地数据导入"

        # 同日期重复导入幂等覆盖，不新增行
        again = client.post("/api/import/ma_stats", json={"rows": [{
            **rows[1], "ma5_above_cnt": 726, "active_stock_cnt": 5217,
        }]})
        assert again.json()["upserted"] == 1
        view2 = client.get(
            "/api/data/trade?code=ma_stats&start=2026-12-24&end=2026-12-25"
        ).json()
        assert view2["total"] == 2
        row25 = next(r for r in view2["rows"] if r["交易日期"] == "2026-12-25")
        assert (row25["5日均线上方家数(家)"], row25["当日参与统计股票数(只)"]) == (726, 5217)

    def test_import_validation(self, client):
        assert client.post("/api/import/ma_stats", json={"rows": []}).status_code == 400
        assert client.post("/api/import/ma_stats", json={}).status_code == 400
        assert client.post("/api/import/ma_stats", json={
            "rows": [{"trade_date": "2026/12/25", "ma5_above_pct": 13.9}]
        }).status_code == 400
        # 非法占比与非法数量行被跳过，合法行仍导入；invalid 返回原因
        mixed = client.post("/api/import/ma_stats", json={"rows": [
            {"trade_date": "2026-12-23", "ma20_above_pct": 120},
            {"trade_date": "2026-12-24", "active_stock_cnt": -1},
            {"trade_date": "2026-12-25", "ma5_above_pct": 13.9, "ma20_above_pct": 23.0,
             "ma60_above_pct": 20.2, "ma5_above_cnt": 725.0, "ma20_above_cnt": 1200,
             "ma60_above_cnt": 1055, "active_stock_cnt": 5216, "constituent_stock_cnt": 5224},
        ]})
        assert mixed.status_code == 200
        body = mixed.json()
        assert body["upserted"] == 1 and body["skipped"] == 2
        errs = " ".join(x["error"] for x in body["invalid"])
        assert "ma20_above_pct" in errs and "active_stock_cnt" in errs
        raw = client.get("/api/trade/raw?table=ma_stats&start=2026-12-25&end=2026-12-25").json()
        assert raw["rows"][0]["ma5_above_cnt"] == 725


class TestExportApis:
    def test_export_macro_returns_zip_and_download(self, client, base):
        files = client.post("/api/export/macro").json()["files"]
        assert len(files) == 4
        assert files[-1].endswith(".zip")
        resp = client.get("/api/download", params={"name": files[-1]})
        assert resp.status_code == 200
        with zipfile.ZipFile(__import__("io").BytesIO(resp.content)) as zf:
            assert len(zf.namelist()) == 3

    def test_export_etf_monitor_and_full(self, client):
        for url, count in (
            ("/api/export/etf", 4),
            ("/api/export/monitor", 4),
            ("/api/export/full", 10),
        ):
            files = client.post(url).json()["files"]
            assert len(files) == count
            assert files[-1].endswith(".zip")
            resp = client.get("/api/download", params={"name": files[-1]})
            assert resp.status_code == 200
            assert resp.content[:2] == b"PK"

    def test_files_listing_excludes_exports(self, client):
        files = client.post("/api/export/macro").json()["files"]
        assert files[-1].endswith(".zip")  # 导出实际生成
        names = [f["name"] for f in client.get("/api/files").json()["files"]]
        assert not any(name.startswith("exports/") for name in names)  # 但不在输出文件展示

    def test_download_rejects_unknown_file(self, client):
        assert client.get("/api/download", params={"name": "missing.zip"}).status_code == 404


class TestRetryTaskApi:
    def test_missing_task_id_rejected(self, client):
        resp = client.post("/api/retry/task", json={})
        assert resp.status_code == 400
        assert "task_id" in resp.json()["detail"]

    def test_retry_task_looks_up_single_failure_and_runs(self, client, monkeypatch):
        from market_data import pipeline as main_mod
        from market_data.monitoring import failure_task_id

        captured = {}

        def fake_retry(config, monitor_cfg, tasks=None):
            captured["tasks"] = tasks
            return 0

        monkeypatch.setattr(main_mod, "_retry_failed", fake_retry)
        tid = failure_task_id("etf.sse_shares", '{"date": "2026-11-01"}')

        result = tasks._do_retry_task(tid)
        assert result == "单条重跑完成"
        assert len(captured["tasks"]) == 1
        assert captured["tasks"][0]["interface_key"] == "etf.sse_shares"
        assert captured["tasks"][0]["task_id"] == tid

    def test_retry_task_unknown_id(self, client):
        result = tasks._do_retry_task("not-exist")
        assert "未找到" in result

    def test_retry_task_endpoint_submits_job(self, client, monkeypatch):
        called = {}

        def fake_submit(kind, func, **kwargs):
            called["kind"] = kind
            called["func"] = func
            return "fake-job-id"

        monkeypatch.setattr(tasks, "_submit", fake_submit)
        resp = client.post("/api/retry/task", json={"task_id": "abc123"})
        assert resp.status_code == 200
        assert resp.json()["job_id"] == "fake-job-id"
        assert called["kind"] == "retry_failed"
        assert callable(called["func"])


class TestPreciseMacroCodeValidation:
    """精确采集宏观接口：聚合项可用、未知代码 400 拒绝（不能悄悄回退全量采集）。"""

    def test_amac_group_accepted_and_unknown_code_rejected(self, client, monkeypatch):
        submitted = []

        def fake_submit(kind, func, **kwargs):
            submitted.append(kwargs)
            return "job-macro"

        monkeypatch.setattr(tasks, "_submit", fake_submit)
        ok = client.post("/api/collect/interface", json={
            "category": "macro", "codes": ["AMAC_FUND_GROUP"],
            "start": "2026-11-01", "end": "2026-11-30"})
        assert ok.status_code == 200
        assert submitted and submitted[0]["params"]["codes"] == ["AMAC_FUND_GROUP"]

        bad = client.post("/api/collect/interface", json={
            "category": "macro", "codes": ["AMAC_FUND_GROUPX"],
            "start": "2026-11-01", "end": "2026-11-30"})
        assert bad.status_code == 400
        assert "未知宏观指标代码" in bad.json()["detail"]
        assert len(submitted) == 1


class TestTradePrecisionAShareMC:
    """A股总市值已取消独立采集：由交易计算从交易所概况生成，精确采集入口拒绝该来源。"""

    def test_a_share_mc_rejected_as_independent_source(self, client, monkeypatch):
        submitted = []
        monkeypatch.setattr(tasks, "_submit",
                            lambda kind, func, **kw: submitted.append(kw) or "job-x")
        for path, payload in (
            ("/api/collect/interface", {
                "category": "trade", "codes": ["a_share_mc"],
                "start": "2026-12-22", "end": "2026-12-22"}),
            ("/api/collect/trade", {
                "sources": ["a_share_mc"],
                "start": "2026-12-22", "end": "2026-12-22"}),
        ):
            r = client.post(path, json=payload)
            assert r.status_code == 400, path
            detail = r.json()["detail"]
            assert "交易计算" in detail and "exchange" in detail
        assert submitted == []

    def test_exchange_pre_2010_only_rejected_and_2019_allowed(self, client, monkeypatch):
        submitted = []
        def fake_submit(kind, func, **kwargs):
            submitted.append(kwargs)
            return "job-2019"
        monkeypatch.setattr(tasks, "_submit", fake_submit)
        r = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["exchange"],
            "start": "2008-01-01", "end": "2008-12-31"})
        assert r.status_code == 400
        detail = r.json()["detail"]
        assert "2010-01-01" in detail
        assert not submitted
        r2 = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["exchange"],
            "start": "2019-01-01", "end": "2022-01-01"})
        assert r2.status_code == 200
        assert submitted[0]["name"] == "交易数据采集（交易所概况）"

    def test_over_5000_days_rejected_not_truncated_but_2010_to_now_ok(self, client, monkeypatch):
        submitted = []
        def fake_submit(kind, func, **kwargs):
            submitted.append(kwargs)
            return "job-ok"
        monkeypatch.setattr(tasks, "_submit", fake_submit)
        r3 = client.post("/api/collect/interface", json={
            "category": "trade", "codes": ["exchange"],
            "start": "2010-01-01", "end": "2026-12-23"})
        assert r3.status_code == 200
        from market_data.collectors import trade_calendar
        monkeypatch.setattr(trade_calendar, "trade_dates_between",
                            lambda s, e: ["2011-01-03"] * 5001)
        r2 = client.post("/api/collect/trade", json={
            "sources": ["exchange"], "start": "2010-01-01", "end": "2030-01-01"})
        assert r2.status_code == 400
        assert "5000" in r2.json()["detail"]

    def test_non_trading_days_only_rejected(self, client, monkeypatch):
        from market_data.collectors import trade_calendar
        monkeypatch.setattr(trade_calendar, "trade_dates_between", lambda s, e: [])
        r = client.post("/api/collect/trade", json={
            "sources": ["exchange"], "start": "2026-12-19", "end": "2026-12-20"})
        assert r.status_code == 400
        assert "无交易日" in r.json()["detail"]


class TestTradeRawApi:
    """采集系统·日交易预览：9 张交易原始表均可预览，非法表名被拒。"""

    def test_all_eight_tables_supported(self, client, db_path):
        import pandas as pd
        d = "2026-11-24"
        storage.upsert_trade_exchange(db_path, pd.DataFrame([
            {"trade_date": d, "sse_amount": 5000.0, "szse_amount": 6e11}]), "t")
        storage.upsert_trade_a_share_mc(db_path, pd.DataFrame([
            {"trade_date": d, "sse_total_mv": 600000.0, "szse_total_mv": 4e13,
             "a_share_mc": 1000000.0}]), "t")
        # 两融金额的真实单位是亿元（akshare stock_margin_account_info 原值，
        # 与东财「融资融券账户统计」页面同口径），这里按亿元造数
        storage.upsert_trade_margin(db_path, pd.DataFrame([
            {"trade_date": d, "financing_balance": 18000.0,
             "debt_investors": 1966531, "active_investors": 540230}]), "t")
        storage.upsert_trade_snapshot(db_path, pd.DataFrame([
            {"trade_date": d, "code": "000001", "name": "平安银行", "pct_change": 1.2}]), "t")
        storage.upsert_trade_breadth(db_path, pd.DataFrame([
            {"trade_date": d, "up_count": 3000, "down_count": 2000, "flat_count": 100}]), "t")
        storage.upsert_trade_congestion(db_path, pd.DataFrame([
            {"trade_date": d, "concentration5": 47.64, "close_price": 3548.37}]), "t")
        storage.upsert_trade_risk_premium(db_path, pd.DataFrame([
            {"trade_date": d, "risk_premium": 5.8757, "ratio": 4.6926}]), "t")
        storage.upsert_trade_bond_yield(db_path, pd.DataFrame([{
            "trade_date": d, "cn_1y": 1.1713, "cn_5y": 1.3075,
            "cn_10y": 1.5626, "cn_30y": 2.0471,
            "us_1y": 4.7003, "us_5y": 4.89, "us_10y": 5.06, "us_30y": 5.41}]), "t")
        storage.upsert_trade_index_futures(db_path, pd.DataFrame([{
            "trade_date": d, "variety": "IF", "variety_name": "沪深300股指期货",
            "spot_code": "000300", "contract": "IF2612",
            "long_oi": 34229, "long_oi_chg": -18744,
            "short_oi": 36788, "short_oi_chg": -20062, "net_position": -2559,
            "futures_settle": 3993.4, "spot_close": 3992.542,
            "spot_change": -2.661, "basis": -0.858,
        }]), "t")
        for table in ("exchange", "a_share_mc", "margin", "snapshot", "breadth",
                      "congestion", "risk_premium", "bond_yield", "index_futures"):
            r = client.get(f"/api/trade/raw?table={table}")
            assert r.status_code == 200, table
            assert r.json()["total"] >= 1, table
            assert r.json()["rows"], table
        mc_view = client.get("/api/data/trade?code=a_share_mc").json()["rows"][0]
        assert mc_view["A股总市值(万亿)"] == 100.0
        # /api/trade/raw 是接口监控原始视图，保留英文键；
        # 中文列名 + 「人→万名」换算只作用于数据采集页用的 /api/data/trade。
        raw_margin = client.get("/api/trade/raw?table=margin").json()["rows"][0]
        assert raw_margin["debt_investors"] == 1966531
        assert raw_margin["active_investors"] == 540230
        view_margin = client.get("/api/data/trade?code=margin").json()["rows"][0]
        # 两融表按东财「融资融券账户统计」口径：列名与单位逐列对齐，
        # 金额直接给亿元原值（不再除 1e4 标成万亿），投资者数量区分万名与家数
        assert view_margin["有融资融券负债的投资者数量(万名)"] == 196.65
        assert view_margin["参与交易的投资者数量(万名)"] == 54.02
        assert "有负债投资者数(人)" not in view_margin
        assert "参与交易投资者数(人)" not in view_margin
        assert "融资余额(万亿)" not in view_margin
        margin_balance = view_margin["融资余额(亿)"]
        assert 1000 < margin_balance < 100000        # 亿元量级，不是 2.x 万亿
        assert "证券公司数量(家)" in view_margin and "营业部数量(家)" in view_margin
        assert "个人投资者数量(万名)" in view_margin and "机构投资者数量(家)" in view_margin
        assert "担保物总价值(亿)" in view_margin and "平均维持担保比例" in view_margin
        # 列顺序按东财页面：日期打头，12 个指标列在溯源列之前
        keys = list(view_margin)
        assert keys[0] == "日期"
        assert keys.index("平均维持担保比例") < keys.index("数据来源")
        breadth = client.get("/api/trade/raw?table=breadth").json()["rows"][0]
        assert breadth["up_count"] == 3000
        cong = client.get("/api/trade/raw?table=congestion").json()["rows"][0]
        assert cong["concentration5"] == 47.64
        risk = client.get("/api/trade/raw?table=risk_premium").json()["rows"][0]
        assert risk["risk_premium"] == 5.8757
        bond = client.get("/api/trade/raw?table=bond_yield").json()["rows"][0]
        assert bond["cn_10y"] == 1.5626
        assert bond["us_30y"] == 5.41
        # 采集数据页的中文表头：8 个期限全部映射，单位标注 %
        view_bond = client.get("/api/data/trade?code=bond_yield").json()["rows"][0]
        assert view_bond["中国国债收益率1年(%)"] == 1.1713
        assert view_bond["中国国债收益率5年(%)"] == 1.3075
        assert view_bond["中国国债收益率10年(%)"] == 1.5626
        assert view_bond["中国国债收益率30年(%)"] == 2.0471
        assert view_bond["美国国债收益率1年(%)"] == 4.7003
        assert view_bond["美国国债收益率5年(%)"] == 4.89
        assert view_bond["美国国债收益率10年(%)"] == 5.06
        assert view_bond["美国国债收益率30年(%)"] == 5.41
        for col in ("cn_1y", "us_10y"):
            assert col not in view_bond
        # 股指期货持仓与基差：原始接口保留英文键，预览页映射中文列名并剔除 run_id
        fut = client.get("/api/trade/raw?table=index_futures").json()["rows"][0]
        assert fut["variety"] == "IF" and fut["contract"] == "IF2612"
        assert fut["long_oi"] == 34229 and fut["net_position"] == -2559
        assert fut["basis"] == pytest.approx(-0.858)
        view_fut = client.get("/api/data/trade?code=index_futures").json()["rows"][0]
        assert view_fut["品种"] == "IF"
        assert view_fut["主力合约"] == "IF2612"
        assert view_fut["多单量(手)"] == 34229
        assert view_fut["多单增减(手)"] == -18744
        assert view_fut["空单量(手)"] == 36788
        assert view_fut["空单增减(手)"] == -20062
        assert view_fut["净仓位(手)"] == -2559
        assert view_fut["期指结算价(点)"] == pytest.approx(3993.4)
        assert view_fut["基准指数(点)"] == pytest.approx(3992.542)
        assert view_fut["指数涨跌(点)"] == pytest.approx(-2.661)
        assert view_fut["基差(点)"] == pytest.approx(-0.858)
        assert "variety" not in view_fut and "run_id" not in view_fut

    def test_index_futures_preview_variety_filter(self, client, db_path):
        """数据预览·股指期货：品种筛选缺省/空=全部，大小写不敏感，不影响其他表。"""
        import pandas as pd
        d = "2026-11-24"
        rows = []
        for code, name, spot in (("IF", "沪深300股指期货", "000300"),
                                 ("IH", "上证50股指期货", "000016")):
            rows.append({
                "trade_date": d, "variety": code, "variety_name": name,
                "spot_code": spot, "contract": f"{code}2612",
                "long_oi": 100, "long_oi_chg": 1, "short_oi": 120, "short_oi_chg": 2,
                "net_position": -20, "futures_settle": 4000.0,
                "spot_close": 4010.0, "spot_change": 1.0, "basis": 10.0,
            })
        storage.upsert_trade_index_futures(db_path, pd.DataFrame(rows), "t")
        base = f"/api/data/trade?code=index_futures&start={d}&end={d}"
        all_rows = client.get(base).json()
        assert all_rows["total"] == 2
        assert {r["品种"] for r in all_rows["rows"]} == {"IF", "IH"}
        blank = client.get(base + "&variety=").json()
        assert blank["total"] == 2 and blank["rows"] == all_rows["rows"]

        only_if = client.get(base + "&variety=IF").json()
        assert only_if["total"] == 1
        assert only_if["rows"][0]["品种"] == "IF"
        assert only_if["rows"][0]["主力合约"] == "IF2612"
        assert only_if["rows"][0]["净仓位(手)"] == -20
        # 大小写不敏感
        lower = client.get("/api/data/trade?code=index_futures&variety=ih").json()
        assert lower["total"] == 1 and lower["rows"][0]["品种"] == "IH"
        # 无匹配品种返回空集
        none = client.get(base + "&variety=IM").json()
        assert none["total"] == 0 and none["rows"] == []
        # 其他交易表忽略 variety 参数
        storage.upsert_trade_breadth(db_path, pd.DataFrame([
            {"trade_date": d, "up_count": 1, "down_count": 2, "flat_count": 3}
        ]), "t")
        other = client.get(f"/api/data/trade?code=breadth&variety=IF&start={d}&end={d}").json()
        assert other["total"] == 1 and other["rows"][0]["上涨家数"] == 1

    def test_invalid_table_rejected(self, client):
        r = client.get("/api/trade/raw?table=not_a_table")
        assert r.status_code == 400


class TestTradeDataPreview:
    """采集数据·日交易 Tab：中文字段表头、隐藏 run_id；首页静态资源版本号注入。"""

    def test_chinese_headers_and_no_run_id(self, client, db_path):
        import pandas as pd
        d = "2026-11-24"
        storage.upsert_trade_breadth(db_path, pd.DataFrame([
            {"trade_date": d, "up_count": 3000, "down_count": 2000, "flat_count": 100}
        ]), "run_should_not_leak")
        data = client.get(
            f"/api/data/trade?code=breadth&start={d}&end={d}"
        ).json()
        assert data["total"] >= 1
        row = data["rows"][0]
        assert row["交易日期"] == d
        assert row["上涨家数"] == 3000
        assert row["下跌家数"] == 2000
        assert row["平盘家数"] == 100
        assert "run_id" not in row
        assert "trade_date" not in row
        assert "业务键" in row

    def test_high_low_daily_preview_all_windows(self, client, db_path):
        """数据预览·20/60/120日新高新低：按天一行，六项家数中文字段齐全且顺序 20→60→120。"""
        import pandas as pd
        d = "2026-12-25"
        rows = [
            {"trade_date": d, "new_high_cnt": 205, "new_low_cnt": 2509,
             "new_high60_cnt": 330, "new_low60_cnt": 1400,
             "new_high120_cnt": 280, "new_low120_cnt": 900,
             "source": "乐咕乐股·新高新低统计", "collected_at": "2026-12-26 18:00:00"},
            {"trade_date": "2026-12-24", "new_high_cnt": 407, "new_low_cnt": 890,
             "new_high60_cnt": 500, "new_low60_cnt": 600,
             "new_high120_cnt": 450, "new_low120_cnt": 400,
             "source": "乐咕乐股·新高新低统计", "collected_at": "2026-12-26 18:00:00"},
        ]
        storage.upsert_trade_high_low(db_path, pd.DataFrame(rows), "r")
        raw = client.get(f"/api/trade/raw?table=high_low&start={d}&end={d}").json()
        assert raw["total"] == 1
        raw_row = raw["rows"][0]
        assert raw_row["new_high_cnt"] == 205 and raw_row["new_low_cnt"] == 2509
        assert raw_row["new_high60_cnt"] == 330 and raw_row["new_low60_cnt"] == 1400
        assert raw_row["new_high120_cnt"] == 280 and raw_row["new_low120_cnt"] == 900
        view = client.get("/api/data/trade?code=high_low&start=2026-12-24&end=2026-12-25&order=desc").json()
        assert view["total"] == 2
        first = view["rows"][0]
        assert first["交易日期"] == d
        assert (first["20日新高家数"], first["20日新低家数"]) == (205, 2509)
        assert (first["60日新高家数"], first["60日新低家数"]) == (330, 1400)
        assert (first["120日新高家数"], first["120日新低家数"]) == (280, 900)
        keys = list(first)
        assert keys.index("20日新低家数") < keys.index("60日新高家数") < keys.index("120日新高家数")
        assert keys.index("120日新低家数") < keys.index("数据来源") < keys.index("采集时间")
        assert "run_id" not in first

    def test_import_hs300_dd_rows_and_validation(self, client, db_path):
        rows = [
            {"trade_date": "2026-12-28", "dd50_ratio": 6.35, "dd50_count": 19,
             "valid_count": 299, "hs300_close": 3899.96,
             "source": "本地数据导入", "collected_at": "2026-12-29 09:00:00"},
            {"trade_date": "2026-12-29", "dd50_ratio": 5.69, "dd50_count": 17,
             "valid_count": 299, "hs300_close": 3912.01,
             "source": "本地数据导入", "collected_at": "2026-12-29 09:00:00"},
        ]
        resp = client.post("/api/import/hs300_dd", json={"rows": rows})
        assert resp.status_code == 200
        data = resp.json()
        assert data["upserted"] == 2 and data["skipped"] == 0
        view = client.get(
            "/api/data/trade?code=hs300_dd&start=2026-12-28&end=2026-12-29&order=desc").json()
        assert view["total"] == 2 and view["rows"][0]["回撤超50%占比(%)"] == 5.69
        again = client.post("/api/import/hs300_dd", json={"rows": [{
            **rows[1], "dd50_count": 18, "dd50_ratio": 6.02}]})
        assert again.json()["upserted"] == 1
        assert client.post("/api/import/hs300_dd", json={"rows": []}).status_code == 400
        mixed = client.post("/api/import/hs300_dd", json={"rows": [
            {"trade_date": "2026-12-27", "dd50_ratio": 120},
            {"trade_date": "2026-12-26", "valid_count": -1},
            {"trade_date": "2026-12-25", "dd50_ratio": 7.02, "dd50_count": 21,
             "valid_count": 299, "hs300_close": 4543.18},
        ]})
        assert mixed.status_code == 200
        body = mixed.json()
        assert body["upserted"] == 1 and body["skipped"] == 2
        errs = " ".join(x["error"] for x in body["invalid"])
        assert "dd50_ratio" in errs and "valid_count" in errs

    def test_ma_stats_daily_preview_one_decimal(self, client, db_path):
        """数据预览·5/20/60日均线统计：按天一行、一位小数、中文列顺序 交易日期→5→20→60→来源→采集时间。"""
        import pandas as pd
        d = "2026-12-25"
        rows = [
            {"trade_date": d, "ma5_above_pct": 13.1, "ma20_above_pct": 25.8,
             "ma60_above_pct": 14.4,
             "ma5_above_cnt": 5070, "ma20_above_cnt": 5002, "ma60_above_cnt": 4821,
             "active_stock_cnt": 5077, "constituent_stock_cnt": 5224,
             "source": "全A快照自算·5/20/60日均线上方占比（腾讯前复权日K）",
             "collected_at": "2026-12-26 18:00:00"},
            {"trade_date": "2026-12-24", "ma5_above_pct": 12.0, "ma20_above_pct": 20.0,
             "ma60_above_pct": 11.0, "source": "乐咕乐股·5/20/60日均线统计",
             "collected_at": "2026-12-26 18:00:00"},
        ]
        storage.upsert_trade_ma_statistics(db_path, pd.DataFrame(rows), "r")
        raw = client.get(f"/api/trade/raw?table=ma_stats&start={d}&end={d}").json()
        assert raw["total"] == 1
        assert raw["rows"][0]["ma5_above_pct"] == 13.1
        assert raw["rows"][0]["active_stock_cnt"] == 5077
        view = client.get(
            "/api/data/trade?code=ma_stats&start=2026-12-24&end=2026-12-25&order=desc").json()
        assert view["total"] == 2
        first = view["rows"][0]
        assert first["交易日期"] == d
        assert first["5日均线上方占比(%)"] == 13.1
        assert first["20日均线上方占比(%)"] == 25.8
        assert first["60日均线上方占比(%)"] == 14.4
        assert first["5日均线上方家数(家)"] == 5070
        assert first["20日均线上方家数(家)"] == 5002
        assert first["60日均线上方家数(家)"] == 4821
        assert first["当日参与统计股票数(只)"] == 5077
        assert first["自算成分股总数(只)"] == 5224
        second = view["rows"][1]
        for col in ("5日均线上方家数(家)", "20日均线上方家数(家)", "60日均线上方家数(家)",
                    "当日参与统计股票数(只)", "自算成分股总数(只)"):
            assert second[col] is None
        keys = list(first)
        assert keys.index("5日均线上方占比(%)") < keys.index("20日均线上方占比(%)") < keys.index("60日均线上方占比(%)")
        assert keys.index("60日均线上方占比(%)") < keys.index("5日均线上方家数(家)")
        assert keys.index("5日均线上方家数(家)") < keys.index("20日均线上方家数(家)") < keys.index("60日均线上方家数(家)")
        assert keys.index("60日均线上方家数(家)") < keys.index("当日参与统计股票数(只)") < keys.index("自算成分股总数(只)")
        assert keys.index("自算成分股总数(只)") < keys.index("数据来源") < keys.index("采集时间")
        assert "run_id" not in first

    def test_hs300_dd_daily_preview_two_decimal(self, client, db_path):
        """数据预览·沪深300回撤超50%占比：按天一行、两位小数、中文列顺序。"""
        import pandas as pd
        d = "2026-12-29"
        rows = [
            {"trade_date": d, "dd50_ratio": 5.69, "dd50_count": 17,
             "valid_count": 299, "hs300_close": 3912.01,
             "source": "沪深300成分自算·回撤超50%占比（腾讯前复权日K）",
             "collected_at": "2026-12-29 18:00:00"},
            {"trade_date": "2026-12-28", "dd50_ratio": 6.35, "dd50_count": 19,
             "valid_count": 299, "hs300_close": 3899.96,
             "source": "乐咕乐股·沪深300回撤超50%占比(get-drawdown-breadth)",
             "collected_at": "2026-12-28 18:00:00"},
        ]
        storage.upsert_trade_hs300_drawdown(db_path, pd.DataFrame(rows), "r")
        raw = client.get(f"/api/trade/raw?table=hs300_dd&start={d}&end={d}").json()
        assert raw["total"] == 1 and raw["rows"][0]["dd50_ratio"] == 5.69
        view = client.get(
            "/api/data/trade?code=hs300_dd&start=2026-12-28&end=2026-12-29&order=desc").json()
        assert view["total"] == 2
        first = view["rows"][0]
        assert first["交易日期"] == d
        assert first["回撤超50%占比(%)"] == 5.69
        assert first["回撤超50%只数(家)"] == 17
        assert first["有效样本数(只)"] == 299
        assert first["沪深300收盘(点)"] == 3912.01
        keys = list(first)
        assert keys.index("回撤超50%占比(%)") < keys.index("回撤超50%只数(家)")
        assert keys.index("回撤超50%只数(家)") < keys.index("有效样本数(只)")
        assert keys.index("有效样本数(只)") < keys.index("沪深300收盘(点)")
        assert keys.index("沪深300收盘(点)") < keys.index("数据来源")
        assert "run_id" not in first

    def test_chinese_date_sortable(self, client, db_path):
        import pandas as pd
        for d in ("2026-11-20", "2026-11-24"):
            storage.upsert_trade_breadth(db_path, pd.DataFrame([
                {"trade_date": d, "up_count": 1}
            ]), "t")
        desc = client.get("/api/data/trade?code=breadth&order=desc").json()["rows"]
        asc = client.get("/api/data/trade?code=breadth&order=asc").json()["rows"]
        assert desc[0]["交易日期"] > desc[-1]["交易日期"]
        assert asc[0]["交易日期"] < asc[-1]["交易日期"]

    def test_amount_fields_in_trillion_two_decimals(self, client, db_path):
        """金额字段统一换算为万亿、两位小数；非金额字段保持原样。"""
        import pandas as pd
        d = "2026-11-24"
        # 亿元 ÷ 1e4 → 万亿；元 ÷ 1e12 → 万亿
        storage.upsert_trade_exchange(db_path, pd.DataFrame([{
            "trade_date": d,
            "sse_amount": 7745.44,        # 亿元 → 0.77 万亿
            "sse_float_mv": 560511.01,    # 亿元 → 56.05 万亿
            "szse_amount": 883979787524.54,  # 元 → 0.88 万亿
        }]), "t")
        row = client.get(f"/api/data/trade?code=exchange&start={d}&end={d}").json()["rows"][0]
        assert row["沪市成交额(万亿)"] == 0.77
        assert row["沪市流通市值(万亿)"] == 56.05
        assert row["深市成交额(万亿)"] == 0.88
        assert "沪市成交额(亿元)" not in row
        assert "run_id" not in row

    def test_snapshot_amount_in_million(self, client, db_path):
        """全A个股快照成交额用百万：元 ÷ 1e6，保留两位小数。"""
        import pandas as pd
        d = "2026-11-24"
        storage.upsert_trade_snapshot(db_path, pd.DataFrame([{
            "trade_date": d, "code": "000001", "name": "平安银行",
            "amount": 1511830.0,  # 元 → 1.51 百万
        }]), "t")
        row = client.get(f"/api/data/trade?code=snapshot&start={d}&end={d}").json()["rows"][0]
        assert row["成交额(百万)"] == 1.51
        assert "成交额(万亿)" not in row
        assert "成交额(亿)" not in row

    def test_non_amount_fields_unchanged(self, client, db_path):
        """成交量(手)、家数等非金额字段不做万亿换算。"""
        import pandas as pd
        d = "2026-11-24"
        storage.upsert_trade_exchange(db_path, pd.DataFrame([{
            "trade_date": d, "sse_volume": 496.59,
        }]), "t")
        row = client.get(f"/api/data/trade?code=exchange&start={d}&end={d}").json()["rows"][0]
        assert row["沪市成交量(手)"] == 496.59

    def test_index_injects_asset_versions(self, client, base):
        static = base / "static"
        (static / "js").mkdir(parents=True, exist_ok=True)
        (static / "index.html").write_text(
            '<link rel="stylesheet" href="/static/style.css">'
            '<script src="/static/js/00-state.js"></script>',
            encoding="utf-8",
        )
        (static / "style.css").write_text("body{}", encoding="utf-8")
        (static / "js" / "00-state.js").write_text("//js", encoding="utf-8")
        resp = client.get("/")
        assert resp.status_code == 200
        assert "/static/style.css?v=" in resp.text
        assert "/static/js/00-state.js?v=" in resp.text
        assert resp.headers["cache-control"] == "no-store"


class TestLiveLogs:
    def test_file_persist_rotate_and_resume(self, tmp_path, monkeypatch):
        """实时日志落文件：超阈值滚动、只留最近行、重启后续接序号。"""
        import itertools
        import json
        import logging
        from collections import deque
        from fastapi.testclient import TestClient

        log_file = tmp_path / "live_monitor.log"
        monkeypatch.setattr(state, "LIVE_LOG_FILE", log_file)
        monkeypatch.setattr(state, "LIVE_LOG_MAX_BYTES", 1200)
        monkeypatch.setattr(state, "LIVE_LOG_LIMIT", 20)
        monkeypatch.setattr(state, "_live_logs", deque(maxlen=20))
        monkeypatch.setattr(state, "_live_seq", itertools.count(1))
        monkeypatch.setattr(state, "_live_loaded", False)

        lg = logging.getLogger("test.live.log")
        lg.setLevel(logging.INFO)
        for i in range(30):
            lg.info("line-%02d", i)

        assert log_file.exists()
        lines = [ln for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert 0 < len(lines) <= 20
        assert "line-29" in lines[-1]
        entries = [json.loads(ln) for ln in lines]
        assert entries[-1]["seq"] >= 30
        assert log_file.stat().st_size <= 1200

        # 模拟服务重启：清空内存缓冲后从文件恢复
        monkeypatch.setattr(state, "_live_logs", deque(maxlen=20))
        monkeypatch.setattr(state, "_live_loaded", False)
        with TestClient(asgi_app) as c:
            res = c.get("/api/live-logs?after=0").json()
        assert res["limit"] == 20
        assert res["logs"][-1]["message"] == "line-29"

    def test_file_rolls_by_line_count(self, tmp_path, monkeypatch):
        """即使远未到 15M，行数超过 10000 上限也必须滚动清理。"""
        import itertools
        import logging
        from collections import deque

        log_file = tmp_path / "live_monitor.log"
        monkeypatch.setattr(state, "LIVE_LOG_FILE", log_file)
        monkeypatch.setattr(state, "LIVE_LOG_MAX_BYTES", 10 * 1024 * 1024)
        monkeypatch.setattr(state, "LIVE_LOG_LIMIT", 20)
        monkeypatch.setattr(state, "_live_logs", deque(maxlen=20))
        monkeypatch.setattr(state, "_live_seq", itertools.count(1))
        monkeypatch.setattr(state, "_live_loaded", False)
        monkeypatch.setattr(state, "_live_file_lines", 0)

        lg = logging.getLogger("test.live.lines")
        lg.setLevel(logging.INFO)
        for i in range(30):
            lg.info("row-%02d", i)

        lines = [ln for ln in log_file.read_text(encoding="utf-8").splitlines() if ln.strip()]
        assert len(lines) == 20
        assert "row-29" in lines[-1]


class TestPerfRectification:
    """性能整改回归：分页、分片与 HEAD 探针。"""

    def test_trade_data_paginated_by_default(self, client, db_path):
        import pandas as pd
        import market_data.storage as storage
        storage.upsert_trade(db_path, pd.DataFrame([
            {"trade_date": f"2026-11-0{i+1}", "total_amount": 100.0 + i} for i in range(5)
        ]), "t")
        first = client.get("/api/trade/data", params={"page_size": 2}).json()
        assert first["total"] == 5 and first["page"] == 1 and first["page_size"] == 2
        assert first["pages"] == 3 and len(first["rows"]) == 2

        last = client.get("/api/trade/data", params={"page": 3, "page_size": 2}).json()
        assert last["page"] == 3 and len(last["rows"]) == 1

        full = client.get("/api/trade/data", params={"all": 1}).json()
        assert full["all"] is True and len(full["rows"]) == 5

    def test_trade_data_page_out_of_range_clamped(self, client):
        r = client.get("/api/trade/data", params={"page": 999, "page_size": 50}).json()
        assert r["page"] == r["pages"]

    def test_monitor_report_defaults_to_overview_only(self, client):
        body = client.get("/api/monitor/report").json()
        assert set(body) == {"运行总览"}

    def test_monitor_report_section_slices(self, client):
        body = client.get("/api/monitor/report", params={"section": "detail"}).json()
        assert set(body) == {"调用明细"}
        multi = client.get("/api/monitor/report", params={"section": "overview,failures"}).json()
        assert set(multi) == {"运行总览", "失败明细"}

    def test_head_returns_same_status_as_get(self, client):
        """HEAD 探针不能被 405 挡住（部分可用性监控只发 HEAD）。"""
        for path in ("/api/health", "/api/status"):
            head = client.head(path)
            assert head.status_code == 200, path
            assert head.content == b""


class TestTradeMarketCapApi:
    """数据处理·交易计算页「A股总市值（沪深）」日期明细接口与交易计算生成表。"""

    def test_mktcap_list_and_units(self, client, db_path):
        import pandas as pd
        storage.upsert_trade_a_share_mc(db_path, pd.DataFrame([
            {"trade_date": "2026-12-22", "sse_total_mv": 631535.17,
             "szse_total_mv": 35918072752474.43, "a_share_mc": 990715.8975,
             "source": "exchange", "collected_at": "t"},
            {"trade_date": "2026-12-25", "sse_total_mv": 623373.42,
             "szse_total_mv": 34707885752963.27, "a_share_mc": 970452.2775,
             "source": "exchange", "collected_at": "t"},
        ]), "r1")
        data = client.get("/api/data/mktcap").json()
        assert data["total"] == 2
        assert data["columns"] == ["交易日期", "沪市总市值(万亿)", "深市总市值(万亿)", "A股总市值(万亿)"]
        first = data["rows"][0]
        assert first["交易日期"] == "2026-12-25"
        assert first["沪市总市值(万亿)"] == pytest.approx(62.34)
        assert first["深市总市值(万亿)"] == pytest.approx(34.71)
        assert first["A股总市值(万亿)"] == pytest.approx(97.05)
        asc = client.get("/api/data/mktcap", params={"order": "asc", "page_size": 1}).json()
        assert asc["total"] == 2 and asc["pages"] == 2
        assert asc["rows"][0]["交易日期"] == "2026-12-22"
        ranged = client.get("/api/data/mktcap", params={"start": "2026-12-23", "end": "2026-12-25"}).json()
        assert ranged["total"] == 1 and ranged["rows"][0]["交易日期"] == "2026-12-25"

    def test_trade_recompute_generates_a_share_mc_from_exchange(self, client, db_path):
        import pandas as pd
        storage.upsert_trade_exchange(db_path, pd.DataFrame([
            {"trade_date": "2026-12-22", "sse_amount": 5000.0, "szse_amount": 6e11,
             "sse_total_mv": 631535.17, "szse_total_mv": 35918072752474.43,
             "source": "exchange", "collected_at": "2026-12-22 18:00:00"},
        ]), "r1")
        r = client.post("/api/trade/recompute", json={"trade_date": "2026-12-22"})
        assert r.status_code == 200
        got = storage.read_trade_raw(db_path, "a_share_mc")
        assert len(got) == 1
        row = got.iloc[0]
        assert str(row["trade_date"]) == "2026-12-22"
        assert row["a_share_mc"] == pytest.approx(990715.90, abs=0.01)
        # 重算接口当日返回的列表也可见
        data = client.get("/api/data/mktcap").json()
        assert data["total"] == 1
        assert data["rows"][0]["A股总市值(万亿)"] == pytest.approx(99.07)


def test_import_risk_premium_rows_and_validation(client, db_path):
    """导入 PE/PB 序列：幂等 upsert、百分位重算、非法行跳过、预览可见。"""
    rows = [
        {"trade_date": "2026-12-28", "series_code": "pe_wind_a", "risk_premium": 18.5,
         "close": 5200.0, "source": "本地数据导入", "collected_at": "2026-12-29 09:00:00"},
        {"trade_date": "2026-12-29", "series_code": "pe_wind_a", "risk_premium": 18.6,
         "close": 5250.0, "source": "本地数据导入", "collected_at": "2026-12-29 09:00:00"},
        {"trade_date": "2026-12-28", "series_code": "pb_kc50", "risk_premium": 6.3,
         "close": 1300.0, "source": "本地数据导入", "collected_at": "2026-12-29 09:00:00"},
    ]
    resp = client.post("/api/import/risk_premium", json={"rows": rows})
    assert resp.status_code == 200
    data = resp.json()
    assert data["upserted"] == 3 and data["skipped"] == 0
    assert data["percentile_rows"] == 3
    pe = client.get("/api/data/trade?code=index_pe&start=2026-12-28&end=2026-12-29&order=desc").json()
    assert pe["total"] == 2
    assert pe["rows"][0]["万得全APE(倍)"] == 18.6
    pb = client.get("/api/data/trade?code=index_pb&start=2026-12-28&end=2026-12-29&order=desc").json()
    assert pb["rows"][0]["科创50PB(倍)"] == 6.3
    # 幂等：同键再导入覆盖值，不新增行
    again = client.post("/api/import/risk_premium", json={"rows": [{
        **rows[2], "risk_premium": 6.4}]})
    assert again.json()["upserted"] == 1
    raw = client.get("/api/trade/raw?table=risk_premium&limit=100").json()
    assert raw["total"] == 3
    pct = storage.read_trade_premium_percentile(db_path)
    assert set(pct["series_code"]) == {"pe_wind_a", "pb_kc50"}
    # 混合非法行：未知序列、非数字值、非法日期 → 跳过并返回原因
    mixed = client.post("/api/import/risk_premium", json={"rows": [
        {"trade_date": "2026-12-27", "series_code": "pe_bad", "risk_premium": 1.0},
        {"trade_date": "2026-12-26", "series_code": "pb_kc50", "risk_premium": "abc"},
        {"trade_date": "2026-13-01", "series_code": "pb_kc50", "risk_premium": 1.0},
        {"trade_date": "2026-12-25", "series_code": "pb_hs300", "risk_premium": 1.3,
         "close": 3900.0},
    ]})
    assert mixed.status_code == 200
    body = mixed.json()
    assert body["upserted"] == 1 and body["skipped"] == 3
    errs = " ".join(x["error"] for x in body["invalid"])
    assert "未知序列代码" in errs and "risk_premium" in errs and "交易日期无效" in errs
    assert client.post("/api/import/risk_premium", json={"rows": []}).status_code == 400
    assert client.post("/api/import/risk_premium", json={}).status_code == 400


def test_import_index_roe_rows_and_validation(client, db_path):
    """导入指数 ROE：校验内码/日期/数值、幂等 upsert、预览可见。"""
    rows = [
        {"trade_date": "2026-12-28", "index_code": "kczz", "index_name": "科创综指",
         "roe_ttm": 5.25, "source": "本地数据导入", "collected_at": "2026-12-29 09:00:00"},
        {"trade_date": "2026-12-28", "index_code": "sh", "roe_ttm": 8.6,
         "source": "本地数据导入", "collected_at": "2026-12-29 09:00:00"},
    ]
    resp = client.post("/api/import/index_roe", json={"rows": rows})
    assert resp.status_code == 200
    data = resp.json()
    assert data["upserted"] == 2 and data["skipped"] == 0
    raw = client.get("/api/trade/raw?table=index_roe&start=2026-12-28&end=2026-12-28").json()
    assert raw["total"] == 2
    by_code = {r["index_code"]: r for r in raw["rows"]}
    assert by_code["kczz"]["roe_ttm"] == pytest.approx(5.25)
    assert by_code["sh"]["index_name"] == "上证指数"
    # 日交易预览：按交易日透视宽表（一行一交易日，11 列指数 ROE）
    preview = client.get("/api/data/trade?code=index_roe&start=2026-12-28&end=2026-12-28").json()
    assert preview["total"] == 1
    assert preview["columns"][:3] == ["交易日期", "上证指数ROE(%)", "沪深300ROE(%)"]
    assert len(preview["columns"]) == 14
    prow = preview["rows"][0]
    assert prow["交易日期"] == "2026-12-28"
    assert prow["上证指数ROE(%)"] == pytest.approx(8.6)
    assert prow["科创综指ROE(%)"] == pytest.approx(5.25)
    assert prow["标普500ROE(%)"] is None
    # 幂等覆盖
    again = client.post("/api/import/index_roe", json={"rows": [{
        "trade_date": "2026-12-28", "index_code": "kczz", "roe_ttm": 5.3}]})
    assert again.json()["upserted"] == 1
    pct = storage.read_trade_premium_percentile(db_path)
    assert pct.empty  # ROE 不进溢价百分位表
    # 混合非法行：wind_a 不在 ROE 指数清单、roe_ttm 非数字、非法日期
    mixed = client.post("/api/import/index_roe", json={"rows": [
        {"trade_date": "2026-12-27", "index_code": "wind_a", "roe_ttm": 7.0},
        {"trade_date": "2026-12-26", "index_code": "sh", "roe_ttm": "n/a"},
        {"trade_date": "2026-12-25", "index_code": "zz1000", "roe_ttm": 6.0},
    ]})
    assert mixed.status_code == 200
    body = mixed.json()
    assert body["upserted"] == 1 and body["skipped"] == 2
    errs = " ".join(x["error"] for x in body["invalid"])
    assert "未知指数内码" in errs and "roe_ttm" in errs
    assert client.post("/api/import/index_roe", json={"rows": []}).status_code == 400
    assert client.post("/api/import/index_roe", json={}).status_code == 400
