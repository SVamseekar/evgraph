"""Reads what PyPI and npm list about the package of a release. Only the option --package-sites asks for it.

It contacts pypi.org and registry.npmjs.org and no other host. Its client takes no token, and sends nothing but the name
and version of the package and the names of its files, as PyPI gives them. evgraph checks no signature: it says what a
site lists, not whether that is genuine.
"""

from __future__ import annotations

import base64
import json
import re
import urllib.error
import urllib.request
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from http.client import HTTPException
from typing import Any
from urllib.parse import quote, unquote, urlsplit

from evgraph.adapters._github_client import TIMEOUT_SECONDS, build_opener
from evgraph.adapters._github_release_data import PARALLEL_REQUESTS

PYPI_HOST, NPM_HOST = "pypi.org", "registry.npmjs.org"
PACKAGE_FILES = ("pyproject.toml", "package.json")
MAX_ANSWER_BYTES = 10_000_000
MAX_PACKAGE_FILES = 20  # of one version on PyPI, each with a request of its own

_SITES = {PYPI_HOST: "PyPI", NPM_HOST: "npm"}
_PATH = re.compile(r"(?:/(?!\.{1,2}(?:/|\Z))[\w.~%@+!-]+)+", re.ASCII)  # no folder that leads up, no query
_ADVICE = "The option --package-sites asks for it. Run the command again later, or leave the option out."

# What an answer with an unknown form can raise while it is read.
_UNKNOWN_FORM = (KeyError, IndexError, TypeError, ValueError, AttributeError, RecursionError)


class PackageSiteError(Exception):
    """PyPI or npm could not be read. The message names the site and says what to do next."""


@dataclass(frozen=True)
class SiteAnswer:
    """What a site lists for one version of a package."""

    site: str  # "PyPI" or "npm"
    name: str
    version: str
    result: str  # published, no-provenance, absent or unreadable
    repositories: tuple[str, ...] = ()  # on GitHub, "OWNER/NAME", that the provenance names
    other_origins: tuple[str, ...] = ()  # in words, without an email address
    commits: tuple[str, ...] = ()  # that npm's provenance names with these repositories
    files: int = 0
    asked: int = 0  # how many of the files evgraph asked about
    with_provenance: int = 0  # how many of these have provenance that evgraph could read
    all_read: bool = True  # False if some provenance has an unknown form, or is about something else


class SiteClient:
    """Asks PyPI and npm, without any token. `opener` needs only `.open(request, timeout=...)`."""

    def __init__(self, opener: Any = None) -> None:
        self._opener = opener if opener is not None else build_opener()

    def get(self, host: str, path: str) -> Any | None:
        """The JSON answer, or None for status 404. ValueError if it is too large or no JSON.

        A redirect is an error, as is every other status.
        """
        if host not in _SITES or not _PATH.fullmatch(path):
            raise ValueError("evgraph does not ask for this address")
        site = _SITES[host]
        headers = {"Accept": "application/json", "User-Agent": "evgraph"}
        request = urllib.request.Request(f"https://{host}{path}", headers=headers)
        try:
            with self._opener.open(request, timeout=TIMEOUT_SECONDS) as response:
                content = response.read(MAX_ANSWER_BYTES + 1)  # one byte more shows that it is too large
                stated = response.headers.get("Content-Length") or ""
        except urllib.error.HTTPError as exc:
            exc.close()
            if exc.code == 404:
                return None
            is_redirect = exc.code in (301, 302, 303, 307, 308)
            what = "a redirect, which evgraph does not follow" if is_redirect else f"status {exc.code}"
            raise PackageSiteError(f"{site} answered with {what}. {_ADVICE}") from exc
        except HTTPException as exc:  # its text can hold a part of the answer
            raise PackageSiteError(f"the answer of {site} was cut or malformed. {_ADVICE}") from exc
        except OSError as exc:
            reason = "".join(c if c.isprintable() else " " for c in str(getattr(exc, "reason", None) or exc))
            raise PackageSiteError(f"could not reach {site} ({reason}). {_ADVICE}") from exc
        if len(content) > MAX_ANSWER_BYTES:
            raise ValueError("the answer is too large")
        if re.fullmatch(r"[0-9]{1,18}", stated) and len(content) < int(stated):
            raise PackageSiteError(f"{site} sent only part of its answer. {_ADVICE}")
        answer = json.loads(content.decode("utf-8"))
        if answer is None:  # it must not read as status 404
            raise ValueError("an empty answer")
        return answer


