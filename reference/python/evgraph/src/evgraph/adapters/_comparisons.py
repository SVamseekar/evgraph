"""What a security policy, a coding standard, a decision record and a checksum file state. Pure functions.

The text comes from strangers, so every reader takes linear time. Where a reading is in doubt, the answer is the
weaker one: a policy that is said to ask for something it does not ask for is the worst error.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# "~~not this~~", without a space inside at the ends. A longer run of "~" is an underline or a fence.
_STRUCK = re.compile(
    r"(?<!~)~~(?![~\s])(?:(?!(?<!~)~~(?!~)|\n\s*\n|\n\0).)*(?<![~\s])~~(?!~)|<(del|strike|s)>[^<]*</\1>",
    re.IGNORECASE | re.DOTALL,
)


def _said(text: str) -> str:
    """The text without what is struck through."""
    return _STRUCK.sub(" ", text)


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
_NEW_ADVISORY = re.compile(
    rf"(?:{_GITHUB}|(?<![\w:/])(?:\.\./)*\.{{0,2}}/?)/?security/advisories/new(?![\w-]|/\w)", re.IGNORECASE
)

_NEGATION = re.compile(
    r"\b(?:not|no|nobody|nothing|none|never|neither|nor|cannot|without|disabled|unavailable|unsupported|discontinued"
    r"|instead of|rather than|(?:turned|switched) off|forbidden|prohibited|refrain\w*|unanswered|unmonitored"
    r"|(?:is|are|was|do|does|did|has|have|ca|wo|should)nt"
    r"|nicht|kein\w*|pas|jamais|nunca|não|niet|geen|ikke|inte|nie|не|нельзя)\b|n[’']t\b"
    r"|[不勿别未않]|ません|ない|마세요",
    re.IGNORECASE,
)
# It may not be there: not yet, not any more, or only perhaps.
_DOUBT = (
    r"(?:if|when|where) (?:it is |this is )?(?:enabled|available)|plan(?:s|ned|ning)? to|hop(?:e|es|ing) to"
    r"|will be (?:enabled|available|supported|added|set up|turned on|switched on)|in the future"
    r"|(?:currently|is|are) off"
    r"|removed|closed|working on|prefer(?:s|red)? (?:\w+ )?over|coming soon|soon|may be|later|once|avoid|stopped"
    r"|we used to|used to (?:be|accept)|deprecated|ignored"
    r"|rejected|yet|broken|out of order|replac(?:ed|es|ing)|opposed to|previously|formerly|in the past|went through"
    r"|(?:mov|migrat|switch|chang)(?:ed|ing) (?:away )?from|(?:will|to) (?:enable|turn on) (?:it|this)|by mistake"
    r"|github (?:asks|encourages|recommends|suggests)"
    r"|until (?:recently|now|then|last|january|february|march|april|may|june|july|august|september|october|november"
    r"|december|v?\d+)|only for (?:maintainers|members|staff|internal)|todo"
)
# In the next sentence these words mostly speak of something else: "to enable us to reproduce the issue".
_DOUBT_HERE = re.compile(
    rf"\b(?:{_DOUBT}|over|enable|turn on|check(?:s|ed|ing)? (?:if|whether|that))\b", re.IGNORECASE
)
_DOUBT_NEXT = re.compile(rf"\b(?:{_DOUBT})\b", re.IGNORECASE)
# Words that hold a negation or a doubt and deny nothing: what is said of the public way, and set phrases.
_HARMLESS = re.compile(
    r"\b(?:(?:instead of|rather than)(?: (?:a|an|the|in|via|through|by|as|opening|filing|creating|using))*"
    r" (?=public\b|(?:github )?issues?\b|e-?mail\b)|not (?=(?:in|as|via|through) (?:a |the )?public\b)"
    r"|over (?=e-?mail\b|(?:a |the )?public\b|(?:github )?issues?\b)"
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
    r"|uses|we use|leverages?|we rely on|accepts?|enabled|reports? (?:\w+ ){0,4}(?:via|through|using))\b",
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

# Words without a link can speak of a report sent anywhere: "submit a security advisory to security@example.org". They
# count if they are tied to GitHub or the repository, or if nothing follows them, and if no other way is named.
_TIED_BEFORE = re.compile(r"\bgithub(?:['’]s)?[\W_]+(?:(?:built-in|own|new)[\W_]+)?$", re.IGNORECASE)
# Repetitions have an end here, because the parts can hold the same signs.
_CLOSING = r"(?:\]\([^()\s]*\)|\]\[[^\[\]]*\](?:\([^()\s]*\))?|[\]*_`\"'”’)]){0,8}"
_IS_ON = (
    r"(?:\W{1,8}(?:is|has been)\W{1,8}(?:(?:now|also|already)\W{1,8})?"
    r"(?:enabled|available|supported|active|turned on|switched on)\b)?"
)
_TIED_AFTER = re.compile(
    rf"\]\(https://docs\.github\.com/|{_CLOSING}(?:\s(?:feature|flow|form))?{_IS_ON}"
    r"\W{1,8}(?:on|in|at|via|through|from|under|for|using)\W{1,8}(?:(?:the|this|our)\W{1,8})?"
    r"(?:(?:project(?:['’]s)?|affected|github)\W{1,8})?(?:github|repository|repo|security tab)\b(?!\s(?:of|for)\b)",
    re.IGNORECASE,
)
_NOTHING_FOLLOWS = re.compile(
    rf"{_CLOSING}(?:\s+feature)?{_IS_ON}{_CLOSING}"
    r"(?:\s*$|[.!?;,|]|\s+(?:\||(?:and|so|but|instead|rather than|(?:if|when) you"
    r"|for (?:all|any|security|sensitive|reporting|vulnerabilit(?:y|ies)|such|these|this)"
    r"|to (?:report|disclose|share|privately))\b))",
    re.IGNORECASE,
)
_OTHER_WAY = re.compile(
    r"@\w|\be-?mail|\bmail(?:to|ing)?\b|\bportal|\b(?:web ?)?form\b|\bweb ?site|\bbount(?:y|ies)\b|\b(?:phone|chat)\b"
    r"|hackerone|bugcrowd|huntr|tidelift|intigriti|yeswehack|gitlab|bitbucket|codeberg|gitea|sourceforge|launchpad"
    r"|bugzilla|\bjira\b|\bslack\b|\bdiscord\b|\btelegram\b|\bmatrix\b|\bsignal\b|\bhotline\b|\bmitre\b|\bcert\b"
    r"|\b(?:upstream|downstream|third[- ]party|vendors?|dependenc(?:y|ies)|their)\b|\bits (?:own )?private\b"
    r"|(?<![\w.-])(?!(?:docs\.|www\.)?github\.com)[\w.-]+\.(?:com|org|net|io|dev|app|eu)\b"
    # A name after "via" and the like: a place that evgraph does not know.
    r"|\b(?:via|through|on|at|using|with|by)\s+(?:(?:the|our|a|an)\s+)?"
    r"(?!github|security|private|report|advisor|pvr|ghsa|issues?\b)(?-i:[A-Z])"
    # A receiver after "report ... to" or "it to" who is not the project.
    r"|\b(?:report(?:ed|s)?|sen[dt]|submit\w*|disclose\w*)\s+(?:[\w-]+\s+){0,3}to\s+"
    r"(?!(?:us|me|report|disclose|share|privately|notify|tell|let|help|get)\b"
    r"|(?:(?:the|our|this)\s+)?(?:project\s+)?(?:maintainers?|project|repository|developers)\b)"
    r"|\b(?:it|them)\s+(?:to|in|on|at)\s+(?!(?:(?:the|our|this|a|an)\s+)?"
    r"(?:us|project|maintainers?|repository|developers|public|github|issues?|private|detail|security tab)\b)",
    re.IGNORECASE,
)
_ADDRESS = re.compile(rf"https?://(?:(docs\.github\.com)|(?:www\.)?github\.com/([\w.-]+/[\w.-]+)|)", re.IGNORECASE)
_RELATIVE_TARGET = re.compile(r"\]\((?!https?://|#)(?![^()\s]*security)", re.IGNORECASE)
_OR = re.compile(r"\W*or\b", re.IGNORECASE)
_OR_BEFORE = re.compile(
    r"\bor\W+(?:(?:please|use|using|via|through|by|with)\W+){0,2}(?:the\W+)?(?:github(?:['’]s)?\W+)?$", re.IGNORECASE
)

# "[label]: address" and "[text][label]"
_DEFINITION = re.compile(
    r"^[^\S\n]{0,3}\[([^\[\]\n]+)\]:[^\S\n]*<?(?=[^\s<>]*/|#|mailto:)([^\s<>]+)>?[^\S\n]*(?:[\"'(].*)?$",
    re.MULTILINE | re.IGNORECASE,
)
_REFERENCE = re.compile(r"\[([^\[\]]*)\](?:\[([^\[\]]*)\])?(?!\()")
_MAX_REFERENCES = 500
_MAX_TARGET = 500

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


def _with_targets(text: str) -> str:
    """The text with the address of each reference link behind it, and without the lines that define them."""
    targets: dict[str, str] = {}
    for label, target in _DEFINITION.findall(text):
        targets.setdefault(" ".join(label.lower().split()), target[:_MAX_TARGET])
    if not targets:
        return text

    def add_target(link: re.Match[str]) -> str:
        target = targets.get(" ".join((link[2] or link[1]).lower().split()))
        return link[0] if target is None else f"{link[0]}({target})"

    return _REFERENCE.sub(add_target, _DEFINITION.sub("", text), _MAX_REFERENCES)


def _names_other_way(text: str, repo: str) -> bool:
    """Whether a text names a way to report that is not GitHub's on this repository, as far as evgraph can see."""
    if _RELATIVE_TARGET.search(text) or _OTHER_WAY.search(_LINK_TARGET.sub("]", text)):
        return True
    return any(not link[1] and (link[2] or "").lower().rstrip(".") != repo.lower() for link in _ADDRESS.finditer(text))


