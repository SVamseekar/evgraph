from dataclasses import dataclass, replace
from datetime import datetime, timezone

import pytest

from evgraph import Report
from evgraph.adapters._github_client import GitHubRefused
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource
from evgraph.discovery import discover_rules
from evgraph.framework import group_findings
from evgraph.packs import check_rules, read_pack, task_fingerprint
from evgraph.reporters.framework_text_reporter import _entry
from evgraph_core import EvidenceLevel, EvidenceNode, EvidenceStrength, Finding, Outcome, Reason
from github_fakes import (
    BY_INTEGRATION,
    POLICY,
    FakeClient,
    add_attestations,
    add_branch,
    add_checks,
    add_files,
    add_history,
    add_pull,
    add_release_files,
    add_run,
    add_scheduled_run,
    add_workflow,
    check_run,
    commit,
    job,
    not_found,
    owner_repo,
    range_routes,
    refused,
    review,
    sha,
    small_routes,
)
from pack_files import catalog, raw, rule, task

REVIEWED = "change-reviewed-by-second-person"
ANALYSIS = "code-analysis-ran-on-release"

PACK = catalog(
    task("D.1", rule(REVIEWED), rule(ANALYSIS), does_not_show="that the reviewer looked for problems"),
    task("D.2", position=2),
    task("D.3", rule(ANALYSIS), question="how"),
    task("D.4", strongest="claimed-only"),
)


@dataclass
class StubRule:
    id: str
    findings: tuple = ()
    name: str = "Stub rule"
    evidence_strength: EvidenceStrength = EvidenceStrength.RECORDED_BY_PLATFORM

    def evaluate(self, graph):
        return list(self.findings)


def framework_report(routes, content, *stubs) -> Report:
    pack = read_pack(raw(content), "demo/demo.json")
    rules = [*discover_rules(), *stubs]
    check_rules(pack, rules)
    graph = GitHubReleaseAdapter().scan(FakeClient(routes), GitHubReleaseSource(repo="o/r", extended=True))
    findings = tuple(found for each in rules for found in each.evaluate(graph))
    return Report(graph=graph, findings=findings, framework=group_findings(pack, rules, findings))


def only(rule_id, **options):
    return catalog(task("D.1", rule(rule_id, **options)))


def pulls(*approvals):
    """One pull request for each entry: True is approved, False is not, None is approved by nobody known."""
    names = [f"n{number}" for number in range(1, len(approvals) + 1)]
    routes = range_routes([commit(name) for name in names])
    for number, (name, approved) in enumerate(zip(names, approvals), start=1):
        login = "bob" if approved else None
        reviews = [] if approved is False else [review(100 + number, login)]
        add_pull(routes, number, [name], reviews=reviews)
    return routes


def flat(report) -> str:
    """The text without line breaks, for sentences that wrap."""
    return " ".join(report.to_text().split())


def test_framework_text_matches_expected():
    assert framework_report(small_routes(), PACK).to_text() == """\
o/r  v1.1.0  published 2026-01-10
Compared with v1.0.0
Demo Rules 1.0. The mapping was not reviewed by an expert.

Who looked?
  D.1  A second person who can push approved 1 of 4 changes before merge. No such approval: #8, #9,
       6400000.
       GitHub lists no workflow run for the released commit; it removes old ones after some time.
       Recorded by GitHub. Does not show that the reviewer looked for problems.
  Not visible from here:
  D.2  Did not look: evgraph does not check this yet.

How was it built?
  Not visible from here:
  D.3  GitHub lists no workflow run for the released commit; it removes old ones after some time.
       Reason: GitHub no longer has it, or may not.

Cannot be seen in a repository: 1 task
  D.4

This reports what evgraph could see. It is not a compliance verdict."""


@pytest.mark.parametrize(
    "approvals, sentence",
    [
        ((True,), "A second person who can push approved 1 of 1 change before merge."),
        ((True, True), "A second person who can push approved 2 of 2 changes before merge."),
        ((False,), "No second person who can push approved the 1 change before merge: #1."),
        ((False, False, False), "No second person who can push approved any of 3 changes before merge: #1, #2, #3."),
        (
            (False, None, False),
            "For 2 of 3 changes, no second person who can push approved before merge: #1, #3. "
            "Could not tell for 1: #2.",
        ),
        (
            (True, False, None),
            "A second person who can push approved 1 of 3 changes before merge. No such approval: #2. "
            "Could not tell for 1: #3.",
        ),
        ((None,), "Could not tell for the 1 change whether a second person approved: #1."),
        ((None, None), "Could not tell for any of 2 changes whether a second person approved: #1, #2."),
    ],
)
def test_sentence_about_approvals(approvals, sentence):
    text = flat(framework_report(pulls(*approvals), only(REVIEWED)))
    after = " Recorded by GitHub." if True in approvals else " Reason: not there." if False in approvals else " This "
    assert f"D.1 {sentence}{after}" in text