@dataclass(frozen=True)
class _Origin:
    """Where one provenance says that a package comes from: a repository on GitHub, or something else."""

    repository: str | None = None
    other: str | None = None
    commit: str | None = None


def _quoted(text: str) -> str:
    return quote(text, safe="@")


def _list(value: object) -> list:
    """The value, which must be a list: an empty one means that nothing is there, and any other value does not."""
    if not isinstance(value, list):
        raise TypeError("no list")
    return value


def _stated_digest(subject: dict, kind: str) -> str | None:
    """The digest of this kind in a statement, or None if it states none."""
    digests = subject.get("digest", {})
    if not isinstance(digests, dict):
        raise TypeError("digests with an unknown form")
    if kind not in digests:
        return None
    if not isinstance(digests[kind], str):
        raise TypeError("a digest with an unknown form")
    return digests[kind]


def _summary(site: str, name: str, version: str, origins: list[_Origin], **counts: Any) -> SiteAnswer:
    repositories: dict[str, str] = {}  # GitHub does not tell upper from lower case
    for origin in origins:
        if origin.repository is not None:
            repositories.setdefault(origin.repository.lower(), origin.repository)
    result = "published" if origins else "no-provenance" if counts["all_read"] else "unreadable"
    return SiteAnswer(
        site, name, version, result,
        repositories=tuple(repositories.values()),
        other_origins=tuple(dict.fromkeys(origin.other for origin in origins if origin.other is not None)),
        commits=tuple(dict.fromkeys(origin.commit for origin in origins if origin.commit is not None)),
        **counts,
    )


# --- PyPI ---


def _publisher(publisher: dict) -> _Origin:
    kind = publisher["kind"]
    if kind == "GitHub":
        return _Origin(repository=re.fullmatch(r"[\w.-]+/[\w.-]+", publisher["repository"], re.ASCII)[0])
    if kind in ("GitLab", "Google"):
        return _Origin(other="a GitLab repository" if kind == "GitLab" else "a Google account")
    return _Origin(other=f"a publisher of the kind {re.fullmatch(r'[A-Za-z][A-Za-z0-9 -]{0,39}', kind)[0]}")


def _same_python_name(name: str, other: str) -> bool:
    return re.sub(r"[-_.]+", "-", name).lower() == re.sub(r"[-_.]+", "-", other).lower()


def _is_about_file(subject: dict, file: dict) -> bool:
    """Whether a statement is about this file. The digest decides if the statement has one."""
    stated = _stated_digest(subject, "sha256")
    if stated is not None:
        return stated == file["digests"]["sha256"]
    return _same_python_name(subject["name"], file["filename"])


def _origins_of_file(answer: dict, file: dict) -> list[_Origin]:
    origins = []
    for bundle in _list(answer["attestation_bundles"]):
        attestations = _list(bundle["attestations"])
        if not attestations:
            raise ValueError("a publisher without an attestation")
        for attestation in attestations:
            statement = json.loads(base64.b64decode(attestation["envelope"]["statement"]))
            if not any(_is_about_file(subject, file) for subject in _list(statement["subject"])):
                raise ValueError("the statement is about another file")
        origins.append(_publisher(bundle["publisher"]))
    return origins


