"""Tests for speed_schedule.py: throttling download speed at chosen times of day."""
import sys
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import speed_schedule as sched


class ParseAndFormatTimeTests(unittest.TestCase):
    def test_parses_ordinary_times(self) -> None:
        self.assertEqual(sched.parse_time("09:00"), 9 * 60)
        self.assertEqual(sched.parse_time("00:00"), 0)
        self.assertEqual(sched.parse_time("23:59"), 23 * 60 + 59)

    def test_a_single_digit_hour_is_accepted(self) -> None:
        self.assertEqual(sched.parse_time("9:05"), 9 * 60 + 5)

    def test_surrounding_space_is_ignored(self) -> None:
        self.assertEqual(sched.parse_time("  09:00 "), 9 * 60)

    def test_rejects_an_hour_out_of_range(self) -> None:
        with self.assertRaises(ValueError):
            sched.parse_time("24:00")

    def test_rejects_a_minute_out_of_range(self) -> None:
        with self.assertRaises(ValueError):
            sched.parse_time("09:60")

    def test_rejects_garbage(self) -> None:
        for bad in ("", "nine oclock", "9", "9:0", "9:000", "9-00"):
            with self.assertRaises(ValueError):
                sched.parse_time(bad)

    def test_format_time_round_trips_parse_time(self) -> None:
        for text in ("00:00", "09:05", "23:59"):
            self.assertEqual(sched.format_time(sched.parse_time(text)), text)

    def test_format_time_wraps_a_value_past_one_day(self) -> None:
        self.assertEqual(sched.format_time(24 * 60 + 30), "00:30")


class ContainsTests(unittest.TestCase):
    def test_an_ordinary_same_day_window(self) -> None:
        window = sched.SpeedWindow(start_minutes=9 * 60, end_minutes=17 * 60, limit=1000)
        self.assertTrue(sched.contains(window, 9 * 60))         # start is inclusive
        self.assertTrue(sched.contains(window, 12 * 60))
        self.assertFalse(sched.contains(window, 17 * 60))       # end is exclusive
        self.assertFalse(sched.contains(window, 8 * 60 + 59))

    def test_a_window_spanning_midnight(self) -> None:
        window = sched.SpeedWindow(start_minutes=22 * 60, end_minutes=6 * 60, limit=1000)
        self.assertTrue(sched.contains(window, 23 * 60))
        self.assertTrue(sched.contains(window, 0))
        self.assertTrue(sched.contains(window, 5 * 60 + 59))
        self.assertFalse(sched.contains(window, 6 * 60))
        self.assertFalse(sched.contains(window, 21 * 60 + 59))

    def test_equal_start_and_end_covers_the_whole_day(self) -> None:
        window = sched.SpeedWindow(start_minutes=5 * 60, end_minutes=5 * 60, limit=1000)
        for minute in (0, 5 * 60, 23 * 60 + 59):
            self.assertTrue(sched.contains(window, minute))


class ActiveLimitTests(unittest.TestCase):
    def test_outside_every_window_the_default_applies(self) -> None:
        window = sched.SpeedWindow(start_minutes=9 * 60, end_minutes=17 * 60, limit=1000)
        self.assertEqual(sched.active_limit([window], 20 * 60, default_limit=None), None)
        self.assertEqual(sched.active_limit([window], 20 * 60, default_limit=5000), 5000)

    def test_inside_a_window_its_own_limit_applies_regardless_of_the_default(self) -> None:
        window = sched.SpeedWindow(start_minutes=9 * 60, end_minutes=17 * 60, limit=1000)
        self.assertEqual(sched.active_limit([window], 12 * 60, default_limit=5000), 1000)

    def test_a_window_can_pause_downloads_entirely_with_a_zero_limit(self) -> None:
        window = sched.SpeedWindow(start_minutes=9 * 60, end_minutes=17 * 60, limit=0)
        self.assertEqual(sched.active_limit([window], 12 * 60, default_limit=5000), 0)

    def test_a_disabled_window_is_ignored(self) -> None:
        window = sched.SpeedWindow(start_minutes=9 * 60, end_minutes=17 * 60, limit=1000, enabled=False)
        self.assertEqual(sched.active_limit([window], 12 * 60, default_limit=5000), 5000)

    def test_the_first_matching_window_in_list_order_wins_when_several_overlap(self) -> None:
        first = sched.SpeedWindow(start_minutes=9 * 60, end_minutes=17 * 60, limit=1000)
        second = sched.SpeedWindow(start_minutes=0, end_minutes=24 * 60 - 1, limit=2000)
        self.assertEqual(sched.active_limit([first, second], 12 * 60, default_limit=None), 1000)
        self.assertEqual(sched.active_limit([second, first], 12 * 60, default_limit=None), 2000)

    def test_no_windows_at_all_just_uses_the_default(self) -> None:
        self.assertEqual(sched.active_limit([], 12 * 60, default_limit=3000), 3000)


class LoadDumpTests(unittest.TestCase):
    def test_round_trips_through_json(self) -> None:
        windows = [sched.SpeedWindow(start_minutes=60, end_minutes=120, limit=512)]
        self.assertEqual(sched.load(sched.dump(windows)), windows)

    def test_blank_or_garbage_input_loads_as_no_windows(self) -> None:
        self.assertEqual(sched.load(""), [])
        self.assertEqual(sched.load("not json"), [])
        self.assertEqual(sched.load("[1, 2]"), [])


if __name__ == "__main__":
    unittest.main()
