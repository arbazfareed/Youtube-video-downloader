from __future__ import annotations

from cookies import cookie_source_error, normalize_cookie_source
from app_support import (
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
    tk,
    datetime,
    Future,
    Path,
    filedialog,
    messagebox,
    ttk,
    urlsplit,
    is_configured,
    SUPPORTED_BROWSERS,
    download_url,
    generate_sequence_urls,
    parse_proxy_list,
    parse_custom_headers,
    RetryPolicy,
    is_torrent_url,
    MAX_SPEEDS,
)
from link_compatibility import normalize_link_text, split_pasted_links
import download_productivity

class DownloadsMixin:
    @staticmethod
    def _parse_scheduled_start(value: str) -> float | None:
        value = value.strip()
        if not value:
            return None
        try:
            scheduled = datetime.strptime(value, "%Y-%m-%d %H:%M").astimezone()
        except ValueError as error:
            raise ValueError("Schedule must use YYYY-MM-DD HH:MM in local time.") from error
        start_at = scheduled.timestamp()
        if start_at <= datetime.now().timestamp():
            raise ValueError("Scheduled start time must be in the future.")
        return start_at

    def _bandwidth_limit(self) -> int | None:
        try:
            return MAX_SPEEDS[self.max_speed.get()]
        except KeyError as error:
            raise ValueError(f"Unknown bandwidth cap: {self.max_speed.get()}") from error

    def _checksum_options(self) -> tuple[str, str]:
        algorithm = self.checksum_algorithm.get().lower()
        expected = self.expected_checksum.get().strip()
        if ":" in expected:
            prefix, expected = expected.split(":", 1)
            algorithm = prefix.lower()
        if algorithm not in {"md5", "sha256"}:
            raise ValueError("Choose MD5 or SHA256 for checksum verification.")
        if expected:
            try:
                digest_size = hashlib.new(algorithm).digest_size * 2
            except ValueError as error:
                raise ValueError(f"Unsupported checksum algorithm: {algorithm}") from error
            if len(expected) != digest_size or not re.fullmatch(r"[0-9a-fA-F]+", expected):
                raise ValueError(f"{algorithm.upper()} checksum must contain {digest_size} hex characters.")
        return algorithm, expected

    def _update_destination_labels(self, *_args: object) -> None:
        for job_id in self._queue_job_ids:
            if not self.jobs.exists(job_id):
                continue
            if self.jobs.set(job_id, "status") in {"Queued", "Scheduled"}:
                self.jobs.set(job_id, "location", self.destination.get())

    def _choose_folder(self) -> None:
        selected = filedialog.askdirectory(initialdir=self.destination.get() or str(Path.home()))
        if selected:
            self.destination.set(selected)

    def _set_link_feedback(self, message: str) -> None:
        feedback = getattr(self, "link_feedback_var", None)
        if feedback is not None:
            feedback.set(message)

    def inspect_link(self) -> None:
        from link_compatibility import (
            analyze_link,
            format_analysis,
            format_multi_link_summary,
            split_pasted_links,
        )

        pasted_links = split_pasted_links(self.url_entry.get())
        if pasted_links:
            self._set_link_feedback(format_multi_link_summary(pasted_links))
            return
        result = analyze_link(self.url_entry.get())
        if not result.valid:
            self._set_link_feedback(
                f"Link check: {result.message} "
                "This is only a link-format check; it does not change existing downloads."
            )
            return
        self._set_link_feedback(
            "Compatibility check (local/offline only):\n"
            f"{format_analysis(result)}\n\n"
            "This is not a download failure or a live availability check. "
            "It does not start, stop, or block downloads. Click Add download to queue this link."
        )

    def open_playlist_selection_dialog(self) -> None:
        import tkinter as tk
        from tkinter import ttk
        from playlist_selection import normalize_playlist_items

        dialog = tk.Toplevel(self.root)
        dialog.title("Playlist item selection")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        value = tk.StringVar(value=self.playlist_items.get())
        ttk.Label(dialog, text="Download only these playlist positions (1-based):").grid(
            row=0, column=0, padx=14, pady=(14, 5), sticky="w"
        )
        entry = ttk.Entry(dialog, textvariable=value, width=42)
        entry.grid(row=1, column=0, padx=14, sticky="ew")
        ttk.Label(dialog, text="Examples: 1,4,7-10. Leave blank to download all.").grid(
            row=2, column=0, padx=14, pady=6, sticky="w"
        )

        def apply_selection() -> None:
            try:
                normalized = normalize_playlist_items(value.get())
            except ValueError as error:
                messagebox.showerror("Invalid playlist selection", str(error), parent=dialog)
                return
            self.playlist_items.set(normalized)
            self.history.set_setting("playlist_items", normalized)
            dialog.destroy()

        ttk.Button(dialog, text="Apply", command=apply_selection, style="Accent.TButton").grid(
            row=3, column=0, padx=14, pady=12, sticky="e"
        )
        dialog.grab_set()
        entry.focus_set()

    def add_download(self) -> None:
        url = self.url_entry.get().strip()
        mode = getattr(self, "mode", None)
        if mode is not None and mode.get().lower() == "image gallery":
            self._start_gallery_scan(url)
            return
        if mode is not None and mode.get().lower() == "website data":
            self._start_site_scrape(url)
            return
        pasted_links = split_pasted_links(url)
        if pasted_links:
            # Several links were pasted at once: queue each as its own download.
            accepted, _valid = self._add_batch_urls(pasted_links)
            self.url_entry.delete(0, "end")
            self._set_link_feedback(
                f"Added {accepted} of {len(pasted_links)} pasted links to the queue. "
                "Each one downloads and appears in history on its own."
            )
            return
        url = normalize_link_text(url)
        selected_destination = Path(self.destination.get()).expanduser()
        try:
            from license_manager import has_premium_feature
            import download_productivity
            if has_premium_feature(self.history, "download_productivity"):
                rules = download_productivity.load_organization_rules(self.history)
                organized_destination, _rule_name = download_productivity.organization_destination(
                    rules,
                    url=url,
                    mode=self.mode.get(),
                )
                if organized_destination is not None:
                    organized_destination.mkdir(parents=True, exist_ok=True)
                    selected_destination = organized_destination
        except (OSError, ValueError):
            pass
        provider_setting = getattr(self, "cloud_provider", None)
        provider_label = provider_setting.get() if provider_setting else "Local folder"
        cloud_folder_setting = getattr(self, "cloud_folder", None)
        cloud_folder = cloud_folder_setting.get().strip() if cloud_folder_setting else ""
        cloud_provider = {
            "Local folder": "local",
            "Amazon S3": "s3",
            "Google Drive": "google drive",
            "Dropbox": "dropbox",
        }.get(provider_label)
        if cloud_provider is None:
            messagebox.showerror("Invalid destination", "Choose a supported destination.")
            return
        source = self.source.get().lower()
        torrent_selected = source in {"torrent/magnet", "torrent"}

        try:
            parsed_url = urlsplit(url)
            torrent_url = is_torrent_url(url)
        except ValueError:
            messagebox.showerror(
                "Invalid link",
                "Enter a valid HTTP(S) link or magnet URI.",
            )
            return
        if torrent_selected and not torrent_url:
            messagebox.showerror(
                "Invalid torrent link",
                "Enter a magnet URI or a direct HTTP(S) .torrent link.",
            )
            return
        if not torrent_selected and not torrent_url and (
            parsed_url.scheme.lower() not in {"http", "https"}
            or not parsed_url.hostname
        ):
            messagebox.showerror(
                "Invalid link",
                "Enter a valid HTTP(S) link, or choose Torrent/magnet for a torrent link.",
            )
            return
        if self._has_pending_duplicate(url):
            messagebox.showwarning(
                "Download already queued",
                "This URL is already queued, scheduled, or downloading.",
            )
            return
        browser_cookie_setting = getattr(self, "browser_cookies", None)
        browser_cookies = normalize_cookie_source(
            browser_cookie_setting.get() if browser_cookie_setting else "none"
        )
        proxy_setting = getattr(self, "proxy_list", None)
        proxy_value = proxy_setting.get().strip() if proxy_setting else ""
        geo_bypass_country = getattr(self, "geo_bypass_country", None)
        geo_bypass_country = geo_bypass_country.get().strip().upper() if geo_bypass_country else ""
        if geo_bypass_country and not re.fullmatch(r"[A-Z]{2}", geo_bypass_country):
            messagebox.showerror("Invalid geo-bypass country", "Enter a two-letter ISO country code, such as US or GB.")
            return
        cookie_problem = cookie_source_error(browser_cookies)
        if cookie_problem:
            messagebox.showerror("Browser cookies", cookie_problem)
            return
        if (torrent_selected or torrent_url) and (
            proxy_value or browser_cookies != "none"
        ):
            messagebox.showerror(
                "Unsupported torrent option",
                "Proxies and browser cookies are not supported for torrent downloads.",
            )
            return
        previous_download = self.history.find_by_url(url)
        if (
            previous_download is not None
            and self.warn_on_duplicates.get()
            and not messagebox.askyesno(
                "Downloaded before",
                "This link is already in your download history.\n\n"
                "Would you like to download it again?",
                default=messagebox.NO,
            )
        ):
            return
        if cloud_provider == "local" and not self.destination.get().strip():
            messagebox.showerror("Choose a folder", "Select where downloaded files should be saved.")
            return
        if cloud_provider != "local":
            try:
                if not is_configured(cloud_provider):
                    raise RuntimeError(
                        f"Set up your {provider_label} account before adding this download."
                    )
            except (OSError, RuntimeError, ValueError) as error:
                messagebox.showerror("Cloud account not ready", str(error))
                return

        try:
            start_at = self._parse_scheduled_start(self.scheduled_start.get())
            max_speed = self._bandwidth_limit()
            quality = self._quality_key()
            checksum_algorithm, expected_checksum = self._checksum_options()
            parse_proxy_list(proxy_value)
            custom_headers = parse_custom_headers(
                self.custom_headers_text.get("1.0", "end-1c").splitlines()
                if hasattr(self, "custom_headers_text")
                else ()
            )
            retry_policy = RetryPolicy(
                int(self.retry_attempts.get()) if hasattr(self, "retry_attempts") else 10,
                float(self.retry_base_delay.get()) if hasattr(self, "retry_base_delay") else 1.0,
                float(self.retry_max_delay.get()) if hasattr(self, "retry_max_delay") else 30.0,
            )
            if (torrent_selected or torrent_url) and custom_headers:
                raise ValueError("Custom HTTP headers are not supported for torrent downloads.")
        except ValueError as error:
            messagebox.showerror("Invalid download option", str(error))
            return

        if (
            source == "direct file"
            and not torrent_url
            and cloud_provider == "local"
            and not proxy_value
            and browser_cookies == "none"
            and not custom_headers
            and (previous_download is None or not self.warn_on_duplicates.get())
        ):
            try:
                from unique_features import (
                    find_remote_sha256_duplicates,
                    probe_remote_sha256,
                )

                remote_sha256 = probe_remote_sha256(url)
                matches = (
                    find_remote_sha256_duplicates(
                        remote_sha256,
                        self.history.list_records(include_hidden=True),
                    )
                    if remote_sha256
                    else []
                )
            except (OSError, sqlite3.Error, ValueError) as error:
                messagebox.showwarning(
                    "Fingerprint check unavailable",
                    f"Could not check saved file fingerprints: {error}\n"
                    "The download can still be queued.",
                )
            else:
                if matches and not messagebox.askyesno(
                    "Identical file in history",
                    "The server's SHA-256 matches this completed file:\n\n"
                    f"{matches[0].path}\n\nQueue the file anyway?",
                    default=messagebox.NO,
                ):
                    return

        destination = (
            Path(tempfile.mkdtemp(prefix="smart-downloader-cloud-"))
            if cloud_provider != "local"
            else selected_destination
        )
        job_destination = (
            str(selected_destination)
            if cloud_provider == "local"
            else f"{provider_label} / {cloud_folder or '/'}"
        )
        status = "Scheduled" if start_at is not None else "Queued"
        try:
            job_id = str(self.history.add(url, status, job_destination))
        except (OSError, sqlite3.Error) as error:
            detail = str(error)
            if cloud_provider != "local":
                try:
                    shutil.rmtree(destination)
                except OSError as cleanup_error:
                    detail += (
                        f"\nTemporary staging folder could not be removed: "
                        f"{destination} ({cleanup_error})"
                    )
            messagebox.showerror("Could not save download history", detail)
            return

        cancel_event = threading.Event()
        resume_event = threading.Event()
        resume_event.set()
        self.cancel_events[job_id] = cancel_event
        self.resume_events[job_id] = resume_event
        self._download_paths[job_id] = destination
        self._job_destinations[job_id] = job_destination
        self.download_options[job_id] = {
            "url": url,
            "destination": destination,
            "source": source,
            "mode": self.mode.get().lower(),
            "quality": quality,
            "playlist_scope": self.playlist_scope.get().lower(),
            "playlist_items": self.playlist_items.get().strip(),
            "speed_mode": self.speed_mode.get().lower(),
            "max_speed": max_speed,
            "checksum_algorithm": checksum_algorithm,
            "expected_checksum": expected_checksum,
            "proxy": proxy_value,
            "browser_cookies": browser_cookies,
            "geo_bypass_country": geo_bypass_country,
            "custom_headers": custom_headers,
            "retry_policy": retry_policy,
            "auto_extract": getattr(self, "auto_extract", None).get()
            if getattr(self, "auto_extract", None)
            else False,
            "cloud_provider": cloud_provider,
            "cloud_folder": cloud_folder,
            "audio_languages": getattr(self, "audio_languages", None).get()
            if getattr(self, "audio_languages", None)
            else "all",
            "download_subtitles": getattr(self, "download_subtitles", None).get()
            if getattr(self, "download_subtitles", None)
            else False,
            "subtitle_languages": getattr(self, "subtitle_languages", None).get()
            if getattr(self, "subtitle_languages", None)
            else "en,hi",
            "filename_template": self._filename_template(),
            "job_priority": download_productivity.get_job_priority(
                self.history, job_id
            ),
            "duplicate_file_policy": self.history.get_setting(
                "duplicate_file_policy", "rename"
            ),
        }
        self.history.set_setting("retry_attempts", str(retry_policy.attempts))
        self.history.set_setting("retry_base_delay", str(retry_policy.base_delay))
        self.history.set_setting("retry_max_delay", str(retry_policy.max_delay))
        details = (
            datetime.fromtimestamp(start_at).astimezone().strftime("Starts %Y-%m-%d %H:%M")
            if start_at is not None
            else "Waiting"
        )
        self.jobs.insert(
            "",
            0,
            iid=job_id,
            values=(status, "—", details, job_destination, url),
        )
        self._queue_job_ids.append(job_id)
        self._refresh_job_style(job_id)
        self._apply_queue_filter()
        self._persist_job(job_id, status, "—", details)
        self.url_entry.delete(0, "end")
        self._set_link_feedback(
            f"Added to download history and queue: {url}\n"
            f"Status: {status}. Watch this task's row for live progress; "
            "select the completed task to play it in preview or Smart VLC."
        )
        if start_at is None:
            self.overall_progress.configure(mode="indeterminate", value=0)
            self.overall_progress.start(12)
            self.progress_summary.set("Queued - " + job_destination)
            self._submit_download(job_id)
        else:
            timer = threading.Timer(
                max(0.0, start_at - datetime.now().timestamp()),
                lambda: self.events.put(("start", job_id)),
            )
            timer.daemon = True
            self.schedule_timers[job_id] = timer
            timer.start()
            self.progress_summary.set(f"{details} - {job_destination}")

    def _submit_download(self, job_id: str) -> None:
        options = self.download_options.get(job_id)
        cancel_event = self.cancel_events.get(job_id)
        resume_event = self.resume_events.get(job_id)
        if options is None or cancel_event is None or resume_event is None or cancel_event.is_set():
            return
        scheduler = getattr(self, "download_scheduler", None)
        if scheduler is not None:
            # The gate hands this download's slot to the next queued download
            # while it is paused, and waits for a free slot after Resume.
            engine_resume_event = scheduler.gate(job_id, resume_event)

            def submit(fn, *args, **kwargs):
                priority = options.get("job_priority", "Normal")
                return scheduler.submit(
                    job_id,
                    fn,
                    *args,
                    priority=priority,
                    **kwargs,
                )
        else:
            engine_resume_event = resume_event
            submit = self.executor.submit
        future = submit(
            download_url,
            options["url"],
            options["destination"],
            options["source"],
            options["mode"],
            options["quality"],
            options["playlist_scope"],
            cancel_event,
            lambda status, percent, details: self._handle_download_progress(
                job_id, status, percent, details
            ),
            options["speed_mode"],
            engine_resume_event,
            options["max_speed"],
            self.bandwidth_limiter,
            job_id,
            options["proxy"],
            options["browser_cookies"],
            custom_headers=options.get("custom_headers", {}),
            retry_policy=options.get("retry_policy", RetryPolicy()),
            audio_languages=options.get("audio_languages", "all"),
            download_subtitles=options.get("download_subtitles", False),
            subtitle_languages=options.get("subtitle_languages", "en,hi"),
            playlist_items=options.get("playlist_items", ""),
            geo_bypass_country=options.get("geo_bypass_country", ""),
            filename_template=options.get("filename_template", ""),
        )
        self._download_futures[job_id] = future
        future.add_done_callback(
            lambda result: self._download_future_finished(job_id, result)
        )

    def _handle_download_progress(
        self,
        job_id: str,
        status: str,
        percent: float | None,
        details: str,
    ) -> None:
        if status == "Playlist partially complete":
            self.download_options.setdefault(job_id, {})[
                "playlist_partial_summary"
            ] = details
        self._emit_download_progress(job_id, status, percent, details)

    def _emit_download_progress(
        self,
        job_id: str,
        status: str,
        percent: float | None,
        details: str,
    ) -> None:
        now = time.monotonic()
        with self._progress_lock:
            previous = self._last_progress_update.get(job_id)
            if previous and status == previous[1] and now - previous[0] < 0.05:
                return
            self._last_progress_update[job_id] = (now, status)
        self.events.put(("progress", job_id, status, percent, details))

    def _download_future_finished(self, job_id: str, future: Future[str]) -> None:
        if future.cancelled():
            self.events.put(
                ("finished", job_id, "Cancelled", "Cancelled before starting")
            )
            return
        self._job_finished(job_id, future)

    def _record_speed_sample(self, job_id: str, details: str) -> None:
        speed_match = re.search(r"([\d.]+)\s*(KiB/s|MiB/s|KB/s|MB/s)", details, re.I)
        now = time.monotonic()
        if speed_match:
            value = float(speed_match.group(1))
            unit = speed_match.group(2).lower()
            speed = value * (1024 if unit in {"kib/s", "kb/s"} else 1024 * 1024)
        else:
            amount_match = re.search(r"([\d.]+)\s*/\s*[\d.]+\s*MB", details, re.I)
            if amount_match is None:
                return
            amount = float(amount_match.group(1)) * 1024 * 1024
            previous = self._speed_state.get(job_id)
            self._speed_state[job_id] = (amount, now)
            if previous is None or now <= previous[1]:
                return
            speed = max(0.0, (amount - previous[0]) / (now - previous[1]))
        history = self._speed_history.setdefault(job_id, [])
        self._active_graph_job = job_id
        history.append(speed)
        del history[:-60]
        if now - self._last_graph_draw >= 1:
            self._last_graph_draw = now
            self._draw_speed_graph()

    def _draw_speed_graph(self) -> None:
        if not hasattr(self, "speed_graph"):
            return
        self.speed_graph.delete("all")
        width = max(self.speed_graph.winfo_width(), 120)
        height = max(self.speed_graph.winfo_height(), 50)
        samples = self._speed_history.get(self._active_graph_job or "", [])
        color = "#1769aa" if not self.dark_mode.get() else "#58a6ff"
        background = "#f4f6f8" if not self.dark_mode.get() else "#11161e"
        self.speed_graph.configure(background=background)
        self.speed_graph.create_text(
            8, 8, anchor="nw", text="Speed (last 60 samples)", fill=color
        )
        if len(samples) < 2:
            return
        maximum = max(max(samples), 1)
        points = []
        for index, speed in enumerate(samples):
            x = 8 + index * (width - 16) / max(len(samples) - 1, 1)
            y = height - 8 - (speed / maximum) * (height - 28)
            points.extend((x, y))
        self.speed_graph.create_line(*points, fill=color, width=2, smooth=True)
        self.speed_graph.create_text(
            width - 8, 8, anchor="ne", text=f"{maximum / (1024 * 1024):.2f} MB/s", fill=color
        )

    def open_sequence_dialog(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Download an image sequence")
        dialog.transient(self.root)
        dialog.resizable(False, False)
        pattern = tk.StringVar(value="https://example.com/image_{:03d}.jpg")
        start = tk.StringVar(value="1")
        end = tk.StringVar(value="500")
        ttk.Label(dialog, text="Link pattern (use {:03d} for the number)").grid(
            row=0, column=0, columnspan=2, padx=12, pady=(12, 4), sticky="w"
        )
        ttk.Entry(dialog, textvariable=pattern, width=60).grid(
            row=1, column=0, columnspan=2, padx=12, sticky="ew"
        )
        ttk.Label(dialog, text="From").grid(row=2, column=0, padx=12, pady=8, sticky="w")
        ttk.Entry(dialog, textvariable=start, width=12).grid(row=2, column=1, padx=12, pady=8, sticky="w")
        ttk.Label(dialog, text="To (up to 10,000 images)").grid(row=3, column=0, padx=12, sticky="w")
        ttk.Entry(dialog, textvariable=end, width=12).grid(row=3, column=1, padx=12, sticky="w")

        def add_sequence() -> None:
            try:
                urls = generate_sequence_urls(pattern.get().strip(), int(start.get()), int(end.get()))
            except ValueError as error:
                messagebox.showerror("Invalid sequence", str(error), parent=dialog)
                return
            old_source, old_mode = self.source.get(), self.mode.get()
            try:
                self.source.set("Direct file")
                self.mode.set("Video")
                accepted, _ = self._add_batch_urls(urls)
            finally:
                self.source.set(old_source)
                self.mode.set(old_mode)
            if accepted:
                self.progress_summary.set(f"Added {accepted} sequence image(s) to the download list.")
                dialog.destroy()

        ttk.Button(dialog, text="Add sequence", command=add_sequence, style="Accent.TButton").grid(
            row=4, column=0, columnspan=2, padx=12, pady=12, sticky="e"
        )
        dialog.grab_set()

    def toggle_pause_selected(self) -> None:
        selected = self.jobs.selection()
        if not selected:
            return
        job_id = selected[0]
        resume_event = self.resume_events.get(job_id)
        if resume_event is None or self.cancel_events.get(job_id, threading.Event()).is_set():
            return
        if resume_event.is_set():
            resume_event.clear()
            self.jobs.set(job_id, "status", "Paused")
            self.progress_summary.set("Paused - partial data is retained for resume")
            self.overall_progress.stop()
        else:
            resume_event.set()
            self.jobs.set(job_id, "status", "Resuming")
            self.progress_summary.set("Resuming download...")

    def resume_selected(self) -> None:
        selected = self.jobs.selection()
        if not selected:
            messagebox.showinfo(
                "Select a download",
                "Select an interrupted or failed download first.",
                parent=self.root,
            )
            return
        job_id = selected[0]
        status = self.jobs.set(job_id, "status")
        if status not in {"Interrupted", "Failed", "Cancelled"}:
            messagebox.showinfo(
                "Download cannot be resumed",
                "Choose a failed, cancelled, or interrupted download to retry.",
                parent=self.root,
            )
            return
        if job_id in self._resume_errors:
            messagebox.showerror(
                "Cannot resume download",
                self._resume_errors[job_id],
                parent=self.root,
            )
            return
        options = self.download_options.get(job_id)
        if options is None:
            messagebox.showerror(
                "Cannot resume download",
                "This history entry has no saved download information. "
                "Add the link again to start a new download.",
                parent=self.root,
            )
            return

        cancel_event = threading.Event()
        resume_event = threading.Event()
        resume_event.set()
        self.cancel_events[job_id] = cancel_event
        self.resume_events[job_id] = resume_event
        self.jobs.set(job_id, "status", "Queued")
        self.jobs.set(job_id, "progress", "—")
        self.jobs.set(job_id, "details", "Resuming saved download data")
        self._persist_job(job_id, "Queued", "—", "Resuming saved download data")
        self._refresh_job_style(job_id)
        self._apply_queue_filter()
        self.progress_summary.set(
            "Retrying download; any supported partial data will be resumed."
        )
        self._submit_download(job_id)

    # ---- one-click fixes for failed downloads -------------------------------
    def _show_failure_dialog(self, job_id: str, detail: str) -> None:
        from failure_actions import fix_actions
        from failure_dialog import FailureDialog
        from failure_explainer import explain_failure
        from update_engine import ytdlp_update_blocked

        existing = getattr(self, "_failure_dialog", None)
        try:
            if existing is not None and existing.winfo_exists():
                existing.add_more()
                return
        except tk.TclError:
            pass
        _category, actions = fix_actions(detail, can_update=not ytdlp_update_blocked())
        cause, step = explain_failure(detail)
        self._failure_dialog = FailureDialog(
            self.root, "Download failed", cause, step, detail, actions,
            lambda key, job=job_id: self._run_failure_fix(job, key),
        )

    def _run_failure_fix(self, job_id: str, key: str) -> None:
        options = self.download_options.get(job_id)
        if key == "fresh_link":
            self.url_entry.focus_set()
            self.url_entry.selection_range(0, "end")
            self.progress_summary.set("Paste a fresh link from the video page, then press Add download.")
            return
        if options is None:
            return
        if key == "cookies":
            before = self.browser_cookies.get()
            self._choose_cookies_file()
            if self.browser_cookies.get() == before:
                return
            options["browser_cookies"] = self.browser_cookies.get()
        elif key == "folder":
            before = self.destination.get()
            self._choose_folder()
            if self.destination.get() == before:
                return
            options["destination"] = Path(self.destination.get())
            self.jobs.set(job_id, "location", self.destination.get())
        elif key == "update":
            self._update_ytdlp_then_retry(job_id)
            return
        self._retry_failed_job(job_id)

    def _update_ytdlp_then_retry(self, job_id: str) -> None:
        from update_engine import update_ytdlp

        if getattr(self, "_ytdlp_update_active", False):
            return
        self._ytdlp_update_active = True
        self.progress_summary.set("Updating yt-dlp, then retrying…")

        def task() -> None:
            try:
                old, new = update_ytdlp()
                message = (f"yt-dlp updated {old} -> {new}; retrying." if old != new
                           else f"yt-dlp is already the newest ({new}); retrying once anyway.")
                failure = ""
            except Exception as error:
                message, failure = "", f"Could not update yt-dlp: {error}"
            self._ytdlp_update_active = False

            def done() -> None:
                if failure:
                    self.progress_summary.set(failure)
                    messagebox.showerror("yt-dlp update failed", failure, parent=self.root)
                    return
                self.progress_summary.set(message)
                self._retry_failed_job(job_id)

            self.root.after(0, done)

        self.executor.submit(task)

    def _retry_failed_job(self, job_id: str) -> None:
        """Select the failed row and run the normal retry."""
        try:
            self.jobs.selection_set(job_id)
        except tk.TclError:
            return
        self.resume_selected()

    def show_format_tips(self) -> None:
        from format_assistant import preset_details

        label = self.quality.get().lower()
        key = "best"
        if "balanced" in label:
            key = "balanced"
        elif "smaller" in label:
            key = "small"
        elif "compatible" in label:
            key = "compatible"
        elif "fastest" in label:
            key = "fast"
        name, details = preset_details(key)
        messagebox.showinfo("Format assistant", f"{name}\n\n{details}", parent=self.root)

    def _quality_key(self) -> str:
        label = self.quality.get().lower()
        if label.startswith("best"):
            return "best"
        if "balanced" in label:
            return "balanced"
        if "smaller" in label:
            return "small"
        if "compatible" in label:
            return "compatible"
        if "fastest" in label:
            return "fast"
        match = re.search(r"(\d{3,4}p)", label)
        if not match:
            raise ValueError(f"Unknown resolution option: {self.quality.get()}")
        return match.group(1)

    def open_download_folder(self) -> None:
        folder = Path(self.destination.get()).expanduser()
        self._open_path(folder)

    def open_selected_location(self) -> None:
        selected = self.jobs.selection()
        if not selected:
            messagebox.showinfo("Select a download", "Select a download row first.")
            return

        job_id = selected[0]
        if not self._integrity_guard(job_id):
            return
        cloud_destination = getattr(self, "_job_destinations", {}).get(job_id, "")
        if cloud_destination.startswith(
            ("Amazon S3 /", "Google Drive /", "Dropbox /")
        ):
            messagebox.showinfo(
                "Cloud destination",
                f"This download was uploaded to {cloud_destination}.",
            )
            return
        saved_path = self.jobs.set(job_id, "details")
        path = Path(saved_path)
        if (
            not saved_path
            or saved_path in {"Waiting", "Preparing", "Processing media"}
            or not path.exists()
        ):
            path = self._download_paths.get(job_id, Path(self.destination.get()))
        self._open_path(path)

    def _open_path(self, path: Path) -> None:
        try:
            path = path.expanduser().resolve()
            folder = path if path.is_dir() else path.parent
            folder.mkdir(parents=True, exist_ok=True)
            if sys.platform == "win32":
                if path.is_file():
                    subprocess.Popen(["explorer.exe", f"/select,{path}"])
                else:
                    os.startfile(folder)
            elif sys.platform == "darwin":
                if path.is_file():
                    subprocess.Popen(["open", "-R", str(path)])
                else:
                    subprocess.Popen(["open", str(folder)])
            else:
                opener = shutil.which("xdg-open")
                if not opener:
                    raise OSError("Could not find a desktop folder opener (xdg-open).")
                subprocess.Popen([opener, str(folder)])
        except OSError as error:
            messagebox.showerror("Could not open location", str(error))

    def show_help(self) -> None:
        messagebox.showinfo(
            self._t("Smart Downloader help"),
            "Getting started\n"
            "1. Paste the page or file link.\n"
            "2. Choose where to save it (Downloads is the usual choice).\n"
            "3. Keep the recommended settings, then click Add download.\n\n"
            "Use Batch... to paste several links or load them from a text file. "
            "Auto-fill copied links places copied web links into the link box when enabled.\n\n"
            "The app can remind you if you have already downloaded a link. Turn off "
            "Warn if already downloaded to stop these reminders. Finished downloads "
            "show a small notification. Your dark or light theme choice is remembered.\n\n"
            "Optional choices\n"
            "Choose Best audio or MP3 if you only want sound. Choose a lower picture "
            "quality to use less storage. Enter an MD5 or SHA-256 hash if you want the app "
            "to check that a downloaded file matches it. Pause, continue, or cancel a selected download "
            "with the buttons below the list. Use Open selected location to find a finished file.\n\n"
            "Choose Image gallery to preview and queue images found in common page image tags. "
            "Use Sequence... for numbered image links. Right-click a finished image to convert "
            "or resize it. The speed chart shows recent transfer speed.\n\n"
            "Your download list is saved between app launches. Clear finished hides old "
            "rows rather than deleting their history; turn on Show hidden and use Restore "
            "selected to bring a row back.\n\n"
            "Torrent links need aria2 to be installed. Only public links and content you "
            "have permission to save are supported. Some sites may block downloads or "
            "require unavailable sign-in.\n\n"
            f"{self._keyboard_shortcuts_text()}",
        )

    def cancel_selected(self) -> None:
        selected = self.jobs.selection()
        if not selected:
            return
        job_id = selected[0]
        cancel_event = self.cancel_events.get(job_id)
        if cancel_event:
            cancel_event.set()
            resume_event = self.resume_events.get(job_id)
            if resume_event:
                resume_event.set()
            future = getattr(self, "_download_futures", {}).get(job_id)
            if future:
                future.cancel()
            timer = self.schedule_timers.pop(job_id, None)
            if timer:
                timer.cancel()
                self.events.put(("finished", job_id, "Cancelled", "Scheduled download cancelled"))
            self.jobs.set(job_id, "status", "Cancelling…")
