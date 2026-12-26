import re

import pytest
from evgraph_core import EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import (
    CodeAnalysisRanOnReleaseRule,
    DependencyScanRanOnReleaseRule,
    ScheduledSecurityScanRanRule,
    SecurityTestRanOnReleaseRule,
    SecurityToolRanOnReleaseRule,
)
from release_graphs import check, pull, release_graph

MET, NOT_MET, UNKNOWN = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE
NOT_THERE, NOT_SHOWN, DELETED = Reason.NOT_THERE, Reason.NOT_ALLOWED_TO_LOOK, Reason.MAY_BE_DELETED
CODE, DEPENDENCIES, TESTING = "code-analysis", "dependency-scanning", "security-testing"
KINDS = {
    "CodeQL": CODE, "Semgrep": CODE, "gosec": CODE, "Bandit": CODE,
    "govulncheck": DEPENDENCIES, "OSV-Scanner": DEPENDENCIES, "ClusterFuzzLite": TESTING,
}
FOLDER = ".github/workflows/"
DEFAULT_SETUP = "dynamic/github-code-scanning/codeql"
BEFORE, AFTER = "2026-01-09T00:00:00Z", "2026-01-11T00:00:00Z"  # the release was published on 2026-01-10
NONE = "Evgraph did not recognize a code analysis tool in the workflow runs of the released commit"
CUT = "but GitHub sent only part of the list of files or of workflow runs"
CANNOT_TELL = "; evgraph cannot tell whether the tool found a problem or something else went wrong"
CANNOT_TELL_MANY = CANNOT_TELL.replace("the tool", "the tools")

RULES = {
    CodeAnalysisRanOnReleaseRule: ("code-analysis-ran-on-release", "Code analysis ran on the released commit"),
    DependencyScanRanOnReleaseRule: ("dependency-scan-ran-on-release", "A dependency scan ran on the released commit"),
    SecurityTestRanOnReleaseRule: ("security-test-ran-on-release", "A security test ran on the released commit"),
    SecurityToolRanOnReleaseRule: ("security-tool-ran-on-release", "A security tool ran on the released commit"),
    ScheduledSecurityScanRanRule: ("scheduled-security-scan-ran", "A scheduled security scan ran"),
}


def ran(tool="CodeQL", result="finished", *, at=BEFORE, run_at="", job=1, run=1, file="scan.yml", branch="main"):
    """`at` is the start of the job, and also of the run unless `run_at` is given."""
    return {
        "tool": tool, "kind": KINDS[tool], "workflow": file if file.startswith("dynamic/") else FOLDER + file,
        "job": f"job {job}", "job_id": job, "run_id": run, "result": result, "event": "push", "branch": branch,
        "commit_sha": "head", "started_at": at, "run_started_at": at if run_at == "" else run_at,
        "scheduled": False, "as_of": "release",
    }


def named(tool="CodeQL", file="codeql.yml", listed=False, callable=False):
    return {"tool": tool, "kind": KINDS[tool], "workflow": FOLDER + file, "run_listed": listed, "callable": callable}


def on_commit(*runs, entries=(), checks=(), **lookup):
    found = {
        "result": "looked", "runs": 5, "named": list(entries), "unread_workflows": 0, "unread_runs": 0,
        "list_version": "2026-12-26", "older_than_90_days": False, **lookup,
    }
    return release_graph([pull()], lookups={"security-tools": found}, tool_runs=runs, release_checks=checks)


def schedule(tool="CodeQL", file="scan.yml", listed=True):
    return {"tool": tool, "kind": KINDS[tool], "workflow": FOLDER + file, "run_listed": listed}


def on_schedule(*runs, entries=(), result="looked"):
    runs = [{**run, "scheduled": True, "event": "schedule", "as_of": "scan"} for run in runs]
    found = {"result": result, "schedules": list(entries), "as_of": "scan"}
    return release_graph([pull()], lookups={"scheduled-tools": found}, scheduled=runs)


def only(rule, graph):
    findings = rule().evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def answer(found):
    return found.outcome, found.reason, found.statement


def checks(*names, conclusion="success"):
    return [check(name, conclusion, group=str(n)) for n, name in enumerate(names)]


