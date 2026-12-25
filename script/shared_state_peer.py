#!/usr/bin/env python3
"""Restricted SSH entrypoint for shared runtime state replication."""

from __future__ import annotations

import json
import os
import pwd
import re
import subprocess
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from website import config as cfg
from website.action_inbox import install_event
from website.shared_runtime_state import (
    SharedStateError,
    apply_authoritative_mutation,
    install_replica,
)


def _read_payload() -> dict[str, Any]:
    value = json.load(sys.stdin)
    if not isinstance(value, dict):
        raise SharedStateError("request must be a JSON object")
    return value


def _load_mutators() -> None:
    # Imports register pure state mutators. They do not start the web app.
    import website.scroller_api.router  # noqa: F401
    import website.room_messages_api  # noqa: F401
    import website.score_gifts_api  # noqa: F401
    import website.memories_api  # noqa: F401
    import website.redblue_ledger_api  # noqa: F401
    import website.business_api  # noqa: F401


def main() -> int:
    if len(sys.argv) != 2:
        raise SharedStateError("exactly one command is required")
    command = sys.argv[1]
    payload = _read_payload()

    if command == "install-replica":
        if cfg.SHARED_STATE_SYNC_ENABLED and cfg.SHARED_STATE_IS_PRIMARY:
            raise SharedStateError("the authoritative node does not accept replica state")
        resource = str(payload.get("resource") or "")
        state = payload.get("state")
        installed = install_replica(resource, state, operation="peer_replica")
        response = {"ok": True, "revision": (installed.get("_state") or {}).get("revision", "")}
    elif command == "mutate":
        if cfg.SHARED_STATE_SYNC_ENABLED and not cfg.SHARED_STATE_IS_PRIMARY:
            raise SharedStateError("this server is not the authoritative shared-state node")
        _load_mutators()
        resource = str(payload.get("resource") or "")
        operation = str(payload.get("operation") or "")
        operation_id = str(payload.get("operation_id") or "")
        origin = str(payload.get("origin_node") or "")
        mutation_payload = payload.get("payload")
        if not operation_id or not origin or not isinstance(mutation_payload, dict):
            raise SharedStateError("mutation metadata is incomplete")
        response = {"ok": True} | apply_authoritative_mutation(
            resource,
            operation,
            mutation_payload,
            operation_id=operation_id,
            origin=origin,
        )
    elif command == "business-chart-request":
        if cfg.SHARED_STATE_SYNC_ENABLED and not cfg.SHARED_STATE_IS_PRIMARY:
            raise SharedStateError("business chart render only runs on the authoritative node")
        job_id = str(payload.get("job_id") or "")
        date = str(payload.get("date") or "")
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,64}", job_id):
            raise SharedStateError("invalid business chart job id")
        if not re.fullmatch(r"\d{8}", date):
            raise SharedStateError("invalid business chart date")
        jobs_dir = Path(cfg.BUSINESS_DATA_PATH).resolve().parent / "business_chart_jobs"
        pending = jobs_dir / "pending"
        pending.mkdir(parents=True, exist_ok=True)
        try:
            account = pwd.getpwnam("snh48-web")
            os.chown(pending, account.pw_uid, account.pw_gid)
            os.chmod(pending, 0o775)
        except (KeyError, OSError):
            pass
        target = pending / f"{job_id}.json"
        tmp = target.with_name(target.name + ".tmp")
        tmp.write_text(
            json.dumps(
                {
                    "job_id": job_id,
                    "date": date,
                    "requested_at": str(payload.get("requested_at") or ""),
                    "requested_by": str(payload.get("requested_by") or ""),
                },
                ensure_ascii=False,
                indent=2,
            )
            + "\n",
            encoding="utf-8",
        )
        os.replace(tmp, target)
        response = {"ok": True, "job_id": job_id}
    elif command == "inbox-put":
        event = payload.get("event")
        installed = install_event(event)
        response = {"ok": True, "event_id": installed.get("event_id", "")}
    elif command == "schedule-publish":
        if cfg.SHARED_STATE_SYNC_ENABLED and not cfg.SHARED_STATE_IS_PRIMARY:
            raise SharedStateError("schedule-publish relay only runs on the authoritative node")
        action = str(payload.get("action") or "")
        if action not in {"status", "probe", "history", "send", "delete", "feedback"}:
            raise SharedStateError("unsupported schedule-publish action")
        cli = "/home/snh48-fan-hub/scripts/web/schedule_publish_relay.py"
        python = "/home/snh48-fan-hub/venv/bin/python3"
        try:
            proc = subprocess.run(
                [python, cli, action],
                input=json.dumps(payload.get("payload") or {}, ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=200,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SharedStateError(f"schedule-publish relay failed: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stdout or "").strip() or (proc.stderr or "").strip() or f"exit {proc.returncode}"
            error_code = ""
            status_code = 503
            try:
                parsed = json.loads(detail.splitlines()[-1])
                detail = str(parsed.get("error") or detail)
                error_code = str(parsed.get("error_code") or "")
                status_code = int(parsed.get("status_code") or 503)
            except (json.JSONDecodeError, IndexError, TypeError, ValueError):
                pass
            exc = SharedStateError(detail[:300])
            setattr(exc, "error_code", error_code)
            setattr(exc, "status_code", status_code)
            raise exc
        try:
            data = json.loads((proc.stdout or "").strip().splitlines()[-1])
        except (json.JSONDecodeError, IndexError) as exc:
            raise SharedStateError("schedule-publish relay returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise SharedStateError("schedule-publish relay returned invalid data")
        response = {"ok": True} | data
    elif command == "annual-report":
        if cfg.SHARED_STATE_SYNC_ENABLED and not cfg.SHARED_STATE_IS_PRIMARY:
            raise SharedStateError("annual-report relay only runs on the authoritative node")
        action = str(payload.get("action") or "")
        if action not in {"view", "stars"}:
            raise SharedStateError("unsupported annual-report action")
        cli = "/home/snh48-fan-hub/scripts/web/annual_report_ops.py"
        python = "/home/snh48-fan-hub/venv/bin/python3"
        try:
            proc = subprocess.run(
                [python, cli, action],
                input=json.dumps(payload.get("payload") or {}, ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=40,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SharedStateError(f"annual-report relay failed: {exc}") from exc
        stdout = (proc.stdout or "").strip()
        parsed: Any = None
        if stdout:
            try:
                parsed = json.loads(stdout.splitlines()[-1])
            except (json.JSONDecodeError, IndexError):
                parsed = None
        if not isinstance(parsed, dict):
            detail = (proc.stderr or stdout or f"exit {proc.returncode}").strip()
            raise SharedStateError((detail or "annual-report relay failed")[:300])
        if not parsed.get("ok"):
            detail = str(parsed.get("error") or "annual-report relay failed")
            raise SharedStateError(detail[:300])
        response = {"ok": True} | {k: v for k, v in parsed.items() if k != "ok"}
    elif command == "weidian-admin":
        action = str(payload.get("action") or "")
        if action not in {
            "snapshot",
            "job-submit",
            "job-result",
            "set-name",
            "set-notes",
            "notes-history",
            "notes-restore",
            "notes-import",
            "redblue-cache",
        }:
            raise SharedStateError("unsupported weidian admin action")
        cli = "/home/snh48-fan-hub/scripts/weidian/order_admin.py"
        python = "/home/snh48-fan-hub/venv/bin/python3"
        try:
            proc = subprocess.run(
                [python, cli, action, "--json"],
                input=json.dumps(payload.get("payload") or {}, ensure_ascii=False),
                text=True,
                capture_output=True,
                timeout=50,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise SharedStateError(f"weidian admin helper failed: {exc}") from exc
        if proc.returncode != 0:
            detail = (proc.stdout or "").strip() or (proc.stderr or "").strip() or f"exit {proc.returncode}"
            try:
                parsed = json.loads(detail)
                detail = str(parsed.get("error") or detail)
            except json.JSONDecodeError:
                pass
            raise SharedStateError(detail[:300])
        try:
            data = json.loads((proc.stdout or "").strip())
        except json.JSONDecodeError as exc:
            raise SharedStateError("weidian admin helper returned invalid JSON") from exc
        if not isinstance(data, dict):
            raise SharedStateError("weidian admin helper returned invalid data")
        response = {"ok": True} | data
    else:
        raise SharedStateError("unsupported shared-state command")

    sys.stdout.write(json.dumps(response, ensure_ascii=False, separators=(",", ":")) + "\n")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        detail = getattr(exc, "detail", None) or str(exc) or exc.__class__.__name__
        status_code = int(
            getattr(exc, "status_code", 0)
            or (422 if isinstance(exc, ValueError) else 503)
        )
        error_code = str(getattr(exc, "error_code", "") or "")
        sys.stderr.write(json.dumps(
            {"ok": False, "error": str(detail), "status_code": status_code, "error_code": error_code},
            ensure_ascii=False,
        ) + "\n")
        raise SystemExit(1)
