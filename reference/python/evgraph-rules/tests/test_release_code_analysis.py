from evgraph_core import EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import CodeAnalysisRanOnReleaseRule
from release_graphs import pull, release_graph


def only(rule, graph):
    findings = rule.evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def test_silent_without_the_lookup():
    assert CodeAnalysisRanOnReleaseRule().evaluate(release_graph([pull()])) == []


def test_did_not_look():
    found = only(CodeAnalysisRanOnReleaseRule(), release_graph([pull()], lookups={"code-analysis": "did-not-look"}))
    assert (found.outcome, found.reason) == (Outcome.INCONCLUSIVE, Reason.DID_NOT_LOOK)
    assert found.statement == "Evgraph did not look for a code analysis tool"
    assert found.cited_node_ids == ("release_v1.1.0", "lookup_code-analysis")


def test_not_allowed_to_look():
    found = only(CodeAnalysisRanOnReleaseRule(), release_graph([pull()], lookups={"code-analysis": "not-allowed"}))
    assert (found.outcome, found.reason) == (Outcome.INCONCLUSIVE, Reason.NOT_ALLOWED_TO_LOOK)
    assert found.statement == "Code analysis: GitHub did not show evgraph the workflow runs of the released commit"
    assert found.cited_node_ids == ("release_v1.1.0", "lookup_code-analysis")


def test_states_what_it_is():
    rule = CodeAnalysisRanOnReleaseRule()
    assert (rule.id, rule.name) == ("code-analysis-ran-on-release", "Code analysis ran on the released commit")
    assert rule_strength(rule) is EvidenceStrength.RECORDED_BY_PLATFORM
