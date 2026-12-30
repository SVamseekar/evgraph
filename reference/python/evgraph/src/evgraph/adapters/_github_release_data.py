"""Reads what GitHub recorded about one release into plain dataclasses.

A read that is incomplete raises GitHubError, so nothing here returns part of the data.
An optional read that GitHub refuses is no error: its OptionalRead result says so.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import quote

from evgraph.adapters._github_client import GitHubError, GitHubRefused, required_read_message
from evgraph.adapters._records import tag_signature_kind

if TYPE_CHECKING:
    from evgraph.adapters._github_comparisons import Comparisons
    from evgraph.adapters._github_files import FilesRead, TextChange
    from evgraph.adapters._github_records import SettingsRead, VulnerabilitiesRead
    from evgraph.adapters._github_tools import ToolsRead
    from evgraph.adapters._package_sites import SiteClient

MAX_COMMITS = 1000

# A version that starts the tag or follows a separator ("api@1.4.0", "log4j-2.1"), else the first number ("go1.21").
_VERSION = re.compile(r"^(|.*?[^A-Za-z0-9])[vV]?(\d+(?:\.\d+)*)(.*)$", re.DOTALL)
_ANY_NUMBER = re.compile(r"^(.*?)[vV]?(\d+(?:\.\d+)*)(.*)$", re.DOTALL)
# "1.0.post1" and "9.2p1" come after the plain version; any other suffix, such as "rc1", comes before it.
_AFTER_PLAIN = re.compile(r"[._+-]?(?:post|patch|hotfix|sp|rev|r|p)[._-]?[0-9]", re.IGNORECASE)


@dataclass(frozen=True)
class ReleaseInfo:
    tag: str
    commit_sha: str
    published_at: datetime | None  # None only for a --since tag that has no release
    prerelease: bool
    id: int | None = None
    immutable: bool | None = None  # True means that GitHub lets nobody replace its files; None: not said
    tag_signature: str | None = None  # see tag_signature_kind; None for a tag that is not annotated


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
    release_tags: tuple[str, ...] | None = None  # of every published release; None: not read


def parse_github_time(value: str) -> datetime:
    moment = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if moment.tzinfo is None:  # it would be read in the time zone of this machine
        raise ValueError("expected a time with its zone")
    try:
        return moment.astimezone(timezone.utc)
    except OverflowError as exc:  # before the year 1 or after 9999
        raise ValueError("expected a time that the calendar has") from exc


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
    rank = 0 if not suffix else 1 if _AFTER_PLAIN.match(suffix) else -1
    return prefix, (tuple(parts), rank, pieces)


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


def _bool_or_none(value: Any) -> bool | None:
    return value if isinstance(value, bool) else None


def _release_info(data: dict) -> ReleaseInfo:
    return ReleaseInfo(
        tag=data["tag_name"],
        commit_sha="",
        published_at=parse_github_time(data["published_at"]),
        prerelease=bool(data["prerelease"]),
        id=data.get("id"),
        immutable=_bool_or_none(data.get("immutable")),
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
    return _release_info(data)


def _resolve_tag(client: Any, repo: str, tag: str) -> tuple[str, str | None]:
    """The commit a tag names, and what GitHub's check of its signature shows, if it is annotated.

    Read by full ref, because a branch can have the same name.
    """
    signature = None
    try:
        target = client.get(f"/repos/{repo}/git/ref/tags/{quote(tag)}")["object"]
        for step in range(5):
            if target["type"] != "tag":
                break
            annotated = client.get(f"/repos/{repo}/git/tags/{target['sha']}")
            if step == 0:  # a tag can name another tag, whose signature is not that of this one
                signature = tag_signature_kind(annotated.get("verification"))
            target = annotated["object"]
    except GitHubError as exc:
        if exc.status != 404:
            raise
        raise GitHubError(f"{repo} has no git tag named {tag}. Check the tag name.", status=404) from exc
    if target["type"] != "commit":
        raise GitHubError(f"the tag {tag} does not point to a commit. Choose another tag.")
    return target["sha"], signature


def published_releases(client: Any, repo: str) -> list[ReleaseInfo]:
    return [
        _release_info(data)
        for data in client.get_all(f"/repos/{repo}/releases")
        if not data["draft"] and data["published_at"] is not None
    ]


def _find_previous(
    client: Any, repo: str, target: ReleaseInfo, since: str | None
) -> tuple[ReleaseInfo | None, tuple[str, ...] | None]:
    """The release to compare with, and the tags of all published releases if they had to be read."""
    tags = None
    if since is None:
        published = published_releases(client, repo)
        tags = tuple(each.tag for each in published)
        previous = choose_previous(target, published)
    elif since == target.tag:
        raise GitHubError(f"--since names the same release, {since}. Choose an earlier tag.")
    else:
        try:
            previous = _read_release(client, repo, since)
        except GitHubError as exc:
            if exc.status != 404:
                raise
            previous = ReleaseInfo(tag=since, commit_sha="", published_at=None, prerelease=False)
    if previous is None:
        return None, tags
    return replace(previous, commit_sha=_resolve_tag(client, repo, previous.tag)[0]), tags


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
    commit_sha, signature = _resolve_tag(client, repo, release.tag)
    release = replace(release, commit_sha=commit_sha, tag_signature=signature)
    previous, tags = _find_previous(client, repo, release, since)
    if previous is None:
        return CommitRange(release, None, "first", _whole_history(client, repo, release), {}, tags)
    status, commits = _compare(client, repo, previous, release)
    same_content = {}
    if status == "diverged":
        same_content = _match_content(commits, _compare(client, repo, release, previous)[1])
    return CommitRange(release, previous, status, commits, same_content, tags)


# --- Pull requests, reviews and checks ---

COMMITS_PER_QUERY = 50
PULLS_PER_QUERY = 20
MAX_CHECK_SUITES = 1000
MAX_LISTED_PULL_COMMITS = 250
_LATER_START = "Choose a later starting point with --since TAG."
_NO_FRAMEWORK = "It holds the last change to a threat model, which a report with --framework none does not need."
PARALLEL_REQUESTS = 8

_ACTOR = "{ login __typename }"
_PAGE_INFO = "totalCount pageInfo { hasNextPage endCursor }"
_PULLS_OF_COMMIT = "number mergedAt baseRepository { nameWithOwner }"
_REVIEWS = (
    f"fullDatabaseId state submittedAt authorCanPushToRepository author {_ACTOR} commit {{ oid }}"
)
_AUTHORS = "user { login }"
_COMMIT = f"oid parents {{ totalCount }} author {{ {_AUTHORS} }} authors(first: 20) {{ {_PAGE_INFO} nodes {{ {_AUTHORS} }} }}"
_COMMITS = f"commit {{ {_COMMIT} }}"
_PULL = (
    f"number author {_ACTOR} mergedAt mergedBy {_ACTOR} baseRefOid headRefOid "
    f"reviews(first: 100) {{ {_PAGE_INFO} nodes {{ {_REVIEWS} }} }} "
    f"commits(first: 100) {{ {_PAGE_INFO} nodes {{ {_COMMITS} }} }}"
)


@dataclass(frozen=True)
class ReviewInfo:
    id: str
    reviewer: str | None
    is_bot: bool
    can_push: bool
    state: str
    submitted_at: datetime
    commit_sha: str | None


@dataclass(frozen=True)
class CheckInfo:
    id: str
    group: str  # the check suite id, or "status" for older commit statuses
    name: str
    conclusion: str | None
    started_at: datetime | None  # tells a re-run from a second job with the same name
    completed_at: datetime | None


@dataclass(frozen=True)
class PullInfo:
    number: int
    author: str | None
    author_is_bot: bool
    merged_at: datetime
    merged_by: str | None
    head_sha: str
    commit_authors: tuple[str, ...]  # of commits that are not merges
    merge_authors: tuple[str, ...]  # of merge commits only, as the "Update branch" button makes
    has_unknown_author: bool
    reviews: tuple[ReviewInfo, ...]
    checks: tuple[CheckInfo, ...]


@dataclass(frozen=True)
class OptionalRead:
    """A read that a report can do without: GitHub's answer, or that this token was not shown it."""

    allowed: bool
    answer: Any = None
    missing_permission: str | None = None  # named only when GitHub says that the token lacks it


