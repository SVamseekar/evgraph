"""Reads the settings of a repository, the signatures and attestations of a release, and the records about
vulnerabilities and dependency updates, from GitHub.

GitHub may refuse any of these reads but the signatures, the files of a pull request and the list of
releases. A refusal is a result here. Every other failure raises GitHubError, as in the other reads.

Open Dependabot alerts are not asked for. Of the handled ones only numbers and dates leave this module. An
error of that read holds nothing that GitHub wrote and no address that it sent; see _alerts_error.
"""

from __future__ import annotations

import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from http.client import HTTPException
from typing import Any
from urllib.parse import quote

from evgraph.adapters._github_client import GitHubError, GitHubRefused
from evgraph.adapters._github_release_data import (
    _PAGE_INFO,
    COMMITS_PER_QUERY,
    PARALLEL_REQUESTS,
    PULLS_PER_QUERY,
    OptionalRead,
    ReleaseSnapshot,
    _all_nodes,
    _batches,
    _login,
    _on_commit,
    _on_pull,
    _query,
    parse_github_time,
    published_releases,
    read_optional,
)
from evgraph.adapters._records import (
    BranchRules,
    attestation_type,
    branch_rules,
    busiest_branch,
    comparable,
    database_says,
    fixed_versions,
    handled,
    package_names,
    signature_kind,
    tag_versions,
    update_kinds,
    updater,
)

MAX_ATTESTED_FILES = 100
_BRANCHES_PER_QUERY = 50  # pull requests of which only the branch is asked for
_PACKAGES_PER_READ = 50
_ADVISORY_ID = re.compile(r"GHSA(?:-[0-9A-Za-z]{4}){3}")

_UPDATE_RULE = (
    "requiredApprovingReviewCount requiresCodeOwnerReviews allowsForcePushes allowsDeletions "
    "requiredStatusCheckContexts"
)
_SIGNATURE = "signature { isValid state wasSignedByGitHub signer { login } }"  # never its email


@dataclass(frozen=True)
class AttestationsRead:
    files: int  # of the release
    asked: int  # files for which GitHub gave an answer
    refused: int  # files for which GitHub refused one
    listed: int  # files with at least one attestation
    types: tuple[tuple[str, int], ...]  # type -> number of files; a file can count for several
    missing_permission: str | None = None


@dataclass(frozen=True)
class SettingsRead:
    branch: str
    rules: BranchRules
    tag_rules: tuple[str, ...] | None  # None: could not tell
    tag_rules_shown: bool  # False if GitHub refused what is needed to tell
    signatures: tuple[tuple[str, str | None], ...]  # kind and login for each commit of the range
    environments: OptionalRead  # (name, types of its protection rules or None if not said) for each
    private_reporting: OptionalRead  # whether it is switched on
    attestations: AttestationsRead


def _checked(value: Any, kind: type) -> Any:
    """The value, if it has the type that GitHub documents. Anything else is an unexpected answer."""
    if not isinstance(value, kind):
        raise TypeError(f"expected {kind.__name__}")
    return value


def read_settings(client: Any, snapshot: ReleaseSnapshot, default_branch: str) -> SettingsRead:
    """`default_branch` is judged if the release has no pull requests, and wins a tie."""
    repo = snapshot.repo
    base = f"/repos/{repo}"
    pool = ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS)
    try:
        branch = busiest_branch(_base_branches(client, snapshot, pool), default_branch)
        quoted = quote(branch, safe="")
        shas = [commit.sha for commit in snapshot.range.commits]
        signatures = [
            pool.submit(_signatures, client, repo, batch) for batch in _batches(shas, COMMITS_PER_QUERY)
        ]
        active = pool.submit(read_optional, lambda: client.get_all(f"{base}/rules/branches/{quoted}"), None)
        classic = pool.submit(read_optional, lambda: _classic_enabled(client, repo, branch), None)
        rulesets = pool.submit(
            read_optional,
            lambda: client.get_all(f"{base}/rulesets", {"targets": "tag", "includes_parents": "true"}),
            None,
        )
        refs = pool.submit(read_optional, lambda: _rules_of_refs(client, snapshot, branch), None)
        environments = pool.submit(read_optional, lambda: _environments(client, repo), "actions: read")
        reporting = pool.submit(
            read_optional,
            lambda: _checked(client.get(f"{base}/private-vulnerability-reporting")["enabled"], bool),
            None,
        )

        signed = tuple(each for batch in signatures for each in batch.result())
        update_rule, tag_types = refs.result().answer or (None, None)
        tag_rulesets = rulesets.result().answer
        rules = branch_rules(active.result().answer, classic.result().answer, update_rule)
        # What GraphQL shows counts. That nothing applies is known only if there is no ruleset for tags.
        tag_rules = tag_types or (() if tag_rulesets == [] else None)
        environments_read, reporting_read = environments.result(), reporting.result()
        # These can be 400 requests, so they start only when nothing before them failed.
        attestations = _attestations(client, snapshot, pool)
        return SettingsRead(
            branch=branch,
            rules=rules,
            tag_rules=tag_rules,
            tag_rules_shown=tag_rules is not None or (tag_types is not None and tag_rulesets is not None),
            signatures=signed,
            environments=environments_read,
            private_reporting=reporting_read,
            attestations=attestations,
        )
    finally:
        pool.shutdown(cancel_futures=True)  # after an error, do not send the requests still waiting


