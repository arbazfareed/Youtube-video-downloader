"""Custom extraction rules and table confidence."""
import json
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_custom
import site_export
import site_scraper
from bs4 import BeautifulSoup

HTML = """<html><head><title>Odd shop</title></head><body>
<div class="listing"><div class="x1"><b class="nm">Alpha</b><a class="go" href="/a">see</a><i class="cost">Rs 10</i><img src="/a.jpg"></div>
<div class="x1"><b class="nm">Beta</b><a class="go" href="/b">see</a><i class="cost">Rs 20</i><img src="/b.jpg"></div>
<div class="x1"><b class="nm">Gamma</b><a class="go" href="/c">see</a><i class="cost"></i><img src="/c.jpg"></div></div>
<table><tr><th>City</th><th>Pop</th></tr><tr><td>A</td><td>1</td></tr><tr><td>B</td><td>2</td></tr><tr><td>C</td><td>3</td></tr></table>
</body></html>"""

RULES = """table: Things
items: .x1
Name: .nm
Link: .go @href
Cost: .cost
Photo: img @src
"""


class ParseRulesTests(unittest.TestCase):
    def test_reads_fields_attributes_and_comments(self):
        rules = site_custom.parse_rules("# my rule\n" + RULES)
        self.assertEqual(len(rules), 1)
        self.assertEqual(rules[0].name, "Things")
        self.assertEqual(rules[0].items, ".x1")
        self.assertEqual([(f.name, f.selector, f.attr) for f in rules[0].fields],
                         [("Name", ".nm", ""), ("Link", ".go", "href"), ("Cost", ".cost", ""), ("Photo", "img", "src")])

    def test_fallback_candidates_are_validated_and_empty_candidates_rejected(self):
        parsed = site_custom.parse_rules("Name: .new-name || .old-name")
        self.assertEqual(parsed[0].fields[0].selector, ".new-name || .old-name")
        with self.assertRaises(site_custom.RuleError) as caught:
            site_custom.parse_rules("Name: .new-name || ")
        self.assertIn("cannot be empty", str(caught.exception))

    def test_selector_with_hash_id_is_not_treated_as_a_comment(self):
        rules = site_custom.parse_rules("Title: div #main h1")
        self.assertEqual(rules[0].fields[0].selector, "div #main h1")

    def test_several_rules_separated_by_dashes(self):
        rules = site_custom.parse_rules("table: A\nX: p\n---\ntable: B\nY: h1")
        self.assertEqual([r.name for r in rules], ["A", "B"])

    def test_clear_errors(self):
        for text, fragment in (("hello", "Line 1"), ("table: A", "no fields"), ("Title: div[", "not a valid CSS selector"),
                               ("X: p\nX: h1", "used twice"), ("Title:", "both a name")):
            with self.assertRaises(site_custom.RuleError) as caught:
                site_custom.parse_rules(text)
            self.assertIn(fragment, str(caught.exception), text)

    def test_empty_text_is_no_rules(self):
        self.assertEqual(site_custom.parse_rules("  \n"), [])
        self.assertEqual(site_custom.signature([]), "")


