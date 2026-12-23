"""'Website data': paste a link, get the page's data as Excel / CSV / JSON / Markdown."""
from __future__ import annotations

import hashlib
import os
import threading
import tkinter as tk
from collections.abc import Callable
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
from urllib.parse import urlsplit

import json
import sqlite3
import time

import site_assets
import site_batch
import site_custom
import site_export
import site_sample
import site_profiles
import site_schedule
import site_schedule_runner
import site_scraper
import site_task_scheduler
import market_watch
from site_scraper import RobotsDisallowed, ScrapeError

LIMITS_TEXT = (
    "Reads the page the way a browser first receives it. It does not sign in, solve CAPTCHAs or get "
    "around blocks, and pages that fill themselves in with JavaScript may give little. Only collect "
    "data you are allowed to use."
)


class SiteDataMixin:
    def _select_website_data_mode(self) -> None:
        self.mode.set("Website data")
        self.url_entry.focus_set()
        self.progress_summary.set("Paste a web page link, then click Add download to collect its data.")

    def _start_site_scrape(self, raw_url: str) -> None:
        from link_compatibility import normalize_link_text

        folder_text = self.destination.get().strip()
        urls, _problems = site_batch.parse_site_list(raw_url)
        # Nothing pasted, or several links pasted: the many-websites window.
        if len(urls) > 1 or not raw_url.strip():
            if not folder_text:
                messagebox.showerror(
                    self._t("Choose a folder"),
                    self._t("Select where the data files should be saved."), parent=self.root)
                return
            self._site_batch_dialog("\n".join(urls), Path(folder_text).expanduser())
            return
        url = normalize_link_text(raw_url)
        parts = urlsplit(url)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            messagebox.showerror(
                self._t("Invalid page link"),
                self._t("Enter a valid public HTTP or HTTPS page link."), parent=self.root)
            return
        if not folder_text:
            messagebox.showerror(
                self._t("Choose a folder"),
                self._t("Select where the data files should be saved."), parent=self.root)
            return
        self._site_options_dialog(url, Path(folder_text).expanduser())

    # ------------------------------------------------------------ options window
    def _site_options_dialog(self, url: str, folder: Path) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title(self._t("Get website data"))
        dialog.transient(self.root)
        dialog.resizable(False, False)
        dialog.columnconfigure(0, weight=1)
        body = ttk.Frame(dialog, padding=16)
        body.grid(sticky="nsew")
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text=self._t("Address"), style="Section.TLabel").grid(row=0, column=0, sticky="w")
        ttk.Label(body, text=url, wraplength=520).grid(row=1, column=0, sticky="w", pady=(0, 10))

        scope = tk.StringVar(value="none")
        pages = tk.IntVar(value=5)
        ttk.Label(body, text=self._t("How much to read"), style="Section.TLabel").grid(row=2, column=0, sticky="w")
        for row, (value, label) in enumerate((
                ("none", "Just this page"),
                ("next", "This page and the pages after it (follows 'Next')"),
                ("site", "This page and other pages of the same website")), start=3):
            ttk.Radiobutton(body, text=self._t(label), variable=scope, value=value).grid(row=row, column=0, sticky="w")
        pages_row = ttk.Frame(body)
        pages_row.grid(row=6, column=0, sticky="w", pady=(4, 10))
        ttk.Label(pages_row, text=self._t("Up to")).pack(side="left")
        ttk.Spinbox(pages_row, from_=1, to=site_scraper.MAX_SITE_PAGES, textvariable=pages, width=5).pack(side="left", padx=6)
        ttk.Label(pages_row, text=self._t("pages (waits a moment between pages to be polite)")).pack(side="left")

        ttk.Label(body, text=self._t("Save as"), style="Section.TLabel").grid(row=7, column=0, sticky="w")
        chosen = {f: tk.BooleanVar(value=f in {"xlsx", "json", "md"}) for f in site_export.FORMATS}
        format_grid = ttk.Frame(body)
        format_grid.grid(row=8, column=0, sticky="w")
        for number, fmt in enumerate(site_export.FORMATS):
            ttk.Checkbutton(format_grid, text=self._t(site_export.FORMAT_LABELS[fmt]), variable=chosen[fmt]).grid(
                row=number // 2, column=number % 2, sticky="w", padx=(0, 18))
        ttk.Label(body, text=self._t("The site's robots.txt is always respected."), style="Hint.TLabel").grid(
            row=13, column=0, sticky="w", pady=(10, 0))
        extras = ttk.Frame(body)
        extras.grid(row=18, column=0, sticky="w", pady=(6, 0))
        get_images = tk.BooleanVar(value=False)
        get_files = tk.BooleanVar(value=False)
        ttk.Checkbutton(extras, text=self._t("Also save the images"), variable=get_images).pack(side="left")
        ttk.Checkbutton(extras, text=self._t("Also save linked documents (PDF, Word, Excel, ZIP…)"), variable=get_files).pack(side="left", padx=12)
        convert_assets = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            body,
            text=self._t("Convert linked documents and images to Markdown (images need Tesseract OCR)"),
            variable=convert_assets,
        ).grid(row=19, column=0, sticky="w", pady=(4, 0))
        repeat = tk.StringVar(value="Don't repeat")
        repeat_row = ttk.Frame(body)
        repeat_row.grid(row=14, column=0, sticky="w", pady=(6, 0))
        ttk.Label(repeat_row, text=self._t("Repeat")).pack(side="left")
        ttk.Combobox(repeat_row, textvariable=repeat, state="readonly", width=16,
                     values=["Don't repeat", *site_schedule.EVERY]).pack(side="left", padx=6)
        ttk.Label(repeat_row, text=self._t("(only while this app is open)")).pack(side="left")
        sample = tk.BooleanVar(value=False)
        sample_pages = tk.IntVar(value=site_sample.SAMPLE_PAGES)
        sample_row = ttk.Frame(body)
        sample_row.grid(row=22, column=0, sticky="w", pady=(2, 0))
        ttk.Checkbutton(
            sample_row, text=self._t("Try a small sample first (no repeats or history comparisons)"),
            variable=sample).pack(side="left")
        ttk.Label(sample_row, text=self._t("Maximum sample pages (10-25):")).pack(side="left", padx=(8, 3))
        sample_count = ttk.Spinbox(
            sample_row, from_=site_sample.MIN_SAMPLE_PAGES, to=site_sample.MAX_SAMPLE_PAGES,
            textvariable=sample_pages, width=4, state="disabled",
        )
        sample_count.pack(side="left")

        def update_sample_count(*_args) -> None:
            sample_count.configure(state="readonly" if sample.get() else "disabled")

        sample.trace_add("write", update_sample_count)
        render = tk.BooleanVar(value=False)
        scroll_for_more = tk.BooleanVar(value=False)
        wait_selector = tk.StringVar(value="")
        click_selector = tk.StringVar(value="")
        click_limit = tk.IntVar(value=1)
        track_fields = tk.StringVar(value="")
        render_row = ttk.Frame(body)
        render_row.grid(row=15, column=0, sticky="w")
        render_checkbox = ttk.Checkbutton(
            render_row, text=self._t("Page needs JavaScript (opens it in your Edge/Chrome, slower)"), variable=render)
        render_checkbox.pack(side="left")
        scroll_checkbox = ttk.Checkbutton(
            render_row, text=self._t("Also scroll for more content (infinite-scroll pages)"),
            variable=scroll_for_more, state="disabled")
        scroll_checkbox.pack(side="left", padx=(14, 0))

        def update_scroll_checkbox(*_args) -> None:
            if render.get():
                scroll_checkbox.configure(state="normal")
            else:
                scroll_for_more.set(False)
                scroll_checkbox.configure(state="disabled")

        render.trace_add("write", update_scroll_checkbox)
        ttk.Label(body, text=self._t(LIMITS_TEXT), wraplength=520, style="Hint.TLabel").grid(
            row=16, column=0, sticky="w", pady=(10, 0))
        ttk.Label(body, text=f"{self._t('Files go to')}: {folder}", wraplength=520).grid(
            row=17, column=0, sticky="w", pady=(6, 0))

        clean = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            body, text=self._t("Clean the data (tidy spaces, real numbers and dates, merge repeated rows)"),
            variable=clean).grid(row=19, column=0, sticky="w", pady=(6, 0))
        feeds = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            body, text=self._t("Use public feeds (RSS/Atom, Shopify, WooCommerce, WordPress)"),
            variable=feeds).grid(row=20, column=0, sticky="w", pady=(2, 0))
        rules_state = {"text": "", "only": False}
        rules_label = tk.StringVar(value="")
        ttk.Label(body, textvariable=rules_label, style="Hint.TLabel").grid(row=21, column=0, sticky="w")

        def set_rules(text: str, only: bool) -> None:
            rules_state.update(text=text, only=only)
            rules_label.set(self._t("Custom rules are on") if text else "")

        try:
            profiles = site_profiles.load(self.history.get_setting(site_profiles.SETTING_KEY, "[]"))
        except (site_profiles.ProfileError, sqlite3.Error) as error:
            messagebox.showerror(self._t("Website profiles"), str(error), parent=dialog)
            profiles = []
        profile_by_label = {}
        profile_name = tk.StringVar(value="")
        profiles_row = ttk.Frame(body)
        profiles_row.grid(row=9, column=0, sticky="w", pady=(6, 0))
        ttk.Label(profiles_row, text=self._t("Site profile")).pack(side="left")
        profile_box = ttk.Combobox(profiles_row, textvariable=profile_name, state="readonly", width=34)
        profile_box.pack(side="left", padx=6)

        def refresh_profiles(selected=None) -> None:
            profile_by_label.clear()
            for profile in profiles:
                label = f"{profile.name} — {profile.host}"
                profile_by_label[label] = profile
            profile_box.configure(values=list(profile_by_label))
            profile_name.set(next(
                (label for label, profile in profile_by_label.items() if profile is selected),
                next(iter(profile_by_label), "")))

        matching_profile = site_profiles.for_url(profiles, url) if profiles else None
        refresh_profiles(matching_profile)

        def apply_profile() -> None:
            profile = profile_by_label.get(profile_name.get())
            if profile is None:
                messagebox.showinfo(self._t("Website profiles"), self._t("Choose a saved profile first."), parent=dialog)
                return
            scope.set(profile.follow)
            pages.set(profile.max_pages)
            set_rules(profile.rules_text, profile.rules_only)
            render.set(profile.render_js)
            scroll_for_more.set(profile.scroll_for_more)
            wait_selector.set(profile.wait_selector)
            click_selector.set(profile.click_selector)
            click_limit.set(profile.click_limit)
            track_fields.set(", ".join(profile.track_fields))
            clean.set(profile.clean)
            feeds.set(profile.use_feeds)

        def save_profile() -> None:
            name = simpledialog.askstring(
                self._t("Save website profile"), self._t("Profile name"), parent=dialog)
            if name is None:
                return
            try:
                profile = site_profiles.from_settings(name, url, {
                    "follow": scope.get(), "max_pages": int(pages.get()),
                    "rules_text": rules_state["text"], "rules_only": rules_state["only"],
                    "render_js": render.get(), "scroll_for_more": scroll_for_more.get(),
                    "wait_selector": wait_selector.get(), "click_selector": click_selector.get(),
                    "click_limit": int(click_limit.get()), "track_fields": track_fields.get(),
                    "clean": clean.get(), "use_feeds": feeds.get(),
                })
                replacing = next((item for item in profiles if item.host == profile.host
                                  and item.name.casefold() == profile.name.casefold()), None)
                if replacing and not messagebox.askyesno(
                        self._t("Replace profile?"), self._t("Replace the saved profile with this name?"),
                        parent=dialog):
                    return
                updated = site_profiles.upsert(profiles, profile)
                self.history.set_setting(site_profiles.SETTING_KEY, site_profiles.dump(updated))
            except (site_profiles.ProfileError, ValueError, tk.TclError, sqlite3.Error) as error:
                messagebox.showerror(self._t("Website profiles"), str(error), parent=dialog)
                return
            profiles[:] = updated
            refresh_profiles(profile)

        def delete_profile() -> None:
            profile = profile_by_label.get(profile_name.get())
            if profile is None:
                return
            if not messagebox.askyesno(
                    self._t("Delete profile?"), self._t(f"Delete the profile '{profile.name}'?"), parent=dialog):
                return
            updated = [item for item in profiles if item is not profile]
            try:
                self.history.set_setting(site_profiles.SETTING_KEY, site_profiles.dump(updated))
            except sqlite3.Error as error:
                messagebox.showerror(self._t("Website profiles"), str(error), parent=dialog)
                return
            profiles[:] = updated
            refresh_profiles()

        ttk.Button(profiles_row, text=self._t("Apply"), command=apply_profile).pack(side="left", padx=(0, 4))
        ttk.Button(profiles_row, text=self._t("Save current"), command=save_profile).pack(side="left", padx=4)
        ttk.Button(profiles_row, text=self._t("Delete"), command=delete_profile).pack(side="left", padx=4)

        try:
            templates = site_profiles.load_templates(
                self.history.get_setting(site_profiles.TEMPLATE_SETTING_KEY, "[]"),
            )
        except (site_profiles.ProfileError, sqlite3.Error) as error:
            messagebox.showerror(self._t("Extraction templates"), str(error), parent=dialog)
            templates = []
        template_by_label = {}
        template_name = tk.StringVar(value="")
        templates_row = ttk.Frame(body)
        templates_row.grid(row=13, column=0, sticky="w", pady=(4, 0))
        ttk.Label(templates_row, text=self._t("Reusable extraction template")).pack(side="left")
        template_box = ttk.Combobox(
            templates_row, textvariable=template_name, state="readonly", width=28,
        )
        template_box.pack(side="left", padx=6)

        def refresh_templates(selected=None) -> None:
            template_by_label.clear()
            for template in templates:
                template_by_label[template.name] = template
            template_box.configure(values=list(template_by_label))
            template_name.set(next(
                (label for label, template in template_by_label.items() if template is selected),
                next(iter(template_by_label), ""),
            ))

        refresh_templates()

        def apply_template() -> None:
            template = template_by_label.get(template_name.get())
            if template is None:
                messagebox.showinfo(
                    self._t("Extraction templates"),
                    self._t("Choose a saved extraction template first."),
                    parent=dialog,
                )
                return
            scope.set(template.follow)
            pages.set(template.max_pages)
            set_rules(template.rules_text, template.rules_only)
            render.set(template.render_js)
            scroll_for_more.set(template.scroll_for_more)
            wait_selector.set(template.wait_selector)
            click_selector.set(template.click_selector)
            click_limit.set(template.click_limit)
            track_fields.set(", ".join(template.track_fields))
            clean.set(template.clean)
            feeds.set(template.use_feeds)

        def save_template() -> None:
            name = simpledialog.askstring(
                self._t("Save extraction template"),
                self._t("Template name"),
                parent=dialog,
            )
            if name is None:
                return
            try:
                template = site_profiles.template_from_settings(name, {
                    "follow": scope.get(), "max_pages": int(pages.get()),
                    "rules_text": rules_state["text"], "rules_only": rules_state["only"],
                    "render_js": render.get(), "scroll_for_more": scroll_for_more.get(),
                    "wait_selector": wait_selector.get(), "click_selector": click_selector.get(),
                    "click_limit": int(click_limit.get()), "track_fields": track_fields.get(),
                    "clean": clean.get(), "use_feeds": feeds.get(),
                })
                existing = next(
                    (item for item in templates if item.name.casefold() == template.name.casefold()),
                    None,
                )
                if existing and not messagebox.askyesno(
                    self._t("Replace template?"),
                    self._t("Replace the saved template with this name?"),
                    parent=dialog,
                ):
                    return

                def update(raw: str) -> str:
                    current = site_profiles.load_templates(raw)
                    return site_profiles.dump_templates(
                        site_profiles.upsert_template(current, template),
                    )

                saved = self.history.update_setting(
                    site_profiles.TEMPLATE_SETTING_KEY, update, default="[]",
                )
                templates[:] = site_profiles.load_templates(saved)
            except (site_profiles.ProfileError, ValueError, tk.TclError, sqlite3.Error) as error:
                messagebox.showerror(self._t("Extraction templates"), str(error), parent=dialog)
                return
            refresh_templates(next(
                (item for item in templates if item.name.casefold() == template.name.casefold()),
                None,
            ))

        def delete_template() -> None:
            template = template_by_label.get(template_name.get())
            if template is None:
                return
            if not messagebox.askyesno(
                self._t("Delete template?"),
                self._t(f"Delete the template '{template.name}'?"),
                parent=dialog,
            ):
                return
            try:
                def update(raw: str) -> str:
                    current = site_profiles.load_templates(raw)
                    remaining = [
                        item for item in current
                        if item.name.casefold() != template.name.casefold()
                    ]
                    return site_profiles.dump_templates(remaining)

                saved = self.history.update_setting(
                    site_profiles.TEMPLATE_SETTING_KEY, update, default="[]",
                )
                templates[:] = site_profiles.load_templates(saved)
            except (site_profiles.ProfileError, sqlite3.Error) as error:
                messagebox.showerror(self._t("Extraction templates"), str(error), parent=dialog)
                return
            refresh_templates()

        ttk.Button(
            templates_row, text=self._t("Apply template"), command=apply_template,
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            templates_row, text=self._t("Save template"), command=save_template,
        ).pack(side="left", padx=4)
        ttk.Button(
            templates_row, text=self._t("Delete template"), command=delete_template,
        ).pack(side="left", padx=4)

        wait_row = ttk.Frame(body)
        wait_row.grid(row=10, column=0, sticky="w", pady=(4, 0))
        ttk.Label(wait_row, text=self._t("Wait for CSS selector")).pack(side="left")
        ttk.Entry(wait_row, textvariable=wait_selector, width=44).pack(side="left", padx=5)
        click_row = ttk.Frame(body)
        click_row.grid(row=11, column=0, sticky="w")
        ttk.Label(click_row, text=self._t("Load-more button selector")).pack(side="left")
        ttk.Entry(click_row, textvariable=click_selector, width=27).pack(side="left", padx=5)
        ttk.Label(click_row, text=self._t("Clicks")).pack(side="left")
        ttk.Spinbox(click_row, from_=1, to=site_profiles.MAX_CLICK_ACTIONS,
                    textvariable=click_limit, width=3).pack(side="left", padx=4)
        ttk.Label(click_row, text=self._t("native buttons outside forms only"),
                  style="Hint.TLabel").pack(side="left", padx=4)
        monitor_row = ttk.Frame(body)
        monitor_row.grid(row=12, column=0, sticky="w")
        ttk.Label(monitor_row, text=self._t("Monitor fields (blank = all)")).pack(side="left")
        ttk.Entry(monitor_row, textvariable=track_fields, width=48).pack(side="left", padx=6)

        buttons = ttk.Frame(body)
        buttons.grid(row=23, column=0, sticky="e", pady=(14, 0))
        ttk.Button(buttons, text=self._t("Custom rules…"), command=lambda: self._site_rules_dialog(
            dialog, rules_state["text"], rules_state["only"], url, set_rules)).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("History…"), command=lambda: self._site_history_window(folder)).pack(side="left", padx=(0, 8))
        ttk.Button(buttons, text=self._t("Scheduled…"), command=self._site_schedule_window).pack(side="left", padx=(0, 8))

        def many() -> None:
            dialog.destroy()
            self._site_batch_dialog(url, folder)

        ttk.Button(buttons, text=self._t("Many websites…"), command=many).pack(side="left", padx=(0, 30))

        def start() -> None:
            formats = [f for f, var in chosen.items() if var.get()]
            if not formats:
                messagebox.showerror(self._t("Choose a format"), self._t("Choose at least one file format."), parent=dialog)
                return
            try:
                count = max(1, int(pages.get()))
            except (tk.TclError, ValueError):
                count = 1
            try:
                profile = site_profiles.from_settings("Current settings", url, {
                    "follow": scope.get(), "max_pages": count,
                    "rules_text": rules_state["text"], "rules_only": rules_state["only"],
                    "render_js": render.get(), "scroll_for_more": scroll_for_more.get(),
                    "wait_selector": wait_selector.get(), "click_selector": click_selector.get(),
                    "click_limit": int(click_limit.get()), "track_fields": track_fields.get(),
                    "clean": clean.get(), "use_feeds": feeds.get(),
                })
            except (site_profiles.ProfileError, ValueError, tk.TclError) as error:
                messagebox.showerror(self._t("Invalid website profile settings"), str(error), parent=dialog)
                return
            settings = {
                "url": url, "folder": folder, "formats": formats,
                "follow": profile.follow, "max_pages": profile.max_pages if profile.follow != "none" else 1,
                "respect_robots": True, "render_js": profile.render_js,
                "scroll_for_more": profile.scroll_for_more, "wait_selector": profile.wait_selector,
                "click_selector": profile.click_selector, "click_limit": profile.click_limit,
                "track_fields": profile.track_fields, "repeat": repeat.get(),
                "images": get_images.get(), "documents": get_files.get(), "preview": True,
                "markdown_assets": convert_assets.get(),
                "rules_text": profile.rules_text, "rules_only": profile.rules_only,
                "clean": profile.clean, "use_feeds": profile.use_feeds,
            }
            if sample.get():
                settings = site_sample.apply_sample_mode(settings, sample_pages.get())
            dialog.destroy()
            self._run_site_scrape(settings)

        ttk.Button(buttons, text=self._t("Cancel"), command=dialog.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text=self._t("Get data"), style="Accent.TButton", command=start).pack(side="right")
        dialog.update_idletasks()
        dialog.geometry("+%d+%d" % (self.root.winfo_rootx() + 80, self.root.winfo_rooty() + 60))
        dialog.grab_set()

    # --------------------------------------------------------------- the work
    def _run_site_scrape(self, settings: dict) -> None:
        settings["respect_robots"] = True          # never switched off, not even by an older saved schedule
        try:
            from app_support import parse_custom_headers
            headers = parse_custom_headers(
                self.custom_headers_text.get("1.0", "end-1c").splitlines()
                if hasattr(self, "custom_headers_text") else ())
        except ValueError as error:
            messagebox.showerror(self._t("Invalid HTTP headers"), str(error), parent=self.root)
            return
        try:
            rules = site_custom.parse_rules(settings.get("rules_text", ""))
        except site_custom.RuleError as error:
            messagebox.showerror(self._t("Custom rules"), str(error), parent=self.root)
            return
        cancel = threading.Event()
        writing_text = self._t("Writing the files…")       # Tk variables must not be read from the worker thread
        state = {"message": self._t("Reading the page…"), "outcome": None}
        self._site_scrape_cancel = cancel
        self.progress_summary.set(state["message"])
        stats: dict = {}
        pause_flag = threading.Event()
        watcher = None
        if not settings.get("schedule_id") and settings.get("_site") is None and settings.get("follow") != "none":
            watcher = self._site_progress_window(cancel, pause_flag, stats, state)

        def work():
            lock_context = None
            if settings.get("schedule_id"):
                lock_context = site_schedule_runner.exclusive_run_lock(self.history)
                try:
                    acquired = lock_context.__enter__()
                except Exception as error:
                    return error
                if not acquired:
                    lock_context.__exit__(None, None, None)
                    return site_schedule_runner.RunSkipped()
            try:
                if settings.get("market_watch"):
                    from license_manager import has_premium_feature

                    if not has_premium_feature(self.history, "premium_monitoring"):
                        raise PermissionError("Market Watch requires a premium_monitoring license.")
                site = settings.get("_site")
                if site is None:
                    checkpoint_name = site_sample.checkpoint_name(
                        hashlib.sha256(settings["url"].encode("utf-8")).hexdigest()[:24], settings)
                    checkpoint = Path(settings["folder"]) / ".site_checkpoints" / checkpoint_name
                    # Scheduled re-checks remember the previous run's ETag/Last-Modified validators
                    # and page content, keyed to this exact combination of settings (same file the
                    # resume checkpoint uses, just its own name), so a page the server says is
                    # unchanged can be reused instead of re-downloaded and re-parsed every time.
                    # A schedule only gets its "schedule_id" once its first run has already
                    # finished (see _site_schedule_add below), so the very first run - the one
                    # that has "repeat" set instead - must also save a cache, or there would
                    # never be anything for the second, truly scheduled run to load back.
                    is_repeating = bool(settings.get("schedule_id")) or settings.get("repeat") in site_schedule.EVERY
                    conditional_cache = (
                        checkpoint.with_name(checkpoint.stem + ".conditional.json")
                        if is_repeating else None)
                    conditional, previous_pages = (
                        site_scraper.load_conditional_cache(str(conditional_cache))
                        if conditional_cache is not None else ({}, {}))
                    site = site_scraper.scrape(
                        settings["url"], follow=settings["follow"], max_pages=settings["max_pages"],
                        headers=headers, respect_robots=settings["respect_robots"], render_js=settings.get("render_js", False),
                        scroll_for_more=settings.get("scroll_for_more", False),
                        wait_selector=settings.get("wait_selector", ""),
                        click_selector=settings.get("click_selector", ""),
                        click_limit=settings.get("click_limit", 1),
                        checkpoint_path=str(checkpoint), rules=rules or None, rules_only=bool(settings.get("rules_only")),
                        clean=bool(settings.get("clean")), use_feeds=bool(settings.get("use_feeds")),
                        progress=lambda msg: state.__setitem__("message", msg), cancelled=cancel.is_set,
                        stats=stats, paused=pause_flag.is_set,
                        conditional=conditional or None, previous_pages=previous_pages or None)
                    if conditional_cache is not None:
                        site_scraper.save_conditional_cache(str(conditional_cache), site)
                    if not (site.datasets or any(p.text for p in site.pages)):
                        raise ScrapeError(
                            " ".join(site.notes) or "No readable data was found on this page.", "empty")
                    if settings.get("preview"):
                        return "preview", site
                state["message"] = writing_text
                folder, files = site_export.export_site(site, settings["folder"], settings["formats"])
                problems: list[str] = []
                convert_assets = bool(settings.get("markdown_assets"))
                if settings.get("images") or settings.get("documents") or convert_assets:
                    saved, problems = site_assets.save_assets(
                        site, folder,
                        images=bool(settings.get("images")) or convert_assets,
                        documents=bool(settings.get("documents")) or convert_assets,
                        progress=lambda msg: state.__setitem__("message", msg), cancelled=cancel.is_set)
                    files.extend(saved)
                    if problems:
                        site.notes.append(f"{len(problems)} image/file(s) could not be saved, e.g. {problems[0]}")
                    if convert_assets:
                        if saved:
                            from file_markdown import convert_files

                            conversion = convert_files(saved, folder)
                            files.extend(conversion.files)
                            files.append(conversion.combined_file)
                            if conversion.problems:
                                site.notes.append(
                                    f"{len(conversion.problems)} saved file(s) could not be converted; "
                                    f"details are listed in {conversion.combined_file.name}."
                                )
                        else:
                            site.notes.append("No linked files or images were saved for Markdown conversion.")
                change_text = ""
                if not settings.get("schedule_id") and settings.get("compare", True):
                    import site_history
                    key = site_history.config_key(
                        settings["url"], settings["follow"], settings["max_pages"],
                        site_custom.signature(rules), bool(settings.get("rules_only")), bool(settings.get("clean")),
                        bool(settings.get("render_js")), bool(settings.get("use_feeds")),
                        bool(settings.get("scroll_for_more")), settings.get("track_fields", []),
                        settings.get("wait_selector", ""), settings.get("click_selector", ""),
                        settings.get("click_limit", 1))
                    change_text = site_history.compare_and_record(
                        Path(settings["folder"]) / site_history.DB_NAME, key, settings["url"],
                        site_export.site_to_dict(site), folder / "changes.md",
                        track_fields=settings.get("track_fields", []))
                    if (folder / "changes.md").is_file():
                        files.append(folder / "changes.md")
                    settings["_history_text"] = change_text
                if settings.get("schedule_id"):
                    snapshot = folder / "snapshot.json"
                    current = site_export.site_to_dict(site)
                    snapshot.write_text(json.dumps(current, ensure_ascii=False), encoding="utf-8")
                    previous_path = Path(settings.get("last_json") or "")
                    if previous_path.is_file():
                        previous = json.loads(previous_path.read_text(encoding="utf-8"))
                        changes = site_schedule.diff_tables(
                            previous, current, track_fields=settings.get("track_fields", []))
                        files.append(site_schedule.write_change_report(
                            changes, folder / "changes.md", previous_path.parent.name))
                        change_text = site_schedule.summarize(changes)
                    else:
                        change_text = "First run (nothing to compare yet)"
                    settings["_snapshot"] = str(snapshot)
                    if settings.get("market_watch"):
                        config = market_watch.validate_config(
                            settings["market_watch"], current,
                        )
                        watch_result = market_watch.record_snapshot(
                            Path(self.history.database_path).with_name(market_watch.DB_NAME),
                            settings["schedule_id"],
                            config,
                            current,
                        )
                        change_text += f"; {watch_result.summary}"
                        deliveries = market_watch.send_alerts(
                            self.history, settings["url"], watch_result,
                        )
                        failures = [
                            item for item in deliveries
                            if item.startswith("Delivery failed:")
                        ]
                        if failures:
                            change_text += (
                                f"; {len(failures)} Market Watch alert delivery failure(s)"
                            )
                    settings["_change_text"] = change_text
                return site, folder, files
            except Exception as error:      # reported on the Tk thread below
                return error
            finally:
                if lock_context is not None:
                    lock_context.__exit__(None, None, None)

        future = self.executor.submit(work)

        def check() -> None:
            if not future.done():
                self.progress_summary.set(state["message"][:140])
                if watcher:
                    watcher["update"]()
                self.root.after(150, check)
                return
            self._site_scrape_cancel = None
            if watcher:
                watcher["close"]()
            outcome = future.result()
            if isinstance(outcome, tuple) and len(outcome) == 2 and outcome[0] == "preview":
                self._site_preview_then_save(settings, outcome[1])
                return
            self._site_scrape_finished(settings, outcome)

        self.root.after(150, check)

    def _site_progress_window(self, cancel, pause_flag, stats: dict, state: dict) -> dict:
        """Small window for a many-page crawl: pages read / waiting / failed, Pause and Stop."""
        window = tk.Toplevel(self.root)
        window.title(self._t("Reading the website"))
        window.transient(self.root)
        window.geometry("560x190")
        window.columnconfigure(0, weight=1)
        counts = tk.StringVar(value=self._t("Starting…"))
        ttk.Label(window, textvariable=counts, style="Section.TLabel", padding=(14, 12, 14, 4)).grid(row=0, column=0, sticky="w")
        bar = ttk.Progressbar(window, mode="determinate", maximum=100)
        bar.grid(row=1, column=0, sticky="ew", padx=14)
        detail = tk.StringVar(value="")
        ttk.Label(window, textvariable=detail, wraplength=520, style="Hint.TLabel").grid(row=2, column=0, sticky="w", padx=14, pady=6)
        buttons = ttk.Frame(window, padding=14)
        buttons.grid(row=3, column=0, sticky="e")
        pause_text, resume_text = self._t("Pause"), self._t("Resume")
        read_word, wait_word, fail_word = self._t("pages read"), self._t("waiting"), self._t("could not be read")
        pause_button = ttk.Button(buttons, text=pause_text)

        def toggle() -> None:
            if pause_flag.is_set():
                pause_flag.clear()
                pause_button.configure(text=pause_text)
            else:
                pause_flag.set()
                pause_button.configure(text=resume_text)

        def stop() -> None:
            pause_flag.clear()
            cancel.set()

        pause_button.configure(command=toggle)
        pause_button.pack(side="left", padx=4)
        ttk.Button(buttons, text=self._t("Stop"), command=stop).pack(side="left")
        window.protocol("WM_DELETE_WINDOW", stop)

        def update() -> None:
            if not stats:
                return
            read, limit = stats.get("read", 0), max(1, stats.get("limit", 1))
            counts.set(f"{read} {read_word} - {stats.get('waiting', 0)} {wait_word} - {stats.get('failed', 0)} {fail_word}")
            bar.configure(value=min(100, 100 * read / limit))
            detail.set(state["message"][:200])

        return {"update": update, "close": lambda: window.destroy() if window.winfo_exists() else None, "window": window}

    def _site_preview_then_save(self, settings: dict, site) -> None:
        def done(chosen) -> None:
            if chosen is None:
                self.progress_summary.set(self._t("Cancelled. Nothing was saved."))
                return
            site.datasets = chosen
            self._run_site_scrape({**settings, "_site": site, "preview": False})

        self.progress_summary.set(site.summary())
        self._site_preview_dialog(site, done)

    def _site_preview_dialog(self, site, on_done) -> None:
        """Show what was found; the user ticks the tables to save."""
        dialog = tk.Toplevel(self.root)
        dialog.title(self._t("What was found"))
        dialog.transient(self.root)
        dialog.geometry("820x520")
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(2, weight=1)
        dialog.rowconfigure(4, weight=1)
        ttk.Label(dialog, text=f"{site.title or site.start_url}\n{site.summary()}", wraplength=780).grid(
            row=0, column=0, sticky="w", padx=12, pady=(10, 4))
        ttk.Label(dialog, text=self._t("Select the tables to save (the text, links and images are saved too):")).grid(
            row=1, column=0, sticky="w", padx=12)
        tables = ttk.Treeview(dialog, columns=("rows", "cols", "kind", "trust"), selectmode="extended", height=6)
        tables.heading("#0", text=self._t("Table"))
        tables.heading("rows", text=self._t("Rows"))
        tables.heading("cols", text=self._t("Columns"))
        tables.heading("kind", text=self._t("Kind"))
        tables.heading("trust", text=self._t("Confidence"))
        tables.column("#0", width=300)
        for name, width in (("rows", 60), ("cols", 70), ("kind", 90), ("trust", 110)):
            tables.column(name, width=width, anchor="w")
        tables.grid(row=2, column=0, sticky="nsew", padx=12, pady=4)
        for index, dataset in enumerate(site.datasets):
            trust = "" if dataset.confidence < 0 else f"{round(dataset.confidence * 100)}%"
            tables.insert("", "end", iid=str(index), text=dataset.name,
                          values=(len(dataset.rows), len(dataset.headers), dataset.kind, trust))
        # Tables the app is unsure about start unticked (you can still tick them).
        tables.selection_set([str(i) for i, d in enumerate(site.datasets) if d.confidence < 0 or d.confidence >= 0.35]
                             or tables.get_children())
        ttk.Label(dialog, text=self._t("First rows of the table you click:")).grid(row=3, column=0, sticky="w", padx=12)
        why = tk.StringVar(value="")
        ttk.Label(dialog, textvariable=why, style="Hint.TLabel", wraplength=780).grid(row=5, column=0, sticky="w", padx=12)
        sample = ttk.Treeview(dialog, show="headings", height=6)
        sample.grid(row=4, column=0, sticky="nsew", padx=12, pady=4)

        def show_sample(_event=None) -> None:
            focus = tables.focus()
            if not focus:
                return
            dataset = site.datasets[int(focus)]
            why.set(f"{self._t('Why this confidence')}: {dataset.reason}" if dataset.reason else "")
            sample.delete(*sample.get_children())
            columns = [f"c{i}" for i in range(len(dataset.headers))]
            sample.configure(columns=columns)
            for column, header in zip(columns, dataset.headers):
                sample.heading(column, text=header[:30])
                sample.column(column, width=120, anchor="w")
            for row in dataset.rows[:8]:
                sample.insert("", "end", values=[str(c)[:60] for c in row])

        tables.bind("<<TreeviewSelect>>", show_sample)
        if site.datasets:
            tables.focus("0")
            show_sample()
        if site.notes:
            ttk.Label(dialog, text="\n".join(site.notes[:3]), wraplength=780, foreground="#a15c00").grid(
                row=6, column=0, sticky="w", padx=12)
        buttons = ttk.Frame(dialog)
        buttons.grid(row=7, column=0, sticky="e", padx=12, pady=10)
        finished = {"done": False}

        def save() -> None:
            chosen = [site.datasets[int(i)] for i in tables.selection()]
            finished["done"] = True
            dialog.destroy()
            on_done(chosen)

        def cancel() -> None:
            if not finished["done"]:
                finished["done"] = True
                dialog.destroy()
                on_done(None)

        dialog.protocol("WM_DELETE_WINDOW", cancel)
        ttk.Button(buttons, text=self._t("Cancel"), command=cancel).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text=self._t("Save selected"), style="Accent.TButton", command=save).pack(side="right")
        dialog.grab_set()

    def _site_scrape_finished(self, settings: dict, outcome) -> None:
        schedule_id = settings.get("schedule_id")
        if schedule_id:
            self._site_scheduled_run_finished(settings, outcome)
            return
        if isinstance(outcome, RobotsDisallowed):
            self.progress_summary.set(self._t("The site's robots.txt asks tools not to read this page."))
            messagebox.showinfo(
                self._t("The site asks not to be read automatically"),
                self._t("This site's robots.txt asks automated tools not to read this page, so it was left alone.\n\n"
                        "Try another page of the site, or ask the site owner for permission or for an official data export."),
                parent=self.root)
            return
        if isinstance(outcome, ScrapeError):
            self.progress_summary.set(self._t("Could not read the page."))
            messagebox.showerror(self._t("Could not get website data"), str(outcome), parent=self.root)
            return
        if isinstance(outcome, Exception):
            self.progress_summary.set(self._t("Could not read the page."))
            messagebox.showerror(self._t("Could not get website data"), f"{type(outcome).__name__}: {outcome}", parent=self.root)
            return
        site, folder, files = outcome
        if settings.get("repeat") in site_schedule.EVERY:
            self._site_schedule_add(settings, folder, site)
        self.progress_summary.set(f"{self._t('Website data saved')}: {folder}")
        self._set_link_feedback(
            f"{self._t('Website data saved')}: {site.summary()}\n{folder}")
        history_text = settings.get("_history_text", "")
        notes = ("\n\n" + "\n".join(site.notes[:4])) if site.notes else ""
        if history_text:
            notes = f"\n\n{history_text}" + notes
        if messagebox.askyesno(
                self._t("Website data saved"),
                f"{site.summary()}.\n\n{len(files)} file(s) in:\n{folder}{notes}\n\n{self._t('Open the folder now?')}",
                parent=self.root):
            self._open_path(folder)

    # ------------------------------------------------------------ repeating
    def _site_schedules(self) -> list:
        return site_schedule.load(self.history.get_setting(site_schedule.SETTING_KEY, "[]"))

    def _site_schedules_save(self, schedules: list) -> None:
        self.history.set_setting(site_schedule.SETTING_KEY, site_schedule.dump(schedules))

    def _site_schedules_update(self, update: Callable[[list], list]) -> list:
        def mutate(raw: str) -> str:
            return site_schedule.dump(update(site_schedule.load(raw)))

        raw = self.history.update_setting(
            site_schedule.SETTING_KEY, mutate, default="[]",
        )
        return site_schedule.load(raw)

    def _site_schedule_add(self, settings: dict, first_folder: Path, site) -> None:
        schedule = site_schedule.Schedule(
            url=settings["url"], folder=str(settings["folder"]), formats=list(settings["formats"]),
            every_minutes=site_schedule.EVERY[settings["repeat"]], follow=settings["follow"],
            max_pages=settings["max_pages"], respect_robots=settings["respect_robots"],
            render_js=settings.get("render_js", False), scroll_for_more=settings.get("scroll_for_more", False),
            wait_selector=settings.get("wait_selector", ""), click_selector=settings.get("click_selector", ""),
            click_limit=settings.get("click_limit", 1), track_fields=list(settings.get("track_fields", [])),
            rules_text=settings.get("rules_text", ""), rules_only=bool(settings.get("rules_only")),
            clean=bool(settings.get("clean")), use_feeds=bool(settings.get("use_feeds")),
            markdown_assets=bool(settings.get("markdown_assets")))
        snapshot = first_folder / "snapshot.json"
        snapshot.write_text(json.dumps(site_export.site_to_dict(site), ensure_ascii=False), encoding="utf-8")
        site_schedule.mark_run(schedule, "First run saved", str(snapshot))
        self._site_schedules_update(lambda schedules: schedules + [schedule])

    def _site_schedule_start(self) -> None:
        """Called once at start-up; checks every minute for runs that are due."""
        self._site_running_ids = set()
        self.root.after(20000, self._site_schedule_tick)

    def _site_schedule_tick(self) -> None:
        try:
            for schedule in site_schedule.due(self._site_schedules()):
                self._site_schedule_run(schedule)
        finally:
            self.root.after(60000, self._site_schedule_tick)

    def _site_schedule_run(self, schedule) -> None:
        running = getattr(self, "_site_running_ids", None)
        if running is None:
            running = self._site_running_ids = set()
        if schedule.id in running:
            return
        running.add(schedule.id)
        self._run_site_scrape({
            "url": schedule.url, "folder": Path(schedule.folder), "formats": schedule.formats,
            "follow": schedule.follow, "max_pages": schedule.max_pages,
            "respect_robots": schedule.respect_robots, "render_js": schedule.render_js,
            "scroll_for_more": schedule.scroll_for_more,
            "wait_selector": schedule.wait_selector, "click_selector": schedule.click_selector,
            "click_limit": schedule.click_limit, "track_fields": schedule.track_fields,
            "rules_text": schedule.rules_text, "rules_only": schedule.rules_only, "clean": schedule.clean, "use_feeds": schedule.use_feeds,
            "markdown_assets": schedule.markdown_assets,
            "market_watch": schedule.market_watch,
            "schedule_id": schedule.id, "last_json": schedule.last_json})

    def _site_scheduled_run_finished(self, settings: dict, outcome) -> None:
        self._site_running_ids.discard(settings["schedule_id"])
        if isinstance(outcome, site_schedule_runner.RunSkipped):
            return
        if isinstance(outcome, Exception):
            result = f"Failed: {outcome}"[:200]
            snapshot = ""
        else:
            _site, folder, _files = outcome
            result = settings.get("_change_text") or "Saved"
            snapshot = settings.get("_snapshot", "")
            self.progress_summary.set(
                f"{self._t('Website data saved')} ({result}): {folder}",
            )

        def record_result(schedules: list) -> list:
            schedule = next(
                (item for item in schedules if item.id == settings["schedule_id"]),
                None,
            )
            if schedule is not None:
                site_schedule.mark_run(schedule, result, snapshot)
            return schedules

        self._site_schedules_update(record_result)
        window = getattr(self, "_site_schedule_win", None)
        if window is not None and window.winfo_exists():
            self._site_schedule_fill()

    def _automation_alert_window(self) -> None:
        import automation_alerts

        existing = automation_alerts.load_config(self.history)
        window = tk.Toplevel(self.root)
        window.title(self._t("Automation alert settings"))
        window.geometry("700x620")
        window.transient(self.root)

        email_enabled = tk.BooleanVar(value=existing.email_enabled)
        email_host = tk.StringVar(value=existing.email_host)
        email_port = tk.StringVar(value=str(existing.email_port))
        email_username = tk.StringVar(value=existing.email_username)
        email_password = tk.StringVar(value=existing.email_password)
        email_from = tk.StringVar(value=existing.email_from)
        email_to = tk.StringVar(value=", ".join(existing.email_to))
        email_tls = tk.BooleanVar(value=existing.email_use_tls)
        telegram_enabled = tk.BooleanVar(value=existing.telegram_enabled)
        telegram_token = tk.StringVar(value=existing.telegram_bot_token)
        telegram_chat = tk.StringVar(value=existing.telegram_chat_id)
        whatsapp_enabled = tk.BooleanVar(value=existing.whatsapp_enabled)
        whatsapp_sid = tk.StringVar(value=existing.whatsapp_account_sid)
        whatsapp_token = tk.StringVar(value=existing.whatsapp_auth_token)
        whatsapp_from = tk.StringVar(value=existing.whatsapp_from)
        whatsapp_to = tk.StringVar(value=existing.whatsapp_to)
        retries = tk.StringVar(value="2")

        body = ttk.Frame(window, padding=12)
        body.pack(fill="both", expand=True)

        ttk.Checkbutton(body, text=self._t("Email alerts"), variable=email_enabled).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 6))
        email_fields = (
            ("SMTP host", email_host),
            ("SMTP port", email_port),
            ("Username", email_username),
            ("Password", email_password),
            ("From address", email_from),
            ("Recipients (comma separated)", email_to),
        )
        for row, (label, variable) in enumerate(email_fields, start=1):
            ttk.Label(body, text=self._t(label)).grid(row=row, column=0, sticky="w", pady=3)
            entry = ttk.Entry(body, textvariable=variable)
            if "Password" in label or "Auth" in label:
                entry.configure(show="*")
            entry.grid(row=row, column=1, sticky="ew", padx=(8, 0), pady=3)
        ttk.Checkbutton(body, text=self._t("Use STARTTLS"), variable=email_tls).grid(row=7, column=1, sticky="w")

        start = 8
        ttk.Checkbutton(body, text=self._t("Telegram alerts"), variable=telegram_enabled).grid(row=start, column=0, columnspan=2, sticky="w", pady=(12, 6))
        ttk.Label(body, text=self._t("Bot token")).grid(row=start + 1, column=0, sticky="w", pady=3)
        ttk.Entry(body, textvariable=telegram_token, show="*").grid(row=start + 1, column=1, sticky="ew", padx=(8, 0), pady=3)
        ttk.Label(body, text=self._t("Chat ID")).grid(row=start + 2, column=0, sticky="w", pady=3)
        ttk.Entry(body, textvariable=telegram_chat).grid(row=start + 2, column=1, sticky="ew", padx=(8, 0), pady=3)

        start = 12
        ttk.Checkbutton(body, text=self._t("WhatsApp alerts (Twilio)"), variable=whatsapp_enabled).grid(row=start, column=0, columnspan=2, sticky="w", pady=(12, 6))
        whatsapp_fields = (
            ("Twilio account SID", whatsapp_sid),
            ("Twilio auth token", whatsapp_token),
            ("WhatsApp from (whatsapp:+...)", whatsapp_from),
            ("WhatsApp to (whatsapp:+...)", whatsapp_to),
        )
        for offset, (label, variable) in enumerate(whatsapp_fields, start=1):
            ttk.Label(body, text=self._t(label)).grid(row=start + offset, column=0, sticky="w", pady=3)
            entry = ttk.Entry(body, textvariable=variable)
            if "auth token" in label:
                entry.configure(show="*")
            entry.grid(row=start + offset, column=1, sticky="ew", padx=(8, 0), pady=3)

        row = 18
        ttk.Label(body, text=self._t("Retries after failure")).grid(row=row, column=0, sticky="w", pady=(12, 3))
        ttk.Entry(body, textvariable=retries, width=8).grid(row=row, column=1, sticky="w", padx=(8, 0), pady=(12, 3))
        body.columnconfigure(1, weight=1)

        def save() -> None:
            try:
                port = int(email_port.get())
                retry_count = max(0, min(10, int(retries.get())))
            except ValueError:
                messagebox.showerror("Automation alert settings", "SMTP port and retry count must be whole numbers.", parent=window)
                return
            config = automation_alerts.AlertConfig(
                email_enabled=email_enabled.get(),
                email_host=email_host.get().strip(),
                email_port=port,
                email_username=email_username.get().strip(),
                email_password=email_password.get(),
                email_from=email_from.get().strip(),
                email_to=[value.strip() for value in email_to.get().split(",") if value.strip()],
                email_use_tls=email_tls.get(),
                telegram_enabled=telegram_enabled.get(),
                telegram_bot_token=telegram_token.get().strip(),
                telegram_chat_id=telegram_chat.get().strip(),
                whatsapp_enabled=whatsapp_enabled.get(),
                whatsapp_account_sid=whatsapp_sid.get().strip(),
                whatsapp_auth_token=whatsapp_token.get(),
                whatsapp_from=whatsapp_from.get().strip(),
                whatsapp_to=whatsapp_to.get().strip(),
            )
            try:
                automation_alerts.save_config(self.history, config)
                schedules = self._site_schedules()
                for schedule in schedules:
                    schedule.retry_count = retry_count
                self._site_schedules_save(schedules)
            except Exception as error:
                messagebox.showerror("Automation alert settings", str(error), parent=window)
                return
            messagebox.showinfo("Automation alert settings", "Settings saved.", parent=window)
            window.destroy()

        buttons = ttk.Frame(body)
        buttons.grid(row=19, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text=self._t("Save"), command=save, style="Accent.TButton").pack(side="left", padx=4)
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")

    def _professional_report_window(self) -> None:
        import professional_reports

        from license_manager import has_premium_feature
        if not has_premium_feature(self.history, "professional_exports"):
            messagebox.showerror(
                "Premium license required",
                "Professional white-label reports require the professional_exports license feature.",
                parent=getattr(self, "_site_schedule_win", self.root),
            )
            return

        existing = professional_reports.load_settings(self.history)
        window = tk.Toplevel(self.root)
        window.title(self._t("Professional report settings"))
        window.geometry("620x520")
        window.transient(self.root)

        company = tk.StringVar(value=existing.branding.company_name)
        report_title = tk.StringVar(value=existing.branding.report_title)
        subtitle = tk.StringVar(value=existing.branding.subtitle)
        primary = tk.StringVar(value=existing.branding.primary_color)
        footer = tk.StringVar(value=existing.branding.footer_text)
        logo = tk.StringVar(value=existing.branding.logo_path)
        hide_brand = tk.BooleanVar(value=existing.branding.hide_product_branding)
        selected = tk.StringVar(value=existing.selected_template)
        xlsx = tk.BooleanVar(value="xlsx" in professional_reports.selected_template(existing).formats)
        docx = tk.BooleanVar(value="docx" in professional_reports.selected_template(existing).formats)
        pdf = tk.BooleanVar(value="pdf" in professional_reports.selected_template(existing).formats)
        deliver = tk.BooleanVar(value=False)

        body = ttk.Frame(window, padding=12)
        body.pack(fill="both", expand=True)
        fields = (
            ("Company / customer name", company),
            ("Report title", report_title),
            ("Subtitle", subtitle),
            ("Primary color (hex)", primary),
            ("Footer text", footer),
            ("Logo file", logo),
        )
        for row, (label, variable) in enumerate(fields):
            ttk.Label(body, text=self._t(label)).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(body, textvariable=variable).grid(row=row, column=1, sticky="ew", padx=(8, 0), pady=4)

        template_row = len(fields)
        ttk.Label(body, text=self._t("Template")).grid(row=template_row, column=0, sticky="w", pady=4)
        ttk.Combobox(
            body,
            textvariable=selected,
            values=[template.id for template in existing.templates],
            state="readonly",
        ).grid(row=template_row, column=1, sticky="ew", padx=(8, 0), pady=4)

        format_row = template_row + 1
        ttk.Label(body, text=self._t("Formats")).grid(row=format_row, column=0, sticky="w", pady=4)
        format_frame = ttk.Frame(body)
        format_frame.grid(row=format_row, column=1, sticky="w", padx=(8, 0), pady=4)
        ttk.Checkbutton(format_frame, text="Excel", variable=xlsx).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(format_frame, text="DOCX", variable=docx).pack(side="left", padx=(0, 8))
        ttk.Checkbutton(format_frame, text="PDF", variable=pdf).pack(side="left")
        ttk.Checkbutton(body, text=self._t("Deliver reports with scheduled website runs"), variable=deliver).grid(
            row=format_row + 1, column=0, columnspan=2, sticky="w", pady=(8, 4),
        )
        ttk.Checkbutton(body, text=self._t("Remove Smart Downloader branding"), variable=hide_brand).grid(
            row=format_row + 2, column=0, columnspan=2, sticky="w", pady=4,
        )
        body.columnconfigure(1, weight=1)

        def choose_logo() -> None:
            path = filedialog.askopenfilename(
                parent=window,
                title=self._t("Choose logo"),
                filetypes=[("Images", "*.png *.jpg *.jpeg"), ("All files", "*.*")],
            )
            if path:
                logo.set(path)

        ttk.Button(body, text=self._t("Choose logo"), command=choose_logo).grid(
            row=len(fields) + 4, column=1, sticky="w", padx=(8, 0), pady=4,
        )

        def save() -> None:
            color = "".join(character for character in primary.get() if character.isalnum())
            if len(color) != 6:
                messagebox.showerror("Professional report settings", "Use a six-character hexadecimal color, for example 2F5597.", parent=window)
                return
            formats = [name for enabled, name in ((xlsx.get(), "xlsx"), (docx.get(), "docx"), (pdf.get(), "pdf")) if enabled]
            if not formats:
                messagebox.showerror("Professional report settings", "Choose at least one report format.", parent=window)
                return
            settings = professional_reports.ProfessionalReportSettings(
                branding=professional_reports.ReportBranding(
                    company_name=company.get().strip() or "Smart Downloader",
                    report_title=report_title.get().strip() or "Website Data Report",
                    subtitle=subtitle.get().strip(),
                    primary_color=color,
                    footer_text=footer.get().strip(),
                    logo_path=logo.get().strip(),
                    hide_product_branding=hide_brand.get(),
                ),
                templates=existing.templates,
                selected_template=selected.get(),
            )
            for template in settings.templates:
                if template.id == selected.get():
                    template.formats = formats
            try:
                professional_reports.save_settings(self.history, settings)
                schedules = self._site_schedules()
                for schedule in schedules:
                    schedule.professional_reports = deliver.get()
                    schedule.report_template = selected.get()
                    schedule.report_formats = formats
                self._site_schedules_save(schedules)
            except Exception as error:
                messagebox.showerror("Professional report settings", str(error), parent=window)
                return
            messagebox.showinfo("Professional report settings", "Settings saved.", parent=window)
            window.destroy()

        buttons = ttk.Frame(body)
        buttons.grid(row=len(fields) + 5, column=0, columnspan=2, sticky="e", pady=(12, 0))
        ttk.Button(buttons, text=self._t("Save"), command=save, style="Accent.TButton").pack(side="left", padx=4)
        ttk.Button(buttons, text=self._t("Close"), command=window.destroy).pack(side="left")

    def _site_schedule_window(self) -> None:
        window = getattr(self, "_site_schedule_win", None)
        if window is not None and window.winfo_exists():
            window.lift()
            return
        window = self._site_schedule_win = tk.Toplevel(self.root)
        window.title(self._t("Scheduled website data"))
        window.geometry("1100x400")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        if os.name == "nt":
            registered = None
            try:
                registered = site_task_scheduler.is_task_registered()
            except site_task_scheduler.TaskSchedulerError as error:
                messagebox.showerror(
                    self._t("Unattended website schedules"),
                    str(error),
                    parent=window,
                )
            enabled = (
                self.history.get_setting(site_schedule.TASK_ENABLED_KEY, "0") == "1"
                and registered is True
            )
            if registered is False and self.history.get_setting(
                site_schedule.TASK_ENABLED_KEY, "0",
            ) == "1":
                try:
                    self.history.set_setting(site_schedule.TASK_ENABLED_KEY, "0")
                except sqlite3.Error as error:
                    messagebox.showerror(
                        self._t("Unattended website schedules"), str(error), parent=window,
                    )
                messagebox.showwarning(
                    self._t("Unattended website schedules"),
                    self._t("The Windows scheduled task is missing. Re-enable it to register the task again."),
                    parent=window,
                )
            self._site_task_var = tk.BooleanVar(value=enabled)
            task_row = ttk.Frame(window)
            task_row.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 4))
            task_checkbox = ttk.Checkbutton(
                task_row,
                text=self._t(
                    "Run repeats while the app is closed (Windows; requires this user to be signed in)",
                ),
                variable=self._site_task_var,
                command=self._site_schedule_task_changed,
            )
            task_checkbox.pack(side="left")
            if registered is None:
                task_checkbox.configure(state="disabled")
            ttk.Label(
                window,
                text=self._t("App-open schedules also run once if a run was missed while the app was closed."),
                wraplength=760,
            ).grid(row=3, column=0, sticky="w", padx=12, pady=(2, 4))
        else:
            ttk.Label(
                window,
                text=self._t(
                    "These run only while the app is open. A run that was missed happens once when you open the app.",
                ),
                wraplength=760,
            ).grid(row=0, column=0, sticky="w", padx=12, pady=(10, 4))
        columns = ("url", "every", "next", "last")
        tree = self._site_schedule_tree = ttk.Treeview(window, columns=columns, show="headings", selectmode="browse")
        for name, label, width in (("url", "Address", 300), ("every", "Repeats", 90), ("next", "Next run", 130), ("last", "Last result", 190)):
            tree.heading(name, text=self._t(label))
            tree.column(name, width=width, anchor="w")
        tree.grid(row=1, column=0, sticky="nsew", padx=12, pady=4)
        bar = ttk.Frame(window)
        bar.grid(row=2, column=0, sticky="e", padx=12, pady=(4, 10))
        if hasattr(self, "_automation_alert_window"):
            ttk.Button(
                bar,
                text=self._t("Alert settings"),
                command=self._automation_alert_window,
            ).pack(side="left", padx=4)
        if hasattr(self, "_professional_report_window"):
            ttk.Button(
                bar,
                text=self._t("Professional reports"),
                command=self._professional_report_window,
            ).pack(side="left", padx=4)
        ttk.Button(
            bar,
            text=self._t("Market Watch settings"),
            command=self._site_market_watch_configure,
        ).pack(side="left", padx=4)
        ttk.Button(
            bar,
            text=self._t("Market Watch dashboard"),
            command=self._site_market_watch_dashboard,
        ).pack(side="left", padx=4)
        ttk.Button(bar, text=self._t("Run now"), command=self._site_schedule_run_selected).pack(side="left", padx=4)
        ttk.Button(bar, text=self._t("Stop repeating"), command=self._site_schedule_remove_selected).pack(side="left", padx=4)
        ttk.Button(bar, text=self._t("Close"), command=window.destroy).pack(side="left", padx=4)
        self._site_schedule_fill()

    def _site_schedule_task_changed(self) -> None:
        enabled = bool(self._site_task_var.get())
        if enabled:
            from license_manager import has_premium_feature
            if not has_premium_feature(self.history, "unattended_scheduler"):
                self._site_task_var.set(False)
                messagebox.showerror(
                    "Premium license required",
                    "Unattended website automation requires a valid paid license.",
                    parent=getattr(self, "_site_schedule_win", self.root),
                )
                return
        try:
            if enabled:
                site_task_scheduler.enable(self.history)
            else:
                site_task_scheduler.disable(self.history)
        except (site_task_scheduler.TaskSchedulerError, OSError, sqlite3.Error) as error:
            self._site_task_var.set(
                self.history.get_setting(site_schedule.TASK_ENABLED_KEY, "0") == "1",
            )
            messagebox.showerror(
                self._t("Unattended website schedules"), str(error), parent=self._site_schedule_win,
            )

    def _site_schedule_fill(self) -> None:
        tree = self._site_schedule_tree
        tree.delete(*tree.get_children())
        names = {v: k for k, v in site_schedule.EVERY.items()}
        for s in self._site_schedules():
            nxt = time.strftime("%d %b %H:%M", time.localtime(s.next_run))
            tree.insert("", "end", iid=s.id, values=(s.url, names.get(s.every_minutes, f"{s.every_minutes} min"), nxt, s.last_result))

    def _site_market_watch_selected(self) -> site_schedule.Schedule | None:
        selected = self._site_schedule_tree.selection()
        return next(
            (schedule for schedule in self._site_schedules()
             if selected and schedule.id == selected[0]),
            None,
        )

    def _site_market_watch_configure(self) -> None:
        from license_manager import has_premium_feature

        if not has_premium_feature(self.history, "premium_monitoring"):
            messagebox.showerror(
                self._t("Premium license required"),
                self._t("Market Watch requires a premium license."),
                parent=getattr(self, "_site_schedule_win", self.root),
            )
            return
        schedule = self._site_market_watch_selected()
        if schedule is None:
            messagebox.showinfo(
                self._t("Market Watch"),
                self._t("Select a schedule first."),
                parent=self._site_schedule_win,
            )
            return
        snapshot_path = Path(schedule.last_json) if schedule.last_json else None
        try:
            if snapshot_path is None or not snapshot_path.is_file():
                raise OSError("Run this schedule once before configuring Market Watch.")
            snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as error:
            messagebox.showerror(
                self._t("Market Watch"),
                str(error),
                parent=self._site_schedule_win,
            )
            return
        if not isinstance(snapshot, dict):
            messagebox.showerror(
                self._t("Market Watch"),
                self._t("The latest snapshot is not a valid table export."),
                parent=self._site_schedule_win,
            )
            return
        tables = [
            table for table in snapshot.get("tables", [])
            if isinstance(table, dict)
            and isinstance(table.get("name"), str)
            and isinstance(table.get("columns"), list)
        ]
        if not tables:
            messagebox.showerror(
                self._t("Market Watch"),
                self._t("The latest snapshot has no extractable tables."),
                parent=self._site_schedule_win,
            )
            return

        window = tk.Toplevel(self._site_schedule_win)
        window.title(self._t("Market Watch settings"))
        window.transient(self._site_schedule_win)
        window.resizable(False, False)
        body = ttk.Frame(window, padding=16)
        body.grid(sticky="nsew")
        body.columnconfigure(1, weight=1)
        saved = schedule.market_watch if isinstance(schedule.market_watch, dict) else {}
        table_names = [table["name"] for table in tables]
        saved_table = saved.get("table", "")
        table_var = tk.StringVar(value=saved_table if saved_table in table_names else table_names[0])
        product_var = tk.StringVar(value=saved.get("product_field", ""))
        price_var = tk.StringVar(value=saved.get("price_field", ""))
        availability_var = tk.StringVar(value=saved.get("availability_field", ""))
        currency_var = tk.StringVar(value=saved.get("currency", "USD"))
        target_var = tk.StringVar(value=saved.get("target_price", ""))
        labels = (
            ("Table", table_var, table_names),
            ("Product identifier", product_var, []),
            ("Price field", price_var, []),
            ("Availability field (optional)", availability_var, []),
        )
        combos = {}
        for row, (label, variable, values) in enumerate(labels):
            ttk.Label(body, text=self._t(label)).grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
            combo = ttk.Combobox(
                body, textvariable=variable, values=values, state="readonly", width=36,
            )
            combo.grid(row=row, column=1, sticky="ew", pady=4)
            combos[label] = combo
        ttk.Label(body, text=self._t("Currency code")).grid(row=4, column=0, sticky="w", padx=(0, 12), pady=4)
        ttk.Entry(body, textvariable=currency_var, width=39).grid(row=4, column=1, sticky="ew", pady=4)
        ttk.Label(body, text=self._t("Target price (optional)")).grid(row=5, column=0, sticky="w", padx=(0, 12), pady=4)
        ttk.Entry(body, textvariable=target_var, width=39).grid(row=5, column=1, sticky="ew", pady=4)
        ttk.Label(
            body,
            text=self._t("Uses public page data only. Set an optional target to alert when price reaches it."),
            wraplength=420,
        ).grid(row=6, column=0, columnspan=2, sticky="w", pady=(8, 4))

        def update_fields(_event=None) -> None:
            table = next((item for item in tables if item["name"] == table_var.get()), None)
            columns = [str(column) for column in table.get("columns", [])] if table else []
            for label in ("Product identifier", "Price field"):
                combo = combos[label]
                old_value = combo.get()
                combo.configure(values=columns)
                if old_value not in columns:
                    combo.set(columns[0] if columns else "")
            availability_columns = [""] + columns
            availability_combo = combos["Availability field (optional)"]
            old_availability = availability_combo.get()
            availability_combo.configure(values=availability_columns)
            availability_combo.set(
                old_availability if old_availability in availability_columns else "",
            )

        combos["Table"].bind("<<ComboboxSelected>>", update_fields)
        update_fields()

        buttons = ttk.Frame(body)
        buttons.grid(row=7, column=0, columnspan=2, sticky="e", pady=(12, 0))

        def save() -> None:
            config = {
                "table": table_var.get(),
                "product_field": product_var.get(),
                "price_field": price_var.get(),
                "availability_field": availability_var.get(),
                "currency": currency_var.get(),
                "target_price": target_var.get(),
            }
            try:
                validated = market_watch.validate_config(config, snapshot)
                def save_schedule(schedules):
                    for item in schedules:
                        if item.id == schedule.id:
                            item.market_watch = validated
                    return schedules
                schedules = self._site_schedules_update(save_schedule)
                if not any(item.id == schedule.id for item in schedules):
                    raise ValueError("The selected schedule no longer exists.")
            except (market_watch.MarketWatchError, sqlite3.Error, ValueError) as error:
                messagebox.showerror(self._t("Market Watch settings"), str(error), parent=window)
                return
            window.destroy()
            self._site_schedule_fill()

        def disable() -> None:
            self._site_schedules_update(
                lambda schedules: [
                    self._clear_market_watch(item, schedule.id) for item in schedules
                ],
            )
            window.destroy()
            self._site_schedule_fill()

        ttk.Button(buttons, text=self._t("Disable"), command=disable).pack(side="left", padx=4)
        ttk.Button(buttons, text=self._t("Cancel"), command=window.destroy).pack(side="left", padx=4)
        ttk.Button(buttons, text=self._t("Save"), command=save, style="Accent.TButton").pack(side="left", padx=4)
        window.grab_set()

    @staticmethod
    def _clear_market_watch(
        schedule: site_schedule.Schedule, schedule_id: str,
    ) -> site_schedule.Schedule:
        if schedule.id == schedule_id:
            schedule.market_watch = {}
        return schedule

    def _site_market_watch_dashboard(self) -> None:
        from license_manager import has_premium_feature

        if not has_premium_feature(self.history, "premium_monitoring"):
            messagebox.showerror(
                self._t("Premium license required"),
                self._t("Market Watch requires a premium license."),
                parent=getattr(self, "_site_schedule_win", self.root),
            )
            return
        schedule = self._site_market_watch_selected()
        if schedule is None:
            messagebox.showinfo(
                self._t("Market Watch"),
                self._t("Select a schedule first."),
                parent=self._site_schedule_win,
            )
            return
        if not schedule.market_watch:
            messagebox.showinfo(
                self._t("Market Watch"),
                self._t("Configure Market Watch for this schedule first."),
                parent=self._site_schedule_win,
            )
            return
        try:
            dashboard = market_watch.write_dashboard(
                Path(self.history.database_path).with_name(market_watch.DB_NAME),
                schedule.id,
                Path(schedule.folder) / "market-watch.html",
            )
            self._open_path(dashboard)
        except (OSError, sqlite3.Error) as error:
            messagebox.showerror(self._t("Market Watch dashboard"), str(error), parent=self._site_schedule_win)

    def _site_schedule_run_selected(self) -> None:
        selected = self._site_schedule_tree.selection()
        for s in self._site_schedules():
            if selected and s.id == selected[0]:
                self._site_schedule_run(s)

    def _site_schedule_remove_selected(self) -> None:
        selected = self._site_schedule_tree.selection()
        if selected:
            self._site_schedules_update(
                lambda schedules: [
                    schedule for schedule in schedules if schedule.id != selected[0]
                ],
            )
            self._site_schedule_fill()
