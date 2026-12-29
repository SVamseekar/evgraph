import re
import sys
from importlib.metadata import entry_points
from itertools import permutations
from pathlib import Path

import pytest
from evgraph_core import EvidenceLevel, EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import (
    CodeAnalysisRanOnReleaseRule,
    CodeAnalysisRequiredByBranchRule,
    DependencyScanRanOnReleaseRule,
    RequiredSecurityCheckRanOnReleaseRule,
    ScheduledSecurityScanRanRule,
    SecurityCheckRequiredByBranchRule,
    SecurityTestRanOnReleaseRule,
    SecurityTestRequiredByBranchRule,
    SecurityToolNamedInWorkflowRule,
    SecurityToolRanOnReleaseRule,
    TestFolderFoundRule,
)
from release_graphs import MERGED, check, pull, release_graph

sys.path.append(str(Path(__file__).parents[2] / "evgraph" / "tests"))
import growth  # noqa: E402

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
        "default_setup_listed": False, "list_version": "2026-12-26", "older_than_90_days": False, **lookup,
    }
    return release_graph([pull()], lookups={"security-tools": found}, tool_runs=runs, release_checks=checks)


def schedule(tool="CodeQL", file="scan.yml", listed=True):
    return {"tool": tool, "kind": KINDS[tool], "workflow": FOLDER + file, "run_listed": listed}


def calls(tool="CodeQL", file="scan.yml", by="night.yml"):
    return {"tool": tool, "kind": KINDS[tool], "workflow": FOLDER + file, "called_by": FOLDER + by}


def on_schedule(*runs, entries=(), result="looked", called=(), on_commit=(), tools=()):
    """`tools` changes the lookup of the runs of the released commit."""
    runs = [{**run, "scheduled": True, "event": "schedule", "as_of": "scan"} for run in runs]
    found = {"result": result, "schedules": list(entries), "called": list(called), "as_of": "scan"}
    seen = {"result": "looked", "default_setup_listed": False, "older_than_90_days": False, **dict(tools)}
    lookups = {"scheduled-tools": found, "security-tools": seen}
    return release_graph([pull()], lookups=lookups, scheduled=runs, tool_runs=on_commit)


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
     "Today, evgraph did not recognize a scheduled run of a known security tool, "
     "but it may not have seen all workflow files and scheduled runs"),
    # a run without a recognized tool
    (on_schedule(entries=[schedule(), schedule("gosec", "b.yml", False)]), UNKNOWN, None,
     "GitHub lists a scheduled run of scan.yml, but evgraph did not recognize a known security tool in it"),
    (on_schedule(entries=[schedule(), schedule("gosec"), schedule(file="b.yml")]), UNKNOWN, None,
     "GitHub lists scheduled runs of scan.yml and b.yml, but evgraph did not recognize a known security tool in them"),
    # no run
    (on_schedule(entries=[schedule(listed=False)]), NOT_MET, NOT_THERE,
     "At the release, scan.yml has a schedule and names CodeQL; "
     "today GitHub lists no completed scheduled run of it"),
    (on_schedule(entries=[schedule(listed=False), schedule("gosec", listed=False)]), NOT_MET, NOT_THERE,
     "At the release, scan.yml has a schedule and names CodeQL and gosec; "
     "today GitHub lists no completed scheduled run of it"),
    (on_schedule(entries=[schedule(listed=False), schedule("gosec", "b.yml", False)]), NOT_MET, NOT_THERE,
     "At the release, workflow files with a schedule name CodeQL (scan.yml) and gosec (b.yml); "
     "today GitHub lists no completed scheduled run of these files"),
    # a scheduled file that calls one with a tool
    (on_schedule(called=[calls(), calls("gosec")]), UNKNOWN, None,
     "At the release, night.yml has a schedule and can start scan.yml, which names CodeQL and gosec; "
     "evgraph did not look at the scheduled runs of night.yml"),
    (on_schedule(entries=[schedule(listed=False)], called=[calls(file="a.yml"), calls(file="a.yml", by="week.yml")]),
     UNKNOWN, None, "At the release, night.yml and week.yml have a schedule and can start a.yml, which names CodeQL; "
     "evgraph did not look at the scheduled runs of night.yml and week.yml"),
    (on_schedule(called=[calls(), calls("gosec", "b.yml", "week.yml")]), UNKNOWN, None,
     "At the release, night.yml and week.yml have a schedule and can start workflow files that name CodeQL (scan.yml) "
     "and gosec (b.yml); evgraph did not look at the scheduled runs of night.yml and week.yml"),
    # the default setup of CodeQL
    *((on_schedule(entries=entries, on_commit=setup, tools={"default_setup_listed": True}), UNKNOWN, None,
       "GitHub lists a run of CodeQL's default setup for the released commit. It does not mark scheduled runs of this "
       "setup, so evgraph could not tell whether there are any")
      for entries in ([], [schedule(listed=False)])
      for setup in ([ran(file=DEFAULT_SETUP)], [ran(result="not-run", file=DEFAULT_SETUP)], [])),
    # evgraph cannot know whether it ran
    *((on_schedule(entries=entries, tools=tools), UNKNOWN, reason,
       f"{seen}. {why}, so evgraph could not tell whether CodeQL's default setup ran, which can have a schedule too")
      for entries, seen in (
          ([], "Evgraph did not recognize a known security tool in a workflow file at the release that has a schedule"),
          ([schedule(listed=False)], "At the release, scan.yml has a schedule and names CodeQL; "
           "today GitHub lists no completed scheduled run of it"))
      for tools, reason, why in (
          ({"result": "not-allowed", "default_setup_listed": None}, NOT_SHOWN,
           "GitHub did not show evgraph the workflow runs of the released commit"),
          ({"result": "not-allowed", "default_setup_listed": None, "older_than_90_days": True}, NOT_SHOWN,
           "GitHub did not show evgraph the workflow runs of the released commit"),
          ({"result": "incomplete", "default_setup_listed": None}, None,
           "GitHub lists only part of the workflow runs of the released commit"),
          ({"older_than_90_days": True}, DELETED, "GitHub removes old runs after some time"))),
    # what else was not read says nothing about it
    (on_schedule(tools={"result": "incomplete", "unread_runs": 1}), NOT_MET, NOT_THERE,
     "Evgraph did not recognize a known security tool in a workflow file at the release that has a schedule"),
    (on_schedule(on_commit=[ran()]), NOT_MET, NOT_THERE,
     "Evgraph did not recognize a known security tool in a workflow file at the release that has a schedule"),
    # no schedule
    (on_schedule(), NOT_MET, NOT_THERE,
     "Evgraph did not recognize a known security tool in a workflow file at the release that has a schedule"),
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
    assert cited(rule, on_schedule()) == [lookup]
    # A report calls everything of today that cites the scheduled lookup. These sentences give their own times.
    for own in ({"entries": [schedule(listed=False)]}, {"called": [calls()]}, {"result": "incomplete"}):
        assert cited(rule, on_schedule(**own)) == [lookup]
    in_setup = [ran(file=DEFAULT_SETUP), ran(job=2)]
    assert cited(rule, on_schedule(on_commit=in_setup, tools={"default_setup_listed": True})) == ["toolrun_1_1"]
    for tools in ({"default_setup_listed": True}, {"default_setup_listed": None}, {"older_than_90_days": True}):
        assert cited(rule, on_schedule(tools=tools)) == [lookup]


