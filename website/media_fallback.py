"""On-demand restore requests for locally evicted fallback media.

The NAS archive is authoritative.  When a page asks for a fallback file that was
removed from the cloud server, the web process drops a small JSON request under
``media_fallback/requests/``; the desktop restore worker polls that directory,
copies the file back from the NAS and marks the request done.  The first request
can fail fast (404); a later refresh succeeds once the restore worker has run.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import socket
import time
from pathlib import Path

logger = logging.getLogger(__name__)

DEFAULT_REQUEST_DIR = "/home/snh48-fan-hub/media_fallback/requests"
RESTORE_REQUEST_DIR = Path(os.environ.get("MEDIA_FALLBACK_REQUEST_DIR", DEFAULT_REQUEST_DIR))

ROOM_MEDIA_KINDS = {
    "images/": "room_images",
    "audio/": "room_audio",
    "videos/": "room_videos",
    "gift_replies/": "room_gift_replies",
    "live_covers/": "room_live_covers",
    "room_voice_replays/": "room_voice_replays",
}
ROOM_MEDIA_ROOT = "room_record/陈嘉仪_161808449"


def _request_dir() -> Path:
    override = os.environ.get("MEDIA_FALLBACK_REQUEST_DIR")
    return Path(override) if override else RESTORE_REQUEST_DIR


def request_media_restore(*, kind: str, filename: str, target_path: str) -> str | None:
    """Persist one idempotent restore request; return its id or None on error."""
    filename = str(filename or "")
    target_path = str(target_path or "").strip()
    if not kind or not filename or Path(filename).name != filename or filename in {".", ".."}:
        return None
    if not target_path or target_path.startswith("/") or ".." in Path(target_path).parts:
        return None
    request_id = hashlib.sha1(f"{kind}:{target_path}".encode("utf-8")).hexdigest()[:20]
    try:
        directory = _request_dir()
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{request_id}.json"
        if path.is_file():
            return request_id
        payload = {
            "request_id": request_id,
            "kind": kind,
            "filename": filename,
            "account_id": "",
            "question_id": "",
            "server": os.environ.get("SNH48_NODE_ROLE") or socket.gethostname(),
            "source_path": target_path,
            "target_path": target_path,
            "requested_at": time.strftime("%Y-%m-%d %H:%M:%S"),
        }
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        os.replace(tmp, path)
        return request_id
    except OSError as exc:
        logger.warning("media restore request failed kind=%s target=%s: %s", kind, target_path, exc)
        return None


def request_room_media_path(media_path: str) -> str | None:
    """Request restore for a member-root-relative path such as images/a.jpg."""
    clean = str(media_path or "").strip().lstrip("/")
    if not clean or "\\" in clean or ".." in Path(clean).parts:
        return None
    parts = Path(clean).parts
    if len(parts) != 2:
        return None
    prefix = parts[0] + "/"
    kind = ROOM_MEDIA_KINDS.get(prefix)
    if not kind:
        return None
    filename = parts[1]
    if not filename or filename in {".", ".."}:
        return None
    target_path = f"{ROOM_MEDIA_ROOT}/{clean}"
    return request_media_restore(kind=kind, filename=filename, target_path=target_path)
