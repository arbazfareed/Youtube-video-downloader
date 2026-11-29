"""Keep Python's cyclic garbage collector on the main thread while the tests run.

Tk objects (windows, images, variables) must be freed by the thread that created them. If the
collector happens to run in a download worker thread while it frees a leftover window, Tcl aborts
the whole process with "Tcl_AsyncDelete: async handler deleted by the wrong thread" (seen on the
Windows build, depending only on how much memory earlier tests allocated).

Importing this module (the test loader imports every test file before running any) turns the
automatic collector off and collects after every test, which always runs on the main thread.
"""

import gc
import threading
import unittest

if not getattr(unittest.TestCase, "_collects_on_main_thread", False):
    _original_run = unittest.TestCase.run

    def _run_then_collect(self, result=None):
        try:
            return _original_run(self, result)
        finally:
            if threading.current_thread() is threading.main_thread():
                gc.collect()

    unittest.TestCase.run = _run_then_collect
    unittest.TestCase._collects_on_main_thread = True
    gc.disable()


class GarbageCollectionGuardTests(unittest.TestCase):
    def test_automatic_collection_is_off_and_tests_collect_themselves(self):
        self.assertFalse(gc.isenabled())

    def test_a_leftover_cycle_is_freed_on_the_main_thread(self):
        freed_on = []

        class Leftover:
            def __init__(self):
                self.me = self                      # a cycle: only the collector can free it

            def __del__(self):
                freed_on.append(threading.current_thread())

        Leftover()
        gc.collect()
        self.assertEqual(freed_on, [threading.main_thread()])


if __name__ == "__main__":
    unittest.main()
