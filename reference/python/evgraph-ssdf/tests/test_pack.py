import ast
import copy
import json
import re
from collections import Counter
from importlib import resources
from pathlib import Path

import jsonschema

from evgraph.discovery import discover_rules
from evgraph.packs import check_rules, load_framework, read_pack
from evgraph_core import EvidenceStrength

R = EvidenceStrength.RECORDED_BY_PLATFORM
X = EvidenceStrength.CROSS_CHECKED
F = EvidenceStrength.FOUND_ONLY

PACKAGE = resources.files("evgraph_ssdf")
RAW = PACKAGE.joinpath("ssdf-1.1.json").read_bytes()
PACK = read_pack(RAW, "evgraph_ssdf/ssdf-1.1.json")

DATA = Path(__file__).parent / "data"
NIST = json.loads((DATA / "nist-ssdf-1.1.json").read_text(encoding="utf-8"))

PACKAGES = Path(__file__).resolve().parents[2]
ENGINE = ("evgraph-core", "evgraph-rules", "evgraph", "evgraph-cli")


# The agreed mapping: the strongest evidence a repository can show for each task, the question it is
# shown under, and its place there. Written by hand from the mapping, never from the pack. A task that
# cannot be seen in a repository has none of the three.
MAPPING = {
    "PO.1.1": (None, None, None),
    "PO.1.2": (F, "decisions-written-down", 2),
    "PO.1.3": (None, None, None),
    "PO.2.1": (R, "who-changed-the-code", 4),
    "PO.2.2": (None, None, None),
    "PO.2.3": (None, None, None),
    "PO.3.1": (R, "scanned-and-tested", 4),
    "PO.3.2": (R, "how-it-was-built", 2),
    "PO.3.3": (R, "scanned-and-tested", 1),
    "PO.4.1": (R, "scanned-and-tested", 5),
    "PO.4.2": (R, "scanned-and-tested", 6),
    "PO.5.1": (R, "how-it-was-built", 3),
    "PO.5.2": (None, None, None),
    "PS.1.1": (R, "who-changed-the-code", 1),
    "PS.2.1": (R, "users-can-check", 1),
    "PS.3.1": (R, "users-can-check", 2),
    "PS.3.2": (R, "users-can-check", 3),
    "PW.1.1": (F, "decisions-written-down", 3),
    "PW.1.2": (X, "decisions-written-down", 4),
    "PW.1.3": (None, None, None),
    "PW.2.1": (R, "decisions-written-down", 1),
    "PW.4.1": (R, "how-it-was-built", 1),
    "PW.4.2": (None, None, None),
    "PW.4.4": (R, "scanned-and-tested", 2),
    "PW.5.1": (X, "scanned-and-tested", 8),
    "PW.6.1": (F, "how-it-was-built", 4),
    "PW.6.2": (F, "how-it-was-built", 5),
    "PW.7.1": (R, "who-changed-the-code", 3),
    "PW.7.2": (R, "who-changed-the-code", 2),
    "PW.8.1": (R, "scanned-and-tested", 7),
    "PW.8.2": (R, "scanned-and-tested", 3),
    "PW.9.1": (None, None, None),
    "PW.9.2": (F, "decisions-written-down", 5),
    "RV.1.1": (R, "vulnerability-found", 2),
    "RV.1.2": (R, "vulnerability-found", 3),
    "RV.1.3": (X, "vulnerability-found", 1),
    "RV.2.1": (F, "vulnerability-found", 4),
    "RV.2.2": (R, "vulnerability-found", 5),
    "RV.3.1": (None, None, None),
    "RV.3.2": (None, None, None),
    "RV.3.3": (None, None, None),
    "RV.3.4": (None, None, None),
}


