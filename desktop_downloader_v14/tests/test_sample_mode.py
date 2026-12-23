"""Sample mode must be small, and must not disturb real runs."""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_history
import site_sample


class SampleModeTests(unittest.TestCase):
    base = {"url": "http://x.test/", "follow": "site", "max_pages": 5000, "repeat": "Every day", "formats": ["xlsx"]}

    def test_limits_pages_and_turns_off_repeating(self):
        sample = site_sample.apply_sample_mode(self.base)
        self.assertEqual(sample["max_pages"], site_sample.SAMPLE_PAGES)
        self.assertEqual(sample["repeat"], "Don't repeat")
        self.assertTrue(sample["sample"])

    def test_sample_limit_can_be_selected_from_ten_to_twenty_five(self):
        self.assertEqual(site_sample.apply_sample_mode(self.base, 17)["max_pages"], 17)
        self.assertEqual(site_sample.apply_sample_mode(self.base, 25)["max_pages"], 25)
        self.assertEqual(site_sample.apply_sample_mode(self.base, 3)["max_pages"], site_sample.MIN_SAMPLE_PAGES)
        self.assertEqual(site_sample.apply_sample_mode({**self.base, "max_pages": 8}, 20)["max_pages"], 8)

    def test_does_not_change_the_original_settings(self):
        site_sample.apply_sample_mode(self.base)
        self.assertEqual(self.base["max_pages"], 5000)
        self.assertEqual(self.base["repeat"], "Every day")
        self.assertNotIn("sample", self.base)

    def test_never_raises_a_smaller_limit(self):
        self.assertEqual(site_sample.apply_sample_mode({**self.base, "max_pages": 3})["max_pages"], 3)
        self.assertEqual(site_sample.apply_sample_mode({**self.base, "max_pages": 0})["max_pages"], 1)

    def test_resume_file_is_separate_from_the_full_runs(self):
        sample = site_sample.apply_sample_mode(self.base)
        self.assertNotEqual(site_sample.checkpoint_name("abc", sample), site_sample.checkpoint_name("abc", self.base))
        self.assertEqual(site_sample.checkpoint_name("abc", self.base), "abc.json")

    def test_history_never_compares_a_sample_with_a_full_run(self):
        sample = site_sample.apply_sample_mode(self.base)
        full = site_history.config_key(self.base["url"], "site", self.base["max_pages"])
        small = site_history.config_key(sample["url"], "site", sample["max_pages"])
        self.assertNotEqual(full, small)


if __name__ == "__main__":
    unittest.main()