@pytest.mark.parametrize("names, scanning, statement", [
    ([""], [], "A rule on the branch main requires a check without a readable name; "
     "evgraph could not tell which tool it runs"),
    (["", "lint"], [], "The branch main requires 2 checks, for example lint; "
     "evgraph could not tell that one of them runs a security tool"),
    (["", " "], [], "The branch main requires 2 checks; evgraph could not tell that one of them runs a security tool"),
    ([], [""], "A rule on the branch main requires results of a tool without a readable name; "
     "evgraph does not know what that name stands for"),
])
def test_names_that_are_empty_after_cleaning(names, scanning, statement):
    runs = [job("", "gosec")] if "" in names else []
    graph = required(*names, runs=runs, scanning=scanning)
    assert answer(only(SecurityCheckRequiredByBranchRule, graph)) == (UNKNOWN, None, statement)


def test_runs_on_the_commit_and_scheduled_runs_are_kept_apart():
    assert only(CodeAnalysisRanOnReleaseRule, on_commit()).outcome is NOT_MET
    assert only(ScheduledSecurityScanRanRule, on_schedule(on_commit=[ran()])).outcome is NOT_MET


@pytest.mark.parametrize("rule, names", RULES.items())
def test_states_what_it_is(rule, names):
    assert (rule.id, rule.name) == names
    assert rule_strength(rule()) is EvidenceStrength.RECORDED_BY_PLATFORM


# --- required by the rules of the branch ---

SECURITY, ANALYSIS, TEST, REQUIRED_RAN = (
    SecurityCheckRequiredByBranchRule,
    CodeAnalysisRequiredByBranchRule,
    SecurityTestRequiredByBranchRule,
    RequiredSecurityCheckRanOnReleaseRule,
)
RULE = "A rule on the branch main requires"
BRANCH = "The branch main requires"
NOTHING = "No rule on the branch main requires a status check or results of code scanning"
NOT_ALL = "Branch main: GitHub did not show evgraph all rules, so it could not tell whether"
WHICH_TOOL = "evgraph could not tell which tool it runs"
TODAY = "Today, a rule on the branch main requires"
TODAY_BRANCH = "Today, the branch main requires"
THERE = "; on the released commit, a job of that name"
TODAY_CODEQL = f"{TODAY} results of CodeQL. "
UNREADABLE = f"{RULE} checks, workflows or results of code scanning, but evgraph could not tell which"
MORE = ". Something else is required today too, and evgraph could not tell whether it is a security check"
NO_CODEQL = "Evgraph did not recognize CodeQL in the workflow runs of the released commit"
UNKNOWN_NAME = "evgraph does not know what that name stands for"


