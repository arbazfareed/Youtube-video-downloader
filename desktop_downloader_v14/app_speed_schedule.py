"""UI for the speed schedule: throttling (or lifting the throttle on) the shared
download speed cap at chosen times of day. See speed_schedule.py for the time-window
logic itself; this module only applies it to the app's live bandwidth limiter and
lets the user manage the windows.
"""
from __future__ import annotations

import tkinter as tk
from datetime import datetime
from tkinter import messagebox, ttk

import speed_schedule
from app_support import MAX_SPEEDS


def _speed_label(limit: int | None) -> str:
    for label, value in MAX_SPEEDS.items():
        if value == limit:
            return label
    return "Unlimited" if limit is None else f"{limit} B/s"


class SpeedScheduleMixin:
    # ------------------------------------------------------------ storage
    def _speed_windows(self) -> list[speed_schedule.SpeedWindow]:
        return speed_schedule.load(self.history.get_setting(speed_schedule.SETTING_KEY, "[]"))

    def _speed_windows_save(self, windows: list[speed_schedule.SpeedWindow]) -> None:
        self.history.set_setting(speed_schedule.SETTING_KEY, speed_schedule.dump(windows))

    # ------------------------------------------------------------ applying the limit
    def _apply_effective_bandwidth_limit(self) -> None:
        """Set the shared bandwidth limiter to whatever should be in effect right now:
        a matching schedule window's cap, or the manually chosen cap if none applies."""
        default_limit = MAX_SPEEDS.get(self.global_max_speed.get())
        now_minutes = datetime.now().hour * 60 + datetime.now().minute
        effective = speed_schedule.active_limit(self._speed_windows(), now_minutes, default_limit)
        self.bandwidth_limiter.set_limit(effective)

    def _speed_schedule_start(self) -> None:
        """Called once at start-up; re-applies the schedule every minute so a window's
        start or end time takes effect without needing to reopen any dialog."""
        self._apply_effective_bandwidth_limit()
        self.root.after(60000, self._speed_schedule_tick)

    def _speed_schedule_tick(self) -> None:
        try:
            self._apply_effective_bandwidth_limit()
        finally:
            self.root.after(60000, self._speed_schedule_tick)

    # ------------------------------------------------------------ management window
    def speed_schedule_window(self) -> None:
        window = getattr(self, "_speed_schedule_win", None)
        if window is not None and window.winfo_exists():
            window.lift()
            return
        window = self._speed_schedule_win = tk.Toplevel(self.root)
        window.title(self._t("Speed schedule"))
        window.geometry("620x320")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(
            window,
            text=self._t(
                "Throttle (or pause) downloads during chosen hours every day. Outside every "
                "window below, the shared limit set in Preferences applies as usual."
            ),
            wraplength=580,
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 4))
        columns = ("hours", "limit", "enabled")
        tree = self._speed_schedule_tree = ttk.Treeview(
            window, columns=columns, show="headings", selectmode="browse"
        )
        for name, label, width in (
            ("hours", "Hours", 180), ("limit", "Speed cap", 160), ("enabled", "On", 60),
        ):
            tree.heading(name, text=self._t(label))
            tree.column(name, width=width, anchor="w")
        tree.grid(row=1, column=0, sticky="nsew", padx=12, pady=4)
        bar = ttk.Frame(window)
        bar.grid(row=2, column=0, sticky="e", padx=12, pady=(4, 10))
        ttk.Button(bar, text=self._t("Add…"), command=self._open_speed_window_dialog).pack(
            side="left", padx=4
        )
        ttk.Button(
            bar,
            text=self._t("Add 09:00–18:00"),
            command=self._add_work_hours_window,
        ).pack(side="left", padx=4)
        ttk.Button(
            bar, text=self._t("Turn on/off"), command=self._speed_window_toggle_selected
        ).pack(side="left", padx=4)
        ttk.Button(bar, text=self._t("Remove"), command=self._speed_window_remove_selected).pack(
            side="left", padx=4
        )
        ttk.Button(bar, text=self._t("Close"), command=window.destroy).pack(side="left", padx=4)
        self._speed_schedule_fill()

    def _speed_schedule_fill(self) -> None:
        tree = self._speed_schedule_tree
        tree.delete(*tree.get_children())
        for win in self._speed_windows():
            hours = f"{speed_schedule.format_time(win.start_minutes)}–{speed_schedule.format_time(win.end_minutes)}"
            tree.insert(
                "", "end", iid=win.id,
                values=(hours, _speed_label(win.limit), self._t("Yes") if win.enabled else self._t("No")),
            )

    def _add_work_hours_window(self) -> None:
        preset = speed_schedule.work_hours_window(
            work_start="09:00",
            work_end="18:00",
            work_limit=MAX_SPEEDS["1 MB/s"],
        )
        windows = self._speed_windows()
        duplicate = any(
            window.start_minutes == preset.start_minutes
            and window.end_minutes == preset.end_minutes
            for window in windows
        )
        if not duplicate:
            self._speed_windows_save(windows + [preset])
            self._speed_schedule_fill()
            self._apply_effective_bandwidth_limit()

    def _speed_window_toggle_selected(self) -> None:
        selected = self._speed_schedule_tree.selection()
        if not selected:
            return
        windows = self._speed_windows()
        for win in windows:
            if win.id == selected[0]:
                win.enabled = not win.enabled
        self._speed_windows_save(windows)
        self._speed_schedule_fill()
        self._apply_effective_bandwidth_limit()

    def _speed_window_remove_selected(self) -> None:
        selected = self._speed_schedule_tree.selection()
        if not selected:
            return
        self._speed_windows_save([w for w in self._speed_windows() if w.id != selected[0]])
        self._speed_schedule_fill()
        self._apply_effective_bandwidth_limit()

    # ------------------------------------------------------------ add dialog
    def _open_speed_window_dialog(self) -> None:
        dialog = tk.Toplevel(self._speed_schedule_win)
        dialog.title(self._t("Add a speed window"))
        dialog.transient(self._speed_schedule_win)
        dialog.resizable(False, False)

        start_var = tk.StringVar(value="22:00")
        end_var = tk.StringVar(value="06:00")
        limit_var = tk.StringVar(value="256 KB/s")

        ttk.Label(dialog, text=self._t("From:")).grid(row=0, column=0, padx=14, pady=(14, 4), sticky="w")
        ttk.Entry(dialog, textvariable=start_var, width=10).grid(
            row=0, column=1, padx=(0, 14), pady=(14, 4), sticky="w"
        )
        ttk.Label(dialog, text=self._t("To:")).grid(row=1, column=0, padx=14, pady=4, sticky="w")
        ttk.Entry(dialog, textvariable=end_var, width=10).grid(row=1, column=1, padx=(0, 14), pady=4, sticky="w")
        ttk.Label(dialog, text=self._t("24-hour times, e.g. 22:00. An end time earlier than the start "
                                       "means the window crosses midnight.")).grid(
            row=2, column=0, columnspan=2, padx=14, pady=(0, 8), sticky="w"
        )
        ttk.Label(dialog, text=self._t("Speed cap:")).grid(row=3, column=0, padx=14, pady=4, sticky="w")
        ttk.Combobox(
            dialog, textvariable=limit_var, state="readonly", values=tuple(MAX_SPEEDS),
        ).grid(row=3, column=1, padx=(0, 14), pady=4, sticky="w")

        def add() -> None:
            try:
                start = speed_schedule.parse_time(start_var.get())
                end = speed_schedule.parse_time(end_var.get())
            except ValueError as error:
                messagebox.showerror(self._t("Invalid time"), str(error), parent=dialog)
                return
            limit = MAX_SPEEDS[limit_var.get()]
            window = speed_schedule.SpeedWindow(start_minutes=start, end_minutes=end, limit=limit)
            self._speed_windows_save(self._speed_windows() + [window])
            self._speed_schedule_fill()
            self._apply_effective_bandwidth_limit()
            dialog.destroy()

        buttons = ttk.Frame(dialog)
        buttons.grid(row=4, column=0, columnspan=2, padx=14, pady=12, sticky="e")
        ttk.Button(buttons, text=self._t("Add"), command=add, style="Accent.TButton").pack(side="right")
        ttk.Button(buttons, text=self._t("Cancel"), command=dialog.destroy).pack(side="right", padx=(0, 6))
        dialog.grab_set()
