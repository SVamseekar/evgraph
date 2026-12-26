import json
import re
from datetime import datetime, timezone

import pytest
from growth import read_fast

from evgraph.adapters._github_client import FINE_GRAINED_MESSAGE, WORKFLOW_MESSAGE, GitHubError
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource, clean_text
from evgraph_core import AdapterError, EvidenceLevel, graph_to_dict
from github_fakes import (
    BY_INTEGRATION,
    FakeClient,
    add_checks,
    add_pull,
    check_run,
    commit,
    not_found,
    range_routes,
    refused,
    release,
    review,
    sha,
)


def scan(routes=None, tag=None, extended=False):
    routes = range_routes([commit("a")]) if routes is None else routes
    source = GitHubReleaseSource(repo="o/r", tag=tag, extended=extended)
    return GitHubReleaseAdapter().scan(FakeClient(routes), source)


def edges(graph):
    return {(e.source_id, e.type, e.target_id) for e in graph.edges}


def small_release():
    routes = range_routes([commit("a"), commit("d", "direct change")])
    add_pull(routes, 7, ["a"], reviews=[review(1)], runs=[check_run(11, started="2026-01-03T00:00:00Z")])
    add_checks(routes, "new", [check_run(12, "publish")])
    return routes


def test_graph_shape():
    graph = scan(small_release())
    assert {n.id: n.type for n in graph.nodes} == {
        "release_v1.1.0": "Release",
        "release_v1.0.0": "Release",
        f"commit_{sha('a')}": "Commit",
        f"commit_{sha('d')}": "Commit",
        "pull_7": "PullRequest",
        "review_1": "Review",
        "check_11": "Check",
        "check_12": "Check",
        "lookup_changes": "Lookup",
        "lookup_reviews": "Lookup",
        "lookup_checks": "Lookup",
    }
    assert edges(graph) == {
        ("release_v1.1.0", "PRECEDED_BY", "release_v1.0.0"),
        ("release_v1.1.0", "INCLUDES", f"commit_{sha('a')}"),
        ("release_v1.1.0", "INCLUDES", f"commit_{sha('d')}"),
        (f"commit_{sha('a')}", "MERGED_THROUGH", "pull_7"),
        ("pull_7", "REVIEWED_BY", "review_1"),
        ("pull_7", "CHECKED_BY", "check_11"),
        ("release_v1.1.0", "CHECKED_BY", "check_12"),
        ("release_v1.1.0", "LOOKED_AT", "lookup_changes"),
        ("release_v1.1.0", "LOOKED_AT", "lookup_reviews"),
        ("release_v1.1.0", "LOOKED_AT", "lookup_checks"),
    }
    assert len(graph.edges) == 10


def test_node_attributes():
    graph = scan(small_release())
    assert graph.node("release_v1.1.0").attributes == {
        "repo": "o/r",
        "tag": "v1.1.0",
        "published_at": "2026-01-10T00:00:00Z",
        "commit_sha": sha("new"),
        "is_target": True,
        "compare_status": "ahead",
    }
    previous = graph.node("release_v1.0.0").attributes
    assert previous["is_target"] is False
    assert "compare_status" not in previous
    assert graph.node(f"commit_{sha('d')}").attributes == {"sha": sha("d"), "subject": "direct change"}
    assert graph.node("pull_7").attributes == {
        "number": 7,
        "author": "alice",
        "author_is_bot": False,
        "merged_at": "2026-01-05T00:00:00Z",
        "merged_by": "alice",
        "head_sha": sha("head7"),
        "commit_authors": ["alice"],
        "merge_authors": [],
        "has_unknown_author": False,
    }
    assert graph.node("review_1").attributes == {
        "reviewer": "bob",
        "is_bot": False,
        "can_push": True,
        "state": "APPROVED",
        "submitted_at": "2026-01-04T00:00:00Z",
        "commit_sha": sha("head7"),
    }
    assert graph.node("check_11").attributes == {
        "group": "1",
        "name": "test",
        "conclusion": "success",
        "started_at": "2026-01-03T00:00:00Z",
        "completed_at": "2026-01-04T00:00:00Z",
    }