def job(name, tool="CodeQL", result="finished", *, number=1, **more):
    """The recorded tool of a job with this name."""
    return {**ran(tool, result, job=number, **more), "job": name}


def check_of(name, number, conclusion="success", at=BEFORE, **more):
    """The check with the id of a job."""
    return {**check(name, conclusion, at, **more), "id": number}


def required(*names, runs=(), checks=None, scanning=(), result="looked", entries=(), other_jobs=(), **lookup):
    """Without `checks`, each job has its own check, as GitHub records it."""
    if checks is None:
        checks = [check_of(name, number) for name, number in dict.fromkeys((r["job"], r["job_id"]) for r in runs)]
    tools = {
        "result": "looked", "runs": 5, "named": list(entries), "unread_workflows": 0, "unread_runs": 0,
        "default_setup_listed": False, "list_version": "2026-12-26", "older_than_90_days": False, **lookup,
    }
    rules = {
        "result": result, "branch": "main", "checks": list(names), "code_scanning_tools": list(scanning),
        "other_jobs": list(other_jobs), "as_of": "scan",
    }
    lookups = {"required-checks": rules, "security-tools": tools}
    return release_graph([pull()], lookups=lookups, tool_runs=runs, release_checks=checks)


def jobs_of(tools):
    """One finished job for each name, with its tool."""
    return [job(name, tool, number=number) for number, (name, tool) in enumerate(tools.items(), start=1)]


