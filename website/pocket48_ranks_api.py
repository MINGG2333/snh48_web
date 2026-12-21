"""Pocket48 leaderboard page API (password reuses score page by default).

Serves three derived datasets generated on the fan-hub collection node:

* member room weekly fan chicken-leg ranks (``pocket48_ranks/members``)
* all-member weekly/monthly chicken-leg totals (``all_members/chicken_board.json``)
* official public-performance MVP monthly ranks (``pocket48_ranks/mvp_monthly``)

Only compact derived JSON is read; raw archives and Pocket48 credentials stay on
the collection node.
"""
from __future__ import annotations

import hmac
import json
import re
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Cookie, Depends, Header, HTTPException, Query, Request, Response, status

from website import config as cfg
from website import password_session
from website.rate_limiter import check_admin_login_limit, get_client_ip

router = APIRouter(prefix="/api/pocket48-ranks", tags=["口袋48榜单"])
AUTH_COOKIE = "pocket48_ranks_auth"
AUTH_COOKIE_PATH = "/api/pocket48-ranks"
WEEK_KEY_RE = re.compile(r"^\d{4}-W\d{2}$")
BJ_TZ = timezone(timedelta(hours=8))

_cache_lock = threading.Lock()
_file_cache: dict[str, tuple[int, dict[str, Any]]] = {}


def verify_pocket48_ranks_password(
    request: Request,
    x_pocket48_ranks_password: str = Header(None, alias="X-Pocket48-Ranks-Password"),
    pocket48_ranks_auth: str = Cookie(None, alias=AUTH_COOKIE),
):
    """Verify via HttpOnly cookie (or legacy password header)."""
    expected = cfg.POCKET48_RANKS_PASSWORD
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="口袋48榜单页未启用",
        )
    if pocket48_ranks_auth and hmac.compare_digest(
        pocket48_ranks_auth,
        password_session.cookie_token(expected, context="pocket48-ranks"),
    ):
        return True
    if x_pocket48_ranks_password and hmac.compare_digest(
        expected, x_pocket48_ranks_password
    ):
        return True
    if not password_session.password_was_submitted(x_pocket48_ranks_password):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="需要密码")
    check_pocket48_ranks_login_limit(request)
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="密码错误")


def check_pocket48_ranks_login_limit(request: Request) -> None:
    check_admin_login_limit(
        get_client_ip(request),
        "口袋48榜单页密码尝试过于频繁，请稍后再试",
        group="pocket48-ranks",
    )


@router.get("/verify")
def verify_pocket48_ranks_login(
    response: Response,
    _=Depends(verify_pocket48_ranks_password),
):
    response.headers["Cache-Control"] = "no-store"
    return {"verified": True}


@router.post("/login")
def login_pocket48_ranks(payload: dict[str, Any], response: Response, request: Request):
    expected = cfg.POCKET48_RANKS_PASSWORD
    if not expected:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="口袋48榜单页未启用")
    supplied = str(payload.get("password") or "")
    if not hmac.compare_digest(supplied, expected):
        check_pocket48_ranks_login_limit(request)
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="密码错误")
    response.set_cookie(
        key=AUTH_COOKIE,
        value=password_session.cookie_token(expected, context="pocket48-ranks"),
        max_age=password_session.cookie_max_age(),
        path=AUTH_COOKIE_PATH,
        httponly=True,
        secure=cfg.SECURE_COOKIES,
        samesite="strict",
    )
    response.headers["Cache-Control"] = "no-store"
    return {"verified": True}


@router.post("/logout")
def logout_pocket48_ranks(response: Response):
    response.delete_cookie(AUTH_COOKIE, path=AUTH_COOKIE_PATH)
    response.headers["Cache-Control"] = "no-store"
    return {"verified": False}


def _load_json_file(path: Path, *, label: str, allow_missing: bool = False) -> dict[str, Any] | None:
    try:
        mtime = path.stat().st_mtime_ns
    except OSError:
        if allow_missing:
            return None
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"{label}数据未生成",
        )
    key = str(path)
    with _cache_lock:
        cached = _file_cache.get(key)
        if cached and cached[0] == mtime:
            return cached[1]
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"{label}数据读取失败",
        ) from exc
    if not isinstance(doc, dict):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"{label}数据格式无效",
        )
    with _cache_lock:
        _file_cache[key] = (mtime, doc)
    return doc