def _base_branches(client: Any, snapshot: ReleaseSnapshot, pool: ThreadPoolExecutor) -> list[str]:
    """The branch that each pull request of the release was merged into."""

    def read(numbers: list[int]) -> list[dict]:
        return _query(client, snapshot.repo, [_on_pull(number, "number baseRefName") for number in numbers])

    batches = _batches([pull.number for pull in snapshot.pulls], _BRANCHES_PER_QUERY)
    return [pull["baseRefName"] for answers in pool.map(read, batches) for pull in answers]


def _signatures(client: Any, repo: str, shas: list[str]) -> list[tuple[str, str | None]]:
    answers = _query(client, repo, [_on_commit(sha, _SIGNATURE) for sha in shas])
    signatures = [answer["signature"] for answer in answers]
    return [(signature_kind(each), None if each is None else _login(each["signer"])) for each in signatures]


def _classic_enabled(client: Any, repo: str, branch: str) -> bool | None:
    """Whether classic protection is on. None if GitHub answered with another branch, as after a renaming."""
    answer = client.get(f"/repos/{repo}/branches/{quote(branch, safe='')}")
    enabled = _checked(answer["protection"]["enabled"], bool)
    return enabled if answer["name"] == branch else None


def _rules_of_refs(client: Any, snapshot: ReleaseSnapshot, branch: str) -> tuple[dict | None, tuple[str, ...] | None]:
    """The classic rule of the branch, and the types of the rules that apply to the tag. None: not shown."""
    repo = snapshot.repo

    def on_ref(name: str, fields: str) -> str:
        return f"ref(qualifiedName: {json.dumps(name)}) {{ {fields} }}"

    def on_tag(fields: str) -> str:
        return on_ref(f"refs/tags/{snapshot.range.release.tag}", fields)

    selections = [
        on_ref(f"refs/heads/{branch}", f"refUpdateRule {{ {_UPDATE_RULE} }}"),
        on_tag(f"rules(first: 100) {{ {_PAGE_INFO} nodes {{ type }} }}"),
    ]
    head, tag = _query(client, repo, selections, missing_ok=True)
    rules = None if tag is None else tag["rules"]
    types = None
    if rules is not None:
        nodes = _all_nodes(client, repo, rules, "rules", "type", on_tag)
        types = tuple(sorted({_checked(node["type"], str) for node in nodes}))
    return None if head is None else head["refUpdateRule"], types


def _environments(client: Any, repo: str) -> tuple[tuple[str, tuple[str, ...] | None], ...]:
    def types(environment: dict) -> tuple[str, ...] | None:
        if "protection_rules" not in environment:  # by GitHub's own description they can be missing
            return None
        rules = _checked(environment["protection_rules"], list)
        return tuple(sorted({_checked(rule["type"], str) for rule in rules}))

    return tuple(
        (_checked(each["name"], str), types(each))
        for each in client.get_all(f"/repos/{repo}/environments", key="environments")
    )


def _attestations(client: Any, snapshot: ReleaseSnapshot, pool: ThreadPoolExecutor) -> AttestationsRead:
    digests = [file.digest for file in snapshot.files.release_files if file.digest is not None]

    def read(digest: str) -> OptionalRead:
        path = f"/repos/{snapshot.repo}/attestations/{quote(digest, safe=':')}"
        return read_optional(lambda: _attested_types(client, path), "attestations: read")

    reads = list(pool.map(read, digests[:MAX_ATTESTED_FILES]))
    found = [each.answer for each in reads if each.answer is not None]
    return AttestationsRead(
        files=len(snapshot.files.release_files),
        # A 404 can also hide the attestations from this token. After an answer for another file it does not.
        asked=sum(each.allowed for each in reads) if found else 0,
        refused=sum(not each.allowed for each in reads),
        listed=sum(1 for types in found if types),
        types=tuple(sorted(Counter(name for types in found for name in types).items())),
        missing_permission=next((each.missing_permission for each in reads if each.missing_permission), None),
    )