def read_optional(read: Callable[[], Any], permission: str | None) -> OptionalRead:
    """A refusal or a 404 is a result. Any other error goes on, because it says nothing about access.

    `permission` is the one that the read needs, or None if no permission of the token would help.
    """
    try:
        return OptionalRead(True, read())
    except GitHubRefused as exc:
        return OptionalRead(False, missing_permission=permission if exc.lacks_permission else None)
    except GitHubError as exc:
        if exc.status != 404:
            raise
        return OptionalRead(False)


@dataclass(frozen=True)
class ReleaseSnapshot:
    repo: str
    range: CommitRange
    pulls: tuple[PullInfo, ...]
    pull_for_commit: dict[str, int]
    release_checks: tuple[CheckInfo, ...]
    files: FilesRead | None = None  # None means that evgraph did not ask
    settings: SettingsRead | None = None  # the same
    vulnerabilities: VulnerabilitiesRead | None = None  # the same
    comparisons: Comparisons | None = None  # the same
    tools: ToolsRead | None = None  # the same
    design_changes: tuple[TextChange, ...] = ()  # the last change to each threat model that was looked at
    # What is known of those commits only because they changed a threat model. The release did not bring it.
    design_pulls: tuple[PullInfo, ...] = ()
    design_pull_for_commit: dict[str, int] = field(default_factory=dict)


