import pytest
from evgraph_core import EvidenceLevel, EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import (
    ChecksumFileOnReleaseRule,
    CodeOwnersFileFoundRule,
    CompilerSafetyOptionFoundRule,
    ExactBuildToolVersionFoundRule,
    LockfileFoundRule,
    SbomFileOnReleaseRule,
    SignatureFileOnReleaseRule,
)
from release_graphs import pull, release_graph

MET, NOT_MET, UNKNOWN = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE
NOT_THERE, DID_NOT = Reason.NOT_THERE, Reason.DID_NOT_LOOK
LISTING = {"result": "looked", "has_c_files": True, "unread_documents": 0, "unread_places": []}
PART = "could not tell, because GitHub sent only part of the list of files"
NO_OWNERS = "No CODEOWNERS file in .github/, the top folder or docs/"
NO_LOCKFILE = "No lockfile that evgraph knows in the top folder"
NO_VERSION = "No exact version of a build tool in the files evgraph knows, in the top folder"
NO_BUILD_FILE = "No Makefile, CMakeLists.txt, meson.build or configure.ac in the top folder"
NO_C = "Evgraph knows safety options of the compiler only for C and C++, and the repository has no C or C++ file"


def only(rule, graph):
    findings = rule.evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def file(kind, path, state="found", *details):
    attributes = {"kind": kind, "path": path, "state": state, "as_of": "release"}
    return {**attributes, "details": list(details)} if details else attributes


def owners(path="CODEOWNERS", state="found", count=5):
    return file("code-owners", path, state, *([] if state == "not-opened" else [str(count)]))


def lockfile(path="uv.lock", state="found"):
    return file("lockfile", path, state)


def version(path="go.mod", *details, state="found"):
    return file("version-file", path, state, *details)


def build(path="Makefile", *details, state="found"):
    return file("build-file", path, state, *details)


def answer(rule, *files, **listing):
    return only(rule, release_graph([pull()], files=files, lookups={"files": {**LISTING, **listing}}))


def check(found, outcome, reason, statement):
    assert (found.outcome, found.reason, found.statement) == (outcome, reason, statement)


@pytest.mark.parametrize("files, listing, outcome, reason, statement", [
    ([owners(".github/CODEOWNERS")], {}, MET, None, ".github/CODEOWNERS names 5 code owners"),
    ([owners(count=1)], {"unread_places": ["docs"]}, MET, None, "CODEOWNERS names 1 code owner"),
    ([owners(".github/CODEOWNERS", "not-opened")], {"result": "incomplete"}, UNKNOWN, DID_NOT,
     "Code owners file: .github/CODEOWNERS has a matching name, but evgraph did not open it"),
    ([], {"result": "incomplete"}, UNKNOWN, DID_NOT, "Code owners file: " + PART),
    ([owners(state="empty", count=0)], {"result": "incomplete"}, UNKNOWN, DID_NOT, "Code owners file: " + PART),
    ([], {"unread_places": ["a/docs", "docs/guide", "Docs"]}, UNKNOWN, DID_NOT,
     "Code owners file: could not tell, because Docs is a link or submodule that evgraph did not follow"),
    ([], {"unread_places": [".github", "docs"]}, UNKNOWN, DID_NOT,
     "Code owners file: could not tell, because .github and docs are links or submodules "
     "that evgraph did not follow"),
    ([owners(state="empty", count=0)], {}, NOT_MET, NOT_THERE, 
     "CODEOWNERS exists, but evgraph recognized no owner in it"),
    ([], {"unread_places": ["docs/guide"], "unread_documents": 2}, NOT_MET, NOT_THERE, NO_OWNERS),
])
def test_code_owners(files, listing, outcome, reason, statement):
    check(answer(CodeOwnersFileFoundRule(), *files, **listing), outcome, reason, statement)


