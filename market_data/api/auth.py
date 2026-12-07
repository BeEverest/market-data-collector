"""账号与登录接口。

路由通过 ``router`` 挂到主应用（装配见 ``market_data/asgi.py``）。
"""
from __future__ import annotations


from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse

# 业务层依赖（单向，不反向引用上层）
from ..security import guard as security_lib  # 安全领域包（与本模块同名，用别名区分）
from ..security import accounts as auth  # 账号/会话（原根目录 auth.py）

router = APIRouter()

from . import runtime, security  # 模块级引用：调用时才取属性，测试打桩才能穿透



# ---------------- 权限管理 API ----------------
def _auth_db():
    return runtime._db_path(runtime._cfg())

@router.post("/api/auth/login")
def api_auth_login(body: dict, request: Request):
    db = _auth_db()
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    guard = security._sec()
    headers = {k.lower(): v for k, v in request.headers.items()}
    client = request.client  # Starlette 类型为 Address | None（直连测试时可能没有）
    ip = guard.ip_of(headers, client.host if client else None)
    username = str(body.get("username") or "").strip()
    guard_key = security_lib.LoginGuard.key(ip, username)

    # 防爆破：先看是否已锁定，锁定期间直接拒绝（不查库，避免拖慢）
    if guard.enabled:
        left = guard.login_guard.is_locked(guard_key)
        if left > 0:
            guard.audit.add("login_locked", ip, "/api/auth/login", f"{username} 剩余 {left}s")
            raise HTTPException(
                status_code=429,
                detail=f"尝试次数过多，请 {left} 秒后再试",
                headers={"Retry-After": str(left)},
            )

    auth.ensure_default_admin(db)
    auth.purge_expired(db)
    user = auth.authenticate(db, username, str(body.get("password") or ""))
    if not user:
        if guard.enabled:
            locked, info = guard.login_guard.record_failure(guard_key)
            guard.audit.add("login_failed", ip, "/api/auth/login",
                            f"{username} " + (f"已锁定 {info}s" if locked else f"剩余 {info} 次"))
            if locked:
                raise HTTPException(
                    status_code=429,
                    detail=f"失败次数过多，已锁定 {info} 秒",
                    headers={"Retry-After": str(info)},
                )
        raise HTTPException(status_code=401, detail="用户名或密码错误")
    # 登录成功：清零该组合的失败计数
    if guard.enabled:
        guard.login_guard.reset(guard_key)
    token = auth.create_session(db, user["id"])
    resp = JSONResponse({"user": auth.identity(user), "token": token})
    resp.set_cookie("mdp_session", token, max_age=auth.SESSION_HOURS * 3600,
                    httponly=True, samesite="lax")
    return resp

@router.post("/api/auth/logout")
def api_auth_logout(request: Request):
    token = request.cookies.get("mdp_session", "")
    db = _auth_db()
    if db:
        auth.delete_session(db, token)
    resp = JSONResponse({"ok": True})
    resp.delete_cookie("mdp_session")
    return resp

@router.post("/api/auth/change-password")
def api_auth_change_password(body: dict, request: Request):
    """当前登录用户自助改密：校验旧密码，成功后其它会话一并失效。"""
    db = _auth_db()
    if not db:
        raise HTTPException(status_code=503, detail="数据库不可用")
    token = request.cookies.get("mdp_session", "")
    user = auth.resolve_session(db, token) if token else None
    if not user:
        raise HTTPException(status_code=401, detail="请先登录")
    old_password = str(body.get("old_password") or "")
    new_password = str(body.get("new_password") or "")
    if not auth.check_password(db, user["id"], old_password):
        raise HTTPException(status_code=400, detail="原密码不正确")
    if len(new_password) < 8:
        raise HTTPException(status_code=400, detail="新密码至少 8 位")
    if new_password == old_password:
        raise HTTPException(status_code=400, detail="新密码不能与原密码相同")
    auth.reset_password(db, user["id"], new_password)
    return {"ok": True, "message": "密码已修改，请重新登录"}


@router.get("/api/auth/me")
def api_auth_me(request: Request):
    if not security._auth_enabled():
        return security._identity_bypass()
    token = request.cookies.get("mdp_session", "")
    if not token:
        header = request.headers.get("authorization", "")
        if header.lower().startswith("bearer "):
            token = header[7:].strip()
    db = _auth_db()
    user = auth.resolve_session(db, token) if db else None
    return auth.identity(user)

@router.get("/api/users")
def api_users_list():
    db = _auth_db()
    auth.ensure_default_admin(db)
    return {"users": auth.list_users(db)}

@router.post("/api/users")
def api_users_create(body: dict):
    db = _auth_db()
    # 必填项显式校验：缺字段时直接 400，不要让 None 进到 hash_password / 用户名判重
    username = str(body.get("username") or "").strip()
    password = str(body.get("password") or "")
    role = str(body.get("role") or "").strip()
    if not username or not password or not role:
        raise HTTPException(status_code=400, detail="用户名、密码、角色均为必填")
    try:
        user = auth.create_user(db, username, password, role, str(body.get("display_name") or ""))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return user

@router.put("/api/users/{user_id}")
def api_users_update(user_id: int, body: dict):
    db = _auth_db()
    try:
        user = auth.update_user(
            db, user_id, role=body.get("role"), display_name=body.get("display_name"),
            disabled=body.get("disabled"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user

@router.post("/api/users/{user_id}/reset-password")
def api_users_reset_password(user_id: int, body: dict):
    db = _auth_db()
    password = str(body.get("password") or "")
    if not password:
        raise HTTPException(status_code=400, detail="新密码不能为空")
    try:
        user = auth.reset_password(db, user_id, password)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not user:
        raise HTTPException(status_code=404, detail="用户不存在")
    return user

@router.delete("/api/users/{user_id}")
def api_users_delete(user_id: int):
    db = _auth_db()
    try:
        ok = auth.delete_user(db, user_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not ok:
        raise HTTPException(status_code=404, detail="用户不存在")
    return {"ok": True, "id": user_id}
