"""What a security policy, a coding standard, a decision record and a checksum file state. Pure functions.

The text comes from strangers, so every reader takes linear time. Where a reading is in doubt, the answer is the
weaker one: a policy that is said to ask for something it rules out is the worst error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# --- security policies ---

_REPORTING = re.compile(
    r"private vulnerability reporting|privately[ -]reporting[ -]a[ -](?:security[ -])?vulnerability"
    r"|private vulnerability report\b"
    r"|(?P<advisory>\b(?:open|submit|fil|creat)(?:e|ing)? (?:an? )?\[?(?:(?:new|draft|private|github) )*"
    r"security advisory\b)",
    re.IGNORECASE,
)
# "We will open a security advisory" says how a fix is published, not how to report.
_MAINTAINERS = re.compile(
    r"\b(?:we|maintainers?|team)(?:[’']ll)?(?:\s+(?:will|shall|can|may|then|also|would))*\s+$", re.IGNORECASE
)
_GITHUB = r"(?<![\w./-])(?:https?://)?(?:www\.)?github\.com/([\w.-]+/[\w.-]+)"
# The security page of a repository, not another page below it. It counts only next to "Report a vulnerability".
_SECURITY_PAGE = re.compile(
    rf"(?:{_GITHUB}|\]\((?:\.\./)+)/?security(?:/advisories)?/?(?=[)\s\"?#>\]]|[.,;:](?:\s|$)|$)", re.IGNORECASE
)
# The group is empty for a relative link.
_NEW_ADVISORY = re.compile(rf"(?:{_GITHUB}|(?<![\w:/])(?:\.\./)*\.{{0,2}}/?)/?security/advisories/new\b", re.IGNORECASE)

_NEGATION = re.compile(
    r"\b(?:not|no|never|neither|nor|cannot|without|disabled|unavailable|discontinued|instead of|rather than"
    r"|(?:turned|switched) off)\b|n[’']t\b",
    re.IGNORECASE,
)
# It may not be on yet, or not at all.
_HEDGE = re.compile(
    r"\b(?:(?:if|when|where) (?:it is |this is )?(?:enabled|available)|plan(?:s|ned|ning)? to|in the future)\b",
    re.IGNORECASE,
)
# "Not in public issues" says nothing against private reporting, unless it also speaks of being switched on.
_OTHER_CHANNEL = re.compile(
    r"\b(?:public\w*|issues?|discussions?|e-?mail|forum|pull requests?|tracker)\b", re.IGNORECASE
)
_ON_OR_OFF = re.compile(r"\b(?:enabled|available|supported|accept\w*|offer\w*|active|turned|switched)\b", re.IGNORECASE)
# Said of the public way, so not against private reporting.
_NOT_IN_PUBLIC = re.compile(
    r"\b(?:(?:instead of|rather than)(?: (?:a|an|the|in|via|through|by|as|opening|filing|creating|using))*"
    r" (?=public\b|(?:github )?issues?\b|e-?mail\b)|not (?=(?:in|as|via|through) (?:a |the )?public\b))",
    re.IGNORECASE,
)
_LINK_TARGET = re.compile(r"\]\([^()\s]*\)|https?://\S+")  # "no" in an address is no negation

_PARAGRAPH_END = re.compile(r"\n[^\S\n]*\n|(?<!:)\n(?=[^\S\n]*(?:[-*+]|\d+[.)])\s)")  # a list stays with its lead-in
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z*\[_])")
_CLAUSE_END = re.compile(r"[,;]\s|:\s| [-\u2013\u2014] ")


def _sentences(text: str) -> list[str]:
    """Paragraphs, taken apart at the end of a sentence. A line break inside a paragraph is a space.

    A heading of a subsection, a line that starts with "\\0", ends a paragraph and is left out.
    """
    lines = "\n".join("" if line.startswith("\0") else line for line in text.splitlines())
    return [s for p in _PARAGRAPH_END.split(lines) for s in _SENTENCE_END.split(" ".join(p.split()))]


def _speaks_against(clause: str) -> bool:
    """Whether a clause that does not name private reporting may still deny it."""
    words = _LINK_TARGET.sub(" ", clause)
    if _HEDGE.search(words):
        return True
    return bool(_NEGATION.search(words)) and not (_OTHER_CHANNEL.search(words) and not _ON_OR_OFF.search(words))


def _linked(clause: str, repo: str, of_owner: bool, says_report: bool) -> list[str]:
    """For each link to private reporting: "own", "relative-to-owner" or "other"."""
    links = [link[1] for link in _NEW_ADVISORY.finditer(clause)]
    if says_report:
        links += [link[1] for link in _SECURITY_PAGE.finditer(clause)]
    found = []
    for address in links:
        if address:
            found.append("own" if address.lower() == repo.lower() else "other")
        else:
            found.append("relative-to-owner" if of_owner else "own")
    return found


def _mentions(clause: str) -> bool:
    return any(
        not (found["advisory"] and _MAINTAINERS.search(clause, max(0, found.start() - 60), found.start()))
        for found in _REPORTING.finditer(clause)
    )


def private_reporting(text: str, repo: str, *, of_owner: bool = False) -> str | None:
    """Whether a security policy asks for reports through GitHub's private reporting on this repository.

    "named" it does, "unclear" it speaks of it and may deny it, "elsewhere" it links to another repository only,
    None nothing was recognized. `of_owner`: the policy is the one of the owner's .github repository, so a
    relative link in it may lead there.
    """
    found = set()
    for sentence in _sentences(text):
        says_report = "report a vulnerability" in sentence.lower()  # once, not for each clause
        clauses = _CLAUSE_END.split(sentence)
        links = [_linked(clause, repo, of_owner, says_report) for clause in clauses]
        kinds = {kind for each in links for kind in each}
        elsewhere = kinds == {"other"}  # then words in this sentence speak of the other repository
        denied = any(_speaks_against(clause) for clause in clauses)
        for clause, linked in zip(clauses, links):
            here = "own" in linked or "relative-to-owner" in linked
            if not here and (linked or (elsewhere and _mentions(clause))):
                found.add("elsewhere")
            elif here or _mentions(clause):
                negated = _NEGATION.search(_NOT_IN_PUBLIC.sub("", _LINK_TARGET.sub(" ", clause)))
                only_relative = here and "own" not in linked
                found.add("unclear" if denied or negated or only_relative else "named")
    return next((each for each in ("named", "unclear", "elsewhere") if each in found), None)


# --- coding standards and decision records ---

ANALYSIS_TOOLS = ("CodeQL", "Semgrep", "Snyk Code", "Bandit", "gosec")  # as _security_tools.py names them
_TOOL_NAMES = {  # "Snyk Code" may be broken over two lines
    tool: re.compile(r"(?<![\w-])" + r"\s+".join(tool.split()) + r"(?![\w-])", re.IGNORECASE) for tool in ANALYSIS_TOOLS
}


def tools_named(text: str) -> tuple[str, ...]:
    """The code analysis tools of evgraph's list that a text names, code examples and links included."""
    return tuple(tool for tool, name in _TOOL_NAMES.items() if name.search(text))


