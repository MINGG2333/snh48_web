from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from fastapi import HTTPException, Request, Response

from website import config as cfg
from website import pocket48_ranks_api as api


def make_request(path: str = "/", headers: dict[str, str] | None = None) -> Request:
    raw_headers = [(k.lower().encode("ascii"), v.encode("utf-8")) for k, v in (headers or {}).items()]
    return Request(
        {
            "type": "http",
            "http_version": "1.1",
            "method": "GET",
            "scheme": "https",
            "path": path,
            "raw_path": path.encode("ascii"),
            "query_string": b"",
            "headers": raw_headers,
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 443),
        }
    )


MEMBERS_DOC = {
    "version": 1,
    "generated_at": "2026-12-15 00:47:00",
    "week_key": "2026-W51",
    "week_start": "2026-12-14",
    "week_end": "2026-12-20",
    "roster_count": 2,
    "success_count": 2,
    "failed_count": 0,
    "members": {
        "161808449": {
            "member_id": "161808449",
            "name": "陈嘉仪",
            "group": "SNH48",
            "team": "HII",
            "team_label": "H队",
            "ok": True,
            "observed_at": "2026-12-15 00:47:00",
            "rank_count": 1,
            "total_charm": 100,
            "fans": [{"rank_num": 1, "user_id": "1", "nickname": "甲", "total_charm": 100}],
        },
        "2": {
            "member_id": "2",
            "name": "乙",
            "group": "SNH48",
            "team": "SII",
            "team_label": "SII队",
            "ok": True,
            "observed_at": "2026-12-15 00:47:00",
            "rank_count": 0,
            "total_charm": 0,
            "fans": [],
        },
    },
}
ARCHIVE_DOC = {
    **MEMBERS_DOC,
    "week_key": "2026-W50",
    "week_start": "2026-12-07",
    "week_end": "2026-12-13",
    "members": {
        "161808449": {
            **MEMBERS_DOC["members"]["161808449"],
            "fans": [{"rank_num": 1, "user_id": "1", "nickname": "甲", "total_charm": 90}],
            "total_charm": 90,
        }
    },
}
CHICKEN_DOC = {
    "version": 1,
    "generated_at": "2026-12-15 00:48:00",
    "timezone": "Asia/Shanghai",
    "coverage": {"first_date": "2026-10-24", "latest_date": "2026-12-15"},
    "gift_price_source": {"fetched_at": "2026-12-15 00:47:00"},
    "unpriced": [],
    "members": {
        "161808449": {"member_name": "陈嘉仪", "group": "SNH48", "team": "HII", "team_label": "H队"},
        "2": {"member_name": "乙", "group": "SNH48", "team": "SII", "team_label": "SII队"},
    },
    "periods": {
        "weeks": {
            "2026-W51": {
                "start": "2026-12-14",
                "end": "2026-12-20",
                "member_count": 2,
                "total": 300,
                "members": [
                    {"member_id": "161808449", "room": 100, "live": 150, "total": 250},
                    {"member_id": "2", "room": 50, "live": 0, "total": 50},
                ],
            }
        },
        "months": {
            "2026-12": {
                "start": "2026-12-01",
                "end": "2026-12-31",
                "member_count": 2,
                "total": 400,
                "members": [{"member_id": "161808449", "room": 200, "live": 200, "total": 400}],
            }
        },
    },
}
MVP_DOC = {
    "version": 1,
    "generated_at": "2026-12-15 00:48:00",
    "timezone": "Asia/Shanghai",
    "source": "scan/api/mvp/fans/v1",
    "teams": [
        {
            "team_id": "1001",
            "team_name": "TEAM SII",
            "months": [
                {
                    "date": "2025-12-30",
                    "title": "TEAM SII 2025年12月排名",
                    "members": [
                        {"rank_id": 1, "member_id": "63571", "nickname": "SNH48-田姝丽", "ticket_num": 2167877.5}
                    ],
                }
            ],
        }
    ],
}
OFFICIAL_DOC = {
    "version": 1,
    "generated_at": "2026-12-22 00:47:00",
    "timezone": "Asia/Shanghai",
    "source": "gift/api/v1/melee/rank",
    "unit": "melee",
    "note": "官方成员周榜 Top7",
    "latest_week_rank_id": 433,
    "weeks": [
        {
            "week_rank_id": 433,
            "week_rank_name": "11月30日-12月06日",
            "start": "2026-11-30",
            "end": "2026-12-06",
            "members": [
                {
                    "rank": 1,
                    "member_id": "161808452",
                    "name": "曾昕妍",
                    "nickname": "SNH48-曾昕妍",
                    "melee": 2122455,
                    "top_fan_user_id": "174063763",
                    "top_fan_nickname": "深蓝失联",
                }
            ],
        },
        {
            "week_rank_id": 432,
            "week_rank_name": "11月23日-11月29日",
            "start": "2026-11-23",
            "end": "2026-11-29",
            "members": [
                {"rank": 1, "member_id": "327577", "name": "左婧媛", "nickname": "SNH48-左婧媛", "melee": 1395148}
            ],
        },
    ],
}
LEGACY_ARCHIVE = {
    "version": 1,
    "generated_at": "2026-10-18T23:00:00+08:00",
    "week_key": "2026-W42",
    "week_start": "2026-10-12",
    "week_end": "2026-10-18",
    "legacy_import": True,
    "members": {
        "161808449": {
            "member_id": "161808449",
            "name": "陈嘉仪",
            "group": "SNH48",
            "team": "HII",
            "team_label": "H队",
            "ok": True,
            "observed_at": "2026-10-18T23:00:00+08:00",
            "rank_count": 1,
            "total_charm": 200,
            "fans": [{"rank_num": 1, "user_id": "1", "nickname": "甲", "total_charm": 200}],
        }
    },
}


