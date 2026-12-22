"""权限管理：用户账号、登录会话与角色鉴权。

归属：market_data.security 包（原根目录 auth.py）。

设计约定：
- SQLite 是唯一真相源（app_user / app_session 两张表，见 storage.init_schema）。
- 密码只存 PBKDF2-SHA256 派生串，格式 ``pbkdf2_sha256$轮数$salt$hash``，绝不落明文。
- 角色四种：admin 管理员 / normal 普通用户 / ops 运维用户 / preview 预览用户。
  preview 免登录、不建账号，未携带有效会话时自动降级为该角色。
- 权限按「模块级 + 接口前缀」判定；前端导航与后端接口共用 ROLE_MODULES 口径，
  避免前端藏了入口但后端仍可越过角色调用。
"""
from __future__ import annotations

from typing import cast

import hashlib
import hmac
import logging
import os
import secrets
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path

from market_data import storage

PBKDF2_ROUNDS = 200_000
SESSION_HOURS = 24

ROLE_NAMES = {
    "admin": "管理员",
    "normal": "普通用户",
    "ops": "运维用户",
    "preview": "预览用户",
}
ASSIGNABLE_ROLES = ("admin", "normal", "ops")
_MISS = object()  # can_access 的「未命中规则」哨兵

# 模块级权限：前端据此过滤顶部模块与侧栏，后端 /api/auth/me 原样下发。
ROLE_MODULES = {
    "admin": ["overview", "collect", "derived", "dashboard", "assets", "ops", "users"],
    "normal": ["overview", "collect", "derived", "dashboard", "assets"],
    "ops": ["overview", "dashboard", "assets", "ops"],
    "preview": ["dashboard"],
}

# 接口前缀 → 允许角色；None 表示所有角色（含 preview）可读。
# 未命中任何前缀时：登录用户可读，preview 拒绝（默认收紧）。
PATH_ROLES = {
    "/api/auth/login": None,
    "/api/auth/me": None,
    "/api/health": None,
    "/api/status": None,
    "/api/dashboard": None,
    "/api/catalog": None,
    "/api/assets/": ("admin", "normal", "ops"),
    "/api/overview/summary": ("admin", "normal", "ops"),
    "/api/overview/flow-windows": ("admin", "normal", "ops"),
    "/api/overview/market-watch": ("admin", "normal", "ops"),
    "/api/dw/status": ("admin", "normal", "ops"),
    "/api/monitor/": ("admin", "ops"),
    "/api/tasks": ("admin", "ops"),
    "/api/scheduler": ("admin", "ops"),
    "/api/scheduled-tasks": ("admin", "ops"),
    "/api/schedule-windows": ("admin", "ops"),
    "/api/users": ("admin",),
    "/api/live-logs": ("admin", "normal", "ops"),
    "/api/jobs": ("admin", "normal", "ops"),
    "/api/export/": ("admin", "normal"),
    # 采集、清理、配置、重算等写操作只给管理员与普通用户；运维用户只读监控。
    "/api/collect": ("admin", "normal"),
    "/api/clean": ("admin", "normal"),
    "/api/import/": ("admin", "normal"),
    "/api/data/financing/rows": ("admin", "normal"),
    "/api/derived": ("admin", "normal"),
    "/api/trade/recompute": ("admin", "normal"),
    "/api/dw/rebuild": ("admin", "normal"),
    "/api/macro/config": ("admin", "normal"),
    "/api/etf/config": ("admin", "normal"),
    "/api/index/config": ("admin", "normal"),
    "/api/trade/config": ("admin", "normal"),
    "/api/files": ("admin", "normal"),
    "/api/download": ("admin", "normal"),
    "/api/retry": ("admin", "normal", "ops"),
}


def _conn(db_path: str | Path) -> sqlite3.Connection:
    """先确保表结构存在（兼容旧库在线升级），再开连接。"""
    storage.init_schema(db_path)
    return storage.connect(db_path)


def _now() -> str:
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def _expire(after_hours: int = SESSION_HOURS) -> str:
    return (datetime.now() + timedelta(hours=after_hours)).strftime("%Y-%m-%d %H:%M:%S")


def hash_password(password: str) -> str:
    """生成 PBKDF2-SHA256 密码派生串。"""
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    """校验密码，恒定时间比较，兼容异常串（返回 False 而非抛错）。"""
    try:
        algorithm, rounds, salt_hex, digest_hex = str(stored).split("$")
        if algorithm != "pbkdf2_sha256":
            return False
        digest = hashlib.pbkdf2_hmac(
            "sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), int(rounds)
        )
        return hmac.compare_digest(digest.hex(), digest_hex)
    except (ValueError, TypeError):
        return False


