"""Headless unattended schedule execution and Task Scheduler command tests."""

import json
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from pathlib import Path
from unittest import mock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

import site_schedule
import site_schedule_runner
import site_task_scheduler
import launch
from history_store import DownloadHistory


class SiteScheduleRunnerTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.history = DownloadHistory(
            Path(self.temporary.name) / "history.sqlite3",
        )
        license_patch = mock.patch(
            "site_schedule_runner.read_status",
            return_value=SimpleNamespace(has_feature=lambda feature: feature == "unattended_scheduler"),
        )
        license_patch.start()
        self.addCleanup(license_patch.stop)
        self.schedule = site_schedule.Schedule(
            url="https://example.test/catalog",
            folder=self.temporary.name,
            formats=["json"],
            every_minutes=60,
            next_run=100,
        )
        self.history.set_setting(
            site_schedule.SETTING_KEY, site_schedule.dump([self.schedule]),
        )
        self.history.set_setting(site_schedule.TASK_ENABLED_KEY, "1")
        self.logging_patch = mock.patch(
            "site_schedule_runner._configure_logging",
        )
        self.logging_patch.start()
        self.addCleanup(self.logging_patch.stop)

    def test_disabled_task_does_not_run_due_schedules(self):
        self.history.set_setting(site_schedule.TASK_ENABLED_KEY, "0")
        execute = mock.Mock()

        result = site_schedule_runner.run_due_schedules(
            self.history, now=100, execute=execute,
        )

        self.assertEqual(result, 0)
        execute.assert_not_called()

    def test_due_schedule_runs_and_persists_snapshot_and_next_run(self):
        snapshot = str(Path(self.temporary.name) / "snapshot.json")
        execute = mock.Mock(return_value=("2 new, 0 gone, 0 changed", snapshot))

        result = site_schedule_runner.run_due_schedules(
            self.history, now=100, execute=execute,
        )

        self.assertEqual(result, 0)
        execute.assert_called_once()
        saved = site_schedule.load(
            self.history.get_setting(site_schedule.SETTING_KEY),
        )[0]
        self.assertEqual(saved.last_run, 100)
        self.assertEqual(saved.next_run, 3700)
        self.assertEqual(saved.last_result, "2 new, 0 gone, 0 changed")
        self.assertEqual(saved.last_json, snapshot)

    def test_market_watch_no_change_does_not_send_generic_change_alert(self):
        execute = mock.Mock(
            return_value=(
                "No changes; Market Watch: 1 product(s) checked; no price or availability changes.",
                "",
            ),
        )
        with mock.patch("site_schedule_runner.automation_alerts.send_alert") as send_alert:
            site_schedule_runner.run_due_schedules(
                self.history, now=100, execute=execute,
            )

        send_alert.assert_not_called()

    def test_failed_schedule_is_reported_and_retried_at_next_interval(self):
        execute = mock.Mock(side_effect=ValueError("network unavailable"))

        with mock.patch.object(site_schedule_runner.LOGGER, "error"):
            result = site_schedule_runner.run_due_schedules(
                self.history, now=100, execute=execute,
            )

        self.assertEqual(result, 1)
        saved = site_schedule.load(
            self.history.get_setting(site_schedule.SETTING_KEY),
        )[0]
        self.assertIn("Failed: ValueError: network unavailable", saved.last_result)
        self.assertEqual(saved.next_run, 3700)

    def test_failed_schedule_retries_before_reporting_failure(self):
        self.schedule.retry_count = 2
        self.history.set_setting(
            site_schedule.SETTING_KEY,
            site_schedule.dump([self.schedule]),
        )
        execute = mock.Mock(
            side_effect=[
                ValueError("temporary failure"),
                ValueError("temporary failure"),
                ("No changes", ""),
            ],
        )

        with mock.patch("site_schedule_runner.time.sleep"):
            result = site_schedule_runner.run_due_schedules(
                self.history, now=100, execute=execute,
            )

        self.assertEqual(result, 0)
        self.assertEqual(execute.call_count, 3)

    def test_unattended_runner_requires_premium_license(self):
        with mock.patch(
            "site_schedule_runner.read_status",
            return_value=SimpleNamespace(has_feature=lambda feature: False),
        ):
            result = site_schedule_runner.run_due_schedules(
                self.history,
                now=100,
                execute=mock.Mock(),
            )

        self.assertEqual(result, 2)

    def test_completed_run_does_not_restore_a_schedule_removed_during_crawl(self):
        def remove_schedule(_schedule):
            self.history.set_setting(site_schedule.SETTING_KEY, "[]")
            return "Saved", ""

        result = site_schedule_runner.run_due_schedules(
            self.history, now=100, execute=remove_schedule,
        )

        self.assertEqual(result, 0)
        self.assertEqual(
            site_schedule.load(
                self.history.get_setting(site_schedule.SETTING_KEY),
            ),
            [],
        )

    def test_overlapping_runner_invocation_is_skipped_while_lock_is_held(self):
        execute = mock.Mock()

        with site_schedule_runner.exclusive_run_lock(self.history) as acquired:
            self.assertTrue(acquired)
            result = site_schedule_runner.run_due_schedules(
                self.history, now=100, execute=execute,
            )

        self.assertEqual(result, 0)
        execute.assert_not_called()

    def test_execute_schedule_reuses_scraper_and_writes_snapshot_and_diff(self):
        output = Path(self.temporary.name) / "run-output"
        output.mkdir()
        previous = Path(self.temporary.name) / "previous.json"
        previous.write_text("{}", encoding="utf-8")
        self.schedule.last_json = str(previous)
        site = SimpleNamespace(
            datasets=[object()],
            pages=[],
            notes=[],
        )
        with (
            mock.patch(
                "site_schedule_runner.site_custom.parse_rules",
                return_value=[],
            ),
            mock.patch(
                "site_schedule_runner.site_sample.checkpoint_name",
                return_value="checkpoint.json",
            ),
            mock.patch(
                "site_schedule_runner.site_scraper.load_conditional_cache",
                return_value=({}, {}),
            ),
            mock.patch(
                "site_schedule_runner.site_scraper.scrape",
                return_value=site,
            ) as scrape,
            mock.patch("site_schedule_runner.site_scraper.save_conditional_cache"),
            mock.patch(
                "site_schedule_runner.site_export.export_site",
                return_value=(output, []),
            ),
            mock.patch(
                "site_schedule_runner.site_export.site_to_dict",
                return_value={"tables": []},
            ),
            mock.patch(
                "site_schedule_runner.site_schedule.diff_tables",
                return_value=[],
            ) as diff_tables,
            mock.patch(
                "site_schedule_runner.site_schedule.write_change_report",
            ) as write_report,
            mock.patch(
                "site_schedule_runner.site_schedule.summarize",
                return_value="No changes",
            ),
        ):
            result, snapshot = site_schedule_runner.execute_schedule(self.schedule)

        self.assertEqual(result, "No changes")
        self.assertEqual(snapshot, str(output / "snapshot.json"))
        self.assertEqual(json.loads(Path(snapshot).read_text(encoding="utf-8")), {"tables": []})
        self.assertEqual(
            scrape.call_args.kwargs["checkpoint_path"],
            str(Path(self.temporary.name) / ".site_checkpoints" / "checkpoint.json"),
        )
        diff_tables.assert_called_once_with(
            {}, {"tables": []}, track_fields=self.schedule.track_fields,
        )
        write_report.assert_called_once()

    def test_execute_schedule_records_market_watch_snapshot(self):
        output = Path(self.temporary.name) / "market-output"
        output.mkdir()
        self.schedule.market_watch = {
            "table": "Products",
            "product_field": "SKU",
            "price_field": "Price",
            "availability_field": "",
            "currency": "USD",
            "target_price": "10",
        }
        snapshot_data = {
            "tables": [{
                "name": "Products",
                "columns": ["SKU", "Price"],
                "rows": [{"SKU": "SKU-1", "Price": "12"}],
            }],
        }
        site = SimpleNamespace(datasets=[object()], pages=[], notes=[])
        with (
            mock.patch(
                "site_schedule_runner.read_status",
                return_value=SimpleNamespace(
                    has_feature=lambda feature: feature == "premium_monitoring",
                ),
            ),
            mock.patch("site_schedule_runner.site_custom.parse_rules", return_value=[]),
            mock.patch("site_schedule_runner.site_sample.checkpoint_name", return_value="checkpoint.json"),
            mock.patch("site_schedule_runner.site_scraper.load_conditional_cache", return_value=({}, {})),
            mock.patch("site_schedule_runner.site_scraper.scrape", return_value=site),
            mock.patch("site_schedule_runner.site_scraper.save_conditional_cache"),
            mock.patch("site_schedule_runner.site_export.export_site", return_value=(output, [])),
            mock.patch("site_schedule_runner.site_export.site_to_dict", return_value=snapshot_data),
        ):
            result, _snapshot = site_schedule_runner.execute_schedule(
                self.schedule, history=self.history,
            )

        self.assertIn("Market Watch: 1 product(s) checked", result)
        self.assertTrue(
            Path(self.temporary.name, ".market-watch.sqlite3").is_file(),
        )

    def test_execute_schedule_converts_linked_assets_when_enabled(self):
        output = Path(self.temporary.name) / "markdown-output"
        output.mkdir()
        asset = output / "files" / "data.json"
        self.schedule.markdown_assets = True
        site = SimpleNamespace(datasets=[object()], pages=[], notes=[])
        conversion = SimpleNamespace(
            files=[],
            problems=[],
            combined_file=output / "markdown" / "combined.md",
        )
        with (
            mock.patch("site_schedule_runner.site_custom.parse_rules", return_value=[]),
            mock.patch(
                "site_schedule_runner.site_sample.checkpoint_name",
                return_value="checkpoint.json",
            ),
            mock.patch(
                "site_schedule_runner.site_scraper.load_conditional_cache",
                return_value=({}, {}),
            ),
            mock.patch("site_schedule_runner.site_scraper.scrape", return_value=site),
            mock.patch("site_schedule_runner.site_scraper.save_conditional_cache"),
            mock.patch(
                "site_schedule_runner.site_export.export_site",
                return_value=(output, []),
            ),
            mock.patch(
                "site_schedule_runner.site_export.site_to_dict",
                return_value={"tables": []},
            ),
            mock.patch(
                "site_schedule_runner.site_assets.save_assets",
                return_value=([asset], []),
            ) as save_assets,
            mock.patch("file_markdown.convert_files", return_value=conversion) as convert,
        ):
            result, _snapshot = site_schedule_runner.execute_schedule(self.schedule)

        save_assets.assert_called_once_with(site, output, images=True, documents=True)
        convert.assert_called_once_with([asset], output)
        self.assertEqual(result, "First run (nothing to compare yet)")