def _is_alternative(clauses: list[str], at: int, start: int, end: int, ways: range, repo: str) -> bool:
    """Whether an "or" stands between the words at clauses[at][start:end] and every other way of the sentence.

    `ways` runs from the first part of the sentence that names another way to the last.
    """
    before, after = clauses[at][:start], clauses[at][end:]
    if _OR_BEFORE.search(before[-60:]):
        return ways[-1] <= at and not _names_other_way(after, repo)
    if ways[0] != at:
        return ways[0] > at and bool(_OR.match(clauses[ways[0]]))
    between, either, _ = after.partition(" or ")
    return bool(either) and not _names_other_way(before, repo) and not _names_other_way(between, repo)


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
    """What one sentence says, taken by itself. "words" and "advisory": named, but not tied to GitHub."""
    says_report = "report a vulnerability" in sentence.lower()  # once, not for each clause
    clauses = _CLAUSE_END.split(sentence)
    links = [_linked(clause, repo, of_owner, says_report) for clause in clauses]
    elsewhere = {kind for each in links for kind in each} == {"other"}  # then its words speak of that repository
    words = [_words(clause) for clause in clauses]
    doubted = bool(_DOUBT_HERE.search(_words(sentence)))
    negated = [bool(_NEGATION.search(each)) for each in words]
    last_negated = max((n for n, holds in enumerate(negated) if holds), default=-1)
    requested = ways = None  # asked once
    found: set[str] = set()
    before = False  # a negation in an earlier part
    before_all_public = True  # and every such part speaks of a public way
    for at, (clause, linked) in enumerate(zip(clauses, links)):
        phrase = re.search(_PHRASE, clause, re.IGNORECASE)
        advisory = not phrase and _asks_for_advisory(clauses, at)
        here = "own" in linked or "relative-to-owner" in linked
        if not here and (linked or (elsewhere and (phrase or advisory))):
            found.add("elsewhere")
        elif here or phrase or advisory:
            if ways is None:
                named = [n for n, each in enumerate(clauses) if _names_other_way(each, repo)]
                ways = range(named[0], named[-1] + 1) if named else range(0)
            excused = before_all_public and _NEW_REQUEST.match(clause)
            denied = doubted or last_negated >= at or bool(before and not excused)
            if here:
                # The security page alone can be the page of a policy that asks for email.
                certain = "own" in linked and (_NEW_ADVISORY.search(clause) or not ways)
                found.add("named" if certain and not denied else "unclear")
            else:
                start, end = (phrase or re.search(_ADVISORY, clause, re.IGNORECASE)).span()
                tied = bool(
                    "github" in clause[start:end].lower()
                    or _TIED_BEFORE.search(clause[max(0, start - 40) : start])
                    or _TIED_AFTER.match(clause, end)
                )
                if requested is None:
                    text = _LINK_TARGET.sub("]", sentence)
                    requested = bool(_ASKS.search(text) or _ORDERS.search(text))
                if not denied and (advisory or requested) and (
                    (tied and (not ways or _is_alternative(clauses, at, start, end, ways, repo)))
                    or (not ways and _NOTHING_FOLLOWS.match(clause, end))
                ):
                    found.add("named" if tied else "words" if phrase else "advisory")
                elif phrase or tied:  # an advisory alone can be any document
                    found.add("unclear")
        if negated[at]:
            before = True
            before_all_public = before_all_public and bool(_PUBLIC_WAY.search(words[at]))
    return found


