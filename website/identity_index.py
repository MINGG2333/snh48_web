"""Shared cache for the pocket48 fan identity index.

The full index is used by the AI resolver and retains every historical
nickname.  Websites read the compact ``fan_identity_web.json`` instead: it only
maps ID -> latest name and name -> IDs, so it loads in ~0.15s / ~38MB instead of
~2.4s / ~134MB.  A single in-process parse keeps both consumers warm.

``search_users`` supports arbitrary substring matching on both pocket IDs and
nicknames (case-insensitive, including historical aliases).  Suggestion
requests use stale-while-revalidate: after the hourly exporter rewrites the
index file, a request returns cached results immediately and reloads in a
background thread instead of blocking the first keystrokes.
"""
from __future__ import annotations

import json
import logging
import threading
import unicodedata
from pathlib import Path
from typing import Any, Iterable

from website import config as cfg

logger = logging.getLogger(__name__)

_lock = threading.Lock()
_signature: tuple[Any, ...] | None = None
_loaded = False
_warmup_started = False
_by_id: dict[str, dict[str, Any]] = {}
_by_name: dict[str, dict[str, Any]] = {}
_latest_by_id: dict[str, str] = {}
_generated_at = ""
_id_keys: tuple[str, ...] = ()
_name_rows: tuple[tuple[str, str, tuple[str, ...]], ...] = ()
_reload_running = False
_load_epoch = 0


def _clean(value: Any, limit: int = 120) -> str:
    return str(value or "").strip()[:limit]


def _path() -> Path:
    full = Path(cfg.REDBLUE_IDENTITY_INDEX_PATH)
    web_path = str(getattr(cfg, "REDBLUE_IDENTITY_WEB_PATH", "") or "")
    if web_path:
        web = Path(web_path)
        try:
            if web.exists() and (
                not full.exists()
                or web.stat().st_mtime_ns >= full.stat().st_mtime_ns
            ):
                return web
        except OSError:
            pass
    return full


def _file_signature(path: Path) -> tuple[str, int, int]:
    try:
        stat = path.stat()
        return str(path), stat.st_mtime_ns, stat.st_size
    except OSError:
        return str(path), 0, 0


def _add(by_id: dict[str, dict[str, Any]], by_name: dict[str, dict[str, Any]], fan_id: str, name: str, seen: str = "") -> None:
    fan_id = _clean(fan_id, 32)
    name = _clean(name, 120)
    if not fan_id and not name:
        return
    if fan_id:
        account = by_id.setdefault(
            fan_id,
            {"fan_id": fan_id, "names": set(), "latest_name": "", "last_seen": ""},
        )
        if name:
            account["names"].add(name)
            if not seen or seen >= str(account.get("last_seen") or ""):
                account["latest_name"] = name
                account["last_seen"] = seen or account.get("last_seen") or ""
    if name:
        nick = by_name.setdefault(
            name,
            {"name": name, "ids": set(), "last_seen": ""},
        )
        if fan_id:
            nick["ids"].add(fan_id)
        if seen and seen >= str(nick.get("last_seen") or ""):
            nick["last_seen"] = seen


def _build_web(data: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, str], str]:
    by_id: dict[str, dict[str, Any]] = {}
    latest = data.get("latest")
    if isinstance(latest, dict):
        for fan_id, name in latest.items():
            fan_id = _clean(fan_id, 32)
            name = _clean(name, 120)
            if fan_id and name:
                by_id[fan_id] = {"fan_id": fan_id, "latest_name": name, "last_seen": ""}
    by_name: dict[str, dict[str, Any]] = {}
    names = data.get("names")
    if isinstance(names, dict):
        for name, values in names.items():
            name = _clean(name, 120)
            if not name:
                continue
            if isinstance(values, dict):
                values = values.get("ids")
            if not isinstance(values, (list, tuple, set)):
                continue
            ids = {_clean(item, 32) for item in values if _clean(item, 32)}
            if ids:
                by_name[name] = {"name": name, "ids": ids, "last_seen": ""}
    latest_by_id = {
        fan_id: str(account.get("latest_name") or "")
        for fan_id, account in by_id.items()
        if account.get("latest_name")
    }
    return by_id, by_name, latest_by_id, _clean(data.get("generated_at"), 40)


