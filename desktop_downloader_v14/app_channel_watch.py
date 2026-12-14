"""UI for watching a channel or playlist: periodically checks it for videos that
haven't been queued yet and queues just those - never the existing back-catalog, and
never the same video twice. See channel_watch.py for the checking logic itself.
"""
from __future__ import annotations

import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import channel_watch


class ChannelWatchMixin:
    # ------------------------------------------------------------ storage
    def _channel_watches(self) -> list[channel_watch.ChannelWatch]:
        return channel_watch.load(self.history.get_setting(channel_watch.SETTING_KEY, "[]"))

    def _channel_watches_save(self, watches: list[channel_watch.ChannelWatch]) -> None:
        self.history.set_setting(channel_watch.SETTING_KEY, channel_watch.dump(watches))

    # ------------------------------------------------------------ periodic tick
    def _channel_watch_start(self) -> None:
        """Called once at start-up; checks every minute for watches that are due."""
        self._channel_watch_running_ids: set[str] = set()
        self.root.after(20000, self._channel_watch_tick)

    def _channel_watch_tick(self) -> None:
        try:
            for watch in channel_watch.due(self._channel_watches()):
                self._channel_watch_run(watch)
        finally:
            self.root.after(60000, self._channel_watch_tick)

    def _channel_watch_run(self, watch: channel_watch.ChannelWatch) -> None:
        """Check one watch in the background and queue anything new once it answers."""
        running = getattr(self, "_channel_watch_running_ids", None)
        if running is None:
            running = self._channel_watch_running_ids = set()
        if watch.id in running:
            return          # already being checked; a slow channel must not be checked twice at once
        running.add(watch.id)
        future = self.executor.submit(channel_watch.list_entries, watch.url)

        def check() -> None:
            if not future.done():
                self.root.after(300, check)
                return
            running.discard(watch.id)
            try:
                entries = future.result()
            except Exception as error:      # noqa: BLE001 - reported to the user, not crashed on
                self._channel_watch_finished(watch, error=str(error))
                return
            new_entries = channel_watch.find_new_entries(entries, watch.known_ids)
            self._channel_watch_finished(watch, entries=entries, new_entries=new_entries)

        self.root.after(300, check)

    def _channel_watch_finished(
        self,
        watch: channel_watch.ChannelWatch,
        entries: list[dict] | None = None,
        new_entries: list[dict] | None = None,
        error: str | None = None,
    ) -> None:
        watches = self._channel_watches()
        current = next((w for w in watches if w.id == watch.id), None)
        if current is None:
            return      # the watch was removed while this check was still running
        if error is not None:
            channel_watch.mark_checked(current, f"Failed: {error}"[:200])
        else:
            for entry in new_entries or []:
                self._queue_watched_video(entry["url"], current.folder)
            result = f"Queued {len(new_entries)} new video(s)" if new_entries else "No new videos"
            channel_watch.mark_checked(current, result, known_ids=[e["id"] for e in entries or []])
        self._channel_watches_save(watches)
        window = getattr(self, "_channel_watch_win", None)
        if window is not None and window.winfo_exists():
            self._channel_watch_fill()

    def _queue_watched_video(self, url: str, folder: str) -> None:
        """Queue one newly-found video exactly as if its link had been pasted in and Add
        download pressed, saving it to the watch's own folder regardless of whatever
        folder currently happens to be selected in the main download form."""
        previous_url = self.url_entry.get()
        previous_destination = self.destination.get()
        try:
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, url)
            self.destination.set(folder)
            self.add_download()
        finally:
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, previous_url)
            self.destination.set(previous_destination)

    # ------------------------------------------------------------ add dialog
    def open_channel_watch_dialog(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title(self._t("Watch a channel or playlist"))
        dialog.transient(self.root)
        dialog.resizable(False, False)

        url_var = tk.StringVar()
        folder_var = tk.StringVar(value=self.destination.get())
        interval_var = tk.StringVar(value=next(iter(channel_watch.EVERY)))

        ttk.Label(
            dialog,
            text=self._t(
                "Paste a channel or playlist link. New videos found there will be queued "
                "automatically; videos already on it right now will not be downloaded."
            ),
            wraplength=380,
        ).grid(row=0, column=0, columnspan=3, padx=14, pady=(14, 8), sticky="w")

        ttk.Label(dialog, text=self._t("Link:")).grid(row=1, column=0, padx=14, sticky="w")
        url_entry = ttk.Entry(dialog, textvariable=url_var, width=42)
        url_entry.grid(row=1, column=1, columnspan=2, padx=(0, 14), pady=4, sticky="ew")

        ttk.Label(dialog, text=self._t("Save to:")).grid(row=2, column=0, padx=14, sticky="w")
        ttk.Entry(dialog, textvariable=folder_var, width=32).grid(
            row=2, column=1, padx=(0, 6), pady=4, sticky="ew"
        )

        def choose_folder() -> None:
            selected = filedialog.askdirectory(
                initialdir=folder_var.get() or str(Path.home()), parent=dialog
            )
            if selected:
                folder_var.set(selected)

        ttk.Button(dialog, text=self._t("Browse…"), command=choose_folder).grid(
            row=2, column=2, padx=(0, 14), pady=4
        )

        ttk.Label(dialog, text=self._t("Check:")).grid(row=3, column=0, padx=14, sticky="w")
        ttk.Combobox(
            dialog, textvariable=interval_var, state="readonly", values=list(channel_watch.EVERY),
        ).grid(row=3, column=1, padx=(0, 14), pady=4, sticky="w")

        status_var = tk.StringVar()
        ttk.Label(dialog, textvariable=status_var, wraplength=380).grid(
            row=4, column=0, columnspan=3, padx=14, pady=(4, 0), sticky="w"
        )

        buttons = ttk.Frame(dialog)
        buttons.grid(row=5, column=0, columnspan=3, padx=14, pady=12, sticky="e")
        add_button = ttk.Button(buttons, text=self._t("Add"), style="Accent.TButton")
        add_button.pack(side="right")
        ttk.Button(buttons, text=self._t("Cancel"), command=dialog.destroy).pack(
            side="right", padx=(0, 6)
        )

        def start_add() -> None:
            url = url_var.get().strip()
            folder = folder_var.get().strip()
            if not url:
                messagebox.showerror(
                    self._t("Missing link"), self._t("Paste a channel or playlist link."), parent=dialog
                )
                return
            if not folder:
                messagebox.showerror(
                    self._t("Missing folder"),
                    self._t("Choose where new videos should be saved."),
                    parent=dialog,
                )
                return
            add_button.config(state="disabled")
            status_var.set(self._t("Reading the channel's current videos…"))
            future = self.executor.submit(channel_watch.list_entries, url)

            def check() -> None:
                if not future.done():
                    dialog.after(300, check)
                    return
                try:
                    entries = future.result()
                except Exception as error:      # noqa: BLE001 - reported to the user, not crashed on
                    add_button.config(state="normal")
                    status_var.set(f"{self._t('Could not read that link')}: {error}")
                    return
                watch = channel_watch.ChannelWatch(
                    url=url, folder=folder, every_minutes=channel_watch.EVERY[interval_var.get()]
                )
                channel_watch.mark_checked(
                    watch,
                    f"Watching {len(entries)} existing video(s)",
                    known_ids=[entry["id"] for entry in entries],
                )
                self._channel_watches_save(self._channel_watches() + [watch])
                dialog.destroy()
                self.progress_summary.set(
                    f"{self._t('Now watching')}: {url} "
                    f"({len(entries)} {self._t('existing video(s); only new ones will be queued')})"
                )
                window = getattr(self, "_channel_watch_win", None)
                if window is not None and window.winfo_exists():
                    self._channel_watch_fill()

            dialog.after(300, check)

        add_button.config(command=start_add)
        dialog.grab_set()
        url_entry.focus_set()

    # ------------------------------------------------------------ management window
    def channel_watch_window(self) -> None:
        window = getattr(self, "_channel_watch_win", None)
        if window is not None and window.winfo_exists():
            window.lift()
            return
        window = self._channel_watch_win = tk.Toplevel(self.root)
        window.title(self._t("Watched channels and playlists"))
        window.geometry("780x320")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        ttk.Label(
            window,
            text=self._t(
                "These are checked only while the app is open. A check that was missed "
                "happens once when you reopen the app."
            ),
            wraplength=740,
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 4))
        columns = ("url", "folder", "every", "last")
        tree = self._channel_watch_tree = ttk.Treeview(
            window, columns=columns, show="headings", selectmode="browse"
        )
        for name, label, width in (
            ("url", "Link", 260), ("folder", "Folder", 190),
            ("every", "Checks", 90), ("last", "Last result", 190),
        ):
            tree.heading(name, text=self._t(label))
            tree.column(name, width=width, anchor="w")
        tree.grid(row=1, column=0, sticky="nsew", padx=12, pady=4)
        bar = ttk.Frame(window)
        bar.grid(row=2, column=0, sticky="e", padx=12, pady=(4, 10))
        ttk.Button(bar, text=self._t("Add watch…"), command=self.open_channel_watch_dialog).pack(
            side="left", padx=4
        )
        ttk.Button(bar, text=self._t("Check now"), command=self._channel_watch_run_selected).pack(
            side="left", padx=4
        )
        ttk.Button(
            bar, text=self._t("Stop watching"), command=self._channel_watch_remove_selected
        ).pack(side="left", padx=4)
        ttk.Button(bar, text=self._t("Close"), command=window.destroy).pack(side="left", padx=4)
        self._channel_watch_fill()

    def _channel_watch_fill(self) -> None:
        tree = self._channel_watch_tree
        tree.delete(*tree.get_children())
        names = {minutes: label for label, minutes in channel_watch.EVERY.items()}
        for watch in self._channel_watches():
            tree.insert(
                "", "end", iid=watch.id,
                values=(
                    watch.url, watch.folder,
                    names.get(watch.every_minutes, f"{watch.every_minutes} min"),
                    watch.last_result,
                ),
            )

    def _channel_watch_run_selected(self) -> None:
        selected = self._channel_watch_tree.selection()
        for watch in self._channel_watches():
            if selected and watch.id == selected[0]:
                self._channel_watch_run(watch)

    def _channel_watch_remove_selected(self) -> None:
        selected = self._channel_watch_tree.selection()
        if selected:
            self._channel_watches_save(
                [watch for watch in self._channel_watches() if watch.id != selected[0]]
            )
            self._channel_watch_fill()