def pypi(client: SiteClient, name: str, version: str) -> SiteAnswer:
    """What PyPI lists for the files of this version."""
    page = f"{_quoted(name)}/{_quoted(version)}"

    def read(file: dict) -> list[_Origin] | None:
        """The origins of one file, or None if evgraph cannot read them."""
        try:
            answer = client.get(PYPI_HOST, f"/integrity/{page}/{_quoted(file['filename'])}/provenance")
            return [] if answer is None else _origins_of_file(answer, file)
        except _UNKNOWN_FORM:
            return None

    try:
        found = client.get(PYPI_HOST, f"/pypi/{page}/json")
        if found is None:
            return SiteAnswer("PyPI", name, version, "absent")
        files, about = _list(found["urls"]), found["info"]
        if not _same_python_name(about["name"], name) or not _same_python_version(about["version"], version):
            raise ValueError("the answer is about another package or version")
        if not all(isinstance(file["filename"], str) and file["filename"] for file in files):
            raise ValueError("a file without a name")
    except _UNKNOWN_FORM:
        return SiteAnswer("PyPI", name, version, "unreadable", all_read=False)
    wanted = files[:MAX_PACKAGE_FILES]
    pool = ThreadPoolExecutor(max_workers=PARALLEL_REQUESTS)
    try:
        of_files = list(pool.map(read, wanted))
    finally:
        pool.shutdown(cancel_futures=True)  # after an error, do not send the requests still waiting
    return _summary(
        "PyPI", name, version, [origin for origins in of_files for origin in origins or ()],
        files=len(files),
        asked=len(wanted),
        with_provenance=sum(bool(origins) for origins in of_files),
        all_read=None not in of_files,
    )


# --- npm ---


def _repository(address: str) -> _Origin:
    """The repository of an address such as "git+https://github.com/o/r@refs/tags/v1"."""
    parts = urlsplit(address.removeprefix("git+"))
    host = re.fullmatch(r"(?:[a-z0-9-]+\.)+[a-z0-9-]+", parts.netloc.lower())
    if parts.scheme != "https" or host is None:
        raise ValueError("no address of a repository")
    if host[0] not in ("github.com", "www.github.com"):
        return _Origin(other=f"a repository on {host[0]}")
    path = parts.path.split("@")[0]
    return _Origin(repository=re.fullmatch(r"/([\w.-]+/[\w.-]+?)(?:\.git)?/?", path, re.ASCII)[1])


def _is_of(address: object, repository: str) -> bool:
    try:
        return (_repository(address).repository or "").lower() == repository.lower()
    except _UNKNOWN_FORM:
        return False


def _built_from(kind: str, predicate: dict) -> _Origin:
    """The repository and the commit that a provenance names, in one of the two forms that npm has."""
    if kind == "https://slsa.dev/provenance/v1":
        build = predicate["buildDefinition"]
        address = build["externalParameters"]["workflow"]["repository"]
        sources = _list(build.get("resolvedDependencies", []))
    elif kind == "https://slsa.dev/provenance/v0.2":
        source = predicate["invocation"]["configSource"]
        address, sources = source["uri"], [source]
    else:
        raise ValueError("another version of the form")
    origin = _repository(address)
    if origin.repository is None:
        return origin
    of_repository = [source for source in sources if _is_of(source.get("uri"), origin.repository)]
    stated = [_stated_digest(source, kind) for source in of_repository for kind in ("gitCommit", "sha1")]
    commits = {commit for commit in stated if commit is not None}
    if not commits:
        return origin
    [commit] = commits  # with two, evgraph could not tell which one was built
    return _Origin(repository=origin.repository, commit=re.fullmatch(r"[0-9a-f]{40}|[0-9a-f]{64}", commit)[0])


def _npm_origin(attestation: dict, name: str, version: str, integrity: str) -> _Origin:
    """`integrity` is what npm says of the file: "sha512-" and the digest, or another digest."""
    kind = attestation["predicateType"]
    statement = json.loads(base64.b64decode(attestation["bundle"]["dsseEnvelope"]["payload"]))
    if statement["predicateType"] != kind:
        raise ValueError("the statement has another type than npm lists")

    def is_about_package(subject: dict) -> bool:
        stated = _stated_digest(subject, "sha512")
        is_file = True
        if stated is not None and integrity.startswith("sha512-"):
            is_file = base64.b64decode(integrity.removeprefix("sha512-")) == bytes.fromhex(stated)
        return is_file and unquote(subject["name"]) == f"pkg:npm/{name}@{version}"

    if not any(is_about_package(subject) for subject in _list(statement["subject"])):
        raise ValueError("the statement is about another package or file")
    return _built_from(kind, statement["predicate"])


