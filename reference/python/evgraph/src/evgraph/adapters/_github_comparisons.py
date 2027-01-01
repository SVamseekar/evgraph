"""Reads the records that documents and files are compared with, and compares them.

What GitHub does not show is counted as not read or not shown. A rate limit, a failure of the network or an
unexpected answer raises GitHubError, as in the other reads. A failure of PyPI or npm raises PackageSiteError.
"""

from __future__ import annotations

import base64
import posixpath
from collections import Counter
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from evgraph.adapters._code_owners import owner_lines, owners_by_path
from evgraph.adapters._comparisons import (
    checksums,
    compare_checksums,
    linked_changes,
    private_reporting,
    tools_named,
)
from evgraph.adapters._documents import section_texts, whole_text
from evgraph.adapters._github_client import GitHubError, GitHubNotFound
from evgraph.adapters._github_files import FilesRead, FoundFile, Lockfile, ReleaseFile, package_texts
from evgraph.adapters._github_release_data import (
    PARALLEL_REQUESTS,
    PULLS_PER_QUERY,
    OptionalRead,
    PullInfo,
    ReleaseSnapshot,
    _batches,
    _on_pull,
    _query,
    parse_github_time,
    read_optional,
)
from evgraph.adapters._package_sites import PACKAGE_FILES, SiteAnswer, SiteClient, ask_site, package_of
from evgraph.adapters._sbom import (
    LOCKFILE_KINDS,
    Locked,
    Sbom,
    SbomCompared,
    compare_sbom,
    lockfile_kind,
    read_lockfile,
    read_sbom,
)

MAX_CHECKSUM_FILES = 30
MAX_CHECKSUM_BYTES = 1_000_000
MAX_SBOM_FILES = 20
MAX_SBOM_BYTES = 10_000_000
MAX_ALL_SBOM_BYTES = 40_000_000
MAX_LOCKFILE_BYTES = 10_000_000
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
class UnreadLanguage:
    """A language of the SBOM files with a lockfile that evgraph can read by its kind, but did not read."""

    kind: str  # package type
    lockfiles: tuple[str, ...]  # those that were not read
    components: int  # with an exact version, and without the project itself
    no_version: int


@dataclass(frozen=True)
class SbomComparison:
    result: str
    files: int
    read: int
    locked: dict[str, str]  # package type to the path of the lockfile that was read for it
    unread_lockfiles: tuple[str, ...]
    refused_lockfiles: tuple[str, ...]  # those of them that GitHub did not show
    unread_languages: tuple[UnreadLanguage, ...]
    lockfiles: dict[str, int]  # how many the repository has for each package type
    compared: tuple[SbomCompared, ...]


@dataclass(frozen=True)
class OwnedFiles:
    """The files of a pull request that have the same owners. Only owners who reviewed it are named."""

    files: int
    teams: bool  # whether a team is among the owners
    email_addresses: bool  # the same
    author_is_owner: bool
    reviewers: tuple[str, ...]


@dataclass(frozen=True)
class OwnedPull:
    number: int
    files_shown: bool
    complete: bool  # whether evgraph compared every file
    groups: tuple[OwnedFiles, ...]


@dataclass(frozen=True)
class CodeOwnerComparison:
    result: str
    path: str | None
    pulls: tuple[OwnedPull, ...]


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
class PackageSiteComparison:
    result: str
    files: tuple[str, ...]
    unread_files: tuple[str, ...]
    packages: tuple[SiteAnswer, ...]


@dataclass(frozen=True)
class Comparisons:
    policy: PolicyComparison
    checksums: ChecksumComparison
    sboms: SbomComparison
    code_owners: CodeOwnerComparison
    coding_standard: CodingStandardComparison
    decisions: DecisionComparison
    package_sites: PackageSiteComparison


