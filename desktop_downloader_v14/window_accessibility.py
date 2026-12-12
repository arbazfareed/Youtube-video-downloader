"""Small, shared keyboard/assistive-technology affordances for the app's many hand-built tool
windows (Edit video, the Wi-Fi tools, and the rest), so each one offers the same baseline the
main window already does: closing on Escape, a sensible initial keyboard focus, and a status
readout that a screen reader user can Tab to and have read aloud.

Every secondary window in this app is its own ``tk.Toplevel`` built by hand, so without a shared
helper each one has to remember these by itself - and a couple of them do not. These two small
functions are meant to be called once, right after a window (and, for the status helper, its
status widget) is built, instead of repeating the wiring inline in every window.
"""

from __future__ import annotations

import tkinter as tk


def make_toplevel_accessible(window: tk.Toplevel, *, initial_focus=None, close=None) -> None:
    """Give ``window`` the two keyboard affordances every tool window in this app should offer:

    - Escape closes it, the same way the Settings window already does, instead of only reacting
      to a mouse click on a Close button or the window manager's own close control. ``close``
      lets a caller use something other than ``window.destroy`` (for a window that should only
      hide itself, say); it defaults to ``window.destroy``. A window that already binds Escape
      itself (to do something more specific, such as confirming unsaved changes first) is left
      alone - this never overrides an existing Escape binding.
    - keyboard focus lands somewhere sensible as soon as the window opens: on ``initial_focus``
      when given, otherwise on the window itself, so Tab immediately starts moving through its
      controls instead of focus staying on whatever was focused in the window behind it.
    """
    if not window.bind("<Escape>"):
        closer = close or window.destroy
        window.bind("<Escape>", lambda _event: closer())
    target = initial_focus if initial_focus is not None else window
    target.focus_set()


def make_status_readout_focusable(widget) -> None:
    """Let a read-only status/progress widget receive keyboard focus, the same way the main
    window's progress status label and progress bar already do (see app_ui.py), so a screen
    reader user tabbing through a window lands on it and hears it read out. A plain ttk.Label or
    ttk.Progressbar is not focusable by default (``takefocus`` is off), so without this a screen
    reader relying on keyboard focus has no way to reach it."""
    try:
        widget.configure(takefocus=True)
    except tk.TclError:
        pass
