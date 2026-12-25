import pytest
from evgraph_core import EvidenceLevel, EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import (
    AttestationListedForReleaseFilesRule,
    CodeSignedByPersonRule,
    ProvenanceOrSbomAttestationListedRule,
    ReleaseImmutableRule,
)
from release_graphs import pull, release_graph

MET, NOT_MET, UNKNOWN = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE
NOT_THERE, NOT_SHOWN, NOT_LOOKED = Reason.NOT_THERE, Reason.NOT_ALLOWED_TO_LOOK, Reason.DID_NOT_LOOK
WEBSITE = "signed by GitHub itself, which signs changes made on its website"


def only(rule, graph):
    findings = rule.evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def check(rule_class, lookup, outcome, reason, statement):
    found = only(rule_class(), release_graph([pull()], lookups=lookup))
    assert (found.statement, found.outcome, found.reason) == (statement, outcome, reason)
    assert found.cited_node_ids == ("release_v1.1.0", f"lookup_{next(iter(lookup))}")


def signatures(commits, *signers, tag=None, by_person=None, **counts):
    """`signers` are (login, commits) pairs. `by_person` is given if some signers have no login."""
    by_person = sum(number for _, number in signers) if by_person is None else by_person
    kinds = {"by_github": 0, "unverified": 0, "unchecked": 0, **counts}
    unsigned = commits - by_person - sum(kinds.values())
    assert unsigned >= 0
    return {"signatures": {"result": "looked", "commits": commits, "by_person": by_person, "unsigned": unsigned,
                           **kinds, "signers": [list(each) for each in signers], "tag_signature": tag}}


def attestations(files, asked=None, listed=0, result="looked", permission=None, refused=0, **types):
    asked = files if asked is None else asked
    missing = {} if permission is None else {"missing_permission": permission}
    return {"attestations": {"result": result, "files": files, "asked": asked, "refused": refused, "listed": listed,
                             "types": [list(each) for each in sorted(types.items())], **missing, "as_of": "scan"}}


@pytest.mark.parametrize("lookup, statement", [
    (signatures(23, ("davidism", 13), tag="verified", by_github=8),
     f"Verified signatures: the tag; 13 of 23 commits signed by davidism; 8 {WEBSITE}; 2 commits are unsigned"),
    *((signatures(2, ("ann", 1), tag=tag), "Verified signatures: 1 of 2 commits signed by ann; 1 commit is unsigned")
      for tag in ("unchecked", "not-said", "unverified")),
    (signatures(1, ("ann", 1)), "Verified signatures: 1 of 1 commit signed by ann"),
    (signatures(4, ("ann", 2), ("bob", 1), tag="unsigned"),
     "Verified signatures: 3 of 4 commits signed by ann and bob; 1 commit is unsigned"),
    (signatures(9, *((name, 1) for name in "abcde"), unverified=1, unchecked=2),
     "Verified signatures: 5 of 9 commits signed by a, b, c and 2 more; GitHub could not check the signatures of 2 commits; "
     "1 commit has a signature that GitHub could not verify; 1 commit is unsigned"),
    (signatures(3, ("ann", 1), by_person=2, unchecked=1),
     "Verified signatures: 2 of 3 commits signed by ann and an account that GitHub does not name; "
     "GitHub could not check the signature of 1 commit"),
    (signatures(2, by_person=2),
     "Verified signatures: 2 of 2 commits signed by one or more accounts that GitHub does not name"),
    (signatures(1, by_person=1),
     "Verified signatures: 1 of 1 commit signed by an account that GitHub does not name"),
    (signatures(5, ("a", 1), ("b", 1), by_person=5),
     "Verified signatures: 5 of 5 commits signed by a, b and one or more accounts that GitHub does not name"),
    (signatures(6, *((name, 1) for name in "abc"), by_person=6),
     "Verified signatures: 6 of 6 commits signed by a, b, c and one or more accounts that GitHub does not name"),
    (signatures(8, *((name, 1) for name in "abcde"), by_person=8),
     "Verified signatures: 8 of 8 commits signed by a, b, c and others"),
])
def test_commits_signed_by_a_person(lookup, statement):
    check(CodeSignedByPersonRule, lookup, MET, None, statement)


