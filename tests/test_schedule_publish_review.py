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


if __name__ == "__main__":
    unittest.main()
