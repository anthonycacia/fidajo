"""Employer-intel lookups: page selection, polite failure handling, caching. No network is used.

Run: .venv/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from datetime import datetime, timedelta
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import enrich  # noqa: E402
from store import Store, load_intel  # noqa: E402


class Reply:
    """Just enough of requests.Response for enrich._get."""

    def __init__(self, body=None, status=200, headers=None):
        self._body, self.status_code, self.headers = body or {}, status, headers or {}

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(str(self.status_code))


class FakeSession:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def get(self, url, params=None, timeout=None):
        self.calls.append(params)
        return self.replies.pop(0) if self.replies else Reply(status=500)


def pages(*items, redirects=()):
    """API body from (title, description, extract) tuples; extract None = missing page."""
    return Reply({"query": {
        "redirects": [{"from": a, "to": b} for a, b in redirects],
        "pages": [{"title": t, "description": d, "extract": e} if e else {"title": t, "missing": True}
                  for t, d, e in items]}})


class LookupTests(unittest.TestCase):
    def test_redirect_to_the_same_organisation_is_accepted(self):
        s = FakeSession(pages(("Block, Inc.", "American financial technology company", "Block is..."),
                              redirects=[("Block", "Block, Inc.")]))
        res = enrich.lookup(s, "Block")
        self.assertEqual((res["status"], res["title"]), ("ok", "Block, Inc."))
        self.assertEqual(res["url"], "https://en.wikipedia.org/wiki/Block,_Inc.")

    def test_redirect_to_a_different_name_is_rejected(self):
        # Seen live: a US energy-software firm resolved to a British retailer; a generic role page for an agency's OIG.
        for company, guess, page in [("Arcadia", "Arcadia (company)", ("Arcadia Group", "British multinational retailing company")),
                                     ("Office of Inspector General", "Office of Inspector General",
                                      ("Inspector general", "Investigative official in a civil or military organization")),
                                     ("Raytheon", "Raytheon", ("RTX Corporation", "American aerospace and defense conglomerate"))]:
            with self.subTest(company):
                s = FakeSession(pages((page[0], page[1], "Some extract."), redirects=[(guess, page[0])]))
                self.assertEqual(enrich.lookup(s, company), {"status": "none"})

    def test_organisation_wordings_seen_on_wikipedia_are_recognised(self):
        # Short descriptions observed live: "U.S. defense contractor", "...technology company"; people and places aren't.
        for desc, ok in [("U.S. defense contractor", True), ("American aerospace, defense, security, and technology "
                         "company", True), ("Founder and Voivode of Moldavia, Knyaz in Maramureș", False),
                         ("Edible fruit", False), ("City in Massachusetts", False)]:
            with self.subTest(desc):
                self.assertEqual(bool(enrich.ORG.search(desc)), ok)

    def test_homonyms_are_rejected_in_favour_of_the_company_page(self):
        s = FakeSession(pages(("Apple", "Edible fruit", "An apple is..."),
                              ("Apple Inc.", "American technology company", "Apple Inc. is...")))
        self.assertEqual(enrich.lookup(s, "Apple")["title"], "Apple Inc.")

    def test_disambiguation_or_missing_pages_yield_none(self):
        s = FakeSession(pages(("Oddball", "Topics referred to by the same term", "Oddball may refer to..."),
                              ("Oddball (company)", None, None)))
        self.assertEqual(enrich.lookup(s, "Oddball"), {"status": "none"})

    def test_url_is_rebuilt_from_the_title_and_text_is_capped(self):
        s = FakeSession(pages(("AT&T", "American telecommunications company", "x" * 5000)))
        res = enrich.lookup(s, "AT&T")
        self.assertEqual(res["url"], "https://en.wikipedia.org/wiki/AT%26T")
        self.assertEqual(len(res["extract"]), enrich.EXTRACT_CHARS)

    def test_candidates_strip_suffixes_and_forbidden_characters(self):
        self.assertEqual(enrich.candidates("Acme, Inc.")[0], "Acme")
        self.assertNotIn("|", "".join(enrich.candidates("Bad|Name [x]")))


class SameEntityTests(unittest.TestCase):
    def test_legal_suffixes_parentheticals_and_united_states_are_ignored(self):
        for company, title in [("Block, Inc.", "Block"), ("Huntress", "Huntress (company)"), ("SLB", "SLB"),
                               ("Immigration and Customs Enforcement", "United States Immigration and Customs Enforcement"),
                               ("Centers for Medicare & Medicaid Services", "Centers for Medicare & Medicaid Services")]:
            with self.subTest(company):
                self.assertTrue(enrich.same_entity(company, title))

    def test_longer_or_different_names_are_not_the_same_entity(self):
        for company, title in [("Arcadia", "Arcadia Group"), ("Office of Inspector General", "Inspector general"),
                               ("Apple", "Apple Records"), ("", "")]:
            with self.subTest(company):
                self.assertFalse(enrich.same_entity(company, title))


class BackoffTests(unittest.TestCase):
    def test_maxlag_retries_with_capped_wait(self):
        waits = []
        lag = Reply({"error": {"code": "maxlag"}}, headers={"Retry-After": "300"})
        s = FakeSession(lag, Reply({"query": {}}))
        self.assertEqual(enrich._get(s, {}, waits.append), {"query": {}})
        self.assertEqual(waits, [120])  # Retry-After capped

    def test_gives_up_when_still_busy(self):
        s = FakeSession(*[Reply(status=429) for _ in range(enrich.MAX_GET_ATTEMPTS)])
        with self.assertRaises(RuntimeError):
            enrich._get(s, {}, lambda _s: None)

    def test_user_agent_identifies_the_bot_not_a_browser(self):
        ua = enrich.wiki_user_agent("ops@example.com")
        self.assertIn("FidajoEmployerIntel/", ua)
        self.assertIn("ops@example.com", ua)
        self.assertNotIn("Mozilla/5.0", ua)

    def test_user_agent_strips_control_characters_from_contact(self):
        ua = enrich.wiki_user_agent("ops@example.com\r\nInjected: yes")
        self.assertNotIn("\r", ua)
        self.assertNotIn("\n", ua)
        self.assertIn("ops@example.com", ua)


class RunTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")
        for company, status, seen in [("Acme Solar", "skipped", "2026-09-01T00:00:00"),
                                      ("Bright Grid", "done", "2026-08-01T00:00:00"),
                                      ("Civic Labs", "skipped", "2026-09-20T00:00:00"),
                                      ("Acme Solar", "queued", "2026-09-02T00:00:00"),
                                      ("Unknown", "queued", "2026-09-02T00:00:00")]:
            self.store.db.execute(
                "INSERT INTO jobs (fuzzy_key, company, title, first_seen, status) VALUES (?,?,?,?,?)",
                (f"{company}{status}{seen}", company, "Engineer", seen, status))

    def test_queue_order_dedupes_and_prioritises(self):
        # done/queued jobs first (Bright Grid, then Acme via its queued row), skipped last; placeholders dropped.
        self.assertEqual([name for _, name in enrich.due(self.store.db)], ["Bright Grid", "Acme Solar", "Civic Labs"])

    def test_results_are_cached_and_not_repeated(self):
        found = pages(("Bright Grid", "American energy company", "Bright Grid is..."))
        s = FakeSession(found, pages(), pages())
        stats = enrich.run(self.store.db, 10, session=s, sleep=lambda _s: None)
        self.assertEqual(stats, {"looked_up": 3, "found": 1, "failed": 0})
        self.assertEqual(list(load_intel(self.store.db)), ["bright grid"])
        self.assertEqual(enrich.due(self.store.db), [])  # all fresh now
        old = (datetime.now() - timedelta(days=31)).isoformat(timespec="seconds")
        self.store.db.execute("UPDATE company_intel SET fetched_at=? WHERE status='none'", (old,))
        self.assertEqual(len(enrich.due(self.store.db)), 2)  # "none" answers expire after 30 days, "ok" after 90

    def test_run_stops_after_consecutive_failures(self):
        for name in ("Delta Wind", "Echo Hydro"):  # five companies in the queue, so stopping early is visible
            self.store.db.execute("INSERT INTO jobs (fuzzy_key, company, title, first_seen, status) "
                                  "VALUES (?,?,?,?,?)", (name, name, "Engineer", "2026-09-03T00:00:00", "skipped"))
        s = FakeSession()  # every call answers 500
        stats = enrich.run(self.store.db, 10, session=s, sleep=lambda _s: None)
        self.assertEqual((stats["failed"], len(s.calls)), (enrich.MAX_FAILURES, enrich.MAX_FAILURES))
        self.assertEqual(len(enrich.due(self.store.db)), 2)  # failed ones are remembered briefly; the rest wait


if __name__ == "__main__":
    unittest.main()
