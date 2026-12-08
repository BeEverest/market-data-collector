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


class TestUsernameEnumeration:
    """V3：登录校验必须对「用户不存在」与「密码错误」保持等成本，防用户名枚举。"""

    def test_missing_user_still_runs_hash_verification(self, db, monkeypatch):
        auth.ensure_default_admin(db)
        calls = []
        real = auth.verify_password

        def _spy(password, stored):
            calls.append(stored)
            return real(password, stored)

        monkeypatch.setattr(auth, "verify_password", _spy)
        assert auth.authenticate(db, "no-such-user", "whatever") is None
        assert len(calls) == 1, "用户不存在时也必须执行一次等成本校验"
        # 伪哈希不能是用户真实哈希，否则等于拿库里的账号做比对
        assert calls[0] == auth._dummy_hash()

    def test_wrong_password_same_call_count(self, db, monkeypatch):
        auth.ensure_default_admin(db)
        calls = []
        real = auth.verify_password
        monkeypatch.setattr(auth, "verify_password",
                            lambda p, s: (calls.append(s), real(p, s))[1])
        assert auth.authenticate(db, "admin", "definitely-wrong") is None
        assert len(calls) == 1


class TestInitialAdminPassword:
    """高危整改：不再使用固定默认凭据 admin/admin123。"""

    def test_random_password_when_env_missing(self, db, tmp_path, monkeypatch):
        monkeypatch.delenv("MDC_ADMIN_PASSWORD", raising=False)
        auth.ensure_default_admin(db)
        assert auth.authenticate(db, "admin", "admin123") is None, "不得再创建 admin123 默认密码"
        pwd_file = tmp_path / "initial_admin_password.txt"
        assert pwd_file.exists(), "随机密码需落盘供首次登录"
        text = pwd_file.read_text(encoding="utf-8")
        password = next(line.split("=", 1)[1] for line in text.splitlines()
                        if line.startswith("password="))
        assert len(password) >= 12
        assert auth.authenticate(db, "admin", password) is not None
        assert oct(pwd_file.stat().st_mode)[-3:] == "600"

    def test_env_password_respected(self, db, tmp_path, monkeypatch):
        monkeypatch.setenv("MDC_ADMIN_PASSWORD", "S3cure-Initial-Pwd")
        auth.ensure_default_admin(db)
        assert auth.authenticate(db, "admin", "S3cure-Initial-Pwd") is not None
        assert not (tmp_path / "initial_admin_password.txt").exists()

    def test_default_password_detection(self, db, monkeypatch):
        monkeypatch.setenv("MDC_ADMIN_PASSWORD", "admin123")
        auth.ensure_default_admin(db)
        assert auth.has_default_password(db) is True

    def test_change_password_flow(self, db, monkeypatch):
        monkeypatch.setenv("MDC_ADMIN_PASSWORD", "initpass123")
        auth.ensure_default_admin(db)
        uid = auth.authenticate(db, "admin", "initpass123")["id"]
        assert auth.check_password(db, uid, "initpass123") is True
        assert auth.check_password(db, uid, "wrong") is False
        auth.reset_password(db, uid, "newpass1234")
        assert auth.authenticate(db, "admin", "initpass123") is None
        assert auth.authenticate(db, "admin", "newpass1234") is not None
