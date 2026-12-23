from __future__ import annotations

from app_support import (
    queue,
    os,
    re,
    sqlite3,
    shutil,
    subprocess,
    sys,
    tempfile,
    threading,
    time,
    hashlib,
    json,
    webbrowser,
    tk,
    Callable,
    Future,
    ThreadPoolExecutor,
    datetime,
    Path,
    filedialog,
    messagebox,
    simpledialog,
    ttk,
    urlsplit,
    RequestException,
    GlobalBandwidthLimiter,
    verify_checksum,
    is_configured,
    save_credentials,
    select_upload_source,
    upload_path,
    SUPPORTED_BROWSERS,
    convert_docx_to_pdf,
    convert_pdf_to_docx,
    DownloadCancelled,
    _clean_terminal_text,
    _ffmpeg_directory,
    download_url,
    extract_archive,
    DownloadHistory,
    normalize_url,
    convert_image,
    generate_sequence_urls,
    resize_image,
    scrape_image_urls,
    strip_exif,
    notify,
    load_plugins,
    parse_proxy_list,
    is_torrent_url,
    MAX_SPEEDS,
    PLAYABLE_MEDIA_EXTENSIONS,
    FINISHED_STATUSES,
    MEDIA_EXTENSIONS,
    _convert_media_to_mp3,
    probe_audio_streams,
)
from app_downloads import DownloadsMixin
from app_events import EventsMixin
from app_media import MediaMixin
from app_preferences import PreferencesMixin
from app_queue import QueueMixin
from app_fit import FitPlannerMixin
from app_site import SiteDataMixin
from app_site_batch import SiteBatchMixin
from app_site_rules import SiteRulesMixin
from app_site_history import SiteHistoryMixin
from app_wifi import WifiMixin
import wifi_autoconnect_manager
import wifi_profile_priority
from app_video_edit import VideoEditMixin
from app_theme import ThemeMixin
from app_ui import UiMixin
from app_channel_watch import ChannelWatchMixin
from app_speed_schedule import SpeedScheduleMixin
from app_filename_template import FilenameTemplateMixin
from app_download_productivity import DownloadProductivityMixin
from download_scheduler import DEFAULT_PARALLEL_DOWNLOADS, DownloadScheduler

