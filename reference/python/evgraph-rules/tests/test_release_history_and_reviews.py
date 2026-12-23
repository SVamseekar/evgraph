import pytest

from evgraph_core import EvidenceEdge, EvidenceGraph, EvidenceLevel, Outcome
from evgraph_rules import (
    ApprovalCoversMergedCodeRule,
    ChangeHasPullRequestRule,
    ChangeReviewedBySecondPersonRule,
    ReleaseHistoryContinuousRule,
)
from release_graphs import AFTER_MERGE, NOW, node, pull, release_graph, review

MET = Outcome.EXPECTATION_MET
NOT_MET = Outcome.EXPECTATION_NOT_MET
INCONCLUSIVE = Outcome.INCONCLUSIVE
EARLIER = "2026-01-03T00:00:00Z"


def only(rule, graph):
    findings = rule.evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def judge(*reviews, **attributes):
    return only(ChangeReviewedBySecondPersonRule(), release_graph([pull(reviews=reviews, **attributes)]))


def test_history():
    rule = ReleaseHistoryContinuousRule()
    for status in ("ahead", "identical"):
        finding = only(rule, release_graph(compare_status=status))
        assert finding.outcome is MET
        assert finding.statement == "v1.0.0 is part of v1.1.0's history"
    assert only(rule, release_graph(compare_status="diverged")).outcome is NOT_MET
    assert rule.evaluate(release_graph(previous=False)) == []


def test_comparing_with_a_later_release_is_not_met():
    finding = only(ReleaseHistoryContinuousRule(), release_graph(compare_status="behind"))
    assert finding.outcome is NOT_MET
    assert "v1.1.0 is an earlier point in v1.0.0's history" in finding.statement


def test_diverged_with_matches_says_rewritten():
    rewritten = [(f"r{i}", "s") for i in range(5)]
    statement = only(
        ReleaseHistoryContinuousRule(), release_graph(compare_status="diverged", rewritten=rewritten)
    ).statement
    assert "5 commits match" in statement
    assert "likely rewritten" in statement


def test_one_matching_commit_is_singular():
    graph = release_graph(compare_status="diverged", rewritten=[("r", "s")])
    assert "1 commit matches" in only(ReleaseHistoryContinuousRule(), graph).statement


def test_diverged_without_matches_claims_no_rewrite():
    statement = only(ReleaseHistoryContinuousRule(), release_graph(compare_status="diverged")).statement
    assert "separate lines" in statement
    assert "rewritten" not in statement


def test_one_finding_per_pull_not_per_commit():
    finding = only(ChangeHasPullRequestRule(), release_graph([pull(commits=3)]))
    assert finding.outcome is MET
    assert finding.cited_node_ids[0] == "pull_7"


def test_direct_commit_not_met_and_not_repeated():
    graph = release_graph(commits=[("93354c2ffff", "chore: snapshot")])
    finding = only(ChangeHasPullRequestRule(), graph)
    assert finding.outcome is NOT_MET
    assert finding.statement.startswith('Commit 93354c2 "chore: snapshot": ')
    assert "no pull request" in finding.statement
    assert ChangeReviewedBySecondPersonRule().evaluate(graph) == []


def test_rewritten_commits_give_no_change_finding():
    graph = release_graph(rewritten=[("r", "s")], compare_status="diverged")
    for rule in (ChangeHasPullRequestRule(), ChangeReviewedBySecondPersonRule(), ApprovalCoversMergedCodeRule()):
        assert rule.evaluate(graph) == []


def test_second_person_approval_met():
    finding = judge(review("bob"))
    assert finding.outcome is MET
    assert finding.level is EvidenceLevel.CONSISTENCY
    assert "bob" in finding.statement
    assert len(finding.cited_node_ids) == 2


@pytest.mark.parametrize(
    "given, attributes, reason",
    [
        (review("alice"), {}, "alice approved but is listed as an author"),
        (review("carol"), {"commit_authors": ["alice", "carol"]}, "carol approved but is listed as an author"),
        (review("Alice"), {}, "Alice approved but is listed as an author"),
        (review("Carol"), {"commit_authors": ["carol"]}, "Carol approved but is listed as an author"),
        (review("helper", is_bot=True), {}, "helper approved but is a bot"),
        (review("bob", can_push=False), {}, "bob approved but has no push access now"),
        (review("bob", "DISMISSED"), {}, "a review by bob was dismissed"),
        (review("bob", at=AFTER_MERGE), {}, "bob approved after the merge"),
    ],
    ids=["author", "co-author", "author-case", "co-author-case", "bot", "no-push", "dismissed", "late"],
)
def test_not_a_second_person(given, attributes, reason):
    finding = judge(given, **attributes)
    assert finding.outcome is NOT_MET
    assert reason in finding.statement


