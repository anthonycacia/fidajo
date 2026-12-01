"""Unit tests: dedupe, crash recovery, validation, fact check, filters.

Run: .venv/bin/python -m unittest discover -s tests -v
"""
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))

from filters import RuleFilter, min_years_required  # noqa: E402
from llm import LLM, EndpointDown  # noqa: E402
from store import Store  # noqa: E402
from tailor import Tailor, ValidationError, clean_letter  # noqa: E402

def _profile(*names: str) -> Path:
    for name in names:
        path = ROOT / "profile" / name
        if path.is_file():
            return path
    raise FileNotFoundError(f"none of {names} under {ROOT / 'profile'}")


from prefs_io import load_preferences  # noqa: E402

# Prefer private files; fall back to committed *.example.* for CI / public clones.
RESUME = yaml.safe_load(_profile("master_resume.yaml", "master_resume.example.yaml").read_text())
PREFS = load_preferences(ROOT)
STYLE = _profile("cover_letter_style.md", "cover_letter_style.example.md").read_text()
JOB = {"company": "Acme Solar", "title": "Platform Engineer", "location": "Boston, MA",
       "jd_text": "Build internal tools on Linux and Python for our solar fleet. 2+ years of experience."}


def li_job(url, company="Acme", title="Platform Engineer", location="Boston, MA"):
    return {"source": "test", "url": url, "company": company, "title": title, "location": location,
            "jd_text": "text"}


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = Store(f"{self.tmp.name}/jobs.db")

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_linkedin_url_twice_is_one_row(self):
        url = "https://www.linkedin.com/jobs/view/platform-engineer-at-acme-4012345678/?trk=x"
        self.assertIsNotNone(self.store.insert_job(li_job(url)))
        self.assertIsNone(self.store.insert_job(li_job(url + "&refId=abc")))
        self.assertEqual(self.store.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0], 1)

    def test_repost_with_new_id_is_deduped_by_fuzzy_key(self):
        self.store.insert_job(li_job("https://www.linkedin.com/jobs/view/4012345678"))
        repost = li_job("https://www.linkedin.com/jobs/view/4099999999", company="ACME ", title="Platform  Engineer")
        self.assertIsNone(self.store.insert_job(repost))

    def test_null_primary_keys_still_dedupe(self):
        self.store.insert_job({**li_job(None), "primary_key": None})
        self.assertIsNone(self.store.insert_job({**li_job(None), "primary_key": None}))

    def test_remote_variants_share_fuzzy_key(self):
        self.store.insert_job({**li_job(None, location="Remote (USA)"), "primary_key": "remotive:1"})
        self.assertIsNone(self.store.insert_job({**li_job(None, location="Remote - US"), "primary_key": "remoteok:9"}))

    def test_insert_cleans_text_and_stores_currency(self):
        jid = self.store.insert_job({**li_job(None, company="Transportation Partners &amp; Logistics ",
                                              title="MecÃ¡nico\u00a0Senior"),
                                     "primary_key": "t:1", "salary_min": 60000, "salary_max": 70000,
                                     "salary_currency": "GBP"})
        row = self.store.db.execute("SELECT * FROM jobs WHERE id=?", (jid,)).fetchone()
        self.assertEqual((row["company"], row["title"]), ("Transportation Partners & Logistics", "Mecánico Senior"))
        self.assertEqual(row["salary_currency"], "GBP")
        # a clean repost of the same posting is recognised despite the dirty original
        self.assertIsNone(self.store.insert_job({**li_job(None, company="Transportation Partners & Logistics",
                                                          title="Mecánico Senior"), "primary_key": "t:2"}))

    def test_crash_mid_job_returns_to_queued(self):
        jid = self.store.insert_job(li_job("https://www.linkedin.com/jobs/view/4012345678"))
        self.store.mark_processing(jid)
        # simulated crash: new process opens the same DB
        store2 = Store(f"{self.tmp.name}/jobs.db")
        self.assertEqual(store2.reset_stale_processing(), 1)
        self.assertEqual(store2.get(jid)["status"], "queued")

    def test_attempts_escalate_to_failed(self):
        jid = self.store.insert_job(li_job("https://www.linkedin.com/jobs/view/4012345678"))
        self.assertEqual(self.store.mark_attempt_failed(jid, "e", 3), "queued")
        self.assertEqual(self.store.mark_attempt_failed(jid, "e", 3), "queued")
        self.assertEqual(self.store.mark_attempt_failed(jid, "e", 3), "failed")

    def test_endpoint_outage_does_not_burn_attempt(self):
        jid = self.store.insert_job(li_job("https://www.linkedin.com/jobs/view/4012345678"))
        self.store.mark_processing(jid)
        self.store.requeue_without_attempt(jid)
        row = self.store.get(jid)
        self.assertEqual((row["status"], row["attempts"]), ("queued", 0))

    def test_expire_old_queued_skips_needs_jd_too(self):
        from datetime import datetime, timedelta

        old = (datetime.now() - timedelta(days=20)).isoformat(timespec="seconds")
        jid = self.store.insert_job({**li_job("https://www.linkedin.com/jobs/view/4012345678"), "jd_text": ""})
        self.store.db.execute("UPDATE jobs SET first_seen=? WHERE id=?", (old, jid))
        self.store.db.commit()
        self.assertEqual(self.store.expire_old_queued(14), 1)
        self.assertEqual(self.store.get(jid)["status"], "skipped")

    def test_prune_old_jobs_keeps_marked_interest(self):
        from datetime import datetime, timedelta

        old = (datetime.now() - timedelta(days=60)).isoformat(timespec="seconds")
        drop = self.store.insert_job(li_job("https://www.linkedin.com/jobs/view/4011111111"))
        keep = self.store.insert_job(li_job("https://www.linkedin.com/jobs/view/4022222222"))
        self.store.set_user_status(keep, "interested")
        self.store.db.execute("UPDATE jobs SET first_seen=? WHERE id IN (?, ?)", (old, drop, keep))
        self.store.db.commit()
        self.assertEqual(self.store.prune_old_jobs(45), 1)
        self.assertIsNone(self.store.get(drop))
        self.assertIsNotNone(self.store.get(keep))


