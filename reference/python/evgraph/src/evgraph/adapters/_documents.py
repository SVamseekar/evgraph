"""Recognizes documents by their file name or a heading. Pure functions that open nothing.

Words in ordinary text prove nothing, and headings inside code blocks or comments do not count.
Every reader takes linear time, because the text comes from elsewhere.
"""

from __future__ import annotations

import posixpath
import re
from collections import deque
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from functools import cached_property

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
# The word, perhaps followed by a version or "old": "CHANGELOG-2.x", "release_notes", not "changes-we-need".
_CHANGELOG = re.compile(
    r"(?:change[-_ ]?logs?|changes|history|news|release[-_ ]?notes)(?:[-_. ]*(?:old|v?\d+(?:[-_.](?:\d+|x))*))?"
)

_FENCE = re.compile(r" {0,3}(`{3,}|~{3,})(.*)$")
_ATX = re.compile(r" {0,3}(#{1,6})(?:[ \t]+(.*))?$")
_SETEXT = re.compile(r" {0,3}(=+|-+)[ \t]*$")
_NO_PARAGRAPH = re.compile(r" {4}|\t| {0,3}(?:[-*+>|]|\d+[.)])")
_RST_UNDERLINE = re.compile(r"([^\w\s])\1{2,}[ \t]*$")
_MAX_LEVEL = 6
# "[//]: # (hidden)" defines a link that nobody can use. It is a usual way to write a comment.
_COMMENT_LINE = re.compile(r""" {0,3}\[[^\[\]]+\]:[ \t]*(?:#|<>)(?:[ \t]+(?:\(.*\)|".*"|'.*'))?[ \t]*$""")
_PRE = re.compile(r" {0,3}<pre(?![\w-])", re.IGNORECASE)
_LINK = re.compile(r"!?\[([^\[\]]*)\](?:\([^()]*\)|\[[^\[\]]*\])")
_TAG = re.compile(r"<[^<>]*>")
_BARE_URL = re.compile(r"https?://\S*", re.IGNORECASE)

_URL = re.compile(r"https?://", re.IGNORECASE)
# It ends at the next "/", which every later "http://" holds, so reading all of them stays linear.
_AUTHORITY = re.compile(r"[^\s/?#<>\"`]*")
# The ")" that closes the target of a Markdown link, before more of a link. No user name holds a bracket.
_LINK_END = re.compile(r"\)(?=!?\[|\])")
# A host, perhaps with a port. It is matched as far as it goes, and what follows is checked apart, so
# that no shorter match is ever taken: a part of "jo.smith%40corp.com" would be a part of a user name.
_HOST = re.compile(r"(\[[0-9A-Fa-f:.]+\]|[\w.-]+)(?::\d+)?")
_PUNCTUATION = re.compile(r"[.,;:!?'*~|)\]}\\]*")
_USER_SIGNS = tuple("!$&'*+,;=~()")  # they can stand in a user name, and also follow a link in prose


@dataclass(frozen=True)
class Section:
    heading: str
    text: str  # the lines below it, up to the next heading of the same or a higher level

    @cached_property  # asked again for every later heading of the same kind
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


def _code_spans(line: str) -> Iterator[tuple[int, int]]:
    """Where each run of backticks starts, and where the code span it could open ends."""
    runs = [run.span() for run in re.finditer("`+", line)]
    closing: dict[int, int] = {}  # length of a run -> where the next one of that length ends
    ends = []
    for start, end in reversed(runs):
        ends.append(closing.get(end - start, start))  # no closing run: it opens no span
        closing[end - start] = end
    return zip((start for start, _ in runs), reversed(ends))


def _comment_start(line: str, at: int, spans: deque[tuple[int, int]]) -> int:
    """The next "<!--" from here on that is not inside backticks, or -1."""
    start = line.find("<!--", at)
    while spans and spans[0][0] <= start:  # a span after the comment stays for the next call
        opening, end = spans.popleft()
        if opening >= at:
            at = max(at, end)
            if start < at:
                start = line.find("<!--", at)
    return start


def _uncomment(line: str, inside: bool, closes_later: bool) -> tuple[str, bool]:
    """The line without HTML comments, and whether a comment goes on after it."""
    kept: list[str] = []
    at = 0
    spans = deque(_code_spans(line))
    last_end = line.rfind("-->")
    while True:
        if inside:
            end = line.find("-->", at)
            if end < 0:
                return "".join(kept), True
            at, inside = end + 3, False
        start = _comment_start(line, at, spans)
        # An opening that is never closed hides the rest only at the start of a line. Elsewhere it is text.
        never_closed = start >= 0 and not closes_later and last_end < start + 4
        if start < 0 or (never_closed and (start > 3 or line[:start].strip())):
            return "".join(kept) + line[at:], False
        kept.append(line[at:start])
        at, inside = start + 4, True


