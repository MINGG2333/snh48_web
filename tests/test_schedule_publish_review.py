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

    def test_standard_footer_is_removed_before_review(self) -> None:
        message = (
            "📅 近期行程\n\n12/11（五）19:30 公演《Another Season》📍上海Modern Sky Lab\n\n"
            + review.STANDARD_FOOTER
        )
        captured = {}

        def fake_llm(text, *, draft_text, entries):
            captured["text"] = text
            captured["draft_text"] = draft_text
            return {"allowed": True, "category": "schedule", "reason": "行程公告"}

        with mock.patch.object(review, "_call_llm", side_effect=fake_llm):
            result = review.review_message(
                message,
                draft_text=message,
                entries=[{"date": "2026-12-11", "type": "公演"}],
            )
        self.assertTrue(result["allowed"])
        self.assertNotIn("神秘代码", captured["text"])
        self.assertNotIn("神秘代码", captured["draft_text"])
        self.assertIn("Another Season", captured["text"])

    def test_footer_only_is_rejected_without_llm(self) -> None:
        with mock.patch.object(review, "_call_llm") as llm:
            with self.assertRaises(review.ReviewRejected) as ctx:
                review.review_message(review.STANDARD_FOOTER)
        self.assertEqual(ctx.exception.category, "unrelated")
        llm.assert_not_called()

    def test_nonstandard_recruitment_footer_is_still_reviewed(self) -> None:
        message = "12/11 19:30 公演《Another Season》\n神秘代码：123456789"
        with mock.patch.object(
            review,
            "_call_llm",
            return_value={"allowed": False, "category": "unsafe", "reason": "广告"},
        ) as llm:
            with self.assertRaises(review.ReviewRejected) as ctx:
                review.review_message(message)
        self.assertEqual(ctx.exception.category, "unsafe")
        self.assertIn("神秘代码", llm.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
