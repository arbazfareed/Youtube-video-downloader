"""Non-blocking 'download failed' window with one-click fixes."""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk


class FailureDialog(tk.Toplevel):
    def __init__(self, parent, title: str, cause: str, step: str, details: str,
                 actions, on_action) -> None:
        super().__init__(parent)
        self.title(title)
        self.transient(parent)
        self.resizable(True, False)
        self._extra = 0
        body = ttk.Frame(self, padding=16)
        body.pack(fill="both", expand=True)
        ttk.Label(body, text=cause, font=("Segoe UI", 11, "bold"), wraplength=460, justify="left").pack(anchor="w")
        ttk.Label(body, text=step, wraplength=460, justify="left").pack(anchor="w", pady=(6, 10))
        self._more = ttk.Label(body, text="", foreground="#b45309")
        self._more.pack(anchor="w")
        buttons = ttk.Frame(body)
        buttons.pack(fill="x", pady=(4, 8))
        self.action_buttons = []
        for action in actions:
            button = ttk.Button(buttons, text=action.label,
                                command=lambda a=action: self._pick(on_action, a))
            button.pack(side="left", padx=(0, 8))
            self.action_buttons.append(button)
        ttk.Button(buttons, text="Close", command=self.destroy).pack(side="right")
        self._details_box = None
        self._details = details
        self._toggle = ttk.Button(body, text="Show details", command=self._toggle_details)
        self._toggle.pack(anchor="w")
        self.bind("<Escape>", lambda _e: self.destroy())

    def _pick(self, on_action, action) -> None:
        self.destroy()
        on_action(action.key)

    def _toggle_details(self) -> None:
        if self._details_box is None:
            self._details_box = tk.Text(self, height=8, width=70, wrap="word")
            self._details_box.insert("1.0", self._details)
            self._details_box.configure(state="disabled")
            self._details_box.pack(fill="both", expand=True, padx=16, pady=(0, 12))
            self._toggle.configure(text="Hide details")
        else:
            self._details_box.destroy()
            self._details_box = None
            self._toggle.configure(text="Show details")

    def add_more(self) -> None:
        self._extra += 1
        self._more.configure(text=f"{self._extra} more download(s) also failed - see the queue.")
