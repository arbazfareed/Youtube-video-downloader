"""Headless runner for unattended site schedules."""

from __future__ import annotations

import hashlib
import json
import logging
import os
import time
from collections.abc import Callable, Generator
from contextlib import contextmanager
from logging.handlers import RotatingFileHandler
from pathlib import Path

import site_assets
import site_custom
import site_export
import site_sample
import site_schedule
import site_scraper
import automation_alerts
import market_watch
import professional_reports
import site_export
from license_manager import read_status
from history_store import DownloadHistory
from site_schedule import Schedule


LOGGER = logging.getLogger("site_schedule_runner")


class RunSkipped:
    """A GUI schedule tick that found another process already running a crawl."""


def execute_schedule(
    schedule: Schedule,
    history: DownloadHistory | None = None,
) -> tuple[str, str]:
    """Run one schedule without requiring Tk or GUI callbacks."""
    watch_history: DownloadHistory | None = None
    if schedule.market_watch:
        watch_history = history or DownloadHistory()
        if not read_status(watch_history).has_feature("premium_monitoring"):
            raise PermissionError("Market Watch requires a premium_monitoring license.")
    settings = {
        "url": schedule.url,
        "folder": Path(schedule.folder),
        "formats": schedule.formats,
        "follow": schedule.follow,
        "max_pages": schedule.max_pages,
        "respect_robots": schedule.respect_robots,
        "render_js": schedule.render_js,
        "scroll_for_more": schedule.scroll_for_more,
        "wait_selector": schedule.wait_selector,
        "click_selector": schedule.click_selector,
        "click_limit": schedule.click_limit,
        "track_fields": schedule.track_fields,
        "rules_text": schedule.rules_text,
        "rules_only": schedule.rules_only,
        "clean": schedule.clean,
        "use_feeds": schedule.use_feeds,
    }
    rules = site_custom.parse_rules(schedule.rules_text)
    checkpoint_name = site_sample.checkpoint_name(
        hashlib.sha256(schedule.url.encode("utf-8")).hexdigest()[:24],
        settings,
    )
    checkpoint = (
        Path(schedule.folder) / ".site_checkpoints" / checkpoint_name
    )
    conditional_cache = checkpoint.with_name(
        checkpoint.stem + ".conditional.json",
    )
    conditional, previous_pages = site_scraper.load_conditional_cache(
        str(conditional_cache),
    )
    site = site_scraper.scrape(
        schedule.url,
        follow=schedule.follow,
        max_pages=schedule.max_pages,
        respect_robots=schedule.respect_robots,
        render_js=schedule.render_js,
        scroll_for_more=schedule.scroll_for_more,
        wait_selector=schedule.wait_selector,
        click_selector=schedule.click_selector,
        click_limit=schedule.click_limit,
        checkpoint_path=str(checkpoint),
        rules=rules or None,
        rules_only=schedule.rules_only,
        clean=schedule.clean,
        use_feeds=schedule.use_feeds,
        conditional=conditional or None,
        previous_pages=previous_pages or None,
    )
    site_scraper.save_conditional_cache(str(conditional_cache), site)
    if not (site.datasets or any(page.text for page in site.pages)):
        from site_scraper import ScrapeError

        raise ScrapeError(
            " ".join(site.notes) or "No readable data was found on this page.",
            "empty",
        )

    folder, _files = site_export.export_site(
        site, Path(schedule.folder), schedule.formats,
    )
    professional_files: list[Path] = []
    if schedule.professional_reports:
        report_history = history or DownloadHistory()
        license_status = read_status(report_history)
        if not license_status.has_feature("professional_exports"):
            LOGGER.warning(
                "Professional report generation skipped: professional_exports license required."
            )
        else:
            report_settings = professional_reports.load_settings(report_history)
            report_settings.selected_template = schedule.report_template
            professional_files = professional_reports.export_professional_report(
                site,
                folder,
                report_settings,
                formats=schedule.report_formats,
            )
    markdown_note = ""
    if schedule.markdown_assets:
        saved_assets, asset_problems = site_assets.save_assets(
            site, folder, images=True, documents=True,
        )
        if saved_assets:
            from file_markdown import convert_files

            conversion = convert_files(saved_assets, folder)
            if conversion.problems:
                markdown_note = (
                    f"; {len(conversion.problems)} asset(s) could not be converted; "
                    f"see {conversion.combined_file.name}"
                )
        else:
            markdown_note = "; no linked assets were available for Markdown conversion"
        if asset_problems:
            markdown_note += f"; {len(asset_problems)} linked asset(s) could not be downloaded"
    snapshot = folder / "snapshot.json"
    current = site_export.site_to_dict(site)
    snapshot.write_text(
        json.dumps(current, ensure_ascii=False), encoding="utf-8",
    )
    previous_path = Path(schedule.last_json or "")
    if previous_path.is_file():
        previous = json.loads(previous_path.read_text(encoding="utf-8"))
        changes = site_schedule.diff_tables(
            previous, current, track_fields=schedule.track_fields,
        )
        site_schedule.write_change_report(
            changes, folder / "changes.md", previous_path.parent.name,
        )
        result = site_schedule.summarize(changes)
    else:
        result = "First run (nothing to compare yet)"
    if schedule.market_watch:
        if watch_history is None:
            raise RuntimeError("Market Watch history was not initialized.")
        config = market_watch.validate_config(schedule.market_watch, current)
        watch_result = market_watch.record_snapshot(
            Path(watch_history.database_path).with_name(market_watch.DB_NAME),
            schedule.id,
            config,
            current,
        )
        result += f"; {watch_result.summary}"
        deliveries = market_watch.send_alerts(
            watch_history, schedule.url, watch_result,
        )
        failures = [item for item in deliveries if item.startswith("Delivery failed:")]
        for failure in failures:
            LOGGER.error("Market Watch alert delivery failed: %s", failure)
        if failures:
            result += f"; {len(failures)} Market Watch alert delivery failure(s)"
    result += markdown_note
    return result, str(snapshot)


