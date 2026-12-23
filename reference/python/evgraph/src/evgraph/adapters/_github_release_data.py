"""Reads what GitHub recorded about one release into plain dataclasses.

A read that is incomplete raises GitHubError; nothing here returns part of the data.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from typing import Any
from urllib.parse import quote

from evgraph.adapters._github_client import GitHubError

MAX_COMMITS = 1000

# A version that starts the tag or follows a separator ("api@1.4.0", "log4j-2.1"), else the first number ("go1.21").
_VERSION = re.compile(r"^(|.*?[^A-Za-z0-9])[vV]?(\d+(?:\.\d+)*)(.*)$", re.DOTALL)
_ANY_NUMBER = re.compile(r"^(.*?)[vV]?(\d+(?:\.\d+)*)(.*)$", re.DOTALL)


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    commit_sha: str
    published_at: datetime | None  # None only for a --since tag that has no release
    prerelease: bool
    url: str


@dataclass(frozen=True)
class CommitInfo:
    sha: str
    tree_sha: str
    subject: str


@dataclass(frozen=True)
class CommitRange:
    release: ReleaseInfo
    previous: ReleaseInfo | None
    status: str  # GitHub's compare status, or "first" with no previous release
    commits: tuple[CommitInfo, ...]
    same_content: dict[str, str]  # new sha -> the old sha it matches


def parse_github_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def _version_key(tag: str) -> tuple[str, tuple] | None:
    """(prefix, sort key), or None when the tag holds no number."""
    match = _VERSION.match(tag) or _ANY_NUMBER.match(tag)
    if match is None:
        return None
    prefix, numbers, suffix = match.groups()
    parts = [int(n) for n in numbers.split(".")]
    while len(parts) > 1 and parts[-1] == 0:
        parts.pop()
    # Digits inside a suffix compare as numbers, so rc10 follows rc9.
    pieces = tuple((1, int(p), "") if p.isdigit() else (0, 0, p) for p in re.findall(r"[0-9]+|[^0-9]+", suffix))
    return prefix, (tuple(parts), not suffix, pieces)


def choose_previous(target: ReleaseInfo, releases: list[ReleaseInfo]) -> ReleaseInfo | None:
    """The release to compare with: the highest lower version, or for other tags the one published before."""
    others = [r for r in releases if r.tag != target.tag and (target.prerelease or not r.prerelease)]
    earlier = [r for r in others if r.published_at <= target.published_at]
    wanted = _version_key(target.tag)
    if wanted is None:
        return max(earlier, key=lambda r: r.published_at, default=None)
    prefix, version = wanted
    # A backport published after the target cannot have come before it.
    for candidates in (earlier, others):
        lower = []
        for candidate in candidates:
            key = _version_key(candidate.tag)
            if key is not None and key[0] == prefix and key[1] < version:
                lower.append((key[1], candidate))
        if lower:
            return max(lower, key=lambda pair: pair[0])[1]
    return None


def _release_info(repo: str, data: dict) -> ReleaseInfo:
    tag = data["tag_name"]
    return ReleaseInfo(
        tag=tag,
        commit_sha="",
        published_at=parse_github_time(data["published_at"]),
        prerelease=bool(data["prerelease"]),
        url=f"https://github.com/{repo}/releases/tag/{quote(tag)}",
    )


def _read_release(client: Any, repo: str, tag: str | None) -> ReleaseInfo:
    path = "latest" if tag is None else f"tags/{quote(tag)}"
    try:
        data = client.get(f"/repos/{repo}/releases/{path}")
    except GitHubError as exc:
        if exc.status != 404:
            raise
        if tag is None:
            message = f"{repo} has no published release. Pre-releases need their tag: evgraph release TAG."
        else:
            message = f"{repo} has no published release named {tag}. Check the tag on the repository's releases page."
        raise GitHubError(message, status=404) from exc
    if data["draft"] or data["published_at"] is None:
        raise GitHubError(f"{data['tag_name']} is a draft. Publish the release first.")
    return _release_info(repo, data)


def _resolve_tag(client: Any, repo: str, tag: str) -> str:
    """The commit a tag names. Read by full ref, because a branch can have the same name."""
    try:
        target = client.get(f"/repos/{repo}/git/ref/tags/{quote(tag)}")["object"]
        for _ in range(5):
            if target["type"] != "tag":
                break
            target = client.get(f"/repos/{repo}/git/tags/{target['sha']}")["object"]
    except GitHubError as exc:
        if exc.status != 404:
            raise
        raise GitHubError(f"{repo} has no git tag named {tag}. Check the tag name.", status=404) from exc
    if target["type"] != "commit":
        raise GitHubError(f"the tag {tag} does not point to a commit. Choose another tag.")
    return target["sha"]


def _find_previous(client: Any, repo: str, target: ReleaseInfo, since: str | None) -> ReleaseInfo | None:
    if since is None:
        published = [
            _release_info(repo, data)
            for data in client.get_all(f"/repos/{repo}/releases")
            if not data["draft"] and data["published_at"] is not None
        ]
        previous = choose_previous(target, published)
    elif since == target.tag:
        raise GitHubError(f"--since names the same release, {since}. Choose an earlier tag.")
    else:
        try:
            previous = _read_release(client, repo, since)
        except GitHubError as exc:
            if exc.status != 404:
                raise
            url = f"https://github.com/{repo}/tree/{quote(since)}"
            previous = ReleaseInfo(tag=since, commit_sha="", published_at=None, prerelease=False, url=url)
    if previous is None:
        return None
    return replace(previous, commit_sha=_resolve_tag(client, repo, previous.tag))


def _commit_info(data: dict) -> CommitInfo:
    lines = data["commit"]["message"].lstrip().splitlines()
    return CommitInfo(sha=data["sha"], tree_sha=data["commit"]["tree"]["sha"], subject=lines[0] if lines else "")


def _check_size(count: int, where: str) -> None:
    if count > MAX_COMMITS:
        raise GitHubError(
            f"{where} holds {count} commits, more than the limit of {MAX_COMMITS}. "
            "Choose a closer starting point with --since TAG."
        )


def _all_received(commits: list, stated: int, where: str) -> tuple[CommitInfo, ...]:
    if len(commits) != stated:
        raise GitHubError(f"GitHub sent {len(commits)} of {stated} commits for {where}. Run the command again.")
    return tuple(_commit_info(c) for c in commits)


def _compare(client: Any, repo: str, base: ReleaseInfo, head: ReleaseInfo) -> tuple[str, tuple[CommitInfo, ...]]:
    path = f"/repos/{repo}/compare/{base.commit_sha}...{head.commit_sha}"
    where = f"{base.tag}...{head.tag}"
    try:
        summary = client.get(path, {"per_page": 1})
    except GitHubError as exc:
        if exc.status != 404:
            raise
        raise GitHubError(
            f"GitHub cannot compare {base.tag} with {head.tag}; they may share no history. "
            "Choose another starting point with --since TAG.",
            status=404,
        ) from exc
    total = summary["total_commits"]
    _check_size(total, where)
    commits = client.get_all(path, key="commits") if total else []
    return summary["status"], _all_received(commits, total, where)


def _whole_history(client: Any, repo: str, release: ReleaseInfo) -> tuple[CommitInfo, ...]:
    owner, name = repo.split("/")
    data = client.graphql(
        "query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { "
        f'c0: object(oid: "{release.commit_sha}") {{ ... on Commit {{ history {{ totalCount }} }} }} }} }}',
        {"owner": owner, "name": name},
    )
    total = data["repository"]["c0"]["history"]["totalCount"]
    _check_size(total, f"the history of {release.tag}")
    commits = client.get_all(f"/repos/{repo}/commits", {"sha": release.commit_sha})
    return _all_received(commits, total, release.tag)[::-1]


def _match_content(new: tuple[CommitInfo, ...], old: tuple[CommitInfo, ...]) -> dict[str, str]:
    """Pairs commits with the same file tree and first message line, each at most once, in order."""
    waiting: dict[tuple[str, str], list[str]] = defaultdict(list)
    for commit in reversed(old):
        waiting[commit.tree_sha, commit.subject].append(commit.sha)
    matches = {}
    for commit in new:
        candidates = waiting.get((commit.tree_sha, commit.subject))
        if candidates:
            matches[commit.sha] = candidates.pop()
    return matches


def fetch_range(client: Any, repo: str, tag: str | None, since: str | None) -> CommitRange:
    """The release, the one it is compared with, and the commits between them, oldest first."""
    release = _read_release(client, repo, tag)
    release = replace(release, commit_sha=_resolve_tag(client, repo, release.tag))
    previous = _find_previous(client, repo, release, since)
    if previous is None:
        return CommitRange(release, None, "first", _whole_history(client, repo, release), {})
    status, commits = _compare(client, repo, previous, release)
    same_content = {}
    if status == "diverged":
        same_content = _match_content(commits, _compare(client, repo, release, previous)[1])
    return CommitRange(release, previous, status, commits, same_content)
