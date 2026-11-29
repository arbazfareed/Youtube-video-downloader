import unittest

from page_scanner import find_media_candidates

BASE = "https://site.example/watch/1"


class PageScannerTests(unittest.TestCase):
    def media(self, html):
        return find_media_candidates(html, BASE)[0]

    def test_video_and_source_tags_with_relative_links(self):
        self.assertEqual(self.media('<video src="/v/a.mp4"></video>'), ["https://site.example/v/a.mp4"])
        self.assertEqual(self.media('<video><source src="b.webm"></video>'), ["https://site.example/watch/b.webm"])

    def test_open_graph_video_either_attribute_order(self):
        a = '<meta property="og:video" content="https://cdn.example/x.mp4">'
        b = '<meta content="https://cdn.example/x.mp4" property="og:video:secure_url">'
        self.assertEqual(self.media(a), ["https://cdn.example/x.mp4"])
        self.assertEqual(self.media(b), ["https://cdn.example/x.mp4"])

    def test_json_ld_video_object(self):
        page = '<script type="application/ld+json">{"@type":"VideoObject","contentUrl":"https://c.example/ld.mp4"}</script>'
        self.assertEqual(self.media(page), ["https://c.example/ld.mp4"])

    def test_manifest_inside_javascript_even_when_escaped(self):
        page = '<script>var c={"file":"https:\\/\\/c.example\\/s\\/index.m3u8?token=a\\u0026b=1"}</script>'
        self.assertEqual(self.media(page), ["https://c.example/s/index.m3u8?token=a&b=1"])

    def test_manifests_come_before_mp4_found_in_scripts(self):
        page = '<script>a="https://c.example/p.mp4";b="https://c.example/s.m3u8"</script>'
        self.assertEqual(self.media(page)[0], "https://c.example/s.m3u8")

    def test_iframes_are_returned_separately_and_ads_skipped(self):
        media, frames = find_media_candidates(
            '<iframe src="/embed/9"></iframe><script>x="https://c.example/ads/preroll.mp4"</script>', BASE)
        self.assertEqual(media, [])
        self.assertEqual(frames, ["https://site.example/embed/9"])

    def test_plain_text_page_finds_nothing(self):
        self.assertEqual(find_media_candidates("<p>hello</p>", BASE), ([], []))

    def test_data_and_blob_links_are_ignored(self):
        self.assertEqual(self.media('<video src="blob:https://x/1"></video><video src="data:video/mp4;base64,AAA"></video>'), [])


if __name__ == "__main__":
    unittest.main()