def read_comparisons(client: Any, snapshot: ReleaseSnapshot, sites: SiteClient | None = None) -> Comparisons:
    """Needs the files of the snapshot. Without `sites`, PyPI and npm are not asked."""
    return Comparisons(
        policy=_policy(snapshot.repo, snapshot.files),
        checksums=_checksum_files(client, snapshot.repo, snapshot.files),
        sboms=_sbom_files(client, snapshot.repo, snapshot.files),
        code_owners=_code_owners(client, snapshot),
        coding_standard=_coding_standard(snapshot.files),
        decisions=_decisions(client, snapshot),
        package_sites=_package_sites(client, snapshot, sites),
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


def _release_text(client: Any, repo: str, file: ReleaseFile, what: str) -> str | None:
    """The text of a file of the release. None if GitHub refused it, or it is no text or not the file that was listed.

    `what` names the file in an error.
    """
    content = read_optional(lambda: client.release_file(repo, file.id, file.size), None).answer
    if content is None:
        return None
    if len(content) < file.size:
        raise GitHubError(
            f"GitHub sent {len(content)} of {file.size} bytes of {what}. Run the command again."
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

    def read_text(file: ReleaseFile) -> str | None:
        return _release_text(client, repo, file, "a checksum file")

    agree: set[str] = set()
    differ: set[str] = set()
    read = unknown = 0
    for file, text in zip(wanted, _in_parallel(read_text, wanted)):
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


def _wanted_sboms(listed: list[ReleaseFile]) -> list[ReleaseFile]:
    """The SBOM files that evgraph reads, in the order of the list. It never reads XML."""
    wanted: list[ReleaseFile] = []
    room = MAX_ALL_SBOM_BYTES
    for file in listed:
        fits = 0 < file.size <= min(MAX_SBOM_BYTES, room)
        if fits and len(wanted) < MAX_SBOM_FILES and not file.name.lower().endswith(".xml"):
            wanted.append(file)
            room -= file.size
    return wanted


def _read_locked(client: Any, repo: str, file: Lockfile) -> OptionalRead:
    """What a lockfile in the top folder says, as Locked. The answer is None if evgraph cannot read the file."""
    if file.path not in LOCKFILE_KINDS or file.is_link or file.size is None or file.size > MAX_LOCKFILE_BYTES:
        return OptionalRead(True, None)
    # Not by GraphQL, which cuts a text above 512 kB.
    found = read_optional(lambda: client.get(f"/repos/{repo}/git/blobs/{file.blob}"), None)
    if not found.allowed:
        return found
    blob = found.answer
    content = base64.b64decode(blob["content"])
    if blob["encoding"] != "base64" or len(content) != blob["size"]:
        raise ValueError("the content of a file did not come whole")
    try:
        return OptionalRead(True, read_lockfile(file.path, content.decode("utf-8")))
    except UnicodeDecodeError:
        return OptionalRead(True, None)


def _lockfile_counts(files: FilesRead) -> dict[str, int]:
    kinds = [lockfile_kind(posixpath.basename(file.path)) for file in files.lockfiles]
    return dict(Counter(kind for kind in kinds if kind is not None))


def _unread_languages(
    sbom: Sbom, locked: dict[str, Locked], compared: list[SbomCompared], unread: list[str]
) -> tuple[UnreadLanguage, ...]:
    """The languages of the SBOM that have one of these lockfiles, also if another lockfile was compared."""
    of_kind: dict[str, list[str]] = {}
    for path in unread:
        if path in LOCKFILE_KINDS:
            of_kind.setdefault(LOCKFILE_KINDS[path], []).append(path)
    # Against a lockfile without entries, every component is one that it does not have.
    nothing = Locked({}, frozenset())
    rest = compare_sbom(sbom, {kind: nothing for kind in of_kind if kind not in locked})
    by_kind = {each.kind: each for each in (*compared, *rest)}
    return tuple(
        UnreadLanguage(
            kind,
            tuple(paths),
            components=found.agree + len(found.other_version) + len(found.not_locked) + found.not_compared,
            no_version=found.no_version,
        )
        for kind, paths in of_kind.items()
        if (found := by_kind.get(kind)) is not None
    )


def _sbom_files(client: Any, repo: str, files: FilesRead) -> SbomComparison:
    names = {file.path for file in files.found if file.kind == "sbom-file"}
    listed = [file for file in files.release_files if file.name in names]
    wanted = _wanted_sboms(listed)
    top = [file for file in files.lockfiles if "/" not in file.path]
    if any(file.path == "go.mod" for file in top):  # go.sum adds nothing to it
        top = [file for file in top if file.path != "go.sum"]

    # Nothing is asked for that has nothing to be compared with.
    found = _in_parallel(lambda file: _read_locked(client, repo, file), top if wanted else [])
    locked: dict[str, Locked] = {}
    paths: dict[str, str] = {}
    for file, lock in zip(top, found):
        if lock.answer is not None and LOCKFILE_KINDS[file.path] not in locked:
            locked[LOCKFILE_KINDS[file.path]], paths[LOCKFILE_KINDS[file.path]] = lock.answer, file.path
    read_paths = {file.path for file, lock in zip(top, found) if lock.answer is not None}
    unread = [file.path for file in top if file.path not in read_paths]

    def read(file: ReleaseFile) -> Sbom | None:
        text = _release_text(client, repo, file, "an SBOM file")
        return None if text is None else read_sbom(text)

    sboms = [sbom for sbom in _in_parallel(read, wanted if locked else []) if sbom is not None]
    parts: dict[str, set[tuple[str, str | None]]] = {}
    for sbom in sboms:
        for kind, of_kind in sbom.parts.items():
            parts.setdefault(kind, set()).update(of_kind)
    together = Sbom(parts, frozenset().union(*(sbom.own for sbom in sboms)))
    compared = compare_sbom(together, locked)
    if listed and not wanted:
        result = "did-not-look"
    else:
        result = "looked" if len(sboms) == len(listed) else "incomplete"
    return SbomComparison(
        result=result,
        files=len(listed),
        read=len(sboms),
        locked=paths,
        unread_lockfiles=tuple(unread),
        refused_lockfiles=tuple(file.path for file, lock in zip(top, found) if not lock.allowed),
        unread_languages=_unread_languages(together, locked, compared, unread),
        lockfiles=_lockfile_counts(files),
        compared=tuple(compared),
    )


def _files_of_pulls(client: Any, repo: str, pulls: list[PullInfo]) -> list[tuple[list[str], bool] | None]:
    """For each pull request the first 100 files, and whether these are all. None if GitHub did not show them."""

    def read(batch: list[PullInfo]) -> list[dict | None]:
        fields = "files(first: 100) { totalCount nodes { path } }"
        selections = [_on_pull(pull.number, fields) for pull in batch]
        found = read_optional(lambda: _query(client, repo, selections), None)
        return [answer["files"] for answer in found.answer] if found.allowed else [None] * len(batch)

    lists = [files for batch in _in_parallel(read, _batches(pulls, PULLS_PER_QUERY)) for files in batch]
    return [
        ([node["path"] for node in files["nodes"]], len(files["nodes"]) == files["totalCount"])
        if files is not None and files["nodes"]  # a merged change has files
        else None
        for files in lists
    ]


def _owned_pull(pull: PullInfo, files: tuple[list[str], bool] | None, owners: dict[str, tuple[str, ...]]) -> OwnedPull:
    """`owners` holds the owners of each path that was compared."""
    if files is None:
        return OwnedPull(pull.number, files_shown=False, complete=False, groups=())
    paths, is_whole = files
    author = None if pull.author is None else f"@{pull.author.lower()}"
    reviewers = dict.fromkeys(review.reviewer for review in pull.reviews if review.reviewer is not None)
    counts = Counter(owners[path] for path in paths if owners.get(path))
    return OwnedPull(
        pull.number,
        files_shown=True,
        complete=is_whole and all(path in owners for path in paths),
        groups=tuple(
            OwnedFiles(
                files=count,
                teams=any("/" in owner for owner in named if owner.startswith("@")),
                email_addresses=any(not owner.startswith("@") for owner in named),
                author_is_owner=author in named,
                reviewers=tuple(login for login in reviewers if f"@{login.lower()}" in named),
            )
            for named, count in counts.items()
        ),
    )


def _code_owners(client: Any, snapshot: ReleaseSnapshot) -> CodeOwnerComparison:
    file = next((file for file in snapshot.files.found if file.kind == "code-owners"), None)
    if file is None or file.state == "empty":
        return CodeOwnerComparison("looked", None if file is None else file.path, ())
    lines = None if file.text is None else owner_lines(file.text)
    if lines is None:
        return CodeOwnerComparison("did-not-look", file.path, ())
    # Which approvals count is for the rule to say.
    approved = [pull for pull in snapshot.pulls if any(review.state == "APPROVED" for review in pull.reviews)]
    files = _files_of_pulls(client, snapshot.repo, approved)
    owners = owners_by_path(lines, (path for each in files if each is not None for path in each[0]))
    pulls = tuple(_owned_pull(pull, each, owners) for pull, each in zip(approved, files))
    return CodeOwnerComparison(
        "looked" if all(pull.complete for pull in pulls) else "incomplete", file.path, pulls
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


def _package_sites(client: Any, snapshot: ReleaseSnapshot, sites: SiteClient | None) -> PackageSiteComparison:
    if sites is None:
        return PackageSiteComparison("did-not-look", (), (), ())
    unread, packages = [], []
    for path, text in package_texts(client, snapshot.repo, snapshot.files).items():
        try:
            if text is None:
                raise ValueError("the file did not come")
            package = package_of(path, text, snapshot.range.release.tag)
        except ValueError:
            unread.append(path)
            continue
        if package is not None:
            packages.append(ask_site(sites, path, *package))
    files = tuple(file.path for file in snapshot.files.package_files)
    all_seen = snapshot.files.complete or len(files) == len(PACKAGE_FILES)
    result = "looked" if all_seen and not unread else "incomplete"
    return PackageSiteComparison(result, files, tuple(unread), tuple(packages))
