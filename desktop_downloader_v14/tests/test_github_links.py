import unittest

from github_links import classify_github_url


class GitHubLinkClassificationTests(unittest.TestCase):
    def test_repository_page_offers_simple_download_choices(self):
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
        result = classify_github_url("https://raw.githubusercontent.com/owner/project/main/file.txt")
        self.assertEqual((result.kind, result.path, result.download_url),
                         ("raw_file", "file.txt", "https://raw.githubusercontent.com/owner/project/main/file.txt"))

    def test_non_github_and_malformed_urls_are_ignored(self):
        self.assertIsNone(classify_github_url("https://youtube.com/watch?v=abc"))
        self.assertIsNone(classify_github_url("not a url"))


if __name__ == "__main__":
    unittest.main()
