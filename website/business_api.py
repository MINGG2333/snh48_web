"""应援会业务管理页 API。

数据含暗账粉丝名单，腾讯云权威，通过 shared_runtime_state 复制到阿里云；
阿里云页面独立读取副本，写操作经 peer 转发腾讯云。
初始数据由 snh48-fan-hub 的 scripts/data/init_business_tasks.py 从业务清单导入，
之后本页是唯一数据源。
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from fastapi import APIRouter, Depends, File, Header, HTTPException, Query, Request, Response, UploadFile, status
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from pathlib import Path

from website import config as cfg
from website import identity_index
from website.maintenance import ensure_writable
from website.rate_limiter import check_admin_login_limit, get_client_ip
from website.shared_runtime_state import (
    SharedStateError,
    SharedStatePeerError,
    execute_mutation,
    load_document,
    peer_command,
    register_mutator,
)

router = APIRouter(prefix="/api/business", tags=["应援会业务管理页"])
logger = logging.getLogger(__name__)

BJ_TZ = timezone(timedelta(hours=8))
VALID_STATUSES = {"未完成", "已完成"}
TASK_ID_RE = r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,63}$"
ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
TEXT_LIMIT = 500
BATCH_LIMIT = 500
ANALYSIS_MAX_DAYS = 31
ANALYSIS_MAX_TEXT_MESSAGES = 600
ANALYSIS_MAX_GIFTS = 500
ANALYSIS_MAX_KEYWORD_MESSAGES = 300
AI_ANALYSIS_ID_RE = r"^[A-Za-z0-9][A-Za-z0-9._:-]{3,63}$"
ANALYSIS_JOBS_DIR = Path(cfg.BUSINESS_DATA_PATH).resolve().parent / "business_analysis_jobs"
CHART_JOBS_DIR = Path(cfg.BUSINESS_DATA_PATH).resolve().parent / "business_chart_jobs"


def _analysis_job_path(status: str, job_id: str) -> Path:
    return ANALYSIS_JOBS_DIR / status / f"{job_id}.json"


def _write_analysis_job(status: str, payload: dict[str, Any]) -> None:
    path = _analysis_job_path(status, str(payload["job_id"]))
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o775)
    except OSError:
        pass
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _read_analysis_job(status: str, job_id: str) -> dict[str, Any] | None:
    path = _analysis_job_path(status, job_id)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None
    return data if isinstance(data, dict) else None


def _write_chart_job(payload: dict[str, Any]) -> None:
    path = CHART_JOBS_DIR / "pending" / f"{payload['job_id']}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.chmod(path.parent, 0o775)
    except OSError:
        pass
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def _request_chart_render(*, job_id: str, date: str) -> None:
    payload = {
        "job_id": job_id,
        "date": date,
        "requested_at": _bj_now(),
        "requested_by": "business-analyze-apply",
    }
    if cfg.SHARED_STATE_SYNC_ENABLED and not cfg.SHARED_STATE_IS_PRIMARY:
        peer_command("business-chart-request", payload)
        return
    _write_chart_job(payload)

# 粉丝"记录时昵称 → 最新昵称"映射，由 fan-hub scripts/data/build_fan_name_map.py
# 定期从房间消息生成；文件缺失时静默跳过（显示原名）。
FAN_NAME_MAP_PATH = Path(cfg.BUSINESS_DATA_PATH).resolve().parent / "fan_name_map.json"


def _load_fan_name_map() -> dict[str, Any]:
    try:
        data = json.loads(FAN_NAME_MAP_PATH.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    mapping = data.get("map")
    return mapping if isinstance(mapping, dict) else {}


# 业务说明参考图：存放在业务数据旁的移交包目录（本地私有，不进 Git、不上阿里云）。
# 按业务类别映射；"?" 弹窗展示，没有映射的类别显示"待添加"。
REFERENCE_DIR = Path(cfg.BUSINESS_DATA_PATH).resolve().parent.parent / "移交包" / "嘉仪业务"
BUSINESS_CHART_DIR = REFERENCE_DIR / "业务清单"
REFERENCE_IMAGES = {
    "暗账": ["总选暗账业务说明.jpg", "总选暗账业务名单.jpg"],
    "计分奖励": ["总选明账业务说明.jpg"],
}
_ALLOWED_REF_NAMES = {name for names in REFERENCE_IMAGES.values() for name in names}
_REF_MEDIA_TYPES = {".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png", ".gif": "image/gif", ".webp": "image/webp"}

# 每条业务自传的详情图片：统一命名 uuid32.扩展名，存放在业务数据旁的本地目录。
UPLOAD_DIR = Path(cfg.BUSINESS_DATA_PATH).resolve().parent / "business_images"
_UPLOAD_NAME_RE = re.compile(r"^[a-f0-9]{32}\.(jpg|jpeg|png|gif|webp)$")
_UPLOAD_MIME_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
_MAX_UPLOAD_BYTES = 8 * 1024 * 1024
_MAX_IMAGES_PER_TASK = 10


def _clean_images(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    out: list[str] = []
    for item in value[: _MAX_IMAGES_PER_TASK]:
        name = _clean_text(item, 60)
        if _UPLOAD_NAME_RE.fullmatch(name) and (UPLOAD_DIR / name).is_file():
            out.append(name)
    return out

# 说明图 Cookie：<img> 标签无法携带密码请求头，登录成功后种下
# HttpOnly Cookie（值为密码的 HMAC，不存明文），仅对说明图端点有效。
_REF_COOKIE_NAME = "business_ref_token"
_REF_COOKIE_MAX_AGE = 8 * 3600


def _ref_cookie_value() -> str:
    expected = (cfg.BUSINESS_ADMIN_PASSWORD or "").encode("utf-8")
    return hmac.new(expected, b"business-reference-image", digestmod="sha256").hexdigest()


def _load_business_document() -> dict[str, Any]:
    """读取业务数据；失败时返回可操作的中文提示，不把底层文件名错误抛给页面。"""
    try:
        return load_document("business_tasks")
    except SharedStateError as exc:
        logger.exception("failed to load business_tasks")
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "业务数据暂时无法读取，请联系管理员检查腾讯云业务数据文件"
                "（business_tasks.json）是否存在、网站用户是否可读、JSON 格式是否有效。"
            ),
        ) from exc


def _verify_ref_access(request: Request) -> None:
    """说明图端点鉴权：密码请求头或登录时种下的 HttpOnly Cookie 二选一。"""
    expected = cfg.BUSINESS_ADMIN_PASSWORD
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="应援会业务管理页未启用",
        )
    header_value = request.headers.get("X-Business-Admin-Password")
    if header_value and hmac.compare_digest(expected, header_value):
        return
    cookie = request.cookies.get(_REF_COOKIE_NAME, "")
    if cookie and hmac.compare_digest(_ref_cookie_value(), cookie):
        return
    raise HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="需要密码",
    )


async def verify_business_password(
    request: Request,
    x_business_admin_password: str = Header(None, alias="X-Business-Admin-Password"),
):
    """Verify the business admin page password."""
    expected = cfg.BUSINESS_ADMIN_PASSWORD
    if not expected:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="应援会业务管理页未启用",
        )
    if not x_business_admin_password:
        check_business_login_limit(request)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="需要密码",
        )
    if not hmac.compare_digest(expected, x_business_admin_password):
        check_business_login_limit(request)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="密码错误",
        )
    return True


def check_business_login_limit(request: Request) -> None:
    check_admin_login_limit(get_client_ip(request), "业务管理页密码尝试过于频繁，请稍后再试", group="business-admin")


def _bj_now() -> str:
    return datetime.now(BJ_TZ).isoformat(timespec="seconds")


def _clean_text(value: Any, limit: int = TEXT_LIMIT) -> str:
    if value is None:
        return ""
    return str(value).strip()[:limit]


def _clean_fan_uid(value: Any) -> str:
    text = _clean_text(value, 32)
    return text if text.isdigit() else ""


def _analysis_now() -> datetime:
    return datetime.now(BJ_TZ).replace(tzinfo=None, microsecond=0)


def _parse_analysis_bound(raw: Any, default: datetime) -> datetime:
    text = _clean_text(raw, 40)
    if not text:
        return default
    text = text.replace("T", " ")
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y-%m-%d"):
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        detail="时间格式无效，请使用 YYYY-MM-DD HH:MM 或 YYYY-MM-DDTHH:MM",
    )


def _analysis_message_text(message: dict[str, Any]) -> str:
    text = message.get("text") or message.get("text_content") or ""
    if not isinstance(text, str):
        text = str(text)
    reply_text = message.get("reply_text")
    if isinstance(reply_text, str) and reply_text.strip():
        return reply_text.strip()
    if text.lstrip().startswith("{"):
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            parsed = None
        if isinstance(parsed, dict):
            reply = parsed.get("replyInfo")
            if isinstance(reply, dict) and reply.get("text"):
                return str(reply["text"]).strip()
            if parsed.get("text"):
                return str(parsed["text"]).strip()
    return text.strip()


def _analysis_month_paths(start: datetime, end: datetime) -> list[Path]:
    metadata_dir = Path(cfg.ROOM_MESSAGES_METADATA_DIR)
    paths: list[Path] = []
    main_path = metadata_dir / "messages.jsonl"
    if main_path.exists():
        paths.append(main_path)
    cursor = start.replace(day=1)
    months: list[str] = []
    while cursor.date() <= end.date():
        months.append(cursor.strftime("%Y-%m"))
        cursor = (cursor.replace(day=28) + timedelta(days=4)).replace(day=1)
    for month in months:
        path = metadata_dir / f"messages_{month}.jsonl"
        if path.exists():
            paths.append(path)
    return paths


def _collect_analysis_messages(start: datetime, end: datetime) -> list[dict[str, Any]]:
    start_text = start.strftime("%Y-%m-%d %H:%M:%S")
    end_text = end.strftime("%Y-%m-%d %H:%M:%S")
    rows: list[dict[str, Any]] = []
    seen: set[tuple[Any, Any, Any]] = set()
    for path in _analysis_month_paths(start, end):
        try:
            handle = path.open(encoding="utf-8")
        except OSError:
            continue
        with handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                try:
                    message = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if not isinstance(message, dict):
                    continue
                bj_time = str(message.get("bj_time") or "")
                if not (start_text <= bj_time <= end_text):
                    continue
                key = (
                    message.get("id"),
                    message.get("room_type"),
                    message.get("room_channel_id"),
                )
                if key in seen:
                    continue
                seen.add(key)
                rows.append(message)
    rows.sort(key=lambda item: str(item.get("bj_time") or ""))
    return rows


def _analysis_gift_events(messages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for message in messages:
        if message.get("msg_type") != "GIFT_TEXT":
            continue
        gift_name = _clean_text(message.get("gift_name"), 80)
        if not gift_name:
            continue
        try:
            count = int(message.get("gift_count") or 1)
        except (TypeError, ValueError):
            count = 1
        events.append(
            {
                "fan_name": _clean_text(message.get("sender_name"), 80),
                "sender_id": _clean_text(message.get("sender_id"), 40),
                "time": _clean_text(message.get("bj_time"), 19)[11:19],
                "gift": gift_name,
                "count": max(1, min(count, 100)),
                "room_label": _clean_text(message.get("room_label"), 20),
            }
        )
        if len(events) >= ANALYSIS_MAX_GIFTS:
            break
    return events


def _analysis_prompt_text(
    start: datetime,
    end: datetime,
    messages: list[dict[str, Any]],
    gifts: list[dict[str, Any]],
) -> str:
    announcements: list[str] = []
    keyword_messages: list[str] = []
    keywords = (
        "业务", "合影", "署名", "ID", "id", "马卡龙", "礼物", "下单", "报名",
        "截止", "价格", "换", "兑换", "名额", "排队", "点歌", "手写", "视频",
        "祝福", "实体", "邮寄", "面取",
    )
    for message in messages:
        if str(message.get("sender_id")) == "161808449":
            text = _analysis_message_text(message)
            if text:
                announcements.append(
                    f"[{str(message.get('bj_time'))[11:19]}] {text[:500]}"
                )
            continue
        text = _analysis_message_text(message)
        if not text:
            continue
        if message.get("msg_type") in {"TEXT", "REPLY"} and any(key in text for key in keywords):
            keyword_messages.append(
                f"[{str(message.get('bj_time'))[11:19]}] {message.get('sender_name') or '?'}：{text[:300]}"
            )
    announcements = announcements[-ANALYSIS_MAX_TEXT_MESSAGES:]
    keyword_messages = keyword_messages[-ANALYSIS_MAX_KEYWORD_MESSAGES:]
    gift_lines = [
        f"[{item['time']}] {item['fan_name']}：{item['gift']} ×{item['count']}"
        for item in gifts
    ]
    return f"""分析时间范围：{start.strftime('%Y-%m-%d %H:%M:%S')} 至 {end.strftime('%Y-%m-%d %H:%M:%S')}（北京时间）

