"""UI for the custom filename naming pattern. See filename_template.py for the
token vocabulary, validation and rendering; this module only lets the user
view, edit, preview and save their own pattern.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, ttk

import filename_template


class FilenameTemplateMixin:
    # ------------------------------------------------------------ storage
    def _filename_template(self) -> str:
        return self.history.get_setting(
            filename_template.SETTING_KEY, filename_template.DEFAULT_TEMPLATE
        )

    def _filename_template_save(self, template: str) -> None:
        filename_template.validate_template(template)  # raises if invalid
        self.history.set_setting(filename_template.SETTING_KEY, template.strip())

    # ------------------------------------------------------------ dialog
    def open_filename_template_dialog(self) -> None:
        window = getattr(self, "_filename_template_win", None)
        if window is not None and window.winfo_exists():
            window.lift()
            return
        window = self._filename_template_win = tk.Toplevel(self.root)
        window.title(self._t("Naming pattern"))
        window.resizable(False, False)
        window.columnconfigure(1, weight=1)

        ttk.Label(
            window,
            text=self._t(
                "Choose how downloaded files are named and organized, using the "
                "tokens below. The file extension is always added automatically."
            ),
            wraplength=480,
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=14, pady=(14, 8))

        template_var = tk.StringVar(value=self._filename_template())
        ttk.Label(window, text=self._t("Pattern:")).grid(
            row=1, column=0, sticky="w", padx=14, pady=4
        )
        entry = ttk.Entry(window, textvariable=template_var, width=48)
        entry.grid(row=1, column=1, sticky="ew", padx=(0, 14), pady=4)

        tokens_text = "\n".join(
            f"{{{name}}} - {self._t(description)}"
            for name, description in filename_template.TOKEN_DESCRIPTIONS.items()
        )
        ttk.Label(window, text=self._t("Available tokens:")).grid(
            row=2, column=0, columnspan=2, sticky="w", padx=14, pady=(10, 0)
        )
        ttk.Label(window, text=tokens_text, justify="left").grid(
            row=3, column=0, columnspan=2, sticky="w", padx=14, pady=(0, 8)
        )

        preview_var = tk.StringVar()
        ttk.Label(window, text=self._t("Preview:")).grid(
            row=4, column=0, sticky="w", padx=14, pady=4
        )
        ttk.Label(window, textvariable=preview_var, wraplength=480).grid(
            row=5, column=0, columnspan=2, sticky="w", padx=14, pady=(0, 8)
        )

        def update_preview(*_args: object) -> None:
            preview_var.set(filename_template.preview(template_var.get()))

        template_var.trace_add("write", update_preview)
        update_preview()

        def reset_to_default() -> None:
            template_var.set(filename_template.DEFAULT_TEMPLATE)

        def save() -> None:
            try:
                self._filename_template_save(template_var.get())
            except filename_template.InvalidFilenameTemplate as error:
                messagebox.showerror(self._t("Invalid naming pattern"), str(error), parent=window)
                return
            window.destroy()

        buttons = ttk.Frame(window)
        buttons.grid(row=6, column=0, columnspan=2, padx=14, pady=12, sticky="e")
        ttk.Button(buttons, text=self._t("Reset to default"), command=reset_to_default).pack(
            side="left"
        )
        ttk.Button(buttons, text=self._t("Save"), command=save, style="Accent.TButton").pack(
            side="right"
        )
        ttk.Button(buttons, text=self._t("Cancel"), command=window.destroy).pack(
            side="right", padx=(0, 6)
        )
        entry.focus_set()
        window.grab_set()