def linked_changes(text: str, repo: str) -> tuple[int, ...]:
    """The numbers of issues and pull requests of this repository that a text links to.

    Only whole addresses count. GitHub makes no link of "#4" in a file, and there it often numbers a list.
    """
    form = rf"https?://(?:www\.)?github\.com/{re.escape(repo)}/(?:pull|issues)/(\d{{1,9}})(?!\w)"
    return tuple(dict.fromkeys(int(n) for n in re.findall(form, text, re.IGNORECASE) if int(n)))


# --- checksum files ---

MAX_CHECKSUM_LINES = 5_000
_MAX_LINE = 1_000
_GNU = re.compile(r"\\?([0-9A-Fa-f]{32,128})\s+\*?(\S.*)")
_BSD = re.compile(r"(?:SHA256|SHA2-256) ?\((.+)\) ?= ?([0-9A-Fa-f]{64})")
_CERTUTIL = re.compile(r"SHA256 hash of (?:file )?(.+):")  # the value stands on the next line
_VALUE = re.compile(r"[0-9A-Fa-f]{64}")
_SHA256_ENDING = re.compile(r"[._-]sha256(?:sums?)?(?:\.txt)?\Z", re.IGNORECASE)
# Other algorithms whose values are as long as those of SHA-256.
_OTHER_ALGORITHM = re.compile(
    r"sha-?3|blake|(?<![a-z0-9])b[23](?:sums?(?![a-z])|(?![a-z0-9]))|sm3sum|keccak|streebog", re.IGNORECASE
)


