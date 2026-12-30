"""Reads the components of an SBOM and the versions in a lockfile, and compares them. Pure functions.

The files come from strangers, so every reader takes linear time. A file that is not understood as a whole gives
None: a part of it could show a disagreement that is not there.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from urllib.parse import unquote

# The files that evgraph can read, and the package type of their components as the address of a component names it.
LOCKFILE_KINDS = {
    "go.mod": "golang",
    "npm-shrinkwrap.json": "npm",
    "package-lock.json": "npm",
    "Cargo.lock": "cargo",
    "poetry.lock": "pypi",
    "uv.lock": "pypi",
}
# With one of these beside it, an SBOM can hold what the lockfile that evgraph reads does not.
OTHER_LOCKFILE_KINDS = {"yarn.lock": "npm", "pnpm-lock.yaml": "npm", "Pipfile.lock": "pypi", "pdm.lock": "pypi"}

_MAX_NAME = 300  # no real name or version is longer
_NOT_UNDERSTOOD = (ValueError, TypeError, LookupError, AttributeError, RecursionError)
_GO_STANDARD_LIBRARY = frozenset({"std", "stdlib"})


# --- names and versions ---

_SEMANTIC = re.compile(r"v?\d+\.\d+\.\d+(?:[-+][\w.+-]*)?")
_PYTHON = re.compile(r"v?\d[\w.!+-]*")


def _name(kind: str, name: str) -> str:
    """The name as it is compared: some package types take several spellings for the same name."""
    if kind == "pypi":
        return re.sub(r"[-_.]+", "-", name).lower()
    return name if kind == "cargo" else name.lower()


def _is_exact(kind: str, version: str) -> bool:
    """Whether this is one version, and not a range, a branch, a commit or an address."""
    if len(version) > _MAX_NAME:
        return False
    return (_PYTHON if kind == "pypi" else _SEMANTIC).fullmatch(version) is not None


_PYTHON_LETTERS = {"alpha": "a", "beta": "b", "c": "rc", "pre": "rc", "preview": "rc", "r": "post", "rev": "post"}


def _python_version(version: str) -> tuple:
    """Equal for two spellings of one version, such as 2024.07.04 and 2024.7.4, or 1.0-RC.1 and 1.0rc1."""
    public, _, local = version.lower().removeprefix("v").partition("+")
    public = re.sub(r"(?<=\d)-(?=\d+\Z)", "post", public)  # "1.0-1" is short for "1.0.post1"
    release = re.match(r"[\d.!]*", public)[0]
    numbers = [number.lstrip("0") for number in re.findall(r"\d+|!", release)]  # a zero is empty
    while numbers and not numbers[-1]:
        numbers.pop()
    rest = [
        (_PYTHON_LETTERS.get(letters, letters), number.lstrip("0"))
        for letters, number in re.findall(r"([a-z]+)[-_.]?(\d*)", public[len(release) :])
    ]
    return tuple(numbers), tuple(rest), re.sub(r"[-_]", ".", local)


def _version(kind: str, version: str) -> object:
    """The version as it is compared."""
    if kind == "pypi":
        return _python_version(version)
    if kind == "golang":
        version = version.removesuffix("+incompatible")
    return version.removeprefix("v")


# --- SBOM files ---


@dataclass(frozen=True)
class Sbom:
    parts: dict[str, set[tuple[str, str | None]]]  # package type to name and version; None: no exact version
    own: frozenset[tuple[str, str]]  # package type and name of what the SBOM is about


_ADDRESS = re.compile(
    r"pkg:/{0,2}(golang|npm|cargo|pypi)/(@?[^@?#]+)(?:@([^?#]*))?(?:\?([^#]*))?(?:#(.*))?", re.IGNORECASE | re.DOTALL
)


def _part(address: object) -> tuple[str, str, str | None] | None:
    """Package type, name and version of a component. None if evgraph does not compare its type."""
    match = _ADDRESS.fullmatch(address) if isinstance(address, str) else None
    if match is None:
        return None
    kind, name, version = match[1].lower(), unquote(match[2]).strip("/"), unquote(match[3] or "").strip()
    if kind == "golang" and match[5] and name not in _GO_STANDARD_LIBRARY and "type=package" not in (match[4] or ""):
        name += "/" + unquote(match[5]).strip("/")  # some tools put the end of a long module path there
    if not name or len(name) > _MAX_NAME:
        return None
    return kind, _name(kind, name), version if _is_exact(kind, version) else None


def _components(top: list) -> Iterator[dict]:
    """The components of CycloneDX, with those inside others."""
    waiting = list(top)
    while waiting:
        component = waiting.pop()
        waiting += component.get("components") or []
        yield component


def _cyclonedx(data: dict) -> tuple[list, list]:
    about = (data.get("metadata") or {}).get("component")
    return (
        [each.get("purl") for each in _components(data.get("components") or []) if each.get("type") != "file"],
        [each.get("purl") for each in _components([about] if about else [])],
    )


def _spdx(data: dict) -> tuple[list, list]:
    described = set(data.get("documentDescribes") or [])
    for relationship in data.get("relationships") or []:
        if relationship.get("relationshipType") == "DESCRIBES":
            described.add(relationship.get("relatedSpdxElement"))
    packages = data.get("packages") or []
    if all(package.get("SPDXID") in described for package in packages):
        described = set()  # that does not tell which one the SBOM is about
    addresses, own = [], []
    for package in packages:
        of_package = [
            ref.get("referenceLocator")
            for ref in package.get("externalRefs") or []
            if ref.get("referenceType") == "purl"
        ]
        addresses += of_package
        own += of_package if package.get("SPDXID") in described else []
    return addresses, own


def _read_sbom(data: dict) -> Sbom | None:
    if set(data) == {"sbom"}:  # as GitHub's API sends the one that it makes
        data = data["sbom"]
    if data.get("bomFormat") == "CycloneDX":
        addresses, own = _cyclonedx(data)
    elif str(data.get("spdxVersion")).startswith("SPDX-2."):
        addresses, own = _spdx(data)
    elif isinstance(data.get("artifacts"), list) and "descriptor" in data:  # Syft
        addresses, own = [artifact.get("purl") for artifact in data["artifacts"]], []
    else:
        return None
    parts: dict[str, set[tuple[str, str | None]]] = {}
    for kind, name, version in filter(None, map(_part, addresses)):
        parts.setdefault(kind, set()).add((name, version))
    return Sbom(parts, frozenset((kind, name) for kind, name, _ in filter(None, map(_part, own))))


def read_sbom(text: str) -> Sbom | None:
    """The components of an SBOM in the JSON of CycloneDX, SPDX 2 or Syft. None for anything else."""
    try:
        return _read_sbom(json.loads(text.removeprefix("\ufeff")))
    except _NOT_UNDERSTOOD:
        return None


# --- files that name exact versions ---


@dataclass(frozen=True)
class Locked:
    versions: dict[str, set[str]]
    # What is not compared: the project, the members of its workspace, and what comes from a folder or has no version.
    own: frozenset[str]


class _Entries:
    """Collects the packages of one lockfile."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.versions: dict[str, set[str]] = {}
        self.own: set[str] = set()

    def add(self, name: str, version: str | None) -> None:
        if version is None or not _is_exact(self.kind, version):
            self.add_own(name)
        else:
            self.versions.setdefault(_name(self.kind, name), set()).add(version)

    def add_own(self, name: str) -> None:
        self.own.add(_name(self.kind, name))

    def locked(self) -> Locked:
        return Locked(self.versions, frozenset(self.own))


