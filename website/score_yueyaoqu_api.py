"""乐曜曲 / 月度 MVP 页面 API（密码复用 score 页面）。"""

from __future__ import annotations

import json
import threading
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status

from website import config as cfg
from website.score_gifts_api import verify_score_gifts_password

router = APIRouter(prefix="/api/score/yueyaoqu", tags=["乐曜曲"])

_lock = threading.Lock()
_cache_path = ""
_cache_mtime = -1
_cache_doc: dict[str, Any] = {}


def _load() -> dict[str, Any]:
    global _cache_path, _cache_mtime, _cache_doc
    path = Path(cfg.SCORE_YUEYAOQU_DATA_PATH)
    if not path.exists():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="乐曜曲数据未生成")
    mtime = path.stat().st_mtime_ns
    if _cache_path == str(path) and _cache_mtime == mtime:
        return _cache_doc
    with _lock:
        if _cache_path == str(path) and _cache_mtime == mtime:
            return _cache_doc
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="乐曜曲数据读取失败") from exc
        if not isinstance(doc, dict):
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                                detail="乐曜曲数据格式无效")
        _cache_path, _cache_mtime, _cache_doc = str(path), mtime, doc
        return doc


@router.get("/summary")
def summary(_=Depends(verify_score_gifts_password)):
    return _load()