class DownloaderApp(UiMixin, ThemeMixin, PreferencesMixin, QueueMixin, DownloadsMixin, MediaMixin, EventsMixin, SiteDataMixin, SiteBatchMixin, SiteRulesMixin, SiteHistoryMixin, FitPlannerMixin, WifiMixin, VideoEditMixin, ChannelWatchMixin, SpeedScheduleMixin, FilenameTemplateMixin, DownloadProductivityMixin):
    def open_wifi_autoconnect_manager(self) -> None:
        """Manage automatic connection for saved Wi-Fi profiles without blocking the UI."""
        if not wifi_autoconnect_manager.platform.system() == "Windows":
            messagebox.showinfo(
                self._t("Not available here"),
                self._t("Saved Wi-Fi auto-connect settings can only be managed on Windows."),
                parent=self.root,
            )
            return

        window = tk.Toplevel(self.root)
        window.title(self._t("Saved Wi-Fi Auto-Connect Manager"))
        window.transient(self.root)
        window.geometry("680x460")
        window.minsize(520, 360)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window,
            text=self._t("Choose how each saved Wi-Fi profile connects"),
            font=("Segoe UI", 13, "bold"),
        ).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 5))
        ttk.Label(
            window,
            text=self._t(
                "Automatic allows Windows to connect to this saved network when appropriate. "
                "Manual means Windows will not automatically connect to it. This does not connect "
                "or disconnect now and does not read or show passwords."
            ),
            wraplength=640, justify="left",
        ).grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))

        table_frame = ttk.Frame(window)
        table_frame.grid(row=2, column=0, sticky="nsew", padx=14, pady=4)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)
        tree = ttk.Treeview(
            table_frame, columns=("profile", "mode"), show="headings",
            selectmode="browse",
        )
        tree.heading("profile", text=self._t("Saved network"))
        tree.heading("mode", text=self._t("Connection mode"))
        tree.column("profile", width=390, anchor="w")
        tree.column("mode", width=170, anchor="center")
        tree.grid(row=0, column=0, sticky="nsew")
        scrollbar = ttk.Scrollbar(table_frame, orient="vertical", command=tree.yview)
        scrollbar.grid(row=0, column=1, sticky="ns")
        tree.configure(yscrollcommand=scrollbar.set)

        status = tk.StringVar(value=self._t("Loading saved Wi-Fi profiles…"))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(
            row=3, column=0, sticky="ew", padx=14, pady=(5, 2)
        )
        controls = ttk.Frame(window)
        controls.grid(row=4, column=0, sticky="e", padx=14, pady=12)
        automatic_button = ttk.Button(controls, text=self._t("Enable automatic"))
        automatic_button.pack(side="left", padx=(0, 8))
        manual_button = ttk.Button(controls, text=self._t("Set manual only"))
        manual_button.pack(side="left", padx=(0, 8))
        refresh_button = ttk.Button(controls, text=self._t("Refresh"))
        refresh_button.pack(side="left", padx=(0, 8))
        ttk.Button(controls, text=self._t("Close"), command=window.destroy).pack(side="left")

        profiles: dict[str, str] = {}
        busy = False
        closed = False

        def render(items) -> None:
            profiles.clear()
            for item in tree.get_children():
                tree.delete(item)
            for index, profile in enumerate(items):
                iid = str(index)
                profiles[iid] = profile.name
                mode_label = {
                    "auto": self._t("Automatic"),
                    "manual": self._t("Manual only"),
                }.get(profile.mode, self._t("Unknown"))
                tree.insert("", "end", iid=iid, values=(profile.name, mode_label))
            status.set(self._t("Saved profiles found: {count}").format(count=len(items)))
            if not items:
                status.set(self._t("No saved Wi-Fi profiles were found."))

        def finish(future, callback) -> None:
            nonlocal busy
            if closed or not window.winfo_exists():
                return
            if not future.done():
                window.after(150, lambda: finish(future, callback))
                return
            busy = False
            automatic_button.configure(state="normal")
            manual_button.configure(state="normal")
            refresh_button.configure(state="normal")
            try:
                callback(future.result())
            except Exception as error:
                status.set(self._t("Operation failed: {reason}").format(reason=error))
                messagebox.showerror(
                    self._t("Wi-Fi auto-connect settings unavailable"),
                    str(error), parent=window,
                )

        def refresh() -> None:
            nonlocal busy
            if busy or closed:
                return
            busy = True
            refresh_button.configure(state="disabled")
            status.set(self._t("Reading saved Wi-Fi profiles…"))
            future = self.executor.submit(wifi_autoconnect_manager.list_profiles)
            finish(future, render)

        def set_mode(enabled: bool) -> None:
            nonlocal busy
            if busy or closed:
                return
            selected = tree.selection()
            if not selected or selected[0] not in profiles:
                status.set(self._t("Select a saved Wi-Fi profile first."))
                return
            name = profiles[selected[0]]
            mode_name = self._t("automatic") if enabled else self._t("manual only")
            if not messagebox.askyesno(
                self._t("Confirm Wi-Fi setting"),
                self._t("Set {network} to {mode}? This will not connect or disconnect now.").format(
                    network=name, mode=mode_name,
                ),
                parent=window,
            ):
                return
            busy = True
            automatic_button.configure(state="disabled")
            manual_button.configure(state="disabled")
            refresh_button.configure(state="disabled")
            status.set(self._t("Updating the selected saved profile…"))
            future = self.executor.submit(wifi_autoconnect_manager.set_auto_connect, name, enabled)

            def updated(_result) -> None:
                status.set(self._t("Saved profile setting updated."))
                refresh()

            finish(future, updated)

        automatic_button.configure(command=lambda: set_mode(True))
        manual_button.configure(command=lambda: set_mode(False))
        refresh_button.configure(command=refresh)

        def close_window() -> None:
            nonlocal closed
            closed = True
            window.destroy()

        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        refresh()

    def open_wifi_profile_priority_manager(self) -> None:
        """Reorder saved Wi-Fi profiles for a selected Windows adapter."""
        if wifi_profile_priority.platform.system() != "Windows":
            messagebox.showinfo(self._t("Not available here"),
                self._t("Saved Wi-Fi profile priority can only be managed on Windows."),
                parent=self.root)
            return
        window = tk.Toplevel(self.root)
        window.title(self._t("Wi-Fi Profile Priority Manager"))
        window.transient(self.root)
        window.geometry("620x500")
        window.minsize(500, 380)
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)
        ttk.Label(window, text=self._t("Choose which saved network Windows prefers"),
                  font=("Segoe UI", 13, "bold")).grid(row=0, column=0, sticky="w", padx=14, pady=(14, 5))
        ttk.Label(window, text=self._t(
            "Move networks up or down to change their priority for this Wi-Fi adapter. "
            "This changes saved profile order only; it does not connect, disconnect, or reveal passwords."
        ), wraplength=580, justify="left").grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 10))
        controls = ttk.Frame(window)
        controls.grid(row=2, column=0, sticky="nsew", padx=14, pady=4)
        controls.columnconfigure(1, weight=1)
        controls.rowconfigure(1, weight=1)
        ttk.Label(controls, text=self._t("Wi-Fi adapter")).grid(row=0, column=0, sticky="w", padx=(0, 8))
        adapter = tk.StringVar()
        adapter_box = ttk.Combobox(controls, textvariable=adapter, state="readonly")
        adapter_box.grid(row=0, column=1, columnspan=2, sticky="ew")
        profiles = tk.Listbox(controls, exportselection=False, activestyle="dotbox")
        profiles.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=(8, 0))
        scrollbar = ttk.Scrollbar(controls, orient="vertical", command=profiles.yview)
        scrollbar.grid(row=1, column=2, sticky="ns", pady=(8, 0))
        profiles.configure(yscrollcommand=scrollbar.set)
        buttons = ttk.Frame(controls)
        buttons.grid(row=2, column=0, columnspan=3, sticky="e", pady=(10, 0))
        up_button = ttk.Button(buttons, text=self._t("Move up")); up_button.pack(side="left", padx=(0, 6))
        down_button = ttk.Button(buttons, text=self._t("Move down")); down_button.pack(side="left", padx=(0, 6))
        apply_button = ttk.Button(buttons, text=self._t("Apply order")); apply_button.pack(side="left", padx=(0, 6))
        refresh_button = ttk.Button(buttons, text=self._t("Refresh")); refresh_button.pack(side="left", padx=(0, 6))
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")
        status = tk.StringVar(value=self._t("Loading Wi-Fi adapters…"))
        ttk.Label(window, textvariable=status, style="Hint.TLabel").grid(row=3, column=0, sticky="ew", padx=14, pady=(5, 12))
        original_order: list[str] = []
        busy = False
        closed = False

        def set_busy(value: bool) -> None:
            nonlocal busy
            busy = value
            state = "disabled" if value else "normal"
            for button in (up_button, down_button, apply_button, refresh_button):
                button.configure(state=state)
            adapter_box.configure(state="disabled" if value else "readonly")

        def poll(future, callback) -> None:
            if closed or not window.winfo_exists():
                return
            if not future.done():
                window.after(150, lambda: poll(future, callback))
                return
            set_busy(False)
            try:
                callback(future.result())
            except Exception as error:
                status.set(self._t("Operation failed: {reason}").format(reason=error))
                messagebox.showerror(self._t("Wi-Fi profile priority unavailable"), str(error), parent=window)

        def render_order(names: list[str]) -> None:
            profiles.delete(0, "end")
            for name in names:
                profiles.insert("end", name)
            if names:
                profiles.selection_set(0)
                status.set(self._t("Profiles listed from highest to lowest priority: {count}").format(count=len(names)))
            else:
                status.set(self._t("No saved profiles were found for this adapter."))

        def load_order() -> None:
            if not adapter.get().strip() or busy or closed:
                return
            set_busy(True)
            status.set(self._t("Reading saved profile order…"))
            future = self.executor.submit(wifi_profile_priority.list_profiles, adapter.get().strip())
            def loaded(names) -> None:
                nonlocal original_order
                original_order = list(names)
                render_order(list(names))
            poll(future, loaded)

        def load_adapters() -> None:
            if busy or closed:
                return
            set_busy(True)
            status.set(self._t("Finding Wi-Fi adapters…"))
            future = self.executor.submit(wifi_profile_priority.list_interfaces)
            def loaded(names) -> None:
                adapter_box.configure(values=names)
                if names:
                    adapter.set(names[0])
                    load_order()
                else:
                    status.set(self._t("No Wi-Fi adapters were found."))
            poll(future, loaded)

        def move_selected(delta: int) -> None:
            selected = profiles.curselection()
            if not selected:
                return
            index = selected[0]
            target = index + delta
            if target < 0 or target >= profiles.size():
                return
            value = profiles.get(index)
            profiles.delete(index)
            profiles.insert(target, value)
            profiles.selection_set(target)
            profiles.activate(target)

        def apply_order() -> None:
            if busy or closed:
                return
            interface = adapter.get().strip()
            ordered = list(profiles.get(0, "end"))
            if not interface or not ordered:
                status.set(self._t("Choose an adapter with saved profiles first."))
                return
            if ordered == original_order:
                status.set(self._t("The profile order has not changed."))
                return
            if not messagebox.askyesno(self._t("Confirm profile priority"),
                self._t("Apply this saved profile order to {adapter}?").format(adapter=interface), parent=window):
                return
            set_busy(True)
            status.set(self._t("Applying saved profile priorities…"))
            future = self.executor.submit(wifi_profile_priority.set_profile_order, interface, ordered)
            def applied(result) -> None:
                nonlocal original_order
                original_order = list(result)
                render_order(list(result))
                status.set(self._t("Saved Wi-Fi profile priority updated."))
            poll(future, applied)

        adapter_box.bind("<<ComboboxSelected>>", lambda _event: load_order())
        up_button.configure(command=lambda: move_selected(-1))
        down_button.configure(command=lambda: move_selected(1))
        apply_button.configure(command=apply_order)
        refresh_button.configure(command=load_adapters)
        def close_window() -> None:
            nonlocal closed
            closed = True
            window.destroy()
        window.protocol("WM_DELETE_WINDOW", close_window)
        window.bind("<Escape>", lambda _event: close_window())
        load_adapters()

    def __init__(self, root: tk.Tk) -> None:
        self.root = root
        self.root.title("Smart Downloader 14")
        screen_width = self.root.winfo_screenwidth()
        screen_height = self.root.winfo_screenheight()
        window_width = min(1440, max(560, screen_width - 40))
        window_height = min(860, max(500, screen_height - 80))
        self.root.minsize(
            min(1180, max(560, screen_width - 40)),
            min(680, max(500, screen_height - 40)),
        )
        self.root.geometry(f"{window_width}x{window_height}")

        self.events: queue.Queue[tuple] = queue.Queue()
        self.executor = ThreadPoolExecutor(max_workers=3)
        self._progress_lock = threading.Lock()
        self._last_progress_update: dict[str, tuple[float, str]] = {}
        self.history = DownloadHistory()
        load_plugins()
        self.history.mark_unfinished_interrupted()
        self.history_records = self.history.list_records()
        self.cancel_events: dict[str, threading.Event] = {}
        self.resume_events: dict[str, threading.Event] = {}
        self.schedule_timers: dict[str, threading.Timer] = {}
        self._download_futures: dict[str, Future[str]] = {}
        self._playlist_warnings: dict[str, list[str]] = {}
        self.download_options: dict[str, dict] = {}
        self.bandwidth_limiter = GlobalBandwidthLimiter()
        self.verified_checksums: dict[str, tuple[str, str]] = {}
        self._integrity_baselines: dict[str, tuple[Path, str]] = {}
        self.destination = tk.StringVar(value=str(Path.home() / "Downloads"))
        self.destination_label = tk.StringVar(value="Save to")
        self.cloud_provider = tk.StringVar(
            value=self.history.get_setting("cloud_provider", "Local folder")
        )
        self.cloud_folder = tk.StringVar(value=self.history.get_setting("cloud_folder", ""))
        self.source = tk.StringVar(value="Auto")
        self.mode = tk.StringVar(value="Video")
        self.quality = tk.StringVar(value="1080p (Full HD)")
        self.playlist_scope = tk.StringVar(value="Auto (from link)")
        self.playlist_items = tk.StringVar(value=self.history.get_setting("playlist_items", ""))
        self.speed_mode = tk.StringVar(value="Fast")
        self.max_speed = tk.StringVar(value="Unlimited")
        self.global_max_speed = tk.StringVar(value="Unlimited")
        self.expected_checksum = tk.StringVar(value="")
        self.checksum_algorithm = tk.StringVar(value="SHA256")
        self.language = tk.StringVar(
            value=self.history.get_setting("language", "English")
        )
        self.large_text = tk.BooleanVar(
            value=self.history.get_setting("large_text", "0") == "1"
        )
        self.high_contrast = tk.BooleanVar(
            value=self.history.get_setting("high_contrast", "0") == "1"
        )
        self.check_updates = tk.BooleanVar(
            value=self.history.get_setting("check_updates", "1") == "1"
        )
        self.diagnostics_enabled = tk.BooleanVar(
            value=self.history.get_setting("diagnostics_enabled", "0") == "1"
        )
        self._diagnostics_enabled = self.history.get_setting(
            "diagnostics_enabled", "0"
        ) == "1"
        self.proxy_list = tk.StringVar(value="")
        self.browser_cookies = tk.StringVar(value="None")
        self.geo_bypass_country = tk.StringVar(
            value=self.history.get_setting("geo_bypass_country", "")
        )
        # Downloads run on their own scheduler so searches, update checks and
        # conversions on self.executor are never stuck behind long downloads.
        self.max_parallel_downloads = tk.StringVar(
            value=self.history.get_setting(
                "max_parallel_downloads", str(DEFAULT_PARALLEL_DOWNLOADS)
            )
        )
        self.download_scheduler = DownloadScheduler(self.max_parallel_downloads.get())
        self.retry_attempts = tk.StringVar(
            value=self.history.get_setting("retry_attempts", "10")
        )
        self.retry_base_delay = tk.StringVar(
            value=self.history.get_setting("retry_base_delay", "1")
        )
        self.retry_max_delay = tk.StringVar(
            value=self.history.get_setting("retry_max_delay", "30")
        )
        self.auto_extract = tk.BooleanVar(
            value=self.history.get_setting("auto_extract", "0") == "1"
        )
        self.dark_mode = tk.BooleanVar(
            value=self.history.get_setting("dark_mode", "0") == "1"
        )
        self.warn_on_duplicates = tk.BooleanVar(
            value=self.history.get_setting("warn_on_duplicates", "1") == "1"
        )
        self.clipboard_autofill = tk.BooleanVar(
            value=self.history.get_setting("clipboard_autofill", "0") == "1"
        )
        self._last_clipboard = ""
        self._last_autofilled_clipboard = ""
        self._last_clipboard_error: str | None = None
        self.show_hidden = tk.BooleanVar(value=False)
        self.scheduled_start = tk.StringVar(value="")
        self.audio_languages = tk.StringVar(
            value=self.history.get_setting("audio_languages", "All languages")
        )
        self.download_subtitles = tk.BooleanVar(
            value=self.history.get_setting("download_subtitles", "0") == "1"
        )
        self.subtitle_languages = tk.StringVar(
            value=self.history.get_setting("subtitle_languages", "en,hi")
        )
        self.shutdown_on_complete = tk.BooleanVar(
            value=self.history.get_setting("shutdown_on_complete", "0") == "1"
        )
        self._download_paths: dict[str, Path] = {}
        self._job_destinations: dict[str, str] = {}
        self._speed_state: dict[str, tuple[float, float]] = {}
        self._speed_history: dict[str, list[float]] = {}
        self._active_graph_job: str | None = None
        self._last_graph_draw = 0.0
        self._queue_filter = "all"
        self._queue_job_ids: list[str] = []
        self._resume_errors: dict[str, str] = {}

        self._build_ui()
        self.root.bind("<Configure>", self._adapt_responsive_layout, add="+")
        self._apply_theme()
        self._restore_history()
        if self.history.recovery_backup_path is not None:
            messagebox.showwarning(
                "Download history recovered",
                "The saved history database was corrupted. A copy was preserved at:\n"
                f"{self.history.recovery_backup_path}\n\n"
                "The app created a new history database; the previous history "
                "was not deleted.",
                parent=self.root,
            )
        self.global_max_speed.trace_add("write", self._update_global_bandwidth)
        self.root.after(100, self._process_events)
        self.root.after(1500, self._flush_usage)
        self.root.after(800, self._watch_clipboard)
        self._site_schedule_start()
        self._channel_watch_start()
        self._speed_schedule_start()
        self._bind_keyboard_shortcuts()
        if self.check_updates.get():
            self.root.after(2500, lambda: self._check_for_updates(interactive=False))
            self.root.after(15000, self._refresh_ytdlp_weekly)
        self.root.protocol("WM_DELETE_WINDOW", self._close)


def main() -> None:
    root = tk.Tk()
    try:
        DownloaderApp(root)
    except Exception:
        root.destroy()
        raise
    root.mainloop()


if __name__ == "__main__":
    main()
