import unittest

from github_links import analyze_github_link, is_github_archive_download


class GitHubLinkScenarioTests(unittest.TestCase):
    def test_repository_downloads_default_branch_archive(self):
        result = analyze_github_link("https://github.com/example/project")
        self.assertEqual(result.kind, "repository")
        self.assertEqual(result.download_url, "https://api.github.com/repos/example/project/zipball")
        self.assertTrue(is_github_archive_download(result.download_url))

    def test_branch_link_downloads_branch_archive(self):
        result = analyze_github_link("https://github.com/example/project/tree/dev")
        self.assertEqual(result.kind, "branch or folder")
        self.assertTrue(result.download_url.endswith("/zipball/dev"))

    def test_blob_link_maps_to_raw_file(self):
        result = analyze_github_link("https://github.com/example/project/blob/main/docs/guide%20one.md")
        self.assertEqual(result.kind, "file")
        self.assertEqual(result.download_url, "https://raw.githubusercontent.com/example/project/main/docs/guide%20one.md")

    def test_raw_link_is_preserved(self):
        url = "https://raw.githubusercontent.com/example/project/main/file.txt"
        result = analyze_github_link(url)
        self.assertEqual(result.kind, "raw file")
        self.assertEqual(result.download_url, url)

    def test_release_page_is_not_mistaken_for_a_direct_file(self):
        result = analyze_github_link("https://github.com/example/project/releases/tag/v1")
        self.assertEqual(result.kind, "release page")
        self.assertIsNone(result.download_url)
        self.assertIn("Assets", result.note)

    def test_actions_artifact_page_requires_authentic_download_link(self):
        result = analyze_github_link("https://github.com/example/project/actions/runs/123")
        self.assertEqual(result.kind, "Actions artifact page")
        self.assertIsNone(result.download_url)

    def test_non_github_link_is_not_changed(self):
        self.assertIsNone(analyze_github_link("https://youtu.be/example"))


if __name__ == "__main__":
    unittest.main()
