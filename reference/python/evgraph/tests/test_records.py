import base64
import json

import pytest

from evgraph.adapters._records import (
    attestation_type,
    branch_rules,
    busiest_branch,
    signature_kind,
    tag_signature_kind,
)


def pull_request(parameters):
    return {"type": "pull_request", "parameters": parameters}


def pr(approvals=1, owners=False, reviewers=None, last_push=False):
    parameters = {
        "required_approving_review_count": approvals,
        "require_code_owner_review": owners,
        "require_last_push_approval": last_push,
    }
    if reviewers is not None:
        parameters["required_reviewers"] = [
            {"file_patterns": ["docs/*"], "minimum_approvals": count} for count in reviewers
        ]
    return pull_request(parameters)


def classic(approvals=0, owners=False, force=False, delete=False):
    return {
        "requiredApprovingReviewCount": approvals,
        "requiresCodeOwnerReviews": owners,
        "allowsForcePushes": force,
        "allowsDeletions": delete,
    }


@pytest.mark.parametrize("bases, expected", [
    ([], "main"),
    (["5.x", "5.x", "main"], "5.x"),
    (["5.x", "main"], "main"),
    (["b", "a"], "a"),
])
def test_branch(bases, expected):
    assert busiest_branch(bases, "main") == expected


@pytest.mark.parametrize("active, enabled, rule, complete, approvals, owners", [
    ([], False, None, True, 0, False),  # both readable, no rule
    ([], True, None, False, 0, False),  # classic protection is on, but not shown
    (None, False, None, False, 0, False),  # rulesets refused
    ([], None, None, False, 0, False),  # branch gone
    ([pr(1)], False, None, True, 1, False),
    ([pr(1), pr(2, True)], False, None, True, 2, True),  # several rulesets: the strictest wins
    ([pr(1)], True, classic(3), True, 3, False),
    ([pr(2)], True, None, False, 2, False),  # incomplete, but a rule was seen
    ([], True, classic(None, None), True, 0, False),  # GitHub leaves the count empty
    ([{"type": "deletion"}, {"type": "copilot_code_review"}], False, None, True, 0, False),
])
def test_rules(active, enabled, rule, complete, approvals, owners):
    found = branch_rules(active, enabled, rule)
    assert (found.complete, found.approvals, found.code_owners) == (complete, approvals, owners)


@pytest.mark.parametrize("active, rule, expected", [
    ([pr(0, reviewers=[1])], None, True),
    ([pr(0), pr(0, reviewers=[0, 2])], None, True),
    ([pr(0, owners=True)], None, True),
    ([pr(0, last_push=True)], None, True),
    ([], classic(owners=True), True),
    ([pr(1, owners=True)], None, True),  # also beside a general count
    ([pr(0)], None, False),
    ([pr(1)], classic(1), False),
    ([pr(0, reviewers=[0])], None, False),
    ([pr(0, reviewers=[])], None, False),
    ([pull_request({"required_approving_review_count": 0, "required_reviewers": None})], None, False),
    (None, None, False),
])
def test_approval_in_some_cases(active, rule, expected):
    assert branch_rules(active, rule is not None, rule).approval_in_some_cases is expected


@pytest.mark.parametrize("active, rule, limits", [
    ([], None, set()),
    ([], classic(force=True, delete=True), set()),
    ([pr(0)], None, {"pull_request"}),
    ([{"type": "merge_queue"}], None, {"pull_request"}),
    ([{"type": "non_fast_forward"}], None, {"blocks_force_push"}),
    ([{"type": "update"}], None, {"blocks_force_push"}),
    ([], classic(force=False, delete=True), {"blocks_force_push"}),
    ([{"type": "deletion"}], None, {"blocks_deletion"}),
    ([], classic(force=True, delete=False), {"blocks_deletion"}),
])
def test_limits(active, rule, limits):
    found = branch_rules(active, rule is not None, rule)
    names = ("pull_request", "blocks_force_push", "blocks_deletion")
    assert {name for name in names if getattr(found, name)} == limits


@pytest.mark.parametrize("active, enabled, rule, expected", [
    ([pr(0)], True, classic(), True),
    ([{"type": "merge_queue"}], None, None, True),
    ([], False, None, False),
    ([], True, classic(), None),  # classic protection asks for 0 approvals with and without a pull request
    ([], True, None, None),
    ([], None, None, None),
    (None, False, None, None),
])
def test_whether_a_pull_request_is_needed(active, enabled, rule, expected):
    assert branch_rules(active, enabled, rule).pull_request is expected


