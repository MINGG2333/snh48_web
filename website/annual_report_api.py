"""Password-protected Pocket48 annual relationship report lookup API.

Tencent serves the official public ``view_report`` / ``star_list`` endpoints
through the local privileged bridge using an account-pool token.  Aliyun has no
direct Pocket48 access (CDN 403 on its egress) and forwards the same read-only
actions through the existing shared-state SSH bridge to Tencent.
"""

from __future__ import annotations

import hmac
import json
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Query, Request, Response, status
from pydantic import BaseModel

from website import config as cfg
from website import identity_index
from website import password_session
from website.rate_limiter import (
    check_admin_login_limit,
    check_annual_report_query_limit,
    check_annual_report_user_suggest_limit,
    get_client_ip,
)

router = APIRouter(prefix="/api/annual-report", tags=["年度关系报告查询"])
AUTH_COOKIE = "annual_report_auth"
AUTH_COOKIE_PATH = "/api/annual-report"
AUTH_COOKIE_MAX_AGE = password_session.cookie_max_age()
ID_RE = re.compile(r"^[1-9]\d{0,19}$")
BRIDGE_TIMEOUT_SECONDS = 35
MAX_CACHE_ENTRIES = 512
REPORT_FIELDS = (
    "firstFollow",
    "nickname",
    "starName",
    "registerDate",
    "registerDays",
    "imSpeakNum",
    "barragePayNum",
    "idolAnswerNum",
    "idolAnswerReplyNum",
    "idolAnswerRate",
    "idolAnswerWaitTime",
    "idolAnswerFastestTime",
    "idolAnswerYearFirstDate",
    "idolAnswerMaxMoney",
    "yearSpendMoney",
    "monthSpendMax",
    "monthSpendMoney",
    "singleSpendMax",
    "singleSpendMaxDate",
    "singleSpendMaxScene",
    "zxVoteNum",
    "followDays",
    "firstImSpeakDate",
    "interactTotalNum",
    "relationship",
    "relationshipImg",
    "fanPersonality",
)

_cache_lock = threading.Lock()
_view_cache: dict[tuple[str, str], tuple[float, dict[str, Any]]] = {}
_stars_cache: dict[str, Any] = {"at": 0.0, "stars": []}


class UpstreamUnavailable(RuntimeError):
    """The Pocket48 lookup relay is unavailable or returned invalid data."""


class LoginRequest(BaseModel):
    password: str


def _token(password: str) -> str:
    return password_session.cookie_token(password, context="annual-report")


def _no_store(response: Response) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Pragma"] = "no-cache"


def _require_enabled() -> None:
    if not cfg.ANNUAL_REPORT_PASSWORD:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="年度关系报告查询页未启用",
        )


def require_auth(
    request: Request,
    annual_report_auth: str = Cookie(None, alias=AUTH_COOKIE),
    x_annual_report_password: str = Header(None, alias="X-Annual-Report-Password"),
):
    _require_enabled()
    expected = cfg.ANNUAL_REPORT_PASSWORD
    if annual_report_auth and hmac.compare_digest(annual_report_auth, _token(expected)):
        return True
    if x_annual_report_password and hmac.compare_digest(expected, x_annual_report_password):
        return True
    if not password_session.password_was_submitted(x_annual_report_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="需要密码")
    check_admin_login_limit(
        get_client_ip(request),
        "年度关系报告查询页密码尝试过于频繁，请稍后再试",
        group="annual-report",
    )
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="密码错误")


@router.post("/login")
def login(payload: LoginRequest, request: Request, response: Response):
    _require_enabled()
    expected = cfg.ANNUAL_REPORT_PASSWORD
    if not hmac.compare_digest(payload.password, expected):
        check_admin_login_limit(
            get_client_ip(request),
            "年度关系报告查询页密码尝试过于频繁，请稍后再试",
            group="annual-report",
        )
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="密码错误")
    response.set_cookie(
        key=AUTH_COOKIE,
        value=_token(expected),
        max_age=AUTH_COOKIE_MAX_AGE,
        path=AUTH_COOKIE_PATH,
        httponly=True,
        secure=cfg.SECURE_COOKIES,
        samesite="strict",
    )
    _no_store(response)
    return {"verified": True}


