from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from website import media_fallback


class RoomMediaRestoreRequestTest(unittest.TestCase):
    def test_room_media_path_enqueues_worker_compatible_request(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            with mock.patch.object(media_fallback, "RESTORE_REQUEST_DIR", root):
                request_id = media_fallback.request_room_media_path("images/20251109_163527_img.jpg")
                self.assertIsNotNone(request_id)
                path = root / f"{request_id}.json"
                self.assertTrue(path.is_file())
                payload = json.loads(path.read_text(encoding="utf-8"))
                self.assertEqual(payload["kind"], "room_images")
                self.assertEqual(payload["filename"], "20251109_163527_img.jpg")
                self.assertEqual(
                    payload["target_path"],
                    "room_record/陈嘉仪_161808449/images/20251109_163527_img.jpg",
                )
                self.assertEqual(
                    media_fallback.request_room_media_path("images/20251109_163527_img.jpg"),
                    request_id,
                )

    def test_room_media_path_rejects_traversal_and_nested_paths(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            with mock.patch.object(media_fallback, "RESTORE_REQUEST_DIR", root):
                self.assertIsNone(media_fallback.request_room_media_path("../secret.jpg"))
                self.assertIsNone(media_fallback.request_room_media_path("images/sub/a.jpg"))
                self.assertIsNone(media_fallback.request_room_media_path("unknown/a.jpg"))
                self.assertEqual(list(root.iterdir()), [])

    def test_live_cover_request_uses_room_live_covers_kind(self) -> None:
        with tempfile.TemporaryDirectory() as raw:
            root = Path(raw)
            with mock.patch.object(media_fallback, "RESTORE_REQUEST_DIR", root):
                request_id = media_fallback.request_media_restore(
                    kind="room_live_covers",
                    filename="20261222_000000.jpg",
                    target_path="room_record/陈嘉仪_161808449/live_covers/20261222_000000.jpg",
                )
                self.assertIsNotNone(request_id)
                payload = json.loads((root / f"{request_id}.json").read_text(encoding="utf-8"))
                self.assertEqual(payload["kind"], "room_live_covers")
                self.assertEqual(payload["filename"], "20261222_000000.jpg")


if __name__ == "__main__":
    unittest.main()