@pytest.mark.parametrize("active, rule", [
    ([pull_request(None)], None),
    ([pull_request({})], None),
    ([pr(None)], None),
    ([pr("1")], None),
    ([pr(True)], None),
    ([], classic("1")),
    ([], {}),
])
def test_a_rule_of_the_wrong_form_is_not_a_rule_without_approvals(active, rule):
    with pytest.raises((KeyError, TypeError)):
        branch_rules(active, rule is not None, rule)


@pytest.mark.parametrize("active, enabled, rule, unclear, complete", [
    ([{"type": "pull_request"}], False, None, True, True),
    ([pr(1), {"type": "pull_request"}], False, None, True, True),
    ([{"type": "pull_request"}], True, None, True, False),  # classic protection is not shown either
    ([pr(1)], False, None, False, True),
    ([{"type": "deletion"}], False, None, False, True),  # has no parameters
    (None, False, None, False, False),
])
def test_a_pull_request_rule_without_parameters_leaves_the_approvals_open(active, enabled, rule, unclear, complete):
    found = branch_rules(active, enabled, rule)
    assert (found.unclear, found.complete) == (unclear, complete)
    if unclear:
        assert found.pull_request is True


def encoded(content):
    return {"bundle": {"dsseEnvelope": {"payload": base64.b64encode(content).decode()}}}


def attestation(predicate):
    return encoded(json.dumps({"predicateType": predicate}).encode())


@pytest.mark.parametrize("value, expected", [
    (attestation("https://slsa.dev/provenance/v1"), "provenance"),
    (attestation("https://spdx.dev/Document/v2.3"), "sbom"),
    (attestation("https://cyclonedx.org/bom"), "sbom"),
    (attestation("https://in-toto.io/attestation/release/v0.2"), "release"),
    (attestation("https://example.org/x"), "other"),
    (attestation(None), None),
    (attestation(["a"]), None),
    ({"bundle": None}, None),
    ({}, None),
    ({"bundle": {"dsseEnvelope": {"payload": "%%%"}}}, None),
    (encoded(b"[]"), None),
    (encoded(b"\xff\xfe"), None),
    (encoded(b"[" * 100_000), None),  # nested too deep to be read
])
def test_attestations(value, expected):
    assert attestation_type(value) == expected


@pytest.mark.parametrize("value, expected", [
    (None, "none"),
    ({"state": "UNSIGNED", "isValid": False, "wasSignedByGitHub": False}, "none"),
    ({"state": "VALID", "isValid": True, "wasSignedByGitHub": True}, "github"),
    ({"state": "VALID", "isValid": True, "wasSignedByGitHub": False}, "person"),
    ({"state": "UNKNOWN_KEY", "isValid": False, "wasSignedByGitHub": False}, "unverified"),
])
def test_signatures(value, expected):
    assert signature_kind(value) == expected


@pytest.mark.parametrize("state", ["GPGVERIFY_UNAVAILABLE", "GPGVERIFY_ERROR", "OCSP_PENDING", "OCSP_ERROR"])
def test_a_check_that_did_not_finish(state):
    """GraphQL writes the state of a commit in capitals, REST the reason for a tag in small letters."""
    assert signature_kind({"state": state, "isValid": False, "wasSignedByGitHub": False}) == "unchecked"
    assert tag_signature_kind({"verified": False, "reason": state.lower()}) == "unchecked"


@pytest.mark.parametrize("verification, expected", [
    ({"verified": True, "reason": "valid"}, "verified"),
    ({"verified": True}, "verified"),
    ({"verified": False, "reason": "unsigned"}, "unsigned"),
    ({"verified": False, "reason": "unknown_key"}, "unverified"),
    ({"verified": False, "reason": "a_new_reason"}, "unverified"),
    ({"verified": False}, "not-said"),  # it can be unsigned
    ({"verified": False, "reason": None}, "not-said"),
    ({"verified": "yes", "reason": "valid"}, "not-said"),
    ({}, "not-said"),
    (None, "not-said"),
])
def test_signature_of_a_tag(verification, expected):
    assert tag_signature_kind(verification) == expected