请分析陈嘉仪房间消息中新开的业务，并统计属于该业务的订单。最佳实践参考 2026-12-10 的“限时 ID 署名”：嘉仪先在房间公告规则、价格（高级马卡龙 1 个）、原定截止时间和实际截止时间；粉丝按公告送礼，另有粉丝把已有的总选 ID 合影换成这次署名。换单/兑换不是新订单，必须放入 conversion_cases，不能混入 participants。

判断规则：
- 只有明确属于该业务的礼物、报名或确认才计入 participants；闲聊、夸赞、普通计分礼物不算。
- 如果存在“把旧业务换成新业务”“补差价”“改类型”等情况，放入 conversion_cases，提醒人工处理，不要自动新增。
- 如果公告没有明确价格、截止时间或参与方式，写入 warnings，不要猜测。
- delivery_type 选 virtual（线上/虚拟/图片/视频/签名等）或 physical（实体/线下/邮寄/面取）。
- 没有识别到明确新业务时，business_detected=false、participants=[]。

【嘉仪本人消息】
{chr(10).join(announcements) if announcements else '（无）'}

【礼物记录（GIFT_TEXT）】
{chr(10).join(gift_lines) if gift_lines else '（无）'}

【其他相关消息（关键词筛选）】
{chr(10).join(keyword_messages) if keyword_messages else '（无）'}

