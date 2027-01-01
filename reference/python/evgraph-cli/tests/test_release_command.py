import importlib
import importlib.util
import io
import json
import re
import sys
import urllib.error
from dataclasses import replace
from datetime import datetime, timezone
from email.message import Message
from pathlib import Path

import pytest

from evgraph import Report
from evgraph.adapters import _package_sites
from evgraph.adapters._github_client import FINE_GRAINED_MESSAGE, GitHubClient
from evgraph.discovery import discover_rules
from evgraph.framework import group_findings
from evgraph.packs import load_framework
from evgraph.packs.oscal import NAMESPACE
from evgraph.report import FORMAT_MESSAGE
from evgraph_cli.main import main
from evgraph_core import (
    EvidenceEdge,
    EvidenceGraph,
    EvidenceLevel,
    EvidenceNode,
    EvidenceStrength,
    Finding,
    Outcome,
    rule_strength,
)
from evgraph_rules import ChangeHasPullRequestRule, ReleaseHistoryContinuousRule

# `evgraph_cli.main` and `evgraph.scan` are also names of functions, so the modules are looked up by path.
cli = importlib.import_module("evgraph_cli.main")
scan_module = importlib.import_module("evgraph.scan")
NOW = datetime(2026, 2, 1, tzinfo=timezone.utc)
_FAKES = Path(__file__).resolve().parents[2] / "evgraph" / "tests" / "github_fakes.py"
_SPEC = importlib.util.spec_from_file_location("github_fakes", _FAKES)
fakes = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(fakes)
MODEL_CARD_DIR = Path(__file__).resolve().parents[4] / "examples" / "model_card_deployment"


def _node(node_id, node_type, attributes):
    return EvidenceNode(
        id=node_id,
        type=node_type,
        observed_at=NOW,
        source={"repo": "o/r", "url": "https://github.com/o/r"},
        evidence_level=EvidenceLevel.STRUCTURAL,
        attributes=attributes,
    )


def _release(tag, is_target):
    attributes = {"repo": "o/r", "tag": tag, "published_at": "2026-01-10T00:00:00Z", "is_target": is_target}
    return _node(f"release_{tag}", "Release", {**attributes, "compare_status": "ahead"} if is_target else attributes)


def _report() -> Report:
    """One release with one commit that has no pull request."""
    graph = EvidenceGraph(
        graph_id="g",
        created_at=NOW,
        nodes=(
            _release("v2", True),
            _release("v1", False),
            _node("commit_c", "Commit", {"sha": "c" * 40, "subject": "naïve ✅"}),
        ),
        edges=(
            EvidenceEdge("release_v2", "release_v1", "PRECEDED_BY", NOW),
            EvidenceEdge("release_v2", "commit_c", "INCLUDES", NOW),
        ),
    )
    findings = ReleaseHistoryContinuousRule().evaluate(graph) + ChangeHasPullRequestRule().evaluate(graph)
    return Report(graph=graph, findings=tuple(findings))


@pytest.fixture
def scans(monkeypatch):
    calls = []

    def scan_release(tag=None, **kwargs):
        calls.append((tag, kwargs))
        return _report()

    monkeypatch.setattr(cli, "scan_release", scan_release)
    return calls


def test_release_defaults_to_text(scans, capsys):
    assert main(["release"]) == 0
    assert capsys.readouterr().out.startswith("o/r  v2  published 2026-01-10")
    assert scans == [(None, {"repo": None, "since": None, "framework": "none", "package_sites": False})]


