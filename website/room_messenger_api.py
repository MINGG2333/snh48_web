"""Room messenger API: personal-account Pocket48 room message sending.

The page is a private, Tencent-only admin tool.  The Pocket48 personal Token
never enters this process: login, history reads and QChat sends are proxied to
the local root bridge (``snh48-privileged-bridge-flip.service``), which owns the
account database.  Scheduled jobs and audit state live in
``/var/lib/snh48-web/room_messenger`` and contain no Tokens.
"""

from __future__ import annotations

import collections
import hashlib
import hmac
import json
import logging
import os
import random
import re
import subprocess
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel, Field

from website import config as cfg
from website import password_session
from website.rate_limiter import check_admin_login_limit, get_client_ip

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/room-messenger", tags=["房间消息发送"])
AUTH_COOKIE = "room_messenger_auth"
AUTH_COOKIE_MAX_AGE = password_session.cookie_max_age()
TZ = timezone(timedelta(hours=8))
SEND_CONFIRM_WORD = "确认发送"
DELETE_CONFIRM_WORD = "确认删除"
MAX_TEXT_LENGTH = 1000
RECOMMENDED_TEXT_LENGTH = 300
PUBLIC_SEND_UNKNOWN = (
    "暂时无法确认这条消息是否已经发出。请先核对聊天记录；"
    "确认没有发出前，请不要重复发送。"
)
PUBLIC_SEND_FAILED = "发送没有成功，请稍后再试。如持续失败，请联系网站维护组。"
MAX_CATALOG_PAGE = 100
MAX_RECENT_CHANNELS = 30
MAX_JOB_HISTORY = 100
MAX_JOB_MESSAGES_HARD = 5000
SENT_LOG_MAX_BYTES = 20 * 1024 * 1024
BRIDGE_TIMEOUT_SECONDS = 400
ACCOUNT_ID_RE = re.compile(r"^\d{1,32}$")
CHANNEL_ID_RE = re.compile(r"^\d{1,32}$")
JOB_ID_RE = re.compile(r"^[0-9a-f]{32}$")

_GROUP_ORDER = {
    "SNH48": 0,
    "GNZ48": 1,
    "BEJ48": 2,
    "CKG48": 3,
    "SHY48": 4,
    "CGT48": 5,
    "IDFT": 6,
}

_state_lock = threading.RLock()
_scheduler_started = False
_scheduler_recovered = False
_catalog_lock = threading.Lock()
_catalog_cache: tuple[Any, list[dict[str, Any]]] | None = None


# ── Small utilities ───────────────────────────────────────────────────────


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Pragma"] = "no-cache"


def _require_enabled() -> None:
    if not cfg.ROOM_MESSENGER_ENABLED:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="消息发送页仅腾讯云私密站启用")


def _state_dir() -> Path:
    root = Path(getattr(cfg, "ROOM_MESSENGER_STATE_DIR", "/var/lib/snh48-web/room_messenger"))
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        os.chmod(root, 0o700)
    except OSError:
        pass
    return root


def _state_path(name: str) -> Path:
    return _state_dir() / name


def _read_json(path: Path, default: Any) -> Any:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return default
    return data if isinstance(data, type(default)) else default


def _write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    temporary = path.with_suffix(path.suffix + f".{os.getpid()}.{threading.get_ident()}.tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
        handle.flush()
        os.fsync(handle.fileno())
    os.chmod(temporary, 0o600)
    os.replace(temporary, path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _today() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def _now_iso() -> str:
    return datetime.now(TZ).isoformat(timespec="seconds")


def _iso_from_ms(value: Any) -> str:
    try:
        seconds = float(value) / 1000.0
    except (TypeError, ValueError):
        return _now_iso()
    if seconds <= 0:
        return _now_iso()
    return datetime.fromtimestamp(seconds, TZ).isoformat(timespec="seconds")


def _looks_rate_limited(value: Any) -> bool:
    text = str(value or "")
    return bool(re.search(r"(rate.?limit|too many|429|频繁|限流|稍后|frequent)", text, re.I))


def _safe_error(value: Any, fallback: str = "操作失败") -> str:
    text = " ".join(str(value or fallback).split())[:300]
    return re.sub(r"(?<!\d)\d{7,}(?!\d)", "[已隐藏]", text)


def _parse_json_object(raw: Any) -> dict[str, Any]:
    if isinstance(raw, dict):
        return raw
    if not isinstance(raw, str) or not raw.strip():
        return {}
    text = raw.strip()
    if not (text.startswith("{") or text.startswith("[")):
        return {}
    try:
        value = json.loads(text)
    except json.JSONDecodeError:
        return {}
    return value if isinstance(value, dict) else {}


def _message_preview(text: str, limit: int = 60) -> str:
    compact = " ".join(str(text or "").split())
    return compact[:limit]


# ── Bridge ────────────────────────────────────────────────────────────────


class BridgeError(RuntimeError):
    """Bridge request failed for a user-visible reason."""


class BridgeUnavailable(RuntimeError):
    """Bridge is missing, timed out or returned malformed output."""


def _run_bridge(command: str, payload: dict[str, Any]) -> dict[str, Any]:
    prefix = tuple(getattr(cfg, "ROOM_MESSENGER_COMMAND", ()) or ())
    script = Path(getattr(cfg, "ROOM_MESSENGER_BRIDGE_SCRIPT", ""))
    if prefix:
        command_line = [*prefix, command]
    else:
        if not script.is_file():
            raise BridgeUnavailable("消息发送桥未就绪")
        command_line = [
            str(getattr(cfg, "ROOM_MESSENGER_BRIDGE_PYTHON", "python3")),
            str(script),
            command,
        ]
    try:
        proc = subprocess.run(
            command_line,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=BRIDGE_TIMEOUT_SECONDS,
        )
    except subprocess.TimeoutExpired:
        raise BridgeUnavailable("消息发送桥响应超时")
    except OSError:
        raise BridgeUnavailable("消息发送桥暂时不可用")
    stdout = (proc.stdout or "").strip()
    parsed: dict[str, Any] = {}
    if stdout:
        try:
            candidate = json.loads(stdout.splitlines()[-1])
            if isinstance(candidate, dict):
                parsed = candidate
        except json.JSONDecodeError:
            parsed = {}
    if not parsed:
        raise BridgeUnavailable("消息发送桥返回异常")
    if not parsed.get("ok"):
        raise BridgeError(_safe_error(parsed.get("error"), "操作失败"))
    return parsed


# ── Auth ──────────────────────────────────────────────────────────────────


def _token(password: str) -> str:
    return password_session.cookie_token(password, context="room-messenger")


async def require_auth(
    request: Request,
    room_messenger_auth: str = Cookie(None, alias=AUTH_COOKIE),
    x_room_messenger_password: str = Header(None, alias="X-Room-Messenger-Password"),
):
    _require_enabled()
    expected = cfg.ROOM_MESSENGER_PASSWORD
    if room_messenger_auth and expected and hmac.compare_digest(room_messenger_auth, _token(expected)):
        return True
    if x_room_messenger_password and expected:
        if hmac.compare_digest(x_room_messenger_password, expected):
            return True
        check_admin_login_limit(
            get_client_ip(request), "消息发送页密码尝试过于频繁，请稍后再试", group="room_messenger"
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="密码错误")
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="需要密码")


def _same_origin(request: Request) -> None:
    origin = str(request.headers.get("origin") or "").strip()
    parsed = urlsplit(origin)
    if parsed.scheme not in {"http", "https"} or parsed.netloc != request.headers.get("host", ""):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="请求来源无效")


class LoginRequest(BaseModel):
    password: str


@router.post("/login")
async def login(payload: LoginRequest, request: Request, response: Response):
    _require_enabled()
    expected = cfg.ROOM_MESSENGER_PASSWORD
    if not expected or not hmac.compare_digest(payload.password, expected):
        check_admin_login_limit(
            get_client_ip(request), "消息发送页密码尝试过于频繁，请稍后再试", group="room_messenger"
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="密码错误")
    response.set_cookie(
        AUTH_COOKIE,
        _token(expected),
        max_age=AUTH_COOKIE_MAX_AGE,
        httponly=True,
        secure=cfg.SECURE_COOKIES,
        samesite="strict",
        path="/api/room-messenger",
    )
    _no_store(response)
    return {"success": True}


@router.post("/logout")
async def logout(response: Response):
    response.delete_cookie(
        key=AUTH_COOKIE,
        path="/api/room-messenger",
        httponly=True,
        secure=cfg.SECURE_COOKIES,
        samesite="strict",
    )
    _no_store(response)
    return {"success": True}


