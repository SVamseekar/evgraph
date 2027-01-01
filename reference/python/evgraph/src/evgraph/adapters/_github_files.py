"""Reads the files at a release tag, the files attached to the release, and the owner's security policy.

Only listed files are asked for, never a guessed path. What was not read is counted or named,
so that nothing is called absent because evgraph did not open it.
"""

from __future__ import annotations

import json
import posixpath
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field, replace
from typing import Any

from evgraph.adapters._code_owners import count_owners
from evgraph.adapters._documents import (
    Match,
    is_searched,
    match_document,
    match_elsewhere,
    match_unread,
    section_texts,
    wants_text,
)
from evgraph.adapters._github_client import GitHubError
from evgraph.adapters._github_release_data import (
    COMMITS_PER_QUERY,
    PARALLEL_REQUESTS,
    CommitInfo,
    ReleaseInfo,
    _commit_info,
    _on_commit,
    _on_pull,
    _query,
    read_optional,
)
from evgraph.adapters._project_files import (
    BUILD_FILES,
    C_ENDINGS,
    LOCKFILES,
    OWNER_FILES,
    VERSION_FILES,
    compiler_options,
    exact_versions,
    release_file_kind,
)
from evgraph.adapters._package_sites import PACKAGE_FILES
from evgraph.adapters._records import WORKFLOW_PATH
from evgraph.adapters._sbom import lockfile_kind

MAX_DOCUMENTS = 2000
MAX_TEXT_BYTES = 512_000  # GitHub cuts a longer text
TEXTS_PER_QUERY = 50
BYTES_PER_QUERY = 1_000_000
MAX_THREAT_MODELS = 3  # whose last change is looked for
MAX_CHANGES = 30  # of one file

# Only in these is a heading looked for. Other files are known by their name alone.
_HEADING_ENDINGS = (".md", ".markdown", ".rst")
_SYMBOLIC_LINK = "120000"
_SUBMODULE = "160000"
_POLICY = "security-policy"
_TEST_FOLDERS = frozenset({"test", "tests", "spec", "__tests__"})
_PULLS_OF_LANDED = "associatedPullRequests(first: 10) { nodes { number } }"
_POLICY_FOLDERS = (".github", "", "docs")  # GitHub uses the first of these
_KEPT_TEXTS = frozenset({"threat-model", _POLICY, "secure-coding-standard", "security-decision-record"})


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
    size: int | None = None  # in bytes, of a document
    # Of the whole file, for a CODEOWNERS file with owners, and for a document that was found and whose kind is in
    # _KEPT_TEXTS. It never enters the graph.
    text: str | None = field(default=None, repr=False)

    @property
    def is_read_threat_model(self) -> bool:
        """Whether it is a threat model with text, in the repository of the release."""
        return (self.kind, self.state, self.source) == ("threat-model", "found", "repository")


@dataclass(frozen=True)
class ReleaseFile:
    """A file attached to the release."""

    name: str
    id: int
    size: int
    digest: str | None  # as GitHub writes it, "sha256:..."


@dataclass(frozen=True)
class Lockfile:
    """A file of the repository that names exact versions, known by its name. It was not read."""

    path: str
    blob: str
    size: int | None
    is_link: bool


@dataclass(frozen=True)
class PackageFile:
    """A file in the top folder that can name the package of the repository. It was not read; see package_texts."""

    path: str
    blob: str
    size: int | None
    is_link: bool


@dataclass(frozen=True)
class TextChange:
    """The last change to the text of a document, which can be sections of a file."""

    path: str
    commit: CommitInfo | None  # None if it was not found
    looked_at: int | None  # how many commits were compared; None if evgraph could not tell which one it was
    in_previous: bool = False  # the commit is one of the previous release, which this one has under another id