def test_every_node_is_structural_and_names_its_github_page():
    for node in scan(small_release()).nodes:
        assert node.evidence_level is EvidenceLevel.STRUCTURAL
        assert node.source["repo"] == "o/r"
        assert node.source["url"].startswith("https://github.com/o/r/")


def lookups(graph):
    return {n.attributes["place"]: n.attributes["result"] for n in graph.nodes if n.type == "Lookup"}


def test_lookups_of_the_plain_report():
    assert lookups(scan(extended=False)) == {"changes": "looked", "reviews": "looked", "checks": "looked"}


def test_extended_scan_says_what_it_did_not_look_at():
    assert lookups(scan(extended=True)) == {
        "changes": "looked",
        "reviews": "looked",
        "checks": "looked",
        "code-analysis": "did-not-look",
        "security-tools": "looked",
        "files": "looked",
        "release-files": "looked",
        "owner-security-policy": "looked",
        "branch-rules": "looked",
        "tag-rules": "looked",
        "signatures": "looked",
        "environments": "looked",
        "private-reporting": "looked",
        "attestations": "looked",
        "advisories": "looked",
        "alerts": "looked",
        "updates": "looked",
    }


def test_lookups_hang_on_the_target_release():
    graph = scan(extended=True)
    looked_at = {(e.source_id, e.target_id) for e in graph.edges if e.type == "LOOKED_AT"}
    assert looked_at == {("release_v1.1.0", n.id) for n in graph.nodes if n.type == "Lookup"}
    assert len(looked_at) == 17


def test_lookup_names_the_commits_page_of_the_target_release():
    graph = scan(extended=True)
    for place in ("code-analysis", "security-tools"):
        assert graph.node(f"lookup_{place}").source["url"] == f"https://github.com/o/r/commits/{sha('new')}"


def test_check_shared_by_pull_and_release_is_one_node():
    routes = range_routes([commit("new")])
    add_pull(routes, 7, ["new"], head="new", runs=[check_run(11)])
    graph = scan(routes)
    assert [n.id for n in graph.nodes if n.type == "Check"] == ["check_11"]
    assert {e[0] for e in edges(graph) if e[1] == "CHECKED_BY"} == {"pull_7", "release_v1.1.0"}


def test_rewritten_commit_links_to_old_commit():
    graph = scan(range_routes([commit("a2", "fix", "x")], [commit("a1", "fix", "x")], status="diverged"))
    new, old = f"commit_{sha('a2')}", f"commit_{sha('a1')}"
    assert (new, "SAME_CONTENT_AS", old) in edges(graph)
    assert ("release_v1.1.0", "INCLUDES", new) in edges(graph)
    assert not any(e[1] == "INCLUDES" and e[2] == old for e in edges(graph))
    assert graph.node(old).attributes["subject"] == "fix"


def test_clean_text():
    cleaned = clean_text("fix \x1b[31mred a@b.co\nbody")
    assert "\x1b" not in cleaned and "a@b.co" not in cleaned and "body" not in cleaned
    assert cleaned == "fix [31mred [email removed]"


