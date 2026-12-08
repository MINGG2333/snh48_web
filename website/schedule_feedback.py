"""Safe intake for user-submitted schedule feedback.

The schedule-publish page is protected by the site password, but the feedback
text is still untrusted.  This module only appends a *structured* row to the
admin feedback center.  The fan-hub ``schedule_feedback_processor.py`` later
extracts a proposal with a no-tool LLM call and applies only deterministic,
non-destructive changes.

The website process needs append-only access to the feedback center.  Keep the
row flat (no newlines) and escape Markdown table separators exactly like the
Feishu feedback receiver does, so the existing parser can read it.
"""

from __future__ import annotations

import fcntl
import json
import os
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from website import config as cfg


BJ_TZ = timezone(timedelta(hours=8))
MARKER = "[SCHEDULE_FEEDBACK]"
OPERATOR = "应援会用户（行程发布台）"


class FeedbackError(ValueError):
    """The feedback payload is invalid."""


class FeedbackWriteUnavailable(RuntimeError):
    """The feedback center could not be appended to."""


def _now_iso() -> str:
    return datetime.now(BJ_TZ).isoformat(timespec="seconds")


def _feedback_path() -> Path:
    return Path(
        getattr(
            cfg,
            "SCHEDULE_PUBLISH_FEEDBACK_FILE",
            "/home/snh48-fan-hub/notifications/admin_feedback_center.md",
        )
    )


def _clean_text(value: Any, *, limit: int) -> str:
    text = str(value or "").replace("\r\n", "\n").replace("\r", "\n")
    text = " ".join(part.strip() for part in text.split("\n") if part.strip())
    text = " ".join(text.split())
    if len(text) > limit:
        raise FeedbackError(f"反馈最多 {limit} 字")
    return text


def _escape_table_cell(text: str) -> str:
    # The consumer treats backslash as an escape and splits on unescaped ``|``.
    return text.replace("\\", "\\\\").replace("|", "\\|")


def build_marker_payload(
    *,
    text: str,
    date: str = "",
    event: str = "",
    origin_node: str = "",
) -> dict[str, Any]:
    max_chars = int(getattr(cfg, "SCHEDULE_PUBLISH_FEEDBACK_MAX_CHARS", 600))
    clean = _clean_text(text, limit=max_chars)
    if not clean:
        raise FeedbackError("请先填写反馈内容")
    clean_date = str(date or "").strip()
    if clean_date:
        try:
            parsed = datetime.strptime(clean_date, "%Y-%m-%d")
        except ValueError as exc:
            raise FeedbackError("反馈关联日期格式无效") from exc
        today = datetime.now(BJ_TZ).date()
        if parsed.date() < today:
            raise FeedbackError("只能反馈今天及以后的行程")
    clean_event = _clean_text(event, limit=200) if event else ""
    clean_node = _clean_text(origin_node, limit=40) if origin_node else ""
    return {
        "v": 1,
        "id": uuid.uuid4().hex,
        "at": _now_iso(),
        "date": clean_date,
        "event": clean_event,
        "text": clean,
        "operator": OPERATOR,
        "origin_node": clean_node,
    }


def append_feedback(payload: dict[str, Any]) -> dict[str, Any]:
    """Append one marker row and return the public receipt."""
    path = _feedback_path()
    marker_json = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    row = (
        f"| {payload['at']} | (无关联通知) | {MARKER} "
        f"{_escape_table_cell(marker_json)} | {OPERATOR} |"
    )
    flags = os.O_RDWR | os.O_APPEND | os.O_CREAT
    if hasattr(os, "O_NOFOLLOW"):
        flags |= os.O_NOFOLLOW
    try:
        fd = os.open(path, flags, 0o660)
    except OSError as exc:
        raise FeedbackWriteUnavailable("网站维护组反馈入口暂不可写") from exc
    try:
        with os.fdopen(fd, "r+", encoding="utf-8") as handle:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            try:
                handle.seek(0, os.SEEK_END)
                size = handle.tell()
                if size > 0:
                    handle.seek(size - 1)
                    if handle.read(1) != "\n":
                        handle.write("\n")
                handle.write(row + "\n")
                handle.flush()
                os.fsync(handle.fileno())
            finally:
                fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError as exc:
        raise FeedbackWriteUnavailable("网站维护组反馈入口写入失败") from exc
    return {
        "ok": True,
        "id": payload["id"],
        "at": payload["at"],
        "operator": OPERATOR,
        "target": {"date": payload["date"], "event": payload["event"]},
        "auto_apply": "update",
        "needs_review": "cancel/delete/add/conflict",
    }