@pytest.mark.parametrize("lookup, statement", [
    (signatures(3, tag="verified"),
     "The tag has a signature that GitHub verified, but none of the 3 commits has one by a person; "
     "3 commits are unsigned"),
    (signatures(1, tag="verified", by_github=1),
     f"The tag has a signature that GitHub verified, but the only commit has none by a person; "
     f"1 commit is {WEBSITE}"),
    (signatures(6, tag="verified", by_github=2, unverified=2, unchecked=1),
     f"The tag has a signature that GitHub verified, but none of the 6 commits has one by a person; "
     f"2 commits are {WEBSITE}; GitHub could not check the signature of 1 commit; "
     f"2 commits have a signature that GitHub could not verify; 1 commit is unsigned"),
    (signatures(0, tag="verified"),
     "The tag has a signature that GitHub verified. The release has no commits of its own"),
])
def test_a_verified_tag_alone_says_so(lookup, statement):
    check(CodeSignedByPersonRule, lookup, MET, None, statement)


@pytest.mark.parametrize("lookup, statement", [
    (signatures(3, by_github=3),
     f"3 of 3 commits are {WEBSITE}. This does not show who made them"),
    (signatures(1, by_github=1), f"1 of 1 commit is {WEBSITE}. This does not show who made it"),
    (signatures(5, tag="unsigned", by_github=3),
     f"3 of 5 commits are {WEBSITE}; 2 commits are unsigned. This does not show who made them"),
    (signatures(5, by_github=1, unverified=1, unchecked=3),
     f"1 of 5 commits is {WEBSITE}; GitHub could not check the signatures of 3 commits; "
     f"1 commit has a signature that GitHub could not verify. This does not show who made them"),
    (signatures(2, unchecked=2), "GitHub could not check the signatures of 2 commits"),
    (signatures(4, unchecked=1, unverified=1),
     "GitHub could not check the signature of 1 commit; 1 commit has a signature that GitHub could not verify; "
     "2 commits are unsigned"),
    (signatures(1, tag="unchecked"), "GitHub could not check the signature of the tag; 1 commit is unsigned"),
    (signatures(4, tag="unchecked", unverified=1, unchecked=2),
     "GitHub could not check the signature of the tag; GitHub could not check the signatures of 2 commits; "
     "1 commit has a signature that GitHub could not verify; 1 commit is unsigned"),
    (signatures(3, tag="unchecked", by_github=2),
     f"GitHub could not check the signature of the tag; 2 of 3 commits are {WEBSITE}; 1 commit is unsigned. "
     "This does not show who made them"),
    (signatures(3, tag="not-said"), "GitHub did not say whether the tag is signed; 3 commits are unsigned"),
    (signatures(0, tag="unchecked"),
     "The release has no commits of its own, and GitHub could not check the signature of its tag"),
    (signatures(0, tag="not-said"),
     "The release has no commits of its own, and GitHub did not say whether its tag is signed"),
    (signatures(1, tag="unverified", by_github=1),
     f"The tag has a signature that GitHub could not verify; 1 of 1 commit is {WEBSITE}. "
     "This does not show who made it"),
    (signatures(2, tag="unverified", unchecked=1),
     "The tag has a signature that GitHub could not verify; GitHub could not check the signature of 1 commit; "
     "1 commit is unsigned"),
])
def test_signatures_that_leave_it_open(lookup, statement):
    check(CodeSignedByPersonRule, lookup, UNKNOWN, None, statement)


