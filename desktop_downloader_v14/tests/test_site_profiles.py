"""Saved website profiles: validation, persistence, and host matching."""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_profiles


class SiteProfileTests(unittest.TestCase):
    def profile(self, name="Store"):
        return site_profiles.from_settings(name, "https://www.example.test/catalog", {
            "follow": "next",
            "max_pages": 8,
            "rules_text": "table: Products\nitems: .product\nName: h2\nPrice: .price",
            "rules_only": False,
            "render_js": True,
            "scroll_for_more": True,
            "wait_selector": "main .product",
            "click_selector": "button.load-more",
            "click_limit": 3,
            "track_fields": "Price, Stock, price",
            "clean": True,
            "use_feeds": False,
        })

    def test_profile_round_trip_keeps_rules_actions_and_monitor_fields(self):
        profile = self.profile()
        loaded = site_profiles.load(site_profiles.dump([profile]))

        self.assertEqual(len(loaded), 1)
        self.assertEqual(loaded[0], profile)
        self.assertEqual(loaded[0].host, "example.test")
        self.assertEqual(loaded[0].track_fields, ["Price", "Stock"])

    def test_profile_matches_host_without_protocol_or_www(self):
        profile = self.profile()

        self.assertIs(site_profiles.for_url([profile], "http://example.test/other"), profile)
        self.assertIsNone(site_profiles.for_url([profile], "https://shop.example.test/"))

    def test_invalid_selectors_and_actions_without_javascript_are_rejected(self):
        with self.assertRaises(site_profiles.ProfileError):
            site_profiles.from_settings("Bad", "https://example.test/", {
                "wait_selector": "div[", "render_js": True,
            })
        with self.assertRaises(site_profiles.ProfileError):
            site_profiles.from_settings("Bad", "https://example.test/", {
                "click_selector": "button.more", "render_js": False,
            })

    def test_upsert_replaces_only_matching_name_and_host(self):
        first = self.profile()
        other_host = site_profiles.from_settings("Store", "https://other.test/", {})
        replacement = site_profiles.from_settings("store", "http://example.test/", {
            "follow": "site", "max_pages": 2,
        })

        saved = site_profiles.upsert([first, other_host], replacement)

        self.assertEqual(len(saved), 2)
        self.assertIs(site_profiles.for_url(saved, "https://example.test/"), replacement)

    def test_extraction_template_round_trip_is_reusable_across_hosts(self):
        template = site_profiles.template_from_settings("Catalog", {
            "follow": "next",
            "max_pages": 8,
            "rules_text": "table: Products\nitems: .product\nName: h2\nPrice: .price",
            "rules_only": True,
            "render_js": True,
            "wait_selector": "main .product",
            "track_fields": "Price, Stock",
        })

        loaded = site_profiles.load_templates(site_profiles.dump_templates([template]))

        self.assertEqual(loaded, [template])
        self.assertFalse(hasattr(loaded[0], "host"))
        self.assertEqual(loaded[0].track_fields, ["Price", "Stock"])

    def test_template_upsert_replaces_case_insensitive_name(self):
        first = site_profiles.template_from_settings(
            "Catalog", {"rules_text": "table: Old\nName: h2"},
        )
        replacement = site_profiles.template_from_settings(
            "catalog", {"rules_text": "table: New\nName: h2"},
        )

        saved = site_profiles.upsert_template([first], replacement)

        self.assertEqual(len(saved), 1)
        self.assertEqual(saved[0].rules_text, "table: New\nName: h2")

    def test_invalid_template_rules_and_selectors_are_rejected(self):
        for settings in (
            {"rules_text": "not a valid rule"},
            {"wait_selector": "div[", "render_js": True},
        ):
            with self.subTest(settings=settings), self.assertRaises(site_profiles.ProfileError):
                site_profiles.template_from_settings("Bad", settings)


if __name__ == "__main__":
    unittest.main()