def _on_commit(sha: str, fields: str) -> str:
    return f'object(oid: "{sha}") {{ ... on Commit {{ {fields} }} }}'


def _on_pull(number: int, fields: str) -> str:
    return f"pullRequest(number: {number}) {{ {fields} }}"


def _query(
    client: Any,
    repo: str,
    selections: list[str],
    after: str | None = None,
    listed: str = "commit or pull request",
    missing_ok: bool = False,
) -> list[dict | None]:
    """The answer to each selection, in order. `listed` is what an error message calls them.

    None is an answer only with `missing_ok`.
    """
    owner, name = repo.split("/")
    fields = " ".join(f"q{i}: {selection}" for i, selection in enumerate(selections))
    declared = "$owner: String!, $name: String!" + (", $after: String" if after else "")
    variables = {"owner": owner, "name": name, **({"after": after} if after else {})}
    data = client.graphql(
        f"query({declared}) {{ repository(owner: $owner, name: $name) {{ {fields} }} }}", variables
    )["repository"]
    answers = [data[f"q{i}"] for i in range(len(selections))]
    if not missing_ok and any(answer is None for answer in answers):
        raise GitHubError(f"GitHub could not find a {listed} it listed for {repo}. Run the command again.")
    return answers


def _all_nodes(client: Any, repo: str, connection: dict, field: str, nodes: str, on: Any) -> list[dict]:
    """Every node of a GraphQL connection whose first page was already read. `on` wraps a field in its owner."""
    found = list(connection["nodes"])
    stated = connection["totalCount"]
    info = connection["pageInfo"]
    while info["hasNextPage"]:
        selection = on(f"{field}(first: 100, after: $after) {{ {_PAGE_INFO} nodes {{ {nodes} }} }}")
        following = _query(client, repo, [selection], after=info["endCursor"])[0][field]
        found.extend(following["nodes"])
        info = following["pageInfo"]
    if len(found) != stated:
        raise GitHubError(f"GitHub sent {len(found)} of {stated} {field}. Run the command again.")
    return found