class TailorValidationTests(unittest.TestCase):
    def setUp(self):
        self.t = Tailor(llm=None, resume=RESUME, style_md=STYLE, goals="")

    def good_selection(self):
        return {"experience": [{"role_id": "massbay_lab_2023", "bullet_ids": ["massbay_lab_b2", "massbay_lab_b1"]},
                               {"role_id": "emerson_intern_2025", "bullet_ids": ["emerson_b2", "emerson_b1"]},
                               {"role_id": "massbay_helpdesk_2022", "bullet_ids": ["helpdesk_b1"]}],
                "projects": ["proj_cyberrange"],
                "skills_order": ["Python", "Linux (Ubuntu)", "XCP-ng", "XenAPI", "Django", "MySQL", "Bash", "Git"],
                "summary": "Cybersecurity student who built a VM orchestration platform with Python and XenAPI.",
                "keywords_matched": [], "keywords_missing": [], "fit_score": 77, "fit_rationale": "ok"}

    def test_valid_selection_passes(self):
        self.assertEqual(self.t.validate_selection(self.good_selection()), [])

    def test_bullet_from_wrong_role_rejected(self):
        sel = self.good_selection()
        sel["experience"][0]["bullet_ids"].append("emerson_b3")
        with self.assertRaises(ValidationError):
            self.t.validate_selection(sel)

    def test_unknown_skill_rejected(self):
        sel = self.good_selection()
        sel["skills_order"].append("Kubernetes")
        with self.assertRaises(ValidationError):
            self.t.validate_selection(sel)

    def test_missing_role_is_autofilled(self):
        sel = self.good_selection()
        sel["experience"].pop()
        flags = self.t.validate_selection(sel)
        self.assertIn("autofilled role massbay_helpdesk_2022", flags)
        self.assertEqual([e["role_id"] for e in sel["experience"]],
                         ["massbay_lab_2023", "emerson_intern_2025", "massbay_helpdesk_2022"])

    def test_injected_fake_facts_are_caught(self):
        text = ("At Emerson Health I reduced phishing incidents by 45% and deployed Splunk and CrowdStrike "
                "across the organization, building on my Python and XenAPI work.")
        bad = self.t.unsupported_terms(text, JOB)
        for fake in ("45", "Splunk", "CrowdStrike"):
            self.assertIn(fake, bad)
        for real in ("Emerson", "Python", "XenAPI"):
            self.assertNotIn(real, bad)

    def test_missing_keywords_cannot_be_claimed(self):
        text = "Automated lab setup with terraform and Python."
        self.assertEqual(self.t.unsupported_terms(text, JOB, ["Terraform", "communication"]), ["Terraform"])

    def test_facts_from_jd_and_approved_facts_allowed(self):
        text = "I grew up in Natick and want to help Acme Solar build tools for its solar fleet on Linux."
        self.assertEqual(self.t.unsupported_terms(text, JOB), [])

    def test_banned_phrase_and_length(self):
        body = "I am writing to express my interest in this role. " * 3
        problems = self.t.validate_letter(body)
        self.assertTrue(any("banned" in p for p in problems))
        self.assertTrue(any("words" in p for p in problems))

    def test_clean_letter_strips_salutation_and_signoff(self):
        raw = "Dear Hiring Manager,\n\nBody one.\n\nBody two.\n\nSincerely,\nSamira Okonkwo"
        self.assertEqual(clean_letter(raw), "Body one.\n\nBody two.")

    def test_clean_letter_strips_markdown_placeholders_and_scaffold(self):
        raw = (
            "# Cover Letter\n\n"
            "Dear Hiring Manager,\n\n"
            "**Hook**: I built lab tooling in Python.\n"
            "That work maps to your Linux fleet needs.\n\n"
            "**Evidence 1**: I also ran helpdesk tickets at MassBay.\n\n"
            "<INSERT JOB DESCRIPTION HERE>\n\n"
            "Word count: 280\n"
            "Avoided: synergy\n\n"
            "I would welcome a conversation.\n\n"
            "Sincerely,\nSamira"
        )
        out = clean_letter(raw)
        self.assertNotIn("#", out)
        self.assertNotIn("INSERT", out)
        self.assertNotIn("Dear Hiring", out)
        self.assertNotIn("Hook", out)
        self.assertNotIn("Word count", out)
        self.assertIn("I built lab tooling in Python. That work maps", out)

    def test_letter_rejects_placeholder_heading_scaffold(self):
        p = ("I built internal tools on Linux and Python for campus labs. " * 12).strip()
        self.assertTrue(any("heading" in x for x in self.t.validate_letter(f"# Application\n\n{p}")))
        self.assertTrue(any("placeholder" in x for x in self.t.validate_letter(f"{p} <INSERT JOB DESCRIPTION>.")))
        self.assertTrue(any("scaffold" in x for x in self.t.validate_letter(f"**Hook**: {p}")))

    def test_write_letter_skips_on_fallback_model(self):
        class Fb:
            using_fallback = True

            def chat(self, *a, **k):
                raise AssertionError("letter must not call the fallback model")

        t = Tailor(llm=Fb(), resume=RESUME, style_md=STYLE, goals="")
        body, flags, stats = t.write_letter(JOB)
        self.assertIn("deferred", body.lower())
        self.assertTrue(any("fallback model" in f for f in flags))
        self.assertEqual(stats, [])


