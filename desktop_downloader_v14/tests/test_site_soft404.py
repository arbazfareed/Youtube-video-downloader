"""Soft-404 / blocked / anti-bot-challenge / empty-shell page detection (site_soft404.py).

Confirmed gap from the website scraper audit: a page that answers with HTTP 200 but is, in
substance, a "page not found", an access-denied response, a challenge screen, or an empty shell
used to be treated as perfectly good data. These tests cover every category, the conservative
guards that keep a normal page from being misclassified, and that a real error status is never
reinterpreted here (it is already handled as a real failure elsewhere).
"""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_soft404 as sf


class ClassifyTests(unittest.TestCase):
    def test_a_real_error_status_is_left_alone(self) -> None:
        # A genuine 404/403/etc. is already a real failure elsewhere; guessing here would be redundant.
        self.assertIsNone(sf.classify("Page Not Found", "We could not find that page.", 404))
        self.assertIsNone(sf.classify("Access Denied", "Access Denied", 403))

    def test_an_ordinary_page_is_not_flagged(self) -> None:
        self.assertIsNone(sf.classify(
            "Demo Shop - Laptops",
            "Browse our range of laptops with free shipping on every order over $500.",
            200,
        ))

    def test_soft_404_by_title_is_flagged_even_on_a_long_page(self) -> None:
        verdict = sf.classify("404 - Page Not Found", "filler " * 500, 200)
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict.category, "soft_404")
        self.assertIn("page not found", verdict.note.lower())

    def test_soft_404_by_body_text_only_counts_on_a_short_page(self) -> None:
        short = sf.classify("Oops", "Sorry, we could not find that page. It may have moved.", 200)
        self.assertIsNotNone(short)
        self.assertEqual(short.category, "soft_404")

        long_article = sf.classify(
            "How HTTP status codes work",
            "This article explains status codes. " * 40
            + "For example, a server might say the page could not be found when it really means something else. "
            + "There is much more nuance to discuss here. " * 20,
            200,
        )
        self.assertIsNone(long_article)

    def test_blocked_phrase_is_flagged(self) -> None:
        verdict = sf.classify("Access Denied", "Access Denied\nYou don't have permission to access this resource.", 200)
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict.category, "blocked")

    def test_challenge_phrase_is_flagged(self) -> None:
        verdict = sf.classify(
            "Just a moment...",
            "Checking your browser before accessing example.com. This process is automatic. "
            "Please enable JavaScript and cookies to continue.",
            200,
        )
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict.category, "challenge")

    def test_bare_captcha_word_only_counts_on_a_short_page(self) -> None:
        short = sf.classify("Security check", "Please complete the captcha below to continue.", 200)
        self.assertIsNotNone(short)
        self.assertEqual(short.category, "challenge")

    def test_captcha_mentioned_in_a_long_real_article_is_not_flagged(self) -> None:
        verdict = sf.classify(
            "How CAPTCHA works",
            "A captcha is a challenge used to tell humans and bots apart. " * 60,
            200,
        )
        self.assertIsNone(verdict)

    def test_empty_shell_with_no_title_and_almost_no_text_is_flagged(self) -> None:
        verdict = sf.classify("", "   ", 200)
        self.assertIsNotNone(verdict)
        self.assertEqual(verdict.category, "empty_shell")

    def test_a_short_page_with_a_title_is_not_an_empty_shell(self) -> None:
        # Many perfectly real pages are short (a contact page, a redirect stub); only the
        # combination of no title AND almost no text should ever count.
        self.assertIsNone(sf.classify("Contact us", "Call 555-0100.", 200))

    def test_labels_cover_every_category_including_blank(self) -> None:
        self.assertEqual(sf.LABELS[""], "")
        for category in ("soft_404", "blocked", "challenge", "empty_shell"):
            with self.subTest(category=category):
                self.assertTrue(sf.LABELS[category])


if __name__ == "__main__":
    unittest.main()
