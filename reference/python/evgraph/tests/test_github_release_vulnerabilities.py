import json
import traceback
import urllib.error
from http.client import BadStatusLine, InvalidURL

import pytest

from evgraph.adapters._github_client import WORKFLOW_MESSAGE, GitHubError
from evgraph.adapters.github_release import GitHubReleaseAdapter, GitHubReleaseSource
from evgraph_core import AdapterError, graph_to_dict
from github_fakes import (
    BY_INTEGRATION,
    FakeClient,
    add_files,
    add_history,
    add_pull,
    add_tag,
    commit,
    not_found,
    range_routes,
    refused,
    release,
)
from test_github_client import Response, http_error
from test_github_client import client as real_client

BASE = "/repos/o/r"
ALERTS = f"{BASE}/dependabot/alerts"
ADVISORIES = f"{BASE}/security-advisories"
DATABASE = "/advisories"
RELEASES = f"{BASE}/releases"

SECRET = {
    "number": 4711,
    "state": "open",
    "html_url": "https://github.com/o/r/security/dependabot/4711",
    "security_advisory": {"ghsa_id": "GHSA-open-open-open", "summary": "open hole"},
    "dependency": {"package": {"name": "leaky-package"}},
    "fixed_at": None,
    "dismissed_at": None,
}
FIXED = {**SECRET, "number": 12, "state": "fixed", "fixed_at": "2026-01-02T00:00:00Z"}
DISMISSED = {**SECRET, "number": 13, "state": "dismissed", "dismissed_at": "2026-01-03T00:00:00Z"}
SECRET_WORDS = ("4711", "leaky", "GHSA", "open", "hole")


def ghsa(number):
    return f"GHSA-0000-0000-{number:04}"


def advisory(ghsa_id, *, state="published", severity="high", fixed="1.1.0", package="widget"):
    return {
        "ghsa_id": ghsa_id,
        "state": state,
        "severity": severity,
        "published_at": "2026-01-10T00:00:00Z",
        "vulnerabilities": [{"package": {"ecosystem": "pip", "name": package}, "patched_versions": fixed}],
    }


def entry(ghsa_id, *, severity="high", fixed="1.1.0", withdrawn=None):
    return {
        "ghsa_id": ghsa_id,
        "severity": severity,
        "withdrawn_at": withdrawn,
        "vulnerabilities": [{"first_patched_version": fixed}],
    }


def scanned(*, alerts=(), advisories=(), database=(), pull=None, change=None, since=None, client=FakeClient):
    """`pull` is the author, the kind of account and the changed files of pull request 7."""
    routes = range_routes([commit("a")])
    routes.update({ALERTS: alerts, ADVISORIES: advisories, DATABASE: database})
    routes[f"{RELEASES}/tags/v1.0.0"] = release("v1.0.0", "2026-01-01T00:00:00Z")
    if pull is not None:
        author, kind, files = pull
        add_pull(routes, 7, ["a"], author=author, kind=kind, files=files)
    if change:
        change(routes)
    client = client(routes)
    return GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", since=since, extended=True)), client


def place(graph, name):
    return graph.node(f"lookup_{name}").attributes


def everything_said(error):
    """What a traceback prints, without its lines of code, and every cause and context, printed or not."""
    said, waiting = [], [error]
    while waiting:
        each = waiting.pop()
        said += [str(each), repr(each), *traceback.format_exception_only(type(each), each), *map(repr, each.args)]
        said += [repr(value) for value in vars(each).values()]
        waiting += [other for other in (each.__cause__, each.__context__) if other is not None]
    return " ".join(said)


# --- Alerts ---


def test_only_handled_alerts_are_asked_for():
    _, client = scanned(alerts=[FIXED])
    assert client.params[ALERTS] == {"state": "fixed,dismissed"}


@pytest.mark.parametrize("state", ["open", "auto_dismissed", "new", None])
def test_an_open_alert_stops_the_report_and_is_not_named(state):
    with pytest.raises(AdapterError) as error:
        scanned(alerts=[FIXED, {**SECRET, "state": state}])
    assert not any(word in everything_said(error.value) for word in SECRET_WORDS)