def _takes_back(sentence: str) -> bool:
    """Whether a sentence says that what the one before it named is not there."""
    if sentence.startswith("|"):  # a row of a table speaks of its own subject
        return False
    words = _words(sentence)
    return bool(_OFF.search(words) or _DOUBT_NEXT.search(words) or (_NEGATION.search(words) and _ON_OR_OFF.search(words)))


_UNTIED = {"words", "advisory"}
_NAMED = {"named", *_UNTIED}


def _weaker(said: set[str], without: set[str]) -> set[str]:
    """An advisory that is not tied to GitHub can be any document, so nothing is left of it."""
    return said - without | ({"unclear"} if said & without - {"advisory"} else set())


def private_reporting(text: str, repo: str, *, of_owner: bool = False) -> str | None:
    """Whether a security policy asks for reports through GitHub's private reporting on this repository.

    "named" it does, "unclear" it speaks of it and may not ask for it, "elsewhere" it links to another repository
    only, None nothing was recognized. `of_owner`: the policy is the one of the owner's .github repository, so a
    relative link in it may lead there.
    """
    found: set[str] = set()
    previous: set[str] = set()
    before = ""
    gap = False
    for sentence in _sentences(_with_targets(_said(text))):
        if not sentence:  # a heading or a block of code: another way can still follow it
            gap = True
            continue
        said = _read_sentence(sentence, repo, of_owner)
        if said & _UNTIED and _names_other_way(before, repo):
            said = _weaker(said, _UNTIED)
        if previous & _UNTIED and _names_other_way(sentence, repo):
            previous = _weaker(previous, _UNTIED)
        if not gap and previous & _NAMED and _takes_back(sentence):
            previous = _weaker(previous, _NAMED)
        found |= previous
        previous, before, gap = said, sentence, False
    found |= previous
    if found & _NAMED:
        return "named"
    return next((each for each in ("unclear", "elsewhere") if each in found), None)