# Both readers yield a line of text as a str and a heading as (level, heading).
# A heading of None means that the line yielded before was the heading.


def _markdown(lines: list[str], with_code: bool) -> Iterator[str | tuple[int, str | None]]:
    fence, comment, previous, preformatted = None, False, "", False
    last_close = max((n for n, line in enumerate(lines) if "-->" in line), default=-1)
    for number, line in enumerate(lines):
        if preformatted:  # an HTML <pre> block holds no headings
            preformatted = "</pre>" not in line.lower()
            if with_code:
                yield line
            continue
        if fence is not None:
            match = _FENCE.match(line)
            if match and match[1][0] == fence[0] and len(match[1]) >= len(fence) and not match[2].strip():
                fence = None
            elif with_code:
                yield line
            previous = ""
            continue
        # An indented code line shows "<!--" as it is.
        if comment or previous or not line.startswith(("    ", "\t")):
            line, comment = _uncomment(line, comment, number < last_close)
        if _PRE.match(line):
            preformatted, previous = "</pre>" not in line.lower(), ""
            yield line if with_code else ""
            continue
        if _COMMENT_LINE.match(line):
            continue
        match = _FENCE.match(line)
        if match and not (match[1][0] == "`" and "`" in match[2]):
            fence, previous = match[1], ""
            if not with_code:
                yield ""  # what stands before the code and after it is no one sentence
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


def _cut(heading: str) -> str:
    """At most MAX_HEADING characters, ending at a whole word.

    A part of an email address would no longer be seen as one.
    """
    if len(heading) <= MAX_HEADING:
        return heading
    head = heading[: MAX_HEADING + 1]  # one more, to see whether the last word ends here
    if not head[-1].isspace():
        head = head[: len(head) - len(head.split()[-1])]
    return head.rstrip()


def _parse(text: str, restructured: bool, with_code: bool = True) -> tuple[Section, list[Section]]:
    """The whole file as one section without a heading, and its sections."""
    lines = text.removeprefix("\ufeff").splitlines()
    if not restructured and lines and lines[0].rstrip() == "---":  # front matter: its "#" lines are comments
        end = next((n for n, line in enumerate(lines[1:], 1) if line.rstrip() in ("---", "...")), None)
        lines = lines if end is None else lines[end + 1 :]
    parts: list[tuple[int, str, list[str]]] = [(0, "", [])]  # level, heading, own lines
    for item in _restructured(lines) if restructured else _markdown(lines, with_code):
        if isinstance(item, str):
            parts[-1][2].append(item)
            continue
        level, heading = item
        if heading is None:
            heading = parts[-1][2].pop()
        parts.append((level, _cut(heading.strip()), []))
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
    """Lower case, one space between words. '-', '_' and spaces make no difference.

    Links count by their text only. HTML tags and bare URLs do not count.
    """
    value, links = value[:MAX_HEADING], 1
    while links:  # a badge is a link inside a link: the inner one goes first
        value, links = _LINK.subn(r"\1", value)
    value = _BARE_URL.sub(" ", _TAG.sub(" ", value))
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


def _kinds(text: str) -> list[str]:
    """The kinds whose phrases a name or heading holds, both already made ready for comparing."""
    if not _ANY_PHRASE.search(text):
        return []
    # The "coding standard" in "secure coding standard" makes no style guide.
    without = {"style-guide": text.replace("secure coding standard", "")}
    return [kind for kind, pattern in _KIND_PATTERNS.items() if pattern.search(without.get(kind, text))]


def _split(path: str) -> tuple[list[str], str, str]:
    """The folders, the name without its ending and the ending, all in lower case."""
    *folders, name = path.lower().split("/")
    stem, ending = posixpath.splitext(name)
    return folders, stem, ending


def _is_changelog(folders: list[str], stem: str) -> bool:
    return any(_CHANGELOG.fullmatch(name) for name in (*folders, stem))


def is_searched(path: str) -> bool:
    """Whether the path is in a place that is searched and is no changelog."""
    folders, stem, _ = _split(path)
    in_place = not folders or folders == [".github"] or folders[0] in _TREES
    return in_place and not _is_changelog(folders, stem)


def wants_text(path: str) -> bool:
    return is_searched(path) and _split(path)[2] in _TEXT_ENDINGS