@pytest.mark.parametrize("alert", [
    {name: value for name, value in SECRET.items() if name != "state"},
    {**SECRET, "state": ["open"]},
    "open hole 4711",
    ["open hole"],
    None,
    {**FIXED, "fixed_at": "open hole 4711"},
    {**FIXED, "fixed_at": 4711},
    {**FIXED, "fixed_at": "0001-01-01T00:00:00+14:00"},  # before the first moment that Python knows
    {**FIXED, "fixed_at": "2026-01-02T00:00:00"},
    {**DISMISSED, "dismissed_at": "open hole 4711"},
    {name: value for name, value in FIXED.items() if name != "fixed_at"},
])
def test_an_alert_of_the_wrong_form_stops_the_report_and_is_not_named(alert):
    with pytest.raises(AdapterError, match="unexpected answer") as error:
        scanned(alerts=[FIXED, alert])
    assert not any(word in everything_said(error.value) for word in (*SECRET_WORDS, "0001"))


def alerts_through_the_real_client(*answers):
    """A scan in which GitHubClient reads the alerts, and gets these answers for them."""
    github, opener = real_client(*answers)

    class Client(FakeClient):
        def get_all(self, path, params=None, key=None):
            return (github if path == ALERTS else super()).get_all(path, params, key)

    return lambda: scanned(client=Client)[0], opener


def next_page(path):
    return {"Link": f'<https://api.github.com{path}>; rel="next"'}


SAID = {"message": "alert 4711 leaky-package open hole"}
ONE_ALERT = f"{ALERTS}/4711"
BROKEN = json.dumps([SECRET]).encode()[:-1]
ODD = f"GitHub sent an unexpected answer for {ALERTS}. Run the command again later."
OUTSIDE = {"Location": "https://example.org/leaky/4711"}


def test_an_open_alert_on_the_second_page_stops_the_report_and_is_not_named():
    following = f"{ALERTS}?state=fixed%2Cdismissed&after=x"
    scan, opener = alerts_through_the_real_client(Response([FIXED], next_page(following)), Response([SECRET]))
    with pytest.raises(AdapterError, match="unexpected answer") as error:
        scan()
    assert [request.full_url for request in opener.requests] == [
        f"https://api.github.com{ALERTS}?per_page=100&state=fixed%2Cdismissed", f"https://api.github.com{following}"]
    assert not any(word in everything_said(error.value) for word in SECRET_WORDS)


@pytest.mark.parametrize("answers, message", [
    ([http_error(500, SAID)], f"GitHub answered 500 for {ALERTS}. Run the command again later."),
    ([http_error(422, SAID)], f"GitHub answered 422 for {ALERTS}. Run the command again later."),
    ([http_error(302, None, {"Location": ONE_ALERT}), http_error(502, SAID)],
     f"GitHub answered 502 for {ALERTS}. Run the command again later."),
    ([http_error(302, None, {"Location": ONE_ALERT}), Response(BROKEN)], ODD),
    ([http_error(302, None, {"Location": ONE_ALERT}), Response(SECRET)], ODD),
    ([Response([FIXED], next_page(ONE_ALERT)), Response(BROKEN)], ODD),
    ([Response([FIXED], next_page(ONE_ALERT)), Response(SECRET)], ODD),
    ([Response([FIXED], next_page(ONE_ALERT)), http_error(500, SAID)],
     f"GitHub answered 500 for {ALERTS}. Run the command again later."),
    ([Response(BROKEN)], ODD),
    ([http_error(302, None, OUTSIDE)], ODD),
    ([http_error(302, None, {"Location": ONE_ALERT})] * 6, ODD),
    # The text of these errors can be a line of the answer or an address.
    ([BadStatusLine("alert 4711 leaky")], "could not reach GitHub. Check the network and run the command again."),
    ([InvalidURL("/dependabot/alerts/4711 leaky")],
     "could not reach GitHub. Check the network and run the command again."),
    # These keep their words, which GitHub did not write.
    ([urllib.error.URLError("no route")],
     "could not reach GitHub (no route). Check the network and run the command again."),
    ([TimeoutError("timed out")], "could not reach GitHub (timed out). Check the network and run the command again."),
    ([http_error(403, SAID, {"x-ratelimit-remaining": "0", "x-ratelimit-reset": "0"})],
     "GitHub's rate limit is used up. It resets at 1970-01-01 00:00:00 UTC. Run the command again then."),
    ([http_error(429, SAID, {"retry-after": "60"})], "GitHub asked to slow down. Run the command again in 60 seconds."),
    ([http_error(429, SAID, {"retry-after": "4711 leaky"})],
     "GitHub asked to slow down. Run the command again in a few minutes."),
    ([http_error(401, SAID)],
     "GitHub refused the token. It may be expired or mistyped. Set a valid GH_TOKEN, or run `gh auth login`."),
])
def test_an_error_of_the_alerts_holds_no_word_and_no_address_that_github_sent(answers, message):
    scan, opener = alerts_through_the_real_client(*answers)
    with pytest.raises(AdapterError) as error:
        scan()
    assert str(error.value).endswith(message)
    assert not opener.answers
    assert not any(word in everything_said(error.value) for word in SECRET_WORDS)


