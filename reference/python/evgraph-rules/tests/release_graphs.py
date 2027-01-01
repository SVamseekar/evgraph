"""Builds release graphs of the shape the GitHub release adapter produces."""

from __future__ import annotations

from collections import Counter
from datetime import datetime, timezone
from itertools import count

from evgraph_core import EvidenceEdge, EvidenceGraph, EvidenceLevel, EvidenceNode

NOW = datetime(2026, 2, 1, tzinfo=timezone.utc)
MERGED = "2026-01-05T00:00:00Z"
PUBLISHED = "2026-01-10T00:00:00Z"
BEFORE_MERGE = "2026-01-04T00:00:00Z"
AFTER_MERGE = "2026-01-06T00:00:00Z"
AFTER_RELEASE = "2026-01-11T00:00:00Z"

_ids = count(1)


def node(node_id, node_type, attributes, repo="o/r") -> EvidenceNode:
    return EvidenceNode(
        id=node_id,
        type=node_type,
        observed_at=NOW,
        source={"repo": repo, "url": f"https://github.com/{repo}/{node_id}"},
        evidence_level=EvidenceLevel.STRUCTURAL,
        attributes=attributes,
    )


def review(reviewer="bob", state="APPROVED", at=BEFORE_MERGE, *, on="head", can_push=True, is_bot=False) -> dict:
    return {
        "reviewer": reviewer,
        "is_bot": is_bot,
        "can_push": can_push,
        "state": state,
        "submitted_at": at,
        "commit_sha": on,
    }


def check(name="test", conclusion="success", at=BEFORE_MERGE, *, group="1", started=None) -> dict:
    return {
        "group": group,
        "name": name,
        "conclusion": conclusion,
        "started_at": started or at,
        "completed_at": at,
    }


def pull(number=7, *, reviews=(), checks=(), commits=1, **attributes) -> dict:
    return {"number": number, "reviews": reviews, "checks": checks, "commits": commits, "attributes": attributes}


def compared_policy(says=None, path="SECURITY.md", *, policies=1, repo="o/r", **more) -> dict:
    """The lookup "policy-comparison"."""
    found = {"path": path, "repo": repo} if says else {"path": None, "repo": None}
    return {"result": "looked", "policies": policies, "says": says, **found, **more}


def compared_checksums(*differ, agree=0, files=1, read=1, release_files=22) -> dict:
    """The lookup "checksum-comparison"."""
    return {
        "result": "looked" if read == files else "incomplete",
        "files": files,
        "read": read,
        "agree": agree,
        "differ": list(differ),
        "unknown": 0,
        "release_files": release_files,
        "as_of": "release",
    }


def compared_language(language="Rust", lockfile="Cargo.lock", *examples, agree=0, other=0, missing=0, **more) -> dict:
    """One language of the lookup "sbom-comparison". `other` and `missing` count what `examples` names."""
    return {
        "language": language,
        "lockfile": lockfile,
        "lockfiles": 1,
        "agree": agree,
        "other_version": other,
        "not_locked": missing,
        "no_version": 0,
        "not_compared": 0,
        "examples": list(examples),
        **more,
    }


def unread_language(language="npm", *lockfiles, components=0, no_version=0) -> dict:
    """An entry of "unread_languages" in the lookup "sbom-comparison"."""
    return {
        "language": language, "lockfiles": list(lockfiles), "components": components, "no_version": no_version,
    }


def compared_sbom(
    *languages, files=1, read=1, locked=("Cargo.lock",), unread_lockfiles=(), refused_lockfiles=(),
    unread_languages=(), result=None,
) -> dict:
    """The lookup "sbom-comparison"."""
    return {
        "result": result or ("looked" if read == files else "incomplete"),
        "files": files,
        "read": read,
        "locked": list(locked),
        "unread_lockfiles": list(unread_lockfiles),
        "refused_lockfiles": list(refused_lockfiles),
        "unread_languages": list(unread_languages),
        "languages": list(languages),
        "as_of": "scan",
    }


def owned_files(*reviewers, teams=False, email_addresses=False, author_is_owner=False) -> dict:
    """A group of files with the same owners. `reviewers` are the owners who reviewed the pull request."""
    return {
        "files": 1,
        "teams": teams,
        "email_addresses": email_addresses,
        "author_is_owner": author_is_owner,
        "reviewers": list(reviewers),
    }


def owned_pull(number, *groups, files_shown=True, complete=True) -> dict:
    """One pull request of the lookup "code-owner-comparison"."""
    is_complete = files_shown and complete
    return {"number": number, "files_shown": files_shown, "complete": is_complete, "groups": list(groups)}


def compared_owners(*pulls, path="CODEOWNERS", result="looked") -> dict:
    """The lookup "code-owner-comparison"."""
    return {"result": result, "path": path, "pulls": list(pulls)}


def compared_standard(*tools, standards=1, result="looked") -> dict:
    """The lookup "coding-standard-comparison". `tools` are (tool, path) pairs."""
    return {"result": result, "standards": standards, "tools": [list(pair) for pair in tools]}


def compared_decisions(*, merged=(), not_merged=(), only_record=(), **more) -> dict:
    """The lookup "decision-comparison". The changes are (number, path) pairs."""
    pairs = {"merged": merged, "not_merged": not_merged, "only_record": only_record}
    found = {state: [list(pair) for pair in changes] for state, changes in pairs.items()}
    linked = len({number for changes in pairs.values() for number, _ in changes})
    return {"result": "looked", "records": 1, "linked": linked, "not_shown": 0, **found, **more}