只输出严格 JSON，不要 Markdown、不要代码块，格式如下：
{{
  "business_detected": true,
  "title": "业务名称",
  "summary": "一句话总结",
  "rule": "公告规则/价格/截止时间",
  "price": "价格",
  "start_time": "开始时间",
  "end_time": "截止时间",
  "delivery_type": "virtual|physical",
  "participants": [
    {{"fan_name": "昵称", "source": "gift|manual|conversion", "time": "HH:MM:SS", "gift": "礼物名", "count": 1, "note": "备注"}}
  ],
  "conversion_cases": [
    {{"fan_name": "昵称", "original_business": "原业务", "note": "处理建议"}}
  ],
  "warnings": ["需要人工核对的事项"],
  "confidence": "high|medium|low",
  "needs_manual_review": false,
  "manual_review_reason": ""
}}
"""


def _extract_json_object(text: str) -> dict[str, Any]:
    value = (text or "").strip()
    if value.startswith("```"):
        lines = value.splitlines()
        if lines:
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        value = "\n".join(lines).strip()
    start = value.find("{")
    end = value.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("AI 返回中没有 JSON 对象")
    parsed = json.loads(value[start : end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("AI 返回的 JSON 不是对象")
    return parsed


def _normalise_analysis_name(value: Any) -> str:
    return re.sub(r"\s+", "", str(value or "")).strip()[:80]


def _normalise_analysis(
    parsed: dict[str, Any],
    gifts: list[dict[str, Any]],
    start: datetime,
    end: datetime,
    message_count: int,
) -> dict[str, Any]:
    nested = parsed.get("business")
    if isinstance(nested, dict):
        parsed = {**nested, **parsed}
    title = _clean_text(parsed.get("title") or parsed.get("business_title") or parsed.get("name"), 80)
    summary = _clean_text(parsed.get("summary"), 800)
    rule = _clean_text(parsed.get("rule"), 800)
    price = _clean_text(parsed.get("price"), 200)
    delivery = _clean_text(parsed.get("delivery_type") or parsed.get("suggested_delivery_type"), 20).lower()
    if delivery in {"线上", "虚拟", "online", "virtual", "remote"}:
        delivery = "virtual"
    elif delivery in {"实体", "线下", "physical", "offline", "mail", "面取"}:
        delivery = "physical"
    else:
        delivery = "virtual"
    warnings: list[str] = []
    raw_warnings = parsed.get("warnings")
    if isinstance(raw_warnings, list):
        warnings.extend(_clean_text(item, 300) for item in raw_warnings if _clean_text(item, 300))
    manual_review_reason = _clean_text(parsed.get("manual_review_reason"), 500)
    gift_by_name: dict[str, list[dict[str, Any]]] = {}
    for gift in gifts:
        gift_by_name.setdefault(_normalise_analysis_name(gift.get("fan_name")), []).append(gift)

    participants: list[dict[str, Any]] = []
    raw_participants = parsed.get("participants")
    if isinstance(raw_participants, list):
        for item in raw_participants[:200]:
            if not isinstance(item, dict):
                continue
            name = _clean_text(item.get("fan_name") or item.get("name"), 80)
            if not name:
                continue
            source = _clean_text(item.get("source"), 20).lower()
            if source not in {"gift", "manual", "conversion"}:
                source = "gift" if item.get("gift") or item.get("gift_name") else "manual"
            if source == "conversion":
                continue
            try:
                count = int(item.get("count") or item.get("gift_count") or 1)
            except (TypeError, ValueError):
                count = 1
            matched = gift_by_name.get(_normalise_analysis_name(name), [])
            gift = _clean_text(item.get("gift") or item.get("gift_name"), 80)
            time_text = _clean_text(item.get("time") or item.get("gift_time"), 20)
            note = _clean_text(item.get("note"), 300)
            if matched:
                if not gift:
                    gift = _clean_text(matched[0].get("gift"), 80)
                if not time_text:
                    time_text = _clean_text(matched[0].get("time"), 20)
                if count == 1:
                    count = int(matched[0].get("count") or 1)
            elif source == "gift":
                warnings.append(f"{name} 标记为礼物下单，但礼物记录中未找到同名记录，请核对昵称或时间")
            participants.append(
                {
                    "fan_name": name,
                    "fan_uid": _clean_fan_uid(matched[0].get("sender_id")) if matched else _clean_fan_uid(item.get("fan_uid")),
                    "source": source,
                    "time": time_text,
                    "gift": gift,
                    "count": max(1, min(count, 100)),
                    "note": note,
                    "verified": bool(matched),
                }
            )

    conversion_cases: list[dict[str, Any]] = []
    raw_conversions = parsed.get("conversion_cases")
    if isinstance(raw_conversions, list):
        for item in raw_conversions[:100]:
            if not isinstance(item, dict):
                continue
            name = _clean_text(item.get("fan_name") or item.get("name"), 80)
            if not name:
                continue
            conversion_cases.append(
                {
                    "fan_name": name,
                    "original_business": _clean_text(item.get("original_business"), 120),
                    "note": _clean_text(item.get("note") or item.get("suggestion"), 300),
                }
            )
    # AI 有时把换单混进 participants；统一移到 conversion_cases。
    for item in parsed.get("participants") or []:
        if isinstance(item, dict) and _clean_text(item.get("source"), 20).lower() == "conversion":
            name = _clean_text(item.get("fan_name") or item.get("name"), 80)
            if name:
                conversion_cases.append(
                    {
                        "fan_name": name,
                        "original_business": _clean_text(item.get("original_business"), 120),
                        "note": _clean_text(item.get("note"), 300),
                    }
                )

    if conversion_cases:
        warnings.append("检测到换单/兑换：不要自动新增这些人，请手动修改原业务类型或备注。")
    needs_manual_review = bool(
        parsed.get("needs_manual_review")
        or conversion_cases
        or any(item.get("source") == "gift" and not item.get("verified") for item in participants)
    )
    if needs_manual_review and not manual_review_reason and conversion_cases:
        manual_review_reason = "存在换单/兑换或无法核对的礼物订单，需应援会人工确认"
    def relabel(value: str) -> str:
        return value.replace("饭头", "应援会")
    for participant in participants:
        participant["note"] = relabel(participant["note"])
    for case in conversion_cases:
        case["note"] = relabel(case["note"])
    result = {
        "business_detected": bool(parsed.get("business_detected", bool(title or participants))),
        "title": relabel(title),
        "summary": relabel(summary),
        "rule": relabel(rule),
        "price": relabel(price),
        "start_time": _clean_text(parsed.get("start_time"), 40),
        "end_time": _clean_text(parsed.get("end_time"), 40),
        "delivery_type": delivery,
        "participants": participants,
        "conversion_cases": conversion_cases,
        "warnings": [relabel(item) for item in dict.fromkeys(warnings)],
        "confidence": _clean_text(parsed.get("confidence"), 20).lower() or "medium",
        "needs_manual_review": needs_manual_review,
        "manual_review_reason": relabel(manual_review_reason),
        "range": {
            "start": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end": end.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "gift_orders": gifts,
        "message_count": message_count,
    }
    return result


@router.post("/analyze")
async def analyze_business(request: Request, _=Depends(verify_business_password)):
    """用 AI 分析指定时间范围的房间消息，识别新业务和订单。"""
    try:
        payload = await request.json()
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="JSON 格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请求体格式无效")
    now = _analysis_now()
    start = _parse_analysis_bound(payload.get("start"), now.replace(hour=0, minute=0, second=0))
    end = _parse_analysis_bound(payload.get("end"), now)
    if end <= start:
        raise HTTPException(status_code=422, detail="结束时间必须晚于开始时间")
    if end - start > timedelta(days=ANALYSIS_MAX_DAYS):
        raise HTTPException(status_code=422, detail=f"时间范围不能超过 {ANALYSIS_MAX_DAYS} 天")
    messages = await run_in_threadpool(_collect_analysis_messages, start, end)
    if not messages:
        raise HTTPException(status_code=422, detail="该时间范围内没有房间消息")
    gifts = _analysis_gift_events(messages)
    prompt = _analysis_prompt_text(start, end, messages, gifts)
    job_id = uuid.uuid4().hex[:16]
    job = {
        "job_id": job_id,
        "status": "pending",
        "created_at": _bj_now(),
        "range": {
            "start": start.strftime("%Y-%m-%d %H:%M:%S"),
            "end": end.strftime("%Y-%m-%d %H:%M:%S"),
        },
        "gifts": gifts,
        "message_count": len(messages),
        "prompt": prompt,
    }
    _write_analysis_job("pending", job)
    return {
        "ok": True,
        "status": "pending",
        "job_id": job_id,
        "range": job["range"],
        "message_count": len(messages),
        "gift_count": len(gifts),
    }


@router.get("/analyze/status")
def analyze_status(
    job_id: str = Query(..., max_length=64),
    _=Depends(verify_business_password),
):
    """Poll the root Agent worker for a business-analysis job result."""
    if not re.fullmatch(AI_ANALYSIS_ID_RE, job_id):
        raise HTTPException(status_code=422, detail="无效的分析任务 ID")
    failed = _read_analysis_job("failed", job_id)
    if failed:
        detail = _clean_text(failed.get("error"), 300) or "Agent 通道暂时不可用"
        raise HTTPException(status_code=503, detail=f"Agent 分析失败：{detail}")
    done = _read_analysis_job("done", job_id)
    if done:
        raw = str(done.get("raw") or "")
        try:
            parsed = _extract_json_object(raw)
            range_value = done.get("range") if isinstance(done.get("range"), dict) else {}
            start = _parse_analysis_bound(range_value.get("start"), _analysis_now())
            end = _parse_analysis_bound(range_value.get("end"), _analysis_now())
            analysis = _normalise_analysis(
                parsed,
                done.get("gifts") if isinstance(done.get("gifts"), list) else [],
                start,
                end,
                int(done.get("message_count") or 0),
            )
        except (ValueError, json.JSONDecodeError, TypeError, KeyError) as exc:
            logger.exception("business analysis result parse failed")
            raise HTTPException(
                status_code=502,
                detail="Agent 返回格式无法解析，请重试或缩短时间范围。",
            ) from exc
        analysis["analysis_id"] = job_id
        analysis["agent_backend"] = _clean_text(done.get("backend"), 20)
        return {
            "ok": True,
            "status": "done",
            "job_id": job_id,
            "analysis": analysis,
        }
    for state_name in ("pending", "running"):
        job = _read_analysis_job(state_name, job_id)
        if job:
            return {
                "ok": True,
                "status": state_name,
                "job_id": job_id,
                "created_at": job.get("created_at", ""),
            }
    raise HTTPException(status_code=404, detail="分析任务不存在或已过期")


def _analyze_apply_mutator(
    state: dict[str, Any], payload: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    analysis_id = _clean_text(payload.get("analysis_id"), 80)
    tasks = state.setdefault("tasks", [])
    if not isinstance(tasks, list):
        tasks = []
        state["tasks"] = tasks
    if any(isinstance(item, dict) and item.get("ai_analysis_id") == analysis_id for item in tasks):
        return state, {"added": [], "duplicate": True}
    added: list[dict[str, Any]] = []
    for item in payload.get("tasks") or []:
        if not isinstance(item, dict):
            continue
        tasks.append(item)
        added.append(item)
    return state, {"added": added, "duplicate": False}


@router.post("/analyze/apply")
async def apply_business_analysis(request: Request, _=Depends(verify_business_password)):
    """把 AI 分析结果中的人工确认订单并入业务页。"""
    try:
        payload = await request.json()
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail="JSON 格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=422, detail="请求体格式无效")
    analysis_id = _clean_text(payload.get("analysis_id"), 80)
    if not analysis_id or not re.fullmatch(AI_ANALYSIS_ID_RE, analysis_id):
        raise HTTPException(status_code=422, detail="缺少或无效的分析 ID")
    biz_type = _clean_text(payload.get("biz_type"), 80)
    if not biz_type:
        raise HTTPException(status_code=422, detail="请填写业务名称")
    delivery_type = _clean_text(payload.get("delivery_type"), 20).lower()
    if delivery_type not in {"virtual", "physical"}:
        raise HTTPException(status_code=422, detail="请选择『线上/虚拟』或『实体/线下』")
    category = _clean_text(payload.get("category"), 80) or "AI分析"
    summary = _clean_text(payload.get("summary"), 800)
    rule = _clean_text(payload.get("rule"), 800)
    range_value = payload.get("range") if isinstance(payload.get("range"), dict) else {}
    range_start = _clean_text(range_value.get("start"), 40)
    range_end = _clean_text(range_value.get("end"), 40)
    update_chart = bool(payload.get("update_chart"))
    raw_participants = payload.get("participants")
    if not isinstance(raw_participants, list) or not raw_participants:
        raise HTTPException(status_code=422, detail="没有可并入的订单")
    now_text = _bj_now()
    source_section = f"AI分析 {range_start[:10]}".strip()
    tasks: list[dict[str, Any]] = []
    skipped_conversions = 0
    for item in raw_participants[:200]:
        if not isinstance(item, dict):
            continue
        name = _clean_text(item.get("fan_name"), 80)
        if not name:
            continue
        source = _clean_text(item.get("source"), 20).lower()
        if source == "conversion":
            skipped_conversions += 1
            continue
        try:
            count = int(item.get("count") or 1)
        except (TypeError, ValueError):
            count = 1
        count = max(1, min(count, 100))
        gift = _clean_text(item.get("gift"), 80)
        time_text = _clean_text(item.get("time"), 20)
        note = _clean_text(item.get("note"), 300)
        fan_uid = _clean_fan_uid(item.get("fan_uid"))
        if not fan_uid:
            fan_uid, _latest = _resolve_fan_identity(name, "", note)
        note_bits = [f"AI分析 {range_start} ~ {range_end}"]
        if time_text:
            note_bits.append(time_text)
        if gift:
            note_bits.append(f"{gift} ×{count}")
        if note:
            note_bits.append(note)
        detail_bits = [f"AI 辅助分析：{summary}" if summary else "AI 辅助分析"]
        if rule:
            detail_bits.append(f"规则：{rule}")
        tasks.append(
            {
                "id": f"bt-ai-{uuid.uuid4().hex[:10]}",
                "fan_name": name,
                "fan_uid": fan_uid,
                "biz_type": biz_type,
                "category": category,
                "status": "未完成",
                "planned_date": "",
                "note": _clean_text("；".join(note_bits), 500),
                "detail": _clean_text("\n".join(detail_bits), 500),
                "source_section": source_section,
                "delivery_type": delivery_type,
                "ai_analysis_id": analysis_id,
                "ai_group_title": biz_type,
                "ai_source_range": f"{range_start} ~ {range_end}",
                "updated_at": now_text,
            }
        )
    if not tasks:
        raise HTTPException(status_code=422, detail="没有可自动新增的直接订单；换单/兑换请手动处理")
    try:
        response = execute_mutation(
            "business_tasks",
            "business_analyze_apply",
            {
                "analysis_id": analysis_id,
                "tasks": tasks,
            },
        )
    except SharedStatePeerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except SharedStateError as exc:
        raise HTTPException(status_code=503, detail="业务数据保存失败，请稍后重试") from exc
    result = response.get("result") if isinstance(response.get("result"), dict) else {}
    added = result.get("added") or []
    chart_requested = False
    chart_message = "未更新业务图。"
    if update_chart:
        try:
            _request_chart_render(
                job_id=f"chart-{uuid.uuid4().hex[:12]}",
                date=datetime.now(BJ_TZ).strftime("%Y%m%d"),
            )
            chart_requested = True
            chart_message = "业务图更新已提交，约 1 分钟后可在页面顶部下载最新业务图。"
        except Exception as exc:  # noqa: BLE001 - task addition already succeeded
            logger.exception("business chart request failed")
            chart_message = "业务已并入，但业务图更新请求失败；请稍后在腾讯云手动重绘。"
    return {
        "ok": True,
        "added_count": len(added),
        "added": added,
        "duplicate": bool(result.get("duplicate")),
        "skipped_conversions": skipped_conversions,
        "chart_update_requested": chart_requested,
        "chart_message": chart_message,
    }


@router.get("/verify")
def verify_business_login(
    response: Response,
    _=Depends(verify_business_password),
):
    """Verify the password and confirm business data is readable before login succeeds."""
    _load_business_document()
    response.headers["Cache-Control"] = "no-store"
    response.set_cookie(
        _REF_COOKIE_NAME,
        _ref_cookie_value(),
        max_age=_REF_COOKIE_MAX_AGE,
        httponly=True,
        secure=True,
        samesite="strict",
        path="/api/business/reference-image",
    )
    return {"verified": True}


@router.get("/data")
def get_business_data(
    response: Response,
    _=Depends(verify_business_password),
):
    """Return every business task grouped by fan on the frontend."""
    response.headers["Cache-Control"] = "no-store"
    doc = _load_business_document()
    name_map = _load_fan_name_map()
    tasks = [
        _public_task(task, name_map)
        for task in doc.get("tasks", [])
        if isinstance(task, dict)
    ]
    stats = {value: 0 for value in ("未完成", "已完成")}
    for task in tasks:
        stats[task["status"]] = stats.get(task["status"], 0) + 1
    return {
        "generated_at": str(doc.get("generated_at", "")),
        "updated_at": str(doc.get("updated_at", "")),
        "stats": stats,
        "fan_count": len({
            (task.get("fan_uid") or ("name:" + task["fan_name"])) for task in tasks
        }),
        "tasks": tasks,
    }


def _note_aliases(note: str) -> list[str]:
    text = str(note or "")
    aliases: list[str] = []
    for pattern in (
        r"记录时昵称[：:]\s*([^；;，,\s]+)",
        r"原名单写作['\"]([^'\"]+)['\"]",
    ):
        aliases.extend(match.strip() for match in re.findall(pattern, text) if match.strip())
    return list(dict.fromkeys(aliases))


def _resolve_fan_identity(fan_name: str, fan_uid: str, note: str = "") -> tuple[str, str]:
    """Resolve uid + latest name by exact name, note aliases, then unique prefix."""
    latest_map = identity_index.latest_names_by_id()
    by_name = identity_index.redblue_index()["by_name"]
    if fan_uid:
        return fan_uid, _clean_text(latest_map.get(fan_uid), 80)
    candidates = [fan_name, *_note_aliases(note)]
    for candidate in candidates:
        entry = by_name.get(candidate)
        ids = entry.get("ids") if isinstance(entry, dict) else None
        if isinstance(ids, set) and len(ids) == 1:
            fan_uid = next(iter(ids))
            return fan_uid, _clean_text(latest_map.get(fan_uid), 80)
    for candidate in candidates:
        if len(candidate) < 3:
            continue
        prefix_ids: set[str] = set()
        for key, entry in by_name.items():
            if len(key) <= len(candidate) or not key.startswith(candidate):
                continue
            ids = entry.get("ids") if isinstance(entry, dict) else None
            if isinstance(ids, set):
                prefix_ids |= ids
        if len(prefix_ids) == 1:
            fan_uid = next(iter(prefix_ids))
            return fan_uid, _clean_text(latest_map.get(fan_uid), 80)
    return fan_uid, ""


def _public_task(task: dict[str, Any], name_map: dict[str, Any] | None = None) -> dict[str, Any]:
    fan_name = _clean_text(task.get("fan_name"), 80)
    fan_uid = _clean_text(task.get("fan_uid"), 40)
    fan_uid, latest_name = _resolve_fan_identity(
        fan_name, fan_uid, _clean_text(task.get("note"), 500)
    )
    latest_map = identity_index.latest_names_by_id()
    if name_map:
        entry = name_map.get(fan_name)
        if isinstance(entry, dict):
            map_uid = _clean_text(entry.get("uid"), 40)
            if map_uid and not fan_uid:
                fan_uid = map_uid
                latest_name = _clean_text(latest_map.get(fan_uid), 80) or latest_name
            latest_name = latest_name or _clean_text(entry.get("latest"), 80)
    return {
        "id": _clean_text(task.get("id"), 80),
        "fan_name": fan_name,
        "fan_uid": fan_uid,
        "latest_name": latest_name,
        "biz_type": _clean_text(task.get("biz_type"), 80),
        "category": _clean_text(task.get("category"), 80),
        "status": _normalise_status(task.get("status")),
        "planned_date": _clean_text(task.get("planned_date"), 120),
        "note": _clean_text(task.get("note")),
        "detail": _clean_text(task.get("detail")),
        "source_section": _clean_text(task.get("source_section"), 80),
        "delivery_type": _clean_text(task.get("delivery_type"), 20),
        "ai_analysis_id": _clean_text(task.get("ai_analysis_id"), 80),
        "ai_group_title": _clean_text(task.get("ai_group_title"), 80),
        "ai_source_range": _clean_text(task.get("ai_source_range"), 80),
        "updated_at": _clean_text(task.get("updated_at"), 40),
        "ref_images": list(REFERENCE_IMAGES.get(_clean_text(task.get("category"), 80), [])),
        "images": _clean_images(task.get("images")),
    }


def _normalise_status(value: Any) -> str:
    text = _clean_text(value, 20)
    return text if text in VALID_STATUSES else "未完成"


@router.get("/reference-image")
def get_reference_image(
    request: Request,
    name: str = Query(..., max_length=120),
):
    """按文件名回传业务说明参考图（白名单移交包图片或已上传的详情图）。"""
    _verify_ref_access(request)
    if name in _ALLOWED_REF_NAMES:
        path = REFERENCE_DIR / name
    elif _UPLOAD_NAME_RE.fullmatch(name):
        path = UPLOAD_DIR / name
    else:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="未知说明图")
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="说明图文件不存在")
    media_type = _REF_MEDIA_TYPES.get(path.suffix.lower(), "application/octet-stream")
    return FileResponse(path, media_type=media_type)


_CHART_NAME_RE = re.compile(r"^业务统计总表_(\d{8})\.png$")


def _latest_business_chart() -> Path | None:
    """业务清单目录中日期最新的业务统计图。"""
    try:
        candidates = [
            path
            for path in BUSINESS_CHART_DIR.iterdir()
            if path.is_file() and _CHART_NAME_RE.fullmatch(path.name)
        ]
    except OSError:
        return None
    if not candidates:
        return None
    return max(candidates, key=lambda path: path.name)


@router.get("/latest-chart")
def get_latest_business_chart(_=Depends(verify_business_password)):
    """下载最新业务统计图（仅内部业务页可用）。"""
    path = _latest_business_chart()
    if path is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="最新业务图不存在，请先生成业务统计图",
        )
    return FileResponse(
        path,
        media_type="image/png",
        filename=path.name,
        headers={"Cache-Control": "no-store"},
    )


@router.post("/upload-image")
async def upload_business_image(
    file: UploadFile = File(...),
    _=Depends(verify_business_password),
):
    """上传一条业务的详情图片，返回可挂到任务 images 字段的文件名。"""
    ext = _UPLOAD_MIME_EXT.get((file.content_type or "").lower())
    if not ext:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="仅支持 JPG/PNG/GIF/WebP 图片")
    content = await file.read(_MAX_UPLOAD_BYTES + 1)
    if not content:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="空文件")
    if len(content) > _MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="图片不能超过 8MB")
    UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
    name = f"{uuid.uuid4().hex}{ext}"
    (UPLOAD_DIR / name).write_bytes(content)
    return {"ok": True, "name": name}


def _clean_planned_date(value: Any) -> str:
    """planned_date 只接受 ISO 日期或空值。"""
    text = _clean_text(value, 120)
    if not text:
        return ""
    if not ISO_DATE_RE.fullmatch(text):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="计划完成时间必须是 YYYY-MM-DD 日期",
        )
    return text


@router.post("/update")
async def update_business_task(
    request: Request,
    _=Depends(verify_business_password),
):
    """Update one task's status/planned_date/note, or add a new task."""
    ensure_writable()
    try:
        payload = await request.json()
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="JSON 格式无效") from exc
    if not isinstance(payload, dict):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="请求体格式无效")

    action = _clean_text(payload.get("action"), 20)
    if action not in {"update", "add", "batch_complete", "set_planned", "to_mail", "batch_to_mail"}:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="无效操作")

    try:
        response = execute_mutation("business_tasks", f"business_{action}", payload)
    except SharedStatePeerError as exc:
        raise HTTPException(status_code=exc.status_code, detail=exc.detail) from exc
    except SharedStateError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=f"业务数据保存失败：{exc}",
        ) from exc
    result = response.get("result") if isinstance(response.get("result"), dict) else {}
    return {
        "ok": True,
        "task": result.get("task") or {},
        "tasks": result.get("tasks") or [],
        "updated_count": int(result.get("updated_count", 0) or 0),
    }


