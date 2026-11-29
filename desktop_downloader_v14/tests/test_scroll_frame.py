import gc
import os
import sys
import tempfile
import unittest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))


def _tk():
    try:
        import tkinter as tk
        if not hasattr(tk.Label, "configure"):      # a stub tkinter (headless test runs)
            raise unittest.SkipTest("tkinter is stubbed")
        root = tk.Tk()
    except unittest.SkipTest:
        raise
    except Exception as error:          # no tkinter or no display
        raise unittest.SkipTest(f"needs a display: {error}")
    return tk, root


def settle(root, rounds=4):
    for _ in range(rounds):
        root.update_idletasks()
        root.update()


class ScrollFrameTests(unittest.TestCase):
    def setUp(self):
        self.tk, self.root = _tk()
        from tkinter import ttk
        from scroll_frame import VerticalScrollFrame
        self.host = VerticalScrollFrame(self.root, padding=4)
        self.host.pack(fill="both", expand=True)
        self.body = self.host.body
        self.body.columnconfigure(0, weight=1)
        self.rows = []
        for i in range(12):
            button = ttk.Button(self.body, text=f"Row {i}")
            button.grid(row=i, column=0, sticky="ew", pady=2)
            self.rows.append(button)

    def tearDown(self):
        self.root.destroy()
        # Free the Tk objects now, on this thread: if Python's collector reaches them later
        # from a worker thread, Tcl aborts the whole test run ("Tcl_AsyncDelete" on Windows).
        self.host = self.body = self.rows = self.root = self.tk = None
        gc.collect()

    def test_no_scrollbar_when_everything_fits(self):
        self.root.geometry("300x900")
        settle(self.root)
        self.assertFalse(self.host.scrollbar_visible)
        self.assertFalse(self.host._bar.winfo_ismapped())

    def test_scrollbar_appears_when_too_short_and_goes_away_again(self):
        self.root.geometry("300x120")
        settle(self.root)
        self.assertTrue(self.host.scrollbar_visible)
        self.assertTrue(self.host._bar.winfo_ismapped())
        self.root.geometry("300x900")
        settle(self.root)
        self.assertFalse(self.host.scrollbar_visible)
        self.assertEqual(self.host._canvas.yview()[0], 0.0)

    def test_last_row_is_reachable_by_scrolling(self):
        self.root.geometry("300x120")
        settle(self.root)
        last = self.rows[-1]
        view_bottom = self.host._canvas.winfo_rooty() + self.host._canvas.winfo_height()
        self.assertGreater(last.winfo_rooty(), view_bottom)         # hidden at first
        self.host._canvas.yview_moveto(1)
        settle(self.root)
        self.assertLessEqual(last.winfo_rooty() + last.winfo_height(), view_bottom + 2)
        self.assertGreaterEqual(last.winfo_rooty(), self.host._canvas.winfo_rooty())

    def test_scroll_to_widget_brings_it_into_view(self):
        self.root.geometry("300x120")
        settle(self.root)
        self.host.scroll_to_widget(self.rows[8])
        settle(self.root)
        canvas = self.host._canvas
        top, bottom = canvas.winfo_rooty(), canvas.winfo_rooty() + canvas.winfo_height()
        self.assertGreaterEqual(self.rows[8].winfo_rooty(), top - 1)
        self.assertLessEqual(self.rows[8].winfo_rooty() + self.rows[8].winfo_height(), bottom + 1)

    def test_content_fills_panel_width_and_stretches_when_tall_enough(self):
        self.root.geometry("300x900")
        settle(self.root)
        self.assertGreaterEqual(self.body.winfo_width(), self.host._canvas.winfo_width() - 2)
        self.assertGreaterEqual(self.body.winfo_height(), self.host._canvas.winfo_height() - 2)

    def test_wheel_handler_is_not_a_global_binding(self):
        # bind_all bindings are never cleaned up by Tk and kept destroyed windows alive
        # (it aborted the Windows test run with Tcl_AsyncDelete).
        self.assertEqual(self.root.tk.call("bind", "all", "<MouseWheel>"), "")
        self.assertNotEqual(self.root.winfo_toplevel().bind("<MouseWheel>"), "")

    def test_wheel_scrolls_only_when_needed(self):
        class Event:
            delta, num = -120, None
            def __init__(self, x, y): self.x_root, self.y_root = x, y
        self.root.geometry("300x120")
        settle(self.root)
        x, y = self.rows[0].winfo_rootx() + 5, self.rows[0].winfo_rooty() + 5
        self.host._on_wheel(Event(x, y))
        self.assertGreater(self.host._canvas.yview()[0], 0.0)
        self.root.geometry("300x900")
        settle(self.root)
        before = self.host._canvas.yview()[0]
        self.host._on_wheel(Event(x, y))
        self.assertEqual(self.host._canvas.yview()[0], before)


class WholeAppPanelTests(unittest.TestCase):
    def test_narrow_window_can_scroll_to_every_inspector_button(self):
        tk, root = _tk()
        from tkinter import ttk
        try:
            os.environ["XDG_DATA_HOME"] = tempfile.mkdtemp()
            import app as appmod
            window = appmod.DownloaderApp(root)
            root.geometry("1000x680")
            settle(root, 8)
            host = window._media_inspector
            self.assertTrue(root.winfo_width() < 1240 and host.scrollbar_visible)
            host._canvas.yview_moveto(1)
            settle(root, 4)
            canvas = host._canvas
            limit = canvas.winfo_rooty() + canvas.winfo_height()
            for widget in host.body.winfo_children():
                if isinstance(widget, ttk.Frame) and widget.winfo_children():       # the button grid
                    self.assertLessEqual(widget.winfo_rooty() + widget.winfo_height(), limit + 2)
        finally:
            try:
                for after_id in root.tk.call("after", "info"):
                    root.tk.call("after", "cancel", after_id)
                root.destroy()
            except Exception:
                pass
            window = host = canvas = None
            root = None
            gc.collect()


if __name__ == "__main__":
    unittest.main()