REQUIRED = [
    # a check that runs a tool
    (SECURITY, required("Analyze", runs=[job("Analyze")]), MET, None, f"{TODAY} the check Analyze{THERE} ran CodeQL"),
    (SECURITY, required("lint", "Analyze", runs=[job("Analyze")]), MET, None,
     f"{TODAY} the check Analyze{THERE} ran CodeQL"),
    (SECURITY, required("a (go)", "a (js)", runs=[job("a (go)"), job("a (js)", number=2)]), MET, None,
     f"{TODAY_BRANCH} the checks a (go) and a (js); on the released commit, jobs of these names ran CodeQL"),
    (SECURITY, required("scan", runs=[job("scan"), job("scan", "gosec")]), MET, None,
     f"{TODAY} the check scan{THERE} ran CodeQL and gosec"),
    (SECURITY, required("scan", runs=[job("scan"), job("scan", "gosec", number=2)]), MET, None,
     f"{TODAY} the check scan; on the released commit, jobs of that name ran CodeQL and gosec"),
    (SECURITY, required("a", "b", runs=jobs_of({"a": "CodeQL", "b": "gosec"})), MET, None,
     f"{TODAY_BRANCH} the checks a and b; on the released commit, a job named a ran CodeQL, "
     "and a job named b ran gosec"),
    (SECURITY, required("a", "b", "c", runs=jobs_of({"a": "CodeQL", "b": "gosec", "c": "gosec"})), MET, None,
     f"{TODAY_BRANCH} the checks a, b and c; on the released commit, a job named a ran CodeQL, "
     "and jobs named b and c ran gosec"),
    (SECURITY, required(*"abcdef", runs=jobs_of(
        {"a": "CodeQL", "b": "Semgrep", "c": "gosec", "d": "Bandit", "e": "Bandit", "f": "Bandit"})), MET, None,
     f"{TODAY_BRANCH} the checks a, b, c and 3 more; on the released commit, a job named a ran CodeQL, a job "
     "named b ran Semgrep, a job named c ran gosec, and 3 more checks have jobs that name known tools"),
    (SECURITY, required(*"abcd", runs=jobs_of({"a": "CodeQL", "b": "Semgrep", "c": "gosec", "d": "Bandit"})), MET, None,
     f"{TODAY_BRANCH} the checks a, b, c and 1 more; on the released commit, a job named a ran CodeQL, a job "
     "named b ran Semgrep, a job named c ran gosec, and 1 more check has a job that names a known tool"),
    # no finished run shows that it ran the tool, only that the job names it
    *((SECURITY, required("scan", runs=[job("scan", "gosec", result)]), MET, None,
       f"{TODAY} the check scan{THERE} is set up to run gosec") for result in ("failed", "running", "not-run")),
    (SECURITY, required("scan", runs=[job("scan", "gosec", "failed"), job("scan", number=2)]), MET, None,
     f"{TODAY} the check scan; on the released commit, jobs of that name are set up to run gosec and CodeQL"),
    (SECURITY, required("a", "b", runs=[job("a", "gosec", "failed"), job("b", "gosec", number=2)]), MET, None,
     f"{TODAY_BRANCH} the checks a and b; on the released commit, a job named a is set up to run gosec, "
     "and a job named b ran gosec"),
    (SECURITY, required("scan", runs=[job("scan", "gosec", "failed"), job("scan", "gosec", number=2)]), MET, None,
     f"{TODAY} the check scan; on the released commit, jobs of that name are set up to run gosec"),
    # another job of the same name, with a tool of another kind or without an identified one
    *((rule, required("scan", runs=[job("scan"), job("scan", "govulncheck", number=2)]), outcome, reason, statement)
      for rule, outcome, reason, statement in (
          (SECURITY, MET, None,
           f"{TODAY} the check scan; on the released commit, jobs of that name ran CodeQL and govulncheck"),
          (ANALYSIS, MET, None, f"{TODAY} the check scan{THERE} ran CodeQL"),
          (TEST, NOT_MET, NOT_THERE, f"{TODAY} the check scan; on the released commit, jobs of that name ran CodeQL "
           "and govulncheck, but no known fuzzing or dynamic testing tool"))),
    *((SECURITY, required("scan", runs=[job("scan"), job("scan", "gosec", result, number=2)]), MET, None,
       f"{TODAY} the check scan{THERE} ran CodeQL") for result in ("other-code", "steps-deleted")),
    # results of code scanning
    (SECURITY, required(scanning=["CodeQL"]), MET, None, f"{RULE} results of CodeQL"),
    (SECURITY, required("lint", scanning=["CodeQL", "Trivy"], result="not-allowed"), MET, None,
     f"{RULE} results of CodeQL"),
    (SECURITY, required(scanning=["CodeQL"], result="unclear"), MET, None, f"{RULE} results of CodeQL"),
    (SECURITY, required("a", runs=[job("a", "gosec")], scanning=["CodeQL"]), MET, None,
     f"{TODAY_BRANCH} the check a and results of CodeQL{THERE} ran gosec"),
    (SECURITY, required("a", "b", runs=jobs_of({"a": "gosec", "b": "gosec"}), scanning=["CodeQL"]), MET, None,
     f"{TODAY_BRANCH} the checks a and b, and results of CodeQL; on the released commit, "
     "jobs of these names ran gosec"),
    # GitHub or the adapter names something twice
    (SECURITY, required("a", "a", runs=[job("a")]), MET, None, f"{TODAY} the check a{THERE} ran CodeQL"),
    (SECURITY, required("a", "a"), UNKNOWN, None, f"{RULE} a check named a; {WHICH_TOOL}"),
    (SECURITY, required(scanning=["CodeQL", "CodeQL"]), MET, None, f"{RULE} results of CodeQL"),
    (SECURITY, required(scanning=["Trivy", "Trivy"]), UNKNOWN, None, f"{RULE} results of Trivy; {UNKNOWN_NAME}"),
    # another job in the workflow files can have the name too
    (SECURITY, required("build", runs=[job("build", "gosec")], other_jobs=["build"]), UNKNOWN, None,
     f"{RULE} a check named build; {WHICH_TOOL}"),
    (SECURITY, required("build", "scan", runs=jobs_of({"build": "gosec", "scan": "CodeQL"}), other_jobs=["build"]),
     MET, None, f"{TODAY} the check scan{THERE} ran CodeQL"),
    # not identified
    (SECURITY, required("check"), UNKNOWN, None, f"{RULE} a check named check; {WHICH_TOOL}"),
    *((SECURITY, required("Analyze", runs=[job("Analyze", result=result)]), UNKNOWN, None,
       f"{RULE} a check named Analyze; {WHICH_TOOL}") for result in ("other-code", "unclear", "steps-deleted")),
    (SECURITY, required("build (macos-latest)", "lint", "test", runs=[job("Analyze")]), UNKNOWN, None,
     f"{BRANCH} 3 checks, for example build (macos-latest); "
     "evgraph could not tell that one of them runs a security tool"),
    (SECURITY, required(scanning=["Trivy"]), UNKNOWN, None, f"{RULE} results of Trivy; {UNKNOWN_NAME}"),
    (SECURITY, required("check", scanning=["Trivy", "codeql"], result="unclear"), UNKNOWN, None,
     f"{RULE} a check named check; {WHICH_TOOL}. {BRANCH} results of Trivy and codeql; "
     f"evgraph does not know what these names stand for. {UNREADABLE}"),
    # a rule whose content evgraph could not read
    (SECURITY, required(result="unclear"), UNKNOWN, None, UNREADABLE),
    (ANALYSIS, required("a", runs=[job("a", "govulncheck")], result="unclear"), UNKNOWN, None, UNREADABLE),
    (SECURITY, required("a", runs=[job("a")], result="unclear"), MET, None, f"{TODAY} the check a{THERE} ran CodeQL"),
    # nothing required, or not all rules shown
    (SECURITY, required(runs=[job("Analyze")]), NOT_MET, NOT_THERE, NOTHING),
    (SECURITY, required(result="not-allowed"), UNKNOWN, NOT_SHOWN, f"{NOT_ALL} a security check is required"),
    (SECURITY, required("check", result="not-allowed"), UNKNOWN, NOT_SHOWN, f"{NOT_ALL} a security check is required"),
    # of one kind
    (ANALYSIS, required("a", "b", runs=[job("a"), job("a", "govulncheck"), job("b", "govulncheck", number=2)]), MET,
     None, f"{TODAY} the check a{THERE} ran CodeQL"),
    (ANALYSIS, required(scanning=["CodeQL"]), MET, None, f"{RULE} results of CodeQL"),
    (TEST, required("fuzz", runs=[job("fuzz", "ClusterFuzzLite")]), MET, None,
     f"{TODAY} the check fuzz{THERE} ran ClusterFuzzLite"),
    (ANALYSIS, required("scan", runs=[job("scan", "govulncheck")]), NOT_MET, NOT_THERE,
     f"{TODAY} the check scan{THERE} ran govulncheck, but no known code analysis tool"),
    (ANALYSIS, required("a", "b", runs=[job("a", "govulncheck"), job("b", "OSV-Scanner", "failed", number=2)]),
     NOT_MET, NOT_THERE, f"{TODAY_BRANCH} the checks a and b; on the released commit, a job named a ran govulncheck, "
     "and a job named b is set up to run OSV-Scanner, but no known code analysis tool"),
    (TEST, required("a", runs=[job("a", "gosec")], scanning=["CodeQL"]), NOT_MET, NOT_THERE,
     f"{TODAY_BRANCH} the check a and results of CodeQL{THERE} ran gosec, "
     "but no known fuzzing or dynamic testing tool"),
    (TEST, required(scanning=["CodeQL"]), NOT_MET, NOT_THERE,
     f"{RULE} results of CodeQL, but no known fuzzing or dynamic testing tool"),
    (ANALYSIS, required("scan", runs=[job("scan", "govulncheck")], result="not-allowed"), UNKNOWN, NOT_SHOWN,
     f"{NOT_ALL} code analysis is required"),
    (TEST, required(result="not-allowed"), UNKNOWN, NOT_SHOWN, f"{NOT_ALL} a security test is required"),
    (ANALYSIS, required("check"), UNKNOWN, None,
     f"{RULE} a check named check; evgraph could not tell whether it runs a code analysis tool"),
    (ANALYSIS, required("scan", runs=[job("scan", "govulncheck"), job("scan", "gosec", "unclear")]), UNKNOWN, None,
     f"{RULE} a check named scan; evgraph could not tell whether it runs a code analysis tool"),
    (ANALYSIS, required("a", "lint", runs=[job("a", "govulncheck")]), UNKNOWN, None,
     f"{BRANCH} 2 checks, for example lint; evgraph could not tell that one of them runs a code analysis tool"),
    (TEST, required("a", runs=[job("a", "gosec")], scanning=["ZAP"]), UNKNOWN, None,
     f"{RULE} results of ZAP; {UNKNOWN_NAME}"),
    (ANALYSIS, required(), NOT_MET, NOT_THERE, NOTHING),
    # a required check on the released commit
    (REQUIRED_RAN, required("Analyze", runs=[job("Analyze")]), MET, None,
     f"{TODAY} the check Analyze{THERE} is set up to run CodeQL. CodeQL ran and finished on the released commit"),
    (REQUIRED_RAN, required("scan", runs=[job("scan"), job("scan", "gosec")]), MET, None,
     f"{TODAY} the check scan{THERE} is set up to run CodeQL and gosec. "
     "CodeQL and gosec ran and finished on the released commit"),
    (REQUIRED_RAN, required("a", "b", runs=[job("a", at=AFTER), job("b", "gosec", "failed", number=2)]), MET, None,
     f"{TODAY_BRANCH} the checks a and b; on the released commit, a job named a is set up to run CodeQL, "
     "and a job named b is set up to run gosec. "
     "CodeQL ran and finished on the released commit, after the release was published; "
     "a step that names gosec failed in a workflow for this commit"),
    (REQUIRED_RAN, required(runs=[job("any")], scanning=["CodeQL"]), MET, None,
     TODAY_CODEQL + "CodeQL ran and finished on the released commit"),
    (REQUIRED_RAN, required("Analyze", runs=[job("Analyze")], result="not-allowed"), MET, None,
     f"{TODAY} the check Analyze{THERE} is set up to run CodeQL. CodeQL ran and finished on the released commit"),
    # another run of the same tool, and another tool, do not count
    (REQUIRED_RAN, required("a", runs=[job("a", result="failed"), job("b", number=2)]), UNKNOWN, None,
     f"{TODAY} the check a{THERE} is set up to run CodeQL. "
     f"A step that names CodeQL failed in a workflow for the released commit{CANNOT_TELL}"),
    (REQUIRED_RAN, required("a", runs=[job("a", "gosec", "not-run"), job("b", number=2)]), UNKNOWN, None,
     f"{TODAY} the check a{THERE} is set up to run gosec. "
     "The step or job of gosec was skipped or cancelled in a workflow for the released commit"),
    (REQUIRED_RAN, required("a", runs=[job("a", "gosec", "running")]), UNKNOWN, None,
     f"{TODAY} the check a{THERE} is set up to run gosec. "
     "The step or job of gosec had not finished in a workflow for the released commit"),
    # results of CodeQL, without a run of it
    (REQUIRED_RAN, required(runs=[job("a", "gosec")], scanning=["CodeQL"]), NOT_MET, NOT_THERE,
     f"{TODAY_CODEQL}{NO_CODEQL}. 1 other check ran: a"),
    (REQUIRED_RAN, required(scanning=["CodeQL"], entries=[named("gosec", "b.yml", True), named()]), NOT_MET, NOT_THERE,
     f"{TODAY_CODEQL}{NO_CODEQL}. codeql.yml names CodeQL, but GitHub lists no run of it for this commit"),
    (REQUIRED_RAN, required(runs=[job("a", result="steps-deleted")], scanning=["CodeQL"]), UNKNOWN, DELETED,
     TODAY_CODEQL + "A workflow for the released commit names CodeQL, but GitHub shows no steps of its job"),
    # the same, but something else can be a security check that ran
    (REQUIRED_RAN, required("lint", scanning=["CodeQL"]), UNKNOWN, None, TODAY_CODEQL + NO_CODEQL + MORE),
    (REQUIRED_RAN, required(scanning=["CodeQL", "Trivy"]), UNKNOWN, None, TODAY_CODEQL + NO_CODEQL + MORE),
    (REQUIRED_RAN, required(scanning=["CodeQL"], result="unclear"), UNKNOWN, None, TODAY_CODEQL + NO_CODEQL + MORE),
    (REQUIRED_RAN, required("a", runs=[job("a", "gosec")], scanning=["CodeQL"], other_jobs=["a"]), UNKNOWN, None,
     f"{TODAY_CODEQL}{NO_CODEQL}. 1 other check ran: a{MORE}"),
    (REQUIRED_RAN, required("lint", scanning=["CodeQL"], result="not-allowed"), UNKNOWN, NOT_SHOWN,
     f"{TODAY_CODEQL}{NO_CODEQL}. GitHub did not show evgraph all rules of the branch"),
    # no required tool
    (REQUIRED_RAN, required("check", runs=[job("Analyze")]), UNKNOWN, None,
     f"{RULE} a check named check; {WHICH_TOOL}"),
    (REQUIRED_RAN, required("a", "b"), UNKNOWN, None,
     f"{BRANCH} 2 checks, for example a; evgraph could not tell that one of them runs a security tool"),
    (REQUIRED_RAN, required(runs=[job("Analyze")]), NOT_MET, NOT_THERE,
     f"{NOTHING}, so there are no results to look for"),
    (REQUIRED_RAN, required(result="unclear"), UNKNOWN, None, UNREADABLE),
    (REQUIRED_RAN, required(result="not-allowed"), UNKNOWN, NOT_SHOWN, f"{NOT_ALL} a security check is required"),
]


