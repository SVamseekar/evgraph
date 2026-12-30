"""Reads version, build, lock and owner files, and names of release files. Pure functions.

Every reader takes linear time, because the text comes from elsewhere.
"""

from __future__ import annotations

import re

LOCKFILES = frozenset(
    {
        "package-lock.json",
        "npm-shrinkwrap.json",
        "yarn.lock",
        "pnpm-lock.yaml",
        "Cargo.lock",
        "uv.lock",
        "poetry.lock",
        "Pipfile.lock",
        "pdm.lock",
        "Gemfile.lock",
        "composer.lock",
        "go.sum",
    }
)
VERSION_FILES = frozenset({".python-version", ".nvmrc", ".tool-versions", "rust-toolchain.toml", "go.mod"})
BUILD_FILES = frozenset({"Makefile", "CMakeLists.txt", "meson.build", "configure.ac"})
OWNER_FILES = (".github/CODEOWNERS", "CODEOWNERS", "docs/CODEOWNERS")  # GitHub uses the first of these
C_ENDINGS = (".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx")

_EXACT = r"[0-9]+\.[0-9]+\.[0-9]+"  # three numbers, so "latest", "stable" and "3.12" do not count
_MAX_VERSION_LINE = 200  # no real line that names a version is longer

# Option -> the forms that switch the protection on, in the order they are reported.
_OPTIONS = {
    "-D_FORTIFY_SOURCE": r"-D_FORTIFY_SOURCE=[1-9]\d*",
    "-D_GLIBCXX_ASSERTIONS": r"-D_GLIBCXX_ASSERTIONS(?:=[1-9]\d*)?",
    "-D_LIBCPP_HARDENING_MODE": r"-D_LIBCPP_HARDENING_MODE=_LIBCPP_HARDENING_MODE_(?!NONE)\w+",
    "-fstack-protector-strong": r"-fstack-protector-strong",
    "-fstack-clash-protection": r"-fstack-clash-protection",
    "-fcf-protection": r"-fcf-protection(?:=(?!none)\w+)?",
    "-mbranch-protection": r"-mbranch-protection=(?!none)\S+",
    "-fPIE -pie": None,  # counts only when both words are there
    "-Wl,-z,relro": r"-z,relro",
    "-Wl,-z,now": r"-z,now",
    "-Wl,-z,noexecstack": r"-z,noexecstack",
    "-ftrivial-auto-var-init": r"-ftrivial-auto-var-init=(?!uninitialized)\w+",
    "-fhardened": r"-fhardened",
}
_OPTION_FORMS = {option: re.compile(form) for option, form in _OPTIONS.items() if form}

# Signatures come first, so that "checksums.txt.asc" is a signature.
_RELEASE_FILES = (
    ("signature-file", re.compile(r"\.(?:asc|sig|minisig|sigstore|sigstore\.json)\Z")),
    ("sbom-file", re.compile(r"\.(?:spdx|sbom|(?:spdx|cdx|cyclonedx|sbom|bom|syft)\.json|cdx\.xml)\Z"
                             r"|\A(?:bom|sbom|sbom-.*)\.json\Z|-sbom\.json\Z")),
    ("checksum-file", re.compile(r"checksums|sha256sums|sha512sums|\.(?:sha256|sha512|sha256sum)\Z|\Asha256\.sum\Z")),
)


def _version(name: str, line: str) -> tuple[str, str] | None:
    """(tool, version) when the line of this file names an exact version."""
    if name == ".python-version" and re.fullmatch(rf"(?:[a-z]+-?)?{_EXACT}(?:(?:a|b|rc)[0-9]+)?", line):
        return "Python", line
    if name == ".nvmrc" and re.fullmatch(rf"v?{_EXACT}", line):
        return "Node.js", line
    if name == ".tool-versions":
        words = line.split()
        # The pattern for the tool's name keeps an email address out.
        if len(words) > 1 and re.fullmatch(r"[\w.+-]+", words[0]) and re.fullmatch(rf"v?{_EXACT}", words[1]):
            return words[0], words[1]
    if name == "rust-toolchain.toml":
        match = re.fullmatch(rf"""channel\s*=\s*["']({_EXACT})(?:-[\w-]+)?["']""", line)
        if match:
            return "Rust", match[1]
    if name == "go.mod":
        match = re.fullmatch(rf"toolchain\s+(go{_EXACT})", line)
        if match:
            return "Go", match[1]
    return None


def exact_versions(name: str, text: str) -> tuple[str, ...]:
    """The exact tool versions a version file names, each as "<tool> <version>"."""
    found: dict[str, None] = {}
    for line in text.removeprefix("\ufeff").splitlines():
        line = line.split("#")[0].split("//")[0].strip()
        version = _version(name, line) if len(line) <= _MAX_VERSION_LINE else None
        if version:
            found[" ".join(version)] = None
    return tuple(found)


def _words(name: str, text: str) -> set[str]:
    """The words of a build file outside comments, with "-Wl," lists taken apart."""
    # "@#" and "-#" start a comment in a recipe of a Makefile.
    comment = r"(^|\s)(?:#|dnl\b).*" if name == "configure.ac" else r"(^|\s)[@+-]*#.*"
    found: set[str] = set()
    for word in re.split(r"[\s\"'()\[\];]+", re.sub(comment, "", text, flags=re.MULTILINE)):
        word = re.sub(r"^\w+[+:?]?=(?=-)", "", word).strip(",").removeprefix("-Wp,")  # "CFLAGS=-x" is "-x"
        if word.startswith("-Wl,"):
            found.update(f"-z,{value}" for value in re.findall(r"(?<=,)-z,(\w+)", word))
        else:
            found.add(word)
    return found


def compiler_options(name: str, text: str) -> tuple[str, ...]:
    """The safety options a build file names."""
    words = _words(name, text)
    found = {option for option, form in _OPTION_FORMS.items() if any(map(form.fullmatch, words))}
    if {"-fPIE", "-pie"} <= words:
        found.add("-fPIE -pie")
    return tuple(option for option in _OPTIONS if option in found)


def count_owners(text: str) -> int:
    """How many different owners a CODEOWNERS file names. Who they are is not kept."""
    owners: set[str] = set()
    for line in text.removeprefix("\ufeff").splitlines():
        words = re.split(r"(?:^|\s)#", line, maxsplit=1)[0].split()
        owners.update(
            word.lower() for word in words[1:] if re.fullmatch(r"@[\w-]+(/[\w.-]+)?|[^\s@]+@[^\s@]+", word)
        )
    return len(owners)


def release_file_kind(name: str) -> str | None:
    """What a file attached to a release is, going by its name."""
    name = name.lower()
    return next((kind for kind, form in _RELEASE_FILES if form.search(name)), None)
