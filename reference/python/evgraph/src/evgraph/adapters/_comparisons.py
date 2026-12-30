"""What a security policy, a coding standard, a decision record and a checksum file state. Pure functions.

The text comes from strangers, so every reader takes linear time. Where a reading is in doubt, the answer is the
weaker one: a policy that is said to ask for something it does not ask for is the worst error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# --- security policies ---

_PHRASES = (
    r"(?P<phrase>private vulnerability reporting|private vulnerability report\b"
    r"|privately[ -]reporting[ -]a[ -](?:security[ -])?vulnerability)"
    r"|(?P<advisory>\b(?:open|submit|fil|creat)(?:e|ing)? (?:an? )?\[?(?:(?:new|draft|private|github) )*"
    r"security advisory\b)"
)
# In the order of a sentence: who is spoken of, and the mentions. "We will open a security advisory" says how a fix
# is published, "please open one" asks the reader.
_MENTION = re.compile(
    r"(?P<ours>\b(?:we(?:[’'](?:ll|re))?|maintainers|developers|team)\b"
    r"(?!\s+(?:ask|request|prefer|encourage|invite|would like|kindly)))"
    r"|(?P<reader>\b(?:please|you (?:can|may|should|must))\b)|" + _PHRASES,
    re.IGNORECASE,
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
    r"\b(?:(?:if|when|where) (?:it is |this is )?(?:enabled|available)|plan(?:s|ned|ning)? to|in the future"
    r"|(?:currently|is|are) off|removed|coming soon|may be|later|once|avoid|stopped|we used to|used to (?:be|accept)"
    r"|deprecated|ignored|rejected|yet)\b",
    re.IGNORECASE,
)
# Words that hold a negation or a doubt and deny nothing: what is said of the public way, and two set phrases.
_NO_DENIAL = re.compile(
    r"\b(?:(?:instead of|rather than)(?: (?:a|an|the|in|via|through|by|as|opening|filing|creating|using))*"
    r" (?=public\b|(?:github )?issues?\b|e-?mail\b)|not (?=(?:in|as|via|through) (?:a |the )?public\b)"
    r"|(?:not|don[’']t) hesitate|no later than)",
    re.IGNORECASE,
)
# "Not in public issues" says nothing against private reporting, unless it also speaks of being switched on.
_OTHER_CHANNEL = re.compile(
    r"\b(?:public\w*|issues?|discussions?|e?-?mail|forum|pull requests?|tracker)\b", re.IGNORECASE
)
_ON_OR_OFF = re.compile(r"\b(?:enabled|available|supported|accept\w*|offer\w*|active|turned|switched)\b", re.IGNORECASE)
_LINK_TARGET = re.compile(r"\]\([^()\s]*\)|https?://\S+")  # "no" in an address is no negation
# A clause that starts like this no longer goes on with the list of what not to use.
_STARTS_ANEW = re.compile(
    r"\W*(?:(?:and|so|then)\s+)?(?:instead|but|rather|please(?!\s+(?:do not|don[’']t))|kindly|use|report|submit|send"
    r"|e-?mail|go|click|navigate|visit|open|file|we|you)\b",
    re.IGNORECASE,
)
# The next sentence speaks of what was just named.
_REFERS_BACK = re.compile(r"\W*(?:it|this|that|not|disabled|unavailable|however|but|currently)\b", re.IGNORECASE)

# A request to the reader. Without one, or a statement that reports are taken this way, nothing is "named".
_ASKS = re.compile(
    r"\b(?:please|kindly|you (?:can|may|should|must|could)|(?:invited|encouraged|asked|requested|welcome) to"
    r"|asks? (?:you|that|reporters)|should be reported|to report|preferred|preferably)\b",
    re.IGNORECASE,
)
_STATES = re.compile(
    r"\b(?:uses?|leverages?|accepts?|enabled|reports? (?:\w+ ){0,4}(?:via|through|using))\b", re.IGNORECASE
)
_ORDERS = re.compile(
    r"(?:^|:|^(?:for|if|to|instead)\b[^,:]*[,:])[^\w:]*(?:\d+[.)][^\w:]*)?"  # no ":" here: linear time
    r"(?:use|report|submit|open|file|create|send|go to|click|navigate|visit|disclose)\b",
    re.IGNORECASE,
)
_LIST_ITEM = re.compile(r"(?:[-*+]|\d+[.)])\s")

_PARAGRAPH_END = re.compile(r"\n[^\S\n]*\n|(?<!:)\n(?=[^\S\n]*(?:[-*+]|\d+[.)])\s)")  # a list stays with its lead-in
_SENTENCE_END = re.compile(r"(?<=[.!?])(?<!^\d\.)(?<!^\d\d\.)\s+(?=[A-Z*\[_])")  # "1." ends no sentence
_CLAUSE_END = re.compile(r"[,;]\s|:\s| [-\u2013\u2014] | (?=but )")


def _sentences(text: str) -> list[str]:
    """Paragraphs, taken apart at the end of a sentence. A line break inside a paragraph is a space.

    A heading of a subsection, a line that starts with "\\0", ends a paragraph and is left out.
    """
    lines = "\n".join("" if line.startswith("\0") else line for line in text.splitlines())
    return [s for p in _PARAGRAPH_END.split(lines) for s in _SENTENCE_END.split(" ".join(p.split()))]


def _denies(clause: str) -> tuple[bool, bool]:
    """Whether a clause holds a negation or a doubt, and whether all it can deny is another channel."""
    words = _NO_DENIAL.sub("", _LINK_TARGET.sub(" ", clause))
    if _DOUBT.search(words):
        return True, False
    if not _NEGATION.search(words):
        return False, False
    return True, bool(_OTHER_CHANNEL.search(words)) and not _ON_OR_OFF.search(words)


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


def _requested(sentence: str, phrase: bool) -> bool:
    """Whether a sentence asks the reader, or, for "private vulnerability reporting", says that it is used."""
    words = _LINK_TARGET.sub("]", sentence)
    if _ASKS.search(words) or (phrase and _STATES.search(words)):
        return True
    # "- Create a draft security advisory" is as likely a step of the maintainers.
    return (phrase or not _LIST_ITEM.match(words)) and bool(_ORDERS.search(words))


def _read_sentence(sentence: str, repo: str, of_owner: bool) -> set[str]:
    """What one sentence says, taken by itself."""
    says_report = "report a vulnerability" in sentence.lower()  # once, not for each clause
    clauses = _CLAUSE_END.split(sentence)
    links = [_linked(clause, repo, of_owner, says_report) for clause in clauses]
    kinds = {kind for each in links for kind in each}
    elsewhere = kinds == {"other"}  # then words in this sentence speak of the other repository
    denials = [_denies(clause) for clause in clauses]
    denied = any(holds and not other_channel for holds, other_channel in denials)
    requested: dict[bool, bool] = {}  # asked once for each kind of mention
    found: set[str] = set()
    ours = False  # the maintainers are spoken of, and the reader not since
    listed = False  # "not through public issues, ...": what follows may belong to that list
    for clause, linked, (holds, other_channel) in zip(clauses, links, denials):
        if _STARTS_ANEW.match(clause):
            listed = False
        phrase = advisory = False
        for match in _MENTION.finditer(clause):
            if match["ours"]:
                ours = True
            elif match["reader"]:
                ours = False
            elif match["phrase"]:
                phrase = True
            elif not ours:
                advisory = True
        here = "own" in linked or "relative-to-owner" in linked
        if not here and (linked or (elsewhere and (phrase or advisory))):
            found.add("elsewhere")
        elif here or phrase or advisory:
            if denied or listed or (holds and not other_channel) or (not here and holds):
                found.add("unclear")
            elif here:
                found.add("named" if "own" in linked else "unclear")
            else:
                if phrase not in requested:
                    requested[phrase] = _requested(sentence, phrase)
                if requested[phrase]:
                    found.add("named")
                elif phrase:
                    found.add("unclear")
        listed = listed or (holds and other_channel)
    return found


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
        holds, other_channel = _denies(sentence)
        if "named" in previous and holds and not other_channel and _REFERS_BACK.match(sentence):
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
