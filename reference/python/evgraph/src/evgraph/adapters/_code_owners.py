"""Reads a CODEOWNERS file, and finds the owners that it gives to a path. Pure functions.

The patterns are those that GitHub documents: the ones of gitignore, without "!" and "[ ]". Matching goes back only to
the last wildcard and uses no regular expression, because file and paths come from elsewhere.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field

MAX_OWNER_LINES = 5_000
MAX_PATTERN = 500
MAX_STEPS = 30_000_000  # for all paths of a release together, about 15 seconds

_OWNER = re.compile(r"@[\w-]+(?:/[\w.-]+)?|[^\s@]+@[^\s@]+")
_ANY_FOLDERS = "**"


@dataclass(frozen=True)
class OwnerLine:
    parts: tuple[str, ...]  # of the pattern; "**" is any number of folders
    below: bool  # whether it holds what lies below a match
    itself: bool  # whether it holds the match itself, which for "docs/" is a folder and never a file
    # In lower case: "@name", "@org/team" or an email address. Empty if the line takes the owners away.
    owners: tuple[str, ...]


def _pattern(text: str) -> tuple[tuple[str, ...], bool, bool] | None:
    """The first three fields of an OwnerLine, or None if GitHub does not take this for a pattern."""
    if text.startswith(("!", "\\#")) or "[" in text or "]" in text or "***" in text:
        return None
    if not text.strip("/") or len(text) > MAX_PATTERN:
        return None
    text = re.sub(r"\\([ #@])", r"\1", text)
    if "\\" in text:
        return None
    is_folder = text.endswith("/")
    body = text.strip("/")
    parts = body.split("/")
    if not text.startswith("/") and len(parts) == 1:  # a single name counts in every folder
        parts = [_ANY_FOLDERS, *parts]
    if parts[-1] == _ANY_FOLDERS:
        if is_folder:  # "a/**/" is what lies in the folders below a
            return (*parts, "*"), True, False
        if len(set(parts)) == 1:
            return (_ANY_FOLDERS,), True, True
        return tuple(parts[:-1]), True, False  # "a/**" is what lies below a
    # "docs/*" holds the files of the folder, and not those below it.
    only_files = parts[-1] == "*" and parts[0] != _ANY_FOLDERS and not is_folder
    return tuple(parts), not only_files, not is_folder


def owner_lines(text: str) -> list[OwnerLine] | None:
    """The lines of a CODEOWNERS file, or None if there are too many. A line that GitHub finds wrong is left out."""
    lines = text.removeprefix("\ufeff").splitlines()
    if len(lines) > MAX_OWNER_LINES:
        return None
    found = []
    for line in lines:
        words = re.findall(r"(?:\\.|\S)+", re.split(r"(?:^|\s)#", line, maxsplit=1)[0])
        pattern = _pattern(words[0]) if words else None
        if pattern is not None and all(_OWNER.fullmatch(word) for word in words[1:]):
            found.append(OwnerLine(*pattern, tuple(word.lower() for word in words[1:])))
    return found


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


@dataclass
class _Folder:
    last: int  # number of the last line that holds what lies in this folder; -1 if there is none
    folders: dict[str, _Folder] = field(default_factory=dict)


class _TooManySteps(Exception):
    pass


class _Matcher:
    """Finds the last line that holds a path. Each folder is judged once, and the steps are counted."""

    def __init__(self, lines: list[OwnerLine]) -> None:
        self._lines = lines
        self._steps = 0
        self._of_folders = _Index([(at, line) for at, line in enumerate(lines) if line.below])
        self._of_files = _Index([(at, line) for at, line in enumerate(lines) if line.itself or not line.below])
        self._top = _Folder(-1)

    def owners(self, path: str) -> tuple[str, ...]:
        names = path.split("/")
        folder = self._top
        for end in range(1, len(names)):
            if names[end - 1] not in folder.folders:
                last = self._last(self._of_folders, names[:end], folder.last)
                folder.folders[names[end - 1]] = _Folder(last)
            folder = folder.folders[names[end - 1]]
        last = self._last(self._of_files, names, folder.last)
        owners = () if last < 0 else self._lines[last].owners
        self._count(len(names) + len(owners))
        return owners

    def _count(self, steps: int) -> None:
        self._steps += steps
        if self._steps > MAX_STEPS:
            raise _TooManySteps

    def _last(self, index: _Index, names: list[str], last: int) -> int:
        """The number of the last line that matches these names as a whole, or `last` if that comes later."""
        if len(names) <= index.longest_exact:
            last = max(last, index.exact.get("/".join(names), -1))
        for candidates in (index.by_last_name.get(names[-1], ()), index.others):
            for number, line in reversed(candidates):
                if number < last:
                    break
                self._count(1)
                if self._matches(line.parts, names):
                    last = number
                    break
        return last

    def _matches(self, parts: tuple[str, ...], names: list[str]) -> bool:
        # Most patterns fail at their last name, or have "**" only before it.
        if not self._is_name(parts[-1], names[-1]):
            return False
        if len(parts) == 2 and parts[0] == _ANY_FOLDERS:
            return True
        return self._match(parts, names, _ANY_FOLDERS, self._is_name)

    def _is_name(self, pattern: str, name: str) -> bool:
        if not _has_wildcard(pattern):
            return pattern == name
        if "?" not in pattern:
            start, *middle, end = pattern.split("*")
            if not name.startswith(start) or not name.endswith(end) or len(name) < len(start) + len(end):
                return False
            if not any(middle):
                return True
        return self._match(pattern, name, "*", lambda sign, letter: sign in ("?", letter))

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
        self._count(steps)
        return done == len(value) and all(each == wildcard for each in pattern[at:])


def owners_by_path(lines: list[OwnerLine], paths: Iterable[str]) -> dict[str, tuple[str, ...]]:
    """The owners of each path; the last line that holds it decides. Paths beyond MAX_STEPS are left out."""
    matcher = _Matcher(lines)
    found: dict[str, tuple[str, ...]] = {}
    for path in paths:
        if path not in found:
            try:
                found[path] = matcher.owners(path)
            except _TooManySteps:
                break
    return found


def owners_of(lines: list[OwnerLine], path: str) -> tuple[str, ...]:
    return owners_by_path(lines, [path])[path]
