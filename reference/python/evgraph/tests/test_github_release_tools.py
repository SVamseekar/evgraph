"""Which known security tools ran on the released commit, as GitHub recorded it."""

import importlib
import json
from datetime import datetime, timedelta, timezone

import pytest
from growth import read_fast

from evgraph import scan_release
from evgraph.adapters._github_client import GitHubError
from evgraph.adapters._security_tools import LIST_VERSION
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource
from evgraph.packs import read_pack
from evgraph_core import AdapterError, graph_to_dict
from evgraph_rules import ScheduledSecurityScanRanRule
from github_fakes import (
    BY_INTEGRATION,
    FakeClient,
    add_branch,
    add_files,
    add_run,
    add_scheduled_run,
    add_workflow,
    commit,
    job,
    not_found,
    range_routes,
    refused,
    scheduled_runs,
    sha,
    tree_entry,
)
from pack_files import catalog, raw, rule, task

FILE = ".github/workflows/scan.yml"
CODEQL = """on: push
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: github/codeql-action/analyze@v4
"""
CHECKOUT, ANALYZE = STEPS = ("Run actions/checkout@v7", "Run github/codeql-action/analyze@v4")
OSV = """on: push
jobs:
  osv:
    uses: google/osv-scanner-action/.github/workflows/osv-scanner-reusable.yml@v2
"""
DEFAULT_SETUP = "dynamic/github-code-scanning/codeql"
RUNS = "/repos/o/r/actions/runs"


def scanned(change=lambda routes: None, extended=True):
    routes = range_routes([commit("a")])
    change(routes)
    client = FakeClient(routes)
    return GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", extended=extended)), client


def tool_runs(graph):
    return [node.attributes for node in graph.nodes if node.type == "ToolRun"]


def results(graph):
    return [(run["tool"], run["result"]) for run in tool_runs(graph)]


def lookup(graph):
    return graph.node("lookup_security-tools").attributes


def workflow(text, *jobs, **run):
    """A change that adds one file and one run of it."""

    def change(routes):
        add_workflow(routes, FILE, text)
        add_run(routes, 1, FILE, *jobs, **run)

    return change


def named(**changed):
    entry = {"tool": "CodeQL", "kind": "code-analysis", "workflow": FILE, "run_listed": True, "callable": False}
    return {**entry, **changed}


def test_a_known_tool_that_ran():
    graph, _ = scanned(workflow(CODEQL, job(11, "scan", *STEPS)))
    [node] = [node for node in graph.nodes if node.type == "ToolRun"]
    assert node.id == "toolrun_11_1"
    assert node.source["url"] == "https://github.com/o/r/actions/runs/1/job/11"
    assert node.attributes == {
        "tool": "CodeQL",
        "kind": "code-analysis",
        "workflow": FILE,
        "job": "scan",
        "job_id": 11,
        "run_id": 1,
        "result": "finished",
        "event": "push",
        "branch": "main",
        "commit_sha": sha("new"),
        "run_started_at": "2026-01-09T00:00:00Z",
        "started_at": "2026-01-09T00:01:00Z",
        "scheduled": False,
        "as_of": "release",
    }
    assert [(e.source_id, e.target_id) for e in graph.edges if e.type == "HAS_TOOL_RUN"] == [
        ("release_v1.1.0", "toolrun_11_1")]


def test_the_lookup():
    graph, _ = scanned(workflow(CODEQL, job(11, "scan", *STEPS)))
    found = dict(lookup(graph))
    assert isinstance(found.pop("older_than_90_days"), bool)
    assert found == {
        "place": "security-tools",
        "result": "looked",
        "runs": 1,
        "named": [named()],
        "unread_workflows": 0,
        "unread_runs": 0,
        "default_setup_listed": False,
        "list_version": LIST_VERSION,
    }


@pytest.mark.parametrize("days, old", [(89, False), (91, True)])
def test_the_age_of_the_release(days, old):
    published = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")

    def change(routes):
        routes["/repos/o/r/releases/latest"]["published_at"] = published

    assert lookup(scanned(change)[0])["older_than_90_days"] is old


def test_without_a_framework_nothing_is_asked_or_recorded():
    graph, client = scanned(workflow(CODEQL, job(11, "scan", *STEPS)), extended=False)
    assert not tool_runs(graph)
    assert not [node for node in graph.nodes if node.id == "lookup_security-tools"]
    assert not [route for route in client.requests if "/actions/" in route or "/git/trees/" in route]


def test_only_runs_of_workflows_with_a_tool_are_read():
    def change(routes):
        workflow(CODEQL, job(11, "scan", *STEPS))(routes)
        add_workflow(routes, ".github/workflows/ci.yml", "on: push\njobs:\n  test:\n    steps:\n      - run: make\n")
        add_run(routes, 2, ".github/workflows/ci.yml", job(12, "test", "Run make"))

    graph, client = scanned(change)
    assert f"{RUNS}/1/jobs" in client.requests
    assert f"{RUNS}/2/jobs" not in client.requests
    assert lookup(graph)["runs"] == 2


@pytest.mark.parametrize("path", [FILE, ".github/workflows/a@b.yaml"])
@pytest.mark.parametrize("branch", ["", "@refs/heads/main", "@refs/heads/x.yml@y"])
def test_the_path_of_a_run_can_name_a_branch(path, branch):
    def change(routes):
        add_workflow(routes, path, CODEQL)
        add_run(routes, 1, f"{path}{branch}", job(11, "scan", *STEPS))

    assert results(scanned(change)[0]) == [("CodeQL", "finished")]


def test_a_waiting_job_can_come_without_steps():
    recorded = {**job(11, "scan", conclusion=None), "started_at": None}
    del recorded["steps"]
    [found] = tool_runs(scanned(workflow(CODEQL, recorded))[0])
    assert (found["result"], found["started_at"]) == ("running", None)


@pytest.mark.parametrize("recorded, event, result", [
    (job(11, "scan", CHECKOUT, (ANALYZE, "failure"), conclusion="failure"), "push", "failed"),
    (job(11, "scan", CHECKOUT, (ANALYZE, "timed_out"), conclusion="failure"), "push", "failed"),
    (job(11, "scan", CHECKOUT, (ANALYZE, "failure"), conclusion="failure"), "pull_request", "failed"),
    # the job failed in another step
    (job(11, "scan", *STEPS, conclusion="failure"), "push", "finished"),
    (job(11, "scan", (CHECKOUT, "failure"), (ANALYZE, "skipped"), conclusion="failure"), "push", "not-run"),
    (job(11, "scan", CHECKOUT, (ANALYZE, "cancelled"), conclusion="failure"), "push", "not-run"),
    (job(11, "scan", conclusion="skipped"), "push", "not-run"),
    (job(11, "scan", conclusion="cancelled"), "push", "not-run"),
    # the step tells more than the job, which can be cancelled later
    (job(11, "scan", *STEPS, conclusion="cancelled"), "push", "finished"),
    (job(11, "scan", CHECKOUT, (ANALYZE, "failure"), conclusion="cancelled"), "push", "failed"),
    (job(11, "scan", CHECKOUT, (ANALYZE, None), conclusion="cancelled"), "push", "not-run"),
    (job(11, "scan", CHECKOUT, (ANALYZE, "skipped"), conclusion="cancelled"), "push", "not-run"),
    (job(11, "scan", "Other step", conclusion="cancelled"), "push", "not-run"),
    # the job ended, but GitHub does not say how the step did
    *((job(11, "scan", CHECKOUT, (ANALYZE, None), conclusion=ended), "push", "unclear")
      for ended in ("success", "failure", "timed_out")),
    (job(11, "scan", conclusion=None), "push", "running"),
    (job(11, "scan", CHECKOUT, conclusion=None), "push", "running"),
    (job(11, "scan", CHECKOUT, (ANALYZE, None), conclusion=None), "push", "running"),
    (job(11, "scan", *STEPS, conclusion=None), "push", "finished"),
    (job(11, "scan", *STEPS), "pull_request", "other-code"),
    (job(11, "scan", *STEPS), "workflow_run", "other-code"),
    (job(11, "scan"), "push", "steps-deleted"),
    (job(11, "scan", conclusion="failure"), "push", "steps-deleted"),
    (job(11, "scan", "Other step"), "push", "unclear"),
    (job(11, "scan", "Other step"), "pull_request", "unclear"),
    (job(11, "scan", *STEPS, *STEPS), "push", "unclear"),
    (job(11, "scan", CHECKOUT, (ANALYZE, "neutral")), "push", "unclear"),
])
def test_results(recorded, event, result):
    graph, _ = scanned(workflow(CODEQL, recorded, event=event))
    assert results(graph) == [("CodeQL", result)]


@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch", "release", "merge_group", "create"])
def test_events_that_run_on_the_commit_itself(event):
    assert results(scanned(workflow(CODEQL, job(11, "scan", *STEPS), event=event))[0]) == [("CodeQL", "finished")]


MAY_FAIL = CODEQL + "        continue-on-error: true\n"


