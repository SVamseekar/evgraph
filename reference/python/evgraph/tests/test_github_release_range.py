from datetime import datetime, timedelta, timezone

import pytest

from evgraph.adapters._github_client import GitHubError
from evgraph.adapters._github_release_data import ReleaseInfo, choose_previous, fetch_range, parse_github_time
from github_fakes import FakeClient, commit, not_found, range_routes, release, sha

DAY = datetime(2026, 1, 1, tzinfo=timezone.utc)


def info(tag, day=0, prerelease=False):
    return ReleaseInfo(
        tag=tag, commit_sha="", published_at=DAY + timedelta(days=day), prerelease=prerelease
    )


def previous_tag(target, *others):
    chosen = choose_previous(target, [target, *others])
    return chosen and chosen.tag


def test_times_are_read_in_utc():
    assert parse_github_time("2026-01-01T00:00:00Z") == DAY == parse_github_time("2026-01-01T02:00:00+02:00")


@pytest.mark.parametrize("value", ["2026-01-10T00:00:00", "2026-01-10", "2026-01-10 00:00", "yesterday", "", "Z"])
def test_a_time_without_a_zone_is_refused(value):
    """It would be read in the time zone of the machine."""
    with pytest.raises(ValueError):
        parse_github_time(value)


def test_previous_is_next_lower_version():
    others = [info("v8.3.0", 5), info("v8.2.3", 3), info("v8.1.0", 1)]
    assert previous_tag(info("v8.2.4", 6), *others) == "v8.2.3"


@pytest.mark.parametrize(
    "target, lower, lowest",
    [
        ("v1.10.0", "v1.9.0", "v1.2.0"),
        ("v2.0.0rc10", "v2.0.0rc9", "v2.0.0rc2"),
        ("log4j-2.10.0", "log4j-2.9.0", "log4j-2.8.0"),
        ("release-1.1", "release-1.0.5", "release-1.0"),
        ("v1.1.0", "v1.0.0.post1", "v1.0.0"),
        ("1.0.0.post1", "1.0.0", "1.0.0rc1"),
        ("V_9_2_P1", "V_9_1_P1", "V_9_0_P1"),
        ("v1.1.0", "v1.0.0-r1", "v1.0.0"),
        ("v1.1.0", "v1.0.0-patch.1", "v1.0.0"),
        ("v1.1.0", "v1.0.0.SP1", "v1.0.0"),
        ("9.2p1", "9.2", "9.1p1"),
        ("v1.0.0-hotfix.2", "v1.0.0-hotfix.1", "v1.0.0"),
        ("v1.0.0", "v1.0.0-rev", "v0.9.0"),
        ("go1.21", "go1.20", "go1.9"),
    ],
)
def test_versions_compare_as_numbers(target, lower, lowest):
    assert previous_tag(info(target, 9), info(lowest, 1), info(lower, 2)) == lower


def test_v_in_front_of_the_version_is_not_part_of_the_prefix():
    assert previous_tag(info("v1.1.0", 9), info("1.0.0", 1)) == "1.0.0"


def test_previous_stays_within_tag_prefix():
    assert previous_tag(info("api@1.4.0", 9), info("web@2.0.0", 8), info("api@1.3.0", 1), info("web@1.3.9", 2)) == "api@1.3.0"


def test_later_backport_is_not_the_previous_release():
    assert previous_tag(info("v9.0.0", 5), info("v8.9.5", 7), info("v8.9.0", 3)) == "v8.9.0"


def test_lower_version_is_used_when_every_one_was_published_later():
    assert previous_tag(info("v2.0.0", 1), info("v1.0.0", 2)) == "v1.0.0"


def test_previous_falls_back_to_publish_date():
    assert previous_tag(info("summer", 5), info("spring", 3), info("winter", 1), info("autumn", 7)) == "spring"


def test_prereleases_skipped_unless_target_is_one():
    rc1, rc2 = info("v2.0.0rc1", 2, True), info("v2.0.0rc2", 3, True)
    assert previous_tag(info("v2.0.0", 4), rc1, rc2, info("v1.0.0", 1)) == "v1.0.0"
    assert previous_tag(rc2, rc1, info("v1.0.0", 1)) == "v2.0.0rc1"