@pytest.mark.parametrize("answers", [
    [http_error(403, SAID)],
    [http_error(404, SAID)],
    [http_error(302, None, {"Location": ONE_ALERT}), http_error(403, SAID)],
    [Response([FIXED], next_page(ONE_ALERT)), http_error(403, SAID)],
    [Response([FIXED], next_page(ONE_ALERT)), http_error(404, SAID)],
])
def test_nothing_that_github_said_with_a_refusal_is_kept(answers):
    graph = alerts_through_the_real_client(*answers)[0]()
    assert place(graph, "alerts") == {"place": "alerts", "result": "not-allowed", "as_of": "scan"}
    assert not any(word in json.dumps(graph_to_dict(graph)) for word in ("4711", "leaky", "open hole"))


def test_handled_alerts_are_only_counted():
    graph, _ = scanned(alerts=[FIXED])
    text = json.dumps(graph_to_dict(graph))
    assert (place(graph, "alerts")["fixed"], place(graph, "alerts")["dismissed"]) == (1, 0)
    assert not any(word in text for word in ("GHSA-open", "leaky", "open hole", "dependabot/"))


@pytest.mark.parametrize("alerts, fixed, dismissed, last, last_fixed", [
    ([], 0, 0, None, None),
    ([FIXED], 1, 0, "2026-01-02T00:00:00Z", "2026-01-02T00:00:00Z"),
    ([DISMISSED], 0, 1, "2026-01-03T00:00:00Z", None),
    ([DISMISSED, FIXED, {**FIXED, "fixed_at": "2026-01-01T00:00:00Z"}], 2, 1,
     "2026-01-03T00:00:00Z", "2026-01-02T00:00:00Z"),
    # GitHub's description lets a date be null. Then the last one is not known.
    ([FIXED, {**FIXED, "fixed_at": None}], 2, 0, None, None),
    ([FIXED, {**DISMISSED, "dismissed_at": None}], 1, 1, None, "2026-01-02T00:00:00Z"),
])
def test_what_is_kept_of_the_alerts(alerts, fixed, dismissed, last, last_fixed):
    assert place(scanned(alerts=alerts)[0], "alerts") == {
        "place": "alerts",
        "result": "looked",
        "fixed": fixed,
        "dismissed": dismissed,
        "last": last,
        "last_fixed": last_fixed,
        "as_of": "scan",
    }


@pytest.mark.parametrize("answer, permission", [
    (refused("Dependabot alerts are disabled for this repository."), None),
    (refused(BY_INTEGRATION), "vulnerability-alerts: read"),
    (refused("You are not authorized to perform this operation."), None),
    (not_found(), None),
])
def test_alerts_that_are_not_shown(answer, permission):
    found = place(scanned(alerts=answer)[0], "alerts")
    assert (found["result"], found.get("optional_permission")) == ("not-allowed", permission)
    assert not {"missing_permission", "fixed", "dismissed", "last", "last_fixed"} & found.keys()


# --- Advisories ---