@dataclass(frozen=True)
class FilesRead:
    complete: bool  # False if GitHub sent only part of the listing
    has_c_files: bool
    unread_documents: int  # files with headings that are too large, cut, too many, not text or behind a link
    unread_places: tuple[str, ...]  # submodules and links in searched places whose files evgraph did not see
    found: tuple[FoundFile, ...]
    release_files: tuple[ReleaseFile, ...]
    owner_policy: str | None  # looked or not-allowed; None if it was not needed
    # Path and text of each workflow file that is no link. The text is None if it did not come whole.
    workflows: tuple[tuple[str, str | None], ...] = field(default=(), repr=False)
    lockfiles: tuple[Lockfile, ...] = ()  # in every folder, go.mod among them
    package_files: tuple[PackageFile, ...] = ()
    test_folders: tuple[str, ...] = ()  # those in the top folder
    test_folders_not_followed: tuple[str, ...] = ()  # links and submodules there with such a name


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

    `targets` holds the links in searched places, `files` the files that are no links, and `read`
    the documents whose headings were read.
    """
    documents, places = set(), []
    for link, target in targets.items():
        if _has_headings(link) and target not in folders:
            if target not in read:
                documents.add(target or link)
        elif _is_place(link) and target not in files and not (target in folders and _is_place(target)):
            places.append(link)  # it leads to a folder that is not searched, or may lead to one
    return documents, places


def _document(match: Match, source: str, entry: dict, text: str | None) -> FoundFile:
    return FoundFile(
        match.kind,
        match.path,
        match.state,
        source,
        match.heading,
        hosts=match.hosts,
        blob=entry["sha"],
        size=entry.get("size"),
        text=text if match.state == "found" and match.kind in _KEPT_TEXTS else None,
    )


def _documents(entry: dict, text: str | None, repo: str) -> list[FoundFile]:
    path = entry["path"]
    if not is_searched(path):
        matches = match_elsewhere(path)
    elif text is None:
        matches = match_unread(path)
    else:
        matches = match_document(path, text, repo)
    return [_document(match, "repository", entry, text) for match in matches]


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
    kept = text if kind == "code-owners" and state == "found" else None
    return FoundFile(kind, path, state, "repository", details=details, blob=entry["sha"], text=kept)


def _release_files(
    client: Any, repo: str, release: ReleaseInfo
) -> tuple[tuple[ReleaseFile, ...], list[FoundFile]]:
    """The files of the release, and those of them that are known by their name."""
    if release.id is None:
        raise ValueError("the release has no id")
    assets = client.get_all(f"/repos/{repo}/releases/{release.id}/assets")
    uploaded = tuple(
        ReleaseFile(asset["name"], asset["id"], asset["size"], asset["digest"])
        for asset in assets
        if asset["state"] == "uploaded"
    )
    found = []
    for file in uploaded:
        kind = release_file_kind(file.name)
        if kind is not None:
            found.append(FoundFile(kind, file.name, "found" if file.size else "empty", "release"))
    return uploaded, found


def _policy_rank(entry: dict) -> int | None:
    """The place in GitHub's order of a file that GitHub takes for the security policy."""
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
    return "looked", next(_document(match, "owner", entry, text) for match in matches if match.kind == _POLICY)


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
    workflows = [entry for entry in entries if not _is_link(entry) and WORKFLOW_PATH.fullmatch(entry["path"])]
    wanted = (*documents[:MAX_DOCUMENTS], *links[:MAX_DOCUMENTS], *workflows[:MAX_DOCUMENTS])
    to_read = {entry["path"]: entry for entry in wanted}
    for entry in entries:
        path = entry["path"]
        if path == owner_file or ("/" not in path and kinds.get(path) in ("version-file", "build-file")):
            to_read[path] = entry
    texts = _read_texts(client, repo, to_read.values())
    # The text of a link is the path it leads to, never the text of a document.
    targets = {link["path"]: _target(link["path"], texts.pop(link["path"], None)) for link in links}

    with_headings = {entry["path"] for entry in documents if _has_headings(entry["path"])}
    read = with_headings & texts.keys()
    files = {entry["path"] for entry in entries if not _is_link(entry)}
    behind_links, linked_places = _behind_links(targets, files, folders, read)
    submodules = [entry["path"] for entry in listed if entry["mode"] == _SUBMODULE and _is_place(entry["path"])]

    found: list[FoundFile] = []
    for entry in entries:
        path = entry["path"]
        found += _documents(entry, texts.get(path), repo)
        if path in kinds:
            project_file = _project_file(entry, kinds[path], texts.get(path))
            found += [] if project_file is None else [project_file]

    release_files, known_files = _release_files(client, repo, release)
    found += known_files

    owner, name = repo.split("/")
    # GitHub uses the owner's policy only without such a file here, whatever that file holds.
    has_policy = any(_policy_rank(entry) is not None for entry in entries) or any(
        file.kind == _POLICY and file.state == "found" for file in found
    )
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
        release_files=release_files,
        owner_policy=owner_policy,
        workflows=tuple((entry["path"], texts.get(entry["path"])) for entry in workflows),
        lockfiles=tuple(
            Lockfile(entry["path"], entry["sha"], entry.get("size"), _is_link(entry))
            for entry in entries
            if (name := posixpath.basename(entry["path"])) in LOCKFILES or lockfile_kind(name) is not None
        ),
        package_files=tuple(
            PackageFile(entry["path"], entry["sha"], entry.get("size"), _is_link(entry))
            for entry in entries
            if entry["path"] in PACKAGE_FILES
        ),
        test_folders=tuple(sorted(folders & _TEST_FOLDERS)),
        test_folders_not_followed=tuple(
            entry["path"]
            for entry in listed
            if entry["path"] in _TEST_FOLDERS and (_is_link(entry) or entry["mode"] == _SUBMODULE)
        ),
    )