def _lines(text: str) -> list[str]:
    """Without the spaces around them. splitlines() would also end a line inside a quoted text."""
    lines = [line.strip() for line in text.split("\n")]
    if any(line.startswith(("<<<<<<<", ">>>>>>>")) for line in lines):
        raise ValueError("an unresolved merge")
    return lines


_GO_WORD = re.compile(r'"[^"]*"|`[^`]*`|\S+')
_FOLDER = re.compile(r"\.{0,2}/|\.{1,2}\\|[A-Za-z]:")


def _go_statements(text: str) -> Iterator[tuple[str, list[str]]]:
    """Each verb with its words. A block gives its verb to each of its lines."""
    block = None
    for line in _lines(text):
        line = line.split("//")[0].strip()
        if re.fullmatch(r"\w+ ?\( ?\)", line):  # a block without lines
            continue
        if block is None and line.endswith("("):
            block = line[:-1].strip()
        elif block is not None and line == ")":
            block = None
        elif line:
            words = [word.strip('"`') for word in _GO_WORD.findall(line)]
            yield (words[0], words[1:]) if block is None else (block, words)
    if block is not None:
        raise ValueError("a block without an end")


def _go_mod(text: str) -> Locked:
    """A replaced module has the version that it is replaced with, under both names, besides the required one."""
    found = _Entries("golang")
    replaced: list[tuple[list[str], list[str]]] = []
    has_module = False
    for verb, words in _go_statements(text):
        if verb == "module":
            found.add_own(words[0])
            has_module = True
        elif verb == "require":
            name, version = words
            found.add(name, version)
        elif verb == "replace":
            at = words.index("=>")
            replaced.append((words[:at], words[at + 1 :]))
    if not has_module:
        raise ValueError("no module")
    required = {name: set(versions) for name, versions in found.versions.items()}
    for (name, *old), (new, *version) in replaced:
        if old and old[0] not in required.get(name.lower(), old):
            continue  # it replaces a version that is not used
        if _FOLDER.match(new):
            found.versions.pop(name.lower(), None)
            found.add_own(name)
        else:
            found.add(name, version[0])
            found.add(new, version[0])
    return found.locked()


_IN_FOLDER = "node_modules/"