def _members_doc(allow_missing: bool = False) -> dict[str, Any] | None:
    return _load_json_file(
        Path(cfg.POCKET48_RANKS_MEMBERS_PATH),
        label="成员周榜",
        allow_missing=allow_missing,
    )


def _chicken_doc(allow_missing: bool = False) -> dict[str, Any] | None:
    return _load_json_file(
        Path(cfg.ALL_MEMBERS_CHICKEN_BOARD_PATH),
        label="全员鸡腿榜",
        allow_missing=allow_missing,
    )


def _mvp_doc(allow_missing: bool = False) -> dict[str, Any] | None:
    return _load_json_file(
        Path(cfg.POCKET48_RANKS_MVP_PATH),
        label="公演MVP月榜",
        allow_missing=allow_missing,
    )


def _official_weekly_doc(allow_missing: bool = False) -> dict[str, Any] | None:
    return _load_json_file(
        Path(cfg.POCKET48_RANKS_OFFICIAL_WEEKLY_PATH),
        label="官方成员周榜",
        allow_missing=allow_missing,
    )


def _official_week_index(doc: dict[str, Any]) -> list[dict[str, Any]]:
    weeks = []
    for item in doc.get("weeks") or []:
        if not isinstance(item, dict) or not item.get("week_rank_id"):
            continue
        weeks.append(
            {
                "week_rank_id": int(item.get("week_rank_id") or 0),
                "week_rank_name": str(item.get("week_rank_name") or ""),
                "start": str(item.get("start") or ""),
                "end": str(item.get("end") or ""),
                "member_count": len(item.get("members") or []),
            }
        )
    weeks.sort(key=lambda item: item["week_rank_id"], reverse=True)
    return weeks


def _member_weeks() -> list[str]:
    weeks: set[str] = set()
    current = _members_doc(allow_missing=True)
    if current and current.get("week_key"):
        weeks.add(str(current["week_key"]))
    weekly_dir = Path(cfg.POCKET48_RANKS_MEMBERS_WEEKLY_DIR)
    try:
        for path in weekly_dir.glob("*.json"):
            if WEEK_KEY_RE.match(path.stem):
                weeks.add(path.stem)
    except OSError:
        pass
    return sorted(weeks, reverse=True)


def _member_public(member: dict[str, Any]) -> dict[str, Any]:
    return {
        "member_id": str(member.get("member_id") or ""),
        "member_name": str(member.get("name") or member.get("member_id") or ""),
        "group": str(member.get("group") or ""),
        "team": str(member.get("team") or ""),
        "team_label": str(member.get("team_label") or ""),
    }


def _period_index(periods: dict[str, Any], period: str) -> list[dict[str, Any]]:
    bucket = periods.get(period) if isinstance(periods, dict) else None
    if not isinstance(bucket, dict):
        return []
    items = []
    for key in sorted(bucket, reverse=True):
        value = bucket.get(key)
        if not isinstance(value, dict):
            continue
        items.append(
            {
                "key": key,
                "start": str(value.get("start") or ""),
                "end": str(value.get("end") or ""),
                "member_count": int(value.get("member_count") or 0),
                "total": value.get("total", 0),
            }
        )
    return items


