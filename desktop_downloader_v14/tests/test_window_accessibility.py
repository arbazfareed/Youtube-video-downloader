"""window_accessibility.py: the shared Escape-to-close / initial-focus / focusable-status-readout
helper used by the app's hand-built tool windows (Edit video, the Wi-Fi tools, and the rest)."""
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from window_accessibility import make_status_readout_focusable, make_toplevel_accessible


class _FakeWindow:
    """Just enough of a tk.Toplevel's interface for make_toplevel_accessible to drive."""

    def __init__(self, existing_escape_binding=""):
        self._bindings = {"<Escape>": existing_escape_binding}
        self.destroy_calls = 0
        self.focus_set_calls = 0

    def bind(self, sequence, func=None):
        if func is None:
            return self._bindings.get(sequence, "")
        self._bindings[sequence] = func
        return ""

    def destroy(self):
        self.destroy_calls += 1

    def focus_set(self):
        self.focus_set_calls += 1


class MakeToplevelAccessibleTests(unittest.TestCase):
    def test_binds_escape_to_close_the_window_by_default(self):
        window = _FakeWindow()
        make_toplevel_accessible(window)
        window._bindings["<Escape>"](None)
        self.assertEqual(window.destroy_calls, 1)

    def test_escape_calls_the_given_close_callback_instead_of_destroy(self):
        window = _FakeWindow()
        close = MagicMock()
        make_toplevel_accessible(window, close=close)
        window._bindings["<Escape>"](None)
        close.assert_called_once()
        self.assertEqual(window.destroy_calls, 0)

    def test_an_existing_escape_binding_is_never_overridden(self):
        """A window that already binds Escape to do something more specific (confirming unsaved
        changes, say) must keep doing that, not have it silently replaced."""
        window = _FakeWindow(existing_escape_binding="some existing tcl script")
        make_toplevel_accessible(window)
        self.assertEqual(window._bindings["<Escape>"], "some existing tcl script")

    def test_focuses_the_window_itself_when_no_initial_focus_is_given(self):
        window = _FakeWindow()
        make_toplevel_accessible(window)
        self.assertEqual(window.focus_set_calls, 1)

    def test_focuses_the_given_widget_instead_of_the_window(self):
        window = _FakeWindow()
        widget = MagicMock()
        make_toplevel_accessible(window, initial_focus=widget)
        self.assertEqual(window.focus_set_calls, 0)
        widget.focus_set.assert_called_once()


class MakeStatusReadoutFocusableTests(unittest.TestCase):
    def test_turns_on_takefocus(self):
        widget = MagicMock()
        make_status_readout_focusable(widget)
        widget.configure.assert_called_once_with(takefocus=True)

    def test_a_widget_that_cannot_take_takefocus_is_left_alone_without_raising(self):
        import tkinter as tk

        widget = MagicMock()
        widget.configure.side_effect = tk.TclError("unknown option")
        make_status_readout_focusable(widget)   # must not raise


if __name__ == "__main__":
    unittest.main()