def _npm(text: str) -> Locked:
    data = json.loads(text)
    found = _Entries("npm")
    if data.get("name"):
        found.add_own(data["name"])
    packages, dependencies = data.get("packages"), data.get("dependencies")
    if packages is None and dependencies is None and "lockfileVersion" not in data:
        raise ValueError("no lockfile")
    if packages is not None and not isinstance(packages, dict):
        raise ValueError("expected packages by path")
    for path, entry in (packages or {}).items():
        _, is_installed, folder = path.rpartition(_IN_FOLDER)
        names = {name for name in (entry.get("name"), folder if is_installed else None) if name}  # two for an alias
        for name in names:
            if is_installed and not entry.get("link"):
                found.add(name, entry.get("version"))
            else:
                found.add_own(name)
    waiting = [] if packages else [dependencies or {}]  # the older form
    while waiting:
        for name, entry in waiting.pop().items():
            version = entry.get("version")
            if version is not None and version.startswith("npm:"):
                real, _, version = version.removeprefix("npm:").rpartition("@")
                found.add(real, version)
            found.add(name, version)
            waiting.append(entry.get("dependencies") or {})
    return found.locked()


_TABLE = re.compile(r"(\[\[?)([^\[\]]+)\]\]?(?:\s*#.*)?")
_FIELD = re.compile(r"(name|version|source|type)\s*=\s*(\S.*)")
_STRING = re.compile(r"""(?:"([^"\\]*)"|'([^']*)')(?:\s*#.*)?""")
_NO_PACKAGES = re.compile(r"package\s*=\s*\[\s*\]")
_SOURCE = re.compile(r"\{\s*(\w+)\s*=")
_LOCAL_SOURCES = frozenset({"editable", "virtual", "directory"})


def _string(value: str) -> str:
    match = _STRING.fullmatch(value)
    if match is None:
        raise ValueError("expected a text in quotes")
    return match[1] if match[2] is None else match[2]


def _packages(text: str) -> list[dict[str, str]]:
    """The fields of each [[package]], as they are written, with those of [package.source] as "source.type"."""
    packages: list[dict[str, str]] = []
    table = ""
    is_empty = False
    for line in _lines(text):
        if match := _TABLE.fullmatch(line):
            table = match[2].strip()
            if table == "package" and match[1] == "[[":
                packages.append({})
        elif not table:
            is_empty = is_empty or bool(_NO_PACKAGES.fullmatch(line))
        elif packages and table in ("package", "package.source") and (match := _FIELD.fullmatch(line)):
            packages[-1].setdefault(match[1] if table == "package" else f"source.{match[1]}", match[2])
    if not packages and not is_empty:
        raise ValueError("no packages")
    return packages


def _is_local(name: str, package: dict[str, str]) -> bool:
    """Whether a package comes from a folder and not from a registry."""
    if name == "Cargo.lock":
        return "source" not in package
    if name == "poetry.lock":
        return "source.type" in package and _string(package["source.type"]) == "directory"
    return _SOURCE.match(package["source"])[1] in _LOCAL_SOURCES if "source" in package else False


def _toml(name: str, text: str) -> Locked:
    """Cargo.lock, poetry.lock or uv.lock, line by line: Python 3.10 cannot read TOML, and tools write one form."""
    found = _Entries(LOCKFILE_KINDS[name])
    for package in _packages(text):
        own_name = _string(package["name"])
        version = _string(package["version"]) if "version" in package else None
        found.add(own_name, None if _is_local(name, package) else version)
    return found.locked()


def read_lockfile(name: str, text: str) -> Locked | None:
    """The versions in a file whose name is in LOCKFILE_KINDS. None if evgraph does not understand all it needs."""
    text = text.removeprefix("\ufeff")
    try:
        if name == "go.mod":
            return _go_mod(text)
        return _npm(text) if LOCKFILE_KINDS[name] == "npm" else _toml(name, text)
    except _NOT_UNDERSTOOD:
        return None


# --- the comparison ---


@dataclass(frozen=True)
class SbomCompared:
    kind: str
    agree: int
    other_version: tuple[str, ...]  # "name version" as in the SBOM: the lockfile has the name with other versions
    not_locked: tuple[str, ...]  # the same: the lockfile has no entry with the name
    no_version: int  # names without an exact version in the SBOM


def compare_sbom(sbom: Sbom, locked: dict[str, Locked]) -> list[SbomCompared]:
    """One answer for each package type that both have. `locked` holds one lockfile for each type.

    The project itself, the members of its workspace and Go's standard library are left out.
    """
    answers = []
    for kind, lock in locked.items():
        versions = {name: {_version(kind, each) for each in found} for name, found in lock.versions.items()}
        agree: set[tuple[str, object]] = set()
        other: dict[tuple[str, object], str] = {}
        missing: dict[tuple[str, object], str] = {}
        no_version = 0
        for name, version in sorted(sbom.parts.get(kind, ()), key=lambda part: (part[0], part[1] or "")):
            if name in lock.own or (kind == "golang" and name in _GO_STANDARD_LIBRARY):
                continue
            if (kind, name) in sbom.own and name not in versions:
                continue
            if version is None:
                no_version += 1
                continue
            part = name, _version(kind, version)
            if name not in versions:
                missing.setdefault(part, f"{name} {version}")
            elif part[1] in versions[name]:
                agree.add(part)
            else:
                other.setdefault(part, f"{name} {version}")
        if agree or other or missing or no_version:
            answers.append(SbomCompared(kind, len(agree), tuple(other.values()), tuple(missing.values()), no_version))
    return answers
