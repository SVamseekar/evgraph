import json
import threading

import pytest

from evgraph.adapters._github_client import WORKFLOW_MESSAGE, GitHubError
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource
from evgraph_core import AdapterError, graph_to_dict
from github_fakes import (
    BY_INTEGRATION,
    FakeClient,
    add_attestations,
    add_branch,
    add_files,
    add_history,
    add_pull,
    add_release_files,
    attestation,
    commit,
    not_found,
    page,
    range_routes,
    refused,
    sha,
    signature,
)

BASE = "/repos/o/r"
TAG_REF = "ref:refs/tags/v1.1.0"


def scanned(change=None, *, names=("a",), files=(), client=FakeClient):
    routes = range_routes([commit(name) for name in names])
    add_release_files(routes, *files)
    if change:
        change(routes)
    client = client(routes)
    return GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", extended=True)), client


def place(graph, name):
    return next(n.attributes for n in graph.nodes if n.id == f"lookup_{name}")


def answers(routes):
    """A change to routes that gives these answers."""
    return lambda known: known.update(routes)


def attestations_of(name):
    return f"{BASE}/attestations/sha256:{sha(name)}"


# --- Rules of the branch and of the tag ---


def test_rules_come_from_the_branch_of_the_pull_requests():
    def change(routes):
        add_pull(routes, 7, ["a"])
        routes["pullRequest:7"]["baseRefName"] = "5.x"
        rule = {"required_approving_review_count": 1, "require_code_owner_review": False}
        add_branch(routes, "5.x", rules=[{"type": "pull_request", "parameters": rule}])

    graph, client = scanned(change)
    assert place(graph, "branch-rules") == {
        "place": "branch-rules",
        "result": "looked",
        "branch": "5.x",
        "approvals": 1,
        "approval_in_some_cases": False,
        "code_owners": False,
        "pull_request": True,
        "blocks_force_push": False,
        "blocks_deletion": False,
        "as_of": "scan",
    }
    assert ("release_v1.1.0", "LOOKED_AT", "lookup_branch-rules") in {
        (e.source_id, e.type, e.target_id) for e in graph.edges
    }
    assert f"{BASE}/branches/main" not in client.requests


def test_rules_of_classic_protection():
    rule = {
        "requiredApprovingReviewCount": 0,
        "requiresCodeOwnerReviews": True,
        "requiredStatusCheckContexts": [],
        "allowsForcePushes": False,
        "allowsDeletions": False,
    }
    graph, _ = scanned(lambda routes: add_branch(routes, "main", protected=True, update_rule=rule))
    found = place(graph, "branch-rules")
    assert (found["result"], found["code_owners"], found["approval_in_some_cases"]) == ("looked", True, True)
    assert found["blocks_force_push"] and found["blocks_deletion"]
    assert found["pull_request"] is None  # GitHub does not tell


CLASSIC = {
    "requiredApprovingReviewCount": 0,
    "requiresCodeOwnerReviews": False,
    "allowsForcePushes": True,
    "allowsDeletions": True,
    "requiredStatusCheckContexts": [],
}


def checks_rule(*names):
    return {"type": "required_status_checks",
            "parameters": {"required_status_checks": [{"context": name} for name in names]}}


def test_required_checks():
    rules = [checks_rule("scan", "build"),
             {"type": "code_scanning", "parameters": {"code_scanning_tools": [{"tool": "CodeQL"}]}}]
    classic = {**CLASSIC, "requiredStatusCheckContexts": ["lint", "scan"]}
    graph, client = scanned(
        lambda routes: add_branch(routes, "main", rules=rules, protected=True, update_rule=classic))
    assert place(graph, "required-checks") == {
        "place": "required-checks",
        "result": "looked",
        "branch": "main",
        "checks": ["build", "lint", "scan"],
        "other_jobs": [],
        "code_scanning_tools": ["CodeQL"],
        "as_of": "scan",
    }
    assert ("release_v1.1.0", "LOOKED_AT", "lookup_required-checks") in {
        (e.source_id, e.type, e.target_id) for e in graph.edges
    }
    assert client.requests.count("ref:refs/heads/main") == 1
    assert client.requests.count(f"{BASE}/rules/branches/main") == 1
    assert any("requiredStatusCheckContexts" in query for query in client.queries)


