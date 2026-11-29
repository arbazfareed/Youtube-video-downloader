import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock

BASE_DIR = Path(__file__).resolve().parent.parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app_media import MediaMixin


class StoppedPreviewLabelTests(unittest.TestCase):
    def test_stopped_preview_no_longer_says_loading(self):
        app = MediaMixin()
        app._t = lambda text: text
        app.root = MagicMock()
        app.preview_video_placeholder = MagicMock()
        app._preview_media_path = Path("/videos/Holiday.mp4")
        app._stop_video_preview()
        text = app.preview_video_placeholder.configure.call_args.kwargs["text"]
        self.assertIn("Holiday.mp4", text)
        self.assertIn("Press play to preview", text)
        self.assertNotIn("Loading", text)

    def test_nothing_selected_leaves_label_alone(self):
        app = MediaMixin()
        app._t = lambda text: text
        app.root = MagicMock()
        app.preview_video_placeholder = MagicMock()
        app._preview_media_path = None
        app._stop_video_preview()
        app.preview_video_placeholder.configure.assert_not_called()


if __name__ == "__main__":
    unittest.main()
