"""What a security policy, a coding standard, a decision record and a checksum file state. Pure functions.

The text comes from strangers, so every reader takes linear time. Where a reading is in doubt, the answer is the
weaker one: a policy that is said to ask for something it does not ask for is the worst error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# --- security policies ---

_PHRASE = (
    r"private vulnerability reporting|private vulnerability report\b"
    r"|privately[ -]reporting[ -]a[ -](?:security[ -])?vulnerability"
)
_ADVISORY = (
    r"(?:open|submit|fil|creat)(?:e|ing)? (?:an? )?\[?(?:(?:new|draft|private|github) )*security advisory\b"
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
# It may not be there: not yet, not any more, or only perhaps.
_DOUBT = re.compile(
    r"\b(?:(?:if|when|where) (?:it is |this is )?(?:enabled|available)|plan(?:s|ned|ning)? to|hop(?:e|es|ing) to"
    r"|will be (?:enabled|available|supported|added|set up|turned on|switched on)|in the future"
    r"|(?:currently|is|are) off"
    r"|removed|closed|working on|prefer(?:s|red)? (?:\w+ )?over|coming soon|soon|may be|later|once|avoid|stopped"
    r"|we used to|used to (?:be|accept)|deprecated|ignored"
    r"|rejected|yet)\b",
    re.IGNORECASE,
)
# Words that hold a negation or a doubt and deny nothing: what is said of the public way, and set phrases.
_HARMLESS = re.compile(
    r"\b(?:(?:instead of|rather than)(?: (?:a|an|the|in|via|through|by|as|opening|filing|creating|using))*"
    r" (?=public\b|(?:github )?issues?\b|e-?mail\b)|not (?=(?:in|as|via|through) (?:a |the )?public\b)"
    r"|(?:not|don[’']t) hesitate|no later than|as soon as)",
    re.IGNORECASE,
)
_PUBLIC_WAY = re.compile(r"\b(?:public\w*|issues?|discussions?|forum|pull requests?|tracker)\b", re.IGNORECASE)
_LINK_TARGET = re.compile(r"\]\([^()\s]*\)|https?://\S+")  # "no" in an address is no negation
# A part of a sentence that asks for something itself, so a "do not" before it speaks of something else. A noun
# ("email,", "open discussions") may only go on with the list of what not to use.
_NEW_REQUEST = re.compile(
    r"\W*(?:(?:please|instead|but|so|then|also|always|just|\w+ly),?\s+)*"
    r"(?:use|report (?:it|this|them)|go to|submit it|send it|contact us (?:through|via)|open an?)\b",
    re.IGNORECASE,
)
# The next sentence says that what was just named is off.
_OFF = re.compile(r"\b(?:disabled|unavailable|discontinued|(?:turned|switched) off)\b|^\W*not\b", re.IGNORECASE)
_ON_OR_OFF = re.compile(r"\b(?:enabled|available|supported|accept\w*|offer\w*|active|turned|switched)\b", re.IGNORECASE)

# "private vulnerability reporting" is named with a request to the reader, or a statement that it is used.
_ASKS = re.compile(
    r"\b(?:please|kindly|you (?:can|may|should|must|could)|(?:invited|encouraged|asked|requested|welcome) to"
    r"|asks? (?:you|that|reporters)|should be reported|to report|preferred|preferably"
    r"|uses|we use|leverages?|accepts?|enabled|reports? (?:\w+ ){0,4}(?:via|through|using))\b",
    re.IGNORECASE,
)
_ORDERS = re.compile(
    r"(?:^|:|^(?:for|if|to|instead)\b[^,:]*[,:])[^\w:]*(?:\d+[.)][^\w:]*)?"  # no ":" here: linear time
    r"(?:use|report|submit|open|file|create|send|go to|click|navigate|visit|disclose)\b",
    re.IGNORECASE,
)
# An advisory without a link counts only where a part of a sentence starts with it: anyone can "open" one.
_ADVISORY_START = re.compile(
    rf"(?P<lead>[^:]*:)?[\W\d]*(?:(?P<asked>please|you (?:can|may|should))\s+(?:also\s+)?)?(?P<advisory>{_ADVISORY})",
    re.IGNORECASE,
)
_CONDITION = re.compile(r"\W*(?:to report|if you)\b", re.IGNORECASE)
_MAINTAINERS = re.compile(r"\b(?:we|maintainers?|developers|team)\b", re.IGNORECASE)
_LIST_ITEM = re.compile(r"(?:[-*+]|\d+[.)])\s")

_PARAGRAPH_END = re.compile(  # a list stays with its lead-in, and each row of a table is its own
    r"\n[^\S\n]*\n|(?<!:)\n(?=[^\S\n]*(?:[-*+]|\d+[.)])\s)|\n(?=[^\S\n]*\|)"
)
_SENTENCE_END = re.compile(r"(?<=[.!?])(?<!^\d\.)(?<!^\d\d\.)\s+(?=[A-Z*\[_])")  # "1." ends no sentence
_CLAUSE_END = re.compile(r"[,;]\s|(?<=:)\s| [-\u2013\u2014] | (?=(?:but|instead) )")


def _sentences(text: str) -> list[str]:
    """Paragraphs, taken apart at the end of a sentence. A line break inside a paragraph is a space.

    A heading of a subsection, a line that starts with "\\0", ends a paragraph and is left out.
    """
    lines = "\n".join("" if line.startswith("\0") else line for line in text.splitlines())
    return [s for p in _PARAGRAPH_END.split(lines) for s in _SENTENCE_END.split(" ".join(p.split()))]


def _words(text: str) -> str:
    """The text without what only looks like a denial."""
    return _HARMLESS.sub(" ", _LINK_TARGET.sub(" ", text))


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


def _asks_for_advisory(clauses: list[str], at: int) -> bool:
    """Whether the part of a sentence asks the reader to open a security advisory."""
    match = _ADVISORY_START.match(clauses[at])
    if match is None or _MAINTAINERS.search(clauses[at], 0, match.start("advisory")):
        return False
    if match["asked"] or match["lead"]:
        return True
    if at == 0:  # "- Create a draft security advisory" is as likely a step of the maintainers
        return not _LIST_ITEM.match(clauses[at])
    before = clauses[at - 1]
    return (before.endswith(":") or bool(_CONDITION.match(before))) and not _MAINTAINERS.search(before)


def _read_sentence(sentence: str, repo: str, of_owner: bool) -> set[str]:
    """What one sentence says, taken by itself."""
    says_report = "report a vulnerability" in sentence.lower()  # once, not for each clause
    clauses = _CLAUSE_END.split(sentence)
    links = [_linked(clause, repo, of_owner, says_report) for clause in clauses]
    elsewhere = {kind for each in links for kind in each} == {"other"}  # then its words speak of that repository
    words = [_words(clause) for clause in clauses]
    doubted = bool(_DOUBT.search(_words(sentence)))
    negated = [bool(_NEGATION.search(each)) for each in words]
    last_negated = max((n for n, holds in enumerate(negated) if holds), default=-1)
    requested = None  # asked once
    found: set[str] = set()
    before = False  # a negation in an earlier part
    before_all_public = True  # and every such part speaks of a public way
    for at, (clause, linked) in enumerate(zip(clauses, links)):
        phrase = bool(re.search(_PHRASE, clause, re.IGNORECASE))
        advisory = not phrase and _asks_for_advisory(clauses, at)
        here = "own" in linked or "relative-to-owner" in linked
        if not here and (linked or (elsewhere and (phrase or advisory))):
            found.add("elsewhere")
        elif here or phrase or advisory:
            excused = before_all_public and _NEW_REQUEST.match(clause)
            if doubted or last_negated >= at or (before and not excused):
                found.add("unclear")
            elif here:
                found.add("named" if "own" in linked else "unclear")
            else:
                if requested is None:
                    text = _LINK_TARGET.sub("]", sentence)
                    requested = bool(_ASKS.search(text) or _ORDERS.search(text))
                found.add("named" if advisory or requested else "unclear")
        if negated[at]:
            before = True
            before_all_public = before_all_public and bool(_PUBLIC_WAY.search(words[at]))
    return found


def _takes_back(sentence: str) -> bool:
    """Whether a sentence says that what the one before it named is not there."""
    if sentence.startswith("|"):  # a row of a table speaks of its own subject
        return False
    words = _words(sentence)
    return bool(_OFF.search(words) or _DOUBT.search(words) or (_NEGATION.search(words) and _ON_OR_OFF.search(words)))


def private_reporting(text: str, repo: str, *, of_owner: bool = False) -> str | None:
    """Whether a security policy asks for reports through GitHub's private reporting on this repository.

    "named" it does, "unclear" it speaks of it and may not ask for it, "elsewhere" it links to another repository
    only, None nothing was recognized. `of_owner`: the policy is the one of the owner's .github repository, so a
    relative link in it may lead there.
    """
    found: set[str] = set()
    previous: set[str] = set()
    for sentence in _sentences(text):
        said = _read_sentence(sentence, repo, of_owner)
        if "named" in previous and _takes_back(sentence):
            previous = previous - {"named"} | {"unclear"}
        found |= previous
        previous = said
    found |= previous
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
    r"sha-?3|sha-?512[-_/]?256|ripemd|blake|(?<![a-z0-9])b[23](?:sums?(?![a-z])|(?![a-z0-9]))"
    r"|sm3sum|keccak|streebog",
    re.IGNORECASE,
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
    other = False  # below a heading that names another algorithm
    for line in lines:
        if line.startswith("#"):
            other = bool(_OTHER_ALGORITHM.search(line))
        if len(line) > _MAX_LINE:
            header = None
            continue
        if header:
            value = line.replace(" ", "")  # older versions of certutil write a space between the bytes
            if _VALUE.fullmatch(value):
                stated.append((header, value))
        header = None
        if match := _GNU.fullmatch(line):
            if len(match[1]) == 64 and not other:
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
