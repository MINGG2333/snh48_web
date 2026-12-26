from __future__ import annotations

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient

from website import flip_members
from website.flip_cards_api import router


class FlipCardsApiTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.data_dir = self.root / "flip_data"
        self.dataset_path = self.data_dir / "web" / "flip_cards.json"
        (self.data_dir / "web").mkdir(parents=True)
        (self.data_dir / "audio").mkdir()
        (self.data_dir / "audio" / "voice.mp3").write_bytes(b"0123456789")
        self.dataset_path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "member": "测试成员",
                    "member_avatar_text": "嘉仪",
                    "summary": {"total": 1, "answered": 1},
                    "records": [
                        {
                            "question_id": "q1",
                            "status": "answered",
                            "answer_type": "audio",
                            "qtime_text": "2026-07-20 20:00",
                            "content": "问题",
                            "audio_transcript": {"text": "这是语音转录"},
                            "media": {
                                "kind": "audio",
                                "filename": "voice.mp3",
                            },
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        app = FastAPI()
        app.include_router(router)
        self.auth_headers = {"X-Flip-Cards-Password": "test-password"}
        self.patches = [
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_PASSWORD", "test-password"),
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_DATASET_PATH", str(self.dataset_path)),
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_DATA_DIR", str(self.data_dir)),
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNTS_PATH", str(self.data_dir / "web" / "accounts.json")),
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", False),
        ]
        for patcher in self.patches:
            patcher.start()
        self.client = AsyncClient(
            transport=ASGITransport(app=app),
            base_url="http://testserver",
        )

    async def asyncTearDown(self) -> None:
        await self.client.aclose()
        for patcher in reversed(self.patches):
            patcher.stop()
        self.tmp.cleanup()

    async def test_login_is_memory_only_and_media_uses_signed_url(self) -> None:
        self.assertEqual((await self.client.get("/api/flip-cards/data")).status_code, 401)
        login = await self.client.post("/api/flip-cards/login", json={"password": "test-password"})
        self.assertEqual(login.status_code, 200)
        self.assertNotIn("flip_cards_auth", login.cookies)

        # 登录只校验密码，不再下发 Cookie：刷新页面必须重新输入密码。
        self.assertEqual((await self.client.get("/api/flip-cards/data")).status_code, 401)

        status = await self.client.get("/api/flip-cards/status", headers=self.auth_headers)
        self.assertEqual(status.status_code, 200)
        self.assertTrue(status.json()["dataset_exists"])
        self.assertTrue(status.json()["dataset_version"])

        data = await self.client.get("/api/flip-cards/data", headers=self.auth_headers)
        self.assertEqual(data.status_code, 200)
        record = data.json()["records"][0]
        self.assertEqual(record["qtime_text"], "2026-07-20 20:00")
        self.assertEqual(record["audio_transcript"]["text"], "这是语音转录")
        media_url = record["media"]["url"]
        self.assertTrue(media_url.startswith("/api/flip-cards/flip_data/audio/voice.mp3?mt="))
        self.assertIn("&ms=", media_url)

        # 媒体元素带不了请求头，靠页面内短时签名 URL 播放。
        media = await self.client.get(media_url, headers={"Range": "bytes=2-5"})
        self.assertEqual(media.status_code, 206)
        self.assertEqual(media.content, b"2345")
        self.assertEqual(media.headers["content-range"], "bytes 2-5/10")

        tampered = media_url.replace("&ms=", "&ms=0")
        self.assertEqual((await self.client.get(tampered)).status_code, 401)

        html = await self.client.get("/api/flip-cards/html")
        self.assertEqual(html.status_code, 404)

    async def test_official_cdn_is_primary_and_local_archive_is_fallback(self) -> None:
        self.dataset_path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "member": "测试成员",
                    "member_avatar_text": "嘉仪",
                    "summary": {"total": 1, "answered": 1},
                    "records": [
                        {
                            "question_id": "q-official",
                            "status": "answered",
                            "answer_type": "audio",
                            "media": {
                                "kind": "audio",
                                "filename": "voice.mp3",
                                "official_url": "https://mp4-new1.48.cn/2026/0410/demo.aac",
                            },
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        data = await self.client.get("/api/flip-cards/data", headers=self.auth_headers)
        self.assertEqual(data.status_code, 200)
        media = data.json()["records"][0]["media"]
        self.assertEqual(media["url"], "https://mp4-new1.48.cn/2026/0410/demo.aac")
        self.assertEqual(media["media_source"], "official")
        self.assertTrue(
            media["fallback_url"].startswith(
                "/api/flip-cards/flip_data/audio/voice.mp3?mt="
            )
        )
        fallback = await self.client.get(media["fallback_url"])
        self.assertEqual(fallback.status_code, 200)
        self.assertEqual(fallback.content, b"0123456789")

        # 非 48 CDN 或不安全的官方地址不能成为主播放源。
        self.dataset_path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "member": "测试成员",
                    "member_avatar_text": "嘉仪",
                    "summary": {"total": 1, "answered": 1},
                    "records": [
                        {
                            "question_id": "q-unsafe",
                            "status": "answered",
                            "answer_type": "audio",
                            "media": {
                                "kind": "audio",
                                "filename": "voice.mp3",
                                "official_url": "https://evil.example.com/demo.aac",
                            },
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        data = await self.client.get("/api/flip-cards/data", headers=self.auth_headers)
        media = data.json()["records"][0]["media"]
        self.assertTrue(media["url"].startswith("/api/flip-cards/flip_data/audio/voice.mp3?mt="))
        self.assertEqual(media["media_source"], "local")

    async def test_official_cdn_works_without_filename_when_local_copy_evicted(self) -> None:
        self.dataset_path.write_text(
            json.dumps(
                {
                    "schema_version": 2,
                    "member": "测试成员",
                    "member_avatar_text": "嘉仪",
                    "summary": {"total": 1, "answered": 1},
                    "records": [
                        {
                            "question_id": "q-official-only",
                            "status": "answered",
                            "answer_type": "audio",
                            "media": {
                                "kind": "audio",
                                "filename": "",
                                "official_url": "https://mp4-new1.48.cn/2026/0410/demo.aac",
                            },
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        data = await self.client.get("/api/flip-cards/data", headers=self.auth_headers)
        self.assertEqual(data.status_code, 200)
        media = data.json()["records"][0]["media"]
        self.assertEqual(media["url"], "https://mp4-new1.48.cn/2026/0410/demo.aac")
        self.assertEqual(media["media_source"], "official")
        self.assertNotIn("fallback_url", media)

    async def test_official_url_is_primary_and_missing_fallback_enqueues_restore(self) -> None:
        payload = json.loads(self.dataset_path.read_text(encoding="utf-8"))
        payload["records"][0]["media"]["official_url"] = "https://mp4-new1.48.cn/example/voice.m4a"
        self.dataset_path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        data = await self.client.get("/api/flip-cards/data", headers=self.auth_headers)
        self.assertEqual(data.status_code, 200)
        media = data.json()["records"][0]["media"]
        self.assertEqual(media["url"], "https://mp4-new1.48.cn/example/voice.m4a")
        self.assertTrue(media["fallback_url"].startswith("/api/flip-cards/flip_data/audio/voice.mp3?mt="))

        (self.data_dir / "audio" / "voice.mp3").unlink()
        requests = self.root / "restore-requests"
        with mock.patch("website.flip_cards_api.RESTORE_REQUEST_DIR", requests):
            response = await self.client.post(
                "/api/flip-cards/restore",
                json={"kind": "audio", "filename": "voice.mp3", "question_id": "q1"},
                headers=self.auth_headers,
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "queued")
        files = list(requests.glob("*.json"))
        self.assertEqual(len(files), 1)
        request = json.loads(files[0].read_text(encoding="utf-8"))
        self.assertEqual(request["kind"], "audio")
        self.assertEqual(request["filename"], "voice.mp3")
        self.assertEqual(request["target_path"], "flip_data/audio/voice.mp3")

    async def test_selects_account_scoped_dataset_and_media_from_manifest(self) -> None:
        account_id = "172884074"
        (self.data_dir / "web" / "accounts").mkdir()
        (self.data_dir / "audio" / account_id).mkdir()
        (self.data_dir / "audio" / account_id / "scoped.mp3").write_bytes(b"account-audio")
        (self.data_dir / "web" / "accounts.json").write_text(
            json.dumps({
                "schema_version": 1,
                "default_account_id": account_id,
                "accounts": [{"id": account_id, "nickname": "xxgg2333"}],
            }),
            encoding="utf-8",
        )
        (self.data_dir / "web" / "accounts" / f"{account_id}.json").write_text(
            json.dumps({
                "schema_version": 3,
                "account": {"id": account_id, "nickname": "xxgg2333"},
                "summary": {"total": 1},
                "records": [{"question_id": "q2", "media": {"kind": "audio", "filename": "scoped.mp3"}}],
            }),
            encoding="utf-8",
        )
        accounts = await self.client.get("/api/flip-cards/accounts", headers=self.auth_headers)
        self.assertEqual(accounts.json()["accounts"][0]["nickname"], "xxgg2333")
        data = await self.client.get(
            f"/api/flip-cards/data?account_id={account_id}", headers=self.auth_headers
        )
        self.assertEqual(data.json()["account"]["id"], account_id)
        media_url = data.json()["records"][0]["media"]["url"]
        self.assertTrue(
            media_url.startswith(
                f"/api/flip-cards/accounts/{account_id}/flip_data/audio/scoped.mp3?mt="
            )
        )
        media = await self.client.get(media_url)
        self.assertEqual(media.content, b"account-audio")
        missing = await self.client.get(
            "/api/flip-cards/data?account_id=999999", headers=self.auth_headers
        )
        self.assertEqual(missing.status_code, 404)

        status = await self.client.get(
            f"/api/flip-cards/status?account_id={account_id}", headers=self.auth_headers
        )
        self.assertEqual(status.json()["account_id"], account_id)
        self.assertTrue(status.json()["dataset_version"])

    async def test_account_management_is_disabled_on_non_primary_node(self) -> None:
        capability = await self.client.get(
            "/api/flip-cards/account-management/status", headers=self.auth_headers
        )
        self.assertFalse(capability.json()["enabled"])
        response = await self.client.post(
            "/api/flip-cards/account-management/send-sms",
            json={"phone": "13800001234", "area": "86"},
            headers={**self.auth_headers, "Origin": "http://testserver"},
        )
        self.assertEqual(response.status_code, 403)
        latest = await self.client.get(
            "/api/flip-cards/account-management/latest-job?account_id=172884074",
            headers=self.auth_headers,
        )
        self.assertEqual(latest.status_code, 403)

    async def test_account_management_requires_same_origin(self) -> None:
        with mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True):
            response = await self.client.post(
                "/api/flip-cards/account-management/send-sms",
                json={"phone": "13800001234", "area": "86"},
                headers={**self.auth_headers, "Origin": "https://evil.example"},
            )
        self.assertEqual(response.status_code, 403)

    async def test_latest_job_uses_safe_account_id_and_admin_bridge(self) -> None:
        with (
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True),
            mock.patch(
                "website.flip_cards_api._run_account_admin",
                return_value={"ok": True, "job": {"job_id": "a" * 32, "state": "running"}},
            ) as run_admin,
        ):
            response = await self.client.get(
                "/api/flip-cards/account-management/latest-job?account_id=172884074",
                headers=self.auth_headers,
            )

        self.assertEqual(response.status_code, 200)
        run_admin.assert_called_once_with("latest-job", {"account_id": "172884074"})

    def _write_manifest(self, accounts: list[dict] | None = None) -> None:
        if accounts is None:
            accounts = [{"id": "172884074", "nickname": "xxgg2333"}]
        (self.data_dir / "web" / "accounts.json").write_text(
            json.dumps({
                "schema_version": 1,
                "default_account_id": accounts[0]["id"] if accounts else "",
                "accounts": accounts,
            }),
            encoding="utf-8",
        )

    def _send_payload(self, **overrides) -> dict:
        payload = {
            "operation_id": "a" * 32,
            "account_id": "172884074",
            "member_id": "161808449",
            "member_name": "陈嘉仪",
            "member_group": "SNH48 HII队",
            "content": "测试翻牌提问",
            "type": 2,
            "answer_type": 2,
            "cost": 500,
            "confirm": "确认发送",
            "client_id": "user_test123",
        }
        payload.update(overrides)
        return payload

    async def test_verify_code_logs_in_personal_only_switches_to_small_and_starts_job(self) -> None:
        self._write_manifest()
        same_origin = {**self.auth_headers, "Origin": "http://testserver"}
        calls: list[tuple[str, dict]] = []

        def fake_raw(command: str, payload: dict) -> dict:
            calls.append((command, payload))
            if command == "verify-code":
                return {"ok": True, "state": "personal_bound", "account": {"id": "172884074", "nickname": "xxgg2333"}}
            if command == "messenger-probe":
                return {
                    "ok": True,
                    "valid": True,
                    "userId": "172884074",
                    "big_small": [
                        {"user_id": "172884074", "nickname": "xxgg2333", "role": "big", "current": True},
                        {"user_id": "147062891", "nickname": "dady", "role": "small", "current": False},
                    ],
                }
            if command == "messenger-switch":
                return {"ok": True, "switched": True, "account": {"id": "147062891", "nickname": "dady"}}
            if command == "flip-start-job":
                return {
                    "ok": True,
                    "account": {"id": payload.get("account_id"), "nickname": "dady"},
                    "job_id": "b" * 32,
                    "job": {"job_id": "b" * 32, "account_id": payload.get("account_id"), "state": "queued"},
                }
            raise AssertionError(command)

        with (
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True),
            mock.patch("website.flip_cards_api._run_account_admin_raw", side_effect=fake_raw),
        ):
            response = await self.client.post(
                "/api/flip-cards/account-management/verify-code",
                json={"session_id": "a" * 32, "code": "123456"},
                headers=same_origin,
            )
        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        self.assertEqual(body["login_account"], {"id": "172884074", "nickname": "xxgg2333"})
        self.assertEqual(body["account"], {"id": "147062891", "nickname": "dady"})
        self.assertTrue(body["auto_switch"]["switched"])
        self.assertEqual(body["auto_switch"]["to_user_id"], "147062891")
        self.assertEqual(body["job_id"], "b" * 32)
        self.assertEqual(calls[0], ("verify-code", {"session_id": "a" * 32, "code": "123456", "personal_only": True}))
        self.assertEqual(calls[1], ("messenger-probe", {"account_id": "172884074"}))
        self.assertEqual(calls[2], ("messenger-switch", {"account_id": "172884074", "target_user_id": "147062891"}))
        self.assertEqual(calls[3], ("flip-start-job", {"account_id": "147062891"}))

    async def test_verify_code_rejects_account_already_in_pool(self) -> None:
        self._write_manifest()
        same_origin = {**self.auth_headers, "Origin": "http://testserver"}
        with (
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True),
            mock.patch(
                "website.flip_cards_api._run_account_admin_raw",
                return_value={"ok": False, "error": "该账号已在自动化账号池中，不能作为个人账号"},
            ),
        ):
            response = await self.client.post(
                "/api/flip-cards/account-management/verify-code",
                json={"session_id": "a" * 32, "code": "123456"},
                headers=same_origin,
            )
        self.assertEqual(response.status_code, 400)
        self.assertIn("账号池", response.json()["detail"])

    async def test_account_management_probe_and_big_small_switch(self) -> None:
        self._write_manifest()
        same_origin = {**self.auth_headers, "Origin": "http://testserver"}
        probe_row = {
            "ok": True,
            "valid": True,
            "account_id": "172884074",
            "userId": "172884074",
            "nickname": "xxgg2333",
            "big_small": [
                {"user_id": "172884074", "nickname": "xxgg2333", "role": "big", "current": True},
                {"user_id": "147062891", "nickname": "dady", "role": "small", "current": False},
            ],
        }
        calls: list[tuple[str, dict]] = []

        def fake_raw(command: str, payload: dict) -> dict:
            calls.append((command, payload))
            if command == "messenger-switch":
                return {"ok": True, "switched": True, "account": {"id": "147062891", "nickname": "dady"}}
            if command == "flip-start-job":
                return {"ok": True, "job_id": "c" * 32, "job": {"job_id": "c" * 32, "account_id": "147062891"}}
            raise AssertionError(command)

        with (
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True),
            mock.patch("website.flip_cards_api._run_account_admin", return_value=dict(probe_row) | {"role": "big"}) as probe,
            mock.patch("website.flip_cards_api._run_account_admin_raw", side_effect=fake_raw),
        ):
            probe_response = await self.client.get(
                "/api/flip-cards/account-management/probe?account_id=172884074",
                headers=self.auth_headers,
            )
            switch_response = await self.client.post(
                "/api/flip-cards/account-management/switch",
                json={"account_id": "172884074", "target_user_id": "147062891"},
                headers=same_origin,
            )
            bad_target = await self.client.post(
                "/api/flip-cards/account-management/switch",
                json={"account_id": "172884074", "target_user_id": "abc"},
                headers=same_origin,
            )
        self.assertEqual(probe_response.status_code, 200)
        self.assertEqual(probe_response.json()["role"], "big")
        probe.assert_called_once_with("messenger-probe", {"account_id": "172884074"})
        self.assertEqual(switch_response.status_code, 200, switch_response.text)
        self.assertTrue(switch_response.json()["switched"])
        self.assertEqual(switch_response.json()["account"]["id"], "147062891")
        self.assertEqual(switch_response.json()["job_id"], "c" * 32)
        self.assertEqual(calls[0], ("messenger-switch", {"account_id": "172884074", "target_user_id": "147062891"}))
        self.assertEqual(calls[1], ("flip-start-job", {"account_id": "147062891"}))
        self.assertEqual(bad_target.status_code, 422)

        # Compute role through the endpoint helper when the bridge itself only
        # returns raw big_small rows.
        from website.flip_cards_api import _account_role
        self.assertEqual(_account_role(probe_row["big_small"], "172884074"), "big")
        self.assertEqual(_account_role(probe_row["big_small"], "147062891"), "small")

    async def test_personal_accounts_list_and_start_job_for_global_accounts(self) -> None:
        self._write_manifest()
        same_origin = {**self.auth_headers, "Origin": "http://testserver"}
        with (
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True),
            mock.patch(
                "website.flip_cards_api._run_account_admin",
                return_value={
                    "ok": True,
                    "accounts": [
                        {
                            "id": "172884074",
                            "nickname": "xxgg2333",
                            "has_token": True,
                            "valid": False,
                            "message": "登录已失效，请重新登录",
                            "role": "",
                            "phone_group": "group-b",
                            "phone_masked": "+86 177****4879",
                        },
                        {
                            "id": "147062891",
                            "nickname": "dady",
                            "has_token": True,
                            "valid": False,
                            "message": "登录已失效，请重新登录",
                            "role": "big",
                            "phone_group": "group-a",
                            "phone_masked": "+86 170****3976",
                        },
                        {
                            "id": "174063630",
                            "nickname": "嘉仪行程小助理",
                            "has_token": True,
                            "valid": True,
                            "message": "",
                            "role": "small",
                            "phone_group": "group-a",
                            "phone_masked": "+86 170****3976",
                        },
                    ],
                    "groups": [
                        {
                            "phone_group": "group-a",
                            "phone_masked": "+86 170****3976",
                            "accounts": ["147062891", "174063630"],
                            "has_valid": True,
                            "valid_account_id": "174063630",
                            "preferred_account_id": "174063630",
                        },
                        {
                            "phone_group": "group-b",
                            "phone_masked": "+86 177****4879",
                            "accounts": ["172884074"],
                            "has_valid": False,
                            "valid_account_id": "",
                            "preferred_account_id": "172884074",
                        },
                    ],
                },
            ) as status,
            mock.patch(
                "website.flip_cards_api._run_account_admin_raw",
                return_value={
                    "ok": True,
                    "account": {"id": "174063630", "nickname": "嘉仪行程小助理"},
                    "job_id": "d" * 32,
                    "job": {"job_id": "d" * 32, "account_id": "174063630", "state": "queued"},
                },
            ) as raw,
        ):
            listing = await self.client.get(
                "/api/flip-cards/account-management/personal-accounts",
                headers=self.auth_headers,
            )
            started = await self.client.post(
                "/api/flip-cards/account-management/start-job",
                json={"account_id": "174063630"},
                headers=same_origin,
            )
        self.assertEqual(listing.status_code, 200)
        accounts = {item["id"]: item for item in listing.json()["accounts"]}
        self.assertIn("174063630", accounts)
        self.assertTrue(accounts["172884074"]["in_manifest"])
        self.assertFalse(accounts["174063630"]["in_manifest"])
        self.assertEqual(accounts["174063630"]["valid"], True)
        self.assertEqual(accounts["174063630"]["role"], "small")
        groups = listing.json()["groups"]
        self.assertEqual(len(groups), 2)
        phone_group = next(item for item in groups if item["phone_group"] == "group-a")
        self.assertTrue(phone_group["has_valid"])
        self.assertEqual(phone_group["valid_account_id"], "174063630")
        self.assertEqual(phone_group["accounts"], ["147062891", "174063630"])
        status.assert_called_once_with("messenger-account-overview", {})
        self.assertEqual(started.status_code, 200)
        self.assertEqual(started.json()["job_id"], "d" * 32)
        raw.assert_called_once_with("flip-start-job", {"account_id": "174063630"})

        with (
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True),
            mock.patch(
                "website.flip_cards_api._run_account_admin_raw",
                return_value={"ok": False, "error": "翻牌页仅支持个人账号"},
            ),
        ):
            rejected = await self.client.post(
                "/api/flip-cards/account-management/start-job",
                json={"account_id": "187629760"},
                headers=same_origin,
            )
        self.assertEqual(rejected.status_code, 400)
        self.assertIn("个人账号", rejected.json()["detail"])

    async def test_probe_and_switch_allow_non_manifest_personal_account_ids(self) -> None:
        with (
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True),
            mock.patch(
                "website.flip_cards_api._run_account_admin",
                return_value={"ok": True, "valid": True, "account_id": "174063630", "userId": "174063630"},
            ) as probe,
        ):
            response = await self.client.get(
                "/api/flip-cards/account-management/probe?account_id=174063630",
                headers=self.auth_headers,
            )
        self.assertEqual(response.status_code, 200)
        probe.assert_called_once_with("messenger-probe", {"account_id": "174063630"})

    async def test_send_endpoints_require_password_and_primary_node(self) -> None:
        response = await self.client.get("/api/flip-cards/send/account?account_id=172884074")
        self.assertEqual(response.status_code, 401)
        response = await self.client.get(
            "/api/flip-cards/send/account?account_id=172884074",
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 403)
        response = await self.client.get(
            "/api/flip-cards/send/members?q=陈嘉仪",
            headers=self.auth_headers,
        )
        self.assertEqual(response.status_code, 403)

    async def test_member_search_supports_name_pinyin_initials_and_id(self) -> None:
        catalog = self.root / "member_catalog.json"
        teams = self.root / "official_member_teams.json"
        csv_path = self.root / "members_id.csv"
        catalog.write_text(
            json.dumps({"rooms": [{"owner_id": "161808449", "owner_name": "陈嘉仪", "group_name": "SNH48", "in_group": True}]}),
            encoding="utf-8",
        )
        teams.write_text(
            json.dumps({
                "members": {
                    "161808449": {
                        "group": "SNH48",
                        "team": "HII",
                        "team_label": "HII队",
                        "nickname": "SNH48-陈嘉仪",
                    },
                    "42402741": {
                        "group": "SNH48",
                        "team": "X",
                        "team_label": "X队",
                        "nickname": "SNH48-闫娜",
                    },
                }
            }),
            encoding="utf-8",
        )
        csv_path.write_text(
            "id,ownerName,pinyin,groupName,team,status,channelId,nickname\n"
            "161808449,陈嘉仪,ChenJiaYi,SNH48,TEAM HII,1,123,嘉仪\n"
            "9999,前成员,ChenJiaYiOld,SNH48,TEAM SII,3,,旧昵称\n",
            encoding="utf-8",
        )
        with (
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True),
            mock.patch.object(flip_members.cfg, "FLIP_CARDS_MEMBER_CATALOG_PATH", str(catalog)),
            mock.patch.object(flip_members.cfg, "FLIP_CARDS_MEMBER_TEAMS_PATH", str(teams)),
            mock.patch.object(flip_members.cfg, "FLIP_CARDS_MEMBERS_CSV_PATH", str(csv_path)),
            mock.patch.object(flip_members, "_cache", None),
        ):
            for query in ("陈嘉仪", "chenjiayi", "cjy", "161808449"):
                response = await self.client.get(
                    f"/api/flip-cards/send/members?q={query}",
                    headers=self.auth_headers,
                )
                self.assertEqual(response.status_code, 200, query)
                members = response.json()["members"]
                self.assertTrue(any(item["id"] == "161808449" for item in members), query)
                self.assertEqual(members[0]["id"], "161808449", query)
                target = next(item for item in members if item["id"] == "161808449")
                self.assertEqual(target["name"], "陈嘉仪")
                self.assertEqual(target["group"], "SNH48")
                self.assertEqual(target["team"], "HII队")
            empty = await self.client.get("/api/flip-cards/send/members?q=", headers=self.auth_headers)
            self.assertEqual(empty.json()["total"], 0)

    async def test_send_account_quote_and_history_use_selected_view_account(self) -> None:
        self._write_manifest()
        with (
            mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True),
            mock.patch(
                "website.flip_cards_api._run_account_admin",
                return_value={"ok": True, "balance": 1000},
            ) as run_admin,
        ):
            account_response = await self.client.get(
                "/api/flip-cards/send/account?account_id=172884074",
                headers=self.auth_headers,
            )
            quote_response = await self.client.get(
                "/api/flip-cards/send/quote?account_id=172884074&member_id=161808449",
                headers=self.auth_headers,
            )
            history_response = await self.client.get(
                "/api/flip-cards/send/history?account_id=172884074&limit=5",
                headers=self.auth_headers,
            )
            bad_member = await self.client.get(
                "/api/flip-cards/send/quote?account_id=172884074&member_id=abc",
                headers=self.auth_headers,
            )
            unlisted = await self.client.get(
                "/api/flip-cards/send/account?account_id=999999",
                headers=self.auth_headers,
            )
        self.assertEqual(account_response.status_code, 200)
        self.assertEqual(quote_response.status_code, 200)
        self.assertEqual(history_response.status_code, 200)
        self.assertEqual(bad_member.status_code, 422)
        self.assertEqual(unlisted.status_code, 404)
        self.assertEqual(
            [call.args[0] for call in run_admin.call_args_list],
            ["flip-send-account", "flip-send-quote", "flip-send-history"],
        )
        self.assertEqual(run_admin.call_args_list[1].args[1], {"account_id": "172884074", "member_id": "161808449"})
        self.assertEqual(run_admin.call_args_list[2].args[1], {"account_id": "172884074", "limit": 5})

    async def test_send_endpoint_validates_and_maps_bridge_outcomes(self) -> None:
        self._write_manifest()
        same_origin = {**self.auth_headers, "Origin": "http://testserver"}
        with mock.patch("website.flip_cards_api.cfg.FLIP_CARDS_ACCOUNT_ADMIN_ENABLED", True):
            bad_confirm = await self.client.post(
                "/api/flip-cards/send",
                json=self._send_payload(confirm="发送"),
                headers=same_origin,
            )
            self.assertEqual(bad_confirm.status_code, 422)
            wrong_origin = await self.client.post(
                "/api/flip-cards/send",
                json=self._send_payload(),
                headers={**self.auth_headers, "Origin": "https://evil.example"},
            )
            self.assertEqual(wrong_origin.status_code, 403)
            unlisted = await self.client.post(
                "/api/flip-cards/send",
                json=self._send_payload(account_id="999999"),
                headers=same_origin,
            )
            self.assertEqual(unlisted.status_code, 404)

            with mock.patch(
                "website.flip_cards_api._run_account_admin_raw",
                return_value={
                    "ok": True,
                    "outcome": "sent",
                    "operation_id": "a" * 32,
                    "question_id": "900001",
                    "cost": 500,
                    "balance_after": 1500,
                    "refresh_job_id": "b" * 32,
                    "member_name": "陈嘉仪",
                },
            ) as run_raw:
                sent = await self.client.post(
                    "/api/flip-cards/send",
                    json=self._send_payload(),
                    headers={**same_origin, "User-Agent": "test-browser"},
                )
            self.assertEqual(sent.status_code, 200)
            self.assertTrue(sent.json()["success"])
            self.assertEqual(sent.json()["question_id"], "900001")
            command, bridge_payload = run_raw.call_args.args
            self.assertEqual(command, "flip-send")
            self.assertEqual(bridge_payload["account_id"], "172884074")
            self.assertEqual(bridge_payload["confirm"], "确认发送")
            self.assertEqual(bridge_payload["operator"]["ip"], "127.0.0.1")
            self.assertIn("127.0.0.1", bridge_payload["operator"]["ip"])
            self.assertEqual(bridge_payload["operator"]["user_agent"], "test-browser")
            self.assertEqual(bridge_payload["operator"]["client_id"], "user_test123")

            for result, expected_status, expected_text in (
                ({"ok": True, "outcome": "rejected", "error": "鸡腿余额不足"}, 400, "余额不足"),
                ({"ok": True, "outcome": "unknown", "error": "发送结果未知"}, 504, "不要重复提交"),
                ({"ok": True, "outcome": "duplicate", "error": "重复"}, 409, "请勿重复提交"),
            ):
                with mock.patch("website.flip_cards_api._run_account_admin_raw", return_value=result):
                    response = await self.client.post(
                        "/api/flip-cards/send",
                        json=self._send_payload(operation_id="c" * 32),
                        headers=same_origin,
                    )
                self.assertEqual(response.status_code, expected_status)
                self.assertIn(expected_text, response.json()["detail"])

            with mock.patch(
                "website.flip_cards_api._run_account_admin_raw",
                side_effect=HTTPException(status_code=503, detail="账号管理服务暂时不可用"),
            ):
                unavailable = await self.client.post(
                    "/api/flip-cards/send",
                    json=self._send_payload(operation_id="d" * 32),
                    headers=same_origin,
                )
            self.assertEqual(unavailable.status_code, 504)
            self.assertIn("发送结果未知", unavailable.json()["detail"])


class FlipCardsTemplateTests(unittest.TestCase):
    def test_progressive_render_frontend_behavior(self) -> None:
        subprocess.run(
            ["node", "tests/test_flip_cards_frontend.cjs"],
            check=True,
            cwd=Path(__file__).resolve().parents[1],
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
        )

    def test_template_renders_application_instead_of_redirecting_to_html(self) -> None:
        template = Path("website/templates/flip_cards.html").read_text(encoding="utf-8")
        self.assertIn('const API = "/api/flip-cards"', template)
        self.assertIn('apiJson("/data" + suffix)', template)
        self.assertIn('"X-Flip-Cards-Password": accessPassword', template)
        self.assertIn("let accessPassword = \"\";", template)
        self.assertNotIn("openIfReady", template)
        self.assertNotIn("reuse_cookie", template)
        self.assertIn('id="accountSwitcherBtn"', template)
        self.assertIn('id="accountSwitcherName"', template)
        self.assertIn('id="accountSwitcherStatus"', template)
        self.assertNotIn('id="accountSelect"', template)
        self.assertNotIn('id="manageAccountBtn"', template)
        self.assertNotIn('>账号管理<', template)
        self.assertIn('id="memberFilter"', template)
        self.assertIn('id="accountModal"', template)
        self.assertIn('id="updateModal"', template)
        self.assertIn('id="updateModalMinimize"', template)
        self.assertIn('aria-label="收起更新状态"', template)
        self.assertIn('id="updatePill"', template)
        self.assertIn('id="sendFlipBtn"', template)
        self.assertIn('id="sendModal"', template)
        self.assertIn('id="sendConfirmModal"', template)
        self.assertIn('id="sendMemberSearch"', template)
        self.assertIn('id="sendConfirmInput"', template)
        self.assertIn('id="sendHistoryList"', template)
        self.assertIn('id="accountCurrentCard"', template)
        self.assertIn('id="accountProbeBtn"', template)
        self.assertIn('id="personalAccountsWrap"', template)
        self.assertIn('id="personalAccountList"', template)
        self.assertNotIn('翻牌页仅管理个人号', template)
        self.assertIn('"/account-management/probe?account_id="', template)
        self.assertIn('"/account-management/switch"', template)
        self.assertIn('"/account-management/personal-accounts"', template)
        self.assertIn('"/account-management/start-job"', template)
        self.assertIn('.account-phone-group', template)
        self.assertIn('.account-row', template)
        self.assertIn('切换并刷新登录', template)
        self.assertNotIn('Token 已失效', template)
        self.assertNotIn('Token 有效', template)
        self.assertNotIn('Token 缺失', template)
        self.assertIn('function renderAccountSwitcher()', template)
        self.assertIn('function renderManifestAccountFallback()', template)
        self.assertIn('function activatePersonalAccount(account)', template)
        self.assertIn('const SEND_CONFIRM_WORD = "确认发送"', template)
        self.assertIn('apiJson("/send", {', template)
        self.assertIn('"/send/members?q="', template)
        self.assertIn('"/send/quote?account_id="', template)
        self.assertIn('"/send/history?account_id="', template)
        self.assertIn('"/send/account?account_id="', template)
        self.assertIn('track("flip_send", Object.assign({', template)
        self.assertIn('function newSendOperationId()', template)
        self.assertIn('function renderSendHistory(operations)', template)
        self.assertNotIn('id="latestBtn"', template)
        self.assertIn('apiJson("/account-management/status")', template)
        self.assertIn('"/account-management/latest-job?account_id="', template)
        self.assertIn('"/account-management/send-sms"', template)
        self.assertIn('"/account-management/verify-code"', template)
        self.assertNotIn("前往腾讯云", template)
        self.assertIn("我发于 ", template)
        self.assertIn('const avatarText = memberAvatarText(record)', template)
        self.assertIn('avatar.textContent = avatarText', template)
        self.assertIn('record.member_avatar_text', template)
        self.assertIn('String(member.name || "").includes("陈嘉仪")', template)
        self.assertIn('createAudioTranscriptNode(record.audio_transcript, audio)', template)
        self.assertIn('appendText(box, "transcript-label", "转录参考")', template)
        self.assertIn('audio.preload = "none"', template)
        self.assertNotIn('audio.preload = "metadata"', template)
        self.assertIn('const INITIAL_RENDER_RECORDS = 50', template)
        self.assertIn('const RENDER_RECORD_BATCH = 50', template)
        self.assertIn('function matchingRecordsChronologically()', template)
        self.assertIn('function recordsForCurrentRender(matchingRecords)', template)
        self.assertIn('function setChatScrollTopImmediately(value)', template)
        self.assertIn('chatScroll.style.scrollBehavior = "auto"', template)
        self.assertIn('function loadOlderRecordsIfNeeded()', template)
        self.assertIn('renderedRecordLimit = Math.min(matchingCount, renderedRecordLimit + RENDER_RECORD_BATCH)', template)
        self.assertIn('setChatScrollTopImmediately(previousScrollTop + addedHeight)', template)
        self.assertIn('loadOlderRecordsIfNeeded();', template)
        self.assertIn('"已加载最新 "', template)
        self.assertIn('rendered_record_count: Math.min(renderedRecordLimit, visibleRecords.length)', template)
        self.assertIn('<details id="filterPanel" class="filter-panel">', template)
        self.assertNotIn('<details id="filterPanel" class="filter-panel" open>', template)
        self.assertIn('filterPanel.addEventListener("toggle"', template)
        self.assertIn('action: "toggle_filters"', template)
        self.assertIn('datasetUpdateTimer = window.setInterval(checkDatasetUpdates, 15000)', template)
        self.assertIn('function shouldShowUpdatePill()', template)
        self.assertIn('window.innerWidth <= 720', template)
        self.assertIn('updatePill.classList.toggle("show", shouldShowUpdatePill())', template)
        self.assertIn('window.addEventListener("resize", syncUpdatePill', template)
        self.assertIn('await loadSelectedAccount(true, true)', template)
        self.assertIn('"有新记录，点击查看最新"', template)
        self.assertIn('updatePill.classList.toggle("has-update", datasetUpdateAvailable)', template)
        self.assertIn('function jumpToLatestLoadedRecord()', template)
        self.assertIn('chatScroll.scrollTo({ top: chatScroll.scrollHeight, behavior: "smooth" })', template)
        self.assertIn('if (datasetUpdateAvailable) {', template)
        self.assertIn('updatePill.addEventListener("click", handleUpdatePillClick)', template)
        self.assertIn('background: #ededed', template)
        self.assertIn('background: var(--green)', template)
        self.assertIn('border-top: 1px solid #e4e6e8', template)
        self.assertNotIn('border: 1px solid rgba(98, 168, 255, 0.28)', template)
        self.assertIn('addQuestionStatus(meta, record)', template)
        self.assertIn('statusButton.dataset.target = "answer-" + safeId(record.question_id)', template)
        self.assertIn('statusButton.textContent = "已回复 · 查看回复"', template)
        self.assertIn('event.target.closest(".quote, .status-link")', template)
        self.assertIn('jumpsToAnswer ? "jump_to_flip_answer" : "jump_to_flip_question"', template)
        self.assertIn('}, 4000);', template)
        self.assertIn('outline: 3px solid #ffd666', template)
        self.assertNotIn('events.push({ type: "status"', template)
        self.assertNotIn('function createStatus(event)', template)
        self.assertNotIn('window.location.replace(API + "/html")', template)
        self.assertNotIn("/api/flip-cards/html", template)
        self.assertNotIn("downloadHtmlLink", template)
        for action in (
            "filter_status",
            "filter_member",
            "filter_answer_type",
            "toggle_filters",
            "reset_filters",
            "load_latest",
            "jump_latest",
            "load_older_records",
            "open_official_media",
            "jump_to_flip_question",
            "jump_to_flip_answer",
            "flip_media_play",
            "flip_media_pause",
            "flip_media_seek",
            "flip_media_complete",
        ):
            self.assertIn(action, template)


if __name__ == "__main__":
    unittest.main()