def test_approval_at_the_moment_of_the_merge_counts():
    assert judge(review("bob", at="2026-01-05T00:00:00Z")).outcome is MET


def test_later_changes_requested_cancels_approval():
    assert judge(review("bob", at=EARLIER), review("bob", "CHANGES_REQUESTED")).outcome is NOT_MET
    assert judge(review("bob", "CHANGES_REQUESTED"), review("bob", at=EARLIER)).outcome is NOT_MET
    assert judge(review("bob", "CHANGES_REQUESTED", EARLIER), review("bob")).outcome is MET


def test_changes_requested_after_the_merge_keeps_approval():
    assert judge(review("bob"), review("bob", "CHANGES_REQUESTED", AFTER_MERGE)).outcome is MET


def test_later_comment_keeps_approval():
    assert judge(review("bob", at=EARLIER), review("bob", "COMMENTED")).outcome is MET


def test_unknown_author_with_approval_inconclusive():
    assert judge(review("bob"), has_unknown_author=True).outcome is INCONCLUSIVE
    assert judge(has_unknown_author=True).outcome is NOT_MET


def test_approver_who_only_merged_another_branch_into_it_inconclusive():
    """A merge commit can hold changes of its own, so it proves neither side."""
    finding = judge(review("Bob"), merge_authors=["bob"])
    assert finding.outcome is INCONCLUSIVE
    assert "Bob, who also made a merge commit in it" in finding.statement
    assert judge(review("bob"), review("carol"), merge_authors=["bob"]).statement.endswith("by carol")
    assert judge(review("bob"), merge_authors=["bob"], commit_authors=["alice", "bob"]).outcome is NOT_MET


def test_approval_from_a_deleted_account_inconclusive():
    finding = judge(review(None, can_push=False))
    assert finding.outcome is INCONCLUSIVE
    assert "no longer exists" in finding.statement
    assert judge(review(None, can_push=False), review("bob")).outcome is MET
    assert judge(review(None, at=AFTER_MERGE)).outcome is NOT_MET


def test_other_person_merged_is_stated():
    finding = judge(merged_by="bob")
    assert finding.outcome is NOT_MET
    assert "merged by bob" in finding.statement
    for same in ("alice", "Alice", None):
        assert "merged by" not in judge(merged_by=same).statement


def test_approval_covers_last_commit():
    rule = ApprovalCoversMergedCodeRule()

    def outcome(*reviews):
        return only(rule, release_graph([pull(reviews=reviews)])).outcome

    assert outcome(review(on="head")) is MET
    assert outcome(review(on="older")) is NOT_MET
    assert outcome(review("bob", on="older"), review("carol", on="head")) is MET
    assert outcome(review(on=None)) is INCONCLUSIVE
    assert rule.evaluate(release_graph([pull()])) == []
    assert rule.evaluate(release_graph([pull(reviews=[review("alice")])])) == []


def test_merge_commit_authors_do_not_vouch_for_the_merged_code():
    def outcome(*reviews):
        graph = release_graph([pull(reviews=reviews, merge_authors=["bob"])])
        return only(ApprovalCoversMergedCodeRule(), graph).outcome

    assert outcome(review("carol", on="older"), review("bob", on="head")) is NOT_MET
    assert outcome(review("carol", on="head"), review("bob", on="older")) is MET
    assert outcome(review("bob", on="head")) is INCONCLUSIVE
    assert outcome(review("bob", on="older")) is NOT_MET


def test_rules_silent_on_other_graphs():
    graph = EvidenceGraph(
        graph_id="g",
        created_at=NOW,
        nodes=(node("n1", "ModelCard", {}), node("n2", "HumanApproval", {}), node("n3", "DeploymentRecord", {})),
        edges=(EvidenceEdge(source_id="n3", target_id="n2", type="REQUIRES_APPROVAL", observed_at=NOW),),
    )
    for rule in (
        ReleaseHistoryContinuousRule(),
        ChangeHasPullRequestRule(),
        ChangeReviewedBySecondPersonRule(),
        ApprovalCoversMergedCodeRule(),
    ):
        assert rule.evaluate(graph) == []


def test_pull_author_without_commits_of_their_own_is_no_second_person():
    """A backport can hold only other people's commits."""
    assert judge(review("alice"), commit_authors=["carol"]).outcome is NOT_MET


def test_rewritten_commits_are_cited():
    finding = only(ReleaseHistoryContinuousRule(), release_graph(compare_status="diverged", rewritten=[("r", "s")]))
    assert "commit_r" in finding.cited_node_ids
