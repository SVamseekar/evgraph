import pytest
from evgraph_core import EvidenceLevel, EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import BuildToolUpdateMergedRule, DependencyUpdateMergedRule
from release_graphs import pull, release_graph

LOOKED = {"updates": "looked"}
OTHER_WAYS = "Evgraph does not recognize updates made in other ways"
RULES = [(DependencyUpdateMergedRule, "components"), (BuildToolUpdateMergedRule, "workflows")]


def update(number, *kinds, by="Dependabot", incomplete=False):
    more = {"update_files_incomplete": True} if incomplete else {}
    return pull(number, update_by=by, update_kinds=list(kinds), **more)


def only(rule_class, *pulls):
    findings = rule_class().evaluate(release_graph(pulls, lookups=LOOKED))
    assert len(findings) == 1
    return findings[0]


@pytest.mark.parametrize("rule_class, kind", RULES)
@pytest.mark.parametrize("bots, statement", [
    (["Dependabot"], "1 merged pull request by Dependabot updates {}, by the names of its files: #1"),
    (["Renovate"] * 2, "2 merged pull requests by Renovate update {}, by the names of their files: #1 and #2"),
    (["Dependabot"] * 5,
     "5 merged pull requests by Dependabot update {}, by the names of their files: #1, #2, #3 and 2 more"),
    (["Renovate", "Dependabot"],
     "2 merged pull requests by Dependabot and Renovate update {}, by the names of their files: #1 and #2"),
])
def test_merged_updates(rule_class, kind, bots, statement):
    updates = [update(number, kind, by=bot) for number, bot in enumerate(bots, start=1)]
    other = "workflows" if kind == "components" else "components"
    found = only(rule_class, pull(90), update(91, other), update(92), *reversed(updates))
    assert (found.outcome, found.reason, found.statement) == (Outcome.EXPECTATION_MET, None, statement.format(kind))
    assert found.cited_node_ids == ("release_v1.1.0", *(f"pull_{number}" for number in range(1, len(bots) + 1)))


@pytest.mark.parametrize("rule_class, kind", RULES)
@pytest.mark.parametrize("pulls, names, end, cited", [
    ([], "its files", "", ["lookup_updates"]),
    ([pull(1), update(2)], "its files", "", ["lookup_updates"]),
    ([update(15, incomplete=True), update(2)], "the files that evgraph saw",
     ". Evgraph did not see all files of #15", ["pull_15"]),
    ([update(number, incomplete=True) for number in (1, 2, 3, 4)], "the files that evgraph saw",
     ". Evgraph did not see all files of #1, #2, #3 and 1 more", ["pull_1", "pull_2", "pull_3", "pull_4"]),
])
def test_no_merged_update(rule_class, kind, pulls, names, end, cited):
    found = only(rule_class, *pulls)
    assert (found.outcome, found.reason) == (Outcome.INCONCLUSIVE, Reason.DID_NOT_LOOK)
    assert found.statement == (
        f"No merged pull request of this release by Dependabot or Renovate updates {kind}, by the names of {names}. "
        f"{OTHER_WAYS}{end}"
    )
    assert found.cited_node_ids == ("release_v1.1.0", *cited)


def test_an_update_with_unseen_files_still_counts():
    found = only(DependencyUpdateMergedRule, update(1, "components", incomplete=True))
    assert found.outcome is Outcome.EXPECTATION_MET


@pytest.mark.parametrize("rule_id, rule_class", [
    ("dependency-update-merged", DependencyUpdateMergedRule),
    ("build-tool-update-merged", BuildToolUpdateMergedRule),
])
def test_rule_identity_and_silence_without_its_lookup(rule_id, rule_class):
    rule = rule_class()
    assert (rule.id, rule.reasoning_class) == (rule_id, EvidenceLevel.CONSISTENCY)
    assert rule_strength(rule) == EvidenceStrength.RECORDED_BY_PLATFORM
    assert rule.evaluate(release_graph([update(1, "components", "workflows")])) == []
