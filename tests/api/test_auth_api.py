"""权限接口测试：未登录预览、登录会话、角色隔离与用户管理 CRUD。"""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

import market_data.security.accounts as auth
import market_data.storage as storage
from market_data.api import security, state
from market_data import app as asgi_app


@pytest.fixture
def client(base, config, config_file, db_path, monkeypatch):
    storage.init_schema(db_path)
    monkeypatch.setattr(state, "CONFIG_PATH", config_file)
    monkeypatch.setattr(state, "BASE_DIR", base)
    # conftest 默认关闭鉴权以兼容历史用例，本模块逐例打开
    monkeypatch.setattr(security, "_auth_enabled", lambda: True)
    auth.ensure_default_admin(db_path)
    with TestClient(asgi_app) as c:
        yield c


def _login(client, username="admin", password="admin123"):
    return client.post("/api/auth/login", json={"username": username, "password": password})


def _create_and_login(client, username, role):
    assert _login(client).status_code == 200
    r = client.post("/api/users", json={
        "username": username, "password": "pass123", "role": role, "display_name": username,
    })
    assert r.status_code == 200, r.text
    client.post("/api/auth/logout")
    assert _login(client, username, "pass123").status_code == 200


class TestPreview:
    def test_me_is_preview_without_session(self, client):
        me = client.get("/api/auth/me").json()
        assert me["role"] == "preview"
        assert me["modules"] == ["dashboard"]

    def test_dashboard_readable(self, client):
        assert client.get("/api/dashboard/macro").status_code == 200
        assert client.get("/api/status").status_code == 200

    def test_non_whitelisted_denied(self, client):
        assert client.get("/api/tasks").status_code == 401
        assert client.get("/api/users").status_code == 401
        assert client.get("/api/etf/config").status_code == 401

    def test_preview_cannot_write(self, client):
        assert client.post("/api/users", json={}).status_code == 401
        assert client.post("/api/collect", json={}).status_code == 401


class TestLogin:
    def test_wrong_password_401(self, client):
        assert _login(client, "admin", "wrong").status_code == 401

    def test_login_sets_session(self, client):
        r = _login(client)
        assert r.status_code == 200
        assert r.json()["user"]["role"] == "admin"
        assert client.get("/api/auth/me").json()["role"] == "admin"
        assert client.get("/api/tasks").status_code == 200

    def test_logout_reverts_to_preview(self, client):
        assert _login(client).status_code == 200
        assert client.post("/api/auth/logout").status_code == 200
        assert client.get("/api/auth/me").json()["role"] == "preview"
        assert client.get("/api/tasks").status_code == 401


class TestRoleIsolation:
    def test_normal_user(self, client):
        _create_and_login(client, "normal1", "normal")
        assert client.get("/api/etf/config").status_code == 200
        assert client.get("/api/dashboard/macro").status_code == 200
        assert client.get("/api/tasks").status_code == 403
        assert client.get("/api/users").status_code == 403

    def test_ops_user(self, client):
        _create_and_login(client, "ops1", "ops")
        assert client.get("/api/tasks").status_code == 200
        assert client.get("/api/monitor/report").status_code == 200
        assert client.get("/api/etf/config").status_code == 403
        assert client.post("/api/collect", json={}).status_code == 403
        assert client.get("/api/users").status_code == 403

    def test_admin_all(self, client):
        assert _login(client).status_code == 200
        assert client.get("/api/users").status_code == 200
        assert client.get("/api/tasks").status_code == 200
        assert client.get("/api/dashboard/macro").status_code == 200


class TestUserCrud:
    def test_full_crud(self, client):
        assert _login(client).status_code == 200
        r = client.post("/api/users", json={
            "username": "newbie", "password": "pass123", "role": "normal",
            "display_name": "新用户",
        })
        assert r.status_code == 200
        uid = r.json()["id"]
        assert "password_hash" not in r.json()
        assert len(client.get("/api/users").json()["users"]) == 2

        changed = client.put(f"/api/users/{uid}", json={"role": "ops", "display_name": "运维新用户"})
        assert changed.status_code == 200 and changed.json()["role"] == "ops"
        assert client.post(f"/api/users/{uid}/reset-password",
                           json={"password": "newpass"}).status_code == 200
        assert client.delete(f"/api/users/{uid}").status_code == 200
        assert len(client.get("/api/users").json()["users"]) == 1

    def test_validation_and_404(self, client):
        assert _login(client).status_code == 200
        assert client.post("/api/users", json={
            "username": "x", "password": "123", "role": "normal",
        }).status_code == 400
        assert client.post("/api/users", json={
            "username": "admin", "password": "pass123", "role": "normal",
        }).status_code == 400
        assert client.put("/api/users/9999", json={"role": "ops"}).status_code == 404
        assert client.delete("/api/users/9999").status_code == 404
        admin = client.get("/api/users").json()["users"][0]
        assert client.delete(f"/api/users/{admin['id']}").status_code == 400
