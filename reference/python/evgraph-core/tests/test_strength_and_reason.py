import pytest

from evgraph_core import (
    RES_VERSION,
    EvidenceLevel,
    EvidenceStrength,
    Finding,
    Outcome,
    Reason,
    finding_to_dict,
    rule_strength,
    weakest,
)


class OldRule:
    id = "old"
    name = "Old rule"
    reasoning_class = EvidenceLevel.STRUCTURAL

    def evaluate(self, graph):
        return []


class NewRule(OldRule):
    evidence_strength = EvidenceStrength.FOUND_ONLY


class RuleWithStrength(OldRule):
    id = "acme-signed"

    def __init__(self, strength):
        self.evidence_strength = strength


def make_finding(**extra):
    return Finding(
        id="finding_1",
        rule_id="old",
        level=EvidenceLevel.STRUCTURAL,
        outcome=Outcome.INCONCLUSIVE,
        statement="statement",
        cited_node_ids=("n1",),
        **extra,
    )


def test_strength_is_ordered_strongest_first():
    assert [(s.name, int(s)) for s in EvidenceStrength] == [
        ("RECORDED_BY_PLATFORM", 0),
        ("CROSS_CHECKED", 1),
        ("FOUND_ONLY", 2),
    ]


def test_strength_is_optional_for_a_rule():
    assert rule_strength(OldRule()) is None
    assert rule_strength(NewRule()) is EvidenceStrength.FOUND_ONLY


@pytest.mark.parametrize("strength", ["strong", 0])
def test_wrong_strength_names_the_rule(strength):
    with pytest.raises(TypeError, match="acme-signed"):
        rule_strength(RuleWithStrength(strength))


def test_weakest():
    strong, weak = EvidenceStrength.RECORDED_BY_PLATFORM, EvidenceStrength.FOUND_ONLY
    assert weakest(strong, weak) is weak
    assert weakest(weak, strong) is weak


def test_weakest_needs_a_strength():
    with pytest.raises(ValueError):
        weakest()


def test_reason_values_equal_their_names():
    assert [r.value for r in Reason] == [r.name for r in Reason]
    assert [r.name for r in Reason] == [
        "NOT_THERE",
        "NOT_ALLOWED_TO_LOOK",
        "DID_NOT_LOOK",
        "MAY_BE_DELETED",
    ]


def test_reason_is_serialized_only_when_present():
    assert make_finding().reason is None
    assert "reason" not in finding_to_dict(make_finding())
    assert finding_to_dict(make_finding(reason=Reason.NOT_THERE))["reason"] == "NOT_THERE"


def test_res_version():
    assert RES_VERSION == "0.2"