def _batches(items: list, size: int) -> list[list]:
    return [items[i : i + size] for i in range(0, len(items), size)]


def _pulls_for_commits(client: Any, repo: str, shas: list[str], published_at: datetime) -> dict[str, int]:
    found = {}
    for batch in _batches(shas, COMMITS_PER_QUERY):
        first = f"associatedPullRequests(first: 10) {{ {_PAGE_INFO} nodes {{ {_PULLS_OF_COMMIT} }} }}"
        answers = _query(client, repo, [_on_commit(sha, first) for sha in batch])
        for sha, answer in zip(batch, answers):
            pulls = _all_nodes(
                client,
                repo,
                answer["associatedPullRequests"],
                "associatedPullRequests",
                _PULLS_OF_COMMIT,
                lambda fields, sha=sha: _on_commit(sha, fields),
            )
            merged = [
                (parse_github_time(p["mergedAt"]), p["number"])
                for p in pulls
                if p["mergedAt"] is not None
                and p["baseRepository"] is not None
                and p["baseRepository"]["nameWithOwner"].lower() == repo.lower()
            ]
            in_time = [pair for pair in merged if pair[0] <= published_at]
            if in_time:
                found[sha] = min(in_time)[1]
    return found


def _login(actor: dict | None) -> str | None:
    return None if actor is None else actor["login"]


def _is_bot(actor: dict | None) -> bool:
    return actor is not None and actor["__typename"] == "Bot"


def _review_info(data: dict) -> ReviewInfo:
    return ReviewInfo(
        id=str(data["fullDatabaseId"]),
        reviewer=_login(data["author"]),
        is_bot=_is_bot(data["author"]),
        can_push=bool(data["authorCanPushToRepository"]),
        state=data["state"],
        submitted_at=parse_github_time(data["submittedAt"]),
        commit_sha=None if data["commit"] is None else data["commit"]["oid"],
    )


def _commits_of_large_pull(client: Any, repo: str, data: dict, advice: str) -> list[dict]:
    """GitHub lists at most 250 commits of a pull request, but compares any two points in full.

    `advice` is what an error message says to do if that is not enough.
    """
    path = f"/repos/{repo}/compare/{data['baseRefOid']}...{data['headRefOid']}"
    shas = [commit["sha"] for commit in client.get_all(path, key="commits")]
    stated = data["commits"]["totalCount"]
    if len(shas) != stated:
        raise GitHubError(
            f"pull request #{data['number']} has {stated} commits. GitHub lists only {MAX_LISTED_PULL_COMMITS} "
            f"of them, so its authors cannot be read completely. {advice}"
        )
    batches = _batches(shas, COMMITS_PER_QUERY)
    return [c for batch in batches for c in _query(client, repo, [_on_commit(sha, _COMMIT) for sha in batch])]


def _pull_info(client: Any, repo: str, data: dict, advice: str) -> PullInfo:
    number = data["number"]

    def on_pull(fields: str) -> str:
        return _on_pull(number, fields)

    reviews = _all_nodes(client, repo, data["reviews"], "reviews", _REVIEWS, on_pull)
    if data["commits"]["totalCount"] > MAX_LISTED_PULL_COMMITS:
        commits = _commits_of_large_pull(client, repo, data, advice)
    else:
        nodes = _all_nodes(client, repo, data["commits"], "commits", _COMMITS, on_pull)
        commits = [node["commit"] for node in nodes]
    authors: dict[str, None] = {}  # ordered, without repeats
    mergers: dict[str, None] = {}
    unknown = data["author"] is None
    for commit in commits:
        unknown = unknown or commit["author"] is None or commit["author"]["user"] is None
        everyone = _all_nodes(
            client,
            repo,
            commit["authors"],
            "authors",
            _AUTHORS,
            lambda fields, sha=commit["oid"]: _on_commit(sha, fields),
        )
        made = mergers if commit["parents"]["totalCount"] > 1 else authors
        made.update((a["user"]["login"], None) for a in everyone if a["user"] is not None)
    return PullInfo(
        number=number,
        author=_login(data["author"]),
        author_is_bot=_is_bot(data["author"]),
        merged_at=parse_github_time(data["mergedAt"]),
        merged_by=_login(data["mergedBy"]),
        head_sha=data["headRefOid"],
        commit_authors=tuple(authors),
        merge_authors=tuple(login for login in mergers if login not in authors),
        has_unknown_author=unknown,
        # A review without a time was started but never submitted.
        reviews=tuple(_review_info(r) for r in reviews if r["submittedAt"] is not None),
        checks=(),
    )


