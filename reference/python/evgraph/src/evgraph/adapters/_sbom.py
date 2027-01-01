"""Reads the components of an SBOM and the versions in a lockfile, and compares them. Pure functions.

The files come from strangers, so every reader takes linear time. A file that is not understood as a whole gives
None: a part of it could show a disagreement that is not there.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterator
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
_OTHER_LOCKFILE_KINDS = {
    "yarn.lock": "npm",
    "pnpm-lock.yaml": "npm",
    "bun.lock": "npm",
    "bun.lockb": "npm",
    "Pipfile.lock": "pypi",
    "pdm.lock": "pypi",
}
_PYLOCK = re.compile(r"pylock(?:\.[A-Za-z0-9_-]+)?\.toml")

_MAX_NAME = 300  # no real name or version is longer
_NOT_UNDERSTOOD = (ValueError, TypeError, LookupError, AttributeError, RecursionError)
_GO_STANDARD_LIBRARY = frozenset({"std", "stdlib"})


def lockfile_kind(name: str) -> str | None:
    """The package type that a file of this name locks, or None if evgraph compares none of its types."""
    if _PYLOCK.fullmatch(name):
        return "pypi"
    return LOCKFILE_KINDS.get(name) or _OTHER_LOCKFILE_KINDS.get(name)


# --- names and versions ---

_SEMANTIC = re.compile(r"v?\d+\.\d+\.\d+(?:[-+][\w.+-]*)?")
_PYTHON = re.compile(r"v?\d[\w.!+-]*")


def _name(kind: str, name: str) -> str:
    """The name as it is compared: some package types take several spellings for the same name."""
    if kind == "pypi":
        return re.sub(r"[-_.]+", "-", name).lower()
    if kind == "golang":
        name = name.replace("#", "/")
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
    public = re.sub(r"\A0+!", "", public)  # the epoch that a version without one has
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
    # Package type to name and version, as the SBOM writes them. None: no exact version. In the name of a Go module "#"
    # stands before what can be the end of the module path, or a package in the module.
    parts: dict[str, set[tuple[str, str | None]]]
    own: frozenset[tuple[str, str]]  # package type and name, as it is compared, of what the SBOM is about


_ADDRESS = re.compile(
    r"pkg:/{0,2}(golang|npm|cargo|pypi)/(@?[^@?#]+)(?:@([^?#]*))?(?:\?([^#]*))?(?:#(.*))?", re.IGNORECASE | re.DOTALL
)


def _part(address: object, stated: object) -> tuple[str, str, str | None] | None:
    """Package type, name and version of a component. None if evgraph does not compare its type.

    `stated` is the version that stands beside the address. It counts if the address has no exact one.
    """
    match = _ADDRESS.fullmatch(address) if isinstance(address, str) else None
    if match is None:
        return None
    kind, name, version = match[1].lower(), unquote(match[2]).strip("/"), unquote(match[3] or "").strip()
    if not _is_exact(kind, version) and isinstance(stated, str):
        version = stated.strip()
    if kind == "golang" and match[5] and name not in _GO_STANDARD_LIBRARY and "type=package" not in (match[4] or ""):
        name += "#" + unquote(match[5]).strip("/")
    if not name or len(name) > _MAX_NAME:
        return None
    return kind, name, version if _is_exact(kind, version) else None


def _components(top: list) -> Iterator[dict]:
    """The components of CycloneDX, with those inside others."""
    waiting = list(top)
    while waiting:
        component = waiting.pop()
        waiting += component.get("components") or []
        yield component


def _addressed(part: dict) -> tuple[object, object]:
    return part.get("purl"), part.get("version")


def _cyclonedx(data: dict) -> tuple[list, list]:
    about = (data.get("metadata") or {}).get("component")
    return (
        [_addressed(each) for each in _components(data.get("components") or []) if each.get("type") != "file"],
        [_addressed(each) for each in _components([about] if about else [])],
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
            (ref.get("referenceLocator"), package.get("versionInfo"))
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
        addresses, own = [_addressed(artifact) for artifact in data["artifacts"]], []
    else:
        return None
    parts: dict[str, set[tuple[str, str | None]]] = {}
    for kind, name, version in filter(None, (_part(*each) for each in addresses)):
        parts.setdefault(kind, set()).add((name, version))
    about = filter(None, (_part(*each) for each in own))
    return Sbom(parts, frozenset((kind, _name(kind, name)) for kind, name, _ in about))


def read_sbom(text: str) -> Sbom | None:
    """The components of an SBOM in the JSON of CycloneDX, SPDX 2 or Syft. None for anything else."""
    try:
        return _read_sbom(json.loads(text.removeprefix("\ufeff")))
    except _NOT_UNDERSTOOD:
        return None


# --- files that name exact versions ---


@dataclass(frozen=True)
class Locked:
    """The names are written as they are compared."""

    versions: dict[str, set[str]]
    own: frozenset[str]  # the project, and the members of its workspace
    # Name and version of what the file does not settle: a package from a folder or without an exact version, with None
    # for every version, and the required version of a Go module that is replaced.
    unclear: frozenset[tuple[str, str | None]] = frozenset()
    # Name and version of each crate in a folder. Cargo.lock does not tell whether it is a member of the workspace, so
    # its name is among `own` and `unclear`: in this version it is left out, in another one it is not compared.
    local: frozenset[tuple[str, str]] = frozenset()


class _Entries:
    """Collects the packages of one lockfile."""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self.versions: dict[str, set[str]] = {}
        self.own: set[str] = set()
        self.unclear: set[tuple[str, str | None]] = set()
        self.local: set[tuple[str, str]] = set()

    def add(self, name: str, version: str | None) -> None:
        if version is None or not _is_exact(self.kind, version):
            self.add_unclear(name)
        else:
            self.versions.setdefault(_name(self.kind, name), set()).add(version)

    def add_own(self, name: str) -> None:
        self.own.add(_name(self.kind, name))

    def add_unclear(self, name: str, version: str | None = None) -> None:
        self.unclear.add((_name(self.kind, name), version))

    def locked(self) -> Locked:
        return Locked(self.versions, frozenset(self.own), frozenset(self.unclear), frozenset(self.local))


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


def _replace(found: _Entries, replaced: dict[str, dict[str | None, list[str]]]) -> None:
    """Puts the new versions in the place of the replaced ones.

    A replacement that names a version goes before the one for all others. What replaces a module is not replaced again.
    """
    used: list[tuple[str, set[str], bool, list[str]]] = []
    for name, targets in replaced.items():  # first all that goes, because a new version can equal an old one
        required = found.versions.pop(name, set())
        rest = required - targets.keys()
        for old, target in targets.items():
            if not required or (rest if old is None else old in required):
                used.append((name, rest if old is None else {old}, old is None, target))
        if rest and None not in targets:
            found.versions[name] = rest
    for name, gone, is_for_all, (new, *version) in used:
        is_folder = _FOLDER.match(new) is not None
        if is_folder and is_for_all:
            found.add_unclear(name)
            continue
        for old in gone:
            found.add_unclear(name, old)
        if not is_folder:
            found.add(name, version[0])
            found.add(new, version[0])
    for name in replaced:
        if name not in found.versions:  # all its versions come from a folder
            found.add_unclear(name)


def _go_mod(text: str) -> Locked:
    """A replaced module has the version that it is replaced with, under both names."""
    found = _Entries("golang")
    replaced: dict[str, dict[str | None, list[str]]] = {}  # by name, and by version, which is None for all others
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
            name, *old = words[:at]
            replaced.setdefault(name.lower(), {})[old[0] if old else None] = words[at + 1 :]
    if not has_module:
        raise ValueError("no module")
    _replace(found, replaced)
    return found.locked()


_IN_FOLDER = "node_modules/"
_ARCHIVE = (".tgz", ".tar.gz", ".tar")
_MAX_PATTERNS = 100
_WORKSPACE = re.compile(r"(?:\./)?((?:[\w@.-]+/)*)(\*\*?)|(?:\./)?([\w@.-]+(?:/[\w@.-]+)*)")


def _members(workspaces: object) -> Callable[[str], bool]:
    """Whether a folder is surely one of the workspace, by the patterns that package.json has for them.

    Evgraph knows "a/b", "a/*" and "a/**". Another form can take folders out again, so with one of them it is not sure.
    """
    if isinstance(workspaces, dict):
        workspaces = workspaces.get("packages")
    whole, parents, starts = set(), set(), []
    for pattern in workspaces if isinstance(workspaces, list) else []:
        match = _WORKSPACE.fullmatch(pattern) if isinstance(pattern, str) else None
        if match is None or len(starts) == _MAX_PATTERNS:
            return lambda folder: False
        if match[3]:
            whole.add(match[3])
        elif match[2] == "*":
            parents.add(match[1])
        else:
            starts.append(match[1])

    first = tuple(starts)

    def is_member(folder: str) -> bool:
        if any(part.startswith(".") for part in folder.split("/")):  # hidden, or outside of the repository
            return False
        parent, slash, _ = folder.rpartition("/")
        return folder in whole or parent + slash in parents or folder.startswith(first)

    return is_member


def _is_from_folder(entry: dict) -> bool:
    resolved = entry.get("resolved") or ""
    return bool(entry.get("link")) or (resolved.startswith("file:") and not resolved.endswith(_ARCHIVE))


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
    is_member = _members((packages or {}).get("", {}).get("workspaces"))
    for path, entry in (packages or {}).items():
        _, is_installed, folder = path.rpartition(_IN_FOLDER)
        if not is_installed:  # the project, or a folder that an installed link leads to
            if entry.get("name") and (not path or is_member(path)):
                found.add_own(entry["name"])
            continue
        for name in {folder, entry.get("name") or folder}:  # two for an alias
            if not _is_from_folder(entry):
                found.add(name, entry.get("version"))
            elif is_member(entry.get("resolved") or ""):
                found.add_own(name)
            else:
                found.add_unclear(name)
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
_SOURCE = re.compile(r"""\{\s*(\w+)\s*=\s*["']([^"']*)""")
_FOLDER_SOURCES = frozenset({"editable", "virtual", "directory"})


def _string(value: str) -> str:
    match = _STRING.fullmatch(value)
    if match is None:
        raise ValueError("expected a text in quotes")
    return match[1] if match[2] is None else match[2]


def _packages(text: str) -> tuple[list[dict[str, str]], set[str]]:
    """The fields of each [[package]], as they are written, and the members of the workspace that uv.lock names.

    A field of [package.source] has a name such as "source.type".
    """
    packages: list[dict[str, str]] = []
    members: set[str] = set()
    table = ""
    is_empty = in_members = False
    for line in _lines(text):
        if match := _TABLE.fullmatch(line):
            table = match[2].strip()
            if table == "package" and match[1] == "[[":
                packages.append({})
        elif table == "manifest":
            in_members = in_members or re.match(r"members\s*=", line) is not None
            if in_members:
                members.update(re.findall(r'"([^"]+)"', line))
                in_members = not line.endswith("]")
        elif not table:
            is_empty = is_empty or bool(_NO_PACKAGES.fullmatch(line))
        elif packages and table in ("package", "package.source") and (match := _FIELD.fullmatch(line)):
            packages[-1].setdefault(match[1] if table == "package" else f"source.{match[1]}", match[2])
    if not packages and not is_empty:
        raise ValueError("no packages")
    return packages, members


def _folder(name: str, package: dict[str, str]) -> str | None:
    """The folder that a package comes from, or None if it comes from elsewhere. Only uv.lock always names it."""
    if name == "Cargo.lock":
        return None if "source" in package else ""
    if name == "poetry.lock":
        return "" if _string(package.get("source.type", '""')) == "directory" else None
    if "source" not in package:
        return None
    source, value = _SOURCE.match(package["source"]).groups()
    return value if source in _FOLDER_SOURCES else None


def _toml(name: str, text: str) -> Locked:
    """Cargo.lock, poetry.lock or uv.lock, line by line: Python 3.10 cannot read TOML, and tools write one form."""
    found = _Entries(LOCKFILE_KINDS[name])
    packages, members = _packages(text)
    for package in packages:
        package_name = _string(package["name"])
        version = _string(package["version"]) if "version" in package else None
        folder = _folder(name, package)
        if folder is None:
            found.add(package_name, version)
        elif folder == "." or package_name in members:
            found.add_own(package_name)
        else:
            found.add_unclear(package_name)
            if name == "Cargo.lock":
                found.add_own(package_name)
                if version is not None:
                    found.local.add((package_name, version))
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
    other_version: tuple[tuple[str, str], ...]  # name and version as in the SBOM: the lockfile has only other versions
    not_locked: tuple[tuple[str, str], ...]  # the same: the lockfile has no entry with the name
    no_version: int  # names for which the SBOM has no exact version
    not_compared: int  # components whose version the lockfile does not settle


class _Comparison:
    """The components of one package type against one lockfile."""

    def __init__(self, kind: str, lock: Locked, about: set[str]) -> None:
        self.kind = kind
        self.lock = lock
        self.about = about
        self.versions = {name: {_version(kind, each) for each in found} for name, found in lock.versions.items()}
        self.unclear = {name for name, _ in lock.unclear}
        self.unclear_versions = {(name, _version(kind, each)) for name, each in lock.unclear if each is not None}
        self.local = {(name, _version(kind, each)) for name, each in lock.local}

    def _is_locked(self, name: str, version: str | None) -> bool:
        return version is not None and _version(self.kind, version) in self.versions.get(name, ())

    def name(self, name: str, version: str | None) -> str:
        """The name as it is compared, without what stands behind "#" if the module is known only like that."""
        whole = _name(self.kind, name)
        if self.kind != "golang" or "#" not in name or whole in self.versions or whole in self.unclear:
            return whole
        module, shortest = whole, name.index("#")
        while not self._is_known(module, version):
            if len(module) <= shortest:
                return whole
            module = module.rpartition("/")[0]
        return module

    def _is_known(self, module: str, version: str | None) -> bool:
        if module in self.lock.own or (module, None) in self.lock.unclear:
            return True
        if module in self.about and module not in self.versions:
            return True
        return self._is_locked(module, version)

    def is_left_out(self, name: str, version: str | None) -> bool:
        """Whether it is the project, a member of its workspace or Go's standard library, and nothing else."""
        if self.kind == "golang" and name in _GO_STANDARD_LIBRARY:
            return True
        if name in self.versions:
            return False
        if name in self.lock.own and (name not in self.unclear or version is None or name in self.about):
            return True
        if name in self.about and name not in self.unclear:
            return True
        return version is not None and (name, _version(self.kind, version)) in self.local

    def judge(self, name: str, version: str) -> str:
        """"agree", "other", "missing" or "open"."""
        if self._is_locked(name, version):
            return "agree"
        if name in self.lock.own or (name, None) in self.lock.unclear:
            return "open"
        if (name, _version(self.kind, version)) in self.unclear_versions:
            return "open"
        return "other" if name in self.versions else "missing"


def _compare(kind: str, parts: set[tuple[str, str | None]], lock: Locked, about: set[str]) -> SbomCompared | None:
    comparison = _Comparison(kind, lock, about)
    found: dict[str, dict[tuple[str, object], tuple[str, str]]] = {"agree": {}, "other": {}, "missing": {}, "open": {}}
    with_version, without = set(), set()
    for spelled, version in sorted(parts, key=lambda part: (_name(kind, part[0]), part[0], part[1] or "")):
        name = comparison.name(spelled, version)
        if version is not None:
            with_version.add(name)
        if comparison.is_left_out(name, version):
            continue
        if version is None:
            without.add(name)
        else:
            found[comparison.judge(name, version)].setdefault((name, _version(kind, version)), (spelled, version))
    without -= with_version
    if not without and not any(found.values()):
        return None
    return SbomCompared(
        kind=kind,
        agree=len(found["agree"]),
        other_version=tuple(found["other"].values()),
        not_locked=tuple(found["missing"].values()),
        no_version=len(without),
        not_compared=len(found["open"]),
    )


def compare_sbom(sbom: Sbom, locked: dict[str, Locked]) -> list[SbomCompared]:
    """One answer for each package type that both have. `locked` holds one lockfile for each type.

    The project itself, the members of its workspace and Go's standard library are left out, unless the lockfile has
    the name from elsewhere too.
    """
    answers = (
        _compare(kind, sbom.parts.get(kind, set()), lock, {name for of_kind, name in sbom.own if of_kind == kind})
        for kind, lock in locked.items()
    )
    return [answer for answer in answers if answer is not None]