@pytest.mark.parametrize("rule, graph, outcome, reason, statement", REQUIRED)
def test_required_by_the_branch(rule, graph, outcome, reason, statement):
    assert answer(only(rule, graph)) == (outcome, reason, statement)


def is_identified(graph):
    outcomes = {only(rule, graph).outcome for rule in (SECURITY, REQUIRED_RAN)}
    assert len(outcomes) == 1
    return outcomes == {MET}


def test_a_job_name_alone_is_no_tool():
    graph = required("CodeQL", checks=[check_of("CodeQL", 1)])
    assert answer(only(SECURITY, graph)) == (UNKNOWN, None, f"{RULE} a check named CodeQL; {WHICH_TOOL}")


def test_two_jobs_of_one_name_are_not_identified():
    scan = job("scan", "gosec", number=5)
    own = check_of("scan", 5, group="7")
    assert is_identified(required("scan", runs=[scan], checks=[own]))
    others = [
        check_of("scan", 9, group="8"),  # of another workflow, with the same times
        check_of("scan", 9, group="7"),  # of the same one: a newer check is no copy
        check_of("scan", 3, group="7", started=MERGED),
        check_of("scan", 9, conclusion=None, at=None, group="7"),
        check_of("scan", 9, group="status"),
        # finished before: a job before a rerun, or a second one. The record is the same.
        check_of("scan", 3, group="7", at=MERGED),
    ]
    for other in others:
        for order in ([own, other], [other, own]):
            graph = required("scan", runs=[scan], checks=order)
            assert answer(only(SECURITY, graph)) == (UNKNOWN, None, f"{RULE} a check named scan; {WHICH_TOOL}")
            assert not is_identified(graph)
    assert is_identified(required("scan", runs=[scan], checks=[own, check_of("lint", 9, group="8")]))