def _read_pulls(client: Any, repo: str, numbers: Iterable[int], advice: str = _LATER_START) -> list[PullInfo]:
    """The pull requests by number, without their checks."""
    return [
        _pull_info(client, repo, data, advice)
        for batch in _batches(sorted(set(numbers)), PULLS_PER_QUERY)
        for data in _query(client, repo, [_on_pull(number, _PULL) for number in batch])
    ]


def _status_check(data: dict) -> CheckInfo:
    conclusion = {"success": "success", "failure": "failure", "error": "failure", "pending": None}[data["state"]]
    return CheckInfo(
        id=f"status_{data['id']}",
        group="status",
        name=data["context"],
        conclusion=conclusion,
        started_at=None,
        completed_at=None if conclusion is None else parse_github_time(data["created_at"]),
    )


def _statuses(client: Any, repo: str, sha: str) -> list[CheckInfo]:
    """Commit statuses, without each "pending" that a later record of the same name replaced."""
    kept, seen = [], set()
    newest_first = sorted(client.get_all(f"/repos/{repo}/commits/{sha}/statuses"), key=lambda s: -s["id"])
    for status in newest_first:
        if status["state"] != "pending" or status["context"] not in seen:
            kept.append(_status_check(status))
        seen.add(status["context"])
    return sorted(kept, key=lambda check: int(check.id.rpartition("_")[2]))


def _checks(client: Any, repo: str, sha: str) -> tuple[CheckInfo, ...]:
    # GitHub lists the checks of the newest 1000 suites only, and scheduled jobs can add many to one commit.
    suites = client.get(f"/repos/{repo}/commits/{sha}/check-suites", {"per_page": 1})["total_count"]
    if suites > MAX_CHECK_SUITES:
        raise GitHubError(
            f"commit {sha[:7]} has {suites} check suites and GitHub lists only {MAX_CHECK_SUITES}, "
            "so its checks cannot be read completely."
        )
    # filter=all, because the default hides a failure that was later re-run.
    runs = client.get_all(f"/repos/{repo}/commits/{sha}/check-runs", {"filter": "all"}, key="check_runs")
    checks = [
        CheckInfo(
            id=str(run["id"]),
            group=str(run["check_suite"]["id"]),
            name=run["name"],
            conclusion=run["conclusion"],
            started_at=None if run["started_at"] is None else parse_github_time(run["started_at"]),
            completed_at=None if run["completed_at"] is None else parse_github_time(run["completed_at"]),
        )
        for run in runs
    ]
    return (*checks, *_statuses(client, repo, sha))


def _read_checks(client: Any, repo: str, shas: set[str]) -> dict[str, tuple[CheckInfo, ...]]:
    ordered = sorted(shas)
    pool = ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS)
    try:
        return dict(zip(ordered, pool.map(lambda sha: _checks(client, repo, sha), ordered)))
    finally:
        pool.shutdown(cancel_futures=True)  # after an error, do not send the requests still waiting


