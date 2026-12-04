"""Offline end-to-end routing scenarios for the v14 download engine.

These tests exercise the public download_url dispatcher with network operations
mocked at the transport boundary. They prove which engine receives each URL and
that GitHub links do not get mistaken for ordinary media pages.
"""
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

from download_engine import download_url


def run_download(url, *, source="auto", playlist_scope="auto", **options):
    return download_url(
        url,
        Path("downloads"),
        source,
        options.pop("mode", "video"),
        options.pop("quality", "best"),
        playlist_scope,
        threading.Event(),
        lambda *_args: None,
        **options,
    )


class DownloadScenarioRoutingTests(unittest.TestCase):
    def test_github_repository_branch_blob_and_raw_file_use_direct_transport(self):
        cases = (
            (
                "repository",
                "https://github.com/example/project",
                "https://api.github.com/repos/example/project/zipball",
            ),
            (
                "branch",
                "https://github.com/example/project/tree/dev",
                "https://api.github.com/repos/example/project/zipball/dev",
            ),
            (
                "blob file",
                "https://github.com/example/project/blob/main/docs/guide.pdf",
                "https://raw.githubusercontent.com/example/project/main/docs/guide.pdf",
            ),
            (
                "raw file",
                "https://raw.githubusercontent.com/example/project/main/data.csv",
                "https://raw.githubusercontent.com/example/project/main/data.csv",
            ),
        )
        with patch("download_engine._download_direct", return_value="saved") as direct, \
             patch("download_engine._download_with_ytdlp") as ytdlp:
            for label, input_url, expected_url in cases:
                with self.subTest(kind=label):
                    direct.reset_mock()
                    ytdlp.reset_mock()
                    self.assertEqual(run_download(input_url), "saved")
                    self.assertEqual(direct.call_args.args[0], expected_url)
                    direct.assert_called_once()
                    ytdlp.assert_not_called()

    def test_github_release_asset_uses_direct_transport(self):
        url = "https://github.com/example/project/releases/download/v2.1/app.zip"
        with (
            patch("download_engine._is_supported_media_site_url", return_value=False),
            patch("download_engine._download_direct", return_value="release.zip") as direct,
            patch("download_engine._download_with_ytdlp") as ytdlp,
        ):
            self.assertEqual(run_download(url), "release.zip")
        self.assertEqual(direct.call_args.args[0], url)
        direct.assert_called_once()
        ytdlp.assert_not_called()

    def test_github_release_page_is_not_treated_as_a_downloadable_asset(self):
        url = "https://github.com/example/project/releases/tag/v2.1"
        with (
            patch("download_engine._download_direct") as direct,
            patch("download_engine._download_with_ytdlp", return_value="release-page-result") as ytdlp,
        ):
            self.assertEqual(run_download(url), "release-page-result")
        direct.assert_not_called()
        ytdlp.assert_called_once()
        self.assertEqual(ytdlp.call_args.args[0], url)

    def test_common_video_platform_scenarios_stay_on_ytdlp(self):
        urls = (
            "https://www.youtube.com/watch?v=example",
            "https://www.youtube.com/watch?v=uf5sChompYo",
            "https://youtu.be/example",
            "https://www.tiktok.com/@creator/video/1234567890",
            "https://www.facebook.com/watch/?v=1234567890",
            "https://www.instagram.com/reel/example/",
            "https://vimeo.com/123456789",
            "https://t.me/example/123",
        )
        with (
            patch("download_engine._download_with_ytdlp", return_value="media") as ytdlp,
            patch("download_engine._download_direct") as direct,
        ):
            for url in urls:
                with self.subTest(url=url):
                    self.assertEqual(run_download(url), "media")
        self.assertEqual(ytdlp.call_count, len(urls))
        direct.assert_not_called()

    def test_playlist_keeps_playlist_scope_and_selected_entries(self):
        url = "https://www.youtube.com/playlist?list=PL_example"
        with patch("download_engine._download_with_ytdlp", return_value="playlist") as ytdlp:
            self.assertEqual(
                run_download(
                    url,
                    playlist_scope="entire playlist",
                    playlist_items="1,3-5",
                ),
                "playlist",
            )
        self.assertEqual(ytdlp.call_args.args[0], url)
        self.assertEqual(ytdlp.call_args.args[4], "entire playlist")
        self.assertEqual(ytdlp.call_args.kwargs["playlist_items"], "1,3-5")

    def test_direct_media_file_stays_on_direct_transport(self):
        url = "https://cdn.example.test/media/lecture.mp4?token=abc"
        with (
            patch("download_engine._download_direct", return_value="lecture.mp4") as direct,
            patch("download_engine._download_with_ytdlp") as ytdlp,
        ):
            self.assertEqual(run_download(url), "lecture.mp4")
        self.assertEqual(direct.call_args.args[0], url)
        direct.assert_called_once()
        ytdlp.assert_not_called()

    def test_torrent_magnet_stays_on_torrent_engine(self):
        url = "magnet:?xt=urn:btih:0123456789abcdef"
        with (
            patch("torrent_engine.download_torrent", return_value="torrent-file") as torrent,
            patch("download_engine._download_direct") as direct,
            patch("download_engine._download_with_ytdlp") as ytdlp,
        ):
            self.assertEqual(run_download(url), "torrent-file")
        torrent.assert_called_once()
        direct.assert_not_called()
        ytdlp.assert_not_called()

    def test_non_github_url_is_never_rewritten_by_github_support(self):
        url = "https://example.org/watch/123"
        with patch("download_engine._download_with_ytdlp", return_value="normal") as ytdlp:
            self.assertEqual(run_download(url), "normal")
        self.assertEqual(ytdlp.call_args.args[0], url)


if __name__ == "__main__":
    unittest.main()