@pytest.mark.parametrize(
    "text, expected",
    [
        ("by <Jo.Doe+x@mail.example.com>", "by <[email removed]>"),
        ("hidden a\x00@b.co", "hidden [email removed]"),
        ("a@b.com/c@d.com or a@b.com|c@d.com&e@f.com", "[email removed] or [email removed]"),
        ("https://user:key@example.com/x", "https://user:[email removed]"),
        ("@scope/pkg@1.2.3 and @team.name", "@scope/pkg@1.2.3 and @team.name"),
        ('by "jo bloggs"@x.com now', "by [email removed] now"),
        ("jo\uff20x.com", "[email removed]"),
        ("jo@bu\u0308cher.de", "[email removed]"),
        ("jo@\u0909\u0926\u093e\u0939\u0930\u0923.\u092d\u093e\u0930\u0924 ok", "[email removed] ok"),
        ("pkg@1.x/readme and pkg@1.x\u2014see notes", "pkg@1.x/readme and pkg@1.x\u2014see notes"),
        ('by "jo b"@mail.example.com now', "by [email removed] now"),
        ("jo@[10.0.0.1] and jo@[IPv6:2001:db8::1]", "[email removed] and [email removed]"),
        ("jo\ufe6bx.com", "[email removed]"),
        ("fix arr@[0] and x@[i]", "fix arr@[0] and x@[i]"),
        ('bump "@scope/p"@1.2.3', 'bump "@scope/p"@1.2.3'),
        ('say "hi" @alice', 'say "hi" @alice'),
        ("jürgen@bücher.de", "[email removed]"),
        ("bump actions/checkout@v4.1.0", "bump actions/checkout@v4.1.0"),
        ("bump api@1.4.0 by @alice", "bump api@1.4.0 by @alice"),
        ("a\u202eb\u200bc\x9b2J\x07", "abc2J"),
        ("one\rtwo", "one"),
        ("one\u2028two", "one"),
        ("\n\n late", "late"),
        ("", ""),
        ("日本語 – ok ✅", "日本語 – ok ✅"),
    ],
)
def test_clean_text_cases(text, expected):
    assert clean_text(text) == expected


def test_no_email_in_graph():
    routes = range_routes([commit("a", "fix for jo@corp.example")])
    add_pull(routes, 7, ["a"], runs=[check_run(11, "notify ops@corp.example")])
    text = json.dumps(graph_to_dict(scan(routes)))
    assert re.search(r"@[\w-]+\.[A-Za-z]", text) is None


def test_first_release_has_no_previous():
    routes = range_routes([])
    routes["/repos/o/r/releases"] = []
    routes["/repos/o/r/commits"] = []
    routes[f"object:{sha('new')}"] = {"history": {"totalCount": 0}}
    graph = scan(routes)
    assert [n.id for n in graph.nodes] == ["release_v1.1.0", "lookup_changes", "lookup_reviews", "lookup_checks"]
    assert graph.node("release_v1.1.0").attributes["compare_status"] == "first"


def test_client_error_becomes_adapter_error():
    with pytest.raises(AdapterError) as error:
        scan({"/repos/o/r": not_found()})
    assert isinstance(error.value.__cause__, GitHubError)
    assert "missing" in str(error.value)


def test_unexpected_answer_becomes_adapter_error():
    routes = small_release()
    del routes["pullRequest:7"]["headRefOid"]
    with pytest.raises(AdapterError, match="unexpected answer"):
        scan(routes)


def test_a_commit_that_github_does_not_find_is_named():
    with pytest.raises(AdapterError, match="could not find a commit or pull request it listed for o/r"):
        scan({**range_routes([commit("a")]), f"object:{sha('a')}": None})


def test_adapter_declares_assumptions():
    assert [a.id for a in GitHubReleaseAdapter.assumptions] == [f"GHR-00{number}" for number in range(1, 8)]
    statements = {a.id: a.statement for a in GitHubReleaseAdapter.assumptions}
    assert "or of the default branch if there are none" in statements["GHR-006"]
    assert "a tool outside evgraph's list is not recognized" in statements["GHR-007"]


def test_graph_names_the_adapter_and_scan_time():
    graph = scan(small_release())
    assert graph.adapter_manifest[0].adapter == "evgraph-adapter-github-release"
    assert (datetime.now(timezone.utc) - graph.created_at).total_seconds() < 60