def test_nothing_approved_is_not_visible():
    text = framework_report(pulls(False, False), PACK).to_text()
    who = text.split("Who looked?\n")[1].split("\n\n")[0]
    assert who.startswith("  Not visible from here:\n  D.1  No second person who can push approved any of 2 changes")
    assert "before merge: #1, #2." in who
    assert "Reason: not there; GitHub no longer has it, or may not." in who
    assert "Recorded by GitHub" not in text


def test_release_without_changes():
    text = framework_report(range_routes([]), PACK).to_text()
    assert "  D.1  v1.1.0: no changes since v1.0.0.\n" in text
    assert "Recorded by GitHub" not in text


def test_long_list_is_cut():
    text = flat(framework_report(pulls(*[False] * 12), PACK))
    assert "any of 12 changes before merge: #1, #2, #3, #4, #5 and 7 more." in text
    assert "#6" not in text


def test_text_from_github_and_pack_stays_on_one_line():
    content = catalog(
        task("D.1", rule(REVIEWED), does_not_show="that\nit is \x1b[31mgood"),
        task("D.2", rule("stub"), position=2),
        name="Demo\nRules",
        questions=(("who", "Who\u202e\nlooked?"),),
    )
    stub = StubRule("stub", (found("stub", "a \x1b[31mred\ntitle", "release_v1.1.0"),), name="Stub")
    text = framework_report(small_routes(), content, stub).to_text()
    assert all(line.isprintable() for line in text.split("\n"))
    assert "Demo Rules 1.0. The mapping" in text
    assert "\nWho looked?\n" in text
    assert "Does not show that it is [31mgood." in text
    assert "a [31mred title." in text


def found(rule_id, statement, cited, outcome=Outcome.EXPECTATION_NOT_MET, reason=None):
    return Finding(
        id=f"{rule_id}-{cited}",
        rule_id=rule_id,
        level=EvidenceLevel.STRUCTURAL,
        outcome=outcome,
        statement=statement,
        cited_node_ids=(cited,),
        reason=reason,
    )


def test_other_rules_about_changes_give_numbers():
    text = flat(framework_report(small_routes(), only("change-has-pull-request")))
    assert "D.1 Change has a pull request: met for 3 of 4 changes it gave an answer for. Not met: 6400000. Recorded" in text


def test_other_rules_count_only_the_changes_they_gave_an_answer_for():
    """One of the four changes was approved, so this rule speaks about one."""
    text = flat(framework_report(small_routes(), only("approval-covers-merged-code")))
    assert "Approval covers the merged code: met for 1 of 1 change it gave an answer for. Recorded by GitHub." in text


def test_other_rules_cut_long_lists():
    outcomes = [Outcome.EXPECTATION_NOT_MET] * 7 + [Outcome.INCONCLUSIVE] * 6
    stub = StubRule("stub", tuple(found("stub", "x", f"pull_{n}", each) for n, each in enumerate(outcomes, 1)))
    text = flat(framework_report(pulls(*[False] * 13), only("stub"), stub))
    assert (
        "Stub rule: met for 0 of 7 changes it gave an answer for. Not met: #1, #2, #3, #4, #5 and 2 more. "
        "Could not tell for 6: #8, #9, #10, #11, #12 and 1 more."
    ) in text


MET, NOT_MET, UNKNOWN = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE


@pytest.mark.parametrize(
    "outcomes, sentence",
    [
        (
            (MET, NOT_MET, NOT_MET, NOT_MET, UNKNOWN),
            "met for 1 of 4 changes it gave an answer for. Not met: #2, #3, #4. Could not tell for 1: #5.",
        ),
        ((MET, UNKNOWN), "met for 1 of 1 change it gave an answer for. Could not tell for 1: #2."),
        ((UNKNOWN, UNKNOWN), "could not tell for any of 2 changes: #1, #2."),
        ((UNKNOWN,), "could not tell for the 1 change: #1."),
    ],
)
def test_other_rules_do_not_count_unknown_changes_as_answered(outcomes, sentence):
    stub = StubRule("stub", tuple(found("stub", "x", f"pull_{n}", each) for n, each in enumerate(outcomes, 1)))
    text = flat(framework_report(pulls(*[False] * len(outcomes)), only("stub"), stub))
    after = "Recorded by GitHub." if MET in outcomes else "This reports"
    assert f"D.1 Stub rule: {sentence} {after}" in text


def test_checks_github_no_longer_has_are_unknown():
    text = flat(framework_report(pulls(False, False), only("checks-passed-before-merge")))
    assert "Checks passed before merge: could not tell for any of 2 changes: #1, #2." in text
    assert "Reason: GitHub no longer has it, or may not." in text


def test_silent_rule_says_so_and_has_no_reason():
    text = framework_report(small_routes(), only("stub"), StubRule("stub")).to_text()
    assert "  Not visible from here:\n  D.1  Stub rule: this check gave no answer.\n\n" in text


def test_related_rules_come_last_and_are_no_evidence():
    content = catalog(task("D.1", rule("release-history-continuous", "related"), rule(ANALYSIS)))
    text = framework_report(small_routes(), content).to_text()
    assert """\
  Not visible from here:
  D.1  GitHub lists no workflow run for the released commit; it removes old ones after some time.
       Related: v1.0.0 is part of v1.1.0's history.
       Reason: GitHub no longer has it, or may not.
""" in text


@pytest.mark.parametrize(
    "strength, words",
    [
        ("recorded-by-platform", "Recorded by GitHub."),
        ("found-and-cross-checked", "Found and cross-checked."),
        ("found-only", "Found only."),
    ],
)
def test_strength_in_words(strength, words):
    text = framework_report(small_routes(), only(REVIEWED, strength=strength)).to_text()
    assert f"       {words} Does not show that the reviewer looked closely.\n" in text


def test_reasons_in_words():
    stub = StubRule("stub", tuple(found("stub", "x", f"pull_{n}", reason=r) for n, r in zip((7, 8, 9), Reason)))
    text = framework_report(small_routes(), only("stub"), stub).to_text()
    assert "Reason: not there; not allowed to look; did not look." in text


def test_failed_release_check_is_not_called_invisible():
    routes = small_routes()
    add_checks(routes, "new", [check_run(14, "lint", "failure")])
    content = catalog(
        task("D.1", rule(ANALYSIS), position=1),
        task("D.2", rule("release-checks-passed"), rule(ANALYSIS), position=2),
        task("D.3", rule(REVIEWED), position=3),
    )
    text = framework_report(routes, content).to_text()
    assert """\
       Recorded by GitHub. Does not show that the reviewer looked closely.
  D.2  v1.1.0: not every check that finished before release had passed by then (1 did not pass: lint
       (failure)).
       GitHub lists no workflow run for the released commit; it removes old ones after some time.
       Reason: GitHub no longer has it, or may not.
  Not visible from here:
  D.1  GitHub lists no workflow run""" in text


def test_approval_by_a_deleted_account_is_not_called_invisible():
    text = framework_report(pulls(None), only(REVIEWED)).to_text()
    assert "Who looked?\n  D.1  Could not tell for the 1 change whether" in text
    assert "Not visible" not in text


def test_record_of_a_related_rule_does_not_make_a_task_visible():
    content = catalog(task("D.1", rule("release-history-continuous", "related"), rule(ANALYSIS)))
    assert "Who looked?\n  Not visible from here:\n  D.1" in framework_report(small_routes(), content).to_text()


def test_same_text_is_printed_once_in_a_task():
    content = catalog(
        task(
            "D.1",
            rule(REVIEWED),
            rule("change-has-pull-request"),
            rule("approval-covers-merged-code", "related"),
            rule("checks-passed-before-merge", "related"),
        ),
        task("D.2", rule(REVIEWED), position=2),
    )
    text = framework_report(range_routes([]), content).to_text()
    assert """\
  D.1  v1.1.0: no changes since v1.0.0.
       Related: v1.1.0: no changes since v1.0.0.
       Reason: not there.
  D.2  v1.1.0: no changes since v1.0.0.
       Reason: not there.
""" in text


