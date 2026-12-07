"""Per-caller LLM usage ledger for the website.

The ledger contains no prompts or responses.  One JSONL line is appended for
every backend attempt so the daily report can show calls, tokens, failures and
which fallback backend handled the request.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any, Optional

from website import config as cfg

_LOCK = threading.Lock()


def usage_dir() -> Path:
    return Path(cfg.WEBSITE_LLM_USAGE_DIR)


def _usage_path(now: datetime) -> Path:
    return usage_dir() / f"{now:%Y-%m}.jsonl"


def record_usage(
    caller: str,
    *,
    backend: str,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    success: bool = True,
    error: str = "",
    duration_ms: int = 0,
) -> None:
    """Append one attempt to the monthly ledger (best effort)."""
    now = datetime.now().astimezone()
    record = {
        "timestamp": now.isoformat(timespec="seconds"),
        "caller": str(caller or "unknown")[:80],
        "backend": str(backend or "unknown")[:40],
        "model": str(model or "")[:120],
        "input_tokens": max(0, int(input_tokens or 0)),
        "output_tokens": max(0, int(output_tokens or 0)),
        "total_tokens": max(0, int(input_tokens or 0) + int(output_tokens or 0)),
        "success": bool(success),
        "error": str(error or "")[:300],
        "duration_ms": max(0, int(duration_ms or 0)),
    }
    try:
        path = _usage_path(now)
        path.parent.mkdir(parents=True, exist_ok=True)
        line = json.dumps(record, ensure_ascii=False, separators=(",", ":")) + "\n"
        with _LOCK:
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            try:
                os.write(fd, line.encode("utf-8"))
            finally:
                os.close(fd)
    except OSError:
        # Usage accounting must never break a user-facing answer.
        pass


def usage_from_response(response: Any) -> tuple[int, int]:
    usage = getattr(response, "usage", None)
    if usage is None and isinstance(response, dict):
        usage = response.get("usage")
    if usage is None:
        return 0, 0
    if isinstance(usage, dict):
        input_tokens = usage.get("prompt_tokens", usage.get("input_tokens", 0))
        output_tokens = usage.get("completion_tokens", usage.get("output_tokens", 0))
    else:
        input_tokens = getattr(usage, "prompt_tokens", 0) or getattr(usage, "input_tokens", 0)
        output_tokens = getattr(usage, "completion_tokens", 0) or getattr(usage, "output_tokens", 0)
    return max(0, int(input_tokens or 0)), max(0, int(output_tokens or 0))