def _listed_attestations(client: Any, path: str, predicate: str | None = None) -> list[dict] | None:
    """None for a 404."""
    params = None if predicate is None else {"predicate_type": predicate}
    try:
        return client.get_all(path, params, key="attestations")
    except GitHubError as exc:
        if exc.status != 404:
            raise
        return None


def _attested_types(client: Any, path: str) -> frozenset[str] | None:
    """The types of the attestations of one file, or None if GitHub answered 404."""
    listed = _listed_attestations(client, path)
    if listed is None:
        return None
    readable = Counter(attestation_type(each) for each in listed)
    unknown = readable.pop(None, 0)
    types = set(readable)
    if not unknown:
        return frozenset(types)
    # GitHub often leaves the content out. Then only its filter tells the type.
    for predicate in ("provenance", "sbom", "release"):
        if predicate == "release" and unknown <= 0:
            break
        # After an answer for this file, a 404 means that it has none of this type.
        filtered = [attestation_type(each) for each in _listed_attestations(client, path, predicate) or ()]
        # Without those whose type was read above, which the filter lists again.
        found = sum(1 for kind in filtered if kind in (None, predicate)) - readable[predicate]
        if found > 0:
            types.add(predicate)
            unknown -= found
    if unknown > 0:
        types.add("other")
    return frozenset(types)


# --- Vulnerabilities and dependency updates ---


@dataclass(frozen=True)
class AdvisoryInfo:
    ghsa_id: str
    severity: str | None
    published_at: datetime
    fixed_versions: tuple[str, ...]
    released: tuple[str, ...]  # tags of the releases whose version is one of these
    database: str  # see database_says, or "not-allowed"


@dataclass(frozen=True)
class AlertsRead:
    """How many Dependabot alerts were handled, and when. Nothing else of an alert is kept."""

    allowed: bool
    fixed: int = 0
    dismissed: int = 0
    last: datetime | None = None  # when the last one was fixed or dismissed; None also if GitHub left out a date
    last_fixed: datetime | None = None  # the same for the fixed ones
    missing_permission: str | None = None


@dataclass(frozen=True)
class UpdateInfo:
    """A pull request of the release by an update bot."""

    number: int
    bot: str
    kinds: tuple[str, ...]  # see update_kinds
    incomplete: bool  # not all of its files were seen


@dataclass(frozen=True)
class VulnerabilitiesRead:
    advisories: tuple[AdvisoryInfo, ...] | None  # None: refused
    alerts: AlertsRead
    updates: tuple[UpdateInfo, ...]


def read_vulnerabilities(client: Any, snapshot: ReleaseSnapshot) -> VulnerabilitiesRead:
    repo = snapshot.repo
    bots = {pull.number: updater(pull.author, pull.author_is_bot) for pull in snapshot.pulls}
    updates = [(number, bot) for number, bot in bots.items() if bot is not None]
    pool = ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS)
    try:
        files = [pool.submit(_updates, client, repo, batch) for batch in _batches(updates, PULLS_PER_QUERY)]
        published = pool.submit(read_optional, lambda: _published_advisories(client, repo), None)
        alerts = pool.submit(
            read_optional, lambda: _handled_alerts(client, repo), "vulnerability-alerts: read"
        )
        updated = tuple(each for batch in files for each in batch.result())  # first, because it is required
        advisories, alerts_read = published.result().answer, alerts.result()
    finally:
        pool.shutdown(cancel_futures=True)  # after an error, do not send the requests still waiting
    return VulnerabilitiesRead(
        advisories=None if advisories is None else _compared(client, snapshot, advisories),
        alerts=alerts_read.answer or AlertsRead(False, missing_permission=alerts_read.missing_permission),
        updates=updated,
    )


def _updates(client: Any, repo: str, pulls: list[tuple[int, str]]) -> list[UpdateInfo]:
    """One update can change thousands of files, so only the first 100 are read."""
    fields = "files(first: 100) { pageInfo { hasNextPage } nodes { path } }"
    answers = _query(client, repo, [_on_pull(number, fields) for number, _ in pulls])
    found = []
    for (number, bot), answer in zip(pulls, answers):
        files = answer["files"]
        paths = [] if files is None else [_checked(node["path"], str) for node in files["nodes"]]
        incomplete = files is None or _checked(files["pageInfo"]["hasNextPage"], bool)
        found.append(UpdateInfo(number, bot, tuple(sorted(update_kinds(paths))), incomplete))
    return found