class Pocket48RanksApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        members_path = root / "members" / "current.json"
        weekly_dir = root / "members" / "weekly"
        members_path.parent.mkdir(parents=True)
        weekly_dir.mkdir(parents=True)
        members_path.write_text(json.dumps(MEMBERS_DOC, ensure_ascii=False), encoding="utf-8")
        (weekly_dir / "2026-W50.json").write_text(json.dumps(ARCHIVE_DOC, ensure_ascii=False), encoding="utf-8")
        (weekly_dir / "2026-W42.json").write_text(json.dumps(LEGACY_ARCHIVE, ensure_ascii=False), encoding="utf-8")
        chicken_path = root / "chicken_board.json"
        chicken_path.write_text(json.dumps(CHICKEN_DOC, ensure_ascii=False), encoding="utf-8")
        mvp_path = root / "mvp.json"
        mvp_path.write_text(json.dumps(MVP_DOC, ensure_ascii=False), encoding="utf-8")
        official_path = root / "official_weekly.json"
        official_path.write_text(json.dumps(OFFICIAL_DOC, ensure_ascii=False), encoding="utf-8")
        api._file_cache.clear()
        self.patchers = [
            mock.patch.object(cfg, "POCKET48_RANKS_PASSWORD", "score-secret"),
            mock.patch.object(cfg, "POCKET48_RANKS_MEMBERS_PATH", str(members_path)),
            mock.patch.object(cfg, "POCKET48_RANKS_MEMBERS_WEEKLY_DIR", str(weekly_dir)),
            mock.patch.object(cfg, "POCKET48_RANKS_MVP_PATH", str(mvp_path)),
            mock.patch.object(cfg, "POCKET48_RANKS_OFFICIAL_WEEKLY_PATH", str(official_path)),
            mock.patch.object(cfg, "ALL_MEMBERS_CHICKEN_BOARD_PATH", str(chicken_path)),
        ]
        for patcher in self.patchers:
            patcher.start()

    def tearDown(self) -> None:
        for patcher in reversed(self.patchers):
            patcher.stop()
        self.tmp.cleanup()

    def test_password_header_and_stale_cookie_behaviour(self) -> None:
        request = make_request(headers={"X-Pocket48-Ranks-Password": "score-secret"})
        self.assertTrue(api.verify_pocket48_ranks_password(request, "score-secret", None))
        with self.assertRaises(HTTPException) as missing:
            api.verify_pocket48_ranks_password(request, None, None)
        self.assertEqual(missing.exception.status_code, 401)
        with self.assertRaises(HTTPException) as wrong:
            api.verify_pocket48_ranks_password(request, "wrong", None)
        self.assertEqual(wrong.exception.status_code, 403)

    def test_overview_and_chicken_and_member_weekly_and_mvp(self) -> None:
        response = Response()
        overview = api.get_overview(response, _=True)
        self.assertTrue(overview["members"]["available"])
        self.assertEqual(overview["members"]["weeks"], ["2026-W51", "2026-W50", "2026-W42"])
        self.assertEqual(overview["chicken"]["weeks"][0]["key"], "2026-W51")
        self.assertTrue(overview["official_weekly"]["available"])
        self.assertEqual(overview["official_weekly"]["latest_week_rank_id"], 433)
        self.assertEqual(overview["mvp"]["latest_month"], "2025-12-30")
        self.assertEqual(response.headers["Cache-Control"], "no-store")

        official = api.get_official_weekly(Response(), week_rank_id="", _=True)
        self.assertEqual(official["week"]["week_rank_id"], 433)
        self.assertEqual(official["week"]["members"][0]["name"], "曾昕妍")
        self.assertEqual(official["week"]["members"][0]["melee"], 2122455)
        older_week = api.get_official_weekly(Response(), week_rank_id="432", _=True)
        self.assertEqual(older_week["week"]["start"], "2026-11-23")

        chicken = api.get_chicken(Response(), period="week", key="", _=True)
        self.assertEqual(chicken["key"], "2026-W51")
        self.assertEqual(chicken["rows"][0]["member_name"], "陈嘉仪")
        self.assertEqual(chicken["rows"][0]["total"], 250)
        month = api.get_chicken(Response(), period="month", key="2026-12", _=True)
        self.assertEqual(month["rows"][0]["total"], 400)

        current = api.get_member_weekly(Response(), member_id="161808449", week="", _=True)
        self.assertFalse(current["archived"])
        self.assertEqual(current["member"]["total_charm"], 100)
        archived = api.get_member_weekly(Response(), member_id="161808449", week="2026-W50", _=True)
        self.assertTrue(archived["archived"])
        self.assertEqual(archived["fans"][0]["total_charm"], 90)
        with self.assertRaises(HTTPException) as bad_week:
            api.get_member_weekly(Response(), member_id="161808449", week="../2026-W50", _=True)
        self.assertEqual(bad_week.exception.status_code, 422)
        with self.assertRaises(HTTPException) as legacy_only:
            api.get_member_weekly(Response(), member_id="2", week="2026-W42", _=True)
        self.assertEqual(legacy_only.exception.status_code, 404)
        self.assertIn("陈嘉仪", legacy_only.exception.detail)
        self.assertTrue(hasattr(api, "get_official_weekly"))

        mvp = api.get_mvp(Response(), _=True)
        self.assertEqual(mvp["teams"][0]["team_name"], "TEAM SII")


if __name__ == "__main__":
    unittest.main()
