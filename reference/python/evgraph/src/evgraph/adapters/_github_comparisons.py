"""Reads the records that documents and files are compared with, and compares them.

What GitHub does not show is counted as not read or not shown. A rate limit, a failure of the network or an
unexpected answer raises GitHubError, as in the other reads.
"""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from evgraph.adapters._comparisons import (
    checksums,
    compare_checksums,
    linked_changes,
    private_reporting,
    tools_named,
)
from evgraph.adapters._documents import section_texts, whole_text
from evgraph.adapters._github_client import GitHubError, GitHubNotFound
from evgraph.adapters._github_files import FilesRead, FoundFile, ReleaseFile
from evgraph.adapters._github_release_data import (
    PARALLEL_REQUESTS,
    OptionalRead,
    ReleaseSnapshot,
    _on_pull,
    _query,
    parse_github_time,
    read_optional,
)

MAX_CHECKSUM_FILES = 30
MAX_CHECKSUM_BYTES = 1_000_000
MAX_LINKED = 20

# "result" is that of the lookup in the graph; github_release.py says what it and the other fields mean.


@dataclass(frozen=True)
class PolicyComparison:
    result: str
    policies: int
    says: str | None
    path: str | None
    repo: str | None
    owner_asked: bool  # whether the owner's repository was asked for a policy


@dataclass(frozen=True)
class ChecksumComparison:
    result: str
    files: int
    read: int
    agree: int
    differ: tuple[str, ...]
    unknown: int


@dataclass(frozen=True)
class CodingStandardComparison:
    result: str
    standards: int
    tools: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class DecisionComparison:
    result: str
    records: int
    linked: int
    merged: tuple[tuple[int, str], ...]
    not_merged: tuple[tuple[int, str], ...]
    only_record: tuple[tuple[int, str], ...]
    not_shown: int


@dataclass(frozen=True)
class Comparisons:
    policy: PolicyComparison
    checksums: ChecksumComparison
    coding_standard: CodingStandardComparison
    decisions: DecisionComparison


def read_comparisons(client: Any, snapshot: ReleaseSnapshot) -> Comparisons:
    """Needs the files of the snapshot."""
    return Comparisons(
        policy=_policy(snapshot.repo, snapshot.files),
        checksums=_checksum_files(client, snapshot.repo, snapshot.files),
        coding_standard=_coding_standard(snapshot.files),
        decisions=_decisions(client, snapshot),
    )


def _in_parallel(read: Callable[[Any], Any], items: list) -> list:
    pool = ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS)
    try:
        return list(pool.map(read, items))
    finally:
        pool.shutdown(cancel_futures=True)  # after an error, do not send the requests still waiting


def _documents(files: FilesRead, kind: str) -> tuple[list[FoundFile], bool]:
    """The documents of a kind that were read, and whether there is one that was not."""
    of_kind = [file for file in files.found if file.kind == kind]
    return [file for file in of_kind if file.text is not None], any(file.state == "not-opened" for file in of_kind)


def _own_text(file: FoundFile, with_code: bool = True) -> str:
    """The text of the document: the whole file, or the sections below the headings that name it."""
    if file.heading is None:
        return whole_text(file.path, file.text, with_code)
    return "\n\n".join(section_texts(file.path, file.text, file.kind, with_code))


def _policy(repo: str, files: FilesRead) -> PolicyComparison:
    read, has_unread = _documents(files, "security-policy")
    first: dict[str | None, FoundFile] = {}
    for file in read:
        text = _own_text(file, with_code=False)  # an example is not what the policy asks for
        first.setdefault(private_reporting(text, repo, of_owner=file.source == "owner"), file)
    says = next((each for each in ("named", "unclear", "elsewhere") if each in first), None)
    path = of_repo = None
    if says is not None:
        path = first[says].path
        of_repo = f"{repo.split('/')[0]}/.github" if first[says].source == "owner" else repo
    return PolicyComparison(
        result="did-not-look" if has_unread and says != "named" else "looked",
        policies=len(read),
        says=says,
        path=path,
        repo=of_repo,
        owner_asked=files.owner_policy is not None,
    )


