from __future__ import annotations

from app_support import (
    json,
    webbrowser,
    tk,
    Path,
    filedialog,
    messagebox,
    simpledialog,
    ttk,
    urlsplit,
    save_credentials,
    is_torrent_url,
    MAX_SPEEDS,
    record_diagnostic,
    diagnostics_path,
    export_diagnostics,
    NoPublishedReleaseError,
    UpdateError,
    check_for_update,
    download_verified_update,
    update_ytdlp,
    LANGUAGES,
    APP_VERSION,
    translate,
)
from cookies import cookie_source_error
from download_scheduler import (
    MAX_PARALLEL_DOWNLOADS,
    MIN_PARALLEL_DOWNLOADS,
    clamp_parallel_downloads,
)

class PreferencesMixin:
    def open_license_feature_preview(self) -> None:
        from unique_features import preview_license_feature

        feature = getattr(self, "license_preview_feature", None)
        feature_name = feature.get() if feature is not None else "professional exports"
        title, description = preview_license_feature(feature_name)
        messagebox.showinfo(
            f"{title} preview",
            f"{description}\n\nThis is a static demonstration. No premium action is executed.",
            parent=getattr(self, "settings_window", self.root),
        )

    def _refresh_license_status(self) -> None:
        from license_manager import read_status, expiry_warning

        if not hasattr(self, "license_status_text"):
            return
        status = read_status(self.history)
        if status.valid:
            feature_text = ", ".join(status.features) or "all premium features"
            warning = expiry_warning(status)
            text = (
                f"Premium active\nCustomer: {status.customer or 'Not specified'}\n"
                f"Expires: {status.expires}\nFeatures: {feature_text}"
            )
            if status.trial:
                text = (
                    f"Free trial active\nExpires: {status.expires}\n"
                    f"Trial time remaining: {status.days_remaining} day(s)"
                )
            if warning:
                text += f"\n\nWarning: {warning}"
        else:
            text = f"Not active — {status.message}\nThis computer ID: {status.device_id}"
        self.license_status_text.set(text)

    def _activate_premium_license(self) -> None:
        from license_manager import activate_license

        code = getattr(self, "license_code", None)
        if code is None:
            messagebox.showerror("Premium license", "The license field is unavailable.", parent=getattr(self, "settings_window", self.root))
            return
        status = activate_license(self.history, code.get())
        if status.valid:
            code.set("")
            messagebox.showinfo(
                "Premium license activated",
                f"The license is active until {status.expires}.",
                parent=getattr(self, "settings_window", self.root),
            )
        else:
            messagebox.showerror(
                "License not activated",
                status.message,
                parent=getattr(self, "settings_window", self.root),
            )
        self._refresh_license_status()

    def _remove_premium_license(self) -> None:
        from license_manager import remove_license

        if not messagebox.askyesno(
            "Remove premium license",
            "Remove the activated premium license from this computer?",
            parent=getattr(self, "settings_window", self.root),
        ):
            return
        remove_license(self.history)
        if hasattr(self, "license_code"):
            self.license_code.set("")
        self._refresh_license_status()

    def _copy_device_id(self) -> None:
        from license_manager import device_id

        try:
            self.root.clipboard_clear()
            self.root.clipboard_append(device_id())
            messagebox.showinfo(
                "Device ID copied",
                "Send this ID to the administrator to prepare a license.",
                parent=getattr(self, "settings_window", self.root),
            )
        except tk.TclError as error:
            messagebox.showerror(
                "Could not copy Device ID",
                str(error),
                parent=getattr(self, "settings_window", self.root),
            )

    def _choose_cookies_file(self) -> None:
        """Pick an exported cookies.txt; the browser setting then shows file:<path>."""
        path = filedialog.askopenfilename(
            title=self._t("Choose a cookies.txt file"),
            filetypes=[("Cookies file", "*.txt"), ("All files", "*.*")],
        )
        if not path:
            return
        problem = cookie_source_error("file:" + path)
        if problem:
            messagebox.showerror(self._t("Browser cookies"), problem)
            return
        self.browser_cookies.set("file:" + path)

    def _save_language_preference(self, *_args: object) -> None:
        language = self.language.get()
        if language not in LANGUAGES:
            raise ValueError(f"Unsupported language: {language}")
        self.history.set_setting("language", language)
        messagebox.showinfo(
            translate("Language saved", language),
            translate("Restart Smart Downloader to apply the selected language.", language),
            parent=self.settings_window,
        )

    def _save_accessibility_preferences(self) -> None:
        self.history.set_setting("large_text", "1" if self.large_text.get() else "0")
        self.history.set_setting(
            "high_contrast", "1" if self.high_contrast.get() else "0"
        )
        self._apply_theme()

    def _save_update_preference(self) -> None:
        self.history.set_setting(
            "check_updates", "1" if self.check_updates.get() else "0"
        )

    def _save_geo_bypass_country(self, *_args: object) -> None:
        country = self.geo_bypass_country.get().strip().upper()
        self.geo_bypass_country.set(country)
        self.history.set_setting("geo_bypass_country", country)

    def _save_parallel_downloads(self, *_args: object) -> None:
        """Apply the Parallel downloads setting as soon as a valid number is entered."""
        try:
            requested = int(self.max_parallel_downloads.get().strip())
        except ValueError:
            return  # Still typing; FocusOut restores a valid value.
        if not MIN_PARALLEL_DOWNLOADS <= requested <= MAX_PARALLEL_DOWNLOADS:
            return
        self.history.set_setting("max_parallel_downloads", str(requested))
        scheduler = getattr(self, "download_scheduler", None)
        if scheduler is not None:
            scheduler.set_max_parallel(requested)

    def _normalize_parallel_downloads(self, *_args: object) -> None:
        value = clamp_parallel_downloads(
            self.max_parallel_downloads.get(),
            default=clamp_parallel_downloads(
                self.history.get_setting("max_parallel_downloads", "")
            ),
        )
        self.max_parallel_downloads.set(str(value))
        self._save_parallel_downloads()

    def _save_media_preferences(self, *_args: object) -> None:
        if hasattr(self, "audio_languages"):
            self.history.set_setting("audio_languages", self.audio_languages.get())
        if hasattr(self, "download_subtitles"):
            self.history.set_setting(
                "download_subtitles", "1" if self.download_subtitles.get() else "0"
            )
        if hasattr(self, "subtitle_languages"):
            self.history.set_setting("subtitle_languages", self.subtitle_languages.get().strip())

    def _save_shutdown_preference(self, *_args: object) -> None:
        if hasattr(self, "shutdown_on_complete"):
            self.history.set_setting(
                "shutdown_on_complete", "1" if self.shutdown_on_complete.get() else "0"
            )

    def _save_diagnostics_preference(self) -> None:
        self._diagnostics_enabled = self.diagnostics_enabled.get()
        self.history.set_setting(
            "diagnostics_enabled",
            "1" if self._diagnostics_enabled else "0",
        )

    def _capture_diagnostic(self, component: str, error: BaseException) -> None:
        try:
            record_diagnostic(
                getattr(self, "_diagnostics_enabled", False),
                component,
                error,
            )
        except OSError as write_error:
            self.events.put(("diagnostic_failed", str(write_error)))

    def _export_local_diagnostics(self) -> None:
        destination_name = filedialog.asksaveasfilename(
            parent=self.settings_window,
            title="Export local diagnostics",
            defaultextension=".jsonl",
            filetypes=(("JSON Lines", "*.jsonl"),),
        )
        if not destination_name:
            return
        try:
            exported = export_diagnostics(Path(destination_name))
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Could not export diagnostics", str(error), parent=self.settings_window
            )
            return
        messagebox.showinfo(
            "Diagnostics exported",
            f"Saved local diagnostic events to:\n{exported}",
            parent=self.settings_window,
        )

    def _export_history_csv(self) -> None:
        parent = getattr(self, "settings_window", self.root)
        destination = filedialog.asksaveasfilename(
            parent=parent,
            title="Export download history to CSV",
            defaultextension=".csv",
            filetypes=(("CSV (Comma delimited)", "*.csv"), ("All files", "*.*")),
        )
        if not destination:
            return
        try:
            count = self.history.export_to_csv(Path(destination))
        except (OSError, ValueError) as error:
            messagebox.showerror(
                "Could not export history", str(error), parent=parent
            )
            return
        messagebox.showinfo(
            "History exported",
            f"Exported {count} download record(s) to:\n{destination}",
            parent=parent,
        )

    def _flush_usage(self, *, repeat: bool = True) -> None:
        """Move bytes counted by the download threads into history and refresh the label."""
        from usage_meter import METER, today_key, usage_text

        try:
            self.history.add_usage(today_key(), METER.drain())
            today, month, _ever = self.history.usage_totals(today_key())
            self.data_used_text.set(usage_text(today, month) if (today or month) else "")
        except Exception as error:  # never let bookkeeping disturb a download
            self._capture_diagnostic("data usage", error)
        if repeat:
            self.root.after(3000, self._flush_usage)

    def _refresh_ytdlp_weekly(self) -> None:
        """Quietly keep yt-dlp current (not in the packaged app): once a week."""
        import time
        from update_engine import update_ytdlp, ytdlp_update_blocked

        if ytdlp_update_blocked() or getattr(self, "_ytdlp_update_active", False):
            return
        try:
            last = float(self.history.get_setting("ytdlp_last_refresh", "0") or 0)
        except (TypeError, ValueError):
            last = 0.0
        if time.time() - last < 7 * 24 * 3600:
            return
        self._ytdlp_update_active = True

        def task() -> None:
            try:
                old, new = update_ytdlp()
                self.history.set_setting("ytdlp_last_refresh", str(time.time()))
                if old != new:
                    self.root.after(0, lambda: self.progress_summary.set(f"yt-dlp refreshed: {old} -> {new}"))
            except Exception as error:
                self._capture_diagnostic("ytdlp weekly refresh", error)
            finally:
                self._ytdlp_update_active = False

        self.executor.submit(task)

    def _update_ytdlp_action(self) -> None:
        if getattr(self, "_ytdlp_update_active", False):
            return
        self._ytdlp_update_active = True
        self.progress_summary.set("Updating yt-dlp library…")

        def task() -> None:
            parent = getattr(self, "settings_window", self.root)
            try:
                old_version, new_version = update_ytdlp()
                self._ytdlp_update_active = False
                if old_version != new_version:
                    summary = f"yt-dlp updated: {old_version} -> {new_version}"
                    dialog_text = (
                        f"yt-dlp was successfully updated!\n\n"
                        f"Previous version: {old_version}\n"
                        f"Installed version: {new_version}"
                    )
                else:
                    summary = f"yt-dlp is up to date ({new_version})"
                    dialog_text = f"yt-dlp is already at the latest version ({new_version})."
                self.progress_summary.set(summary)
                self.root.after(0, lambda: messagebox.showinfo(
                    "yt-dlp update", dialog_text, parent=parent
                ))
            except Exception as error:
                self._ytdlp_update_active = False
                self._capture_diagnostic("ytdlp update", error)
                self.progress_summary.set(f"yt-dlp update failed: {error}")
                # Python deletes the `as error` name when this block ends, so the
                # deferred callback must capture the text now, not the variable.
                failure_text = f"Could not update yt-dlp:\n{error}"
                self.root.after(0, lambda: messagebox.showerror(
                    "yt-dlp update failed",
                    failure_text,
                    parent=parent,
                ))

        self.executor.submit(task)

    def _check_for_updates(self, *, interactive: bool) -> None:
        if getattr(self, "_update_check_active", False):
            return
        self._update_check_active = True
        if interactive:
            self.progress_summary.set("Checking for updates…")
        try:
            future = self.executor.submit(check_for_update, APP_VERSION)
        except RuntimeError as error:
            self._update_check_active = False
            self._capture_diagnostic("update check", error)
            messagebox.showerror("Update check failed", str(error), parent=self.root)
            return

        def poll() -> None:
            if not future.done():
                self.root.after(100, poll)
                return
            self._update_check_active = False
            try:
                update = future.result()
            except NoPublishedReleaseError as error:
                self.progress_summary.set(str(error))
                if interactive:
                    messagebox.showinfo(
                        "No release published yet", str(error), parent=self.root
                    )
                return
            except (UpdateError, OSError) as error:
                self._capture_diagnostic("update check", error)
                self.progress_summary.set(f"Update check failed: {error}")
                if interactive:
                    messagebox.showerror(
                        "Update check failed", str(error), parent=self.root
                    )
                return
            if update is None:
                self.progress_summary.set("Smart Downloader is up to date.")
                if interactive:
                    messagebox.showinfo(
                        "No update available",
                        "You are using the latest release.",
                        parent=self.root,
                    )
                return
            if messagebox.askyesno(
                "Update available",
                f"Version {update.version} is available. Download it now?\n\n"
                "The package SHA-256 will be verified before it is saved. "
                "Diagnostics are never included.",
                parent=self.root,
            ):
                self._download_update(update)

        self.root.after(100, poll)

    def _download_update(self, update) -> None:
        updates_directory = diagnostics_path().parent / "updates"
        filename = f"SmartDownloader14-{update.version}.zip"
        destination = updates_directory / filename
        self.progress_summary.set(f"Downloading verified update {update.version}…")
        future = self.executor.submit(download_verified_update, update, destination)

        def poll() -> None:
            if not future.done():
                self.root.after(100, poll)
                return
            try:
                package = future.result()
            except (UpdateError, OSError) as error:
                self._capture_diagnostic("update download", error)
                self.progress_summary.set(f"Update download failed: {error}")
                messagebox.showerror("Update download failed", str(error), parent=self.root)
                return
            self.progress_summary.set(f"Verified update saved to {package}")
            messagebox.showinfo(
                "Update verified",
                f"The release package passed SHA-256 verification and was saved to:\n"
                f"{package}\n\nClose the app, extract the ZIP, and replace the "
                "portable app files to finish updating.",
                parent=self.root,
            )

        self.root.after(100, poll)

    def _save_clipboard_preference(self) -> None:
        self.history.set_setting(
            "clipboard_autofill",
            "1" if self.clipboard_autofill.get() else "0",
        )

    def _save_extract_preference(self) -> None:
        self.history.set_setting("auto_extract", "1" if self.auto_extract.get() else "0")

    def _save_cloud_preferences(self, *_args: object) -> None:
        self.history.set_setting("cloud_provider", self.cloud_provider.get())
        self.history.set_setting("cloud_folder", self.cloud_folder.get())
        self._update_destination_mode()

    def _update_destination_mode(self) -> None:
        is_cloud = self.cloud_provider.get() != "Local folder"
        self.destination_label.set(
            "Temporary local staging" if is_cloud else "Save to"
        )
        self.destination_entry.configure(state="disabled" if is_cloud else "normal")
        self.destination_browse_button.configure(state="disabled" if is_cloud else "normal")

    def _configure_cloud_account(self) -> None:
        provider = self.cloud_provider.get()
        try:
            if provider == "Amazon S3":
                access_key = simpledialog.askstring(
                    "Amazon S3 setup", "Access key ID:", parent=self.root
                )
                if not access_key:
                    return
                secret_key = simpledialog.askstring(
                    "Amazon S3 setup", "Secret access key:", show="*", parent=self.root
                )
                if not secret_key:
                    return
                bucket = simpledialog.askstring(
                    "Amazon S3 setup", "Bucket name:", parent=self.root
                )
                if not bucket:
                    return
                region = simpledialog.askstring(
                    "Amazon S3 setup", "Region (for example, us-east-1):", parent=self.root
                )
                if not region:
                    return
                save_credentials(provider, {
                    "access_key": access_key,
                    "secret_key": secret_key,
                    "bucket": bucket,
                    "region": region,
                })
            elif provider == "Google Drive":
                config_file = filedialog.askopenfilename(
                    parent=self.root,
                    title="Choose Google OAuth client JSON",
                    filetypes=(("JSON files", "*.json"),),
                )
                if not config_file:
                    return
                config_text = Path(config_file).read_text(encoding="utf-8")
                config_value = json.loads(config_text)
                if not isinstance(config_value, dict) or not (
                    "installed" in config_value or "web" in config_value
                ):
                    raise ValueError("Choose a Google OAuth client configuration JSON file.")
                save_credentials(provider, {"client_config": config_text})
            elif provider == "Dropbox":
                app_key = simpledialog.askstring(
                    "Dropbox setup", "Dropbox app key:", parent=self.root
                )
                if not app_key:
                    return
                app_secret = simpledialog.askstring(
                    "Dropbox setup", "Dropbox app secret:", show="*", parent=self.root
                )
                if not app_secret:
                    return
                import dropbox

                flow = dropbox.DropboxOAuth2FlowNoRedirect(
                    app_key,
                    consumer_secret=app_secret,
                    token_access_type="offline",
                )
                authorization_url = flow.start()
                if not webbrowser.open(authorization_url):
                    messagebox.showinfo(
                        "Dropbox sign-in",
                        f"Open this address in your browser:\n{authorization_url}",
                        parent=self.root,
                    )
                auth_code = simpledialog.askstring(
                    "Dropbox sign-in",
                    "Sign in in your browser, then paste the authorization code:",
                    parent=self.root,
                )
                if not auth_code:
                    return
                try:
                    result = flow.finish(auth_code.strip())
                except dropbox.exceptions.DropboxException as error:
                    raise RuntimeError(f"Dropbox sign-in failed: {error}") from error
                if not result.refresh_token:
                    raise RuntimeError(
                        "Dropbox did not return a refresh token. Check the app's offline access settings."
                    )
                save_credentials(provider, {
                    "access_token": result.access_token,
                    "refresh_token": result.refresh_token,
                    "app_key": app_key,
                    "app_secret": app_secret,
                })
            else:
                messagebox.showinfo(
                    "Cloud setup",
                    "Choose Amazon S3, Google Drive, or Dropbox first.",
                    parent=self.root,
                )
                return
        except (ValueError, OSError, RuntimeError, json.JSONDecodeError) as error:
            messagebox.showerror("Cloud account setup failed", str(error), parent=self.root)
            return
        messagebox.showinfo(
            "Cloud account saved",
            f"{provider} credentials were saved in the operating system credential store.",
            parent=self.root,
        )

    def _watch_clipboard(self) -> None:
        if self.clipboard_autofill.get():
            try:
                clipboard = self.root.clipboard_get().strip()
            except (tk.TclError, OSError) as error:
                clipboard = None
                message = f"Clipboard temporarily unavailable: {error}"
                if getattr(self, "_last_clipboard_error", None) != message:
                    self.progress_summary.set(message)
                self._last_clipboard_error = message
            else:
                self._last_clipboard_error = None
            if clipboard is not None and clipboard != self._last_clipboard:
                self._last_clipboard = clipboard
                try:
                    parsed = urlsplit(clipboard)
                except ValueError:
                    parsed = None
                if (
                    parsed is not None
                    and parsed.scheme.lower() in {"http", "https"}
                    and parsed.hostname
                    and self.url_entry.get().strip()
                    in {"", self._last_autofilled_clipboard}
                ):
                    self.url_entry.delete(0, "end")
                    self.url_entry.insert(0, clipboard)
                    self._last_autofilled_clipboard = clipboard
        self.root.after(800, self._watch_clipboard)

    def open_batch_dialog(self) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title("Add several links")
        dialog.transient(self.root)
        dialog.geometry("680x440")
        dialog.minsize(500, 320)
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(1, weight=1)
        ttk.Label(
            dialog,
            text=(
                "Paste one public link per line. Blank lines are ignored. "
                "Checksum verification is not applied to batch links."
            ),
            padding=(12, 10),
        ).grid(row=0, column=0, sticky="w")
        links = tk.Text(dialog, wrap="none", undo=True)
        links.grid(row=1, column=0, sticky="nsew", padx=12)
        actions = ttk.Frame(dialog, padding=12)
        actions.grid(row=2, column=0, sticky="ew")

        def load_file() -> None:
            path = filedialog.askopenfilename(
                parent=dialog,
                title="Load links from a text file",
                filetypes=(("Text files", "*.txt"), ("All files", "*.*")),
            )
            if not path:
                return
            try:
                content = Path(path).read_text(encoding="utf-8-sig")
            except (OSError, UnicodeError) as error:
                messagebox.showerror("Could not read link file", str(error), parent=dialog)
                return
            links.delete("1.0", "end")
            links.insert("1.0", content)

        def paste_clipboard() -> None:
            try:
                content = self.root.clipboard_get()
            except tk.TclError as error:
                messagebox.showwarning(
                    "Clipboard unavailable",
                    f"Could not read the clipboard: {error}",
                    parent=dialog,
                )
                return
            links.delete("1.0", "end")
            links.insert("1.0", content)

        def add_all() -> None:
            candidates = [
                line.strip()
                for line in links.get("1.0", "end-1c").splitlines()
                if line.strip()
            ]
            accepted, valid_count = self._add_batch_urls(candidates)
            if accepted:
                self.progress_summary.set(f"Added {accepted} link(s) to the download list.")
                dialog.destroy()
            else:
                messagebox.showinfo(
                    "No links added",
                    f"No links were added from {valid_count} valid link(s). "
                    "Check for duplicate warnings or invalid download options.",
                    parent=dialog,
                )

        ttk.Button(actions, text="Load from .txt file", command=load_file).pack(side="left")
        ttk.Button(actions, text="Paste from clipboard", command=paste_clipboard).pack(
            side="left", padx=(6, 0)
        )
        ttk.Button(actions, text="Add all", command=add_all, style="Accent.TButton").pack(
            side="right"
        )
        ttk.Button(actions, text="Close", command=dialog.destroy).pack(
            side="right", padx=(0, 6)
        )
        links.focus_set()
        dialog.grab_set()

    def _add_batch_urls(self, candidates: list[str]) -> tuple[int, int]:
        previous_value = self.url_entry.get()
        previous_checksum = self.expected_checksum.get()
        self.expected_checksum.set("")
        accepted = 0
        valid_count = 0
        try:
            for url in candidates:
                try:
                    parsed = urlsplit(url)
                except ValueError:
                    continue
                if (
                    parsed.scheme.lower() not in {"http", "https"}
                    or not parsed.hostname
                ) and not is_torrent_url(url):
                    continue
                valid_count += 1
                self.url_entry.delete(0, "end")
                self.url_entry.insert(0, url)
                before = len(self.jobs.get_children())
                self.add_download()
                if len(self.jobs.get_children()) > before:
                    accepted += 1
        finally:
            self.url_entry.delete(0, "end")
            self.url_entry.insert(0, previous_value)
            self.expected_checksum.set(previous_checksum)
        return accepted, valid_count

    def _update_global_bandwidth(self, *_args: object) -> None:
        try:
            MAX_SPEEDS[self.global_max_speed.get()]
        except KeyError as error:
            messagebox.showerror("Invalid global bandwidth cap", str(error))
            return
        self._apply_effective_bandwidth_limit()

    def _save_duplicate_preference(self) -> None:
        self.history.set_setting(
            "warn_on_duplicates",
            "1" if self.warn_on_duplicates.get() else "0",
        )

    def _save_theme_preference(self) -> None:
        self.history.set_setting("dark_mode", "1" if self.dark_mode.get() else "0")
        self._apply_theme()
        self._draw_speed_graph()

    def _use_recommended_settings(self) -> None:
        self.source.set("Auto")
        self.mode.set("Video")
        self.quality.set("1080p (Full HD)")
        self.playlist_scope.set("Auto (from link)")
        self.speed_mode.set("Balanced")
        self.max_speed.set("Unlimited")
        self.progress_summary.set(
            "Recommended settings selected. Paste a link, choose a folder, then add the download."
        )