@pytest.mark.parametrize("text, event, result", [
    (MAY_FAIL, "push", "unclear"),
    (MAY_FAIL, "pull_request", "unclear"),
    (MAY_FAIL.replace("checkout@v7\n", "checkout@v7\n        with:\n          ref: next\n"), "schedule", "unclear"),
    (CODEQL.replace("checkout@v7\n", "checkout@v7\n        with:\n          ref: next\n"), "push", "other-code"),
])
def test_a_use_that_proves_less(text, event, result):
    assert results(scanned(workflow(text, job(11, "scan", *STEPS), event=event))[0]) == [("CodeQL", result)]


def test_a_job_that_is_not_the_one_with_the_tool():
    text = CODEQL + "  test:\n    runs-on: ubuntu-latest\n    steps:\n      - run: make\n"
    graph, _ = scanned(workflow(text, job(12, "test", "Run make")))
    assert tool_runs(graph) == []
    assert lookup(graph)["named"] == [named()]


def test_a_run_without_jobs():
    graph, _ = scanned(workflow(CODEQL))
    assert tool_runs(graph) == []
    assert (lookup(graph)["result"], lookup(graph)["named"]) == ("looked", [named()])


def test_a_workflow_without_a_run():
    graph, _ = scanned(lambda routes: add_workflow(routes, FILE, CODEQL))
    assert tool_runs(graph) == []
    assert lookup(graph)["named"] == [named(run_listed=False)]


@pytest.mark.parametrize("trigger", ["workflow_call", "[push, workflow_call]", "{workflow_call: {inputs: {}}}"])
def test_a_workflow_that_others_can_call(trigger):
    text = CODEQL.replace("on: push", f"on: {trigger}")
    graph, _ = scanned(lambda routes: add_workflow(routes, FILE, text))
    assert lookup(graph)["named"] == [named(run_listed=False, callable=True)]


TWO_JOBS = """on: push
jobs:
  one:
    name: ${{ matrix.name }}
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - run: gosec ./...
      - run: govulncheck ./...
      - run: gosec ./cmd
  two:
    runs-on: ubuntu-latest
    steps:
      - run: make
"""


def test_steps_that_do_not_match_name_every_tool_once():
    graph, _ = scanned(workflow(TWO_JOBS, job(11, "x", "Other step")))
    assert results(graph) == [("gosec", "unclear"), ("govulncheck", "unclear")]


def test_the_steps_tell_which_job_it_is():
    # By its name alone, "two" can also be the job "one". Its steps settle it, whatever its conclusion.
    graph, _ = scanned(workflow(TWO_JOBS, job(11, "two", "Run make", conclusion="cancelled")))
    assert tool_runs(graph) == []


def test_one_node_for_each_step_and_tool():
    steps = (CHECKOUT, "Run gosec ./...", ("Run govulncheck ./...", "failure"), ("Run gosec ./cmd", "skipped"))
    graph, _ = scanned(workflow(TWO_JOBS, job(11, "x", *steps), job(12, "y", *steps)))
    expected = [("gosec", "finished"), ("govulncheck", "failed"), ("gosec", "not-run")]
    assert results(graph) == expected * 2
    ids = [node.id for node in graph.nodes if node.type == "ToolRun"]
    assert ids == [f"toolrun_{number}_{n}" for number in (11, 12) for n in (1, 2, 3)]


@pytest.mark.parametrize("script, expected", [
    ("gosec ./a && gosec ./b", [("gosec", "finished")]),
    ("semgrep ci && semgrep scan", [("Semgrep", "finished")]),  # only the second one is clear
    ("semgrep scan && semgrep ci", [("Semgrep", "finished")]),
    ("trivy image x && trivy fs .", [("Trivy", "finished")]),  # only the second one is for the code
    ("trivy fs . && trivy image x", [("Trivy", "finished")]),
    ("trivy image x && trivy image y", [("Trivy", "other-code")]),
    ("gosec ./a && govulncheck ./...", [("gosec", "finished"), ("govulncheck", "finished")]),
])
def test_a_tool_twice_in_one_step(script, expected):
    text = CODEQL.replace("uses: github/codeql-action/analyze@v4", f"run: {script}")
    assert results(scanned(workflow(text, job(11, "scan", CHECKOUT, f"Run {script}")))[0]) == expected


@pytest.mark.parametrize("conclusion, result", [
    ("success", "finished"), ("skipped", "other-code"), ("failure", "finished"), (None, "finished")])
def test_a_checkout_that_was_skipped_brings_no_code(conclusion, result):
    recorded = job(11, "scan", (CHECKOUT, conclusion), ANALYZE)
    assert results(scanned(workflow(CODEQL, recorded))[0]) == [("CodeQL", result)]


def test_one_of_two_checkouts_was_skipped():
    second = "      - uses: actions/checkout@v7\n        if: failure()\n"
    text = CODEQL + second + "      - run: gosec ./...\n"
    for first, codeql, gosec in (
        ("success", "finished", "finished"), ("skipped", "other-code", "other-code")):
        recorded = job(11, "scan", (CHECKOUT, first), ANALYZE, (CHECKOUT, "skipped"), "Run gosec ./...")
        assert results(scanned(workflow(text, recorded))[0]) == [("CodeQL", codeql), ("gosec", gosec)]
    recorded = job(11, "scan", (CHECKOUT, "skipped"), ANALYZE, CHECKOUT, "Run gosec ./...")
    assert results(scanned(workflow(text, recorded))[0]) == [("CodeQL", "other-code"), ("gosec", "finished")]


def test_an_action_that_fetches_the_code_needs_no_checkout():
    text = CODEQL.replace("github/codeql-action/analyze@v4", "PyCQA/bandit-action@v1")
    recorded = job(11, "scan", (CHECKOUT, "skipped"), "Run PyCQA/bandit-action@v1")
    assert results(scanned(workflow(text, recorded))[0]) == [("Bandit", "finished")]


def test_a_job_without_the_code():
    text = CODEQL.replace("      - uses: actions/checkout@v7\n", "")
    graph, _ = scanned(workflow(text, job(11, "scan", ANALYZE)))
    assert results(graph) == [("CodeQL", "other-code")]


SCANNED = ("Run scanner", "success")
CONTROL = "Check that the scan completed"


@pytest.mark.parametrize("recorded, event, result", [
    (job(11, "osv / osv-scan", SCANNED, (CONTROL, "skipped")), "push", "finished"),
    (job(11, "osv / osv-scan", SCANNED, (CONTROL, "skipped")), "pull_request", "other-code"),
    (job(11, "osv / osv-scan", SCANNED, (CONTROL, "failure"), conclusion="failure"), "push", "failed"),
    (job(11, "osv / osv-scan", SCANNED), "push", "unclear"),
    (job(11, "osv / osv-scan", "Run scanner on new code"), "merge_group", "unclear"),
    (job(11, "osv / osv-scan", "Checkout", conclusion=None), "push", "running"),
    (job(11, "osv / osv-scan"), "push", "steps-deleted"),
    (job(11, "osv / osv-scan", ("Run scanner", None), conclusion="cancelled"), "push", "not-run"),
    (job(11, "osv / osv-scan", ("Run scanner", None), conclusion="failure"), "push", "unclear"),
    (job(11, "osv / osv-scan", ("Run scanner", None), conclusion=None), "push", "running"),
    (job(11, "osv", conclusion="skipped"), "push", "not-run"),  # GitHub does not name the called job then
])
def test_osv_scanner_as_a_reusable_workflow(recorded, event, result):
    graph, _ = scanned(workflow(OSV, recorded, event=event))
    assert results(graph) == [("OSV-Scanner", result)]
    assert lookup(graph)["named"] == [named(tool="OSV-Scanner", kind="dependency-scanning")]


def test_one_of_two_callers_that_hides_failures():
    """The record can be that of each of them, so the one that proves less counts."""
    call = OSV.partition("  osv:\n")[2]
    text = OSV.replace("  osv:\n", "  one:\n    name: ${{ matrix.a }}\n")
    recorded = job(11, "x / osv-scan", SCANNED, (CONTROL, "skipped"))
    for hides, result in (("", "finished"), ("    continue-on-error: true\n", "unclear")):
        two = f"  two:\n    name: ${{{{ matrix.b }}}}\n{hides}{call}"
        assert results(scanned(workflow(text + two, recorded))[0]) == [("OSV-Scanner", result)]


def test_osv_scanner_with_other_code():
    text = OSV + "    with:\n      ref: next\n"
    graph, _ = scanned(workflow(text, job(11, "osv / osv-scan", SCANNED, (CONTROL, "skipped"))))
    assert results(graph) == [("OSV-Scanner", "other-code")]


@pytest.mark.parametrize("answer, permission", [
    (not_found(), {}),
    (refused("Upgrade to GitHub Pro"), {}),
    (refused(BY_INTEGRATION), {"missing_permission": "actions: read"}),
])
def test_refused_runs_do_not_stop_the_report(answer, permission):
    def change(routes):
        add_workflow(routes, FILE, CODEQL)
        routes[RUNS] = answer

    found = dict(lookup(scanned(change)[0]))
    del found["older_than_90_days"]
    assert found == {
        "place": "security-tools",
        "result": "not-allowed",
        "runs": None,
        "named": [named(run_listed=None)],
        "unread_workflows": 0,
        "unread_runs": 0,
        "default_setup_listed": None,
        "list_version": LIST_VERSION,
        **permission,
    }


