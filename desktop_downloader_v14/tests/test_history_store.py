import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from history_store import DownloadHistory


class SettingUpdateTests(unittest.TestCase):
    def test_update_setting_reads_and_writes_atomically(self):
        with tempfile.TemporaryDirectory() as temporary:
            history = DownloadHistory(Path(temporary) / "history.sqlite3")
            history.set_setting("counter", "1")

            value = history.update_setting(
                "counter", lambda current: str(int(current) + 1),
            )

            self.assertEqual(value, "2")
            self.assertEqual(history.get_setting("counter"), "2")

    def test_update_setting_uses_default_for_missing_key(self):
        with tempfile.TemporaryDirectory() as temporary:
            history = DownloadHistory(Path(temporary) / "history.sqlite3")

            value = history.update_setting(
                "counter", lambda current: str(int(current) + 1), default="4",
            )

            self.assertEqual(value, "5")
            self.assertEqual(history.get_setting("counter"), "5")

    def test_concurrent_updates_from_separate_instances_do_not_lose_changes(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "history.sqlite3"
            history = DownloadHistory(database)
            other_history = DownloadHistory(database)
            history.set_setting("counter", "0")

            def increment(store):
                for _ in range(25):
                    store.update_setting(
                        "counter", lambda current: str(int(current) + 1),
                    )

            with ThreadPoolExecutor(max_workers=2) as workers:
                list(workers.map(increment, (history, other_history)))

            self.assertEqual(history.get_setting("counter"), "50")

    def test_failed_update_leaves_the_original_setting_unchanged(self):
        with tempfile.TemporaryDirectory() as temporary:
            history = DownloadHistory(Path(temporary) / "history.sqlite3")
            history.set_setting("counter", "1")

            def fail(_current):
                raise ValueError("abort update")

            with self.assertRaisesRegex(ValueError, "abort update"):
                history.update_setting("counter", fail)

            self.assertEqual(history.get_setting("counter"), "1")


if __name__ == "__main__":
    unittest.main()
