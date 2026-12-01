"""Unit tests for the demo catalog's location parsing and domain tagging.

Run: .venv/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from demo_catalog import classify_domains, parse_location, probe_jobs, resolve_salary, row_to_demo_job  # noqa: E402


class ParseLocationTests(unittest.TestCase):
    def test_city_state_variants(self):
        self.assertEqual(parse_location("Boston, MA")["city"], "Boston, MA")
        self.assertEqual(parse_location("Maynard, Massachusetts")["city"], "Maynard, MA")
        sf = parse_location("San Francisco, California, United States")
        self.assertEqual((sf["city"], sf["state"], sf["country"]), ("San Francisco, CA", "CA", "US"))
        self.assertEqual(parse_location("San Francisco")["state"], "CA")

    def test_remote_with_and_without_anchor(self):
        anchored = parse_location("Remote (Somerville, MA)")
        self.assertEqual((anchored["city"], anchored["remote"]), ("Somerville, MA", True))
        self.assertEqual(parse_location("Remote (USA)")["city"], "Remote")
        self.assertEqual(parse_location("Remote")["city"], "Remote")

    def test_vague_and_foreign(self):
        self.assertIsNone(parse_location("Multiple Locations")["city"])
        self.assertIsNone(parse_location("United States")["city"])
        self.assertEqual(parse_location("Gothenburg, Sweden")["city"], "Gothenburg, SE")
        self.assertEqual(parse_location("Bengaluru")["country"], "IN")
        self.assertEqual(parse_location("McCarran, NV; San Francisco, California")["city"], "McCarran, NV")

    def test_israel_not_confused_with_illinois(self):
        # ISO IL collides with Illinois — Israeli places must tag country=IL and say "Israel".
        ta = parse_location("Tel Aviv, Israel")
        self.assertEqual((ta["city"], ta["country"], ta["state"]), ("Tel Aviv, Israel", "IL", None))
        il_code = parse_location("Tel Aviv, IL")
        self.assertEqual((il_code["city"], il_code["country"], il_code["state"]),
                         ("Tel Aviv, Israel", "IL", None))
        self.assertEqual(parse_location("Rishon LeZion")["country"], "IL")
        self.assertEqual(parse_location("Bat Yam, Israel")["city"], "Bat Yam, Israel")
        # Real Illinois must stay US.
        chi = parse_location("Chicago, IL")
        self.assertEqual((chi["city"], chi["country"], chi["state"]), ("Chicago, IL", "US", "IL"))


class PayTests(unittest.TestCase):
    def test_stored_foreign_range_wins_and_converts(self):
        self.assertEqual(resolve_salary(60000, 70000, "GBP", ""), (60000, 70000, "GBP"))

    def test_falls_back_to_jd_with_currency(self):
        self.assertEqual(resolve_salary(None, None, None, "Salary: 180,000 SGD"), (180000, 180000, "SGD"))
        self.assertEqual(resolve_salary(None, None, None, "no pay here"), (None, None, None))

    def test_catalog_row_exposes_native_and_usd_pay(self):
        row = {"id": 1, "title": "Platform Engineer", "company": "Acme &amp; Co", "location": "Remote (UK)",
               "jd_text": "Build tools.", "url": None, "source": "test", "salary_min": 60000,
               "salary_max": 70000, "salary_currency": "GBP", "first_seen": "2026-09-30T04:00:00"}
        job = row_to_demo_job(row)
        self.assertEqual((job["salary_min"], job["salary_currency"]), (60000, "GBP"))
        self.assertEqual((job["pay_usd_min"], job["pay_usd_max"]), (78000, 91000))
        self.assertEqual((job["company"], job["first_seen"]), ("Acme & Co", "2026-09-30"))
        # the public catalog must not carry scores derived from the owner's private resume
        self.assertNotIn("fit_score", job)
        self.assertNotIn("rule_score", job)


class ValuesTests(unittest.TestCase):
    ROW = {"id": 7, "title": "Platform PM", "company": "Anduril Industries", "location": "Hybrid, Boston, MA",
           "jd_text": "Build tools for hybrid teams.", "url": None, "source": "test", "first_seen": "2026-09-30T04:00:00"}

    def test_row_carries_values_evidence_work_mode_and_company_key(self):
        job = row_to_demo_job(self.ROW)
        self.assertEqual((job["ck"], job["work_mode"]), ("anduril industries", "Hybrid"))
        self.assertEqual(job["values"]["weapons"][0], -60)  # the employer's own name is strong evidence
        self.assertLessEqual(job["values"]["bds"][0], -60)  # Anduril is on the BDS arms list
        # verdict fields are gone: seek/avoid is the visitor's stance, applied in the browser
        self.assertNotIn("hardline", job)
        self.assertNotIn("exclude_tags", job)

    def test_employer_intel_feeds_the_analysis(self):
        row = {**self.ROW, "company": "Acme"}
        about = {"acme": {"extract": "Acme is a defense contractor."}}
        self.assertEqual(row_to_demo_job(row, intel=about)["values"]["weapons"][0], -50)
        self.assertNotIn("weapons", row_to_demo_job(row)["values"])

    def test_probes_trip_the_analysis_so_the_demo_can_show_avoid(self):
        strong = {p["id"]: {k for k, (score, *_rest) in p["values"].items() if score <= -40} for p in probe_jobs()}
        self.assertEqual(strong["probe-mil-1"], {"weapons", "bds"})
        self.assertEqual(strong["probe-fossil-1"], {"environment"})
        self.assertEqual(strong["probe-pred-1"], {"finance"})
        self.assertEqual(strong["probe-bds-1"], {"bds"})


class DomainTests(unittest.TestCase):
    def test_title_matches_rank_first_and_non_it_areas_exist(self):
        tags = classify_domains("Acme", "Marketing Manager", "We use data analytics daily.", "Remote")
        self.assertEqual(tags[0], "marketing")
        self.assertIn("finance", classify_domains("Ledger", "Staff Accountant", "", "Boston, MA"))

    def test_no_default_it_bias(self):
        self.assertEqual(classify_domains("Acme", "Zookeeper", "Feeds animals.", "Ohio"), [])

    def test_degree_boilerplate_does_not_tag_education(self):
        jd = "Requirements: Bachelor's degree or equivalent education. Customer success experience preferred."
        self.assertNotIn("education", classify_domains("GitLab", "Customer Success Engineer", jd, "Remote"))

    def test_real_education_employer_still_tags(self):
        self.assertIn("education", classify_domains(
            "Department of Education Headquarters", "IT Specialist", "Federal IT role.", "Washington, DC"))

    def test_healthcare_label_path(self):
        self.assertIn("health", classify_domains("Elation Health", "Customer Success Manager", "", "Remote"))


if __name__ == "__main__":
    unittest.main()