# The rules of each task and whether they count, in the order of the file. Written by hand from the mapping.
LINKS = {
    "PO.1.2": [("security-requirements-found", True)],
    "PO.2.1": [
        ("code-owner-review-required-by-branch-rule", True),
        ("code-owners-file-found", True),
        ("code-owner-approved-change", True),
    ],
    "PO.3.1": [
        ("security-check-required-by-branch-rule", True),
        ("security-tool-list-found", True),
        ("security-tool-named-in-workflow", False),
    ],
    "PO.3.2": [("build-tool-update-merged", True)],
    "PO.3.3": [("security-tool-ran-on-release", True)],
    "PO.4.1": [("security-check-required-by-branch-rule", True), ("security-criteria-found", True)],
    "PO.4.2": [("required-security-check-ran-on-release", True)],
    "PO.5.1": [("environment-has-protection-rules", True)],
    "PS.1.1": [
        ("change-reviewed-by-second-person", True),
        ("code-signed-by-person", True),
        ("branch-rule-limits-changes", True),
        ("tag-rule-limits-changes", True),
    ],
    "PS.2.1": [
        ("attestation-listed-for-release-files", True),
        ("release-immutable", True),
        ("checksum-file-on-release", True),
        ("signature-file-on-release", True),
        ("checksum-file-agrees-with-github", True),
        ("package-site-names-repository", True),
    ],
    "PS.3.1": [("release-immutable", True)],
    "PS.3.2": [
        ("provenance-or-sbom-attestation-listed", True),
        ("sbom-file-on-release", True),
        ("sbom-agrees-with-lockfile", True),
        ("package-site-names-repository", True),
    ],
    "PW.1.1": [("threat-model-found", True)],
    "PW.1.2": [("security-decision-record-found", True), ("security-decision-change-merged", True)],
    "PW.2.1": [("design-document-change-reviewed", True)],
    "PW.4.1": [("dependency-update-merged", True), ("lockfile-found", True)],
    "PW.4.4": [("dependency-scan-ran-on-release", True), ("dependabot-alerts-handled", True)],
    "PW.5.1": [
        ("secure-coding-standard-found", True),
        ("style-guide-found", False),
        ("coding-standard-tool-ran", True),
    ],
    "PW.6.1": [("exact-build-tool-version-found", True)],
    "PW.6.2": [("compiler-safety-option-found", True)],
    "PW.7.1": [
        ("approval-required-by-branch-rule", True),
        ("code-analysis-required-by-branch-rule", True),
        ("code-review-rule-found", True),
    ],
    "PW.7.2": [
        ("change-reviewed-by-second-person", True),
        ("code-analysis-ran-on-release", True),
        ("approval-covers-merged-code", False),
    ],
    "PW.8.1": [
        ("security-test-required-by-branch-rule", True),
        ("security-test-plan-found", True),
        ("test-folder-found", False),
    ],
    "PW.8.2": [("security-test-ran-on-release", True)],
    "PW.9.2": [("secure-settings-found", True)],
    "RV.1.1": [("dependabot-alerts-handled", True), ("private-reporting-enabled", True)],
    "RV.1.2": [("scheduled-security-scan-ran", True)],
    "RV.1.3": [("security-policy-found", True), ("security-policy-agrees-with-setting", True)],
    "RV.2.1": [("advisory-agrees-with-database", True), ("advisory-published", True)],
    "RV.2.2": [("fixed-version-released", True), ("dependabot-alerts-fixed", True)],
}

