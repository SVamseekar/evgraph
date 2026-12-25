"""Rules about who signed the changes, and whether users can check the files of a release.

Each rule speaks only when the adapter recorded what it rests on. Signatures and attestations are what
GitHub says about them; evgraph verifies none itself. Attestations are those listed on the day of the scan.
"""

from __future__ import annotations

from evgraph_core import EvidenceGraph, EvidenceStrength, Finding

from evgraph_rules._release_graph import (
    MAX_LISTED,
    REASONING_CLASS,
    Answer,
    LookupRule,
    ReleaseGraph,
    did_not_look,
    finding,
    left_open,
    listed,
    met,
    not_shown,
    not_there,
)

# What to say of a tag without a verified signature, by the kind of its signature. Others need no words.
_TAG_SIGNATURES = {
    "unverified": "{} tag has a signature that GitHub could not verify",
    "unchecked": "GitHub could not check the signature of {} tag",
    "not-said": "GitHub did not say whether {} tag is signed",
}
_WEBSITE = "signed by GitHub itself, which signs changes made on its website"
# How a statement names each type, in this order.
_TYPES = {"provenance": "provenance", "sbom": "an SBOM", "release": "release", "other": "another type"}


def _commits(count: int) -> str:
    return f"{count} commit{'' if count == 1 else 's'}"


def _is(count: int) -> str:
    return "is" if count == 1 else "are"


class CodeSignedByPersonRule(LookupRule):
    """GitHub verified a signature by a person on a commit of the release, or the signature of its tag.

    It does not show that the signer wrote the change, or that every commit is signed. GitHub signs what is
    changed on its website, which says nothing about who did it.
    """

    id = "code-signed-by-person"
    name = "Signed by a person"
    place = "signatures"

    def _answer(self, found: dict, tag: str) -> Answer:
        total, by_person, by_github = found["commits"], found["by_person"], found["by_github"]
        others = self._others(found)
        tag_signature = found["tag_signature"]
        if by_person:
            parts = ["the tag"] if tag_signature == "verified" else []
            parts.append(f"{by_person} of {_commits(total)} signed by {self._signers(found)}")
            if by_github:
                parts.append(f"{by_github} {_WEBSITE}")
            return met(f"Verified signatures: {'; '.join([*parts, *others])}")
        if tag_signature == "verified":
            return met(self._tag_alone(total, by_github, others))
        # GitHub's check of the tag is missing, so the tag may have a good signature.
        tag_open = tag_signature in ("unchecked", "not-said")
        about_tag = _TAG_SIGNATURES.get(tag_signature)
        if not total:
            about_tag = (about_tag or "{} tag has no signature that GitHub verified").format("its")
            answer = left_open if tag_open else not_there
            return answer(f"The release has no commits of its own, and {about_tag}")
        first = [] if about_tag is None else [about_tag.format("the" if tag_open else "The")]
        if by_github:
            signed = f"{by_github} of {_commits(total)} {_is(by_github)} {_WEBSITE}"
            made = "it" if total == 1 else "them"
            return left_open(f"{'; '.join([*first, signed, *others])}. This does not show who made {made}")
        if found["unchecked"] or tag_open:
            return left_open("; ".join([*first, *others]))
        none = "the only commit has no" if total == 1 else f"none of the {total} commits has a"
        if not first:
            none = none[0].upper() + none[1:]
        # That all of them are unsigned needs no number.
        more = others if found["unverified"] else []
        return not_there("; ".join([*first, f"{none} signature that GitHub verified", *more]))

    @staticmethod
    def _tag_alone(total: int, by_github: int, others: list[str]) -> str:
        tag = "The tag has a signature that GitHub verified"
        if not total:
            return f"{tag}. The release has no commits of its own"
        none = "the only commit has none" if total == 1 else f"none of the {total} commits has one"
        signed = [f"{_commits(by_github)} {_is(by_github)} {_WEBSITE}"] if by_github else []
        return "; ".join([f"{tag}, but {none} by a person", *signed, *others])

    @staticmethod
    def _signers(found: dict) -> str:
        names = [login for login, _ in found["signers"]]
        unnamed = found["by_person"] - sum(count for _, count in found["signers"])
        if not unnamed:
            return listed(names)
        # Commits without a name can be by one account or by several, so nothing here counts signers.
        if len(names) > MAX_LISTED:
            return f"{', '.join(names[:MAX_LISTED])} and others"
        who = "an account" if unnamed == 1 else "one or more accounts"
        return f"{', '.join(names)}{' and ' if names else ''}{who} that GitHub does not name"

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
    def _answer(immutable: bool | None) -> Answer:
        if immutable is None:
            return not_shown("GitHub did not say whether the release is immutable")
        if immutable:
            return met(
                "GitHub marks the release as immutable: its tag and files cannot be changed. "
                "The release can still be deleted"
            )
        return not_there("The release is not immutable: its files can still be changed")