def _public(row: sqlite3.Row | dict) -> dict:
    """对外用户视图：永不回传密码哈希。"""
    return {
        "id": row["id"],
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "role_name": ROLE_NAMES.get(row["role"], row["role"]),
        "disabled": bool(row["disabled"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def ensure_default_admin(db_path: str | Path) -> None:
    """库里一个用户都没有时创建首个管理员，不覆盖任何已有账号。

    初始密码优先取环境变量 ``MDC_ADMIN_PASSWORD``；未设置时生成随机强密码，
    写入同目录 ``initial_admin_password.txt``（0600）并在日志中提示路径，
    避免历史默认凭据 admin/admin123 被直接利用。
    """
    with _conn(db_path) as conn:
        if conn.execute("SELECT COUNT(*) FROM app_user").fetchone()[0]:
            return
        password = os.environ.get("MDC_ADMIN_PASSWORD", "").strip()
        generated = not password
        if generated:
            password = secrets.token_urlsafe(12)
        ts = _now()
        conn.execute(
            "INSERT INTO app_user (username, display_name, password_hash, role, disabled, created_at, updated_at) "
            "VALUES (?, ?, ?, 'admin', 0, ?, ?)",
            ("admin", "管理员", hash_password(password), ts, ts),
        )
    if generated:
        _write_initial_password(db_path, password)


def _write_initial_password(db_path: str | Path, password: str) -> None:
    """首启随机密码落盘：仅属主可读，用于首次登录，改密后应删除。"""
    target = Path(db_path).resolve().parent / "initial_admin_password.txt"
    try:
        target.write_text(
            "username=admin\n"
            f"password={password}\n"
            "# 首次登录后请立即在「运维监控 → 用户管理」修改密码，并删除本文件。\n",
            encoding="utf-8",
        )
        os.chmod(target, 0o600)
        logging.getLogger(__name__).warning(
            "已生成随机初始管理员密码，请查看 %s 并尽快修改", target
        )
    except OSError as exc:  # noqa: BLE001 - 落盘失败不应阻断建号
        logging.getLogger(__name__).error("初始密码写入失败：%s", exc)


def has_default_password(db_path: str | Path) -> bool:
    """管理员是否仍在使用历史默认密码 admin123（用于安全状态告警）。"""
    with _conn(db_path) as conn:
        row = conn.execute(
            "SELECT password_hash FROM app_user WHERE username='admin'"
        ).fetchone()
    return bool(row) and verify_password("admin123", row["password_hash"])


def list_users(db_path: str | Path) -> list[dict]:
    with _conn(db_path) as conn:
        rows = conn.execute("SELECT * FROM app_user ORDER BY id").fetchall()
    return [_public(r) for r in rows]


def check_password(db_path: str | Path, user_id: int, password: str) -> bool:
    """校验指定用户的密码（自助改密时验证旧密码）。"""
    with _conn(db_path) as conn:
        row = conn.execute(
            "SELECT password_hash, disabled FROM app_user WHERE id=?", (user_id,)
        ).fetchone()
    return bool(row) and not row["disabled"] and verify_password(password, row["password_hash"])


_DUMMY_HASH: str | None = None


def _dummy_hash() -> str:
    """等成本伪哈希：用户不存在时也跑一次同参数 PBKDF2，消除时序差异。"""
    global _DUMMY_HASH
    if _DUMMY_HASH is None:
        _DUMMY_HASH = hash_password(secrets.token_urlsafe(16))
    return _DUMMY_HASH


def authenticate(db_path: str | Path, username: str, password: str) -> dict | None:
    with _conn(db_path) as conn:
        row = conn.execute("SELECT * FROM app_user WHERE username=?", (username,)).fetchone()
    if not row:
        # 防用户名枚举：不存在用户也做一次等成本校验，避免响应时间差暴露账号是否存在
        verify_password(password, _dummy_hash())
        return None
    if row["disabled"] or not verify_password(password, row["password_hash"]):
        return None
    return _public(row)


def create_user(db_path: str | Path, username: str, password: str, role: str,
                display_name: str = "") -> dict:
    username = str(username or "").strip()
    password = str(password or "")
    if not username or len(username) > 64:
        raise ValueError("用户名不能为空且不得超过 64 字符")
    if len(password) < 6:
        raise ValueError("密码至少 6 位")
    if role not in ASSIGNABLE_ROLES:
        raise ValueError("角色必须是 admin / normal / ops 之一")
    ts = _now()
    try:
        with _conn(db_path) as conn:
            cur = conn.execute(
                "INSERT INTO app_user (username, display_name, password_hash, role, disabled, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 0, ?, ?)",
                (username, display_name or username, hash_password(password), role, ts, ts),
            )
            uid = cur.lastrowid
            assert uid is not None  # INSERT 成功后必自增，None 只可能出现在未执行时
    except sqlite3.IntegrityError as exc:
        raise ValueError("用户名已存在") from exc
    created = get_user(db_path, uid)
    assert created is not None  # 刚 INSERT 完成，必然查得到
    return created


def get_user(db_path: str | Path, user_id: int) -> dict | None:
    with _conn(db_path) as conn:
        row = conn.execute("SELECT * FROM app_user WHERE id=?", (user_id,)).fetchone()
    return _public(row) if row else None


def update_user(db_path: str | Path, user_id: int, *, role: str | None = None,
                display_name: str | None = None, disabled: bool | None = None) -> dict | None:
    if role is not None and role not in ASSIGNABLE_ROLES:
        raise ValueError("角色必须是 admin / normal / ops 之一")
    with _conn(db_path) as conn:
        row = conn.execute("SELECT * FROM app_user WHERE id=?", (user_id,)).fetchone()
        if not row:
            return None
        # 禁止禁用/降级最后一个管理员，避免系统失去管理入口。
        if row["role"] == "admin":
            admins = conn.execute(
                "SELECT COUNT(*) FROM app_user WHERE role='admin' AND disabled=0"
            ).fetchone()[0]
            if (disabled is True or (role is not None and role != "admin")) and admins <= 1:
                raise ValueError("不能禁用或降级最后一个管理员")
        conn.execute(
            "UPDATE app_user SET role=?, display_name=?, disabled=?, updated_at=? WHERE id=?",
            (
                role if role is not None else row["role"],
                display_name if display_name is not None else row["display_name"],
                int(disabled) if disabled is not None else row["disabled"],
                _now(), user_id,
            ),
        )
    return get_user(db_path, user_id)


def reset_password(db_path: str | Path, user_id: int, password: str) -> dict | None:
    if len(str(password or "")) < 6:
        raise ValueError("密码至少 6 位")
    with _conn(db_path) as conn:
        if not conn.execute("SELECT 1 FROM app_user WHERE id=?", (user_id,)).fetchone():
            return None
        conn.execute(
            "UPDATE app_user SET password_hash=?, updated_at=? WHERE id=?",
            (hash_password(password), _now(), user_id),
        )
        # 改密后让该用户所有会话失效，避免旧令牌继续可用。
        conn.execute("DELETE FROM app_session WHERE user_id=?", (user_id,))
    return get_user(db_path, user_id)


def delete_user(db_path: str | Path, user_id: int) -> bool:
    with _conn(db_path) as conn:
        row = conn.execute("SELECT * FROM app_user WHERE id=?", (user_id,)).fetchone()
        if not row:
            return False
        if row["role"] == "admin":
            admins = conn.execute("SELECT COUNT(*) FROM app_user WHERE role='admin'").fetchone()[0]
            if admins <= 1:
                raise ValueError("不能删除最后一个管理员")
        conn.execute("DELETE FROM app_session WHERE user_id=?", (user_id,))
        conn.execute("DELETE FROM app_user WHERE id=?", (user_id,))
    return True


def create_session(db_path: str | Path, user_id: int) -> str:
    """创建登录会话，返回令牌。旧会话保留到过期，便于多端同时在线。"""
    token = secrets.token_urlsafe(32)
    with _conn(db_path) as conn:
        conn.execute(
            "INSERT INTO app_session (token, user_id, created_at, expires_at) VALUES (?, ?, ?, ?)",
            (token, user_id, _now(), _expire()),
        )
    return token


def resolve_session(db_path: str | Path, token: str) -> dict | None:
    """按令牌取当前用户；不存在/过期/禁用都返回 None（自动降级为 preview）。"""
    if not token:
        return None
    with _conn(db_path) as conn:
        row = conn.execute(
            "SELECT u.* FROM app_session s JOIN app_user u ON u.id=s.user_id "
            "WHERE s.token=? AND s.expires_at>? AND u.disabled=0",
            (token, _now()),
        ).fetchone()
    return _public(row) if row else None


def delete_session(db_path: str | Path, token: str) -> None:
    if not token:
        return
    with _conn(db_path) as conn:
        conn.execute("DELETE FROM app_session WHERE token=?", (token,))


def purge_expired(db_path: str | Path) -> int:
    """清理过期会话，可由定时任务或登录时顺带调用。"""
    with _conn(db_path) as conn:
        cur = conn.execute("DELETE FROM app_session WHERE expires_at<=?", (_now(),))
    return cur.rowcount


def preview_identity() -> dict:
    """未登录身份：前端据此切成只读看板。"""
    return {
        "id": None,
        "username": None,
        "display_name": "预览用户",
        "role": "preview",
        "role_name": ROLE_NAMES["preview"],
        "disabled": False,
        "modules": ROLE_MODULES["preview"],
    }


def identity(user: dict | None) -> dict:
    """把登录用户补成前端可直接消费的身份对象。"""
    if not user:
        return preview_identity()
    out = dict(user)
    out["modules"] = ROLE_MODULES.get(user["role"], [])
    return out


def can_access(role: str, path: str, method: str = "GET") -> bool:
    """接口级角色校验：路径最长前缀匹配，preview 一律只允许 GET 白名单。"""
    method = method.upper()
    if role == "preview" and method not in ("GET", "HEAD", "OPTIONS"):
        return False
    if path == "/api/auth/login":
        return True
    # 用哨兵区分「未命中任何规则」与「命中了放行规则（值为 None）」，
    # 否则白名单接口会被误判为默认拒绝，预览用户连看板都打不开。
    matched: object = _MISS
    best = -1
    for prefix, roles in PATH_ROLES.items():
        if (path == prefix or path.startswith(prefix)) and len(prefix) > best:
            matched, best = roles, len(prefix)
    if matched is _MISS:
        return role != "preview"
    if matched is None:
        return True
    return role in cast(tuple[str, ...], matched)
