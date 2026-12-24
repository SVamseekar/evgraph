import pytest

from evgraph_core import (
    EvidenceEdge,
    EvidenceGraph,
    EvidenceLevel,
    EvidenceStrength,
    Outcome,
    Reason,
    rule_strength,
)
from evgraph_rules import (
    ApprovalCoversMergedCodeRule,
    ChangeHasPullRequestRule,
    ChangeReviewedBySecondPersonRule,
    ChecksPassedBeforeMergeRule,
    ReleaseChecksPassedRule,
    ReleaseHistoryContinuousRule,
)
from release_graphs import AFTER_MERGE, NOW, check, node, pull, release_graph, review

MET = Outcome.EXPECTATION_MET
NOT_MET = Outcome.EXPECTATION_NOT_MET
INCONCLUSIVE = Outcome.INCONCLUSIVE
EARLIER = "2026-01-03T00:00:00Z"
CHANGE_RULES = (
    ChangeHasPullRequestRule,
    ChangeReviewedBySecondPersonRule,
    ApprovalCoversMergedCodeRule,
    ChecksPassedBeforeMergeRule,
)
RELEASE_RULES = (ReleaseHistoryContinuousRule, *CHANGE_RULES, ReleaseChecksPassedRule)
LOOKUPS = {place: "looked" for place in ("changes", "reviews", "checks")}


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
    assert only(rule, release_graph(previous=False)).outcome is INCONCLUSIVE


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


def test_direct_commit_not_met():
    graph = release_graph(commits=[("93354c2ffff", "chore: snapshot")])
    finding = only(ChangeHasPullRequestRule(), graph)
    assert finding.outcome is NOT_MET
    assert finding.statement.startswith('Commit 93354c2 "chore: snapshot": ')
    assert "no pull request" in finding.statement
    assert finding.reason is Reason.NOT_THERE
    second = only(ChangeReviewedBySecondPersonRule(), graph)
    assert second.statement == (
        'Commit 93354c2 "chore: snapshot": no pull request linked by GitHub and merged before the release, '
        "so no approval can be counted"
    )
    assert (second.outcome, second.reason) == (NOT_MET, Reason.NOT_THERE)
    assert second.cited_node_ids == ("commit_93354c2ffff",)


def test_rewritten_commits_are_not_changes():
    graph = release_graph(rewritten=[("r", "s")], compare_status="diverged")
    for rule in CHANGE_RULES:
        assert only(rule(), graph).cited_node_ids == ("release_v1.1.0",)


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
    for reviews in ([], [review("alice")], [review("bob", can_push=False)], [review(None, at=AFTER_MERGE)]):
        finding = only(rule, release_graph([pull(reviews=reviews)]))
        assert finding.outcome is NOT_MET
        assert finding.reason is Reason.NOT_THERE
        assert finding.statement == (
            "v1.1.0: no change has an approval before merge from a second person who can push"
        )
        assert finding.cited_node_ids == ("release_v1.1.0",)


def test_approval_from_a_deleted_account_may_cover_the_merged_code():
    gone = pull(7, reviews=[review(None, can_push=False)])
    graph = release_graph([gone, pull(8)], lookups=LOOKUPS)
    finding = only(ApprovalCoversMergedCodeRule(), graph)
    assert (finding.outcome, finding.reason) == (INCONCLUSIVE, None)
    assert finding.statement == (
        "v1.1.0: an approval before merge is by an account that no longer exists, "
        "so this may not be a second person"
    )
    assert finding.cited_node_ids[0] == "release_v1.1.0"
    assert [cited.startswith("review_") for cited in finding.cited_node_ids[1:]] == [True]
    known = release_graph([gone, pull(8, reviews=[review()])])
    assert only(ApprovalCoversMergedCodeRule(), known).outcome is MET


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


@pytest.mark.parametrize("rule", CHANGE_RULES)
@pytest.mark.parametrize(
    "graph, detail",
    [
        (release_graph(), "no changes since v1.0.0"),
        (release_graph(compare_status="identical"), "no changes since v1.0.0"),
        (release_graph(compare_status="behind"), "no changes that are not already in v1.0.0"),
        (release_graph(compare_status="diverged"), "no changes that are not already in v1.0.0"),
        (
            release_graph(rewritten=[("r", "s")], compare_status="diverged"),
            "no changes that are not already in v1.0.0",
        ),
        (release_graph(compare_status="odd"), "no changes that are not already in v1.0.0"),
    ],
)
def test_release_without_changes_is_answered(rule, graph, detail):
    found = only(rule(), graph)
    assert (found.outcome, found.reason) == (NOT_MET, Reason.NOT_THERE)
    assert found.statement == f"v1.1.0: {detail}"


@pytest.mark.parametrize("rule", CHANGE_RULES)
def test_first_release_without_changes_names_no_other_release(rule):
    assert only(rule(), release_graph(previous=False)).statement == "v1.1.0: no changes were found"


def test_direct_commit_has_no_second_person():
    graph = release_graph([pull(reviews=[review()])], commits=[("93354c2ffff", "chore")])
    outcomes = [f.outcome for f in ChangeReviewedBySecondPersonRule().evaluate(graph)]
    assert outcomes == [MET, NOT_MET]