@pytest.mark.parametrize("lookup, statement", [
    (signatures(3), "None of the 3 commits has a signature that GitHub verified"),
    (signatures(1, tag="unsigned"), "The only commit has no signature that GitHub verified"),
    (signatures(3, unverified=2),
     "None of the 3 commits has a signature that GitHub verified; 2 commits have a signature that GitHub could not "
     "verify; 1 commit is unsigned"),
    (signatures(3, tag="unverified"),
     "The tag has a signature that GitHub could not verify; none of the 3 commits has a signature that GitHub "
     "verified"),
    (signatures(1, tag="unverified", unverified=1),
     "The tag has a signature that GitHub could not verify; the only commit has no signature that GitHub verified; "
     "1 commit has a signature that GitHub could not verify"),
    (signatures(0, tag="unverified"),
     "The release has no commits of its own, and its tag has a signature that GitHub could not verify"),
    (signatures(0), "The release has no commits of its own, and its tag has no signature that GitHub verified"),
    (signatures(0, tag="unsigned"),
     "The release has no commits of its own, and its tag has no signature that GitHub verified"),
])
def test_no_verified_signature(lookup, statement):
    check(CodeSignedByPersonRule, lookup, NOT_MET, NOT_THERE, statement)


@pytest.mark.parametrize("immutable, outcome, reason, statement", [
    (True, MET, None, "GitHub marks the release as immutable: its tag and files cannot be changed. "
                      "The release can still be deleted"),
    (False, NOT_MET, NOT_THERE, "The release is not immutable: its files can still be changed"),
    (None, UNKNOWN, NOT_SHOWN, "GitHub did not say whether the release is immutable"),
])
def test_immutable_release(immutable, outcome, reason, statement):
    found = only(ReleaseImmutableRule(), release_graph([pull()], release={"immutable": immutable}))
    assert (found.statement, found.outcome, found.reason) == (statement, outcome, reason)
    assert found.cited_node_ids == ("release_v1.1.0",)


@pytest.mark.parametrize("lookup, statement", [
    (attestations(22, listed=22, provenance=21, release=22),
     "GitHub lists attestations for 22 of 22 release files: provenance for 21, release for 22"),
    (attestations(9, listed=8, other=1, provenance=8, release=7, sbom=3),
     "GitHub lists attestations for 8 of 9 release files: provenance for 8, an SBOM for 3, release for 7, "
     "another type for 1"),
    (attestations(1, listed=1, provenance=1), "GitHub lists attestations for 1 of 1 release file: provenance for 1"),
    (attestations(120, asked=100, listed=100, provenance=100),
     "GitHub lists attestations for 100 of 120 release files: provenance for 100; "
     "evgraph has no answer for the other 20 files"),
    (attestations(120, asked=119, listed=100, provenance=100),
     "GitHub lists attestations for 100 of 120 release files: provenance for 100; "
     "evgraph has no answer for 1 of the files"),
    (attestations(8, listed=8, release=8),
     "GitHub lists attestations for 8 of 8 release files, but only release attestations, "
     "which are not build provenance"),
    (attestations(8, asked=7, listed=7, release=7),
     "GitHub lists attestations for 7 of 8 release files, but only release attestations, "
     "which are not build provenance; evgraph has no answer for the other file"),
])
def test_listed_attestations(lookup, statement):
    check(AttestationListedForReleaseFilesRule, lookup, MET, None, statement)


NEITHER_TYPE = [
    (attestations(8, listed=8, release=8), NOT_MET, NOT_THERE,
     "GitHub lists attestations for 8 of 8 release files, but no provenance and no SBOM"),
    (attestations(8, listed=5, other=5), NOT_MET, NOT_THERE,
     "GitHub lists attestations for 5 of 8 release files, but no provenance and no SBOM"),
    (attestations(120, asked=100, listed=100, release=100), UNKNOWN, NOT_LOOKED,
     "GitHub lists attestations for 100 of 120 release files, but no provenance and no SBOM; "
     "evgraph has no answer for the other 20 files"),
    (attestations(3, asked=2, listed=2, refused=1, release=2), UNKNOWN, NOT_SHOWN,
     "GitHub lists attestations for 2 of 3 release files, but no provenance and no SBOM; "
     "evgraph has no answer for the other file"),
]