def _published_advisories(client: Any, repo: str) -> list[dict]:
    advisories = client.get_all(f"/repos/{repo}/security-advisories", {"state": "published"})
    if any(advisory["state"] != "published" for advisory in advisories):
        raise ValueError("GitHub sent advisories that were not asked for")
    if not all(_ADVISORY_ID.fullmatch(advisory["ghsa_id"]) for advisory in advisories):
        raise ValueError("GitHub sent an advisory with an id of another form")
    # A list that changes while its pages are read can repeat one.
    return list({advisory["ghsa_id"]: advisory for advisory in advisories}.values())


def _compared(client: Any, snapshot: ReleaseSnapshot, advisories: list[dict]) -> tuple[AdvisoryInfo, ...]:
    """The advisories beside the published releases and GitHub's reviewed database."""
    if not advisories:
        return ()
    target, tags = snapshot.range.release.tag, snapshot.range.release_tags
    if tags is None:
        tags = tuple(release.tag for release in published_releases(client, snapshot.repo))
    released = tag_versions((target, *tags))  # the scanned release wins where several have one version
    names = sorted(set().union(*(package_names(advisory) for advisory in advisories)))
    entries = read_optional(lambda: _database_entries(client, names), None).answer

    def compared(advisory: dict) -> AdvisoryInfo:
        ghsa_id, severity = advisory["ghsa_id"], advisory["severity"]
        says = database_says(advisory, None if entries is None else entries.get(ghsa_id))
        if entries is None and package_names(advisory):
            says = "not-allowed"
        fixed = fixed_versions(advisory)
        numbers = dict.fromkeys(comparable(version) for version in fixed)  # ordered, without repeats
        return AdvisoryInfo(
            ghsa_id=ghsa_id,
            severity=None if severity is None else _checked(severity, str),
            published_at=parse_github_time(advisory["published_at"]),
            fixed_versions=fixed,
            released=tuple(released[number] for number in numbers if number in released),
            database=says,
        )

    return tuple(compared(advisory) for advisory in advisories)


def _database_entries(client: Any, names: list[str]) -> dict[str, dict]:
    """The records of GitHub's reviewed database for these packages, by id. Without names nothing is asked."""
    return {
        entry["ghsa_id"]: entry
        for batch in _batches(names, _PACKAGES_PER_READ)
        for entry in client.get_all("/advisories", {"affects": ",".join(batch)})
    }


def _handled_alerts(client: Any, repo: str) -> AlertsRead:
    """The handled alerts as numbers and dates. Every error but a refusal is a new one, without cause or context."""
    path = f"/repos/{repo}/dependabot/alerts"
    try:
        return _count_alerts(client, path)
    except GitHubRefused:
        raise  # it holds GitHub's words, but read_optional keeps nothing of it
    except GitHubError as exc:
        failure: Exception = _alerts_error(exc, path)
    except Exception:  # whatever it is, it can hold a value from an alert
        failure = ValueError("GitHub sent alerts that were not asked for, or not in the documented form")
    raise failure  # here and not above, where Python would add the first error as its context


def _alerts_error(exc: GitHubError, path: str) -> GitHubError:
    """The same failure without GitHub's words, and with the path that evgraph asked for.

    GitHub's message, or the address of a page or redirect, could name an alert. The messages kept as they are
    hold only fixed words, numbers and what this computer said about the network.
    """
    status, cause = exc.status, exc.__cause__
    if status in (401, 403, 429) or (status is None and isinstance(cause, OSError)):
        message = str(exc)
    elif status is not None:
        message = f"GitHub answered {status} for {path}. Run the command again later."
    elif isinstance(cause, HTTPException):  # its text can be a line of the answer, or an address
        message = "could not reach GitHub. Check the network and run the command again."
    else:
        message = f"GitHub sent an unexpected answer for {path}. Run the command again later."
    return GitHubError(message, status=status)


def _count_alerts(client: Any, path: str) -> AlertsRead:
    alerts = client.get_all(path, {"state": "fixed,dismissed"})
    counts = handled(alerts)  # before anything else is read from them

    def dates(state: str) -> list[datetime | None]:
        found = [alert[f"{state}_at"] for alert in alerts if alert["state"] == state]
        return [None if date is None else parse_github_time(date) for date in found]

    def latest(found: list[datetime | None]) -> datetime | None:
        return None if None in found else max(found, default=None)

    fixed, dismissed = dates("fixed"), dates("dismissed")
    return AlertsRead(True, **counts, last=latest(fixed + dismissed), last_fixed=latest(fixed))
