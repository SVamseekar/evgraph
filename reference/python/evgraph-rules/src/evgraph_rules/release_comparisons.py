"""The rules that compare a document, a file or a package with another record.

A disagreement is "not met" without a reason. A tool that a coding standard names and that evgraph did not recognize in
the runs is no disagreement: that rule answers as the rules about security tools do, "not there".
Whatever could not be compared has a reason, unless evgraph saw both the document and the record, or a passage of the
document, and that does not settle the question. A rule speaks only when the adapter recorded its lookups. It cites a
lookup besides its own only if the answer rests on it, because some are as of the day of the scan.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from evgraph_core import EvidenceGraph, EvidenceLevel, EvidenceNode, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import (
    MAX_LISTED,
    PARTIAL_LISTING,
    REASONING_CLASS,
    Answer,
    ReleaseGraph,
    did_not_look,
    each_file,
    finding,
    left_open,
    listed,
    met,
    not_shown,
    not_there,
    speaks_against,
)
from evgraph_rules.release_documents import (
    NONE_OF_THE_OWNER,
    OWNER_NOT_SHOWN,
    bare_files,
    hidden_documents,
)
from evgraph_rules.release_files import unseen_owner_place
from evgraph_rules.release_reviews import judge_approval, open_approvals
from evgraph_rules.release_tools import Cited, answer_on_release

_NOTHING = "Nothing to compare: "
_COULD_NOT = "Could not compare: "


def _count(number: int, thing: str) -> str:
    return f"{number} {thing}{'' if number == 1 else 's'}"


class _ComparisonRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation."""

    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.CROSS_CHECKED
    id: str
    name: str
    places: tuple[str, ...]  # the rule is silent unless all are there; the first holds the comparison

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        release = ReleaseGraph(graph)
        lookups = [release.lookup(place) for place in self.places]
        if any(lookup is None for lookup in lookups):
            return []
        (outcome, statement, reason), cited = self._answer(release, lookups[0])
        return [finding(self.id, outcome, statement, [release.target, *cited], reason, self.reasoning_class)]

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        raise NotImplementedError


class ChecksumFileAgreesWithGitHubRule(_ComparisonRule):
    """The checksum files on the release state the SHA-256 values that GitHub recorded for its files.

    It does not show who built the files, or who wrote the checksums.
    """

    id = "checksum-file-agrees-with-github"
    name = "Checksum file agrees with GitHub's records"
    places = ("checksum-comparison",)

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        return self._compare(lookup.attributes), [lookup]

    @staticmethod
    def _compare(found: dict) -> Answer:
        read, unread = found["read"], found["files"] - found["read"]
        if not found["files"]:
            return not_there("Evgraph found no checksum file on the release to compare")
        if not read:
            return did_not_look(f"{_COULD_NOT}evgraph read no SHA-256 in {_count(unread, 'checksum file')}")
        files, state = ("checksum file", "states") if read == 1 else ("checksum files", "state")
        rest = f". Evgraph read no SHA-256 in {_count(unread, 'other checksum file')}" if unread else ""
        if found["differ"]:
            return speaks_against(
                f"The {files} {state} another SHA-256 than GitHub recorded for {listed(found['differ'])}{rest}"
            )
        if found["agree"]:
            return met(
                f"The {files} {state} the SHA-256 that GitHub recorded for {found['agree']} of "
                f"{_count(found['release_files'], 'release file')}{rest}"
            )
        none = f"in the {files}, evgraph recognized no SHA-256 of another release file for which GitHub recorded one"
        return did_not_look(f"{_COULD_NOT}{none}{rest}") if unread else not_there(_NOTHING + none)


