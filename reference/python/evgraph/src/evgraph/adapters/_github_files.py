"""Reads the files at a release tag, the files attached to the release, and the owner's security policy.

Only listed files are asked for, never a guessed path. What was not read is counted or named,
so that nothing is called absent because evgraph did not open it.
"""

from __future__ import annotations

import posixpath
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from typing import Any

from evgraph.adapters._documents import (
    Match,
    is_searched,
    match_document,
    match_elsewhere,
    match_unread,
    wants_text,
)
from evgraph.adapters._github_client import GitHubError
from evgraph.adapters._github_release_data import PARALLEL_REQUESTS, ReleaseInfo, _query, read_optional
from evgraph.adapters._project_files import (
    BUILD_FILES,
    C_ENDINGS,
    LOCKFILES,
    OWNER_FILES,
    VERSION_FILES,
    compiler_options,
    count_owners,
    exact_versions,
    release_file_kind,
)

MAX_DOCUMENTS = 2000
MAX_TEXT_BYTES = 512_000  # GitHub cuts a longer text
TEXTS_PER_QUERY = 50
BYTES_PER_QUERY = 1_000_000

# Only in these is a heading looked for. Other files are known by their name alone.
_HEADING_ENDINGS = (".md", ".markdown", ".rst")
_SYMBOLIC_LINK = "120000"
_SUBMODULE = "160000"
_POLICY = "security-policy"
_POLICY_FOLDERS = (".github", "", "docs")  # GitHub uses the first of these


@dataclass(frozen=True)
class FoundFile:
    kind: str
    path: str
    state: str  # found, empty, template, not-opened or elsewhere
    source: str  # repository, release or owner
    heading: str | None = None
    details: tuple[str, ...] = ()
    hosts: tuple[str, ...] = ()
    blob: str | None = None


@dataclass(frozen=True)
class FilesRead:
    complete: bool  # False if GitHub sent only part of the listing
    has_c_files: bool
    unread_documents: int  # files with headings that are too large, cut, too many, not text or behind a link
    unread_places: tuple[str, ...]  # submodules and links in searched places whose files evgraph did not see
    found: tuple[FoundFile, ...]
    release_file_count: int
    owner_policy: str | None  # looked or not-allowed; None if it was not needed


def _is_link(entry: dict) -> bool:
    return entry["mode"] == _SYMBOLIC_LINK


def _fits(entry: dict) -> bool:
    size = entry.get("size")
    return size is not None and size <= MAX_TEXT_BYTES


def _listing(client: Any, repo: str, commit: str) -> tuple[bool, list[dict]]:
    """Whether the listing is complete, and its entries in path order."""
    answer = client.get(f"/repos/{repo}/git/trees/{commit}", {"recursive": 1})
    return answer["truncated"] is False, sorted(answer["tree"], key=lambda entry: entry["path"])


def _text_batches(sizes: dict[str, int]) -> list[list[str]]:
    batches: list[list[str]] = []
    room = 0
    for blob, size in sizes.items():
        if not batches or len(batches[-1]) == TEXTS_PER_QUERY or size > room:
            batches.append([])
            room = BYTES_PER_QUERY
        batches[-1].append(blob)
        room -= size
    return batches


def _read_texts(client: Any, repo: str, entries: Iterable[dict]) -> dict[str, str]:
    """Path -> text, without the files that are too large, not text, or that GitHub cut."""
    readable = [entry for entry in entries if _fits(entry)]

    def read(batch: list[str]) -> list[dict]:
        selections = [f'object(oid: "{blob}") {{ ... on Blob {{ text isTruncated }} }}' for blob in batch]
        return _query(client, repo, selections, listed="file")

    batches = _text_batches({entry["sha"]: entry["size"] for entry in readable})
    texts: dict[str, str] = {}
    pool = ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS)
    try:
        for batch, answers in zip(batches, pool.map(read, batches)):
            for blob, answer in zip(batch, answers):
                if answer["isTruncated"] is False and answer["text"] is not None:
                    texts[blob] = answer["text"]
    finally:
        pool.shutdown(cancel_futures=True)  # after an error, do not send the requests still waiting
    return {entry["path"]: texts[entry["sha"]] for entry in readable if entry["sha"] in texts}


