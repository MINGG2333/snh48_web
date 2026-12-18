"""Member directory search for the flip-card send panel.

Combines the local member catalog, official member/team snapshot and the
historical member CSV so any current or past Pocket48 member can be found by
name, nickname, pinyin, initials or pocket ID.  All sources are read-only files
from fan-hub; the cache refreshes when any source file changes.
"""

from __future__ import annotations

import csv
import json
import threading
from pathlib import Path
from typing import Any

from website import config as cfg


GROUP_ORDER = {
    "SNH48": 0,
    "GNZ48": 1,
    "BEJ48": 2,
    "CKG48": 3,
    "SHY48": 4,
    "CGT48": 5,
    "IDFT": 6,
}
GROUP_PREFIXES = ("SNH48-", "GNZ48-", "BEJ48-", "CKG48-", "SHY48-", "CGT48-", "IDFT-")

_lock = threading.Lock()
_cache: tuple[tuple[float, float, float], list[dict[str, Any]]] | None = None


def _source_paths() -> tuple[Path, Path, Path]:
    return (
        Path(cfg.FLIP_CARDS_MEMBER_CATALOG_PATH),
        Path(cfg.FLIP_CARDS_MEMBER_TEAMS_PATH),
        Path(cfg.FLIP_CARDS_MEMBERS_CSV_PATH),
    )


def _mtime(path: Path) -> float:
    try:
        return path.stat().st_mtime
    except OSError:
        return -1.0


def _display_name(raw_name: str) -> str:
    name = str(raw_name or "").strip()
    for prefix in GROUP_PREFIXES:
        if name.startswith(prefix) and len(name) > len(prefix):
            return name[len(prefix):].strip()
    return name


def _initials(pinyin: str) -> str:
    text = str(pinyin or "").strip()
    if not text:
        return ""
    letters = "".join(ch for ch in text if ch.isalpha())
    capitals = "".join(ch for ch in letters if ch.isupper())
    if len(capitals) >= 2:
        return capitals.lower()
    parts = [part for part in text.replace("_", " ").replace("-", " ").split() if part]
    if len(parts) > 1:
        return "".join(part[0] for part in parts if part).lower()
    return ""


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def _read_members_csv(path: Path) -> list[dict[str, str]]:
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))
    except (OSError, UnicodeDecodeError, csv.Error):
        return []