class SbomAgreesWithLockfileRule(_ComparisonRule):
    """The components in the SBOM files of the release have the versions in the lockfile, for each language compared.

    It is open if evgraph did not read a lockfile that it could have compared with components in the SBOM, or may not
    have seen one, also if another one agrees. It does not show that the SBOM names every component, or that the release was built with the
    lockfile.
    """

    id = "sbom-agrees-with-lockfile"
    name = "SBOM agrees with the lockfile"
    places = ("sbom-comparison", "files")

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        found, listing = lookup.attributes, release.lookup("files")
        is_cut = listing.attributes["result"] == "incomplete"
        if not found["files"]:
            return not_there("Evgraph found no SBOM file on the release to compare"), [lookup]
        sbom = "the SBOM" if (found["read"] or found["files"]) == 1 else "the SBOM files"
        if not found["locked"] and not found["unread_lockfiles"]:
            if is_cut:
                why = f"Could not tell whether there is a lockfile to compare, because {PARTIAL_LISTING}"
                return did_not_look(why), [listing]
            return not_there(f"Evgraph found no lockfile in the top folder to compare with {sbom}"), [lookup]
        judge_unread = self._judge_unread(found["unread_lockfiles"], found)
        if not found["locked"] and found["result"] != "did-not-look":
            return judge_unread(f"{_COULD_NOT}evgraph did not read {listed(found['unread_lockfiles'])}"), [lookup]
        if not found["read"]:
            return did_not_look(f"{_COULD_NOT}evgraph did not read {_count(found['files'], 'SBOM file')}"), [lookup]
        unread = found["files"] - found["read"]
        rest = f". Evgraph did not read {unread} of {found['files']} SBOM files" if unread else ""
        if any(self._compared(language) or language["not_compared"] for language in found["languages"]):
            return self._compare(found, sbom, rest, lookup, listing if is_cut else None)

        none = (
            f"in {sbom}, evgraph recognized no component with an exact version to compare with "
            f"{listed(found['locked'])}{rest}"
        )
        if is_cut:
            return did_not_look(f"{_COULD_NOT}{PARTIAL_LISTING}, and {none}"), [lookup, listing]
        if found["unread_lockfiles"]:
            names = listed(found["unread_lockfiles"])
            return judge_unread(f"{_COULD_NOT}evgraph did not read {names}, and {none}"), [lookup]
        return (did_not_look(_COULD_NOT + none) if unread else not_there(_NOTHING + none)), [lookup]

    @staticmethod
    def _judge_unread(names: list[str], found: dict) -> Callable[[str], Answer]:
        """The reason is that GitHub did not show the lockfiles only if that is so for all of these."""
        return not_shown if set(names) <= set(found["refused_lockfiles"]) else did_not_look

    @staticmethod
    def _compared(language: dict) -> int:
        """How many components were compared."""
        return language["agree"] + language["other_version"] + language["not_locked"]

    def _compare(
        self, found: dict, sbom: str, rest: str, lookup: EvidenceNode, cut_listing: EvidenceNode | None
    ) -> Cited:
        """One sentence for each language, and one for each with an unread lockfile that evgraph could have compared.

        The weakest answer counts: not met, then could not tell, then met.
        """
        languages, unread_languages = found["languages"], found["unread_languages"]
        sentences = []
        differs = is_open = is_hidden = False
        for each in sorted(languages, key=lambda each: not self._compared(each)):  # those not compared stand last
            compared, not_compared = self._compared(each), each["not_compared"]
            sentence = self._sentence(each, sbom)
            if each["other_version"]:
                if each["lockfiles"] > 1:
                    is_open = True
                    other = "another lockfile" if each["lockfiles"] == 2 else "other lockfiles"
                    sentence += f", which {other} in the repository may explain"
                elif cut_listing is not None:
                    is_hidden = True
                    sentence += f", which a lockfile that evgraph did not see may explain, because {PARTIAL_LISTING}"
                else:
                    differs = True
            elif each["not_locked"]:
                is_open = True
                whose = "its name" if each["not_locked"] == 1 else "the name of any of them"
                sentence += f", and in {each['lockfile']}, evgraph found no entry with {whose}"
            is_open = is_open or bool(not_compared and not compared)
            if each["no_version"] and (compared or not_compared):
                name = "names" if each["no_version"] == 1 else "name"
                sentence += f". {each['no_version']} more {name} no exact version"
            if not_compared and compared:
                was = "was" if not_compared == 1 else "were"
                sentence += f". {not_compared} more {was} not compared: {self._why_not_compared(each)}"
            sentences.append(sentence)
        compared = {each["language"] for each in languages}
        sentences += [self._unread_sentence(each, sbom, each["language"] in compared) for each in unread_languages]
        if cut_listing is not None:
            if not is_hidden:
                sentences.append(f"Evgraph may not have seen another lockfile, because {PARTIAL_LISTING}")
            return did_not_look(". ".join(sentences) + rest), [lookup, cut_listing]
        statement = ". ".join(sentences) + rest
        if unread_languages and not differs:
            unread = [name for each in unread_languages for name in each["lockfiles"]]
            return self._judge_unread(unread, found)(statement), [lookup]
        if rest and not any(self._compared(each) for each in languages):
            return did_not_look(statement), [lookup]
        judge = speaks_against if differs else left_open if is_open else met
        return judge(statement), [lookup]

    @staticmethod
    def _unread_sentence(language: dict, sbom: str, is_compared: bool) -> str:
        """What evgraph did not compare, or not with every lockfile, because it did not read one."""
        names, count, no_version = listed(language["lockfiles"]), language["components"], language["no_version"]
        component = f"{language['language']} component"
        if is_compared:
            another = f"another {language['language']} lockfile in the top folder"
            return f"Evgraph did not read {names}, {another}, which may have other versions"
        name = "names" if no_version == 1 else "name"
        if not count:
            no_exact = f"{_count(no_version, component)} in {sbom} {name} no exact version"
            return f"{no_exact}, and evgraph did not read {names}"
        text = f"Evgraph did not compare {_count(count, component)} in {sbom}, because it did not read {names}"
        return f"{text}. {no_version} more {name} no exact version" if no_version else text

    @staticmethod
    def _why_not_compared(language: dict) -> str:
        """All causes. At least one is true for the name of each of these components."""
        if language["not_compared"] == 1:
            stand = "its name stands for a package from a folder, a replaced module, a package without an exact version"
            member = "a member"
        else:
            stand = "their names stand for packages from a folder, replaced modules, packages without an exact version"
            member = "members"
        return f"in {language['lockfile']}, {stand}, the project or {member} of its workspace"

    def _sentence(self, language: dict, sbom: str) -> str:
        """How many components of a language have the version in the lockfile, and which do not."""
        component = f"{language['language']} component"
        total = self._compared(language)
        if not total and language["not_compared"]:
            count = _count(language["not_compared"], component)
            return f"{count} in {sbom} could not be compared: {self._why_not_compared(language)}"
        if not total:
            name = "names" if language["no_version"] == 1 else "name"
            return f"{_count(language['no_version'], component)} in {sbom} {name} no exact version"
        has = "has" if 1 in (language["agree"], total) else "have"
        agree, lockfile = language["agree"], language["lockfile"]
        text = f"{agree} of {_count(total, component)} in {sbom} {has} the version in {lockfile}"
        if differing := total - language["agree"]:
            examples, more = language["examples"], differing - len(language["examples"])
            text += f"; not so: {', '.join(examples)} and {more} more" if more else f"; not so: {listed(examples)}"
        return text