ON_COMMIT = [
    # finished
    (on_commit(ran()), MET, None, "CodeQL ran and finished on the released commit"),
    (on_commit(ran(), ran(job=2)), MET, None, "CodeQL ran and finished on the released commit"),
    (on_commit(ran(), ran("Semgrep")), MET, None, "CodeQL and Semgrep ran and finished on the released commit"),
    (on_commit(*map(ran, ("CodeQL", "Semgrep", "gosec", "Bandit"))), MET, None,
     "CodeQL, Semgrep, gosec and 1 more ran and finished on the released commit"),
    (on_commit(ran(at=AFTER)), MET, None,
     "CodeQL ran and finished on the released commit, after the release was published"),
    (on_commit(ran(at=AFTER), ran("Semgrep")), MET, None,
     "CodeQL and Semgrep ran and finished on the released commit"),
    (on_commit(ran(at=AFTER), ran(job=2, at=None)), MET, None, "CodeQL ran and finished on the released commit"),
    (on_commit(ran(at=AFTER, run_at=BEFORE)), MET, None,
     "CodeQL ran and finished on the released commit, after the release was published"),
    (on_commit(ran(at="2026-01-10T00:00:00Z")), MET, None, "CodeQL ran and finished on the released commit"),
    (on_commit(ran(at=AFTER), ran("gosec", "running")), MET, None,
     "CodeQL ran and finished on the released commit, after the release was published"),
    (on_commit(ran(), ran("gosec", "failed", job=2)), MET, None,
     "CodeQL ran and finished on the released commit; a step that names gosec failed in a workflow for this commit"),
    (on_commit(ran(at=AFTER), ran("gosec", "failed"), ran("Bandit", "failed", file="b.yml")), MET, None,
     "CodeQL ran and finished on the released commit, after the release was published; "
     "steps that name gosec and Bandit failed in workflows for this commit"),
    (on_commit(ran(file=DEFAULT_SETUP)), MET, None, "CodeQL ran and finished on the released commit"),
    (on_commit(ran(), runs=None, result="incomplete", unread_runs=1), MET, None,
     "CodeQL ran and finished on the released commit"),
    # failed
    (on_commit(ran("gosec", "failed"), ran(result="running")), UNKNOWN, None,
     f"A step that names gosec failed in a workflow for the released commit{CANNOT_TELL}"),
    (on_commit(ran("gosec", "failed"), ran("Bandit", "failed")), UNKNOWN, None,
     f"Steps that name gosec and Bandit failed in a workflow for the released commit{CANNOT_TELL_MANY}"),
    (on_commit(ran("gosec", "failed"), ran("gosec", "failed", file="b.yml")), UNKNOWN, None,
     f"A step that names gosec failed in workflows for the released commit{CANNOT_TELL}"),
    (on_commit(ran(result="failed", file=DEFAULT_SETUP)), UNKNOWN, None,
     f"A job of CodeQL's default setup failed in a workflow for the released commit{CANNOT_TELL}"),
    (on_commit(ran("gosec", "failed"), ran(result="failed", file=DEFAULT_SETUP)), UNKNOWN, None,
     "A step that names gosec and a job of CodeQL's default setup failed in workflows for the released commit"
     + CANNOT_TELL_MANY),
    # running
    (on_commit(ran(result="running"), ran("gosec", "steps-deleted")), UNKNOWN, None,
     "The step or job of CodeQL had not finished in a workflow for the released commit"),
    (on_commit(ran(result="running"), ran("gosec", "running", file="b.yml")), UNKNOWN, None,
     "The steps or jobs of CodeQL and gosec had not finished in workflows for the released commit"),
    # steps-deleted
    (on_commit(ran(result="steps-deleted"), ran("gosec", "other-code")), UNKNOWN, DELETED,
     "A workflow for the released commit names CodeQL, but GitHub shows no steps of its job"),
    (on_commit(ran(result="steps-deleted"), ran(result="steps-deleted", job=2)), UNKNOWN, DELETED,
     "A workflow for the released commit names CodeQL, but GitHub shows no steps of its jobs"),
    (on_commit(ran(result="steps-deleted"), ran("gosec", "steps-deleted", job=2, file="b.yml")), UNKNOWN, DELETED,
     "Workflows for the released commit name CodeQL and gosec, but GitHub shows no steps of their jobs"),
    (on_commit(ran(result="steps-deleted"), ran("gosec", "steps-deleted")), UNKNOWN, DELETED,
     "A workflow for the released commit names CodeQL and gosec, but GitHub shows no steps of their job"),
    # other-code
    (on_commit(ran(result="other-code"), ran(result="other-code", file=DEFAULT_SETUP, job=2)), UNKNOWN, None,
     "A step that names CodeQL and a job of CodeQL's default setup finished in workflows for the released commit, "
     "but they may have checked other code"),
    (on_commit(ran(result="other-code"), ran("gosec", "unclear")), UNKNOWN, None,
     "A step that names CodeQL finished in a workflow for the released commit, but it may have checked other code"),
    (on_commit(ran(result="other-code"), ran("gosec", "other-code", file="b.yml")), UNKNOWN, None,
     "Steps that name CodeQL and gosec finished in workflows for the released commit, "
     "but they may have checked other code"),
    (on_commit(ran(result="other-code", file=DEFAULT_SETUP)), UNKNOWN, None,
     "A job of CodeQL's default setup finished in a workflow for the released commit, "
     "but it may have checked other code"),
    # unclear
    (on_commit(ran(result="unclear"), ran("gosec", "not-run")), UNKNOWN, None,
     "A workflow for the released commit names CodeQL, but evgraph could not tell whether the tool ran and finished"),
    (on_commit(ran(result="unclear"), ran("gosec", "unclear", file="b.yml")), UNKNOWN, None,
     "Workflows for the released commit name CodeQL and gosec, "
     "but evgraph could not tell whether the tools ran and finished"),
    # not-run
    (on_commit(ran(result="not-run"), result="incomplete", unread_runs=1), UNKNOWN, None,
     "The step or job of CodeQL was skipped or cancelled in a workflow for the released commit"),
    (on_commit(ran(result="not-run"), ran("gosec", "not-run", file="b.yml")), UNKNOWN, None,
     "The steps or jobs of CodeQL and gosec were skipped or cancelled in workflows for the released commit"),
    # runs not shown
    (on_commit(entries=[named(listed=None)], result="not-allowed", runs=None, older_than_90_days=True),
     UNKNOWN, NOT_SHOWN, "GitHub did not show evgraph the workflow runs of the released commit"),
    # no run listed, and old
    (on_commit(entries=[named()], runs=0, older_than_90_days=True, result="incomplete", unread_workflows=1),
     UNKNOWN, DELETED, "GitHub lists no workflow run for the released commit; it removes old ones after some time"),
    # incomplete
    (on_commit(entries=[named()], result="incomplete", unread_workflows=1), UNKNOWN, None,
     f"{NONE}, but it did not read 1 workflow file"),
    (on_commit(result="incomplete", unread_runs=1), UNKNOWN, None, f"{NONE}, but it did not read 1 workflow run"),
    (on_commit(result="incomplete", unread_workflows=2, unread_runs=3), UNKNOWN, None,
     f"{NONE}, but it did not read 2 workflow files and 3 workflow runs"),
    (on_commit(result="incomplete"), UNKNOWN, None, f"{NONE}, {CUT}"),
    (on_commit(entries=[named(listed=None)], result="incomplete", runs=1200, older_than_90_days=True), UNKNOWN, None,
     f"{NONE}, {CUT}"),
    # a file names a tool: a run listed, but no job that names the tool
    (on_commit(entries=[named(listed=True, callable=True), named("gosec", "b.yml")], older_than_90_days=True),
     UNKNOWN, None, "codeql.yml names CodeQL, and GitHub lists a run of it for the released commit, "
     "but evgraph did not recognize the tool in its jobs"),
    (on_commit(entries=[named(listed=True), named("gosec", "b.yml", True)]), UNKNOWN, None,
     "Workflow files name CodeQL (codeql.yml) and gosec (b.yml), and GitHub lists runs of these files for the "
     "released commit, but evgraph did not recognize the tools in their jobs"),
    # no run listed, and old
    (on_commit(entries=[named(), named("gosec", "b.yml", callable=True)], older_than_90_days=True), UNKNOWN, DELETED,
     "Workflow files name CodeQL (codeql.yml) and gosec (b.yml), and GitHub lists no run of these files for the "
     "released commit. GitHub removes old runs after some time"),
    (on_commit(entries=[named()], older_than_90_days=True), UNKNOWN, DELETED,
     "codeql.yml names CodeQL, and GitHub lists no run of it for the released commit. "
     "GitHub removes old runs after some time"),
    # no run listed, but other workflows can call the file
    (on_commit(entries=[named("gosec", "b.yml"), named(callable=True)]), UNKNOWN, None,
     "codeql.yml names CodeQL, and GitHub lists no run of it for the released commit. "
     "Other workflows can call this file, so evgraph could not tell whether the tool ran"),
    (on_commit(entries=[named(callable=True), named(file="b.yml", callable=True)]), UNKNOWN, None,
     "Workflow files name CodeQL (codeql.yml and b.yml), and GitHub lists no run of these files for the released "
     "commit. Other workflows can call these files, so evgraph could not tell whether the tool ran"),
    # no run listed
    (on_commit(entries=[named()], checks=checks("build")), NOT_MET, NOT_THERE,
     f"{NONE}. codeql.yml names CodeQL, but GitHub lists no run of it for this commit"),
    (on_commit(entries=[named(), named("gosec")]), NOT_MET, NOT_THERE,
     f"{NONE}. codeql.yml names CodeQL and gosec, but GitHub lists no run of it for this commit"),
    (on_commit(entries=[named(), named("gosec", "b.yml")], runs=0), NOT_MET, NOT_THERE,
     f"{NONE}. Workflow files name CodeQL (codeql.yml) and gosec (b.yml), "
     "but GitHub lists no run of these files for this commit"),
    # otherwise
    (on_commit(), NOT_MET, NOT_THERE, NONE),
    (on_commit(runs=0), NOT_MET, NOT_THERE, NONE),
    (on_commit(older_than_90_days=True), UNKNOWN, DELETED, f"{NONE}. GitHub removes old runs after some time"),
    (on_commit(older_than_90_days=True, checks=checks("build")), UNKNOWN, DELETED,
     f"{NONE}. 1 other check ran: build. GitHub removes old runs after some time"),
    (on_commit(checks=checks("build")), NOT_MET, NOT_THERE, f"{NONE}. 1 other check ran: build"),
    (on_commit(checks=checks("build", "lint", "test")), NOT_MET, NOT_THERE,
     f"{NONE}. 3 other checks ran: build, lint and test"),
    (on_commit(checks=checks("build", "lint", "test", "docs")), NOT_MET, NOT_THERE,
     f"{NONE}. 4 other checks ran, for example build, lint and test"),
    (on_commit(checks=checks("build", "build", "lint")), NOT_MET, NOT_THERE,
     f"{NONE}. 3 other checks ran, for example build and lint"),
    (on_commit(checks=[check("build"), {**check("build"), "id": 2}]), NOT_MET, NOT_THERE,
     f"{NONE}. 1 other check ran: build"),
    (on_commit(checks=[*checks("build"), *checks("a", conclusion="skipped"), *checks("b", conclusion="cancelled"),
                       *checks("c", conclusion=None), *checks("d", conclusion="action_required"),
                       *checks("e", conclusion="failure"), *checks("f", conclusion="neutral")]),
     NOT_MET, NOT_THERE, f"{NONE}. 3 other checks ran: build, e and f"),
    (on_commit(checks=checks("a", conclusion="timed_out")), NOT_MET, NOT_THERE, f"{NONE}. 1 other check ran: a"),
    (on_commit(checks=checks("a", conclusion="skipped")), NOT_MET, NOT_THERE, NONE),
]