def package_texts(client: Any, repo: str, files: FilesRead) -> dict[str, str | None]:
    """The text of each package file. None if it is a link or too large, or if it did not come."""
    entries = [{"path": f.path, "sha": f.blob, "size": f.size} for f in files.package_files if not f.is_link]
    texts = read_optional(lambda: _read_texts(client, repo, entries), None).answer or {}
    return {file.path: texts.get(file.path) for file in files.package_files}


def _trimmed(text: str) -> str:
    """Without what makes no difference: line endings, and spaces at the end of a line or of the text."""
    return "\n".join(line.rstrip() for line in text.removeprefix("\ufeff").splitlines()).rstrip()


def _compared_text(found: FoundFile, text: str) -> str:
    """The part of an earlier text of the file that holds the document. Empty if it held none."""
    if found.heading is None:
        return _trimmed(text)
    parts = [_trimmed(part) for part in section_texts(found.path, text, found.kind)]
    return "\n".join(part for part in parts if part)


def _earlier_text(found: FoundFile, answer: dict | None) -> str | None:
    """The compared part of a text as GitHub sent it. None if it did not come whole."""
    if not answer:  # null where the path did not exist, and an empty object where it was a folder
        return ""
    whole = answer["isTruncated"] is False and answer["text"] is not None
    return _compared_text(found, answer["text"]) if whole else None


def _read_at(client: Any, repo: str, path: str, shas: list[str]) -> list[dict | None]:
    """What GitHub sends for one path at each commit."""
    return read_places(client, repo, [(sha, path) for sha in shas])


def read_places(client: Any, repo: str, places: list[tuple[str, str]]) -> list[dict | None]:
    """What GitHub sends for each commit and path. None if nothing is there."""
    names = [json.dumps(f"{sha}:{path}") for sha, path in places]
    selections = [f"object(expression: {name}) {{ ... on Blob {{ text isTruncated }} }}" for name in names]
    return _query(client, repo, selections, listed="file", missing_ok=True)