def fetch_release(
    client: Any, repo: str, tag: str | None, since: str | None, extended: bool = False,
    sites: SiteClient | None = None,
) -> ReleaseSnapshot:
    """Everything the rules need about one release. `extended` adds the reads a framework report asks about.

    With `sites` these include PyPI and npm.
    """
    private = False  # not known until the repository is read
    try:
        record = client.get(f"/repos/{repo}")
        private = record.get("private") is True
        # GitHub answers to an old or differently cased name; its records carry the real one.
        snapshot = _read_snapshot(client, record["full_name"], tag, since)
        if extended:
            # these modules import this one
            from evgraph.adapters._github_comparisons import read_comparisons
            from evgraph.adapters._github_files import read_files
            from evgraph.adapters._github_records import read_settings, read_vulnerabilities

            snapshot = replace(snapshot, files=read_files(client, snapshot.repo, snapshot.range.release))
            snapshot = _with_design_changes(client, snapshot)
            # The last of these, because GitHub may refuse most of what they read.
            snapshot = replace(snapshot, settings=read_settings(client, snapshot, record["default_branch"]))
            snapshot = replace(snapshot, vulnerabilities=read_vulnerabilities(client, snapshot))
            snapshot = replace(snapshot, comparisons=read_comparisons(client, snapshot, sites))
    except GitHubRefused as exc:
        raise GitHubError(required_read_message(exc, private=private), status=exc.status) from exc
    if not extended:
        return snapshot
    from evgraph.adapters._github_tools import read_tools  # that module imports this one

    # After every required read, so that a missing required permission is reported first.
    return replace(snapshot, tools=read_tools(client, snapshot))


def _with_design_changes(client: Any, snapshot: ReleaseSnapshot) -> ReleaseSnapshot:
    """Adds the last change to each threat model, and the pull request it came through."""
    # that module imports this one
    from evgraph.adapters._github_files import threat_model_changes, without_idle_pulls

    repo, found = snapshot.repo, snapshot.range
    changes = threat_model_changes(client, repo, found.release.commit_sha, snapshot.files, found.same_content)
    # For the commits of the release this is known already.
    known = {commit.sha for commit in found.commits}
    shas = dict.fromkeys(c.commit.sha for c in changes if c.commit is not None and c.commit.sha not in known)
    pull_for_commit = _pulls_for_commits(client, repo, list(shas), found.release.published_at)
    all_pulls = {**snapshot.pull_for_commit, **pull_for_commit}
    previous = None if found.previous is None else found.previous.commit_sha
    changes = without_idle_pulls(
        client, repo, snapshot.files, changes, all_pulls, found.release.commit_sha, previous
    )
    named = {change.commit.sha for change in changes if change.commit is not None}
    pull_for_commit = {sha: number for sha, number in pull_for_commit.items() if sha in named}
    numbers = set(pull_for_commit.values()) - {pull.number for pull in snapshot.pulls}
    return replace(
        snapshot,
        design_changes=changes,
        design_pulls=tuple(_read_pulls(client, repo, numbers, _NO_FRAMEWORK)),
        design_pull_for_commit=pull_for_commit,
    )


def _read_snapshot(client: Any, repo: str, tag: str | None, since: str | None) -> ReleaseSnapshot:
    """The reads that a report cannot do without."""
    found = fetch_range(client, repo, tag, since)
    released = found.release.commit_sha

    to_look_up = [c.sha for c in found.commits if c.sha not in found.same_content]
    pull_for_commit = _pulls_for_commits(client, repo, to_look_up, found.release.published_at)
    pulls = _read_pulls(client, repo, pull_for_commit.values())

    checks = _read_checks(client, repo, {released, *(p.head_sha for p in pulls)})
    return ReleaseSnapshot(
        repo=repo,
        range=found,
        pulls=tuple(replace(p, checks=checks[p.head_sha]) for p in pulls),
        pull_for_commit=pull_for_commit,
        release_checks=checks[released],
    )