def _last_part(path: str) -> str:
    return re.split(r"[/\\]", path)[-1]


def _by_name(stated: list[tuple[str, str]]) -> dict[str, set[str]]:
    """A path counts by its last part, unless paths that share it have different values: then none of them does."""
    paths: dict[str, dict[str, set[str]]] = {}
    for path, value in stated:
        path = path.removeprefix("./")
        paths.setdefault(_last_part(path), {}).setdefault(path, set()).add(value.lower())
    found: dict[str, set[str]] = {}
    for name, of_path in paths.items():
        values = list(of_path.values())
        if all(each == values[0] for each in values):
            found[name] = values[0]
        else:
            found.update(of_path)
    return found


def checksums(name: str, text: str) -> dict[str, set[str]] | None:
    """File name to the SHA-256 values that the checksum file `name` states for it, in lower case.

    None if it states none or has more than MAX_CHECKSUM_LINES lines. A file that holds one bare value speaks
    about the file it is named after.
    """
    if _OTHER_ALGORITHM.search(name) and not _SHA256_ENDING.search(name):
        return None
    lines = [line.strip() for line in text.removeprefix("\ufeff").splitlines() if line.strip()]
    if len(lines) > MAX_CHECKSUM_LINES:
        return None
    stated: list[tuple[str, str]] = []  # path, value
    header = None
    for line in lines:
        if len(line) > _MAX_LINE:
            header = None
            continue
        if header:
            value = line.replace(" ", "")  # older versions of certutil write a space between the bytes
            if _VALUE.fullmatch(value):
                stated.append((header, value))
        header = None
        if match := _GNU.fullmatch(line):
            if len(match[1]) == 64:
                stated.append((match[2], match[1]))
        elif match := _BSD.fullmatch(line):
            stated.append((match[1], match[2]))
        elif match := _CERTUTIL.fullmatch(line):
            header = match[1]
        elif len(lines) == 1 and _VALUE.fullmatch(line) and _SHA256_ENDING.search(name):
            stated.append((_SHA256_ENDING.sub("", name), line))
    return _by_name(stated) or None


@dataclass(frozen=True)
class ChecksumsCompared:
    agree: tuple[str, ...]
    differ: tuple[str, ...]
    unknown: int  # named files that are not on the release


def compare_checksums(
    own_name: str, stated: dict[str, set[str]], digests: dict[str, str | None]
) -> ChecksumsCompared:
    """What a checksum file states, against GitHub's digests ("sha256:...") by the name of each release file.

    The checksum file itself, `own_name`, is left out, and so is a file without a SHA-256 digest.
    """
    agree, differ, unknown = [], [], 0
    for name, values in stated.items():
        if name == own_name:
            continue
        if name not in digests:
            unknown += 1
            continue
        digest = digests[name]
        if digest and digest.startswith("sha256:"):
            (agree if values == {digest.removeprefix("sha256:").lower()} else differ).append(name)
    return ChecksumsCompared(tuple(agree), tuple(differ), unknown)
