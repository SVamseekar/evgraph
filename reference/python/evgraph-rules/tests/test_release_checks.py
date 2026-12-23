import pytest

from evgraph_core import Outcome
from evgraph_rules import ChecksPassedBeforeMergeRule, ReleaseChecksPassedRule
from evgraph_rules._release_graph import parse_time
from evgraph_rules.release_checks import judge_checks
from release_graphs import AFTER_MERGE, AFTER_RELEASE, BEFORE_MERGE, MERGED, check, node, pull, release_graph

MET = Outcome.EXPECTATION_MET
NOT_MET = Outcome.EXPECTATION_NOT_MET
INCONCLUSIVE = Outcome.INCONCLUSIVE
EARLIER = "2026-01-03T00:00:00Z"


def judge(*checks):
    nodes = [node(f"check_{i}", "Check", attributes) for i, attributes in enumerate(checks)]
    return judge_checks(nodes, parse_time(MERGED))


def test_all_passed_met():
    assert judge(*(check(name) for name in "abcd")) == (MET, "4 passed")


@pytest.mark.parametrize(
    "conclusion", ["failure", "timed_out", "cancelled", "action_required", "startup_failure", "stale"]
)
def test_failure_not_met(conclusion):
    outcome, summary = judge(check("a"), check("lint", conclusion))
    assert outcome is NOT_MET
    assert summary == f"1 did not pass: lint ({conclusion}); 1 passed"


def test_rerun_after_cutoff_does_not_hide_failure():
    outcome, summary = judge(check("a", "failure"), check("a", "success", AFTER_MERGE))
    assert outcome is NOT_MET
    assert "1 finished later and was not counted" in summary


def test_rerun_before_cutoff_replaces_failure():
    assert judge(check("a", "failure", EARLIER), check("a")) == (MET, "1 passed")
    assert judge(check("a"), check("a", "failure", EARLIER)) == (MET, "1 passed")


def test_later_failure_replaces_a_pass():
    assert judge(check("a", "success", EARLIER), check("a", "failure"))[0] is NOT_MET


def test_same_name_in_two_groups_are_two_checks():
    outcome, summary = judge(check("a", "failure", EARLIER, group="1"), check("a", group="2"))
    assert outcome is NOT_MET
    assert summary.endswith("1 passed")


def test_parallel_jobs_with_one_name_are_two_checks():
    """Matrix jobs can share a name. The one that finished last must not hide the other."""
    failed = check("a", "failure", "2026-01-04T00:05:00Z", started="2026-01-04T00:00:00Z")
    passed = check("a", "success", "2026-01-04T00:09:00Z", started="2026-01-04T00:00:00Z")
    assert judge(failed, passed) == (NOT_MET, "1 did not pass: a (failure); 1 passed")
    rerun = check("a", "success", "2026-01-04T00:20:00Z", started="2026-01-04T00:15:00Z")
    assert judge(failed, passed, rerun) == (MET, "2 passed")


def test_late_check_never_changes_result():
    assert judge(check("a"), check("b", "failure", AFTER_MERGE)) == (
        MET,
        "1 passed, 1 finished later and was not counted",
    )
    late = [check(name, "success", AFTER_MERGE) for name in "bc"]
    assert judge(check("a"), *late)[1] == "1 passed, 2 finished later and were not counted"
    assert judge(*late)[0] is INCONCLUSIVE


def test_check_that_finished_at_the_cutoff_counts():
    assert judge(check("a", "failure", MERGED))[0] is NOT_MET


def test_unfinished_check_is_stated():
    assert judge(check("a"), check("b", None, None)) == (MET, "1 passed, 1 not finished")


def test_failure_without_a_finish_time_inconclusive():
    outcome, summary = judge(check("a"), check("b", "failure", None))
    assert outcome is INCONCLUSIVE
    assert "b (failure)" in summary


def test_skipped_and_neutral_counted_separately():
    assert judge(check("a"), check("b"), check("c"), check("d", "skipped")) == (MET, "3 passed, 1 skipped")
    assert judge(check("a"), check("b", "neutral")) == (MET, "1 passed, 1 neutral")


@pytest.mark.parametrize("conclusion", ["skipped", "neutral"])
def test_skipped_rerun_does_not_hide_a_failure(conclusion):
    outcome, summary = judge(check("a", "failure", EARLIER), check("a", conclusion), check("b"))
    assert outcome is NOT_MET
    assert "a (failure)" in summary
    assert judge(check("a", conclusion, EARLIER), check("a")) == (MET, "1 passed")


def test_only_skipped_or_none_inconclusive():
    assert judge(check("a", "skipped")) == (INCONCLUSIVE, "1 skipped")
    assert judge()[0] is INCONCLUSIVE


def test_merge_rule_judges_each_pull_request_at_its_merge():
    graph = release_graph([pull(7, checks=[check()]), pull(8, checks=[check("lint", "failure")]), pull(9)])
    findings = ChecksPassedBeforeMergeRule().evaluate(graph)
    assert [f.outcome for f in findings] == [MET, NOT_MET, INCONCLUSIVE]
    assert findings[0].statement == (
        "Pull request #7: every check that finished before merge had passed by then (1 passed)"
    )
    assert "lint (failure)" in findings[1].statement
    assert len(findings[0].cited_node_ids) == 2