class ApplyRulesTests(unittest.TestCase):
    def test_rules_work_where_automatic_detection_has_no_idea(self):
        page = site_scraper.parse_page(HTML, "http://x.test/", rules=site_custom.parse_rules(RULES))
        custom = page.datasets[0]
        self.assertEqual((custom.name, custom.kind), ("Things", "custom"))
        self.assertEqual(custom.headers, ["Name", "Link", "Cost", "Photo"])
        self.assertEqual(custom.rows[0], ["Alpha", "http://x.test/a", "Rs 10", "http://x.test/a.jpg"])
        self.assertEqual(len(custom.rows), 3)
        self.assertTrue(any(d.kind == "table" for d in page.datasets))          # automatic tables kept by default

    def test_only_my_rules_hides_automatic_tables(self):
        page = site_scraper.parse_page(HTML, "http://x.test/", rules=site_custom.parse_rules(RULES), rules_only=True)
        self.assertEqual([d.kind for d in page.datasets], ["custom"])

    def test_page_level_rule_without_items(self):
        page = site_scraper.parse_page(HTML, "http://x.test/", rules=site_custom.parse_rules("table: T\nHeading: title"), rules_only=True)
        self.assertEqual(page.datasets[0].rows, [["Odd shop"]])

    def test_item_element_itself_can_give_an_attribute(self):
        html = '<ul><li class="r" data-id="7"><b>A</b></li><li class="r" data-id="8"><b>B</b></li></ul>'
        page = site_scraper.parse_page(html, "http://x.test/", rules=site_custom.parse_rules("items: li.r\nId: @data-id\nName: b"), rules_only=True)
        self.assertEqual(page.datasets[0].rows, [["7", "A"], ["8", "B"]])

    def test_no_match_gives_a_helpful_note_not_a_crash(self):
        page = site_scraper.parse_page(HTML, "http://x.test/", rules=site_custom.parse_rules("items: .nothing\nA: b"), rules_only=True)
        self.assertEqual(page.datasets, [])
        self.assertTrue(any("matched nothing" in n for n in page.notes))

    def test_always_empty_field_is_called_out(self):
        page = site_scraper.parse_page(HTML, "http://x.test/", rules=site_custom.parse_rules("items: .x1\nName: .nm\nOops: .typo"), rules_only=True)
        self.assertTrue(any("Oops" in n and "always empty" in n for n in page.notes))

    def test_field_uses_backup_selector_and_reports_fallback(self):
        page = site_scraper.parse_page(
            HTML,
            "http://x.test/",
            rules=site_custom.parse_rules("items: .x1\nName: .missing || .nm"),
            rules_only=True,
        )
        self.assertEqual(page.datasets[0].rows, [["Alpha"], ["Beta"], ["Gamma"]])
        self.assertTrue(any(n.startswith("Fallback selector used: Name") for n in page.notes))

    def test_primary_selector_wins_without_fallback_note(self):
        page = site_scraper.parse_page(
            HTML,
            "http://x.test/",
            rules=site_custom.parse_rules("items: .x1\nName: .nm || .missing"),
            rules_only=True,
        )
        self.assertFalse(any(n.startswith("Fallback selector used:") for n in page.notes))

    def test_javascript_and_data_links_are_not_turned_into_urls(self):
        html = '<a class="a" href="javascript:void(0)">x</a>'
        page = site_scraper.parse_page(html, "http://x.test/", rules=site_custom.parse_rules("items: .a\nL: @href\nT: a"), rules_only=True)
        self.assertEqual(page.datasets[0].rows[0][0], "javascript:void(0)")

    def test_test_button_text(self):
        text = site_custom.test_rules(HTML, "http://x.test/", site_custom.parse_rules(RULES))
        self.assertIn("Things: 3 row(s)", text)
        self.assertIn("Alpha", text)


class ConfidenceTests(unittest.TestCase):
    def test_real_table_scores_higher_than_a_guess_and_has_a_reason(self):
        page = site_scraper.parse_page(HTML, "http://x.test/")
        by_kind = {d.kind: d for d in page.datasets}
        self.assertGreater(by_kind["table"].confidence, 0.7)
        self.assertIn("real table", by_kind["table"].reason)
        if "items" in by_kind:
            self.assertLess(by_kind["items"].confidence, by_kind["table"].confidence)

    def test_mostly_empty_table_is_flagged(self):
        ds = site_scraper.Dataset("T", "table", ["Column 1", "Column 2"], [["", ""], ["x", ""]])
        site_scraper.score_dataset(ds)
        self.assertLess(ds.confidence, 0.4)
        self.assertIn("very few rows", ds.reason)

    def test_confidence_is_in_the_files(self):
        site = site_scraper.SiteData("http://x.test/", pages=[site_scraper.parse_page(HTML, "http://x.test/", rules=site_custom.parse_rules(RULES))])
        site.datasets = site_scraper.merge_datasets(site.pages)
        data = site_export.site_to_dict(site)
        self.assertTrue(all(t["confidence"] is not None for t in data["tables"]))
        with tempfile.TemporaryDirectory() as tmp:
            folder, files = site_export.export_site(site, Path(tmp), ("xlsx", "md"))
            self.assertIn("Confidence", next(f for f in files if f.suffix == ".md").read_text(encoding="utf-8"))

    def test_old_checkpoint_tables_without_confidence_still_load(self):
        ds = site_scraper.Dataset(**{"name": "T", "kind": "table", "headers": ["a"], "rows": [["1"]], "source": ""})
        self.assertEqual(ds.confidence, -1.0)


if __name__ == "__main__":
    unittest.main()
