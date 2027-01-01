from importlib.metadata import entry_points

import pytest
from evgraph_core import EvidenceLevel, EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import (
    AdvisoryAgreesWithDatabaseRule,
    ChecksumFileAgreesWithGitHubRule,
    CodeOwnerApprovedChangeRule,
    CodingStandardToolRanRule,
    PackageSiteNamesRepositoryRule,
    SbomAgreesWithLockfileRule,
    SecurityDecisionChangeMergedRule,
    SecurityPolicyAgreesWithSettingRule,
)
from release_graphs import (
    AFTER_MERGE,
    PUBLISHED,
    compared_checksums,
    compared_decisions,
    compared_language,
    compared_owners,
    compared_policy,
    compared_sbom,
    compared_standard,
    listed_package,
    owned_files,
    owned_pull,
    package_sites,
    pull,
    release_graph,
    review,
    unread_language,
)

MET, NOT_MET, UNKNOWN = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE
NOT_THERE, NOT_SHOWN, DID_NOT = Reason.NOT_THERE, Reason.NOT_ALLOWED_TO_LOOK, Reason.DID_NOT_LOOK
LISTING = {"result": "looked", "has_c_files": False, "unread_documents": 0, "unread_places": []}
CUT, LINKED_PLACE, UNREAD = {"result": "incomplete"}, {"unread_places": ["docs"]}, {"unread_documents": 1}
WHY_CUT = "GitHub sent only part of the list of files"
WHY_PLACE = "docs is a link or submodule that evgraph did not follow"
WHY_UNREAD = "evgraph did not read 1 document that is a link, too large or not text"
RULES = {
    SecurityPolicyAgreesWithSettingRule: "security-policy-agrees-with-setting",
    ChecksumFileAgreesWithGitHubRule: "checksum-file-agrees-with-github",
    SbomAgreesWithLockfileRule: "sbom-agrees-with-lockfile",
    CodeOwnerApprovedChangeRule: "code-owner-approved-change",
    CodingStandardToolRanRule: "coding-standard-tool-ran",
    SecurityDecisionChangeMergedRule: "security-decision-change-merged",
    PackageSiteNamesRepositoryRule: "package-site-names-repository",
}


def only(rule, graph):
    findings = rule().evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def answer(rule, graph):
    found = only(rule, graph)
    return found.outcome, found.reason, found.statement


def document(kind, path="SECURITY.md", state="not-opened", **more):
    return {"kind": kind, "path": path, "state": state, "as_of": "release", **more}


# --- the security policy and the setting ---

ON = {"result": "looked", "enabled": True, "as_of": "scan"}
OFF = {**ON, "enabled": False}
REFUSED = {"result": "not-allowed", "as_of": "scan"}
UNREAD_POLICY = document("security-policy")
OWNERS = {"repo": "o/.github", "as_of": "scan"}


def policy_graph(comparison, setting=ON, *files, owner=None, **listing):
    lookups = {"policy-comparison": comparison, "private-reporting": setting, "files": {**LISTING, **listing}}
    if owner:
        lookups["owner-security-policy"] = {"result": owner, "as_of": "scan"}
    return release_graph([pull()], lookups=lookups, files=files)


NAMES = "SECURITY.md names private reporting on GitHub, "
NO_POLICY = "Evgraph found no security policy to compare with GitHub's setting for private reporting"
CANNOT_TELL_POLICY = "Could not tell whether there is a security policy to compare, because "
NOT_NAMED = "evgraph did not recognize private reporting on this repository in the security policy"
NO_POLICIES = {"policies": 0}
WITH_OWNER = {**NO_POLICIES, "as_of": "scan"}

