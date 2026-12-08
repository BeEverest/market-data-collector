"""安全防护在真实请求链路上的集成测试（中间件 → 限流 → 鉴权 → 接口）。

与 test_security.py 的分工：那边测纯函数；这里测「接进 FastAPI 之后是否真的生效」，
包括安全响应头是否下发、恶意请求是否被拦、限流是否返回 429 + Retry-After。
"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import market_data.storage as storage
from market_data import app as asgi_app
from market_data.api import runtime, state
from market_data.security.guard import SecurityGuard


@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    # 每个用例用全新的安全门面，避免上一个用例的限流/锁定状态串过来
    monkeypatch.setattr(state, "_SEC_GUARD", SecurityGuard(None))
    monkeypatch.setattr(state, "_SEC_CFG_STAMP", {"stamp": None})
    with TestClient(asgi_app) as c:
        yield c


def _set_security(monkeypatch, config, config_file, **overrides):
    """改临时 config 的 security 段并让门面重新加载。"""
    import json
    sec = dict(config.get("security") or {})
    sec.update(overrides)
    config["security"] = sec
    config_file.write_text(json.dumps(config, ensure_ascii=False), encoding="utf-8")
    runtime._cfg_invalidate()
    monkeypatch.setattr(state, "_SEC_CFG_STAMP", {"stamp": None})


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
        resp = client.get("/static/js/01-core.js")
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
        resp = client.get("/static/js/01-core.js")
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
                    "audit_counts", "dashboard_snapshot"):
            assert key in data
        assert data["enabled"] is True
        # 看板快照状态：版本 / 条目数 / 构建耗时 / 失败次数（单飞闸门指标已随锁下线）
        assert data["dashboard_snapshot"]["entries"] >= 0

    def test_audit_counts_attack_attempts(self, client):
        client.get("/api/health", headers={"User-Agent": "sqlmap/1.7"})
        data = client.get("/api/security/status").json()
        assert data["audit_counts"].get("blocked_request", 0) >= 1


class TestForwardedForSpoofing:
    """伪造 X-Forwarded-For 不能绕过按 IP 限流（反代可信场景的核心安全属性）。"""

    def test_forged_xff_does_not_create_new_bucket(self, client, monkeypatch, config, config_file):
        """限流开启时，伪造头换不来新令牌桶：真实 IP 桶耗尽后照样 429。"""
        _set_security(monkeypatch, config, config_file,
                      trust_forwarded_for=True,
                      rate_limit={"global_per_min": 0, "ip_per_min": 1,
                                  "ip_burst": 2, "heavy_per_min": 0})
        seen = []
        for i in range(6):
            # 客户端伪造不同的最左侧值；反代在右侧追加真实来源 203.0.113.9。
            # 若实现取最左侧，每个伪造值都会拿到新桶 -> 永远不会 429。
            r = client.get("/api/catalog",
                           headers={"x-forwarded-for": f"8.8.8.{i}, 203.0.113.9"})
            seen.append(r.status_code)
        # 全部落在同一个真实 IP 桶上，突发额度 2 用完后必须 429
        assert 429 in seen, f"伪造 XFF 绕过了限流：{seen}"
        assert seen[-1] == 429, f"最后一个请求仍未被限流：{seen}"

    def test_trust_disabled_ignores_forged_header(self, client, monkeypatch, config, config_file):
        """关闭信任时，客户端伪造头完全无效，仍按 peer 计算。"""
        _set_security(monkeypatch, config, config_file,
                      trust_forwarded_for=False,
                      rate_limit={"global_per_min": 0, "ip_per_min": 1,
                                  "ip_burst": 2, "heavy_per_min": 0})
        seen = [client.get("/api/catalog",
                           headers={"x-forwarded-for": f"7.7.7.{i}"}).status_code
                for i in range(6)]
        assert seen[-1] == 429, f"伪造头绕过了限流：{seen}"