@pytest.mark.parametrize("graph, outcome, reason, statement", ON_COMMIT)
def test_code_analysis_on_the_released_commit(graph, outcome, reason, statement):
    assert answer(only(CodeAnalysisRanOnReleaseRule, graph)) == (outcome, reason, statement)


SCHEDULED = [
    # finished or other-code
    (on_schedule(ran(at="2026-12-20T03:00:00Z", branch="trunk")), MET, None,
     "A scheduled run of CodeQL that started on 2026-12-20 finished, on the branch trunk"),
    (on_schedule(ran(branch=None)), MET, None, "A scheduled run of CodeQL that started on 2026-01-09 finished"),
    (on_schedule(ran(at=None)), MET, None, "A scheduled run of CodeQL finished, on the branch main"),
    (on_schedule(ran(result="other-code")), MET, None,
     "A scheduled run of CodeQL that started on 2026-01-09 finished, on the branch main; "
     "it may have checked other code"),
    (on_schedule(ran(), ran(at=AFTER, job=2), ran(result="other-code", at="2026-01-12T00:00:00Z", job=3)), MET, None,
     "A scheduled run of CodeQL that started on 2026-01-11 finished, on the branch main"),
    (on_schedule(ran(), ran("govulncheck", at=AFTER, run=2, branch=None), ran("gosec", "other-code", at=None)),
     MET, None, "Scheduled runs of CodeQL (started on 2026-01-09, branch main), govulncheck (started on 2026-01-11) "
     "and gosec (branch main, may have checked other code) finished"),
    (on_schedule(ran(at=None, branch=None), ran("gosec", at=None, branch=None, run=2)), MET, None,
     "Scheduled runs of CodeQL and gosec finished"),
    # the date is that of the run, also if the job started on the next day
    (on_schedule(ran(at="2026-01-10T00:01:00Z", run_at="2026-01-09T23:59:00Z")), MET, None,
     "A scheduled run of CodeQL that started on 2026-01-09 finished, on the branch main"),
    (on_schedule(ran(at="2026-01-10T00:01:00Z", run_at="2026-01-09T23:59:00Z"), ran("gosec", run=2, at=AFTER)),
     MET, None, "Scheduled runs of CodeQL (started on 2026-01-09, branch main) and gosec "
     "(started on 2026-01-11, branch main) finished"),
    (on_schedule(ran(at=None), ran(at=AFTER, run=2)), MET, None,
     "A scheduled run of CodeQL that started on 2026-01-11 finished, on the branch main"),
    # several tools in one run
    (on_schedule(ran(), ran("gosec", job=2, at="2026-01-10T00:01:00Z", run_at=BEFORE)), MET, None,
     "A scheduled run of CodeQL and gosec that started on 2026-01-09 finished, on the branch main"),
    (on_schedule(ran(at=None, branch=None), ran("gosec", at=None, branch=None)), MET, None,
     "A scheduled run of CodeQL and gosec finished"),
    (on_schedule(ran(), ran("gosec", "other-code")), MET, None,
     "A scheduled run of CodeQL and gosec that started on 2026-01-09 finished, on the branch main; "
     "gosec may have checked other code"),
    (on_schedule(ran(result="other-code"), ran("gosec", "other-code")), MET, None,
     "A scheduled run of CodeQL and gosec that started on 2026-01-09 finished, on the branch main; "
     "they may have checked other code"),
    (on_schedule(ran(), ran("gosec", "failed", run=2, at=AFTER)), MET, None,
     "A scheduled run of CodeQL that started on 2026-01-09 finished, on the branch main; "
     "a step that names gosec failed in a scheduled run that started on 2026-01-11"),
    (on_schedule(ran(), ran("gosec", "failed", run=2), ran("Bandit", "failed", run=3), result="incomplete"), MET, None,
     "A scheduled run of CodeQL that started on 2026-01-09 finished, on the branch main; "
     "steps that name gosec and Bandit failed in scheduled runs"),
    # the other results
    (on_schedule(ran("gosec", "failed")), UNKNOWN, None,
     f"A step that names gosec failed in a scheduled run that started on 2026-01-09{CANNOT_TELL}"),
    (on_schedule(ran("gosec", "failed"), ran("Bandit", "failed", run=2)), UNKNOWN, None,
     f"Steps that name gosec and Bandit failed in scheduled runs{CANNOT_TELL_MANY}"),
    (on_schedule(ran("gosec", "failed"), ran("Bandit", "failed")), UNKNOWN, None,
     f"Steps that name gosec and Bandit failed in a scheduled run that started on 2026-01-09{CANNOT_TELL_MANY}"),
    (on_schedule(ran("gosec", "failed", at="2026-01-10T00:01:00Z", run_at=BEFORE)), UNKNOWN, None,
     f"A step that names gosec failed in a scheduled run that started on 2026-01-09{CANNOT_TELL}"),
    (on_schedule(ran("gosec", "failed", at=None), ran("gosec", "failed", job=2)), UNKNOWN, None,
     f"A step that names gosec failed in a scheduled run that started on 2026-01-09{CANNOT_TELL}"),
    (on_schedule(ran(result="running", at=None)), UNKNOWN, None,
     "The step or job of CodeQL had not finished in a scheduled run"),
    (on_schedule(ran(result="steps-deleted")), UNKNOWN, DELETED,
     "The workflow of a scheduled run that started on 2026-01-09 names CodeQL, but GitHub shows no steps of its job"),
    (on_schedule(ran(result="unclear"), ran("gosec", "unclear", run=2)), UNKNOWN, None,
     "The workflows of scheduled runs name CodeQL and gosec, "
     "but evgraph could not tell whether the tools ran and finished"),
    (on_schedule(ran(result="not-run"), result="not-allowed"), UNKNOWN, None,
     "The step or job of CodeQL was skipped or cancelled in a scheduled run that started on 2026-01-09"),
    # refused
    (on_schedule(entries=[schedule(listed=None), schedule("gosec", listed=None), schedule(file="b.yml")],
                 result="not-allowed"),
     UNKNOWN, NOT_SHOWN, "GitHub did not show evgraph the scheduled runs of scan.yml"),
    (on_schedule(entries=[schedule(listed=None), schedule(file="b.yml", listed=None)], result="incomplete"),
     UNKNOWN, NOT_SHOWN, "GitHub did not show evgraph the scheduled runs of scan.yml and b.yml"),
    (on_schedule(entries=[schedule()], result="not-allowed"), UNKNOWN, NOT_SHOWN,
     "GitHub did not show evgraph all scheduled workflow runs and their jobs"),
    # incomplete
    (on_schedule(entries=[schedule(listed=False)], result="incomplete"), UNKNOWN, None,
     "Evgraph did not recognize a scheduled run of a known security tool, "
     "but it may not have seen all workflow files and scheduled runs"),
    # a run without a recognized tool
    (on_schedule(entries=[schedule(), schedule("gosec", "b.yml", False)]), UNKNOWN, None,
     "GitHub lists a scheduled run of scan.yml, but evgraph did not recognize a known security tool in it"),
    (on_schedule(entries=[schedule(), schedule("gosec"), schedule(file="b.yml")]), UNKNOWN, None,
     "GitHub lists scheduled runs of scan.yml and b.yml, but evgraph did not recognize a known security tool in them"),
    # no run
    (on_schedule(entries=[schedule(listed=False)]), NOT_MET, NOT_THERE,
     "scan.yml has a schedule and names CodeQL, but GitHub lists no completed scheduled run of it"),
    (on_schedule(entries=[schedule(listed=False), schedule("gosec", listed=False)]), NOT_MET, NOT_THERE,
     "scan.yml has a schedule and names CodeQL and gosec, but GitHub lists no completed scheduled run of it"),
    (on_schedule(entries=[schedule(listed=False), schedule("gosec", "b.yml", False)]), NOT_MET, NOT_THERE,
     "Workflow files with a schedule name CodeQL (scan.yml) and gosec (b.yml), "
     "but GitHub lists no completed scheduled run of these files"),
    # no schedule
    (on_schedule(), NOT_MET, NOT_THERE, "Evgraph did not recognize a scheduled run of a known security tool"),
]