# --- coding standards and decision records ---

ANALYSIS_TOOLS = ("CodeQL", "Semgrep", "Snyk Code", "Bandit", "gosec")  # as _security_tools.py names them
_TOOL_NAMES = {  # on one line: "Snyk" can end a line, and "Code" can start the next
    tool: re.compile(r"(?<![\w-])" + r"[^\S\n]+".join(tool.split()) + r"(?![\w-])", re.IGNORECASE)
    for tool in ANALYSIS_TOOLS
}


def tools_named(text: str) -> tuple[str, ...]:
    """The code analysis tools of evgraph's list that a text names, code examples and links included."""
    text = _said(text)
    return tuple(tool for tool, name in _TOOL_NAMES.items() if name.search(text))


def linked_changes(text: str, repo: str) -> tuple[int, ...]:
    """The numbers of issues and pull requests of this repository that a text links to.

    Only whole addresses count. GitHub makes no link of "#4" in a file, and there it often numbers a list.
    """
    form = rf"https?://(?:www\.)?github\.com/{re.escape(repo)}/(?:pull|issues)/(\d{{1,9}})(?!\w)"
    return tuple(dict.fromkeys(int(n) for n in re.findall(form, _said(text), re.IGNORECASE) if int(n)))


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
    r"sha-?3|shake|sha-?512[-_/t]?256|ripemd|blake|keccak|streebog|skein|haval|kangaroo"
    r"|(?<![a-z0-9])(?<!\d[.-])(?:b[23]|sm3|gost(?:94|12|2012)?|k12)(?:sums?(?![a-z])|(?![a-z0-9]))",
    re.IGNORECASE,
)
_NAMES_SHA256 = re.compile(r"(?<![\w.-])sha[-_]?(?:2[-_])?256(?:sums?)?(?![\w-]|\.\w)", re.IGNORECASE)
_ANY_BSD = re.compile(r"[\w/-]+ ?\(.+\) ?= ?[0-9A-Fa-f]{32,128}")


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
        if len(line) > _MAX_LINE:
            header = None
            other = other or bool(_OTHER_ALGORITHM.search(line))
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
        elif _ANY_BSD.fullmatch(line):
            continue
        elif _OTHER_ALGORITHM.search(line):  # a line without a value can be a heading
            other = True
        elif _NAMES_SHA256.search(line):
            other = False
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
