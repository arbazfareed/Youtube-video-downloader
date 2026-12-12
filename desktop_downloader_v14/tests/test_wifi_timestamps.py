"""wifi_timestamps.normalize_timestamp: a timestamp with an explicit timezone must be kept in that
timezone, not silently converted to whatever zone the machine running the code happens to be in."""
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from wifi_timestamps import normalize_timestamp


class NormalizeTimestampTests(unittest.TestCase):
    def test_an_explicit_utc_timestamp_is_kept_as_utc(self):
        moment = datetime(2026, 1, 1, 12, 30, 0, tzinfo=timezone.utc)
        self.assertTrue(normalize_timestamp(moment).endswith("+00:00"))

    def test_an_explicit_timestamp_in_another_zone_keeps_its_own_offset(self):
        """This is the actual bug: the old code called a bare .astimezone(), which converts an
        already-aware datetime to the *local* zone instead of leaving it alone."""
        pacific = timezone(timedelta(hours=-8))
        moment = datetime(2026, 1, 1, 4, 0, 0, tzinfo=pacific)
        self.assertEqual(normalize_timestamp(moment), "2026-01-01T04:00:00-08:00")

    def test_a_naive_timestamp_gets_the_local_offset_attached(self):
        naive = datetime(2026, 1, 1, 12, 0, 0)
        result = normalize_timestamp(naive)
        local_offset = datetime(2026, 1, 1, 12, 0, 0).astimezone().isoformat(timespec="seconds")
        self.assertEqual(result, local_offset)

    def test_no_timestamp_given_uses_now_in_the_local_zone(self):
        result = normalize_timestamp(None)
        # Must parse back as a timezone-aware moment close to "now".
        parsed = datetime.fromisoformat(result)
        self.assertIsNotNone(parsed.tzinfo)
        self.assertLess(abs((datetime.now().astimezone() - parsed).total_seconds()), 5)

    def test_seconds_precision_only_no_microseconds(self):
        moment = datetime(2026, 1, 1, 12, 0, 0, 123456, tzinfo=timezone.utc)
        self.assertEqual(normalize_timestamp(moment), "2026-01-01T12:00:00+00:00")


if __name__ == "__main__":
    unittest.main()
