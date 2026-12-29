"""The finished report about known security tools: recorded answers of GitHub in, printed text out."""

import importlib
import importlib.util
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from evgraph import scan_release

# `evgraph.scan` is also the name of a function, so the module is looked up by its path.
scan_module = importlib.import_module("evgraph.scan")

_FAKES = Path(__file__).resolve().parents[2] / "evgraph" / "tests" / "github_fakes.py"
_SPEC = importlib.util.spec_from_file_location("github_fakes", _FAKES)
fakes = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fakes)

TODAY = "(as of today, not at the release)"
FILE = ".github/workflows/scan.yml"
CODEQL = """on: push
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: github/codeql-action/analyze@v4
"""
STEPS = ("Run actions/checkout@v7", "Run github/codeql-action/analyze@v4")
RAN = "CodeQL ran and finished on the released commit."
REQUIRED = "Today, a rule on the branch main requires the check scan; on the released commit, a job of that name"


def codeql_ran(routes):
    fakes.add_workflow(routes, FILE, CODEQL)
    fakes.add_run(routes, 1, FILE, fakes.job(11, "scan", *STEPS))
    fakes.add_checks(routes, "new", [fakes.check_run(11, "scan")])


def require(routes, *names):
    checks = {"required_status_checks": [{"context": name} for name in names]}
    fakes.add_branch(routes, "main", rules=[{"type": "required_status_checks", "parameters": checks}])


@pytest.fixture
def report(monkeypatch):
    """Gives the report of a release with one change, published ten days ago, after changes to GitHub's answers."""

    def build(*changes) -> str:
        routes = fakes.range_routes([fakes.commit("a")])
        published = datetime.now(timezone.utc) - timedelta(days=10)
        routes["/repos/o/r/releases/latest"]["published_at"] = published.strftime("%Y-%m-%dT%H:%M:%SZ")
        for change in changes:
            change(routes)
        monkeypatch.setattr(scan_module, "GitHubClient", lambda token: fakes.FakeClient(routes))
        return scan_release(repo="o/r", token="t", framework="ssdf").to_text()

    return build


def tasks(text) -> dict[str, str]:
    """What is printed for each task, without line breaks."""
    entries = re.split(r"^  (?=[A-Z]{2}\.\d)", text.split("Cannot be seen in a repository")[0], flags=re.MULTILINE)
    found = {}
    for entry in entries[1:]:
        body = re.split(r"\n\n|\n  Not visible from here:", entry)[0]
        numbers, said = re.fullmatch(r"([A-Z]{2}[.\d]+(?:, [A-Z]{2}[.\d]+)*)  (.*)", body.strip(), re.DOTALL).groups()
        found |= dict.fromkeys(numbers.split(", "), " ".join(said.split()))
    return found


def test_a_tool_that_ran_is_under_its_tasks(report):
    said = tasks(report(codeql_ran))
    assert said["PW.7.2"].endswith(
        f"{RAN} Recorded by GitHub. Does not show that a reviewer looked for security problems."
    )
    assert said["PO.3.3"] == f"{RAN} Recorded by GitHub. Does not show that records are complete, reviewed or kept."
    assert "Related: The workflow file scan.yml names CodeQL. Reason: not there." in said["PO.3.1"]
    # A code analysis tool is no dependency scanner and no security test.
    assert "did not recognize a dependency scanner" in said["PW.4.4"]
    assert "did not recognize a fuzzing or dynamic testing tool" in said["PW.8.2"]


def test_a_required_check_that_runs_a_tool(report):
    said = tasks(report(codeql_ran, lambda routes: require(routes, "scan")))
    for task_id in ("PO.3.1", "PO.4.1", "PW.7.1"):
        assert f"{REQUIRED} ran CodeQL." in said[task_id], task_id
        assert f"ran CodeQL {TODAY}" not in said[task_id]
        assert "Recorded by GitHub." in said[task_id]
    assert said["PO.4.2"] == (
        f"{REQUIRED} is set up to run CodeQL. {RAN} Recorded by GitHub. "
        "Does not show that the results are protected, or that the check was required at the release."
    )
    assert f"{REQUIRED} ran CodeQL, but no known fuzzing or dynamic testing tool." in said["PW.8.1"]
    assert "Recorded by GitHub" not in said["PW.8.1"]


def test_a_dependency_scanner_and_a_fuzzer_that_ran(report):
    fuzzers = "google/clusterfuzzlite/actions/run_fuzzers@v1"

    def change(routes):
        tools = f"      - run: govulncheck ./...\n      - uses: {fuzzers}\n"
        fakes.add_workflow(routes, FILE, CODEQL.replace("      - uses: github/codeql-action/analyze@v4\n", tools))
        steps = ("Run actions/checkout@v7", "Run govulncheck ./...", f"Run {fuzzers}")
        fakes.add_run(routes, 1, FILE, fakes.job(11, "scan", *steps))
        fakes.add_checks(routes, "new", [fakes.check_run(11, "scan")])
        require(routes, "scan")

    said = tasks(report(change))
    assert said["PW.4.4"].startswith("govulncheck ran and finished on the released commit. ")
    assert said["PW.4.4"].endswith("Recorded by GitHub. Does not show that components have no vulnerabilities.")
    assert said["PW.8.2"] == (
        "ClusterFuzzLite ran and finished on the released commit. "
        "Recorded by GitHub. Does not show that ordinary tests concern security."
    )
    assert said["PW.8.1"].startswith(f"{REQUIRED} ran ClusterFuzzLite. ")
    assert said["PW.8.1"].endswith("Recorded by GitHub. Does not show that the tests are suitable.")
    assert "did not recognize a code analysis tool" in said["PW.7.2"]


def test_a_scheduled_scan_has_its_date_and_is_of_today(report):
    text = CODEQL.replace("on: push", "on:\n  schedule:\n    - cron: '0 0 * * 0'")

    def change(routes):
        fakes.add_workflow(routes, FILE, text)
        fakes.add_scheduled_run(routes, 2, FILE, text, fakes.job(21, "scan", *STEPS), at="2026-01-20T00:00:00Z")

    said = tasks(report(change))
    assert said["RV.1.2"] == (
        f"A scheduled run of CodeQL that started on 2026-01-20 finished, on the branch main {TODAY}. "
        "Recorded by GitHub. Does not show that the scan looked at the code of this release."
    )
    for task_id in ("PO.3.3", "PW.7.2"):  # the run was for a later commit
        assert "GitHub lists no run of it for this commit." in said[task_id]
        assert TODAY not in said[task_id]


def test_a_test_folder_is_only_related(report):
    said = tasks(report(lambda routes: fakes.add_files(routes, {"tests/test_a.py": "x"})))["PW.8.1"]
    assert said.endswith("Related: The top folder has a folder named tests. Reason: not there.")
    assert "Recorded by GitHub" not in said and "Found only" not in said


def test_a_release_without_any_tool(report):
    text = report(lambda routes: fakes.add_checks(routes, "new", [fakes.check_run(11, "build")]))
    said = tasks(text)
    assert said["PO.3.3"] == (
        "Evgraph did not recognize a security tool in the workflow runs of the released commit. "
        "1 other check ran: build. Reason: not there."
    )
    assert said["RV.1.2"] == (
        "Evgraph did not recognize a known security tool in a workflow file at the release that has a schedule. "
        "Reason: not there."
    )
    assert "Recorded by GitHub" not in text.split("Was it scanned")[1].split("Can users check")[0]


def test_no_visible_task_is_left_unchecked(report):
    text = report()
    assert "does not check this yet" not in text
    assert "this check gave no answer" not in text
    assert len(tasks(text)) == 30