@pytest.mark.parametrize("rules, protected, result, of_branch", [
    ([{"type": "required_status_checks"}], False, "unclear", "looked"),
    ([{"type": "workflows", "parameters": {"workflows": []}}], False, "unclear", "looked"),
    ([{"type": "pull_request"}], False, "looked", "unclear"),
    ([{"type": "code_scanning"}], True, "not-allowed", "not-allowed"),
    ([], True, "not-allowed", "not-allowed"),
])
def test_the_required_checks_have_their_own_result(rules, protected, result, of_branch):
    rules = [*rules, checks_rule("scan")]
    graph, _ = scanned(lambda routes: add_branch(routes, "main", rules=rules, protected=protected))
    found = place(graph, "required-checks")
    assert (found["result"], found["checks"]) == (result, ["scan"])
    assert place(graph, "branch-rules")["result"] == of_branch


def test_a_null_list_of_required_checks_hides_only_these():
    rule = {**CLASSIC, "requiredStatusCheckContexts": None}
    graph, _ = scanned(lambda routes: add_branch(routes, "main", protected=True, update_rule=rule))
    assert place(graph, "required-checks")["result"] == "not-allowed"
    assert place(graph, "branch-rules")["result"] == "looked"


@pytest.mark.parametrize("answer", [not_found(), refused("Upgrade to GitHub Pro"), refused(BY_INTEGRATION)])
def test_refused_rulesets_leave_the_required_checks_open(answer):
    def change(routes):
        classic = {**CLASSIC, "requiredStatusCheckContexts": ["lint"]}
        add_branch(routes, "main", protected=True, update_rule=classic)
        routes[f"{BASE}/rules/branches/main"] = answer

    found = place(scanned(change)[0], "required-checks")
    assert (found["result"], found["checks"]) == ("not-allowed", ["lint"])


def test_names_of_required_checks_are_cleaned():
    names = ["scan jo@example.org", "scan\u202e", "scan", "b jo@example.org", "b mo@example.org"]
    tools = [{"tool": "jo@example.org"}, {"tool": "mo@example.org"}]
    rules = [checks_rule(*names), {"type": "code_scanning", "parameters": {"code_scanning_tools": tools}}]
    found = place(scanned(lambda routes: add_branch(routes, "main", rules=rules))[0], "required-checks")
    assert found["checks"] == ["b [email removed]", "scan", "scan [email removed]"]
    assert found["other_jobs"] == ["b [email removed]", "scan"]  # each stands for two names
    assert found["code_scanning_tools"] == ["[email removed]"]


def test_protection_that_is_not_shown_is_not_absent():
    graph, _ = scanned(lambda routes: add_branch(routes, "main", protected=True, update_rule=None))
    assert place(graph, "branch-rules")["result"] == "not-allowed"


@pytest.mark.parametrize("protected, result", [(False, "unclear"), (True, "not-allowed")])
def test_a_pull_request_rule_without_parameters(protected, result):
    """GitHub's description of its API lets them be missing. Protection that is hidden as well says more."""
    rules = [{"type": "pull_request"}]
    graph, _ = scanned(lambda routes: add_branch(routes, "main", rules=rules, protected=protected))
    found = place(graph, "branch-rules")
    assert (found["result"], found["pull_request"], found["approvals"]) == (result, True, 0)


def test_a_branch_that_was_renamed_is_not_a_branch_without_rules():
    """GitHub then answers with the branch under its new name, and lists no rule for the old one."""

    def change(routes):
        routes[f"{BASE}/branches/main"]["name"] = "trunk"
        routes["ref:refs/heads/main"] = None

    assert place(scanned(change)[0], "branch-rules")["result"] == "not-allowed"


def test_a_branch_name_with_a_separator():
    def change(routes):
        add_pull(routes, 7, ["a"])
        routes["pullRequest:7"]["baseRefName"] = 'release/5"x'
        add_branch(routes, 'release/5"x', rules=[{"type": "deletion"}])

    found = place(scanned(change)[0], "branch-rules")
    assert (found["result"], found["branch"], found["blocks_deletion"]) == ("looked", 'release/5"x', True)