def _build_directory() -> list[dict[str, Any]]:
    catalog_path, teams_path, csv_path = _source_paths()
    entries: dict[str, dict[str, Any]] = {}

    def entry_for(member_id: str) -> dict[str, Any]:
        entry = entries.get(member_id)
        if entry is None:
            entry = {
                "id": member_id,
                "name": "",
                "name_rank": 0,
                "names": [],
                "nicknames": [],
                "group": "",
                "team": "",
                "pinyin": "",
                "initials": "",
                "in_group": False,
                "active": False,
            }
            entries[member_id] = entry
        return entry

    def add_name(entry: dict[str, Any], raw_name: Any, rank: int, *, alias: bool = False) -> None:
        name = str(raw_name or "").strip()
        if not name:
            return
        display = _display_name(name)
        if display:
            if display not in entry["names"]:
                entry["names"].append(display)
            if rank > entry["name_rank"]:
                entry["name"] = display
                entry["name_rank"] = rank
        if alias or name != display:
            if name not in entry["nicknames"]:
                entry["nicknames"].append(name)

    # Official current member/team snapshot.
    teams = _read_json(teams_path)
    if isinstance(teams, dict) and isinstance(teams.get("members"), dict):
        for member_id, info in teams["members"].items():
            owner_id = str(member_id or "").strip()
            if not owner_id.isdigit() or not isinstance(info, dict):
                continue
            entry = entry_for(owner_id)
            group = str(info.get("group") or "").strip()
            team = str(info.get("team_label") or info.get("team") or "").strip()
            nickname = str(info.get("nickname") or "").strip()
            add_name(entry, nickname, 3, alias=True)
            if group and not entry["group"]:
                entry["group"] = group
            if team and not entry["team"]:
                entry["team"] = team
            entry["in_group"] = True
            entry["active"] = True

    # Room catalog (current monitored / indexed members and rooms).
    catalog = _read_json(catalog_path)
    rooms = catalog.get("rooms") if isinstance(catalog, dict) else None
    if isinstance(rooms, list):
        for room in rooms:
            if not isinstance(room, dict):
                continue
            owner_id = str(room.get("owner_id") or "").strip()
            if not owner_id.isdigit():
                continue
            entry = entry_for(owner_id)
            add_name(entry, room.get("owner_name"), 2)
            group = str(room.get("group_name") or "").strip()
            if group and not entry["group"]:
                entry["group"] = group
            if room.get("in_group"):
                entry["in_group"] = True
                entry["active"] = True

    # Historical member CSV: carries pinyin, aliases, teams and former members.
    for row in _read_members_csv(csv_path):
        owner_id = str(row.get("id") or "").strip()
        owner_name = str(row.get("ownerName") or "").strip()
        if not owner_id.isdigit() or not owner_name:
            continue
        entry = entry_for(owner_id)
        add_name(entry, owner_name, 1)
        add_name(entry, row.get("nickname"), 0, alias=True)
        group = str(row.get("groupName") or "").strip()
        if group and not entry["group"]:
            entry["group"] = group
        team = str(row.get("team") or "").strip()
        if team.upper().startswith("TEAM "):
            team = team[5:].strip()
        if team and not entry["team"]:
            entry["team"] = team
        pinyin = str(row.get("pinyin") or "").strip()
        if pinyin and not entry["pinyin"]:
            entry["pinyin"] = pinyin
            entry["initials"] = _initials(pinyin)
        status = str(row.get("status") or "").strip()
        if status == "1" or str(row.get("channelId") or "").strip():
            entry["active"] = True
            entry["in_group"] = True

    rows: list[dict[str, Any]] = []
    for entry in entries.values():
        if not entry["name"]:
            entry["name"] = entry["id"]
        nickname = next(
            (alias for alias in entry["nicknames"] if alias != entry["name"]),
            "",
        )
        search_parts = [
            entry["id"],
            entry["name"],
            *entry["names"],
            *entry["nicknames"],
            entry["group"],
            entry["team"],
            entry["pinyin"],
            entry["initials"],
        ]
        search = " ".join(part for part in search_parts if part).lower()
        rows.append(
            {
                "id": entry["id"],
                "name": entry["name"],
                "group": entry["group"],
                "team": entry["team"],
                "nickname": nickname,
                "in_group": bool(entry["in_group"]),
                "active": bool(entry["active"]),
                "search": search,
                "pinyin": entry["pinyin"].lower(),
                "initials": entry["initials"],
            }
        )
    return rows


def _load_directory() -> list[dict[str, Any]]:
    global _cache
    paths = _source_paths()
    signature = tuple(_mtime(path) for path in paths)
    if all(value < 0 for value in signature):
        return []
    with _lock:
        if _cache is not None and _cache[0] == signature:
            return _cache[1]
        rows = _build_directory()
        _cache = (signature, rows)  # type: ignore[assignment]
        return rows


def _public_member(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "group": row["group"],
        "team": row["team"],
        "nickname": row["nickname"],
        "in_group": row["in_group"],
    }


def search_members(query: str, limit: int = 20) -> tuple[int, list[dict[str, Any]]]:
    text = " ".join(str(query or "").split()).strip().lower()
    if not text:
        return 0, []
    max_results = max(1, min(100, int(limit or 20)))
    tokens = [token for token in text.split() if token]
    rows = _load_directory()
    matches: list[tuple[tuple[int, int, int, int, str], dict[str, Any]]] = []
    query_code = text.replace(" ", "")
    for row in rows:
        search = row["search"]
        if not all(token in search for token in tokens):
            continue
        name = row["name"].lower()
        pinyin = row["pinyin"]
        initials = row["initials"]
        if (
            row["id"] == query_code
            or name == text
            or pinyin == query_code
            or initials == query_code
        ):
            score = 0
        elif name.startswith(text) or pinyin.startswith(query_code):
            score = 1
        elif initials.startswith(query_code):
            score = 2
        else:
            score = 3
        key = (
            score,
            0 if row["in_group"] else 1,
            0 if row["active"] else 1,
            GROUP_ORDER.get(str(row["group"] or ""), 99),
            name,
        )
        matches.append((key, row))
    matches.sort(key=lambda pair: pair[0])
    return len(matches), [_public_member(row) for _key, row in matches[:max_results]]