def _has_headings(path: str) -> bool:
    return is_searched(path) and path.lower().endswith(_HEADING_ENDINGS)


def _is_place(folder: str) -> bool:
    """Whether documents directly in this folder are searched."""
    return is_searched(f"{folder}/x")


def _target(link: str, text: str | None) -> str | None:
    """The path a symbolic link leads to, or None if it leaves the repository or did not come."""
    if not text or text.startswith("/"):
        return None
    path = posixpath.normpath(posixpath.join(posixpath.dirname(link), text))
    return None if path.split("/")[0] == ".." else path


def _behind_links(
    targets: dict[str, str | None], files: set[str], folders: set[str], read: set[str]
) -> tuple[set[str], list[str]]:
    """The documents and the places that evgraph did not see because only a link leads to them.

    `targets` holds the links in searched places, `read` the documents whose headings were read.
    """
    documents, places = set(), []
    for link, target in targets.items():
        if target in folders:
            if _is_place(link) and not _is_place(target):
                places.append(link)
        elif _has_headings(link):
            if target not in read:
                documents.add(target or link)
        elif target not in files and _is_place(link) and not posixpath.splitext(link)[1]:
            places.append(link)  # it may lead to a folder
    return documents, places


def _document(match: Match, source: str, blob: str) -> FoundFile:
    return FoundFile(match.kind, match.path, match.state, source, match.heading, hosts=match.hosts, blob=blob)


def _documents(entry: dict, text: str | None, repo: str) -> list[FoundFile]:
    path = entry["path"]
    if not is_searched(path):
        matches = match_elsewhere(path)
    elif text is None:
        matches = match_unread(path)
    else:
        matches = match_document(path, text, repo)
    return [_document(match, "repository", entry["sha"]) for match in matches]


def _project_kind(path: str, owner_file: str | None) -> str | None:
    name = posixpath.basename(path)
    if path == owner_file:
        return "code-owners"
    if name in VERSION_FILES:
        return "version-file"
    if name in BUILD_FILES:
        return "build-file"
    return "lockfile" if name in LOCKFILES else None


def _project_file(entry: dict, kind: str, text: str | None) -> FoundFile | None:
    """An owner, version, build or lock file. None for a version file that names no exact version."""
    path = entry["path"]
    details: tuple[str, ...] = ()
    if kind != "code-owners" and "/" in path:
        state = "elsewhere"
    elif kind == "lockfile":  # known by its name alone
        state = "not-opened" if _is_link(entry) else "found"
    elif text is None:
        state = "not-opened"
    elif kind == "code-owners":
        count = count_owners(text)
        state, details = ("found" if count else "empty"), (str(count),)
    elif kind == "build-file":
        details = compiler_options(path, text)
        state = "found" if details else "empty"
    else:
        details = exact_versions(path, text)
        if not details:
            return None
        state = "found"
    return FoundFile(kind, path, state, "repository", details=details, blob=entry["sha"])


def _release_files(client: Any, repo: str, release: ReleaseInfo) -> tuple[int, list[FoundFile]]:
    """How many files the release has, and those that are known by their name."""
    if release.id is None:
        raise ValueError("the release has no id")
    assets = client.get_all(f"/repos/{repo}/releases/{release.id}/assets")
    uploaded = [asset for asset in assets if asset["state"] == "uploaded"]
    found = []
    for asset in uploaded:
        kind = release_file_kind(asset["name"])
        if kind is not None:
            found.append(FoundFile(kind, asset["name"], "found" if asset["size"] else "empty", "release"))
    return len(uploaded), found


def _policy_rank(entry: dict) -> int | None:
    """The place in GitHub's order of a file that is the policy for all repositories of an owner."""
    folder, _, name = entry["path"].lower().rpartition("/")
    is_policy = entry["type"] == "blob" and posixpath.splitext(name)[0] == "security" and wants_text(entry["path"])
    return _POLICY_FOLDERS.index(folder) if is_policy and folder in _POLICY_FOLDERS else None