@pytest.mark.parametrize("rulesets, tagged, result, types", [
    ([], {"rules": page([])}, "looked", []),
    ([], None, "looked", []),
    ([{"id": 1}], {"rules": page([{"type": "UPDATE"}, {"type": "DELETION"}, {"type": "UPDATE"}])},
     "looked", ["DELETION", "UPDATE"]),
    ([{"id": 1}], {"rules": page([])}, "unclear", None),  # for another tag, or not shown
    ([{"id": 1}], None, "not-allowed", None),
    ([{"id": 1}], {"rules": None}, "not-allowed", None),
    ([{"id": 1}], refused(BY_INTEGRATION), "not-allowed", None),
    (not_found(), {"rules": page([])}, "not-allowed", None),
    (refused("Upgrade to GitHub Pro"), {"rules": page([])}, "not-allowed", None),
    (not_found(), {"rules": page([{"type": "UPDATE"}])}, "looked", ["UPDATE"]),
    ([], {"rules": page([{"type": "UPDATE"}])}, "looked", ["UPDATE"]),  # what one read shows is not absent
])
def test_tag_rules(rulesets, tagged, result, types):
    found = place(scanned(answers({f"{BASE}/rulesets": rulesets, TAG_REF: tagged}))[0], "tag-rules")
    assert (found["result"], found.get("types"), found["as_of"]) == (result, types, "scan")


def test_all_rulesets_for_tags_are_asked_for():
    _, client = scanned()
    assert client.params[f"{BASE}/rulesets"] == {"targets": "tag", "includes_parents": "true"}


def test_tag_rules_past_the_first_page_are_read():
    first = page([{"type": "UPDATE"}] * 100, total=101, cursor="r2")
    following = page([{"type": "DELETION"}], total=101)
    graph, _ = scanned(answers({TAG_REF: {"rules": first}, f"{TAG_REF}:after:r2": {"rules": following}}))
    assert place(graph, "tag-rules")["types"] == ["DELETION", "UPDATE"]


def test_rules_that_graphql_refuses_are_unknown():
    def change(routes):
        add_branch(routes, "main", protected=True)
        routes.update({"ref:refs/heads/main": refused(BY_INTEGRATION), f"{BASE}/rulesets": [{"id": 1}]})

    graph, _ = scanned(change)
    assert {place(graph, name)["result"] for name in ("branch-rules", "tag-rules")} == {"not-allowed"}


# --- Refusals, failures and answers of the wrong form ---


@pytest.mark.parametrize("route, name", [
    (f"{BASE}/rules/branches/main", "branch-rules"),
    (f"{BASE}/branches/main", "branch-rules"),
    (f"{BASE}/rulesets", "tag-rules"),
    (f"{BASE}/environments", "environments"),
    (f"{BASE}/private-vulnerability-reporting", "private-reporting"),
])
@pytest.mark.parametrize("answer", [not_found(), refused("Upgrade to GitHub Pro"), refused(BY_INTEGRATION)])
def test_a_refused_setting_does_not_stop_the_report(route, name, answer):
    found = place(scanned(answers({route: answer}))[0], name)
    assert found["result"] == "not-allowed"
    assert not {"count", "protected", "enabled", "types"} & found.keys()
    lacks_permission = name == "environments" and getattr(answer, "said", "") == BY_INTEGRATION
    assert found.get("missing_permission") == ("actions: read" if lacks_permission else None)


@pytest.mark.parametrize("route", [
    "pullRequest:7",
    f"{BASE}/rules/branches/main",
    f"{BASE}/branches/main",
    f"{BASE}/rulesets",
    "ref:refs/heads/main",
    f"{BASE}/environments",
    f"{BASE}/private-vulnerability-reporting",
    attestations_of("a.zip"),
])
def test_a_failure_stops_the_report(route):
    def change(routes):
        add_pull(routes, 7, ["a"])
        routes[route] = GitHubError("down", status=502)

    with pytest.raises(AdapterError, match="down"):
        scanned(change, files=["a.zip"])