@pytest.mark.parametrize("answer", [not_found(), refused("no"), refused(BY_INTEGRATION)])
def test_refused_jobs_of_one_run_count_as_an_unread_run(answer):
    def change(routes):
        workflow(CODEQL, job(11, "scan", *STEPS))(routes)
        add_run(routes, 2, FILE, job(12, "scan", *STEPS))
        routes[f"{RUNS}/2/jobs"] = answer

    graph, _ = scanned(change)
    assert (lookup(graph)["result"], lookup(graph)["unread_runs"]) == ("incomplete", 1)
    assert [run["run_id"] for run in tool_runs(graph)] == [1]


@pytest.mark.parametrize("answer", [
    GitHubError("answered 502", status=502), GitHubError("slow down", status=429),
    GitHubError("could not reach GitHub"),
    {"total_count": 1, "jobs": [{"odd": 1}]}, {"odd": 1}, [],
])
def test_a_failure_of_the_jobs_read_stops_the_report(answer):
    def change(routes):
        workflow(CODEQL)(routes)
        routes[f"{RUNS}/1/jobs"] = answer

    with pytest.raises(AdapterError):
        scanned(change)


def test_jobs_are_read_in_small_pages():
    _, client = scanned(workflow(CODEQL, job(11, "scan", *STEPS)))
    assert client.params[f"{RUNS}/1/jobs"] == {"per_page": 30}


def test_eleven_runs_of_one_workflow():
    def change(routes):
        add_workflow(routes, FILE, CODEQL)
        for number in range(1, 12):
            at = f"2026-01-{number:02}T00:00:00Z"
            add_run(routes, number, FILE, job(100 + number, "scan", *STEPS), at=at)

    graph, client = scanned(change)
    assert (lookup(graph)["unread_runs"], lookup(graph)["result"]) == (1, "incomplete")
    assert {route for route in client.requests if route.endswith("/jobs")} == {
        f"{RUNS}/{number}/jobs" for number in range(2, 12)}


def test_scheduled_runs_are_read_after_the_others():
    def change(routes):
        add_workflow(routes, FILE, CODEQL)
        add_run(routes, 1, FILE, job(101, "scan", *STEPS), at="2026-01-01T00:00:00Z")
        for number in range(2, 13):
            at = f"2026-02-{number:02}T00:00:00Z"
            add_run(routes, number, FILE, job(100 + number, "scan", *STEPS), event="schedule", at=at)

    graph, client = scanned(change)
    asked = {route for route in client.requests if route.endswith("/jobs")}
    assert asked == {f"{RUNS}/{number}/jobs" for number in (1, *range(4, 13))}
    assert lookup(graph)["unread_runs"] == 2


@pytest.mark.parametrize("text", ["codeql: [", "codeql: 1", "# codeql\n" + "x" * 400_000])
def test_a_workflow_that_cannot_be_read(text):
    graph, client = scanned(workflow(text, job(11, "scan", *STEPS)))
    assert (lookup(graph)["unread_workflows"], lookup(graph)["result"]) == (1, "incomplete")
    assert lookup(graph)["named"] == []
    assert f"{RUNS}/1/jobs" not in client.requests


def test_a_workflow_with_jobs_without_an_id_is_not_read():
    empty = "  '':\n    steps: []\n"
    text = CODEQL.replace("  scan:\n", f"{empty}  ~:\n")
    graph, _ = scanned(workflow(text, job(11, "", *STEPS)))
    assert tool_runs(graph) == []
    assert (lookup(graph)["named"], lookup(graph)["unread_workflows"]) == ([], 1)


@pytest.mark.parametrize("answer", [
    {"text": CODEQL, "isTruncated": True}, {"text": None, "isTruncated": False}])
def test_a_workflow_that_did_not_come_whole(answer):
    def change(routes):
        add_workflow(routes, FILE, CODEQL)
        [blob] = [route for route in routes if route.startswith("object:") and "text" in routes[route]]
        routes[blob] = answer

    assert lookup(scanned(change)[0])["unread_workflows"] == 1


def test_a_workflow_too_large_to_ask_for():
    def change(routes):
        add_files(routes, {}, extra=[tree_entry(FILE, size=512_001)])

    assert lookup(scanned(change)[0])["unread_workflows"] == 1


def test_a_broken_workflow_that_names_no_tool_is_not_counted():
    found = lookup(scanned(lambda routes: add_workflow(routes, FILE, "jobs: ["))[0])
    assert (found["unread_workflows"], found["result"]) == (0, "looked")


def test_a_cut_list_of_files_is_incomplete():
    assert lookup(scanned(lambda routes: add_files(routes, {}, truncated=True))[0])["result"] == "incomplete"


def test_only_files_directly_in_the_folder_are_workflows():
    others = [
        "scan.yml", ".github/scan.yml", ".github/workflows/old/scan.yml", ".github/workflows/scan.yml.txt",
        "sub/.github/workflows/scan.yml",
    ]

    def change(routes):
        add_files(routes, {}, links={".github/workflows/link.yml": "../scan.yml"})
        for path in others:
            add_workflow(routes, path, CODEQL)
        add_workflow(routes, ".github/workflows/scan.yaml", CODEQL)

    found = lookup(scanned(change)[0])
    assert [entry["workflow"] for entry in found["named"]] == [".github/workflows/scan.yaml"]
    assert found["unread_workflows"] == 0


def test_the_files_of_one_repository_are_read_up_to_a_limit():
    padding = "# " + "x" * 299_000 + "\n"

    def change(routes):
        for number in range(5):
            add_workflow(routes, f".github/workflows/{number}.yml", padding + CODEQL)

    found = lookup(scanned(change)[0])
    assert (len(found["named"]), found["unread_workflows"], found["result"]) == (3, 2, "incomplete")


def test_a_text_used_often_counts_every_time():
    script = "gosec ./... " + "x" * 9_000
    steps = "".join("      - run: *long\n" for _ in range(45))
    text = f"on: push\njobs:\n  scan:\n    runs-on: ubuntu-latest\n    steps:\n      - run: &long {script}\n{steps}"

    def change(routes):
        for number in range(5):
            add_workflow(routes, f".github/workflows/{number}.yml", text)

    found = lookup(scanned(change)[0])
    assert (len(found["named"]), found["unread_workflows"]) == (2, 3)


def test_a_file_over_the_limit_of_one_file_takes_no_room():
    def change(routes):
        for number in range(3):
            add_workflow(routes, f".github/workflows/{number}.yml", "# codeql\n" + "x" * 499_950)
        add_workflow(routes, FILE, CODEQL)

    found = lookup(scanned(change)[0])
    assert (found["named"], found["unread_workflows"]) == ([named(run_listed=False)], 3)


@pytest.mark.parametrize("conclusion, result", [
    ("success", "finished"), ("failure", "failed"), ("timed_out", "failed"), ("cancelled", "not-run"),
    ("skipped", "not-run"), (None, "running"), ("neutral", "unclear"),
])
def test_default_setup_has_no_file(conclusion, result):
    def change(routes):
        add_run(routes, 1, DEFAULT_SETUP, job(11, "Analyze (python)", conclusion=conclusion), event="dynamic")

    graph, _ = scanned(change)
    [found] = tool_runs(graph)
    assert (found["tool"], found["kind"], found["result"], found["workflow"], found["job"]) == (
        "CodeQL", "code-analysis", result, DEFAULT_SETUP, "Analyze (python)")
    assert lookup(graph)["named"] == []


@pytest.mark.parametrize("branch, conclusion, result", [
    ("refs/pull/7/head", "success", "other-code"),
    ("refs/pull/7/merge", "success", "other-code"),
    ("refs/pull/7/head", "failure", "failed"),
    ("refs/heads/main", "success", "finished"),
    (None, "success", "finished"),
])
def test_default_setup_for_a_pull_request(branch, conclusion, result):
    recorded = job(11, "Analyze (python)", conclusion=conclusion)
    graph, _ = scanned(lambda routes: add_run(routes, 1, DEFAULT_SETUP, recorded, event="dynamic", branch=branch))
    assert results(graph) == [("CodeQL", result)]


def test_code_quality_is_no_security_tool():
    def change(routes):
        add_run(routes, 1, "dynamic/github-code-quality/codeql", job(11, "Analyze (python)"), event="dynamic")

    graph, client = scanned(change)
    assert tool_runs(graph) == []
    assert f"{RUNS}/1/jobs" not in client.requests


