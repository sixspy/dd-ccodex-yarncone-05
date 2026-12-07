from __future__ import annotations

import secrets
from typing import Any

from fastapi import HTTPException, Request, Response

from backend.config import (
    LOGIN_PASS,
    LOGIN_USER,
    READONLY_PASS,
    READONLY_USER,
    SESSION_COOKIE,
)
from backend.db import row_to_dict, session

_sessions: dict[str, dict[str, Any]] = {}


def ensure_seed_user() -> None:
    with session() as conn:
        row = conn.execute("SELECT id FROM users WHERE username=?", (LOGIN_USER,)).fetchone()
        if not row:
            conn.execute(
                "INSERT INTO users(username,password,display_name) VALUES(?,?,?)",
                (LOGIN_USER, LOGIN_PASS, "络筒一线"),
            )
        # 只读巡检号：能看班次页，不能写班末。
        ro = conn.execute("SELECT id FROM users WHERE username=?", (READONLY_USER,)).fetchone()
        if not ro:
            conn.execute(
                "INSERT INTO users(username,password,display_name) VALUES(?,?,?)",
                (READONLY_USER, READONLY_PASS, "巡检只读"),
            )


def login(username: str, password: str, response: Response) -> dict[str, Any]:
    with session() as conn:
        row = conn.execute(
            "SELECT username, password, display_name FROM users WHERE username=?",
            (username,),
        ).fetchone()
    if not row or row["password"] != password:
        raise HTTPException(status_code=401, detail="账号或口令不符")
    token = secrets.token_urlsafe(24)
    _sessions[token] = {
        "username": row["username"],
        "display_name": row["display_name"],
        "readonly": row["username"] == READONLY_USER,
    }
    response.set_cookie(SESSION_COOKIE, token, httponly=True, samesite="lax")
    return {"ok": True, "display_name": row["display_name"]}


def logout(response: Response) -> dict[str, bool]:
    response.delete_cookie(SESSION_COOKIE)
    return {"ok": True}


def current_user(request: Request) -> dict[str, Any]:
    token = request.cookies.get(SESSION_COOKIE)
    if not token or token not in _sessions:
        raise HTTPException(status_code=401, detail="请先登录")
    return _sessions[token]


def require_user(request: Request) -> dict[str, Any]:
    return current_user(request)


def require_write_user(request: Request) -> dict[str, Any]:
    """写班末的硬闸：只读账号不得写。"""
    user = current_user(request)
    if user.get("readonly") or user.get("username") == READONLY_USER:
        raise HTTPException(status_code=403, detail="只读账号不能写班末")
    return user