def test_nothing_lower_means_no_previous():
    assert previous_tag(info("v1.0.0", 1), info("v2.0.0", 2)) is None


def test_reads_the_commits_between_two_releases():
    client = FakeClient(range_routes([commit("a", "first line\n\nbody"), commit("b")]))
    found = fetch_range(client, "o/r", "v1.1.0", None)
    assert (found.release.tag, found.release.commit_sha) == ("v1.1.0", sha("new"))
    assert (found.previous.tag, found.previous.commit_sha) == ("v1.0.0", sha("old"))
    assert found.status == "ahead"
    assert [c.sha for c in found.commits] == [sha("a"), sha("b")]
    assert found.commits[0].subject == "first line"
    assert found.same_content == {}


def test_annotated_tag_is_followed_to_its_commit():
    routes = range_routes([commit("a")])
    routes["/repos/o/r/git/ref/tags/v1.1.0"] = {"object": {"type": "tag", "sha": "feed"}}
    routes["/repos/o/r/git/tags/feed"] = {"object": {"type": "commit", "sha": sha("new")}}
    assert fetch_range(FakeClient(routes), "o/r", "v1.1.0", None).release.commit_sha == sha("new")


def test_tag_that_names_no_commit_raises():
    routes = range_routes([commit("a")])
    routes["/repos/o/r/git/ref/tags/v1.1.0"] = {"object": {"type": "tree", "sha": "feed"}}
    with pytest.raises(GitHubError, match="commit"):
        fetch_range(FakeClient(routes), "o/r", "v1.1.0", None)


def test_tags_are_quoted_in_urls():
    routes = range_routes([commit("a")], tag="x/a@1.1#b", previous="x/a@1.0")
    for path in ("releases/tags", "git/ref/tags"):
        routes[f"/repos/o/r/{path}/x/a%401.1%23b"] = routes.pop(f"/repos/o/r/{path}/x/a@1.1#b")
    routes["/repos/o/r/git/ref/tags/x/a%401.0"] = routes.pop("/repos/o/r/git/ref/tags/x/a@1.0")
    assert fetch_range(FakeClient(routes), "o/r", "x/a@1.1#b", None).previous.tag == "x/a@1.0"


def first_release_routes(total=2):
    routes = range_routes([])
    routes["/repos/o/r/releases"] = [release("v1.1.0")]
    routes["/repos/o/r/commits"] = [commit("b"), commit("a")]
    routes[f"object:{sha('new')}"] = {"history": {"totalCount": total}}
    return routes


def test_first_release_reads_whole_history():
    found = fetch_range(FakeClient(first_release_routes()), "o/r", "v1.1.0", None)
    assert found.previous is None
    assert found.status == "first"
    assert [c.sha for c in found.commits] == [sha("a"), sha("b")]


def test_first_release_count_mismatch_raises():
    with pytest.raises(GitHubError, match="2 of 3"):
        fetch_range(FakeClient(first_release_routes(3)), "o/r", "v1.1.0", None)


def test_since_overrides_choice():
    routes = range_routes([commit("a")], previous="v0.5.0")
    routes["/repos/o/r/releases"].insert(1, release("v1.0.9", "2026-01-09T00:00:00Z"))
    routes["/repos/o/r/releases/tags/v0.5.0"] = release("v0.5.0", "2025-01-01T00:00:00Z")
    assert fetch_range(FakeClient(routes), "o/r", "v1.1.0", "v0.5.0").previous.tag == "v0.5.0"

    routes["/repos/o/r/releases/tags/nope"] = not_found()
    routes["/repos/o/r/git/ref/tags/nope"] = not_found()
    with pytest.raises(GitHubError, match="nope"):
        fetch_range(FakeClient(routes), "o/r", "v1.1.0", "nope")
    with pytest.raises(GitHubError, match="same"):
        fetch_range(FakeClient(routes), "o/r", "v1.1.0", "v1.1.0")


