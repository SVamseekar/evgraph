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
from github_fakes import (
    BY_INTEGRATION,
    FakeClient,
    add_files,
    add_run,
    add_workflow,
    commit,
    job,
    not_found,
    range_routes,
    refused,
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
    (job(11, "scan", *STEPS, conclusion="cancelled"), "push", "not-run"),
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
    steps = ("Run gosec ./...", ("Run govulncheck ./...", "failure"), ("Run gosec ./cmd", "skipped"))
    graph, _ = scanned(workflow(TWO_JOBS, job(11, "x", *steps), job(12, "y", *steps)))
    expected = [("gosec", "finished"), ("govulncheck", "failed"), ("gosec", "not-run")]
    assert results(graph) == expected * 2
    ids = [node.id for node in graph.nodes if node.type == "ToolRun"]
    assert ids == [f"toolrun_{number}_{n}" for number in (11, 12) for n in (1, 2, 3)]


@pytest.mark.parametrize("script, expected", [
    ("gosec ./a && gosec ./b", [("gosec", "finished")]),
    ("semgrep ci && semgrep scan", [("Semgrep", "finished")]),  # only the second one is clear
    ("semgrep scan && semgrep ci", [("Semgrep", "finished")]),
    ("gosec ./a && govulncheck ./...", [("gosec", "finished"), ("govulncheck", "finished")]),
])
def test_a_tool_twice_in_one_step(script, expected):
    text = f"on: push\njobs:\n  scan:\n    runs-on: ubuntu-latest\n    steps:\n      - run: {script}\n"
    assert results(scanned(workflow(text, job(11, "scan", f"Run {script}")))[0]) == expected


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
    (job(11, "osv", conclusion="skipped"), "push", "not-run"),  # GitHub does not name the called job then
])
def test_osv_scanner_as_a_reusable_workflow(recorded, event, result):
    graph, _ = scanned(workflow(OSV, recorded, event=event))
    assert results(graph) == [("OSV-Scanner", result)]
    assert lookup(graph)["named"] == [named(tool="OSV-Scanner", kind="dependency-scanning")]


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


def test_one_run_can_be_judged_with_another_file():
    """The same function judges a run with the file that the run used."""
    from evgraph.adapters import _github_tools

    file = _github_tools.read_workflow(FILE, CODEQL)
    run = {"id": 1, "path": FILE, "event": "schedule", "head_sha": sha("x"), "head_branch": "main"}
    [found] = _github_tools.judge_run(file, "o/r", run, [job(11, "scan", *STEPS)])
    assert (found.tool, found.result, found.commit_sha) == ("CodeQL", "finished", sha("x"))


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

    file = _github_tools.read_workflow(FILE, text)
    if file is None:  # over a limit
        return
    run = {"id": 1, "path": FILE, "event": "push", "head_sha": sha("x"), "head_branch": "main"}
    _github_tools.judge_run(file, "o/r", run, [job(i, name.format(i), *steps) for i in range(count)])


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

    read_fast(read, size=2_560)  # ten runs of 256 jobs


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
    read_fast(lambda size: judge(text, size, "{}", ["Other"] * 9), size=2_560)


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