def test_no_email_address_from_names(monkeypatch):
    path = ".github/workflows/jo@example.org.yml"
    name = "job jo@example.org\u202e"
    text = CODEQL.replace("  scan:\n", f'  scan:\n    name: "{name}"\n')

    def change(routes):
        add_workflow(routes, path, text)
        add_run(routes, 1, path, job(11, name, *STEPS), branch="jo@example.org\u202e")

    graph, client = scanned(change)
    [found] = tool_runs(graph)
    assert (found["job"], found["branch"], found["result"]) == ("job [email removed]", "[email removed]", "finished")
    monkeypatch.setattr(importlib.import_module("evgraph.scan"), "GitHubClient", lambda token: client)
    pack = read_pack(raw(catalog(task("D.1", rule("change-reviewed-by-second-person")))), "demo/demo.json")
    report = scan_release(repo="o/r", token="t", framework=pack)
    for shown in (json.dumps(graph_to_dict(graph), ensure_ascii=False), report.to_text()):
        assert "example.org" not in shown
        assert "\u202e" not in shown


def test_folders_with_tests():
    def change(routes):
        add_files(routes, {"tests/a.py": "", "spec/b.rb": "", "src/test/c.py": "", "__tests__": "", "docs/d.txt": ""})

    graph, _ = scanned(change)
    assert graph.node("lookup_files").attributes["test_folders"] == ["spec", "tests"]
    assert graph.node("lookup_files").attributes["test_folders_not_followed"] == []


def test_links_and_submodules_with_the_name_of_a_test_folder():
    def change(routes):
        submodules = [tree_entry(path, mode="160000", kind="commit", size=None) for path in ("tests", "a/test")]
        links = {"spec": "src/spec", "src/__tests__": "../x", "other": "tests"}
        add_files(routes, {"test/a.py": ""}, links=links, extra=submodules)

    found = scanned(change)[0].node("lookup_files").attributes
    assert (found["test_folders"], found["test_folders_not_followed"]) == (["test"], ["spec", "tests"])


# --- which job of the file a recorded job is ---

OPEN_NAME = CODEQL.replace("  scan:\n", "  scan:\n    name: ${{ matrix.name }}\n    strategy: {matrix: {name: [a]}}\n")
DEPLOY = "  deploy:\n    runs-on: ubuntu-latest\n    steps:\n      - run: make\n"
CALL = "  call:\n    uses: ./.github/workflows/build.yml\n"
OPEN_JOB = DEPLOY.replace("  deploy:\n", "  deploy:\n    name: ${{ matrix.other }}\n")
OPEN_CALL = CALL.replace("  call:\n", "  call:\n    name: ${{ matrix.other }}\n")
OPEN_PART = DEPLOY.replace("  deploy:\n", "  deploy:\n    name: dep${{ matrix.other }}\n")


@pytest.mark.parametrize("conclusion", ["skipped", "cancelled", None, "success", "failure"])
@pytest.mark.parametrize("other, name, expected", [
    (DEPLOY, "deploy", []),  # the exact name wins
    (CALL, "call", []),
    (CALL, "call / build", []),
    (CALL, "call / build / test (3.12)", []),
    (CALL.replace("call:\n", "call:\n    strategy: {}\n"), "call (x) / build", []),
    (OPEN_JOB, "deploy", [("CodeQL", "unclear")]),
    (OPEN_CALL, "call / build", [("CodeQL", "unclear")]),
    (OPEN_PART, "deploy", [("CodeQL", "unclear")]),
])
def test_a_record_without_steps_that_can_be_a_job_without_a_tool(conclusion, other, name, expected):
    graph, _ = scanned(workflow(OPEN_NAME + other, job(11, name, conclusion=conclusion)))
    assert results(graph) == expected


@pytest.mark.parametrize("conclusion, result", [
    ("skipped", "not-run"), ("cancelled", "not-run"), (None, "running"), ("success", "steps-deleted")])
@pytest.mark.parametrize("text, name", [
    (OPEN_NAME, "a"),
    (OPEN_NAME + DEPLOY, "a"),
    (OPEN_NAME + OPEN_JOB, "${{ matrix.name }}"),  # GitHub shows the name of a skipped job as it is in the file
    (CODEQL + OPEN_JOB, "scan"),
    (CODEQL + CALL, "scan"),
])
def test_a_record_without_steps_that_can_only_be_the_job_with_the_tool(conclusion, result, text, name):
    assert results(scanned(workflow(text, job(11, name, conclusion=conclusion)))[0]) == [("CodeQL", result)]


def test_one_of_two_jobs_with_different_tools():
    text = OPEN_NAME + OPEN_JOB.replace("make", "gosec ./...")
    graph, _ = scanned(workflow(text, job(11, "x", conclusion="skipped")))
    assert results(graph) == [("CodeQL", "unclear"), ("gosec", "unclear")]


def test_steps_count_more_than_an_exact_name():
    graph, _ = scanned(workflow(OPEN_NAME + DEPLOY, job(11, "deploy", *STEPS)))
    assert results(graph) == [("CodeQL", "finished")]


def test_the_scan_of_osv_scanner_among_other_calls():
    recorded = job(11, "osv / osv-scan", SCANNED, (CONTROL, "skipped"))
    assert results(scanned(workflow(OSV + OPEN_CALL, recorded))[0]) == [("OSV-Scanner", "finished")]
    text = OSV.replace("  osv:\n", "  osv:\n    name: ${{ matrix.name }}\n") + OPEN_CALL
    assert results(scanned(workflow(text, recorded))[0]) == [("OSV-Scanner", "unclear")]


# --- answers of another form ---


@pytest.mark.parametrize("field, value", [
    ("event", None), ("event", 5), ("head_branch", 5), ("head_branch", ["main"]), ("id", "1"), ("id", True),
    ("id", None), ("path", None), ("path", 5), ("head_sha", None), ("head_sha", 5),
    ("head_sha", "jo@example.org\u202e"), ("head_sha", sha("old")),
])
def test_a_run_of_another_form_stops_the_report(field, value):
    def change(routes):
        workflow(CODEQL, job(11, "scan", *STEPS))(routes)
        routes[RUNS]["workflow_runs"][0][field] = value

    with pytest.raises(AdapterError, match="unexpected answer"):
        scanned(change)


@pytest.mark.parametrize("field, value", [
    ("name", None), ("name", 5), ("id", [1]), ("id", "11"), ("id", "jo@example.org"), ("id", True), ("id", None),
    ("steps", "x"), ("steps", ["x"]), ("steps", [{"name": None, "conclusion": None}]),
    ("steps", [{"name": "x", "conclusion": 5}]), ("conclusion", 5), ("conclusion", ["success"]), ("started_at", 5),
])
@pytest.mark.parametrize("path", [FILE, DEFAULT_SETUP])
def test_a_job_of_another_form_stops_the_report(field, value, path):
    def change(routes):
        add_workflow(routes, FILE, CODEQL)
        add_run(routes, 1, path, {**job(11, "scan", *STEPS), field: value})

    with pytest.raises(AdapterError, match="unexpected answer"):
        scanned(change)


# --- more runs than GitHub lists ---


def many_runs(total, listed):
    def change(routes):
        workflow(CODEQL, job(11, "scan", *STEPS))(routes)
        add_workflow(routes, ".github/workflows/other.yml", CODEQL)
        run = {**routes[RUNS]["workflow_runs"][0], "path": ".github/workflows/ci.yml"}
        routes[RUNS]["workflow_runs"] += [{**run, "id": 1000 + number} for number in range(listed - 1)]
        routes[RUNS]["total_count"] = total

    return change


def test_more_runs_than_github_lists():
    graph, client = scanned(many_runs(1200, 1200))
    found = lookup(graph)
    assert (found["result"], found["runs"], found["unread_runs"]) == ("incomplete", 1200, 0)
    other = ".github/workflows/other.yml"
    assert found["named"] == [named(workflow=other, run_listed=None), named()]
    assert results(graph) == [("CodeQL", "finished")]
    assert client.requests.count(RUNS) == 10  # GitHub sends nothing after these


def test_as_many_runs_as_github_lists():
    graph, client = scanned(many_runs(1000, 1000))
    assert (lookup(graph)["result"], lookup(graph)["runs"]) == ("looked", 1000)
    assert client.requests.count(RUNS) == 10


@pytest.mark.parametrize("total, listed", [(1000, 999), (1200, 999), (3, 2), (2, 3), ("3", 3), (True, 1), (None, 1)])
def test_any_other_difference_in_number_stops_the_report(total, listed):
    with pytest.raises(AdapterError):
        scanned(many_runs(total, listed))


def test_a_run_that_comes_twice_stops_the_report():
    """A run that starts between two pages moves the others: one comes twice and one is missed."""

    def change(routes):
        many_runs(151, 151)(routes)
        runs = routes[RUNS]["workflow_runs"]
        runs[100] = runs[99]

    with pytest.raises(AdapterError, match="Run the command again"):
        scanned(change)


