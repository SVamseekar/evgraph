"""Rules about who signed the changes, and whether users can check the files of a release.

Each rule speaks only when the adapter recorded what it rests on. Signatures and attestations are what
GitHub says about them; evgraph verifies none itself. Attestations are those listed on the day of the scan.
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceStrength, Finding, Outcome, Reason

from evgraph_rules._release_graph import REASONING_CLASS, ReleaseGraph, finding, listed
from evgraph_rules.release_settings import _Answer, _met, _not_shown, _not_there, _SettingsRule

_WEBSITE = "by GitHub itself, which signs changes made on its website"
# How a statement names each type, in this order.
_TYPES = {"provenance": "provenance", "sbom": "an SBOM", "release": "release", "other": "another type"}


def _open(statement: str) -> _Answer:
    """No reason: evgraph saw the record, and it does not settle the question."""
    return Outcome.INCONCLUSIVE, statement, None


def _did_not_look(statement: str) -> _Answer:
    return Outcome.INCONCLUSIVE, statement, Reason.DID_NOT_LOOK


def _commits(count: int) -> str:
    return f"{count} commit{'' if count == 1 else 's'}"


def _is(count: int) -> str:
    return "is" if count == 1 else "are"


class CodeSignedByPersonRule(_SettingsRule):
    """GitHub verified a signature by a person on a commit of the release, or the signature of its tag.

    It does not show that the signer wrote the change, or that every commit is signed. GitHub signs what is
    changed on its website, which says nothing about who did it.
    """

    id = "code-signed-by-person"
    name = "Signed by a person"
    place = "signatures"

    def _answer(self, found: dict, tag: str) -> _Answer:
        total, by_person, by_github = found["commits"], found["by_person"], found["by_github"]
        others = self._others(found)
        if by_person:
            parts = ["the tag"] if found["tag_verified"] else []
            parts.append(f"{by_person} of {_commits(total)} by {self._signers(found)}")
            if by_github:
                parts.append(f"{by_github} {_WEBSITE}")
            return _met(f"Verified signatures: {'; '.join([*parts, *others])}")
        if found["tag_verified"]:
            return _met(self._tag_alone(total, by_github, others))
        if not total:
            return _not_there(
                "The release has no commits of its own, and its tag has no signature that GitHub verified"
            )
        if by_github:
            signed = f"{by_github} of {_commits(total)} {_is(by_github)} signed {_WEBSITE}"
            made = "it" if total == 1 else "them"
            return _open(f"{'; '.join([signed, *others])}. This does not show who made {made}")
        if found["unchecked"]:
            return _open("; ".join(others))
        none = "The only commit has no" if total == 1 else f"None of the {total} commits has a"
        # That all of them are unsigned needs no number.
        more = others if found["unverified"] else []
        return _not_there("; ".join([f"{none} signature that GitHub verified", *more]))

    @staticmethod
    def _tag_alone(total: int, by_github: int, others: list[str]) -> str:
        tag = "The tag has a signature that GitHub verified"
        if not total:
            return f"{tag}. The release has no commits of its own"
        none = "the only commit has none" if total == 1 else f"none of the {total} commits has one"
        signed = [f"{_commits(by_github)} {_is(by_github)} signed {_WEBSITE}"] if by_github else []
        return "; ".join([f"{tag}, but {none} by a person", *signed, *others])

    @staticmethod
    def _signers(found: dict) -> str:
        names = [login for login, _ in found["signers"]]
        unnamed = found["by_person"] - sum(count for _, count in found["signers"])
        if unnamed == 1:
            names.append("an account that GitHub does not name")
        elif unnamed:
            names.append("one or more accounts that GitHub does not name")
        return listed(names)

    @staticmethod
    def _others(found: dict) -> list[str]:
        """The commits without a verified signature, so that the numbers of a statement cover all commits."""
        unchecked, unverified, unsigned = found["unchecked"], found["unverified"], found["unsigned"]
        parts = []
        if unchecked:
            what = "signature" if unchecked == 1 else "signatures"
            parts.append(f"GitHub could not check the {what} of {_commits(unchecked)}")
        if unverified:
            has = "has" if unverified == 1 else "have"
            parts.append(f"{_commits(unverified)} {has} a signature that GitHub could not verify")
        if unsigned:
            parts.append(f"{_commits(unsigned)} {_is(unsigned)} unsigned")
        return parts


class ReleaseImmutableRule:
    """RES §3.1 Rule: evaluate(graph) -> list[Finding]. Pure; no graph mutation.

    GitHub marks the release as immutable. It does not show that the release stays: it can be deleted.
    """

    id = "release-immutable"
    name = "The release is immutable"
    reasoning_class = REASONING_CLASS
    evidence_strength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph: EvidenceGraph) -> list[Finding]:
        target = ReleaseGraph(graph).target
        if target is None or "immutable" not in target.attributes:
            return []
        outcome, statement, reason = self._answer(target.attributes["immutable"])
        return [finding(self.id, outcome, statement, [target], reason)]

    @staticmethod
    def _answer(immutable: bool | None) -> _Answer:
        if immutable is None:
            return _not_shown("GitHub did not say whether the release is immutable")
        if immutable:
            return _met(
                "GitHub marks the release as immutable: its tag and files cannot be changed. "
                "The release can still be deleted"
            )
        return _not_there("The release is not immutable: its owner can change its files")


class _AttestationRule(_SettingsRule):
    """The base of the rules about the attestations that GitHub lists for the files of the release."""

    place = "attestations"

    def _answer(self, found: dict, tag: str) -> _Answer:
        files, asked = found["files"], found["asked"]
        if not files:
            return _not_there("The release has no files")
        every = "the only release file" if files == 1 else f"any of the {files} release files"
        if found["result"] == "did-not-look":
            return _did_not_look(
                f"Evgraph could not ask for attestations, because GitHub gives no digest for {every}"
            )
        if found["result"] == "not-allowed":
            if "missing_permission" in found:
                return _not_shown("GitHub did not show evgraph the attestations of the release files")
            return _not_shown(
                f"GitHub listed no attestation for {every}, "
                "and its answer does not say whether there are none or whether it did not show them"
            )
        if found["listed"]:
            return self._judge(found, dict(found["types"]))
        if asked == files:
            return _not_there(f"GitHub lists no attestation for {every}")
        return _did_not_look(
            f"GitHub lists no attestation for {_of_files(asked, found)}{_no_answer(asked, found)}"
        )

    def _judge(self, found: dict, types: dict[str, int]) -> _Answer:
        raise NotImplementedError


def _of_files(count: int, found: dict) -> str:
    return f"{count} of {found['files']} release file{'' if found['files'] == 1 else 's'}"


def _no_answer(said: int, found: dict) -> str:
    """What to add if some files have no answer. `said` is the number of files the statement is about."""
    missing = found["files"] - found["asked"]
    if not missing:
        return ""
    if said < found["asked"]:  # then "the other" files would include some with an answer
        return f"; evgraph has no answer for {missing} of the files"
    return f"; evgraph has no answer for the other {'file' if missing == 1 else f'{missing} files'}"


class AttestationListedForReleaseFilesRule(_AttestationRule):
    """GitHub lists an attestation for at least one file of the release.

    It does not show that the attestation is valid, which evgraph does not verify. GitHub itself makes a
    release attestation for each file of an immutable release, and that is not build provenance.
    """

    id = "attestation-listed-for-release-files"
    name = "Attestations listed for the release files"

    def _judge(self, found: dict, types: dict[str, int]) -> _Answer:
        count = found["listed"]
        if set(types) == {"release"}:
            kinds = ", but only release attestations, which are not build provenance"
        else:
            kinds = ": " + ", ".join(f"{words} for {types[kind]}" for kind, words in _TYPES.items() if kind in types)
        return _met(f"GitHub lists attestations for {_of_files(count, found)}{kinds}{_no_answer(count, found)}")


class ProvenanceOrSbomAttestationListedRule(_AttestationRule):
    """GitHub lists a provenance or SBOM attestation for at least one file of the release.

    It does not show that the attestation is valid, or that its content is complete or correct.
    """

    id = "provenance-or-sbom-attestation-listed"
    name = "Provenance or SBOM attestation listed"

    def _judge(self, found: dict, types: dict[str, int]) -> _Answer:
        found_types = [kind for kind in ("provenance", "sbom") if kind in types]
        if found_types:
            *first, last = found_types
            names = [f"{_TYPES[kind]} for {types[kind]} and " for kind in first]
            which = f"{''.join(names)}{_TYPES[last]} for {_of_files(types[last], found)}"
            return _met(f"GitHub lists {which}{_no_answer(max(types[kind] for kind in found_types), found)}")
        count = found["listed"]
        statement = f"GitHub lists attestations for {_of_files(count, found)}, but no provenance and no SBOM"
        if found["asked"] == found["files"]:
            return _not_there(statement)
        return _did_not_look(statement + _no_answer(count, found))