def _update_task_mutator(
    state: dict[str, Any], payload: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    task_id = _clean_text(payload.get("id"), 80)
    if not task_id or not re.fullmatch(TASK_ID_RE, task_id):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="缺少或无效的任务 ID")
    tasks = state.setdefault("tasks", [])
    if not isinstance(tasks, list):
        tasks = []
        state["tasks"] = tasks
    task = next((item for item in tasks if isinstance(item, dict) and item.get("id") == task_id), None)
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")

    if "status" in payload:
        new_status = _normalise_status(payload.get("status"))
        if _clean_text(payload.get("status"), 20) not in VALID_STATUSES:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="无效状态")
        task["status"] = new_status
    if "planned_date" in payload:
        task["planned_date"] = _clean_planned_date(payload.get("planned_date"))
    if "note" in payload:
        task["note"] = _clean_text(payload.get("note"))
    if "detail" in payload:
        task["detail"] = _clean_text(payload.get("detail"))
    if "images" in payload:
        task["images"] = _clean_images(payload.get("images"))
    if "fan_uid" in payload:
        fan_uid = _clean_text(payload.get("fan_uid"), 32)
        if fan_uid and not fan_uid.isdigit():
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="口袋48 ID 必须是数字")
        task["fan_uid"] = fan_uid
    task["updated_at"] = _bj_now()
    return state, {"task": _public_task(task)}