# Why evgraph cannot tell. Each is worded for one pull request and for several.
_TEAMS = "{path} names teams, whose members evgraph did not look up"
_EMAIL_ADDRESSES = "{path} names owners by email address, which evgraph does not link to accounts"
_NOT_ALL_COMPARED = "evgraph did not compare all of the files"
_FILES_NOT_SHOWN = "GitHub did not show evgraph the files"
_MAY_BE_AN_AUTHOR = "an approval may not be from a second person"
_AUTHOR_NOT_KNOWN = "GitHub does not say who the author is"
_CAUSES = (_TEAMS, _EMAIL_ADDRESSES, _NOT_ALL_COMPARED, _FILES_NOT_SHOWN, _MAY_BE_AN_AUTHOR, _AUTHOR_NOT_KNOWN)


@dataclass(frozen=True)
class _OwnedChange:
    """A pull request with an approval, and files that are, or may be, owned but not by its author."""

    pull: EvidenceNode
    is_owned: bool  # False if it only may have such files; the causes then say why
    by_others: bool = False  # for some of these files, all owners are people and no approval by one counts or may count
    causes: tuple[str, ...] = ()  # why evgraph cannot tell; empty if it can


def _owned_change(release: ReleaseGraph, pull: EvidenceNode, found: dict) -> _OwnedChange | None:
    """None if no approval counts or may count, or if the author is an owner of all files that have owners."""
    outcome, _, (_, *approvals), _ = judge_approval(release, pull)
    if outcome is Outcome.EXPECTATION_NOT_MET:
        return None
    groups = [group for group in found["groups"] if not group["author_is_owner"]]
    if not found["files_shown"]:
        return _OwnedChange(pull, is_owned=False, causes=(_FILES_NOT_SHOWN,))
    if not groups:
        return None if found["complete"] else _OwnedChange(pull, is_owned=False, causes=(_NOT_ALL_COMPARED,))
    if pull.attributes["author"] is None:
        return _OwnedChange(pull, is_owned=False, causes=(_AUTHOR_NOT_KNOWN,))
    if outcome is Outcome.INCONCLUSIVE:
        return _OwnedChange(pull, is_owned=True, causes=(_MAY_BE_AN_AUTHOR,))

    def approved(group: dict, reviews: list[EvidenceNode]) -> bool:
        owners = {login.lower() for login in group["reviewers"]}
        return any((review.attributes["reviewer"] or "").lower() in owners for review in reviews)

    left = [group for group in groups if not approved(group, approvals)]
    of_people = [group for group in left if not group["teams"] and not group["email_addresses"]]
    may_count = open_approvals(release, pull)
    # An account that no longer exists can have been any owner.
    is_anyone = any(review.attributes["reviewer"] is None for review in may_count)
    if not is_anyone and any(not approved(group, may_count) for group in of_people):
        return _OwnedChange(pull, is_owned=True, by_others=True)
    causes = {
        _TEAMS: any(group["teams"] for group in left),
        _EMAIL_ADDRESSES: any(group["email_addresses"] for group in left),
        _NOT_ALL_COMPARED: not found["complete"],
        _MAY_BE_AN_AUTHOR: bool(of_people),
    }
    return _OwnedChange(pull, is_owned=True, causes=tuple(why for why, seen in causes.items() if seen))