def test_only_published_advisories_are_asked_for():
    _, client = scanned()
    assert client.params[ADVISORIES] == {"state": "published"}


@pytest.mark.parametrize("state", ["draft", "triage", "closed", None])
def test_a_draft_advisory_stops_the_report(state):
    with pytest.raises(AdapterError) as error:
        scanned(advisories=[advisory(ghsa(1)), advisory("GHSA-0000-0000-000d", state=state)])
    assert "GHSA" not in everything_said(error.value)


def test_an_advisory_with_its_release_and_the_database():
    graph, client = scanned(
        advisories=[advisory(ghsa(1), fixed="1.1.0, 0.9.9")], database=[entry(ghsa(1), fixed="1.1.0")]
    )
    node = graph.node(f"advisory_{ghsa(1)}")
    assert node.type == "Advisory"
    assert node.source["url"] == "https://github.com/o/r/security/advisories/GHSA-0000-0000-0001"
    assert node.attributes == {
        "ghsa_id": ghsa(1),
        "severity": "high",
        "published_at": "2026-01-10T00:00:00Z",
        "fixed_versions": ["1.1.0", "0.9.9"],
        "released": ["v1.1.0"],
        "database": "agrees",
        "as_of": "scan",
    }
    assert ("release_v1.1.0", "HAS_ADVISORY", f"advisory_{ghsa(1)}") in {
        (e.source_id, e.type, e.target_id) for e in graph.edges
    }
    assert place(graph, "advisories") == {"place": "advisories", "result": "looked", "count": 1, "as_of": "scan"}
    assert client.requests.count(RELEASES) == 1  # read once, to find the previous release


def test_what_the_database_holds_for_each_advisory():
    graph, client = scanned(
        advisories=[advisory(ghsa(1)), advisory(ghsa(2), package="gadget"), advisory(ghsa(3)),
                    advisory(ghsa(4), package=None)],
        database=[entry(ghsa(2), severity="low"), entry(ghsa(1)), entry(ghsa(9))],
    )
    found = {n.attributes["ghsa_id"]: n.attributes["database"] for n in graph.nodes if n.type == "Advisory"}
    assert found == {ghsa(1): "agrees", ghsa(2): "differs", ghsa(3): "absent", ghsa(4): "nothing"}
    assert client.params[DATABASE] == {"affects": "gadget,widget"}


def test_a_record_found_by_the_package_of_another_advisory_is_compared():
    graph, client = scanned(
        advisories=[advisory(ghsa(1)), advisory(ghsa(2), package="")], database=[entry(ghsa(1)), entry(ghsa(2))]
    )
    assert client.params[DATABASE] == {"affects": "widget"}
    assert [graph.node(f"advisory_{ghsa(i)}").attributes["database"] for i in (1, 2)] == ["agrees", "agrees"]


def test_the_database_is_asked_for_50_packages_at_a_time():
    asked = []

    class Client(FakeClient):
        def get_all(self, path, params=None, key=None):
            if path == DATABASE:
                asked.append(params["affects"].split(","))
            return super().get_all(path, params, key)

    scanned(advisories=[advisory(ghsa(i), package=f"p{i}") for i in range(101)], client=Client)
    assert [len(names) for names in asked] == [50, 50, 1]
    assert len({name for names in asked for name in names}) == 101


def test_an_advisory_that_github_sends_twice_counts_once():
    """A list that changes while its pages are read can repeat one."""
    graph, _ = scanned(advisories=[advisory(ghsa(1)), advisory(ghsa(2)), advisory(ghsa(1))])
    assert place(graph, "advisories")["count"] == 2
    linked = [e.target_id for e in graph.edges if e.type == "HAS_ADVISORY"]
    assert linked == [n.id for n in graph.nodes if n.type == "Advisory"]
    assert linked == [f"advisory_{ghsa(1)}", f"advisory_{ghsa(2)}"]


