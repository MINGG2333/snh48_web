from __future__ import annotations

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from fastapi import Response

from website import config as cfg
from website import identity_index
from website import redblue_ledger_api


class IdentityIndexCacheTests(unittest.TestCase):
    def test_fallback_changes_do_not_invalidate_primary_index(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            primary = root / "identity.json"
            fallback = root / "fallback.json"
            primary.write_text(
                json.dumps({"accounts": {"1001": {"latest_name": "小甲"}}}, ensure_ascii=False),
                encoding="utf-8",
            )
            fallback.write_text(json.dumps({"nicknames": []}), encoding="utf-8")
            old_path = cfg.REDBLUE_IDENTITY_INDEX_PATH
            old_fallback = cfg.REDBLUE_IDENTITY_FALLBACK_PATHS
            cfg.REDBLUE_IDENTITY_INDEX_PATH = str(primary)
            cfg.REDBLUE_IDENTITY_FALLBACK_PATHS = {
                "sender_identity_map": str(fallback),
                "sender_profiles": "",
                "fan_name_map": "",
            }
            identity_index.clear_cache()
            try:
                with mock.patch.object(identity_index, "_build", wraps=identity_index._build) as build:
                    first = identity_index.redblue_index()
                    fallback.write_text(json.dumps({"nicknames": [{"sender_name": "新名"}]}), encoding="utf-8")
                    second = identity_index.redblue_index()
                self.assertEqual(build.call_count, 1)
                self.assertIs(first["by_id"], second["by_id"])
                self.assertEqual(identity_index.latest_names_by_id()["1001"], "小甲")
            finally:
                cfg.REDBLUE_IDENTITY_INDEX_PATH = old_path
                cfg.REDBLUE_IDENTITY_FALLBACK_PATHS = old_fallback
                identity_index.clear_cache()

    def test_compact_web_index_is_preferred(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full = root / "fan_identity_index.json"
            web = root / "fan_identity_web.json"
            full.write_text(
                json.dumps(
                    {"accounts": {"1001": {"latest_name": "旧昵称"}}},
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            time.sleep(0.01)
            web.write_text(
                json.dumps(
                    {
                        "generated_at": "2026-11-05 12:00:00",
                        "latest": {"1001": "新昵称"},
                        "names": {"新昵称": ["1001"], "旧昵称": ["1001"]},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            old_path = cfg.REDBLUE_IDENTITY_INDEX_PATH
            old_web = getattr(cfg, "REDBLUE_IDENTITY_WEB_PATH", "")
            old_fallback = cfg.REDBLUE_IDENTITY_FALLBACK_PATHS
            cfg.REDBLUE_IDENTITY_INDEX_PATH = str(full)
            cfg.REDBLUE_IDENTITY_WEB_PATH = str(web)
            cfg.REDBLUE_IDENTITY_FALLBACK_PATHS = {}
            identity_index.clear_cache()
            try:
                index = identity_index.redblue_index()
                self.assertEqual(index["by_id"]["1001"]["latest_name"], "新昵称")
                self.assertEqual(index["by_name"]["旧昵称"]["ids"], {"1001"})
                self.assertEqual(identity_index.latest_names_by_id()["1001"], "新昵称")
            finally:
                cfg.REDBLUE_IDENTITY_INDEX_PATH = old_path
                cfg.REDBLUE_IDENTITY_WEB_PATH = old_web
                cfg.REDBLUE_IDENTITY_FALLBACK_PATHS = old_fallback
                identity_index.clear_cache()

    def test_search_users_matches_pocket_id_and_nickname_prefixes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full = root / "fan_identity_index.json"
            web = root / "fan_identity_web.json"
            web.write_text(
                json.dumps(
                    {
                        "generated_at": "2026-12-23 09:05:22",
                        "latest": {
                            "172884074": "xxgg2333",
                            "172889999": "xxgg小号",
                            "1001": "新昵称",
                            "1002": "新昵称二",
                            "2000": "小偶像粉丝",
                        },
                        "names": {
                            "xxgg2333": ["172884074"],
                            "xxgg小号": ["172889999"],
                            "旧昵称": ["1001"],
                            "新昵称": ["1001"],
                            "新昵称二": ["1002"],
                            "小偶像粉丝": ["2000"],
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with (
                mock.patch.object(cfg, "REDBLUE_IDENTITY_INDEX_PATH", str(full)),
                mock.patch.object(cfg, "REDBLUE_IDENTITY_WEB_PATH", str(web)),
                mock.patch.object(cfg, "REDBLUE_IDENTITY_FALLBACK_PATHS", {}),
            ):
                identity_index.clear_cache()
                try:
                    id_results = identity_index.search_users("17288", limit=10)
                    self.assertEqual(
                        [item["fan_id"] for item in id_results],
                        ["172884074", "172889999"],
                    )
                    self.assertEqual(id_results[0]["latest_name"], "xxgg2333")
                    self.assertEqual(id_results[0]["matched_by"], "id")
                    self.assertNotIn("matched_name", id_results[0])

                    name_results = identity_index.search_users("XXGG", limit=10)
                    self.assertEqual(
                        {item["fan_id"] for item in name_results},
                        {"172884074", "172889999"},
                    )
                    self.assertEqual(name_results[0]["matched_by"], "name")

                    alias_results = identity_index.search_users("旧昵", limit=10)
                    self.assertEqual(
                        alias_results,
                        [
                            {
                                "fan_id": "1001",
                                "latest_name": "新昵称",
                                "matched_by": "name",
                                "matched_name": "旧昵称",
                            }
                        ],
                    )
                    self.assertEqual(
                        identity_index.search_users("172884074", limit=1),
                        [
                            {
                                "fan_id": "172884074",
                                "latest_name": "xxgg2333",
                                "matched_by": "id",
                            }
                        ],
                    )
                    self.assertEqual(identity_index.search_users("   "), [])
                finally:
                    identity_index.clear_cache()

    def test_search_users_matches_middle_and_end_substrings_and_prefers_ids(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full = root / "fan_identity_index.json"
            web = root / "fan_identity_web.json"
            web.write_text(
                json.dumps(
                    {
                        "generated_at": "2026-12-27 03:00:00",
                        "latest": {
                            "172884074": "xxgg2333",
                            "172880074": "甲乙丙",
                            "8189378947": "深宅不露Zzzz",
                        },
                        "names": {
                            "xxgg2333": ["172884074"],
                            "甲乙丙": ["172880074"],
                            "深宅不露Zzzz": ["8189378947"],
                            "旧别名含2333": ["172880074"],
                        },
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with (
                mock.patch.object(cfg, "REDBLUE_IDENTITY_INDEX_PATH", str(full)),
                mock.patch.object(cfg, "REDBLUE_IDENTITY_WEB_PATH", str(web)),
                mock.patch.object(cfg, "REDBLUE_IDENTITY_FALLBACK_PATHS", {}),
            ):
                identity_index.clear_cache()
                try:
                    by_id_end = identity_index.search_users("4074", limit=10)
                    self.assertEqual([item["fan_id"] for item in by_id_end], ["172884074"])
                    self.assertEqual(by_id_end[0]["matched_by"], "id")

                    by_name_middle = identity_index.search_users("gg23", limit=10)
                    self.assertEqual(
                        [(item["fan_id"], item["latest_name"]) for item in by_name_middle],
                        [("172884074", "xxgg2333")],
                    )
                    by_name_end = identity_index.search_users("不露", limit=10)
                    self.assertEqual(by_name_end[0]["fan_id"], "8189378947")

                    alias = identity_index.search_users("2333", limit=10)
                    self.assertEqual(
                        {item["fan_id"] for item in alias},
                        {"172884074", "172880074"},
                    )
                    self.assertIn(
                        {
                            "fan_id": "172880074",
                            "latest_name": "甲乙丙",
                            "matched_by": "name",
                            "matched_name": "旧别名含2333",
                        },
                        alias,
                    )

                    preferred = identity_index.search_users(
                        "2333", limit=1, preferred_ids={"172880074"}
                    )
                    self.assertEqual(preferred[0]["fan_id"], "172880074")
                finally:
                    identity_index.clear_cache()

    def test_search_users_loads_stale_cache_in_background_after_file_change(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            full = root / "fan_identity_index.json"
            web = root / "fan_identity_web.json"
            web.write_text(
                json.dumps(
                    {
                        "generated_at": "2026-12-27 03:00:00",
                        "latest": {"1001": "旧名"},
                        "names": {"旧名": ["1001"]},
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            with (
                mock.patch.object(cfg, "REDBLUE_IDENTITY_INDEX_PATH", str(full)),
                mock.patch.object(cfg, "REDBLUE_IDENTITY_WEB_PATH", str(web)),
                mock.patch.object(cfg, "REDBLUE_IDENTITY_FALLBACK_PATHS", {}),
            ):
                identity_index.clear_cache()
                try:
                    first = identity_index.search_users("1001", limit=5)
                    self.assertEqual(first[0]["latest_name"], "旧名")
                    # Touch/change file signature; avoid worker thread in unit test.
                    time.sleep(0.02)
                    web.write_text(
                        json.dumps(
                            {
                                "generated_at": "2026-12-27 03:05:00",
                                "latest": {"1001": "新名"},
                                "names": {"新名": ["1001"]},
                            },
                            ensure_ascii=False,
                        ),
                        encoding="utf-8",
                    )
                    with mock.patch.object(identity_index.threading, "Thread") as thread:
                        stale = identity_index.search_users("1001", limit=5)
                    self.assertEqual(stale[0]["latest_name"], "旧名")
                    thread.assert_called_once()
                finally:
                    identity_index.clear_cache()

    def test_redblue_data_read_does_not_trigger_room_live_sync(self) -> None:
        with mock.patch.object(
            redblue_ledger_api,
            "_load_filtered",
            return_value=({"entries": [], "aliases": []}, []),
        ), mock.patch.object(redblue_ledger_api, "_sync_room_live_now") as sync:
            payload = redblue_ledger_api.get_redblue_data(
                response=Response(),
                source="all",
                status_filter="all",
                keyword="",
                date_from="",
                date_to="",
                sort="time_asc",
                include_duplicate=True,
                _=True,
            )
        sync.assert_not_called()
        self.assertEqual(payload["entries"], [])


if __name__ == "__main__":
    unittest.main()
