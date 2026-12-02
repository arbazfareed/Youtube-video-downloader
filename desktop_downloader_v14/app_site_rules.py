"""Editor window for custom extraction rules, with a 'Test on this page' button."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

import site_custom
import site_scraper


class SiteRulesMixin:
    def _site_rules_dialog(self, parent, text: str, only: bool, test_url: str, on_ok) -> None:
        dialog = tk.Toplevel(parent)
        dialog.title(self._t("Custom rules"))
        dialog.transient(parent)
        dialog.geometry("720x560")
        dialog.columnconfigure(0, weight=1)
        dialog.rowconfigure(2, weight=1)
        dialog.rowconfigure(5, weight=1)
        ttk.Label(dialog, wraplength=680, justify="left", text=self._t(
            "Tell the app exactly what to collect. One line per field:  Name: CSS selector. "
            "Add  @href  or  @src  to read a link or image address. "
            "'items:' gives one row per match. Use your browser's Inspect panel to find selectors.")).grid(
            row=0, column=0, sticky="w", padx=12, pady=(10, 4))
        bar = ttk.Frame(dialog)
        bar.grid(row=1, column=0, sticky="w", padx=12)
        box = tk.Text(dialog, wrap="none", height=10, font=("Consolas", 10))
        box.grid(row=2, column=0, sticky="nsew", padx=12, pady=4)
        box.insert("1.0", text or "")
        only_var = tk.BooleanVar(value=only)
        ttk.Checkbutton(dialog, text=self._t("Use only my rules (hide the automatic tables)"), variable=only_var).grid(
            row=3, column=0, sticky="w", padx=12)
        ttk.Label(dialog, text=self._t("Test result"), style="Section.TLabel").grid(row=4, column=0, sticky="w", padx=12, pady=(8, 0))
        result = tk.Text(dialog, wrap="none", height=8, state="disabled")
        result.grid(row=5, column=0, sticky="nsew", padx=12, pady=4)

        def show(message: str) -> None:
            result.configure(state="normal")
            result.delete("1.0", "end")
            result.insert("1.0", message)
            result.configure(state="disabled")

        def example() -> None:
            box.delete("1.0", "end")
            box.insert("1.0", site_custom.EXAMPLE)

        def parsed():
            try:
                return site_custom.parse_rules(box.get("1.0", "end-1c"))
            except site_custom.RuleError as error:
                show(str(error))
                return None

        def test() -> None:
            rules = parsed()
            if rules is None:
                return
            if not rules:
                show(self._t("Write at least one rule first."))
                return
            if not test_url:
                show(self._t("Paste a page link in the main window to test on it."))
                return
            show(self._t("Reading the page…"))
            outcome: dict = {}

            def work() -> None:
                try:
                    fetcher = site_scraper.Fetcher()
                    _final, _status, _kind, html = fetcher.get(test_url)
                    outcome["text"] = site_custom.test_rules(html, test_url, rules)
                except Exception as error:          # noqa: BLE001 - shown to the person
                    outcome["text"] = str(error) or error.__class__.__name__

            self.executor.submit(work)

            def check() -> None:
                if "text" in outcome:
                    if dialog.winfo_exists():
                        show(outcome["text"])
                else:
                    self.root.after(200, check)

            self.root.after(200, check)

        def ok() -> None:
            rules = parsed()
            if rules is None:
                return
            on_ok(box.get("1.0", "end-1c").strip(), only_var.get())
            dialog.destroy()

        ttk.Button(bar, text=self._t("Insert example"), command=example).pack(side="left", padx=(0, 8))
        ttk.Button(bar, text=self._t("Test on this page"), command=test).pack(side="left")
        buttons = ttk.Frame(dialog)
        buttons.grid(row=6, column=0, sticky="e", padx=12, pady=10)
        ttk.Button(buttons, text=self._t("Cancel"), command=dialog.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text=self._t("Use these rules"), style="Accent.TButton", command=ok).pack(side="right")
        dialog.grab_set()
