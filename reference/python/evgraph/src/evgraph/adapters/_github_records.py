"""Reads the settings of a repository, and the signatures and attestations of a release, from GitHub.

GitHub may refuse any of these reads but the signatures, which belong to the commits. A refusal is a
result here. Every other failure raises GitHubError, as in the other reads.
"""

from __future__ import annotations

import json
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

from evgraph.adapters._github_client import GitHubError
from evgraph.adapters._github_release_data import (
    _PAGE_INFO,
    COMMITS_PER_QUERY,
    PARALLEL_REQUESTS,
    OptionalRead,
    ReleaseSnapshot,
    _all_nodes,
    _batches,
    _login,
    _on_commit,
    _on_pull,
    _query,
    read_optional,
)
from evgraph.adapters._records import BranchRules, attestation_type, branch_rules, busiest_branch, signature_kind

MAX_ATTESTED_FILES = 100
_BRANCHES_PER_QUERY = 50  # pull requests of which only the branch is asked for

_UPDATE_RULE = "requiredApprovingReviewCount requiresCodeOwnerReviews allowsForcePushes allowsDeletions"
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
    digests = [digest for _, digest in snapshot.files.digests if digest is not None]

    def read(digest: str) -> OptionalRead:
        path = f"/repos/{snapshot.repo}/attestations/{quote(digest, safe=':')}"
        return read_optional(lambda: _attested_types(client, path), "attestations: read")

    reads = list(pool.map(read, digests[:MAX_ATTESTED_FILES]))
    found = [each.answer for each in reads if each.answer is not None]
    return AttestationsRead(
        files=len(snapshot.files.digests),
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
