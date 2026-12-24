from __future__ import annotations

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TEMPLATE = ROOT / "website" / "templates" / "annual_report.html"


class AnnualReportTemplateTests(unittest.TestCase):
    def test_template_contract(self) -> None:
        source = TEMPLATE.read_text(encoding="utf-8")
        self.assertIn('name="robots" content="noindex, nofollow"', source)
        self.assertIn("{% include \"_password_account.html\" %}", source)
        self.assertIn('autocomplete="new-password"', source)
        self.assertNotIn('autocomplete="current-password"', source)
        self.assertIn("/static/js/tracker.js", source)
        self.assertIn("/api/annual-report/login", source)
        self.assertIn("/api/annual-report/logout", source)
        self.assertIn("/api/annual-report/verify", source)
        self.assertIn("/api/annual-report/stars", source)
        self.assertIn("/api/annual-report/users", source)
        self.assertIn("/api/annual-report/view", source)
        self.assertIn('id="userSuggestions"', source)
        self.assertIn("与 room 页相同的密码", source)
        self.assertIn("正在验证密码", source)
        self.assertIn("密码正确，正在加载数据", source)
        self.assertIsNone(re.search(r"(?:innerHTML|outerHTML)\s*=", source))
        self.assertIsNone(re.search(r"(?:localStorage|sessionStorage)\.(?:setItem|getItem)", source))


if __name__ == "__main__":
    unittest.main()
