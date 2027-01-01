"""Reads a CODEOWNERS file, and finds the owners that it gives to a path. Pure functions.

The patterns are those of gitignore, with the exceptions that GitHub documents. A line that evgraph cannot read with
certainty may hold any file. Matching goes back only to the last wildcard and uses no regular expression, because file
and paths come from elsewhere.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field, replace

MAX_OWNER_LINES = 5_000
MAX_PATTERN = 500
MAX_STEPS = 30_000_000  # for all paths of a release together, about 15 seconds

# GitHub skips a line with anything else in the place of an owner.
_OWNER = re.compile(r"@[A-Za-z0-9_-]+(?:/[A-Za-z0-9_-]+)?|[^\s@]+@[^\s@]+\.[A-Za-z]{2,}")
_BEFORE_COMMENT = re.compile(r"(?:[^\\#]|\\.?)*", re.DOTALL)
_WORDS = re.compile(r"(?:\\.|[^ \t])+", re.DOTALL)
_ESCAPED = frozenset({"\\ ", "\\\t", "\\#", "\\[", "\\]", "\\\\"})
_ANY_FOLDERS = "**"


@dataclass(frozen=True)
class OwnerLine:
    parts: tuple[str, ...]  # of the pattern; "**" is any number of folders
    below: bool  # whether it holds what lies below a match
    itself: bool  # whether it holds the match itself, which for "docs/" is a folder and never a file
    # In lower case: "@name", "@org/team" or an email address. Empty if the line takes the owners away.
    owners: tuple[str, ...]
    is_clear: bool = True  # False if evgraph cannot read the pattern; it then holds every file, perhaps
    has_brackets: bool = False  # Escaped ones. The backslashes may count, so both readings are tried.


def _is_skipped(signs: list[str]) -> bool:
    """Whether GitHub skips a line with this pattern, or never finds a file for it."""
    return "[" in signs or "]" in signs or "***" in "".join(signs) or set(signs) == {"/"}


def _is_clear(signs: list[str]) -> bool:
    if signs[0] in ("!", "\\#") or (signs[0] == "\\[" and "/" not in signs):
        return False
    if len(signs) > MAX_PATTERN or signs.count("\\[") != signs.count("\\]"):
        return False
    return all(sign in _ESCAPED for sign in signs if sign[0] == "\\")


def _line(pattern: str, owners: tuple[str, ...]) -> OwnerLine | None:
    """None if GitHub skips it."""
    signs = re.findall(r"\\.|.", pattern, re.DOTALL)  # each a character, or a backslash with the one that follows
    if _is_skipped(signs):
        return None
    if not _is_clear(signs):
        return OwnerLine((_ANY_FOLDERS,), True, True, owners, is_clear=False)
    text = "".join(sign[-1] for sign in signs)
    has_brackets = "\\[" in signs
    is_folder = text.endswith("/")
    parts = text.strip("/").split("/")
    if not text.startswith("/") and len(parts) == 1:  # a single name counts in every folder
        parts = [_ANY_FOLDERS, *parts]
    if set(parts) == {_ANY_FOLDERS}:
        return OwnerLine((_ANY_FOLDERS,), True, True, owners)
    if parts[-1] == _ANY_FOLDERS:  # "a/**" and "a/**/" are what lies below a
        return OwnerLine(tuple(parts[:-1]), True, False, owners, has_brackets=has_brackets)
    # "docs/*" holds the files of the folder, and not those below it.
    only_files = parts[-1] == "*" and parts[-2:-1] != [_ANY_FOLDERS] and not is_folder
    return OwnerLine(tuple(parts), not only_files, not is_folder, owners, has_brackets=has_brackets)


def _read(lines: list[str]) -> Iterator[OwnerLine]:
    """Without the lines that GitHub skips."""
    for line in lines:
        words = _WORDS.findall(_BEFORE_COMMENT.match(line.removesuffix("\r"))[0])
        # GitHub ignores a line that begins with nothing but these.
        if not words or not words[0].strip("\r\v\f") or not all(map(_OWNER.fullmatch, words[1:])):
            continue
        found = _line(words[0], tuple(word.lower() for word in words[1:]))
        if found is not None:
            yield found


def _split(text: str) -> list[str]:
    return text.removeprefix("\ufeff").removesuffix("\n").split("\n")


def owner_lines(text: str) -> list[OwnerLine] | None:
    """The lines of a CODEOWNERS file that GitHub reads, or None if the file has too many lines."""
    lines = _split(text)
    return None if len(lines) > MAX_OWNER_LINES else list(_read(lines))


def count_owners(text: str) -> int:
    """How many different owners a CODEOWNERS file names, in the lines that GitHub reads."""
    return len({owner for line in _read(_split(text)) for owner in line.owners})


def _has_wildcard(part: str) -> bool:
    return "*" in part or "?" in part


class _Index:
    """Some lines, found by the last name of a path that they can match as a whole."""

    def __init__(self, numbered: list[tuple[int, OwnerLine]]) -> None:
        self.exact: dict[str, int] = {}  # a pattern that is a path; its last line
        self.longest_exact = 0
        self.by_last_name: dict[str, list[tuple[int, OwnerLine]]] = {}
        self.others: list[tuple[int, OwnerLine]] = []
        for number, line in numbered:
            if not any(map(_has_wildcard, line.parts)):
                self.exact["/".join(line.parts)] = number
                self.longest_exact = max(self.longest_exact, len(line.parts))
            elif not _has_wildcard(line.parts[-1]):
                self.by_last_name.setdefault(line.parts[-1], []).append((number, line))
            else:
                self.others.append((number, line))


@dataclass(frozen=True)
class _Form:
    """A pattern of one name, taken apart once."""

    start: str  # before the first wildcard
    end: str  # after the last one
    shortest: int  # length of a name that it can match
    is_simple: bool  # start and end are all there is to compare


def _form(pattern: str) -> _Form:
    start, *_, end = re.split(r"[*?]", pattern)
    return _Form(start, end, len(pattern) - pattern.count("*"), len(start) + len(end) + 1 == len(pattern) and "*" in pattern)


@dataclass
class _Folder:
    last: int  # number of the last line that holds what lies in this folder; -1 if there is none
    folders: dict[str, _Folder] = field(default_factory=dict)


class _TooManySteps(Exception):
    pass


class _Steps:
    def __init__(self) -> None:
        self.done = 0

    def count(self, steps: int) -> None:
        self.done += steps
        if self.done > MAX_STEPS:
            raise _TooManySteps


class _Matcher:
    """Finds the last line that holds a path. Each folder is judged once."""

    def __init__(self, lines: list[OwnerLine], steps: _Steps) -> None:
        self._steps = steps
        self._of_folders = _Index([(at, line) for at, line in enumerate(lines) if line.below])
        self._of_files = _Index([(at, line) for at, line in enumerate(lines) if line.itself or not line.below])
        self._top = _Folder(-1)
        self._forms: dict[str, _Form] = {}

    def last_line(self, path: str) -> int:
        names = path.split("/")
        self._steps.count(len(names))
        folder = self._top
        for end in range(1, len(names)):
            if names[end - 1] not in folder.folders:
                last = self._last(self._of_folders, names[:end], folder.last)
                folder.folders[names[end - 1]] = _Folder(last)
            folder = folder.folders[names[end - 1]]
        return self._last(self._of_files, names, folder.last)

    def _last(self, index: _Index, names: list[str], last: int) -> int:
        """The number of the last line that matches these names as a whole, or `last` if that comes later."""
        if len(names) <= index.longest_exact:
            last = max(last, index.exact.get("/".join(names), -1))
        for candidates in (index.by_last_name.get(names[-1], ()), index.others):
            for number, line in reversed(candidates):
                if number <= last:
                    break
                if self._matches(line.parts, names):
                    last = number
                    break
        return last

    def _matches(self, parts: tuple[str, ...], names: list[str]) -> bool:
        self._steps.count(1)
        # Most patterns fail at their last name, or have "**" only before it.
        if not self._is_name(parts[-1], names[-1]):
            return False
        if len(parts) == 2 and parts[0] == _ANY_FOLDERS:
            return True
        return self._match(parts, names, _ANY_FOLDERS, self._is_name)

    def _is_name(self, pattern: str, name: str) -> bool:
        if not _has_wildcard(pattern):
            return pattern == name
        form = self._forms.get(pattern)
        if form is None:
            form = self._forms[pattern] = _form(pattern)
        if len(name) < form.shortest or not name.startswith(form.start) or not name.endswith(form.end):
            return False
        return form.is_simple or self._match(pattern, name, "*", lambda sign, letter: sign in ("?", letter))

    def _match(
        self, pattern: Sequence[str], value: Sequence[str], wildcard: str, is_same: Callable[[str, str], bool]
    ) -> bool:
        """Goes back to the last wildcard only, because an earlier one could not help. So the time stays below one
        length times the other."""
        at = done = kept = 0
        last_wildcard = -1
        steps = 0
        while done < len(value):
            steps += 1
            if at < len(pattern) and pattern[at] == wildcard:
                last_wildcard, kept, at = at, done, at + 1
            elif at < len(pattern) and is_same(pattern[at], value[done]):
                at, done = at + 1, done + 1
            elif last_wildcard >= 0:
                kept += 1
                at, done = last_wildcard + 1, kept
            else:
                break
        self._steps.count(steps)
        return done == len(value) and all(each == wildcard for each in pattern[at:])


def _as_bytes(text: str) -> str:
    """One character for each byte."""
    return text.encode("utf-8", "surrogatepass").decode("latin-1")


def _with_backslashes(part: str) -> str:
    return part.replace("[", "\\[").replace("]", "\\]")


def _with_parts(lines: list[OwnerLine], change: Callable[[OwnerLine], Iterable[str]]) -> list[OwnerLine]:
    return [replace(line, parts=tuple(change(line))) for line in lines]


class _Readings:
    """The line that decides, where GitHub's documentation leaves two ways to read a pattern.

    "?" is one character or one byte, and an escaped bracket stands for a bracket or, perhaps, also for itself.
    """

    def __init__(self, lines: list[OwnerLine]) -> None:
        self._lines = lines
        self._steps = _Steps()
        self._usual = _Matcher(lines, self._steps)
        self._bytes = self._escaped = None
        if any("?" in part for line in lines for part in line.parts):
            self._bytes = _Matcher(_with_parts(lines, lambda line: map(_as_bytes, line.parts)), self._steps)
        if any(line.has_brackets for line in lines):
            escaped = _with_parts(
                lines, lambda line: map(_with_backslashes, line.parts) if line.has_brackets else line.parts
            )
            self._escaped = _Matcher(escaped, self._steps)

    def owners(self, path: str) -> tuple[str, ...] | None:
        """None if evgraph cannot tell."""
        found = {self._usual.last_line(path)}
        if self._bytes is not None and not path.isascii():
            found.add(self._bytes.last_line(_as_bytes(path)))
        if self._escaped is not None and "\\" in path:
            found.add(self._escaped.last_line(path))
        last = found.pop()
        if last < 0 and not found:
            return ()
        if found or not self._lines[last].is_clear:
            return None
        self._steps.count(len(self._lines[last].owners))
        return self._lines[last].owners


def owners_by_path(lines: list[OwnerLine], paths: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """The owners of each path; the last line that holds it decides.

    A path is left out if evgraph cannot tell whether that line holds it, and so are those beyond MAX_STEPS.
    """
    readings = _Readings(lines)
    found: dict[str, tuple[str, ...] | None] = {}
    for path in paths:
        if path not in found:
            try:
                found[path] = readings.owners(path)
            except _TooManySteps:
                break
    return {path: owners for path, owners in found.items() if owners is not None}


def owners_of(lines: list[OwnerLine], path: str) -> tuple[str, ...]:
    """KeyError if evgraph cannot tell."""
    return owners_by_path(lines, [path])[path]