def test_same_statement_of_one_rule_is_printed_once():
    stub = StubRule("stub", (found("stub", "said", "release_v1.1.0"), found("stub", "said", "release_v1.0.0")))
    assert framework_report(small_routes(), only("stub"), stub).to_text().count("said") == 1


@pytest.mark.parametrize("count, column", [(5, 42), (6, 4)])
def test_text_beside_many_task_numbers_is_not_squeezed(count, column):
    """Five numbers end at column 40, six pass it."""
    lines = _entry([f"PO.1.{n}" for n in range(1, count + 1)], ["word " * 40, "next"])
    assert {len(line) - len(line.lstrip()) for line in lines[1:]} == {column}


def test_tasks_are_ordered_by_position_with_evidence_first():
    content = catalog(
        task("D.1", position=5),
        task("D.2", rule(ANALYSIS), position=4),
        task("D.3", rule(REVIEWED), position=3),
        task("D.4", rule("change-has-pull-request"), position=2),
        task("D.5", position=1),
    )
    lines = framework_report(small_routes(), content).to_text().splitlines()
    starts = [line[2:].split("  ")[0] for line in lines if line.startswith("  D.") or line.startswith("  Not")]
    assert starts == ["D.4", "D.3", "Not visible from here:", "D.2", "D.5, D.1"]


def test_empty_parts_are_left_out():
    text = framework_report(small_routes(), only(REVIEWED)).to_text()
    assert "How was it built?" not in text
    assert "Not visible" not in text
    assert "Cannot be seen" not in text


def test_long_lists_of_tasks_stay_within_the_width():
    unchecked = [task(f"LONG.{number}", position=number) for number in range(1, 31)]
    unseen = [task(f"FAR.{number}", strongest="claimed-only") for number in range(1, 31)]
    text = framework_report(small_routes(), catalog(*unchecked, *unseen)).to_text()
    assert max(map(len, text.splitlines())) <= 100
    assert "LONG.30  Did not look: evgraph does not check this yet." in " ".join(text.split("\n")).replace("    ", "")
    assert "Cannot be seen in a repository: 30 tasks\n  FAR.1, FAR.2," in text


def test_reviewed_tasks_are_counted():
    first = task("D.1", rule(REVIEWED))
    pack = read_pack(raw(catalog(first)), "demo/demo.json")
    review_of = ("Ada", "2026-01-01", "https://example.com", task_fingerprint(pack.tasks[0]))
    content = catalog(task("D.1", rule(REVIEWED), review=review_of), task("D.2", position=2))
    text = framework_report(small_routes(), content).to_text()
    assert "\nDemo Rules 1.0. An expert reviewed the mapping of 1 of 2 tasks.\n" in text
    assert "not reviewed" not in text


def test_finding_order_does_not_change_the_text():
    report = framework_report(small_routes(), PACK)
    pack = report.framework.pack
    again = group_findings(pack, discover_rules(), report.findings[::-1])
    assert replace(report, framework=again).to_text() == report.to_text()


def test_ignored_rules_get_no_mark():
    report = framework_report(small_routes(), PACK)
    assert report.to_text(ignored=frozenset({REVIEWED})) == report.to_text()


@pytest.mark.parametrize("word", ["satisfied", "compliant", "violation", "test", "score"])
def test_words_evgraph_does_not_use(word):
    assert word not in framework_report(small_routes(), PACK).to_text().lower()


def test_other_formats_are_refused():
    report = framework_report(small_routes(), PACK)
    for method in (
        "to_json",
        "to_dict",
        "to_markdown",
        "to_sarif",
        "to_sarif_dict",
        "to_oscal_assessment_results",
        "to_oscal_assessment_results_dict",
    ):
        with pytest.raises(ValueError, match="--framework none"):
            getattr(report, method)()


COVERS = "approval-covers-merged-code"


def test_related_rule_shows_approvals_of_an_earlier_commit():
    routes = range_routes([commit("a"), commit("b")])
    add_pull(routes, 1, ["a"], reviews=[review(1, on="head1")])
    add_pull(routes, 2, ["b"], reviews=[review(2, on="earlier")])
    text = flat(framework_report(routes, catalog(task("D.1", rule(REVIEWED), rule(COVERS, "related")))))
    assert "approved 2 of 2 changes before merge." in text
    assert (
        "Related: Approval covers the merged code: met for 1 of 2 changes it gave an answer for. Not met: #2."
    ) in text
    assert "Recorded by GitHub." in text


