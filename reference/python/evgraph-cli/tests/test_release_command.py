import importlib
import io
import json
import re
import sys
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

import pytest

from evgraph import Report
from evgraph.framework import group_findings
from evgraph.packs.oscal import NAMESPACE
from evgraph.report import FORMAT_MESSAGE
from evgraph_cli.main import main
from evgraph_core import EvidenceEdge, EvidenceGraph, EvidenceLevel, EvidenceNode
from evgraph_rules import ChangeHasPullRequestRule, ReleaseHistoryContinuousRule

# `evgraph_cli.main` is also the name of a function, so the module is looked up by its path.
cli = importlib.import_module("evgraph_cli.main")
NOW = datetime(2026, 2, 1, tzinfo=timezone.utc)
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
    assert scans == [(None, {"repo": None, "since": None, "framework": "none"})]


def test_release_passes_its_arguments(scans):
    main(["release", "v2", "--repo", "o/r", "--since", "v1"])
    assert scans == [("v2", {"repo": "o/r", "since": "v1", "framework": "none"})]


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