def _build(data: dict[str, Any]) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, str], str]:
    generated_at = _clean(data.get("generated_at"), 40)
    if (
        isinstance(data.get("latest"), dict)
        and isinstance(data.get("names"), dict)
        and not isinstance(data.get("accounts"), dict)
    ):
        return _build_web(data)
    by_id: dict[str, dict[str, Any]] = {}
    by_name: dict[str, dict[str, Any]] = {}

    accounts = data.get("accounts")
    if isinstance(accounts, dict):
        for fan_id, account in accounts.items():
            if not isinstance(account, dict):
                continue
            names = account.get("names")
            if isinstance(names, dict):
                for name, meta in names.items():
                    seen = _clean(meta.get("last_seen"), 32) if isinstance(meta, dict) else ""
                    _add(by_id, by_name, str(fan_id), str(name), seen)
            latest = _clean(account.get("latest_name"), 120)
            if latest:
                _add(by_id, by_name, str(fan_id), latest, _clean(account.get("last_seen"), 32))

    nicknames = data.get("nicknames")
    if isinstance(nicknames, dict):
        for name, meta in nicknames.items():
            if not isinstance(meta, dict):
                continue
            ids = meta.get("ids")
            if isinstance(ids, list):
                for fan_id in ids:
                    _add(by_id, by_name, str(fan_id), str(name), _clean(meta.get("last_seen"), 32))
            else:
                _add(by_id, by_name, "", str(name), _clean(meta.get("last_seen"), 32))

    latest_by_id = {
        fan_id: str(account.get("latest_name") or "")
        for fan_id, account in by_id.items()
        if account.get("latest_name")
    }
    return by_id, by_name, latest_by_id, generated_at


def _build_search_meta(
    by_id: dict[str, dict[str, Any]],
    by_name: dict[str, dict[str, Any]],
) -> tuple[tuple[str, ...], tuple[tuple[str, str, tuple[str, ...]], ...]]:
    id_keys = tuple(str(fan_id) for fan_id in by_id)
    name_rows: list[tuple[str, str, tuple[str, ...]]] = []
    for name, entry in by_name.items():
        if not isinstance(entry, dict):
            continue
        ids = entry.get("ids")
        if not isinstance(ids, (set, list, tuple)):
            continue
        cleaned = tuple(sorted({_clean(item, 32) for item in ids if _clean(item, 32)}))
        if cleaned:
            name_text = str(name)
            name_rows.append((name_text.casefold(), name_text, cleaned))
    return id_keys, tuple(name_rows)


def _read_and_build(path: Path) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, str], str, tuple[str, ...], tuple[tuple[str, str, tuple[str, ...]], ...]]:
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, json.JSONDecodeError, ValueError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    by_id, by_name, latest_by_id, generated_at = _build(data)
    id_keys, name_rows = _build_search_meta(by_id, by_name)
    return by_id, by_name, latest_by_id, generated_at, id_keys, name_rows


def _assign_loaded(
    signature: tuple[str, int, int],
    built: tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]], dict[str, str], str, tuple[str, ...], tuple[tuple[str, str, tuple[str, ...]], ...]],
) -> None:
    global _signature, _loaded, _by_id, _by_name, _latest_by_id, _generated_at, _id_keys, _name_rows
    by_id, by_name, latest_by_id, generated_at, id_keys, name_rows = built
    _by_id = by_id
    _by_name = by_name
    _latest_by_id = latest_by_id
    _generated_at = generated_at
    _id_keys = id_keys
    _name_rows = name_rows
    _signature = signature
    _loaded = True


def _start_reload_locked(path: Path, signature: tuple[str, int, int]) -> None:
    global _reload_running
    if _reload_running:
        return
    _reload_running = True
    epoch = _load_epoch
    threading.Thread(
        target=_reload_worker,
        args=(path, signature, epoch),
        name="identity-index-reload",
        daemon=True,
    ).start()


def _reload_worker(path: Path, signature: tuple[str, int, int], epoch: int) -> None:
    global _reload_running
    built = None
    try:
        built = _read_and_build(path)
    except Exception:  # noqa: BLE001 - keep stale cache available
        logger.exception("身份索引后台刷新失败")
    with _lock:
        if epoch == _load_epoch and built is not None and _file_signature(path) == signature:
            _assign_loaded(signature, built)
        if epoch == _load_epoch:
            _reload_running = False


def _load(*, allow_stale: bool = False) -> None:
    path = _path()
    signature = _file_signature(path)
    with _lock:
        if _loaded and _signature == signature:
            return
        if _loaded and allow_stale:
            _start_reload_locked(path, signature)
            return
    built = _read_and_build(path)
    with _lock:
        _assign_loaded(signature, built)


def redblue_index() -> dict[str, Any]:
    """Return the by-id/by-name index used by the red-blue ledger."""
    _load()
    with _lock:
        return {
            "by_id": _by_id,
            "by_name": _by_name,
            "generated_at": _generated_at,
            "sources": [],
        }


