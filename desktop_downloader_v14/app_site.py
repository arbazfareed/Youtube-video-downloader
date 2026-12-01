"""'Website data': paste a link, get the page's data as Excel / CSV / JSON / Markdown."""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import messagebox, ttk
from urllib.parse import urlsplit

import site_export
import site_scraper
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

        url = normalize_link_text(raw_url) if raw_url.strip() else ""
        parts = urlsplit(url)
        if parts.scheme.lower() not in {"http", "https"} or not parts.hostname:
            messagebox.showerror(
                self._t("Invalid page link"),
                self._t("Enter a valid public HTTP or HTTPS page link."), parent=self.root)
            return
        folder_text = self.destination.get().strip()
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
        for row, fmt in enumerate(site_export.FORMATS, start=8):
            ttk.Checkbutton(body, text=self._t(site_export.FORMAT_LABELS[fmt]), variable=chosen[fmt]).grid(
                row=row, column=0, sticky="w")
        robots = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            body, text=self._t("Respect the site's robots.txt (recommended)"), variable=robots).grid(
            row=12, column=0, sticky="w", pady=(10, 0))
        render = tk.BooleanVar(value=False)
        ttk.Checkbutton(
            body, text=self._t("Page needs JavaScript (opens it in your Edge/Chrome, slower)"), variable=render).grid(
            row=13, column=0, sticky="w")
        ttk.Label(body, text=self._t(LIMITS_TEXT), wraplength=520, style="Hint.TLabel").grid(
            row=14, column=0, sticky="w", pady=(10, 0))
        ttk.Label(body, text=f"{self._t('Files go to')}: {folder}", wraplength=520).grid(
            row=15, column=0, sticky="w", pady=(6, 0))

        buttons = ttk.Frame(body)
        buttons.grid(row=16, column=0, sticky="e", pady=(14, 0))

        def start() -> None:
            formats = [f for f, var in chosen.items() if var.get()]
            if not formats:
                messagebox.showerror(self._t("Choose a format"), self._t("Choose at least one file format."), parent=dialog)
                return
            try:
                count = max(1, int(pages.get()))
            except (tk.TclError, ValueError):
                count = 1
            settings = {
                "url": url, "folder": folder, "formats": formats,
                "follow": scope.get(), "max_pages": count if scope.get() != "none" else 1,
                "respect_robots": robots.get(), "render_js": render.get(),
            }
            dialog.destroy()
            self._run_site_scrape(settings)

        ttk.Button(buttons, text=self._t("Cancel"), command=dialog.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text=self._t("Get data"), style="Accent.TButton", command=start).pack(side="right")
        dialog.update_idletasks()
        dialog.geometry("+%d+%d" % (self.root.winfo_rootx() + 80, self.root.winfo_rooty() + 60))
        dialog.grab_set()

    # --------------------------------------------------------------- the work
    def _run_site_scrape(self, settings: dict) -> None:
        try:
            from app_support import parse_custom_headers
            headers = parse_custom_headers(
                self.custom_headers_text.get("1.0", "end-1c").splitlines()
                if hasattr(self, "custom_headers_text") else ())
        except ValueError as error:
            messagebox.showerror(self._t("Invalid HTTP headers"), str(error), parent=self.root)
            return
        cancel = threading.Event()
        writing_text = self._t("Writing the files…")       # Tk variables must not be read from the worker thread
        state = {"message": self._t("Reading the page…"), "outcome": None}
        self._site_scrape_cancel = cancel
        self.progress_summary.set(state["message"])

        def work():
            try:
                site = site_scraper.scrape(
                    settings["url"], follow=settings["follow"], max_pages=settings["max_pages"],
                    headers=headers, respect_robots=settings["respect_robots"], render_js=settings.get("render_js", False),
                    progress=lambda msg: state.__setitem__("message", msg), cancelled=cancel.is_set)
                if not (site.datasets or any(p.text for p in site.pages)):
                    raise ScrapeError(
                        " ".join(site.notes) or "No readable data was found on this page.", "empty")
                state["message"] = writing_text
                folder, files = site_export.export_site(site, settings["folder"], settings["formats"])
                return site, folder, files
            except Exception as error:      # reported on the Tk thread below
                return error

        future = self.executor.submit(work)

        def check() -> None:
            if not future.done():
                self.progress_summary.set(state["message"][:140])
                self.root.after(150, check)
                return
            self._site_scrape_cancel = None
            self._site_scrape_finished(settings, future.result())

        self.root.after(150, check)

    def _site_scrape_finished(self, settings: dict, outcome) -> None:
        if isinstance(outcome, RobotsDisallowed):
            self.progress_summary.set(self._t("The site's robots.txt asks tools not to read this page."))
            if messagebox.askyesno(
                    self._t("The site asks not to be read automatically"),
                    self._t("This site's robots.txt asks automated tools not to read this page.\n\n"
                            "Read it anyway? Only do this if you are allowed to use the data."),
                    parent=self.root):
                self._run_site_scrape({**settings, "respect_robots": False})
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
        self.progress_summary.set(f"{self._t('Website data saved')}: {folder}")
        self._set_link_feedback(
            f"{self._t('Website data saved')}: {site.summary()}\n{folder}")
        notes = ("\n\n" + "\n".join(site.notes[:4])) if site.notes else ""
        if messagebox.askyesno(
                self._t("Website data saved"),
                f"{site.summary()}.\n\n{len(files)} file(s) in:\n{folder}{notes}\n\n{self._t('Open the folder now?')}",
                parent=self.root):
            self._open_path(folder)