def _why(changes: list[_OwnedChange], path: str) -> str:
    """Each cause that was seen, with the number of pull requests if it is not that of all."""
    parts = []
    for cause in _CAUSES:
        if number := sum(cause in change.causes for change in changes):
            text = cause.format(path=path)
            parts.append(text if number == len(changes) else f"for {number}, {text}")
    return "; ".join(parts)


def _judge_open(changes: list[_OwnedChange]) -> Callable[[str], Answer]:
    causes = {cause for change in changes for cause in change.causes}
    if causes <= {_MAY_BE_AN_AUTHOR, _AUTHOR_NOT_KNOWN}:  # evgraph saw all there is
        return left_open
    return not_shown if causes <= {_MAY_BE_AN_AUTHOR, _AUTHOR_NOT_KNOWN, _FILES_NOT_SHOWN} else did_not_look


def _numbers_of(changes: list[_OwnedChange]) -> str:
    return _numbers([change.pull.attributes["number"] for change in changes])


class CodeOwnerApprovedChangeRule(_ComparisonRule):
    """Named owners approved the pull requests that changed their files. Files that the author owns are left out.

    Pull requests without an approval that counts, or may count, are left out too: change-reviewed-by-second-person
    reports them. It does not show that GitHub asked for the approvals or required them. The CODEOWNERS file is that of
    the release, and a pull request may have been approved under an earlier version. The approvals that count are those
    of the rule change-reviewed-by-second-person.
    """

    id = "code-owner-approved-change"
    name = "Code owners approved changes to their files"
    places = ("code-owner-comparison", "files")

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        found, listing = lookup.attributes, release.lookup("files")
        path = found["path"]
        if path is None:
            if hidden := unseen_owner_place(listing):
                why = f"Could not tell whether there is a CODEOWNERS file to compare, because {hidden}"
                return did_not_look(why), [listing]
            return not_there("Evgraph found no CODEOWNERS file to compare with approvals"), [lookup]
        if not path.startswith(".github/") and (hidden := unseen_owner_place(listing, (".github",))):
            in_use = f"evgraph does not know whether GitHub uses {path} or another file"
            return did_not_look(f"{_COULD_NOT}{hidden}, so {in_use}"), [lookup, listing]
        if found["result"] == "did-not-look":
            is_unread = any(file.attributes["state"] == "not-opened" for file in release.files("code-owners"))
            why = f"evgraph did not read {path}" if is_unread else f"{path} has more lines than evgraph compares"
            return did_not_look(_COULD_NOT + why), [lookup]

        by_number = {pull.attributes["number"]: pull for pull in release.pull_requests()}
        judged = [
            _owned_change(release, by_number[each["number"]], each)
            for each in found["pulls"]
            if each["number"] in by_number
        ]
        changes = [change for change in judged if change is not None]
        if not changes:
            return not_there(
                f"{_NOTHING}evgraph counted no approval of a pull request that changed a file for which {path} names "
                "owners but not the author's account"
            ), [lookup]
        answer, basis = self._compare(changes, path)
        return answer, [lookup, *(change.pull for change in basis[:MAX_LISTED])]

    def _compare(self, changes: list[_OwnedChange], path: str) -> tuple[Answer, list[_OwnedChange]]:
        """The answer, and the pull requests that it rests on."""
        owned = [change for change in changes if change.is_owned]
        not_known = [change for change in changes if not change.is_owned]
        is_settled = [change for change in owned if not change.causes]
        sentences = []
        if is_settled:
            sentences += self._settled(owned, path)
        elif owned:
            where = f"pull request {_numbers_of(owned)}"
            if len(owned) > 1:
                where = f"any of {len(owned)} pull requests ({_numbers_of(owned)})"
            sentences.append(
                f"Could not tell whether named owners approved all files for which {path} names owners but not the "
                f"author's account, in {where}: {_why(owned, path)}"
            )
        if not_known:
            more = "more pull request" if owned else "pull request"
            sentences.append(
                f"Could not tell whether {path} names owners but not the author's account for files in "
                f"{_count(len(not_known), more)} ({_numbers_of(not_known)}): {_why(not_known, path)}"
            )
        statement = ". ".join(sentences)
        if by_others := [change for change in owned if change.by_others]:
            return speaks_against(statement), by_others
        if is_settled:
            return met(statement), is_settled
        return _judge_open(changes)(statement), [*owned, *not_known]

    @staticmethod
    def _settled(changes: list[_OwnedChange], path: str) -> list[str]:
        """The sentences about pull requests with owned files, if evgraph can tell for one of them."""
        by_others = [change for change in changes if change.by_others]
        is_open = [change for change in changes if change.causes]
        total, by_owners = len(changes), len(changes) - len(by_others) - len(is_open)
        counts = "counts or may count" if any(_MAY_BE_AN_AUTHOR in change.causes for change in changes) else "counts"
        sentences = [
            f"For files in {_count(total, 'pull request')} with an approval that {counts}, {path} names owners but not "
            "the author's account"
        ]
        approvals = "approvals by named owners of all these files"
        if total > 1:
            which = f"In {'all' if by_owners == total else by_owners} of them, evgraph counted"
            sentences.append(f"{which if by_owners else 'In none of them has evgraph counted'} {approvals}")
        elif by_owners:
            sentences.append(f"Evgraph counted {approvals}")
        if by_others:
            who = "it" if total > 1 else "evgraph"
            sentences.append(
                f"For some of these files in {_numbers_of(by_others)}, {who} counted no approval by a named owner"
            )
        if is_open:
            sentences.append(f"Could not tell for {len(is_open)} ({_numbers_of(is_open)}): {_why(is_open, path)}")
        return sentences


