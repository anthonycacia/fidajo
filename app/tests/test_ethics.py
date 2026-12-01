"""Values analysis: scoring arithmetic, taxonomy hygiene, and false-positive guards.

Run: .venv/bin/python -m unittest discover -s tests -v
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from ethics import _norm, analyze, dimensions, match_bds_company  # noqa: E402

# Bare words that would flag boilerplate ("military spouses", "cyber defense", "European Union", "casino night").
RISKY_BARE = {"military", "defense", "union", "casino", "surveillance", "tobacco", "veteran", "armed forces"}

# Real-world text that mentions the trigger words without the employer being involved.
BENIGN = {
    "eeo veteran boilerplate": "We are an Equal Opportunity Employer. Qualified applicants receive consideration "
        "without regard to protected veteran status. Vietnam era veterans, armed forces service medal veterans and "
        "military spouses are encouraged to apply.",
    "cyber defense": "Build cyber defense tooling for our SOC: detection engineering and defense in depth.",
    "european union": "We sell across the European Union and hold a credit card processing licence.",
    "casino night": "Team culture: monthly trivia and an annual casino night fundraiser.",
    "tobacco control": "Public health analyst supporting state tobacco control programs.",
}


class TaxonomyTests(unittest.TestCase):
    def test_dimensions_are_well_formed(self):
        keys = [d["key"] for d in dimensions()]
        self.assertEqual(len(keys), len(set(keys)))
        self.assertGreaterEqual(len(keys), 6)
        self.assertIn("bds", keys)
        self.assertIn("weapons", keys)

    def test_no_risky_bare_words(self):
        import json
        from ethics import TAXONOMY
        for d in json.loads(TAXONOMY.read_text())["dimensions"]:
            for phrase in d.get("pos", []) + d.get("neg", []):
                self.assertNotIn(_norm(phrase), RISKY_BARE, f"{d['key']}: {phrase!r} is too broad")


class ScoringTests(unittest.TestCase):
    def test_single_description_phrase_only_leans(self):
        self.assertEqual(analyze("Acme", "Engineer", "We build solar arrays.")["environment"][0], 33)

    def test_description_alone_never_condemns(self):
        many = analyze("Acme", "Engineer", "Software for oil and gas operators, fracking sites and petroleum.")
        self.assertEqual(many["environment"][0], -33)
        self.assertEqual(many["environment"][2], ["fracking", "oil and gas", "petroleum"])

    def test_employer_name_is_strong_evidence(self):
        named = analyze("Anduril Industries", "Product Manager", "")
        self.assertEqual(named["weapons"][0], -60)
        self.assertEqual(named["weapons"][2], ["anduril"])

    def test_clean_energy_employer_recruiting_oil_and_gas_talent_is_not_fossil(self):
        jd = "Quaise builds geothermal power plants. Preferred: oil and gas drilling experience, petroleum background."
        self.assertGreaterEqual(analyze("Quaise Energy", "Drilling Engineer", jd, intel="A geothermal energy company.")
                                ["environment"][0], 0)
        vendor = analyze("Dragos", "Consultant", "We secure electric, oil & gas and water operators.")
        self.assertEqual(vendor["environment"][0], -33)

    def test_employer_intel_counts_more_than_the_posting(self):
        r = analyze("Acme", "Analyst", "", intel="Acme is an American defense contractor.")
        self.assertEqual(r["weapons"][0], -50)

    def test_both_poles_net_out(self):
        text = "We fight mass surveillance. Civil liberties and digital rights work."
        self.assertEqual(analyze("EFF", "Attorney", text)["privacy"][0], 33)

    def test_plurals_and_punctuation(self):
        self.assertIn("missile", analyze("X", "Y", "Guidance for missiles.")["weapons"][2])
        self.assertIn("oil gas", analyze("X", "Y", "The oil & gas sector")["environment"][2])
        self.assertIn("e cigarette", analyze("X", "Y", "an e-cigarette maker")["harm"][2])

    def test_no_evidence_yields_nothing(self):
        self.assertEqual(analyze("Acme", "Accountant", "Keeps the books."), {})

    def test_benign_text_is_not_flagged(self):
        for name, text in BENIGN.items():
            with self.subTest(name):
                self.assertEqual(analyze("Acme", "Analyst", text), {})

    def test_bds_company_list_is_name_only(self):
        self.assertEqual(match_bds_company("Microsoft"), "Microsoft")
        self.assertEqual(match_bds_company("Teva Pharmaceutical Industries"), "Teva")
        # JD mention must not flag an unrelated employer
        hit = analyze("Acme Soft", "Engineer", "Experience with Microsoft Azure and Google Cloud.")
        self.assertNotIn("bds", hit)

    def test_bds_israel_location_signal(self):
        r = analyze("Local Startup", "Engineer", "Build apps.", location="Tel Aviv, Israel")
        self.assertLessEqual(r["bds"][0], -50)

    def test_bds_stacks_list_hit_with_israel_city(self):
        r = analyze("Teva Pharmaceutical Industries", "Engineer", "Build apps.", location="Tel Aviv, Israel")
        self.assertLessEqual(r["bds"][0], -60)
        evidence = " ".join(r["bds"][2])
        self.assertIn("teva", evidence)
        self.assertTrue("tel aviv" in evidence or "israel" in evidence)

    def test_bds_flags_secondary_israel_cities_without_country_word(self):
        # City-only postings used to slip into the city filter when "Israel" was omitted.
        for loc in ("Rishon LeZion", "Petach Tikva", "Bat Yam", "Herzeliya"):
            with self.subTest(loc=loc):
                r = analyze("Local Startup", "Engineer", "Build apps.", location=loc)
                self.assertLessEqual(r["bds"][0], -50, loc)


if __name__ == "__main__":
    unittest.main()