class LLMFallbackTests(unittest.TestCase):
    """Primary GPU first, local fallback when primary is down."""

    CFG = {
        "base_url": "http://primary.test:11434",
        "name": "primary-model",
        "num_ctx": 32768,
        "fallback": {
            "base_url": "http://fallback.test:11434",
            "name": "fallback-model",
            "num_ctx": 8192,
        },
    }

    def test_prefers_primary_when_both_healthy(self):
        llm = LLM(self.CFG)
        llm.endpoints[0].healthy = lambda: True
        llm.endpoints[1].healthy = lambda: True
        llm.endpoints[0].chat = lambda *a, **k: ("ok-primary", {"endpoint": "primary"})
        content, stats = llm.chat("sys", "user", 10)
        self.assertEqual(content, "ok-primary")
        self.assertEqual(llm.model, "primary-model")
        self.assertFalse(llm.using_fallback)

    def test_uses_fallback_when_primary_down(self):
        llm = LLM(self.CFG)
        llm.endpoints[0].healthy = lambda: False
        llm.endpoints[1].healthy = lambda: True
        llm.endpoints[1].chat = lambda *a, **k: ("ok-fb", {"endpoint": "fallback-1"})
        content, _ = llm.chat("sys", "user", 10)
        self.assertEqual(content, "ok-fb")
        self.assertEqual(llm.model, "fallback-model")
        self.assertEqual(llm.options["num_ctx"], 8192)
        self.assertTrue(llm.using_fallback)

    def test_all_down_raises_endpoint_down(self):
        llm = LLM(self.CFG)
        llm.endpoints[0].healthy = lambda: False
        llm.endpoints[1].healthy = lambda: False
        with self.assertRaises(EndpointDown):
            llm.chat("sys", "user", 10)

    def test_mid_call_drop_promotes_to_fallback(self):
        llm = LLM(self.CFG)
        llm.endpoints[0].healthy = lambda: True
        llm.endpoints[1].healthy = lambda: True

        def boom(*a, **k):
            raise EndpointDown("primary gone")

        llm.endpoints[0].chat = boom
        llm.endpoints[1].chat = lambda *a, **k: ("recovered", {"endpoint": "fallback-1"})
        content, _ = llm.chat("sys", "user", 10)
        self.assertEqual(content, "recovered")
        self.assertTrue(llm.using_fallback)

    def test_jd_budget_shrinks_on_fallback_ctx(self):
        class FakeLLM:
            options = {"num_ctx": 8192}

        t = Tailor(llm=FakeLLM(), resume=RESUME, style_md=STYLE, goals="")
        self.assertLess(t._jd_budget_chars(), 12000)