# The NIST example each link is based on, and evgraph's reason where no example names what the rule looks for.
# A rule can stand in several tasks, each time for another reason.
EXAMPLES = {
    ("PO.1.2", "security-requirements-found"): "PO.1.2.2",
    ("PO.2.1", "code-owner-review-required-by-branch-rule"): "PO.2.1.7",
    ("PO.2.1", "code-owners-file-found"): "PO.2.1.7",
    ("PO.2.1", "code-owner-approved-change"): "PO.2.1.7",
    ("PO.3.1", "security-check-required-by-branch-rule"): "PO.3.1.2",
    ("PO.3.1", "security-tool-list-found"): "PO.3.1.2",
    ("PO.3.2", "build-tool-update-merged"): "PO.3.2.5",
    ("PO.3.3", "security-tool-ran-on-release"): "PO.3.3.1",
    ("PO.4.1", "security-check-required-by-branch-rule"): "PO.4.1.3",
    ("PO.4.1", "security-criteria-found"): "PO.4.1.3",
    ("PO.4.2", "required-security-check-ran-on-release"): "PO.4.2.1",
    ("PS.1.1", "code-signed-by-person"): "PS.1.1.3",
    ("PS.2.1", "checksum-file-on-release"): "PS.2.1.1",
    ("PS.2.1", "checksum-file-agrees-with-github"): "PS.2.1.1",
    ("PS.3.1", "release-immutable"): "PS.3.1.1",
    ("PS.3.2", "provenance-or-sbom-attestation-listed"): "PS.3.2.1",
    ("PS.3.2", "sbom-file-on-release"): "PS.3.2.1",
    ("PS.3.2", "sbom-agrees-with-lockfile"): "PS.3.2.1",
    ("PS.3.2", "package-site-names-repository"): "PS.3.2.1",
    ("PW.1.2", "security-decision-record-found"): "PW.1.2.2",
    ("PW.1.2", "security-decision-change-merged"): "PW.1.2.2",
    ("PW.2.1", "design-document-change-reviewed"): "PW.2.1.2",
    ("PW.4.4", "dependency-scan-ran-on-release"): "PW.4.4.2",
    ("PW.4.4", "dependabot-alerts-handled"): "PW.4.4.1",
    ("PW.5.1", "style-guide-found"): "PW.5.1.7",
    ("PW.6.2", "compiler-safety-option-found"): "PW.6.2.7",
    ("PW.7.1", "approval-required-by-branch-rule"): "PW.7.1.1",
    ("PW.7.1", "code-analysis-required-by-branch-rule"): "PW.7.1.2",
    ("PW.7.1", "code-review-rule-found"): "PW.7.1.1",
    ("PW.7.2", "change-reviewed-by-second-person"): "PW.7.2.1",
    ("PW.7.2", "code-analysis-ran-on-release"): "PW.7.2.4",
    ("PW.8.1", "security-test-required-by-branch-rule"): "PW.8.1.1",
    ("PW.8.1", "security-test-plan-found"): "PW.8.1.1",
    ("PW.8.2", "security-test-ran-on-release"): "PW.8.2.5",
    ("PW.9.2", "secure-settings-found"): "PW.9.2.2",
    ("RV.1.1", "dependabot-alerts-handled"): "RV.1.1.1",
    ("RV.1.2", "scheduled-security-scan-ran"): "RV.1.2.1",
    ("RV.1.3", "security-policy-found"): "RV.1.3.1",
    ("RV.1.3", "security-policy-agrees-with-setting"): "RV.1.3.1",
    ("RV.2.2", "fixed-version-released"): "RV.2.2.4",
}
OWN_JUDGEMENTS = {
    ("PO.3.1", "security-tool-named-in-workflow"):
        "a workflow file shows which tools are used, not which must be",
    ("PO.5.1", "environment-has-protection-rules"): "protection rules limit what can reach an environment",
    ("PS.1.1", "change-reviewed-by-second-person"):
        "an approval by a second person limits who can change the code alone",
    ("PS.1.1", "branch-rule-limits-changes"): "a branch rule limits who can change the code",
    ("PS.1.1", "tag-rule-limits-changes"): "a tag rule limits who can change what was released",
    ("PS.2.1", "attestation-listed-for-release-files"):
        "an attestation lets users check where a file comes from",
    ("PS.2.1", "release-immutable"): "files that cannot be changed stay the ones that were released",
    ("PS.2.1", "signature-file-on-release"): "a signature lets users check where a file comes from",
    ("PS.2.1", "package-site-names-repository"):
        "provenance on a package site lets users check where a package comes from",
    ("PW.1.1", "threat-model-found"): "a threat model is one of the forms of risk modeling that the task names",
    ("PW.4.1", "dependency-update-merged"): "a merged update shows that components are maintained",
    ("PW.4.1", "lockfile-found"): "a lockfile records which versions of components are used",
    ("PW.5.1", "secure-coding-standard-found"):
        "a written standard shows which practices the project has chosen",
    ("PW.5.1", "coding-standard-tool-ran"):
        "a tool that the standard names and that ran shows that this part of it is used",
    ("PW.6.1", "exact-build-tool-version-found"): "an exact version shows which tool the project chose",
    ("PW.7.2", "approval-covers-merged-code"):
        "an approval of an earlier commit does not show that the merged code was reviewed",
    ("PW.8.1", "test-folder-found"):
        "a test folder shows that tests exist, not that security testing was decided",
    ("RV.1.1", "private-reporting-enabled"): "a private channel lets users report a vulnerability",
    ("RV.2.1", "advisory-agrees-with-database"):
        "a published severity that GitHub's database also records shows that the risk was rated",
    ("RV.2.1", "advisory-published"): "a published severity shows that the risk was looked at",
    ("RV.2.2", "dependabot-alerts-fixed"): "an alert recorded as fixed shows a response",
}

