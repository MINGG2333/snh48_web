from __future__ import annotations

import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "website" / "templates" / "yyh_schedule_publish.html"
SCRIPT = ROOT / "website" / "static" / "js" / "yyh_schedule_publish.js"
STYLE = ROOT / "website" / "static" / "css" / "yyh_schedule_publish.css"


class SchedulePublishTemplateTests(unittest.TestCase):
    def test_template_has_three_panels_cookie_login_and_tracker(self) -> None:
        source = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn("/static/js/yyh_schedule_publish.js", source)
        self.assertIn("/static/js/tracker.js", source)
        self.assertIn('autocomplete="new-password"', source)
        self.assertNotIn('autocomplete="current-password"', source)
        self.assertNotIn("localStorage", source)
        self.assertNotIn("sessionStorage", source)
        self.assertIn("noindex,nofollow", source)
        self.assertIn("待发布文案", source)
        self.assertIn("逐条行程证据", source)
        self.assertIn("发送到口袋房间", source)
        self.assertIn("定时发送", source)
        self.assertIn('id="sendConfirmModal"', source)
        self.assertIn('id="deleteConfirmModal"', source)
        self.assertNotIn('id="confirmWordInput"', source)
        self.assertIn("确认发送", source)
        self.assertIn("我发送的消息", source)
        self.assertIn("sp-left", source)
        self.assertIn("sp-guide", source)
        self.assertIn('id="fillDraftInlineBtn"', source)
        self.assertIn("填入当前文案", source)
        self.assertIn("到点自动发送", source)
        self.assertIn("先点“填入当前文案”", source)
        self.assertNotIn("按创建节点执行", source)
        self.assertIn('id="targetRoom"', source)
        self.assertIn('id="targetAccount"', source)
        self.assertIn('id="sendBadge"', source)
        self.assertIn('id="supportModal"', source)
        self.assertIn('id="supportModalText"', source)
        self.assertNotIn('id="accountNote"', source)
        self.assertNotIn('id="probeBtn"', source)
        self.assertNotIn('id="sendState"', source)
        self.assertNotIn("房间最近消息", source)
        self.assertNotIn("personal=是", source)
        self.assertNotIn("频道：", source)
        self.assertIn("174063630", source)
        self.assertIn("36376935", source)
        self.assertNotIn("/room/messenger", source)

    def test_script_uses_fixed_api_and_never_persists_password(self) -> None:
        source = SCRIPT.read_text(encoding="utf-8")
        self.assertIn('var API_ROOT = "/api/yyh/schedule-publish"', source)
        self.assertIn("/login", source)
        self.assertIn("/logout", source)
        self.assertIn("/verify", source)
        self.assertIn("/draft", source)
        self.assertIn("/send", source)
        self.assertIn("/jobs", source)
        self.assertIn("sp-evidence-tile", source)
        self.assertIn("isAccountSendable", source)
        self.assertIn("supportModal", source)
        self.assertIn("fillDraftInlineBtn", source)
        self.assertIn("handleSendError", source)
        self.assertIn("内容审核未通过", source)
        self.assertIn("sp-cite", source)
        self.assertIn("auditEvent", source)
        self.assertIn('API_ROOT + "/audit"', source)
        self.assertIn("page_open", source)
        self.assertIn("evidence_open", source)
        self.assertNotIn("sp-card-link-more", source)
        self.assertNotIn("/probe", source)
        self.assertNotIn("probeBtn", source)
        self.assertNotIn("localStorage", source)
        self.assertNotIn("sessionStorage", source)
        self.assertNotIn("X-YYH-Schedule-Publish-Password", source)
        self.assertNotIn("room/messenger", source)
        self.assertIn("确认发送", source)
        self.assertIn("toShanghaiIso", source)

    def test_style_and_mobile_hooks_exist(self) -> None:
        source = STYLE.read_text(encoding="utf-8")
        self.assertTrue(source.strip())
        template = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn('name="viewport"', template)
        self.assertIn("sp-grid", template)
        self.assertIn("sp-mode-btn", template)
        self.assertIn("sp-evidence-tile", source)
        self.assertIn("sp-left", source)
        self.assertIn("sp-send-target-bar", source)
        self.assertNotIn("sp-playing-card", source)


if __name__ == "__main__":
    unittest.main()