POLICY = [
    (policy_graph(compared_policy("named")), MET, None, NAMES + "and it is switched on"),
    (policy_graph(compared_policy("named"), OFF), NOT_MET, None, NAMES + "but it is switched off"),
    (policy_graph(compared_policy("named"), REFUSED), UNKNOWN, NOT_SHOWN,
     NAMES + "but GitHub did not show evgraph whether it is switched on"),
    (policy_graph(compared_policy("named", **OWNERS), owner="looked"), MET, None,
     "SECURITY.md in o/.github names private reporting on GitHub, and it is switched on"),
    # What evgraph could not see does not change what it read.
    (policy_graph(compared_policy("named"), OFF, **CUT), NOT_MET, None, NAMES + "but it is switched off"),
    (policy_graph(compared_policy("unclear")), UNKNOWN, None,
     "SECURITY.md mentions private reporting, but evgraph could not tell whether it asks for it on GitHub"),
    (policy_graph(compared_policy("unclear"), **UNREAD), UNKNOWN, None,
     "SECURITY.md mentions private reporting, but evgraph could not tell whether it asks for it on GitHub"),
    (policy_graph(compared_policy()), NOT_MET, NOT_THERE, "Nothing to compare: " + NOT_NAMED),
    (policy_graph(compared_policy("elsewhere")), NOT_MET, NOT_THERE, "Nothing to compare: " + NOT_NAMED),
    (policy_graph(compared_policy(policies=2)), NOT_MET, NOT_THERE,
     "Nothing to compare: evgraph did not recognize private reporting on this repository in the security policies"),
    (policy_graph(compared_policy(), **UNREAD), UNKNOWN, DID_NOT,
     f"Could not compare: {WHY_UNREAD}, and {NOT_NAMED}"),
    (policy_graph(compared_policy(result="did-not-look"), ON, UNREAD_POLICY), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read every security policy"),
    (policy_graph(compared_policy("unclear", result="did-not-look"), ON, UNREAD_POLICY), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read every security policy"),
    (policy_graph(compared_policy(result="did-not-look", **NO_POLICIES), ON, UNREAD_POLICY), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read the security policy"),
    (policy_graph(compared_policy(result="did-not-look", **NO_POLICIES), ON, UNREAD_POLICY, UNREAD_POLICY),
     UNKNOWN, DID_NOT, "Could not compare: evgraph did not read the security policies"),
    (policy_graph(compared_policy(**NO_POLICIES)), NOT_MET, NOT_THERE, NO_POLICY),
    (policy_graph(compared_policy(**NO_POLICIES), ON, document("security-policy", state="template")),
     NOT_MET, NOT_THERE, NO_POLICY),
    (policy_graph(compared_policy(**NO_POLICIES), **CUT), UNKNOWN, DID_NOT, CANNOT_TELL_POLICY + WHY_CUT),
    (policy_graph(compared_policy(**NO_POLICIES), **LINKED_PLACE), UNKNOWN, DID_NOT, CANNOT_TELL_POLICY + WHY_PLACE),
    (policy_graph(compared_policy(**NO_POLICIES), **UNREAD), UNKNOWN, DID_NOT, CANNOT_TELL_POLICY + WHY_UNREAD),
    (policy_graph(compared_policy(**WITH_OWNER), owner="not-allowed"), UNKNOWN, NOT_SHOWN,
     CANNOT_TELL_POLICY + "GitHub did not show evgraph whether the owner has one for all repositories"),
    (policy_graph(compared_policy(**WITH_OWNER), owner="not-allowed", **UNREAD), UNKNOWN, DID_NOT,
     CANNOT_TELL_POLICY + WHY_UNREAD),
    # The end is about today, and so is what the owner's repository holds.
    (policy_graph(compared_policy(**WITH_OWNER), owner="looked"), NOT_MET, NOT_THERE,
     NO_POLICY + ". None found in a public .github repository of the owner either"),
    (policy_graph(compared_policy(**WITH_OWNER), ON, document("security-policy", "docs/security-policy.md", "empty"),
                  owner="looked"), NOT_MET, NOT_THERE,
     NO_POLICY + ". None found in a public .github repository of the owner either"),
    (policy_graph(compared_policy(**WITH_OWNER), ON, document("security-policy", state="template", repo="o/.github"),
                  owner="looked"), NOT_MET, NOT_THERE,
     NO_POLICY + ". SECURITY.md in o/.github still holds the unfilled text of GitHub's template"),
]


@pytest.mark.parametrize("graph, outcome, reason, statement", POLICY)
def test_policy(graph, outcome, reason, statement):
    assert answer(SecurityPolicyAgreesWithSettingRule, graph) == (outcome, reason, statement)


# --- checksum files ---


def checksum_graph(*differ, **found):
    return release_graph([pull()], lookups={"checksum-comparison": compared_checksums(*differ, **found)})


STATE = "The checksum files state the SHA-256 that GitHub recorded for "
STATES = "The checksum file states the SHA-256 that GitHub recorded for "
ANOTHER = "The checksum file states another SHA-256 than GitHub recorded for "
NONE_COMMON = "evgraph recognized no SHA-256 of another release file for which GitHub recorded one"

CHECKSUMS = [
    (checksum_graph(agree=21), MET, None, STATES + "21 of 22 release files"),
    (checksum_graph(agree=21, files=2, read=2), MET, None, STATE + "21 of 22 release files"),
    (checksum_graph(agree=1, files=2, read=1), MET, None,
     STATES + "1 of 22 release files. Evgraph read no SHA-256 in 1 other checksum file"),
    (checksum_graph(agree=29, files=5, read=3, release_files=32), MET, None,
     STATE + "29 of 32 release files. Evgraph read no SHA-256 in 2 other checksum files"),
    (checksum_graph("x.zip"), NOT_MET, None, ANOTHER + "x.zip"),
    (checksum_graph("x.zip", agree=20, files=2), NOT_MET, None,
     ANOTHER + "x.zip. Evgraph read no SHA-256 in 1 other checksum file"),
    (checksum_graph(*"abcde", files=2, read=2), NOT_MET, None,
     "The checksum files state another SHA-256 than GitHub recorded for a, b, c and 2 more"),
    (checksum_graph(read=0), UNKNOWN, DID_NOT, "Could not compare: evgraph read no SHA-256 in 1 checksum file"),
    (checksum_graph(files=2, read=0), UNKNOWN, DID_NOT,
     "Could not compare: evgraph read no SHA-256 in 2 checksum files"),
    (checksum_graph(), NOT_MET, NOT_THERE, f"Nothing to compare: in the checksum file, {NONE_COMMON}"),
    (checksum_graph(files=2, read=2), NOT_MET, NOT_THERE,
     f"Nothing to compare: in the checksum files, {NONE_COMMON}"),
    (checksum_graph(files=2), UNKNOWN, DID_NOT,
     f"Could not compare: in the checksum file, {NONE_COMMON}. Evgraph read no SHA-256 in 1 other checksum file"),
    (checksum_graph(files=0, read=0), NOT_MET, NOT_THERE, "Evgraph found no checksum file on the release to compare"),
]


@pytest.mark.parametrize("graph, outcome, reason, statement", CHECKSUMS)
def test_checksums(graph, outcome, reason, statement):
    assert answer(ChecksumFileAgreesWithGitHubRule, graph) == (outcome, reason, statement)


# --- SBOM files and the lockfile ---


def sbom_graph(*languages, listing=None, **found):
    lookups = {"sbom-comparison": compared_sbom(*languages, **found), "files": {**LISTING, **(listing or {})}}
    return release_graph([pull()], lookups=lookups)


def python(*examples, **more):
    return compared_language("Python", "uv.lock", *examples, **more)


RUST = compared_language(agree=633)
ALL_RUST = "633 of 633 Rust components in the SBOM have the version in Cargo.lock"
DIFFER = python("anyio 4.14.2", "attrs 26.1.0", "idna 3.0", agree=31, other=19, missing=1)
DIFFER_31 = (
    "31 of 51 Python components in the SBOM have the version in uv.lock; "
    "not so: anyio 4.14.2, attrs 26.1.0, idna 3.0 and 17 more"
)
MISSING = python("pip 26.2.2", agree=1, missing=1)
MISSING_1 = (
    "1 of 2 Python components in the SBOM has the version in uv.lock; "
    "not so: pip 26.2.2, and in uv.lock, evgraph found no entry with its name"
)
NO_COMPONENT = "evgraph recognized no component with an exact version to compare with Cargo.lock"

NPM_LOCK, SHRINKWRAP = "package-lock.json", "npm-shrinkwrap.json"


def unread(*languages, refused=(), **more):
    names = [name for each in languages for name in each["lockfiles"]]
    return {"unread_lockfiles": names, "refused_lockfiles": refused, "unread_languages": languages, **more}


UNREAD_NPM = unread_language("npm", NPM_LOCK, components=3)
NPM_3 = "Evgraph did not compare 3 npm components in the SBOM, because it did not read package-lock.json"
NPM_AGREES = compared_language("npm", NPM_LOCK, agree=2, lockfiles=2)
TWO_NPM = unread_language("npm", SHRINKWRAP, components=2)
NPM_2 = (
    "2 of 2 npm components in the SBOM have the version in package-lock.json. "
    "Evgraph did not read npm-shrinkwrap.json, another npm lockfile in the top folder, which may have other versions"
)

ITS_CAUSE = (
    "its name stands for a package from a folder, a replaced module, a package without an exact version, the project or "
    "a member of its workspace"
)
THEIR_CAUSE = (
    "their names stand for packages from a folder, replaced modules, packages without an exact version, the project or "
    "members of its workspace"
)

SBOMS = [
    (sbom_graph(RUST), MET, None, ALL_RUST),
    (sbom_graph(compared_language(agree=1)), MET, None,
     "1 of 1 Rust component in the SBOM has the version in Cargo.lock"),
    (sbom_graph(RUST, files=2, read=2), MET, None,
     "633 of 633 Rust components in the SBOM files have the version in Cargo.lock"),
    (sbom_graph(RUST, files=11, read=5), MET, None,
     "633 of 633 Rust components in the SBOM files have the version in Cargo.lock. "
     "Evgraph did not read 6 of 11 SBOM files"),
    (sbom_graph(RUST, files=2), MET, None, ALL_RUST + ". Evgraph did not read 1 of 2 SBOM files"),
    (sbom_graph({**RUST, "no_version": 1}), MET, None, ALL_RUST + ". 1 more names no exact version"),
    (sbom_graph({**RUST, "no_version": 3}, files=2), MET, None,
     ALL_RUST + ". 3 more name no exact version. Evgraph did not read 1 of 2 SBOM files"),
    (sbom_graph(python(no_version=1), RUST), MET, None,
     ALL_RUST + ". 1 Python component in the SBOM names no exact version"),
    (sbom_graph({**RUST, "not_compared": 1}), MET, None, f"{ALL_RUST}. 1 more was not compared: in Cargo.lock, {ITS_CAUSE}"),
    (sbom_graph({**RUST, "no_version": 1, "not_compared": 2}, files=2), MET, None,
     f"{ALL_RUST}. 1 more names no exact version. 2 more were not compared: in Cargo.lock, {THEIR_CAUSE}. "
     "Evgraph did not read 1 of 2 SBOM files"),
    (sbom_graph({**DIFFER, "not_compared": 1}), NOT_MET, None,
     f"{DIFFER_31}. 1 more was not compared: in uv.lock, {ITS_CAUSE}"),
    # On their own they settle nothing.
    (sbom_graph(python(not_compared=1)), UNKNOWN, None,
     f"1 Python component in the SBOM could not be compared: in uv.lock, {ITS_CAUSE}"),
    (sbom_graph(python(not_compared=2, no_version=3)), UNKNOWN, None,
     f"2 Python components in the SBOM could not be compared: in uv.lock, {THEIR_CAUSE}. 3 more name no exact version"),
    (sbom_graph(python(not_compared=1), files=2), UNKNOWN, DID_NOT,
     f"1 Python component in the SBOM could not be compared: in uv.lock, {ITS_CAUSE}. "
     "Evgraph did not read 1 of 2 SBOM files"),
    (sbom_graph(python(not_compared=1), RUST), UNKNOWN, None,
     f"{ALL_RUST}. 1 Python component in the SBOM could not be compared: in uv.lock, {ITS_CAUSE}"),
    # A lockfile of a kind that evgraph never reads does not change what it compared.
    (sbom_graph(RUST, unread_lockfiles=["yarn.lock"]), MET, None, ALL_RUST),
    # But a lockfile that evgraph could have read is named if the SBOM has components of its language.
    (sbom_graph(RUST, **unread(UNREAD_NPM)), UNKNOWN, DID_NOT, f"{ALL_RUST}. {NPM_3}"),
    (sbom_graph(RUST, **unread(UNREAD_NPM, refused=[NPM_LOCK])), UNKNOWN, NOT_SHOWN, f"{ALL_RUST}. {NPM_3}"),
    (sbom_graph(RUST, **unread(UNREAD_NPM), files=2), UNKNOWN, DID_NOT,
     f"{ALL_RUST}. {NPM_3}. Evgraph did not read 1 of 2 SBOM files"),
    (sbom_graph(RUST, **unread(unread_language("npm", SHRINKWRAP, NPM_LOCK, components=1, no_version=2),
                               refused=[NPM_LOCK])), UNKNOWN, DID_NOT,
     f"{ALL_RUST}. Evgraph did not compare 1 npm component in the SBOM, because it did not read npm-shrinkwrap.json and "
     "package-lock.json. 2 more name no exact version"),
    (sbom_graph(RUST, **unread(unread_language("npm", NPM_LOCK, no_version=1))), UNKNOWN, DID_NOT,
     f"{ALL_RUST}. 1 npm component in the SBOM names no exact version, and evgraph did not read package-lock.json"),
    (sbom_graph(RUST, **unread(UNREAD_NPM, unread_language("Python", "uv.lock", components=1), refused=["uv.lock"])),
     UNKNOWN, DID_NOT,
     f"{ALL_RUST}. {NPM_3}. Evgraph did not compare 1 Python component in the SBOM, because it did not read uv.lock"),
    (sbom_graph(DIFFER, **unread(UNREAD_NPM)), NOT_MET, None, f"{DIFFER_31}. {NPM_3}"),
    (sbom_graph(MISSING, **unread(UNREAD_NPM)), UNKNOWN, DID_NOT, f"{MISSING_1}. {NPM_3}"),
    (sbom_graph(DIFFER, listing=CUT, **unread(UNREAD_NPM, refused=[NPM_LOCK])), UNKNOWN, DID_NOT,
     DIFFER_31 + f", which a lockfile that evgraph did not see may explain, because {WHY_CUT}. {NPM_3}"),
    (sbom_graph(NPM_AGREES, **unread(TWO_NPM)), UNKNOWN, DID_NOT, NPM_2),
    (sbom_graph(NPM_AGREES, **unread(TWO_NPM, refused=[SHRINKWRAP])), UNKNOWN, NOT_SHOWN, NPM_2),
    (sbom_graph(NPM_AGREES, DIFFER, **unread(TWO_NPM)), NOT_MET, None,
     NPM_2.replace(". Evgraph", f". {DIFFER_31}. Evgraph")),
    (sbom_graph(DIFFER), NOT_MET, None, DIFFER_31),
    (sbom_graph(python("a 1", "b 2", other=2)), NOT_MET, None,
     "0 of 2 Python components in the SBOM have the version in uv.lock; not so: a 1 and b 2"),
    (sbom_graph(DIFFER, files=2), NOT_MET, None, DIFFER_31 + ". Evgraph did not read 1 of 2 SBOM files"),
    (sbom_graph({**DIFFER, "lockfiles": 3}), UNKNOWN, None,
     DIFFER_31 + ", which other lockfiles in the repository may explain"),
    (sbom_graph({**DIFFER, "lockfiles": 2}), UNKNOWN, None,
     DIFFER_31 + ", which another lockfile in the repository may explain"),
    (sbom_graph(DIFFER, listing=CUT), UNKNOWN, DID_NOT,
     DIFFER_31 + f", which a lockfile that evgraph did not see may explain, because {WHY_CUT}"),
    (sbom_graph(MISSING), UNKNOWN, None, MISSING_1),
    (sbom_graph(python("a 1", "b 2", missing=2)), UNKNOWN, None,
     "0 of 2 Python components in the SBOM have the version in uv.lock; "
     "not so: a 1 and b 2, and in uv.lock, evgraph found no entry with the name of any of them"),
    # One name in two versions.
    (sbom_graph(python("a 1", "a 2", missing=2)), UNKNOWN, None,
     "0 of 2 Python components in the SBOM have the version in uv.lock; "
     "not so: a 1 and a 2, and in uv.lock, evgraph found no entry with the name of any of them"),
    # One entry can hold the start of this name.
    (sbom_graph(compared_language("Go", "go.mod", "x.org/a#sub v3.0.0", missing=1)), UNKNOWN, None,
     "0 of 1 Go component in the SBOM has the version in go.mod; "
     "not so: x.org/a#sub v3.0.0, and in go.mod, evgraph found no entry with its name"),
    # The weakest answer of several languages counts.
    (sbom_graph(RUST, DIFFER), NOT_MET, None, f"{ALL_RUST}. {DIFFER_31}"),
    (sbom_graph(RUST, MISSING), UNKNOWN, None, f"{ALL_RUST}. {MISSING_1}"),
    (sbom_graph(MISSING, compared_language("Go", "go.mod", "a v1.0.0", other=1)), NOT_MET, None,
     f"{MISSING_1}. 0 of 1 Go component in the SBOM has the version in go.mod; not so: a v1.0.0"),
    (sbom_graph(read=0), UNKNOWN, DID_NOT, "Could not compare: evgraph did not read 1 SBOM file"),
    (sbom_graph(read=0, files=3), UNKNOWN, DID_NOT, "Could not compare: evgraph did not read 3 SBOM files"),
    (sbom_graph(read=0, result="did-not-look", locked=(), unread_lockfiles=["uv.lock"]), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read 1 SBOM file"),
    (sbom_graph(), NOT_MET, NOT_THERE, f"Nothing to compare: in the SBOM, {NO_COMPONENT}"),
    (sbom_graph(compared_language(no_version=4)), NOT_MET, NOT_THERE,
     f"Nothing to compare: in the SBOM, {NO_COMPONENT}"),
    (sbom_graph(files=2, read=2, locked=["Cargo.lock", "go.mod"]), NOT_MET, NOT_THERE,
     f"Nothing to compare: in the SBOM files, {NO_COMPONENT} and go.mod"),
    (sbom_graph(files=2), UNKNOWN, DID_NOT,
     f"Could not compare: in the SBOM, {NO_COMPONENT}. Evgraph did not read 1 of 2 SBOM files"),
    (sbom_graph(unread_lockfiles=["yarn.lock"]), UNKNOWN, DID_NOT,
     f"Could not compare: evgraph did not read yarn.lock, and in the SBOM, {NO_COMPONENT}"),
    (sbom_graph(listing=CUT), UNKNOWN, DID_NOT, f"Could not compare: {WHY_CUT}, and in the SBOM, {NO_COMPONENT}"),
    (sbom_graph(read=0, locked=(), unread_lockfiles=["uv.lock"]), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read uv.lock"),
    (sbom_graph(read=0, locked=(), unread_lockfiles=["pdm.lock", "yarn.lock"]), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read pdm.lock and yarn.lock"),
    (sbom_graph(read=0, locked=(), unread_lockfiles=["uv.lock"], refused_lockfiles=["uv.lock"]), UNKNOWN, NOT_SHOWN,
     "Could not compare: evgraph did not read uv.lock"),
    (sbom_graph(read=0, locked=(), unread_lockfiles=["uv.lock", "yarn.lock"], refused_lockfiles=["uv.lock"]), UNKNOWN,
     DID_NOT, "Could not compare: evgraph did not read uv.lock and yarn.lock"),
    (sbom_graph(unread_lockfiles=["go.mod"], refused_lockfiles=["go.mod"]), UNKNOWN, NOT_SHOWN,
     f"Could not compare: evgraph did not read go.mod, and in the SBOM, {NO_COMPONENT}"),
    (sbom_graph(read=0, locked=()), NOT_MET, NOT_THERE,
     "Evgraph found no lockfile in the top folder to compare with the SBOM"),
    (sbom_graph(read=0, locked=(), files=2), NOT_MET, NOT_THERE,
     "Evgraph found no lockfile in the top folder to compare with the SBOM files"),
    (sbom_graph(read=0, locked=(), listing=CUT), UNKNOWN, DID_NOT,
     f"Could not tell whether there is a lockfile to compare, because {WHY_CUT}"),
    (sbom_graph(read=0, files=0, locked=(), listing=CUT), NOT_MET, NOT_THERE,
     "Evgraph found no SBOM file on the release to compare"),
]


@pytest.mark.parametrize("graph, outcome, reason, statement", SBOMS)
def test_sboms(graph, outcome, reason, statement):
    assert answer(SbomAgreesWithLockfileRule, graph) == (outcome, reason, statement)


MAY_HIDE = f"Evgraph may not have seen another lockfile, because {WHY_CUT}"


@pytest.mark.parametrize("graph, statement", [
    (sbom_graph(RUST, listing=CUT), f"{ALL_RUST}. {MAY_HIDE}"),
    (sbom_graph(RUST, listing=CUT, files=2, read=1),
     f"633 of 633 Rust components in the SBOM have the version in Cargo.lock. {MAY_HIDE}. "
     "Evgraph did not read 1 of 2 SBOM files"),
    (sbom_graph(MISSING, listing=CUT), f"{MISSING_1}. {MAY_HIDE}"),
], ids=["agrees", "sbom-not-read", "no-entry"])
def test_a_cut_list_of_files_can_hide_a_lockfile(graph, statement):
    assert answer(SbomAgreesWithLockfileRule, graph) == (UNKNOWN, DID_NOT, statement)


def test_a_cut_list_and_a_refused_lockfile_are_no_missing_permission_alone():
    graph = sbom_graph(RUST, listing=CUT, **unread(UNREAD_NPM, refused=[NPM_LOCK]))
    outcome, reason, statement = answer(SbomAgreesWithLockfileRule, graph)
    assert (outcome, reason) == (UNKNOWN, DID_NOT)
    assert "because it did not read package-lock.json" in statement and statement.endswith(MAY_HIDE)


# --- code owners ---

BOB, TEAM, MAIL = owned_files("bob"), owned_files(teams=True), owned_files(email_addresses=True)
CAROL, OWN = owned_files(), owned_files(author_is_owner=True)  # a person who did not review, and the author


def owners_graph(*pulls, listing=None, path="CODEOWNERS", files=(), **found):
    """`pulls` are pairs of owned_pull() and the attributes of the pull request. Bob approves unless they say otherwise."""
    changes = [pull(each["number"], **{"reviews": [review()], **more}) for each, more in pulls]
    lookups = {
        "code-owner-comparison": compared_owners(*(each for each, _ in pulls), path=path, **found),
        "files": {**LISTING, **(listing or {})},
    }
    return release_graph(changes, lookups=lookups, files=files)


def owned(number, *groups, reviews=None, attributes=None, **more):
    changed = {**({} if reviews is None else {"reviews": reviews}), **(attributes or {})}
    return owned_pull(number, *groups, **more), changed


def names_owners(total, counts="counts"):
    return (f"For files in {total} pull request{'' if total == 1 else 's'} with an approval that {counts}, CODEOWNERS "
            "names owners but not the author's account")


def cannot_tell(where):
    return ("Could not tell whether named owners approved all files for which CODEOWNERS names owners but not the "
            f"author's account, in {where}: ")


UNKNOWN_AUTHOR = {"has_unknown_author": True}
NO_AUTHOR = {"has_unknown_author": True, "author": None, "commit_authors": []}
MERGED_BY_BOB = {"merge_authors": ["bob"]}
TEAMS = "CODEOWNERS names teams, whose members evgraph did not look up"
MAILS = "CODEOWNERS names owners by email address, which evgraph does not link to accounts"
PART = "evgraph did not compare all of the files"
HIDDEN_FILES = "GitHub did not show evgraph the files"
SECOND = "an approval may not be from a second person"
GHOST = "GitHub does not say who the author is"
MAY_COUNT = "counts or may count"
COUNTED = "approvals by named owners of all these files"
WHETHER_NAMED = "ould not tell whether CODEOWNERS names owners but not the author's account for files in "
NO_OWNED = ("evgraph counted no approval of a pull request that changed a file for which CODEOWNERS names owners but "
            "not the author's account")
IN_GITHUB = document("code-owners", ".github/CODEOWNERS")
LONG = document("code-owners", "CODEOWNERS", "found")
OTHER_FILE = ", so evgraph does not know whether GitHub uses CODEOWNERS or another file"


def by_others(*numbers, who="it"):
    return f"For some of these files in {' and '.join(f'#{n}' for n in numbers)}, {who} counted no approval by a named owner"


MIXED = [  # 2 by owners, 1 by others, 4 open, 3 whose owners are not known, 4 that do not belong to them
    owned(1, BOB), owned(2, BOB, OWN), owned(3, BOB, CAROL, TEAM), owned(4, TEAM), owned(5, TEAM, MAIL),
    owned(6, BOB, complete=False), owned(7, files_shown=False), owned(8, BOB, attributes=UNKNOWN_AUTHOR),
    owned(9, CAROL, attributes=NO_AUTHOR), owned(10, OWN, complete=False), owned(11, OWN), owned(12),
    owned(13, CAROL, reviews=[review(can_push=False)]), owned(14, CAROL, reviews=[]),
]

CODE_OWNERS = [
    (owners_graph(owned(1, BOB)), MET, None, f"{names_owners(1)}. Evgraph counted {COUNTED}"),
    (owners_graph(owned(1, owned_files("Bob", teams=True)), owned(2, BOB, OWN)), MET, None,
     f"{names_owners(2)}. In all of them, evgraph counted {COUNTED}"),
    # Two people who own different files both have to approve.
    (owners_graph(owned(1, BOB, owned_files("carol"), reviews=[review(), review("carol")])), MET, None,
     f"{names_owners(1)}. Evgraph counted {COUNTED}"),
    (owners_graph(owned(1, BOB, owned_files("carol"), reviews=[review(), review("carol", "COMMENTED")])), NOT_MET, None,
     f"{names_owners(1)}. {by_others(1, who='evgraph')}"),
    (owners_graph(owned(1, CAROL), owned(2, CAROL)), NOT_MET, None,
     f"{names_owners(2)}. In none of them has evgraph counted {COUNTED}. {by_others(1, 2)}"),
    (owners_graph(*(owned(n, BOB) for n in range(1, 38)), *(owned(n, TEAM) for n in range(38, 167))), MET, None,
     f"{names_owners(166)}. In 37 of them, evgraph counted {COUNTED}. "
     f"Could not tell for 129 (#38, #39, #40 and 126 more): {TEAMS}"),
    (owners_graph(owned(1, BOB), owned(12, CAROL)), NOT_MET, None,
     f"{names_owners(2)}. In 1 of them, evgraph counted {COUNTED}. {by_others(12)}"),
    (owners_graph(owned(12, CAROL, complete=False)), NOT_MET, None, f"{names_owners(1)}. {by_others(12, who='evgraph')}"),
    (owners_graph(owned(12, CAROL), owned(13, TEAM)), NOT_MET, None,
     f"{names_owners(2)}. In none of them has evgraph counted {COUNTED}. {by_others(12)}. Could not tell for 1 (#13): {TEAMS}"),
    (owners_graph(*MIXED), NOT_MET, None,
     f"{names_owners(7, MAY_COUNT)}. In 2 of them, evgraph counted {COUNTED}. {by_others(3)}. "
     f"Could not tell for 4 (#4, #5, #6 and 1 more): for 2, {TEAMS}; for 1, {MAILS}; for 1, {PART}; for 1, {SECOND}. "
     f"C{WHETHER_NAMED}3 more pull requests (#7, #9 and #10): for 1, {PART}; for 1, {HIDDEN_FILES}; for 1, {GHOST}"),
    (owners_graph(owned(1, BOB), owned(2, files_shown=False)), MET, None,
     f"{names_owners(1)}. Evgraph counted {COUNTED}. C{WHETHER_NAMED}1 more pull request (#2): {HIDDEN_FILES}"),
    (owners_graph(*(owned(n, TEAM) for n in range(1, 16))), UNKNOWN, DID_NOT,
     cannot_tell("any of 15 pull requests (#1, #2, #3 and 12 more)") + TEAMS),
    (owners_graph(owned(1, MAIL)), UNKNOWN, DID_NOT, cannot_tell("pull request #1") + MAILS),
    (owners_graph(owned(1, TEAM, MAIL)), UNKNOWN, DID_NOT, cannot_tell("pull request #1") + f"{TEAMS}; {MAILS}"),
    (owners_graph(owned(1, TEAM), owned(2, MAIL)), UNKNOWN, DID_NOT,
     cannot_tell("any of 2 pull requests (#1 and #2)") + f"for 1, {TEAMS}; for 1, {MAILS}"),
    (owners_graph(owned(1, BOB, complete=False)), UNKNOWN, DID_NOT, cannot_tell("pull request #1") + PART),
    (owners_graph(owned(1, complete=False)), UNKNOWN, DID_NOT, f"C{WHETHER_NAMED}1 pull request (#1): {PART}"),
    (owners_graph(owned(1, files_shown=False)), UNKNOWN, NOT_SHOWN, f"C{WHETHER_NAMED}1 pull request (#1): {HIDDEN_FILES}"),
    (owners_graph(owned(1, files_shown=False), owned(2, TEAM)), UNKNOWN, DID_NOT,
     f"{cannot_tell('pull request #2')}{TEAMS}. C{WHETHER_NAMED}1 more pull request (#1): {HIDDEN_FILES}"),
    (owners_graph(owned(1, BOB, attributes=UNKNOWN_AUTHOR)), UNKNOWN, None, cannot_tell("pull request #1") + SECOND),
    (owners_graph(owned(1, CAROL, attributes=NO_AUTHOR)), UNKNOWN, None, f"C{WHETHER_NAMED}1 pull request (#1): {GHOST}"),
    (owners_graph(owned(1, BOB, attributes=MERGED_BY_BOB)), UNKNOWN, None, cannot_tell("pull request #1") + SECOND),
    (owners_graph(owned(1, CAROL, reviews=[review(None)])), UNKNOWN, None, cannot_tell("pull request #1") + SECOND),
    # Dave's approval counts. That of the owner may count, so evgraph cannot say that no owner approved.
    (owners_graph(owned(1, BOB, reviews=[review(), review("dave")], attributes=MERGED_BY_BOB)), UNKNOWN, None,
     cannot_tell("pull request #1") + SECOND),
    (owners_graph(owned(1, CAROL, reviews=[review(None), review("dave")])), UNKNOWN, None,
     cannot_tell("pull request #1") + SECOND),
    # But it does not cover the files of carol.
    (owners_graph(owned(1, BOB, CAROL, reviews=[review(), review("dave")], attributes=MERGED_BY_BOB)), NOT_MET, None,
     f"{names_owners(1)}. {by_others(1, who='evgraph')}"),
    (owners_graph(owned(1, BOB, TEAM, reviews=[review(), review("dave")], attributes=MERGED_BY_BOB)), UNKNOWN, DID_NOT,
     cannot_tell("pull request #1") + f"{TEAMS}; {SECOND}"),
    (owners_graph(owned(1, OWN), owned(2)), NOT_MET, NOT_THERE, "Nothing to compare: " + NO_OWNED),
    (owners_graph(), NOT_MET, NOT_THERE, "Nothing to compare: " + NO_OWNED),
    (owners_graph(path=None), NOT_MET, NOT_THERE, "Evgraph found no CODEOWNERS file to compare with approvals"),
    (owners_graph(path=None, listing=CUT), UNKNOWN, DID_NOT,
     f"Could not tell whether there is a CODEOWNERS file to compare, because {WHY_CUT}"),
    (owners_graph(path=None, listing=LINKED_PLACE), UNKNOWN, DID_NOT,
     f"Could not tell whether there is a CODEOWNERS file to compare, because {WHY_PLACE}"),
    (owners_graph(path=None, listing={"unread_places": ["src/docs"], **UNREAD}), NOT_MET, NOT_THERE,
     "Evgraph found no CODEOWNERS file to compare with approvals"),
    # GitHub uses the file in .github first.
    (owners_graph(owned(1, CAROL), listing=CUT), UNKNOWN, DID_NOT, f"Could not compare: {WHY_CUT}{OTHER_FILE}"),
    (owners_graph(owned(1, BOB), listing={"unread_places": [".github"]}), UNKNOWN, DID_NOT,
     f"Could not compare: {WHY_PLACE.replace('docs', '.github')}{OTHER_FILE}"),
    (owners_graph(owned(1, BOB), listing=LINKED_PLACE), MET, None, f"{names_owners(1)}. Evgraph counted {COUNTED}"),
    (owners_graph(owned(1, BOB), listing=CUT, path=".github/CODEOWNERS"), MET, None,
     f"{names_owners(1).replace('CODEOWNERS', '.github/CODEOWNERS')}. Evgraph counted {COUNTED}"),
    (owners_graph(path=".github/CODEOWNERS", result="did-not-look", files=[IN_GITHUB]), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read .github/CODEOWNERS"),
    (owners_graph(result="did-not-look", files=[LONG]), UNKNOWN, DID_NOT,
     "Could not compare: CODEOWNERS has more lines than evgraph compares"),
]


@pytest.mark.parametrize("graph, outcome, reason, statement", CODE_OWNERS)
def test_code_owners(graph, outcome, reason, statement):
    assert answer(CodeOwnerApprovedChangeRule, graph) == (outcome, reason, statement)


def test_a_team_is_never_called_the_wrong_one():
    for group in (TEAM, MAIL, owned_files(teams=True, email_addresses=True)):
        found = only(CodeOwnerApprovedChangeRule, owners_graph(owned(1, BOB), owned(2, group), owned(3, BOB, group)))
        assert found.outcome is MET and "no approval by a named owner" not in found.statement


def test_an_owner_approving_with_an_unknown_author():
    found = only(CodeOwnerApprovedChangeRule, owners_graph(owned(1, BOB, attributes=UNKNOWN_AUTHOR)))
    assert (found.outcome, found.reason) == (UNKNOWN, None)


@pytest.mark.parametrize("bobs", [
    [review(is_bot=True)], [review(can_push=False)], [review(state="DISMISSED")], [review(at=AFTER_MERGE)],
    [review(), review(state="CHANGES_REQUESTED")],
], ids=["bot", "no-push-access", "dismissed", "after-the-merge", "changed-mind"])
def test_an_approval_that_does_not_count_elsewhere_does_not_count_here(bobs):
    alone = only(CodeOwnerApprovedChangeRule, owners_graph(owned(1, BOB, reviews=bobs)))
    assert (alone.outcome, alone.reason) == (NOT_MET, NOT_THERE)
    # Bob did approve, so the sentence must not say that no owner did.
    beside = only(CodeOwnerApprovedChangeRule, owners_graph(owned(1, BOB, reviews=[*bobs, review("dave")])))
    assert (beside.outcome, beside.statement) == (NOT_MET, f"{names_owners(1)}. {by_others(1, who='evgraph')}")


def test_an_approving_author_who_owns_the_file_does_not_count():
    graph = owners_graph(owned(1, BOB, reviews=[review(), review("dave")], attributes={"commit_authors": ["alice", "bob"]}))
    assert only(CodeOwnerApprovedChangeRule, graph).outcome is NOT_MET


# --- the coding standard and its tools ---


def ran(tool, result="finished", job=1):
    return {
        "tool": tool, "kind": "code-analysis", "workflow": ".github/workflows/scan.yml", "job": "scan", "job_id": job,
        "run_id": 1, "result": result, "event": "push", "branch": "main", "commit_sha": "head",
        "started_at": PUBLISHED, "run_started_at": PUBLISHED, "scheduled": False, "as_of": "release",
    }


def standard_graph(comparison, *runs, files=(), listing=None, **tools):
    seen = {
        "result": "looked", "runs": 5, "named": [], "unread_workflows": 0, "unread_runs": 0,
        "default_setup_listed": False, "list_version": "2026-12-26", "older_than_90_days": False, **tools,
    }
    listing = {**LISTING, **(listing or {})}
    lookups = {"coding-standard-comparison": comparison, "security-tools": seen, "files": listing}
    return release_graph([pull()], lookups=lookups, files=files, tool_runs=runs)


UNREAD_STANDARD = document("secure-coding-standard", "docs/secure-coding.pdf")
SEMGREP = compared_standard(("Semgrep", "docs/A.md"))
FOUR = compared_standard(*((tool, "docs/A.md") for tool in ("CodeQL", "Semgrep", "Bandit", "gosec")))
NO_TOOL = "names no code analysis tool that evgraph knows"
NO_STANDARD = "Evgraph found no secure coding standard to compare with the workflow runs"
CANNOT_TELL_STANDARD = "Could not tell whether there is a secure coding standard to compare, because "
FINISHED = "ran and finished on the released commit"
NOT_IN_RUNS = "in the workflow runs of the released commit"

STANDARD = [
    (standard_graph(SEMGREP, ran("Semgrep")), MET, None, f"docs/A.md names Semgrep. Semgrep {FINISHED}"),
    # Only the tools that the standard names count.
    (standard_graph(SEMGREP, ran("CodeQL")), NOT_MET, NOT_THERE,
     f"docs/A.md names Semgrep. Evgraph did not recognize Semgrep {NOT_IN_RUNS}"),
    # The document that evgraph did not see could name another tool, and changes nothing about this one.
    (standard_graph(SEMGREP, ran("CodeQL"), listing=UNREAD), NOT_MET, NOT_THERE,
     f"docs/A.md names Semgrep. Evgraph did not recognize Semgrep {NOT_IN_RUNS}"),
    (standard_graph(SEMGREP, ran("Semgrep", "failed")), UNKNOWN, None,
     "docs/A.md names Semgrep. A step that names Semgrep failed in a workflow for the released commit; evgraph "
     "cannot tell whether the tool found a problem or something else went wrong"),
    (standard_graph(SEMGREP, ran("Semgrep", "steps-deleted")), UNKNOWN, Reason.MAY_BE_DELETED,
     "docs/A.md names Semgrep. A workflow for the released commit names Semgrep, but GitHub shows no steps of its job"),
    (standard_graph(SEMGREP, result="not-allowed", runs=None), UNKNOWN, NOT_SHOWN,
     "docs/A.md names Semgrep. GitHub did not show evgraph the workflow runs of the released commit"),
    (standard_graph(compared_standard(("Semgrep", "docs/A.md"), ("CodeQL", "docs/B.md")), ran("CodeQL")), MET, None,
     f"docs/A.md names Semgrep; docs/B.md names CodeQL. CodeQL {FINISHED}"),
    (standard_graph(compared_standard(("CodeQL", "docs/A.md"), ("Semgrep", "docs/A.md"))), NOT_MET, NOT_THERE,
     f"docs/A.md names CodeQL and Semgrep. Evgraph did not recognize CodeQL or Semgrep {NOT_IN_RUNS}"),
    (standard_graph(compared_standard(("CodeQL", "docs/A.md"), ("CodeQL", "docs/B.md"))), NOT_MET, NOT_THERE,
     f"docs/A.md names CodeQL; docs/B.md names CodeQL. Evgraph did not recognize CodeQL {NOT_IN_RUNS}"),
    (standard_graph(FOUR), NOT_MET, NOT_THERE, "docs/A.md names CodeQL, Semgrep, Bandit and 1 more. "
     f"Evgraph did not recognize CodeQL, Semgrep, Bandit or gosec {NOT_IN_RUNS}"),
    (standard_graph(compared_standard(*(("CodeQL", f"docs/{name}.md") for name in "ABCD")), ran("CodeQL")), MET, None,
     f"docs/A.md names CodeQL; docs/B.md names CodeQL; docs/C.md names CodeQL; and 1 more file. CodeQL {FINISHED}"),
    (standard_graph(compared_standard()), NOT_MET, NOT_THERE,
     f"Nothing to compare: the secure coding standard {NO_TOOL}"),
    (standard_graph(compared_standard(standards=2)), NOT_MET, NOT_THERE,
     "Nothing to compare: the secure coding standards name no code analysis tool that evgraph knows"),
    (standard_graph(compared_standard(), listing=UNREAD), UNKNOWN, DID_NOT,
     f"Could not compare: {WHY_UNREAD}, and the secure coding standard {NO_TOOL}"),
    (standard_graph(compared_standard(result="did-not-look"), files=[UNREAD_STANDARD]), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read every secure coding standard"),
    (standard_graph(compared_standard(standards=0, result="did-not-look"), files=[UNREAD_STANDARD]), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read the secure coding standard"),
    (standard_graph(compared_standard(standards=0, result="did-not-look"), files=[UNREAD_STANDARD] * 2),
     UNKNOWN, DID_NOT, "Could not compare: evgraph did not read the secure coding standards"),
    (standard_graph(compared_standard(standards=0)), NOT_MET, NOT_THERE, NO_STANDARD),
    (standard_graph(compared_standard(standards=0), listing=CUT), UNKNOWN, DID_NOT, CANNOT_TELL_STANDARD + WHY_CUT),
]


@pytest.mark.parametrize("graph, outcome, reason, statement", STANDARD)
def test_coding_standard(graph, outcome, reason, statement):
    assert answer(CodingStandardToolRanRule, graph) == (outcome, reason, statement)


# --- decision records and their changes ---

A, B, C, D = (f"docs/adr/{number}.md" for number in range(1, 5))


def decision_graph(files=(), listing=None, **found):
    lookups = {"decision-comparison": compared_decisions(**found), "files": {**LISTING, **(listing or {})}}
    return release_graph([pull()], lookups=lookups, files=files)


UNREAD_RECORD = document("security-decision-record", A)
MERGED_7 = f"{A} links to pull request #7, merged before the release"
NOT_MERGED_8 = f"{A} links to pull request #8, which was not merged before the release"
NO_LINK = "evgraph recognized no link to a pull request of this repository in the security decision record"
ONLY_RECORDS = "changed only security decision records"

DECISIONS = [
    (decision_graph(merged=[(7, A)]), MET, None, MERGED_7),
    (decision_graph(merged=[(7, A), (9, A)]), MET, None,
     f"{A} links to pull requests #7 and #9, merged before the release"),
    (decision_graph(merged=[(number, A) for number in range(1, 6)]), MET, None,
     f"{A} links to pull requests #1, #2, #3 and 2 more, merged before the release"),
    (decision_graph(merged=[(7, A)], not_merged=[(8, A)]), MET, None, MERGED_7 + "; #8, linked too, was not"),
    (decision_graph(merged=[(7, A)], not_merged=[(8, A), (9, A)]), MET, None,
     MERGED_7 + "; #8 and #9, linked too, were not"),
    (decision_graph(merged=[(7, A), (7, B)], records=2), MET, None,
     MERGED_7 + ", and 1 more record links to a merged pull request"),
    (decision_graph(merged=[(7, A), (9, B), (10, B), (11, C), (12, D)], records=4), MET, None,
     MERGED_7 + ", and 3 more records link to merged pull requests"),
    # A merged change settles it, whatever else was not seen.
    (decision_graph(merged=[(7, A)], result="did-not-look", not_shown=1, listing=CUT), MET, None, MERGED_7),
    (decision_graph(merged=[(7, A)], result="incomplete", linked=25), MET, None, MERGED_7),
    (decision_graph(result="did-not-look", not_merged=[(8, B)], files=[UNREAD_RECORD]), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read every security decision record"),
    (decision_graph(result="did-not-look", records=0, files=[UNREAD_RECORD]), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read the security decision record"),
    (decision_graph(result="did-not-look", records=0, files=[UNREAD_RECORD] * 2), UNKNOWN, DID_NOT,
     "Could not compare: evgraph did not read the security decision records"),
    (decision_graph(result="incomplete", not_merged=[(8, A)], not_shown=1), UNKNOWN, DID_NOT,
     "Could not compare: the security decision record links to more issues and pull requests than evgraph looks up"),
    (decision_graph(result="incomplete", records=2), UNKNOWN, DID_NOT,
     "Could not compare: the security decision records link to more issues and pull requests than evgraph looks up"),
    (decision_graph(not_shown=2, linked=3, not_merged=[(8, A)]), UNKNOWN, NOT_SHOWN,
     "Could not compare: GitHub did not show evgraph 2 of the linked changes"),
    (decision_graph(not_shown=1, linked=2), UNKNOWN, NOT_SHOWN,
     "Could not compare: GitHub did not show evgraph 1 of the linked changes"),
    (decision_graph(not_shown=1, linked=1), UNKNOWN, NOT_SHOWN,
     "Could not compare: GitHub did not show evgraph the linked change"),
    (decision_graph(not_merged=[(8, A)], only_record=[(7, A)]), NOT_MET, None, NOT_MERGED_8),
    (decision_graph(not_merged=[(8, A), (9, A)]), NOT_MET, None,
     f"{A} links to pull requests #8 and #9, which were not merged before the release"),
    (decision_graph(not_merged=[(8, A), (9, B)], records=2), NOT_MET, None,
     NOT_MERGED_8 + ", and 1 more record links to such a pull request"),
    (decision_graph(not_merged=[(8, A), (9, B), (8, C)], records=3), NOT_MET, None,
     NOT_MERGED_8 + ", and 2 more records link to such pull requests"),
    # A record that evgraph did not see could link to a change that was merged.
    (decision_graph(not_merged=[(8, A)], listing=LINKED_PLACE), UNKNOWN, DID_NOT,
     f"Could not compare: {WHY_PLACE}, and {NOT_MERGED_8}"),
    (decision_graph(only_record=[(7, A), (7, B)], records=2), NOT_MET, NOT_THERE,
     f"Nothing to compare: pull request #7 {ONLY_RECORDS}"),
    (decision_graph(only_record=[(7, A), (9, B)], records=2), NOT_MET, NOT_THERE,
     f"Nothing to compare: pull requests #7 and #9 {ONLY_RECORDS}"),
    (decision_graph(only_record=[(7, A)], listing=UNREAD), UNKNOWN, DID_NOT,
     f"Could not compare: {WHY_UNREAD}, and pull request #7 {ONLY_RECORDS}"),
    (decision_graph(), NOT_MET, NOT_THERE, f"Nothing to compare: {NO_LINK}"),
    (decision_graph(records=2, linked=1), NOT_MET, NOT_THERE, f"Nothing to compare: {NO_LINK}s"),
    (decision_graph(listing=UNREAD), UNKNOWN, DID_NOT, f"Could not compare: {WHY_UNREAD}, and {NO_LINK}"),
    (decision_graph(records=0), NOT_MET, NOT_THERE, "Evgraph found no security decision record to compare"),
    (decision_graph(records=0, listing=UNREAD), UNKNOWN, DID_NOT,
     f"Could not tell whether there is a security decision record to compare, because {WHY_UNREAD}"),
]


@pytest.mark.parametrize("graph, outcome, reason, statement", DECISIONS)
def test_decision_records(graph, outcome, reason, statement):
    assert answer(SecurityDecisionChangeMergedRule, graph) == (outcome, reason, statement)


def test_one_record_is_not_credited_with_the_links_of_another():
    graph = decision_graph(merged=[(7, A), (9, B)], not_merged=[(8, B)], records=2)
    statement = only(SecurityDecisionChangeMergedRule, graph).statement
    assert statement == MERGED_7 + ", and 1 more record links to a merged pull request"


# --- PyPI and npm ---


def sites_graph(*packages, listing=None, **found):
    lookups = {"package-sites": package_sites(*packages, **found), "files": {**LISTING, **(listing or {})}}
    return release_graph([pull()], lookups=lookups)


def without(result, site="PyPI", **more):
    empty = {"repositories": [], "commits": [], "with_provenance": 0}
    return listed_package(site, result=result, **{**empty, **more})


PYPI_X, NPM_X = listed_package(), listed_package("npm")
BOTH = ("pyproject.toml", "package.json")
FROM_X = "PyPI lists provenance for x 1.0.0 that names"
NPM_FROM_X = "npm lists provenance for x 1.0.0 that names"
AGREES, NPM_AGREES = f"{FROM_X} this repository, for 2 of 2 files", f"{NPM_FROM_X} this repository and the released commit"
NO_NAME = "evgraph recognized no package name with the version of this release in the top folder"
NOT_ALL = "Evgraph could not read all provenance that PyPI lists for it"
UNREAD_JSON = "Evgraph could not tell the package name from package.json"
FASTIFY = {"name": "fastify", "version": "5.12.10"}

PACKAGES = [
    (sites_graph(PYPI_X), MET, None, AGREES),
    (sites_graph(result="did-not-look", files=()), UNKNOWN, DID_NOT,
     "PyPI and npm were not checked. The option --package-sites switches this on"),
    # That a file list was cut does not matter then.
    (sites_graph(result="did-not-look", files=(), listing=CUT), UNKNOWN, DID_NOT,
     "PyPI and npm were not checked. The option --package-sites switches this on"),
    (sites_graph(listed_package(repositories=["O/R"])), MET, None, AGREES),
    (sites_graph(listed_package(with_provenance=1)), MET, None, f"{FROM_X} this repository, for 1 of 2 files"),
    (sites_graph(listed_package(files=1, asked=1, with_provenance=1)), MET, None,
     f"{FROM_X} this repository, for 1 of 1 file"),
    (sites_graph(listed_package(files=25, asked=20, with_provenance=18)), MET, None,
     f"{FROM_X} this repository, for 18 of the first 20 files. Evgraph did not ask about 5 more"),
    (sites_graph(NPM_X), MET, None, NPM_AGREES),
    (sites_graph(listed_package("npm", commits=[])), MET, None, f"{NPM_FROM_X} this repository"),
    (sites_graph(listed_package("npm", repositories=["a/b"])), NOT_MET, None, f"{NPM_FROM_X} a/b, not o/r"),
    (sites_graph(listed_package(repositories=["a/b", "o/r"])), NOT_MET, None, f"{FROM_X} a/b, not only o/r"),
    (sites_graph(listed_package(repositories=[], other_origins=["a GitLab repository"])), NOT_MET, None,
     f"{FROM_X} a GitLab repository, not o/r"),
    (sites_graph(listed_package(repositories=["a/b"], all_read=False)), NOT_MET, None, f"{FROM_X} a/b, not o/r"),
    (sites_graph(listed_package("npm", commits=["b" * 40])), NOT_MET, None,
     f"{NPM_FROM_X} this repository, but commit bbbbbbb, not head"),
    (sites_graph(listed_package("npm", commits=["b" * 40, "head"])), NOT_MET, None,
     f"{NPM_FROM_X} this repository, but commit bbbbbbb, not only head"),
    (sites_graph(listed_package(with_provenance=1, all_read=False)), UNKNOWN, DID_NOT,
     f"{FROM_X} this repository, for 1 of 2 files. {NOT_ALL}"),
    (sites_graph(without("no-provenance", "npm", **FASTIFY)), NOT_MET, NOT_THERE,
     "npm lists no provenance for fastify 5.12.10"),
    (sites_graph(without("no-provenance", files=25, asked=20)), UNKNOWN, DID_NOT,
     "PyPI lists no provenance for the first 20 of 25 files of x 1.0.0. Evgraph did not ask about the others"),
    (sites_graph(without("absent")), NOT_MET, NOT_THERE, "PyPI shows no x 1.0.0"),
    (sites_graph(without("unreadable", "npm")), UNKNOWN, DID_NOT,
     "Evgraph could not read the answer of npm about x 1.0.0"),
    (sites_graph(), NOT_MET, NOT_THERE, f"Nothing to compare: {NO_NAME}"),
    # Several packages: a disagreement counts first, then an agreement, then what could not be read.
    (sites_graph(PYPI_X, listed_package("npm", repositories=["a/b"])), NOT_MET, None,
     f"{AGREES}. {NPM_FROM_X} a/b, not o/r"),
    (sites_graph(without("unreadable"), NPM_X), MET, None,
     f"Evgraph could not read the answer of PyPI about x 1.0.0. {NPM_AGREES}"),
    (sites_graph(without("absent"), without("unreadable", "npm")), UNKNOWN, DID_NOT,
     "PyPI shows no x 1.0.0. Evgraph could not read the answer of npm about x 1.0.0"),
    (sites_graph(without("absent"), without("no-provenance", "npm")), NOT_MET, NOT_THERE,
     "PyPI shows no x 1.0.0. npm lists no provenance for x 1.0.0"),
    # A package file that was not read, or that evgraph may not have seen.
    (sites_graph(files=("package.json",), unread_files=("package.json",)), UNKNOWN, DID_NOT,
     "Could not compare: evgraph could not tell the package name from package.json"),
    (sites_graph(files=BOTH, unread_files=BOTH), UNKNOWN, DID_NOT,
     "Could not compare: evgraph could not tell the package name from pyproject.toml and package.json"),
    (sites_graph(without("absent"), files=BOTH, unread_files=("package.json",)), UNKNOWN, DID_NOT,
     f"PyPI shows no x 1.0.0. {UNREAD_JSON}"),
    (sites_graph(PYPI_X, files=BOTH, unread_files=("package.json",)), MET, None, f"{AGREES}. {UNREAD_JSON}"),
    (sites_graph(files=(), listing=CUT), UNKNOWN, DID_NOT, f"Could not compare: {WHY_CUT}, and {NO_NAME}"),
    (sites_graph(files=BOTH, listing=CUT), NOT_MET, NOT_THERE, f"Nothing to compare: {NO_NAME}"),
    (sites_graph(without("absent"), listing=CUT), UNKNOWN, DID_NOT,
     f"PyPI shows no x 1.0.0. Evgraph may not have seen package.json, because {WHY_CUT}"),
    (sites_graph(PYPI_X, listing=CUT), MET, None, AGREES),
]


@pytest.mark.parametrize("graph, outcome, reason, statement", PACKAGES)
def test_package_sites(graph, outcome, reason, statement):
    assert answer(PackageSiteNamesRepositoryRule, graph) == (outcome, reason, statement)


def test_no_answer_about_a_package_site_claims_too_much():
    assert not any(word in statement.lower() for *_, statement in PACKAGES
                   for word in ("valid", "verified", "genuine", "signed", "built"))


# --- all of them ---

ALL = [*POLICY, *CHECKSUMS, *SBOMS, *CODE_OWNERS, *STANDARD, *DECISIONS, *PACKAGES]


def test_a_disagreement_has_no_reason_and_the_rest_has_one():
    disagreements = [statement for _, outcome, reason, statement in ALL if outcome is NOT_MET and reason is None]
    assert disagreements and all(
        "but it is switched off" in each or "another SHA-256" in each or "not merged before the release" in each
        or "not so: " in each or "counted no approval by a named owner" in each
        or " lists provenance for " in each and ", not " in each
        for each in disagreements
    )
    assert all(reason is None for _, outcome, reason, _ in ALL if outcome is MET)
    # An unknown without a reason: evgraph saw the record, and it does not settle the question.
    left_open = [statement for _, outcome, reason, statement in ALL if outcome is UNKNOWN and reason is None]
    assert all("evgraph could not tell" in each or "cannot tell" in each or "may explain" in each
               or "found no entry" in each or "could not be compared" in each
               or "may not be from a second person" in each or "does not say who the author is" in each for each in left_open)


def test_a_named_tool_that_did_not_run_is_no_disagreement():
    assert all(reason is not None for _, outcome, reason, _ in STANDARD if outcome is NOT_MET)


@pytest.mark.parametrize("rule", RULES)
def test_rules_are_silent_without_their_lookup(rule):
    assert rule().evaluate(release_graph([pull()])) == []


@pytest.mark.parametrize("rule, places", [
    (SecurityPolicyAgreesWithSettingRule, ("policy-comparison", "files", "private-reporting")),
    (ChecksumFileAgreesWithGitHubRule, ("checksum-comparison",)),
    (SbomAgreesWithLockfileRule, ("sbom-comparison", "files")),
    (CodeOwnerApprovedChangeRule, ("code-owner-comparison", "files")),
    (CodingStandardToolRanRule, ("coding-standard-comparison", "files", "security-tools")),
    (SecurityDecisionChangeMergedRule, ("decision-comparison", "files")),
    (PackageSiteNamesRepositoryRule, ("package-sites", "files")),
])
def test_each_lookup_is_needed(rule, places):
    lookups = {
        "policy-comparison": compared_policy("named"), "private-reporting": ON, "files": LISTING,
        "checksum-comparison": compared_checksums(agree=1), "sbom-comparison": compared_sbom(RUST),
        "code-owner-comparison": compared_owners(), "coding-standard-comparison": SEMGREP,
        "security-tools": {"result": "not-allowed", "named": [], "runs": None},
        "decision-comparison": compared_decisions(), "package-sites": package_sites(),
    }
    assert only(rule, release_graph([pull()], lookups={place: lookups[place] for place in places}))
    for missing in places:
        rest = {place: lookups[place] for place in places if place != missing}
        assert rule().evaluate(release_graph([pull()], lookups=rest)) == []


POLICY_RULE, STANDARD_RULE = SecurityPolicyAgreesWithSettingRule, CodingStandardToolRanRule
DECISION_RULE, SBOM_RULE = SecurityDecisionChangeMergedRule, SbomAgreesWithLockfileRule
OWNER_RULE, SITE_RULE = CodeOwnerApprovedChangeRule, PackageSiteNamesRepositoryRule


@pytest.mark.parametrize("rule, graph, cited", [
    # The setting is as of today, so an answer cites it only if it rests on it.
    (POLICY_RULE, policy_graph(compared_policy("named")), ["lookup_policy-comparison", "lookup_private-reporting"]),
    (POLICY_RULE, policy_graph(compared_policy("named"), REFUSED),
     ["lookup_policy-comparison", "lookup_private-reporting"]),
    (POLICY_RULE, policy_graph(compared_policy("unclear")), ["lookup_policy-comparison"]),
    (POLICY_RULE, policy_graph(compared_policy()), ["lookup_policy-comparison"]),
    (POLICY_RULE, policy_graph(compared_policy(), **UNREAD), ["lookup_policy-comparison", "lookup_files"]),
    # Asked of the owner today, but it is the release that hides something.
    (POLICY_RULE, policy_graph(compared_policy(**WITH_OWNER), owner="looked", **UNREAD), ["lookup_files"]),
    (POLICY_RULE, policy_graph(compared_policy(**WITH_OWNER), owner="not-allowed"),
     ["lookup_policy-comparison", "lookup_owner-security-policy"]),
    (POLICY_RULE, policy_graph(compared_policy(**WITH_OWNER), owner="looked"),
     ["lookup_policy-comparison", "lookup_owner-security-policy"]),
    (POLICY_RULE, policy_graph(compared_policy(**WITH_OWNER), ON,
                               document("security-policy", state="empty", repo="o/.github"), owner="looked"),
     ["lookup_policy-comparison", "file_security-policy_1"]),
    (POLICY_RULE, policy_graph(compared_policy(**NO_POLICIES)), ["lookup_policy-comparison"]),
    (ChecksumFileAgreesWithGitHubRule, checksum_graph(agree=1), ["lookup_checksum-comparison"]),
    (SBOM_RULE, sbom_graph(RUST, listing=CUT), ["lookup_sbom-comparison", "lookup_files"]),
    (SBOM_RULE, sbom_graph(DIFFER, listing=CUT), ["lookup_sbom-comparison", "lookup_files"]),
    (SBOM_RULE, sbom_graph(listing=CUT), ["lookup_sbom-comparison", "lookup_files"]),
    (SBOM_RULE, sbom_graph(locked=(), listing=CUT), ["lookup_files"]),
    (SBOM_RULE, sbom_graph(locked=()), ["lookup_sbom-comparison"]),
    (OWNER_RULE, owners_graph(owned(1, BOB), owned(2, TEAM)), ["lookup_code-owner-comparison", "pull_1"]),
    (OWNER_RULE, owners_graph(owned(1, BOB), owned(2, CAROL)), ["lookup_code-owner-comparison", "pull_2"]),
    (OWNER_RULE, owners_graph(*(owned(n, TEAM) for n in range(1, 6))),
     ["lookup_code-owner-comparison", "pull_1", "pull_2", "pull_3"]),
    (OWNER_RULE, owners_graph(owned(1, OWN)), ["lookup_code-owner-comparison"]),
    (OWNER_RULE, owners_graph(path=None), ["lookup_code-owner-comparison"]),
    (OWNER_RULE, owners_graph(path=None, listing=CUT), ["lookup_files"]),
    (OWNER_RULE, owners_graph(owned(1, BOB), listing=CUT), ["lookup_code-owner-comparison", "lookup_files"]),
    (STANDARD_RULE, standard_graph(SEMGREP, ran("Semgrep")), ["lookup_coding-standard-comparison", "toolrun_1_1"]),
    (STANDARD_RULE, standard_graph(SEMGREP), ["lookup_coding-standard-comparison", "lookup_security-tools"]),
    (STANDARD_RULE, standard_graph(compared_standard()), ["lookup_coding-standard-comparison"]),
    (SITE_RULE, sites_graph(NPM_X, listing=CUT), ["lookup_package-sites"]),
    (SITE_RULE, sites_graph(listing=CUT), ["lookup_package-sites", "lookup_files"]),
    (SITE_RULE, sites_graph(), ["lookup_package-sites"]),
    (DECISION_RULE, decision_graph(merged=[(7, A)]), ["lookup_decision-comparison"]),
    (DECISION_RULE, decision_graph(records=0, listing=CUT), ["lookup_files"]),
    (DECISION_RULE, decision_graph(not_merged=[(8, A)], listing=CUT), ["lookup_decision-comparison", "lookup_files"]),
])
def test_an_answer_cites_what_it_rests_on(rule, graph, cited):
    assert only(rule, graph).cited_node_ids == ("release_v1.1.0", *cited)


def test_rules_say_how_they_know():
    points = {point.name: point for point in entry_points(group="evgraph.rules")}
    for rule, rule_id in RULES.items():
        assert rule.id == rule_id
        assert rule_strength(rule()) is EvidenceStrength.CROSS_CHECKED
        assert points[rule_id.replace("-", "_")].load() is rule
    # Checksums are compared value by value. The others rest on what evgraph recognized in a text.
    first = [rows[0][0] for rows in (POLICY, CHECKSUMS, SBOMS, CODE_OWNERS, STANDARD, DECISIONS, PACKAGES)]
    levels = [only(rule, graph).level for rule, graph in zip(RULES, first)]
    assert levels == [
        EvidenceLevel.HEURISTIC, EvidenceLevel.CONSISTENCY, EvidenceLevel.CONSISTENCY, EvidenceLevel.CONSISTENCY,
        EvidenceLevel.HEURISTIC, EvidenceLevel.HEURISTIC, EvidenceLevel.CONSISTENCY]


def test_advisories_are_found_only():
    assert rule_strength(AdvisoryAgreesWithDatabaseRule()) is EvidenceStrength.FOUND_ONLY
