import base64
import json

import pytest
from growth import read_fast

from evgraph.adapters._records import (
    attestation_type,
    branch_rules,
    busiest_branch,
    comparable,
    database_says,
    fixed_versions,
    handled,
    package_names,
    signature_kind,
    tag_signature_kind,
    tag_versions,
    update_kinds,
    updater,
    versions,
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


def classic(approvals=0, owners=False, force=False, delete=False, checks=()):
    return {
        "requiredStatusCheckContexts": None if checks is None else list(checks),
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


def checks_rule(*names):
    required = [{"context": name, "integration_id": 15368} for name in names]
    return {"type": "required_status_checks", "parameters": {"required_status_checks": required}}


def scanning_rule(*tools):
    return {"type": "code_scanning", "parameters": {"code_scanning_tools": [{"tool": tool} for tool in tools]}}


@pytest.mark.parametrize("active, rule, checks, tools", [
    ([], None, (), ()),
    ([], classic(), (), ()),
    ([checks_rule("scan"), scanning_rule("CodeQL")], classic(checks=["lint", "scan"]), ("lint", "scan"), ("CodeQL",)),
    ([checks_rule("b", "a"), checks_rule("a", "c")], None, ("a", "b", "c"), ()),
    ([scanning_rule("Trivy", "CodeQL"), scanning_rule("CodeQL")], None, (), ("CodeQL", "Trivy")),
    ([checks_rule(), scanning_rule()], None, (), ()),
    (None, classic(checks=["scan"]), ("scan",), ()),  # rulesets refused, classic protection shown
])
def test_required_checks_come_from_both_systems(active, rule, checks, tools):
    found = branch_rules(active, rule is not None, rule)
    assert (found.required_checks, found.code_scanning_tools, found.checks_unclear) == (checks, tools, False)


def test_required_checks_of_rulesets_stay_when_classic_protection_is_hidden():
    found = branch_rules([checks_rule("scan")], True, None)
    assert (found.required_checks, found.complete) == (("scan",), False)


@pytest.mark.parametrize("active, rule", [
    ([{"type": "required_status_checks"}], None),
    ([{"type": "code_scanning"}], None),
    ([{"type": "required_status_checks", "parameters": {}}], None),
    ([{"type": "code_scanning", "parameters": {}}], None),
    ([{"type": "workflows"}], None),
    ([{"type": "workflows", "parameters": {"workflows": [{"path": ".github/workflows/scan.yml"}]}}], None),
])
def test_checks_that_github_does_not_name(active, rule):
    found = branch_rules([*active, checks_rule("scan")], rule is not None, rule)
    assert (found.checks_unclear, found.required_checks, found.unclear) == (True, ("scan",), False)


def test_required_checks_that_classic_protection_does_not_list():
    """GitHub sends an empty list where no check is required, so null is not "none"."""
    found = branch_rules([checks_rule("scan")], True, classic(checks=None))
    assert (found.checks_hidden, found.checks_unclear, found.complete) == (True, False, True)
    assert found.required_checks == ("scan",)
    assert branch_rules([], True, classic()).checks_hidden is False
    assert branch_rules([], False, None).checks_hidden is False


def test_a_pull_request_rule_without_parameters_says_nothing_about_checks():
    assert branch_rules([{"type": "pull_request"}], False, None).checks_unclear is False


@pytest.mark.parametrize("active, rule", [
    *(([{"type": kind, "parameters": parameters}], None)
      for kind, name, key in (("required_status_checks", "required_status_checks", "context"),
                              ("code_scanning", "code_scanning_tools", "tool"))
      for parameters in (None, [], "x", {name: None}, {name: "x"}, {name: {}}, {name: [None]}, {name: ["x"]},
                         {name: [{}]}, {name: [{key: None}]}, {name: [{key: 5}]})),
    ([], {key: value for key, value in classic().items() if key != "requiredStatusCheckContexts"}),
    ([], {**classic(), "requiredStatusCheckContexts": "scan"}),
    ([], classic(checks=[None])),
    ([], classic(checks=[5])),
])
def test_required_checks_of_the_wrong_form(active, rule):
    with pytest.raises((KeyError, TypeError)):
        branch_rules(active, rule is not None, rule)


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


@pytest.mark.parametrize(
    "text, expected",
    [
        ("2.2.5, 2.3.2", ("2.2.5", "2.3.2")),
        ("v3.0.6, v2.6.3", ("3.0.6", "2.6.3")),
        (">= 1.2.0", ("1.2.0",)),
        ("1.0.0-rc.1", ("1.0.0-rc.1",)),
        ("", ()),
        (None, ()),
        ("none", ()),
        ("5.x", ()),
        ("2.0.0.", ("2.0.0",)),
        ("Fixed in 1.0.0-rc.1.", ("1.0.0-rc.1",)),
        ("1.0.0-rc.1-, 1.0.0-rc.1+", ("1.0.0-rc.1",)),
        ("1.2.3 1.2.3", ("1.2.3",)),
        ("jo@1.2.3.4", ("1.2.3.4",)),
        # A number with another number behind it is read whole.
        ("7.1.2-33", ("7.1.2-33",)),
        ("7.1.2-33, 6.9.13-60", ("7.1.2-33", "6.9.13-60")),
        ("v1.2.3-4.", ("1.2.3-4",)),
        ("7.1.2-33.1", ("7.1.2-33.1",)),
        ("1.2.3-4-gabc 2.0.0-5.el8 1.2.3+7", ("1.2.3-4-gabc", "2.0.0-5.el8", "1.2.3+7")),
        # Signs before a number that leave it a fixed version.
        (">= 9.9.9", ("9.9.9",)),
        ("≥1.2.3 => 1.2.4 =1.2.5 ^1.2.6 ~1.2.7", ("1.2.3", "1.2.4", "1.2.5", "1.2.6", "1.2.7")),
        ("1.2.3 -> 1.2.4", ("1.2.3", "1.2.4")),
        # Behind these signs it is none.
        (">=1.0.5 <1.1.0 || >=1.1.4", ("1.0.5", "1.1.4")),
        ("≥1.2.3 <1.3.0, ≥1.4.1", ("1.2.3", "1.4.1")),
        ("≤1.2.3 and ≥1.2.5", ("1.2.5",)),
        ("< 1.1, <v1.2, <=1.3, <= v1.4, < = 1.5, ≤ 1.6, 1.7", ("1.7",)),
        ("< 1.1.0", ()),
        ("> 1.1.0", ()),
        # Nothing is shortened to a number that the text does not name.
        ("1.2.x", ()),
        ("1.2.X, 1.3.0", ("1.3.0",)),
        ("1.2x", ()),
        ("1.2.*", ()),
        ("1.2.?", ()),
        ("9.9.?.", ()),
        ("1.2.3_1", ()),
        ("1.2.3-1.2.9", ()),
        ("1.2-1.3", ()),
        ("1.2.3~4", ()),
        ("1.2.…", ()),
        ("N/A", ()),
        ("c9e9cb9", ()),
        ("Pillow 9.9.9", ("9.9.9",)),
        ("v1.2.3 or v1.2.4", ("1.2.3", "1.2.4")),
        ("2.5.3.beta2", ("2.5.3.beta2",)),
        ("17.0.0-latest.1", ("17.0.0-latest.1",)),
        ("11.6.0, 11.5.2-security-01", ("11.6.0", "11.5.2-security-01")),
        ("15.0.0-canary.1", ("15.0.0-canary.1",)),
        ("1.2.3-linux", ("1.2.3-linux",)),
    ],
)
def test_versions_are_read_from_free_text(text, expected):
    assert versions(text) == expected


@pytest.mark.parametrize(
    "version, expected",
    [
        ("1.2", "1.2"),
        ("1.2.0", "1.2"),
        ("1.2.0.0", "1.2"),
        ("1.0.0", "1"),
        ("0.0", "0"),
        ("1.20", "1.20"),
        ("1.0.2", "1.0.2"),
        ("1.2.0-rc.1", "1.2-rc.1"),
        ("1.2-rc.0", "1.2-rc.0"),
        ("7.1.0-33", "7.1-33"),
        ("7.1.2-0", "7.1.2-0"),
    ],
)
def test_zeros_at_the_end_of_a_number_do_not_matter(version, expected):
    assert comparable(version) == expected


@pytest.mark.parametrize(
    "tag, version",
    [
        ("v1.2.3", "1.2.3"),
        ("1.2.3", "1.2.3"),
        ("api@1.2.3", "1.2.3"),
        ("curl-8_24_1", "8.24.1"),
        ("curl-8_24_0", "8.24"),
        ("v1.2.0", "1.2"),
        ("v1.2.0-rc.1", "1.2-rc.1"),
        ("7.1.2-33", "7.1.2-33"),
        ("v1.2.3-4", "1.2.3-4"),
        ("jdk-7.1.2-33.1", "7.1.2-33.1"),
        ("v1_2_3-4", "1.2.3-4"),
        ("api-2.0-1.2.3", "1.2.3"),
        ("api-2.0-1.2", "1.2"),
        ("log4j-2.1", "2.1"),
        ("v1.0.1-rc.1", "1.0.1-rc.1"),
        ("v1.0.0-rc.1", "1-rc.1"),
        ("v1_2_3-rc.1", "1.2.3-rc.1"),
        ("v1_2_3-rc_1", "1.2.3-rc_1"),
        ("nightly", None),
    ],
)
def test_the_version_of_a_tag(tag, version):
    assert tag_versions([tag]) == ({version: tag} if version else {})


def test_the_first_tag_of_a_version_is_kept():
    assert tag_versions(["v1.2.3", "1.2.3"]) == {"1.2.3": "v1.2.3"}


def test_a_very_long_tag_is_skipped_and_not_cut():
    longest = "a" * 292 + "-1.2.345"
    assert len(longest) == 300
    assert tag_versions([longest, f"a{longest}"]) == {"1.2.345": longest}
    assert tag_versions([f"a{longest}"]) == {}


def test_the_fixed_versions_of_all_packages_of_an_advisory():
    found = {"vulnerabilities": [{"patched_versions": "1.2.3, 2.0.0"}, {"patched_versions": None}]}
    again = {"vulnerabilities": found["vulnerabilities"] + [{"patched_versions": "v2.0.0"}]}
    assert fixed_versions(found) == fixed_versions(again) == ("1.2.3", "2.0.0")
    assert fixed_versions({"vulnerabilities": None}) == ()


def advisory(severity="high", fixed="1.2.3", package={"name": "widget"}):
    return {"severity": severity, "vulnerabilities": [{"package": package, "patched_versions": fixed}]}


@pytest.mark.parametrize(
    "name, asked",
    [
        ("widget", {"widget"}),
        (" widget ", {"widget"}),
        ("@scope/widget", {"@scope/widget"}),
        ("github.com/o/r/v2", {"github.com/o/r/v2"}),
        # GitHub would read these as several packages, or as one version of a package.
        ("one, two", set()),
        ("widget@1.2.3", set()),
        ("@scope/widget@1.2.3", set()),
    ],
)
def test_only_names_that_can_be_asked_about_count(name, asked):
    other = advisory(package={"name": "other"})["vulnerabilities"]
    named = advisory(package={"name": name})
    assert package_names(named) == asked
    assert package_names({**named, "vulnerabilities": named["vulnerabilities"] + other}) == asked | {"other"}


def two_packages(*fixed):
    return {"severity": "high", "vulnerabilities": [advisory(fixed=text)["vulnerabilities"][0] for text in fixed]}


def entry(severity="high", fixed="1.2.3", withdrawn=None):
    return {"severity": severity, "withdrawn_at": withdrawn, "vulnerabilities": [{"first_patched_version": fixed}]}


@pytest.mark.parametrize(
    "ours, theirs, expected",
    [
        (advisory(), entry(), "agrees"),
        (advisory(fixed="v1.2.3, 2.0.0"), entry(), "agrees"),
        (advisory("low"), entry(), "differs"),
        (advisory(fixed="1.2.4"), entry(), "differs"),
        (advisory(), None, "absent"),
        (advisory(), entry(withdrawn="2026-01-01T00:00:00Z"), "absent"),
        (advisory(fixed=""), entry(fixed=None), "agrees"),  # both say that no version fixes it
        (advisory(None), entry(), "nothing"),  # no severity published: nothing to compare
        (advisory(fixed=""), entry(), "nothing"),  # the project names no version
        (advisory(fixed=" "), entry(fixed=None), "agrees"),
        (advisory(fixed=None), entry(fixed=None), "agrees"),
        # The project names a fix that cannot be compared.
        (advisory(fixed="5.x"), entry(), "nothing"),
        (advisory(fixed="5.x"), entry(fixed=None), "nothing"),
        (advisory("low", fixed="5.x"), entry(), "nothing"),
        (advisory(fixed="5.x"), None, "nothing"),
        (two_packages("1.2.3", "5.x"), entry(), "agrees"),
        (two_packages("1.2.3", "5.x"), entry(fixed="5.1.0"), "nothing"),
        (advisory(), entry(fixed=None), "differs"),
        (advisory(fixed="1.2"), entry(fixed="1.2.0"), "agrees"),
        (advisory(fixed="1.2.0-rc.1"), entry(fixed="1.2"), "differs"),
        (advisory(fixed="1.2.0-rc.1"), entry(fixed="1.2-rc.1"), "agrees"),
        (advisory(fixed="7.1.2-33"), entry(fixed="7.1.2-33"), "agrees"),
        (advisory(fixed="7.1.2-33"), entry(fixed="7.1.2-34"), "differs"),
        # An upper bound or a number that cannot be read whole leaves the text unclear.
        (advisory(fixed="< 1.2.3"), entry(), "nothing"),
        (advisory(fixed="1.2.3_1"), entry(), "nothing"),
        (advisory(fixed="1.2.x, 1.3.0"), entry(), "nothing"),
        (advisory(fixed="1.2.x, 1.3.0"), entry(fixed="1.3"), "agrees"),
        (advisory(fixed=">=1.0.5 <1.1.0 || >=1.1.4"), entry(fixed="1.1.0"), "differs"),
        (advisory(), entry(fixed="5"), "nothing"),  # the same for the text of the database
        (advisory(), entry(None), "nothing"),
        (advisory(), {**entry(), "vulnerabilities": None}, "differs"),
        # Without the name of a package, the database cannot be asked.
        (advisory(package=None), None, "nothing"),
        (advisory(package={"name": None}), None, "nothing"),
        (advisory(package={"name": " "}), None, "nothing"),
        ({"severity": "high", "vulnerabilities": None}, None, "nothing"),
        (advisory(package={"name": "one, two"}), None, "nothing"),
        # It can hold a record all the same, found by a package of another advisory.
        (advisory(package={"name": ""}), entry(), "agrees"),
        (advisory("low", package=None), entry(), "differs"),
        (advisory(package=None), entry(withdrawn="2026-01-01T00:00:00Z"), "absent"),
        (advisory(None, package=None), entry(), "nothing"),
    ],
)
def test_what_the_database_says(ours, theirs, expected):
    assert database_says(ours, theirs) == expected


@pytest.mark.parametrize("severity", [7, ["high"], True])
def test_a_severity_of_the_wrong_form_in_the_database_is_refused(severity):
    with pytest.raises(TypeError):
        database_says(advisory(), entry(severity))


def test_handled_alerts_are_counted():
    alerts = [{"state": "fixed"}, {"state": "dismissed"}, {"state": "fixed"}]
    assert handled(alerts) == {"fixed": 2, "dismissed": 1}
    assert handled([]) == {"fixed": 0, "dismissed": 0}


SECRET = {"number": 4711, "security_advisory": {"ghsa_id": "GHSA-secret"}}


@pytest.mark.parametrize("state", ["open", "auto_dismissed", "new", "a secret", None, 4711])
def test_other_alerts_are_refused_and_not_named(state):
    with pytest.raises(ValueError) as error:
        handled([{"state": "fixed"}, {**SECRET, "state": state}])
    assert str(error.value) == "GitHub sent alerts that were not asked for"
    assert error.value.__cause__ is error.value.__context__ is None


@pytest.mark.parametrize("state", [["secret"], {"secret": "open"}])
def test_a_state_of_the_wrong_form_is_refused_and_not_named(state):
    with pytest.raises(TypeError) as error:
        handled([{"state": "fixed"}, {**SECRET, "state": state}])
    said = f"{error.value} {error.value.__cause__} {error.value.__context__}"
    assert not any(word in said for word in ("open", "auto_dismissed", "new", "4711", "secret"))


@pytest.mark.parametrize(
    "alerts",
    [[SECRET], ["secret"], [["secret"]], [None], {}, {"secret": "open"}, "", None],
)
def test_alerts_of_the_wrong_form_do_not_pass_as_handled(alerts):
    with pytest.raises((KeyError, TypeError, ValueError)) as error:
        handled(alerts)
    said = f"{error.value!r} {error.value.__cause__} {error.value.__context__}"
    assert not any(word in said for word in ("open", "4711", "secret"))


@pytest.mark.parametrize(
    "login, is_bot, expected",
    [
        ("dependabot", True, "Dependabot"),
        ("renovate", True, "Renovate"),
        ("dependabot", False, None),  # a person's account with such a name is no bot
        ("github-actions", True, None),
        (None, False, None),
    ],
)
def test_the_bot_behind_an_update(login, is_bot, expected):
    assert updater(login, is_bot) == expected


@pytest.mark.parametrize(
    "paths, expected",
    [
        (["go.mod", "go.sum"], {"components"}),
        ([".github/workflows/ci.yml"], {"workflows"}),
        (["a/action.yaml", "a/requirements-dev.txt"], {"workflows", "components"}),
        (["README.md"], set()),
        ([".github/workflows/x/readme.md"], set()),
        (["docs/requirements.md"], set()),
    ],
)
def test_what_an_update_changes(paths, expected):
    assert update_kinds(paths) == expected


@pytest.mark.parametrize("piece", [
    "1.", "1.1-", "v", "1.1.a", "9", ".1", "1_", "<1.", "1.1-1", "< ", " ", "<", "> ", "1.x", "1.1 ", "x", ".0", "-1",
])
def test_hostile_text_is_read_fast(piece):
    read_fast(lambda size: versions(piece * (size // len(piece)) + "!"))
    read_fast(lambda size: versions("<1.1" + piece * (size // len(piece)) + "!"))
    read_fast(lambda size: comparable("1.1" + piece * (size // len(piece)) + "1"))


@pytest.mark.parametrize("piece", ["1.", "1_1", "-1.1", "a", "1.1-a.", "1.1-1", "1.1.1-1", "9", "requirements"])
def test_hostile_tags_and_paths_are_read_fast(piece):
    read_fast(lambda size: tag_versions([piece * (size // len(piece)) + "!"]))
    longest = (piece * 300)[:299] + "!"  # the longest tag that is compared with the pattern
    size = 128_000 if piece == "1_1" else 512_000  # Python 3.10 needs three seconds for the longest text of these
    read_fast(lambda size: tag_versions([longest] * (size // len(longest))), size)
    read_fast(lambda size: update_kinds([piece * (size // len(piece)) + "!"]))


@pytest.mark.parametrize("item", [None, "widget", {}, {"package": "widget"}, {"package": {}}, {"package": {"name": 7}}])
def test_an_advisory_of_the_wrong_form_is_refused(item):
    with pytest.raises((KeyError, TypeError)):
        database_says({"severity": "high", "vulnerabilities": [item]}, None)
