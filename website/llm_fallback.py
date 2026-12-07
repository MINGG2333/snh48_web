"""Website LLM fallback: OpenCode Go primary, official DeepSeek fallback.

Used by the QA engine and the schedule-publish reviewer.  Every attempt is
written to :mod:`website.llm_usage`; a fallback transition is also written to
the website action-inbox as an observability alert (the feedback forwarder
turns those into Feishu cards).
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.request
from typing import Any, Optional

from website import config as cfg
from website.llm_usage import record_usage, usage_from_response

_DEGRADED: dict[str, bool] = {}
_ALERT_LOCK = None


def _notify_transition(caller: str, active: bool, detail: str = "") -> None:
    """Write an action-inbox alert only on transition, never per request."""
    global _ALERT_LOCK
    if _DEGRADED.get(caller) == active:
        return
    _DEGRADED[caller] = active
    try:
        from website.action_inbox import record_observability_alert

        key = f"llm-fallback-{caller}"[:80]
        record_observability_alert(
            key,
            state="active" if active else "resolved",
            severity="warning",
            reason=(
                "OpenCode Go 主通道失败，已降级到 DeepSeek 官方"
                if active
                else "OpenCode Go 主通道已恢复"
            ),
            details=detail[:800],
        )
    except Exception:
        # Alerting must not break an answer.
        pass


def _headers(go: bool) -> dict[str, str]:
    headers = {
        "Content-Type": "application/json",
        "User-Agent": cfg.OPENCODE_GO_USER_AGENT,
    }
    if go:
        headers["x-opencode-session"] = cfg.OPENCODE_GO_SESSION
    return headers


def _post_json(url: str, key: str, payload: dict[str, Any], timeout: int, *, go: bool) -> dict[str, Any]:
    request = urllib.request.Request(
        url,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={**_headers(go), "Authorization": "Bearer " + key},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read().decode("utf-8")
    data = json.loads(raw)
    if not isinstance(data, dict) or data.get("error"):
        raise RuntimeError(str(data.get("error") if isinstance(data, dict) else data)[:300])
    return data


def post_chat_completion(
    caller: str,
    messages: list[dict[str, Any]],
    *,
    max_tokens: int = 300,
    timeout: int = 60,
    thinking_disabled: bool = False,
) -> dict[str, Any]:
    """Try Go then official DeepSeek and return the raw JSON response."""
    payload = {
        "messages": messages,
        "temperature": 0,
        "max_tokens": max_tokens,
        "stream": False,
    }
    if thinking_disabled:
        payload["thinking"] = {"type": "disabled"}
    if cfg.OPENCODE_GO_API_KEY:
        started = time.monotonic()
        try:
            go_payload = {**payload, "model": cfg.OPENCODE_GO_MODEL}
            data = _post_json(
                cfg.OPENCODE_GO_BASE_URL.rstrip("/") + "/chat/completions",
                cfg.OPENCODE_GO_API_KEY,
                go_payload,
                timeout,
                go=True,
            )
            input_tokens, output_tokens = usage_from_response(data)
            record_usage(
                caller,
                backend="opencode_go",
                model=cfg.OPENCODE_GO_MODEL,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                success=True,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            _notify_transition(caller, False)
            return data
        except Exception as exc:  # noqa: BLE001 - official fallback follows
            record_usage(
                caller,
                backend="opencode_go",
                model=cfg.OPENCODE_GO_MODEL,
                success=False,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=int((time.monotonic() - started) * 1000),
            )
    if not cfg.LLM_API_KEY:
        _notify_transition(caller, True, "DeepSeek 官方 key 未配置")
        raise RuntimeError("LLM 服务未配置")
    started = time.monotonic()
    try:
        official_payload = {**payload, "model": cfg.LLM_MODEL}
        data = _post_json(
            cfg.LLM_API_BASE.rstrip("/") + "/chat/completions",
            cfg.LLM_API_KEY,
            official_payload,
            timeout,
            go=False,
        )
        input_tokens, output_tokens = usage_from_response(data)
        record_usage(
            caller,
            backend="deepseek_official",
            model=cfg.LLM_MODEL,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            success=True,
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        _notify_transition(caller, bool(cfg.OPENCODE_GO_API_KEY))
        return data
    except Exception as exc:
        record_usage(
            caller,
            backend="deepseek_official",
            model=cfg.LLM_MODEL,
            success=False,
            error=f"{type(exc).__name__}: {exc}",
            duration_ms=int((time.monotonic() - started) * 1000),
        )
        _notify_transition(caller, True, f"{type(exc).__name__}: {exc}")
        raise


class _Completions:
    def __init__(self, owner: "FallbackChatClient") -> None:
        self._owner = owner

    def create(self, **kwargs: Any) -> Any:
        return self._owner._create(kwargs)


class _Chat:
    def __init__(self, owner: "FallbackChatClient") -> None:
        self.completions = _Completions(owner)


class FallbackChatClient:
    """Minimal OpenAI-client-compatible wrapper with per-attempt accounting."""

    def __init__(
        self,
        *,
        caller: str,
        primary: Optional[Any],
        fallback: Optional[Any],
    ) -> None:
        self.caller = caller
        self.primary = primary
        self.fallback = fallback
        self.chat = _Chat(self)

    def _create(self, kwargs: dict[str, Any]) -> Any:
        request = dict(kwargs)
        if self.primary is not None and cfg.OPENCODE_GO_API_KEY:
            started = time.monotonic()
            try:
                request["model"] = cfg.OPENCODE_GO_MODEL
                response = self.primary.chat.completions.create(**request)
                input_tokens, output_tokens = usage_from_response(response)
                record_usage(
                    self.caller,
                    backend="opencode_go",
                    model=cfg.OPENCODE_GO_MODEL,
                    input_tokens=input_tokens,
                    output_tokens=output_tokens,
                    success=True,
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
                _notify_transition(self.caller, False)
                return response
            except Exception as exc:  # noqa: BLE001 - fallback follows
                record_usage(
                    self.caller,
                    backend="opencode_go",
                    model=cfg.OPENCODE_GO_MODEL,
                    success=False,
                    error=f"{type(exc).__name__}: {exc}",
                    duration_ms=int((time.monotonic() - started) * 1000),
                )
        if self.fallback is None:
            _notify_transition(self.caller, True, "官方 fallback client 未配置")
            raise RuntimeError("LLM 服务未配置")
        started = time.monotonic()
        try:
            request["model"] = cfg.LLM_MODEL
            response = self.fallback.chat.completions.create(**request)
            input_tokens, output_tokens = usage_from_response(response)
            record_usage(
                self.caller,
                backend="deepseek_official",
                model=cfg.LLM_MODEL,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                success=True,
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            _notify_transition(
                self.caller,
                self.primary is not None and bool(cfg.OPENCODE_GO_API_KEY),
            )
            return response
        except Exception as exc:
            record_usage(
                self.caller,
                backend="deepseek_official",
                model=cfg.LLM_MODEL,
                success=False,
                error=f"{type(exc).__name__}: {exc}",
                duration_ms=int((time.monotonic() - started) * 1000),
            )
            _notify_transition(self.caller, True, f"{type(exc).__name__}: {exc}")
            raise


def build_qa_client(caller: str = "qa") -> FallbackChatClient:
    """Build the OpenAI-compatible client used by the QA engine."""
    try:
        from openai import OpenAI
    except Exception as exc:  # pragma: no cover - dependency is deployed
        raise RuntimeError("缺少 openai 依赖") from exc

    primary = None
    if cfg.OPENCODE_GO_API_KEY:
        primary = OpenAI(
            api_key=cfg.OPENCODE_GO_API_KEY,
            base_url=cfg.OPENCODE_GO_BASE_URL,
            default_headers={
                "User-Agent": cfg.OPENCODE_GO_USER_AGENT,
                "x-opencode-session": cfg.OPENCODE_GO_SESSION,
            },
            timeout=600.0,
        )
    fallback = None
    if cfg.LLM_API_KEY:
        fallback = OpenAI(
            api_key=cfg.LLM_API_KEY,
            base_url=cfg.LLM_API_BASE,
            timeout=600.0,
        )
    return FallbackChatClient(caller=caller, primary=primary, fallback=fallback)