def _checksum_text(client: Any, repo: str, file: ReleaseFile) -> str | None:
    """The text of a checksum file. None if GitHub refused it, or if it is no text or not the file that was listed."""
    content = read_optional(lambda: client.release_file(repo, file.id, file.size), None).answer
    if content is None:
        return None
    if len(content) < file.size:
        raise GitHubError(
            f"GitHub sent {len(content)} of {file.size} bytes of a checksum file. Run the command again."
        )
    try:
        return content.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _checksum_files(client: Any, repo: str, files: FilesRead) -> ChecksumComparison:
    names = {file.path for file in files.found if file.kind == "checksum-file"}
    listed = [file for file in files.release_files if file.name in names]
    wanted = [file for file in listed if 0 < file.size <= MAX_CHECKSUM_BYTES][:MAX_CHECKSUM_FILES]
    digests = {file.name: file.digest for file in files.release_files}
    agree: set[str] = set()
    differ: set[str] = set()
    read = unknown = 0
    for file, text in zip(wanted, _in_parallel(lambda file: _checksum_text(client, repo, file), wanted)):
        stated = None if text is None else checksums(file.name, text)
        if stated is None:
            continue
        compared = compare_checksums(file.name, stated, digests)
        read += 1
        agree.update(compared.agree)
        differ.update(compared.differ)
        unknown += compared.unknown
    return ChecksumComparison(
        result="looked" if read == len(listed) else "incomplete",
        files=len(listed),
        read=read,
        agree=len(agree - differ),
        differ=tuple(sorted(differ)),
        unknown=unknown,
    )


def _coding_standard(files: FilesRead) -> CodingStandardComparison:
    read, has_unread = _documents(files, "secure-coding-standard")
    tools = tuple((tool, file.path) for file in read for tool in tools_named(_own_text(file)))
    return CodingStandardComparison(
        result="did-not-look" if has_unread and not tools else "looked", standards=len(read), tools=tools
    )


def _linked_pull(client: Any, repo: str, number: int) -> OptionalRead:
    """What GitHub shows of a linked number. The answer is None for an issue or a number that does not exist.

    Each has a query of its own, because GitHub answers a query with one unknown number with an error.
    """
    fields = "mergedAt files(first: 100) { totalCount nodes { path } }"
    try:
        return read_optional(lambda: _query(client, repo, [_on_pull(number, fields)], missing_ok=True)[0], None)
    except GitHubNotFound:
        return OptionalRead(True, None)


def _change_state(pull: dict, records: set[str], published_at: datetime) -> str:
    """"merged", "not-merged", "only-record" or "not-shown"."""
    if pull["mergedAt"] is None or parse_github_time(pull["mergedAt"]) > published_at:
        return "not-merged"
    changed = pull["files"] or {"totalCount": 0, "nodes": []}
    paths = {node["path"] for node in changed["nodes"]}
    if paths - records:
        return "merged"
    return "only-record" if paths and len(changed["nodes"]) == changed["totalCount"] else "not-shown"


def _decisions(client: Any, snapshot: ReleaseSnapshot) -> DecisionComparison:
    read, has_unread = _documents(snapshot.files, "security-decision-record")
    linked: dict[int, list[str]] = {}
    for file in read:  # a link often stands under another heading than the one that names the record
        for number in linked_changes(whole_text(file.path, file.text), snapshot.repo):
            linked.setdefault(number, []).append(file.path)
    records = {file.path for file in read}
    numbers = list(linked)[:MAX_LINKED]
    found: dict[str, list[tuple[int, str]]] = {"merged": [], "not-merged": [], "only-record": []}
    not_shown = 0
    for number, pull in zip(numbers, _in_parallel(lambda n: _linked_pull(client, snapshot.repo, n), numbers)):
        if pull.allowed and pull.answer is None:
            continue
        state = "not-shown"
        if pull.allowed:
            state = _change_state(pull.answer, records, snapshot.range.release.published_at)
        if state == "not-shown":
            not_shown += 1
        else:
            found[state] += [(number, path) for path in linked[number]]
    return DecisionComparison(
        result="did-not-look" if has_unread else "incomplete" if len(linked) > MAX_LINKED else "looked",
        records=len(read),
        linked=len(linked),
        merged=tuple(found["merged"]),
        not_merged=tuple(found["not-merged"]),
        only_record=tuple(found["only-record"]),
        not_shown=not_shown,
    )
