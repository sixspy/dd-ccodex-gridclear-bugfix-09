"""登录与角色鉴权（出清调度 / 申报员 / 只读）。"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
from typing import Annotated

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel

from db import connect, sha_password, write_audit

router = APIRouter(tags=["auth"])
SECRET = b"gridclear-market-dev-secret-v22"
AuthHeader = Annotated[str | None, Header(alias="Authorization")]


class LoginIn(BaseModel):
    username: str
    password: str


def _sign(payload: dict) -> str:
    body = base64.urlsafe_b64encode(
        json.dumps(payload, ensure_ascii=False).encode("utf-8")
    ).decode("ascii")
    sig = hmac.new(SECRET, body.encode("ascii"), hashlib.sha256).hexdigest()
    return f"{body}.{sig}"


def _parse(token: str) -> dict:
    try:
        body, sig = token.split(".", 1)
    except ValueError as exc:
        raise HTTPException(401, "令牌无效") from exc
    expect = hmac.new(SECRET, body.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, sig):
        raise HTTPException(401, "令牌签名错误")
    data = json.loads(base64.urlsafe_b64decode(body.encode("ascii")))
    if data.get("exp", 0) < time.time():
        raise HTTPException(401, "令牌已过期")
    return data


def _role(username: str) -> str:
    with connect() as conn:
        row = conn.execute(
            "SELECT role FROM users WHERE username=?", (username,)
        ).fetchone()
    if not row:
        raise HTTPException(401, "用户不存在")
    return row["role"]


def require_user(authorization: str | None) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise HTTPException(401, "未登录")
    data = _parse(authorization[7:].strip())
    return data["u"]


def require_trader_or_dispatcher(authorization: str | None) -> str:
    user = require_user(authorization)
    role = _role(user)
    if role == "viewer":
        raise HTTPException(403, "只读账号禁止写入")
    return user


def require_dispatcher(authorization: str | None) -> str:
    user = require_user(authorization)
    if _role(user) != "dispatcher":
        raise HTTPException(403, "须出清调度身份")
    return user


@router.post("/api/login")
def login(body: LoginIn):
    with connect() as conn:
        row = conn.execute(
            """SELECT username,password_sha,role,display_name FROM users
               WHERE username=?""",
            (body.username,),
        ).fetchone()
    if not row or row["password_sha"] != sha_password(body.password):
        raise HTTPException(401, "账号或密码错误")
    token = _sign({"u": row["username"], "r": row["role"], "exp": time.time() + 86400})
    with connect() as conn:
        write_audit(conn, row["username"], "登录", "session", {})
        conn.commit()
    return {
        "token": token,
        "username": row["username"],
        "role": row["role"],
        "display_name": row["display_name"],
    }


@router.get("/api/me")
def me(authorization: AuthHeader):
    user = require_user(authorization)
    with connect() as conn:
        row = conn.execute(
            "SELECT username,role,display_name FROM users WHERE username=?",
            (user,),
        ).fetchone()
    return dict(row) if row else {}