def _is_added(files: list[dict], path: str) -> bool:
    """Whether GitHub says that these changes added the file, and did not move or copy it."""
    return any(file["filename"] == path and file["status"] == "added" for file in files)


def last_text_change(client: Any, repo: str, sha: str, found: FoundFile) -> TextChange:
    """The newest commit up to `sha` that changed the text of a document.

    A commit changed it if its text differs from that of every parent: a merge that took the text of one
    side changed nothing. The next older commit in GitHub's list, which is sorted by date, can belong to
    another branch. For the same reason a commit that made another text than `found` has is not named:
    whoever makes a commit can set its date.
    """
    unknown = TextChange(found.path, None, None)
    params = {"path": found.path, "sha": sha, "per_page": MAX_CHANGES}
    commits = client.get(f"/repos/{repo}/commits", params)
    wanted = [at for commit in commits for at in (commit["sha"], *(parent["sha"] for parent in commit["parents"]))]
    # Earlier texts have about the size of the one at the release.
    batches = iter(_text_batches(dict.fromkeys(wanted, found.size or 0)))
    answers: dict[str, dict | None] = {}

    def answer_at(at: str) -> dict | None:
        while at not in answers:  # the batches are in the order in which the texts are needed
            batch = next(batches)
            answers.update(zip(batch, _read_at(client, repo, found.path, batch)))
        return answers[at]

    for looked_at, commit in enumerate(commits, 1):
        text = _earlier_text(found, answer_at(commit["sha"]))
        if text is None:  # an older commit may not be the last change
            return unknown
        parents = [parent["sha"] for parent in commit["parents"]]
        before = [_earlier_text(found, answer_at(parent)) for parent in parents] or [""]
        if text in before:
            continue
        if None in before or found.text is None or text != _compared_text(found, found.text):
            return unknown
        is_new_path = parents and not any(answer_at(parent) for parent in parents)
        if is_new_path:
            files = client.get(f"/repos/{repo}/commits/{commit['sha']}")["files"]
            if not _is_added(files, found.path):
                return unknown
        return TextChange(found.path, _commit_info(commit), looked_at)
    return TextChange(found.path, None, len(commits))


def threat_model_changes(
    client: Any, repo: str, sha: str, files: FilesRead, same_content: dict[str, str]
) -> tuple[TextChange, ...]:
    """The last change to each of the first threat models in the repository.

    `same_content` holds commits of the release that the previous one has under another id. If one of them
    is found, the search starts again from the earlier commit: linked to a pull request, the new one would
    count as a change of this release, and the earlier one need not have changed the text itself.
    """
    changes = []
    for model in [file for file in files.found if file.is_read_threat_model][:MAX_THREAT_MODELS]:
        change = last_text_change(client, repo, sha, model)
        if change.commit is not None and change.commit.sha in same_content:
            change = last_text_change(client, repo, same_content[change.commit.sha], model)
            # Without a commit it is unknown, because the release does hold a change.
            looked_at = None if change.commit is None else change.looked_at
            change = replace(change, looked_at=looked_at, in_previous=True)
        changes.append(change)
    return tuple(changes)