@router.get("/overview")
def get_overview(response: Response, _=Depends(verify_pocket48_ranks_password)):
    response.headers["Cache-Control"] = "no-store"
    members = _members_doc(allow_missing=True)
    chicken = _chicken_doc(allow_missing=True)
    official = _official_weekly_doc(allow_missing=True)
    mvp = _mvp_doc(allow_missing=True)
    member_payload: dict[str, Any] = {"available": bool(members)}
    if members:
        roster = []
        for member_id, entry in (members.get("members") or {}).items():
            if not isinstance(entry, dict):
                continue
            roster.append(
                {
                    **_member_public({**entry, "member_id": member_id}),
                    "ok": bool(entry.get("ok")),
                    "stale": bool(entry.get("stale")),
                }
            )
        roster.sort(
            key=lambda item: (
                item["group"],
                item["team_label"],
                item["member_name"],
                item["member_id"],
            )
        )
        member_payload.update(
            {
                "generated_at": str(members.get("generated_at") or ""),
                "week_key": str(members.get("week_key") or ""),
                "week_start": str(members.get("week_start") or ""),
                "week_end": str(members.get("week_end") or ""),
                "member_count": int(members.get("roster_count") or len(roster)),
                "success_count": int(members.get("success_count") or 0),
                "failed_count": int(members.get("failed_count") or 0),
                "weeks": _member_weeks(),
                "roster": roster,
            }
        )
    chicken_payload: dict[str, Any] = {"available": bool(chicken)}
    if chicken:
        periods = chicken.get("periods") if isinstance(chicken.get("periods"), dict) else {}
        chicken_payload.update(
            {
                "generated_at": str(chicken.get("generated_at") or ""),
                "coverage": chicken.get("coverage") or {},
                "gift_price_source": chicken.get("gift_price_source") or {},
                "unpriced": chicken.get("unpriced") or [],
                "weeks": _period_index(periods, "weeks"),
                "months": _period_index(periods, "months"),
            }
        )
    official_payload: dict[str, Any] = {"available": bool(official)}
    if official:
        official_weeks = _official_week_index(official)
        official_payload.update(
            {
                "generated_at": str(official.get("generated_at") or ""),
                "unit": str(official.get("unit") or "melee"),
                "note": str(official.get("note") or ""),
                "latest_week_rank_id": int(
                    official.get("latest_week_rank_id")
                    or (official_weeks[0]["week_rank_id"] if official_weeks else 0)
                ),
                "weeks": official_weeks,
            }
        )
    mvp_payload: dict[str, Any] = {"available": bool(mvp)}
    if mvp:
        teams = []
        latest_month = ""
        for team in mvp.get("teams") or []:
            if not isinstance(team, dict):
                continue
            months = []
            for month in team.get("months") or []:
                if not isinstance(month, dict) or not month.get("date"):
                    continue
                months.append(
                    {
                        "date": str(month.get("date")),
                        "title": str(month.get("title") or ""),
                        "member_count": len(month.get("members") or []),
                    }
                )
            if months:
                latest_month = max(latest_month, str(months[0].get("date") or ""))
            teams.append(
                {
                    "team_id": str(team.get("team_id") or ""),
                    "team_name": str(team.get("team_name") or ""),
                    "months": months,
                }
            )
        mvp_payload.update(
            {
                "generated_at": str(mvp.get("generated_at") or ""),
                "teams": teams,
                "latest_month": latest_month,
            }
        )
    return {
        "members": member_payload,
        "chicken": chicken_payload,
        "official_weekly": official_payload,
        "mvp": mvp_payload,
    }


@router.get("/chicken")
def get_chicken(
    response: Response,
    period: str = Query("week"),
    key: str = Query(""),
    _=Depends(verify_pocket48_ranks_password),
):
    response.headers["Cache-Control"] = "no-store"
    if period not in {"week", "month"}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="无效的榜单周期")
    doc = _chicken_doc()
    periods = doc.get("periods") if isinstance(doc.get("periods"), dict) else {}
    bucket_name = "weeks" if period == "week" else "months"
    bucket = periods.get(bucket_name) if isinstance(periods.get(bucket_name), dict) else {}
    if not bucket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="暂无该周期榜单数据")
    available = sorted(bucket, reverse=True)
    selected_key = key.strip() or available[0]
    if selected_key not in bucket:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该周期榜单不存在")
    selected = bucket.get(selected_key) if isinstance(bucket.get(selected_key), dict) else {}
    members_meta = doc.get("members") if isinstance(doc.get("members"), dict) else {}
    rows = []
    for index, item in enumerate(selected.get("members") or [], start=1):
        if not isinstance(item, dict):
            continue
        member_id = str(item.get("member_id") or "")
        meta = members_meta.get(member_id) if isinstance(members_meta.get(member_id), dict) else {}
        rows.append(
            {
                "rank": index,
                "member_id": member_id,
                "member_name": str(meta.get("member_name") or member_id),
                "group": str(meta.get("group") or ""),
                "team": str(meta.get("team") or ""),
                "team_label": str(meta.get("team_label") or ""),
                "room": item.get("room", 0),
                "live": item.get("live", 0),
                "total": item.get("total", 0),
            }
        )
    return {
        "generated_at": str(doc.get("generated_at") or ""),
        "coverage": doc.get("coverage") or {},
        "gift_price_source": doc.get("gift_price_source") or {},
        "unpriced": doc.get("unpriced") or [],
        "period": period,
        "key": selected_key,
        "start": str(selected.get("start") or ""),
        "end": str(selected.get("end") or ""),
        "member_count": int(selected.get("member_count") or len(rows)),
        "total": selected.get("total", 0),
        "available": _period_index(periods, bucket_name),
        "rows": rows,
    }