class FilterTests(unittest.TestCase):
    def setUp(self):
        self.rf = RuleFilter(PREFS, [s for g in RESUME["skills"] for s in g["names"]])

    def score(self, **kw):
        return self.rf.score({**JOB, "source": "test", "salary_min": None, "salary_max": None, **kw})

    def test_boston_target_title_queued(self):
        score, reason = self.score()
        self.assertIsNone(reason)
        self.assertGreater(score, 40)

    def test_pure_software_and_soc_skipped(self):
        self.assertIsNotNone(self.score(title="Software Engineer")[1])
        self.assertIsNotNone(self.score(title="SOC Analyst")[1])
        self.assertIsNotNone(self.score(title="Senior Platform Engineer")[1])

    def test_salary_floor(self):
        self.assertIn("floor", self.score(salary_min=50000, salary_max=65000)[1])

    def test_salary_floor_is_currency_aware(self):
        # 40k GBP ~ $52k (below the $70k floor); 60k GBP ~ $78k (clears it). Same numbers, different verdicts.
        self.assertIn("floor", self.score(salary_min=40000, salary_max=45000, salary_currency="GBP")[1])
        self.assertIsNone(self.score(salary_min=60000, salary_max=65000, salary_currency="GBP")[1])
        # 5M INR is only ~$60k; a raw-number comparison would wrongly pass it
        self.assertIn("floor", self.score(salary_min=4_000_000, salary_max=5_000_000, salary_currency="INR")[1])

    def test_out_of_state_needs_100k(self):
        self.assertIsNotNone(self.score(location="Denver, CO", jd_text="Linux tools.")[1])
        self.assertIsNone(self.score(location="Denver, CO", jd_text="Linux tools.", salary_min=110000,
                                     salary_max=130000)[1])

    def test_remote_foreign_skipped(self):
        self.assertIn("not open to US", self.score(location="Remote (Europe)")[1])

    def test_years_requirement(self):
        self.assertEqual(min_years_required("Requires 7+ years of professional experience."), 7)
        self.assertIn("years", self.score(jd_text="7+ years of experience in platform work")[1])


if __name__ == "__main__":
    unittest.main()
