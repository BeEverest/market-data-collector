"""安全防护在真实请求链路上的集成测试（中间件 → 限流 → 鉴权 → 接口）。

与 test_security.py 的分工：那边测纯函数；这里测「接进 FastAPI 之后是否真的生效」，
包括安全响应头是否下发、恶意请求是否被拦、限流是否返回 429 + Retry-After。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import storage
import web_app


@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    monkeypatch.setattr(web_app, "CONFIG_PATH", config_file)
    monkeypatch.setattr(web_app, "BASE_DIR", base)
    # 每个用例用全新的安全门面，避免上一个用例的限流/锁定状态串过来
    monkeypatch.setattr(web_app, "_SEC_GUARD", web_app.security.SecurityGuard(None))
    monkeypatch.setattr(web_app, "_SEC_CFG_STAMP", {"stamp": None})
    with TestClient(web_app.app) as c:
        yield c


def _set_security(monkeypatch, config, config_file, **overrides):
    """改临时 config 的 security 段并让门面重新加载。"""
    import json
    sec = dict(config.get("security") or {})
    sec.update(overrides)
    config["security"] = sec
    config_file.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    web_app._cfg_invalidate()
    monkeypatch.setattr(web_app, "_SEC_CFG_STAMP", {"stamp": None})


class TestSecurityHeaders:
    def test_api_response_has_security_headers(self, client):
        resp = client.get("/api/health")
        assert resp.status_code == 200
        assert resp.headers["x-content-type-options"] == "nosniff"
        assert resp.headers["x-frame-options"] == "SAMEORIGIN"
        assert "default-src" in resp.headers["content-security-policy"]

    def test_static_and_root_have_security_headers(self, client):
        # 测试夹具的临时 BASE_DIR 没有 static/index.html，故用静态资源验证
        # 「非 /api 路径同样补安全头」这条规则。
        resp = client.get("/static/app.js")
        assert resp.status_code == 200
        assert resp.headers["x-content-type-options"] == "nosniff"


class TestRequestBlocking:
    def test_scanner_user_agent_blocked(self, client):
        resp = client.get("/api/health", headers={"User-Agent": "sqlmap/1.7.2"})
        assert resp.status_code == 403

    def test_sql_injection_in_query_blocked(self, client):
        resp = client.get("/api/data/macro?x=1%20union%20select%20password")
        assert resp.status_code == 400

    def test_path_traversal_blocked(self, client):
        resp = client.get("/api/files?path=../../etc/passwd")
        assert resp.status_code == 400

    def test_normal_request_passes(self, client):
        resp = client.get("/api/health")
        assert resp.status_code == 200


class TestRateLimit:
    def test_returns_429_with_retry_after(self, client, monkeypatch, config, config_file):
        """把单 IP 限流调到极低，连续请求应触发 429 且带 Retry-After。"""
        _set_security(monkeypatch, config, config_file,
                      rate_limit={"ip_per_min": 60, "ip_burst": 3, "global_per_min": 0,
                                  "heavy_per_min": 0})
        codes = [client.get("/api/health").status_code for _ in range(8)]
        assert 429 in codes, f"未触发限流：{codes}"
        blocked = client.get("/api/health")
        assert blocked.status_code == 429
        assert "retry-after" in {k.lower() for k in blocked.headers}
        assert blocked.json()["detail"]

    def test_unlimited_when_zero(self, client, monkeypatch, config, config_file):
        """per_min=0 必须是「不限」，不能退化成永久拒绝（曾踩过的坑）。"""
        _set_security(monkeypatch, config, config_file,
                      rate_limit={"ip_per_min": 0, "ip_burst": 1, "global_per_min": 0,
                                  "heavy_per_min": 0})
        codes = [client.get("/api/health").status_code for _ in range(30)]
        assert set(codes) == {200}, f"限流关闭后仍被拦：{codes}"

    def test_static_not_limited(self, client, monkeypatch, config, config_file):
        _set_security(monkeypatch, config, config_file,
                      rate_limit={"ip_per_min": 60, "ip_burst": 1, "global_per_min": 0,
                                  "heavy_per_min": 0})
        for _ in range(5):
            assert client.get("/api/health").status_code in (200, 429)
        # 静态资源不受限流（一次页面加载几十个文件）
        resp = client.get("/static/app.js")
        assert resp.status_code == 200


class TestLoginGuard:
    def test_lockout_after_repeated_failures(self, client, monkeypatch, config, config_file):
        _set_security(monkeypatch, config, config_file,
                      rate_limit={"ip_per_min": 0, "ip_burst": 10,
                                  "global_per_min": 0, "heavy_per_min": 0},
                      login_guard={"max_failures": 3, "lock_seconds": 60,
                                   "window_seconds": 300})
        codes = []
        for _ in range(5):
            r = client.post("/api/auth/login",
                            json={"username": "admin", "password": "wrong-pass"})
            codes.append(r.status_code)
        assert 401 in codes and 429 in codes, f"防爆破未生效：{codes}"
        locked = client.post("/api/auth/login",
                             json={"username": "admin", "password": "admin123"})
        assert locked.status_code == 429
        assert "retry-after" in {k.lower() for k in locked.headers}

    def test_normal_login_works(self, client):
        r = client.post("/api/auth/login",
                        json={"username": "admin", "password": "admin123"})
        assert r.status_code == 200
        assert r.json().get("token")


class TestSecurityStatus:
    def test_status_endpoint(self, client):
        resp = client.get("/api/security/status")
        assert resp.status_code == 200
        data = resp.json()
        for key in ("enabled", "rate_limit", "login_guard", "limits",
                    "audit_counts", "dashboard_cache", "build_gate"):
            assert key in data
        assert data["enabled"] is True
        assert data["dashboard_cache"]["max_entries"] > 0

    def test_audit_counts_attack_attempts(self, client):
        client.get("/api/health", headers={"User-Agent": "sqlmap/1.7"})
        data = client.get("/api/security/status").json()
        assert data["audit_counts"].get("blocked_request", 0) >= 1