@pytest.mark.parametrize("files, listing, outcome, reason, statement", [
    ([lockfile()], {"result": "incomplete"}, MET, None, "Lockfile in the top folder: uv.lock"),
    ([lockfile(), lockfile("go.sum")], {}, MET, None, "Lockfiles in the top folder: uv.lock and go.sum"),
    ([lockfile(n) for n in ("uv.lock", "go.sum", "yarn.lock")], {}, MET, None,
     "Lockfiles in the top folder: uv.lock, go.sum and yarn.lock"),
    ([lockfile(state="not-opened")], {}, UNKNOWN, DID_NOT,
     "Lockfile: uv.lock has a matching name, but evgraph did not open it"),
    ([lockfile(state="not-opened"), lockfile("go.sum", "not-opened")], {}, UNKNOWN, DID_NOT,
     "Lockfile: uv.lock and go.sum have matching names, but evgraph did not open them"),
    ([], {"result": "incomplete"}, UNKNOWN, DID_NOT, "Lockfile: " + PART),
    ([], {"unread_places": ["docs"], "unread_documents": 1}, NOT_MET, NOT_THERE, NO_LOCKFILE),
    ([lockfile("web/yarn.lock", "elsewhere")], {}, NOT_MET, NOT_THERE,
     NO_LOCKFILE + ". Related: web/yarn.lock has such a name in another place"),
])
def test_lockfile(files, listing, outcome, reason, statement):
    check(answer(LockfileFoundRule(), *files, **listing), outcome, reason, statement)


@pytest.mark.parametrize("files, listing, outcome, reason, statement", [
    ([version("go.mod", "Go go1.27.5")], {}, MET, None, "go.mod names an exact version: Go go1.27.5"),
    ([version(".tool-versions", "nodejs 1.2.3", "python 3.1.1")], {}, MET, None,
     ".tool-versions names exact versions: nodejs 1.2.3 and python 3.1.1"),
    ([version("go.mod", "Go go1.27.5"), version(".nvmrc", "Node.js 20.1.0")], {}, MET, None,
     "go.mod names an exact version: Go go1.27.5; .nvmrc names an exact version: Node.js 20.1.0"),
    ([version(".nvmrc", state="not-opened")], {}, UNKNOWN, DID_NOT,
     "Version file: .nvmrc has a matching name, but evgraph did not open it"),
    ([], {"result": "incomplete"}, UNKNOWN, DID_NOT, "Version file: " + PART),
    ([], {}, NOT_MET, NOT_THERE, NO_VERSION),
    ([version("a/.nvmrc", state="elsewhere")], {}, NOT_MET, NOT_THERE,
     NO_VERSION + ". Related: a/.nvmrc has such a name in another place"),
])
def test_exact_version(files, listing, outcome, reason, statement):
    check(answer(ExactBuildToolVersionFoundRule(), *files, **listing), outcome, reason, statement)


@pytest.mark.parametrize("files, listing, outcome, reason, statement", [
    ([build("Makefile", "-D_FORTIFY_SOURCE", "-fPIE -pie")], {"has_c_files": False}, MET, None,
     "Makefile names safety options of the compiler: -D_FORTIFY_SOURCE, -fPIE -pie"),
    ([build("Makefile", "-fhardened"), build("meson.build", state="empty")], {}, MET, None,
     "Makefile names a safety option of the compiler: -fhardened"),
    ([build("Makefile", state="not-opened")], {"has_c_files": False}, UNKNOWN, DID_NOT,
     "Build file: Makefile has a matching name, but evgraph did not open it"),
    ([], {"result": "incomplete", "has_c_files": False}, UNKNOWN, DID_NOT, "Build file: " + PART),
    ([build(state="empty")], {"has_c_files": False}, UNKNOWN, DID_NOT, NO_C),
    ([], {"has_c_files": False}, UNKNOWN, DID_NOT, NO_C),
    ([build(state="empty")], {}, NOT_MET, NOT_THERE, "No safety option that evgraph knows in Makefile"),
    ([build(n, state="empty") for n in ("CMakeLists.txt", "Makefile", "configure.ac")], {}, NOT_MET, NOT_THERE,
     "No safety option that evgraph knows in CMakeLists.txt, Makefile or configure.ac"),
    ([], {}, NOT_MET, NOT_THERE, NO_BUILD_FILE),
    ([build("src/Makefile", state="elsewhere")], {}, NOT_MET, NOT_THERE,
     NO_BUILD_FILE + ". Related: src/Makefile has such a name in another place"),
])
def test_safety_options(files, listing, outcome, reason, statement):
    check(answer(CompilerSafetyOptionFoundRule(), *files, **listing), outcome, reason, statement)


@pytest.mark.parametrize("count, rest", [(4, "; and 1 more file"), (5, "; and 2 more files")])
def test_files_that_are_not_named_are_not_read_as_versions_or_options(count, rest):
    names = "abcde"[:count]
    found = answer(ExactBuildToolVersionFoundRule(), *(version(n, "Go go1.27.5") for n in names))
    assert found.statement == "; ".join(f"{n} names an exact version: Go go1.27.5" for n in "abc") + rest
    found = answer(CompilerSafetyOptionFoundRule(), *(build(n, "-fhardened") for n in names))
    assert found.statement == "; ".join(f"{n} names a safety option of the compiler: -fhardened" for n in "abc") + rest
    assert len(found.cited_node_ids) == count