def test_invisible_characters_in_a_tag_are_spelled_out():
    """Two tags that look alike must stay two releases."""
    routes = range_routes([commit("a")], previous="v1.1.0\u202e")
    routes["/repos/o/r/git/ref/tags/v1.1.0%E2%80%AE"] = routes.pop("/repos/o/r/git/ref/tags/v1.1.0\u202e")
    routes["/repos/o/r/releases/tags/v1.1.0%E2%80%AE"] = release("v1.1.0\u202e")
    source = GitHubReleaseSource(repo="o/r", since="v1.1.0\u202e")
    graph = GitHubReleaseAdapter().scan(FakeClient(routes), source)
    assert graph.node("release_v1.1.0").attributes["is_target"] is True
    assert graph.node("release_v1.1.0%E2%80%AE").attributes["tag"] == "v1.1.0%E2%80%AE"


def test_a_very_long_first_line_is_cleaned():
    assert clean_text("a" * 200_000) == "a" * 200_000
    assert clean_text("a.b@" * 50_000 + "c.de").endswith("[email removed]")


@pytest.mark.parametrize("piece", ["a", "a.b@", "a@[", "a@[x", "a@[1.", '"', '"@', "a@b."])
def test_a_very_long_first_line_is_cleaned_fast(piece):
    read_fast(lambda size: clean_text(piece * (size // len(piece)) + "c.de"))


BY_PERSONAL = "Resource not accessible by personal access token"


def stopped(error, *, private=True, route=f"/repos/o/r/commits/{sha('new')}/check-suites"):
    """What the user reads when GitHub refuses one required read."""
    routes = range_routes([commit("a")])
    routes["/repos/o/r"] = {"full_name": "o/r", "private": private}
    routes[route] = error
    with pytest.raises(AdapterError) as raised:
        GitHubReleaseAdapter().scan(FakeClient(routes), GitHubReleaseSource("o/r"))
    return str(raised.value)


REQUIRED = [
    "/repos/o/r/releases/latest",
    f"object:{sha('a')}",
    f"/repos/o/r/commits/{sha('new')}/check-suites",
    f"/repos/o/r/commits/{sha('new')}/statuses",
]


@pytest.mark.parametrize("route", REQUIRED)
@pytest.mark.parametrize("in_actions", [True, False])
def test_fine_grained_token_on_a_private_repository(route, in_actions, monkeypatch):
    if in_actions:
        monkeypatch.setenv("GITHUB_ACTIONS", "true")
    text = stopped(refused(BY_PERSONAL, fine_grained=True), route=route)
    assert text.endswith(f"{FINE_GRAINED_MESSAGE} GitHub said: {BY_PERSONAL}")


def test_refused_required_read_keeps_its_status():
    with pytest.raises(AdapterError) as raised:
        scan({**range_routes([commit("a")]), REQUIRED[-1]: refused(BY_INTEGRATION)})
    assert raised.value.__cause__.status == 403


@pytest.mark.parametrize("route", REQUIRED)
def test_missing_permission_in_a_workflow(route, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert stopped(refused(BY_INTEGRATION), route=route).endswith(f"{WORKFLOW_MESSAGE} GitHub said: {BY_INTEGRATION}")


def test_workflow_advice_only_for_the_workflows_token(monkeypatch):
    assert stopped(refused(BY_INTEGRATION)).endswith("the usual message")  # not in Actions
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert stopped(refused("Resource protected by organization SAML enforcement.")).endswith("the usual message")
    assert stopped(refused(BY_PERSONAL)).endswith("the usual message")  # the user's own token in a workflow


def test_no_claim_about_a_private_repository():
    assert stopped(refused(BY_PERSONAL, fine_grained=True), private=False).endswith("the usual message")
    assert stopped(refused("The organization forbids this token.", fine_grained=True)).endswith("the usual message")
    # Before the repository was read, evgraph does not know that it is private.
    assert stopped(refused(BY_PERSONAL, fine_grained=True), route="/repos/o/r").endswith("the usual message")


def test_agreed_words():
    assert FINE_GRAINED_MESSAGE == (
        "GitHub does not let fine-grained tokens read checks on a private repository, and offers no permission "
        "for it. Run evgraph in GitHub Actions, or use `gh auth login`."
    )
    assert WORKFLOW_MESSAGE == (
        "The workflow's token may not read everything evgraph needs. Add this to the job: `permissions:` with "
        "`contents: read`, `pull-requests: read`, `checks: read`, `statuses: read`."
    )


RUNS = "/repos/o/r/actions/runs"


def scan_runs(answer, extended=True):
    client = FakeClient({**range_routes([commit("a")]), RUNS: answer})
    return client, lambda: GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", extended=extended))


def code_analysis(graph):
    return next(n.attributes for n in graph.nodes if n.id == "lookup_code-analysis")


def test_missing_actions_permission_is_recorded():
    assert code_analysis(scan_runs(refused(BY_INTEGRATION))[1]()) == {
        "place": "code-analysis", "result": "not-allowed", "missing_permission": "actions: read"}


@pytest.mark.parametrize("answer", [refused("Upgrade to GitHub Pro"), not_found()])
def test_other_refusals_name_no_permission(answer):
    assert code_analysis(scan_runs(answer)[1]()) == {"place": "code-analysis", "result": "not-allowed"}


def test_allowed_read_is_not_called_a_look():
    assert code_analysis(scan_runs({"total_count": 0, "workflow_runs": []})[1]())["result"] == "did-not-look"


@pytest.mark.parametrize("answer", [
    GitHubError("could not reach GitHub"), GitHubError("slow down", status=403), GitHubError("slow down", status=429),
    GitHubError("refused the token", status=401), GitHubError("answered 502", status=502), {"odd": 1}, [],
])
def test_other_errors_of_an_optional_read_stop_the_report(answer):
    with pytest.raises(AdapterError):
        scan_runs(answer)[1]()


def test_workflow_runs_are_asked_last_for_the_released_commit_under_the_real_name():
    routes = range_routes([commit("a")])
    routes["/repos/O/R"] = routes["/repos/o/r"]
    client = FakeClient(routes)
    GitHubReleaseAdapter().scan(client, GitHubReleaseSource("O/R", extended=True))
    assert client.params[RUNS] == {"head_sha": sha("new"), "per_page": 100, "page": 1}
    assert client.requests[-1] == RUNS


def test_plain_report_reads_nothing_extra():
    client, scan = scan_runs(AssertionError("must not be asked"), extended=False)
    for path in ("/repos/o/r/releases/latest", "/repos/o/r/releases/tags/v1.1.0"):  # recorded answers may lack these
        del client.routes[path]["id"], client.routes[path]["immutable"]
    graph = scan()
    assert not {"lookup_code-analysis", "lookup_security-tools"} & {n.id for n in graph.nodes}
    assert "File" not in {n.type for n in graph.nodes}
    tree = f"/repos/o/r/git/trees/{sha('new')}"
    settings = {route for route in client.routes if route.startswith((
        "ref:", "/repos/o/r/rule", "/repos/o/r/branches/", "/repos/o/r/environments", "/repos/o/r/private-"))}
    assert len(settings) == 7
    records = {"/repos/o/r/security-advisories", "/repos/o/r/dependabot/alerts", "/advisories"}
    assert records <= client.routes.keys()
    extra = {RUNS, tree, "/repos/o/r/releases/1/assets", "/repos/o/.github", *settings, *records}
    assert not extra & set(client.requests)
    assert client.requests.count(f"object:{sha('a')}") == 1  # its signature is not asked for
    assert "immutable" not in graph.node("release_v1.1.0").attributes


def test_required_refusal_comes_first(monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    client, scan = scan_runs(refused(BY_INTEGRATION))
    client.routes[f"/repos/o/r/commits/{sha('new')}/check-suites"] = refused(BY_INTEGRATION)
    with pytest.raises(AdapterError, match="The workflow's token"):
        scan()
    assert RUNS not in client.requests
