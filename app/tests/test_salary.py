"""Unit tests for pay parsing/currency (money.py) and text cleaning (textutil.py)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from money import annualize, format_pay, parse_pay, to_usd  # noqa: E402
from textutil import clean_line, fix_text  # noqa: E402


class ParsePayTests(unittest.TestCase):
    def test_usd_ranges(self):
        self.assertEqual(parse_pay("Pay Range: $152,500 — $342,500 USD"), (152500, 342500, "USD"))
        self.assertEqual(parse_pay("$120k - $150k"), (120000, 150000, "USD"))

    def test_shared_suffix_applies_to_both_ends(self):
        self.assertEqual(parse_pay("$120-150k"), (120000, 150000, "USD"))
        self.assertEqual(parse_pay("$120,000-$150k"), (120000, 150000, "USD"))

    def test_hourly_range_annualized_at_both_ends(self):
        self.assertEqual(parse_pay("$15 to $25 per hour"), (31200, 52000, "USD"))
        self.assertEqual(parse_pay("$40/hr to $120/hr"), (83200, 249600, "USD"))

    def test_other_currencies_are_kept_not_dropped(self):
        self.assertEqual(parse_pay("Salary: 180,000 SGD"), (180000, 180000, "SGD"))
        self.assertEqual(parse_pay("Salary: £60,000"), (60000, 60000, "GBP"))
        self.assertEqual(parse_pay("€55,000 - €65,000 per year"), (55000, 65000, "EUR"))
        self.assertEqual(parse_pay("AUD 130,000"), (130000, 130000, "AUD"))
        self.assertEqual(parse_pay("120,000 - 150,000 CAD"), (120000, 150000, "CAD"))

    def test_bare_numbers_and_non_base_pay_ignored(self):
        self.assertEqual(parse_pay("Salary: 165,000.00"), (None, None, None))  # no currency stated
        self.assertEqual(parse_pay("401k match, 5 years experience"), (None, None, None))
        self.assertEqual(parse_pay("We raised $85 million; stipend $500."), (None, None, None))
        self.assertEqual(parse_pay("OTE: AUD 250,000"), (None, None, None))
        self.assertEqual(parse_pay("€57,000 base with on target earnings at €114,000"), (57000, 57000, "EUR"))
        self.assertEqual(parse_pay("Salary: $150,000–$250,000 USD - $20,000 signing bonus"), (150000, 250000, "USD"))
        self.assertEqual(parse_pay("$150k base + bonus"), (150000, 150000, "USD"))
        self.assertEqual(parse_pay("rates $90-$150+/hr"), (187200, 312000, "USD"))
        self.assertEqual(parse_pay(None), (None, None, None))

    def test_conversion_helpers(self):
        self.assertAlmostEqual(to_usd(100_000, "GBP"), 130_000)
        self.assertEqual(to_usd(50_000, None), 50_000)
        self.assertEqual(annualize(25, "hourly"), 52_000)
        self.assertEqual(annualize(9_000, "monthly"), 108_000)

    def test_format_pay(self):
        self.assertEqual(format_pay(120000, 150000, "USD"), "$120k–$150k")
        self.assertEqual(format_pay(60000, 60000, "GBP"), "£60k")
        self.assertEqual(format_pay(None, 130000, None), "$130k")  # legacy rows: NULL currency = USD
        self.assertEqual(format_pay(130000, 150000, "CHF"), "CHF 130k–150k")
        self.assertEqual(format_pay(None, None, "EUR"), "")


class TextCleanTests(unittest.TestCase):
    def test_entities_and_mojibake(self):
        self.assertEqual(clean_line("Transportation Partners &amp; Logistics"), "Transportation Partners & Logistics")
        self.assertEqual(clean_line("MecÃ¡nico Automotriz"), "Mecánico Automotriz")
        self.assertEqual(clean_line("Oracle Lead â\x80\x94 Logistics"), "Oracle Lead — Logistics")
        self.assertEqual(clean_line("It’s â€™ fine"), "It’s ’ fine")
        self.assertEqual(clean_line("IslÄ\x81mÄ\x81bÄ\x81d"), "Islāmābād")
        self.assertEqual(clean_line("Ã¢Â\x9cÂ\x85 Bid"), "✅ Bid")  # encoded twice

    def test_truncated_garbage_dropped_and_clean_text_untouched(self):
        self.assertEqual(clean_line("Representative Attributeâ\x84"), "Representative Attribute")
        self.assertEqual(clean_line("Café Señor — 日本語"), "Café Señor — 日本語")

    def test_whitespace_and_invisible(self):
        self.assertEqual(clean_line("Senior\u202fPiping\xa0Designer\u200b "), "Senior Piping Designer")
        self.assertEqual(fix_text("line one\n\nline\u00a0two"), "line one\n\nline two")


if __name__ == "__main__":
    unittest.main()