@pytest.mark.parametrize("route, answer", [
    (f"{BASE}/private-vulnerability-reporting", {"enabled": "yes"}),
    (f"{BASE}/private-vulnerability-reporting", {"enabled": None}),
    (f"{BASE}/private-vulnerability-reporting", {}),
    (f"{BASE}/branches/main", {"name": "main"}),
    (f"{BASE}/branches/main", {"name": "main", "protection": {"enabled": None}}),
    (f"{BASE}/rules/branches/main", [{}]),
    (f"{BASE}/rules/branches/main", [{"type": "pull_request", "parameters": None}]),
    (f"{BASE}/rules/branches/main", [{"type": "pull_request", "parameters": {}}]),
    (f"{BASE}/rules/branches/main", [{"type": "required_status_checks", "parameters": None}]),
    (f"{BASE}/rules/branches/main", [checks_rule(5)]),
    (f"{BASE}/rules/branches/main", [{"type": "code_scanning", "parameters": {"code_scanning_tools": [{}]}}]),
    ("ref:refs/heads/main", {"refUpdateRule": {**CLASSIC, "requiredStatusCheckContexts": [5]}}),
    (f"{BASE}/environments", {"environments": [{"name": None, "protection_rules": []}]}),
    (f"{BASE}/environments", {"environments": [{"name": "x", "protection_rules": None}]}),
    (f"{BASE}/environments", {"environments": [{"name": "x", "protection_rules": {}}]}),
    (f"{BASE}/environments", {"environments": [{"name": "x", "protection_rules": [{}]}]}),
    ("ref:refs/heads/main", {}),
    (TAG_REF, {}),
    (TAG_REF, {"rules": page([{"type": None}])}),
    (f"object:{sha('a')}", {"associatedPullRequests": page([])}),
    (attestations_of("a.zip"), {}),
    (BASE, {"full_name": "o/r"}),
])
def test_an_answer_of_the_wrong_form_stops_the_report(route, answer):
    with pytest.raises(AdapterError, match="unexpected answer"):
        scanned(answers({route: answer}), files=["a.zip"])


@pytest.mark.parametrize("route", [f"{BASE}/environments", f"{BASE}/rulesets", f"object:{sha('a')}"])
def test_after_a_failure_no_attestations_are_asked_for(route):
    clients = []

    class Client(FakeClient):
        def __init__(self, routes):
            super().__init__(routes)
            clients.append(self)

        def graphql(self, query, variables):
            if "signature {" in query and route.startswith("object:"):
                raise GitHubError("down", status=502)
            return super().graphql(query, variables)

    def change(routes):
        if not route.startswith("object:"):
            routes[route] = GitHubError("down", status=502)

    with pytest.raises(AdapterError, match="down"):
        scanned(change, files=["a.zip", "b.zip"], client=Client)
    assert not any("/attestations/" in asked for asked in clients[0].requests)


