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


@dataclass(frozen=True)
class GitHubScenario:
    """Detailed, offline scenario metadata for GitHub URLs."""
    kind: str
    owner: str
    repository: str
    ref: str = ""
    path: str = ""
    download_url: str = ""
    choices: tuple[str, ...] = ()


def classify_github_url(url: str) -> GitHubScenario | None:
    """Classify a GitHub URL for an appropriate download choice.

    This is deliberately offline; private access and signed artifact resolution
    must be handled by the download flow rather than guessed here.
    """
    try:
        parsed = urlsplit((url or "").strip())
    except ValueError:
        return None
    if parsed.scheme not in {"http", "https"} or parsed.username or parsed.password:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    parts = [unquote(part) for part in parsed.path.split("/") if part]
    if host == "raw.githubusercontent.com":
        if len(parts) < 4:
            return None
        owner, repo, ref = parts[:3]
        path = "/".join(parts[3:])
        if not owner or not repo or not ref or not path:
            return None
        return GitHubScenario("raw_file", owner, repo, ref, path,
                             (url or "").strip())
    if host not in {"github.com", "www.github.com"} or len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1].removesuffix(".git")
    if not owner or not repo or owner.lower() in {
        "features", "topics", "collections", "sponsors", "orgs", "settings"
    }:
        return None
    tail = parts[2:]
    if not tail:
        return GitHubScenario(
            "repository", owner, repo,
            choices=("Download repository ZIP", "Choose a branch", "Browse releases"),
        )
    if tail[0] == "tree" and len(tail) >= 2:
        ref, path = tail[1], "/".join(tail[2:])
        return GitHubScenario(
            "folder" if path else "branch", owner, repo, ref, path,
            choices=("Download folder" if path else "Download branch ZIP",),
        )
    if tail[0] == "blob" and len(tail) >= 3:
        return GitHubScenario("file", owner, repo, tail[1], "/".join(tail[2:]),
                             choices=("Download file",))
    if tail[0] == "releases":
        if len(tail) >= 4 and tail[1] == "download":
            return GitHubScenario("release_asset", owner, repo, tail[2],
                                 "/".join(tail[3:]), (url or "").strip())
        if len(tail) >= 3 and tail[1] == "tag":
            return GitHubScenario("release", owner, repo, tail[2],
                                 choices=("Download release assets",))
        return GitHubScenario("releases", owner, repo,
                             choices=("Choose a release and asset",))
    if tail[0] == "archive":
        return GitHubScenario("repository_archive", owner, repo,
                             path="/".join(tail[1:]), download_url=(url or "").strip())
    return GitHubScenario(
        "repository_page", owner, repo,
        choices=("Download repository ZIP", "Choose a branch", "Browse releases"),
    )
