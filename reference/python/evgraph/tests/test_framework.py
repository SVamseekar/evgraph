from dataclasses import dataclass

from evgraph_core import EvidenceLevel, EvidenceStrength, Finding, Outcome, Reason

from evgraph.framework import group_findings
from evgraph.packs.model import Pack, RuleLink, Task

R, X, F = EvidenceStrength.RECORDED_BY_PLATFORM, EvidenceStrength.CROSS_CHECKED, EvidenceStrength.FOUND_ONLY
MET, NOT_MET, INCONCLUSIVE = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE


@dataclass
class StubRule:
    id: str
    name: str
    evidence_strength: EvidenceStrength


def link(rule_id, counts=True, strength=None):
    return RuleLink(rule_id, counts, "looks for", "basis", strength)


def found(rule_id, outcome, reason=None, id=None):
    return Finding(
        id=id or f"{rule_id}-{outcome.name}",
        rule_id=rule_id,
        level=EvidenceLevel.STRUCTURAL,
        outcome=outcome,
        statement="statement",
        cited_node_ids=("n1",),
        reason=reason,
    )


def grouping(*links, strongest=R, findings=(), strengths=None):
    task = Task("T.1", "title", "statement", "source", "who", 1, strongest, links, None, None, None)
    pack = Pack("demo", "1.0", "Demo Rules", (), (task,), "demo/demo.json")
    strengths = strengths or {}
    rules = [StubRule(each.rule_id, f"Rule {each.rule_id}", strengths.get(each.rule_id, R)) for each in links]
    return group_findings(pack, rules, findings)


def grouped(*parts, **options):
    """The result of one task. `parts` are its rule links and the findings."""
    links = [part for part in parts if isinstance(part, RuleLink)]
    findings = [part for part in parts if isinstance(part, Finding)]
    return grouping(*links, findings=findings, **options).tasks[0]


def test_one_met_finding_is_evidence_and_the_numbers_stay():
    result = grouped(link("a"), found("a", MET), found("a", NOT_MET))
    assert result.strength is R
    assert (len(result.results[0].met), len(result.results[0].not_met)) == (1, 1)


def test_strongest_met_rule_wins():
    result = grouped(link("a"), link("b"), found("a", MET), found("b", MET), strengths={"a": F, "b": R})
    assert result.strength is R


def test_task_limits_the_strength():
    result = grouped(link("a"), found("a", MET), strongest=F)
    assert (result.strength, result.results[0].strength) == (F, R)


def test_link_can_lower_the_strength():
    result = grouped(link("a", strength=X), found("a", MET))
    assert (result.strength, result.results[0].strength) == (X, X)


def test_link_cannot_raise_the_strength():
    assert grouped(link("a", strength=R), found("a", MET), strengths={"a": F}).results[0].strength is F


def test_related_rule_never_counts():
    result = grouped(
        link("a"),
        link("b", counts=False),
        found("a", NOT_MET, Reason.NOT_THERE),
        found("b", MET, Reason.MAY_BE_DELETED),
    )
    assert (result.strength, result.reasons) == (None, (Reason.NOT_THERE,))
    assert len(result.results[1].met) == 1


def test_not_met_and_unknown_are_no_evidence():
    result = grouped(
        link("a"),
        link("b"),
        found("a", NOT_MET, Reason.NOT_THERE),
        found("b", INCONCLUSIVE, Reason.DID_NOT_LOOK),
    )
    assert (result.strength, result.reasons) == (None, (Reason.NOT_THERE, Reason.DID_NOT_LOOK))
    assert len(result.results[1].unknown) == 1


def test_reasons_are_given_once_and_in_the_order_of_the_enum():
    result = grouped(
        link("a"),
        found("a", INCONCLUSIVE, Reason.DID_NOT_LOOK, id="1"),
        found("a", INCONCLUSIVE, Reason.NOT_THERE, id="2"),
        found("a", INCONCLUSIVE, Reason.DID_NOT_LOOK, id="3"),
        found("a", NOT_MET, id="4"),
    )
    assert result.reasons == (Reason.NOT_THERE, Reason.DID_NOT_LOOK)


def test_a_task_with_evidence_has_no_reasons():
    result = grouped(link("a"), found("a", MET), found("a", INCONCLUSIVE, Reason.NOT_THERE))
    assert result.reasons == ()


def test_silent_rule_is_marked():
    result = grouped(link("a"), found("other", MET))
    assert result.results[0].is_silent is True
    assert (result.strength, result.reasons) == (None, ())


def test_task_without_rules_was_not_looked_at():
    result = grouped()
    assert (result.strength, result.reasons) == (None, (Reason.DID_NOT_LOOK,))


def test_task_that_cannot_be_seen_has_no_reasons():
    result = grouped(strongest=None)
    assert (result.strength, result.reasons) == (None, ())


def test_rule_name_is_taken_from_the_rule():
    assert grouped(link("a")).results[0].rule_name == "Rule a"


def test_finding_order_does_not_matter():
    findings = [found("a", MET, id="2"), found("a", MET, id="1"), found("a", NOT_MET, id="3")]
    forward = grouping(link("a"), findings=findings)
    assert grouping(link("a"), findings=findings[::-1]) == forward
    assert [each.id for each in forward.tasks[0].results[0].findings] == ["1", "2", "3"]