class TaskSchedulerCommandTests(unittest.TestCase):
    def test_runner_command_quotes_paths_and_uses_headless_argument(self):
        command = site_task_scheduler.build_runner_command(
            r"C:\Program Files\Python\python.exe",
            launcher=r"C:\Users\Example\Smart Downloader\launch.py",
            pythonw=r"C:\Program Files\Python\pythonw.exe",
        )

        self.assertEqual(
            command,
            '"C:\\Program Files\\Python\\pythonw.exe" '
            '"C:\\Users\\Example\\Smart Downloader\\launch.py" '
            "--run-due-site-schedules",
        )

    def test_frozen_runner_command_invokes_application_executable(self):
        command = site_task_scheduler.build_runner_command(
            r"C:\Apps\Smart Downloader\SmartDownloader.exe",
            frozen=True,
        )

        self.assertEqual(
            command,
            '"C:\\Apps\\Smart Downloader\\SmartDownloader.exe" '
            "--run-due-site-schedules",
        )

    def test_register_creates_a_minute_task_for_the_signed_in_user(self):
        completed = subprocess.CompletedProcess([], 0, "", "")
        with (
            mock.patch.object(site_task_scheduler, "os", SimpleNamespace(name="nt")),
            mock.patch(
                "site_task_scheduler._run_schtasks",
                return_value=completed,
            ) as run,
        ):
            site_task_scheduler.register_task()

        arguments = run.call_args.args[0]
        self.assertEqual(arguments[arguments.index("/SC") + 1], "MINUTE")
        self.assertIn("/IT", arguments)
        self.assertIn("/RL", arguments)
        self.assertEqual(arguments[arguments.index("/RL") + 1], "LIMITED")
        self.assertIn(site_task_scheduler.RUN_ARGUMENT, arguments[arguments.index("/TR") + 1])

    def test_launcher_runs_headless_scheduler_without_opening_the_gui(self):
        with (
            mock.patch.object(
                sys, "argv",
                ["launch.py", site_task_scheduler.RUN_ARGUMENT],
            ),
            mock.patch(
                "site_schedule_runner.main",
                return_value=0,
            ) as run,
        ):
            self.assertEqual(launch.main(), 0)

        run.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