def test_no_recorded_check_is_not_called_no_check():
    """GitHub removes old check records, so their absence does not prove that nothing ran."""
    finding = ChecksPassedBeforeMergeRule().evaluate(release_graph([pull()]))[0]
    assert "GitHub shows no" in finding.statement
    assert "removes old check records" in finding.statement


def test_release_rule_uses_publish_time():
    def result(*checks):
        return ReleaseChecksPassedRule().evaluate(release_graph(release_checks=checks))[0]

    assert result(check("a", "success", AFTER_MERGE)).outcome is MET
    assert result(check("a"), check("b", "failure", AFTER_MERGE)).outcome is NOT_MET
    late = result(check("a", at=BEFORE_MERGE), check("b", "failure", AFTER_RELEASE))
    assert late.outcome is MET
    assert late.statement.startswith("v1.1.0: every check that finished before release")


def test_check_rules_silent_without_a_release():
    graph = release_graph()
    empty = type(graph)(graph_id="g", created_at=graph.created_at, nodes=(), edges=())
    assert ChecksPassedBeforeMergeRule().evaluate(empty) == []
    assert ReleaseChecksPassedRule().evaluate(empty) == []


def test_jobs_copied_into_a_later_attempt_are_one_run():
    """Re-running only some jobs copies the others: a new id, but the same times. From sigstore/cosign #5254."""
    day = "2025-12-31T"
    first = dict(started=day + "20:36:48Z", at=day + "20:43:26Z")
    runs = [
        check("windows", "failure", day + "20:43:18Z", started=day + "20:36:47Z"),
        check("macos", "cancelled", **first),
        check("ubuntu", "cancelled", **first),
        check("windows", "success", day + "21:21:26Z", started=day + "21:11:48Z"),
        check("macos", "cancelled", **first),
        check("ubuntu", "cancelled", **first),
        check("macos", "success", day + "21:41:32Z", started=day + "21:34:22Z"),
        check("ubuntu", "success", day + "21:38:42Z", started=day + "21:34:22Z"),
        check("windows", "success", day + "21:21:26Z", started=day + "21:11:48Z"),
    ]
    assert judge(*runs) == (MET, "3 passed")


def test_of_two_records_at_the_same_second_the_newer_counts():
    assert judge(check("a", "failure"), check("a", "success")) == (MET, "1 passed")
    nodes = [node("check_status_10", "Check", check("a")), node("check_status_9", "Check", check("a", "failure"))]
    assert judge_checks(nodes, parse_time(MERGED)) == (MET, "1 passed")


def test_merge_rule_does_not_wait_for_the_release():
    def outcome(*checks):
        return ChecksPassedBeforeMergeRule().evaluate(release_graph([pull(checks=checks)]))[0].outcome

    assert outcome(check("a", "failure"), check("a", "success", AFTER_MERGE)) is NOT_MET
    assert outcome(check("a"), check("b", "failure", AFTER_MERGE)) is MET


def test_a_long_list_of_failures_is_shortened():
    summary = judge(*(check(f"job{i}", "failure") for i in range(30)))[1]
    assert summary.startswith("30 did not pass: job0 (failure), ")
    assert summary.endswith("job4 (failure) and 25 more")


def test_an_unfinished_run_that_was_replaced_is_not_mentioned():
    """A run can stay "in progress" for ever after its app started a newer one. From goreleaser #7402."""
    left = check("pages", None, None, started=EARLIER)
    assert judge(left, check("pages")) == (MET, "1 passed")
    assert judge(check("pages"), left) == (MET, "1 passed, 1 not finished")
    assert judge(left, check("pages", group="2")) == (MET, "1 passed, 1 not finished")
    assert judge(left, check("other")) == (MET, "1 passed, 1 not finished")
    assert judge(check("a"), left, left) == (MET, "1 passed, 1 not finished")


def test_only_equal_runs_are_taken_for_copies():
    end = "2026-01-04T00:09:00Z"
    first = check("a", at=end, started="2026-01-04T00:00:00Z")
    assert judge(first, first) == (MET, "1 passed")
    assert judge(first, check("a", at=end, started="2026-01-04T00:01:00Z")) == (MET, "2 passed")
    assert judge(first, check("a", at="2026-01-04T00:08:00Z", started="2026-01-04T00:00:00Z")) == (MET, "2 passed")
    assert judge(first, {**first, "group": "2"}) == (MET, "2 passed")


def test_five_failures_are_all_named():
    assert "more" not in judge(*(check(f"job{i}", "failure") for i in range(5)))[1]


def test_a_later_pass_does_not_hide_a_failure_without_a_finish_time():
    outcome, summary = judge(check("a"), check("b", "failure", None), check("b", "success", AFTER_MERGE))
    assert outcome is INCONCLUSIVE
    assert "1 without a finish time: b (failure)" in summary


def test_the_order_of_the_graph_does_not_decide_which_run_is_newest():
    """GitHub lists the newest run first."""
    newer = node("check_12", "Check", check("pages"))
    older = node("check_11", "Check", check("pages", None, None, started=EARLIER))
    assert judge_checks([newer, older], parse_time(MERGED)) == (MET, "1 passed")