# What each rule looks for, in words. A rule says the same in every task.
LOOKS_FOR = {
    "advisory-agrees-with-database": "A published advisory that agrees with GitHub's reviewed database",
    "advisory-published": "A published security advisory with a severity",
    "approval-covers-merged-code": "The approval is on the last commit of the pull request",
    "approval-required-by-branch-rule": "A rule on the branch that asks for an approval before a merge",
    "attestation-listed-for-release-files": "An attestation that GitHub lists for a file on the release",
    "branch-rule-limits-changes": "A rule on the branch that limits how it can be changed",
    "build-tool-update-merged":
        "A merged pull request by Dependabot or Renovate that changes a workflow or an action",
    "change-reviewed-by-second-person": "A second person's approval before merge",
    "checksum-file-agrees-with-github": "A checksum file that agrees with the digests GitHub recorded",
    "checksum-file-on-release": "A file on the release that is named like a checksum file",
    "code-analysis-ran-on-release": "A known code analysis tool ran on the released commit",
    "code-analysis-required-by-branch-rule": "A rule on the branch that requires a known code analysis tool",
    "code-owner-approved-change": "An approval by a named owner of the changed files",
    "code-owner-review-required-by-branch-rule": "A rule on the branch that asks for a review by a code owner",
    "code-owners-file-found": "A code owners file that names an owner",
    "code-review-rule-found": "A written rule for code review",
    "code-signed-by-person": "A signature by a person that GitHub verified, on a commit or the tag",
    "coding-standard-tool-ran": "A code analysis tool that the standard names, run on the released commit",
    "compiler-safety-option-found": "A safety option of the compiler in a build file",
    "dependabot-alerts-fixed": "A Dependabot alert that GitHub records as fixed",
    "dependabot-alerts-handled": "A Dependabot alert that GitHub records as fixed or dismissed",
    "dependency-scan-ran-on-release": "A known dependency scanner ran on the released commit",
    "dependency-update-merged":
        "A merged pull request by Dependabot or Renovate that changes a file that names components",
    "design-document-change-reviewed": "An approval of the last change to a threat model",
    "environment-has-protection-rules": "A deployment environment on GitHub that has protection rules",
    "exact-build-tool-version-found": "An exact version of a build tool in a version file",
    "fixed-version-released": "A release with the number of a fixed version that a published advisory names",
    "lockfile-found": "A lockfile in the top folder",
    "package-site-names-repository": "Provenance on PyPI or npm that names this repository",
    "private-reporting-enabled": "Private vulnerability reporting that is switched on",
    "provenance-or-sbom-attestation-listed":
        "A provenance or SBOM attestation that GitHub lists for a file on the release",
    "release-immutable": "A release that GitHub marks as immutable",
    "required-security-check-ran-on-release": "A security tool that the branch requires ran on the released commit",
    "sbom-agrees-with-lockfile": "An SBOM whose components have the versions in the lockfile",
    "sbom-file-on-release": "A file on the release that is named like an SBOM",
    "scheduled-security-scan-ran": "A scheduled run of a known security tool",
    "secure-coding-standard-found": "A written secure coding standard",
    "secure-settings-found": "A written description of secure settings",
    "security-check-required-by-branch-rule": "A rule on the branch that requires a known security tool",
    "security-criteria-found": "Written security criteria",
    "security-decision-change-merged": "A merged change that a security decision record links to",
    "security-decision-record-found": "A written record of a security decision",
    "security-policy-agrees-with-setting": "A security policy whose private reporting is switched on",
    "security-policy-found": "A written security policy",
    "security-requirements-found": "Written security requirements",
    "security-test-plan-found": "A written plan for security testing",
    "security-test-ran-on-release": "A known fuzzing or dynamic testing tool ran on the released commit",
    "security-test-required-by-branch-rule":
        "A rule on the branch that requires a known fuzzing or dynamic testing tool",
    "security-tool-list-found": "A written list of security tools",
    "security-tool-named-in-workflow": "A workflow file that names a known security tool",
    "security-tool-ran-on-release": "A known security tool ran on the released commit",
    "signature-file-on-release": "A file on the release that is named like a signature",
    "style-guide-found": "A written style guide",
    "tag-rule-limits-changes": "A rule on the release tag that limits how it can be changed",
    "test-folder-found": "A test folder in the top folder",
    "threat-model-found": "A written threat model",
}


def controls(holder):
    for control in holder.get("controls", []):
        yield control
        yield from controls(control)
    for group in holder.get("groups", []):
        yield from controls(group)


def schema_errors(document):
    text = (DATA / "oscal-catalog-schema-1.2.3.json").read_text(encoding="utf-8")
    # Python's re does not know these two classes. Every id in the pack is ASCII.
    schema = json.loads(text.replace(r"\\p{L}", "[a-zA-Z]").replace(r"\\p{N}", "[0-9]"))
    return list(jsonschema.Draft7Validator(schema).iter_errors(document))