def _read_owner_policy(client: Any, repo: str) -> tuple[str, FoundFile | None]:
    record = client.get(f"/repos/{repo}")
    # GitHub uses only a public repository of this owner. An old name can lead to one that was moved.
    if record.get("private") is True or record["full_name"].lower() != repo.lower():
        return "looked", None
    complete, entries = _listing(client, repo, "HEAD")
    policies = [entry for entry in entries if _policy_rank(entry) is not None]
    if not policies:
        return "looked" if complete else "not-allowed", None
    entry = min(policies, key=_policy_rank)
    path = entry["path"]
    text = None if _is_link(entry) else _read_texts(client, repo, [entry]).get(path)
    matches = match_unread(path) if text is None else match_document(path, text, repo)
    return "looked", next(_document(match, "owner", entry["sha"]) for match in matches if match.kind == _POLICY)


def _owner_policy(client: Any, owner: str) -> tuple[str, FoundFile | None]:
    def read() -> tuple[str, FoundFile | None]:
        try:
            return _read_owner_policy(client, f"{owner}/.github")
        except GitHubError as exc:
            # The repository must be public to count, so 404 means that there is none. 409 means that it is empty.
            if exc.status in (404, 409):
                return "looked", None
            raise

    answer = read_optional(read, None)
    return answer.answer if answer.allowed else ("not-allowed", None)


def read_files(client: Any, repo: str, release: ReleaseInfo) -> FilesRead:
    """The documents and files evgraph knows, at the commit of the release and on the release itself."""
    complete, listed = _listing(client, repo, release.commit_sha)
    folders = {entry["path"] for entry in listed if entry["type"] == "tree"}
    entries = [entry for entry in listed if entry["type"] == "blob"]
    paths = {entry["path"] for entry in entries}
    owner_file = next((path for path in OWNER_FILES if path in paths), None)
    kinds = {path: kind for path in paths if (kind := _project_kind(path, owner_file)) is not None}

    documents = [entry for entry in entries if not _is_link(entry) and wants_text(entry["path"])]
    links = [entry for entry in entries if _is_link(entry) and is_searched(entry["path"])]
    to_read = {entry["path"]: entry for entry in (*documents[:MAX_DOCUMENTS], *links[:MAX_DOCUMENTS])}
    for entry in entries:
        path = entry["path"]
        if path == owner_file or ("/" not in path and kinds.get(path) in ("version-file", "build-file")):
            to_read[path] = entry
    texts = _read_texts(client, repo, to_read.values())
    # The text of a link is the path it leads to, never the text of a document.
    targets = {link["path"]: _target(link["path"], texts.pop(link["path"], None)) for link in links}

    with_headings = {entry["path"] for entry in documents if _has_headings(entry["path"])}
    read = with_headings & texts.keys()
    behind_links, linked_places = _behind_links(targets, paths, folders, read)
    submodules = [entry["path"] for entry in listed if entry["mode"] == _SUBMODULE and _is_place(entry["path"])]

    found: list[FoundFile] = []
    for entry in entries:
        path = entry["path"]
        found += _documents(entry, texts.get(path), repo)
        if path in kinds:
            project_file = _project_file(entry, kinds[path], texts.get(path))
            found += [] if project_file is None else [project_file]

    release_file_count, release_files = _release_files(client, repo, release)
    found += release_files

    owner, name = repo.split("/")
    has_policy = any(file.kind == _POLICY and file.state == "found" for file in found)
    owner_policy = None
    if complete and not has_policy and name.lower() != ".github":
        owner_policy, policy = _owner_policy(client, owner)
        found += [] if policy is None else [policy]

    return FilesRead(
        complete=complete,
        has_c_files=any(path.lower().endswith(C_ENDINGS) for path in paths),
        unread_documents=len((with_headings - read) | behind_links),
        unread_places=tuple(sorted([*linked_places, *submodules])),
        found=tuple(found),
        release_file_count=release_file_count,
        owner_policy=owner_policy,
    )