def test_a_second_job_that_names_the_tool_does_not_hide_the_first():
    for result, expected in {"other-code": True, "steps-deleted": True, "unclear": False}.items():
        runs = [job("scan", number=5), job("scan", result=result, number=6)]
        assert is_identified(required("scan", runs=runs)) is expected
        assert is_identified(required("scan", runs=[{**runs[0], "job_id": 7}, runs[1]])) is expected


def test_a_copy_of_the_job_from_before_a_rerun_is_the_same_job():
    scan, own = job("scan", number=5), check_of("scan", 5)
    assert is_identified(required("scan", runs=[scan], checks=[check_of("scan", 3), own]))
    # A second job of that name is still seen beside the copy.
    second = check_of("scan", 4, at=MERGED)
    assert not is_identified(required("scan", runs=[scan], checks=[check_of("scan", 3), second, own]))
    # Two jobs that were skipped have the same times too.
    skipped = [check_of("scan", number, "skipped") for number in (3, 5)]
    assert not is_identified(required("scan", runs=[job("scan", result="not-run", number=5)], checks=skipped))
    # So can two jobs that have not finished.
    unfinished = [check_of("scan", number, None, None) for number in (3, 5)]
    graph = required("scan", runs=[job("scan", result="running", number=5)], checks=unfinished)
    assert only(SECURITY, graph).outcome is UNKNOWN