@pytest.mark.parametrize("routes", [pulls(False, False), pulls(None), range_routes([])])
def test_related_rule_does_not_repeat_that_nothing_was_approved(routes):
    text = framework_report(routes, catalog(task("D.1", rule(REVIEWED), rule(COVERS, "related")))).to_text()
    assert text == framework_report(routes, only(REVIEWED)).to_text()


def test_coverage_rule_is_shown_when_no_other_rule_says_the_same():
    alone = catalog(task("D.1", rule(ANALYSIS), rule(COVERS, "related")))
    assert "Related: v1.1.0: no change has an approval before merge" in flat(framework_report(pulls(False), alone))
    counted = catalog(task("D.1", rule(REVIEWED), rule(COVERS)))
    assert "v1.1.0: no change has an approval before merge" in flat(framework_report(pulls(False), counted))


def without_actions():
    said = "Resource not accessible by integration"
    return {**small_routes(), "/repos/o/r/actions/runs": GitHubRefused("no", status=403, said=said)}


def test_missing_permission_is_in_the_first_lines():
    lines = framework_report(without_actions(), PACK).to_text().splitlines()
    assert lines[2].startswith("Demo Rules 1.0.")
    assert lines[3] == "Missing permission: `actions: read`. GitHub did not show evgraph what needs it."
    assert lines[4] == ""


def test_affected_tasks_say_so_and_the_others_stay():
    text = flat(framework_report(without_actions(), PACK))
    assert "approved 1 of 4 changes before merge" in text
    assert ("D.3 GitHub did not show evgraph the workflow runs of the released commit. "
            "Reason: not allowed to look.") in text
    assert "GitHub lists no workflow run" not in text


def test_no_line_without_a_known_permission():
    routes = {**small_routes(), "/repos/o/r/actions/runs": not_found()}
    assert "Missing permission" not in framework_report(routes, PACK).to_text()


def test_several_missing_permissions_are_named_once_each_and_not_broken():
    report = framework_report(without_actions(), PACK)
    more = tuple(
        EvidenceNode(
            id=f"lookup_{number}",
            type="Lookup",
            observed_at=datetime(2026, 1, 10, tzinfo=timezone.utc),
            source={},
            evidence_level=EvidenceLevel.STRUCTURAL,
            attributes={"place": "other", "result": "not-allowed", "missing_permission": permission},
        )
        for number, permission in enumerate(["attestations: read", "actions: read"])
    )
    nodes = more + report.graph.nodes
    lines = replace(report, graph=replace(report.graph, nodes=nodes)).to_text().splitlines()
    assert lines[3:6] == [
        "Missing permissions: `actions: read`, `attestations: read`. GitHub did not show evgraph what needs",
        "them.",
        "",
    ]


def test_a_permission_is_not_split_between_lines():
    report = framework_report(without_actions(), PACK)
    nodes = tuple(
        replace(n, attributes={**n.attributes, "missing_permission": f"{'x' * 90}: read\n"})
        if "missing_permission" in n.attributes
        else n
        for n in report.graph.nodes
    )
    text = replace(report, graph=replace(report.graph, nodes=nodes)).to_text()
    assert f"\n`{'x' * 90}: read`." in text


# The rules whose answer rests on the listing of the files.
LISTING_RULES = (
    "security-policy-found",
    "threat-model-found",
    "security-requirements-found",
    "security-decision-record-found",
    "secure-coding-standard-found",
    "code-review-rule-found",
    "security-test-plan-found",
    "security-tool-list-found",
    "security-criteria-found",
    "secure-settings-found",
    "style-guide-found",
    "code-owners-file-found",
    "lockfile-found",
    "exact-build-tool-version-found",
    "compiler-safety-option-found",
    "design-document-change-reviewed",
)
TODAY = " (as of today, not at the release)"


def with_files(files, **options):
    routes = range_routes([commit("a")])
    add_files(routes, files, **options)
    return routes


def owner_policy_routes():
    routes = range_routes([commit("a")])
    owner_repo(POLICY)(routes)
    return routes


def test_inherited_policy_is_marked_as_of_today():
    text = flat(framework_report(owner_policy_routes(), only("security-policy-found")))
    assert f"Security policy: SECURITY.md in o/.github{TODAY}. Found only." in text


def test_document_at_the_tag_is_not_marked():
    text = flat(framework_report(with_files({"SECURITY.md": "Mail us."}), only("security-policy-found")))
    assert "Security policy: SECURITY.md. Found only." in text
    assert "as of today" not in text


