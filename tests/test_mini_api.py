"""小程序轻量接口测试：口径一致、体积可控、404 正确。"""
import json

import pytest

import mini_api


@pytest.fixture
def client():
    from web_app import app
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        yield c


def _body(resp):
    assert resp.status_code == 200, resp.text
    assert resp.headers["content-type"].startswith("application/json")
    return json.loads(resp.text)


class TestMiniApiPure:
    """裁剪函数本身（无需服务）。"""

    @pytest.fixture
    def dash(self):
        return {
            "generated_at": "2026-11-30 20:00:00",
            "etf_period": "day",
            "months": 12,
            "macro": {"charts": [{"id": "gdp_trade", "title": "GDP",
                                  "note": "n", "series": [{"data": [["2025-01-01", 1.0]]}]}]},
            "etf": {"charts": [{"id": "etf_huijin", "title": "汇金", "note": "nn",
                                "dim": "huijin", "series": [
                                    {"name": "份额变化", "data": [["2025-01-01", 2.0]]}]}]},
            "trade": {"charts": []},
            "valuation": {"summary": {"date": "2026-11-27", "risk_premium": 5.67},
                          "total_days": 4601,
                          "charts": [{"id": "val_fed_band", "title": "风险溢价",
                                      "series": [{"name": "rp", "data": [
                                          ["2020-01-01", 3.0]]}]}]},
            "macro_us": {"charts": []},
        }

    def test_meta_has_five_groups_and_thirty_three_charts(self, dash):
        out = mini_api.meta(dash)
        assert len(out["groups"]) == 5
        assert out["total"] == 3
        for group in out["groups"]:
            for chart in group["charts"]:
                assert "series" not in chart
                assert "spark" in chart

    def test_chart_returns_full_series_with_group(self, dash):
        out = mini_api.chart(dash, "etf_huijin")
        assert out["group"] == "etf"
        assert out["series"][0]["data"][0][1] == 2.0

    def test_chart_unknown_returns_none(self, dash):
        assert mini_api.chart(dash, "nope") is None

    def test_valuation_drops_full_history(self, dash):
        out = mini_api.valuation(dash)
        assert out["summary"]["risk_premium"] == 5.67
        assert out["total_days"] == 4601
        assert len(out["charts"][0]["series"][0]["data"]) <= 200

    def test_summary_uses_status_fields(self, dash):
        out = mini_api.summary({"etf_rows": 100, "etf_codes": 34,
                                "last_trade_date": "2026-11-27"}, dash)
        assert out["etf_rows"] == 100
        assert out["etf_codes"] == 34
        assert out["last_trade_date"] == "2026-11-27"
        assert out["generated_at"] == "2026-11-30 20:00:00"


class TestMiniApiRoutes:
    @pytest.fixture(autouse=True)
    def warm(self, client):
        _body(client.get("/api/mini/meta"))

    def test_summary_small_and_correct(self, client):
        r = client.get("/api/mini/summary")
        body = _body(r)
        assert set(["etf_rows", "index_rows", "macro_rows", "trade_rows",
                    "last_trade_date"]).issubset(body)
        assert len(r.text.encode()) < 4096

    def test_meta_covers_all_charts_and_is_small(self, client):
        r = client.get("/api/mini/meta")
        body = _body(r)
        assert body["total"] == 33
        assert len(body["groups"]) == 5
        assert len(r.text.encode()) < 200 * 1024

    def test_meta_etf_period_week(self, client):
        body = _body(client.get("/api/mini/meta?etf_period=week"))
        assert body["etf_period"] == "week"

    def test_chart_detail_has_series(self, client):
        body = _body(client.get("/api/mini/chart/etf_huijin"))
        assert body["group"] == "etf"
        assert len(body["series"]) >= 1
        assert len(body["series"][0]["data"]) > 10

    def test_chart_unknown_is_404(self, client):
        assert client.get("/api/mini/chart/definitely-not-exist").status_code == 404

    def test_valuation_has_summary_no_full_history(self, client):
        body = _body(client.get("/api/mini/valuation"))
        assert "risk_premium" in body["summary"]
        assert body["total_days"] >= 4000
        for c in body["charts"]:
            for s in c["series"]:
                assert len(s["data"]) <= 200

    def test_web_and_mini_share_same_source(self, client):
        web = _body(client.get("/api/dashboard"))
        mini = _body(client.get("/api/mini/chart/etf_huijin"))
        web_chart = next(c for c in web["etf"]["charts"] if c["id"] == "etf_huijin")
        assert mini["series"][0]["data"] == web_chart["series"][0]["data"]
