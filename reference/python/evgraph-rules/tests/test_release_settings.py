import pytest
from evgraph_core import EvidenceLevel, EvidenceStrength, Outcome, Reason, rule_strength
from evgraph_rules import (
    ApprovalRequiredByBranchRule,
    BranchRuleLimitsChangesRule,
    CodeOwnerReviewRequiredByBranchRule,
    EnvironmentHasProtectionRulesRule,
    PrivateReportingEnabledRule,
    TagRuleLimitsChangesRule,
)
from release_graphs import pull, release_graph

MET, NOT_MET, UNKNOWN = Outcome.EXPECTATION_MET, Outcome.EXPECTATION_NOT_MET, Outcome.INCONCLUSIVE
NOT_THERE, NOT_SHOWN = Reason.NOT_THERE, Reason.NOT_ALLOWED_TO_LOOK
RULES = {
    "approval-required-by-branch-rule": (ApprovalRequiredByBranchRule, "branch-rules"),
    "code-owner-review-required-by-branch-rule": (CodeOwnerReviewRequiredByBranchRule, "branch-rules"),
    "branch-rule-limits-changes": (BranchRuleLimitsChangesRule, "branch-rules"),
    "tag-rule-limits-changes": (TagRuleLimitsChangesRule, "tag-rules"),
    "environment-has-protection-rules": (EnvironmentHasProtectionRulesRule, "environments"),
    "private-reporting-enabled": (PrivateReportingEnabledRule, "private-reporting"),
}
SOME_CASES = "A rule on the branch main asks for an approval in certain cases only"
SOME_CASES_HIDDEN = SOME_CASES + "; GitHub did not show evgraph all rules"
SOME_CASES_UNCLEAR = SOME_CASES + "; GitHub did not say how many approvals another rule asks for"
ONLY_PULL_REQUESTS = "A rule on the branch main asks for a pull request, but GitHub did not say whether it asks for "
HIDDEN = "Branch main: GitHub did not show evgraph all rules, so it could not tell whether "


def only(rule, graph):
    findings = rule.evaluate(graph)
    assert len(findings) == 1
    return findings[0]


def rules(result="looked", **more):
    return {"branch-rules": {"result": result, "branch": "main", "approvals": 0, "approval_in_some_cases": False,
                             "code_owners": False, "pull_request": False, "blocks_force_push": False,
                             "blocks_deletion": False, "as_of": "scan", **more}}


def tags(*types, result="looked"):
    shown = {} if result != "looked" else {"types": list(types)}
    return {"tag-rules": {"result": result, **shown, "as_of": "scan"}}


def environments(count=0, *protected, unclear=0, result="looked"):
    shown = {} if result == "not-allowed" else {
        "count": count, "protected": [list(each) for each in protected], "unclear": unclear}
    return {"environments": {"result": result, **shown, "as_of": "scan"}}


def reporting(enabled=None, result="looked"):
    shown = {} if enabled is None else {"enabled": enabled}
    return {"private-reporting": {"result": result, **shown, "as_of": "scan"}}


def check(rule_class, lookup, outcome, reason, statement):
    found = only(rule_class(), release_graph([pull()], lookups=lookup))
    assert (found.outcome, found.reason, found.statement) == (outcome, reason, statement)
    assert found.cited_node_ids == ("release_v1.1.0", f"lookup_{next(iter(lookup))}")


@pytest.mark.parametrize("lookup, outcome, reason, statement", [
    (rules(approvals=1), MET, None, "A rule on the branch main asks for 1 approval before a merge"),
    (rules(branch="trunk", approvals=2, approval_in_some_cases=True), MET, None,
     "A rule on the branch trunk asks for 2 approvals before a merge"),
    (rules("not-allowed", approvals=1), MET, None, "A rule on the branch main asks for 1 approval before a merge"),
    (rules(approval_in_some_cases=True), UNKNOWN, None, SOME_CASES),
    (rules("not-allowed", approval_in_some_cases=True), UNKNOWN, None, SOME_CASES_HIDDEN),
    (rules("unclear", pull_request=True, approval_in_some_cases=True), UNKNOWN, None, SOME_CASES_UNCLEAR),
    (rules("unclear", pull_request=True), UNKNOWN, None, ONLY_PULL_REQUESTS + "an approval"),
    (rules("unclear", pull_request=True, approvals=1), MET, None,
     "A rule on the branch main asks for 1 approval before a merge"),
    (rules("not-allowed", pull_request=True), UNKNOWN, NOT_SHOWN, HIDDEN + "an approval is required"),
    (rules(pull_request=True), NOT_MET, NOT_THERE, "No rule on the branch main asks for an approval before a merge"),
    (rules("not-allowed"), UNKNOWN, NOT_SHOWN, HIDDEN + "an approval is required"),
])
def test_required_approval(lookup, outcome, reason, statement):
    check(ApprovalRequiredByBranchRule, lookup, outcome, reason, statement)


