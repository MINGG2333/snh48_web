"""Password-protected Pocket48 flip-card app data and media API."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import os
import re
import socket
import subprocess
import time
from pathlib import Path
from typing import AsyncIterator
from urllib.parse import quote, urlsplit

from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from website import asr_corrections_store
from website import config as cfg
from website import flip_members
from website.rate_limiter import check_flip_login_limit, check_flip_send_limit, get_client_ip


router = APIRouter(prefix="/api/flip-cards", tags=["翻牌记录页"])

# 页面访问密码只保存在浏览器页面内存里（请求头 X-Flip-Cards-Password），
# 不写 Cookie：刷新页面必须重新输入密码。媒体元素无法带请求头，改用短时签名 URL。
MEDIA_TOKEN_TTL_SECONDS = 8 * 60 * 60
MEDIA_TOKEN_PARAM = "mt"
RESTORE_REQUEST_DIR = Path(
    os.environ.get(
        "FLIP_CARDS_FALLBACK_REQUESTS",
        "/home/snh48-fan-hub/media_fallback/requests",
    )
)
MEDIA_SIGNATURE_PARAM = "ms"
RANGE_RE = re.compile(r"^bytes=(\d*)-(\d*)$")
MEDIA_TYPES = {
    "audio": {
        "suffix": ".mp3",
        "media_type": "audio/mpeg",
        "missing": "翻牌语音不存在",
    },
    "video": {
        "suffix": ".mp4",
        "media_type": "video/mp4",
        "missing": "翻牌视频不存在",
    },
}


class LoginRequest(BaseModel):
    password: str


class SmsRequest(BaseModel):
    phone: str
    area: str = "86"


class SecurityAnswerRequest(BaseModel):
    session_id: str
    option: str


class VerifyCodeRequest(BaseModel):
    session_id: str
    code: str


class SendFlipRequest(BaseModel):
    operation_id: str
    account_id: str
    member_id: str
    member_name: str = ""
    member_group: str = ""
    content: str
    type: int
    cost: int
    answer_type: int
    confirm: str
    client_id: str = ""


ACCOUNT_ADMIN_TIMEOUTS = {
    "flip-send": 80,
    "flip-send-quote": 50,
    "flip-send-account": 40,
    "flip-send-history": 35,
}


def _expected_password() -> str:
    return cfg.FLIP_CARDS_PASSWORD


def _media_signature(expires_at: int) -> str:
    """给媒体 URL 签一个短时签名，避免依赖 Cookie（刷新页面即失效）。"""
    key = _expected_password().encode("utf-8")
    message = f"flip-media:{expires_at}".encode("utf-8")
    return hmac.new(key, message, hashlib.sha256).hexdigest()


def _media_token_query() -> str:
    expires_at = int(time.time()) + MEDIA_TOKEN_TTL_SECONDS
    return f"{MEDIA_TOKEN_PARAM}={expires_at}&{MEDIA_SIGNATURE_PARAM}={_media_signature(expires_at)}"


def _media_token_valid(expires_text: str, signature: str) -> bool:
    if not expires_text or not signature or not _expected_password():
        return False
    try:
        expires_at = int(expires_text)
    except ValueError:
        return False
    if expires_at < time.time() or expires_at > time.time() + MEDIA_TOKEN_TTL_SECONDS + 60:
        return False
    return hmac.compare_digest(signature, _media_signature(expires_at))


def _local_media_path(kind: str, filename: str, account_id: str = "") -> Path:
    media_dir = _data_dir() / kind
    if account_id:
        media_dir = media_dir / _safe_account_id(account_id)
    return media_dir / filename


def _enqueue_restore(kind: str, filename: str, account_id: str = "", question_id: str = "") -> str:
    """官方源不可用时，把缺失的兜底媒体请求落盘；台式机 worker 从 NAS 补回。"""
    safe_filename = _safe_media_filename(filename, kind)
    key = f"{kind}:{account_id}:{safe_filename}:{question_id}"
    request_id = hashlib.sha1(key.encode("utf-8")).hexdigest()[:20]
    RESTORE_REQUEST_DIR.mkdir(parents=True, exist_ok=True)
    path = RESTORE_REQUEST_DIR / f"{request_id}.json"
    if path.is_file():
        return request_id
    payload = {
        "request_id": request_id,
        "kind": kind,
        "filename": safe_filename,
        "account_id": account_id,
        "question_id": question_id,
        "server": os.environ.get("SNH48_NODE_ROLE") or socket.gethostname(),
        "source_path": f"flip_data/{kind}/{account_id + '/' if account_id else ''}{safe_filename}",
        "target_path": f"flip_data/{kind}/{account_id + '/' if account_id else ''}{safe_filename}",
        "requested_at": time.strftime("%Y-%m-%d %H:%M:%S"),
    }
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)
    return request_id


def _data_dir() -> Path:
    return Path(cfg.FLIP_CARDS_DATA_DIR)


def _safe_official_media_url(value: object) -> str:
    """Allow only the official Pocket48 media CDN over HTTPS."""
    text = str(value or "").strip()
    if not text:
        return ""
    try:
        parsed = urlsplit(text)
    except ValueError:
        return ""
    host = (parsed.hostname or "").lower()
    if parsed.scheme != "https" or not host:
        return ""
    if host != "48.cn" and not host.endswith(".48.cn"):
        return ""
    return text


def _local_media_url(account_id: str, kind: str, filename: str) -> str:
    """Return the signed local fallback URL when the archived file exists."""
    try:
        safe_name = _safe_media_filename(filename, kind)
    except HTTPException:
        return ""
    directory = _data_dir() / kind
    if account_id:
        directory = directory / account_id
    try:
        if not (directory / safe_name).is_file():
            return ""
    except OSError:
        return ""
    if account_id:
        return (
            f"/api/flip-cards/accounts/{account_id}/flip_data/{kind}/{quote(safe_name)}"
            f"?{_media_token_query()}"
        )
    return f"/api/flip-cards/flip_data/{kind}/{quote(safe_name)}?{_media_token_query()}"


def _dataset_path() -> Path:
    return Path(cfg.FLIP_CARDS_DATASET_PATH)


def _accounts_path() -> Path:
    return Path(cfg.FLIP_CARDS_ACCOUNTS_PATH)


def _load_json_object(path: Path, missing_detail: str) -> dict:
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=missing_detail)
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="翻牌应用数据读取失败")
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="翻牌应用数据格式错误")
    return payload


def _load_accounts_manifest(*, allow_legacy: bool = True) -> dict:
    path = _accounts_path()
    if path.is_file():
        payload = _load_json_object(path, "翻牌账号清单尚未生成")
        accounts = payload.get("accounts")
        if not isinstance(accounts, list):
            raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="翻牌账号清单格式错误")
        return payload
    if allow_legacy and _dataset_path().is_file():
        return {"schema_version": 0, "default_account_id": "", "accounts": []}
    raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌账号清单尚未生成")


def _safe_account_id(value: str) -> str:
    account_id = str(value or "").strip()
    if not re.fullmatch(r"\d{5,20}", account_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌账号不存在")
    return account_id


def _account_ids(manifest: dict) -> set[str]:
    return {
        str(item.get("id") or "")
        for item in manifest.get("accounts", [])
        if isinstance(item, dict) and str(item.get("id") or "").isdigit()
    }


def _resolve_dataset(account_id: str = "") -> tuple[Path, str]:
    manifest = _load_accounts_manifest()
    if not manifest.get("accounts"):
        if account_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌账号不存在")
        return _dataset_path(), ""
    selected = _safe_account_id(account_id or str(manifest.get("default_account_id") or ""))
    if selected not in _account_ids(manifest):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌账号不存在")
    return _data_dir() / "web" / "accounts" / f"{selected}.json", selected


def _require_same_origin(request: Request) -> None:
    origin = str(request.headers.get("origin") or "").strip()
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or parsed.netloc != request.headers.get("host", ""):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="请求来源无效")


def _require_account_admin_enabled(detail: str = "当前节点不开放发送翻牌") -> None:
    if not cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=detail)


def _require_account_admin(request: Request) -> None:
    if not cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前节点不开放账号操作")
    _require_same_origin(request)


def _require_view_account(account_id: str) -> str:
    safe_account_id = _safe_account_id(account_id)
    manifest = _load_accounts_manifest()
    if safe_account_id not in _account_ids(manifest):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌账号不存在")
    return safe_account_id


def _run_account_admin_raw(command: str, payload: dict) -> dict:
    script_path = Path(cfg.FLIP_CARDS_ACCOUNT_ADMIN_SCRIPT)
    if not script_path.is_file():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="账号管理服务未就绪")
    try:
        prefix = tuple(getattr(cfg, "FLIP_CARDS_ACCOUNT_ADMIN_COMMAND", ()))
        command_line = [*prefix, command] if prefix else [
            cfg.FLIP_CARDS_ACCOUNT_ADMIN_PYTHON, str(script_path), command
        ]
        proc = subprocess.run(
            command_line,
            input=json.dumps(payload, ensure_ascii=False),
            text=True,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            timeout=ACCOUNT_ADMIN_TIMEOUTS.get(command, 45),
            check=False,
            cwd=script_path.parents[2],
        )
        result = json.loads((proc.stdout or "").strip())
    except (OSError, subprocess.TimeoutExpired, json.JSONDecodeError):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="账号管理服务暂时不可用")
    if not isinstance(result, dict):
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="账号管理服务返回异常")
    return result


def _run_account_admin(command: str, payload: dict) -> dict:
    result = _run_account_admin_raw(command, payload)
    if not result.get("ok"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(result.get("error") or "账号操作失败"))
    return result


def _request_visitor_id(request: Request) -> str:
    try:
        from website.visitor_observation import read_device_cookie

        return read_device_cookie(request.cookies.get("ob_device_profile")) or ""
    except Exception:  # noqa: BLE001
        return ""


async def verify_flip_cards_auth(
    request: Request,
    x_flip_cards_password: str = Header(None, alias="X-Flip-Cards-Password"),
):
    expected = _expected_password()
    if not expected:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="翻牌记录页未启用")
    if not x_flip_cards_password:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="需要密码")
    if hmac.compare_digest(x_flip_cards_password, expected):
        return True
    check_flip_login_limit(get_client_ip(request), "翻牌记录页密码尝试过于频繁，请稍后再试")
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="密码错误")


async def verify_flip_media_access(
    request: Request,
    x_flip_cards_password: str = Header(None, alias="X-Flip-Cards-Password"),
):
    """媒体元素（audio/video）不能带自定义请求头，允许短时签名 URL。"""
    expected = _expected_password()
    if not expected:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="翻牌记录页未启用")
    if x_flip_cards_password and hmac.compare_digest(x_flip_cards_password, expected):
        return True
    if _media_token_valid(
        request.query_params.get(MEDIA_TOKEN_PARAM, ""),
        request.query_params.get(MEDIA_SIGNATURE_PARAM, ""),
    ):
        return True
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="需要密码")


class AsrCorrectionPayload(BaseModel):
    wrong: str
    right: str
    context: str = ""


@router.post("/corrections")
async def submit_asr_correction(payload: AsrCorrectionPayload, _=Depends(verify_flip_cards_auth)):
    """记录一条翻牌语音纠错；worker 会在下一轮合并并应用。"""
    try:
        entry = asr_corrections_store.add(payload.wrong, payload.right, context=payload.context, by="website:flip-cards")
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    return {"ok": True, "id": entry["id"]}


@router.post("/login")
async def login(payload: LoginRequest, request: Request):
    """只校验密码，不下发 Cookie：密码由页面保存在内存里。"""
    expected = _expected_password()
    if not expected:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="翻牌记录页未启用")
    if not hmac.compare_digest(payload.password, expected):
        check_flip_login_limit(get_client_ip(request), "翻牌记录页密码尝试过于频繁，请稍后再试")
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="密码错误")
    return {"success": True}


@router.post("/logout")
async def logout(response: Response):
    response.headers["Cache-Control"] = "no-store"
    return {"success": True}


@router.get("/status")
async def auth_status(response: Response, account_id: str = "", _=Depends(verify_flip_cards_auth)):
    dataset_path, selected_account_id = _resolve_dataset(account_id)
    dataset_stat = dataset_path.stat() if dataset_path.is_file() else None
    response.headers["Cache-Control"] = "no-store"
    return {
        "success": True,
        "account_id": selected_account_id,
        "dataset_exists": dataset_stat is not None,
        "dataset_mtime": int(dataset_stat.st_mtime) if dataset_stat else 0,
        "dataset_version": f"{dataset_stat.st_mtime_ns}:{dataset_stat.st_size}" if dataset_stat else "",
    }


@router.get("/accounts")
async def flip_card_accounts(response: Response, _=Depends(verify_flip_cards_auth)):
    manifest = _load_accounts_manifest()
    response.headers["Cache-Control"] = "private, no-store"
    return manifest


@router.get("/account-management/status")
async def account_management_status(response: Response, _=Depends(verify_flip_cards_auth)):
    response.headers["Cache-Control"] = "private, no-store"
    return {
        "enabled": bool(cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED),
        "message": "" if cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED else "当前节点不开放账号操作",
    }


@router.post("/account-management/send-sms")
async def account_management_send_sms(payload: SmsRequest, request: Request, response: Response, _=Depends(verify_flip_cards_auth)):
    _require_account_admin(request)
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(_run_account_admin, "send-sms", {"phone": payload.phone, "area": payload.area})


@router.post("/account-management/security-answer")
async def account_management_security_answer(payload: SecurityAnswerRequest, request: Request, response: Response, _=Depends(verify_flip_cards_auth)):
    _require_account_admin(request)
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(_run_account_admin, "security-answer", {"session_id": payload.session_id, "option": payload.option})


@router.post("/account-management/verify-code")
async def account_management_verify_code(payload: VerifyCodeRequest, request: Request, response: Response, _=Depends(verify_flip_cards_auth)):
    _require_account_admin(request)
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(_run_account_admin, "verify-code", {"session_id": payload.session_id, "code": payload.code})


@router.get("/account-management/latest-job")
async def account_management_latest_job(account_id: str, response: Response, _=Depends(verify_flip_cards_auth)):
    if not cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前节点不开放账号操作")
    safe_account_id = _safe_account_id(account_id)
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(_run_account_admin, "latest-job", {"account_id": safe_account_id})


@router.get("/account-management/jobs/{job_id}")
async def account_management_job(job_id: str, request: Request, response: Response, _=Depends(verify_flip_cards_auth)):
    if not cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="当前节点不开放账号操作")
    response.headers["Cache-Control"] = "no-store"
    return await asyncio.to_thread(_run_account_admin, "job-status", {"job_id": job_id})


@router.get("/send/account")
async def flip_send_account(response: Response, account_id: str = "", _=Depends(verify_flip_cards_auth)):
    _require_account_admin_enabled()
    safe_account_id = _require_view_account(account_id)
    response.headers["Cache-Control"] = "private, no-store"
    return await asyncio.to_thread(
        _run_account_admin, "flip-send-account", {"account_id": safe_account_id}
    )


@router.get("/send/members")
async def flip_send_members(
    response: Response,
    q: str = "",
    limit: int = 20,
    _=Depends(verify_flip_cards_auth),
):
    _require_account_admin_enabled()
    total, members = flip_members.search_members(q[:60], limit=limit)
    response.headers["Cache-Control"] = "private, no-store"
    return {"success": True, "total": total, "limit": max(1, min(100, int(limit))), "members": members}


@router.get("/send/quote")
async def flip_send_quote(
    response: Response,
    account_id: str = "",
    member_id: str = "",
    _=Depends(verify_flip_cards_auth),
):
    _require_account_admin_enabled()
    safe_account_id = _require_view_account(account_id)
    member = str(member_id or "").strip()
    if not re.fullmatch(r"\d{1,20}", member):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="成员 ID 无效")
    response.headers["Cache-Control"] = "private, no-store"
    return await asyncio.to_thread(
        _run_account_admin,
        "flip-send-quote",
        {"account_id": safe_account_id, "member_id": member},
    )


@router.post("/send")
async def flip_send_submit(
    payload: SendFlipRequest,
    request: Request,
    response: Response,
    _=Depends(verify_flip_cards_auth),
):
    _require_account_admin(request)
    response.headers["Cache-Control"] = "no-store"
    if payload.confirm != "确认发送":
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="请输入确认词“确认发送”")
    operation_id = payload.operation_id.strip().lower()
    if not re.fullmatch(r"[0-9a-f]{32}", operation_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="操作编号无效")
    safe_account_id = _require_view_account(payload.account_id)
    member_id = str(payload.member_id or "").strip()
    if not re.fullmatch(r"\d{1,20}", member_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="成员 ID 无效")
    if payload.type not in (1, 2, 3):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="公开设置无效")
    if payload.answer_type not in (1, 2, 3):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="翻牌类型无效")
    if payload.cost <= 0 or payload.cost > 10_000_000:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="鸡腿数无效")
    content = payload.content.strip()
    if not content or len(content.encode("utf-16-le")) // 2 > 200:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="翻牌内容必须为 1-200 字")
    if payload.member_name and len(payload.member_name) > 120:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="成员名称过长")
    if payload.member_group and len(payload.member_group) > 40:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="成员团体过长")
    client_id = payload.client_id.strip()[:80]
    if client_id and not re.fullmatch(r"[0-9A-Za-z_-]{4,80}", client_id):
        client_id = ""
    check_flip_send_limit(get_client_ip(request))
    bridge_payload = {
        "operation_id": operation_id,
        "account_id": safe_account_id,
        "member_id": member_id,
        "member_name": payload.member_name.strip(),
        "member_group": payload.member_group.strip(),
        "content": content,
        "type": payload.type,
        "cost": payload.cost,
        "answer_type": payload.answer_type,
        "confirm": payload.confirm,
        "client_id": client_id,
        "operator": {
            "ip": get_client_ip(request),
            "user_agent": request.headers.get("user-agent", "")[:300],
            "visitor_id": _request_visitor_id(request),
            "client_id": client_id,
            "page": "/flip-cards",
        },
    }
    try:
        result = await asyncio.to_thread(_run_account_admin_raw, "flip-send", bridge_payload)
    except HTTPException as exc:
        if exc.status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            raise HTTPException(
                status_code=status.HTTP_504_GATEWAY_TIMEOUT,
                detail="发送桥超时或暂时不可用，发送结果未知；请先刷新翻牌记录核对，不要重复提交",
            )
        raise
    if not result.get("ok"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(result.get("error") or "发送失败"),
        )
    outcome = str(result.get("outcome") or "")
    if outcome == "duplicate":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="该发送请求已处理，请勿重复提交",
        )
    if outcome == "rejected":
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(result.get("error") or "发送未成功"),
        )
    if outcome == "unknown":
        error = str(result.get("error") or "发送结果未知")
        raise HTTPException(
            status_code=status.HTTP_504_GATEWAY_TIMEOUT,
            detail=f"{error}；请先刷新翻牌记录核对，不要重复提交",
        )
    if outcome != "sent":
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="发送结果异常，请先刷新翻牌记录核对",
        )
    result["success"] = True
    return result


@router.get("/send/history")
async def flip_send_history(
    response: Response,
    account_id: str = "",
    limit: int = 20,
    _=Depends(verify_flip_cards_auth),
):
    _require_account_admin_enabled()
    safe_account_id = _require_view_account(account_id)
    response.headers["Cache-Control"] = "private, no-store"
    return await asyncio.to_thread(
        _run_account_admin,
        "flip-send-history",
        {"account_id": safe_account_id, "limit": max(1, min(100, int(limit)))},
    )


@router.get("/data")
async def flip_cards_data(response: Response, account_id: str = "", _=Depends(verify_flip_cards_auth)):
    dataset_path, selected_account_id = _resolve_dataset(account_id)
    payload = _load_json_object(dataset_path, "翻牌应用数据尚未生成")

    records = payload.get("records")
    if not isinstance(records, list):
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="翻牌应用数据格式错误")
    for record in records:
        if not isinstance(record, dict):
            continue
        media = record.get("media")
        if not isinstance(media, dict):
            continue
        kind = str(media.get("kind") or "")
        filename = str(media.get("filename") or "")
        if kind in MEDIA_TYPES and filename:
            local_url = _local_media_url(selected_account_id, kind, filename)
            official_url = _safe_official_media_url(media.get("official_url"))
            if local_url:
                media["fallback_url"] = local_url
            else:
                media.pop("fallback_url", None)
            if official_url:
                media["url"] = official_url
                media["media_source"] = "official"
            elif local_url:
                media["url"] = local_url
                media["media_source"] = "local"
            else:
                media["url"] = ""
                media["media_source"] = ""

    response.headers["Cache-Control"] = "private, no-store"
    return payload


def _safe_media_filename(filename: str, kind: str) -> str:
    value = str(filename or "").strip()
    info = MEDIA_TYPES.get(kind)
    if not info:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌媒体不存在")
    if not value or Path(value).name != value or "\x00" in value:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=info["missing"])
    if not value.lower().endswith(str(info["suffix"])):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=info["missing"])
    return value


def _parse_range(value: str, size: int) -> tuple[int, int, bool]:
    if not value:
        return 0, max(0, size - 1), False
    match = RANGE_RE.fullmatch(value.strip())
    if not match or size <= 0:
        raise HTTPException(
            status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
            detail="无效的媒体范围",
            headers={"Content-Range": f"bytes */{size}"},
        )
    start_text, end_text = match.groups()
    if not start_text and not end_text:
        raise HTTPException(
            status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
            detail="无效的媒体范围",
            headers={"Content-Range": f"bytes */{size}"},
        )
    if not start_text:
        suffix = int(end_text)
        if suffix <= 0:
            raise HTTPException(
                status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
                detail="无效的媒体范围",
                headers={"Content-Range": f"bytes */{size}"},
            )
        start = max(0, size - suffix)
        end = size - 1
    else:
        start = int(start_text)
        end = int(end_text) if end_text else size - 1
    if start >= size or start < 0 or end < start:
        raise HTTPException(
            status_code=status.HTTP_416_REQUESTED_RANGE_NOT_SATISFIABLE,
            detail="无效的媒体范围",
            headers={"Content-Range": f"bytes */{size}"},
        )
    return start, min(end, size - 1), True


async def _file_iterator(path: Path, start: int, length: int) -> AsyncIterator[bytes]:
    remaining = length
    with path.open("rb") as handle:
        handle.seek(start)
        while remaining > 0:
            chunk = handle.read(min(64 * 1024, remaining))
            if not chunk:
                return
            remaining -= len(chunk)
            yield chunk


class RestoreMediaRequest(BaseModel):
    kind: str
    filename: str
    account_id: str = ""
    question_id: str = ""


@router.post("/restore")
async def restore_media(payload: RestoreMediaRequest, _=Depends(verify_flip_cards_auth)):
    kind = str(payload.kind or "")
    if kind not in MEDIA_TYPES:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌媒体不存在")
    safe_filename = _safe_media_filename(payload.filename, kind)
    account_id = _safe_account_id(payload.account_id) if payload.account_id else ""
    local = _local_media_path(kind, safe_filename, account_id)
    if local.is_file():
        return {"status": "ready", "filename": safe_filename}
    request_id = _enqueue_restore(kind, safe_filename, account_id, str(payload.question_id or ""))
    return {"status": "queued", "request_id": request_id}


@router.get("/flip_data/{kind}/{filename}")
async def stream_media(
    request: Request,
    kind: str,
    filename: str,
    _=Depends(verify_flip_media_access),
):
    info = MEDIA_TYPES.get(kind)
    if not info:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌媒体不存在")
    safe_filename = _safe_media_filename(filename, kind)
    media_dir = (_data_dir() / kind).resolve()
    path = (media_dir / safe_filename).resolve()
    if path.parent != media_dir or not path.is_file():
        _enqueue_restore(kind, safe_filename)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=info["missing"])
    size = path.stat().st_size
    start, end, partial = _parse_range(request.headers.get("range", ""), size)
    length = end - start + 1
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(
        _file_iterator(path, start, length),
        status_code=status.HTTP_206_PARTIAL_CONTENT if partial else status.HTTP_200_OK,
        media_type=str(info["media_type"]),
        headers=headers,
    )


@router.get("/accounts/{account_id}/flip_data/{kind}/{filename}")
async def stream_account_media(
    request: Request,
    account_id: str,
    kind: str,
    filename: str,
    _=Depends(verify_flip_media_access),
):
    manifest = _load_accounts_manifest(allow_legacy=False)
    selected = _safe_account_id(account_id)
    if selected not in _account_ids(manifest):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌账号不存在")
    info = MEDIA_TYPES.get(kind)
    if not info:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="翻牌媒体不存在")
    safe_filename = _safe_media_filename(filename, kind)
    media_dir = (_data_dir() / kind / selected).resolve()
    path = (media_dir / safe_filename).resolve()
    if path.parent != media_dir or not path.is_file():
        _enqueue_restore(kind, safe_filename, selected)
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=info["missing"])
    size = path.stat().st_size
    start, end, partial = _parse_range(request.headers.get("range", ""), size)
    length = end - start + 1
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
        "Cache-Control": "private, no-store",
        "X-Content-Type-Options": "nosniff",
    }
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return StreamingResponse(
        _file_iterator(path, start, length),
        status_code=status.HTTP_206_PARTIAL_CONTENT if partial else status.HTTP_200_OK,
        media_type=str(info["media_type"]),
        headers=headers,
    )