def test_statements_are_nists_own_words():
    assert {t.id: t.statement for t in PACK.tasks} == NIST["statements"]
    assert len(PACK.tasks) == 42


def test_tasks_match_the_agreed_mapping():
    assert {t.id: (t.strongest, t.question_id, t.position) for t in PACK.tasks} == MAPPING
    assert Counter(strongest for strongest, _, _ in MAPPING.values()) == {R: 21, X: 3, F: 6, None: 12}


def test_tasks_have_the_agreed_rules():
    assert {t.id: [(link.rule_id, link.counts) for link in t.rules] for t in PACK.tasks if t.rules} == LINKS


def test_links_say_what_the_rule_looks_for():
    said = {(link.rule_id, link.looks_for) for task in PACK.tasks for link in task.rules}
    assert said == set(LOOKS_FOR.items())


def test_every_visible_task_has_a_rule_that_counts():
    """The report would else say that evgraph does not check the task yet."""
    counted = {task.id for task in PACK.tasks if any(link.counts for link in task.rules)}
    assert counted == {task_id for task_id, (strongest, _, _) in MAPPING.items() if strongest is not None}


def test_every_linked_rule_exists_and_is_strong_enough():
    check_rules(PACK, discover_rules())


def test_cited_nist_examples_exist():
    cited = [
        ((task.id, link.rule_id), example)
        for task in PACK.tasks
        for link in task.rules
        for example in re.findall(r"NIST example (\S+)", link.basis)
    ]
    assert sorted(cited) == sorted(EXAMPLES.items())
    for task in PACK.tasks:
        for link in task.rules:
            for example in re.findall(r"NIST example (\S+)", link.basis):
                assert example.rsplit(".", 1)[0] == task.id
                assert example in NIST["examples"][task.id]


def test_links_without_a_nist_example_say_why():
    own = {
        (task.id, link.rule_id): link.basis.removeprefix("Evgraph's own judgement: ")
        for task in PACK.tasks
        for link in task.rules
        if link.basis.startswith("Evgraph's own judgement: ")
    }
    assert own == OWN_JUDGEMENTS


def test_retired_numbers_say_where_they_moved():
    catalog = json.loads(RAW)["catalog"]
    retired = [control for control in controls(catalog) if control["class"] == "retired"]
    assert {c["id"]: [link["href"] for link in c["links"] if link["rel"] == "moved-to"] for c in retired} == {
        "PW.3": ["#PW.4"],
        "PW.3.1": ["#PO.1.3"],
        "PW.3.2": ["#PW.4.4"],
        "PW.4.3": ["#PW.1.3"],
        "PW.4.5": ["#PW.4.1", "#PW.4.4"],
        "PW.5.2": ["#PW.5.1"],
    }
    assert all({"name": "status", "value": "withdrawn"} in control["props"] for control in retired)


def test_file_passes_the_oscal_schema():
    document = json.loads(RAW)
    assert schema_errors(document) == []

    broken = copy.deepcopy(document)
    next(controls(broken["catalog"]))["id"] = "5.1"
    assert schema_errors(broken) != []


def test_nothing_is_marked_as_reviewed():
    assert not any(task.is_reviewed or task.review for task in PACK.tasks)


def test_no_code_in_the_package():
    folder = Path(str(PACKAGE))
    assert [path.name for path in folder.rglob("*.py")] == ["__init__.py"]
    module = ast.parse((folder / "__init__.py").read_text(encoding="utf-8"))
    assert ast.get_docstring(module)
    assert len(module.body) == 1


def test_installed_pack_is_used_by_itself():
    pack = load_framework()
    assert (pack.framework, pack.version) == ("ssdf", "1.1")


def test_engine_names_no_framework():
    # The .egg-info folders are left out: they are made from the READMEs, which may name frameworks.
    files = [
        path
        for package in ENGINE
        for path in (PACKAGES / package / "src").rglob("*")
        if path.is_file() and path.suffix != ".pyc" and ".egg-info" not in str(path)
    ]
    assert {path.relative_to(PACKAGES).parts[0] for path in files} == set(ENGINE)
    named = re.compile(r"(?<![a-z])(ssdf|nist)(?![a-z])", re.IGNORECASE)
    assert named.search("import evgraph_ssdf") and named.search("NIST SP 800-218")
    assert not named.search("deterministic")
    assert [str(path) for path in files if named.search(path.read_text(encoding="utf-8"))] == []