def test_a_refused_signature_stops_the_report_with_the_usual_message(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    class Client(FakeClient):
        def graphql(self, query, variables):
            if "signature {" in query:
                raise refused(BY_INTEGRATION)
            return super().graphql(query, variables)

    with pytest.raises(AdapterError) as stopped:
        scanned(client=Client)
    assert WORKFLOW_MESSAGE in str(stopped.value)


# --- Signatures ---


def test_signers_are_counted():
    signatures = {
        "a": signature("jo"),
        "b": signature(github=True),
        "c": None,
        "d": signature("al"),
        "e": signature("jo"),
        "f": signature(None),  # verified, but GitHub names no account
        "g": signature("mallory", valid=False, state="UNKNOWN_KEY"),
        "h": signature(None, valid=False, state="GPGVERIFY_ERROR"),
    }

    def change(routes):
        for name, value in signatures.items():
            routes[f"object:{sha(name)}"]["signature"] = value

    assert place(scanned(change, names=signatures)[0], "signatures") == {
        "place": "signatures",
        "result": "looked",
        "commits": 8,
        "by_person": 4,
        "by_github": 1,
        "unsigned": 1,
        "unverified": 1,
        "unchecked": 1,
        "signers": [["jo", 2], ["al", 1]],
        "tag_signature": None,  # the tag has no object of its own
    }


@pytest.mark.parametrize("verification, expected", [
    ({"verification": {"verified": True, "reason": "valid"}}, "verified"),
    ({"verification": {"verified": False, "reason": "unsigned"}}, "unsigned"),
    ({"verification": {"verified": False, "reason": "gpgverify_unavailable"}}, "unchecked"),
    ({"verification": {"verified": False, "reason": "unknown_key"}}, "unverified"),
    ({"verification": None}, "not-said"),
    ({}, "not-said"),
])
def test_signature_of_an_annotated_tag(verification, expected):
    """Where a tag names another tag, the signature of the one that the release has counts."""
    graph, _ = scanned(answers({
        f"{BASE}/git/ref/tags/v1.1.0": {"object": {"type": "tag", "sha": "t1"}},
        f"{BASE}/git/tags/t1": {"object": {"type": "tag", "sha": "t2"}, **verification},
        f"{BASE}/git/tags/t2": {"object": {"type": "commit", "sha": sha("new")}, "verification": {"verified": True}},
    }))
    assert place(graph, "signatures")["tag_signature"] == expected


def test_no_query_asks_for_an_email_address():
    def change(routes):
        add_pull(routes, 7, ["a"])
        add_files(routes, {"THREAT_MODEL.md": "# Threat model"})
        add_history(routes, "THREAT_MODEL.md", ("a", "# Threat model"))

    _, client = scanned(change, files=["a.zip"])
    assert any("signature {" in query for query in client.queries)
    assert not any("email" in query.lower() for query in client.queries)


def test_more_commits_and_pull_requests_than_one_query_holds():
    sizes = []
    lock = threading.Lock()

    class Client(FakeClient):
        def graphql(self, query, variables):
            for field in ("signature {", "baseRefName"):
                if field in query:
                    with lock:
                        sizes.append((field, query.count(field)))
            return super().graphql(query, variables)

    names = [f"n{number}" for number in range(51)]

    def change(routes):
        for number, name in enumerate(names):
            add_pull(routes, number + 1, [name])

    graph, _ = scanned(change, names=names, client=Client)
    assert place(graph, "signatures")["unsigned"] == 51
    assert sorted(sizes) == [("baseRefName", 1), ("baseRefName", 50), ("signature {", 1), ("signature {", 50)]


# --- Environments, private reporting and the release itself ---


def test_environments_and_their_protection_rules():
    listed = [
        {"name": "pypi", "protection_rules": [{"type": "wait_timer"}, {"type": "required_reviewers"}]},
        {"name": "docs", "protection_rules": []},
    ]
    graph, _ = scanned(answers({f"{BASE}/environments": {"total_count": 2, "environments": listed}}))
    assert place(graph, "environments") == {
        "place": "environments",
        "result": "looked",
        "count": 2,
        "protected": [["pypi", ["required_reviewers", "wait_timer"]]],
        "unclear": 0,
        "as_of": "scan",
    }


def test_environments_of_which_github_does_not_say_the_rules():
    listed = [
        {"name": "pypi", "protection_rules": [{"type": "wait_timer"}]},
        {"name": "docs"},
        {"name": "test", "protection_rules": []},
    ]
    found = place(scanned(answers({f"{BASE}/environments": {"environments": listed}}))[0], "environments")
    assert (found["result"], found["count"], found["unclear"]) == ("looked", 3, 1)
    assert found["protected"] == [["pypi", ["wait_timer"]]]


@pytest.mark.parametrize("enabled", [True, False])
def test_private_reporting(enabled):
    graph, _ = scanned(answers({f"{BASE}/private-vulnerability-reporting": {"enabled": enabled}}))
    assert place(graph, "private-reporting") == {
        "place": "private-reporting", "result": "looked", "enabled": enabled, "as_of": "scan"}


@pytest.mark.parametrize("value, expected", [(True, True), (False, False), ("yes", None), (None, None)])
def test_immutable_has_three_states(value, expected):
    graph, _ = scanned(lambda routes: routes[f"{BASE}/releases/latest"].update(immutable=value))
    assert graph.node("release_v1.1.0").attributes["immutable"] is expected
    assert "immutable" not in graph.node("release_v1.0.0").attributes
    assert place(graph, "attestations")["as_of"] == "scan"  # one can be added after the release


# --- Attestations ---


@pytest.mark.parametrize("listed, bundles, types", [
    (["provenance", "release"], True, [["provenance", 1], ["release", 1]]),
    (["provenance", "provenance"], True, [["provenance", 1]]),
    (["provenance"], False, [["provenance", 1]]),
    (["provenance", "sbom", "release"], False, [["provenance", 1], ["release", 1], ["sbom", 1]]),
    (["other"], False, [["other", 1]]),
    (["provenance", "other"], False, [["other", 1], ["provenance", 1]]),
])
def test_types_of_attestations(listed, bundles, types):
    graph, _ = scanned(
        lambda routes: add_attestations(routes, "a.zip", *listed, bundles=bundles), files=["a.zip", "b.zip"]
    )
    found = place(graph, "attestations")
    assert (found["result"], found["files"], found["asked"], found["listed"]) == ("looked", 2, 2, 1)
    assert found["types"] == types


@pytest.mark.parametrize("listed, asked", [(["provenance"], False), (["provenance", "release"], True)])
def test_release_attestations_are_asked_for_only_if_some_are_not_accounted_for(listed, asked):
    _, client = scanned(lambda routes: add_attestations(routes, "a.zip", *listed, bundles=False), files=["a.zip"])
    assert (f"{attestations_of('a.zip')}?predicate_type=release" in client.requests) is asked


def test_a_type_that_can_be_read_beside_one_that_cannot():
    def change(routes):
        add_attestations(routes, "a.zip", "provenance", bundles=False)
        listed = [attestation("other"), attestation("provenance", bundle=False)]
        routes[attestations_of("a.zip")] = {"attestations": listed}

    assert place(scanned(change, files=["a.zip"])[0], "attestations")["types"] == [["other", 1], ["provenance", 1]]


@pytest.mark.parametrize("read, hidden, provenance, sbom, asked, types", [
    # The filter lists the one that was read already, with or without its content.
    ("provenance", "release", [attestation("provenance")], [], True, [["provenance", 1], ["release", 1]]),
    ("provenance", "release", [attestation("provenance", bundle=False)], [], True, [["provenance", 1], ["release", 1]]),
    # GitHub's filter takes one for an SBOM that evgraph read as another type.
    ("other", "release", [], [attestation("other")], True, [["other", 1], ["release", 1]]),
    # The filtered answer holds the content that the first one left out.
    ("release", "provenance", [attestation("provenance")], [], False, [["provenance", 1], ["release", 1]]),
])
def test_one_attestation_is_not_counted_twice(read, hidden, provenance, sbom, asked, types):
    path = attestations_of("a.zip")
    graph, client = scanned(answers({
        path: {"attestations": [attestation(read), attestation(hidden, bundle=False)]},
        f"{path}?predicate_type=provenance": {"attestations": provenance},
        f"{path}?predicate_type=sbom": {"attestations": sbom},
        f"{path}?predicate_type=release": {"attestations": [attestation("release", bundle=False)]},
    }), files=["a.zip"])
    assert place(graph, "attestations")["types"] == types
    assert (f"{path}?predicate_type=release" in client.requests) is asked


@pytest.mark.parametrize("nothing", [{"attestations": []}, not_found()])  # GitHub answers in both ways
def test_a_filter_that_finds_nothing(nothing):
    def change(routes):
        add_attestations(routes, "a.zip", "release", bundles=False)
        for kind in ("provenance", "sbom"):
            routes[f"{attestations_of('a.zip')}?predicate_type={kind}"] = nothing

    found = place(scanned(change, files=["a.zip"])[0], "attestations")
    assert (found["result"], found["asked"], found["types"]) == ("looked", 1, [["release", 1]])


def test_only_404_for_attestations_is_no_answer():
    found = place(scanned(files=["a.zip"])[0], "attestations")
    assert (found["result"], found["files"], found["asked"]) == ("not-allowed", 1, 0)
    assert found["refused"] == 0
    assert "missing_permission" not in found


@pytest.mark.parametrize("answer", [refused(BY_INTEGRATION), refused("SAML enforcement")])
def test_refused_files_are_counted(answer):
    def change(routes):
        add_attestations(routes, "a.zip")
        routes[attestations_of("b.zip")] = answer

    found = place(scanned(change, files=["a.zip", "b.zip", "c.zip"])[0], "attestations")
    assert (found["result"], found["asked"], found["refused"], found["listed"]) == ("looked", 2, 1, 0)


def test_an_empty_list_of_attestations_is_an_answer():
    found = place(scanned(lambda routes: add_attestations(routes, "a.zip"), files=["a.zip"])[0], "attestations")
    assert (found["result"], found["asked"], found["listed"], found["types"]) == ("looked", 1, 0, [])


def test_missing_attestation_permission_is_named():
    graph, _ = scanned(answers({attestations_of("a.zip"): refused(BY_INTEGRATION)}), files=["a.zip"])
    found = place(graph, "attestations")
    assert (found["result"], found["missing_permission"]) == ("not-allowed", "attestations: read")


@pytest.mark.parametrize("filtered", ["", "?predicate_type=provenance", "?predicate_type=release"])
def test_a_refusal_for_one_file_leaves_that_file_without_an_answer(filtered):
    def change(routes):
        add_attestations(routes, "a.zip", "provenance")
        add_attestations(routes, "b.zip", "release", bundles=False)
        routes[attestations_of("b.zip") + filtered] = refused(BY_INTEGRATION)

    found = place(scanned(change, files=["a.zip", "b.zip", "c.zip"])[0], "attestations")
    assert (found["result"], found["files"], found["asked"], found["listed"]) == ("looked", 3, 2, 1)
    assert found["types"] == [["provenance", 1]]
    assert found["missing_permission"] == "attestations: read"


def test_files_without_a_digest_are_not_asked_about():
    def change(routes):
        add_attestations(routes, "a.zip", "provenance")
        routes[f"{BASE}/releases/1/assets"][1]["digest"] = None

    found = place(scanned(change, files=["a.zip", "b.zip"])[0], "attestations")
    assert (found["result"], found["files"], found["asked"]) == ("looked", 2, 1)


def test_no_file_with_a_digest():
    def change(routes):
        routes[f"{BASE}/releases/1/assets"][0]["digest"] = None

    found = place(scanned(change, files=["a.zip"])[0], "attestations")
    assert (found["result"], found["files"], found["asked"]) == ("did-not-look", 1, 0)


def test_a_release_without_files():
    found = place(scanned()[0], "attestations")
    assert (found["result"], found["files"], found["asked"]) == ("looked", 0, 0)


def test_at_most_100_files_are_asked_about():
    names = [f"f{number}" for number in range(101)]
    graph, client = scanned(lambda routes: add_attestations(routes, "f0", "provenance"), files=names)
    found = place(graph, "attestations")
    assert (found["files"], found["asked"], found["listed"]) == (101, 100, 1)
    assert attestations_of("f100") not in client.requests


# --- Names ---


def test_no_email_address_or_control_character_from_names():
    name = "jo@example.org\u202e"

    def change(routes):
        add_pull(routes, 7, ["a"])
        routes["pullRequest:7"]["baseRefName"] = name
        add_branch(routes, name)
        routes[f"object:{sha('a')}"]["signature"] = signature(name)
        protected = [{"name": name, "protection_rules": [{"type": "wait_timer"}]}]
        routes[f"{BASE}/environments"] = {"environments": protected, "total_count": 1}

    graph, _ = scanned(change)
    text = json.dumps(graph_to_dict(graph))
    assert not any(part in text for part in ("jo@", "jo%40", "u202e", "%E2%80%AE"))
    assert place(graph, "branch-rules")["branch"] == "[email removed]"
    assert place(graph, "signatures")["signers"] == [["[email removed]", 1]]
    assert place(graph, "environments")["protected"] == [["[email removed]", ["wait_timer"]]]