def latest_names_by_id(*, allow_stale: bool = False) -> dict[str, str]:
    """Return pocket48 fan ID -> latest display name."""
    _load(allow_stale=allow_stale)
    with _lock:
        return _latest_by_id


def index_meta() -> dict[str, str]:
    """Return lightweight index metadata without blocking on a file refresh."""
    _load(allow_stale=True)
    with _lock:
        return {"generated_at": _generated_at}


def search_users(
    query: str,
    limit: int = 12,
    *,
    preferred_ids: Iterable[str] | None = None,
) -> list[dict[str, str]]:
    """Suggest Pocket48 users by pocket-ID or nickname substring.

    Matches anywhere in the pocket ID or nickname (start, middle, end), case
    insensitive for Latin characters and inclusive of historical aliases.
    Ranking is exact -> prefix -> substring; when ``preferred_ids`` is supplied
    (for example users with a recorded report share), those matches sort ahead
    of other accounts.
    """
    text = unicodedata.normalize("NFKC", str(query or "")).strip()[:80]
    if not text:
        return []
    try:
        max_items = max(1, min(int(limit), 100))
    except (TypeError, ValueError):
        max_items = 12
    _load(allow_stale=True)
    with _lock:
        latest = _latest_by_id
        by_id = _by_id
        by_name = _by_name
        id_keys = _id_keys
        name_rows = _name_rows
    preferred = {
        _clean(item, 32) for item in (preferred_ids or ()) if _clean(item, 32)
    }
    folded = text.casefold()
    preferred_results: list[dict[str, str]] = []
    other_results: list[dict[str, str]] = []
    seen: set[str] = set()

    def bucket_full() -> bool:
        return len(preferred_results) >= max_items and len(other_results) >= max_items

    def add(fan_id: Any, matched_by: str, matched_name: str = "") -> None:
        cleaned_id = _clean(fan_id, 32)
        if not cleaned_id or cleaned_id in seen:
            return
        bucket = preferred_results if cleaned_id in preferred else other_results
        if len(bucket) >= max_items:
            return
        account = by_id.get(cleaned_id)
        account = account if isinstance(account, dict) else {}
        latest_name = _clean(
            latest.get(cleaned_id) or account.get("latest_name") or matched_name,
            120,
        )
        if not latest_name:
            return
        seen.add(cleaned_id)
        entry = {
            "fan_id": cleaned_id,
            "latest_name": latest_name,
            "matched_by": matched_by,
        }
        alias = _clean(matched_name, 120)
        if alias and alias != latest_name:
            entry["matched_name"] = alias
        bucket.append(entry)

    # 1. Exact ID and exact nickname.
    if text in latest:
        add(text, "id")
    exact = by_name.get(text)
    if isinstance(exact, dict):
        ids = exact.get("ids")
        if isinstance(ids, (set, list, tuple)):
            for fan_id in sorted(str(item) for item in ids):
                add(fan_id, "name", text)

    # 2. Prefix matches on ID and nickname (current names and aliases).
    if not bucket_full() and text.isdigit():
        for fan_id in id_keys:
            if fan_id.startswith(text):
                add(fan_id, "id")
                if bucket_full():
                    break
    if not bucket_full():
        for folded_name, name, ids in name_rows:
            if not folded_name.startswith(folded):
                continue
            for fan_id in ids:
                add(fan_id, "name", name)
                if bucket_full():
                    break
            if bucket_full():
                break

    # 3. Arbitrary substring matches (middle / end keyword).
    if not bucket_full() and text.isdigit():
        for fan_id in id_keys:
            if text in fan_id:
                add(fan_id, "id")
                if bucket_full():
                    break
    if not bucket_full():
        for folded_name, name, ids in name_rows:
            if folded not in folded_name:
                continue
            for fan_id in ids:
                add(fan_id, "name", name)
                if bucket_full():
                    break
            if bucket_full():
                break

    combined = preferred_results + other_results
    return combined[:max_items]


def clear_cache() -> None:
    global _signature, _loaded, _by_id, _by_name, _latest_by_id, _generated_at
    global _id_keys, _name_rows, _reload_running, _load_epoch
    with _lock:
        _load_epoch += 1
        _signature = None
        _loaded = False
        _by_id = {}
        _by_name = {}
        _latest_by_id = {}
        _generated_at = ""
        _id_keys = ()
        _name_rows = ()
        _reload_running = False


def start_warmup() -> None:
    """Load the index in a daemon thread so the first request stays fast."""
    global _warmup_started
    with _lock:
        if _warmup_started:
            return
        _warmup_started = True
    threading.Thread(target=_warmup, name="identity-index-warmup", daemon=True).start()


def _warmup() -> None:
    try:
        _load()
    except Exception:
        logger.exception("身份索引后台预热失败")