@pytest.mark.parametrize("paths, path, expected", [
    (["a.yml@b.yml", "a.yml"], "a.yml@b.yml", "a.yml@b.yml"),
    (["a.yml@b.yml", "a.yml"], "a.yml@b.yml@main", "a.yml@b.yml"),
    (["a.yml@b.yml", "a.yml"], "a.yml@main", "a.yml"),
    (["a.yml"], "a.yml@b.yml", "a.yml"),
])
def test_a_file_name_that_looks_like_a_branch(paths, path, expected):
    folder = ".github/workflows/"

    def change(routes):
        for each in paths:
            add_workflow(routes, folder + each, CODEQL)
        add_run(routes, 1, folder + path, job(11, "scan", *STEPS))

    graph, _ = scanned(change)
    assert results(graph) == [("CodeQL", "finished")]
    # The names are cleaned in the graph, where "a.yml@b.yml" looks like an address. The entries keep their order.
    assert [entry["run_listed"] for entry in lookup(graph)["named"]] == [path == expected for path in sorted(paths)]


# --- hostile repositories ---


def judge(text, count, name="job {}", steps=STEPS):
    from evgraph.adapters import _github_tools

    files, _ = _github_tools._workflow_files([(FILE, text)])
    if not files:  # over a limit
        return
    run = {"id": 1, "path": FILE, "event": "push", "head_sha": sha("x"), "head_branch": "main", "created_at": None}
    _github_tools.judge_run(files[0], "o/r", run, [job(i, name.format(i), *steps) for i in range(count)])


def jobs_of(count, name, tail=""):
    names = "".join(f"  j{i}:\n    name: '{name.format(i)}'\n{tail}" for i in range(count))
    return OPEN_NAME + names


@pytest.mark.parametrize("make", [
    lambda size: (jobs_of(499, "job ${{{{ x }}}}{}"), "job {}"),
    lambda size: (jobs_of(499, "a${{{{ x }}}}{}", "    uses: ./.github/workflows/b.yml\n"), "a{} / b / c"),
    lambda size: (jobs_of(1, "a" * 900 + "${{{{ x }}}}" + "a" * 50), "a" * 950 + "{}"),
])
@pytest.mark.parametrize("steps", [(), STEPS])
def test_many_recorded_jobs_are_judged_fast(make, steps):
    def read(size):
        text, name = make(size)
        judge(text, size, name, steps)

    read_fast(read, size=1_280)  # five runs of 256 jobs


