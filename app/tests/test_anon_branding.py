"""Hosted-site copyright comes from env / defaults — no personal legal name in source."""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]


class CopyrightEnvTests(unittest.TestCase):
    def test_default_copyright_has_no_personal_name(self):
        import sys
        sys.path.insert(0, str(ROOT / "scripts"))
        import ui
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("JOBHUNT_COPYRIGHT", None)
            os.environ.pop("JOBHUNT_COPYRIGHT_ANON", None)
            os.environ.pop("JOBHUNT_ANON_BRANDING", None)
            text = ui._site_copyright()
        self.assertIn("Fidajo", text)
        self.assertNotRegex(text, r"(?i)anthony|cacia")

    def test_env_override_for_named_host(self):
        import sys
        sys.path.insert(0, str(ROOT / "scripts"))
        import ui
        with mock.patch.dict(os.environ, {
            "JOBHUNT_COPYRIGHT": "© Custom Host Footer",
            "JOBHUNT_ANON_BRANDING": "",
        }, clear=False):
            self.assertEqual(ui._site_copyright(), "© Custom Host Footer")

    def test_notify_js_has_no_personal_name(self):
        notify = (ROOT / "site" / "notify.js").read_text(encoding="utf-8")
        self.assertNotRegex(notify, r"(?i)anthony\s+cacia")
        self.assertIn("© 2026 Fidajo. All rights reserved.", notify)


if __name__ == "__main__":
    unittest.main()