def _batch_complete_mutator(
    state: dict[str, Any], payload: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """把指定 id 列表的任务全部标记为已完成（页面按筛选结果批量操作）。"""
    ids = payload.get("ids")
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="缺少任务 ID 列表")
    ids = [_clean_text(item, 80) for item in ids][: BATCH_LIMIT + 1]
    if len(ids) > BATCH_LIMIT:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"单次最多批量处理 {BATCH_LIMIT} 条")
    for task_id in ids:
        if not task_id or not re.fullmatch(TASK_ID_RE, task_id):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="存在无效的任务 ID")

    tasks = state.setdefault("tasks", [])
    if not isinstance(tasks, list):
        tasks = []
        state["tasks"] = tasks
    by_id = {item.get("id"): item for item in tasks if isinstance(item, dict)}
    now = _bj_now()
    updated = 0
    for task_id in dict.fromkeys(ids):
        task = by_id.get(task_id)
        if task is None or task.get("status") == "已完成":
            continue
        task["status"] = "已完成"
        task["updated_at"] = now
        updated += 1
    return state, {"updated_count": updated}


def _set_planned_mutator(
    state: dict[str, Any], payload: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """把指定 id 列表的任务批量设置计划完成时间（页面按粉丝批量设置面取日期）。"""
    ids = payload.get("ids")
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="缺少任务 ID 列表")
    ids = [_clean_text(item, 80) for item in ids][: BATCH_LIMIT + 1]
    if len(ids) > BATCH_LIMIT:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"单次最多批量处理 {BATCH_LIMIT} 条")
    for task_id in ids:
        if not task_id or not re.fullmatch(TASK_ID_RE, task_id):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="存在无效的任务 ID")
    planned = _clean_planned_date(payload.get("planned_date"))
    if not planned:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="请选择计划完成时间")

    tasks = state.setdefault("tasks", [])
    if not isinstance(tasks, list):
        tasks = []
        state["tasks"] = tasks
    by_id = {item.get("id"): item for item in tasks if isinstance(item, dict)}
    now = _bj_now()
    updated = 0
    for task_id in dict.fromkeys(ids):
        task = by_id.get(task_id)
        if task is None or task.get("status") == "已完成":
            continue
        task["planned_date"] = planned
        task["updated_at"] = now
        updated += 1
    return state, {"updated_count": updated}