def npm(client: SiteClient, name: str, version: str) -> SiteAnswer:
    """What npm lists for this version. npm's own attestation, that it was uploaded, is no provenance."""
    package = _quoted(name)
    try:
        found = client.get(NPM_HOST, f"/{package}/{_quoted(version)}")
        if found is None:
            return SiteAnswer("npm", name, version, "absent")
        if (found["name"], found["version"]) != (name, version):
            raise ValueError("the answer is about another package")
        integrity = found["dist"].get("integrity") or ""
        answer = client.get(NPM_HOST, f"/-/npm/v1/attestations/{package}@{_quoted(version)}")
        attestations = [] if answer is None else _list(answer["attestations"])
        if not all(each["predicateType"] for each in attestations):
            raise ValueError("an attestation without a type")
        # Also a type that evgraph does not know: it is then unreadable, and not "none listed".
        listed = [each for each in attestations if "provenance" in each["predicateType"].lower()]
    except _UNKNOWN_FORM:
        return SiteAnswer("npm", name, version, "unreadable", all_read=False)
    origins, all_read = [], True
    for attestation in listed:
        try:
            origins.append(_npm_origin(attestation, name, version, integrity))
        except _UNKNOWN_FORM:
            all_read = False
    return _summary(
        "npm", name, version, origins, files=1, asked=1, with_provenance=int(bool(origins)), all_read=all_read
    )


# --- which package a release has ---

_PYTHON_NAME = re.compile(r"[A-Z0-9](?:[A-Z0-9._-]{0,212}[A-Z0-9])?", re.IGNORECASE | re.ASCII)
_NPM_NAME = re.compile(r"(?:@[\w~-][\w.~-]{0,100}/)?[A-Za-z0-9~-][\w.~-]{0,213}", re.ASCII)
# What stands behind "+" is no part of the version on npm.
_NPM_VERSION = re.compile(r"(\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]{1,100})?)(?:\+([0-9A-Za-z.-]{1,100}))?", re.ASCII)
_RELEASE_WORDS = frozenset({"", "v", "version", "release", "releases", "rel"})
_MAX_VERSION = 200

# A version as Python's packaging rules write it: 1!2.0rc1.post2.dev3+local.
_PYTHON_VERSION = re.compile(
    r"v?(?:(?P<epoch>\d+)!)?(?P<release>\d+(?:\.\d+)*)"
    r"(?:[-_.]?(?P<pre>alpha|beta|preview|pre|rc|a|b|c)[-_.]?(?P<pre_number>\d*))?"
    r"(?P<post>-\d+|[-_.]?(?:post|rev|r)[-_.]?\d*)?"
    r"(?P<dev>[-_.]?dev[-_.]?\d*)?"
    r"(?:\+(?P<local>[a-z0-9]+(?:[-_.][a-z0-9]+)*))?",
    re.IGNORECASE | re.ASCII,
)
_PRE = {"alpha": "a", "beta": "b", "c": "rc", "pre": "rc", "preview": "rc"}


def _version_key(version: str) -> tuple | None:
    """Equal for two spellings of one Python version. None if it is no such version."""
    match = _PYTHON_VERSION.fullmatch(version) if len(version) <= _MAX_VERSION else None
    if match is None:
        return None

    def number(text: str | None) -> int | None:
        return None if text is None else int(re.sub(r"\D", "", text) or 0)

    release = [int(part) for part in match["release"].split(".")]
    while release and release[-1] == 0:
        release.pop()
    pre = (match["pre"] or "").lower()
    local = re.sub(r"[-_]", ".", (match["local"] or "").lower())
    of_pre = (_PRE.get(pre, pre), number(match["pre_number"]))
    return number(match["epoch"]) or 0, release, of_pre, number(match["post"]), number(match["dev"]), local


def _same_python_version(version: str, other: str) -> bool:
    key = _version_key(version)
    return version == other if key is None else key == _version_key(other)


