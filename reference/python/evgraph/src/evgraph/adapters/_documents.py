"""Recognizes documents by their file name or a heading. Pure functions that open nothing.

Words in ordinary text prove nothing, and headings inside code blocks or comments do not count.
Every reader takes linear time, because the text comes from elsewhere.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable, Iterator
from dataclasses import dataclass

# Kind -> phrases, looked for in file names and headings.
DOCUMENTS: dict[str, tuple[str, ...]] = {
    "security-policy": ("security policy", "reporting a vulnerability", "vulnerability disclosure"),
    "threat-model": ("threat model",),
    "security-requirements": ("security requirements",),
    "secure-coding-standard": ("secure coding",),
    "code-review-rule": ("code review",),
    "security-test-plan": ("security testing", "security test plan", "fuzzing"),
    "security-tool-list": ("security tools",),
    "security-criteria": ("security criteria",),
    "secure-settings": ("hardening", "secure configuration", "security settings"),
    "style-guide": ("style guide", "coding style", "code style", "coding standard"),
}

MAX_HEADING = 300

_POLICY = "security-policy"
_DECISION = "security-decision-record"
_DECISION_FOLDERS = {"adr", "adrs", "decisions"}
_DECISION_WORDS = ("security", "vulnerability", "threat")
# GitHub's own SECURITY.md holds this sentence until someone writes the part that matters.
_TEMPLATE_SENTENCE = "Use this section to tell people how to report a vulnerability."

_MARKDOWN_ENDINGS = {".md", ".markdown"}
_TEXT_ENDINGS = _MARKDOWN_ENDINGS | {".rst", ".adoc", ".txt", ""}
_UNREAD_ENDINGS = _TEXT_ENDINGS | {".pdf", ".doc", ".docx", ".odt", ".htm", ".html"}
# Where a file named only SECURITY is a security policy.
_POLICY_FOLDERS = ([], [".github"], ["docs"], ["doc"])
_TREES = {"docs", "doc"} | _DECISION_FOLDERS
_CHANGELOGS = {"changelog", "changelogs", "changes", "history", "news", "releasenotes"}

_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)$")
_ATX = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*))?$")
_SETEXT = re.compile(r" {0,3}(=+|-+)[ \t]*$")
_NO_PARAGRAPH = re.compile(r" {4}|\t| {0,3}(?:[-*+>|]|\d+[.)])")
_RST_UNDERLINE = re.compile(r"([^\w\s])\1{2,}[ \t]*$")
_MAX_LEVEL = 6
_LINK = re.compile(r"!?\[([^\[\]]*)\](?:\([^()]*\)|\[[^\[\]]*\])")

_URL = re.compile(r"https?://", re.IGNORECASE)
# It ends at the next "/", which every later "http://" holds, so reading all of them stays linear.
_AUTHORITY = re.compile(r"[^\s/?#<>\"`]*")
# A host, perhaps with a port. What follows must not be able to belong to a longer name or to a user name.
_HOST = re.compile(r"(\[[0-9A-Fa-f:.]+\]|[\w.-]+)(?::\d+)?(?![\w@%:])")


@dataclass(frozen=True)
class Section:
    heading: str
    text: str  # the lines below it, up to the next heading of the same or a higher level

    @property
    def has_text(self) -> bool:
        # Lines that start with "\0" are the headings below this one.
        return any(re.search(r"\w", line) for line in self.text.splitlines() if not line.startswith("\0"))


@dataclass(frozen=True)
class Match:
    kind: str
    path: str
    state: str  # found, empty, template, not-opened or elsewhere
    heading: str | None = None
    hosts: tuple[str, ...] = ()


def _uncomment(line: str, inside: bool) -> tuple[str, bool]:
    """The line without HTML comments, and whether a comment goes on after it."""
    kept: list[str] = []
    at = 0
    while True:
        if inside:
            end = line.find("-->", at)
            if end < 0:
                return "".join(kept), True
            at, inside = end + 3, False
        start = line.find("<!--", at)
        if start < 0:
            return "".join(kept) + line[at:], False
        kept.append(line[at:start])
        at, inside = start + 4, True


# Both readers yield a line of text as a str and a heading as (level, heading).
# A heading of None means that the line yielded before was the heading.


def _markdown(lines: list[str]) -> Iterator[str | tuple[int, str | None]]:
    fence, comment, previous = None, False, ""
    for line in lines:
        if fence is not None:
            match = _FENCE.match(line)
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
                fence = None
            else:
                yield line
            previous = ""
            continue
        line, comment = _uncomment(line, comment)
        match = _FENCE.match(line)
        if match and not (match[1][0] == "`" and "`" in match[2]):
            fence, previous = match[1], ""
            continue
        match = _ATX.match(line)
        if match:
            yield len(match[1]), (match[2] or "").rstrip().rstrip("#").rstrip()
            previous = ""
            continue
        match = _SETEXT.match(line)
        if match and previous:
            yield (1 if match[1][0] == "=" else 2), None
            previous = ""
            continue
        yield line
        previous = line if line.strip() and not _NO_PARAGRAPH.match(line) else ""


def _restructured(lines: list[str]) -> Iterator[str | tuple[int, str | None]]:
    levels: dict[str, int] = {}  # underline style -> level, in the order of first use
    comment, before = False, ""
    for number, line in enumerate(lines):
        if comment and (not line.strip() or line[0] in " \t"):
            continue
        comment = (
            line.startswith("..")
            and (len(line) == 2 or line[2] == " ")
            and "::" not in line
            and not line.startswith(".. _")
        )
        if comment:
            continue
        if (
            _RST_UNDERLINE.match(line)
            and re.search(r"\w", before)
            and before[0] not in " \t"
            and len(line.rstrip()) >= len(before.rstrip())
        ):
            overlined = number > 1 and lines[number - 2].rstrip() == line.rstrip()
            style = line[0] * (2 if overlined else 1)
            # The cap keeps a file with thousands of styles from taking quadratic time.
            yield levels.setdefault(style, min(len(levels) + 1, _MAX_LEVEL)), None
            before = ""
            continue
        yield line
        before = line


def _parse(text: str, restructured: bool) -> tuple[Section, list[Section]]:
    """The whole file as one section without a heading, and its sections."""
    lines = text.removeprefix("\ufeff").splitlines()
    if not restructured and lines and lines[0].rstrip() == "---":  # front matter: its "#" lines are comments
        end = next((n for n, line in enumerate(lines[1:], 1) if line.rstrip() in ("---", "...")), None)
        lines = lines if end is None else lines[end + 1 :]
    parts: list[tuple[int, str, list[str]]] = [(0, "", [])]  # level, heading, own lines
    for item in _restructured(lines) if restructured else _markdown(lines):
        if isinstance(item, str):
            parts[-1][2].append(item)
            continue
        level, heading = item
        if heading is None:
            heading = parts[-1][2].pop()
        parts.append((level, heading.strip()[:MAX_HEADING], []))
    whole = list(parts[0][2])
    found = []
    for n, (level, heading, own) in enumerate(parts[1:], 1):
        whole += ["\0" + heading, *own]
        below = list(own)
        for at in range(n + 1, len(parts)):
            deeper_level, deeper_heading, deeper_own = parts[at]
            if deeper_level <= level:
                break
            below += ["\0" + deeper_heading, *deeper_own]
        found.append(Section(heading, "\n".join(below)))
    return Section("", "\n".join(whole)), found


def sections(text: str, restructured: bool = False) -> list[Section]:
    """The sections of Markdown text, or of reStructuredText."""
    return _parse(text, restructured)[1]


def plain(value: str) -> str:
    """Lower case, one space between words. '-', '_' and spaces make no difference."""
    value = _LINK.sub(r"\1", value[:MAX_HEADING])
    return " ".join(re.sub(r"[-_\s]+", " ", re.sub(r"[`*]", "", value)).lower().split())


def _phrase_text(value: str) -> str:
    # A "Content Security Policy" is a browser setting, not a security policy.
    return plain(value).replace("content security policy", "")


def _any_of(phrases: Iterable[str]) -> re.Pattern[str]:
    """Matches any of the phrases, each from the start of a word."""
    return re.compile(rf"(?<!\w)(?:{'|'.join(map(re.escape, phrases))})")


def holds(phrase: str, value: str) -> bool:
    return _any_of((phrase,)).search(_phrase_text(value)) is not None


_KIND_PATTERNS = {kind: _any_of(phrases) for kind, phrases in DOCUMENTS.items()}
_ANY_PHRASE = _any_of(phrase for phrases in DOCUMENTS.values() for phrase in phrases)
_DECISION_PATTERN = _any_of(_DECISION_WORDS)


def _split(path: str) -> tuple[list[str], str, str]:
    """The folders, the name without its ending and the ending, all in lower case."""
    *folders, name = path.lower().split("/")
    stem, ending = posixpath.splitext(name)
    return folders, stem, ending


def _is_changelog(folders: list[str], stem: str) -> bool:
    return any(re.sub(r"[-_ ]", "", name) in _CHANGELOGS for name in (*folders, stem))


def is_searched(path: str) -> bool:
    """Whether the path is in a place that is searched and is no changelog."""
    folders, stem, _ = _split(path)
    in_place = not folders or folders == [".github"] or folders[0] in _TREES
    return in_place and not _is_changelog(folders, stem)


def wants_text(path: str) -> bool:
    return is_searched(path) and _split(path)[2] in _TEXT_ENDINGS


def _name_kinds(path: str) -> list[str]:
    folders, stem, ending = _split(path)
    name = _phrase_text(stem)
    kinds = [kind for kind, pattern in _KIND_PATTERNS.items() if pattern.search(name)]
    if stem == "security" and ending in _TEXT_ENDINGS and folders in _POLICY_FOLDERS:
        kinds.insert(0, _POLICY)
    return kinds


def _hosts(text: str, repo: str) -> tuple[str, ...]:
    """The hosts of the links in the text, without user names and ports. Links to the repository are left out."""
    own = re.compile(rf"/{re.escape(repo)}(?:\.git)?(?![\w-]|\.\w)", re.IGNORECASE)
    hosts: dict[str, None] = {}
    for url in _URL.finditer(text):
        authority = _AUTHORITY.match(text, url.end())
        match = _HOST.match(authority[0].rpartition("@")[2])
        if match is None:
            continue
        host = match[1].strip("[]").rstrip("._-").lower()
        if host and not (host == "github.com" and own.match(text, authority.end())):
            hosts[host] = None
    return tuple(hosts)


def _state(kind: str, section: Section) -> str:
    if kind == _POLICY and _TEMPLATE_SENTENCE in " ".join(section.text.split()):
        return "template"
    return "found" if section.has_text else "empty"


def match_document(path: str, text: str, repo: str) -> list[Match]:
    """What the file is, at most once per kind. A match by name goes before one by heading."""
    folders, _, ending = _split(path)
    if ending == ".rst" or ending in _MARKDOWN_ENDINGS:
        whole, found = _parse(text, restructured=ending == ".rst")
    else:  # no headings to read; AsciiDoc titles and comments are no text of the file's own
        lines = text.removeprefix("\ufeff").splitlines()
        if ending == ".adoc":
            lines = [line for line in lines if not re.match(r"=+ |//", line)]
        whole, found = Section("", "\n".join(lines)), []

    by_name = _name_kinds(path)
    record = is_searched(path) and not _DECISION_FOLDERS.isdisjoint(folders)
    by_heading: dict[str, Section] = {}

    def keep(kind: str, section: Section) -> None:
        # The first section with text wins over an earlier empty one.
        best = by_heading.get(kind)
        if best is None or (not best.has_text and section.has_text):
            by_heading[kind] = section

    for section in found:
        heading = _phrase_text(section.heading)
        if _ANY_PHRASE.search(heading):
            for kind, pattern in _KIND_PATTERNS.items():
                if pattern.search(heading):
                    keep(kind, section)
        if record and _DECISION_PATTERN.search(heading):
            keep(_DECISION, section)

    matches = []
    for kind in (*DOCUMENTS, _DECISION):
        section = whole if kind in by_name else by_heading.get(kind)
        if section is not None:
            heading = None if kind in by_name else section.heading
            matches.append(Match(kind, path, _state(kind, section), heading, _hosts(section.text, repo)))
    return matches


def match_unread(path: str) -> list[Match]:
    """By name only, for a file in a searched place whose text is not read."""
    if not is_searched(path) or _split(path)[2] not in _UNREAD_ENDINGS:
        return []
    return [Match(kind, path, "not-opened") for kind in _name_kinds(path)]


def match_elsewhere(path: str) -> list[Match]:
    """By name only, for a document outside the searched places."""
    folders, stem, ending = _split(path)
    # Without an ending such a file is more likely a script than a document.
    if is_searched(path) or _is_changelog(folders, stem) or ending not in _TEXT_ENDINGS - {""}:
        return []
    return [Match(kind, path, "elsewhere") for kind in _name_kinds(path)]