class _DocumentComparisonRule(_ComparisonRule):
    """The base of the rules that compare what documents of one kind say.

    Evgraph recognizes the documents, and what they say, by names and words.
    """

    reasoning_class = EvidenceLevel.HEURISTIC
    kind: str
    one: str
    several: str
    read: str  # the attribute that says how many documents were read
    to_compare: str  # what one of them is compared with

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        found = lookup.attributes
        if compared := self._compared(release, lookup):
            return compared
        if found["result"] == "did-not-look":
            unread = [file for file in release.files(self.kind) if file.attributes["state"] == "not-opened"]
            which = f"every {self.one}" if found[self.read] else f"the {self._documents(len(unread))}"
            return did_not_look(f"{_COULD_NOT}evgraph did not read {which}"), [lookup]
        listing = release.lookup("files")
        hidden = hidden_documents(listing)
        if not found[self.read]:
            if hidden:
                return did_not_look(self._could_not_tell(hidden)), [listing]
            return self._none_found(release, lookup)
        outcome, statement, reason = self._unsettled(release, found)
        if hidden and outcome is Outcome.EXPECTATION_NOT_MET:
            # A document that evgraph did not see could agree. What it did see stands last: the owner's policy is of
            # today, and the report says so at the end.
            seen = statement.removeprefix(_NOTHING)
            return did_not_look(f"{_COULD_NOT}{hidden}, and {seen}"), [lookup, listing]
        return (outcome, statement, reason), [lookup]

    def _compared(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited | None:
        """The answer that stands whatever evgraph did not see."""
        raise NotImplementedError

    def _unsettled(self, release: ReleaseGraph, found: dict) -> Answer:
        """The answer if documents were read and `_compared` has none."""
        raise NotImplementedError

    def _none_found(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        return not_there(f"Evgraph found no {self.one} to compare{self.to_compare}"), [lookup]

    def _could_not_tell(self, why: str) -> str:
        return f"Could not tell whether there is a {self.one} to compare, because {why}"

    def _documents(self, count: int) -> str:
        return self.several if count > 1 else self.one


class SecurityPolicyAgreesWithSettingRule(_DocumentComparisonRule):
    """A security policy asks for reports through GitHub's private reporting, and that is switched on.

    It does not show that anyone reads or answers the reports. The setting is that of today.
    """

    id = "security-policy-agrees-with-setting"
    name = "Security policy agrees with GitHub's setting"
    places = ("policy-comparison", "files", "private-reporting")
    kind = "security-policy"
    one = "security policy"
    several = "security policies"
    read = "policies"
    to_compare = " with GitHub's setting for private reporting"

    @staticmethod
    def _name(release: ReleaseGraph, found: dict) -> str:
        is_own = found["repo"] == release.target.attributes["repo"]
        return found["path"] if is_own else f"{found['path']} in {found['repo']}"

    def _compared(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited | None:
        found = lookup.attributes
        if found["says"] != "named":
            return None
        setting = release.lookup("private-reporting")
        names = f"{self._name(release, found)} names private reporting on GitHub"
        if setting.attributes["result"] == "not-allowed":
            answer = not_shown(f"{names}, but GitHub did not show evgraph whether it is switched on")
        elif setting.attributes["enabled"]:
            answer = met(f"{names}, and it is switched on")
        else:
            answer = speaks_against(f"{names}, but it is switched off")
        return answer, [lookup, setting]

    def _unsettled(self, release: ReleaseGraph, found: dict) -> Answer:
        if found["says"] == "unclear":
            return left_open(
                f"{self._name(release, found)} mentions private reporting, but evgraph could not tell whether it "
                "asks for it on GitHub"
            )
        policies = self._documents(found["policies"])
        return not_there(
            f"{_NOTHING}evgraph did not recognize private reporting on this repository in the {policies}"
        )

    def _none_found(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        (outcome, statement, reason), cited = super()._none_found(release, lookup)
        owner = release.lookup("owner-security-policy")
        if owner is None:
            return (outcome, statement, reason), cited
        if owner.attributes["result"] == "not-allowed":
            return not_shown(self._could_not_tell(OWNER_NOT_SHOWN)), [*cited, owner]
        # Only the owner's repository was looked at today, so the statement ends with it.
        if bare := [file for file in release.files(self.kind) if release.is_held_elsewhere(file)]:
            return (outcome, f"{statement}. {bare_files(release, bare)}", reason), [*cited, *bare]
        return (outcome, f"{statement}. {NONE_OF_THE_OWNER}", reason), [*cited, owner]


class CodingStandardToolRanRule(_DocumentComparisonRule):
    """A code analysis tool that a secure coding standard names ran and finished on the released commit.

    It does not show that the rest of the standard is followed, or what the tool found.
    """

    id = "coding-standard-tool-ran"
    name = "A tool that the secure coding standard names ran"
    places = ("coding-standard-comparison", "files", "security-tools")
    kind = "secure-coding-standard"
    one = "secure coding standard"
    several = "secure coding standards"
    read = "standards"
    to_compare = " with the workflow runs"

    def _compared(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited | None:
        by_path: dict[str, list[str]] = {}
        for tool, path in lookup.attributes["tools"]:
            by_path.setdefault(path, []).append(tool)
        if not by_path:
            return None
        tools = list(dict.fromkeys(tool for named in by_path.values() for tool in named))
        *others, last = tools
        any_of_them = f"{', '.join(others)} or {last}" if others else last
        (outcome, statement, reason), cited = answer_on_release(
            release, release.lookup("security-tools"), lambda found: found["tool"] in tools, any_of_them
        )
        names = each_file([f"{path} names {listed(named)}" for path, named in by_path.items()])
        return (outcome, f"{names}. {statement}", reason), [lookup, *cited]

    def _unsettled(self, release: ReleaseGraph, found: dict) -> Answer:
        name = "names" if found["standards"] == 1 else "name"
        standards = self._documents(found["standards"])
        return not_there(f"{_NOTHING}the {standards} {name} no code analysis tool that evgraph knows")


def _pulls(numbers: list[int]) -> str:
    return f"pull request{'' if len(numbers) == 1 else 's'} {_numbers(numbers)}"


def _numbers(numbers: list[int]) -> str:
    return listed([f"#{number}" for number in numbers])


class _LinkedChanges:
    """Changes in one state, by the record that links to them. Only the first record is named, with its own links."""

    def __init__(self, pairs: list[list]) -> None:
        self.path = pairs[0][1]
        self.numbers = [number for number, path in pairs if path == self.path]
        self.other_records = len({path for _, path in pairs}) - 1

    def links(self) -> str:
        return f"{self.path} links to {_pulls(self.numbers)}"

    def and_others(self, one: str, several: str) -> str:
        """How many more records link to such changes. `one` and `several` name the changes."""
        if not self.other_records:
            return ""
        if self.other_records == 1:
            return f", and 1 more record links to {one}"
        return f", and {self.other_records} more records link to {several}"


class SecurityDecisionChangeMergedRule(_DocumentComparisonRule):
    """A security decision record links to a pull request of this repository that was merged before the release.

    It does not show that the change does what the record says, or that it was merged into the released branch.
    """

    id = "security-decision-change-merged"
    name = "A change that a security decision record links to was merged"
    places = ("decision-comparison", "files")
    kind = "security-decision-record"
    one = "security decision record"
    several = "security decision records"
    read = "records"
    to_compare = ""

    def _compared(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited | None:
        found = lookup.attributes
        if not found["merged"]:
            return None
        merged = _LinkedChanges(found["merged"])
        statement = f"{merged.links()}, merged before the release"
        if left_out := [number for number, path in found["not_merged"] if path == merged.path]:
            statement += f"; {_numbers(left_out)}, linked too, {'was' if len(left_out) == 1 else 'were'} not"
        return met(statement + merged.and_others("a merged pull request", "merged pull requests")), [lookup]

    def _unsettled(self, release: ReleaseGraph, found: dict) -> Answer:
        records = self._documents(found["records"])
        if found["result"] == "incomplete":
            link = "links" if found["records"] == 1 else "link"
            return did_not_look(
                f"{_COULD_NOT}the {records} {link} to more issues and pull requests than evgraph looks up"
            )
        if found["not_shown"]:
            which = "the linked change" if found["linked"] == 1 else f"{found['not_shown']} of the linked changes"
            return not_shown(f"{_COULD_NOT}GitHub did not show evgraph {which}")
        if found["not_merged"]:
            changes = _LinkedChanges(found["not_merged"])
            were = "was" if len(changes.numbers) == 1 else "were"
            others = changes.and_others("such a pull request", "such pull requests")
            return speaks_against(f"{changes.links()}, which {were} not merged before the release{others}")
        if found["only_record"]:
            numbers = list(dict.fromkeys(number for number, _ in found["only_record"]))
            return not_there(f"{_NOTHING}{_pulls(numbers)} changed only security decision records")
        return not_there(
            f"{_NOTHING}evgraph recognized no link to a pull request of this repository in the {records}"
        )


_PACKAGE_FILES = ("pyproject.toml", "package.json")
_NO_PACKAGE = "evgraph recognized no package name with the version of this release in the top folder"


class PackageSiteNamesRepositoryRule(_ComparisonRule):
    """PyPI or npm lists provenance for the package of the release that names this repository, and no other origin.

    If npm's provenance names a commit, it must be the released one. It does not show that the provenance is genuine:
    evgraph checks no signature. The answer is that of today.
    """

    id = "package-site-names-repository"
    name = "PyPI or npm lists provenance that names this repository"
    places = ("package-sites", "files")

    def _answer(self, release: ReleaseGraph, lookup: EvidenceNode) -> Cited:
        found, listing = lookup.attributes, release.lookup("files")
        if found["result"] == "did-not-look":
            why = "PyPI and npm were not checked. The option --package-sites switches this on"
            return did_not_look(why), [lookup]
        not_seen = [name for name in _PACKAGE_FILES if name not in found["files"]]
        is_cut = bool(not_seen) and listing.attributes["result"] == "incomplete"
        no_name = f"could not tell the package name from {listed(found['unread_files'])}"
        if not found["packages"]:
            if found["unread_files"]:
                return did_not_look(f"{_COULD_NOT}evgraph {no_name}"), [lookup]
            if is_cut:
                return did_not_look(f"{_COULD_NOT}{PARTIAL_LISTING}, and {_NO_PACKAGE}"), [lookup, listing]
            return not_there(_NOTHING + _NO_PACKAGE), [lookup]

        answers = [self._package(package, release.target.attributes) for package in found["packages"]]
        outcome, _, reason = min(answers, key=self._rank)
        sentences = [statement for _, statement, _ in answers]
        if found["unread_files"]:
            sentences.append(f"Evgraph {no_name}")
        if reason is not Reason.NOT_THERE:
            return (outcome, ". ".join(sentences), reason), [lookup]
        if is_cut:
            sentences.append(f"Evgraph may not have seen {listed(not_seen)}, because {PARTIAL_LISTING}")
        statement = ". ".join(sentences)
        judge = did_not_look if is_cut or found["unread_files"] else not_there
        return judge(statement), [lookup, listing] if is_cut else [lookup]

    @staticmethod
    def _rank(answer: Answer) -> int:
        """A disagreement counts first, then an agreement, then what evgraph could not tell."""
        outcome, _, reason = answer
        if outcome is Outcome.EXPECTATION_NOT_MET:
            return 0 if reason is None else 3
        return 1 if outcome is Outcome.EXPECTATION_MET else 2

    @staticmethod
    def _package(package: dict, target: dict) -> Answer:
        """What the site lists for one package, in one or two sentences."""
        site, name, result = package["site"], f"{package['name']} {package['version']}", package["result"]
        files, asked = package["files"], package["asked"]
        if result == "absent":  # npm answers so for a private package too
            return not_there(f"{site} shows no {name}")
        if result == "unreadable":
            return did_not_look(f"Evgraph could not read the answer of {site} about {name}")
        if result == "no-provenance":
            if asked < files:
                which = f"the first {asked} of {files} files of {name}"
                return did_not_look(f"{site} lists no provenance for {which}. Evgraph did not ask about the others")
            return not_there(f"{site} lists no provenance for {name}")

        names = f"{site} lists provenance for {name} that names"
        others = [repo for repo in package["repositories"] if repo.lower() != target["repo"].lower()]
        is_named = len(others) < len(package["repositories"])
        if others := [*others, *package["other_origins"]]:
            return speaks_against(f"{names} {listed(others)}, not {'only ' if is_named else ''}{target['repo']}")
        released, commits = target["commit_sha"], package["commits"]
        if other_commits := [commit[:7] for commit in commits if commit != released]:
            only = "only " if released in commits else ""
            return speaks_against(
                f"{names} this repository, but commit {listed(other_commits)}, not {only}{released[:7]}"
            )
        statement = f"{names} this repository" + (" and the released commit" if commits else "")
        if site == "PyPI":
            of = _count(files, "file") if asked == files else f"the first {asked} files"
            statement += f", for {package['with_provenance']} of {of}"
        if asked < files:
            statement += f". Evgraph did not ask about {files - asked} more"
        if not package["all_read"]:
            return did_not_look(f"{statement}. Evgraph could not read all provenance that {site} lists for it")
        return met(statement)
