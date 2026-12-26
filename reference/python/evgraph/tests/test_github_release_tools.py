"""Which known security tools ran on the released commit, as GitHub recorded it."""

import importlib
import json
from datetime import datetime, timedelta, timezone

import pytest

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
    (MAY_FAIL, "pull_request", "other-code"),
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
    steps = "".join("      - run: *long\n" for _ in range(60))
    text = f"on: push\njobs:\n  scan:\n    runs-on: ubuntu-latest\n    steps:\n      - run: &long {script}\n{steps}"

    def change(routes):
        for number in range(5):
            add_workflow(routes, f".github/workflows/{number}.yml", text)

    found = lookup(scanned(change)[0])
    assert (len(found["named"]), found["unread_workflows"]) == (1, 4)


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