# A number at the start of a word is a version of its own, as in "v2.0.0-py". The one in "py3.10-" names something else,
# unless a "v" stands before it, as in "libv2.0.0-", or the version would go on, as in "foo2.0snapshot".
_OWN_VERSION = re.compile(
    r"(?:\A|[^A-Za-z0-9.]|(?<=[A-Za-z])\.)(?:v|version|ver|release|rel|r)?[-_.]?\d"
    r"|v\d+\.\d|\d\.\d+(?!v\Z)[A-Za-z]+\Z",
    re.IGNORECASE | re.ASCII,
)
_ENDS_IN_PRE_RELEASE = re.compile(
    r"(?:\A|[^A-Za-z])(?:alpha|beta|preview|pre|rc|a|b|c|post|rev|r|dev)[-_.]?\Z", re.IGNORECASE | re.ASCII
)


def _without_name(before: str, name: str) -> str:
    """What stands before the version in a tag, without the name of the package."""
    for each in dict.fromkeys((name, name.rpartition("/")[2])):
        spelled = r"[-_.]+".join(map(re.escape, re.split(r"[-_.]+", each)))
        found = re.search(rf"(?<![A-Za-z0-9]){spelled}(?=[^A-Za-z0-9]|v?\d|\Z)", before, re.IGNORECASE | re.ASCII)
        if found:
            return before[: found.start()] + before[found.end() :]
    return before


def _tag_version(tag: str, name: str, is_version: Callable[[str], object]) -> tuple[str, str] | None:
    """What stands before the version of the tag, and the whole version. None if evgraph cannot tell.

    It is never the tail of a longer one: "1" is not the version of v2.0b1, and 1.0 not that of v2.0.0-py1.0.
    """
    for start in re.finditer(r"(?<![0-9.])[0-9]", tag) if len(tag) <= _MAX_VERSION else ():
        before, version = tag[: start.start()], tag[start.start() :]
        if not is_version(version):
            continue
        rest = _without_name(before, name)
        if _OWN_VERSION.search(rest) or (_ENDS_IN_PRE_RELEASE.search(rest) and rest.lower() != "r"):
            return None
        return before, version
    return None


# One key, or several with dots between them. Escapes are left out, so a key with one is refused.
_KEY_PART = r"""(?:[A-Za-z0-9_-]+|"[^"\\\n]*"|'[^'\n]*')"""
_KEY = rf"{_KEY_PART}(?:[ \t]*\.[ \t]*{_KEY_PART})*"
_LINE_END = r"[ \t]*(?:#[^\n]*)?(?:\n|\Z)"
_BLANK = re.compile(_LINE_END)
_TABLE = re.compile(rf"[ \t]*(\[\[?)[ \t]*({_KEY})[ \t]*(\]\]?){_LINE_END}")
_ASSIGNMENT = re.compile(rf"[ \t]*({_KEY})[ \t]*=")
_VALUE_PART = re.compile(
    r'"""(?:[^"\\]|\\[\s\S]|"{1,2}(?!"))*"{3,5}' r"|'''(?:[^']|'{1,2}(?!'))*'{3,5}"
    r'|"(?!"")(?:[^"\\\n]|\\[^\n])*"' r"|'(?!'')[^'\n]*'"
    r"""|[\[{]|[\]}]|#[^\n]*|\n|[^"'\[\]{}#\n]+"""
)
_PLAIN_STRING = re.compile(r"""[ \t]*(?:"([^"\\\n]*)"|'([^'\n]*)')[ \t]*""")


def _key_path(key: str) -> tuple[str, ...]:
    return tuple(part[1:-1] if part[0] in "\"'" else part for part in re.findall(_KEY_PART, key))


def _value_end(text: str, start: int) -> tuple[int, int]:
    """Where the value ends, and where the next line begins."""
    at, depth = start, 0
    while at < len(text):
        part = _VALUE_PART.match(text, at)
        if part is None:
            raise ValueError("a string without an end")
        if part[0] in ("[", "{"):
            depth += 1
        elif part[0] in ("]", "}"):
            depth -= 1
        elif not depth and (part[0] == "\n" or part[0][0] == "#"):
            return at, part.end()  # after a comment the line break is left, which is an empty line
        at = part.end()
    if depth:
        raise ValueError("a list or table without an end")
    return at, at