@pytest.mark.parametrize("lookup, outcome, reason, statement", [
    (rules(code_owners=True), MET, None, "A rule on the branch main asks for a review by a code owner"),
    (rules("not-allowed", branch="trunk", code_owners=True), MET, None,
     "A rule on the branch trunk asks for a review by a code owner"),
    (rules("unclear", pull_request=True, code_owners=True), MET, None,
     "A rule on the branch main asks for a review by a code owner"),
    (rules("unclear", pull_request=True, approvals=1), UNKNOWN, None,
     ONLY_PULL_REQUESTS + "a review by a code owner"),
    (rules(approvals=2), NOT_MET, NOT_THERE, "No rule on the branch main asks for a review by a code owner"),
    (rules("not-allowed", approvals=2), UNKNOWN, NOT_SHOWN, HIDDEN + "a review by a code owner is required"),
])
def test_required_code_owner_review(lookup, outcome, reason, statement):
    check(CodeOwnerReviewRequiredByBranchRule, lookup, outcome, reason, statement)


@pytest.mark.parametrize("lookup, outcome, reason, statement", [
    (rules(branch="trunk", approvals=1, pull_request=True, blocks_force_push=True, blocks_deletion=True), MET, None,
     "Rules on the branch trunk: 1 approval before a merge, no force push, no deletion"),
    (rules("not-allowed", approvals=2), MET, None, "Rules on the branch main: 2 approvals before a merge"),
    (rules(pull_request=True, code_owners=True, approval_in_some_cases=True), MET, None,
     "Rules on the branch main: changes only by pull request"),
    (rules(code_owners=True, approval_in_some_cases=True), MET, None,
     "Rules on the branch main: a review by a code owner for files that have one"),
    (rules(blocks_force_push=True, approval_in_some_cases=True), MET, None,
     "Rules on the branch main: no force push"),
    (rules("not-allowed", blocks_deletion=True), MET, None, "Rules on the branch main: no deletion"),
    (rules(approval_in_some_cases=True), UNKNOWN, None, SOME_CASES),
    (rules("not-allowed", approval_in_some_cases=True), UNKNOWN, None, SOME_CASES_HIDDEN),
    (rules("unclear", pull_request=True), MET, None, "Rules on the branch main: changes only by pull request"),
    (rules(), NOT_MET, NOT_THERE, "No rule on the branch main asks for an approval, or blocks a force push or deletion"),
    (rules("not-allowed"), UNKNOWN, NOT_SHOWN, HIDDEN + "changes are limited"),
    (rules(pull_request=None), NOT_MET, NOT_THERE,
     "No rule on the branch main asks for an approval, or blocks a force push or deletion"),
])
def test_branch_rule_limits_changes(lookup, outcome, reason, statement):
    check(BranchRuleLimitsChangesRule, lookup, outcome, reason, statement)


@pytest.mark.parametrize("lookup, outcome, reason, statement", [
    (tags("DELETION", "UPDATE"), MET, None, "Rules on the tag v1.1.0: no update, no deletion"),
    (tags("CREATION", "NON_FAST_FORWARD"), MET, None, "Rules on the tag v1.1.0: no force push"),
    (tags(), NOT_MET, NOT_THERE, "No rule on tags in this repository"),
    (tags("CREATION", "REQUIRED_SIGNATURES"), NOT_MET, NOT_THERE,
     "No rule on the tag v1.1.0 blocks its update, its deletion or a force push"),
    (tags(result="not-allowed"), UNKNOWN, NOT_SHOWN,
     "Evgraph could not tell whether a rule applies to the tag v1.1.0"),
    (tags(result="unclear"), UNKNOWN, None, "Evgraph could not tell whether a rule applies to the tag v1.1.0"),
])
def test_tag_rule_limits_changes(lookup, outcome, reason, statement):
    check(TagRuleLimitsChangesRule, lookup, outcome, reason, statement)


