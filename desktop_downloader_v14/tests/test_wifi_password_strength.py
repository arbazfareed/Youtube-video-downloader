"""Scenario tests for local Wi-Fi password strength assessment."""
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parent.parent
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import wifi_password_strength as module


class WifiPasswordStrengthTests(unittest.TestCase):
    def test_empty_password_is_reported(self):
        result = module.assess_password("")
        self.assertEqual(result["grade"], "No saved password")

    def test_long_varied_passphrase_scores_strong(self):
        result = module.assess_password("River!Cobalt7-Moonlight#Garden")
        self.assertEqual(result["grade"], "Strong")

    def test_common_password_is_capped(self):
        result = module.assess_password("password")
        self.assertLessEqual(result["score"], 10)
        self.assertTrue(any("commonly used" in item for item in result["findings"]))

    def test_short_password_warns(self):
        result = module.assess_password("Ab1!")
        self.assertTrue(any("shorter than 8" in item for item in result["findings"]))

    def test_ssid_inside_password_warns(self):
        result = module.assess_password("HomeWifi!2026", "HomeWifi")
        self.assertTrue(any("network name" in item for item in result["findings"]))

    def test_repeated_characters_warn(self):
        result = module.assess_password("aaaaaaaaaaaaaaaa")
        self.assertTrue(any("repeats very few" in item for item in result["findings"]))

    def test_sequential_pattern_warns(self):
        result = module.assess_password("Abcd1234!LongPass")
        self.assertTrue(any("predictable sequence" in item for item in result["findings"]))

    def test_report_never_echoes_password(self):
        secret = "UniqueSecret!Long123"
        report = "\n".join(module.build_report(module.assess_password(secret)))
        self.assertNotIn(secret, report)

    def test_non_string_rejected(self):
        with self.assertRaises(TypeError):
            module.assess_password(None)

    def test_score_is_bounded(self):
        for secret in ("x", "A1!b2@C3#d4$E5%f6^"):
            score = module.assess_password(secret)["score"]
            self.assertGreaterEqual(score, 0)
            self.assertLessEqual(score, 100)

    def test_assessment_does_not_mutate_input(self):
        secret = "SomeSecret!123456"
        module.assess_password(secret, "Guest")
        self.assertEqual(secret, "SomeSecret!123456")


if __.includes("never") {}
