from __future__ import annotations

import unittest
from unittest import mock

from fastapi import FastAPI
from fastapi.testclient import TestClient

from website import annual_report_api as api
from website import rate_limiter

REPORT_CONTENT = {
    "firstFollow": 1,
    "nickname": "xxgg2333",
    "starName": "陈嘉仪",
    "registerDate": "2026.03.23",
    "registerDays": 254,
    "imSpeakNum": 1465,
    "barragePayNum": 0,
    "idolAnswerNum": 724,
    "idolAnswerReplyNum": 603,
    "idolAnswerRate": 83.29,
    "idolAnswerWaitTime": 3682.29,
    "idolAnswerFastestTime": 0.76,
    "idolAnswerYearFirstDate": "2026.04.07",
    "idolAnswerMaxMoney": 5000,
    "yearSpendMoney": "326447",
    "monthSpendMax": "2026.05",
    "monthSpendMoney": 75480,
    "singleSpendMax": 19999,
    "singleSpendMaxDate": "2026.04.27",
    "singleSpendMaxScene": "送礼",
    "zxVoteNum": 2335.7,
    "followDays": 276,
    "firstImSpeakDate": "2026.03.23",
    "interactTotalNum": "3375",
    "relationship": "自由任意门",
    "relationshipImg": "https://source.48.cn/backstage/2026/1215/tnjv1t982ny26qc45w6srj9.png",
    "fanPersonality": "长情同行",
    "internalOnlyField": "secret",
}


def make_client() -> TestClient:
    app = FastAPI()
    app.include_router(api.router)
    return TestClient(app)


class AnnualReportApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.patches = [
            mock.patch.object(api.cfg, "ANNUAL_REPORT_PASSWORD", "test-password"),
            mock.patch.object(api.cfg, "SECURE_COOKIES", False),
            mock.patch.object(api.cfg, "SHARED_STATE_SYNC_ENABLED", False),
            mock.patch.object(api.cfg, "SHARED_STATE_IS_PRIMARY", True),
            mock.patch.object(api.cfg, "ANNUAL_REPORT_CACHE_SECONDS", 300),
            mock.patch.object(api.cfg, "ANNUAL_REPORT_STARS_CACHE_SECONDS", 3600),
        ]
        for patcher in self.patches:
            patcher.start()
            self.addCleanup(patcher.stop)
        self.client = make_client()
        rate_limiter.annual_report_query_limiter._records.clear()
        rate_limiter.annual_report_user_suggest_limiter._records.clear()
        rate_limiter._password_login_limiters.clear()
        api._view_cache.clear()
        api._stars_cache["at"] = 0.0
        api._stars_cache["stars"] = []

    def login(self) -> None:
        response = self.client.post("/api/annual-report/login", json={"password": "test-password"})
        self.assertEqual(response.status_code, 200, response.text)

    def test_login_cookie_protects_verify_and_logout(self) -> None:
        self.assertEqual(self.client.get("/api/annual-report/verify").status_code, 401)
        bad = self.client.post("/api/annual-report/login", json={"password": "wrong"})
        self.assertEqual(bad.status_code, 403)
        self.assertEqual(bad.json()["detail"], "密码错误")
        self.login()
        verified = self.client.get("/api/annual-report/verify")
        self.assertEqual(verified.status_code, 200)
        self.assertEqual(verified.json(), {"verified": True})
        self.assertEqual(verified.headers.get("cache-control"), "private, no-store")

        logout = self.client.post("/api/annual-report/logout")
        self.assertEqual(logout.status_code, 200)
        self.assertEqual(self.client.get("/api/annual-report/verify").status_code, 401)

    def test_api_disabled_without_password(self) -> None:
        with mock.patch.object(api.cfg, "ANNUAL_REPORT_PASSWORD", ""):
            response = self.client.get(
                "/api/annual-report/view",
                params={"report_user_id": "172884074", "star_id": "161808449"},
            )
        self.assertEqual(response.status_code, 403)
        self.assertEqual(response.json()["detail"], "年度关系报告查询页未启用")

    def test_user_suggestions_come_from_identity_library(self) -> None:
        self.login()
        users = [
            {
                "fan_id": "172884074",
                "latest_name": "xxgg2333",
                "matched_by": "name",
                "matched_name": "旧昵称",
            }
        ]
        with (
            mock.patch.object(
                api.identity_index,
                "redblue_index",
                return_value={"generated_at": "2026-12-23 09:05:22"},
            ),
            mock.patch.object(
                api.identity_index, "search_users", return_value=users
            ) as search,
        ):
            response = self.client.get(
                "/api/annual-report/users", params={"q": "xxg", "limit": 8}
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "ok": True,
                "available": True,
                "generated_at": "2026-12-23 09:05:22",
                "users": users,
            },
        )
        search.assert_called_once_with("xxg", limit=8)
        self.assertEqual(response.headers.get("cache-control"), "private, no-store")

    def test_stars_are_publicly_shaped_and_cached(self) -> None:
        self.login()
        upstream = {
            "ok": True,
            "stars": [
                {
                    "starId": "161808449",
                    "starName": "陈嘉仪",
                    "starAvatar": "https://www.snh48.com/images/member/zp_10344.jpg",
                },
                {"starId": "bad", "starName": "坏数据"},
                {"starId": "614756", "starName": "林舒晴", "starAvatar": "javascript:alert(1)"},
            ],
        }
        with mock.patch.object(api, "_call_upstream", return_value=upstream) as call:
            first = self.client.get("/api/annual-report/stars")
            second = self.client.get("/api/annual-report/stars")
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(call.call_count, 1)
        self.assertEqual(
            first.json(),
            {
                "ok": True,
                "stars": [
                    {
                        "starId": "161808449",
                        "starName": "陈嘉仪",
                        "starAvatar": "https://www.snh48.com/images/member/zp_10344.jpg",
                    },
                    {"starId": "614756", "starName": "林舒晴", "starAvatar": ""},
                ],
            },
        )

    def test_view_report_returns_allowlisted_data_and_uses_cache(self) -> None:
        self.login()
        upstream = {
            "ok": True,
            "found": True,
            "report": REPORT_CONTENT,
            "shareUrl": "ignored",
        }
        with mock.patch.object(api, "_call_upstream", return_value=upstream) as call:
            first = self.client.get(
                "/api/annual-report/view",
                params={"report_user_id": "172884074", "star_id": "161808449"},
            )
            second = self.client.get(
                "/api/annual-report/view",
                params={"report_user_id": "172884074", "star_id": "161808449"},
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 200)
        self.assertEqual(call.call_count, 1)
        body = first.json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["found"])
        self.assertEqual(body["report"]["nickname"], "xxgg2333")
        self.assertEqual(body["report"]["relationship"], "自由任意门")
        self.assertEqual(
            body["report"]["relationshipImg"],
            "https://source.48.cn/backstage/2026/1215/tnjv1t982ny26qc45w6srj9.png",
        )
        self.assertNotIn("internalOnlyField", body["report"])
        self.assertEqual(
            body["shareUrl"],
            "https://h5.48.cn/2026apppage/christmas/report.html"
            "?starId=161808449&reportUserId=172884074",
        )
        self.assertEqual(
            call.call_args.args,
            ("view", {"reportUserId": "172884074", "starId": "161808449"}),
        )

    def test_view_report_unshared_returns_message(self) -> None:
        self.login()
        upstream = {
            "ok": True,
            "found": False,
            "message": "年度报告尚未分享，不可查看！",
        }
        with mock.patch.object(api, "_call_upstream", return_value=upstream):
            response = self.client.get(
                "/api/annual-report/view",
                params={"report_user_id": "172884074", "star_id": "101"},
            )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {"ok": True, "found": False, "message": "年度报告尚未分享，不可查看！"},
        )

    def test_view_report_validates_ids_and_upstream_error(self) -> None:
        self.login()
        bad_user = self.client.get(
            "/api/annual-report/view",
            params={"report_user_id": "abc", "star_id": "161808449"},
        )
        self.assertEqual(bad_user.status_code, 422)
        self.assertEqual(bad_user.json()["detail"], "请输入有效的用户口袋号")
        bad_star = self.client.get(
            "/api/annual-report/view",
            params={"report_user_id": "172884074", "star_id": "abc"},
        )
        self.assertEqual(bad_star.status_code, 422)
        self.assertEqual(bad_star.json()["detail"], "请选择有效的小偶像")
        with mock.patch.object(api, "_call_upstream", side_effect=api.UpstreamUnavailable("down")):
            failed = self.client.get(
                "/api/annual-report/view",
                params={"report_user_id": "172884074", "star_id": "161808449"},
            )
        self.assertEqual(failed.status_code, 503)
        self.assertEqual(failed.json()["detail"], "查询服务暂时不可用，请稍后再试")

    def test_aliyun_forwards_through_shared_state_peer(self) -> None:
        headers = {"X-Annual-Report-Password": "test-password"}
        with (
            mock.patch.object(api.cfg, "SHARED_STATE_SYNC_ENABLED", True),
            mock.patch.object(api.cfg, "SHARED_STATE_IS_PRIMARY", False),
            mock.patch(
                "website.shared_runtime_state.peer_command",
                return_value={
                    "ok": True,
                    "found": False,
                    "message": "年度报告尚未分享，不可查看！",
                },
            ) as peer,
        ):
            response = self.client.get(
                "/api/annual-report/view",
                params={"report_user_id": "172884074", "star_id": "161808449"},
                headers=headers,
            )
        self.assertEqual(response.status_code, 200)
        peer.assert_called_once_with(
            "annual-report",
            {
                "action": "view",
                "payload": {"reportUserId": "172884074", "starId": "161808449"},
            },
            timeout_seconds=35,
        )

    def test_query_rate_limit_returns_429(self) -> None:
        headers = {"X-Annual-Report-Password": "test-password"}
        with (
            mock.patch.object(rate_limiter.annual_report_query_limiter, "max_requests", 1),
            mock.patch.object(api, "_call_upstream", return_value={"ok": True, "found": False, "message": "年度报告尚未分享，不可查看！"}),
        ):
            first = self.client.get(
                "/api/annual-report/view",
                params={"report_user_id": "172884074", "star_id": "161808449"},
                headers=headers,
            )
            second = self.client.get(
                "/api/annual-report/view",
                params={"report_user_id": "172884074", "star_id": "161808450"},
                headers=headers,
            )
        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)
        self.assertEqual(second.json()["detail"], "查询过于频繁，请稍后再试")


if __name__ == "__main__":
    unittest.main()
