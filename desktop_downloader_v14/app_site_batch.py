"""'Website data' for many websites at once: a list of links, one progress table, one summary."""
from __future__ import annotations

import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

import site_batch
import site_history
import site_export
import site_scraper

_STATUS_TEXT = {
    "waiting": "Waiting", "running": "Reading…", "ok": "Saved", "failed": "Failed",
    "skipped": "Skipped", "cancelled": "Stopped",
}


class SiteBatchMixin:
    def _site_batch_dialog(self, initial_text: str, folder: Path) -> None:
        dialog = tk.Toplevel(self.root)
        dialog.title(self._t("Get data from many websites"))
        dialog.transient(self.root)
        body = ttk.Frame(dialog, padding=16)
        body.grid(sticky="nsew")
        dialog.columnconfigure(0, weight=1)
        body.columnconfigure(0, weight=1)
        ttk.Label(body, text=self._t("Website links (one per line, or separated by commas or spaces)"),
                  style="Section.TLabel").grid(row=0, column=0, sticky="w")
        box = tk.Text(body, width=64, height=9, wrap="word")
        box.grid(row=1, column=0, sticky="nsew", pady=(4, 4))
        box.insert("1.0", initial_text)
        count_text = tk.StringVar()
        ttk.Label(body, textvariable=count_text, style="Hint.TLabel").grid(row=2, column=0, sticky="w")

        def refresh(_event=None) -> None:
            urls, problems = site_batch.parse_site_list(box.get("1.0", "end-1c"))
            text = f"{len(urls)} {self._t('websites found')}"
            if problems:
                text += f" · {len(problems)} {self._t('entries are not web addresses and will be ignored')}"
            count_text.set(text)

        box.bind("<KeyRelease>", refresh)

        def load_file() -> None:
            path = filedialog.askopenfilename(
                parent=dialog, filetypes=[("Text or CSV", "*.txt *.csv *.list"), ("All files", "*.*")])
            if not path:
                return
            try:
                text = Path(path).read_text(encoding="utf-8-sig", errors="replace")[:2_000_000]
            except OSError as error:
                messagebox.showerror(self._t("Could not read the file"), str(error), parent=dialog)
                return
            box.insert("end", ("\n" if box.get("1.0", "end-1c") else "") + text)
            refresh()

        ttk.Button(body, text=self._t("Load from a file…"), command=load_file).grid(row=3, column=0, sticky="w", pady=(4, 8))

        scope = tk.StringVar(value="none")
        ttk.Label(body, text=self._t("How much to read on each website"), style="Section.TLabel").grid(row=4, column=0, sticky="w")
        for row, (value, label) in enumerate((
                ("none", "Just the page I gave"),
                ("next", "That page and the pages after it"),
                ("site", "That page and other pages of the same website")), start=5):
            ttk.Radiobutton(body, text=self._t(label), variable=scope, value=value).grid(row=row, column=0, sticky="w")
        numbers = ttk.Frame(body)
        numbers.grid(row=8, column=0, sticky="w", pady=(4, 6))
        pages = tk.IntVar(value=5)
        parallel = tk.IntVar(value=3)
        ttk.Label(numbers, text=self._t("Up to")).pack(side="left")
        ttk.Spinbox(numbers, from_=1, to=site_scraper.MAX_SITE_PAGES, textvariable=pages, width=5).pack(side="left", padx=6)
        ttk.Label(numbers, text=self._t("pages per website, reading")).pack(side="left")
        ttk.Spinbox(numbers, from_=1, to=site_batch.MAX_WORKERS, textvariable=parallel, width=3).pack(side="left", padx=6)
        ttk.Label(numbers, text=self._t("websites at a time")).pack(side="left")

        ttk.Label(body, text=self._t("Save as"), style="Section.TLabel").grid(row=9, column=0, sticky="w")
        fmts = ttk.Frame(body)
        fmts.grid(row=10, column=0, sticky="w")
        chosen = {f: tk.BooleanVar(value=f in {"xlsx", "json"}) for f in site_export.FORMATS}
        for fmt in site_export.FORMATS:
            ttk.Checkbutton(fmts, text=fmt.upper(), variable=chosen[fmt]).pack(side="left", padx=(0, 10))
        images = tk.BooleanVar(value=False)
        docs = tk.BooleanVar(value=False)
        ttk.Label(body, text=self._t("Each site's robots.txt is always respected."), style="Hint.TLabel").grid(
            row=11, column=0, sticky="w", pady=(8, 0))
        extras = ttk.Frame(body)
        extras.grid(row=12, column=0, sticky="w")
        ttk.Checkbutton(extras, text=self._t("Also save the images"), variable=images).pack(side="left")
        ttk.Checkbutton(extras, text=self._t("Also save linked documents"), variable=docs).pack(side="left", padx=12)
        clean = tk.BooleanVar(value=True)
        ttk.Checkbutton(body, text=self._t("Clean the data (tidy spaces, real numbers and dates, merge repeated rows)"),
                        variable=clean).grid(row=15, column=0, sticky="w", pady=(6, 0))
        feeds = tk.BooleanVar(value=True)
        ttk.Checkbutton(body, text=self._t("Use the site's public data feed when it has one (Shopify, WooCommerce, WordPress)"),
                        variable=feeds).grid(row=18, column=0, sticky="w")
        ttk.Label(body, text=self._t(
            "Each website gets its own folder, plus one summary of what worked and what did not. "
            "A website that fails never stops the others. Pages of the same website are read one at a time."),
            wraplength=520, style="Hint.TLabel").grid(row=13, column=0, sticky="w", pady=(8, 0))
        ttk.Label(body, text=f"{self._t('Files go to')}: {folder}", wraplength=520).grid(row=14, column=0, sticky="w", pady=(4, 0))

        buttons = ttk.Frame(body)
        buttons.grid(row=19, column=0, sticky="e", pady=(12, 0))

        def start() -> None:
            urls, _problems = site_batch.parse_site_list(box.get("1.0", "end-1c"))
            if not urls:
                messagebox.showerror(self._t("No websites"), self._t("Enter at least one website link."), parent=dialog)
                return
            formats = [f for f, var in chosen.items() if var.get()]
            if not formats:
                messagebox.showerror(self._t("Choose a format"), self._t("Choose at least one file format."), parent=dialog)
                return
            try:
                count = max(1, int(pages.get()))
                workers = max(1, int(parallel.get()))
            except (tk.TclError, ValueError):
                count, workers = 1, 3
            settings = {
                "urls": urls, "folder": folder, "formats": formats, "follow": scope.get(),
                "max_pages": count if scope.get() != "none" else 1, "workers": workers,
                "respect_robots": True, "images": images.get(), "documents": docs.get(), "clean": clean.get(), "use_feeds": feeds.get(),
            }
            dialog.destroy()
            self._run_site_batch(settings)

        ttk.Button(buttons, text=self._t("Cancel"), command=dialog.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text=self._t("Get data"), style="Accent.TButton", command=start).pack(side="right")
        refresh()
        dialog.update_idletasks()
        dialog.geometry("+%d+%d" % (self.root.winfo_rootx() + 60, self.root.winfo_rooty() + 40))
        dialog.grab_set()

    # --------------------------------------------------------------- the work
    def _run_site_batch(self, settings: dict) -> None:
        settings["respect_robots"] = True          # never switched off
        try:
            from app_support import parse_custom_headers
            headers = parse_custom_headers(
                self.custom_headers_text.get("1.0", "end-1c").splitlines()
                if hasattr(self, "custom_headers_text") else ())
        except ValueError as error:
            messagebox.showerror(self._t("Invalid HTTP headers"), str(error), parent=self.root)
            return
        cancel = threading.Event()
        self._site_batch_cancel = cancel
        signature = site_batch.batch_signature(
            settings["urls"], follow=settings["follow"], max_pages=settings["max_pages"],
            formats=list(settings["formats"]), respect_robots=settings["respect_robots"], images=settings["images"],
            documents=settings["documents"], clean=bool(settings.get("clean")), use_feeds=bool(settings.get("use_feeds")))
        folder = None
        unfinished = site_batch.find_unfinished(Path(settings["folder"]), signature)
        if unfinished and messagebox.askyesno(
                self._t("Carry on with the unfinished run?"),
                self._t("An earlier run of this same list did not finish. {done} sites are already saved. "
                        "Carry on with the rest instead of starting again?").format(done=unfinished[1]),
                parent=self.root):
            folder = unfinished[0]
        if folder is None:
            folder = site_batch.batch_folder(Path(settings["folder"]))
        # Translate on this (main) thread: Tk variables must not be read from the worker.
        labels = {key: self._t(text) for key, text in _STATUS_TEXT.items()}
        results: dict[str, site_batch.SiteResult] = {}
        state = {"done": False, "error": "", "final": []}
        lock = threading.Lock()

        window = tk.Toplevel(self.root)
        window.title(self._t("Getting website data"))
        window.transient(self.root)
        window.geometry("820x420")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(1, weight=1)
        head = tk.StringVar(value=f"0 / {len(settings['urls'])}")
        ttk.Label(window, textvariable=head, padding=(12, 10, 12, 4), style="Section.TLabel").grid(row=0, column=0, sticky="w")
        tree = ttk.Treeview(window, columns=("site", "status", "pages", "rows", "note"), show="headings", height=12)
        for column, title, width in (("site", "Website", 240), ("status", "Status", 90), ("pages", "Pages", 55),
                                      ("rows", "Rows", 60), ("note", "Details", 330)):
            tree.heading(column, text=self._t(title))
            tree.column(column, width=width, anchor="w")
        tree.grid(row=1, column=0, sticky="nsew", padx=12)
        for index, url in enumerate(settings["urls"]):
            tree.insert("", "end", iid=str(index), values=(url, labels["waiting"], "", "", ""))
        self._site_batch_tree = tree
        bar = ttk.Frame(window, padding=12)
        bar.grid(row=2, column=0, sticky="e")
        stop_button = ttk.Button(bar, text=self._t("Stop"), command=cancel.set)
        stop_button.pack(side="right")
        self._site_batch_window = window
        window.protocol("WM_DELETE_WINDOW", lambda: None if not state["done"] else window.destroy())

        index_of = {url: str(i) for i, url in enumerate(settings["urls"])}

        def on_update(result: site_batch.SiteResult) -> None:
            with lock:
                results[result.url] = result

        def work() -> None:
            try:
                final = site_batch.run_batch(
                    settings["urls"], folder / "sites", follow=settings["follow"], max_pages=settings["max_pages"],
                    formats=settings["formats"], respect_robots=settings["respect_robots"], headers=headers,
                    images=settings["images"], documents=settings["documents"], workers=settings["workers"], clean=bool(settings.get("clean")), use_feeds=bool(settings.get("use_feeds")),
                    history_db=Path(settings["folder"]) / site_history.DB_NAME,
                    cancelled=cancel.is_set, on_update=on_update,
                    progress_file=folder / site_batch.PROGRESS_NAME, signature=signature)
                folder.mkdir(parents=True, exist_ok=True)
                site_batch.write_summary(final, folder)
                state["final"] = final
            except Exception as error:                      # noqa: BLE001 - shown to the person, never swallowed silently
                state["error"] = str(error) or error.__class__.__name__
            finally:
                state["done"] = True

        def refresh() -> None:
            with lock:
                snapshot = list(results.values())
            for r in snapshot:
                row = index_of.get(r.url)
                if row and tree.exists(row):
                    tree.item(row, values=(r.url, labels.get(r.status, r.status), r.pages or "", r.rows or "",
                                           r.message if r.status != "ok" else "; ".join(r.notes[:1])))
            finished = sum(1 for r in snapshot if r.status in {"ok", "failed", "skipped", "cancelled"})
            head.set(f"{finished} / {len(settings['urls'])}")
            if not state["done"]:
                self.root.after(300, refresh)
                return
            self._site_batch_finished(settings, folder, state, window, stop_button)

        self.progress_summary.set(self._t("Getting data from many websites…"))
        self.executor.submit(work)
        self.root.after(300, refresh)

    def _site_batch_finished(self, settings: dict, folder: Path, state: dict, window, stop_button) -> None:
        window.protocol("WM_DELETE_WINDOW", window.destroy)
        stop_button.destroy()
        if state["error"]:
            self.progress_summary.set(self._t("Website data failed."))
            messagebox.showerror(self._t("Website data"), state["error"], parent=window)
            return
        final = state["final"]
        text = site_batch.describe(final)
        self.progress_summary.set(text)
        for r in final:                                      # last values for every row
            row = str(settings["urls"].index(r.url)) if r.url in settings["urls"] else None
            if row and self._site_batch_tree.exists(row):
                self._site_batch_tree.item(row, values=(r.url, self._t(_STATUS_TEXT.get(r.status, r.status)),
                                                        r.pages or "", r.rows or "",
                                                        r.message if r.status != "ok" else "; ".join(r.notes[:1])))
        bar = ttk.Frame(window, padding=(12, 0, 12, 12))
        bar.grid(row=3, column=0, sticky="e")
        ttk.Label(bar, text=text).pack(side="left", padx=(0, 16))
        ttk.Button(bar, text=self._t("Open folder"), command=lambda: self._open_path(folder)).pack(side="left", padx=4)
        ttk.Button(bar, text=self._t("Close"), command=window.destroy).pack(side="left")
        self._site_batch_last_folder = folder
