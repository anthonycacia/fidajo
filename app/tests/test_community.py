"""Community report append + threshold skip + duplicate voter."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import community  # noqa: E402
from store import Store  # noqa: E402


class CommunityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "reports.jsonl"
        self.patch = mock.patch.object(community, "PATH", self.path)
        self.patch.start()

    def tearDown(self):
        self.patch.stop()
        self.tmp.cleanup()

    def test_append_rejects_bad_reason(self):
        with self.assertRaises(ValueError):
            community.append("j1", url="https://x.test", reason="nope")

    def test_duplicate_voter_rejected(self):
        community.append("j1", url="https://x.test", reason="scam", voter_id="v1", area="US-MA")
        with self.assertRaises(community.DuplicateReport):
            community.append("j1", url="https://x.test", reason="broken", voter_id="v1")
        # Different voter still ok.
        community.append("j1", url="https://x.test", reason="broken", voter_id="v2", area="US-NY")
        s = community.summaries()["j1"]
        self.assertEqual(s["total"], 2)
        self.assertEqual(s["areas"], ["US-MA", "US-NY"])
        self.assertNotIn("voter_id", s)
        self.assertNotIn("ip_hash", s)

    def test_bds_attempt_records_unlock_clicks_once(self):
        bds = Path(self.tmp.name) / "bds-attempts.jsonl"
        with mock.patch.object(community, "BDS_PATH", bds):
            row = community.append_bds_attempt("voter-1", "off", area="US-MA")
            self.assertEqual(row["tried"], "off")
            self.assertNotIn("ip", row)
            self.assertIsNone(community.append_bds_attempt("voter-1", "off", area="US-MA"))
            community.append_bds_attempt("voter-1", "prefer")
            with self.assertRaises(ValueError):
                community.append_bds_attempt("voter-1", "avoid")
            listed = community.list_bds_attempts()
            self.assertEqual([r["tried"] for r in listed], ["prefer", "off"])

    def test_hash_ip_never_returns_raw(self):
        h = community.hash_ip("203.0.113.9")
        self.assertTrue(h)
        self.assertNotIn("203", h)

    def test_mail_evidence_is_bounded_deduplicated_and_separate(self):
        community.append_mail_evidence(
            "j1", voter_id="v1", fingerprint="a" * 24,
            relation=90, security=60, weight=5, recommendation="attach",
        )
        community.append_mail_evidence(
            "j1", voter_id="v2", fingerprint="b" * 24,
            relation=85, security=-70, weight=-4, recommendation="scam",
        )
        with self.assertRaises(community.DuplicateReport):
            community.append_mail_evidence(
                "j1", voter_id="v3", fingerprint="a" * 24,
                relation=90, security=60, weight=5, recommendation="attach",
            )
        summary = community.summaries()["j1"]
        self.assertEqual(summary["total"], 0)
        self.assertEqual(summary["mail_count"], 2)
        self.assertEqual(summary["mail_trust"], 1)
        community.retract_mail_evidence("j1", voter_id="v1", fingerprint="a" * 24)
        summary = community.summaries()["j1"]
        self.assertEqual(summary["mail_count"], 1)
        self.assertEqual(summary["mail_trust"], -4)

    def test_unrelated_mail_cannot_enter_community(self):
        with self.assertRaises(ValueError):
            community.append_mail_evidence(
                "j1", voter_id="v1", fingerprint="c" * 24,
                relation=40, security=-80, weight=-4, recommendation="scam",
            )

    def test_same_voter_mail_thread_has_diminishing_weight(self):
        for char in ("a", "b", "c"):
            community.append_mail_evidence(
                "j1", voter_id="v1", fingerprint=char * 24,
                relation=90, security=60, weight=4, recommendation="attach",
            )
        summary = community.summaries()["j1"]
        self.assertEqual(summary["mail_count"], 3)
        self.assertEqual(summary["mail_trust"], 7)  # 4 + 2 + 1

    def test_counts_and_skip_at_threshold(self):
        db = Path(self.tmp.name) / "jobs.db"
        store = Store(str(db))
        jid = store.insert_job({
            "primary_key": "t1", "source": "test",
            "url": "https://example.test/job", "company": "Acme", "title": "Eng",
            "location": "Remote", "jd_text": "hello " * 40,
        })
        store.set_rule_result(jid, 50, None)
        for i in range(community.SKIP_AT):
            community.append(f"j{jid}", url="https://example.test/job", reason="broken", voter_id=f"v{i}")
        self.assertEqual(community.counts()[f"j{jid}"], community.SKIP_AT)
        self.assertEqual(community.apply_skips(store), 1)
        row = store.get(jid)
        self.assertEqual(row["status"], "skipped")
        self.assertTrue(row["skip_reason"].startswith("community:"))
        self.assertEqual(community.apply_skips(store), 0)

    def test_domain_flag_propagates_and_dedupes(self):
        community.append_domain("nexarnp.com", voter_id="v1", expected_company="Nexamp", area="US-MA")
        with self.assertRaises(community.DuplicateReport):
            community.append_domain("nexarnp.com", voter_id="v1", expected_company="Nexamp")
        community.append_domain("nexarnp.com", voter_id="v2", expected_company="Nexamp", area="US-NY")
        community.append_domain("nexarnp.com", voter_id="v3", expected_company="Nexamp")
        flags = community.flagged_domains()
        self.assertEqual(flags["nexarnp.com"]["total"], 3)
        self.assertTrue(flags["nexarnp.com"]["confirmed"])
        self.assertEqual(flags["nexarnp.com"]["expected_company"], ["Nexamp"])
        # Domain flags must not inflate per-job report tallies.
        self.assertEqual(community.counts(), {})

    def test_normalize_domain_strips_noise(self):
        self.assertEqual(community.normalize_domain("https://WWW.Evil-Corp.co/path?x=1"), "evil-corp.co")
        self.assertEqual(community.normalize_domain("hr@lookalike.io"), "lookalike.io")


if __name__ == "__main__":
    unittest.main()
