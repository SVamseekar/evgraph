import pytest

from evgraph_rules.approval_precedes_deployment import ApprovalPrecedesDeploymentRule
from evgraph_rules.dataset_manifest_complete import DatasetManifestCompleteRule

from evgraph.discovery import check_rule_ids, discover_rules


def test_discover_rules_finds_both_reference_rules():
    rules = discover_rules()
    rule_types = {type(r) for r in rules}
    assert ApprovalPrecedesDeploymentRule in rule_types
    assert DatasetManifestCompleteRule in rule_types


def test_discovered_rules_are_instantiated():
    rules = discover_rules()
    for rule in rules:
        assert hasattr(rule, "id")
        assert hasattr(rule, "reasoning_class")
        assert callable(rule.evaluate)


def test_check_rule_ids_accepts_known_and_names_unknown():
    check_rule_ids([])
    check_rule_ids(["change-has-pull-request"])
    with pytest.raises(ValueError) as error:
        check_rule_ids(["change-has-pull-request", "change-has-pull-reqest"])
    assert "unknown rule id: change-has-pull-reqest." in str(error.value)
    assert "release-checks-passed" in str(error.value)