def _before_pull(client: Any, repo: str, number: int, pull: dict) -> str | None:
    """The commit that the branch was at before the pull request landed on it. None if GitHub does not show it."""

    def is_of_pull(commit: dict) -> bool:
        return number in (other["number"] for other in commit["associatedPullRequests"]["nodes"])

    merge = pull["mergeCommit"]
    parent = next(iter(merge["parents"]["nodes"]), None)
    if parent is None or not is_of_pull(parent):
        return None if parent is None else parent["oid"]
    if merge["parents"]["totalCount"] != 1:  # a merge inside a branch that was pushed as it was
        return None
    # A rebase puts every commit of the pull request on the branch, and GitHub names only the last one as
    # its merge commit. So this goes back to the first commit that belongs to no such pull request.
    fields = f"oid parents(first: 1) {{ totalCount nodes {{ oid }} }} {_PULLS_OF_LANDED}"
    history = f"history(first: {COMMITS_PER_QUERY}) {{ nodes {{ {fields} }} }}"
    answer = _query(client, repo, [_on_commit(merge["oid"], history)])[0]
    commits = {commit["oid"]: commit for commit in answer["history"]["nodes"]}
    at, landed = parent["oid"], 1
    while at in commits and is_of_pull(commits[at]):
        parents = commits[at]["parents"]
        landed += 1
        # A rebase makes no merges, and no more commits than the pull request has.
        if parents["totalCount"] != 1 or landed > pull["commits"]["totalCount"]:
            return None
        at = parents["nodes"][0]["oid"]
    return at if at in commits else None


def _holds(client: Any, repo: str, sha: str, commit: str) -> bool:
    """Whether the history of `sha` holds the commit."""
    try:
        answer = client.get(f"/repos/{repo}/compare/{commit}...{sha}", {"per_page": 1})
    except GitHubError as exc:
        if exc.status != 404:  # they share no history
            raise
        return False
    return answer["status"] in ("ahead", "identical")


def _brought_text(client: Any, repo: str, found: FoundFile, number: int, pull: dict) -> bool:
    """Whether GitHub shows that the branch had the text after this pull request, and not before it."""
    if pull["mergeCommit"] is None or found.text is None:
        return False
    before, after = _before_pull(client, repo, number, pull), pull["mergeCommit"]["oid"]
    if before is None:
        return False
    batches = _text_batches(dict.fromkeys((before, after), found.size or 0))
    old, new = (answer for batch in batches for answer in _read_at(client, repo, found.path, batch))
    text, released = _earlier_text(found, old), _compared_text(found, found.text)
    if text is None or text == released or _earlier_text(found, new) != released:
        return False
    if old:
        return True
    # The commits of the pull request can hold a move in two steps: a copy, and the removal of the old file.
    whole = client.get(f"/repos/{repo}/compare/{before}...{after}", {"per_page": 1})
    return _is_added(whole["files"], found.path)


def without_idle_pulls(
    client: Any,
    repo: str,
    files: FilesRead,
    changes: tuple[TextChange, ...],
    pull_for_commit: dict[str, int],
    release: str,
    previous: str | None,
) -> tuple[TextChange, ...]:
    """The changes, unknown where the pull request of the commit did not bring the text.

    It can hold a commit that the branch had already, or undo its own change, or hold the commits of a
    pull request that was squashed before. Its text can also have come into the release another way, by a
    direct push or another pull request that holds the same commit. Git leaves a merge that changed nothing
    out of the commits of the file. `release` and `previous` are the commits of the two releases.
    """
    numbers = sorted({pull_for_commit[c.commit.sha] for c in changes if c.commit and c.commit.sha in pull_for_commit})
    if not numbers:
        return changes
    parent = f"parents(first: 1) {{ totalCount nodes {{ oid {_PULLS_OF_LANDED} }} }}"
    fields = f"commits {{ totalCount }} mergeCommit {{ oid {parent} }}"
    pulls = dict(zip(numbers, _query(client, repo, [_on_pull(number, fields) for number in numbers])))
    models = {file.path: file for file in files.found if file.is_read_threat_model}

    def is_proven(change: TextChange, number: int) -> bool:
        if not _brought_text(client, repo, models[change.path], number, pulls[number]):
            return False
        merge = pulls[number]["mergeCommit"]["oid"]
        within = previous if change.in_previous else release
        return merge == change.commit.sha or _holds(client, repo, within, merge)

    checked = []
    for change in changes:
        number = None if change.commit is None else pull_for_commit.get(change.commit.sha)
        if number is not None and not is_proven(change, number):
            change = TextChange(change.path, None, None)
        checked.append(change)
    return tuple(checked)