def test_absence_that_rests_on_the_owners_repository_is_marked_as_of_today():
    routes = range_routes([commit("a")])
    owner_repo({"truncated": False, "tree": []})(routes)
    text = flat(framework_report(routes, only("security-policy-found")))
    assert f"None found in a public .github repository of the owner either{TODAY}. Reason: not there." in text


@pytest.mark.parametrize("immutable", [False, True])
def test_files_of_a_release_that_can_change_are_marked_as_of_today(immutable):
    routes = range_routes([commit("a")])
    routes["/repos/o/r/releases/latest"]["immutable"] = immutable
    add_release_files(routes, "checksums.txt")
    mark = "" if immutable else TODAY
    found = flat(framework_report(routes, only("checksum-file-on-release")))
    assert f"named like a checksum file: checksums.txt{mark}. Found only." in found
    missing = flat(framework_report(routes, only("sbom-file-on-release")))
    assert f"The 1 file on the release is not named like an SBOM{mark}. Reason: not there." in missing


@pytest.mark.parametrize("rule_id", LISTING_RULES)
def test_a_cut_listing_never_says_not_there(rule_id):
    text = flat(framework_report(with_files({}, truncated=True), only(rule_id)))
    assert "not there" not in text
    said = text.split("Who looked?")[1].split("This reports")[0]
    assert "No " not in said
    assert "could not tell" in said.lower()


def test_report_of_documents_files_and_a_reviewed_threat_model():
    routes = owner_policy_routes()
    path = "docs/threat-model.md"
    add_files(routes, {path: "# Threat model\nnew\n", "docs/style-guide.md": "Use tabs."})
    add_history(routes, path, ("c2", "# Threat model\nnew\n"), ("c1", "# Threat model\nold\n"))
    add_pull(routes, 70, ["c2"], reviews=[review(1, on="head70")])
    add_release_files(routes, "checksums.txt")
    limit = "that anyone acts on it"
    content = catalog(
        task("RV.1.3", rule("security-policy-found"), position=1, does_not_show=limit),
        task("PW.1.1", rule("threat-model-found"), position=2, does_not_show=limit),
        task("PW.2.1", rule("design-document-change-reviewed"), position=3, does_not_show=limit),
        task("PS.2.1", rule("checksum-file-on-release"), rule("signature-file-on-release"), position=4,
             does_not_show=limit),
        task("PW.5.1", rule("secure-coding-standard-found"), rule("style-guide-found", "related"), position=5,
             does_not_show=limit),
    )
    text = framework_report(routes, content).to_text()
    found = f"Found only. Does not show {limit}."
    said = " ".join(text.split("Who looked?")[1].split("This reports")[0].split())
    assert said == (
        f"RV.1.3 Security policy: SECURITY.md in o/.github{TODAY}. {found} "
        f"PW.1.1 Threat model: {path}. {found} "
        f"PW.2.1 Released text of the threat model in {path} came with pull request #70: approved before "
        f"merge by bob. Recorded by GitHub. Does not show {limit}. "
        f"PS.2.1 The release has a file that is named like a checksum file: checksums.txt{TODAY}. "
        f"The 1 file on the release is not named like a signature{TODAY}. {found} "
        "Not visible from here: "
        "PW.5.1 No secure coding standard found under the English names evgraph knows, in the top folder, .github/ "
        "or docs/. Related: Style guide: docs/style-guide.md. Reason: not there."
    )


def test_a_setting_is_marked_as_of_today():
    text = flat(framework_report(range_routes([commit("a")]), only("private-reporting-enabled")))
    assert f"Private vulnerability reporting is switched off{TODAY}." in text


def test_missing_permissions_are_named_in_the_first_lines():
    routes = range_routes([commit("a")])
    add_release_files(routes, "a.zip")
    routes[f"/repos/o/r/attestations/sha256:{sha('a.zip')}"] = refused(BY_INTEGRATION)
    routes["/repos/o/r/environments"] = refused(BY_INTEGRATION)
    head, body = flat(framework_report(routes, only("attestation-listed-for-release-files"))).split("Who looked?")
    assert "Missing permissions: `actions: read`, `attestations: read`." in head
    assert f"GitHub did not show evgraph the attestations of the release files{TODAY}. Reason: not allowed" in body


