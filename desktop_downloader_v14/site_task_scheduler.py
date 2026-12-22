"""Per-user Windows Task Scheduler integration for unattended site schedules."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

import site_schedule
from history_store import DownloadHistory


TASK_NAME = "SmartDownloader14_UnattendedWebsiteSchedules"
RUN_ARGUMENT = "--run-due-site-schedules"


class TaskSchedulerError(RuntimeError):
    """A Windows Task Scheduler command failed."""


def build_runner_command(
    executable: str,
    launcher: str | None = None,
    frozen: bool = False,
    pythonw: str | None = None,
) -> str:
    if frozen:
        arguments = [executable, RUN_ARGUMENT]
    else:
        interpreter = pythonw or executable
        arguments = [
            interpreter,
            launcher or str(Path(__file__).with_name("launch.py")),
            RUN_ARGUMENT,
        ]
    return subprocess.list2cmdline(arguments)


def _schtasks_path() -> str:
    path = shutil.which("schtasks.exe") or shutil.which("schtasks")
    if path:
        return path
    system_root = os.environ.get("SystemRoot")
    if system_root:
        fallback = Path(system_root) / "System32" / "schtasks.exe"
        if fallback.is_file():
            return str(fallback)
    raise TaskSchedulerError("Windows Task Scheduler (schtasks.exe) was not found.")


def _run_schtasks(arguments: list[str]) -> subprocess.CompletedProcess:
    try:
        return subprocess.run(
            [_schtasks_path(), *arguments],
            capture_output=True,
            text=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as error:
        raise TaskSchedulerError(
            f"Could not run Windows Task Scheduler: {error}",
        ) from error


def _output(result: subprocess.CompletedProcess) -> str:
    return "\n".join(
        value.strip()
        for value in (result.stdout, result.stderr)
        if value and value.strip()
    )


def _require_success(result: subprocess.CompletedProcess, action: str) -> None:
    if result.returncode:
        details = _output(result)
        raise TaskSchedulerError(
            f"Could not {action} the unattended schedule task."
            + (f"\n{details}" if details else ""),
        )


def is_task_registered() -> bool:
    if os.name != "nt":
        raise TaskSchedulerError("Unattended scheduling is available only on Windows.")
    result = _run_schtasks(["/Query", "/TN", TASK_NAME])
    if result.returncode == 0:
        return True
    output = _output(result).casefold()
    missing_task_markers = (
        "cannot find the file specified",
        "cannot find the path specified",
        "does not exist",
        "cannot find the task",
        "the system cannot find",
    )
    if any(marker in output for marker in missing_task_markers):
        return False
    details = _output(result)
    raise TaskSchedulerError(
        "Could not check the unattended schedule task."
        + (f"\n{details}" if details else ""),
    )


def register_task() -> None:
    if os.name != "nt":
        raise TaskSchedulerError("Unattended scheduling is available only on Windows.")
    executable = sys.executable
    frozen = bool(getattr(sys, "frozen", False))
    pythonw = None
    if not frozen:
        candidate = Path(executable).with_name("pythonw.exe")
        if candidate.is_file():
            pythonw = str(candidate)
    command = build_runner_command(
        executable,
        frozen=frozen,
        pythonw=pythonw,
    )
    result = _run_schtasks([
        "/Create",
        "/F",
        "/TN",
        TASK_NAME,
        "/SC",
        "MINUTE",
        "/MO",
        "1",
        "/TR",
        command,
        "/IT",
        "/RL",
        "LIMITED",
    ])
    _require_success(result, "register")


def unregister_task() -> None:
    if os.name != "nt":
        raise TaskSchedulerError("Unattended scheduling is available only on Windows.")
    if not is_task_registered():
        return
    result = _run_schtasks(["/Delete", "/TN", TASK_NAME, "/F"])
    _require_success(result, "remove")


def enable(history: DownloadHistory) -> None:
    register_task()
    try:
        history.set_setting(site_schedule.TASK_ENABLED_KEY, "1")
    except Exception:
        unregister_task()
        raise


def disable(history: DownloadHistory) -> None:
    history.set_setting(site_schedule.TASK_ENABLED_KEY, "0")
    unregister_task()
