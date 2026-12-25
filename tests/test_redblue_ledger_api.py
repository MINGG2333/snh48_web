import json
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from website import config as cfg
from website import identity_index
from website import redblue_ledger_api as api
from website.redblue_export import _business_note, _business_text, _entry_name
from website.redblue_ledger_api import _weidian_changed, _weidian_order_score, router


class RedblueLedgerApiTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="redblue-test-"))
        (self.tmp / "identity.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "generated_at": "2026-10-24 12:00:00",
                    "accounts": {
                        "1001": {"latest_name": "Alice", "names": {"Alice": {}}, "last_seen": "2026-10-24 10:00:00"},
                        "1002": {"latest_name": "Bob", "names": {"Bob": {}}, "last_seen": "2026-10-24 11:00:00"},
                    },
                    "nicknames": {
                        "Alice": {"ids": ["1001"], "ambiguous": False},
                        "Bob": {"ids": ["1002"], "ambiguous": False},
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.tmp / "score.json").write_text(
            json.dumps(
                {
                    "items": [
                        {
                            "id": "room-1",
                            "source": "room",
                            "event_time": "2026-10-24 12:00:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "total_score": 3,
                            "gift_name": "礼物",
                            "gift_count": 3,
                        },
                        {
                            "id": "live-1",
                            "source": "live",
                            "event_time": "2026-10-24 13:00:00",
                            "sender_name": "Nobody",
                            "sender_id": "",
                            "total_score": 1,
                            "gift_name": "礼物",
                            "gift_count": 1,
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.tmp / "weidian.json").write_text(
            json.dumps(
                {
                    "orders": [
                        {
                            "order_id": "O1",
                            "item_id": "7879362063",
                            "item_name": "红蓝鸡腿",
                            "add_time": "2026-10-24 14:00:00",
                            "status": "待发货",
                            "buyer_name": "Alice",
                            "buyer_note": "",
                            "seller_note": "",
                            "quantity": 2,
                            "amount": "52.50",
                            "shipped": False,
                            "shipped_at": "",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.tmp / "supply_cost.json").write_text(
            json.dumps(
                {
                    "updated_at": "2026-11-17 13:30",
                    "lots": [
                        {
                            "id": "test-lot",
                            "label": "测试供给批次",
                            "unit": 28.4167,
                            "entries": [
                                {"entry_id": "p3", "score": 10, "amount": 284.17, "unit": 28.4167}
                            ],
                        }
                    ],
                    "sale_overrides": {
                        "OVR": {"amount": 100.0, "unit": 20.0, "note": "26.25→20，退差31.25"}
                    },
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.tmp / "finance.json").write_text(
            json.dumps(
                {
                    "stage": "测试阶段",
                    "cutoff": "2026-11-15 23:59:59",
                    "income": [
                        {"label": "微店实收", "amount": 100.0, "note": ""},
                        {"label": "粉丝补贴", "amount": 10.0, "note": ""},
                    ],
                    "expenses": [{"label": "鸡腿采购", "amount": 60.0, "detail": ""}],
                    "subsidies": [
                        {
                            "name": "测试粉丝",
                            "public_name": "测**",
                            "amount": 10.0,
                            "note": "2026-11-10 微信转账",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self._old = {
            "password": cfg.REDBLUE_LEDGER_PASSWORD,
            "data": cfg.REDBLUE_LEDGER_DATA_PATH,
            "identity": cfg.REDBLUE_IDENTITY_INDEX_PATH,
            "fallback": cfg.REDBLUE_IDENTITY_FALLBACK_PATHS,
            "score": cfg.REDBLUE_SCORE_DATA_PATH,
            "supply_cost": cfg.REDBLUE_SUPPLY_COST_PATH,
            "finance": cfg.REDBLUE_FINANCE_PATH,
            "authority": cfg.REDBLUE_GIFT_AUTHORITY_PATH,
            "weidian": cfg.REDBLUE_WEIDIAN_ORDERS_PATH,
            "ai": cfg.REDBLUE_AI_QUEUE_DIR,
            "wd": cfg.REDBLUE_WEIDIAN_QUEUE_DIR,
            "rebuild": cfg.REDBLUE_IDENTITY_REBUILD_QUEUE_DIR,
            "sync_state": cfg.REDBLUE_WEIDIAN_SYNC_STATE_PATH,
            "sync": cfg.SHARED_STATE_SYNC_ENABLED,
            "primary": cfg.SHARED_STATE_IS_PRIMARY,
        }
        cfg.REDBLUE_LEDGER_PASSWORD = "testpass"
        cfg.REDBLUE_LEDGER_DATA_PATH = str(self.tmp / "ledger.json")
        cfg.REDBLUE_IDENTITY_INDEX_PATH = str(self.tmp / "identity.json")
        cfg.REDBLUE_IDENTITY_FALLBACK_PATHS = {}
        cfg.REDBLUE_SCORE_DATA_PATH = str(self.tmp / "score.json")
        cfg.REDBLUE_SUPPLY_COST_PATH = str(self.tmp / "supply_cost.json")
        cfg.REDBLUE_FINANCE_PATH = str(self.tmp / "finance.json")
        cfg.REDBLUE_GIFT_AUTHORITY_PATH = str(self.tmp / "authority.json")
        cfg.REDBLUE_WEIDIAN_ORDERS_PATH = str(self.tmp / "weidian.json")
        cfg.REDBLUE_AI_QUEUE_DIR = str(self.tmp / "ai")
        cfg.REDBLUE_WEIDIAN_QUEUE_DIR = str(self.tmp / "wd")
        cfg.REDBLUE_IDENTITY_REBUILD_QUEUE_DIR = str(self.tmp / "rebuild_jobs")
        cfg.REDBLUE_WEIDIAN_SYNC_STATE_PATH = str(self.tmp / "weidian_sync_state.json")
        cfg.SHARED_STATE_SYNC_ENABLED = False
        cfg.SHARED_STATE_IS_PRIMARY = True
        app = FastAPI()
        app.include_router(router)
        self.client = TestClient(app, base_url="https://testserver")
        self.headers = {"X-Redblue-Password": "testpass"}
        api._EXPORT_CACHE.clear()

    def tearDown(self):
        cfg.REDBLUE_LEDGER_PASSWORD = self._old["password"]
        cfg.REDBLUE_LEDGER_DATA_PATH = self._old["data"]
        cfg.REDBLUE_IDENTITY_INDEX_PATH = self._old["identity"]
        cfg.REDBLUE_IDENTITY_FALLBACK_PATHS = self._old["fallback"]
        cfg.REDBLUE_SCORE_DATA_PATH = self._old["score"]
        cfg.REDBLUE_SUPPLY_COST_PATH = self._old["supply_cost"]
        cfg.REDBLUE_FINANCE_PATH = self._old["finance"]
        cfg.REDBLUE_GIFT_AUTHORITY_PATH = self._old["authority"]
        cfg.REDBLUE_WEIDIAN_ORDERS_PATH = self._old["weidian"]
        cfg.REDBLUE_AI_QUEUE_DIR = self._old["ai"]
        cfg.REDBLUE_WEIDIAN_QUEUE_DIR = self._old["wd"]
        cfg.REDBLUE_IDENTITY_REBUILD_QUEUE_DIR = self._old["rebuild"]
        cfg.REDBLUE_WEIDIAN_SYNC_STATE_PATH = self._old["sync_state"]
        cfg.SHARED_STATE_SYNC_ENABLED = self._old["sync"]
        cfg.SHARED_STATE_IS_PRIMARY = self._old["primary"]
        identity_index.clear_cache()

    def _write_batch_redemption_ledger(self) -> None:
        entries = [
            {
                "id": "b1",
                "fan_id": "1001",
                "fan_name": "Alice",
                "raw_name": "Alice",
                "raw_id": "1001",
                "score": 5.0,
                "source": "manual",
                "source_time": "2026-11-02 10:00:00",
                "created_at": "2026-11-02 10:00:00",
                "settled": True,
                "duplicate": False,
                "scoring_method": "计分卡",
            },
            {
                "id": "b2",
                "fan_id": "1002",
                "fan_name": "Bob",
                "raw_name": "Bob",
                "raw_id": "1002",
                "score": 6.0,
                "source": "association_manual",
                "source_time": "2026-11-03 10:00:00",
                "created_at": "2026-11-03 10:00:00",
                "settled": True,
                "duplicate": False,
                "scoring_method": "鸡腿",
            },
            {
                "id": "b3",
                "fan_id": "1002",
                "fan_name": "Bob",
                "raw_name": "Bob",
                "raw_id": "1002",
                "score": 2.0,
                "source": "manual",
                "source_time": "2026-11-04 10:00:00",
                "created_at": "2026-11-04 10:00:00",
                "settled": True,
                "duplicate": False,
                "scoring_method": "计分卡",
            },
        ]
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": entries, "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )

    def test_batch_redemption_creates_one_record_per_selected_entry(self):
        self._write_batch_redemption_ledger()
        response = self.client.post(
            "/api/redblue/redemptions/batch",
            headers=self.headers,
            json={
                "entry_ids": ["b1", "b2", "b2"],
                "business": "3-点歌盲盒",
                "status": "done",
                "note": "批量备注",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["result"]
        self.assertEqual(result["created"], 2)
        self.assertEqual(len({item["id"] for item in result["redemptions"]}), 2)
        self.assertTrue(all(item["note"] == "批量备注" for item in result["redemptions"]))
        self.assertTrue(all(item["status"] == "done" for item in result["redemptions"]))
        self.assertEqual(
            sorted((item["allocations"][0]["entry_id"], item["scoring_method"], item["allocations"][0]["score"])
                   for item in result["redemptions"]),
            [("b1", "计分卡", 3.0), ("b2", "鸡腿", 3.0)],
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entries = {entry["id"]: entry for entry in data["entries"]}
        self.assertEqual(entries["b1"]["business_remaining_score"], 2.0)
        self.assertEqual(entries["b2"]["business_remaining_score"], 3.0)
        self.assertEqual(entries["b1"]["business_display_notes"], ["批量备注"])
        self.assertEqual(len(data["business_redemptions"]), 2)

    def test_batch_redemption_rejects_when_any_entry_lacks_score(self):
        self._write_batch_redemption_ledger()
        response = self.client.post(
            "/api/redblue/redemptions/batch",
            headers=self.headers,
            json={
                "entry_ids": ["b1", "b3"],
                "business": "3-点歌盲盒",
                "note": "不应写入",
            },
        )
        self.assertEqual(response.status_code, 422)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        self.assertEqual(data["business_redemptions"], [])
        self.assertEqual({entry["id"]: entry["business_allocated_score"] for entry in data["entries"]}, {"b1": 0.0, "b2": 0.0, "b3": 0.0})

    def test_batch_redemption_bonus_requires_chicken_entries(self):
        self._write_batch_redemption_ledger()
        response = self.client.post(
            "/api/redblue/redemptions/batch",
            headers=self.headers,
            json={
                "entry_ids": ["b1"],
                "business": "3-点歌盲盒",
                "bonus_business": "3-方言盲盒",
            },
        )
        self.assertEqual(response.status_code, 422)
        chicken = self.client.post(
            "/api/redblue/redemptions/batch",
            headers=self.headers,
            json={
                "entry_ids": ["b2"],
                "business": "3-点歌盲盒",
                "bonus_business": "3-方言盲盒",
            },
        )
        self.assertEqual(chicken.status_code, 200, chicken.text)
        self.assertEqual(chicken.json()["result"]["redemptions"][0]["bonus_business"], "3-方言盲盒")

    def test_time_filter_narrows_within_selected_dates(self):
        entries = []
        for entry_id, moment in (
            ("t1", "2026-11-10 10:00:00"),
            ("t2", "2026-11-10 15:30:00"),
            ("t3", "2026-11-10 20:00:00"),
            ("t4", "2026-11-11 09:00:00"),
        ):
            entries.append(
                {
                    "id": entry_id,
                    "fan_id": "1001",
                    "fan_name": "Alice",
                    "raw_name": "Alice",
                    "raw_id": "1001",
                    "score": 1.0,
                    "source": "manual",
                    "source_time": moment,
                    "created_at": moment,
                    "settled": True,
                    "duplicate": False,
                }
            )
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": entries, "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        base = (
            "/api/redblue/data?source=all&status=all&keyword=&sort=time_asc"
            "&include_duplicate=true"
        )

        def ids(query: str) -> list[str]:
            response = self.client.get(base + query, headers=self.headers)
            self.assertEqual(response.status_code, 200, response.text)
            return [entry["id"] for entry in response.json()["entries"]]

        self.assertEqual(ids("&date_from=2026-11-10&date_to=2026-11-10"), ["t1", "t2", "t3"])
        self.assertEqual(
            ids(
                "&date_from=2026-11-10&date_to=2026-11-10"
                "&time_from=14:00&time_to=18:00"
            ),
            ["t2"],
        )
        self.assertEqual(ids("&date_from=2026-11-10&time_from=19:30"), ["t3", "t4"])
        invalid = self.client.get(base + "&date_from=2026-11-10&time_from=25:00", headers=self.headers)
        self.assertEqual(invalid.status_code, 422)
        exported = self.client.get(
            "/api/redblue/export/entries.png?source=all&status=all&keyword=&sort=time_asc"
            "&include_duplicate=true&date_from=2026-11-10&date_to=2026-11-10"
            "&time_from=14:00&time_to=18:00",
            headers=self.headers,
        )
        self.assertEqual(exported.status_code, 200, exported.text)
        self.assertTrue(exported.content.startswith(b"\x89PNG"))

    def _write_business_ledger(self) -> None:
        entries = [
            {
                "id": "e1",
                "fan_id": "1001",
                "fan_name": "Alice",
                "raw_name": "Alice",
                "raw_id": "1001",
                "score": 5.0,
                "source": "manual",
                "source_time": "2026-10-31 10:00:00",
                "created_at": "2026-10-31 10:00:00",
                "settled": True,
                "duplicate": False,
            },
            {
                "id": "e2",
                "fan_id": "1001",
                "fan_name": "Alice",
                "raw_name": "Alice",
                "raw_id": "1001",
                "score": 3.0,
                "source": "manual",
                "source_time": "2026-11-01 10:00:00",
                "created_at": "2026-11-01 10:00:00",
                "settled": True,
                "duplicate": False,
            },
        ]
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": entries, "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )

    def test_login_cookie_authenticates_and_logout_clears(self):
        response = self.client.post("/api/redblue/login", json={"password": "testpass"})
        self.assertEqual(response.status_code, 200)
        cookie = response.headers.get("set-cookie", "")
        self.assertIn("redblue_ledger_auth=", cookie)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=strict", cookie)
        self.assertIn("Path=/api/redblue", cookie)
        self.assertIn("Secure", cookie)
        self.assertEqual(response.headers.get("cache-control"), "no-store")

        verify = self.client.get("/api/redblue/verify")
        self.assertEqual(verify.status_code, 200)
        self.assertEqual(verify.headers.get("cache-control"), "no-store")
        self.assertEqual(self.client.get("/api/redblue/data").status_code, 200)
        created = self.client.post(
            "/api/redblue/entries",
            json={"raw_name": "Alice", "score": 1},
        )
        self.assertEqual(created.status_code, 200)
        self.assertEqual(self.client.get("/api/redblue/export/summary.png").status_code, 200)

        logout = self.client.post("/api/redblue/logout")
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(logout.headers.get("cache-control"), "no-store")
        self.assertEqual(self.client.get("/api/redblue/data").status_code, 401)

    def test_login_rejects_wrong_password_without_cookie(self):
        response = self.client.post("/api/redblue/login", json={"password": "wrong"})
        self.assertEqual(response.status_code, 403)
        self.assertIsNone(response.headers.get("set-cookie"))
        self.assertEqual(self.client.get("/api/redblue/data").status_code, 401)

    def test_legacy_header_password_still_works(self):
        response = self.client.get("/api/redblue/verify", headers=self.headers)
        self.assertEqual(response.status_code, 200)

    def test_manual_entry_resolution_and_warning(self):
        resolved = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 1},
        ).json()["result"]
        self.assertFalse(resolved["warning"])
        self.assertEqual(resolved["fan_id"], "1001")

        missing = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Nobody", "score": 2},
        ).json()["result"]
        self.assertTrue(missing["warning"])

        fixed = self.client.patch(
            f"/api/redblue/entries/{missing['id']}",
            headers=self.headers,
            json={"raw_id": "1002"},
        ).json()["result"]
        self.assertFalse(fixed["warning"])
        self.assertEqual(fixed["fan_id"], "1002")

    def test_unknown_pocket_id_queues_identity_rebuild(self):
        payload = {"raw_name": "酸萝卜炖的老鸭子太好次了", "raw_id": "67567622", "score": 8}
        missing = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json=payload,
        ).json()["result"]
        self.assertTrue(missing["warning"])
        pending = self.tmp / "rebuild_jobs" / "pending" / "67567622.json"
        self.assertTrue(pending.exists())
        request = json.loads(pending.read_text(encoding="utf-8"))
        self.assertEqual(request["fan_id"], "67567622")
        self.assertEqual(request["reason"], "口袋48 ID 未找到")
        self.assertEqual(request["origin_node"], cfg.SHARED_STATE_NODE_ID)

        # 同一 ID 的重复写入不会产生第二个重建请求
        self.client.post("/api/redblue/entries", headers=self.headers, json=payload)
        pending_files = list((self.tmp / "rebuild_jobs" / "pending").glob("*.json"))
        self.assertEqual(len(pending_files), 1)

        # 列表页把索引更新时间和“已排队重建”写进 warning_reason
        entries = self.client.get("/api/redblue/data", headers=self.headers).json()["entries"]
        row = next(item for item in entries if item.get("raw_id") == "67567622")
        self.assertIn("口袋48 ID 未找到", row["warning_reason"])
        self.assertIn("身份索引更新于 10-24 12:00", row["warning_reason"])
        self.assertIn("已排队重建索引", row["warning_reason"])

    def test_replica_node_does_not_queue_identity_rebuild(self):
        cfg.SHARED_STATE_IS_PRIMARY = False
        self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "新粉丝", "raw_id": "67567622", "score": 1},
        )
        pending = self.tmp / "rebuild_jobs" / "pending"
        self.assertFalse(pending.exists() and any(pending.iterdir()))

    def test_finished_rebuild_request_suppresses_repeat(self):
        payload = {"raw_name": "新粉丝", "raw_id": "67567622", "score": 1}
        self.client.post("/api/redblue/entries", headers=self.headers, json=payload)
        pending = self.tmp / "rebuild_jobs" / "pending" / "67567622.json"
        self.assertTrue(pending.exists())
        # 模拟索引已重建但该 ID 仍不存在（例如手工填错）：短期内不再重复触发
        pending.replace(self.tmp / "rebuild_jobs" / "done" / "67567622.json")
        self.client.post("/api/redblue/entries", headers=self.headers, json=payload)
        self.assertFalse(pending.exists())

    def test_sync_room_live_and_weidian(self):
        room = self.client.post("/api/redblue/sync/room-live", headers=self.headers).json()["result"]
        self.assertEqual(room, {"created": 2, "updated": 0})
        job_id = "a" * 32
        result_dir = self.tmp / "wd" / "results"
        result_dir.mkdir(parents=True)
        (result_dir / f"{job_id}.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
        weidian = self.client.post(
            "/api/redblue/weidian/sync/apply",
            headers=self.headers,
            json={"job_id": job_id},
        ).json()["result"]
        self.assertEqual(weidian, {"created": 1, "updated": 0, "auto_covered": []})
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        self.assertEqual(data["summary"]["entry_count"], 3)
        self.assertEqual(data["summary"]["total_score"], 6.0)

    def _apply_weidian_orders(self, orders: list[dict]) -> dict:
        (self.tmp / "weidian.json").write_text(
            json.dumps({"orders": orders}, ensure_ascii=False),
            encoding="utf-8",
        )
        job_id = "b" * 32
        result_dir = self.tmp / "wd" / "results"
        result_dir.mkdir(parents=True, exist_ok=True)
        (result_dir / f"{job_id}.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
        return self.client.post(
            "/api/redblue/weidian/sync/apply",
            headers=self.headers,
            json={"job_id": job_id},
        ).json()["result"]

    @staticmethod
    def _weidian_order(**overrides) -> dict:
        order = {
            "order_id": "O1",
            "item_id": "7879362063",
            "item_name": "红蓝鸡腿",
            "add_time": "2026-10-24 14:00:00",
            "status": "待发货",
            "buyer_name": "Alice",
            "buyer_note": "",
            "seller_note": "",
            "quantity": 2,
            "amount": "52.50",
            "shipped": False,
            "shipped_at": "",
        }
        order.update(overrides)
        return order

    def test_association_entries_use_fulfilment_status(self):
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        self._apply_weidian_orders([self._weidian_order()])
        association = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 1, "source": "association_manual"},
        ).json()["result"]
        manual = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 1, "source": "manual"},
        ).json()["result"]
        self.assertEqual(association["status"], "paid")
        self.assertEqual(manual["status"], "settled")

        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        by_source = {entry["source"]: entry for entry in data["entries"] if entry["source"] != "live"}
        self.assertEqual(by_source["weidian"]["status"], "unshipped")
        self.assertEqual(by_source["weidian"]["status_label"], "未发货")
        self.assertFalse(by_source["weidian"]["settled"])
        self.assertEqual(by_source["association_manual"]["status"], "paid")
        self.assertEqual(by_source["association_manual"]["status_label"], "已付款")
        self.assertFalse(by_source["association_manual"]["settled"])
        self.assertEqual(by_source["manual"]["status"], "settled")
        self.assertEqual(by_source["manual"]["status_label"], "已投")
        self.assertEqual(by_source["room"]["status"], "settled")
        self.assertEqual(by_source["room"]["status_label"], "已投")
        # 微店未发货/已发货、应援会手动已付款都计入待投；暗票和房间/直播仍按已投统计。
        self.assertEqual(data["summary"]["settled_score"], 5.0)
        self.assertEqual(data["summary"]["pending_score"], 3.0)

        unshipped = self.client.get(
            "/api/redblue/data?status=unshipped", headers=self.headers
        ).json()
        self.assertEqual([entry["source"] for entry in unshipped["entries"]], ["weidian"])
        paid = self.client.get("/api/redblue/data?status=paid", headers=self.headers).json()
        self.assertEqual([entry["source"] for entry in paid["entries"]], ["association_manual"])

    def test_shipped_weidian_entry_still_counts_as_pending(self):
        self._apply_weidian_orders(
            [self._weidian_order(status="已发货", shipped=True, shipped_at="2026-10-25 09:00:00")]
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = data["entries"][0]
        self.assertEqual(entry["status"], "shipped")
        self.assertEqual(entry["status_label"], "已发货")
        self.assertFalse(entry["settled"])
        self.assertEqual(data["summary"]["pending_score"], 2.0)
        self.assertEqual(data["summary"]["settled_score"], 0.0)

    def test_mark_shipped_switches_weidian_status(self):
        self._apply_weidian_orders([self._weidian_order()])
        entry = self.client.get("/api/redblue/data", headers=self.headers).json()["entries"][0]
        self.assertEqual(entry["status"], "unshipped")
        job_id = "c" * 32
        result_dir = self.tmp / "wd" / "results"
        result_dir.mkdir(parents=True, exist_ok=True)
        (result_dir / f"{job_id}.json").write_text(
            json.dumps({"status": "done", "shipped": [{"order_id": "O1"}]}),
            encoding="utf-8",
        )
        applied = self.client.post(
            "/api/redblue/weidian/ship/apply",
            headers=self.headers,
            json={"job_id": job_id},
        ).json()
        self.assertEqual(applied["updated"], 1)
        entry = self.client.get("/api/redblue/data", headers=self.headers).json()["entries"][0]
        self.assertEqual(entry["status"], "shipped")
        self.assertFalse(entry["settled"])

    def _entry_by_source_id(self, source_id: str) -> dict:
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        return next(entry for entry in data["entries"] if entry["source_id"] == source_id)

    def test_duplicate_settles_association_entries_earliest_first(self):
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        room = self._entry_by_source_id("room-1")
        live = self._entry_by_source_id("live-1")
        override = self.client.post(
            "/api/redblue/entries/scoring-method",
            headers=self.headers,
            json={"entry_ids": [room["id"], live["id"]], "method": "鸡腿"},
        )
        self.assertEqual(override.status_code, 200, override.text)
        first = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={
                "source": "association_manual",
                "raw_name": "Alice",
                "score": 2,
                "source_time": "2026-10-24 10:00:00",
            },
        ).json()["result"]
        second = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={
                "source": "association_manual",
                "raw_name": "Alice",
                "score": 2,
                "source_time": "2026-10-24 11:00:00",
            },
        ).json()["result"]

        preview = self.client.get(
            f"/api/redblue/settlement/preview?entry_id={room['id']}", headers=self.headers
        ).json()
        self.assertEqual(preview["method"], "鸡腿")
        self.assertEqual(preview["gift_name"], "礼物")
        self.assertEqual(preview["available_score"], 3.0)
        self.assertEqual([item["entry_id"] for item in preview["allocations"]], [first["id"]])
        self.assertEqual(preview["covered_score"], 2.0)
        self.assertEqual(preview["remainder"], 1.0)
        self.assertEqual(preview["next"]["entry_id"], second["id"])
        self.assertEqual(preview["next"]["shortfall"], 1.0)

        applied = self.client.post(
            "/api/redblue/settlement/apply",
            headers=self.headers,
            json={"entry_id": room["id"]},
        ).json()["result"]
        self.assertEqual(applied["covered_count"], 1)
        self.assertEqual(applied["remainder"], 1.0)
        entries = {
            entry["id"]: entry
            for entry in self.client.get("/api/redblue/data", headers=self.headers).json()["entries"]
        }
        self.assertEqual(entries[first["id"]]["status"], "settled")
        self.assertEqual(entries[second["id"]]["status"], "paid")
        self.assertTrue(entries[room["id"]]["duplicate"])
        self.assertEqual(entries[room["id"]]["proxy_settlement"]["gift_name"], "礼物")
        self.assertEqual(entries[room["id"]]["proxy_settlement"]["covered_score"], 2.0)
        self.assertEqual(entries[room["id"]]["proxy_settlement"]["remainder"], 1.0)
        summary = self.client.get("/api/redblue/data", headers=self.headers).json()["summary"]
        # 重复主行的已用分不统计；结转分 1 分计入已投和总计分；子行不计条目数。
        self.assertEqual(summary["entry_count"], 3)
        self.assertEqual(summary["total_score"], 6.0)
        self.assertEqual(summary["settled_score"], 4.0)
        self.assertEqual(summary["pending_score"], 2.0)

        next_preview = self.client.get(
            f"/api/redblue/settlement/preview?entry_id={live['id']}", headers=self.headers
        ).json()
        self.assertEqual(next_preview["pool_remainder"], 1.0)
        self.assertEqual(next_preview["available_score"], 2.0)
        self.assertEqual([item["entry_id"] for item in next_preview["allocations"]], [second["id"]])
        self.assertEqual(next_preview["remainder"], 0.0)
        self.client.post(
            "/api/redblue/settlement/apply",
            headers=self.headers,
            json={"entry_id": live["id"]},
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entries = {entry["id"]: entry for entry in data["entries"]}
        self.assertEqual(entries[second["id"]]["status"], "settled")
        self.assertEqual(entries[room["id"]]["proxy_settlement"]["remainder"], 0.0)
        self.assertEqual(entries[live["id"]]["proxy_settlement"]["remainder"], 0.0)
        self.assertEqual(data["summary"]["total_score"], 4.0)
        self.assertEqual(data["summary"]["settled_score"], 4.0)
        self.assertEqual(data["summary"]["pending_score"], 0.0)

    def test_association_entries_cannot_be_marked_duplicate(self):
        entry = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"source": "association_manual", "raw_name": "Alice", "score": 2},
        ).json()["result"]
        preview = self.client.get(
            f"/api/redblue/settlement/preview?entry_id={entry['id']}", headers=self.headers
        )
        self.assertEqual(preview.status_code, 422)
        toggle = self.client.post(
            f"/api/redblue/entries/{entry['id']}/duplicate",
            headers=self.headers,
            json={"duplicate": True},
        )
        self.assertEqual(toggle.status_code, 422)

    def test_editing_association_entry_succeeds_when_duplicate_unchanged(self):
        entry = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"source": "association_manual", "raw_name": "Alice", "score": 2},
        ).json()["result"]
        updated = self.client.patch(
            f"/api/redblue/entries/{entry['id']}",
            headers=self.headers,
            json={
                "source": "manual",
                "raw_name": "Alice",
                "score": 3,
                "note": "edited",
                "duplicate": False,
                "status": "paid",
            },
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        result = updated.json()["result"]
        self.assertEqual(result["source"], "association_manual")
        self.assertEqual(result["score"], 3.0)
        self.assertEqual(result["note"], "edited")
        self.assertFalse(result["duplicate"])
        rejected = self.client.patch(
            f"/api/redblue/entries/{entry['id']}",
            headers=self.headers,
            json={"duplicate": True},
        )
        self.assertEqual(rejected.status_code, 422)

    def test_editing_settled_association_entry_preserves_status(self):
        self._write_single_entry(status="settled", settled=True)
        updated = self.client.patch(
            "/api/redblue/entries/w1",
            headers=self.headers,
            json={"note": "kept", "status": "settled", "duplicate": False},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        self.assertEqual(updated.json()["result"]["status"], "settled")
        self.assertEqual(updated.json()["result"]["note"], "kept")


    def test_business_redemption_splits_and_marks_first_entry(self):
        self._write_business_ledger()
        response = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={
                "fan_id": "1001",
                "fan_name": "Alice",
                "business": "6-点唱整首",
                "note": "要点：唱《两三句》",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        redemption = response.json()["result"]["redemption"]
        self.assertEqual(redemption["completion_entry_id"], "e2")
        self.assertEqual(redemption["display_entry_id"], "e1")
        self.assertEqual(redemption["note"], "要点：唱《两三句》")
        self.assertEqual(
            [(item["entry_id"], item["score"]) for item in redemption["allocations"]],
            [("e1", 5.0), ("e2", 1.0)],
        )

        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entries = {entry["id"]: entry for entry in data["entries"]}
        self.assertEqual(entries["e1"]["business_display_labels"], ["点唱整首"])
        self.assertEqual(entries["e1"]["business_display_notes"], ["要点：唱《两三句》"])
        self.assertEqual(entries["e1"]["business_allocations"][0]["score"], 5.0)
        self.assertEqual(entries["e1"]["business_remaining_score"], 0.0)
        self.assertEqual(entries["e2"]["business_display_labels"], [])
        self.assertEqual(entries["e2"]["business_display_notes"], [])
        self.assertEqual(entries["e2"]["business_allocations"][0]["score"], 1.0)
        self.assertEqual(entries["e2"]["business_remaining_score"], 2.0)
        fan = next(item for item in data["fan_summary"] if item["fan_id"] == "1001")
        self.assertEqual(fan["business_remaining_score"], 2.0)
        exported = self.client.get("/api/redblue/export/entries.png", headers=self.headers)
        self.assertEqual(exported.status_code, 200)
        self.assertTrue(exported.content.startswith(b"\x89PNG"))

        updated = self.client.patch(
            f"/api/redblue/redemptions/{redemption['id']}",
            headers=self.headers,
            json={"status": "done"},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entries = {entry["id"]: entry for entry in data["entries"]}
        self.assertEqual(entries["e2"]["business_status"], "done")
        self.assertEqual(data["business_redemptions"][0]["completed_at"] != "", True)

        deleted = self.client.delete(
            f"/api/redblue/redemptions/{redemption['id']}",
            headers=self.headers,
        )
        self.assertEqual(deleted.status_code, 200, deleted.text)

    def test_business_redemption_rejects_invalid_allocation(self):
        self._write_business_ledger()
        bad_total = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={
                "fan_id": "1001",
                "business": "6-点唱整首",
                "allocations": [
                    {"entry_id": "e1", "score": 5},
                    {"entry_id": "e2", "score": 2},
                ],
            },
        )
        self.assertEqual(bad_total.status_code, 422)
        over_entry = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={
                "fan_id": "1001",
                "business": "6-点唱整首",
                "allocations": [{"entry_id": "e1", "score": 6}],
            },
        )
        self.assertEqual(over_entry.status_code, 422)

    def _write_single_entry(self, **overrides) -> None:
        entry = {
            "id": "w1",
            "fan_id": "1001",
            "fan_name": "Alice",
            "raw_name": "Alice",
            "raw_id": "1001",
            "score": 6.0,
            "source": "weidian",
            "source_time": "2026-11-01 10:00:00",
            "created_at": "2026-11-01 10:00:00",
            "settled": True,
            "duplicate": False,
        }
        entry.update(overrides)
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": [entry], "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )

    def test_weidian_redemption_can_stack_bonus_business(self):
        self._write_single_entry()
        response = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={
                "fan_id": "1001",
                "business": "6-ID 合影",
                "bonus_business": "6-答案之书",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        redemption = response.json()["result"]["redemption"]
        self.assertEqual(redemption["bonus_business"], "6-答案之书")
        self.assertEqual(redemption["bonus_business_name"], "答案之书")
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = data["entries"][0]
        self.assertEqual(entry["business_display_labels"], ["ID 合影", "答案之书"])
        self.assertEqual(_business_text(entry), "ID 合影+答案之书")

        self._write_single_entry(source="association_manual", scoring_method="鸡腿")
        manual_chicken = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={
                "fan_id": "1001",
                "business": "6-ID 合影",
                "bonus_business": "6-答案之书",
            },
        )
        self.assertEqual(manual_chicken.status_code, 200, manual_chicken.text)

        self._write_single_entry(source="room")
        rejected = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={
                "fan_id": "1001",
                "business": "6-查水表",
                "bonus_business": "6-答案之书",
            },
        )
        self.assertEqual(rejected.status_code, 422)

    def test_migrate_legacy_business_to_redemptions(self):
        entries = [
            {
                "id": "w1",
                "fan_id": "1001",
                "fan_name": "Alice",
                "raw_name": "Alice",
                "raw_id": "1001",
                "score": 6.0,
                "source": "weidian",
                "source_time": "2026-11-01 10:00:00",
                "created_at": "2026-11-01 10:00:00",
                "settled": True,
                "duplicate": False,
                "selected_business": "6-ID 合影",
                "selected_business_bonus": "6-答案之书",
                "business_done": False,
            },
            {
                "id": "r1",
                "fan_id": "1002",
                "fan_name": "Bob",
                "raw_name": "Bob",
                "raw_id": "1002",
                "score": 6.0,
                "source": "room",
                "source_time": "2026-11-02 10:00:00",
                "created_at": "2026-11-02 10:00:00",
                "settled": True,
                "duplicate": False,
                "selected_business": "6-查水表",
                "selected_business_bonus": "",
                "business_done": True,
                "business_done_at": "2026-11-03 10:00:00",
            },
        ]
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": entries, "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        response = self.client.post(
            "/api/redblue/migrate-legacy-business",
            headers=self.headers,
            json={},
        )
        self.assertEqual(response.status_code, 200, response.text)
        result = response.json()["result"]
        self.assertEqual(result["created"], 2)
        self.assertEqual(result["cleared"], 2)

        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entries = {entry["id"]: entry for entry in data["entries"]}
        self.assertEqual(entries["w1"]["business_display_labels"], ["ID 合影", "答案之书"])
        self.assertEqual(entries["r1"]["business_display_labels"], ["查水表"])
        self.assertEqual(entries["w1"]["selected_business"], "")
        self.assertEqual(entries["r1"]["business_status"], "done")
        self.assertEqual(len(data["business_redemptions"]), 2)
        again = self.client.post(
            "/api/redblue/migrate-legacy-business",
            headers=self.headers,
            json={},
        ).json()["result"]
        self.assertEqual(again["created"], 0)

    def test_redemption_requires_same_scoring_method(self):
        entries = [
            {
                "id": "w1", "fan_id": "1001", "fan_name": "Alice", "raw_name": "Alice",
                "score": 3.0, "source": "weidian", "scoring_method": "鸡腿",
                "source_time": "2026-11-01 10:00:00", "settled": True, "duplicate": False,
            },
            {
                "id": "r1", "fan_id": "1001", "fan_name": "Alice", "raw_name": "Alice",
                "score": 3.0, "source": "room", "scoring_method": "计分卡",
                "source_time": "2026-11-02 10:00:00", "settled": True, "duplicate": False,
            },
        ]
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": entries, "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        mixed = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={
                "fan_id": "1001",
                "scoring_method": "鸡腿",
                "business": "6-点唱整首",
                "allocations": [
                    {"entry_id": "w1", "score": 3},
                    {"entry_id": "r1", "score": 3},
                ],
            },
        )
        self.assertEqual(mixed.status_code, 422)
        insufficient = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={"fan_id": "1001", "scoring_method": "鸡腿", "business": "6-点唱整首"},
        )
        self.assertEqual(insufficient.status_code, 422)
        single = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={"fan_id": "1001", "scoring_method": "鸡腿", "business": "3-点唱半首"},
        )
        self.assertEqual(single.status_code, 200, single.text)
        redemption = single.json()["result"]["redemption"]
        self.assertEqual(redemption["scoring_method"], "鸡腿")
        self.assertEqual([item["entry_id"] for item in redemption["allocations"]], ["w1"])

    def test_name_only_fan_can_redeem(self):
        entry = {
            "id": "n1", "fan_id": "", "fan_name": "南方有嘉木", "raw_name": "南方有嘉木",
            "score": 3.0, "source": "weidian", "scoring_method": "鸡腿",
            "source_time": "2026-11-01 10:00:00", "settled": True, "duplicate": False,
        }
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": [entry], "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        response = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={"fan_name": "南方有嘉木", "scoring_method": "鸡腿", "business": "3-点唱半首"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        redemption = response.json()["result"]["redemption"]
        self.assertEqual(redemption["fan_id"], "")
        self.assertEqual(redemption["fan_name"], "南方有嘉木")
        self.assertEqual(redemption["scoring_method"], "鸡腿")
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        row = next(item for item in data["entries"] if item["id"] == "n1")
        self.assertEqual(row["business_display_labels"], ["点唱半首"])
        fan = next(item for item in data["fan_summary"] if item["fan_name"] == "南方有嘉木")
        self.assertEqual(fan["business_remaining_score"], 0.0)

    def test_migrate_name_only_legacy_business(self):
        entry = {
            "id": "n1", "fan_id": "", "fan_name": "再坏对你不好吗", "raw_name": "再坏对你不好吗",
            "score": 3.0, "source": "weidian", "scoring_method": "鸡腿",
            "source_time": "2026-11-01 10:00:00", "settled": True, "duplicate": False,
            "selected_business": "3-点唱半首", "selected_business_bonus": "3-方言盲盒",
            "business_done": False,
        }
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": [entry], "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        result = self.client.post(
            "/api/redblue/migrate-legacy-business", headers=self.headers, json={}
        ).json()["result"]
        self.assertEqual(result["created"], 1)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        redemption = data["business_redemptions"][0]
        self.assertEqual(redemption["fan_id"], "")
        self.assertEqual(redemption["fan_name"], "再坏对你不好吗")
        self.assertEqual(redemption["scoring_method"], "鸡腿")
        row = next(item for item in data["entries"] if item["id"] == "n1")
        self.assertEqual(row["business_display_labels"], ["点唱半首", "方言盲盒"])
        self.assertEqual(row["selected_business"], "")

    def test_multi_fan_redemption_pools_entries_and_marks_only_one_business_owner(self):
        entries = [
            {
                "id": "e1", "fan_id": "1001", "fan_name": "Alice", "raw_name": "Alice",
                "score": 5.0, "source": "manual", "scoring_method": "计分卡",
                "source_time": "2026-10-31 10:00:00", "settled": True, "duplicate": False,
            },
            {
                "id": "e2", "fan_id": "1001", "fan_name": "Alice", "raw_name": "Alice",
                "score": 3.0, "source": "manual", "scoring_method": "计分卡",
                "source_time": "2026-11-01 10:00:00", "settled": True, "duplicate": False,
            },
            {
                "id": "b1", "fan_id": "1002", "fan_name": "Bob", "raw_name": "Bob",
                "score": 4.0, "source": "room", "scoring_method": "计分卡",
                "source_time": "2026-11-02 10:00:00", "settled": True, "duplicate": False,
            },
        ]
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": entries, "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        response = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={
                "fan_id": "1001",
                "fan_name": "Alice",
                "participants": [
                    {"fan_id": "1001", "fan_name": "Alice"},
                    {"fan_id": "1002", "fan_name": "Bob"},
                ],
                "business": "9-歌词卡",
            },
        )
        self.assertEqual(response.status_code, 200, response.text)
        redemption = response.json()["result"]["redemption"]
        self.assertEqual(redemption["completion_entry_id"], "b1")
        self.assertEqual(redemption["display_entry_id"], "e1")
        self.assertEqual(
            [(item["entry_id"], item["score"]) for item in redemption["allocations"]],
            [("e1", 5.0), ("e2", 3.0), ("b1", 1.0)],
        )
        self.assertEqual(
            [(item["fan_id"], item["fan_name"], item["score"]) for item in redemption["participants"]],
            [("1001", "Alice", 8.0), ("1002", "Bob", 1.0)],
        )

        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        by_id = {entry["id"]: entry for entry in data["entries"]}
        labeled = [entry_id for entry_id, entry in by_id.items() if entry["business_display_labels"]]
        self.assertEqual(labeled, ["e1"])
        self.assertEqual(by_id["e1"]["business_display_labels"], ["歌词卡"])
        self.assertEqual(_business_text(by_id["e1"]), "歌词卡")
        self.assertEqual(_business_text(by_id["b1"]), "—")

        alice = next(item for item in data["fan_summary"] if item["fan_id"] == "1001")
        bob = next(item for item in data["fan_summary"] if item["fan_id"] == "1002")
        self.assertEqual(alice["business_allocated_score"], 8.0)
        self.assertEqual(alice["business_labels"], ["歌词卡"])
        self.assertEqual(alice["business_shared_labels"], [])
        self.assertEqual(bob["business_allocated_score"], 1.0)
        self.assertEqual(bob["business_labels"], [])
        self.assertEqual(bob["business_shared_labels"], ["歌词卡"])

        exported = self.client.get("/api/redblue/export/entries.png", headers=self.headers)
        self.assertEqual(exported.status_code, 200)
        self.assertTrue(exported.content.startswith(b"\x89PNG"))

        updated = self.client.patch(
            f"/api/redblue/redemptions/{redemption['id']}",
            headers=self.headers,
            json={"status": "done"},
        )
        self.assertEqual(updated.status_code, 200, updated.text)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        self.assertEqual(len(data["business_redemptions"][0]["participants"]), 2)

    def test_multi_fan_redemption_rejects_mixed_scoring_methods(self):
        entries = [
            {
                "id": "e1", "fan_id": "1001", "fan_name": "Alice", "raw_name": "Alice",
                "score": 5.0, "source": "manual", "scoring_method": "计分卡",
                "source_time": "2026-10-31 10:00:00", "settled": True, "duplicate": False,
            },
            {
                "id": "b1", "fan_id": "1002", "fan_name": "Bob", "raw_name": "Bob",
                "score": 4.0, "source": "weidian", "scoring_method": "鸡腿",
                "source_time": "2026-11-02 10:00:00", "settled": True, "duplicate": False,
            },
        ]
        (self.tmp / "ledger.json").write_text(
            json.dumps({"version": 1, "entries": entries, "aliases": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        response = self.client.post(
            "/api/redblue/redemptions",
            headers=self.headers,
            json={
                "fan_id": "1001",
                "fan_name": "Alice",
                "participants": [
                    {"fan_id": "1001", "fan_name": "Alice"},
                    {"fan_id": "1002", "fan_name": "Bob"},
                ],
                "scoring_method": "计分卡",
                "business": "9-歌词卡",
                "allocations": [
                    {"entry_id": "e1", "score": 5.0},
                    {"entry_id": "b1", "score": 4.0},
                ],
            },
        )
        self.assertEqual(response.status_code, 422)

    def test_weidian_name_ignores_notes(self):
        (self.tmp / "weidian.json").write_text(
            json.dumps(
                {
                    "orders": [
                        {
                            "order_id": "O1",
                            "item_id": "7879362063",
                            "item_name": "红蓝鸡腿",
                            "add_time": "2026-10-24 14:00:00",
                            "status": "待发货",
                            "buyer_name": "Alice",
                            "buyer_note": "想要id合影业务谢谢",
                            "seller_note": "EVOL笙",
                            "quantity": 2,
                            "amount": "52.50",
                            "shipped": False,
                            "shipped_at": "",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        job_id = "c" * 32
        result_dir = self.tmp / "wd" / "results"
        result_dir.mkdir(parents=True, exist_ok=True)
        (result_dir / f"{job_id}.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
        self.client.post(
            "/api/redblue/weidian/sync/apply",
            headers=self.headers,
            json={"job_id": job_id},
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = next(item for item in data["entries"] if item["source"] == "weidian")
        self.assertEqual(entry["raw_name"], "Alice")
        self.assertEqual(entry["raw_id"], "")
        self.assertEqual(entry["weidian"]["buyer_note"], "想要id合影业务谢谢")
        self.assertEqual(entry["weidian"]["seller_note"], "EVOL笙")

    def test_weidian_main_name_uses_latest_pocket_nickname_dynamically(self):
        (self.tmp / "weidian.json").write_text(
            json.dumps(
                {
                    "orders": [
                        {
                            "order_id": "O6",
                            "item_id": "7879362063",
                            "item_name": "红蓝鸡腿",
                            "add_time": "2026-10-24 14:00:00",
                            "status": "待发货",
                            "buyer_name": "AliceOld",
                            "buyer_note": "",
                            "seller_note": "",
                            "quantity": 1,
                            "amount": "26.25",
                            "shipped": False,
                            "shipped_at": "",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        index = {
            "version": 1,
            "accounts": {
                "1001": {
                    "latest_name": "Alice",
                    "names": {"Alice": {}, "AliceOld": {}},
                    "last_seen": "2026-11-02 10:00:00",
                }
            },
            "nicknames": {
                "Alice": {"ids": ["1001"], "last_seen": "2026-11-02 10:00:00"},
                "AliceOld": {"ids": ["1001"], "last_seen": "2026-11-01 10:00:00"},
            },
        }
        (self.tmp / "identity.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
        identity_index.clear_cache()
        job_id = "e" * 32
        result_dir = self.tmp / "wd" / "results"
        result_dir.mkdir(parents=True, exist_ok=True)
        (result_dir / f"{job_id}.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
        self.client.post(
            "/api/redblue/weidian/sync/apply",
            headers=self.headers,
            json={"job_id": job_id},
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = next(item for item in data["entries"] if item["source"] == "weidian")
        self.assertEqual(entry["raw_name"], "AliceOld")
        self.assertEqual(entry["fan_name"], "Alice")

        index["accounts"]["1001"]["latest_name"] = "AliceNew"
        index["accounts"]["1001"]["names"]["AliceNew"] = {}
        index["nicknames"]["AliceNew"] = {"ids": ["1001"], "last_seen": "2026-11-03 10:00:00"}
        (self.tmp / "identity.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
        identity_index.clear_cache()
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = next(item for item in data["entries"] if item["source"] == "weidian")
        self.assertEqual(entry["raw_name"], "AliceOld")
        self.assertEqual(entry["fan_name"], "AliceNew")

    def test_weidian_rename_updates_scoring_name_not_current_nickname(self):
        (self.tmp / "weidian.json").write_text(
            json.dumps(
                {
                    "orders": [
                        {
                            "order_id": "O7",
                            "item_id": "7879362063",
                            "item_name": "红蓝鸡腿",
                            "add_time": "2026-10-24 14:00:00",
                            "status": "待发货",
                            "buyer_name": "AliceOld",
                            "buyer_note": "",
                            "seller_note": "",
                            "quantity": 1,
                            "amount": "26.25",
                            "shipped": False,
                            "shipped_at": "",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        index = {
            "version": 1,
            "accounts": {
                "1001": {
                    "latest_name": "Alice",
                    "names": {"Alice": {}, "AliceOld": {}, "AliceNew": {}},
                    "last_seen": "2026-11-02 10:00:00",
                }
            },
            "nicknames": {
                "Alice": {"ids": ["1001"], "last_seen": "2026-11-02 10:00:00"},
                "AliceOld": {"ids": ["1001"], "last_seen": "2026-11-01 10:00:00"},
                "AliceNew": {"ids": ["1001"], "last_seen": "2026-11-01 11:00:00"},
            },
        }
        (self.tmp / "identity.json").write_text(json.dumps(index, ensure_ascii=False), encoding="utf-8")
        identity_index.clear_cache()
        job_id = "f" * 32
        result_dir = self.tmp / "wd" / "results"
        result_dir.mkdir(parents=True, exist_ok=True)
        (result_dir / f"{job_id}.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
        self.client.post(
            "/api/redblue/weidian/sync/apply",
            headers=self.headers,
            json={"job_id": job_id},
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = next(item for item in data["entries"] if item["source"] == "weidian")
        self.assertEqual(entry["raw_name"], "AliceOld")
        self.assertEqual(entry["fan_name"], "Alice")

        api.execute_mutation(
            api.RESOURCE,
            "rename_weidian",
            {"order_id": "O7", "name": "AliceNew"},
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = next(item for item in data["entries"] if item["source"] == "weidian")
        self.assertEqual(entry["raw_name"], "AliceNew")
        self.assertEqual(entry["fan_name"], "Alice")
        self.assertEqual(entry["weidian"]["buyer_name"], "AliceNew")
        fan = next(item for item in data["fan_summary"] if item["fan_name"] == "Alice")
        self.assertIn("AliceNew", fan["score_names"])
        self.assertEqual(fan["score_name"], "AliceNew")

    def test_weidian_note_can_supply_id_but_not_name(self):
        (self.tmp / "weidian.json").write_text(
            json.dumps(
                {
                    "orders": [
                        {
                            "order_id": "O5",
                            "item_id": "7879362063",
                            "item_name": "红蓝鸡腿",
                            "add_time": "2026-10-24 14:00:00",
                            "status": "待发货",
                            "buyer_name": "Alice",
                            "buyer_note": "口袋ID 133038462",
                            "seller_note": "",
                            "quantity": 1,
                            "amount": "26.25",
                            "shipped": False,
                            "shipped_at": "",
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        job_id = "d" * 32
        result_dir = self.tmp / "wd" / "results"
        result_dir.mkdir(parents=True, exist_ok=True)
        (result_dir / f"{job_id}.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
        self.client.post(
            "/api/redblue/weidian/sync/apply",
            headers=self.headers,
            json={"job_id": job_id},
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = next(item for item in data["entries"] if item["source"] == "weidian")
        self.assertEqual(entry["raw_name"], "Alice")
        self.assertEqual(entry["raw_id"], "133038462")

    def test_scoring_method_is_derived_from_source(self):
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        job_id = "b" * 32
        result_dir = self.tmp / "wd" / "results"
        result_dir.mkdir(parents=True, exist_ok=True)
        (result_dir / f"{job_id}.json").write_text(json.dumps({"status": "done"}), encoding="utf-8")
        self.client.post(
            "/api/redblue/weidian/sync/apply",
            headers=self.headers,
            json={"job_id": job_id},
        )
        manual = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 1},
        ).json()["result"]
        self.assertEqual(manual["scoring_method"], "计分卡")
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        methods = {item["source"]: item["scoring_method"] for item in data["entries"]}
        self.assertEqual(methods["room"], "计分卡")
        self.assertEqual(methods["live"], "计分卡")
        self.assertEqual(methods["weidian"], "鸡腿")
        labels = {item["source"]: item["source_scoring_label"] for item in data["entries"]}
        self.assertEqual(labels["room"], "房间·计分卡")
        self.assertEqual(labels["live"], "直播·计分卡")
        self.assertEqual(labels["weidian"], "应援会（微店）·鸡腿")
        self.assertEqual(labels["manual"], "暗票·计分卡")

    def test_weidian_xuanyue_item_is_card_and_override_survives_sync(self):
        order = {
            "order_id": "O9",
            "item_id": "7898427979",
            "item_name": "【陈嘉仪·红蓝歌会】红蓝1分弦月回响礼物（第一阶段）",
            "sku_title": "18分",
            "add_time": "2026-11-14 09:21:59",
            "status": "待发货",
            "buyer_name": "Alice",
            "buyer_note": "",
            "seller_note": "",
            "quantity": 1,
            "score": 18,
            "amount": "288.00",
            "shipped": False,
            "shipped_at": "",
        }
        api.execute_mutation(api.RESOURCE, "upsert_weidian", {"orders": [order]})
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = next(item for item in data["entries"] if item["source"] == "weidian")
        self.assertEqual(entry["scoring_method"], "计分卡")
        self.assertEqual(entry["source_scoring_label"], "应援会（微店）·计分卡")

        api.execute_mutation(
            api.RESOURCE,
            "set_scoring_method",
            {
                "entry_ids": [entry["id"]],
                "method": "鸡腿",
                "note": "鸡腿消耗截图",
            },
        )
        api.execute_mutation(api.RESOURCE, "upsert_weidian", {"orders": [order]})
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = next(item for item in data["entries"] if item["source"] == "weidian")
        self.assertEqual(entry["scoring_method"], "鸡腿")

    def test_manual_weidian_entry_is_chicken_leg_and_separate_source(self):
        response = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={
                "source": "association_manual",
                "source_time": "2026-11-10 17:27:00",
                "raw_name": "Alice",
                "raw_id": "1001",
                "score": 48,
                "note": "手动补录",
                "weidian": {
                    "sku_title": "48分（手动）",
                    "amount": 1344,
                    "unit_price": 28,
                    "discount": 8.0,
                },
            },
        )
        self.assertEqual(response.status_code, 200)
        created = response.json()["result"]
        self.assertEqual(created["source"], "association_manual")
        self.assertEqual(created["scoring_method"], "鸡腿")
        self.assertEqual(created["source_scoring_label"], "手动·鸡腿")
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entry = next(item for item in data["entries"] if item["source"] == "association_manual")
        self.assertEqual(entry["score"], 48.0)
        self.assertTrue(entry["weidian"]["manual"])
        self.assertEqual(entry["weidian"]["unit_price"], 28.0)
        daily = data["daily_scoring"]
        self.assertIn("association_manual|鸡腿", [item["key"] for item in daily["categories"]])
        day = next(item for item in daily["days"] if item["date"] == "2026-11-10")
        self.assertEqual(day["scores"].get("association_manual|鸡腿", 0), 48.0)

    def test_manual_association_card_entry_uses_22_per_point(self):
        response = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={
                "source": "association_manual",
                "source_time": "2026-11-21 10:11:00",
                "raw_name": "深宅不露Zzzz",
                "raw_id": "8189378947",
                "score": 100,
                "scoring_method": "计分卡",
                "note": "红蓝计分卡支持款 22元/分",
            },
        )
        self.assertEqual(response.status_code, 200)
        created = response.json()["result"]
        self.assertEqual(created["source"], "association_manual")
        self.assertEqual(created["scoring_method"], "计分卡")
        self.assertEqual(created["source_scoring_label"], "手动·计分卡")
        self.assertEqual(created["weidian"]["unit_price"], 22.0)
        self.assertEqual(created["weidian"]["amount"], 2200.0)
        self.assertEqual(created["weidian"]["item_name"], "应援会计分卡·手动补录")
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        daily = data["daily_scoring"]
        self.assertIn("association_manual|计分卡", [item["key"] for item in daily["categories"]])
        day = next(item for item in daily["days"] if item["date"] == "2026-11-21")
        self.assertEqual(day["scores"].get("association_manual|计分卡", 0), 100.0)

    def test_daily_scoring_fills_days_from_start(self):
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        daily = data["daily_scoring"]
        self.assertEqual(daily["start"], "2026-10-24")
        self.assertEqual(
            [item["key"] for item in daily["categories"]],
            ["room|计分卡", "room|鸡腿", "live|计分卡", "live|鸡腿", "weidian|计分卡", "weidian|鸡腿", "association_manual|计分卡", "association_manual|鸡腿", "manual|计分卡"],
        )
        first = daily["days"][0]
        self.assertEqual(first["date"], "2026-10-24")
        self.assertEqual(first["scores"]["room|计分卡"], 3.0)
        self.assertEqual(first["scores"]["live|计分卡"], 1.0)
        self.assertEqual(first["total"], 4.0)
        self.assertEqual(first["count"], 2)
        self.assertEqual(len(first["records"]), 2)
        self.assertEqual(first["records"][0]["time"], "12:00:00")
        self.assertEqual(first["records"][0]["fan_name"], "Alice")
        self.assertEqual(first["records"][0]["source_label"], "房间·计分卡")
        self.assertEqual(first["records"][0]["note"], "礼物 × 3")
        self.assertEqual(first["records"][1]["time"], "13:00:00")
        expected_days = (date.fromisoformat(daily["end"]) - date.fromisoformat(daily["start"])).days + 1
        self.assertEqual(len(daily["days"]), expected_days)
        self.assertEqual(daily["total_score"], data["overall"]["total_score"])

    def test_chicken_gift_is_marked_as_chicken_leg(self):
        (self.tmp / "score.json").write_text(
            json.dumps(
                {
                    "items": [
                        {
                            "id": "room-card",
                            "source": "room",
                            "event_time": "2026-11-11 12:00:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "total_score": 1,
                            "gift_name": "弦月回响",
                            "gift_count": 1,
                        },
                        {
                            "id": "room-leg",
                            "source": "room",
                            "event_time": "2026-11-11 12:01:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "total_score": 5,
                            "gift_name": "红蓝1分鸡腿礼物",
                            "gift_count": 1,
                        },
                        {
                            "id": "live-leg",
                            "source": "live",
                            "event_time": "2026-11-11 12:02:00",
                            "sender_name": "Bob",
                            "sender_id": "1002",
                            "total_score": 2,
                            "gift_name": "红蓝1分鸡腿礼物",
                            "gift_count": 1,
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        methods = {item["source_id"]: item["scoring_method"] for item in data["entries"]}
        self.assertEqual(methods["room-card"], "计分卡")
        self.assertEqual(methods["room-leg"], "鸡腿")
        self.assertEqual(methods["live-leg"], "鸡腿")
        fans = {fan["fan_name"]: fan for fan in data["fan_summary"]}
        self.assertEqual(fans["Alice"]["scoring"], {"计分卡": 1.0, "鸡腿": 5.0})
        self.assertEqual(fans["Bob"]["scoring"], {"鸡腿": 2.0})

    def test_chicken_gift_with_positive_price_is_marked_as_chicken_leg(self):
        (self.tmp / "authority.json").write_text(
            json.dumps(
                {
                    "gifts": [
                        {"gift_id": "350001", "gift_name": "红蓝应援礼物", "melee": 350.0, "money": 350.0},
                        {"gift_id": "1320115721784332288", "gift_name": "弦月回响", "melee": 350.0, "money": 350.0},
                        {"gift_id": "chicken-350", "gift_name": "弦月回响", "melee": 350.0, "money": 350.0},
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.tmp / "score.json").write_text(
            json.dumps(
                {
                    "items": [
                        {
                            "id": "room-price-leg",
                            "source": "room",
                            "event_time": "2026-11-11 12:00:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "gift_id": "350001",
                            "gift_name": "红蓝应援礼物",
                            "gift_count": 1,
                            "total_score": 7,
                        },
                        {
                            "id": "room-card",
                            "source": "room",
                            "event_time": "2026-11-11 12:01:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "gift_id": "1320115721784332288",
                            "gift_name": "弦月回响",
                            "gift_count": 1,
                            "total_score": 1,
                        },
                        {
                            "id": "room-same-name-leg",
                            "source": "room",
                            "event_time": "2026-11-11 12:02:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "gift_id": "chicken-350",
                            "gift_name": "弦月回响",
                            "gift_count": 1,
                            "total_score": 1,
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        methods = {item["source_id"]: item["scoring_method"] for item in data["entries"]}
        self.assertEqual(methods["room-price-leg"], "鸡腿")
        self.assertEqual(methods["room-card"], "鸡腿")
        self.assertEqual(methods["room-same-name-leg"], "鸡腿")

    def test_set_scoring_method_toggle_and_evidence(self):
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        room_id = next(entry["id"] for entry in data["entries"] if entry["source"] == "room")

        toggled = self.client.post(
            "/api/redblue/entries/scoring-method",
            headers=self.headers,
            json={"entry_ids": [room_id], "method": "toggle"},
        )
        self.assertEqual(toggled.status_code, 200, toggled.text)
        self.assertEqual(toggled.json()["result"]["updated"], 1)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        room = next(entry for entry in data["entries"] if entry["id"] == room_id)
        self.assertEqual(room["scoring_method"], "鸡腿")

        with mock.patch.object(api, "EVIDENCE_DIR", self.tmp / "evidence"):
            upload = self.client.post(
                "/api/redblue/scoring-evidence/upload",
                headers=self.headers,
                files={"file": ("proof.png", b"\x89PNG\r\n\x1a\nproof", "image/png")},
            )
            self.assertEqual(upload.status_code, 200, upload.text)
            name = upload.json()["name"]
            attached = self.client.post(
                "/api/redblue/entries/scoring-method",
                headers=self.headers,
                json={
                    "entry_ids": [room_id],
                    "method": "鸡腿",
                    "note": "群管理已核对鸡腿消耗截图",
                    "evidence": [name],
                },
            )
            self.assertEqual(attached.status_code, 200, attached.text)
            data = self.client.get("/api/redblue/data", headers=self.headers).json()
            room = next(entry for entry in data["entries"] if entry["id"] == room_id)
            self.assertEqual(room["scoring_method_note"], "群管理已核对鸡腿消耗截图")
            self.assertEqual(room["scoring_evidence"], [name])
            image = self.client.get(f"/api/redblue/scoring-evidence/{name}", headers=self.headers)
            self.assertEqual(image.status_code, 200)
            self.assertEqual(image.headers["content-type"], "image/png")

    def test_scoring_override_preview_and_apply(self):
        (self.tmp / "score.json").write_text(
            json.dumps(
                {
                    "items": [
                        {
                            "id": "room-card",
                            "source": "room",
                            "event_time": "2026-11-10 12:00:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "gift_id": "1320115721784332288",
                            "gift_name": "弦月回响",
                            "gift_count": 1,
                            "total_score": 1,
                        },
                        {
                            "id": "room-chicken",
                            "source": "room",
                            "event_time": "2026-11-11 12:00:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "gift_id": "1320115721784332288",
                            "gift_name": "弦月回响",
                            "gift_count": 1,
                            "total_score": 1,
                        },
                        {
                            "id": "room-other",
                            "source": "room",
                            "event_time": "2026-11-11 12:05:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "gift_name": "其他礼物",
                            "gift_count": 1,
                            "total_score": 1,
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        payload = {
            "name": "Alice",
            "gift_name": "弦月回响",
            "start": "2026-11-11 00:00:00",
            "end": "2026-11-11 23:59:59",
            "method": "鸡腿",
            "note": "群管理已核对鸡腿消耗截图",
        }
        preview = self.client.post(
            "/api/redblue/scoring-overrides/preview",
            headers=self.headers,
            json=payload,
        ).json()
        self.assertEqual(preview["matched"], 1)
        self.assertEqual(preview["total_score"], 1.0)
        self.assertEqual(preview["entries"][0]["score"], 1.0)

        applied = self.client.post(
            "/api/redblue/scoring-overrides",
            headers=self.headers,
            json=payload,
        )
        self.assertEqual(applied.status_code, 200, applied.text)
        self.assertEqual(applied.json()["result"]["updated"], 1)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        entries = {entry["source_id"]: entry for entry in data["entries"]}
        self.assertEqual(entries["room-card"]["scoring_method"], "计分卡")
        self.assertEqual(entries["room-chicken"]["scoring_method"], "鸡腿")
        self.assertEqual(entries["room-chicken"]["scoring_method_note"], payload["note"])
        self.assertEqual(entries["room-other"]["scoring_method"], "计分卡")

    def test_same_gift_id_price_controls_chicken(self):
        # 同一 gift_id：礼物目录没有鸡腿价 → 计分卡；目录出现 350 鸡腿价 → 鸡腿。
        # 不按发送时间判断，因为计分卡和鸡腿礼物在 11/11–15 可以共存。
        (self.tmp / "authority.json").write_text(
            json.dumps({"gifts": []}, ensure_ascii=False),
            encoding="utf-8",
        )
        (self.tmp / "score.json").write_text(
            json.dumps(
                {
                    "items": [
                        {
                            "id": "same-id-card",
                            "source": "room",
                            "event_time": "2026-11-10 12:00:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "gift_id": "1320115721784332288",
                            "gift_name": "弦月回响",
                            "gift_count": 1,
                            "total_score": 1,
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        methods = {item["source_id"]: item["scoring_method"] for item in data["entries"]}
        self.assertEqual(methods["same-id-card"], "计分卡")

        (self.tmp / "authority.json").write_text(
            json.dumps(
                {
                    "gifts": [
                        {
                            "gift_id": "1320115721784332288",
                            "gift_name": "弦月回响",
                            "melee": 350.0,
                            "money": 350.0,
                        },
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        (self.tmp / "score.json").write_text(
            json.dumps(
                {
                    "items": [
                        {
                            "id": "same-id-chicken",
                            "source": "room",
                            "event_time": "2026-11-11 12:00:00",
                            "sender_name": "Alice",
                            "sender_id": "1001",
                            "gift_id": "1320115721784332288",
                            "gift_name": "弦月回响",
                            "gift_count": 1,
                            "total_score": 1,
                        }
                    ]
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        self.client.post("/api/redblue/sync/room-live", headers=self.headers)
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        methods = {item["source_id"]: item["scoring_method"] for item in data["entries"]}
        self.assertEqual(methods["same-id-chicken"], "鸡腿")

    def test_explicit_chicken_gift_name_is_supported(self):
        old = cfg.REDBLUE_CHICKEN_GIFT_NAMES
        cfg.REDBLUE_CHICKEN_GIFT_NAMES = "特别应援礼物"
        try:
            (self.tmp / "score.json").write_text(
                json.dumps(
                    {
                        "items": [
                            {
                                "id": "room-special",
                                "source": "room",
                                "event_time": "2026-12-02 12:00:00",
                                "sender_name": "Alice",
                                "sender_id": "1001",
                                "total_score": 3,
                                "gift_name": "特别应援礼物",
                                "gift_count": 1,
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self.client.post("/api/redblue/sync/room-live", headers=self.headers)
            data = self.client.get("/api/redblue/data", headers=self.headers).json()
            self.assertEqual(data["entries"][0]["scoring_method"], "鸡腿")
        finally:
            cfg.REDBLUE_CHICKEN_GIFT_NAMES = old

    def test_explicit_chicken_gift_id_is_supported(self):
        old = cfg.REDBLUE_CHICKEN_GIFT_IDS
        cfg.REDBLUE_CHICKEN_GIFT_IDS = "999888"
        try:
            (self.tmp / "score.json").write_text(
                json.dumps(
                    {
                        "items": [
                            {
                                "id": "room-by-id",
                                "source": "room",
                                "event_time": "2026-12-03 12:00:00",
                                "sender_name": "Alice",
                                "sender_id": "1001",
                                "total_score": 4,
                                "gift_id": "999888",
                                "gift_name": "特别应援",
                                "gift_count": 1,
                            }
                        ]
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            self.client.post("/api/redblue/sync/room-live", headers=self.headers)
            data = self.client.get("/api/redblue/data", headers=self.headers).json()
            self.assertEqual(data["entries"][0]["scoring_method"], "鸡腿")
        finally:
            cfg.REDBLUE_CHICKEN_GIFT_IDS = old

    def test_weidian_score_uses_amount_or_explicit_score(self):
        order = {"order_id": "O2", "item_id": "7879362063", "quantity": 1, "amount": "2598.75"}
        self.assertEqual(_weidian_order_score(order), 99.0)
        self.assertEqual(_weidian_order_score({**order, "score": 99}), 99.0)
        self.assertEqual(_weidian_order_score({**order, "amount": "26.25"}), 1.0)
        self.assertEqual(_weidian_order_score({"order_id": "O3", "quantity": 5}), 5.0)

    def test_entry_price_scopes_sale_to_association_and_external_to_duplicates(self):
        chicken = {
            "id": "p1",
            "source": "weidian",
            "score": 2,
            "scoring_method": "鸡腿",
            "weidian": {"amount": 52.5},
        }
        price = api._entry_price(chicken)
        self.assertEqual(price["sale_total"], 52.5)
        self.assertAlmostEqual(price["sale_avg"], 26.25)
        self.assertIsNone(price["external_total"])
        self.assertIsNone(price["external_avg"])

        card = {
            "id": "p2",
            "source": "weidian",
            "score": 18,
            "scoring_method": "计分卡",
            "weidian": {"amount": 288.0},
        }
        price = api._entry_price(card)
        self.assertEqual(price["sale_total"], 288.0)
        self.assertEqual(price["sale_avg"], 16.0)
        self.assertIsNone(price["external_total"])

        duplicate_chicken = {
            "id": "p3",
            "source": "room",
            "score": 10,
            "scoring_method": "鸡腿",
            "duplicate": True,
        }
        price = api._entry_price(duplicate_chicken)
        self.assertIsNone(price["sale_total"])
        self.assertAlmostEqual(price["external_total"], 284.17, places=2)
        self.assertAlmostEqual(price["external_avg"], 28.4167, places=4)

        ordinary_gift = {
            "id": "p4",
            "source": "room",
            "score": 10,
            "scoring_method": "鸡腿",
            "duplicate": False,
        }
        price = api._entry_price(ordinary_gift)
        self.assertIsNone(price["sale_total"])
        self.assertIsNone(price["external_total"])

    def test_auto_settles_shipped_weidian_from_existing_remainder(self):
        doc = {
            "entries": [
                {
                    "id": "owner",
                    "source": "room",
                    "score": 10,
                    "scoring_method": "鸡腿",
                    "source_time": "2026-11-15 14:55:18",
                    "duplicate": True,
                    "settled": True,
                    "proxy_settlement": {
                        "method": "鸡腿",
                        "covered": [],
                        "covered_score": 0.0,
                        "remainder": 118.0,
                    },
                },
                {
                    "id": "new-order",
                    "source": "weidian",
                    "score": 3,
                    "scoring_method": "鸡腿",
                    "source_time": "2026-11-17 18:58:43",
                    "status": "shipped",
                    "settled": False,
                },
            ],
            "association_settlement": {
                "remainder": {"鸡腿": 118.0},
                "owner": {"鸡腿": "owner"},
            },
        }
        covered = api._auto_settle_association_remainder(doc, "鸡腿")
        self.assertEqual([item["entry_id"] for item in covered], ["new-order"])
        entry = next(item for item in doc["entries"] if item["id"] == "new-order")
        self.assertTrue(entry["settled"])
        self.assertEqual(entry["status"], "settled")
        self.assertEqual(entry["settled_by_duplicates"], ["owner"])
        owner = next(item for item in doc["entries"] if item["id"] == "owner")
        self.assertEqual(owner["proxy_settlement"]["remainder"], 115.0)
        self.assertEqual(owner["proxy_settlement"]["covered_score"], 3.0)
        self.assertEqual(doc["association_settlement"]["remainder"]["鸡腿"], 115.0)

    def test_auto_settles_paid_manual_association_from_existing_remainder(self):
        doc = {
            "entries": [
                {
                    "id": "owner",
                    "source": "room",
                    "score": 10,
                    "scoring_method": "鸡腿",
                    "source_time": "2026-11-15 14:55:18",
                    "duplicate": True,
                    "settled": True,
                    "proxy_settlement": {
                        "method": "鸡腿",
                        "covered": [],
                        "covered_score": 0.0,
                        "remainder": 10.0,
                    },
                },
                {
                    "id": "manual",
                    "source": "association_manual",
                    "score": 4,
                    "scoring_method": "鸡腿",
                    "source_time": "2026-11-18 09:00:00",
                    "status": "paid",
                    "settled": False,
                },
            ],
            "association_settlement": {
                "remainder": {"鸡腿": 10.0},
                "owner": {"鸡腿": "owner"},
            },
        }
        covered = api._auto_settle_association_remainder(doc, "鸡腿")
        self.assertEqual([item["entry_id"] for item in covered], ["manual"])
        entry = next(item for item in doc["entries"] if item["id"] == "manual")
        self.assertTrue(entry["settled"])
        self.assertEqual(entry["status"], "settled")
        owner = next(item for item in doc["entries"] if item["id"] == "owner")
        self.assertEqual(owner["proxy_settlement"]["remainder"], 6.0)
        self.assertEqual(doc["association_settlement"]["remainder"]["鸡腿"], 6.0)

    def test_facet_counts_exclude_own_filter(self):
        entries = [
            {"id": "r1", "source": "room", "score": 1, "scoring_method": "计分卡", "source_time": "2026-11-01 10:00:00"},
            {"id": "r2", "source": "room", "score": 1, "scoring_method": "鸡腿", "source_time": "2026-11-01 10:01:00"},
            {"id": "w1", "source": "weidian", "score": 5, "scoring_method": "鸡腿", "source_time": "2026-11-01 10:02:00", "weidian": {"order_id": "OVR", "amount": 131.25}},
            {"id": "w2", "source": "weidian", "score": 6, "scoring_method": "计分卡", "source_time": "2026-11-01 10:03:00", "weidian": {"order_id": "CARD", "amount": 96.0}},
        ]
        counts = api._facet_counts(
            entries,
            source="weidian|计分卡",
            method_filter="all",
            price_filter=0.0,
            status_filter="all",
            keyword="",
            date_from="",
            date_to="",
            time_from="",
            time_to="",
            include_duplicate=True,
            scores=None,
            aliases=(),
        )
        self.assertEqual(counts["source"]["all"], 4)
        self.assertEqual(counts["source"]["weidian|计分卡"], 1)
        self.assertEqual(counts["method"]["计分卡"], 1)
        self.assertEqual(counts["price"]["16"], 1)

    def test_filter_by_source_category_method_and_price(self):
        entries = [
            {"id": "f1", "source": "room", "score": 1, "scoring_method": "计分卡", "source_time": "2026-11-01 10:00:00"},
            {"id": "f2", "source": "room", "score": 1, "scoring_method": "鸡腿", "source_time": "2026-11-01 10:01:00"},
            {"id": "f3", "source": "weidian", "score": 5, "scoring_method": "鸡腿", "source_time": "2026-11-01 10:02:00", "weidian": {"order_id": "OVR", "amount": 131.25}},
            {"id": "f4", "source": "weidian", "score": 6, "scoring_method": "计分卡", "source_time": "2026-11-01 10:03:00", "weidian": {"order_id": "CARD", "amount": 96.0}},
        ]
        room_leg = api._filter_entries(entries, source="room|鸡腿")
        self.assertEqual([item["id"] for item in room_leg], ["f2"])
        card = api._filter_entries(entries, method_filter="计分卡")
        self.assertEqual([item["id"] for item in card], ["f1", "f4"])
        price = api._filter_entries(entries, price_filter=20.0)
        self.assertEqual([item["id"] for item in price], ["f3"])
        weidian_card = api._filter_entries(entries, source="weidian|计分卡")
        self.assertEqual([item["id"] for item in weidian_card], ["f4"])

    def test_finance_summary(self):
        data = self.client.get("/api/redblue/finance", headers=self.headers).json()
        self.assertEqual(data["stage"], "测试阶段")
        self.assertEqual(data["summary"]["known_income"], 100.0)
        self.assertEqual(data["summary"]["subsidy_total"], 10.0)
        self.assertEqual(data["summary"]["expense_total"], 60.0)
        self.assertEqual(data["summary"]["balance"], 50.0)
        self.assertFalse(data["summary"]["subsidy_pending"])
        self.assertEqual(data["subsidies"][0]["date"], "2026-11-10")

    def test_manual_association_chicken_is_priced_at_28_per_point(self):
        entry = {
            "id": "m1",
            "source": "association_manual",
            "score": 100,
            "scoring_method": "鸡腿",
            "weidian": {"amount": 0.0},
        }
        price = api._entry_price(entry)
        self.assertEqual(price["sale_total"], 2800.0)
        self.assertEqual(price["sale_avg"], 28.0)
        entry["score"] = 48
        entry["weidian"]["amount"] = 1344.0
        price = api._entry_price(entry)
        self.assertEqual(price["sale_total"], 1344.0)
        self.assertEqual(price["sale_avg"], 28.0)

    def test_sale_override_uses_actual_refunded_amount(self):
        entry = {
            "id": "s1",
            "source": "weidian",
            "score": 5,
            "scoring_method": "鸡腿",
            "weidian": {"order_id": "OVR", "amount": 131.25},
        }
        price = api._entry_price(entry)
        self.assertEqual(price["sale_total"], 100.0)
        self.assertEqual(price["sale_avg"], 20.0)
        self.assertIn("退差31.25", price["sale_note"])

    def test_weidian_scoring_method_defaults_by_item(self):
        self.assertEqual(
            api._weidian_scoring_method(
                {
                    "item_id": "7898427979",
                    "item_name": "【陈嘉仪·红蓝歌会】红蓝1分弦月回响礼物（第一阶段）",
                }
            ),
            "计分卡",
        )
        self.assertEqual(
            api._weidian_scoring_method(
                {
                    "item_id": "7919515796",
                    "item_name": "【陈嘉仪·红蓝歌会】红蓝1分弦月回响礼物",
                }
            ),
            "计分卡",
        )
        self.assertEqual(
            api._weidian_scoring_method(
                {"item_name": "【陈嘉仪·红蓝歌会】红蓝1分弦月回响礼物（第一阶段）"}
            ),
            "计分卡",
        )
        self.assertEqual(
            api._weidian_scoring_method(
                {"item_id": "7879362063", "item_name": "【陈嘉仪·红蓝歌会】红蓝1分鸡腿礼物"}
            ),
            "鸡腿",
        )
        self.assertEqual(
            api._weidian_scoring_method({"item_name": "其他商品", "scoring_method": "计分卡"}),
            "计分卡",
        )

    def test_weidian_score_change_is_detected(self):
        doc = {
            "entries": [
                {
                    "source": "weidian",
                    "source_id": "O2",
                    "score": 1.0,
                    "settled": False,
                    "weidian": {
                        "order_id": "O2",
                        "item_id": "7879362063",
                        "item_name": "红蓝鸡腿",
                        "status": "待发货",
                        "buyer_name": "Alice",
                        "buyer_note": "",
                        "seller_note": "",
                        "quantity": 1,
                    },
                }
            ]
        }
        order = {
            "order_id": "O2",
            "item_id": "7879362063",
            "item_name": "红蓝鸡腿",
            "status": "待发货",
            "buyer_name": "Alice",
            "buyer_note": "",
            "seller_note": "",
            "quantity": 1,
            "amount": "2598.75",
            "shipped": False,
        }
        self.assertTrue(_weidian_changed(doc, [order]))
        doc["entries"][0]["score"] = 99.0
        self.assertFalse(_weidian_changed(doc, [order]))

    def test_weidian_item_name_change_is_detected(self):
        doc = {
            "entries": [
                {
                    "source": "weidian",
                    "source_id": "O1",
                    "score": 2.0,
                    "settled": False,
                    "weidian": {
                        "order_id": "O1",
                        "item_id": "7879362063",
                        "item_name": "旧商品名",
                        "status": "待发货",
                        "buyer_name": "Alice",
                        "buyer_note": "",
                        "seller_note": "",
                        "quantity": 2,
                    },
                }
            ]
        }
        order = {
            "order_id": "O1",
            "item_id": "7879362063",
            "item_name": "新商品名",
            "status": "待发货",
            "buyer_name": "Alice",
            "buyer_note": "",
            "seller_note": "",
            "quantity": 2,
            "shipped": False,
        }
        self.assertTrue(_weidian_changed(doc, [order]))
        doc["entries"][0]["weidian"]["item_name"] = "新商品名"
        self.assertFalse(_weidian_changed(doc, [order]))

    def test_weidian_sku_title_change_is_detected(self):
        doc = {
            "entries": [
                {
                    "source": "weidian",
                    "source_id": "O4",
                    "score": 1.0,
                    "settled": False,
                    "weidian": {
                        "order_id": "O4",
                        "item_id": "7879362063",
                        "item_name": "红蓝鸡腿",
                        "sku_title": "1份",
                        "quantity": 1,
                        "status": "待发货",
                        "buyer_name": "Alice",
                        "buyer_note": "",
                        "seller_note": "",
                    },
                }
            ]
        }
        order = {
            "order_id": "O4",
            "item_id": "7879362063",
            "item_name": "红蓝鸡腿",
            "sku_title": "99份",
            "quantity": 1,
            "status": "待发货",
            "buyer_name": "Alice",
            "buyer_note": "",
            "seller_note": "",
            "shipped": False,
        }
        self.assertTrue(_weidian_changed(doc, [order]))
        doc["entries"][0]["weidian"]["sku_title"] = "99份"
        self.assertFalse(_weidian_changed(doc, [order]))

    def test_duplicate_is_excluded_from_summary(self):
        cfg.REDBLUE_SCORE_DATA_PATH = str(self.tmp / "missing.json")
        entry = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 4},
        ).json()["result"]
        self.client.post(
            f"/api/redblue/entries/{entry['id']}/duplicate",
            headers=self.headers,
            json={"duplicate": True},
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        self.assertEqual(data["summary"]["entry_count"], 0)
        self.assertEqual(data["summary"]["duplicate_count"], 1)

    def test_fan_summary_keeps_scoring_name_alias(self):
        self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "AliceOld", "raw_id": "1001", "score": 2},
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        fan = next(item for item in data["fan_summary"] if item["fan_name"] == "Alice")
        self.assertIn("AliceOld", fan["score_names"])
        self.assertEqual(fan["score_name"], "AliceOld")

    def test_fan_summary_ties_follow_reached_time(self):
        fans = api._fan_summary(
            [
                {
                    "fan_id": "1",
                    "fan_name": "Later",
                    "score": 1,
                    "settled": True,
                    "source_time": "2026-10-24 09:00:00",
                },
                {
                    "fan_id": "1",
                    "fan_name": "Later",
                    "score": 1,
                    "settled": True,
                    "source_time": "2026-10-24 12:00:00",
                },
                {
                    "fan_id": "2",
                    "fan_name": "Earlier",
                    "score": 2,
                    "settled": True,
                    "source_time": "2026-10-24 10:00:00",
                },
            ]
        )
        self.assertEqual([fan["fan_name"] for fan in fans], ["Earlier", "Later"])
        self.assertEqual(fans[0]["reached_at"], "2026-10-24 10:00:00")
        self.assertEqual(fans[1]["reached_at"], "2026-10-24 12:00:00")

    def test_business_done_toggle(self):
        entry = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 1},
        ).json()["result"]
        patched = self.client.patch(
            f"/api/redblue/entries/{entry['id']}",
            headers=self.headers,
            json={"business_done": True},
        ).json()["result"]
        self.assertTrue(patched["business_done"])
        self.assertTrue(patched["business_done_at"])
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        row = next(item for item in data["entries"] if item["id"] == entry["id"])
        self.assertTrue(row["business_done"])

    def test_business_options_use_score_prefix_from_chart(self):
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        options = data["business_options"]
        values = {item["value"] for item in options}
        self.assertIn("1-方言盲盒", values)
        self.assertIn("6-点唱整首", values)
        self.assertIn("9-答案之书", values)
        self.assertIn("99-跳公演", values)
        self.assertEqual(len(values), len(options))
        card = next(item for item in options if item["value"] == "1-方言盲盒")
        self.assertEqual(card["score"], 1)
        self.assertEqual(card["name"], "方言盲盒")

    def test_selected_business_is_saved_and_validated(self):
        entry = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 6, "selected_business": "6-点唱整首"},
        ).json()["result"]
        self.assertEqual(entry["selected_business"], "6-点唱整首")
        patched = self.client.patch(
            f"/api/redblue/entries/{entry['id']}",
            headers=self.headers,
            json={"selected_business": "9-歌词卡"},
        ).json()["result"]
        self.assertEqual(patched["selected_business"], "9-歌词卡")
        cleared = self.client.patch(
            f"/api/redblue/entries/{entry['id']}",
            headers=self.headers,
            json={"selected_business": "不存在-业务"},
        ).json()["result"]
        self.assertEqual(cleared["selected_business"], "")
        bonus = self.client.patch(
            f"/api/redblue/entries/{entry['id']}",
            headers=self.headers,
            json={"selected_business_bonus": "9-答案之书"},
        ).json()["result"]
        self.assertEqual(bonus["selected_business_bonus"], "9-答案之书")
        bad_bonus = self.client.patch(
            f"/api/redblue/entries/{entry['id']}",
            headers=self.headers,
            json={"selected_business_bonus": "6-点唱整首"},
        ).json()["result"]
        self.assertEqual(bad_bonus["selected_business_bonus"], "")
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        row = next(item for item in data["entries"] if item["id"] == entry["id"])
        self.assertEqual(row["selected_business"], "")
        self.assertEqual(row["selected_business_bonus"], "")

    def test_export_business_text_uses_names_only(self):
        self.assertEqual(_business_text({"selected_business": "6-ID 合影"}), "ID 合影")
        self.assertEqual(
            _business_text(
                {
                    "selected_business": "6-ID 合影",
                    "selected_business_bonus": "18-点唱整首",
                }
            ),
            "ID 合影+点唱整首",
        )
        self.assertEqual(
            _business_text(
                {
                    "selected_business": "9-答案之书",
                    "selected_business_bonus": "9-答案之书",
                }
            ),
            "答案之书",
        )
        self.assertEqual(_business_text({}), "")
        self.assertEqual(
            _business_text({"business_allocations": [{"entry_id": "e1", "score": 5}]}),
            "—",
        )
        self.assertEqual(
            _business_text(
                {
                    "business_display_labels": ["点唱整首", "查水表"],
                    "business_allocations": [{"entry_id": "e2", "score": 6}],
                }
            ),
            "点唱整首+查水表",
        )

    def test_export_business_note_uses_redemption_remark(self):
        self.assertEqual(
            _business_note({"business_display_notes": ["刘瑞琦的《两三句》"]}),
            "刘瑞琦的《两三句》",
        )
        self.assertEqual(
            _business_note({"business_display_notes": ["要点 A", "要点 A", "要点 B"]}),
            "要点 A；要点 B",
        )
        self.assertEqual(
            _business_note({"business_display_notes": [" 第一行\n第二行 "]}),
            "第一行 第二行",
        )
        self.assertEqual(
            _business_note({"duplicate": True, "business_display_notes": ["备注"]}),
            "",
        )
        self.assertEqual(_business_note({}), "")

    def test_export_duplicate_entry_uses_scoring_name_and_dash(self):
        self.assertEqual(
            _entry_name(
                {
                    "fan_name": "DZ封心锁爱版",
                    "raw_name": "花甲鱼粉",
                    "duplicate": True,
                }
            ),
            "花甲鱼粉",
        )
        self.assertEqual(
            _entry_name({"fan_name": "DZ封心锁爱版", "raw_name": "花甲鱼粉"}),
            "DZ封心锁爱版",
        )
        self.assertEqual(
            _entry_name({"duplicate": True, "fan_name": "当前昵称"}),
            "当前昵称",
        )
        self.assertEqual(
            _business_text(
                {
                    "duplicate": True,
                    "business_display_labels": ["点唱整首"],
                    "selected_business": "6-ID 合影",
                }
            ),
            "—",
        )

    def test_stale_cookie_is_login_expired_not_wrong_password(self):
        for _ in range(12):
            response = self.client.get(
                "/api/redblue/data",
                headers={"Cookie": "redblue_ledger_auth=stale"},
            )
            self.assertEqual(response.status_code, 401)

    def test_wrong_password_header_still_counts_as_failure(self):
        response = self.client.get(
            "/api/redblue/data", headers={"X-Redblue-Password": "wrong"}
        )
        self.assertEqual(response.status_code, 403)

    def test_two_image_exports(self):
        import io

        from PIL import Image

        self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 1},
        )
        images = {}
        for name in ("summary", "entries"):
            response = self.client.get(f"/api/redblue/export/{name}.png", headers=self.headers)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "image/png")
            self.assertTrue(response.content.startswith(b"\x89PNG"))
            images[name] = Image.open(io.BytesIO(response.content))
        self.assertLess(images["summary"].size[0], 1000)
        self.assertGreater(images["summary"].size[0], 500)
        self.assertEqual(images["entries"].size[0], 820)

    def test_entries_export_with_price_and_subsidy_modes(self):
        import io

        from PIL import Image

        from website import redblue_export

        self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 6, "source": "association_manual"},
        )
        real = redblue_export.render_entries_png
        with mock.patch.object(redblue_export, "render_entries_png", wraps=real) as render:
            response = self.client.get(
                "/api/redblue/export/entries.png?with_price=true", headers=self.headers
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "image/png")
        self.assertIs(render.call_args.kwargs.get("show_price"), True)
        self.assertIs(render.call_args.kwargs.get("show_subsidy"), False)
        image = Image.open(io.BytesIO(response.content))
        self.assertGreaterEqual(image.size[0], 820)

        with mock.patch.object(redblue_export, "render_entries_png", wraps=real) as render:
            combined = self.client.get(
                "/api/redblue/export/entries.png?with_price=true&with_subsidy=true",
                headers=self.headers,
            )
        self.assertEqual(combined.status_code, 200)
        kwargs = render.call_args.kwargs
        self.assertIs(kwargs.get("show_price"), True)
        self.assertIs(kwargs.get("show_subsidy"), True)
        self.assertEqual(kwargs["subsidies"][0]["date"], "2026-11-10")
        self.assertGreater(
            Image.open(io.BytesIO(combined.content)).size[1],
            image.size[1],
        )

        # 两个选项都不选时仍走原版式和缓存键。
        with mock.patch.object(redblue_export, "render_entries_png", wraps=real) as render:
            plain = self.client.get("/api/redblue/export/entries.png", headers=self.headers)
        self.assertEqual(plain.status_code, 200)
        self.assertIs(render.call_args.kwargs.get("show_price"), False)
        self.assertIs(render.call_args.kwargs.get("show_subsidy"), False)

    def test_entries_export_hides_duplicate_filter_note(self):
        from website import redblue_export

        self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 1},
        )
        real = redblue_export.render_entries_png
        with mock.patch.object(redblue_export, "render_entries_png", wraps=real) as render:
            response = self.client.get(
                "/api/redblue/export/entries.png?include_duplicate=false",
                headers=self.headers,
            )
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("不含重复", render.call_args.kwargs.get("filter_text", ""))

        # 按昵称汇总仍保留“不含重复”提示。
        real_summary = redblue_export.render_summary_png
        with mock.patch.object(redblue_export, "render_summary_png", wraps=real_summary) as render:
            summary = self.client.get(
                "/api/redblue/export/summary.png?include_duplicate=false",
                headers=self.headers,
            )
        self.assertEqual(summary.status_code, 200)
        self.assertIn("不含重复", render.call_args.kwargs.get("filter_text", ""))

    def test_entries_export_is_cached_per_revision(self):
        from website import redblue_export

        self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Alice", "score": 1},
        )
        real = redblue_export.render_entries_png
        with mock.patch.object(redblue_export, "render_entries_png", wraps=real) as render:
            first = self.client.get("/api/redblue/export/entries.png", headers=self.headers)
            second = self.client.get("/api/redblue/export/entries.png", headers=self.headers)
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.content, first.content)
        self.assertEqual(render.call_count, 1)

        # 台账变化后 revision 改变，缓存自动失效。
        self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Bob", "score": 2},
        )
        with mock.patch.object(redblue_export, "render_entries_png", wraps=real) as render:
            third = self.client.get("/api/redblue/export/entries.png", headers=self.headers)
        self.assertEqual(third.status_code, 200)
        self.assertEqual(render.call_count, 1)

        # 不同筛选条件走各自的缓存键。
        with mock.patch.object(redblue_export, "render_entries_png", wraps=real) as render:
            filtered = self.client.get(
                "/api/redblue/export/entries.png?keyword=Alice", headers=self.headers
            )
        self.assertEqual(filtered.status_code, 200)
        self.assertEqual(render.call_count, 1)

    def test_entries_export_expands_for_full_business_name(self):
        import io

        from PIL import Image

        entry = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={
                "raw_name": "Alice",
                "score": 18,
                "selected_business": "18-换口袋头像或背景两天",
            },
        ).json()["result"]
        self.client.patch(
            f"/api/redblue/entries/{entry['id']}",
            headers=self.headers,
            json={"selected_business_bonus": "48-公演 MC 指定动作"},
        )
        response = self.client.get("/api/redblue/export/entries.png", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        image = Image.open(io.BytesIO(response.content))
        self.assertGreater(image.size[0], 820)

    def test_entries_export_expands_for_full_fan_name(self):
        import io

        from PIL import Image

        self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "很长很长很长很长很长很长很长的粉丝昵称", "score": 1},
        )
        response = self.client.get("/api/redblue/export/entries.png", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        image = Image.open(io.BytesIO(response.content))
        self.assertGreater(image.size[0], 820)

    def test_ai_job_is_queued_and_apply_validates_identity(self):
        entry = self.client.post(
            "/api/redblue/entries",
            headers=self.headers,
            json={"raw_name": "Nobody", "score": 1},
        ).json()["result"]
        job = self.client.post("/api/redblue/ai/jobs", headers=self.headers, json={}).json()
        self.assertEqual(job["count"], 1)
        pending = self.tmp / "ai" / "pending" / f"{job['job_id']}.json"
        self.assertTrue(pending.exists())
        # Simulate a worker result and apply it.
        results = self.tmp / "ai" / "results"
        results.mkdir(parents=True, exist_ok=True)
        (results / f"{job['job_id']}.json").write_text(
            json.dumps(
                {
                    "status": "done",
                    "backend": "codex",
                    "suggestions": [
                        {
                            "entry_id": entry["id"],
                            "fan_id": "1002",
                            "fan_name": "Bob",
                            "confidence": 0.9,
                            "reason": "test",
                        }
                    ],
                }
            ),
            encoding="utf-8",
        )
        applied = self.client.post(
            f"/api/redblue/ai/jobs/{job['job_id']}/apply",
            headers=self.headers,
        ).json()["result"]
        self.assertEqual(applied, {"applied": 1, "skipped": 0})

    def test_weidian_sync_status_is_exposed(self):
        (self.tmp / "weidian_sync_state.json").write_text(
            json.dumps(
                {
                    "version": 1,
                    "status": "ok",
                    "last_success_at": "2026-11-08 18:00:00",
                    "last_attempt_at": "2026-11-08 18:00:00",
                    "generated_at": "2026-11-08 17:59:00",
                    "orders_count": 28,
                }
            ),
            encoding="utf-8",
        )
        data = self.client.get("/api/redblue/data", headers=self.headers).json()
        self.assertEqual(data["weidian_sync"]["status"], "ok")
        self.assertEqual(data["weidian_sync"]["last_success_at"], "2026-11-08 18:00:00")
        self.assertEqual(data["weidian_sync"]["orders_count"], 28)

    def test_run_weidian_sync_once_applies_orders(self):
        (self.tmp / "weidian.json").write_text(
            json.dumps(
                {
                    "generated_at": "2026-11-08 18:30:00",
                    "orders": [
                        {
                            "order_id": "O2",
                            "item_id": "7879362063",
                            "item_name": "红蓝鸡腿",
                            "add_time": "2026-11-08 18:00:00",
                            "status": "待发货",
                            "buyer_name": "Carol",
                            "buyer_note": "",
                            "seller_note": "",
                            "quantity": 3,
                            "score": 3.0,
                            "amount": "78.75",
                            "shipped": False,
                            "shipped_at": "",
                        }
                    ],
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
        with mock.patch.object(api, "_write_job", return_value="a" * 32), mock.patch.object(
            api, "_read_job_result", return_value={"status": "done"}
        ):
            result = api.run_weidian_sync_once(force=True)

        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["created"], 1)
        ledger = json.loads((self.tmp / "ledger.json").read_text(encoding="utf-8"))
        entries = [entry for entry in ledger.get("entries") or [] if entry.get("source") == "weidian"]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["source_id"], "O2")
        state = json.loads((self.tmp / "weidian_sync_state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["status"], "ok")
        self.assertEqual(state["orders_count"], 1)

    def test_score_filter_is_multi_select_and_exposes_options(self):
        for name, value in (("Low", 1), ("Mid", 3), ("High", 6)):
            self.client.post(
                "/api/redblue/entries",
                headers=self.headers,
                json={"raw_name": name, "score": value},
            )
        response = self.client.get("/api/redblue/data?scores=3,6", headers=self.headers)
        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual({entry["score"] for entry in payload["entries"]}, {3.0, 6.0})
        self.assertEqual(payload["score_options"], [1.0, 3.0, 6.0])
        self.assertEqual(payload["filters"]["scores"], [3.0, 6.0])

        single = self.client.get("/api/redblue/data?scores=3", headers=self.headers).json()
        self.assertEqual({entry["score"] for entry in single["entries"]}, {3.0})

    def test_public_detail_hides_internal_ssh_errors(self):
        internal = "ssh: connect to host 124.222.72.203 port 22: Connection timed out"
        self.assertEqual(api._public_detail(internal, "服务暂时不可用"), "服务暂时不可用")
        self.assertEqual(api._public_detail("请选择要发货的微店条目", "兜底"), "请选择要发货的微店条目")

    def test_pending_weidian_sync_job_is_reused_only_for_same_output(self):
        pending = self.tmp / "wd" / "pending"
        pending.mkdir(parents=True)
        matching = "a" * 32
        other = "b" * 32
        (pending / f"{matching}.json").write_text(
            json.dumps({"type": "sync", "output_path": cfg.REDBLUE_WEIDIAN_ORDERS_PATH}),
            encoding="utf-8",
        )
        (pending / f"{other}.json").write_text(
            json.dumps({"type": "sync", "output_path": str(self.tmp / "other.json")}),
            encoding="utf-8",
        )
        self.assertEqual(api._pending_weidian_sync_job(), matching)

    def test_non_primary_weidian_sync_job_forwards_to_tencent(self):
        cfg.SHARED_STATE_SYNC_ENABLED = True
        cfg.SHARED_STATE_IS_PRIMARY = False
        calls = []

        def fake_peer(command, payload):
            calls.append((command, payload))
            return {"ok": True, "job_id": "b" * 32}

        with mock.patch.object(api, "peer_command", side_effect=fake_peer):
            job = api.create_weidian_sync_job()

        self.assertEqual(job["job_id"], "b" * 32)
        self.assertEqual(calls[0][0], "weidian-admin")
        self.assertEqual(calls[0][1]["action"], "job-submit")
        self.assertEqual(calls[0][1]["payload"]["type"], "sync")
        self.assertEqual(calls[0][1]["payload"]["item_ids"], list(cfg.REDBLUE_WEIDIAN_ITEM_IDS))


if __name__ == "__main__":
    unittest.main()