@pytest.mark.parametrize("answer", [refused("no"), refused(BY_INTEGRATION), not_found()])
def test_a_refused_database_beside_allowed_advisories(answer):
    graph, _ = scanned(advisories=[advisory(ghsa(1)), advisory(ghsa(2), package=None)], database=answer)
    assert place(graph, "advisories")["result"] == "looked"
    assert graph.node(f"advisory_{ghsa(1)}").attributes["database"] == "not-allowed"
    assert graph.node(f"advisory_{ghsa(1)}").attributes["released"] == ["v1.1.0"]
    assert graph.node(f"advisory_{ghsa(2)}").attributes["database"] == "nothing"  # could not be asked about anyway


@pytest.mark.parametrize("answer", [refused("no"), refused(BY_INTEGRATION), not_found()])
def test_refused_advisories(answer):
    graph, client = scanned(advisories=answer)
    assert place(graph, "advisories") == {"place": "advisories", "result": "not-allowed", "as_of": "scan"}
    assert "Advisory" not in {n.type for n in graph.nodes}
    assert DATABASE not in client.requests


def test_empty_fields_of_an_advisory():
    nothing = {**advisory(ghsa(1), severity=None), "vulnerabilities": None}
    no_package = advisory(ghsa(2))
    no_package["vulnerabilities"][0]["package"] = None
    graph, client = scanned(advisories=[nothing, no_package])
    first, second = (graph.node(f"advisory_{ghsa(i)}").attributes for i in (1, 2))
    assert (first["severity"], first["fixed_versions"], first["released"], first["database"]) == (
        None, [], [], "nothing")
    assert (second["fixed_versions"], second["database"]) == (["1.1.0"], "nothing")
    assert DATABASE not in client.requests  # there is no package to ask about


def test_a_package_that_cannot_be_asked_about():
    graph, client = scanned(advisories=[advisory(ghsa(1), package="one, two"), advisory(ghsa(2), package="@a/b")])
    assert client.params[DATABASE] == {"affects": "@a/b"}
    assert [graph.node(f"advisory_{ghsa(i)}").attributes["database"] for i in (1, 2)] == ["nothing", "absent"]


@pytest.mark.parametrize("change", [
    {"ghsa_id": None},
    {"ghsa_id": 7},
    {"ghsa_id": ""},
    {"ghsa_id": "GHSA-1"},
    {"ghsa_id": "GHSA-0000-0000-00001"},
    {"ghsa_id": "CVE-0000-0000-0001"},
    # These could become equal to another id after cleaning.
    {"ghsa_id": "GHSA-0000-0000-0001\u200b"},
    {"ghsa_id": "GHSA-0000-0000-0001\n"},
    {"ghsa_id": "GHSA-0000-0000-0001 jo@corp.example"},
    {"ghsa_id": "GHSA-0000-0000-000\u0661"},  # a digit of another script
    {"severity": 7},
    {"severity": ["high"]},
    {"published_at": None},
    {"published_at": "yesterday"},
    {"published_at": "2026-01-10T00:00:00"},  # in which time zone?
    {"vulnerabilities": 7},
    {"vulnerabilities": [{"package": {"name": 7}, "patched_versions": None}]},
    {"vulnerabilities": [{"package": None, "patched_versions": 7}]},
])
def test_an_advisory_of_the_wrong_form_stops_the_report(change):
    with pytest.raises(AdapterError, match="unexpected answer"):
        scanned(advisories=[{**advisory(ghsa(1)), **change}])


def test_with_since_the_releases_are_read_only_for_advisories():
    without, asked = scanned(since="v1.0.0")
    assert not {RELEASES, DATABASE} & set(asked.requests)
    assert place(without, "advisories")["count"] == 0
    graph, asked = scanned(since="v1.0.0", advisories=[advisory(ghsa(1), fixed="1.0.0, 1.1.0")])
    assert asked.requests.count(RELEASES) == 1
    assert graph.node(f"advisory_{ghsa(1)}").attributes["released"] == ["v1.0.0", "v1.1.0"]


def test_drafts_are_no_releases():
    def change(routes):
        routes[RELEASES] = [*routes[RELEASES], release("v0.9.0", draft=True)]

    graph, _ = scanned(change=change, advisories=[advisory(ghsa(1), fixed="0.9.0")])
    assert graph.node(f"advisory_{ghsa(1)}").attributes["released"] == []


