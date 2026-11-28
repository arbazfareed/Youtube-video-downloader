"""Safe GitHub URL recognition and download URL conversion (offline parsing only)."""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import quote, unquote, urlsplit


@dataclass(frozen=True)
class GitHubLink:
    kind: str
    download_url: str | None
    note: str


def analyze_github_link(url: str) -> GitHubLink | None:
    """Recognize public GitHub URL patterns without contacting GitHub."""
    try:
        parsed = urlsplit((url or "").strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"}:
        return None
    host = (parsed.hostname or "").lower()
    parts = [unquote(part) for part in parsed.path.strip("/").split("/") if part]
    if host == "raw.githubusercontent.com" and len(parts) >= 3:
        return GitHubLink("raw file", url, "Direct raw-file URL.")
    if host not in {"github.com", "www.github.com"} or len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1].removesuffix(".git")
    if not owner or not repo:
        return None
    api = f"https://api.github.com/repos/{quote(owner)}/{quote(repo)}"
    if len(parts) == 2:
        return GitHubLink(
            "repository", f"{api}/zipball",
            "Downloads the repository's default branch as a ZIP archive.",
        )
    if parts[2] == "tree" and len(parts) >= 4:
        ref = parts[3]
        return GitHubLink(
            "branch or folder", f"{api}/zipball/{quote(ref, safe='')}",
            "Downloads the selected branch or tag as a ZIP. GitHub does not provide a simple folder-only archive through this link.",
        )
    if parts[2] == "blob" and len(parts) >= 5:
        ref = parts[3]
        file_path = "/".join(quote(part, safe="") for part in parts[4:])
        return GitHubLink(
            "file", f"https://raw.githubusercontent.com/{quote(owner)}/{quote(repo)}/{quote(ref, safe='')}/{file_path}",
            "Downloads the selected repository file directly.",
        )
    if parts[2] == "releases":
        return GitHubLink(
            "release page", None,
            "Open the release and choose one of its published Assets. This page URL is not itself a file download.",
        )
    if parts[2] == "actions" and len(parts) >= 4:
        return GitHubLink(
            "Actions artifact page", None,
            "Workflow artifacts require a signed-in account and a valid artifact download link.",
        )
    return None


def is_github_archive_download(url: str) -> bool:
    try:
        parsed = urlsplit(url)
    except ValueError:
        return False
    return (
        (parsed.hostname or "").lower() == "api.github.com"
        and "/repos/" in parsed.path
        and ("/zipball" in parsed.path or "/tarball" in parsed.path)
    )
