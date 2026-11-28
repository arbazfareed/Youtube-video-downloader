"""Offline classification of GitHub URLs for the Smart Downloader.

This module only recognizes URL shapes. It does not fetch repositories or infer
private access; network-backed download resolution belongs to the download flow.
"""
from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import unquote, urlsplit


@dataclass(frozen=True)
class GitHubLink:
    kind: str
    owner: str
    repository: str
    ref: str = ""
    path: str = ""
    download_url: str = ""
    choices: tuple[str, ...] = ()


def classify_github_url(url: str) -> GitHubLink | None:
    """Return a scenario for supported github.com/raw.githubusercontent.com URLs."""
    try:
        parsed = urlsplit((url or "").strip())
    except ValueError:
        return None
    host = (parsed.hostname or "").lower().rstrip(".")
    parts = [unquote(part) for part in parsed.path.split("/") if part]
    if host == "raw.githubusercontent.com":
        if len(parts) < 4:
            return None
        owner, repo, ref = parts[:3]
        path = "/".join(parts[3:])
        return GitHubLink("raw_file", owner, repo, ref, path, (url or "").strip())
    if host not in {"github.com", "www.github.com"} or len(parts) < 2:
        return None
    owner, repo = parts[0], parts[1]
    if owner.lower() in {"features", "topics", "collections", "sponsors", "orgs", "settings"}:
        return None
    repo = repo.removesuffix(".git")
    tail = parts[2:]
    if not tail:
        return GitHubLink(
            "repository", owner, repo,
            choices=("Download repository ZIP", "Choose a branch", "Browse releases"),
        )
    if tail[0] == "tree" and len(tail) >= 2:
        ref = tail[1]
        path = "/".join(tail[2:])
        return GitHubLink(
            "folder" if path else "branch", owner, repo, ref, path,
            choices=("Download folder" if path else "Download branch ZIP",),
        )
    if tail[0] == "blob" and len(tail) >= 3:
        return GitHubLink("file", owner, repo, tail[1], "/".join(tail[2:]),
                          choices=("Download file",))
    if tail[0] == "releases":
        if len(tail) >= 2 and tail[1] == "download" and len(tail) >= 4:
            return GitHubLink("release_asset", owner, repo, tail[2],
                              "/".join(tail[3:]), (url or "").strip())
        if len(tail) >= 2 and tail[1] == "tag" and len(tail) >= 3:
            return GitHubLink("release", owner, repo, tail[2],
                              choices=("Download release assets",))
        return GitHubLink("releases", owner, repo,
                          choices=("Choose a release and asset",))
    if tail[0] == "archive":
        return GitHubLink("repository_archive", owner, repo,
                          path="/".join(tail[1:]), download_url=(url or "").strip())
    return GitHubLink("repository_page", owner, repo,
                      choices=("Download repository ZIP", "Choose a branch", "Browse releases"))