@pytest.mark.parametrize("lookup, outcome, reason, statement", [
    (attestations(22, listed=22, provenance=21, release=22), MET, None,
     "GitHub lists provenance for 21 of 22 release files"),
    (attestations(4, listed=4, sbom=2, release=4), MET, None, "GitHub lists an SBOM for 2 of 4 release files"),
    (attestations(4, asked=3, listed=3, provenance=3, sbom=1), MET, None,
     "GitHub lists provenance for 3 and an SBOM for 1 of 4 release files; evgraph has no answer for the other file"),
    (attestations(4, asked=3, listed=3, provenance=3), MET, None,
     "GitHub lists provenance for 3 of 4 release files; evgraph has no answer for the other file"),
    *NEITHER_TYPE,
])
def test_listed_provenance_or_sbom(lookup, outcome, reason, statement):
    check(ProvenanceOrSbomAttestationListedRule, lookup, outcome, reason, statement)


UNCLEAR = "and its answer does not say whether there are none or whether it did not show them"


@pytest.mark.parametrize("rule_class", [AttestationListedForReleaseFilesRule, ProvenanceOrSbomAttestationListedRule])
@pytest.mark.parametrize("lookup, outcome, reason, statement", [
    (attestations(0), NOT_MET, NOT_THERE, "The release has no files"),
    (attestations(8), NOT_MET, NOT_THERE, "GitHub lists no attestation for any of the 8 release files"),
    (attestations(1), NOT_MET, NOT_THERE, "GitHub lists no attestation for the only release file"),
    (attestations(8, asked=5), UNKNOWN, NOT_LOOKED,
     "GitHub lists no attestation for 5 of 8 release files; evgraph has no answer for the other 3 files"),
    (attestations(2, asked=1, refused=1), UNKNOWN, NOT_SHOWN,
     "GitHub lists no attestation for 1 of 2 release files; evgraph has no answer for the other file"),
    (attestations(8, asked=0, result="not-allowed"), UNKNOWN, NOT_SHOWN,
     f"GitHub listed no attestation for the release files that evgraph asked about, {UNCLEAR}"),
    (attestations(120, asked=0, result="not-allowed"), UNKNOWN, NOT_SHOWN,
     f"GitHub listed no attestation for the release files that evgraph asked about, {UNCLEAR}"),
    (attestations(1, asked=0, result="not-allowed"), UNKNOWN, NOT_SHOWN,
     f"GitHub listed no attestation for the only release file, {UNCLEAR}"),
    (attestations(8, asked=0, result="not-allowed", permission="attestations: read"), UNKNOWN, NOT_SHOWN,
     "GitHub did not show evgraph the attestations of the release files"),
    (attestations(8, asked=0, result="did-not-look"), UNKNOWN, NOT_LOOKED,
     "Evgraph could not ask for attestations, because GitHub gives no digest for any of the 8 release files"),
    (attestations(1, asked=0, result="did-not-look"), UNKNOWN, NOT_LOOKED,
     "Evgraph could not ask for attestations, because GitHub gives no digest for the only release file"),
])
def test_without_a_listed_attestation(rule_class, lookup, outcome, reason, statement):
    check(rule_class, lookup, outcome, reason, statement)


@pytest.mark.parametrize("rule_id, rule_class, place", [
    ("code-signed-by-person", CodeSignedByPersonRule, "signatures"),
    ("release-immutable", ReleaseImmutableRule, None),
    ("attestation-listed-for-release-files", AttestationListedForReleaseFilesRule, "attestations"),
    ("provenance-or-sbom-attestation-listed", ProvenanceOrSbomAttestationListedRule, "attestations"),
])
def test_rule_identity_and_silence_without_its_record(rule_id, rule_class, place):
    rule = rule_class()
    assert (rule.id, rule.reasoning_class) == (rule_id, EvidenceLevel.CONSISTENCY)
    assert rule_strength(rule) == EvidenceStrength.RECORDED_BY_PLATFORM
    everything = {**signatures(1), **attestations(1)}
    others = {name: value for name, value in everything.items() if name != place}
    assert rule.evaluate(release_graph([pull()], lookups=others)) == []
