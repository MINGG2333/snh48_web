from __future__ import annotations

import csv
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from website import schedule_publish_api as api


BJT = timezone(timedelta(hours=8))
CSV_FIELDS = [
    "date", "day_of_week", "time", "type", "name", "display_name", "delete",
    "reason", "source_msg_id", "updated_at", "description", "snh48_weibo_urls",
    "snh48_bilibili_urls", "location", "image_urls", "llm_analyzed",
    "source_url", "chenjiayi_weibo_urls", "cover_url", "event_type",
    "event_link", "event_images", "remark", "video_urls", "show_no",
    "occurrence_status", "ticket_info", "ticket_bid_url", "ticket_sale_url",
]


def make_client() -> TestClient:
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


class SchedulePublishApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        self.draft = self.root / "draft.json"
        self.events = self.root / "events.csv"
        self.feedback_file = self.root / "admin_feedback_center.md"
        self.state = self.root / "state"
        self.metadata = self.root / "room" / "metadata"
        self.room_root = self.root / "room"
        self.metadata.mkdir(parents=True)
        (self.room_root / "images").mkdir(parents=True)

        self.draft.write_text(
            json.dumps(
                {
                    "schema_version": 1,
                    "generated_at": "2026-12-04 10:00:00",
                    "today": "2026-12-04",
                    "fingerprint": "abc",
                    "future_rows": 1,
                    "pocket": {
                        "text": "📅 近期行程\n\n12/5（六）14:00 新人TOP16巡演·北京站\n\n神秘代码：488132320（招新扩员中）",
                        "chars": 70,
                        "over_limit": False,
                        "count": 1,
                        "layout": "spaced",
                    },
                    "entries": [{"date": "2026-12-05"}],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        with self.events.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
            writer.writeheader()
            row = {field: "" for field in CSV_FIELDS}
            row.update(
                {
                    "date": "2026-12-05",
                    "day_of_week": "六",
                    "time": "14:00",
                    "type": "公演",
                    "name": "新人TOP16巡演·北京站",
                    "display_name": "新人TOP16巡演·北京站",
                    "source_msg_id": "abc123",
                    "updated_at": "2026-12-04 09:00:00",
                    "description": "北京站演出",
                    "snh48_weibo_urls": "https://weibo.com/2689280541/5368416094915150",
                    "image_urls": "https://wx1.sinaimg.cn/large/demo.jpg",
                    "event_type": "行程",
                    "remark": "来源：SNH48官博",
                    "occurrence_status": "未来",
                    "location": "北京壹空间",
                }
            )
            writer.writerow(row)
        (self.metadata / "messages.jsonl").write_text(
            json.dumps(
                {
                    "id": "abc123",
                    "server_id": "9001",
                    "bj_time": "2026-12-04 12:00:00",
                    "sender_name": "陈坚强",
                    "sender_id": "161808449",
                    "msg_type": "TEXT",
                    "text": "12月5日北京站见",
                    "media_path": "",
                    "room_label": "公开房间",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        (self.room_root / "images" / "test.jpg").write_bytes(b"fake-jpg")

        self.patches = [
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_ENABLED", True),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_PASSWORD", "correct-password"),
            mock.patch.object(api.cfg, "SECURE_COOKIES", False),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_STATE_DIR", str(self.state)),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_DRAFT_JSON_PATH", str(self.draft)),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_DRAFT_STATE_PATH", str(self.root / "missing-state.json")),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_EVENTS_CSV_PATH", str(self.events)),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_ROOM_METADATA_DIR", str(self.metadata)),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_ROOM_MEDIA_ROOT", str(self.room_root)),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_FEEDBACK_FILE", str(self.feedback_file)),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_FEEDBACK_MAX_CHARS", 600),
            mock.patch.object(api.cfg, "SCHEDULE_PUBLISH_HISTORY_LIMIT", 12),
            mock.patch.object(api.cfg, "SHARED_STATE_NODE_ID", "tencent"),
            mock.patch.object(api.cfg, "SHARED_STATE_IS_PRIMARY", True),
            mock.patch.object(api, "_today_iso", return_value="2026-12-04"),
            mock.patch.object(
                api,
                "review_message",
                return_value={"allowed": True, "category": "schedule", "reason": "测试放行"},
            ),
        ]
        for item in self.patches:
            item.start()
        api._message_cache.clear()
        self.client = make_client()

    def tearDown(self) -> None:
        for item in reversed(self.patches):
            item.stop()
        api._message_cache.clear()
        self.temp.cleanup()

    def _login(self):
        response = self.client.post(
            "/api/yyh/schedule-publish/login",
            json={"password": "correct-password"},
        )
        self.assertEqual(response.status_code, 200, response.text)

    def test_requires_password_and_logs_in_with_cookie(self) -> None:
        self.assertEqual(self.client.get("/api/yyh/schedule-publish/verify").status_code, 401)
        wrong = self.client.post(
            "/api/yyh/schedule-publish/login",
            json={"password": "wrong"},
        )
        self.assertEqual(wrong.status_code, 403)
        self._login()
        verify = self.client.get("/api/yyh/schedule-publish/verify")
        self.assertEqual(verify.status_code, 200)
        self.assertEqual(verify.json()["verified"], True)

    def test_draft_combines_generated_text_and_csv_evidence(self) -> None:
        self._login()
        response = self.client.get("/api/yyh/schedule-publish/draft")
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertIn("12/5（六）", data["draft"]["text"])
        self.assertEqual(data["counts"]["future_rows"], 1)
        self.assertEqual(data["counts"]["schedule_updated_at"], "2026-12-04 09:00:00")
        entry = data["entries"][0]
        self.assertTrue(entry["draft_match"])
        self.assertIn({"label": "SNH48官博", "url": "https://weibo.com/2689280541/5368416094915150"}, entry["links"])
        self.assertIn("/image-proxy/large/demo.jpg", entry["images"])
        self.assertEqual(entry["room_messages"][0]["text"], "12月5日北京站见")
        self.assertNotIn("missing_message_ids", entry)
        self.assertEqual(entry["badges"], ["官方链接", "口袋消息", "图片"])
        self.assertNotIn("warnings", data)
        self.assertNotIn("json_path", data["draft"])
        self.assertEqual(data["draft"]["generated_at"], "2026-12-04 10:00:00")

    def test_internal_warnings_go_to_admin_alert_not_fanclub_response(self) -> None:
        original = self.draft.read_text(encoding="utf-8")
        mismatch = json.loads(original)
        mismatch["pocket"]["count"] = 2
        mismatch["future_rows"] = 2
        self.draft.write_text(json.dumps(mismatch, ensure_ascii=False), encoding="utf-8")

        self._login()
        with mock.patch.object(api, "record_observability_alert", return_value={}) as alert:
            first = self.client.get("/api/yyh/schedule-publish/draft")
            second = self.client.get("/api/yyh/schedule-publish/draft")
            payload = first.json()
            self.assertEqual(first.status_code, 200, first.text)
            self.assertNotIn("warnings", payload)
            serialized = json.dumps(payload, ensure_ascii=False)
            self.assertNotIn("发布稿包含", serialized)
            self.assertNotIn("当前 CSV", serialized)
            self.assertNotIn("本地归档", serialized)
            self.assertEqual(alert.call_count, 1)
            kwargs = alert.call_args.kwargs
            self.assertEqual(kwargs["state"], "active")
            self.assertEqual(kwargs["severity"], "warning")
            self.assertEqual(kwargs["reason"], "发布稿包含 2 条行程，当前 CSV 有 1 条未来行程。")
            self.assertEqual(alert.call_args.args[0], "schedule-publish-draft-tencent")
            self.assertEqual(second.status_code, 200)

            self.draft.write_text(original, encoding="utf-8")
            recovered = self.client.get("/api/yyh/schedule-publish/draft")
            self.assertEqual(recovered.status_code, 200, recovered.text)
            self.assertEqual(alert.call_count, 2)
            self.assertEqual(alert.call_args.kwargs["state"], "resolved")

    def test_review_rejection_blocks_send(self) -> None:
        self._login()
        with mock.patch.object(
            api,
            "review_message",
            side_effect=api.ReviewRejected("与陈嘉仪行程无关", "unrelated"),
        ), mock.patch.object(api, "_perform_action") as action:
            response = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "今天天气不错", "confirm": "确认发送"},
            )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("审核未通过", response.json()["detail"])
        action.assert_not_called()

    def test_review_unavailable_blocks_send(self) -> None:
        self._login()
        with mock.patch.object(
            api,
            "review_message",
            side_effect=api.ReviewUnavailable("审核服务未配置"),
        ), mock.patch.object(api, "_perform_action") as action:
            response = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "12/11 19:30 公演《Another Season》", "confirm": "确认发送"},
            )
        self.assertEqual(response.status_code, 503, response.text)
        self.assertIn("审核服务", response.json()["detail"])
        action.assert_not_called()

    def test_review_rejection_blocks_scheduled_job(self) -> None:
        self._login()
        with mock.patch.object(
            api,
            "review_message",
            side_effect=api.ReviewRejected("与陈嘉仪行程无关", "unrelated"),
        ):
            response = self.client.post(
                "/api/yyh/schedule-publish/jobs",
                headers={"Origin": "http://testserver"},
                json={
                    "text": "今天天气不错",
                    "scheduled_at": "2099-01-01T20:00:00+08:00",
                    "confirm": "确认发送",
                },
            )
        self.assertEqual(response.status_code, 422, response.text)
        self.assertIn("审核未通过", response.json()["detail"])
        self.assertEqual(self.client.get("/api/yyh/schedule-publish/jobs").json()["jobs"], [])

    def test_send_is_fixed_to_account_and_room(self) -> None:
        captured = {}

        def fake_action(action, payload):
            captured["action"] = action
            captured["payload"] = payload
            return {"results": [{"ok": True, "msg_id_server": "9002", "time": 1780000000000}]}

        self._login()
        with mock.patch.object(api, "_perform_action", side_effect=fake_action):
            wrong = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "测试行程", "confirm": "错误确认词"},
            )
            self.assertEqual(wrong.status_code, 422)
            self.assertEqual(captured, {})

            response = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "测试行程", "confirm": "确认发送"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(captured["action"], "send")
        self.assertEqual(captured["payload"]["text"], "测试行程")
        self.assertEqual(captured["payload"]["confirm"], "确认发送")
        self.assertTrue((self.state / "last_sent.json").is_file())
        self.assertTrue((self.state / "audit.jsonl").is_file())
        self.assertTrue((self.state / "sent.jsonl").is_file())

        draft = self.client.get("/api/yyh/schedule-publish/draft").json()
        self.assertEqual(draft["last_sent"]["state"], "pending")

    def test_feedback_appends_marked_row_to_admin_feedback_center(self) -> None:
        self.feedback_file.write_text(
            "| 时间 | 关联通知 | 反馈 | 操作人 |\n|------|----------|------|--------|\n",
            encoding="utf-8",
        )
        self._login()
        response = self.client.post(
            "/api/yyh/schedule-publish/feedback",
            headers={"Origin": "http://testserver"},
            json={
                "text": "12/5 的北京站地点改到北京壹空间 A 厅",
                "date": "2099-12-05",
                "event": "新人TOP16巡演·北京站",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        receipt = response.json()
        self.assertTrue(receipt["id"])
        row = self.feedback_file.read_text(encoding="utf-8").splitlines()[-1]
        self.assertIn("[SCHEDULE_FEEDBACK]", row)
        self.assertIn("应援会用户（行程发布台）", row)
        marker_json = row.split("[SCHEDULE_FEEDBACK]", 1)[1].rsplit("|", 2)[0].strip()
        payload = json.loads(marker_json.replace("\\|", "|").replace("\\\\", "\\"))
        self.assertEqual(payload["id"], receipt["id"])
        self.assertEqual(payload["date"], "2099-12-05")
        self.assertEqual(payload["text"], "12/5 的北京站地点改到北京壹空间 A 厅")
        audit = (self.state / "feedback.jsonl").read_text(encoding="utf-8")
        self.assertIn(receipt["id"], audit)

    def test_send_bridge_error_does_not_expose_internal_detail(self) -> None:
        self._login()
        with mock.patch.object(
            api, "_send_text", side_effect=api.BridgeError("QChat connection closed")
        ):
            response = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "测试行程", "confirm": "确认发送"},
            )
        self.assertEqual(response.status_code, 400, response.text)
        detail = response.json()["detail"]
        self.assertEqual(detail, api.PUBLIC_SEND_FAILED)
        self.assertNotIn("QChat", detail)
        self.assertNotIn("发送桥", detail)

    def test_failed_send_does_not_block_retry_as_duplicate(self) -> None:
        self._login()
        with mock.patch.object(
            api, "_perform_action", side_effect=api.BridgeUnavailable("QChat connection closed")
        ):
            first = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "12/11 公演《Another Season》", "confirm": "确认发送"},
            )
        self.assertEqual(first.status_code, 504)
        self.assertFalse((self.state / "last_sent.json").exists())
        with mock.patch.object(
            api,
            "_perform_action",
            return_value={"results": [{"ok": True, "msg_id_server": "9001", "time": 1796720000000}]},
        ):
            second = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "12/11 公演《Another Season》", "confirm": "确认发送"},
            )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue((self.state / "last_sent.json").exists())

    def test_feedback_requires_same_origin(self) -> None:
        self._login()
        response = self.client.post(
            "/api/yyh/schedule-publish/feedback",
            headers={"Origin": "https://evil.example"},
            json={"text": "12/5 地点改为 A 厅", "date": "2099-12-05"},
        )
        self.assertEqual(response.status_code, 403)
        self.assertFalse(self.feedback_file.exists())

    def test_aliyun_feedback_is_forwarded_to_tencent_relay(self) -> None:
        self._login()
        receipt = {
            "ok": True,
            "id": "b" * 32,
            "at": "2026-12-06T21:00:00+08:00",
            "operator": "应援会用户（行程发布台）",
        }
        with mock.patch.object(api, "_is_primary", return_value=False), mock.patch.object(
            api, "_perform_peer", return_value=receipt
        ) as peer:
            response = self.client.post(
                "/api/yyh/schedule-publish/feedback",
                headers={"Origin": "http://testserver"},
                json={"text": "12/5 地点改为 A 厅", "date": "2099-12-05", "event": "北京站"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["id"], "b" * 32)
        peer.assert_called_once()
        self.assertEqual(peer.call_args.args[0], "feedback")
        self.assertEqual(peer.call_args.args[1]["text"], "12/5 地点改为 A 厅")
        self.assertFalse(self.feedback_file.exists())

    def test_send_timeout_returns_unknown_guidance(self) -> None:
        self._login()
        with mock.patch.object(api, "_send_text", side_effect=api.BridgeUnavailable("消息发送桥响应超时")):
            response = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "测试行程", "confirm": "确认发送"},
            )
        self.assertEqual(response.status_code, 504, response.text)
        detail = response.json()["detail"]
        self.assertIn("无法确认", detail)
        self.assertIn("不要重复发送", detail)
        self.assertNotIn("发送桥", detail)
        self.assertNotIn("QChat", detail)

    def test_draft_and_status_expose_soft_and_hard_limits(self) -> None:
        self._login()
        draft = self.client.get("/api/yyh/schedule-publish/draft").json()
        self.assertEqual(draft["limits"]["max_text_length"], 1000)
        self.assertEqual(draft["limits"]["recommended_text_length"], 300)
        self.assertEqual(draft["counts"]["max_text_length"], 1000)
        with mock.patch.object(api, "_perform_action", return_value={}):
            status = self.client.get("/api/yyh/schedule-publish/status").json()
        self.assertEqual(status["limits"]["max_text_length"], 1000)
        self.assertEqual(status["limits"]["recommended_text_length"], 300)

    def test_send_requires_same_origin(self) -> None:
        self._login()
        response = self.client.post(
            "/api/yyh/schedule-publish/send",
            headers={"Origin": "https://evil.example"},
            json={"text": "测试", "confirm": "确认发送"},
        )
        self.assertEqual(response.status_code, 403)

    def test_job_create_list_and_cancel(self) -> None:
        self._login()
        scheduled_at = (datetime.now(BJT) + timedelta(days=1)).isoformat(timespec="minutes")
        response = self.client.post(
            "/api/yyh/schedule-publish/jobs",
            headers={"Origin": "http://testserver"},
            json={
                "text": "定时行程",
                "scheduled_at": scheduled_at,
                "confirm": "确认发送",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        job_id = response.json()["job"]["id"]
        jobs = self.client.get("/api/yyh/schedule-publish/jobs").json()["jobs"]
        self.assertEqual(jobs[0]["id"], job_id)
        self.assertEqual(jobs[0]["status"], "scheduled")

        cancelled = self.client.post(
            f"/api/yyh/schedule-publish/jobs/{job_id}/cancel",
            headers={"Origin": "http://testserver"},
            json={},
        )
        self.assertEqual(cancelled.status_code, 200, cancelled.text)
        self.assertEqual(cancelled.json()["job"]["status"], "cancelled")

    def test_aliyun_send_forwards_fixed_payload_to_peer(self) -> None:
        self._login()
        with mock.patch.object(api.cfg, "SHARED_STATE_IS_PRIMARY", False), mock.patch(
            "website.shared_runtime_state.peer_command",
            return_value={
                "ok": True,
                "results": [{"ok": True, "msg_id_server": "9004", "time": 1780000000000}],
            },
        ) as peer:
            response = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "阿里云转发", "confirm": "确认发送"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        peer.assert_called_once()
        self.assertEqual(peer.call_args.args[0], "schedule-publish")
        payload = peer.call_args.args[1]
        self.assertEqual(payload["action"], "send")
        self.assertEqual(payload["payload"]["text"], "阿里云转发")
        self.assertEqual(payload["payload"]["confirm"], "确认发送")

    def test_peer_read_action_retries_once_after_bridge_busy(self) -> None:
        with mock.patch.object(api, "_is_primary", return_value=False), mock.patch.object(
            api,
            "_perform_peer",
            side_effect=[api.BridgeUnavailable("busy"), {"valid": True}],
        ) as peer:
            result = api._perform_action("probe", {})
        self.assertEqual(result, {"valid": True})
        self.assertEqual(peer.call_count, 2)

    def test_peer_send_is_not_retried(self) -> None:
        with mock.patch.object(api, "_is_primary", return_value=False), mock.patch.object(
            api,
            "_perform_peer",
            side_effect=api.BridgeUnavailable("busy"),
        ) as peer:
            with self.assertRaises(api.BridgeUnavailable):
                api._perform_action("send", {"text": "hello"})
        self.assertEqual(peer.call_count, 1)

    def test_client_audit_trace_is_written(self) -> None:
        self._login()
        response = self.client.post(
            "/api/yyh/schedule-publish/audit",
            headers={"Origin": "http://testserver"},
            json={
                "session_id": "audittest123",
                "event": "fill_composer",
                "seq": 3,
                "client_ts": "2026-12-06T20:00:00+08:00",
                "data": {"source": "send_panel", "length": 49},
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        path = self.state / "user_actions.jsonl"
        rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
        self.assertEqual(rows[-1]["session_id"], "audittest123")
        self.assertEqual(rows[-1]["event"], "fill_composer")
        self.assertEqual(rows[-1]["seq"], 3)
        self.assertEqual(rows[-1]["data"]["source"], "send_panel")

    def test_client_audit_validates_session_id(self) -> None:
        self._login()
        response = self.client.post(
            "/api/yyh/schedule-publish/audit",
            headers={"Origin": "http://testserver"},
            json={"session_id": "bad id", "event": "page_open"},
        )
        self.assertEqual(response.status_code, 422, response.text)

    def test_own_messages_includes_shared_success_without_local_log(self) -> None:
        self._login()
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "last_sent.json").write_text(
            json.dumps(
                {
                    "at": "2026-12-08T19:21:55+08:00",
                    "status": "sent",
                    "account_id": "174063630",
                    "channel_id": "36376935",
                    "msg_id_client": "shared",
                    "msg_time": 1796728915631,
                    "text": "跨节点成功消息",
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        with mock.patch.object(api, "_history_messages", return_value=[]):
            response = self.client.get("/api/yyh/schedule-publish/own-messages")
        self.assertEqual(response.status_code, 200, response.text)
        messages = response.json()["messages"]
        self.assertEqual([row["id"] for row in messages], ["shared"])
        self.assertEqual(messages[0]["text"], "跨节点成功消息")

    def test_own_messages_merges_own_history_and_excludes_other_senders(self) -> None:
        self._login()
        with mock.patch.object(
            api,
            "_history_messages",
            return_value=[
                {
                    "id": "history-own",
                    "msg_time": 1796729000000,
                    "time": "2026-12-08T19:23:20+08:00",
                    "sender_id": "174063630",
                    "sender_name": "嘉仪行程小助理",
                    "type": "TEXT",
                    "text": "历史成功消息",
                    "media_url": "",
                    "is_account": True,
                },
                {
                    "id": "history-other",
                    "msg_time": 1796729001000,
                    "time": "2026-12-08T19:23:21+08:00",
                    "sender_id": "161808449",
                    "sender_name": "陈嘉仪",
                    "type": "TEXT",
                    "text": "别人的消息",
                    "media_url": "",
                    "is_account": False,
                },
            ],
        ):
            response = self.client.get("/api/yyh/schedule-publish/own-messages")
        self.assertEqual(response.status_code, 200, response.text)
        messages = response.json()["messages"]
        self.assertIn("history-own", [row["id"] for row in messages])
        self.assertNotIn("history-other", [row["id"] for row in messages])

    def test_own_messages_reads_local_send_log(self) -> None:
        self._login()
        self.state.mkdir(parents=True, exist_ok=True)
        rows = [
            {
                "at": "2026-12-04T15:00:00+08:00",
                "status": "sent",
                "account_id": "174063630",
                "channel_id": "36376935",
                "msg_id_client": "own",
                "msg_time": 1780000001000,
                "text": "自己的消息",
            },
            {
                "at": "2026-12-04T15:01:00+08:00",
                "status": "sent",
                "account_id": "999",
                "channel_id": "36376935",
                "msg_id_client": "other",
                "msg_time": 1780000002000,
                "text": "别人的消息",
            },
        ]
        (self.state / "sent.jsonl").write_text(
            "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n",
            encoding="utf-8",
        )
        response = self.client.get("/api/yyh/schedule-publish/own-messages")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([row["id"] for row in response.json()["messages"]], ["own"])

    def test_delete_only_own_recent_message_and_uses_fixed_target(self) -> None:
        self._login()
        captured = []

        def fake_action(action, payload):
            captured.append((action, payload))
            return {"ok": True, "message": "删除成功"}

        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "last_sent.json").write_text(
            json.dumps({"msg_id_client": "own", "text_sha256": "x"}),
            encoding="utf-8",
        )
        (self.state / "sent.jsonl").write_text(
            json.dumps(
                {
                    "at": "2026-12-04T15:00:00+08:00",
                    "status": "sent",
                    "account_id": "174063630",
                    "channel_id": "36376935",
                    "msg_id_client": "own",
                    "msg_time": 1780000001000,
                    "text": "自己的消息",
                },
                ensure_ascii=False,
            )
            + "\n",
            encoding="utf-8",
        )
        with mock.patch.object(api, "_perform_action", side_effect=fake_action):
            response = self.client.post(
                "/api/yyh/schedule-publish/delete",
                headers={"Origin": "http://testserver"},
                json={"msg_id_client": "own", "msg_time": 1780000001000, "confirm": "确认删除"},
            )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([item[0] for item in captured], ["delete"])
        delete_payload = captured[0][1]
        self.assertEqual(delete_payload["msg_id_client"], "own")
        self.assertEqual(delete_payload["msg_time"], 1780000001000)
        self.assertFalse((self.state / "last_sent.json").exists())
        self.assertTrue((self.state / "audit.jsonl").is_file())
        tombstone = json.loads((self.state / "sent.jsonl").read_text(encoding="utf-8").splitlines()[-1])
        self.assertEqual(tombstone["status"], "deleted")

    def test_delete_rejects_other_account_message(self) -> None:
        self._login()
        with mock.patch.object(
            api,
            "_perform_action",
            return_value={
                "messages": [
                    {"id": "other", "time": 1780000001000, "sender_id": "999", "sender_name": "别人", "text": "别人的消息"},
                ]
            },
        ):
            response = self.client.post(
                "/api/yyh/schedule-publish/delete",
                headers={"Origin": "http://testserver"},
                json={"msg_id_client": "other", "msg_time": 1780000001000, "confirm": "确认删除"},
            )
        self.assertEqual(response.status_code, 403)

    def test_due_job_is_sent_once_and_restart_marks_sending_unknown(self) -> None:
        due = (datetime.now(BJT) - timedelta(seconds=30)).isoformat(timespec="seconds")
        api._save_jobs(
            [
                {
                    "id": "a" * 32,
                    "text": "到点发送",
                    "text_preview": "到点发送",
                    "text_length": 4,
                    "scheduled_at": due,
                    "created_at": datetime.now(BJT).isoformat(timespec="seconds"),
                    "status": "scheduled",
                    "error": "",
                    "sent_at": "",
                    "msg_id_client": "b" * 32,
                    "msg_id_server": "",
                    "origin_node": "tencent",
                }
            ]
        )
        with mock.patch.object(
            api, "_job_account_token_valid", return_value=True
        ), mock.patch.object(
            api, "_send_text", return_value={"sent_at": "2026-12-04T12:00:00+08:00", "msg_id_server": "9003"}
        ) as send:
            api._run_due_jobs()
        self.assertEqual(send.call_count, 1)
        jobs = api._load_jobs()
        self.assertEqual(jobs[0]["status"], "sent")
        self.assertEqual(jobs[0]["msg_id_server"], "9003")

        jobs[0]["status"] = "sending"
        api._save_jobs(jobs)
        api._recover_jobs()
        self.assertEqual(api._load_jobs()[0]["status"], "unknown")

    def test_media_is_path_confined(self) -> None:
        self._login()
        ok = self.client.get("/api/yyh/schedule-publish/media", params={"path": "images/test.jpg"})
        self.assertEqual(ok.status_code, 200)
        bad = self.client.get("/api/yyh/schedule-publish/media", params={"path": "../secret.jpg"})
        self.assertEqual(bad.status_code, 404)

    def test_aliyun_forwards_to_tencent_peer(self) -> None:
        self._login()
        draft_text = self.draft.read_text(encoding="utf-8")
        draft_text = json.loads(draft_text)["pocket"]["text"]
        with mock.patch.object(api.cfg, "SHARED_STATE_IS_PRIMARY", False), mock.patch(
            "website.shared_runtime_state.peer_command",
            return_value={
                "ok": True,
                "account": {
                    "id": "174063630",
                    "nickname": "嘉仪行程小助理",
                    "has_token": True,
                    "personal": True,
                    "in_pool": False,
                    "updated_at": "2026-11-20 14:27:11",
                },
                "last_sent": {
                    "at": "2026-12-04T15:00:00+08:00",
                    "text_sha256": api._sha256(draft_text),
                    "text_length": len(draft_text),
                },
            },
        ) as peer:
            response = self.client.get("/api/yyh/schedule-publish/status")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["relay"], "tencent")
        self.assertEqual(response.json()["account"]["id"], "174063630")
        self.assertEqual(response.json()["last_sent"]["state"], "sent")
        peer.assert_called_once()
        self.assertEqual(peer.call_args.args[0], "schedule-publish")
        self.assertEqual(peer.call_args.args[1]["action"], "status")


    def test_status_exposes_token_probe_validity(self) -> None:
        self._login()
        account = {
            "id": "174063630",
            "nickname": "嘉仪行程小助理",
            "has_token": True,
            "personal": True,
            "in_pool": False,
            "updated_at": "2026-11-20 14:27:11",
        }
        payload = {
            "account": account,
            "token": {
                "valid": False,
                "checked_at": "2026-12-25T13:00:00+08:00",
                "message": "授权已过期，请重新登陆",
            },
            "last_sent": {},
        }
        with mock.patch.object(api, "_perform_action", return_value=payload):
            response = self.client.get("/api/yyh/schedule-publish/status")
        self.assertEqual(response.status_code, 200, response.text)
        account_data = response.json()["account"]
        self.assertIs(account_data["token_valid"], False)
        self.assertEqual(account_data["token_checked_at"], "2026-12-25T13:00:00+08:00")
        self.assertIn("授权已过期", account_data["token_message"])

    def test_local_status_probes_token_and_caches_until_account_update(self) -> None:
        self._login()
        account = {
            "id": "174063630", "nickname": "嘉仪行程小助理", "has_token": True,
            "personal": True, "in_pool": False, "updated_at": "2026-11-20 14:27:11",
        }
        status_data = {"ok": True, "accounts": [account]}
        calls = []
        def fake_bridge(command, payload):
            calls.append(command)
            if command == "messenger-status":
                return status_data
            if command == "messenger-probe":
                return {"ok": True, "valid": False, "message": "授权已过期，请重新登陆"}
            raise AssertionError(command)
        with mock.patch.object(api, "_run_bridge", side_effect=fake_bridge):
            first = self.client.get("/api/yyh/schedule-publish/status")
            second = self.client.get("/api/yyh/schedule-publish/status")
        self.assertEqual(first.status_code, 200, first.text)
        self.assertIs(first.json()["account"]["token_valid"], False)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(calls, ["messenger-status", "messenger-probe", "messenger-status"])
        account["updated_at"] = "2026-12-25 16:00:00"
        with mock.patch.object(api, "_run_bridge", side_effect=lambda c, p: status_data if c == "messenger-status" else {"ok": True, "valid": True, "message": ""}):
            third = self.client.get("/api/yyh/schedule-publish/status")
        self.assertIs(third.json()["account"]["token_valid"], True)

    def test_send_auth_expired_returns_clear_message(self) -> None:
        self._login()
        with mock.patch.object(
            api, "_send_text", side_effect=api.BridgeAuthError("授权已过期，请重新登陆")
        ):
            response = self.client.post(
                "/api/yyh/schedule-publish/send",
                headers={"Origin": "http://testserver"},
                json={"text": "测试行程", "confirm": "确认发送"},
            )
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["detail"], api.PUBLIC_SEND_AUTH_EXPIRED)
        self.assertIn("登录已过期", response.json()["detail"])

    def test_peer_auth_error_maps_to_auth_error_not_unavailable(self) -> None:
        from website.shared_runtime_state import SharedStatePeerError

        with mock.patch("website.shared_runtime_state.peer_command", side_effect=SharedStatePeerError("授权已过期", 409, "auth_invalid")):
            with self.assertRaises(api.BridgeAuthError):
                api._perform_peer("send", {"text": "x"})

    def test_due_job_pauses_on_invalid_auth_and_resumes_after_relogin(self) -> None:
        due = (datetime.now(BJT) - timedelta(seconds=30)).isoformat(timespec="seconds")
        api._save_jobs(
            [
                {
                    "id": "e" * 32,
                    "text": "到点发送",
                    "text_preview": "到点发送",
                    "text_length": 4,
                    "scheduled_at": due,
                    "created_at": datetime.now(BJT).isoformat(timespec="seconds"),
                    "status": "scheduled",
                    "error": "",
                    "sent_at": "",
                    "msg_id_client": "f" * 32,
                    "msg_id_server": "",
                    "origin_node": "tencent",
                }
            ]
        )
        with mock.patch.object(api, "_job_account_token_valid", return_value=False), mock.patch.object(
            api, "_send_text"
        ) as send:
            api._run_due_jobs()
        self.assertEqual(send.call_count, 0)
        self.assertEqual(api._load_jobs()[0]["status"], "paused_auth")
        self.assertEqual(api._load_jobs()[0]["error"], api.PUBLIC_JOB_AUTH_PAUSED)

        with mock.patch.object(api, "_job_account_token_valid", return_value=True), mock.patch.object(
            api,
            "_send_text",
            return_value={"sent_at": "2026-12-25T13:00:00+08:00", "msg_id_server": "9005"},
        ) as send:
            api._run_due_jobs()
        self.assertEqual(send.call_count, 1)
        self.assertEqual(api._load_jobs()[0]["status"], "sent")
        self.assertEqual(api._load_jobs()[0]["msg_id_server"], "9005")

    def test_send_text_auth_error_marks_probe_invalid(self) -> None:
        with mock.patch.object(
            api, "_perform_action", side_effect=api.BridgeError("授权已过期，请重新登陆")
        ):
            with self.assertRaises(api.BridgeAuthError):
                api._send_text("测试行程", source="manual")
        cache = json.loads((self.state / "account_probe.json").read_text(encoding="utf-8"))
        self.assertIs(cache["valid"], False)


if __name__ == "__main__":
    unittest.main()