def _project_strings(text: str) -> dict[str, str]:
    """`name` and `version` of the table [project] of a pyproject.toml, as far as they are there.

    Python 3.10 has no reader for TOML. This one knows where each value ends, and refuses with ValueError
    whatever it cannot read for certain.
    """
    text = text.removeprefix("\ufeff").replace("\r\n", "\n")
    found: dict[str, str] = {}
    table: tuple[str, ...] = ()
    at = 0
    while at < len(text):
        if blank := _BLANK.match(text, at):
            at = blank.end()
            continue
        if header := _TABLE.match(text, at):
            table, at = _key_path(header[2]), header.end()
            if len(header[1]) != len(header[3]) or table[:2] in (("project", "name"), ("project", "version")):
                raise ValueError("a table with an unknown form")
            if table == ("project",) and len(header[1]) == 2:
                raise ValueError("a list of projects")
            continue
        assignment = _ASSIGNMENT.match(text, at)
        if assignment is None:
            raise ValueError("a line with an unknown form")
        path = (*table, *_key_path(assignment[1]))
        end, at = _value_end(text, assignment.end())
        if path == ("project",):
            raise ValueError("the project in one line")
        if path[:2] in (("project", "name"), ("project", "version")):
            value = _PLAIN_STRING.fullmatch(text, assignment.end(), end)
            if value is None or len(path) > 2 or path[1] in found:
                raise ValueError("a name or version with an unknown form")
            found[path[1]] = value[1] if value[1] is not None else value[2]
    return found


def _python_package(text: str, tag: str) -> tuple[str, str] | None:
    project = _project_strings(text)
    if "name" not in project:
        return None
    name, stated = project["name"], project.get("version")
    if not _PYTHON_NAME.fullmatch(name):
        raise ValueError("no name of a Python package")
    of_tag = _tag_version(tag, name, _version_key)
    if of_tag is None:
        return None
    before, version = of_tag
    if stated is not None:
        return (name, stated) if _same_python_version(stated, version) else None
    # Without a version in the file, a tag such as "server-v1.2.3" may be that of another part of the repository.
    before = re.sub(r"[-_./@]+", "-", before).lower().strip("-").removesuffix("-v")
    is_own = before in _RELEASE_WORDS or _same_python_name(before, name)
    return (name, version) if is_own and "." in version else None


def _npm_package(text: str, tag: str) -> tuple[str, str] | None:
    try:
        found = json.loads(text.removeprefix("\ufeff"))
    except RecursionError as exc:
        raise ValueError("too many levels") from exc
    if not isinstance(found, dict):
        raise ValueError("no package.json")
    if found.get("private") or "name" not in found or "version" not in found:  # npm publishes none of these
        return None
    name, version = found["name"], found["version"]
    if not isinstance(name, str) or not isinstance(version, str) or not _NPM_NAME.fullmatch(name):
        raise ValueError("a name or version with an unknown form")
    stated = _NPM_VERSION.fullmatch(version.strip().removeprefix("v"))
    of_tag = _tag_version(tag, name, _NPM_VERSION.fullmatch)
    if stated is None or of_tag is None:
        return None
    whole = _NPM_VERSION.fullmatch(of_tag[1])
    is_same = stated[1] == whole[1] and (None in (stated[2], whole[2]) or stated[2] == whole[2])
    return (name, stated[1]) if is_same else None


def package_of(path: str, text: str, tag: str) -> tuple[str, str] | None:
    """Name and version of the package that this file describes, if the version is that of the tag.

    pyproject.toml can leave its version out, and then it is that of the tag. ValueError if evgraph cannot read
    the file for certain.
    """
    return _npm_package(text, tag) if path == "package.json" else _python_package(text, tag)


def ask_site(client: SiteClient, path: str, name: str, version: str) -> SiteAnswer:
    """What the site for this kind of file lists."""
    return npm(client, name, version) if path == "package.json" else pypi(client, name, version)