@router.get("/verify")
async def verify(response: Response, _=Depends(require_auth)):
    _no_store(response)
    return {
        "verified": True,
        "node": cfg.SHARED_STATE_NODE_ID,
        "limits": _limits_payload(),
    }


def _limits_payload() -> dict[str, Any]:
    return {
        "min_interval": max(1, int(getattr(cfg, "ROOM_MESSENGER_MIN_INTERVAL_SECONDS", 1))),
        "default_interval": max(
            int(getattr(cfg, "ROOM_MESSENGER_MIN_INTERVAL_SECONDS", 1)),
            int(getattr(cfg, "ROOM_MESSENGER_DEFAULT_INTERVAL_SECONDS", 60)),
        ),
        "max_jitter": max(0, int(getattr(cfg, "ROOM_MESSENGER_MAX_JITTER_SECONDS", 0))),
        "max_batch": max(0, int(getattr(cfg, "ROOM_MESSENGER_MAX_BATCH_MESSAGES", 0))),
        "daily_cap": max(0, int(getattr(cfg, "ROOM_MESSENGER_DAILY_SEND_CAP", 0))),
        "history_poll": max(5, int(getattr(cfg, "ROOM_MESSENGER_HISTORY_POLL_SECONDS", 20))),
        "max_text_length": MAX_TEXT_LENGTH,
        "recommended_text_length": RECOMMENDED_TEXT_LENGTH,
        "timezone": "Asia/Shanghai",
        "confirm_word": SEND_CONFIRM_WORD,
        "delete_confirm_word": DELETE_CONFIRM_WORD,
    }


# ── Account binding ───────────────────────────────────────────────────────


def _binding_path() -> Path:
    return _state_path("binding.json")


def _binding() -> dict[str, Any]:
    payload = _read_json(_binding_path(), {})
    account_id = str(payload.get("account_id") or "")
    if not ACCOUNT_ID_RE.fullmatch(account_id):
        return {}
    return payload


def _set_binding(account_id: str, nickname: str, role: str = "") -> dict[str, Any]:
    payload = {
        "account_id": account_id,
        "nickname": nickname,
        "bound_at": _now_iso(),
    }
    if role in ("big", "small"):
        payload["role"] = role
    _write_json(_binding_path(), payload)
    return payload


def _clear_binding() -> None:
    try:
        _binding_path().unlink(missing_ok=True)
    except OSError:
        pass


def _resolve_account_id(account_id: str | None) -> str:
    candidate = str(account_id or "").strip()
    if candidate:
        if not ACCOUNT_ID_RE.fullmatch(candidate):
            raise HTTPException(status_code=422, detail="账号 ID 无效")
        return candidate
    binding = _binding()
    if not binding:
        raise HTTPException(status_code=409, detail="请先登录并绑定个人账号")
    return str(binding["account_id"])


def _account_role(rows: Any, account_id: str) -> str:
    if not isinstance(rows, list) or not account_id:
        return ""
    for row in rows:
        if not isinstance(row, dict):
            continue
        if str(row.get("user_id") or "") != account_id:
            continue
        return "small" if row.get("role") == "small" else "big"
    return ""


def _auto_switch_to_small(account_id: str) -> dict[str, Any]:
    """登录后默认切到同一手机号下的小号。

    只在能明确识别出大号/小号时切换；失败不阻断登录，返回原因由页面提示。
    """
    result: dict[str, Any] = {
        "attempted": False,
        "switched": False,
        "from_user_id": "",
        "to_user_id": "",
        "nickname": "",
        "skipped": "",
        "error": "",
    }
    if not account_id:
        result["skipped"] = "no_account"
        return result
    try:
        probe = _run_bridge("messenger-probe", {"account_id": account_id})
    except (BridgeUnavailable, BridgeError) as exc:
        result["error"] = _safe_error(str(exc), "读取大小号失败")
        return result
    rows = probe.get("big_small") if isinstance(probe.get("big_small"), list) else []
    current_id = str(probe.get("userId") or "") or next(
        (
            str(row.get("user_id") or "")
            for row in rows
            if isinstance(row, dict) and row.get("current")
        ),
        "",
    )
    current_role = _account_role(rows, current_id)
    binding = _binding()
    if (
        current_role
        and binding
        and str(binding.get("account_id")) == account_id
        and binding.get("role") != current_role
    ):
        _set_binding(account_id, str(binding.get("nickname") or ""), role=current_role)
    smalls = [
        row
        for row in rows
        if isinstance(row, dict) and row.get("role") == "small" and str(row.get("user_id") or "")
    ]
    if current_role == "small":
        result["skipped"] = "already_small"
        return result
    if not smalls:
        result["skipped"] = "no_small"
        return result
    if current_role != "big":
        result["skipped"] = "unknown_role"
        return result
    target = smalls[0]
    result["attempted"] = True
    result["from_user_id"] = current_id
    try:
        data = _run_bridge(
            "messenger-switch",
            {"account_id": account_id, "target_user_id": str(target.get("user_id"))},
        )
    except (BridgeUnavailable, BridgeError) as exc:
        result["error"] = _safe_error(str(exc), "自动切换到小号失败")
        return result
    account = data.get("account") if isinstance(data.get("account"), dict) else {}
    new_id = str(account.get("id") or target.get("user_id") or "")
    if not new_id:
        result["error"] = "切换小号未返回账号"
        return result
    nickname = str(account.get("nickname") or target.get("nickname") or "")
    _set_binding(new_id, nickname, role="small")
    result["switched"] = True
    result["to_user_id"] = new_id
    result["nickname"] = nickname
    return result


@router.get("/account")
def account_status(response: Response, _=Depends(require_auth)):
    _no_store(response)
    try:
        data = _run_bridge("messenger-account-overview", {})
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    accounts = data.get("accounts") if isinstance(data.get("accounts"), list) else []
    groups = data.get("groups") if isinstance(data.get("groups"), list) else []
    binding = _binding()
    if binding and not any(str(item.get("id")) == str(binding.get("account_id")) for item in accounts):
        binding = {}
    return {
        "accounts": accounts,
        "groups": groups,
        "binding": binding,
        "limits": _limits_payload(),
        "daily_sent": _daily_sent(binding.get("account_id")) if binding else 0,
    }


