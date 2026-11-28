import unittest

from github_links import analyze_github_link, classify_github_url, is_github_archive_download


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


class GitHubScenarioClassificationTests(unittest.TestCase):
    def test_repository_page_offers_download_choices(self):
        result = classify_github_url("https://github.com/owner/project")
        self.assertEqual(result.kind, "repository")
        self.assertIn("Download repository ZIP", result.choices)

    def test_branch_and_folder_are_distinguished(self):
        branch = classify_github_url("https://github.com/owner/project/tree/develop")
        folder = classify_github_url("https://github.com/owner/project/tree/develop/docs")
        self.assertEqual((branch.kind, branch.ref, branch.path), ("branch", "develop", ""))
        self.assertEqual((folder.kind, folder.ref, folder.path), ("folder", "develop", "docs"))

    def test_file_link_keeps_ref_and_path(self):
        result = classify_github_url("https://github.com/owner/project/blob/main/docs/guide.pdf")
        self.assertEqual((result.kind, result.ref, result.path), ("file", "main", "docs/guide.pdf"))

    def test_release_page_and_asset_are_distinguished(self):
        page = classify_github_url("https://github.com/owner/project/releases/tag/v2.1")
        asset = classify_github_url("https://github.com/owner/project/releases/download/v2.1/app.zip")
        self.assertEqual((page.kind, page.ref), ("release", "v2.1"))
        self.assertEqual((asset.kind, asset.path), ("release_asset", "app.zip"))

    def test_raw_file_link_is_direct(self):
        url = "https://raw.githubusercontent.com/owner/project/main/file.txt"
        result = classify_github_url(url)
        self.assertEqual((result.kind, result.path, result.download_url),
                         ("raw_file", "file.txt", url))

    def test_archive_link_is_recognized(self):
        result = classify_github_url("https://github.com/owner/project/archive/refs/heads/main.zip")
        self.assertEqual(result.kind, "repository_archive")

    def test_non_github_and_malformed_urls_are_ignored(self):
        self.assertIsNone(classify_github_url("https://youtube.com/watch?v=abc"))
        self.assertIsNone(classify_github_url("not a url"))
        self.assertIsNone(classify_github_url("javascript://github.com/owner/project"))

if __name__ == "__main__":
    unittest.main()
