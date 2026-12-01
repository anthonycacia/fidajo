"""Unit tests for RSS job sources (offline fixtures — no network).

Run: .venv/bin/python -m unittest tests.test_rss_sources -v
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from sources.rssutil import (  # noqa: E402
    parse_rss_items,
    split_company_colon_title,
    split_title_at_company,
    strip_flag_emoji,
)
from sources import remotefirstjobs, weworkremotely  # noqa: E402

FIXTURES = Path(__file__).parent / "fixtures"


class RssUtilTests(unittest.TestCase):
    def test_split_company_colon_title(self):
        self.assertEqual(
            split_company_colon_title("Acme: Senior Engineer: Platforms"),
            ("Acme", "Senior Engineer: Platforms"),
        )
        self.assertEqual(split_company_colon_title("No colon here"), ("", "No colon here"))

    def test_split_title_at_company(self):
        self.assertEqual(
            split_title_at_company("Security Engineer at PermitFlow"),
            ("PermitFlow", "Security Engineer"),
        )
        self.assertEqual(split_title_at_company("Lone title"), ("", "Lone title"))

    def test_strip_flag_emoji(self):
        self.assertEqual(strip_flag_emoji("🇺🇸 United States of America"), "United States of America")

    def test_parse_wwr_fixture(self):
        items = parse_rss_items((FIXTURES / "wwr_sample.xml").read_bytes())
        self.assertEqual(len(items), 3)
        self.assertEqual(items[0]["title"], "Lithic: Senior Software Engineer, Product Platform")
        self.assertIn("weworkremotely.com", items[0]["link"])


class WeWorkRemotelyTests(unittest.TestCase):
    def test_fetch_maps_and_dedupes(self):
        xml = (FIXTURES / "wwr_sample.xml").read_bytes()

        class FakeResp:
            content = xml

        with patch.object(weworkremotely, "fetch_rss", side_effect=lambda url: parse_rss_items(xml)):
            jobs = weworkremotely.fetch({"categories": ["remote-programming-jobs"]}, {})

        self.assertEqual(len(jobs), 2)  # third item is a duplicate link
        by_title = {j["title"]: j for j in jobs}
        lithic = by_title["Senior Software Engineer, Product Platform"]
        self.assertEqual(lithic["company"], "Lithic")
        self.assertEqual(lithic["source"], "weworkremotely")
        self.assertEqual(lithic["location"], "Remote (United States of America)")
        self.assertTrue(lithic["primary_key"].startswith("wwr:"))
        self.assertEqual(by_title["Staff SRE"]["location"], "Remote (USA Only)")
        # Pay parsed from JD when present
        self.assertEqual(lithic["salary_min"], 160000)
        self.assertEqual(lithic["salary_max"], 200000)


class RemoteFirstJobsTests(unittest.TestCase):
    def test_fetch_maps_title_at_company(self):
        xml = (FIXTURES / "rfj_sample.xml").read_bytes()
        with patch.object(remotefirstjobs, "fetch_rss", side_effect=lambda url: parse_rss_items(xml)):
            jobs = remotefirstjobs.fetch({"feeds": ["software-development"]}, {})

        self.assertEqual(len(jobs), 2)
        sec = next(j for j in jobs if j["title"] == "Security Engineer")
        self.assertEqual(sec["company"], "PermitFlow")
        self.assertEqual(sec["source"], "remotefirstjobs")
        self.assertEqual(sec["location"], "Remote")
        self.assertEqual(sec["primary_key"], "rfj:security-engineer-123")
        self.assertEqual(sec["salary_min"], 140000)


if __name__ == "__main__":
    unittest.main()
