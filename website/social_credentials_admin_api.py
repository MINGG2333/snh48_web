"""Password-protected API for validating and replacing social cookies."""

from __future__ import annotations

import asyncio
import hmac
import json
import os
import signal
import subprocess
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, Depends, HTTPException, Request, Response, status
from pydantic import BaseModel

from website import config as cfg
from website import password_session
from website.rate_limiter import check_social_credentials_login_limit, get_client_ip


router = APIRouter(prefix="/api/social-credentials", tags=["社交凭据管理"])
AUTH_COOKIE = "social_credentials_auth"
AUTH_COOKIE_MAX_AGE = password_session.cookie_max_age()
PLATFORMS = {"weibo", "douyin", "bilibili", "xiaohongshu", "xianyu", "weidian", "shop48"}
SLOTS = {"primary", "backup"}


class LoginRequest(BaseModel):
    password: str


class UpdateRequest(BaseModel):
    platform: str
    slot: str
    cookie: str
    phone: str = ""


class PrimaryRequest(BaseModel):
    platform: str
    slot: str


class PocketSmsRequest(BaseModel):
    phone: str
    area: str = "86"


class PocketSecurityRequest(BaseModel):
    session_id: str
    option: str


class PocketCodeRequest(BaseModel):
    session_id: str
    code: str


def _token(password: str) -> str:
    return password_session.cookie_token(password, context="social-credentials")


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Pragma"] = "no-cache"


def _require_enabled() -> None:
    if not cfg.SOCIAL_CREDENTIALS_ADMIN_ENABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前节点未启用凭据管理")


def _same_origin(request: Request) -> None:
    origin = str(request.headers.get("origin") or "").strip()
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or parsed.netloc != request.headers.get("host", ""):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="请求来源无效")


def _run_bridge(command: str, payload: dict) -> dict:
    script = Path(cfg.SOCIAL_CREDENTIALS_ADMIN_SCRIPT)
    if not script.is_file():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="凭据管理桥未就绪")
    proc = None
    try:
        prefix = tuple(getattr(cfg, "SOCIAL_CREDENTIALS_ADMIN_COMMAND", ()))
        command_line = [*prefix, command] if prefix else [
            cfg.SOCIAL_CREDENTIALS_ADMIN_PYTHON, str(script), command
        ]
        proc = subprocess.Popen(
            command_line,
            cwd=script.parents[2],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            start_new_session=True,
        )
        stdout, _ = proc.communicate(json.dumps(payload, ensure_ascii=False), timeout=180)
        result = json.loads((stdout or "").strip())
    except subprocess.TimeoutExpired:
        assert proc is not None
        os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(proc.pid, signal.SIGKILL)
            proc.wait()
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="Cookie 验证超时，原配置未更改")
    except (OSError, json.JSONDecodeError):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="凭据管理桥暂时不可用")
    if not isinstance(result, dict):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="凭据管理桥返回异常")
    if not result.get("ok"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(result.get("error") or "验证失败"))
    return result


def _run_pocket_bridge(command: str, payload: dict) -> dict:
    script = Path(cfg.FLIP_CARDS_ACCOUNT_ADMIN_SCRIPT)
    if not script.is_file():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="口袋账号登录桥未就绪")
    try:
        prefix = tuple(getattr(cfg, "FLIP_CARDS_ACCOUNT_ADMIN_COMMAND", ()))
        command_line = [*prefix, command] if prefix else [cfg.FLIP_CARDS_ACCOUNT_ADMIN_PYTHON, str(script), command]
        proc = subprocess.Popen(
            command_line,
            cwd=script.parents[2], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, start_new_session=True,
        )
        stdout, _ = proc.communicate(json.dumps(payload, ensure_ascii=False), timeout=180)
        result = json.loads((stdout or "").strip())
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGTERM)
        raise HTTPException(status_code=status.HTTP_504_GATEWAY_TIMEOUT, detail="口袋登录超时，原配置未更改")
    except (OSError, json.JSONDecodeError):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="口袋账号登录桥暂时不可用")
    if not isinstance(result, dict):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="口袋账号登录桥返回异常")
    if not result.get("ok"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(result.get("error") or "口袋登录失败"))
    return result


