from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from website import annual_report_shares as shares
from website import config as cfg


class AnnualReportSharesTests(unittest.TestCase):
    def test_loads_shares_and_validates_fields(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "annual_report_shares.json"
            path.write_text(
                json.dumps(
                    {
                        "generated_at": "2026-12-27 03:00:00",
                        "coverage": {"pairs": 2},
                        "users": {
                            "172884074": {
                                "sender_name": "xxgg2333",
                                "latest_shared_at": "2026-12-23 17:58:05",
                                "shared_stars": [
                                    {"star_id": "161808449", "star_name": "陈嘉仪", "shared_at": "2026-12-23 17:58:05"},
                                    {"star_id": "bad", "star_name": "坏数据", "shared_at": "2026-12-23 17:00:00"},
                                ],
                            },
                            "bad": {
                                "shared_stars": [{"star_id": "161808449"}],
                            },
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with mock.patch.object(cfg, "ANNUAL_REPORT_SHARES_PATH", str(path)):
                shares.clear_cache()
                try:
                    summary = shares.summary()
                    self.assertTrue(summary["available"])
                    self.assertEqual(summary["users_count"], 1)
                    self.assertEqual(summary["pairs_count"], 2)
                    entry = shares.get_user("172884074")
                    self.assertEqual(entry["shared_stars"], [{"star_id": "161808449", "star_name": "陈嘉仪", "shared_at": "2026-12-23 17:58:05"}])
                    self.assertIsNone(shares.get_user("bad"))
                    recent = shares.recent_users(5)
                    self.assertEqual([item["report_user_id"] for item in recent], ["172884074"])
                    self.assertEqual(shares.user_ids(), {"172884074"})
                finally:
                    shares.clear_cache()

    def test_missing_file_returns_empty_summary(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            with mock.patch.object(cfg, "ANNUAL_REPORT_SHARES_PATH", str(Path(tmp) / "missing.json")):
                shares.clear_cache()
                try:
                    self.assertFalse(shares.summary()["available"])
                    self.assertEqual(shares.all_users(), [])
                finally:
                    shares.clear_cache()


if __name__ == "__main__":
    unittest.main()