def _clean_id_list(payload: dict[str, Any]) -> list[str]:
    ids = payload.get("ids")
    if not isinstance(ids, list) or not ids:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="缺少任务 ID 列表")
    ids = [_clean_text(item, 80) for item in ids][: BATCH_LIMIT + 1]
    if len(ids) > BATCH_LIMIT:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=f"单次最多批量处理 {BATCH_LIMIT} 条")
    for task_id in ids:
        if not task_id or not re.fullmatch(TASK_ID_RE, task_id):
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="存在无效的任务 ID")
    return ids


def _to_mail_note(note: Any, stamp: str) -> str:
    """备注改写：去掉旧的领取方式标注，追加邮寄标注，保留其他备注段。"""
    segments = [seg.strip() for seg in re.split(r"[；;]", str(note or "")) if seg.strip()]
    kept = [seg for seg in segments if not seg.startswith("领取方式：") and seg != "现场交付"]
    kept.append(f"领取方式：邮寄（{stamp} 标注）；收件信息待收集")
    return "；".join(kept)


def _apply_to_mail(task: dict[str, Any], now: str, stamp: str) -> None:
    task["note"] = _to_mail_note(task.get("note"), stamp)
    task["planned_date"] = ""
    task["updated_at"] = now


def _to_mail_mutator(
    state: dict[str, Any], payload: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """把指定 id 列表的任务从面取转为邮寄：清除计划时间，备注改为邮寄标注。"""
    ids = _clean_id_list(payload)

    tasks = state.setdefault("tasks", [])
    if not isinstance(tasks, list):
        tasks = []
        state["tasks"] = tasks
    by_id = {item.get("id"): item for item in tasks if isinstance(item, dict)}
    now = _bj_now()
    stamp = now[5:10].replace("-", "/")
    updated_tasks = []
    for task_id in dict.fromkeys(ids):
        task = by_id.get(task_id)
        if task is None or task.get("status") == "已完成":
            continue
        _apply_to_mail(task, now, stamp)
        updated_tasks.append(_public_task(task))
    return state, {"updated_count": len(updated_tasks), "tasks": updated_tasks}


# 实体类业务类型，与 business_admin.html 的 PHYSICAL_ORDER 保持一致；
# 批量转邮寄只作用于这些类型，虚拟/线上业务即使误传 id 也不会被改。
PHYSICAL_BIZ_TYPES = frozenset({
    "手写奖状", "挑礼物＋选购原因卡片", "仪嘉人签名", "甲鱼/顺顺两寸照或顺顺毛发护身符",
    "手作盲盒 A（消耗型）", "手作盲盒 B（保存型）", "感恩手写信", "手写感谢信",
    "甲鱼的神秘礼物", "随机拼豆", "指定拼豆",
})


def _batch_to_mail_mutator(
    state: dict[str, Any], payload: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """把指定粉丝（页面按粉丝卡片给出 id 列表）的未完成实体业务批量转为邮寄。"""
    ids = _clean_id_list(payload)

    tasks = state.setdefault("tasks", [])
    if not isinstance(tasks, list):
        tasks = []
        state["tasks"] = tasks
    by_id = {item.get("id"): item for item in tasks if isinstance(item, dict)}
    now = _bj_now()
    stamp = now[5:10].replace("-", "/")
    updated_tasks = []
    for task_id in dict.fromkeys(ids):
        task = by_id.get(task_id)
        if task is None or task.get("status") == "已完成":
            continue
        if _clean_text(task.get("biz_type"), 80) not in PHYSICAL_BIZ_TYPES:
            continue
        _apply_to_mail(task, now, stamp)
        updated_tasks.append(_public_task(task))
    return state, {"updated_count": len(updated_tasks), "tasks": updated_tasks}


def _add_task_mutator(
    state: dict[str, Any], payload: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    fan_name = _clean_text(payload.get("fan_name"), 80)
    biz_type = _clean_text(payload.get("biz_type"), 80)
    if not fan_name:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="请填写粉丝名称")
    if not biz_type:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="请填写业务类型")
    status_value = _clean_text(payload.get("status"), 20) or "未完成"
    if status_value not in VALID_STATUSES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="无效状态")

    tasks = state.setdefault("tasks", [])
    if not isinstance(tasks, list):
        tasks = []
        state["tasks"] = tasks
    fan_uid = _clean_text(payload.get("fan_uid"), 32)
    if fan_uid and not fan_uid.isdigit():
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="口袋48 ID 必须是数字")
    task = {
        "id": f"bt-web-{uuid.uuid4().hex[:10]}",
        "fan_name": fan_name,
        "fan_uid": fan_uid,
        "biz_type": biz_type,
        "category": _clean_text(payload.get("category"), 80),
        "status": status_value,
        "planned_date": _clean_planned_date(payload.get("planned_date")),
        "note": _clean_text(payload.get("note")),
        "detail": _clean_text(payload.get("detail")),
        "images": _clean_images(payload.get("images")),
        "source_section": "网页新增",
        "updated_at": _bj_now(),
    }
    tasks.append(task)
    return state, {"task": _public_task(task)}


register_mutator("business_tasks", "business_update", _update_task_mutator)
register_mutator("business_tasks", "business_add", _add_task_mutator)
register_mutator("business_tasks", "business_batch_complete", _batch_complete_mutator)
register_mutator("business_tasks", "business_set_planned", _set_planned_mutator)
register_mutator("business_tasks", "business_to_mail", _to_mail_mutator)
register_mutator("business_tasks", "business_batch_to_mail", _batch_to_mail_mutator)
register_mutator("business_tasks", "business_analyze_apply", _analyze_apply_mutator)
