from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import patch

from website import llm_fallback


class _Completions:
    def __init__(self, result=None, error=None, calls=None):
        self.result = result
        self.error = error
        self.calls = calls if calls is not None else []

    def create(self, **kwargs):
        self.calls.append(dict(kwargs))
        if self.error:
            raise self.error
        return self.result


class _Client:
    def __init__(self, completions):
        self.chat = SimpleNamespace(completions=completions)


class LlmFallbackTests(unittest.TestCase):
    def test_primary_success_uses_go_model(self) -> None:
        calls = []
        response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=10, completion_tokens=5))
        primary = _Client(_Completions(result=response, calls=calls))
        fallback = _Client(_Completions(error=RuntimeError("should not run")))
        with (
            patch.object(llm_fallback.cfg, "OPENCODE_GO_API_KEY", "go-key"),
            patch.object(llm_fallback.cfg, "OPENCODE_GO_MODEL", "go-model"),
            patch.object(llm_fallback.cfg, "LLM_MODEL", "official-model"),
            patch.object(llm_fallback, "record_usage"),
            patch.object(llm_fallback, "_notify_transition"),
        ):
            client = llm_fallback.FallbackChatClient(
                caller="qa", primary=primary, fallback=fallback
            )
            result = client.chat.completions.create(model="ignored", messages=[])
        self.assertIs(result, response)
        self.assertEqual(calls[0]["model"], "go-model")

    def test_primary_failure_falls_back_to_official(self) -> None:
        calls = []
        response = SimpleNamespace(usage=SimpleNamespace(prompt_tokens=7, completion_tokens=3))
        primary = _Client(_Completions(error=RuntimeError("go down")))
        fallback = _Client(_Completions(result=response, calls=calls))
        with (
            patch.object(llm_fallback.cfg, "OPENCODE_GO_API_KEY", "go-key"),
            patch.object(llm_fallback.cfg, "OPENCODE_GO_MODEL", "go-model"),
            patch.object(llm_fallback.cfg, "LLM_MODEL", "official-model"),
            patch.object(llm_fallback, "record_usage"),
            patch.object(llm_fallback, "_notify_transition") as notify,
        ):
            client = llm_fallback.FallbackChatClient(
                caller="qa", primary=primary, fallback=fallback
            )
            result = client.chat.completions.create(model="ignored", messages=[])
        self.assertIs(result, response)
        self.assertEqual(calls[0]["model"], "official-model")
        notify.assert_called_with("qa", True)


if __name__ == "__main__":
    unittest.main()