@router.post("/account/bind")
def bind_account(payload: dict, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    account_id = str(payload.get("account_id") or "").strip()
    if not ACCOUNT_ID_RE.fullmatch(account_id):
        raise HTTPException(status_code=422, detail="账号 ID 无效")
    try:
        data = _run_bridge("messenger-status", {})
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    accounts = data.get("accounts") if isinstance(data.get("accounts"), list) else []
    match = next((item for item in accounts if str(item.get("id")) == account_id), None)
    if not match:
        raise HTTPException(status_code=404, detail="个人账号不存在")
    if not match.get("has_token"):
        raise HTTPException(status_code=400, detail="该账号尚未登录，请重新登录")
    binding = _set_binding(account_id, str(match.get("nickname") or ""))
    return {"binding": binding}


@router.post("/account/unbind")
async def unbind_account(request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    _clear_binding()
    return {"success": True}


class SmsRequest(BaseModel):
    phone: str
    area: str = "86"


class SecurityRequest(BaseModel):
    session_id: str
    option: str


class CodeRequest(BaseModel):
    session_id: str
    code: str


@router.post("/account/send-sms")
def account_send_sms(payload: SmsRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    try:
        return _run_bridge("send-sms", {"phone": payload.phone, "area": payload.area})
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except BridgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/account/security-answer")
def account_security_answer(payload: SecurityRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    try:
        return _run_bridge(
            "security-answer", {"session_id": payload.session_id, "option": payload.option}
        )
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except BridgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.post("/account/verify-code")
def account_verify_code(payload: CodeRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    try:
        data = _run_bridge(
            "verify-code",
            {"session_id": payload.session_id, "code": payload.code, "personal_only": True},
        )
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except BridgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    account = data.get("account") if isinstance(data.get("account"), dict) else {}
    account_id = str(account.get("id") or "")
    nickname = str(account.get("nickname") or "")
    auto_switch: dict[str, Any] = {}
    if account_id:
        _set_binding(account_id, nickname)
        auto_switch = _auto_switch_to_small(account_id)
    return {
        "account": account,
        "binding": _binding() if account_id else {},
        "auto_switch": auto_switch,
    }


class ProbeRequest(BaseModel):
    account_id: str = ""


class SwitchRequest(BaseModel):
    account_id: str = ""
    target_user_id: str


@router.post("/account/switch")
def switch_account(payload: SwitchRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    account_id = _resolve_account_id(payload.account_id)
    if not ACCOUNT_ID_RE.fullmatch(str(payload.target_user_id or "")):
        raise HTTPException(status_code=422, detail="目标账号无效")
    try:
        data = _run_bridge(
            "messenger-switch",
            {"account_id": account_id, "target_user_id": payload.target_user_id},
        )
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except BridgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    account = data.get("account") if isinstance(data.get("account"), dict) else {}
    new_id = str(account.get("id") or "")
    if new_id:
        _set_binding(new_id, str(account.get("nickname") or ""))
    return {"result": data, "binding": _binding()}


@router.post("/account/probe")
def account_probe(payload: ProbeRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    account_id = _resolve_account_id(payload.account_id)
    try:
        data = _run_bridge("messenger-probe", {"account_id": account_id})
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except BridgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if isinstance(data, dict):
        rows = data.get("big_small") if isinstance(data.get("big_small"), list) else []
        current_id = str(data.get("userId") or account_id)
        role = _account_role(rows, current_id) or _account_role(rows, account_id)
        if role:
            data["role"] = role
            binding = _binding()
            if (
                binding
                and str(binding.get("account_id")) == account_id
                and binding.get("role") != role
            ):
                _set_binding(account_id, str(binding.get("nickname") or ""), role=role)
    return data


# ── Member catalog ────────────────────────────────────────────────────────


def _catalog_path() -> Path:
    return Path(
        getattr(
            cfg,
            "ROOM_MESSENGER_CATALOG_PATH",
            "/home/snh48-fan-hub/room_record/陈嘉仪_161808449/cross_room/metadata/member_catalog.json",
        )
    )


def _room_config_path() -> Path:
    return Path(
        getattr(
            cfg,
            "ROOM_MESSENGER_ROOM_CONFIG_PATH",
            "/home/snh48-fan-hub/config/room_monitor.json",
        )
    )


def _load_catalog() -> list[dict[str, Any]]:
    global _catalog_cache
    path = _catalog_path()
    room_config_path = _room_config_path()
    try:
        catalog_mtime = path.stat().st_mtime
    except OSError:
        catalog_mtime = -1.0
    try:
        config_mtime = room_config_path.stat().st_mtime
    except OSError:
        config_mtime = -1.0
    if catalog_mtime < 0 and config_mtime < 0:
        return []
    signature = (catalog_mtime, config_mtime)
    with _catalog_lock:
        if _catalog_cache and _catalog_cache[0] == signature:
            return _catalog_cache[1]
        members: dict[str, dict[str, Any]] = {}
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            raw = {}
        rooms = raw.get("rooms") if isinstance(raw.get("rooms"), list) else []
        for room in rooms:
            if not isinstance(room, dict):
                continue
            owner_id = str(room.get("owner_id") or "").strip()
            channel_id = str(room.get("channel_id") or "").strip()
            if not owner_id.isdigit() or not channel_id.isdigit():
                continue
            owner_name = str(room.get("owner_name") or owner_id).strip()
            group_name = str(room.get("group_name") or "").strip()
            entry = members.setdefault(
                owner_id,
                {
                    "id": owner_id,
                    "name": owner_name,
                    "group": group_name,
                    "in_group": bool(room.get("in_group")),
                    "rooms": [],
                },
            )
            if not entry.get("in_group"):
                entry["in_group"] = bool(room.get("in_group"))
            entry["rooms"].append(
                {
                    "channel_id": channel_id,
                    "server_id": str(room.get("server_id") or ""),
                    "room_type": "small" if str(room.get("room_type")) == "small" else "main",
                    "room_label": str(
                        room.get("room_label")
                        or ("小房间" if str(room.get("room_type")) == "small" else "公开房间")
                    ),
                }
            )
        # The cross-room catalog is built from a public member index that does
        # not always contain monitored members (for example the owner's own
        # rooms). Merge the locally monitored member configuration so those
        # rooms are always selectable.
        try:
            room_config = json.loads(room_config_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            room_config = {}
        configured = room_config.get("members") if isinstance(room_config.get("members"), list) else []
        configured_ids = {
            str(member.get("id") or "").strip()
            for member in configured
            if isinstance(member, dict) and str(member.get("id") or "").strip().isdigit()
        }
        for member in configured:
            if not isinstance(member, dict):
                continue
            owner_id = str(member.get("id") or "").strip()
            owner_name = str(member.get("name") or "").strip()
            if not owner_id.isdigit() or not owner_name:
                continue
            entry = members.setdefault(
                owner_id,
                {
                    "id": owner_id,
                    "name": owner_name,
                    "group": "",
                    "in_group": True,
                    "rooms": [],
                },
            )
            known_channels = {str(item.get("channel_id")) for item in entry["rooms"]}
            main_channel = str(member.get("channelId") or "").strip()
            main_server = str(member.get("serverId") or "").strip()
            if main_channel.isdigit() and main_channel not in known_channels:
                entry["rooms"].append(
                    {
                        "channel_id": main_channel,
                        "server_id": main_server,
                        "room_type": "main",
                        "room_label": "公开房间",
                    }
                )
                known_channels.add(main_channel)
            for extra in member.get("rooms", []) or []:
                if not isinstance(extra, dict):
                    continue
                channel_id = str(extra.get("channelId") or "").strip()
                if not channel_id.isdigit() or channel_id in known_channels:
                    continue
                room_type = "small" if str(extra.get("type")) == "small" else "main"
                entry["rooms"].append(
                    {
                        "channel_id": channel_id,
                        "server_id": str(extra.get("serverId") or main_server),
                        "room_type": room_type,
                        "room_label": str(extra.get("label") or ("小房间" if room_type == "small" else "公开房间")),
                    }
                )
                known_channels.add(channel_id)
        rows = list(members.values())
        for row in rows:
            row["rooms"].sort(key=lambda item: (0 if item["room_type"] == "main" else 1, item["channel_id"]))
            row["room_count"] = len(row["rooms"])
            row["search"] = f"{row['name']} {row['id']} {row['group']}".lower()
        rows.sort(
            key=lambda row: (
                0 if row["id"] in configured_ids else 1,
                0 if row.get("in_group") else 1,
                _GROUP_ORDER.get(str(row.get("group") or ""), 99),
                str(row.get("name") or ""),
            )
        )
        _catalog_cache = (signature, rows)
        return rows


@router.get("/catalog")
async def catalog(
    response: Response,
    q: str = Query("", max_length=60),
    group: str = Query("", max_length=20),
    limit: int = Query(40, ge=1, le=MAX_CATALOG_PAGE),
    offset: int = Query(0, ge=0),
    _=Depends(require_auth),
):
    _no_store(response)
    rows = _load_catalog()
    query = q.strip().lower()
    group_filter = group.strip()
    if query:
        rows = [row for row in rows if query in row["search"]]
    if group_filter:
        rows = [row for row in rows if row.get("group") == group_filter]
    total = len(rows)
    page = rows[offset : offset + limit]
    public = [
        {
            "id": row["id"],
            "name": row["name"],
            "group": row["group"],
            "in_group": row["in_group"],
            "rooms": row["rooms"],
        }
        for row in page
    ]
    groups = sorted(
        {row.get("group") for row in _load_catalog() if row.get("group")},
        key=lambda value: (_GROUP_ORDER.get(value, 99), value),
    )
    return {"total": total, "offset": offset, "limit": limit, "members": public, "groups": groups}


# ── Recent channels ───────────────────────────────────────────────────────


def _recent_path() -> Path:
    return _state_path("recent.json")


def _recent_rows(account_id: str) -> list[dict[str, Any]]:
    payload = _read_json(_recent_path(), {})
    accounts = payload.get("accounts") if isinstance(payload.get("accounts"), dict) else {}
    rows = accounts.get(account_id) if isinstance(accounts.get(account_id), list) else []
    return [item for item in rows if isinstance(item, dict)][:MAX_RECENT_CHANNELS]


def _record_recent(account_id: str, channel: dict[str, Any]) -> None:
    channel_id = str(channel.get("channel_id") or "")
    if not CHANNEL_ID_RE.fullmatch(channel_id):
        return
    with _state_lock:
        payload = _read_json(_recent_path(), {})
        accounts = payload.get("accounts") if isinstance(payload.get("accounts"), dict) else {}
        rows = [item for item in accounts.get(account_id, []) if isinstance(item, dict)]
        rows = [item for item in rows if str(item.get("channel_id")) != channel_id]
        rows.insert(
            0,
            {
                "channel_id": channel_id,
                "server_id": str(channel.get("server_id") or ""),
                "member_id": str(channel.get("member_id") or ""),
                "member_name": str(channel.get("member_name") or ""),
                "group": str(channel.get("group") or ""),
                "room_type": "small" if channel.get("room_type") == "small" else "main",
                "room_label": str(channel.get("room_label") or ""),
                "last_used_at": _now_iso(),
            },
        )
        accounts[account_id] = rows[:MAX_RECENT_CHANNELS]
        _write_json(_recent_path(), {"accounts": accounts, "updated_at": _now_iso()})


@router.get("/recent")
async def recent_channels(response: Response, account_id: str = "", _=Depends(require_auth)):
    _no_store(response)
    resolved = _resolve_account_id(account_id)
    return {"account_id": resolved, "channels": _recent_rows(resolved)}


class RecentRequest(BaseModel):
    account_id: str = ""
    channel_id: str
    server_id: str = ""
    member_id: str = ""
    member_name: str = ""
    group: str = ""
    room_type: str = "main"
    room_label: str = ""


@router.post("/recent")
async def record_recent(payload: RecentRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    account_id = _resolve_account_id(payload.account_id)
    if not CHANNEL_ID_RE.fullmatch(payload.channel_id):
        raise HTTPException(status_code=422, detail="频道 ID 无效")
    _record_recent(
        account_id,
        {
            "channel_id": payload.channel_id,
            "server_id": payload.server_id,
            "member_id": payload.member_id,
            "member_name": payload.member_name,
            "group": payload.group,
            "room_type": payload.room_type,
            "room_label": payload.room_label,
        },
    )
    return {"channels": _recent_rows(account_id)}


@router.delete("/recent")
async def delete_recent(
    request: Request,
    response: Response,
    channel_id: str = Query(..., min_length=1, max_length=32),
    account_id: str = "",
    _=Depends(require_auth),
):
    _same_origin(request)
    _no_store(response)
    resolved = _resolve_account_id(account_id)
    with _state_lock:
        payload = _read_json(_recent_path(), {})
        accounts = payload.get("accounts") if isinstance(payload.get("accounts"), dict) else {}
        rows = [item for item in accounts.get(resolved, []) if isinstance(item, dict)]
        accounts[resolved] = [item for item in rows if str(item.get("channel_id")) != channel_id]
        _write_json(_recent_path(), {"accounts": accounts, "updated_at": _now_iso()})
    return {"channels": _recent_rows(resolved)}


# ── History ───────────────────────────────────────────────────────────────


def _deleted_path() -> Path:
    return _state_path("deleted.json")


def _deleted_rows(account_id: str, channel_id: str) -> dict[str, dict[str, Any]]:
    payload = _read_json(_deleted_path(), {})
    accounts = payload.get("accounts") if isinstance(payload.get("accounts"), dict) else {}
    channels = accounts.get(account_id) if isinstance(accounts.get(account_id), dict) else {}
    rows = channels.get(channel_id) if isinstance(channels.get(channel_id), dict) else {}
    return {str(key): value for key, value in rows.items() if isinstance(value, dict)}


def _record_deleted(account_id: str, channel_id: str, item: dict[str, Any]) -> dict[str, Any]:
    msg_id = str(item.get("msg_id_client") or "")
    tombstone = {
        "msg_id_client": msg_id,
        "msg_time": int(item.get("msg_time") or 0),
        "deleted_at": _now_iso(),
        "text": str(item.get("text") or "")[:MAX_TEXT_LENGTH],
        "sender_id": str(item.get("sender_id") or account_id),
        "sender_name": str(item.get("sender_name") or ""),
    }
    with _state_lock:
        payload = _read_json(_deleted_path(), {})
        accounts = payload.get("accounts") if isinstance(payload.get("accounts"), dict) else {}
        channels = accounts.get(account_id) if isinstance(accounts.get(account_id), dict) else {}
        rows = channels.get(channel_id) if isinstance(channels.get(channel_id), dict) else {}
        if not isinstance(rows, dict):
            rows = {}
        rows[msg_id] = tombstone
        if len(rows) > 200:
            ordered = sorted(rows.items(), key=lambda pair: int(pair[1].get("msg_time") or 0))
            rows = dict(ordered[-200:])
        channels[channel_id] = rows
        accounts[account_id] = channels
        _write_json(_deleted_path(), {"accounts": accounts, "updated_at": _now_iso()})
    return tombstone


def _merge_deleted(messages: list[dict[str, Any]], account_id: str, channel_id: str) -> list[dict[str, Any]]:
    tombstones = _deleted_rows(account_id, channel_id)
    if not tombstones:
        return messages
    by_id = {}
    for row in messages:
        key = str(row.get("msg_id_client") or row.get("id") or "")
        if key:
            by_id[key] = row
    oldest = min((int(row.get("time") or 0) for row in messages), default=0)
    for msg_id, tombstone in tombstones.items():
        msg_time = int(tombstone.get("msg_time") or 0)
        if oldest and msg_time < oldest:
            continue
        if msg_id in by_id:
            by_id[msg_id]["deleted"] = True
            by_id[msg_id]["deleted_at"] = tombstone.get("deleted_at", "")
            if not by_id[msg_id].get("text"):
                by_id[msg_id]["text"] = tombstone.get("text", "")
            continue
        messages.append(
            {
                "id": msg_id,
                "msg_id_client": msg_id,
                "msg_id_server": "",
                "server_id": "",
                "time": msg_time,
                "type": "DELETED",
                "inner_type": "",
                "sender_id": str(tombstone.get("sender_id") or ""),
                "sender_name": str(tombstone.get("sender_name") or ""),
                "text": str(tombstone.get("text") or ""),
                "reply_text": "",
                "gift_name": "",
                "gift_count": "",
                "media_url": "",
                "channel_id": channel_id,
                "server_id_room": "",
                "deleted": True,
                "deleted_at": tombstone.get("deleted_at", ""),
            }
        )
    messages.sort(key=lambda row: int(row.get("time") or 0))
    return messages


@router.get("/messages")
def messages(
    response: Response,
    channel_id: str = Query(..., min_length=1, max_length=32),
    server_id: str = Query("", max_length=32),
    next_time: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=50),
    account_id: str = "",
    _=Depends(require_auth),
):
    _no_store(response)
    if not CHANNEL_ID_RE.fullmatch(channel_id):
        raise HTTPException(status_code=422, detail="频道 ID 无效")
    resolved = _resolve_account_id(account_id)
    try:
        data = _run_bridge(
            "messenger-history",
            {
                "account_id": resolved,
                "channel_id": channel_id,
                "server_id": server_id,
                "next_time": next_time,
                "limit": limit,
            },
        )
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except BridgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    messages = data.get("messages") if isinstance(data.get("messages"), list) else []
    data["messages"] = _merge_deleted(messages, resolved, channel_id)
    return data


# ── Manual send ───────────────────────────────────────────────────────────


class SendItem(BaseModel):
    channel_id: str
    server_id: str
    text: str


class SendRequest(BaseModel):
    account_id: str = ""
    channel_id: str
    server_id: str
    text: str
    confirm: str
    channel: dict[str, Any] = Field(default_factory=dict)


def _daily_path() -> Path:
    return _state_path("daily.json")


def _daily_sent(account_id: str) -> int:
    payload = _read_json(_daily_path(), {})
    if str(payload.get("date") or "") != _today():
        return 0
    counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
    try:
        return int(counts.get(account_id) or 0)
    except (TypeError, ValueError):
        return 0


def _add_daily_sent(account_id: str, amount: int) -> int:
    with _state_lock:
        payload = _read_json(_daily_path(), {})
        if str(payload.get("date") or "") != _today():
            payload = {"date": _today(), "counts": {}}
        counts = payload.get("counts") if isinstance(payload.get("counts"), dict) else {}
        current = int(counts.get(account_id) or 0) + max(0, amount)
        counts[account_id] = current
        _write_json(_daily_path(), {"date": _today(), "counts": counts, "updated_at": _now_iso()})
        return current


def _append_audit(entry: dict[str, Any]) -> None:
    path = _state_path("audit.jsonl")
    try:
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(path, 0o600)
    except OSError:
        logger.warning("room messenger audit write failed", exc_info=False)


def _sent_log_path() -> Path:
    return _state_path("sent.jsonl")


def _append_sent(entry: dict[str, Any]) -> None:
    path = _sent_log_path()
    try:
        if path.exists() and path.stat().st_size > SENT_LOG_MAX_BYTES:
            backup = path.with_suffix(path.suffix + ".1")
            os.replace(path, backup)
            os.chmod(backup, 0o600)
        line = json.dumps(entry, ensure_ascii=False, separators=(",", ":"))
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(path, 0o600)
    except OSError:
        logger.warning("room messenger sent-log write failed", exc_info=False)


def _read_sent_log(limit: int = 50, account_id: str = "") -> list[dict[str, Any]]:
    path = _sent_log_path()
    try:
        with path.open("r", encoding="utf-8") as handle:
            rows = collections.deque(handle, maxlen=max(50, limit * 4))
    except OSError:
        return []
    result = []
    for line in reversed(rows):
        try:
            item = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(item, dict):
            continue
        if account_id and str(item.get("account_id")) != account_id:
            continue
        result.append(item)
        if len(result) >= limit:
            break
    return result


@router.post("/send")
def send_now(payload: SendRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    if payload.confirm != SEND_CONFIRM_WORD:
        raise HTTPException(status_code=422, detail=f"请输入确认词“{SEND_CONFIRM_WORD}”")
    account_id = _resolve_account_id(payload.account_id)
    if not CHANNEL_ID_RE.fullmatch(payload.channel_id):
        raise HTTPException(status_code=422, detail="频道 ID 无效")
    text = payload.text.strip()
    if not text or len(text) > MAX_TEXT_LENGTH:
        raise HTTPException(status_code=422, detail=f"消息长度必须在 1-{MAX_TEXT_LENGTH} 字之间")
    cap = _limits_payload()["daily_cap"]
    if cap > 0 and _daily_sent(account_id) >= cap:
        raise HTTPException(status_code=429, detail=f"已达到今日发送上限（{cap} 条）")
    msg_id = os.urandom(16).hex()
    try:
        data = _run_bridge(
            "messenger-send",
            {
                "account_id": account_id,
                "gap_seconds": 1,
                "jitter_seconds": 0,
                "timeout_seconds": 120,
                "items": [
                    {
                        "channel_id": payload.channel_id,
                        "server_id": payload.server_id,
                        "text": text,
                        "msg_id_client": msg_id,
                    }
                ],
            },
        )
    except BridgeUnavailable:
        raise HTTPException(status_code=504, detail=PUBLIC_SEND_UNKNOWN)
    except BridgeError as exc:
        _append_audit(
            {
                "at": _now_iso(),
                "kind": "manual",
                "account_id": account_id,
                "channel_id": payload.channel_id,
                "ok": False,
                "error": str(exc),
                "text_length": len(text),
                "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
                "preview": _message_preview(text, 40),
            }
        )
        raise HTTPException(status_code=400, detail=PUBLIC_SEND_FAILED)
    result = (data.get("results") or [{}])[0]
    ok = bool(result.get("ok"))
    error = _safe_error(result.get("error"), "") if not ok else ""
    sent_at = _iso_from_ms(result.get("time"))
    if ok:
        _add_daily_sent(account_id, 1)
    _append_audit(
        {
            "at": _now_iso(),
            "kind": "manual",
            "account_id": account_id,
            "channel_id": payload.channel_id,
            "ok": ok,
            "error": error,
            "msg_id_client": msg_id,
            "sent_at": sent_at,
            "text_length": len(text),
            "text_sha256": hashlib.sha256(text.encode("utf-8")).hexdigest()[:16],
            "preview": _message_preview(text, 40),
        }
    )
    channel_meta = payload.channel if isinstance(payload.channel, dict) else {}
    _append_sent(
        {
            "at": sent_at,
            "source": "manual",
            "account_id": account_id,
            "channel_id": payload.channel_id,
            "member_name": str(channel_meta.get("member_name") or ""),
            "room_label": str(channel_meta.get("room_label") or ""),
            "msg_id_client": msg_id,
            "msg_id_server": str(result.get("msg_id_server") or ""),
            "text": text,
            "text_length": len(text),
            "status": "sent" if ok else "failed",
            "error": error,
            "sent_at": sent_at,
        }
    )
    if ok and payload.channel:
        _record_recent(
            account_id,
            {
                **payload.channel,
                "channel_id": payload.channel_id,
                "server_id": payload.server_id,
            },
        )
    return {
        "ok": ok,
        "error": "" if ok else PUBLIC_SEND_FAILED,
        "msg_id_client": msg_id,
        "daily_sent": _daily_sent(account_id),
        "daily_cap": cap,
    }


class DeleteRequest(BaseModel):
    account_id: str = ""
    channel_id: str
    msg_id_client: str
    msg_time: int
    sender_id: str = ""
    sender_name: str = ""
    text: str = ""
    confirm: str


@router.post("/delete")
def delete_message(payload: DeleteRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    if payload.confirm != DELETE_CONFIRM_WORD:
        raise HTTPException(status_code=422, detail=f"请输入确认词“{DELETE_CONFIRM_WORD}”")
    account_id = _resolve_account_id(payload.account_id)
    if not CHANNEL_ID_RE.fullmatch(payload.channel_id):
        raise HTTPException(status_code=422, detail="频道 ID 无效")
    if not payload.msg_id_client or len(payload.msg_id_client) > 128:
        raise HTTPException(status_code=422, detail="消息 ID 无效")
    if payload.msg_time <= 0:
        raise HTTPException(status_code=422, detail="消息时间无效")
    if payload.sender_id and payload.sender_id != account_id:
        raise HTTPException(status_code=403, detail="只能删除当前账号自己发送的消息")
    try:
        data = _run_bridge(
            "messenger-delete",
            {
                "account_id": account_id,
                "channel_id": payload.channel_id,
                "msg_id_client": payload.msg_id_client,
                "msg_time": payload.msg_time,
                "sender_id": payload.sender_id or account_id,
            },
        )
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except BridgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    deleted = _record_deleted(
        account_id,
        payload.channel_id,
        {
            "msg_id_client": payload.msg_id_client,
            "msg_time": payload.msg_time,
            "sender_id": payload.sender_id or account_id,
            "sender_name": payload.sender_name,
            "text": payload.text,
        },
    )
    _append_audit(
        {
            "at": _now_iso(),
            "kind": "delete",
            "account_id": account_id,
            "channel_id": payload.channel_id,
            "msg_id_client": payload.msg_id_client,
            "ok": True,
            "text_length": len(payload.text),
            "text_sha256": hashlib.sha256(payload.text.encode("utf-8")).hexdigest()[:16],
            "preview": _message_preview(payload.text, 40),
        }
    )
    return {"ok": True, "message": _safe_error(data.get("message"), "删除成功"), "deleted": deleted}


class DeleteBatchItem(BaseModel):
    msg_id_client: str
    msg_time: int
    sender_id: str = ""
    sender_name: str = ""
    text: str = ""


class DeleteBatchRequest(BaseModel):
    account_id: str = ""
    channel_id: str
    items: list[DeleteBatchItem]
    confirm: str


@router.post("/delete-batch")
def delete_messages_batch(payload: DeleteBatchRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    if payload.confirm != DELETE_CONFIRM_WORD:
        raise HTTPException(status_code=422, detail=f"请输入确认词“{DELETE_CONFIRM_WORD}”")
    account_id = _resolve_account_id(payload.account_id)
    if not CHANNEL_ID_RE.fullmatch(payload.channel_id):
        raise HTTPException(status_code=422, detail="频道 ID 无效")
    if not payload.items or len(payload.items) > 50:
        raise HTTPException(status_code=422, detail="单次最多删除 50 条消息")
    for item in payload.items:
        if not item.msg_id_client or len(item.msg_id_client) > 128:
            raise HTTPException(status_code=422, detail="消息 ID 无效")
        if item.msg_time <= 0:
            raise HTTPException(status_code=422, detail="消息时间无效")
        if item.sender_id and item.sender_id != account_id:
            raise HTTPException(status_code=403, detail="只能删除当前账号自己发送的消息")
    try:
        data = _run_bridge(
            "messenger-delete-batch",
            {
                "account_id": account_id,
                "channel_id": payload.channel_id,
                "items": [
                    {
                        "msg_id_client": item.msg_id_client,
                        "msg_time": item.msg_time,
                        "sender_id": item.sender_id or account_id,
                    }
                    for item in payload.items
                ],
            },
        )
    except BridgeUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except BridgeError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    results = data.get("results") if isinstance(data.get("results"), list) else []
    deleted = []
    audit_results = []
    for index, item in enumerate(payload.items):
        result = results[index] if index < len(results) and isinstance(results[index], dict) else {}
        ok = bool(result.get("ok"))
        error = _safe_error(result.get("error"), "删除失败") if not ok else ""
        audit_results.append(
            {
                "msg_id_client": item.msg_id_client,
                "ok": ok,
                "error": error,
                "text_length": len(item.text),
                "preview": _message_preview(item.text, 40),
            }
        )
        if ok:
            deleted.append(
                _record_deleted(
                    account_id,
                    payload.channel_id,
                    {
                        "msg_id_client": item.msg_id_client,
                        "msg_time": item.msg_time,
                        "sender_id": item.sender_id or account_id,
                        "sender_name": item.sender_name,
                        "text": item.text,
                    },
                )
            )
    _append_audit(
        {
            "at": _now_iso(),
            "kind": "delete_batch",
            "account_id": account_id,
            "channel_id": payload.channel_id,
            "count": len(payload.items),
            "results": audit_results,
        }
    )
    return {"ok": True, "results": results, "deleted": deleted}


# ── Jobs ──────────────────────────────────────────────────────────────────


def _jobs_path() -> Path:
    return _state_path("jobs.json")


def _load_jobs() -> dict[str, dict[str, Any]]:
    payload = _read_json(_jobs_path(), {})
    jobs = payload.get("jobs") if isinstance(payload.get("jobs"), dict) else {}
    return {str(key): value for key, value in jobs.items() if isinstance(value, dict)}


def _save_jobs(jobs: dict[str, dict[str, Any]]) -> None:
    ordered = sorted(jobs.items(), key=lambda item: str(item[1].get("created_at") or ""), reverse=True)
    trimmed = dict(ordered[:MAX_JOB_HISTORY])
    _write_json(_jobs_path(), {"jobs": trimmed, "updated_at": _now_iso()})


def _parse_start_at(value: str | None, default_offset: int = 5) -> float:
    text = str(value or "").strip()
    if not text:
        return time.time() + default_offset
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        raise HTTPException(status_code=422, detail="开始时间格式无效")
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=TZ)
    timestamp = parsed.timestamp()
    if timestamp < time.time() - 120:
        raise HTTPException(status_code=422, detail="开始时间不能早于当前时间")
    return timestamp


def _next_daily_timestamp(base: float) -> float:
    """Return the next occurrence of the same local wall-clock time."""
    moment = datetime.fromtimestamp(base, TZ)
    tomorrow = moment + timedelta(days=1)
    return tomorrow.timestamp()


def _job_public(job: dict[str, Any]) -> dict[str, Any]:
    messages = job.get("messages") if isinstance(job.get("messages"), list) else []
    sent = sum(1 for item in messages if isinstance(item, dict) and item.get("status") == "sent")
    failed = sum(1 for item in messages if isinstance(item, dict) and item.get("status") in {"failed", "unknown"})
    return {
        "id": job.get("id"),
        "status": job.get("status"),
        "mode": job.get("mode"),
        "repeat_daily": bool(job.get("repeat_daily")),
        "account_id": job.get("account_id"),
        "channel": job.get("channel") if isinstance(job.get("channel"), dict) else {},
        "interval_seconds": job.get("interval_seconds"),
        "jitter_seconds": job.get("jitter_seconds"),
        "next_run_at": job.get("next_run_at"),
        "next_run_label": (
            datetime.fromtimestamp(float(job.get("next_run_at")), TZ).strftime("%Y-%m-%d %H:%M:%S")
            if job.get("next_run_at")
            else ""
        ),
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
        "last_error": _safe_error(job.get("last_error"), "") if job.get("last_error") else "",
        "total": len(messages),
        "sent": sent,
        "failed": failed,
        "pending": sum(1 for item in messages if isinstance(item, dict) and item.get("status") == "pending"),
        "messages": [
            {
                "index": index,
                "text": str(item.get("text") or ""),
                "status": item.get("status"),
                "sent_at": item.get("sent_at") or "",
                "error": _safe_error(item.get("error"), "") if item.get("error") else "",
            }
            for index, item in enumerate(messages)
            if isinstance(item, dict)
        ],
    }


class JobRequest(BaseModel):
    account_id: str = ""
    channel: dict[str, Any]
    messages: list[str]
    interval_seconds: int = 60
    jitter_seconds: int = 0
    start_at: str = ""
    repeat_daily: bool = False
    confirm: bool = False


@router.get("/jobs")
async def list_jobs(response: Response, account_id: str = "", _=Depends(require_auth)):
    _no_store(response)
    jobs = _load_jobs()
    binding = _binding()
    binding_id = str(binding.get("account_id") or "")
    # 发送计划只展示当前绑定账号；显式 account_id 仅供页面筛选使用。
    target_account = str(account_id or binding_id or "")
    rows = [
        row for row in jobs.values()
        if target_account and str(row.get("account_id")) == target_account
    ]
    rows.sort(key=lambda row: str(row.get("created_at") or ""), reverse=True)
    return {
        "jobs": [_job_public(row) for row in rows],
        "limits": _limits_payload(),
        "daily_sent": _daily_sent(binding_id) if binding_id else 0,
    }


@router.get("/sent-log")
async def sent_log(
    response: Response,
    limit: int = Query(50, ge=1, le=200),
    account_id: str = "",
    _=Depends(require_auth),
):
    _no_store(response)
    resolved = _resolve_account_id(account_id)
    return {
        "account_id": resolved,
        "entries": _read_sent_log(limit, resolved),
    }


@router.post("/jobs")
async def create_job(payload: JobRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    if not payload.confirm:
        raise HTTPException(status_code=422, detail="请确认定时/批量发送计划")
    account_id = _resolve_account_id(payload.account_id)
    limits = _limits_payload()
    channel = payload.channel if isinstance(payload.channel, dict) else {}
    channel_id = str(channel.get("channel_id") or "")
    server_id = str(channel.get("server_id") or "")
    if not CHANNEL_ID_RE.fullmatch(channel_id):
        raise HTTPException(status_code=422, detail="频道 ID 无效")
    if not CHANNEL_ID_RE.fullmatch(server_id):
        raise HTTPException(status_code=422, detail="服务器 ID 无效")
    messages = [str(item).strip() for item in payload.messages if str(item or "").strip()]
    if not messages:
        raise HTTPException(status_code=422, detail="请填写至少一条消息")
    if len(messages) > MAX_JOB_MESSAGES_HARD:
        raise HTTPException(status_code=422, detail=f"单次最多 {MAX_JOB_MESSAGES_HARD} 条消息（技术上限）")
    if limits["max_batch"] > 0 and len(messages) > limits["max_batch"]:
        raise HTTPException(status_code=422, detail=f"单次最多 {limits['max_batch']} 条消息")
    if any(len(item) > MAX_TEXT_LENGTH for item in messages):
        raise HTTPException(status_code=422, detail=f"单条消息不能超过 {MAX_TEXT_LENGTH} 字")
    interval = max(limits["min_interval"], int(payload.interval_seconds or limits["default_interval"]))
    jitter = max(0, int(payload.jitter_seconds or 0))
    if limits["max_jitter"] > 0:
        jitter = min(jitter, limits["max_jitter"])
    # 浮动只能把间隔拉长/缩短，但不得低于页面的最小发送间隔。
    jitter = min(jitter, max(0, interval - limits["min_interval"]))
    start_at = _parse_start_at(payload.start_at)
    repeat_daily = bool(payload.repeat_daily)
    if repeat_daily:
        mode = "daily"
    elif len(messages) > 1:
        mode = "batch"
    else:
        mode = "once"
    job_id = os.urandom(16).hex()
    now = _now_iso()
    job = {
        "id": job_id,
        "account_id": account_id,
        "channel": {
            "channel_id": channel_id,
            "server_id": server_id,
            "member_id": str(channel.get("member_id") or ""),
            "member_name": str(channel.get("member_name") or ""),
            "group": str(channel.get("group") or ""),
            "room_type": "small" if channel.get("room_type") == "small" else "main",
            "room_label": str(channel.get("room_label") or ""),
        },
        "mode": mode,
        "repeat_daily": repeat_daily,
        "messages": [
            {"text": text, "status": "pending", "sent_at": "", "error": ""} for text in messages
        ],
        "interval_seconds": interval,
        "jitter_seconds": jitter,
        "next_run_at": start_at,
        "daily_time": datetime.fromtimestamp(start_at, TZ).strftime("%H:%M:%S") if repeat_daily else "",
        "created_at": now,
        "updated_at": now,
        "status": "scheduled",
        "last_error": "",
        "last_sent_at": 0,
    }
    with _state_lock:
        jobs = _load_jobs()
        jobs[job_id] = job
        _save_jobs(jobs)
    _append_audit(
        {
            "at": now,
            "kind": "job_created",
            "job_id": job_id,
            "account_id": account_id,
            "channel_id": channel_id,
            "mode": mode,
            "total": len(messages),
            "interval": interval,
            "jitter": jitter,
            "repeat_daily": repeat_daily,
            "next_run_at": start_at,
        }
    )
    return {"job": _job_public(job)}


class JobEditRequest(BaseModel):
    messages: list[str]
    interval_seconds: int = 60
    jitter_seconds: int = 0
    start_at: str = ""
    repeat_daily: bool = False
    confirm: bool = False


@router.post("/jobs/{job_id}/edit")
async def edit_job(job_id: str, payload: JobEditRequest, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    if not payload.confirm:
        raise HTTPException(status_code=422, detail="请确认修改发送计划")
    if not JOB_ID_RE.fullmatch(job_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    limits = _limits_payload()
    messages = [str(item).strip() for item in payload.messages if str(item or "").strip()]
    if not messages:
        raise HTTPException(status_code=422, detail="请填写至少一条消息")
    if len(messages) > MAX_JOB_MESSAGES_HARD:
        raise HTTPException(status_code=422, detail=f"单次最多 {MAX_JOB_MESSAGES_HARD} 条消息（技术上限）")
    if limits["max_batch"] > 0 and len(messages) > limits["max_batch"]:
        raise HTTPException(status_code=422, detail=f"单次最多 {limits['max_batch']} 条消息")
    if any(len(item) > MAX_TEXT_LENGTH for item in messages):
        raise HTTPException(status_code=422, detail=f"单条消息不能超过 {MAX_TEXT_LENGTH} 字")
    interval = max(limits["min_interval"], int(payload.interval_seconds or limits["default_interval"]))
    jitter = max(0, int(payload.jitter_seconds or 0))
    if limits["max_jitter"] > 0:
        jitter = min(jitter, limits["max_jitter"])
    jitter = min(jitter, max(0, interval - limits["min_interval"]))
    start_at = _parse_start_at(payload.start_at)
    repeat_daily = bool(payload.repeat_daily)
    if repeat_daily:
        mode = "daily"
    elif len(messages) > 1:
        mode = "batch"
    else:
        mode = "once"
    with _state_lock:
        jobs = _load_jobs()
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="任务不存在")
        if job.get("status") not in {"scheduled", "paused"}:
            raise HTTPException(status_code=409, detail="只有等待中或已暂停的任务可以编辑")
        existing = job.get("messages") if isinstance(job.get("messages"), list) else []
        if any(
            isinstance(item, dict) and item.get("status") in {"sent", "sending", "unknown"}
            for item in existing
        ):
            raise HTTPException(status_code=409, detail="任务已有发送记录，不能再修改消息内容")
        job["messages"] = [
            {"text": text, "status": "pending", "sent_at": "", "error": ""} for text in messages
        ]
        job["mode"] = mode
        job["repeat_daily"] = repeat_daily
        job["interval_seconds"] = interval
        job["jitter_seconds"] = jitter
        job["next_run_at"] = start_at
        job["daily_time"] = (
            datetime.fromtimestamp(start_at, TZ).strftime("%H:%M:%S") if repeat_daily else ""
        )
        job["status"] = "scheduled"
        job["last_error"] = ""
        job["updated_at"] = _now_iso()
        jobs[job_id] = job
        _save_jobs(jobs)
    _append_audit(
        {
            "at": _now_iso(),
            "kind": "job_edited",
            "job_id": job_id,
            "account_id": str(job.get("account_id") or ""),
            "channel_id": str((job.get("channel") or {}).get("channel_id") or ""),
            "total": len(messages),
            "interval": interval,
            "jitter": jitter,
            "repeat_daily": repeat_daily,
            "next_run_at": start_at,
        }
    )
    return {"job": _job_public(job)}


def _job_action(job_id: str, action: str) -> dict[str, Any]:
    if not JOB_ID_RE.fullmatch(job_id):
        raise HTTPException(status_code=404, detail="任务不存在")
    with _state_lock:
        jobs = _load_jobs()
        job = jobs.get(job_id)
        if not job:
            raise HTTPException(status_code=404, detail="任务不存在")
        now = _now_iso()
        if action == "pause":
            if job.get("status") not in {"scheduled", "running"}:
                raise HTTPException(status_code=409, detail="当前任务不能暂停")
            job["status"] = "paused"
        elif action == "resume":
            if job.get("status") not in {"paused", "failed"}:
                raise HTTPException(status_code=409, detail="当前任务不能继续")
            # Definitive failures can be retried; ``unknown`` means the send
            # result was not acknowledged and must not be resent automatically.
            for item in job.get("messages", []):
                if isinstance(item, dict) and item.get("status") == "failed":
                    item["status"] = "pending"
                    item["error"] = ""
            job["status"] = "scheduled"
            job["next_run_at"] = time.time() + 3
            job["last_error"] = ""
        elif action == "cancel":
            if job.get("status") in {"completed", "cancelled"}:
                raise HTTPException(status_code=409, detail="任务已结束")
            job["status"] = "cancelled"
            for item in job.get("messages", []):
                if isinstance(item, dict) and item.get("status") in {"pending", "sending"}:
                    item["status"] = "cancelled"
        else:
            raise HTTPException(status_code=404, detail="未知操作")
        job["updated_at"] = now
        jobs[job_id] = job
        _save_jobs(jobs)
    return _job_public(job)


@router.post("/jobs/{job_id}/pause")
async def pause_job(job_id: str, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    return {"job": _job_action(job_id, "pause")}


@router.post("/jobs/{job_id}/resume")
async def resume_job(job_id: str, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    return {"job": _job_action(job_id, "resume")}


@router.post("/jobs/{job_id}/cancel")
async def cancel_job(job_id: str, request: Request, response: Response, _=Depends(require_auth)):
    _same_origin(request)
    _no_store(response)
    return {"job": _job_action(job_id, "cancel")}


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, response: Response, _=Depends(require_auth)):
    _no_store(response)
    jobs = _load_jobs()
    job = jobs.get(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="任务不存在")
    return {"job": _job_public(job)}


# ── Scheduler ─────────────────────────────────────────────────────────────


def _recover_jobs() -> None:
    """Convert interrupted ``sending`` items to ``unknown`` exactly once."""
    global _scheduler_recovered
    with _state_lock:
        if _scheduler_recovered:
            return
        jobs = _load_jobs()
        changed = False
        for job in jobs.values():
            if job.get("status") == "running":
                job["status"] = "paused"
                job["last_error"] = "网站重启中断发送，请核对记录后手动继续"
                job["updated_at"] = _now_iso()
                changed = True
            for item in job.get("messages", []):
                if isinstance(item, dict) and item.get("status") == "sending":
                    item["status"] = "unknown"
                    item["error"] = "发送结果未知，未自动重发"
                    changed = True
        if changed:
            _save_jobs(jobs)
        _scheduler_recovered = True


def _chunk_size(job: dict[str, Any], pending_count: int, account_id: str) -> int:
    limits = _limits_payload()
    interval = max(1, int(job.get("interval_seconds") or limits["default_interval"]))
    chunk_seconds = max(30, int(getattr(cfg, "ROOM_MESSENGER_CHUNK_SECONDS", 300)))
    by_time = max(1, chunk_seconds // interval)
    cap = limits["daily_cap"]
    remaining = pending_count if cap <= 0 else max(0, cap - _daily_sent(account_id))
    if remaining <= 0:
        return 0
    max_batch = limits["max_batch"] if limits["max_batch"] > 0 else pending_count
    return min(10, max_batch, pending_count, by_time, remaining)


def _run_job(job_id: str) -> None:
    while True:
        with _state_lock:
            jobs = _load_jobs()
            job = jobs.get(job_id)
            if not job or job.get("status") != "running":
                return
            messages = job.get("messages") if isinstance(job.get("messages"), list) else []
            pending = [
                (index, item)
                for index, item in enumerate(messages)
                if isinstance(item, dict) and item.get("status") == "pending"
            ]
            if not pending:
                break
            account_id = str(job.get("account_id") or "")
            chunk_size = _chunk_size(job, len(pending), account_id)
            if chunk_size <= 0:
                job["status"] = "paused"
                job["last_error"] = "已达到今日发送上限，任务已暂停"
                job["updated_at"] = _now_iso()
                jobs[job_id] = job
                _save_jobs(jobs)
                return
            chunk = pending[:chunk_size]
            for _index, item in chunk:
                item["status"] = "sending"
            job["updated_at"] = _now_iso()
            jobs[job_id] = job
            _save_jobs(jobs)
            channel = job.get("channel") if isinstance(job.get("channel"), dict) else {}
            interval = int(job.get("interval_seconds") or 60)
            jitter = int(job.get("jitter_seconds") or 0)
            last_sent_at = float(job.get("last_sent_at") or 0)
            chunk_payload = [
                {
                    "channel_id": str(channel.get("channel_id") or ""),
                    "server_id": str(channel.get("server_id") or ""),
                    "text": str(item.get("text") or ""),
                    "msg_id_client": os.urandom(16).hex(),
                }
                for _index, item in chunk
            ]
            for (_index, item), payload in zip(chunk, chunk_payload):
                item["msg_id_client"] = payload["msg_id_client"]

        # Respect the interval across chunk boundaries (the bridge handles
        # spacing inside a chunk).
        if last_sent_at:
            expected = last_sent_at + interval
            wait_seconds = expected - time.time()
            if wait_seconds > 0:
                time.sleep(min(wait_seconds, interval + 5))
        try:
            data = _run_bridge(
                "messenger-send",
                {
                    "account_id": account_id,
                    "gap_seconds": interval,
                    "jitter_seconds": jitter,
                    "timeout_seconds": min(300, max(30, len(chunk) * interval + 30)),
                    "items": chunk_payload,
                },
            )
            results = data.get("results") if isinstance(data.get("results"), list) else []
        except BridgeUnavailable as exc:
            with _state_lock:
                jobs = _load_jobs()
                job = jobs.get(job_id) or {}
                current = job.get("messages") if isinstance(job.get("messages"), list) else []
                for index, _item in chunk:
                    if 0 <= index < len(current) and isinstance(current[index], dict):
                        current[index]["status"] = "unknown"
                        current[index]["error"] = "发送桥超时或不可用，结果未知"
                job["status"] = "paused"
                job["last_error"] = str(exc)
                job["updated_at"] = _now_iso()
                jobs[job_id] = job
                _save_jobs(jobs)
            return
        except BridgeError as exc:
            with _state_lock:
                jobs = _load_jobs()
                job = jobs.get(job_id) or {}
                current = job.get("messages") if isinstance(job.get("messages"), list) else []
                for index, _item in chunk:
                    if 0 <= index < len(current) and isinstance(current[index], dict):
                        current[index]["status"] = "failed"
                        current[index]["error"] = str(exc)
                rate_limited = _looks_rate_limited(exc)
                job["status"] = "paused" if rate_limited else "failed"
                job["last_error"] = (
                    "疑似口袋48限流，任务已暂停：" + str(exc) if rate_limited else str(exc)
                )
                job["updated_at"] = _now_iso()
                jobs[job_id] = job
                _save_jobs(jobs)
            return

        with _state_lock:
            jobs = _load_jobs()
            job = jobs.get(job_id) or {}
            sent_count = 0
            sent_times: list[int] = []
            current = job.get("messages") if isinstance(job.get("messages"), list) else []
            for offset, (index, _item) in enumerate(chunk):
                result = results[offset] if 0 <= offset < len(results) else {}
                if not (0 <= index < len(current)) or not isinstance(current[index], dict):
                    continue
                target = current[index]
                if bool(result.get("ok")):
                    sent_time = _iso_from_ms(result.get("time"))
                    target["status"] = "sent"
                    target["sent_at"] = sent_time
                    target["error"] = ""
                    sent_count += 1
                    try:
                        sent_ms = int(result.get("time") or 0)
                    except (TypeError, ValueError):
                        sent_ms = 0
                    if sent_ms > 0:
                        sent_times.append(sent_ms)
                else:
                    target["status"] = "failed"
                    target["error"] = _safe_error(result.get("error"), "发送失败")
            if sent_times:
                job["last_sent_at"] = max(sent_times) / 1000.0
            elif sent_count:
                job["last_sent_at"] = time.time()
            else:
                job["last_sent_at"] = float(job.get("last_sent_at") or 0)
            job["updated_at"] = _now_iso()
            job["status"] = job.get("status") or "running"
            jobs[job_id] = job
            _save_jobs(jobs)
            for offset, (index, _item) in enumerate(chunk):
                result = results[offset] if 0 <= offset < len(results) else {}
                target = current[index] if 0 <= index < len(current) and isinstance(current[index], dict) else {}
                sent_at = str(target.get("sent_at") or "") if bool(result.get("ok")) else _now_iso()
                _append_sent(
                    {
                        "at": sent_at,
                        "source": "job",
                        "job_id": job_id,
                        "account_id": account_id,
                        "channel_id": str(channel.get("channel_id") or ""),
                        "member_name": str(channel.get("member_name") or ""),
                        "room_label": str(channel.get("room_label") or ""),
                        "msg_id_client": str(
                            target.get("msg_id_client")
                            or (chunk_payload[offset].get("msg_id_client") if offset < len(chunk_payload) else "")
                            or ""
                        ),
                        "msg_id_server": str(result.get("msg_id_server") or ""),
                        "text": str(
                            target.get("text")
                            or (chunk_payload[offset].get("text") if offset < len(chunk_payload) else "")
                            or ""
                        ),
                        "text_length": len(
                            str(
                                target.get("text")
                                or (chunk_payload[offset].get("text") if offset < len(chunk_payload) else "")
                                or ""
                            )
                        ),
                        "status": "sent" if bool(result.get("ok")) else "failed",
                        "error": "" if bool(result.get("ok")) else _safe_error(result.get("error"), "发送失败"),
                    }
                )
            rate_limited = any(
                not bool(result.get("ok"))
                and _looks_rate_limited(result.get("error"))
                for result in results
                if isinstance(result, dict)
            )
            if rate_limited:
                if sent_count:
                    _add_daily_sent(account_id, sent_count)
                job["status"] = "paused"
                job["last_error"] = "疑似口袋48限流，任务已暂停；请调大间隔后手动继续"
                job["updated_at"] = _now_iso()
                jobs[job_id] = job
                _save_jobs(jobs)
                return
            if sent_count:
                _add_daily_sent(account_id, sent_count)
                _append_audit(
                    {
                        "at": _now_iso(),
                        "kind": "job_chunk",
                        "job_id": job_id,
                        "account_id": account_id,
                        "channel_id": str(channel.get("channel_id") or ""),
                        "sent": sent_count,
                        "failed": len(chunk) - sent_count,
                    }
                )
            if sent_count == 0:
                job["status"] = "paused"
                job["last_error"] = "本批发送全部失败，任务已暂停"
                jobs[job_id] = job
                _save_jobs(jobs)
                return

    for _attempt in range(4):
        with _state_lock:
            jobs = _load_jobs()
            job = jobs.get(job_id)
            if not job or job.get("status") != "running":
                return
            messages = job.get("messages") if isinstance(job.get("messages"), list) else []
            if any(isinstance(item, dict) and item.get("status") in {"pending", "sending"} for item in messages):
                return
            if job.get("repeat_daily"):
                for item in messages:
                    if isinstance(item, dict):
                        item["status"] = "pending"
                        item["sent_at"] = ""
                        item["error"] = ""
                base = float(job.get("next_run_at") or time.time())
                next_run = _next_daily_timestamp(base)
                while next_run <= time.time():
                    next_run = _next_daily_timestamp(next_run)
                job["next_run_at"] = next_run
                job["status"] = "scheduled"
                job["updated_at"] = _now_iso()
            else:
                job["status"] = "completed"
                job["updated_at"] = _now_iso()
            jobs[job_id] = job
            _save_jobs(jobs)
            return


def _scheduler_tick() -> None:
    _recover_jobs()
    now = time.time()
    with _state_lock:
        jobs = _load_jobs()
        candidates = [
            job
            for job in jobs.values()
            if job.get("status") == "scheduled" and float(job.get("next_run_at") or 0) <= now
        ]
        if not candidates:
            return
        job = min(candidates, key=lambda item: float(item.get("next_run_at") or 0))
        job_id = str(job.get("id") or "")
        if job.get("repeat_daily") and now - float(job.get("next_run_at") or 0) > 3600:
            base = float(job.get("next_run_at") or now)
            next_run = _next_daily_timestamp(base)
            while next_run <= now:
                next_run = _next_daily_timestamp(next_run)
            job["next_run_at"] = next_run
            job["last_error"] = "错过计划时间，已顺延到下一次"
            job["updated_at"] = _now_iso()
            jobs[job_id] = job
            _save_jobs(jobs)
            return
        job["status"] = "running"
        job["updated_at"] = _now_iso()
        jobs[job_id] = job
        _save_jobs(jobs)
    try:
        _run_job(job_id)
    except Exception:
        logger.exception("room messenger job failed: %s", job_id)
        with _state_lock:
            jobs = _load_jobs()
            job = jobs.get(job_id) or {}
            job["status"] = "paused"
            job["last_error"] = "任务执行异常，已暂停"
            job["updated_at"] = _now_iso()
            jobs[job_id] = job
            _save_jobs(jobs)


def _scheduler_loop() -> None:
    while True:
        try:
            _scheduler_tick()
        except Exception:
            logger.exception("room messenger scheduler tick failed")
        time.sleep(2)


def start_scheduler() -> bool:
    global _scheduler_started
    if not cfg.ROOM_MESSENGER_ENABLED:
        return False
    with _state_lock:
        if _scheduler_started:
            return True
        _scheduler_started = True
    _state_dir()
    thread = threading.Thread(target=_scheduler_loop, name="room-messenger-scheduler", daemon=True)
    thread.start()
    return True
