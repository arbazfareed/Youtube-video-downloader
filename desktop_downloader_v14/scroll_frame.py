"""A vertically scrolling frame that only shows its scroll bar when it is needed.

Put widgets in ``.body``. When the panel is tall enough, the body is stretched to fill it
(so rows with weight grow as before); when it is too short, the body keeps its natural
height and a scroll bar plus the mouse wheel reach the rest.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

# Widgets that scroll themselves: the wheel over them must not move the panel too.
_SELF_SCROLLING = (tk.Text, tk.Listbox, ttk.Treeview, ttk.Combobox, tk.Scale, ttk.Scale)


class VerticalScrollFrame(ttk.Frame):
    def __init__(self, master, style: str = "TFrame", padding=0) -> None:
        super().__init__(master, style=style)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(0, weight=1)
        self._canvas = tk.Canvas(self, highlightthickness=0, borderwidth=0)
        self._bar = ttk.Scrollbar(self, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=self._bar.set)
        self._canvas.grid(row=0, column=0, sticky="nsew")
        self.body = ttk.Frame(self._canvas, style=style, padding=padding)
        self._window = self._canvas.create_window(0, 0, window=self.body, anchor="nw")
        self._bar_visible = False
        self.body.bind("<Configure>", lambda _e: self._layout(), add="+")
        self._canvas.bind("<Configure>", lambda _e: self._layout(), add="+")
        # Bound on the window (not with bind_all): Tk removes these when the window is
        # destroyed. bind_all callbacks are never cleaned up and kept the whole window alive.
        toplevel = self.winfo_toplevel()
        for sequence in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
            toplevel.bind(sequence, self._on_wheel, add="+")

    @property
    def scrollbar_visible(self) -> bool:
        return self._bar_visible

    def _layout(self) -> None:
        width, height = self._canvas.winfo_width(), self._canvas.winfo_height()
        if width <= 1 or height <= 1:
            return
        needed = self.body.winfo_reqheight()
        scrolling = needed > height + 1
        if scrolling != self._bar_visible:
            self._bar_visible = scrolling
            if scrolling:
                self._bar.grid(row=0, column=1, sticky="ns")
            else:
                self._bar.grid_remove()
                self._canvas.yview_moveto(0)
            return                                  # the canvas width changes; <Configure> re-runs this
        content_height = max(needed, height)
        self._canvas.itemconfigure(self._window, width=width, height=content_height)
        self._canvas.configure(scrollregion=(0, 0, width, content_height))

    def _pointer_inside(self, event) -> tuple[bool, tk.Misc | None]:
        try:
            under = self.winfo_containing(event.x_root, event.y_root)
        except (KeyError, tk.TclError):             # a popdown/menu window Tk cannot name
            return False, None
        widget = under
        while widget is not None:
            if widget is self:
                return True, under
            widget = getattr(widget, "master", None)
        return False, under

    def _on_wheel(self, event) -> None:
        if not self._bar_visible:
            return
        inside, under = self._pointer_inside(event)
        if not inside or isinstance(under, _SELF_SCROLLING):
            return
        if getattr(event, "num", None) == 4:
            steps = -1
        elif getattr(event, "num", None) == 5:
            steps = 1
        else:
            steps = -1 if event.delta > 0 else 1
        self._canvas.yview_scroll(steps * 3, "units")

    def scroll_to_widget(self, widget: tk.Misc) -> None:
        """Bring a child into view (used by tests and keyboard focus)."""
        self.update_idletasks()
        if not self._bar_visible:
            return
        top = widget.winfo_rooty() - self.body.winfo_rooty()
        bottom = top + widget.winfo_height()
        total = max(1, self.body.winfo_height())
        view_top, view_bottom = (fraction * total for fraction in self._canvas.yview())
        if top < view_top:
            self._canvas.yview_moveto(top / total)
        elif bottom > view_bottom:
            self._canvas.yview_moveto((bottom - (view_bottom - view_top)) / total)