REVIEWERS = ["required_reviewers"]


@pytest.mark.parametrize("lookup, outcome, reason, statement", [
    (environments(6, ("gh-acceptance-testing", REVIEWERS), ("live", ["branch_policy", "wait_timer"]),
                  ("qa", ["a_new_rule", "another_new_rule"])), MET, None,
     "3 of 6 deployment environments have protection rules: gh-acceptance-testing (required reviewers), "
     "live (limit on branches or tags, wait timer) and qa (another rule)"),
    (environments(5, *((name, REVIEWERS) for name in "abcd")), MET, None,
     "4 of 5 deployment environments have protection rules: a (required reviewers), b (required reviewers), "
     "c (required reviewers) and 1 more"),
    (environments(2, ("live", REVIEWERS)), MET, None,
     "1 of 2 deployment environments has protection rules: live (required reviewers)"),
    (environments(1, ("live", REVIEWERS)), MET, None,
     "1 of 1 deployment environment has protection rules: live (required reviewers)"),
    (environments(3, ("a", REVIEWERS), ("b", REVIEWERS), unclear=1), MET, None,
     "2 of 3 deployment environments have protection rules: a (required reviewers) and b (required reviewers); "
     "for 1 environment GitHub did not say whether it has any"),
    (environments(4, ("a", REVIEWERS), unclear=2), MET, None,
     "1 of 4 deployment environments has protection rules: a (required reviewers); "
     "for 2 environments GitHub did not say whether they have any"),
    (environments(3, unclear=1), UNKNOWN, None,
     "GitHub did not say for 1 of 3 deployment environments whether it has protection rules"),
    (environments(3, unclear=3), UNKNOWN, None,
     "GitHub did not say for 3 of 3 deployment environments whether they have protection rules"),
    (environments(1, unclear=1), UNKNOWN, None,
     "GitHub did not say whether the only deployment environment has protection rules"),
    (environments(8), NOT_MET, NOT_THERE,
     "None of the 8 deployment environments has required reviewers, a wait timer or a limit on branches or tags"),
    (environments(1), NOT_MET, NOT_THERE,
     "The only deployment environment has no required reviewers, wait timer or limit on branches or tags"),
    (environments(0), NOT_MET, NOT_THERE, "The repository has no deployment environments"),
    (environments(result="not-allowed"), UNKNOWN, NOT_SHOWN,
     "GitHub did not show evgraph the deployment environments"),
])
def test_environment_protection(lookup, outcome, reason, statement):
    check(EnvironmentHasProtectionRulesRule, lookup, outcome, reason, statement)


@pytest.mark.parametrize("lookup, outcome, reason, statement", [
    (reporting(True), MET, None, "Private vulnerability reporting is switched on"),
    (reporting(False), NOT_MET, NOT_THERE, "Private vulnerability reporting is switched off"),
    (reporting(result="not-allowed"), UNKNOWN, NOT_SHOWN,
     "GitHub did not show evgraph whether private vulnerability reporting is switched on"),
])
def test_private_reporting(lookup, outcome, reason, statement):
    check(PrivateReportingEnabledRule, lookup, outcome, reason, statement)


@pytest.mark.parametrize("rule_id", RULES)
def test_rule_identity_and_silence_without_its_lookup(rule_id):
    rule_class, place = RULES[rule_id]
    rule = rule_class()
    assert (rule.id, rule.reasoning_class) == (rule_id, EvidenceLevel.CONSISTENCY)
    assert rule_strength(rule) == EvidenceStrength.RECORDED_BY_PLATFORM
    others = {"branch-rules": rules(), "tag-rules": tags(), "environments": environments(),
              "private-reporting": reporting(True)}
    lookups = {name: value[name] for name, value in others.items() if name != place}
    assert rule.evaluate(release_graph([pull()], lookups=lookups)) == []