async def require_auth(request: Request, social_credentials_auth: str = Cookie(None, alias=AUTH_COOKIE)):
    _require_enabled()
    expected = cfg.SOCIAL_CREDENTIALS_ADMIN_PASSWORD
    if social_credentials_auth and hmac.compare_digest(social_credentials_auth, _token(expected)):
        return True
    # 缺 Cookie、旧 Cookie 或未知 Cookie 都视为“登录已过期”，不计入密码失败限流。
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="需要密码")


@router.post("/login")
async def login(payload: LoginRequest, request: Request, response: Response):
    _require_enabled()
    if not hmac.compare_digest(payload.password, cfg.SOCIAL_CREDENTIALS_ADMIN_PASSWORD):
        check_social_credentials_login_limit(get_client_ip(request), "社交凭据管理密码尝试过于频繁，请稍后再试")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="密码错误")
    response.set_cookie(
        AUTH_COOKIE,
        _token(cfg.SOCIAL_CREDENTIALS_ADMIN_PASSWORD),
        max_age=AUTH_COOKIE_MAX_AGE,
        httponly=True,
        secure=cfg.SECURE_COOKIES,
        samesite="strict",
        path="/api/social-credentials",
    )
    _no_store(response)
    return {"success": True}


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(
        AUTH_COOKIE,
        path="/api/social-credentials",
        httponly=True,
        secure=cfg.SECURE_COOKIES,
        samesite="strict",
    )
    _no_store(response)
    return {"success": True}


@router.get("/status")
async def credential_status(response: Response, _=Depends(require_auth)):
    _no_store(response)
    return await asyncio.to_thread(_run_bridge, "status", {})


@router.post("/update")
async def update_credential(payload: UpdateRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    platform = payload.platform.strip().lower()
    slot = payload.slot.strip().lower()
    cookie = payload.cookie.strip()
    if (
        platform not in PLATFORMS
        or slot not in SLOTS
        or (platform in {"bilibili", "xianyu", "weidian"} and slot != "primary")
    ):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="平台或 Cookie 槽位无效")
    if len(cookie) < 20 or len(cookie) > 65536 or "\n" in cookie or "\r" in cookie:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Cookie 必须是单行完整文本")
    _no_store(response)
    return await asyncio.to_thread(
        _run_bridge,
        "update",
        {"platform": platform, "slot": slot, "cookie": cookie, "phone": payload.phone.strip()},
    )


@router.post("/set-primary")
async def set_primary_credential(payload: PrimaryRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    return await asyncio.to_thread(_run_bridge, "set-primary", {"platform": payload.platform, "slot": payload.slot})


@router.post("/pocket48/send-sms")
async def pocket48_send_sms(payload: PocketSmsRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    return await asyncio.to_thread(_run_pocket_bridge, "send-sms", {"phone": payload.phone, "area": payload.area})


@router.post("/pocket48/security-answer")
async def pocket48_security_answer(payload: PocketSecurityRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    return await asyncio.to_thread(_run_pocket_bridge, "security-answer", {"session_id": payload.session_id, "option": payload.option})


@router.post("/pocket48/verify-code")
async def pocket48_verify_code(payload: PocketCodeRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    return await asyncio.to_thread(_run_pocket_bridge, "verify-code", {"session_id": payload.session_id, "code": payload.code})


@router.post("/pocket48-schedule/send-sms")
async def pocket48_schedule_send_sms(payload: PocketSmsRequest, request: Request, response: Response, _=Depends(require_auth)):
    """Dedicated login entry for the fixed schedule-publisher sub-account."""
    _same_origin(request)
    _no_store(response)
    return await asyncio.to_thread(
        _run_pocket_bridge,
        "send-sms",
        {"phone": payload.phone, "area": payload.area, "purpose": "schedule_publish"},
    )


@router.post("/pocket48-schedule/security-answer")
async def pocket48_schedule_security_answer(payload: PocketSecurityRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    return await asyncio.to_thread(
        _run_pocket_bridge,
        "security-answer",
        {"session_id": payload.session_id, "option": payload.option},
    )


@router.post("/pocket48-schedule/verify-code")
async def pocket48_schedule_verify_code(payload: PocketCodeRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    return await asyncio.to_thread(
        _run_pocket_bridge,
        "verify-code",
        {
            "session_id": payload.session_id,
            "code": payload.code,
            "schedule_publisher_only": True,
        },
    )