@pytest.mark.parametrize("make", [
    lambda size: jobs_of(size // 45, "job ${{{{ x }}}}{}"),
    lambda size: OPEN_NAME + "  a: &a {}\n" + "".join(f"  j{i}: *a\n" for i in range(size // 14)),
    lambda size: OPEN_NAME.replace("${{ matrix.name }}", "a" * size + "${{ x }}"),
])
def test_files_with_very_many_or_very_long_names_are_judged_fast(make):
    def read(size):
        judge(make(size), 2_560, steps=())

    read_fast(read, size=300_000)


def test_many_jobs_with_equal_steps_are_judged_fast():
    own = "".join(f"      - name: '${{{{ x }}}}{i}'\n        run: make\n" for i in range(9))
    text = jobs_of(499, "${{{{ x }}}}", "    steps:\n" + own)
    read_fast(lambda size: judge(text, size, "{}", ["Other"] * 9), size=1_280)


@pytest.mark.parametrize("commit_id, expected", [
    (sha("x"), True), ("a" * 64, True), ("jo@example.org", False), ("abc", False),
])
def test_the_commit_of_a_run_of_another_commit(commit_id, expected):
    from evgraph.adapters._github_tools import checked_run

    run = {"id": 1, "path": FILE, "event": "schedule", "head_sha": commit_id, "head_branch": None}
    if expected:
        assert checked_run(run) == run
    else:
        with pytest.raises(TypeError):
            checked_run(run)


# --- on a schedule ---

SCHEDULED = CODEQL.replace("on: push", "on:\n  schedule:\n    - cron: '0 0 * * 0'")
GOSEC = SCHEDULED.replace("uses: github/codeql-action/analyze@v4", "run: gosec ./...")
PLAIN = "on:\n  schedule:\n    - cron: '0 0 * * 0'\njobs:\n  test:\n    steps:\n      - run: make\n"
OTHER = ".github/workflows/other.yml"
NIGHTLY = scheduled_runs(FILE)
NO_SCHEDULE = "Evgraph did not recognize a known security tool in a workflow file at the release that has a schedule"


def on_a_schedule(text=SCHEDULED, *jobs, **run):
    """A change that adds a file with a schedule, and its newest scheduled run with `text` as the file."""

    def change(routes):
        add_workflow(routes, FILE, SCHEDULED)
        add_scheduled_run(routes, 5, FILE, text, *(jobs or [job(51, "scan", *STEPS)]), **run)

    return change


def but(change, route, answer):
    """The same change, with another answer to one route."""

    def changed(routes):
        change(routes)
        routes[route] = answer

    return changed


def recent(change):
    """GitHub keeps the runs of a new release."""

    def with_date(routes):
        change(routes)
        yesterday = datetime.now(timezone.utc) - timedelta(days=1)
        routes["/repos/o/r/releases/latest"]["published_at"] = yesterday.strftime("%Y-%m-%dT%H:%M:%SZ")

    return with_date


def scheduled_lookup(graph):
    return graph.node("lookup_scheduled-tools").attributes


def schedule(**changed):
    return {"tool": "CodeQL", "kind": "code-analysis", "workflow": FILE, "run_listed": True, **changed}


def sentence(graph):
    [found] = ScheduledSecurityScanRanRule().evaluate(graph)
    return found.statement


def test_the_newest_scheduled_run():
    graph, client = scanned(on_a_schedule())
    [node] = [node for node in graph.nodes if node.type == "ToolRun"]
    assert node.id == "scheduledtoolrun_51_1"
    assert node.source["url"] == "https://github.com/o/r/actions/runs/5/job/51"
    assert node.attributes == {
        "tool": "CodeQL",
        "kind": "code-analysis",
        "workflow": FILE,
        "job": "scan",
        "job_id": 51,
        "run_id": 5,
        "result": "finished",
        "event": "schedule",
        "branch": "main",
        "commit_sha": sha("later"),
        "run_started_at": "2026-01-20T00:00:00Z",
        "started_at": "2026-01-09T00:01:00Z",
        "scheduled": True,
        "as_of": "scan",
    }
    assert [(e.source_id, e.target_id) for e in graph.edges if e.type == "HAS_SCHEDULED_TOOL_RUN"] == [
        ("release_v1.1.0", "scheduledtoolrun_51_1")]
    assert not [e for e in graph.edges if e.type == "HAS_TOOL_RUN"]
    assert scheduled_lookup(graph) == {
        "place": "scheduled-tools", "result": "looked", "schedules": [schedule()], "called": [], "as_of": "scan"}
    assert client.params[NIGHTLY] == {"event": "schedule", "status": "completed", "per_page": 1}
    assert sentence(graph) == "A scheduled run of CodeQL that started on 2026-01-20 finished, on the branch main"


def test_the_newest_scheduled_run_is_judged_with_its_own_file():
    recorded = job(51, "scan", CHECKOUT, "Run gosec ./...")
    graph, _ = scanned(on_a_schedule(GOSEC, recorded))
    assert results(graph) == [("gosec", "finished")]
    assert scheduled_lookup(graph)["schedules"] == [schedule()]  # what the file names at the release


def test_the_file_of_the_run_hides_a_failure_that_the_one_at_the_release_does_not():
    graph, _ = scanned(on_a_schedule(SCHEDULED + "        continue-on-error: true\n"))
    assert results(graph) == [("CodeQL", "unclear")]


def test_a_workflow_without_a_scheduled_run():
    change = recent(but(on_a_schedule(), NIGHTLY, NO_RUN))
    graph, client = scanned(change)
    assert tool_runs(graph) == []
    found = scheduled_lookup(graph)
    assert (found["result"], found["schedules"]) == ("looked", [schedule(run_listed=False)])
    assert [route for route in client.requests if "/actions/" in route] == [RUNS, NIGHTLY]
    assert sentence(graph) == (
        "At the release, scan.yml has a schedule and names CodeQL; today GitHub lists no completed scheduled run of it")


@pytest.mark.parametrize("answer, permission", [
    (not_found(), {}),  # the workflow was deleted since
    (refused("Upgrade to GitHub Pro"), {}),
    (refused(BY_INTEGRATION), {"missing_permission": "actions: read"}),
])
def test_scheduled_runs_that_github_does_not_show(answer, permission):
    graph, _ = scanned(but(on_a_schedule(), NIGHTLY, answer))
    assert tool_runs(graph) == []
    assert scheduled_lookup(graph) == {
        "place": "scheduled-tools",
        "result": "not-allowed",
        "schedules": [schedule(run_listed=None)],
        "called": [],
        "as_of": "scan",
        **permission,
    }
    assert lookup(graph)["result"] == "looked"
    assert sentence(graph) == "GitHub did not show evgraph the scheduled runs of scan.yml"


@pytest.mark.parametrize("answer, permission", [
    (not_found(), None), (refused("no"), None), (refused(BY_INTEGRATION), "actions: read")])
def test_jobs_of_a_scheduled_run_that_github_does_not_show(answer, permission):
    graph, _ = scanned(but(on_a_schedule(), f"{RUNS}/5/jobs", answer))
    found = scheduled_lookup(graph)
    assert (found["result"], found["schedules"]) == ("not-allowed", [schedule()])
    assert found.get("missing_permission") == permission
    assert sentence(graph) == "GitHub did not show evgraph all scheduled workflow runs and their jobs"


def test_what_was_seen_stays_beside_a_refusal():
    def change(routes):
        on_a_schedule()(routes)
        add_workflow(routes, OTHER, GOSEC)
        routes[scheduled_runs(OTHER)] = not_found()

    graph, _ = scanned(change)
    assert results(graph) == [("CodeQL", "finished")]
    assert scheduled_lookup(graph)["result"] == "not-allowed"
    assert {entry["workflow"]: entry["run_listed"] for entry in scheduled_lookup(graph)["schedules"]} == {
        FILE: True, OTHER: None}


@pytest.mark.parametrize("text", [
    CODEQL, PLAIN, SCHEDULED.replace("    - cron: '0 0 * * 0'\n", ""),
    SCHEDULED.replace("\n    - cron: '0 0 * * 0'", " []")])
def test_without_a_tool_and_a_schedule_nothing_is_asked(text):
    graph, client = scanned(recent(lambda routes: add_workflow(routes, FILE, text)))
    assert not [route for route in client.requests if "/actions/workflows/" in route]
    assert scheduled_lookup(graph) == {
        "place": "scheduled-tools", "result": "looked", "schedules": [], "called": [], "as_of": "scan"}
    assert sentence(graph) == NO_SCHEDULE


def test_without_a_framework_no_scheduled_runs_are_asked_for():
    graph, client = scanned(on_a_schedule(), extended=False)
    assert not [route for route in client.requests if "/actions/" in route or FILE in route]
    assert not [node for node in graph.nodes if node.id in ("lookup_scheduled-tools", "lookup_required-checks")]


def test_the_files_of_all_scheduled_runs_come_in_one_query():
    def change(routes):
        on_a_schedule()(routes)
        add_workflow(routes, OTHER, GOSEC)
        add_scheduled_run(routes, 6, OTHER, GOSEC, job(61, "scan", CHECKOUT, "Run gosec ./..."), on="last")

    graph, client = scanned(change)
    assert sorted(results(graph)) == [("CodeQL", "finished"), ("gosec", "finished")]
    [query] = [query for query in client.queries if "expression:" in query]
    assert f"{sha('later')}:{FILE}" in query and f"{sha('last')}:{OTHER}" in query


def test_one_entry_for_each_tool_of_a_file():
    text = SCHEDULED + "      - run: gosec ./...\n      - run: gosec ./cmd\n"

    def change(routes):
        add_workflow(routes, FILE, text)
        add_scheduled_run(routes, 5, FILE, text, job(51, "scan", *STEPS, "Run gosec ./...", "Run gosec ./cmd"))

    graph, client = scanned(change)
    assert scheduled_lookup(graph)["schedules"] == [schedule(), schedule(tool="gosec")]
    ids = [node.id for node in graph.nodes if node.type == "ToolRun"]
    assert ids == [f"scheduledtoolrun_51_{n}" for n in (1, 2, 3)]
    assert client.requests.count(NIGHTLY) == 1


UNSEEN = (
    "Today, evgraph did not recognize a scheduled run of a known security tool, "
    "but it may not have seen all workflow files and scheduled runs"
)


@pytest.mark.parametrize("answer", [
    None,  # no such file at that commit
    {},  # a folder
    {"text": None, "isTruncated": False},
    {"text": SCHEDULED, "isTruncated": True},
    {"text": "codeql: [", "isTruncated": False},
    {"text": "# codeql\n" + "x" * 400_000, "isTruncated": False},
    not_found(),
    refused("no"),
])
def test_a_file_of_a_scheduled_run_that_cannot_be_read(answer):
    graph, _ = scanned(but(on_a_schedule(), f"object:{sha('later')}:{FILE}", answer))
    assert tool_runs(graph) == []
    found = scheduled_lookup(graph)
    assert (found["result"], found["schedules"]) == ("incomplete", [schedule()])
    assert "missing_permission" not in found
    assert (lookup(graph)["result"], lookup(graph)["unread_workflows"]) == ("looked", 0)
    assert sentence(graph) == UNSEEN


def test_a_file_of_a_scheduled_run_without_a_tool():
    graph, _ = scanned(on_a_schedule(PLAIN))
    assert scheduled_lookup(graph)["result"] == "looked"
    assert sentence(graph) == (
        "GitHub lists a scheduled run of scan.yml, but evgraph did not recognize a known security tool in it")


@pytest.mark.parametrize("hide", [
    lambda routes: add_workflow(routes, OTHER, "codeql: ["),
    lambda routes: routes[f"/repos/o/r/git/trees/{sha('new')}"].update(truncated=True),
])
def test_files_that_were_not_seen_can_have_a_schedule(hide):
    graph, _ = scanned(hide)
    assert (scheduled_lookup(graph)["result"], scheduled_lookup(graph)["schedules"]) == ("incomplete", [])
    assert sentence(graph) == UNSEEN


def test_the_files_of_scheduled_runs_are_read_up_to_a_limit():
    padding = "# " + "x" * 299_000 + "\n"

    def change(routes):
        for number in range(5):
            path = f".github/workflows/{number}.yml"
            add_workflow(routes, path, SCHEDULED)
            add_scheduled_run(routes, number, path, padding + SCHEDULED, job(50 + number, "scan", *STEPS))

    graph, _ = scanned(change)
    assert (len(tool_runs(graph)), scheduled_lookup(graph)["result"]) == (3, "incomplete")
    assert len(scheduled_lookup(graph)["schedules"]) == 5


def test_a_run_on_the_released_commit_can_also_be_the_newest_scheduled_one():
    def change(routes):
        on_a_schedule(on="new")(routes)
        add_run(routes, 5, FILE, job(51, "scan", *STEPS), event="schedule", at="2026-01-20T00:00:00Z")

    graph, _ = scanned(change)
    first, second = [node for node in graph.nodes if node.type == "ToolRun"]
    assert (first.id, second.id) == ("toolrun_51_1", "scheduledtoolrun_51_1")
    assert second.attributes == {**first.attributes, "scheduled": True, "as_of": "scan"}


def test_the_default_setup_has_no_schedule():
    recorded = job(11, "Analyze (python)")
    graph, client = scanned(lambda routes: add_run(routes, 1, DEFAULT_SETUP, recorded, event="dynamic"))
    assert scheduled_lookup(graph)["schedules"] == []
    assert not [route for route in client.requests if "/actions/workflows/" in route]


@pytest.mark.parametrize("created, expected", [("2026-01-08T23:00:00Z", "2026-01-08T23:00:00Z"), (None, None)])
def test_a_rerun_keeps_the_start_of_the_run(created, expected):
    """GitHub sets run_started_at again when one job runs again, also if the scan itself did not."""

    def change(routes):
        on_a_schedule()(routes)
        run = routes[NIGHTLY]["workflow_runs"][0]
        run.update(created_at=created, run_started_at="2026-02-20T00:00:00Z", run_attempt=2)

    [found] = tool_runs(scanned(change)[0])
    assert found["run_started_at"] == expected


def test_a_rerun_on_the_released_commit_keeps_the_start_of_the_run():
    def change(routes):
        workflow(CODEQL, job(11, "scan", *STEPS))(routes)
        routes[RUNS]["workflow_runs"][0].update(run_started_at="2026-02-20T00:00:00Z", run_attempt=2)

    [found] = tool_runs(scanned(change)[0])
    assert found["run_started_at"] == "2026-01-09T00:00:00Z"


def test_a_file_name_with_special_characters():
    path = ".github/workflows/scan #1 50%.yml"

    def change(routes):
        add_workflow(routes, path, SCHEDULED)
        add_scheduled_run(routes, 5, path, SCHEDULED, job(51, "scan", *STEPS))

    graph, client = scanned(change)
    assert results(graph) == [("CodeQL", "finished")]
    assert "/repos/o/r/actions/workflows/scan%20%231%2050%25.yml/runs" in client.requests


def test_no_email_address_from_a_scheduled_run():
    path = ".github/workflows/jo@example.org.yml"
    name = "job jo@example.org\u202e"
    text = SCHEDULED.replace("  scan:\n", f'  scan:\n    name: "{name}"\n')

    def change(routes):
        add_workflow(routes, path, text)
        add_scheduled_run(routes, 5, path, text, job(51, name, *STEPS), branch="jo@example.org")

    graph, _ = scanned(change)
    assert results(graph) == [("CodeQL", "finished")]
    shown = json.dumps(graph_to_dict(graph), ensure_ascii=False)
    assert "example.org" not in shown and "\u202e" not in shown


ERRORS = [
    GitHubError("answered 502", status=502), GitHubError("slow down", status=429),
    GitHubError("could not reach GitHub"),
]
FILE_THEN = f"object:{sha('later')}:{FILE}"


@pytest.mark.parametrize("route, answer", [
    *((route, error) for route in (NIGHTLY, f"{RUNS}/5/jobs", FILE_THEN) for error in ERRORS),
    (NIGHTLY, []), (NIGHTLY, {"odd": 1}),
    (NIGHTLY, {"total_count": 1, "workflow_runs": None}),
    (NIGHTLY, {"total_count": 1, "workflow_runs": []}),
    (NIGHTLY, {"total_count": None, "workflow_runs": []}),
    (NIGHTLY, {"total_count": 1, "workflow_runs": [None]}),
    (f"{RUNS}/5/jobs", {"odd": 1}), (f"{RUNS}/5/jobs", {"total_count": 1, "jobs": [{"odd": 1}]}),
    (FILE_THEN, {"text": 5, "isTruncated": False}),
    (FILE_THEN, {"text": SCHEDULED, "isTruncated": None}),
    (FILE_THEN, {"text": SCHEDULED}),
])
def test_a_failed_or_odd_read_of_a_scheduled_run_stops_the_report(route, answer):
    with pytest.raises(AdapterError):
        scanned(but(on_a_schedule(), route, answer))


@pytest.mark.parametrize("field, value", [
    ("head_sha", None), ("head_sha", ""), ("head_sha", "main"), ("head_sha", "jo@example.org"), ("id", "5"),
    ("event", "push"), ("event", None), ("path", OTHER), ("path", None), ("head_branch", 5),
    ("created_at", 5), ("created_at", "yesterday"),
])
def test_a_scheduled_run_of_another_form_stops_the_report(field, value):
    def change(routes):
        on_a_schedule()(routes)
        routes[NIGHTLY]["workflow_runs"][0][field] = value

    with pytest.raises(AdapterError, match="unexpected answer"):
        scanned(change)


# --- required checks that a job without a tool can have too ---


def other_jobs(names, *texts, change=lambda routes: None):
    """The required names that another job can have, with these workflow files at the release."""

    def changed(routes):
        for number, text in enumerate(texts):
            add_workflow(routes, f".github/workflows/{number}.yml", text)
        checks = {"required_status_checks": [{"context": name} for name in names]}
        add_branch(routes, "main", rules=[{"type": "required_status_checks", "parameters": checks}])
        change(routes)

    return scanned(changed)[0].node("lookup_required-checks").attributes["other_jobs"]


def plain(name=None, more=""):
    """A file with one job without a tool, whose id is "build"."""
    named = "" if name is None else f"    name: {name}\n"
    return f"on: pull_request\njobs:\n  build:\n{named}{more}    steps:\n      - run: make\n"


OPEN = "${{ matrix.name }}"
CALLS_SCAN = "on: push\njobs:\n  build:\n    uses: ./.github/workflows/0.yml\n"


@pytest.mark.parametrize("names, texts, expected", [
    (["scan"], [CODEQL], []),
    (["scan"], [CODEQL, plain()], []),
    (["build", "scan"], [CODEQL.replace("scan:", "build:"), plain()], ["build"]),  # in another file
    (["scan"], [CODEQL, plain("scan")], ["scan"]),
    (["deploy", "scan"], [CODEQL + DEPLOY], ["deploy"]),  # in the same file
    (["scan"], [CODEQL + DEPLOY.replace("runs-on", "name: scan\n    runs-on")], ["scan"]),
    (["scan"], [CODEQL, plain("sc" + OPEN)], ["scan"]),  # only a part of the name is open
    (["scan (a)"], [CODEQL, plain("scan", "    strategy: {}\n")], ["scan (a)"]),
    # The jobs of a file that can only be called are named after the job that calls it.
    (["scan"], [CODEQL, plain("scan").replace("pull_request", "workflow_call")], []),
    (["scan"], [CODEQL, plain("scan").replace("pull_request", "[workflow_call]")], []),
    (["scan"], [CODEQL, plain("scan").replace("pull_request", "{workflow_call: {inputs: {}}}")], []),
    (["scan"], [CODEQL, plain("scan").replace("pull_request", "[push, workflow_call]")], ["scan"]),
    (["scan"], [CODEQL.replace("on: push", "on: workflow_call"), plain(OPEN)], ["scan"]),
    (["build / scan"], [CODEQL.replace("on: push", "on: workflow_call"), CALLS_SCAN], ["build / scan"]),
    (["x / scan"], [CODEQL.replace("on: push", "on: workflow_call"), CALLS_SCAN.replace("build:", "x:")], ["x / scan"]),
    (["build / scan"], [CODEQL, "on: push\njobs:\n  build:\n    uses: ./.github/workflows/0.yml\n"], ["build / scan"]),
    (["osv / osv-scan"], [OSV], []),
    # A name that is only an expression counts unless a job with a tool has the name literally.
    (["scan"], [CODEQL, plain(OPEN)], []),
    (["scan", "test"], [CODEQL, plain(OPEN)], ["test"]),
    (["a"], [OPEN_NAME, plain(OPEN)], ["a"]),
    (["scan"], [CODEQL, plain(OPEN), plain("scan")], ["scan"]),
    ([], [CODEQL, plain()], []),
    (["scan"], [CODEQL, "jobs: ["], []),  # a file that cannot be read does not block
])
def test_required_checks_that_another_job_can_have(names, texts, expected):
    assert other_jobs(names, *texts) == expected


def test_a_job_of_the_default_setup_has_its_name_literally():
    def change(routes):
        add_run(routes, 1, DEFAULT_SETUP, job(11, "Analyze (python)"), event="dynamic")

    assert other_jobs(["Analyze (python)"], plain(OPEN), change=change) == []
    assert other_jobs(["Analyze (python)"], plain(OPEN)) == ["Analyze (python)"]


def test_two_names_that_look_equal_after_cleaning():
    assert other_jobs(["a jo@example.org", "a mo@example.org", "b"], CODEQL) == ["a [email removed]"]
    assert other_jobs(["scan jo@example.org"], CODEQL, plain("scan jo@example.org")) == ["scan [email removed]"]


def test_files_without_a_tool_do_not_use_up_the_room_of_the_others():
    long = plain() + "# " + "x" * 299_000

    def change(routes):
        for number in range(5):
            add_workflow(routes, f".github/workflows/a{number}.yml", long)
        add_workflow(routes, ".github/workflows/z.yml", CODEQL)
        checks = {"required_status_checks": [{"context": "build"}]}
        add_branch(routes, "main", rules=[{"type": "required_status_checks", "parameters": checks}])

    graph, _ = scanned(change)
    assert (lookup(graph)["result"], len(lookup(graph)["named"])) == ("looked", 1)
    assert graph.node("lookup_required-checks").attributes["other_jobs"] == ["build"]


def test_required_names_are_compared_fast():
    from evgraph.adapters import _github_tools

    jobs = "".join(f"  j{i}:\n    name: 'a${{{{ x }}}}{i}'\n" for i in range(499))
    files, _ = _github_tools._parsed([(str(number), f"jobs:\n{jobs}") for number in range(20)])
    assert len(files) == 20
    read_fast(lambda size: _github_tools._other_jobs([f"a b{i}x" for i in range(size)], files, ()), size=400)


def test_names_over_the_limit_of_comparisons_count_as_those_of_other_jobs(monkeypatch):
    from evgraph.adapters import _github_tools

    files, _ = _github_tools._parsed([("a.yml", plain())])
    assert _github_tools._other_jobs(["a", "b", "c"], files, ()) == ()
    monkeypatch.setattr(_github_tools, "MAX_NAME_COMPARISONS", 2 * files[0].names.size)
    assert _github_tools._other_jobs(["a", "b", "c"], files, ()) == ("c",)
    assert _github_tools._other_jobs(["a" * 200, "b"], files, ()) == ("a" * 200,)  # a long name costs more


@pytest.mark.parametrize("job_name", ["a${{{{ x }}}}{}", "${{{{ x }}}}a" * 60 + "{}"])
def test_many_names_and_many_jobs_are_compared_fast(job_name):
    from evgraph.adapters import _github_tools

    jobs = "".join(f"  j{i}:\n    name: '{job_name.format(i)}'\n" for i in range(150))
    files, _ = _github_tools._parsed([(str(number), f"jobs:\n{jobs}") for number in range(6)])
    assert files
    names = ["a" * 90 + str(i) for i in range(4_000)]
    read_fast(lambda size: _github_tools._other_jobs(names[:size], files * 30, ()), size=4_000)


# --- schedules that evgraph sees only in part ---


def report_text(change, monkeypatch):
    routes = range_routes([commit("a")])
    change(routes)
    monkeypatch.setattr(importlib.import_module("evgraph.scan"), "GitHubClient", lambda token: FakeClient(routes))
    pack = read_pack(raw(catalog(task("D.1", rule("scheduled-security-scan-ran")))), "demo/demo.json")
    return " ".join(scan_release(repo="o/r", token="t", framework=pack).to_text().split())


NO_RUN = {"total_count": 0, "workflow_runs": []}
TODAY = "(as of today, not at the release)"


def test_the_report_says_what_is_of_the_release_and_what_of_today(monkeypatch):
    text = report_text(recent(but(on_a_schedule(), NIGHTLY, NO_RUN)), monkeypatch)
    expected = (
        "At the release, scan.yml has a schedule and names CodeQL; "
        "today GitHub lists no completed scheduled run of it."
    )
    assert expected in text and TODAY not in text


def test_the_report_does_not_say_that_there_is_no_schedule_today(monkeypatch):
    text = report_text(recent(lambda routes: add_workflow(routes, FILE, CODEQL)), monkeypatch)
    assert f"{NO_SCHEDULE}. Reason: not there." in text and TODAY not in text


def test_the_report_calls_a_scheduled_run_one_of_today(monkeypatch):
    text = report_text(on_a_schedule(), monkeypatch)
    assert f"A scheduled run of CodeQL that started on 2026-01-20 finished, on the branch main {TODAY}." in text


def test_the_report_about_files_that_were_not_seen(monkeypatch):
    text = report_text(lambda routes: add_workflow(routes, OTHER, "codeql: ["), monkeypatch)
    assert f"{UNSEEN}." in text and TODAY not in text


def test_only_twenty_files_are_asked_for():
    def change(routes):
        for number in range(22):
            path = f".github/workflows/{number:02}.yml"
            add_workflow(routes, path, SCHEDULED)
            routes[scheduled_runs(path)] = NO_RUN

    graph, client = scanned(change)
    assert len([route for route in client.requests if "/actions/workflows/" in route]) == 20
    found = scheduled_lookup(graph)
    assert (found["result"], len(found["schedules"])) == ("incomplete", 20)
    assert sentence(graph) == UNSEEN


CALLED = CODEQL.replace("on: push", "on: workflow_call")
NIGHT = ".github/workflows/night.yml"
MIDDLE = ".github/workflows/middle.yml"


def calling(path, trigger="on:\n  schedule:\n    - cron: '0 0 * * 0'", prefix="./"):
    return f"{trigger}\njobs:\n  call:\n    uses: {prefix}{path}\n"


def files(**texts):
    def change(routes):
        for name, text in texts.items():
            add_workflow(routes, f".github/workflows/{name}.yml", text)

    return change


@pytest.mark.parametrize("change", [
    files(scan=CALLED, night=calling(FILE)),
    files(scan=CALLED, night=calling(FILE, prefix="$/")),
    files(scan=CODEQL.replace("on: push", "on: [push, workflow_call]"), night=calling(FILE)),
    files(scan=CALLED, middle=calling(FILE, "on: workflow_call"), night=calling(MIDDLE)),
    # the repository itself, by its name
    files(scan=CALLED, night=calling(f"{FILE}@main", prefix="o/r/")),
    files(scan=CALLED, night=calling(f"{FILE}@v1/x", prefix="O/R/")),
])
def test_a_scheduled_file_that_calls_one_with_a_tool(change):
    graph, client = scanned(change)
    found = scheduled_lookup(graph)
    assert found["called"] == [{"tool": "CodeQL", "kind": "code-analysis", "workflow": FILE, "called_by": NIGHT}]
    assert (found["result"], found["schedules"]) == ("looked", [])
    assert not [route for route in client.requests if "/actions/workflows/" in route]
    assert sentence(graph) == (
        "At the release, night.yml has a schedule and can start scan.yml, which names CodeQL; "
        "evgraph did not look at the scheduled runs of night.yml")


@pytest.mark.parametrize("change", [
    files(scan=CALLED, night=calling(FILE, "on: push")),
    files(scan=CODEQL, night=calling(FILE)),  # cannot be called
    files(scan=CODEQL, night=calling(FILE), other=CALLED),
    files(scan=CALLED, night=calling(OTHER)),
    files(scan=CALLED, night=calling(FILE, prefix="other/repo/")),
    files(scan=CALLED, night=calling(f"{FILE}@main", prefix="other/repo/")),
    files(scan=CALLED, night=calling(f"{FILE}@main", prefix="o/r2/")),
    files(scan=CALLED, night=calling(f"{FILE}@", prefix="o/r/")),
    files(scan=CALLED, night=calling(f"{FILE}@main")),
    files(scan=CALLED, night=calling(f"{OTHER}@main", prefix="o/r/")),  # not there at the release
    files(scan=CALLED, middle=calling(FILE, "on: push"), night=calling(MIDDLE)),  # the one between cannot be called
    files(scan=CALLED, night=PLAIN),
    files(middle=calling(NIGHT), night=calling(MIDDLE)),  # a circle
    files(scan=CALLED + calling(FILE).partition("jobs:\n")[2]),  # calls itself
])
def test_a_scheduled_file_that_calls_no_tool(change):
    graph, _ = scanned(recent(change))
    assert scheduled_lookup(graph)["called"] == []
    assert sentence(graph) == NO_SCHEDULE


def test_a_calling_file_with_a_tool_and_without_a_run_started_nothing():
    text = SCHEDULED + calling(OTHER).partition("jobs:\n")[2]
    change = files(scan=text, other=CALLED)
    graph, _ = scanned(recent(but(change, NIGHTLY, NO_RUN)))
    assert scheduled_lookup(graph)["called"] == []
    assert sentence(graph).endswith("today GitHub lists no completed scheduled run of it")


def test_a_calling_file_that_cannot_be_read():
    graph, _ = scanned(files(scan=CALLED, night=calling(FILE) + "x: ["))
    assert scheduled_lookup(graph)["result"] == "incomplete"
    assert lookup(graph)["result"] == "looked"
    assert sentence(graph) == UNSEEN


def in_default_setup(routes):
    add_run(routes, 1, DEFAULT_SETUP, job(11, "Analyze (python)"), event="dynamic")


@pytest.mark.parametrize("change", [
    in_default_setup,
    *(but(in_default_setup, f"{RUNS}/1/jobs", answer) for answer in (not_found(), refused("no"))),
])
def test_the_default_setup_can_run_on_a_schedule(change):
    graph, _ = scanned(change)
    assert lookup(graph)["default_setup_listed"] is True
    assert sentence(graph) == (
        "GitHub lists a run of CodeQL's default setup for the released commit. It does not mark scheduled runs of "
        "this setup, so evgraph could not tell whether there are any")


MAY_HAVE_RUN = "so evgraph could not tell whether CodeQL's default setup ran, which can have a schedule too"


@pytest.mark.parametrize("answer", [not_found(), refused("no"), refused(BY_INTEGRATION)])
def test_without_the_runs_of_the_commit_no_scheduled_scan_is_called_missing(answer, monkeypatch):
    change = recent(but(lambda routes: None, RUNS, answer))
    assert sentence(scanned(change)[0]) == (
        f"{NO_SCHEDULE}. GitHub did not show evgraph the workflow runs of the released commit, {MAY_HAVE_RUN}")
    text = report_text(change, monkeypatch)
    assert MAY_HAVE_RUN in text and TODAY not in text and "Reason: not there" not in text


def test_a_cut_list_of_runs_can_hide_the_default_setup():
    graph, _ = scanned(recent(many_runs(1200, 1200)))
    assert lookup(graph)["default_setup_listed"] is None
    assert sentence(graph) == (
        f"{NO_SCHEDULE}. GitHub lists only part of the workflow runs of the released commit, {MAY_HAVE_RUN}")


def test_a_run_of_the_default_setup_in_a_cut_list():
    def change(routes):
        many_runs(1200, 1200)(routes)
        routes[RUNS]["workflow_runs"][5]["path"] = DEFAULT_SETUP
        routes[f"{RUNS}/{routes[RUNS]['workflow_runs'][5]['id']}/jobs"] = not_found()

    assert lookup(scanned(change)[0])["default_setup_listed"] is True


def test_the_runs_of_an_old_release_may_be_deleted():
    assert sentence(scanned()[0]) == (
        f"{NO_SCHEDULE}. GitHub removes old runs after some time, {MAY_HAVE_RUN}")


def test_many_files_that_call_each_other_are_read_fast():
    from evgraph.adapters import _github_tools

    def read(size):
        texts = [("scan.yml", CALLED)]
        jobs = "".join(f"  j{i}:\n    uses: ./.github/workflows/{i}.yml\n" for i in range(size // 4, size // 4 + 40))
        texts += [(f".github/workflows/{i}.yml", f"on: workflow_call\njobs:\n{jobs}") for i in range(size)]
        parsed, _ = _github_tools._parsed(texts)
        _github_tools._called(parsed, "o/r")

    read_fast(read, size=160)


@pytest.mark.parametrize("at", ["0001-01-01T00:00:00+14:00", "9999-12-31T23:59:59-14:00"])
def test_a_time_outside_the_calendar_stops_the_report(at):
    def change(routes):
        on_a_schedule()(routes)
        routes[NIGHTLY]["workflow_runs"][0]["created_at"] = at

    with pytest.raises(AdapterError, match="unexpected answer"):
        scanned(change)
