"""evgraph's own v0.1.3, from recorded GitHub answers. The expected values were checked by hand on GitHub.

The fixture holds only the fields the adapter reads. Co-author logins are replaced by neutral ones.
"""

import json
import re
from collections import Counter
from pathlib import Path

import pytest

from evgraph import Report
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource
from evgraph.discovery import discover_rules
from evgraph_core import Outcome
from github_fakes import FakeClient

FIXTURE = Path(__file__).parent / "fixtures" / "evgraph-v0.1.3.json"
EMAIL = re.compile(r"[^\s@\"]@[\w-]+\.[A-Za-z]")


@pytest.fixture(scope="module")
def report() -> Report:
    client = FakeClient(json.loads(FIXTURE.read_text(encoding="utf-8")))
    graph = GitHubReleaseAdapter().scan(client, GitHubReleaseSource(repo="SVamseekar/evgraph", tag="v0.1.3"))
    return Report(graph=graph, findings=tuple(f for rule in discover_rules() for f in rule.evaluate(graph)))


def test_v0_1_3_example(report):
    counts = Counter((f.rule_id, f.outcome) for f in report.findings)
    assert counts == {
        ("release-history-continuous", Outcome.EXPECTATION_NOT_MET): 1,
        ("change-has-pull-request", Outcome.EXPECTATION_MET): 8,
        ("change-has-pull-request", Outcome.EXPECTATION_NOT_MET): 1,
        ("change-reviewed-by-second-person", Outcome.EXPECTATION_NOT_MET): 9,
        ("approval-covers-merged-code", Outcome.EXPECTATION_NOT_MET): 1,
        ("checks-passed-before-merge", Outcome.EXPECTATION_MET): 8,
        ("release-checks-passed", Outcome.EXPECTATION_MET): 1,
    }
    statements = {(f.rule_id, f.outcome): f.statement for f in report.findings}
    assert "5 commits match v0.1.2" in statements["release-history-continuous", Outcome.EXPECTATION_NOT_MET]
    assert "93354c2" in statements["change-has-pull-request", Outcome.EXPECTATION_NOT_MET]
    release_checks = statements["release-checks-passed", Outcome.EXPECTATION_MET]
    assert "(13 passed, 1 skipped, 3 finished later and were not counted)" in release_checks


def test_v0_1_3_text(report):
    text = report.to_text()
    assert "Changes: 9" in text
    assert "8 came through a pull request" in text
    assert "#2, #3, #4, #5, #6, #7, #8, #9" in text


def test_no_email_address_in_any_output_or_in_the_fixture(report):
    outputs = [
        FIXTURE.read_text(encoding="utf-8"),
        report.to_text(),
        report.to_json(),
        report.to_markdown(),
        report.to_sarif(),
        report.to_oscal_assessment_results(),
    ]
    for output in outputs:
        assert EMAIL.search(output) is None