def test_since_accepts_a_tag_without_a_release():
    routes = range_routes([commit("a")], previous="v0.5.0")
    routes["/repos/o/r/releases/tags/v0.5.0"] = not_found()
    found = fetch_range(FakeClient(routes), "o/r", "v1.1.0", "v0.5.0")
    assert (found.previous.tag, found.previous.published_at) == ("v0.5.0", None)


def test_default_tag_is_latest_release():
    client = FakeClient(range_routes([commit("a")]))
    assert fetch_range(client, "o/r", None, None).release.tag == "v1.1.0"
    assert "/repos/o/r/releases/latest" in client.requests


def test_no_releases_and_draft_raise():
    with pytest.raises(GitHubError, match="no published release"):
        fetch_range(FakeClient({"/repos/o/r/releases/latest": not_found()}), "o/r", None, None)
    with pytest.raises(GitHubError, match="no published release named v9"):
        fetch_range(FakeClient({"/repos/o/r/releases/tags/v9": not_found()}), "o/r", "v9", None)
    draft = {"/repos/o/r/releases/tags/v9": release("v9", None, draft=True)}
    with pytest.raises(GitHubError, match="draft"):
        fetch_range(FakeClient(draft), "o/r", "v9", None)


def test_other_errors_are_not_called_a_missing_release():
    routes = {"/repos/o/r/releases/latest": GitHubError("rate limit", status=403)}
    with pytest.raises(GitHubError, match="rate limit"):
        fetch_range(FakeClient(routes), "o/r", None, None)


def test_drafts_are_never_the_previous_release():
    routes = range_routes([commit("a")])
    routes["/repos/o/r/releases"].insert(0, release("v1.0.5", None, draft=True))
    assert fetch_range(FakeClient(routes), "o/r", None, None).previous.tag == "v1.0.0"


COMPARE = f"/repos/o/r/compare/{sha('old')}...{sha('new')}"


def test_count_mismatch_raises():
    routes = range_routes([commit("a"), commit("b")])
    routes[COMPARE]["total_commits"] = 3
    with pytest.raises(GitHubError, match="2 of 3"):
        fetch_range(FakeClient(routes), "o/r", None, None)


def test_over_1000_commits_suggests_since():
    routes = range_routes([commit("a")])
    routes[COMPARE]["total_commits"] = 1001
    with pytest.raises(GitHubError, match="--since"):
        fetch_range(FakeClient(routes), "o/r", None, None)
    with pytest.raises(GitHubError, match="--since"):
        fetch_range(FakeClient(first_release_routes(1001)), "o/r", None, None)


def test_releases_without_shared_history_raise():
    routes = range_routes([commit("a")])
    routes[COMPARE] = not_found()
    with pytest.raises(GitHubError, match="cannot compare v1.0.0 with v1.1.0"):
        fetch_range(FakeClient(routes), "o/r", None, None)


def test_diverged_matches_rewritten_commits():
    new = [commit("a2", "fix", "x"), commit("b2", "other words", "y"), commit("c")]
    old = [commit("a1", "fix", "x"), commit("b1", "words", "y")]
    found = fetch_range(FakeClient(range_routes(new, old, status="diverged")), "o/r", None, None)
    assert found.same_content == {sha("a2"): sha("a1")}


def test_two_commits_same_tree_match_once_each():
    new = [commit("a2", "empty", "x"), commit("b2", "empty", "x")]
    old = [commit("a1", "empty", "x")]
    found = fetch_range(FakeClient(range_routes(new, old, status="diverged")), "o/r", None, None)
    assert found.same_content == {sha("a2"): sha("a1")}
    old.append(commit("b1", "empty", "x"))
    found = fetch_range(FakeClient(range_routes(new, old, status="diverged")), "o/r", None, None)
    assert found.same_content == {sha("a2"): sha("a1"), sha("b2"): sha("b1")}


def test_diverged_without_matches():
    found = fetch_range(
        FakeClient(range_routes([commit("a")], [commit("z")], status="diverged")), "o/r", None, None
    )
    assert found.status == "diverged"
    assert found.same_content == {}