class _AttestationRule(LookupRule):
    """The base of the rules about the attestations that GitHub lists for the files of the release."""

    place = "attestations"

    def _answer(self, found: dict, tag: str) -> Answer:
        files, asked = found["files"], found["asked"]
        if not files:
            return not_there("The release has no files")
        every = "the only release file" if files == 1 else f"any of the {files} release files"
        if found["result"] == "did-not-look":
            return did_not_look(
                f"Evgraph could not ask for attestations, because GitHub gives no digest for {every}"
            )
        if found["result"] == "not-allowed":
            if "missing_permission" in found:
                return not_shown("GitHub did not show evgraph the attestations of the release files")
            # Not every file was asked about if there are many, or if GitHub gives no digest for some.
            asked_about = every if files == 1 else "the release files that evgraph asked about"
            return not_shown(
                f"GitHub listed no attestation for {asked_about}, "
                "and its answer does not say whether there are none or whether it did not show them"
            )
        if found["listed"]:
            return self._judge(found, dict(found["types"]))
        if asked == files:
            return not_there(f"GitHub lists no attestation for {every}")
        return _not_every_file(
            f"GitHub lists no attestation for {_of_files(asked, found)}{_no_answer(asked, found)}", found
        )

    def _judge(self, found: dict, types: dict[str, int]) -> Answer:
        raise NotImplementedError


def _not_every_file(statement: str, found: dict) -> Answer:
    """Some files have no answer: GitHub refused it, or else evgraph did not ask."""
    return not_shown(statement) if found["refused"] else did_not_look(statement)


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

    def _judge(self, found: dict, types: dict[str, int]) -> Answer:
        count = found["listed"]
        if set(types) == {"release"}:
            kinds = ", but only release attestations, which are not build provenance"
        else:
            kinds = ": " + ", ".join(f"{words} for {types[kind]}" for kind, words in _TYPES.items() if kind in types)
        return met(f"GitHub lists attestations for {_of_files(count, found)}{kinds}{_no_answer(count, found)}")


class ProvenanceOrSbomAttestationListedRule(_AttestationRule):
    """GitHub lists a provenance or SBOM attestation for at least one file of the release.

    It does not show that the attestation is valid, or that its content is complete or correct.
    """

    id = "provenance-or-sbom-attestation-listed"
    name = "Provenance or SBOM attestation listed"

    def _judge(self, found: dict, types: dict[str, int]) -> Answer:
        found_types = [kind for kind in ("provenance", "sbom") if kind in types]
        if found_types:
            *first, last = found_types
            names = [f"{_TYPES[kind]} for {types[kind]} and " for kind in first]
            which = f"{''.join(names)}{_TYPES[last]} for {_of_files(types[last], found)}"
            return met(f"GitHub lists {which}{_no_answer(max(types[kind] for kind in found_types), found)}")
        count = found["listed"]
        statement = f"GitHub lists attestations for {_of_files(count, found)}, but no provenance and no SBOM"
        if found["asked"] == found["files"]:
            return not_there(statement)
        return _not_every_file(statement + _no_answer(count, found), found)
