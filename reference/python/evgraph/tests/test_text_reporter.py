from datetime import datetime, timezone

import pytest

from evgraph import Report
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource
from evgraph.discovery import discover_rules
from evgraph.reporters.text_reporter import to_text
from evgraph_core import EvidenceGraph, EvidenceLevel, Finding, Outcome
from github_fakes import FakeClient, add_checks, add_pull, check_run, commit, range_routes, review, sha

LAST_LINE = "This reports what GitHub recorded. It is not a compliance verdict."


def report(routes) -> Report:
    graph = GitHubReleaseAdapter().scan(FakeClient(routes), GitHubReleaseSource(repo="o/r"))
    return Report(graph=graph, findings=tuple(f for rule in discover_rules() for f in rule.evaluate(graph)))


def small_release():
    routes = range_routes([commit("a"), commit("b"), commit("c"), commit("d", "chore: direct")])
    add_pull(routes, 7, ["a"], reviews=[review(1)], runs=[check_run(11)])
    add_pull(routes, 8, ["b"], runs=[check_run(12, "lint", "failure")])
    add_pull(routes, 9, ["c"], runs=[check_run(13)])
    add_checks(routes, "new", [check_run(14), check_run(15, "deploy", "skipped")])
    return report(routes)


def test_text_matches_expected():
    assert small_release().to_text() == f"""\
o/r  v1.1.0  published 2026-01-10
Compared with v1.0.0

History
  Met           v1.0.0 is part of v1.1.0's history

Changes: 4
  Met           3 came through a pull request
  Met           1 of 3 pull requests: approved before merge by a second person who can push
  Met           1 of 1 approved pull request: the last commit was approved
  Not met       1 commit: no pull request linked by GitHub and merged before the release
                {sha("d")[:7]} "chore: direct"
  Not met       2 pull requests: no approval before merge from a second person who can push
                #8, #9

Checks
  Met           2 of 3 pull requests: every check that finished before merge had passed by then
  Met           v1.1.0: every check that finished before release had passed by then (1 passed, 1 skipped)
  Not met       1 pull request: not every check that finished before merge had passed by then (1 did not pass: lint (failure))
                #8

{LAST_LINE}"""


def test_text_groups_and_lists_exceptions():
    names = [f"n{i}" for i in range(14)]
    routes = range_routes([commit(n) for n in names])
    for i, name in enumerate(names):
        add_pull(routes, i + 1, [name], reviews=[review(100 + i, on=f"head{i + 1}")] if i < 12 else [])
    text = report(routes).to_text()
    assert "12 of 14 pull requests: approved before merge" in text
    assert "#13, #14" in text
    assert "#12" not in text.split("Checks")[0]


def test_ignored_rules_are_marked():
    text = small_release().to_text(ignored=frozenset({"change-reviewed-by-second-person"}))
    marked = [line for line in text.splitlines() if line.endswith("(ignored by the gate)")]
    assert len(marked) == 3
    assert all("second person" in line or "no approval can be counted" in line for line in marked)


def finding(rule_id, statement, outcome=Outcome.EXPECTATION_NOT_MET, cited="release_v1.1.0"):
    return Finding(
        id=statement, rule_id=rule_id, level=EvidenceLevel.HEURISTIC, outcome=outcome, statement=statement, cited_node_ids=(cited,)
    )


def test_unknown_rules_still_shown():
    base = small_release()
    extra = finding("acme-signed", "the build is not signed")
    text = to_text(base.graph, [*base.findings, extra])
    assert "Other\n  Not met       acme-signed: the build is not signed" in text


def test_statement_of_a_known_rule_in_another_form_is_shown_whole():
    base = small_release()
    text = to_text(base.graph, [finding("checks-passed-before-merge", "odd wording", cited="pull_7")])
    assert "Not met       odd wording" in text


def test_ends_with_boundary_line():
    assert small_release().to_text().splitlines()[-1] == LAST_LINE


def test_first_release_says_so():
    routes = range_routes([])
    routes["/repos/o/r/releases"] = []
    routes["/repos/o/r/commits"] = []
    routes[f"object:{sha('new')}"] = {"history": {"totalCount": 0}}
    text = report(routes).to_text()
    assert "Not compared with an earlier release (choose one with --since TAG), so this covers the whole history" in text
    assert "Compared with v" not in text
    assert "History\n  Inconclusive  v1.1.0 was not compared with an earlier release" in text
    assert "Changes: 0" in text


def test_rewritten_commits_are_not_counted_as_changes():
    routes = range_routes([commit("a2", "fix", "x"), commit("c")], [commit("a1", "fix", "x")], status="diverged")
    text = report(routes).to_text()
    assert "Changes: 1" in text
    assert "1 commit matches v1.0.0 commits by content (likely rewritten)" in text


def test_long_subjects_are_shortened():
    assert '"' + "x" * 57 + '..."' in report(range_routes([commit("d", "x" * 500)])).to_text()


def test_control_characters_never_reach_the_terminal():
    base = small_release()
    text = to_text(base.graph, [finding("acme", "a\x1b[2J\nb\u202ec")])
    assert "acme: a [2J b c" in text


def test_other_graphs_do_not_mention_github():
    graph = EvidenceGraph(graph_id="g", created_at=datetime(2026, 1, 1, tzinfo=timezone.utc), nodes=(), edges=())
    text = to_text(graph, [])
    assert "GitHub" not in text
    assert "No findings." in text
    assert text.endswith("It is not a compliance verdict.")


@pytest.mark.parametrize("word", ["test", "compliant", "satisfied"])
def test_words_evgraph_does_not_use(word):
    routes = range_routes([commit("d", "direct")])
    add_checks(routes, "new", [check_run(1, "build")])
    assert word not in report(routes).to_text().lower().split()


def test_release_without_changes_says_so_once_per_section():
    text = report(range_routes([])).to_text()
    assert text.count("no changes since v1.0.0") == 2  # Changes, Checks


def test_nothing_is_left_out_when_a_rule_is_ignored():
    text = small_release().to_text(ignored=frozenset({"change-has-pull-request"}))
    assert "so no approval can be counted" in text
    assert "1 of 3 pull requests: approved before merge" in text  # the commit is not counted as one


def test_lines_that_repeat_another_line_are_left_out():
    base = report(range_routes([commit("d", "direct")]))
    repeated = (
        "so no approval can be counted",
        "no change has an approval before merge",
        "no change came through a pull request",
    )
    text = base.to_text()
    assert "1 commit: no pull request linked by GitHub" in text
    assert not any(line in text for line in repeated)
    text = base.to_text(ignored=frozenset({"change-has-pull-request"}))
    assert all(line in text for line in repeated)


@pytest.mark.parametrize(
    "rule_id", ["change-reviewed-by-second-person", "approval-covers-merged-code", "checks-passed-before-merge"]
)
def test_a_finding_passed_without_the_one_it_repeats_is_shown(rule_id):
    base = report(range_routes([commit("d", "direct")]))
    text = to_text(base.graph, (f for f in base.findings if f.rule_id == rule_id))
    assert "Not met" in text
    assert "No findings." not in text


def test_an_ignored_line_does_not_hide_the_same_line_of_another_rule():
    text = report(range_routes([])).to_text(ignored=frozenset({"change-has-pull-request"}))
    lines = [line for line in text.split("Checks")[0].splitlines() if "no changes since v1.0.0" in line]
    assert len(lines) == 2
    assert sum(line.endswith("(ignored by the gate)") for line in lines) == 1