def test_a_release_attestation_is_never_called_provenance():
    routes = range_routes([commit("a")])
    add_release_files(routes, "a.zip")
    add_attestations(routes, "a.zip", "release")
    text = flat(framework_report(routes, only("provenance-or-sbom-attestation-listed")))
    assert "but no provenance and no SBOM" in text and "Recorded by GitHub" not in text
    listed = flat(framework_report(routes, only("attestation-listed-for-release-files")))
    assert f"but only release attestations, which are not build provenance{TODAY}. Recorded by GitHub." in listed


def test_signatures_and_immutability_are_not_marked_as_of_today():
    routes = range_routes([commit("a")])
    routes["/repos/o/r/releases/latest"]["immutable"] = True
    text = flat(framework_report(routes, catalog(task("D.1", rule("code-signed-by-person"), rule("release-immutable")))))
    assert "D.1 The only commit has no signature that GitHub verified. GitHub marks the release as immutable" in text
    assert "The release can still be deleted. Recorded by GitHub." in text
    assert "as of today" not in text


SCAN = """on:
  push:
  schedule:
    - cron: "0 0 * * 0"
jobs:
  scan:
    steps:
      - uses: actions/checkout@v7
      - uses: github/codeql-action/analyze@v4
"""
SCAN_FILE = ".github/workflows/scan.yml"
SCAN_STEPS = ("Run actions/checkout@v7", "Run github/codeql-action/analyze@v4")


def scanned_routes(*, rule=None):
    """CodeQL ran on the release, in the job "scan", and later on a schedule. `rule` is one of the branch."""
    routes = range_routes([commit("a")])
    add_workflow(routes, SCAN_FILE, SCAN)
    add_run(routes, 1, SCAN_FILE, job(11, "scan", *SCAN_STEPS))
    add_scheduled_run(routes, 2, SCAN_FILE, SCAN, job(21, "scan", *SCAN_STEPS))
    add_checks(routes, "new", [check_run(11, "scan")])
    add_branch(routes, "main", rules=[] if rule is None else [{"type": rule[0], "parameters": rule[1]}])
    return routes


REQUIRES_CHECK = ("required_status_checks", {"required_status_checks": [{"context": "scan"}]})
REQUIRES_RESULTS = ("code_scanning", {"code_scanning_tools": [{"tool": "CodeQL"}]})
REQUIRED = "security-check-required-by-branch-rule"
REQUIRED_RAN = "required-security-check-ran-on-release"
OF_THAT_NAME = "Today, a rule on the branch main requires the check scan; on the released commit, a job of that name"


@pytest.mark.parametrize("branch_rule, rule_id, sentence", [
    (None, "security-tool-ran-on-release", "CodeQL ran and finished on the released commit."),
    (REQUIRES_CHECK, REQUIRED, f"{OF_THAT_NAME} ran CodeQL."),
    (REQUIRES_CHECK, REQUIRED_RAN,
     f"{OF_THAT_NAME} is set up to run CodeQL. CodeQL ran and finished on the released commit."),
    (REQUIRES_RESULTS, REQUIRED, f"A rule on the branch main requires results of CodeQL{TODAY}."),
    (REQUIRES_RESULTS, REQUIRED_RAN, "Today, a rule on the branch main requires results of CodeQL. "
     "CodeQL ran and finished on the released commit."),
])
def test_what_is_required_and_what_ran_each_say_their_own_time(branch_rule, rule_id, sentence):
    text = flat(framework_report(scanned_routes(rule=branch_rule), only(rule_id)))
    assert f"D.1 {sentence} Recorded by GitHub." in text


def test_a_scheduled_scan_is_marked_as_of_today():
    text = flat(framework_report(scanned_routes(), only("scheduled-security-scan-ran")))
    said = "A scheduled run of CodeQL that started on 2026-01-20 finished, on the branch main"
    assert f"D.1 {said}{TODAY}. Recorded by GitHub." in text


@pytest.mark.parametrize("use, after", [("counts", "Found only."), ("related", "Reason: not there.")])
def test_a_test_folder_is_found_only_or_related(use, after):
    content = catalog(task("D.1", rule("security-test-plan-found"), rule("test-folder-found", use)))
    text = flat(framework_report(with_files({"tests/test_a.py": "x"}), content))
    said = "The top folder has a folder named tests."
    assert f"{'Related: ' if use == 'related' else ''}{said} {after}" in text