def test_the_order_of_the_checks_makes_no_difference():
    runs = [job("scan", number=5), job("scan", number=9)]
    copies = [check_of("scan", number) for number in (5, 7, 9)]
    for order in permutations(copies):
        assert is_identified(required("scan", runs=runs, checks=order))


def test_many_jobs_of_one_name_are_judged_fast():
    sizes = (2_000, 8_000)
    graphs = {
        size: required("scan", *map(str, range(size)), runs=[job("scan", number=n + 1) for n in range(size)])
        for size in sizes
    }

    def judge(size):
        assert only(SECURITY, graphs[size]).outcome is MET

    growth.read_fast(judge, sizes[1])


def test_rules_that_are_not_all_shown_still_show_a_tool():
    graph = required("Analyze", runs=[job("Analyze")], result="not-allowed")
    assert answer(only(SECURITY, graph)) == (MET, None, f"{TODAY} the check Analyze{THERE} ran CodeQL")


def test_a_finding_about_required_checks_cites_what_it_rests_on():
    rules, tools = "lookup_required-checks", "lookup_security-tools"
    graph = required("a", "b", runs=[job("a", "govulncheck"), job("b", number=2)])
    # The report marks a finding that cites the rules as one of today, which is wrong for a run at the release.
    assert cited(SECURITY, graph) == ["toolrun_1_1", "toolrun_2_1"]
    assert cited(ANALYSIS, graph) == ["toolrun_2_1"]
    assert cited(REQUIRED_RAN, graph) == ["toolrun_1_1", "toolrun_2_1"]
    assert cited(ANALYSIS, required("a", runs=[job("a", "govulncheck")])) == ["toolrun_1_1"]
    assert cited(SECURITY, required(scanning=["CodeQL"])) == cited(TEST, required(scanning=["CodeQL"])) == [rules]
    assert cited(REQUIRED_RAN, required(scanning=["CodeQL"])) == [tools]
    for rule in (SECURITY, ANALYSIS, TEST, REQUIRED_RAN):
        assert cited(rule, required()) == cited(rule, required("check")) == [rules]


# --- in the files of the release ---

NONE_NAMED = "Evgraph did not recognize a known security tool in the workflow files at the release"
NOT_LOOKED = Reason.DID_NOT_LOOK
PART = "GitHub sent only part of the list of files"


def in_files(*entries, listing="looked", places=(), folders=(), not_followed=(), **lookup):
    tools = {
        "result": "looked", "runs": 5, "named": list(entries), "unread_workflows": 0, "unread_runs": 0,
        "default_setup_listed": False, "list_version": "2026-12-26", "older_than_90_days": False, **lookup,
    }
    files = {"result": listing, "unread_places": list(places), "test_folders": list(folders),
             "test_folders_not_followed": list(not_followed)}
    return release_graph([pull()], lookups={"security-tools": tools, "files": files})