@router.get("/member-weekly")
def get_member_weekly(
    response: Response,
    member_id: str = Query(""),
    week: str = Query(""),
    _=Depends(verify_pocket48_ranks_password),
):
    response.headers["Cache-Control"] = "no-store"
    member_id = member_id.strip()
    if not member_id:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="缺少成员ID")
    current = _members_doc()
    current_week = str(current.get("week_key") or "")
    archived = False
    doc = current
    week_key = current_week
    if week and week != current_week:
        if not WEEK_KEY_RE.match(week):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="无效的周标识")
        archive_path = Path(cfg.POCKET48_RANKS_MEMBERS_WEEKLY_DIR) / f"{week}.json"
        doc = _load_json_file(archive_path, label="成员周榜历史")
        archived = True
        week_key = week
    entry = (doc.get("members") or {}).get(member_id)
    if not isinstance(entry, dict):
        if doc.get("legacy_import"):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="该历史周由旧自动化记录导入，仅包含陈嘉仪的快照",
            )
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未找到该成员周榜数据")
    fans = []
    for fan in entry.get("fans") or []:
        if not isinstance(fan, dict):
            continue
        fans.append(
            {
                "rank_num": int(fan.get("rank_num") or len(fans) + 1),
                "user_id": str(fan.get("user_id") or ""),
                "nickname": str(fan.get("nickname") or "匿名"),
                "total_charm": fan.get("total_charm", 0),
            }
        )
    return {
        "generated_at": str(doc.get("generated_at") or ""),
        "week_key": week_key,
        "week_start": str(doc.get("week_start") or ""),
        "week_end": str(doc.get("week_end") or ""),
        "archived": archived,
        "legacy_import": bool(doc.get("legacy_import")),
        "member": {
            **_member_public({**entry, "member_id": member_id}),
            "ok": bool(entry.get("ok")),
            "stale": bool(entry.get("stale")),
            "observed_at": str(entry.get("observed_at") or ""),
            "rank_count": int(entry.get("rank_count") or len(fans)),
            "total_charm": entry.get("total_charm", 0),
        },
        "fans": fans,
        "weeks": _member_weeks(),
    }


@router.get("/official-weekly")
def get_official_weekly(
    response: Response,
    week_rank_id: str = Query(""),
    _=Depends(verify_pocket48_ranks_password),
):
    response.headers["Cache-Control"] = "no-store"
    doc = _official_weekly_doc()
    weeks_index = _official_week_index(doc)
    if not weeks_index:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="暂无官方成员周榜数据")
    selected_id = 0
    if week_rank_id.strip():
        try:
            selected_id = int(week_rank_id.strip())
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="无效的周ID",
            ) from exc
    if selected_id <= 0:
        selected_id = weeks_index[0]["week_rank_id"]
    week = next(
        (
            item
            for item in doc.get("weeks") or []
            if isinstance(item, dict) and int(item.get("week_rank_id") or 0) == selected_id
        ),
        None,
    )
    if not isinstance(week, dict):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="该官方周榜不存在")
    rows = []
    for row in week.get("members") or []:
        if not isinstance(row, dict):
            continue
        rows.append(
            {
                "rank": int(row.get("rank") or len(rows) + 1),
                "member_id": str(row.get("member_id") or ""),
                "name": str(row.get("name") or row.get("nickname") or ""),
                "nickname": str(row.get("nickname") or ""),
                "melee": row.get("melee", 0),
                "top_fan_user_id": str(row.get("top_fan_user_id") or ""),
                "top_fan_nickname": str(row.get("top_fan_nickname") or ""),
            }
        )
    return {
        "generated_at": str(doc.get("generated_at") or ""),
        "unit": str(doc.get("unit") or "melee"),
        "note": str(doc.get("note") or ""),
        "week": {
            "week_rank_id": int(week.get("week_rank_id") or 0),
            "week_rank_name": str(week.get("week_rank_name") or ""),
            "start": str(week.get("start") or ""),
            "end": str(week.get("end") or ""),
            "members": rows,
        },
        "weeks": weeks_index,
    }


@router.get("/mvp")
def get_mvp(response: Response, _=Depends(verify_pocket48_ranks_password)):
    response.headers["Cache-Control"] = "no-store"
    doc = _mvp_doc()
    return {
        "generated_at": str(doc.get("generated_at") or ""),
        "timezone": str(doc.get("timezone") or "Asia/Shanghai"),
        "source": str(doc.get("source") or ""),
        "teams": doc.get("teams") or [],
    }
