import pytest

from evgraph.adapters._github_client import GitHubError
from evgraph.adapters._github_release_data import fetch_release
from github_fakes import (
    FakeClient,
    add_checks,
    add_pull,
    association,
    check_run,
    commit,
    page,
    pull_commit,
    range_routes,
    review,
    sha,
)


def fetch(routes):
    return fetch_release(FakeClient(routes), "o/r", None, None)


def one_pull(**details):
    routes = range_routes([commit("a")])
    add_pull(routes, 7, ["a"], **details)
    return routes


def status(number, state, at="2026-01-04T00:00:00Z", context="ci"):
    return {"id": number, "state": state, "context": context, "created_at": at}


def test_squash_merge_and_rebase_commits_map_to_one_pull():
    routes = range_routes([commit("a"), commit("b"), commit("c")])
    add_pull(routes, 7, ["a", "b", "c"])
    snapshot = fetch(routes)
    assert snapshot.pull_for_commit == {sha("a"): 7, sha("b"): 7, sha("c"): 7}
    assert [p.number for p in snapshot.pulls] == [7]


def test_pull_details():
    pull = fetch(one_pull(merged_by="carol", reviews=[review(1)])).pulls[0]
    assert (pull.author, pull.author_is_bot, pull.merged_by, pull.head_sha) == ("alice", False, "carol", sha("head7"))
    assert pull.commit_authors == ("alice",)
    found = pull.reviews[0]
    assert (found.id, found.reviewer, found.is_bot, found.can_push) == ("1", "bob", False, True)
    assert (found.state, found.commit_sha) == ("APPROVED", sha("head7"))


def without_match(*associations):
    routes = range_routes([commit("a")])
    routes[f"object:{sha('a')}"] = {"associatedPullRequests": page(list(associations))}
    snapshot = fetch(routes)
    assert snapshot.pulls == ()
    return snapshot.pull_for_commit


def test_open_pull_is_not_a_match():
    assert without_match(association(7, None)) == {}


def test_pull_merged_after_release_is_not_a_match():
    assert without_match(association(7, "2026-01-10T00:00:01Z")) == {}


def test_pull_into_another_repo_is_not_a_match():
    gone = {"number": 8, "mergedAt": "2026-01-05T00:00:00Z", "baseRepository": None}
    assert without_match(association(7, repo="fork/r"), gone) == {}


def test_earliest_merged_pull_is_chosen():
    routes = one_pull()
    routes[f"object:{sha('a')}"] = {
        "associatedPullRequests": page([association(9, "2026-01-06T00:00:00Z"), association(7)])
    }
    assert fetch(routes).pull_for_commit == {sha("a"): 7}


def test_matching_pull_on_a_later_page_is_found():
    routes = one_pull()
    first = [association(n, None) for n in range(10)]
    routes[f"object:{sha('a')}"] = {"associatedPullRequests": page(first, total=11, cursor="p2")}
    routes[f"object:{sha('a')}:after:p2"] = {"associatedPullRequests": page([association(7)], total=11)}
    assert fetch(routes).pull_for_commit == {sha("a"): 7}


def test_repository_name_is_taken_from_github():
    """A renamed repository still answers to its old name, but its pull requests carry the new one."""
    routes = one_pull()
    routes["/repos/O/old"] = {"full_name": "o/r"}
    snapshot = fetch_release(FakeClient(routes), "O/old", None, None)
    assert snapshot.repo == "o/r"
    assert snapshot.pull_for_commit == {sha("a"): 7}


def test_all_check_attempts_are_kept():
    runs = [
        check_run(1, "test", "failure", "2026-01-04T00:00:00Z", suite=5),
        check_run(2, "test", "success", "2026-01-06T00:00:00Z", suite=5),
    ]
    checks = fetch(one_pull(runs=runs)).pulls[0].checks
    assert [(c.id, c.group, c.name, c.conclusion) for c in checks] == [
        ("1", "5", "test", "failure"),
        ("2", "5", "test", "success"),
    ]


def test_check_runs_are_requested_with_every_attempt():
    """GitHub's default hides a failure that was later re-run."""
    asked = []

    class Recording(FakeClient):
        def get_all(self, path, params=None, key=None):
            if path.endswith("/check-runs"):
                asked.append(params)
            return super().get_all(path, params, key)

    fetch_release(Recording(one_pull()), "o/r", None, None)
    assert asked == [{"filter": "all"}, {"filter": "all"}]


def test_commit_statuses_become_checks():
    statuses = [status(1, "error"), status(2, "failure"), status(3, "pending", context="slow"), status(4, "success")]
    checks = fetch(one_pull(statuses=statuses)).pulls[0].checks
    assert [c.conclusion for c in checks] == ["failure", "failure", None, "success"]
    assert {c.group for c in checks} == {"status"}
    assert checks[2].completed_at is None
    assert checks[0].id == "status_1"


def test_release_checks_are_those_of_the_released_commit():
    routes = one_pull()
    add_checks(routes, "new", [check_run(9, "publish")])
    assert [c.name for c in fetch(routes).release_checks] == ["publish"]


@pytest.mark.parametrize("name", ["new", "head7"])
def test_too_many_check_suites_raise(name):
    """GitHub lists the checks of the newest 1000 suites only."""
    routes = one_pull()
    routes[f"/repos/o/r/commits/{sha(name)}/check-suites"] = {"total_count": 1001}
    with pytest.raises(GitHubError, match="1001 check suites"):
        fetch(routes)