@contextmanager
def _exclusive_run_lock(lock_path: Path) -> Generator[bool, None, None]:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    stream = lock_path.open("a+b")
    acquired = False
    try:
        stream.seek(0, os.SEEK_END)
        if stream.tell() == 0:
            stream.write(b"\0")
            stream.flush()
        stream.seek(0)
        if os.name == "nt":
            import msvcrt

            try:
                msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                acquired = True
            except OSError:
                acquired = False
        else:
            import fcntl

            try:
                fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
            except BlockingIOError:
                acquired = False
        yield acquired
    finally:
        if acquired:
            if os.name == "nt":
                import msvcrt

                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)
        stream.close()


def exclusive_run_lock(history: DownloadHistory):
    """Return the shared inter-process lock used by both GUI and task runs."""
    return _exclusive_run_lock(
        Path(history.database_path).with_name("site-schedule-runner.lock"),
    )


def _configure_logging(history: DownloadHistory) -> None:
    log_path = Path(history.database_path).with_name("site-schedule-runner.log")
    resolved_log_path = str(log_path.resolve())
    if any(
        getattr(handler, "baseFilename", None) == resolved_log_path
        for handler in LOGGER.handlers
    ):
        return
    for handler in list(LOGGER.handlers):
        if isinstance(handler, RotatingFileHandler):
            LOGGER.removeHandler(handler)
            handler.close()
    handler = RotatingFileHandler(
        log_path, maxBytes=1_000_000, backupCount=3, encoding="utf-8",
    )
    handler.setFormatter(logging.Formatter(
        "%(asctime)s %(levelname)s %(message)s",
    ))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)


def _persist_result(
    history: DownloadHistory,
    schedule_id: str,
    result: str,
    snapshot_path: str,
    run_time: float,
) -> None:
    def update(raw_value: str) -> str:
        schedules = site_schedule.load(raw_value)
        for schedule in schedules:
            if schedule.id == schedule_id:
                site_schedule.mark_run(
                    schedule, result, snapshot_path, run_time,
                )
                break
        return site_schedule.dump(schedules)

    history.update_setting(site_schedule.SETTING_KEY, update, default="[]")