def test_no_approval_and_no_pull_request_are_answered():
    assert only(ApprovalCoversMergedCodeRule(), release_graph([pull()])).reason is Reason.NOT_THERE
    found = only(ChecksPassedBeforeMergeRule(), release_graph(commits=[("c", "s")]))
    assert (found.outcome, found.reason) == (NOT_MET, Reason.NOT_THERE)
    assert found.statement == (
        "v1.1.0: no change came through a pull request linked by GitHub and merged before the release"
    )


def test_no_checks_may_be_deleted():
    assert only(ReleaseChecksPassedRule(), release_graph()).reason is Reason.MAY_BE_DELETED
    assert only(ChecksPassedBeforeMergeRule(), release_graph([pull()])).reason is Reason.MAY_BE_DELETED


@pytest.mark.parametrize("status", ["odd", None])
def test_unknown_comparison_result_is_not_called_not_compared(status):
    found = only(ReleaseHistoryContinuousRule(), release_graph(compare_status=status))
    assert (found.outcome, found.reason) == (INCONCLUSIVE, None)
    assert found.statement == "GitHub gave no known result for comparing v1.1.0 with v1.0.0"
    assert found.cited_node_ids == ("release_v1.1.0", "release_v1.0.0")


def test_release_that_was_not_compared_is_answered():
    found = only(ReleaseHistoryContinuousRule(), release_graph(previous=False))
    assert (found.outcome, found.reason) == (INCONCLUSIVE, Reason.DID_NOT_LOOK)
    assert found.statement == "v1.1.0 was not compared with an earlier release"
    assert found.cited_node_ids == ("release_v1.1.0",)


def test_all_release_rules_state_their_strength():
    for rule in RELEASE_RULES:
        assert rule_strength(rule()) is EvidenceStrength.RECORDED_BY_PLATFORM


@pytest.mark.parametrize(
    "rule, graph, cited",
    [
        (ChangeHasPullRequestRule, release_graph(lookups=LOOKUPS), ("release_v1.1.0", "lookup_changes")),
        (
            ChangeHasPullRequestRule,
            release_graph(commits=[("c", "s")], lookups=LOOKUPS),
            ("commit_c", "lookup_changes"),
        ),
        (ChangeReviewedBySecondPersonRule, release_graph(lookups=LOOKUPS), ("release_v1.1.0", "lookup_reviews")),
        (
            ChangeReviewedBySecondPersonRule,
            release_graph(commits=[("c", "s")], lookups=LOOKUPS),
            ("commit_c", "lookup_reviews"),
        ),
        (ChangeReviewedBySecondPersonRule, release_graph([pull()], lookups=LOOKUPS), ("pull_7", "lookup_reviews")),
        (ApprovalCoversMergedCodeRule, release_graph(lookups=LOOKUPS), ("release_v1.1.0", "lookup_reviews")),
        (ApprovalCoversMergedCodeRule, release_graph([pull()], lookups=LOOKUPS), ("release_v1.1.0", "lookup_reviews")),
        (ChecksPassedBeforeMergeRule, release_graph(lookups=LOOKUPS), ("release_v1.1.0", "lookup_checks")),
        (
            ChecksPassedBeforeMergeRule,
            release_graph(commits=[("c", "s")], lookups=LOOKUPS),
            ("release_v1.1.0", "lookup_checks"),
        ),
        (ChecksPassedBeforeMergeRule, release_graph([pull()], lookups=LOOKUPS), ("pull_7", "lookup_checks")),
        (ReleaseChecksPassedRule, release_graph(lookups=LOOKUPS), ("release_v1.1.0", "lookup_checks")),
        (ReleaseHistoryContinuousRule, release_graph(previous=False, lookups=LOOKUPS), ("release_v1.1.0",)),
    ],
)
def test_missing_evidence_cites_where_it_was_looked_for(rule, graph, cited):
    assert only(rule(), graph).cited_node_ids == cited


def test_lookup_is_cited_after_the_reviews_that_do_not_count():
    graph = release_graph([pull(reviews=[review("alice")])], lookups=LOOKUPS)
    cited = only(ChangeReviewedBySecondPersonRule(), graph).cited_node_ids
    assert cited[0] == "pull_7"
    assert cited[1].startswith("review_")
    assert cited[2:] == ("lookup_reviews",)


@pytest.mark.parametrize(
    "rule, graph",
    [
        (ReleaseHistoryContinuousRule, release_graph(compare_status="diverged", lookups=LOOKUPS)),
        (
            ChangeReviewedBySecondPersonRule,
            release_graph([pull(reviews=[review()], has_unknown_author=True)], lookups=LOOKUPS),
        ),
        (
            ChangeReviewedBySecondPersonRule,
            release_graph([pull(reviews=[review(None, can_push=False)])], lookups=LOOKUPS),
        ),
        (ApprovalCoversMergedCodeRule, release_graph([pull(reviews=[review(on="older")])], lookups=LOOKUPS)),
        (ApprovalCoversMergedCodeRule, release_graph([pull(reviews=[review(on=None)])], lookups=LOOKUPS)),
        (
            ChecksPassedBeforeMergeRule,
            release_graph([pull(checks=[check(conclusion="failure")])], lookups=LOOKUPS),
        ),
        (ReleaseChecksPassedRule, release_graph(release_checks=[check(conclusion="skipped")], lookups=LOOKUPS)),
    ],
)
def test_a_record_that_was_read_needs_no_reason(rule, graph):
    found = only(rule(), graph)
    assert found.outcome is not MET
    assert found.reason is None
    assert not any(cited.startswith("lookup_") for cited in found.cited_node_ids)