@pytest.mark.parametrize("graph, outcome, reason, statement", SCHEDULED)
def test_scheduled_scans(graph, outcome, reason, statement):
    assert answer(only(ScheduledSecurityScanRanRule, graph)) == (outcome, reason, statement)


@pytest.mark.parametrize("rule, words, own", [
    (CodeAnalysisRanOnReleaseRule, "a code analysis tool", {"CodeQL"}),
    (DependencyScanRanOnReleaseRule, "a dependency scanner", {"govulncheck"}),
    (SecurityTestRanOnReleaseRule, "a fuzzing or dynamic testing tool", {"ClusterFuzzLite"}),
    (SecurityToolRanOnReleaseRule, "a security tool", {"CodeQL", "govulncheck", "ClusterFuzzLite"}),
])
def test_each_rule_counts_only_its_kinds(rule, words, own):
    assert only(rule, on_commit()).statement == NONE.replace("a code analysis tool", words)
    for tool in ("CodeQL", "govulncheck", "ClusterFuzzLite"):
        assert (only(rule, on_commit(ran(tool))).outcome is MET) == (tool in own)
        failed = only(rule, on_commit(ran(tool, "failed"))).statement
        assert failed.startswith(f"A step that names {tool} failed") == (tool in own)
        assert (f"names {tool}" in only(rule, on_commit(entries=[named(tool)])).statement) == (tool in own)