@pytest.mark.parametrize("graph, outcome, reason, statement", [
    (in_files(named()), MET, None, "The workflow file codeql.yml names CodeQL"),
    (in_files(named(), named("gosec")), MET, None, "The workflow file codeql.yml names CodeQL and gosec"),
    (in_files(named(), named("gosec", "b.yml")), MET, None,
     "Workflow files name CodeQL (codeql.yml) and gosec (b.yml)"),
    (in_files(named(listed=None), result="not-allowed", runs=None, unread_workflows=1, listing="incomplete"), MET, None,
     "The workflow file codeql.yml names CodeQL"),
    (in_files(), NOT_MET, NOT_THERE, NONE_NAMED),
    (in_files(places=["docs"]), NOT_MET, NOT_THERE, NONE_NAMED),
    # refused or unread runs do not matter here
    (in_files(result="not-allowed", runs=None), NOT_MET, NOT_THERE, NONE_NAMED),
    (in_files(result="incomplete", unread_runs=2), NOT_MET, NOT_THERE, NONE_NAMED),
    (in_files(result="not-allowed", runs=None, unread_workflows=2), UNKNOWN, NOT_LOOKED,
     f"{NONE_NAMED}, but it did not read 2 workflow files"),
    (in_files(result="incomplete", unread_workflows=1), UNKNOWN, NOT_LOOKED,
     f"{NONE_NAMED}, but it did not read 1 workflow file"),
    (in_files(result="not-allowed", runs=None, listing="incomplete"), UNKNOWN, NOT_LOOKED, f"{NONE_NAMED}, but {PART}"),
    *((in_files(places=["docs", place]), UNKNOWN, NOT_LOOKED,
       f"{NONE_NAMED}, but {place} is a link or submodule that evgraph did not follow")
      for place in (".github", ".GitHub")),
])
def test_a_tool_named_in_a_workflow_file(graph, outcome, reason, statement):
    assert answer(only(SecurityToolNamedInWorkflowRule, graph)) == (outcome, reason, statement)


@pytest.mark.parametrize("graph, outcome, reason, statement", [
    (in_files(folders=["tests"]), MET, None, "The top folder has a folder named tests"),
    (in_files(folders=["spec", "test"], listing="incomplete"), MET, None,
     "The top folder has folders named spec and test"),
    (in_files(), NOT_MET, NOT_THERE, "No test folder that evgraph knows by its name in the top folder"),
    (in_files(folders=["test"], not_followed=["tests"]), MET, None, "The top folder has a folder named test"),
    (in_files(not_followed=["tests"]), UNKNOWN, NOT_LOOKED,
     "Test folder: could not tell, because tests is a link or submodule that evgraph did not follow"),
    (in_files(not_followed=["spec", "tests"]), UNKNOWN, NOT_LOOKED,
     "Test folder: could not tell, because spec and tests are links or submodules that evgraph did not follow"),
    (in_files(listing="incomplete"), UNKNOWN, NOT_LOOKED, f"Test folder: could not tell, because {PART}"),
])
def test_a_test_folder(graph, outcome, reason, statement):
    assert answer(only(TestFolderFoundRule, graph)) == (outcome, reason, statement)


def test_the_name_of_a_folder_is_only_a_hint():
    assert only(TestFolderFoundRule, in_files(folders=["tests"])).level is EvidenceLevel.HEURISTIC
    assert only(SecurityToolNamedInWorkflowRule, in_files(named())).level is not EvidenceLevel.HEURISTIC


def test_a_finding_about_files_cites_the_lookups():
    tools, files = "lookup_security-tools", "lookup_files"
    assert cited(SecurityToolNamedInWorkflowRule, in_files(named())) == [tools]
    assert cited(SecurityToolNamedInWorkflowRule, in_files()) == [tools, files]
    assert cited(TestFolderFoundRule, in_files()) == [files]


NEW_RULES = {
    SECURITY: ("security-check-required-by-branch-rule", "The branch requires a security check"),
    ANALYSIS: ("code-analysis-required-by-branch-rule", "The branch requires code analysis"),
    TEST: ("security-test-required-by-branch-rule", "The branch requires a security test"),
    REQUIRED_RAN: ("required-security-check-ran-on-release", "A required security check ran on the released commit"),
    SecurityToolNamedInWorkflowRule: ("security-tool-named-in-workflow", "A workflow file names a security tool"),
    TestFolderFoundRule: ("test-folder-found", "Test folder found"),
}
FROM_FILES = {SecurityToolNamedInWorkflowRule, TestFolderFoundRule}


@pytest.mark.parametrize("rule, names", NEW_RULES.items())
def test_the_rules_about_settings_and_files_state_what_they_are(rule, names):
    assert (rule.id, rule.name) == names
    expected = EvidenceStrength.FOUND_ONLY if rule in FROM_FILES else EvidenceStrength.RECORDED_BY_PLATFORM
    assert rule_strength(rule()) is expected
    assert rule().evaluate(release_graph([pull()])) == []


def test_rules_that_need_two_lookups_are_silent_without_the_second():
    only_rules = {"result": "looked", "branch": "main", "checks": [], "code_scanning_tools": []}
    assert REQUIRED_RAN().evaluate(release_graph([pull()], lookups={"required-checks": only_rules})) == []
    assert SecurityToolNamedInWorkflowRule().evaluate(on_commit(entries=[named()])) == []
    only_schedules = {"result": "looked", "schedules": [], "called": [], "as_of": "scan"}
    graph = release_graph([pull()], lookups={"scheduled-tools": only_schedules})
    assert ScheduledSecurityScanRanRule().evaluate(graph) == []


def test_entry_points_lead_to_the_rules():
    points = {point.name: point for point in entry_points(group="evgraph.rules")}
    for rule, (rule_id, _) in {**RULES, **NEW_RULES}.items():
        assert points[rule_id.replace("-", "_")].load() is rule
