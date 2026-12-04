"""权限模块单元测试：密码哈希、用户 CRUD、会话与角色矩阵。"""
from __future__ import annotations

import pytest

import market_data.security.accounts as auth


@pytest.fixture
def db(tmp_path):
    return tmp_path / "auth.db"


class TestPassword:
    def test_hash_is_pbkdf2_and_not_plaintext(self):
        h = auth.hash_password("secret123")
        assert h.startswith("pbkdf2_sha256$")
        assert "secret123" not in h
        assert auth.verify_password("secret123", h)
        assert not auth.verify_password("wrong", h)

    def test_verify_handles_broken_stored_value(self):
        assert auth.verify_password("anything", "") is False
        assert auth.verify_password("anything", "garbage") is False
        assert auth.verify_password("anything", "pbkdf2_sha256$bad$zz$xx") is False


class TestUsers:
    def test_default_admin_created_once(self, db):
        auth.ensure_default_admin(db)
        auth.ensure_default_admin(db)
        users = auth.list_users(db)
        assert len(users) == 1
        assert users[0]["username"] == "admin"
        assert users[0]["role"] == "admin"
        assert "password_hash" not in users[0]

    def test_create_and_update_user(self, db):
        auth.ensure_default_admin(db)
        u = auth.create_user(db, "alice", "pass123", "normal", "Alice")
        assert u["username"] == "alice" and u["role"] == "normal"
        assert "password_hash" not in u
        assert auth.authenticate(db, "alice", "pass123")["id"] == u["id"]

        changed = auth.update_user(db, u["id"], role="ops", display_name="运维Alice")
        assert changed["role"] == "ops" and changed["display_name"] == "运维Alice"
        assert auth.get_user(db, u["id"])["role"] == "ops"

    def test_create_rejects_invalid_input(self, db):
        auth.ensure_default_admin(db)
        with pytest.raises(ValueError):
            auth.create_user(db, "", "pass123", "normal")
        with pytest.raises(ValueError):
            auth.create_user(db, "bob", "123", "normal")
        with pytest.raises(ValueError):
            auth.create_user(db, "bob", "pass123", "preview")
        auth.create_user(db, "bob", "pass123", "normal")
        with pytest.raises(ValueError, match="已存在"):
            auth.create_user(db, "bob", "pass123", "normal")

    def test_last_admin_protected(self, db):
        auth.ensure_default_admin(db)
        admin = auth.list_users(db)[0]
        with pytest.raises(ValueError, match="最后一个管理员"):
            auth.update_user(db, admin["id"], disabled=True)
        with pytest.raises(ValueError, match="最后一个管理员"):
            auth.update_user(db, admin["id"], role="normal")
        with pytest.raises(ValueError, match="最后一个管理员"):
            auth.delete_user(db, admin["id"])

        second = auth.create_user(db, "root2", "pass123", "admin")
        assert auth.delete_user(db, admin["id"]) is True
        assert auth.get_user(db, second["id"])["role"] == "admin"

    def test_reset_password_invalidates_sessions(self, db):
        u = auth.create_user(db, "carol", "oldpass", "normal")
        token = auth.create_session(db, u["id"])
        assert auth.resolve_session(db, token)["id"] == u["id"]
        auth.reset_password(db, u["id"], "newpass")
        assert auth.resolve_session(db, token) is None
        assert auth.authenticate(db, "carol", "oldpass") is None
        assert auth.authenticate(db, "carol", "newpass")["id"] == u["id"]

    def test_disabled_user_cannot_login_or_resolve(self, db):
        u = auth.create_user(db, "dave", "pass123", "ops")
        token = auth.create_session(db, u["id"])
        auth.update_user(db, u["id"], disabled=True)
        assert auth.authenticate(db, "dave", "pass123") is None
        assert auth.resolve_session(db, token) is None


class TestSession:
    def test_create_resolve_delete(self, db):
        u = auth.create_user(db, "erin", "pass123", "normal")
        token = auth.create_session(db, u["id"])
        assert token and auth.resolve_session(db, token)["username"] == "erin"
        auth.delete_session(db, token)
        assert auth.resolve_session(db, token) is None
        assert auth.resolve_session(db, "") is None

    def test_expired_session_dropped(self, db):
        import market_data.storage as storage

        u = auth.create_user(db, "frank", "pass123", "normal")
        token = auth.create_session(db, u["id"])
        with storage.connect(db) as conn:
            conn.execute("UPDATE app_session SET expires_at='2000-01-01 00:00:00' WHERE token=?",
                         (token,))
        assert auth.resolve_session(db, token) is None
        assert auth.purge_expired(db) >= 1


class TestRoleMatrix:
    @pytest.mark.parametrize("role,path,allowed", [
        ("preview", "/api/dashboard", True),
        ("preview", "/api/dashboard/etf-daily", True),
        ("preview", "/api/status", True),
        ("preview", "/api/tasks", False),
        ("preview", "/api/users", False),
        ("preview", "/api/export/etf", False),
        ("normal", "/api/collect", True),
        ("normal", "/api/tasks", False),
        ("normal", "/api/users", False),
        ("ops", "/api/monitor/report", True),
        ("ops", "/api/tasks", True),
        ("ops", "/api/collect", False),
        ("ops", "/api/etf/config", False),
        ("ops", "/api/users", False),
        ("admin", "/api/users", True),
        ("admin", "/api/collect", True),
    ])
    def test_can_access(self, role, path, allowed):
        assert auth.can_access(role, path) is allowed

    def test_preview_cannot_post_to_whitelisted_path(self):
        assert auth.can_access("preview", "/api/dashboard", "POST") is False

    def test_role_modules(self):
        assert auth.ROLE_MODULES["preview"] == ["dashboard"]
        assert "collect" in auth.ROLE_MODULES["normal"]
        assert "ops" in auth.ROLE_MODULES["ops"]
        assert "collect" not in auth.ROLE_MODULES["ops"]
        assert "users" in auth.ROLE_MODULES["admin"]