def test_the_scanned_release_wins_among_releases_with_one_version():
    def change(routes):
        routes[RELEASES] = [release("api@1.1.0"), *routes[RELEASES]]

    graph, _ = scanned(change=change, advisories=[advisory(ghsa(1))])
    assert graph.node(f"advisory_{ghsa(1)}").attributes["released"] == ["v1.1.0"]


@pytest.mark.parametrize("tag, fixed, released", [
    ("v1.2.0", "1.2", ["v1.2.0"]),
    ("v1.2", "1.2.0, 1.2", ["v1.2"]),
    ("v1.2.0-rc.1", "1.2", []),
    ("7.1.2-33", "7.1.2-33", ["7.1.2-33"]),
    ("7.1.2-33", "7.1.2", []),
    ("v1.1.0", ">=1.0.5 <1.1.0 || >=1.1.4", []),  # it has the hole that 1.1.4 closed
])
def test_a_release_with_the_number_of_a_fixed_version(tag, fixed, released):
    routes = range_routes([commit("a")], tag=tag, previous="v1.0.0" if tag.startswith("v") else "1.0.0")
    routes[ADVISORIES] = [advisory(ghsa(1), fixed=fixed)]
    graph = GitHubReleaseAdapter().scan(FakeClient(routes), GitHubReleaseSource("o/r", extended=True))
    assert graph.node(f"advisory_{ghsa(1)}").attributes["released"] == released


def test_fixed_versions_are_recorded_as_the_advisory_writes_them():
    graph, _ = scanned(advisories=[advisory(ghsa(1), fixed="1.1, 1.1.0, 7.1.2-33, <1.5")])
    assert graph.node(f"advisory_{ghsa(1)}").attributes["fixed_versions"] == ["1.1", "1.1.0", "7.1.2-33"]


def test_a_tag_with_an_email_address_is_cleaned():
    def change(routes):
        routes[RELEASES] = [*routes[RELEASES], release("jo@corp.example-0.9.0", "2025-01-01T00:00:00Z")]

    graph, _ = scanned(change=change, advisories=[advisory(ghsa(1), fixed="0.9.0")])
    assert graph.node(f"advisory_{ghsa(1)}").attributes["released"] == ["[email removed]"]
    assert "corp.example" not in json.dumps(graph_to_dict(graph))


def test_the_tag_of_the_scanned_release_is_written_as_in_its_node():
    tag = "jo@corp.example-1.1.0"
    routes = range_routes([commit("a")], tag=tag, previous="jo@corp.example-1.0.0")
    routes[ADVISORIES] = [advisory(ghsa(1))]
    add_tag(routes, "jo%40corp.example-1.1.0", "new")
    add_tag(routes, "jo%40corp.example-1.0.0", "old")
    routes[f"{RELEASES}/tags/jo%40corp.example-1.1.0"] = release(tag)
    graph = GitHubReleaseAdapter().scan(FakeClient(routes), GitHubReleaseSource("o/r", extended=True))
    target = next(n for n in graph.nodes if n.type == "Release" and n.attributes["is_target"])
    assert graph.node(f"advisory_{ghsa(1)}").attributes["released"] == [target.attributes["tag"]]


def test_texts_of_an_advisory_are_cleaned():
    graph, _ = scanned(advisories=[advisory(ghsa(1), severity="high jo@corp.example")])
    assert graph.node(f"advisory_{ghsa(1)}").attributes["severity"] == "high [email removed]"


# --- Updates ---


def test_an_update_needs_a_real_bot():
    bot, _ = scanned(pull=("dependabot", "Bot", ["go.mod"]))
    person, asked = scanned(pull=("dependabot", "User", ["go.mod"]))
    assert bot.node("pull_7").attributes["update_by"] == "Dependabot"
    assert bot.node("pull_7").attributes["update_kinds"] == ["components"]
    assert "update_files_incomplete" not in bot.node("pull_7").attributes
    assert not {"update_by", "update_kinds"} & person.node("pull_7").attributes.keys()
    assert not any("files(" in query for query in asked.queries)
    assert place(bot, "updates") == place(person, "updates") == {"place": "updates", "result": "looked"}