@router.post("/logout")
def logout(response: Response):
    response.delete_cookie(
        key=AUTH_COOKIE,
        path=AUTH_COOKIE_PATH,
        httponly=True,
        secure=cfg.SECURE_COOKIES,
        samesite="strict",
    )
    _no_store(response)
    return {"verified": False}


@router.get("/verify")
def verify_login(response: Response, _=Depends(require_auth)):
    _no_store(response)
    return {"verified": True}


def _run_local_bridge(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    command_name = f"annual-report-{action}"
    prefix = tuple(getattr(cfg, "FLIP_CARDS_ACCOUNT_ADMIN_COMMAND", ()) or ())
    if prefix:
        command_line = [*prefix, command_name]
    else:
        script = Path(str(cfg.FLIP_CARDS_ACCOUNT_ADMIN_SCRIPT))
        if not script.is_file():
            raise UpstreamUnavailable("查询桥未就绪")
        command_line = [
            str(cfg.FLIP_CARDS_ACCOUNT_ADMIN_PYTHON),
            str(script),
            command_name,
        ]
    try:
        proc = subprocess.run(
            command_line,
            input=json.dumps(payload, ensure_ascii=False),
            capture_output=True,
            text=True,
            timeout=BRIDGE_TIMEOUT_SECONDS,
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise UpstreamUnavailable("查询桥响应超时") from exc
    except OSError as exc:
        raise UpstreamUnavailable("查询桥暂时不可用") from exc
    stdout = (proc.stdout or "").strip()
    parsed: Any = None
    if stdout:
        try:
            parsed = json.loads(stdout.splitlines()[-1])
        except json.JSONDecodeError:
            parsed = None
    if not isinstance(parsed, dict):
        raise UpstreamUnavailable("查询桥返回异常")
    return parsed


def _call_upstream(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    if cfg.SHARED_STATE_SYNC_ENABLED and not cfg.SHARED_STATE_IS_PRIMARY:
        from website.shared_runtime_state import SharedStatePeerError, peer_command

        try:
            response = peer_command(
                "annual-report",
                {"action": action, "payload": payload},
                timeout_seconds=BRIDGE_TIMEOUT_SECONDS,
            )
        except SharedStatePeerError as exc:
            raise UpstreamUnavailable(str(exc)) from exc
        if not isinstance(response, dict):
            raise UpstreamUnavailable("查询转发返回异常")
        return response
    return _run_local_bridge(action, payload)


def _upstream_result(action: str, payload: dict[str, Any]) -> dict[str, Any]:
    data = _call_upstream(action, payload)
    if not isinstance(data, dict) or data.get("ok") is not True:
        raise UpstreamUnavailable("查询服务暂时不可用")
    return data


def _share_url(report_user_id: str, star_id: str) -> str:
    return (
        "https://h5.48.cn/2026apppage/christmas/report.html"
        f"?starId={star_id}&reportUserId={report_user_id}"
    )


def _public_report(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    report = {field: raw.get(field) for field in REPORT_FIELDS}
    image = str(report.get("relationshipImg") or "").strip()
    report["relationshipImg"] = (
        image if image.startswith("https://source.48.cn/") else ""
    )
    if not report.get("nickname") and not report.get("starName"):
        return None
    return report


def _public_stars(raw: Any) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    stars: list[dict[str, str]] = []
    seen: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            continue
        star_id = str(item.get("starId") or "").strip()
        star_name = " ".join(str(item.get("starName") or "").split())[:60]
        avatar = str(item.get("starAvatar") or "").strip()
        if not ID_RE.fullmatch(star_id) or not star_name or star_id in seen:
            continue
        if not avatar.startswith(("https://", "http://")):
            avatar = ""
        seen.add(star_id)
        stars.append(
            {"starId": star_id, "starName": star_name, "starAvatar": avatar}
        )
    return stars


@router.get("/users")
def suggest_users(
    request: Request,
    response: Response,
    q: str = Query("", max_length=80),
    limit: int = Query(12, ge=1, le=20),
    _=Depends(require_auth),
):
    """Suggest Pocket48 users from the local identity library."""
    _no_store(response)
    check_annual_report_user_suggest_limit(get_client_ip(request))
    generated_at = str(identity_index.redblue_index().get("generated_at") or "")
    users = identity_index.search_users(q, limit=limit)
    return {
        "ok": True,
        "available": bool(generated_at),
        "generated_at": generated_at,
        "users": users,
    }


@router.get("/stars")
def list_stars(response: Response, _=Depends(require_auth)):
    _no_store(response)
    now = time.monotonic()
    ttl = max(0, int(getattr(cfg, "ANNUAL_REPORT_STARS_CACHE_SECONDS", 3600)))
    with _cache_lock:
        cached = list(_stars_cache.get("stars") or [])
        cached_at = float(_stars_cache.get("at") or 0.0)
    if cached and ttl > 0 and now - cached_at < ttl:
        return {"ok": True, "stars": cached}
    try:
        data = _upstream_result("stars", {})
    except UpstreamUnavailable as exc:
        if cached:
            return {"ok": True, "stars": cached, "stale": True}
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="小偶像列表暂时无法加载，请稍后再试",
        ) from exc
    stars = _public_stars(data.get("stars"))
    if not stars:
        if cached:
            return {"ok": True, "stars": cached, "stale": True}
        raise HTTPException(
            status_code=status.HTTP_502_BAD_GATEWAY,
            detail="小偶像列表返回异常，请稍后再试",
        )
    with _cache_lock:
        _stars_cache["at"] = time.monotonic()
        _stars_cache["stars"] = stars
    return {"ok": True, "stars": stars}


@router.get("/view")
def get_annual_report(
    request: Request,
    response: Response,
    report_user_id: str = Query(""),
    star_id: str = Query(""),
    _=Depends(require_auth),
):
    _no_store(response)
    check_annual_report_query_limit(get_client_ip(request))
    report_user_id = report_user_id.strip()
    star_id = star_id.strip()
    if not ID_RE.fullmatch(report_user_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="请输入有效的用户口袋号",
        )
    if not ID_RE.fullmatch(star_id):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="请选择有效的小偶像",
        )

    cache_key = (report_user_id, star_id)
    cache_ttl = max(0, int(getattr(cfg, "ANNUAL_REPORT_CACHE_SECONDS", 300)))
    if cache_ttl > 0:
        with _cache_lock:
            hit = _view_cache.get(cache_key)
            if hit and time.monotonic() - hit[0] < cache_ttl:
                return hit[1]

    try:
        data = _upstream_result(
            "view",
            {"reportUserId": report_user_id, "starId": star_id},
        )
    except UpstreamUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="查询服务暂时不可用，请稍后再试",
        ) from exc

    if data.get("found") is True:
        report = _public_report(data.get("report"))
        if report is None:
            raise HTTPException(
                status_code=status.HTTP_502_BAD_GATEWAY,
                detail="查询服务返回异常，请稍后再试",
            )
        result: dict[str, Any] = {
            "ok": True,
            "found": True,
            "report": report,
            "shareUrl": _share_url(report_user_id, star_id),
        }
    else:
        message = str(data.get("message") or "年度报告尚未分享，不可查看！").strip()[:120]
        if "尚未分享" not in message and "不可查看" not in message:
            message = "年度报告尚未分享，不可查看！"
        result = {"ok": True, "found": False, "message": message}
        cache_ttl = min(cache_ttl, 30)

    if cache_ttl > 0:
        with _cache_lock:
            if len(_view_cache) >= MAX_CACHE_ENTRIES:
                _view_cache.clear()
            _view_cache[cache_key] = (time.monotonic(), result)
    return result