def _name_kinds(path: str) -> list[str]:
    folders, stem, ending = _split(path)
    kinds = _kinds(_phrase_text(stem))
    if stem == "security" and ending in _TEXT_ENDINGS and folders in _POLICY_FOLDERS:
        kinds.insert(0, _POLICY)
    return kinds


def _host(text: str, start: int, end: int, at_follows: bool) -> str | None:
    """The host of the authority at text[start:end], or None when in doubt.

    at_follows says whether an "@" comes after the authority, before the next space.
    """
    authority = text[start:end].rpartition("@")[2]
    match = _HOST.match(authority)
    if match is None:
        return None
    rest = authority[match.end() :]
    if rest.startswith(_USER_SIGNS):
        if at_follows:
            return None
    elif not rest.startswith("]"):  # a bracket closes the link; else only punctuation may follow
        # "see https://a.org: now" ends at the colon. In "http://jo:#x@a.org" it follows a user name.
        if not _PUNCTUATION.fullmatch(rest) or (rest.endswith(":") and text[end : end + 1].strip()):
            return None
    return match[1].strip("[]").rstrip("._-").lower() or None


def _hosts(text: str, repo: str) -> tuple[str, ...]:
    """The hosts of the links in the text, without user names and ports. Links to the repository are left out."""
    own = re.compile(rf"/{re.escape(repo)}(?:\.git)?(?![\w-]|\.\w)", re.IGNORECASE)
    hosts: dict[str, None] = {}
    # A link holds no space, so each lies in one word, and the word's last "@" is found once.
    for word in re.finditer(r"\S+", text):
        at = word[0].rfind("@")
        last_at = word.start() + at if at >= 0 else -1
        for url in _URL.finditer(text, word.start(), word.end()):
            end = _AUTHORITY.match(text, url.end()).end()
            if text.endswith("](", 0, url.start()) and (closing := _LINK_END.search(text, url.end(), end)):
                end = closing.start()
            host = _host(text, url.end(), end, last_at >= end)
            if host and not (host == "github.com" and own.match(text, end)):
                hosts[host] = None
    return tuple(hosts)


def _state(kind: str, section: Section) -> str:
    if kind == _POLICY and _TEMPLATE_SENTENCE in " ".join(section.text.split()):
        return "template"
    return "found" if section.has_text else "empty"


def _without_comments(lines: list[str]) -> Iterator[str]:
    """The lines of AsciiDoc text without titles and comments. A block of comments goes from "////" to "////"."""
    block = None
    for line in lines:
        if re.fullmatch(r"/{4,}[ \t]*", line):
            fence = line.rstrip()
            block = fence if block is None else None if block == fence else block
        elif block is None and not re.match(r"=+ |//", line):
            yield line


def _read(path: str, text: str, with_code: bool = True) -> tuple[Section, dict[str, list[Section]]]:
    """The whole file, and kind -> the sections whose heading names it."""
    folders, _, ending = _split(path)
    if ending == ".rst" or ending in _MARKDOWN_ENDINGS:
        whole, found = _parse(text, restructured=ending == ".rst", with_code=with_code)
    else:  # no headings to read; AsciiDoc titles and comments are no text of the file's own
        lines = text.removeprefix("\ufeff").splitlines()
        if ending == ".adoc":
            lines = list(_without_comments(lines))
        whole, found = Section("", "\n".join(lines)), []

    record = is_searched(path) and not _DECISION_FOLDERS.isdisjoint(folders)
    by_heading: dict[str, list[Section]] = {}
    for section in found:
        heading = _phrase_text(section.heading)
        for kind in _kinds(heading):
            by_heading.setdefault(kind, []).append(section)
        if record and _DECISION_PATTERN.search(heading):
            by_heading.setdefault(_DECISION, []).append(section)
    return whole, by_heading


def whole_text(path: str, text: str, with_code: bool = True) -> str:
    """The text of the file without hidden comments and front matter. A line that starts with "\0" is a heading.

    `with_code` says whether the fenced and <pre> blocks of Markdown are kept.
    """
    return _read(path, text, with_code)[0].text


def section_texts(path: str, text: str, kind: str, with_code: bool = True) -> list[str]:
    """The text below each heading that names this kind of document."""
    return [section.text for section in _read(path, text, with_code)[1].get(kind, [])]


def match_document(path: str, text: str, repo: str) -> list[Match]:
    """What the file is, at most once per kind. A match by name goes before one by heading."""
    whole, by_heading = _read(path, text)
    by_name = _name_kinds(path)
    matches = []
    for kind in (*DOCUMENTS, _DECISION):
        named = [whole] if kind in by_name else by_heading.get(kind, [])
        if named:
            section = next((s for s in named if s.has_text), named[0])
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