def test_kinds_of_an_update():
    graph, _ = scanned(pull=("renovate", "Bot", [".github/workflows/ci.yml", "go.mod"]))
    found = graph.node("pull_7").attributes
    assert (found["update_by"], found["update_kinds"]) == ("Renovate", ["components", "workflows"])


@pytest.mark.parametrize("files, kinds", [
    ({"pageInfo": {"hasNextPage": True}, "nodes": [{"path": "go.mod"}]}, ["components"]),
    ({"pageInfo": {"hasNextPage": True}, "nodes": [{"path": "vendor/a.go"}]}, []),
    (None, []),
])
def test_an_incomplete_list_of_files(files, kinds):
    def change(routes):
        routes["pullRequest:7"]["files"] = files

    graph, _ = scanned(pull=("dependabot", "Bot", []), change=change)
    found = graph.node("pull_7").attributes
    assert (found["update_kinds"], found["update_files_incomplete"]) == (kinds, True)


@pytest.mark.parametrize("files", [
    {}, {"nodes": []}, {"pageInfo": {"hasNextPage": None}, "nodes": []},
    {"pageInfo": {"hasNextPage": False}, "nodes": None}, {"pageInfo": {"hasNextPage": False}, "nodes": [{"path": 7}]},
])
def test_files_of_the_wrong_form_stop_the_report(files):
    def change(routes):
        routes["pullRequest:7"]["files"] = files

    with pytest.raises(AdapterError, match="unexpected answer"):
        scanned(pull=("dependabot", "Bot", []), change=change)


def test_files_are_asked_for_20_pull_requests_at_a_time():
    names = [f"c{i}" for i in range(21)]
    routes = range_routes([commit(name) for name in names])
    for number, name in enumerate(names, 100):
        add_pull(routes, number, [name], author="dependabot", kind="Bot", files=["go.sum"])
    client = FakeClient(routes)
    graph = GitHubReleaseAdapter().scan(client, GitHubReleaseSource("o/r", extended=True))
    asked = [query for query in client.queries if "files(" in query]
    assert sorted(query.count("files(") for query in asked) == [1, 20]
    assert sum(n.attributes.get("update_kinds") == ["components"] for n in graph.nodes) == 21


def test_a_pull_request_from_before_the_release_is_no_update_of_it():
    """It is read only because it changed the threat model."""

    def change(routes):
        text = "# Threat model\nx\n"
        add_files(routes, {"SECURITY.md": text})
        add_history(routes, "SECURITY.md", ("z", text))
        add_pull(routes, 8, ["z"], author="dependabot", kind="Bot", files=["go.mod"])

    graph, client = scanned(change=change)
    assert "update_by" not in graph.node("pull_8").attributes
    assert not any("files(" in query for query in client.queries)


# --- Failures ---


@pytest.mark.parametrize("route", [ADVISORIES, DATABASE])  # for the alerts, see above
@pytest.mark.parametrize("failure", [
    GitHubError("could not reach GitHub"),
    GitHubError("the rate limit is used up", status=403),
    GitHubError("slow down", status=429),
    GitHubError("answered 502", status=502),
])
def test_a_failure_of_an_optional_read_stops_the_report(route, failure):
    with pytest.raises(AdapterError, match=str(failure)):
        scanned(advisories=[advisory(ghsa(1))], change=lambda routes: routes.update({route: failure}))


@pytest.mark.parametrize("needed", ["files", "releases"])
def test_a_required_read_that_is_refused_gives_the_usual_message(needed, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")

    class Client(FakeClient):
        def graphql(self, query, variables):
            if needed == "files" and "files(" in query:
                raise refused(BY_INTEGRATION)
            return super().graphql(query, variables)

    def change(routes):
        if needed == "releases":
            routes[RELEASES] = refused(BY_INTEGRATION)

    with pytest.raises(AdapterError) as error:
        scanned(pull=("dependabot", "Bot", []), advisories=[advisory(ghsa(1))], since="v1.0.0", change=change,
                client=Client)
    assert WORKFLOW_MESSAGE in str(error.value)