def listed_package(site="PyPI", name="x", version="1.0.0", **more) -> dict:
    """One package of the lookup "package-sites", with provenance from this repository for its files."""
    files = 2 if site == "PyPI" else 1
    commits = [] if site == "PyPI" else ["head"]
    found = {"result": "published", "repositories": ["o/r"], "other_origins": [], "commits": commits,
             "files": files, "asked": files, "with_provenance": files, "all_read": True}
    return {"site": site, "name": name, "version": version, **found, **more}


def package_sites(*packages, files=("pyproject.toml",), unread_files=(), **more) -> dict:
    """The lookup "package-sites"."""
    found = {"files": list(files), "unread_files": list(unread_files), "packages": list(packages)}
    return {"result": "incomplete" if unread_files else "looked", **found, **more}


def release_graph(
    pulls=(),
    commits=(),
    rewritten=(),
    release_checks=(),
    compare_status="ahead",
    previous=True,
    lookups: dict[str, str | dict] | None = None,
    files=(),
    release: dict | None = None,
    advisories=(),
    tool_runs=(),
    scheduled=(),
) -> EvidenceGraph:
    """`pulls` come from pull(); `commits` and `rewritten` are (sha, subject) pairs; `lookups` maps place to a result, or to the
    lookup's attributes. `files` are File attributes; a "repo" among them is the repository that holds the file.
    `release` are more attributes of the target release. `advisories` are Advisory attributes.
    An "id" among the attributes of a release check is that of its job.
    `tool_runs` are ToolRun attributes of the released commit, and `scheduled` those of scheduled runs, with
    "run_started_at" for the start of the run and "started_at" for that of the job."""
    target = "release_v1.1.0"
    nodes = [
        node(
            target,
            "Release",
            {
                "repo": "o/r",
                "tag": "v1.1.0",
                "published_at": PUBLISHED,
                "commit_sha": "head",
                "is_target": True,
                "compare_status": compare_status if previous else "first",
                **(release or {}),
            },
        )
    ]
    edges = []

    def link(source_id, edge_type, target_id):
        edges.append(EvidenceEdge(source_id=source_id, target_id=target_id, type=edge_type, observed_at=NOW))

    def add(source_id, edge_type, node_id, node_type, attributes):
        nodes.append(node(node_id, node_type, attributes))
        link(source_id, edge_type, node_id)
        return node_id

    if previous:
        add(
            target,
            "PRECEDED_BY",
            "release_v1.0.0",
            "Release",
            {
                "repo": "o/r",
                "tag": "v1.0.0",
                "published_at": "2026-01-01T00:00:00Z",
                "commit_sha": "old",
                "is_target": False,
            },
        )
    for sha, subject in commits:
        add(target, "INCLUDES", f"commit_{sha}", "Commit", {"sha": sha, "subject": subject})
    for sha, subject in rewritten:
        new = add(target, "INCLUDES", f"commit_{sha}", "Commit", {"sha": sha, "subject": subject})
        add(new, "SAME_CONTENT_AS", f"commit_old{sha}", "Commit", {"sha": f"old{sha}", "subject": subject})
    for item in pulls:
        number = item["number"]
        pull_id = f"pull_{number}"
        attributes = {
            "number": number,
            "author": "alice",
            "author_is_bot": False,
            "merged_at": MERGED,
            "merged_by": "alice",
            "head_sha": "head",
            "commit_authors": ["alice"],
            "merge_authors": [],
            "has_unknown_author": False,
        }
        nodes.append(node(pull_id, "PullRequest", {**attributes, **item["attributes"]}))
        for i in range(item["commits"]):
            sha = f"p{number}c{i}"
            link(
                add(target, "INCLUDES", f"commit_{sha}", "Commit", {"sha": sha, "subject": "change"}),
                "MERGED_THROUGH",
                pull_id,
            )
        for attributes in item["reviews"]:
            add(pull_id, "REVIEWED_BY", f"review_{next(_ids)}", "Review", attributes)
        for attributes in item["checks"]:
            add(pull_id, "CHECKED_BY", f"check_{next(_ids)}", "Check", attributes)
    for item in release_checks:
        attributes = dict(item)
        add(target, "CHECKED_BY", f"check_{attributes.pop('id', None) or next(_ids)}", "Check", attributes)
    for place, result in (lookups or {}).items():
        attributes = result if isinstance(result, dict) else {"result": result}
        add(target, "LOOKED_AT", f"lookup_{place}", "Lookup", {"place": place, **attributes})
    numbers: Counter[str] = Counter()
    for item in files:
        attributes = dict(item)
        repo = attributes.pop("repo", "o/r")
        numbers[attributes["kind"]] += 1
        node_id = f"file_{attributes['kind']}_{numbers[attributes['kind']]}"
        nodes.append(node(node_id, "File", attributes, repo))
        link(target, "HAS_FILE", node_id)
    for attributes in advisories:
        add(target, "HAS_ADVISORY", f"advisory_{attributes['ghsa_id']}", "Advisory", attributes)
    numbered: Counter[str] = Counter()
    for prefix, edge_type, runs in (
        ("toolrun", "HAS_TOOL_RUN", tool_runs),
        ("scheduledtoolrun", "HAS_SCHEDULED_TOOL_RUN", scheduled),
    ):
        for attributes in runs:
            name = f"{prefix}_{attributes['job_id']}"
            numbered[name] += 1
            add(target, edge_type, f"{name}_{numbered[name]}", "ToolRun", attributes)
    return EvidenceGraph(graph_id="g", created_at=NOW, nodes=tuple(nodes), edges=tuple(edges))
