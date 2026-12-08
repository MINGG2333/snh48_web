from __future__ import annotations

import hashlib
import unittest
from unittest import mock

from website import schedule_publish_review as review


class SchedulePublishReviewTests(unittest.TestCase):
    def test_duplicate_last_sent_is_rejected(self) -> None:
        text = "12/11 19:30 公演《Another Season》"
        with self.assertRaises(review.ReviewRejected) as ctx:
            review.review_message(
                text,
                last_sent={"text_sha256": hashlib.sha256(text.encode()).hexdigest()},
            )
        self.assertEqual(ctx.exception.category, "spam")
        self.assertIn("重复", ctx.exception.reason)

    def test_duplicate_pending_job_is_rejected(self) -> None:
        text = "12/11 19:30 公演《Another Season》"
        with self.assertRaises(review.ReviewRejected) as ctx:
            review.review_message(
                text,
                jobs=[{"status": "scheduled", "text": text}],
            )
        self.assertEqual(ctx.exception.category, "spam")

    def test_schedule_message_is_allowed_by_reviewer(self) -> None:
        with mock.patch.object(
            review,
            "_call_llm",
            return_value={"allowed": True, "category": "schedule", "reason": "与行程相关"},
        ):
            result = review.review_message(
                "12/11 19:30 公演《Another Season》，地点上海Modern Sky Lab。",
                draft_text="12/11 19:30 公演《Another Season》",
                entries=[{"date": "2026-12-11", "type": "公演"}],
            )
        self.assertTrue(result["allowed"])
        self.assertEqual(result["category"], "schedule")

    def test_unrelated_message_is_rejected_by_reviewer(self) -> None:
        with mock.patch.object(
            review,
            "_call_llm",
            return_value={"allowed": False, "category": "unrelated", "reason": "与行程无关"},
        ):
            with self.assertRaises(review.ReviewRejected) as ctx:
                review.review_message("今天天气不错")
        self.assertEqual(ctx.exception.category, "unrelated")

    def test_official_footer_is_passed_with_prompt_whitelist(self) -> None:
        message = (
            "📅 近期行程\n\n12/11（五）19:30 公演《Another Season》📍上海Modern Sky Lab\n\n"
            "神秘代码：488132320（招新扩员中）"
        )
        captured = {}

        def fake_llm(text, *, draft_text, entries):
            captured["text"] = text
            return {"allowed": True, "category": "schedule", "reason": "行程公告+官方群号"}

        self.assertIn("488132320", review.SYSTEM_PROMPT)
        self.assertIn("应援会官方群号", review.SYSTEM_PROMPT)
        with mock.patch.object(review, "_call_llm", side_effect=fake_llm):
            result = review.review_message(
                message,
                draft_text=message,
                entries=[{"date": "2026-12-11", "type": "公演"}],
            )
        self.assertTrue(result["allowed"])
        self.assertIn("神秘代码：488132320", captured["text"])

    def test_nonstandard_recruitment_number_remains_reviewable(self) -> None:
        message = "12/11 19:30 公演《Another Season》\n神秘代码：123456789"
        with mock.patch.object(
            review,
            "_call_llm",
            return_value={"allowed": False, "category": "unsafe", "reason": "非官方群号"},
        ) as llm:
            with self.assertRaises(review.ReviewRejected) as ctx:
                review.review_message(message)
        self.assertEqual(ctx.exception.category, "unsafe")
        self.assertIn("123456789", llm.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