def release_file(kind, path, state="found"):
    return {"kind": kind, "path": path, "state": state, "as_of": "release"}


def release_answer(rule, *files, count=8):
    lookups = {"release-files": {"result": "looked", "count": count, "as_of": "release"}}
    return only(rule, release_graph([pull()], files=files, lookups=lookups))


RELEASE_RULES = [
    (ChecksumFileOnReleaseRule, "checksum-file", "a checksum file", "checksum files"),
    (SignatureFileOnReleaseRule, "signature-file", "a signature", "signatures"),
    (SbomFileOnReleaseRule, "sbom-file", "an SBOM", "SBOMs"),
]


@pytest.mark.parametrize("rule_class, kind, one, several", RELEASE_RULES)
def test_release_files(rule_class, kind, one, several):
    a, b = release_file(kind, "a"), release_file(kind, "b")
    check(release_answer(rule_class(), a), MET, None, f"The release has a file that is named like {one}: a")
    check(release_answer(rule_class(), release_file(kind, "e", "empty"), a, b), MET, None,
          f"The release has files that are named like {several}: a and b")
    check(release_answer(rule_class(), *(release_file(kind, n) for n in "abcd")), MET, None,
          f"The release has files that are named like {several}: a, b, c and 1 more")
    check(release_answer(rule_class(), release_file(kind, "a", "empty")), NOT_MET, NOT_THERE, "a is empty")
    check(release_answer(rule_class(), release_file(kind, "a", "empty"), release_file(kind, "b", "empty")),
          NOT_MET, NOT_THERE, "a and b are empty")
    check(release_answer(rule_class()), NOT_MET, NOT_THERE, f"None of the 8 files on the release is named like {one}")
    check(release_answer(rule_class(), count=1), NOT_MET, NOT_THERE,
          f"The 1 file on the release is not named like {one}")
    check(release_answer(rule_class(), count=0), NOT_MET, NOT_THERE, "The release has no files")


def test_silent_without_the_listing_they_rest_on():
    only_files = release_graph([pull()], lookups={"files": LISTING})
    only_release = release_graph([pull()], lookups={"release-files": {"result": "looked", "count": 0}})
    for rule_class, *_ in RELEASE_RULES:
        assert rule_class().evaluate(only_files) == []
    for rule_class in (CodeOwnersFileFoundRule, LockfileFoundRule, ExactBuildToolVersionFoundRule,
                       CompilerSafetyOptionFoundRule):
        assert rule_class().evaluate(only_release) == []


def test_what_a_finding_cites():
    assert answer(LockfileFoundRule()).cited_node_ids == ("release_v1.1.0", "lookup_files")
    assert answer(LockfileFoundRule(), lockfile()).cited_node_ids == ("file_lockfile_1",)
    assert answer(LockfileFoundRule(), lockfile("a/uv.lock", "elsewhere")).cited_node_ids == (
        "file_lockfile_1", "release_v1.1.0", "lookup_files")
    assert answer(CodeOwnersFileFoundRule(), owners(state="empty", count=0)).cited_node_ids == ("file_code-owners_1",)
    assert release_answer(SbomFileOnReleaseRule()).cited_node_ids == ("release_v1.1.0", "lookup_release-files")


@pytest.mark.parametrize("rule_class, rule_id, level", [
    (CodeOwnersFileFoundRule, "code-owners-file-found", EvidenceLevel.CONSISTENCY),
    (LockfileFoundRule, "lockfile-found", EvidenceLevel.CONSISTENCY),
    (ExactBuildToolVersionFoundRule, "exact-build-tool-version-found", EvidenceLevel.CONSISTENCY),
    (CompilerSafetyOptionFoundRule, "compiler-safety-option-found", EvidenceLevel.HEURISTIC),
    (ChecksumFileOnReleaseRule, "checksum-file-on-release", EvidenceLevel.HEURISTIC),
    (SignatureFileOnReleaseRule, "signature-file-on-release", EvidenceLevel.HEURISTIC),
    (SbomFileOnReleaseRule, "sbom-file-on-release", EvidenceLevel.HEURISTIC),
])
def test_every_file_rule_says_how_it_knows(rule_class, rule_id, level):
    assert rule_class.id == rule_id
    assert rule_class.reasoning_class is level
    assert rule_strength(rule_class()) is EvidenceStrength.FOUND_ONLY