def run_due_schedules(
    history: DownloadHistory | None = None,
    now: float | None = None,
    execute: Callable[[Schedule], tuple[str, str]] | None = None,
) -> int:
    """Run due schedules when enabled; return nonzero if any crawl fails."""
    history = history or DownloadHistory()
    _configure_logging(history)
    if history.get_setting(site_schedule.TASK_ENABLED_KEY, "0") != "1":
        return 0
    license_status = read_status(history)
    if not license_status.has_feature("unattended_scheduler"):
        LOGGER.error("Unattended automation is disabled: premium license required.")
        return 2

    failures = 0
    with exclusive_run_lock(history) as acquired:
        if not acquired:
            LOGGER.info("Another unattended schedule run is already active.")
            return 0

        run_time = time.time() if now is None else now
        initial_schedules = site_schedule.load(
            history.get_setting(site_schedule.SETTING_KEY, "[]"),
        )
        due_schedules = site_schedule.due(initial_schedules, run_time)
        executor = execute if execute is not None else execute_schedule

        for candidate in due_schedules:
            current_schedules = site_schedule.load(
                history.get_setting(site_schedule.SETTING_KEY, "[]"),
            )
            current = next(
                (item for item in current_schedules if item.id == candidate.id),
                None,
            )
            if current is None or current not in site_schedule.due(
                [current], run_time,
            ):
                continue
            retry_limit = 1 + max(0, min(10, int(getattr(current, "retry_count", 2))))
            result = ""
            snapshot_path = ""
            for attempt in range(retry_limit):
                try:
                    if executor is execute_schedule:
                        result, snapshot_path = executor(current, history=history)
                    else:
                        result, snapshot_path = executor(current)
                    break
                except Exception as error:
                    result = f"Failed: {type(error).__name__}: {error}"[:200]
                    snapshot_path = ""
                    LOGGER.error(
                        "Unattended schedule %s failed on attempt %d/%d (%s).",
                        current.id, attempt + 1, retry_limit, type(error).__name__,
                    )
                    if attempt + 1 < retry_limit:
                        time.sleep(min(30, 2 ** attempt))
            if result.startswith("Failed:"):
                failures += 1
                if current.alert_failures:
                    sent, delivery_failures = automation_alerts.send_alert(
                        history,
                        "Smart Downloader automation failed",
                        f"Schedule: {current.url}\nResult: {result}",
                    )
                    if sent:
                        LOGGER.info("Failure alert sent through: %s", ", ".join(sent))
                    for delivery_failure in delivery_failures:
                        LOGGER.error("Failure alert delivery failed: %s", delivery_failure)
            elif (
                current.alert_changes
                and not result.startswith(("First run", "No changes"))
            ):
                attachments: list[str] = []
                if (
                    current.professional_reports
                    and license_status.has_feature("professional_exports")
                    and snapshot_path
                ):
                    output_folder = Path(snapshot_path).parent
                    attachments = [
                        str(path)
                        for path in output_folder.glob("professional-report.*")
                        if path.is_file()
                    ]
                sent, delivery_failures = automation_alerts.send_alert(
                    history,
                    "Smart Downloader detected website changes",
                    f"Schedule: {current.url}\nResult: {result}\nSnapshot: {snapshot_path}",
                    attachments=attachments,
                )
                if sent:
                    LOGGER.info("Change alert sent through: %s", ", ".join(sent))
                for delivery_failure in delivery_failures:
                    LOGGER.error("Change alert delivery failed: %s", delivery_failure)
            completed_at = time.time() if now is None else now
            _persist_result(
                history, current.id, result, snapshot_path, completed_at,
            )
    return 1 if failures else 0


def main() -> int:
    return run_due_schedules()


if __name__ == "__main__":
    raise SystemExit(main())