def test_a_finished_run_of_another_kind_is_no_code_analysis():
    graph = on_commit(ran("govulncheck"), entries=[named("govulncheck", listed=True)])
    assert answer(only(CodeAnalysisRanOnReleaseRule, graph)) == (NOT_MET, NOT_THERE, NONE)


def test_never_says_that_nothing_ran():
    cases = [(rule, graph) for rule in list(RULES)[:4] for graph, *_ in ON_COMMIT]
    cases += [(ScheduledSecurityScanRanRule, graph) for graph, *_ in SCHEDULED]
    for rule, graph in cases:
        statement = only(rule, graph).statement
        assert not re.search("no analysis|found nothing|clean|passed|satisfied|compliant|violation", statement)
        assert "dynamic/" not in statement and FOLDER not in statement


@pytest.mark.parametrize("rule", RULES)
def test_silent_without_the_lookup(rule):
    assert rule().evaluate(release_graph([pull()])) == []
    assert rule().evaluate(release_graph([pull()], lookups={"code-analysis": "did-not-look"})) == []


def cited(rule, graph):
    release, *others = only(rule, graph).cited_node_ids
    assert release == "release_v1.1.0"
    return others


def test_a_finding_cites_its_runs():
    lookup, scheduled = "lookup_security-tools", "lookup_scheduled-tools"
    rule = CodeAnalysisRanOnReleaseRule
    runs = [ran(), ran("gosec", "failed"), ran("Bandit", "not-run", job=2), ran("govulncheck", job=3)]
    assert cited(rule, on_commit(*runs)) == ["toolrun_1_1", "toolrun_1_2"]
    assert cited(rule, on_commit(*runs[1:])) == ["toolrun_1_1"]
    assert cited(rule, on_commit(ran(result="steps-deleted"))) == ["toolrun_1_1", lookup]
    assert cited(rule, on_commit()) == cited(rule, on_commit(entries=[named()])) == [lookup]
    assert cited(rule, on_commit(result="not-allowed", runs=None)) == [lookup]

    rule = ScheduledSecurityScanRanRule
    older = ran(at="2026-01-01T00:00:00Z", job=2)
    assert cited(rule, on_schedule(older, *runs[:2])) == ["scheduledtoolrun_1_1", "scheduledtoolrun_1_2"]
    assert cited(rule, on_schedule(ran(result="steps-deleted"))) == ["scheduledtoolrun_1_1", scheduled]
    assert cited(rule, on_schedule()) == [scheduled]


def test_runs_on_the_commit_and_scheduled_runs_are_kept_apart():
    assert only(CodeAnalysisRanOnReleaseRule, on_commit()).outcome is NOT_MET
    both = release_graph(
        [pull()],
        lookups={"scheduled-tools": {"result": "looked", "schedules": [], "as_of": "scan"}},
        tool_runs=[ran()],
    )
    assert only(ScheduledSecurityScanRanRule, both).outcome is NOT_MET


@pytest.mark.parametrize("rule, names", RULES.items())
def test_states_what_it_is(rule, names):
    assert (rule.id, rule.name) == names
    assert rule_strength(rule()) is EvidenceStrength.RECORDED_BY_PLATFORM