def test_unlinked_primary_author_sets_flag():
    assert fetch(one_pull(commits=[pull_commit("head7", None)])).pulls[0].has_unknown_author is True


def test_missing_pull_author_sets_flag():
    pull = fetch(one_pull(author=None)).pulls[0]
    assert (pull.author, pull.has_unknown_author) == (None, True)


def test_linked_coauthors_are_authors():
    pull = fetch(one_pull(commits=[pull_commit("head7", "alice", "bob")])).pulls[0]
    assert pull.commit_authors == ("alice", "bob")


def test_unlinked_coauthor_does_not_set_flag():
    pull = fetch(one_pull(commits=[pull_commit("head7", "alice", None)])).pulls[0]
    assert pull.has_unknown_author is False
    assert pull.commit_authors == ("alice",)


def test_who_only_made_merge_commits_is_kept_apart():
    """Pressing "Update branch" makes a merge commit in the reviewer's name."""
    commits = [
        pull_commit("c1", "alice"),
        pull_commit("c2", "bob", parents=2),
        pull_commit("c3", "carol", parents=2),
        pull_commit("head7", "carol"),
    ]
    pull = fetch(one_pull(commits=commits)).pulls[0]
    assert pull.commit_authors == ("alice", "carol")
    assert pull.merge_authors == ("bob",)


def test_reviews_and_commits_past_first_page_are_read():
    routes = one_pull(
        reviews=page([review(n) for n in range(100)], total=101, cursor="r2"),
        commits=page([pull_commit(f"c{n}") for n in range(100)], total=101, cursor="c2"),
    )
    routes["pullRequest:7:after:r2"] = {"reviews": page([review(100, "zoe")], total=101)}
    routes["pullRequest:7:after:c2"] = {"commits": page([pull_commit("head7", "yan")], total=101)}
    pull = fetch(routes).pulls[0]
    assert len(pull.reviews) == 101
    assert pull.commit_authors == ("alice", "yan")


def test_commit_authors_past_first_page_are_read():
    crowded = pull_commit("head7", "alice")
    crowded["commit"]["authors"] = page([{"user": {"login": "alice"}}], total=2, cursor="a2")
    routes = one_pull(commits=[crowded])
    routes[f"object:{sha('head7')}:after:a2"] = {"authors": page([{"user": {"login": "bob"}}], total=2)}
    assert fetch(routes).pulls[0].commit_authors == ("alice", "bob")


def test_fewer_reviews_than_github_states_raise():
    with pytest.raises(GitHubError, match="1 of 2"):
        fetch(one_pull(reviews=page([review(1)], total=2)))


def test_a_review_not_yet_submitted_is_left_out():
    assert fetch(one_pull(reviews=[review(1, state="PENDING", at=None)])).pulls[0].reviews == ()


def test_rewritten_commits_are_not_looked_up():
    routes = range_routes([commit("a2", "fix", "x")], [commit("a1", "fix", "x")], status="diverged")
    client = FakeClient(routes)
    snapshot = fetch_release(client, "o/r", None, None)
    assert snapshot.range.same_content == {sha("a2"): sha("a1")}
    assert f"object:{sha('a2')}" not in client.requests
    assert snapshot.pull_for_commit == {}


def test_more_commits_and_pulls_than_one_query_holds():
    names = [f"n{i}" for i in range(120)]
    routes = range_routes([commit(n) for n in names])
    for i, name in enumerate(names):
        add_pull(routes, i + 1, [name])
    snapshot = fetch(routes)
    assert [p.number for p in snapshot.pulls] == list(range(1, 121))


def test_a_bot_or_someone_without_push_access_is_recorded_as_such():
    reviews = [review(1, "helper", kind="Bot"), review(2, "eve", can_push=False)]
    bot, outsider = fetch(one_pull(author="app", kind="Bot", reviews=reviews)).pulls[0].reviews
    assert (bot.is_bot, bot.can_push) == (True, True)
    assert (outsider.is_bot, outsider.can_push) == (False, False)
    assert fetch(one_pull(author="app", kind="Bot")).pulls[0].author_is_bot is True


def test_a_pending_status_that_was_replaced_is_left_out():
    """A service posts "pending" and then the result as separate records. GitHub lists the newest first."""
    replaced = [status(3, "success"), status(2, "pending"), status(1, "pending"), status(4, "pending", context="slow")]
    for statuses in (replaced, replaced[::-1]):
        checks = fetch(one_pull(statuses=statuses)).pulls[0].checks
        assert [(c.id, c.conclusion) for c in checks] == [("status_3", "success"), ("status_4", None)]


def many_commits(stated=251, listed=251):
    names = [f"m{i}" for i in range(listed)]
    routes = one_pull(commits=page([pull_commit(n) for n in names[:100]], total=stated, cursor="c2"))
    routes["pullRequest:7"]["baseRefOid"] = sha("base")
    path = f"/repos/o/r/compare/{sha('base')}...{sha('head7')}"
    routes[path] = {"total_commits": listed, "commits": [commit(n) for n in names]}
    for name in names:
        routes[f"object:{sha(name)}"] = pull_commit(name, "zoe" if name == "m250" else "alice")["commit"]
    return routes


def test_more_commits_than_a_pull_request_lists_are_read_another_way():
    """GitHub lists at most 250 commits of a pull request."""
    assert fetch(many_commits()).pulls[0].commit_authors == ("alice", "zoe")


def test_a_large_pull_request_that_cannot_be_read_completely_raises():
    with pytest.raises(GitHubError, match="#7 has 300 commits"):
        fetch(many_commits(stated=300))