def test_help_says_which_token_works(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "10000")  # argparse may else break a line inside "Fine-grained"
    with pytest.raises(SystemExit):
        main(["release", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "Any GitHub token works for a public repository." in text
    assert "`gh auth login`, which can also write" in text
    assert "Fine-grained tokens do not work there" in text
    assert "read access" not in text


def test_release_passes_its_arguments(scans):
    main(["release", "v2", "--repo", "o/r", "--since", "v1"])
    assert scans == [("v2", {"repo": "o/r", "since": "v1", "framework": "none", "package_sites": False})]


def test_the_option_for_package_sites_reaches_the_scan(demo_pack, scans):
    assert main(["release", "--package-sites"]) == 0
    assert main(["release"]) == 0
    assert [options["package_sites"] for _, options in scans] == [True, False]


@pytest.mark.parametrize("arguments", [[], ["--framework", "none"]])
def test_the_option_for_package_sites_needs_a_framework(clean_release, capsys, arguments):
    assert main(["release", "--repo", "o/r", "--package-sites", *arguments]) == 2
    captured = capsys.readouterr()
    assert (captured.out, captured.err) == ("", "evgraph: error: --package-sites needs a framework\n")
    assert clean_release.requests == []


def test_help_says_what_the_package_sites_get(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "10000")
    with pytest.raises(SystemExit):
        main(["release", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "Reads GitHub only, unless --package-sites is given." in text
    assert "name and version of the package to pypi.org or registry.npmjs.org, also for a private repository" in text
    assert "No GitHub token is sent there." in text


def test_an_error_of_a_package_site_exits_2(demo_pack, clean_release, monkeypatch, capsys):
    class Unreachable:
        def open(self, request, timeout=None):
            raise urllib.error.URLError("no route")

    fakes.add_files(clean_release.routes, {"package.json": '{"name": "x", "version": "1.1.0"}'})
    monkeypatch.setattr(_package_sites, "build_opener", Unreachable)
    assert main(["release", "--repo", "o/r", "--package-sites"]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("evgraph: error: ") and "could not reach npm (no route)" in captured.err


def test_other_commands_still_default_to_json(capsys):
    files = [str(MODEL_CARD_DIR / f"{name}.json") for name in ("model_card", "approval", "deployment")]
    assert main(["scan", *files]) == 0
    assert "findings" in json.loads(capsys.readouterr().out)
    with pytest.raises(SystemExit):
        main(["scan", *files, "--format", "text"])


@pytest.mark.parametrize("output_format", ["json", "markdown", "sarif", "oscal", "text"])
def test_release_all_formats(scans, capsys, output_format):
    assert main(["release", "--format", output_format]) == 0
    out = capsys.readouterr().out
    if output_format in ("json", "sarif", "oscal"):
        json.loads(out)
    assert "cccc" in out
    assert re.search(r"[^\s@]@[\w-]+\.[A-Za-z]", out) is None


def test_release_reports_only_by_default(scans):
    assert main(["release"]) == 0
    assert main(["release", "--gate"]) == 1
    assert main(["release", "--gate", "--ignore", "change-has-pull-request"]) == 0


def test_ignoring_every_finding_fails_the_gate(scans):
    rules = ["change-has-pull-request", "release-history-continuous"]
    assert main(["release", "--gate", "--ignore", rules[0], "--ignore", rules[1]]) == 1


def test_unknown_ignore_id_exits_2_before_scanning(scans, capsys):
    assert main(["release", "--gate", "--ignore", "change-has-pull-reqest"]) == 2
    assert "unknown rule id: change-has-pull-reqest" in capsys.readouterr().err
    assert scans == []


def test_ignore_requires_gate(scans, capsys):
    assert main(["release", "--ignore", "change-has-pull-request"]) == 2
    assert "--ignore requires --gate" in capsys.readouterr().err
    assert scans == []


@pytest.mark.parametrize("output_format", ["json", "markdown", "sarif", "oscal", "text"])
def test_ignored_rules_noted_on_stderr(scans, capsys, output_format):
    main(["release", "--format", output_format, "--gate", "--ignore", "change-has-pull-request"])
    captured = capsys.readouterr()
    assert "ignored by the gate: change-has-pull-request" in captured.err
    if output_format in ("json", "sarif", "oscal"):
        json.loads(captured.out)
    if output_format == "text":
        assert "(ignored by the gate)" in captured.out


def test_missing_token_exits_2(monkeypatch, capsys):
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.setenv("PATH", "")
    assert main(["release", "--repo", "o/r"]) == 2
    assert "gh auth login" in capsys.readouterr().err


def test_output_that_cannot_show_a_character_still_works(scans, monkeypatch):
    """Exit code 1 means a failed gate, so printing must not crash on a narrow terminal encoding."""
    stream = io.TextIOWrapper(io.BytesIO(), encoding="ascii")
    monkeypatch.setattr(sys, "stdout", stream)
    assert main(["release"]) == 0
    stream.flush()
    assert b"na\\xefve" in stream.buffer.getvalue()


def _prop(name, value):
    return {"name": name, "ns": NAMESPACE, "value": value}


@pytest.fixture
def demo_pack(monkeypatch):
    """Installs one framework, "demo" 1.0, with one task that no repository shows."""
    task = {
        "id": "D.1",
        "class": "task",
        "title": "Train people",
        "props": [_prop("strongest", "claimed-only")],
        "links": [{"href": "#demo", "rel": "reference", "text": "Demo Rules, table 1"}],
        "parts": [{"name": "statement", "prose": "Train everyone."}],
    }
    details = {"pack-format": "1", "framework": "demo", "framework-version": "1.0", "framework-name": "Demo Rules"}
    metadata = {"props": [_prop(name, value) for name, value in details.items()]}
    content = json.dumps({"catalog": {"metadata": metadata, "controls": [task]}}).encode()
    monkeypatch.setattr("evgraph.packs.discovery.installed_files", lambda: [("demo/demo.json", content)])


@pytest.mark.parametrize("arguments", [[], ["--framework", "demo"], ["--framework", "demo@1.0"]])
def test_chosen_framework_reaches_the_scan(demo_pack, scans, arguments):
    assert main(["release", *arguments]) == 0
    assert scans[0][1]["framework"].framework == "demo"


@pytest.mark.parametrize("output_format", ["json", "markdown", "sarif", "oscal"])
def test_other_formats_with_a_framework_exit_2_before_scanning(demo_pack, scans, capsys, output_format):
    assert main(["release", "--framework", "demo", "--format", output_format]) == 2
    captured = capsys.readouterr()
    assert captured.err == f"evgraph: error: {FORMAT_MESSAGE}\n"
    assert captured.out == ""
    assert scans == []


@pytest.mark.parametrize("output_format", ["json", "markdown", "sarif", "oscal", "text"])
def test_framework_none_allows_every_format(demo_pack, scans, output_format):
    assert main(["release", "--framework", "none", "--format", output_format]) == 0
    assert scans[0][1]["framework"] == "none"


def test_unknown_framework_exits_2_and_names_the_installed_ones(demo_pack, scans, capsys):
    assert main(["release", "--framework", "nope"]) == 2
    assert 'no framework "nope" is installed. Installed: demo 1.0.' in capsys.readouterr().err
    assert scans == []


def test_gate_options_work_with_a_framework(demo_pack, monkeypatch, capsys):
    """The gate judges the findings, whatever report is printed."""

    def scan_release(tag=None, *, framework, **_):
        plain = _report()
        return replace(plain, framework=group_findings(framework, [], plain.findings))

    monkeypatch.setattr(cli, "scan_release", scan_release)
    assert main(["release"]) == 0
    assert main(["release", "--gate"]) == 1
    capsys.readouterr()
    assert main(["release", "--gate", "--ignore", "change-has-pull-request"]) == 0
    captured = capsys.readouterr()
    assert "Demo Rules 1.0." in captured.out
    assert "(ignored by the gate)" not in captured.out
    assert "ignored by the gate: change-has-pull-request" in captured.err


def _framework_report(*findings) -> Report:
    pack = load_framework("demo")
    return Report(graph=_report().graph, findings=findings, framework=group_findings(pack, [], findings))


def _finding(number, outcome=Outcome.EXPECTATION_NOT_MET, statement=None) -> Finding:
    return Finding(
        id=f"f{number}",
        rule_id="change-has-pull-request",
        level=EvidenceLevel.STRUCTURAL,
        outcome=outcome,
        statement=statement or f"change {number}",
        cited_node_ids=("commit_c",),
    )


@pytest.fixture
def framework_scan(demo_pack, monkeypatch):
    """Makes the scan give a framework report with these findings."""

    def install(*findings):
        report = _framework_report(*findings)
        monkeypatch.setattr(cli, "scan_release", lambda *_, **__: report)

    return install


def test_failed_gate_with_a_framework_says_why(framework_scan, capsys):
    framework_scan(_finding(1), _finding(2, Outcome.INCONCLUSIVE), _finding(3, Outcome.EXPECTATION_MET))
    unmet = "evgraph: gate: change-has-pull-request: EXPECTATION_NOT_MET: change 1"
    unknown = "evgraph: gate: change-has-pull-request: INCONCLUSIVE: change 2"

    assert main(["release", "--gate"]) == 1
    captured = capsys.readouterr()
    assert captured.err.splitlines() == [unmet]
    assert "evgraph: gate:" not in captured.out

    assert main(["release", "--gate", "--strict"]) == 1
    assert capsys.readouterr().err.splitlines() == [unmet, unknown]


@pytest.mark.parametrize(
    "count, lines, last",
    [(5, 5, "change-has-pull-request: EXPECTATION_NOT_MET: change 5"), (6, 6, "and 1 more"), (7, 6, "and 2 more")],
)
def test_failed_gate_gives_at_most_five_reasons(framework_scan, capsys, count, lines, last):
    framework_scan(*[_finding(number) for number in range(1, count + 1)])
    assert main(["release", "--gate"]) == 1
    printed = capsys.readouterr().err.splitlines()
    assert len(printed) == lines
    assert printed[-1] == f"evgraph: gate: {last}"


def test_gate_reasons_stay_on_one_line(framework_scan, capsys):
    framework_scan(_finding(1, statement="a \x1b[31mred\ntitle\u202e"))
    assert main(["release", "--gate"]) == 1
    assert capsys.readouterr().err == (
        "evgraph: gate: change-has-pull-request: EXPECTATION_NOT_MET: a [31mred title\n"
    )


def test_no_gate_reasons_without_a_failed_gate(framework_scan, capsys):
    framework_scan(_finding(1))
    assert main(["release"]) == 0
    framework_scan(_finding(1, Outcome.EXPECTATION_MET))
    assert main(["release", "--gate"]) == 0
    assert capsys.readouterr().err == ""


def test_no_gate_reasons_without_a_framework(scans, capsys):
    assert main(["release", "--gate"]) == 1
    assert capsys.readouterr().err == ""


@pytest.fixture
def clean_release(monkeypatch):
    """The real scan of a release with one approved pull request, whose checks passed. Only GitHub is replaced.

    Gives the stand-in for GitHub, whose answers a test can change.
    """
    routes = fakes.range_routes([fakes.commit("a")])
    fakes.add_pull(routes, 7, ["a"], reviews=[fakes.review(1)], runs=[fakes.check_run(11)])
    fakes.add_checks(routes, "new", [fakes.check_run(12)])
    client = fakes.FakeClient(routes)
    monkeypatch.setenv("GH_TOKEN", "t")
    monkeypatch.setattr(scan_module, "GitHubClient", lambda token: client)
    return client


def _rules_about_files():
    """The rules that look for a document or file, or compare one with a record."""
    strengths = (EvidenceStrength.FOUND_ONLY, EvidenceStrength.CROSS_CHECKED)
    return [*(r.id for r in discover_rules() if rule_strength(r) in strengths), "design-document-change-reviewed"]


# The repository of these tests has no rules, environments, private reporting, advisories, alerts or scheduled
# scans, and its release has no signature, no files and can be changed, so these are not met.
SETTINGS_RULES = [
    "advisory-agrees-with-database",
    "approval-required-by-branch-rule",
    "attestation-listed-for-release-files",
    "branch-rule-limits-changes",
    "code-analysis-required-by-branch-rule",
    "code-owner-review-required-by-branch-rule",
    "code-signed-by-person",
    "dependabot-alerts-fixed",
    "dependabot-alerts-handled",
    "environment-has-protection-rules",
    "fixed-version-released",
    "private-reporting-enabled",
    "provenance-or-sbom-attestation-listed",
    "release-immutable",
    "required-security-check-ran-on-release",
    "scheduled-security-scan-ran",
    "security-check-required-by-branch-rule",
    "security-test-required-by-branch-rule",
    "tag-rule-limits-changes",
]


def _ignore(rule_ids):
    return [argument for rule_id in rule_ids for argument in ("--ignore", rule_id)]


ANALYSIS = "code-analysis-ran-on-release"
UPDATES = ["build-tool-update-merged", "dependency-update-merged"]
# GitHub lists no workflow run for the release of these tests, and it was published long ago.
TOOLS = [ANALYSIS, "dependency-scan-ran-on-release", "security-test-ran-on-release", "security-tool-ran-on-release"]
NO_RUNS = [
    f"evgraph: gate: {rule_id}: INCONCLUSIVE: GitHub lists no workflow run for the released commit; "
    "it removes old ones after some time"
    for rule_id in TOOLS
]


@pytest.mark.parametrize(
    "arguments, code, reasons",
    [
        (["--strict", "--framework", "none"], 0, []),
        (["--strict", *_ignore(UPDATES)], 1, NO_RUNS),
        (["--strict", *_ignore([*UPDATES, *TOOLS])], 0, []),
        ([], 0, []),
    ],
)
def test_gate_of_a_clean_release(demo_pack, clean_release, capsys, arguments, code, reasons):
    """With any framework, evgraph says that it cannot tell which security tools ran, and --strict fails on that."""
    # The release has no documents, so the rules that look for one, or for its review, are left out.
    ignored = _ignore([*_rules_about_files(), *SETTINGS_RULES])
    assert main(["release", "--repo", "o/r", "--gate", *arguments, *ignored]) == code
    assert [line for line in capsys.readouterr().err.splitlines() if ": gate: " in line] == reasons


SCAN = """on:
  push:
  schedule:
    - cron: '0 0 * * 0'
jobs:
  scan:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: github/codeql-action/analyze@v4
      - run: govulncheck ./...
      - uses: google/clusterfuzzlite/actions/run_fuzzers@v1
"""
ABOUT_TOOLS = [
    *TOOLS,
    "code-analysis-required-by-branch-rule",
    "required-security-check-ran-on-release",
    "scheduled-security-scan-ran",
    "security-check-required-by-branch-rule",
    "security-test-required-by-branch-rule",
    "security-tool-named-in-workflow",
]


def test_strict_gate_passes_when_known_tools_ran(demo_pack, clean_release, capsys):
    """No rule about tools fails for every release: each can be met, so none of them is ignored here."""
    routes, path = clean_release.routes, ".github/workflows/scan.yml"
    steps = ("Run actions/checkout@v7", "Run github/codeql-action/analyze@v4", "Run govulncheck ./...",
             "Run google/clusterfuzzlite/actions/run_fuzzers@v1")
    fakes.add_workflow(routes, path, SCAN)
    fakes.add_run(routes, 1, path, fakes.job(12, "scan", *steps))
    fakes.add_scheduled_run(routes, 2, path, SCAN, fakes.job(21, "scan", *steps))
    fakes.add_checks(routes, "new", [fakes.check_run(12, "scan")])
    required = {"required_status_checks": [{"context": "scan"}]}
    fakes.add_branch(routes, "main", rules=[{"type": "required_status_checks", "parameters": required}])

    others = [rule_id for rule_id in [*_rules_about_files(), *SETTINGS_RULES] if rule_id not in ABOUT_TOOLS]
    ignored = _ignore([*others, *UPDATES])
    assert main(["release", "--repo", "o/r", "--gate", "--strict", *ignored]) == 0
    assert [line for line in capsys.readouterr().err.splitlines() if ": gate: " in line] == []


def test_gate_fails_for_a_release_without_documents_only_with_a_framework(demo_pack, clean_release, capsys):
    assert main(["release", "--repo", "o/r", "--gate", "--framework", "none"]) == 0
    capsys.readouterr()
    assert main(["release", "--repo", "o/r", "--gate"]) == 1
    capsys.readouterr()
    # The gate names only the first reasons, so the other rules about files are left out to see this one.
    others = [rule_id for rule_id in _rules_about_files() if rule_id != "threat-model-found"] + SETTINGS_RULES
    assert main(["release", "--repo", "o/r", "--gate", *_ignore(others)]) == 1
    assert "evgraph: gate: threat-model-found: EXPECTATION_NOT_MET: No threat model found" in capsys.readouterr().err


def test_gate_fails_on_a_setting_that_is_not_met(demo_pack, clean_release, capsys):
    others = [rule_id for rule_id in SETTINGS_RULES if rule_id != "private-reporting-enabled"]
    ignored = _ignore([*_rules_about_files(), *others])
    assert main(["release", "--repo", "o/r", "--gate", *ignored]) == 1
    assert [line for line in capsys.readouterr().err.splitlines() if ": gate: " in line] == [
        "evgraph: gate: private-reporting-enabled: EXPECTATION_NOT_MET: Private vulnerability reporting is switched off"
    ]


def test_an_update_that_was_not_found_fails_the_gate_only_with_strict(demo_pack, clean_release, capsys):
    ignored = _ignore([*_rules_about_files(), *SETTINGS_RULES, *TOOLS])
    assert main(["release", "--repo", "o/r", "--gate", *ignored]) == 0
    capsys.readouterr()
    assert main(["release", "--repo", "o/r", "--gate", "--strict", *ignored]) == 1
    reasons = [line for line in capsys.readouterr().err.splitlines() if ": gate: " in line]
    assert sorted(line.split(": ")[2] for line in reasons) == UPDATES
    assert all(": INCONCLUSIVE: Evgraph recognized no merged pull request of this release by" in line for line in reasons)


def test_help_names_the_kinds_of_rules_that_can_fail_with_a_framework(monkeypatch, capsys):
    monkeypatch.setenv("COLUMNS", "10000")
    with pytest.raises(SystemExit):
        main(["release", "--help"])
    text = " ".join(capsys.readouterr().out.split())
    assert "security tools, settings, signatures, attestations, advisories or handled alerts, " in text
    assert (
        "or one that compares documents, checksum files, SBOM files, code owners or packages with other records, "
        "is not met"
    ) in text
    assert "the rule package-site-names-repository also fails if --package-sites is not given" in text
    assert not re.search("ssdf|nist", text, re.IGNORECASE)


ALERTS = "/repos/o/r/dependabot/alerts"
OPEN_WORDS = ("471147114711", "leaky-package", "GHSA-open-open-open", "open hole")
FORMATS = ["text", "json", "markdown", "sarif", "oscal"]


@pytest.fixture
def open_alert(clean_release):
    """GitHub sends an open alert, although evgraph did not ask for one."""
    clean_release.routes[ALERTS] = [{
        "number": int(OPEN_WORDS[0]),
        "state": "open",
        "security_advisory": {"ghsa_id": OPEN_WORDS[2], "summary": OPEN_WORDS[3]},
        "dependency": {"package": {"name": OPEN_WORDS[1]}},
        "fixed_at": None,
        "dismissed_at": None,
    }]
    return clean_release


@pytest.mark.parametrize("output_format", FORMATS)
def test_an_open_alert_leaves_no_output(demo_pack, open_alert, capsys, output_format):
    """With a framework only text is available, and the other formats stop before GitHub is asked."""
    assert main(["release", "--repo", "o/r", "--framework", "demo", "--format", output_format]) == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert captured.err.startswith("evgraph: error: ")
    assert not any(word in captured.err for word in OPEN_WORDS)
    assert (ALERTS in open_alert.requests) == (output_format == "text")


@pytest.mark.parametrize("output_format", FORMATS)
def test_without_a_framework_no_format_asks_for_alerts(demo_pack, open_alert, capsys, output_format):
    assert main(["release", "--repo", "o/r", "--framework", "none", "--format", output_format]) == 0
    captured = capsys.readouterr()
    assert not any(word in captured.out + captured.err for word in OPEN_WORDS)
    assert ALERTS not in open_alert.requests


class _PrivateRepository:
    """What GitHub answers a fine-grained token on a private repository: the repository, and nothing in it."""

    def open(self, request, timeout=None):
        if request.full_url == "https://api.github.com/repos/o/r":
            return _response({"full_name": "o/r", "private": True})
        said = {"message": "Resource not accessible by personal access token"}
        body = io.BytesIO(json.dumps(said).encode())
        raise urllib.error.HTTPError(request.full_url, 403, "Forbidden", Message(), body)


def _response(body):
    response = io.BytesIO(json.dumps(body).encode())
    response.headers = Message()
    return response


def test_fine_grained_token_on_a_private_repository_says_what_to_do(demo_pack, monkeypatch, capsys):
    """The real client and the real scan. Only the network is replaced."""
    monkeypatch.setenv("GH_TOKEN", "github_pat_secret123")
    monkeypatch.setattr(scan_module, "GitHubClient", lambda token: GitHubClient(token, opener=_PrivateRepository()))

    assert main(["release", "--repo", "o/r"]) == 2
    captured = capsys.readouterr()
    assert FINE_GRAINED_MESSAGE in captured.err
    assert "secret123" not in captured.out + captured.err
