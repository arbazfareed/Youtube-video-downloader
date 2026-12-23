"""Editor window for custom extraction rules, with a 'Test on this page' button."""
from __future__ import annotations

import json
import tkinter as tk
from tkinter import messagebox, ttk

import site_custom
import site_scraper


class SiteRulesMixin:
    @staticmethod
    def _replace_rule_text(box, rules_text: str) -> None:
        box.delete("1.0", "end")
        box.insert("1.0", rules_text)

    def _advanced_extraction_dialog(self, parent, test_url: str, on_rules) -> None:
        import advanced_extraction
        from license_manager import has_premium_feature

        if not has_premium_feature(self.history, "advanced_extraction"):
            messagebox.showerror(
                "Premium license required",
                "Advanced extraction tools require the advanced_extraction license feature.",
                parent=parent,
            )
            return

        window = tk.Toplevel(parent)
        window.title(self._t("Advanced data extraction"))
        window.transient(parent)
        window.geometry("760x620")
        window.columnconfigure(0, weight=1)
        window.rowconfigure(2, weight=1)

        ttk.Label(
            window,
            text=self._t("Marketplace rules, reusable selectors, and form/API discovery"),
            style="Section.TLabel",
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(12, 6))

        notebook = ttk.Notebook(window)
        notebook.grid(row=1, column=0, rowspan=2, sticky="nsew", padx=12, pady=4)

        marketplace_tab = ttk.Frame(notebook, padding=10)
        notebook.add(marketplace_tab, text=self._t("Rule marketplace"))
        rules = advanced_extraction.load_marketplace(self.history)
        labels = [f"{rule.name} — {rule.category}" for rule in rules]
        rule_by_label = dict(zip(labels, rules))
        selected_rule = tk.StringVar(value=labels[0] if labels else "")
        ttk.Label(marketplace_tab, text=self._t("Available rule")).grid(row=0, column=0, sticky="w")
        rule_box = ttk.Combobox(
            marketplace_tab,
            textvariable=selected_rule,
            values=labels,
            state="readonly",
            width=55,
        )
        rule_box.grid(row=0, column=1, sticky="ew", padx=(8, 0))
        rule_preview = tk.Text(marketplace_tab, wrap="none", height=16)
        rule_preview.grid(row=1, column=0, columnspan=2, sticky="nsew", pady=8)
        marketplace_tab.rowconfigure(1, weight=1)
        marketplace_tab.columnconfigure(1, weight=1)

        def show_rule(_event=None) -> None:
            rule = rule_by_label.get(selected_rule.get())
            rule_preview.configure(state="normal")
            rule_preview.delete("1.0", "end")
            if rule:
                rule_preview.insert("1.0", f"{rule.description}\n\n{rule.rules_text}")
            rule_preview.configure(state="disabled")

        rule_box.bind("<<ComboboxSelected>>", show_rule)
        show_rule()

        def use_marketplace_rule() -> None:
            rule = rule_by_label.get(selected_rule.get())
            if rule is None:
                messagebox.showinfo("Rule marketplace", "Choose a marketplace rule.", parent=window)
                return
            on_rules(rule.rules_text)
            window.destroy()

        ttk.Button(
            marketplace_tab,
            text=self._t("Use this rule"),
            command=use_marketplace_rule,
            style="Accent.TButton",
        ).grid(row=2, column=1, sticky="e", pady=(8, 0))

        selectors_tab = ttk.Frame(notebook, padding=10)
        notebook.add(selectors_tab, text=self._t("Reusable selectors"))
        selectors_tab.columnconfigure(1, weight=1)
        selector_name = tk.StringVar(value="")
        selector_css = tk.StringVar(value="")
        selector_attribute = tk.StringVar(value="")
        selector_description = tk.StringVar(value="")
        for row, (label, variable) in enumerate((
            ("Name", selector_name),
            ("CSS selector", selector_css),
            ("Attribute (optional)", selector_attribute),
            ("Description", selector_description),
        )):
            ttk.Label(selectors_tab, text=self._t(label)).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(selectors_tab, textvariable=variable).grid(
                row=row, column=1, sticky="ew", padx=(8, 0), pady=4,
            )
        selector_list = tk.Listbox(selectors_tab, height=8)
        selector_list.grid(row=5, column=0, columnspan=2, sticky="nsew", pady=(8, 0))

        def reload_selectors() -> None:
            selector_list.delete(0, "end")
            for selector in advanced_extraction.load_selectors(self.history):
                suffix = f" @{selector.attribute}" if selector.attribute else ""
                selector_list.insert("end", f"{selector.name}: {selector.css}{suffix}")

        def save_selector() -> None:
            try:
                selector = advanced_extraction.upsert_selector(
                    self.history,
                    selector_name.get(),
                    selector_css.get(),
                    selector_attribute.get(),
                    selector_description.get(),
                )
            except ValueError as error:
                messagebox.showerror("Reusable selector", str(error), parent=window)
                return
            selector_name.set("")
            selector_css.set("")
            selector_attribute.set("")
            selector_description.set("")
            reload_selectors()
            messagebox.showinfo(
                "Reusable selector",
                f"Saved selector '{selector.name}'.",
                parent=window,
            )

        ttk.Button(
            selectors_tab,
            text=self._t("Save selector"),
            command=save_selector,
            style="Accent.TButton",
        ).grid(row=4, column=1, sticky="e", pady=(8, 0))
        reload_selectors()

        discovery_tab = ttk.Frame(notebook, padding=10)
        notebook.add(discovery_tab, text=self._t("Forms and APIs"))
        discovery_tab.columnconfigure(0, weight=1)
        discovery_tab.rowconfigure(1, weight=1)
        discovery_status = tk.StringVar(
            value=self._t("Paste a page link, then choose Discover.")
        )
        ttk.Label(discovery_tab, textvariable=discovery_status).grid(
            row=0, column=0, sticky="w", pady=(0, 8),
        )
        discovery_output = tk.Text(discovery_tab, wrap="word", height=20)
        discovery_output.grid(row=1, column=0, sticky="nsew")

        def show_discovery(message: str) -> None:
            discovery_output.configure(state="normal")
            discovery_output.delete("1.0", "end")
            discovery_output.insert("1.0", message)
            discovery_output.configure(state="disabled")

        def discover() -> None:
            if not test_url:
                discovery_status.set(self._t("Paste a page link in the main window first."))
                return
            discovery_status.set(self._t("Discovering forms and API candidates…"))
            outcome: dict[str, str] = {}

            def work() -> None:
                try:
                    fetcher = site_scraper.Fetcher()
                    _final, _status, _kind, html = fetcher.get(test_url)
                    outcome["text"] = json.dumps(
                        advanced_extraction.discover_forms_and_apis(html, test_url),
                        ensure_ascii=False,
                        indent=2,
                    )
                except Exception as error:
                    outcome["text"] = f"{error.__class__.__name__}: {error}"

            self.executor.submit(work)

            def check() -> None:
                if "text" in outcome:
                    if window.winfo_exists():
                        show_discovery(outcome["text"])
                        discovery_status.set(
                            self._t("Discovery completed. No form submission or API call was made.")
                        )
                else:
                    window.after(200, check)

            window.after(200, check)

        ttk.Button(
            discovery_tab,
            text=self._t("Discover"),
            command=discover,
        ).grid(row=2, column=0, sticky="e", pady=(8, 0))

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
            "Separate backup selectors with  ||  (for example  .new-price || .price). "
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
        ttk.Button(
            bar,
            text=self._t("Advanced tools…"),
            command=lambda: self._advanced_extraction_dialog(
                dialog,
                test_url,
                lambda rules_text: self._replace_rule_text(box, rules_text),
            ),
        ).pack(side="left", padx=(0, 8))
        ttk.Button(bar, text=self._t("Test on this page"), command=test).pack(side="left")
        buttons = ttk.Frame(dialog)
        buttons.grid(row=6, column=0, sticky="e", padx=12, pady=10)
        ttk.Button(buttons, text=self._t("Cancel"), command=dialog.destroy).pack(side="right", padx=(8, 0))
        ttk.Button(buttons, text=self._t("Use these rules"), style="Accent.TButton", command=ok).pack(side="right")
        dialog.grab_set()
